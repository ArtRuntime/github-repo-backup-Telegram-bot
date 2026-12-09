"""Dynamic multi-account Kurigram manager, secure web auth, and per-account upload workers."""

from __future__ import annotations

import asyncio
import errno
import gc
import html
import logging
import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable, Optional

from pyrogram import Client
from pyrogram.enums import ParseMode
from pyrogram.errors import (
    AuthKeyUnregistered,
    BadRequest,
    ChatAdminRequired,
    ChatWriteForbidden,
    FloodWait,
    PasswordHashInvalid,
    PhoneCodeExpired,
    PhoneCodeInvalid,
    PhoneNumberInvalid,
    RightForbidden,
    SessionExpired,
    SessionPasswordNeeded,
    SessionRevoked,
    Unauthorized,
    UserBannedInChannel,
    UserDeactivated,
)

from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.bot.permissions import check_bot_chat_permissions, format_permission_fallback_html
from app.bot.formatters import format_archive_caption, mask_phone_number
from app.db.mongo import MongoStore
from app.models.account import (
    AccountStatus,
    AuthSession,
    AuthSessionPurpose,
    AuthSessionStep,
    TelegramAccount,
)
from app.models.task import ArchiveRecord, TaskStatus, UploadTask
from app.security.crypto import CryptoService
from app.services.archiver import ArchiverService, ArchiveValidationError, render_archive_filename
from app.services.github_client import GitHubClient, InsufficientStorageError
from app.services.telegraph_service import TelegraphService

logger = logging.getLogger(__name__)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class AuthFlowError(Exception):
    """User-facing error during Telegram web authentication."""


class DuplicateAccountError(AuthFlowError):
    """Raised when attempting to connect an already-registered Telegram user."""


@dataclass
class PendingAuthState:
    token: str
    client: Client
    phone_number: Optional[str] = None
    phone_code_hash: Optional[str] = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


@dataclass
class AccountRuntime:
    account: TelegramAccount
    client: Client
    queue: asyncio.Queue[str]
    workers: list[asyncio.Task[None]] = field(default_factory=list)
    active_tasks: dict[str, str] = field(default_factory=dict)  # task_id -> description
    queued_task_ids: set[str] = field(default_factory=set)
    last_activity_at: datetime = field(default_factory=utc_now)


NotifyAdminCallback = Callable[[int, str], Awaitable[None]]
NotifyAllAdminsCallback = Callable[[str], Awaitable[None]]


class AccountManager:
    """Manages multiple Kurigram user clients, web authentication, and upload queues."""

    def __init__(
        self,
        *,
        api_id: int,
        api_hash: str,
        store: MongoStore,
        crypto: CryptoService,
        github: GitHubClient,
        archiver: ArchiverService,
        telegraph: TelegraphService,
    ) -> None:
        self._api_id = api_id
        self._api_hash = api_hash
        self._store = store
        self._crypto = crypto
        self._github = github
        self._archiver = archiver
        self._telegraph = telegraph

        self._runtimes: dict[str, AccountRuntime] = {}
        self._pending_auth: dict[str, PendingAuthState] = {}
        self._download_semaphore: Optional[asyncio.Semaphore] = None
        self._notify_admin: Optional[NotifyAdminCallback] = None
        self._notify_all_admins: Optional[NotifyAllAdminsCallback] = None
        self._bot_client: Optional[Client] = None
        self._bot_username: Optional[str] = None
        self._relay_futures: dict[str, asyncio.Future] = {}
        self._last_session_check: dict[str, datetime] = {}
        self._auth_expiry_tasks: dict[str, asyncio.Task[None]] = {}
        self._stopped = False

    def set_notification_callbacks(
        self,
        notify_admin: NotifyAdminCallback,
        notify_all_admins: NotifyAllAdminsCallback,
    ) -> None:
        self._notify_admin = notify_admin
        self._notify_all_admins = notify_all_admins

    async def notify_all_admins(self, text: str) -> None:
        """Send an HTML notification to all configured administrators."""
        if self._notify_all_admins:
            await self._notify_all_admins(text)

    async def _notify_repo_owner_and_admins(self, owner_user_id: int, text: str) -> None:
        app_settings = await self._store.get_settings()
        if self._notify_admin and owner_user_id not in app_settings.admin_user_ids:
            await self._notify_admin(owner_user_id, text)
        await self.notify_all_admins(text)

    def set_bot_relay(self, bot_client: Client, bot_username: str) -> None:
        """Register the management bot client & username for user-to-bot file relay."""
        self._bot_client = bot_client
        self._bot_username = bot_username

    def resolve_relay_message(self, relay_key: str, message: object) -> bool:
        """Resolve a pending relay future when the bot receives the uploaded document."""
        fut = self._relay_futures.get(relay_key)
        if fut and not fut.done():
            fut.set_result(message)
            return True
        return False

    # ------------------------------------------------------------------
    # Startup & Shutdown
    # ------------------------------------------------------------------
    async def start_all(self) -> None:
        self._stopped = False
        settings = await self._store.get_settings()
        self._download_semaphore = asyncio.Semaphore(settings.max_concurrent_downloads)

        reset_count = await self._store.reset_interrupted_tasks()
        if reset_count:
            logger.info("Reset %d interrupted upload tasks back to PENDING.", reset_count)

        orphans = await self._archiver.cleanup_orphaned_dirs()
        if orphans:
            logger.info("Cleaned up %d orphaned temp directory(s) from prior run.", orphans)

        # Lazy-load user clients only if there are pending tasks to resume
        pending_tasks = await self._store.list_tasks_by_status([TaskStatus.PENDING], limit=500)
        resumed = 0
        for task in pending_tasks:
            if await self.enqueue_task(task):
                resumed += 1
        logger.info(
            "AccountManager started (lazy mode): %d active runtime(s), %d pending task(s) resumed.",
            len(self._runtimes),
            resumed,
        )

    async def stop_all(self) -> None:
        self._stopped = True
        for token in list(self._auth_expiry_tasks.keys()):
            task = self._auth_expiry_tasks.pop(token, None)
            if task and not task.done():
                task.cancel()
        for token in list(self._pending_auth.keys()):
            await self._cleanup_pending_auth(token)
        for account_id in list(self._runtimes.keys()):
            await self._stop_account_runtime(account_id)
        logger.info("AccountManager stopped all user clients.")

    async def _start_account_runtime(self, account: TelegramAccount) -> bool:
        if account.account_id in self._runtimes:
            return True
        if not account.encrypted_session_string or account.encrypted_session_string == "__LOGGED_OUT__":
            await self._mark_reauth_required(account, "Account is logged out.")
            return False
        try:
            session_string = self._crypto.decrypt(account.encrypted_session_string)
        except Exception as exc:
            logger.error("Failed to decrypt session for %s: %s", account.account_id, exc)
            await self._mark_reauth_required(account, "Session decryption failed.")
            return False

        client = Client(
            name=f"user_{account.account_id}",
            api_id=self._api_id,
            api_hash=self._api_hash,
            session_string=session_string,
            in_memory=True,
            no_updates=True,
            workers=1,
            max_message_cache_size=1,
            max_topic_cache_size=1,
            max_sticker_set_name_cache_size=1,
            fetch_replies=False,
            fetch_topics=False,
            fetch_stories=False,
            fetch_stickers=False,
            sleep_threshold=30,
            max_concurrent_transmissions=2,
        )

        try:
            await client.start()
            me = await client.get_me()
            now = utc_now()
            display_name = " ".join(
                p for p in [me.first_name or "", me.last_name or ""] if p
            ).strip() or str(me.id)
            await self._store.update_account_fields(
                account.account_id,
                {
                    "display_name": display_name,
                    "username": me.username,
                    "is_premium": bool(getattr(me, "is_premium", False)),
                    "last_successful_connection": now,
                    "last_error": None,
                    "status": AccountStatus.ACTIVE.value,
                },
            )
            account.display_name = display_name
            account.username = me.username
            account.is_premium = bool(getattr(me, "is_premium", False))
            account.last_successful_connection = now
            account.status = AccountStatus.ACTIVE
        except (AuthKeyUnregistered, SessionExpired, SessionRevoked, UserDeactivated, Unauthorized) as exc:
            logger.warning("Account %s session expired/revoked: %s", account.account_id, exc)
            try:
                await client.stop()
            except Exception:
                pass
            await self._mark_reauth_required(account, f"Session expired or revoked ({type(exc).__name__}).")
            return False
        except Exception as exc:
            logger.error("Failed to start account %s: %s", account.account_id, exc)
            try:
                await client.stop()
            except Exception:
                pass
            await self._store.update_account_fields(
                account.account_id,
                {"status": AccountStatus.ERROR.value, "last_error": str(exc)[:300]},
            )
            return False

        queue: asyncio.Queue[str] = asyncio.Queue()
        runtime = AccountRuntime(account=account, client=client, queue=queue)
        for idx in range(account.max_concurrent_uploads):
            worker = asyncio.create_task(
                self._upload_worker(account.account_id, idx),
                name=f"upload-{account.account_id}-{idx}",
            )
            runtime.workers.append(worker)
        self._runtimes[account.account_id] = runtime
        return True

    async def _stop_account_runtime(self, account_id: str) -> None:
        runtime = self._runtimes.pop(account_id, None)
        if not runtime:
            return
        for worker in runtime.workers:
            worker.cancel()
        if runtime.workers:
            await asyncio.gather(*runtime.workers, return_exceptions=True)
        try:
            await runtime.client.stop()
        except Exception:
            pass

    async def ensure_workers_healthy(self) -> None:
        """Auto-recover crashed workers and unload idle user clients to save RAM."""
        if self._stopped:
            return
        now = utc_now()
        for account_id, runtime in list(self._runtimes.items()):
            # Unload idle user clients after 120s of inactivity
            if (
                runtime.queue.empty()
                and not runtime.active_tasks
                and not runtime.queued_task_ids
                and (now - runtime.last_activity_at).total_seconds() >= 120
            ):
                logger.info("Unloading idle user client %s to free RAM.", account_id)
                await self._stop_account_runtime(account_id)
                gc.collect()
                continue

            if not getattr(runtime.client, "is_connected", True):
                logger.warning("User client %s disconnected; restarting runtime.", account_id)
                await self._stop_account_runtime(account_id)
                acc = await self._store.get_account(account_id)
                if acc and acc.status == AccountStatus.ACTIVE:
                    if await self._start_account_runtime(acc):
                        await self._enqueue_pending_tasks_for_account(account_id)
                continue

            for idx, worker in enumerate(runtime.workers):
                if worker.done():
                    logger.warning(
                        "Upload worker %s#%d exited unexpectedly; respawning.", account_id, idx
                    )
                    runtime.workers[idx] = asyncio.create_task(
                        self._upload_worker(account_id, idx),
                        name=f"upload-{account_id}-{idx}",
                    )

            last_chk = self._last_session_check.get(account_id)
            if last_chk is None or (utc_now() - last_chk).total_seconds() >= 300:
                self._last_session_check[account_id] = utc_now()
                try:
                    await runtime.client.get_me()
                except (AuthKeyUnregistered, SessionExpired, SessionRevoked, UserDeactivated, Unauthorized) as exc:
                    logger.warning("Periodic session check failed for %s: %s", account_id, exc)
                    await self._stop_account_runtime(account_id)
                    await self._mark_reauth_required(
                        runtime.account, f"Session revoked/expired ({type(exc).__name__})."
                    )
                except Exception:
                    pass

    async def _mark_reauth_required(self, account: TelegramAccount, reason: str) -> None:
        await self._store.update_account_fields(
            account.account_id,
            {"status": AccountStatus.REAUTH_REQUIRED.value, "last_error": reason},
        )
        if self._notify_all_admins:
            await self._notify_all_admins(
                f"⚠️ Account <code>{account.account_id}</code> ({account.display_name}) "
                f"requires reauthentication.\nReason: {reason}\n"
                f"Use /reauthaccount to reconnect it."
            )

    # ------------------------------------------------------------------
    # Dynamic Account Management Operations
    # ------------------------------------------------------------------
    async def pause_account(self, account_id: str) -> bool:
        acc = await self._store.get_account(account_id)
        if not acc:
            return False
        await self._stop_account_runtime(account_id)
        await self._store.update_account_fields(
            account_id, {"status": AccountStatus.PAUSED.value}
        )
        return True

    async def resume_account(self, account_id: str) -> bool:
        acc = await self._store.get_account(account_id)
        if not acc:
            return False
        acc.status = AccountStatus.ACTIVE
        started = await self._start_account_runtime(acc)
        if started:
            await self._enqueue_pending_tasks_for_account(account_id)
        return started

    async def validate_account(self, account_id: str) -> tuple[bool, str]:
        """Actively verify an account's session string against Telegram servers."""
        acc = await self._store.get_account(account_id)
        if not acc:
            return False, "Account not found."
        if not acc.encrypted_session_string or acc.encrypted_session_string == "__LOGGED_OUT__":
            await self._store.update_account_fields(
                account_id,
                {"status": AccountStatus.REAUTH_REQUIRED.value, "last_error": "Logged out."},
            )
            return False, "Account is logged out. Use /loginuseraccount or /reauthaccount to sign in."

        try:
            session_string = self._crypto.decrypt(acc.encrypted_session_string)
        except Exception:
            await self._stop_account_runtime(account_id)
            await self._mark_reauth_required(acc, "Session decryption failed.")
            return False, "Session decryption failed; reauthentication required."

        runtime = self._runtimes.get(account_id)
        temp_client: Optional[Client] = None
        try:
            if runtime:
                me = await runtime.client.get_me()
            else:
                temp_client = Client(
                    name=f"chk_{secrets.token_hex(4)}",
                    api_id=self._api_id,
                    api_hash=self._api_hash,
                    session_string=session_string,
                    in_memory=True,
                    no_updates=True,
                )
                await temp_client.connect()
                me = await temp_client.get_me()

            display_name = " ".join(
                p for p in [me.first_name or "", me.last_name or ""] if p
            ).strip() or str(me.id)
            new_status = (
                AccountStatus.PAUSED.value
                if acc.status == AccountStatus.PAUSED
                else AccountStatus.ACTIVE.value
            )
            await self._store.update_account_fields(
                account_id,
                {
                    "display_name": display_name,
                    "username": me.username,
                    "is_premium": bool(getattr(me, "is_premium", False)),
                    "status": new_status,
                    "last_error": None,
                    "last_successful_connection": utc_now(),
                },
            )
            return True, f"Session is valid and authorized as {display_name} (ID: {me.id})."
        except (AuthKeyUnregistered, SessionExpired, SessionRevoked, UserDeactivated, Unauthorized) as exc:
            await self._stop_account_runtime(account_id)
            reason = f"Session invalid or revoked ({type(exc).__name__})."
            await self._mark_reauth_required(acc, reason)
            return False, reason
        except Exception as exc:
            return False, f"Validation check error: {type(exc).__name__}: {exc}"
        finally:
            if temp_client is not None:
                try:
                    await temp_client.disconnect()
                except Exception:
                    pass

    async def logout_account(self, account_id: str) -> tuple[bool, str]:
        """Log out a connected Telegram user account on Telegram servers while keeping its record."""
        acc = await self._store.get_account(account_id)
        if not acc:
            return False, "Account not found."

        runtime = self._runtimes.get(account_id)
        if runtime:
            try:
                await runtime.client.log_out()
            except Exception as exc:
                logger.warning("log_out() on active client %s raised: %s", account_id, exc)
            await self._stop_account_runtime(account_id)
        elif acc.encrypted_session_string and acc.encrypted_session_string != "__LOGGED_OUT__":
            try:
                session_string = self._crypto.decrypt(acc.encrypted_session_string)
                temp_client = Client(
                    name=f"logout_{secrets.token_hex(4)}",
                    api_id=self._api_id,
                    api_hash=self._api_hash,
                    session_string=session_string,
                    in_memory=True,
                    no_updates=True,
                )
                try:
                    await temp_client.connect()
                    await temp_client.log_out()
                finally:
                    await temp_client.disconnect()
            except Exception as exc:
                logger.warning("Temporary log_out() for %s raised: %s", account_id, exc)

        await self._store.update_account_fields(
            account_id,
            {
                "encrypted_session_string": "__LOGGED_OUT__",
                "status": AccountStatus.REAUTH_REQUIRED.value,
                "last_error": "Logged out by administrator.",
            },
        )
        return True, f"Account {account_id} logged out. Use /loginuseraccount {account_id} to sign in again."

    async def remove_account(self, account_id: str) -> bool:
        await self._stop_account_runtime(account_id)
        return await self._store.delete_account(account_id)

    def get_runtime(self, account_id: str) -> Optional[AccountRuntime]:
        return self._runtimes.get(account_id)

    def get_active_uploads_summary(self) -> dict[str, dict[str, str]]:
        return {
            acc_id: dict(rt.active_tasks)
            for acc_id, rt in self._runtimes.items()
            if rt.active_tasks
        }

    # ------------------------------------------------------------------
    # Short-lived HTTPS Authentication Flow
    # ------------------------------------------------------------------
    async def create_auth_session(
        self,
        *,
        admin_id: int,
        notify_chat_id: int,
        purpose: AuthSessionPurpose = AuthSessionPurpose.ADD,
        target_account_id: Optional[str] = None,
    ) -> AuthSession:
        old_tokens = await self._store.cancel_admin_auth_sessions(admin_id)
        for old_tok in old_tokens:
            await self._cleanup_pending_auth(old_tok)
            old_task = self._auth_expiry_tasks.pop(old_tok, None)
            if old_task and not old_task.done():
                old_task.cancel()
            old_sess = await self._store.get_auth_session(old_tok)
            if old_sess and old_sess.notify_message_id:
                await self._update_auth_bot_message(
                    old_sess.notify_chat_id,
                    old_sess.notify_message_id,
                    "⏱️ <b>Login session replaced by a newer link.</b>",
                )

        ttl_seconds = 300
        token = secrets.token_urlsafe(32)
        now = utc_now()
        session = AuthSession(
            token=token,
            purpose=purpose,
            target_account_id=target_account_id,
            requested_by_admin_id=admin_id,
            notify_chat_id=notify_chat_id,
            created_at=now,
            expires_at=now + timedelta(seconds=ttl_seconds),
        )
        await self._store.create_auth_session(session)
        return session

    async def register_auth_message(
        self, token: str, message_id: int, ttl_seconds: float
    ) -> None:
        """Bind the Telegram link message to this session and schedule automatic expiry UI cleanup."""
        await self._store.update_auth_session(token, notify_message_id=message_id)
        prev = self._auth_expiry_tasks.pop(token, None)
        if prev and not prev.done():
            prev.cancel()

        async def _expire_after_ttl() -> None:
            try:
                await asyncio.sleep(max(1.0, ttl_seconds))
                sess = await self._store.get_auth_session(token)
                if not sess or sess.used or sess.step in (
                    AuthSessionStep.COMPLETED,
                    AuthSessionStep.CANCELLED,
                    AuthSessionStep.EXPIRED,
                ):
                    return
                await self._store.update_auth_session(
                    token, step=AuthSessionStep.EXPIRED, used=True
                )
                await self._cleanup_pending_auth(token)
                if sess.notify_message_id:
                    await self._update_auth_bot_message(
                        sess.notify_chat_id,
                        sess.notify_message_id,
                        "⏱️ <b>Login session expired.</b>\n"
                        "Use /adduseraccount to generate a new link.",
                    )
            except asyncio.CancelledError:
                return
            except Exception as exc:
                logger.debug("Auth expiry timer error for %s: %s", token[:8], exc)
            finally:
                self._auth_expiry_tasks.pop(token, None)

        self._auth_expiry_tasks[token] = asyncio.create_task(
            _expire_after_ttl(), name=f"auth-expire-{token[:8]}"
        )

    async def _update_auth_bot_message(
        self, chat_id: int, message_id: int, text: str
    ) -> None:
        if not self._bot_client:
            return
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("⬅️ Back", callback_data="menu:accounts:0"),
                    InlineKeyboardButton("🗑️ Delete", callback_data="msg:delete"),
                ]
            ]
        )
        try:
            await self._bot_client.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=text,
                parse_mode=ParseMode.HTML,
                reply_markup=kb,
            )
        except Exception:
            pass

    async def _validate_auth_session(self, token: str) -> AuthSession:
        session = await self._store.get_auth_session(token)
        if not session:
            raise AuthFlowError("Authentication session not found or expired.")
        if session.used or session.step in (
            AuthSessionStep.COMPLETED,
            AuthSessionStep.CANCELLED,
            AuthSessionStep.EXPIRED,
        ):
            raise AuthFlowError("This authentication link has already been used or cancelled.")
        if session.expires_at <= utc_now():
            await self._store.update_auth_session(
                token, step=AuthSessionStep.EXPIRED, used=True
            )
            await self._cleanup_pending_auth(token)
            raise AuthFlowError("Authentication session has expired. Request a new link from the bot.")
        return session

    async def auth_send_code(self, token: str, phone_number: str) -> dict[str, str]:
        await self._validate_auth_session(token)
        cleaned_phone = phone_number.strip().replace(" ", "").replace("-", "")
        if not re.match(r"^\+[1-9]\d{6,14}$", cleaned_phone):
            raise AuthFlowError("Invalid phone number. Include the country code (e.g., +15551234567).")

        await self._cleanup_pending_auth(token)

        client = Client(
            name=f"auth_{secrets.token_hex(6)}",
            api_id=self._api_id,
            api_hash=self._api_hash,
            in_memory=True,
            no_updates=True,
        )
        pending = PendingAuthState(token=token, client=client, phone_number=cleaned_phone)
        self._pending_auth[token] = pending

        async with pending.lock:
            try:
                await client.connect()
                sent = await client.send_code(cleaned_phone)
                pending.phone_code_hash = sent.phone_code_hash
                await self._store.update_auth_session(token, step=AuthSessionStep.AWAITING_CODE)
                return {"status": "code_sent", "step": AuthSessionStep.AWAITING_CODE.value}
            except PhoneNumberInvalid as exc:
                await self._cleanup_pending_auth(token)
                raise AuthFlowError("Invalid Telegram phone number.") from exc
            except FloodWait as exc:
                await self._cleanup_pending_auth(token)
                raise AuthFlowError(f"Telegram rate limit: please wait {exc.value} seconds.") from exc
            except Exception as exc:
                await self._cleanup_pending_auth(token)
                raise AuthFlowError(f"Failed to send verification code: {type(exc).__name__}") from exc

    async def auth_verify_code(self, token: str, phone_code: str) -> dict[str, str]:
        session = await self._validate_auth_session(token)
        pending = self._pending_auth.get(token)
        if not pending or not pending.phone_number or not pending.phone_code_hash:
            raise AuthFlowError("No pending verification request. Please enter your phone number first.")

        cleaned_code = phone_code.strip().replace("-", "").replace(" ", "")
        if not re.match(r"^\d{4,8}$", cleaned_code):
            raise AuthFlowError("Verification code must be 4 to 8 digits.")

        async with pending.lock:
            try:
                await pending.client.sign_in(
                    pending.phone_number,
                    pending.phone_code_hash,
                    cleaned_code,
                )
            except SessionPasswordNeeded:
                await self._store.update_auth_session(
                    token, step=AuthSessionStep.AWAITING_PASSWORD
                )
                return {
                    "status": "password_required",
                    "step": AuthSessionStep.AWAITING_PASSWORD.value,
                }
            except PhoneCodeInvalid as exc:
                raise AuthFlowError("Incorrect verification code. Please try again.") from exc
            except PhoneCodeExpired as exc:
                await self._cleanup_pending_auth(token)
                raise AuthFlowError("Verification code expired. Please restart authentication.") from exc
            except FloodWait as exc:
                raise AuthFlowError(f"Telegram rate limit: please wait {exc.value} seconds.") from exc
            except BadRequest as exc:
                raise AuthFlowError(f"Telegram rejected code: {exc}") from exc

            account = await self._finalize_auth(session, pending)
            return {"status": "completed", "account_id": account.account_id}

    async def auth_import_session_string(self, token: str, session_string: str) -> dict[str, str]:
        """Authenticate directly using a Kurigram/Pyrogram session string via the secure web UI."""
        session = await self._validate_auth_session(token)
        cleaned = session_string.strip()
        if not re.match(r"^[A-Za-z0-9_=-]{50,2048}$", cleaned):
            raise AuthFlowError("Invalid session string format.")

        await self._cleanup_pending_auth(token)
        client = Client(
            name=f"auth_str_{secrets.token_hex(6)}",
            api_id=self._api_id,
            api_hash=self._api_hash,
            session_string=cleaned,
            in_memory=True,
            no_updates=True,
        )
        pending = PendingAuthState(token=token, client=client)
        self._pending_auth[token] = pending

        async with pending.lock:
            try:
                await client.connect()
                await client.get_me()
            except (AuthKeyUnregistered, SessionExpired, SessionRevoked, UserDeactivated, Unauthorized) as exc:
                await self._cleanup_pending_auth(token)
                raise AuthFlowError(f"Session string is invalid or revoked ({type(exc).__name__}).") from exc
            except Exception as exc:
                await self._cleanup_pending_auth(token)
                raise AuthFlowError(f"Failed to validate session string: {type(exc).__name__}") from exc

            account = await self._finalize_auth(session, pending)
            return {"status": "completed", "account_id": account.account_id}

    async def auth_verify_password(self, token: str, password: str) -> dict[str, str]:
        session = await self._validate_auth_session(token)
        pending = self._pending_auth.get(token)
        if not pending:
            raise AuthFlowError("Authentication session expired or not found.")
        if not password:
            raise AuthFlowError("Two-step verification password cannot be empty.")

        async with pending.lock:
            try:
                await pending.client.check_password(password)
            except PasswordHashInvalid as exc:
                raise AuthFlowError("Incorrect two-step verification password.") from exc
            except FloodWait as exc:
                raise AuthFlowError(f"Telegram rate limit: please wait {exc.value} seconds.") from exc
            except BadRequest as exc:
                raise AuthFlowError(f"Authentication failed: {exc}") from exc

            account = await self._finalize_auth(session, pending)
            return {"status": "completed", "account_id": account.account_id}

    async def auth_import_session_string(self, token: str, session_string: str) -> dict[str, str]:
        """Authenticate directly using a Kurigram/Pyrogram session string via the secure web UI."""
        session = await self._validate_auth_session(token)
        cleaned = session_string.strip()
        if not re.match(r"^[A-Za-z0-9_=-]{50,2048}$", cleaned):
            raise AuthFlowError("Invalid session string format.")

        await self._cleanup_pending_auth(token)
        client = Client(
            name=f"auth_str_{secrets.token_hex(6)}",
            api_id=self._api_id,
            api_hash=self._api_hash,
            session_string=cleaned,
            in_memory=True,
            no_updates=True,
        )
        pending = PendingAuthState(token=token, client=client)
        self._pending_auth[token] = pending

        async with pending.lock:
            try:
                await client.connect()
                await client.get_me()
            except (AuthKeyUnregistered, SessionExpired, SessionRevoked, UserDeactivated, Unauthorized) as exc:
                await self._cleanup_pending_auth(token)
                raise AuthFlowError(f"Session string is invalid or revoked ({type(exc).__name__}).") from exc
            except Exception as exc:
                await self._cleanup_pending_auth(token)
                raise AuthFlowError(f"Failed to validate session string: {type(exc).__name__}") from exc

            account = await self._finalize_auth(session, pending)
            return {"status": "completed", "account_id": account.account_id}

    async def cancel_auth_session(self, token: str, *, edit_bot_message: bool = True) -> None:
        task = self._auth_expiry_tasks.pop(token, None)
        if task and not task.done():
            task.cancel()
        sess = await self._store.get_auth_session(token)
        await self._cleanup_pending_auth(token)
        await self._store.update_auth_session(
            token, step=AuthSessionStep.CANCELLED, used=True
        )
        if edit_bot_message and sess and sess.notify_message_id:
            await self._update_auth_bot_message(
                sess.notify_chat_id,
                sess.notify_message_id,
                "❌ <b>Login session cancelled.</b>",
            )

    async def _cleanup_pending_auth(self, token: str) -> None:
        pending = self._pending_auth.pop(token, None)
        if pending:
            try:
                await pending.client.disconnect()
            except Exception:
                pass

    async def _finalize_auth(
        self, session: AuthSession, pending: PendingAuthState
    ) -> TelegramAccount:
        task = self._auth_expiry_tasks.pop(session.token, None)
        if task and not task.done():
            task.cancel()
        if session.notify_message_id:
            await self._update_auth_bot_message(
                session.notify_chat_id,
                session.notify_message_id,
                "✅ <b>Login session completed.</b>",
            )
        try:
            me = await pending.client.get_me()
            raw_session_string = await pending.client.export_session_string()
        finally:
            await self._cleanup_pending_auth(session.token)

        encrypted_session = self._crypto.encrypt(raw_session_string)
        display_name = " ".join(
            p for p in [me.first_name or "", me.last_name or ""] if p
        ).strip() or str(me.id)
        masked = mask_phone_number(me.phone_number or pending.phone_number)
        is_premium = bool(getattr(me, "is_premium", False))
        now = utc_now()

        existing = await self._store.get_account_by_telegram_id(me.id)

        if session.purpose == AuthSessionPurpose.REAUTH:
            target = (
                await self._store.get_account(session.target_account_id)
                if session.target_account_id
                else existing
            )
            if not target:
                await self._store.update_auth_session(
                    session.token, step=AuthSessionStep.CANCELLED, used=True
                )
                raise AuthFlowError("Target account for reauthentication was not found.")
            if target.telegram_user_id != me.id:
                await self._store.update_auth_session(
                    session.token, step=AuthSessionStep.CANCELLED, used=True
                )
                raise AuthFlowError(
                    "Authenticated Telegram user does not match the account being reauthenticated."
                )
            await self._stop_account_runtime(target.account_id)
            await self._store.update_account_fields(
                target.account_id,
                {
                    "encrypted_session_string": encrypted_session,
                    "display_name": display_name,
                    "username": me.username,
                    "masked_phone": masked,
                    "is_premium": is_premium,
                    "status": AccountStatus.ACTIVE.value,
                    "last_error": None,
                    "last_successful_connection": now,
                },
            )
            updated = await self._store.get_account(target.account_id)
            assert updated is not None
            await self._store.update_auth_session(
                session.token, step=AuthSessionStep.COMPLETED, used=True
            )
            await self._start_account_runtime(updated)
            resumed_count = await self._enqueue_pending_tasks_for_account(updated.account_id)
            if self._notify_admin:
                extra = f"\n• Resumed {resumed_count} pending upload(s)." if resumed_count else ""
                await self._notify_admin(
                    session.notify_chat_id,
                    f"✅ Account <code>{updated.account_id}</code> ({updated.display_name}) "
                    f"has been reauthenticated and resumed.{extra}",
                )
            return updated

        # ADD purpose
        if existing is not None:
            await self._store.update_auth_session(
                session.token, step=AuthSessionStep.CANCELLED, used=True
            )
            raise DuplicateAccountError(
                f"This Telegram account ({display_name}) is already connected as {existing.account_id}."
            )

        all_accounts = await self._store.list_accounts()
        settings = await self._store.get_settings()
        account = TelegramAccount(
            account_id=f"acc_{secrets.token_hex(4)}",
            telegram_user_id=me.id,
            display_name=display_name,
            username=me.username,
            masked_phone=masked,
            is_premium=is_premium,
            encrypted_session_string=encrypted_session,
            status=AccountStatus.ACTIVE,
            is_default=(len(all_accounts) == 0),
            max_concurrent_uploads=settings.default_account_concurrency,
            added_by_admin_id=session.requested_by_admin_id,
            date_added=now,
            last_successful_connection=now,
        )
        await self._store.create_account(account)
        await self._store.update_auth_session(
            session.token, step=AuthSessionStep.COMPLETED, used=True
        )
        await self._start_account_runtime(account)
        queued_count = await self._enqueue_pending_tasks_for_account(account.account_id)

        if self._notify_admin:
            extra = f"\n• Started {queued_count} pending upload(s)." if queued_count else ""
            await self._notify_admin(
                session.notify_chat_id,
                f"✅ Connected new Telegram user account:\n"
                f"• ID: <code>{account.account_id}</code>\n"
                f"• Name: {account.display_name}\n"
                f"• Phone: {account.masked_phone}\n"
                f"• Premium: {'Yes' if account.is_premium else 'No'}\n"
                f"• Default: {'Yes' if account.is_default else 'No'}{extra}",
            )
        return account

    # ------------------------------------------------------------------
    # Upload Queueing & Worker Execution
    # ------------------------------------------------------------------
    async def _enqueue_pending_tasks_for_account(self, account_id: str) -> int:
        """Immediately enqueue any pending tasks in MongoDB eligible for this account."""
        runtime = self._runtimes.get(account_id)
        if not runtime:
            return 0
        pending = await self._store.list_tasks_by_status([TaskStatus.PENDING], limit=500)
        count = 0
        for task in pending:
            if (
                task.account_id == account_id
                or task.account_id is None
                or (task.account_id not in self._runtimes and runtime.account.is_default)
            ):
                if await self.enqueue_task(task):
                    count += 1
        if count:
            logger.info("Enqueued %d pending task(s) for newly active account %s.", count, account_id)
        return count

    async def enqueue_task(self, task: UploadTask) -> bool:
        """Route a persistent UploadTask to the appropriate account's queue (lazy-loading if needed)."""
        target_account_id = task.account_id
        if target_account_id and target_account_id not in self._runtimes:
            acc = await self._store.get_account(target_account_id)
            if acc and acc.status == AccountStatus.ACTIVE:
                await self._start_account_runtime(acc)

        if not target_account_id or target_account_id not in self._runtimes:
            active_accounts = [
                a for a in await self._store.list_accounts() if a.status == AccountStatus.ACTIVE
            ]

            def _load_score(acc: TelegramAccount) -> tuple[int, int]:
                rt = self._runtimes.get(acc.account_id)
                load = (
                    (len(rt.active_tasks) + len(rt.queued_task_ids))
                    if rt
                    else 0
                )
                # Prefer default account when loads are tied
                return (load, 0 if acc.is_default else 1)

            for candidate in sorted(active_accounts, key=_load_score):
                if candidate.account_id not in self._runtimes:
                    await self._start_account_runtime(candidate)
                if candidate.account_id in self._runtimes:
                    target_account_id = candidate.account_id
                    await self._store.update_task_fields(
                        task.task_id, {"account_id": target_account_id}
                    )
                    break

        if not target_account_id or target_account_id not in self._runtimes:
            logger.warning(
                "No active uploading account available for task %s (%s).",
                task.task_id,
                task.repo_full_name,
            )
            return False

        runtime = self._runtimes[target_account_id]
        if task.task_id in runtime.queued_task_ids or task.task_id in runtime.active_tasks:
            return False
        runtime.last_activity_at = utc_now()
        runtime.queued_task_ids.add(task.task_id)
        await runtime.queue.put(task.task_id)
        return True

    async def _upload_worker(self, account_id: str, worker_idx: int) -> None:
        logger.debug("Upload worker %s#%d started.", account_id, worker_idx)
        while not self._stopped:
            runtime = self._runtimes.get(account_id)
            if not runtime:
                break
            try:
                task_id = await runtime.queue.get()
            except asyncio.CancelledError:
                break

            try:
                await self._execute_task(runtime, task_id)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.exception(
                    "Unhandled error in upload worker %s#%d for task %s: %s",
                    account_id,
                    worker_idx,
                    task_id,
                    exc,
                )
            finally:
                runtime.active_tasks.pop(task_id, None)
                runtime.queued_task_ids.discard(task_id)
                runtime.last_activity_at = utc_now()
                runtime.queue.task_done()

    async def _execute_task(self, runtime: AccountRuntime, task_id: str) -> None:
        task = await self._store.get_task(task_id)
        if not task or task.status in (TaskStatus.COMPLETED, TaskStatus.CANCELLED):
            return

        repo = await self._store.get_repository(task.repo_id)
        commit = await self._store.get_commit(f"{repo.github_repo_id}:{task.branch}:{task.sha}") if repo else None
        if not repo or not commit:
            await self._store.update_task_fields(
                task_id,
                {"status": TaskStatus.FAILED.value, "last_error": "Repository or commit metadata missing."},
            )
            return

        account = runtime.account
        runtime.active_tasks[task_id] = f"Downloading {repo.full_name}@{task.short_sha}"
        await self._store.update_task_fields(
            task_id,
            {
                "status": TaskStatus.DOWNLOADING.value,
                "started_at": utc_now(),
                "attempts": task.attempts + 1,
            },
        )

        filename = render_archive_filename(
            repo.archive_settings.filename_template,
            owner=repo.owner,
            repo=repo.name,
            branch=task.branch,
            sha=task.sha,
            timestamp=commit.committer_timestamp or commit.detected_at,
        )
        zip_path = self._archiver.make_temp_path(task_id, filename)

        try:
            if not self._bot_client or not self._bot_username:
                raise RuntimeError("Management bot relay is not initialized yet.")

            valid_chat_ids: list[int] = []
            perm_errors: list[str] = []
            for cid in task.destination_chat_ids:
                ok, reason = await check_bot_chat_permissions(self._bot_client, cid)
                if ok:
                    valid_chat_ids.append(cid)
                else:
                    perm_errors.append(f"{cid}: {reason}")
            if not valid_chat_ids:
                raise PermissionError(
                    "Bot lacks send permissions in all destination chats: " + "; ".join(perm_errors)
                )
            if perm_errors:
                warn_msg = format_permission_fallback_html(
                    ", ".join(str(c) for c in task.destination_chat_ids if c not in valid_chat_ids),
                    "; ".join(perm_errors),
                    repo_name=repo.full_name,
                    bot_username=self._bot_username,
                )
                await self._notify_repo_owner_and_admins(repo.added_by_admin_id, warn_msg)

            settings = await self._store.get_settings()

            async def _on_storage_wait(free_mb: float, req_mb: float) -> None:
                runtime.active_tasks[task_id] = (
                    f"Waiting for storage ({free_mb:.0f} MB free < {req_mb:.0f} MB req)"
                )

            await self._archiver.wait_for_available_storage(
                settings.min_free_disk_mb,
                stop_check=lambda: self._stopped,
                on_wait=_on_storage_wait,
            )

            skipped_large_count = 0
            sem = self._download_semaphore or asyncio.Semaphore(3)
            async with sem:
                await self._archiver.wait_for_available_storage(
                    settings.min_free_disk_mb,
                    stop_check=lambda: self._stopped,
                    on_wait=_on_storage_wait,
                )
                runtime.active_tasks[task_id] = f"Downloading {repo.full_name}@{task.short_sha}"
                try:
                    await self._github.download_zipball(
                        repo.owner,
                        repo.name,
                        task.sha,
                        zip_path,
                        provider=repo.provider.value,
                        host_url=repo.host_url,
                    )
                except InsufficientStorageError:
                    if repo.provider.value != "github":
                        raise
                    free_bytes = int(self._archiver.get_free_disk_mb() * 1024 * 1024)
                    budget = max(0, free_bytes - 20 * 1024 * 1024)
                    logger.warning(
                        "Full zipball for %s@%s exceeded storage; falling back to filtered download (budget %.1f MB).",
                        repo.full_name,
                        task.short_sha,
                        budget / (1024 * 1024),
                    )
                    _, skipped = await self._github.download_filtered_zip(
                        repo.owner,
                        repo.name,
                        task.sha,
                        zip_path,
                        max_total_bytes=budget,
                    )
                    skipped_large_count = len(skipped)

            prepared = await self._archiver.prepare_archive(
                zip_path,
                filename,
                split_enabled=repo.archive_settings.split_enabled,
                split_size_mb=repo.archive_settings.split_size_mb,
            )
            telegraph_url = commit.telegraph_url
            if (
                not telegraph_url
                and settings.telegraph_enabled
                and repo.archive_settings.publish_telegraph
            ):
                telegraph_url = await self._telegraph.publish_commit(commit)
                if telegraph_url:
                    commit.telegraph_url = telegraph_url
                    await self._store.save_commit(commit)
                    if self._telegraph.access_token and settings.telegraph_access_token != self._telegraph.access_token:
                        settings.telegraph_access_token = self._telegraph.access_token
                        await self._store.save_settings(settings)

            caption = format_archive_caption(
                commit=commit,
                filename=prepared.filename,
                file_size_bytes=prepared.total_size_bytes,
                sha256=prepared.sha256_checksum,
                telegraph_url=telegraph_url,
                custom_template=repo.archive_settings.caption_template,
            )
            if skipped_large_count:
                caption = (
                    f"{caption}\n⚠️ <i>Skipped {skipped_large_count} oversized file(s) to fit available storage.</i>"
                )[:1024]

            runtime.active_tasks[task_id] = f"Uploading {prepared.filename}"
            await self._store.update_task_fields(
                task_id,
                {
                    "status": TaskStatus.UPLOADING.value,
                    "archive_filename": prepared.filename,
                    "file_size_bytes": prepared.total_size_bytes,
                    "sha256_checksum": prepared.sha256_checksum,
                    "part_count": prepared.part_count,
                    "telegraph_url": telegraph_url,
                },
            )

            sent_messages: dict[str, list[int]] = {str(cid): [] for cid in valid_chat_ids}
            loop = asyncio.get_running_loop()

            for idx, part_path in enumerate(prepared.upload_paths, start=1):
                part_caption = (
                    caption
                    if prepared.part_count == 1
                    else f"{caption}\n\nPart {idx}/{prepared.part_count}"
                )
                relay_key = f"{task_id}_{idx}_{secrets.token_hex(4)}"
                fut = loop.create_future()
                self._relay_futures[relay_key] = fut
                bot_msg = None
                try:
                    # 1. User account uploads the file once to the bot's PM
                    await self._send_document_with_floodwait(
                        runtime.client,
                        chat_id=self._bot_username,
                        file_path=str(part_path),
                        file_name=part_path.name,
                        caption=f"__RELAY__:{relay_key}",
                        disable_notification=True,
                    )
                    bot_msg = await asyncio.wait_for(fut, timeout=90)
                    if not getattr(bot_msg, "document", None):
                        raise RuntimeError("Relayed message did not contain a document.")

                    file_id = bot_msg.document.file_id
                    # 2. Bot forwards/sends via file_id to each destination chat without downloading
                    for chat_id in valid_chat_ids:
                        dest_msg = await self._send_document_with_floodwait(
                            self._bot_client,
                            chat_id=chat_id,
                            file_path=file_id,
                            file_name=part_path.name,
                            caption=part_caption[:1024],
                            disable_notification=not repo.archive_settings.notify_on_upload,
                        )
                        if dest_msg:
                            sent_messages[str(chat_id)].append(dest_msg.id)
                finally:
                    self._relay_futures.pop(relay_key, None)
                    if bot_msg is not None:
                        try:
                            await bot_msg.delete()
                        except Exception:
                            pass

            if prepared.part_count > 1:
                script_path = self._archiver.create_merge_script(
                    task_id=task_id,
                    filename=prepared.filename,
                    part_count=prepared.part_count,
                    expected_sha256=prepared.sha256_checksum,
                )
                script_caption = (
                    f"<b>Merge Script for</b> <code>{prepared.filename}</code>\n"
                    f"Download all {prepared.part_count} parts into the same folder and run:\n"
                    f"<code>python {script_path.name}</code>"
                )
                for chat_id in valid_chat_ids:
                    script_msg = await self._send_document_with_floodwait(
                        self._bot_client,
                        chat_id=chat_id,
                        file_path=str(script_path),
                        file_name=script_path.name,
                        caption=script_caption[:1024],
                        disable_notification=not repo.archive_settings.notify_on_upload,
                    )
                    if script_msg:
                        sent_messages[str(chat_id)].append(script_msg.id)

            await self._store.update_task_fields(
                task_id,
                {
                    "status": TaskStatus.COMPLETED.value,
                    "completed_at": utc_now(),
                    "last_error": None,
                },
            )
            await self._store.increment_account_stats(
                account.account_id,
                successful=1,
                uploaded_bytes=prepared.total_size_bytes,
            )
            record = ArchiveRecord(
                archive_id=f"arc_{secrets.token_hex(5)}",
                task_id=task_id,
                repo_id=repo.repo_id,
                repo_full_name=repo.full_name,
                branch=task.branch,
                sha=task.sha,
                short_sha=task.short_sha,
                commit_title=commit.title,
                commit_url=commit.commit_url,
                telegraph_url=telegraph_url,
                account_id=account.account_id,
                account_display_name=account.display_name,
                archive_filename=prepared.filename,
                file_size_bytes=prepared.total_size_bytes,
                sha256_checksum=prepared.sha256_checksum,
                part_count=prepared.part_count,
                telegram_messages=sent_messages,
            )
            await self._store.create_archive_record(record)
            logger.info(
                "Uploaded archive %s (%s) via %s.",
                prepared.filename,
                task.short_sha,
                account.account_id,
            )

        except (AuthKeyUnregistered, SessionExpired, SessionRevoked, UserDeactivated, Unauthorized) as exc:
            await self._store.increment_account_stats(account.account_id, failed=1)
            await self._store.update_task_fields(
                task_id,
                {"status": TaskStatus.PENDING.value, "last_error": f"Account session invalid: {exc}"},
            )
            await self._stop_account_runtime(account.account_id)
            await self._mark_reauth_required(account, str(exc))

        except (InsufficientStorageError, ArchiveValidationError) as exc:
            err_msg = f"Storage/Archive error: {exc}"
            await self._fail_task(account.account_id, task_id, err_msg)
            await self.notify_all_admins(
                f"⚠️ <b>Archive Failed (Insufficient Storage / Invalid Archive)</b>\n\n"
                f"• <b>Repository:</b> {html.escape(repo.full_name)} (<code>{html.escape(task.short_sha)}</code>)\n"
                f"• <b>Error:</b> {html.escape(str(exc))}\n"
                f"• <b>Cleanup:</b> All temporary files have been removed."
            )

        except (ChatWriteForbidden, ChatAdminRequired, RightForbidden, UserBannedInChannel) as exc:
            msg = format_permission_fallback_html(
                ", ".join(str(c) for c in task.destination_chat_ids),
                f"Telegram denied posting ({type(exc).__name__}).",
                repo_name=repo.full_name,
                bot_username=self._bot_username,
            )
            await self._fail_task(account.account_id, task_id, f"Missing bot chat permissions: {exc}")
            await self._notify_repo_owner_and_admins(repo.added_by_admin_id, msg)

        except PermissionError as exc:
            msg = format_permission_fallback_html(
                ", ".join(str(c) for c in task.destination_chat_ids),
                str(exc),
                repo_name=repo.full_name,
                bot_username=self._bot_username,
            )
            await self._fail_task(account.account_id, task_id, str(exc))
            await self._notify_repo_owner_and_admins(repo.added_by_admin_id, msg)

        except (ConnectionError, TimeoutError, OSError) as exc:
            if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
                err_msg = "Insufficient disk space during processing; all temporary files cleaned up."
                await self._fail_task(account.account_id, task_id, err_msg)
                await self.notify_all_admins(
                    f"⚠️ <b>Archive Failed (Disk Full)</b>\n\n"
                    f"• <b>Repository:</b> {html.escape(repo.full_name)} (<code>{html.escape(task.short_sha)}</code>)\n"
                    f"• <b>Cleanup:</b> All temporary files have been removed."
                )
                return
            # Optional authorized fallback account for ordinary connection failures ONLY
            settings = await self._store.get_settings()
            fallback_id = settings.fallback_account_id
            fallback_acc = (
                await self._store.get_account(fallback_id)
                if fallback_id and fallback_id != account.account_id and not task.used_fallback_account
                else None
            )
            if fallback_acc and fallback_acc.status == AccountStatus.ACTIVE:
                logger.warning(
                    "Connection failure on %s for task %s (%s); routing to fallback account %s.",
                    account.account_id,
                    task_id,
                    exc,
                    fallback_id,
                )
                await self._store.update_task_fields(
                    task_id,
                    {
                        "status": TaskStatus.PENDING.value,
                        "account_id": fallback_id,
                        "used_fallback_account": True,
                        "last_error": f"Fallback triggered: {exc}",
                    },
                )
                updated_task = await self._store.get_task(task_id)
                if updated_task:
                    await self.enqueue_task(updated_task)
            else:
                await self._fail_task(account.account_id, task_id, str(exc))

        except Exception as exc:
            await self._fail_task(account.account_id, task_id, str(exc))
        finally:
            await self._archiver.cleanup_task_dir(task_id)
            gc.collect()

    async def _fail_task(self, account_id: str, task_id: str, error: str) -> None:
        logger.error("Task %s failed on %s: %s", task_id, account_id, error)
        await self._store.increment_account_stats(account_id, failed=1)
        await self._store.update_task_fields(
            task_id,
            {"status": TaskStatus.FAILED.value, "last_error": error[:500]},
        )

    @staticmethod
    async def _send_document_with_floodwait(
        client: Client,
        *,
        chat_id: int,
        file_path: str,
        file_name: str,
        caption: str,
        disable_notification: bool,
    ):
        for attempt in range(3):
            try:
                return await client.send_document(
                    chat_id=chat_id,
                    document=file_path,
                    file_name=file_name,
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                    force_document=True,
                    disable_notification=disable_notification,
                )
            except FloodWait as exc:
                wait_seconds = min(int(exc.value) + 1, 300)
                logger.warning("FloodWait %ds on send_document; sleeping.", wait_seconds)
                await asyncio.sleep(wait_seconds)
                if attempt == 2:
                    raise
        return None

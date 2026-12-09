"""Application entrypoint wiring FastAPI, MongoDB, Kurigram bot, account workers, and GitHub monitor."""

from __future__ import annotations

import asyncio
import gc
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Optional

from pyrogram import Client
from pyrogram.errors import AuthKeyUnregistered, FloodWait, SessionExpired, SessionRevoked

from app.bot.bot_app import create_bot_client
from app.bot.context import BotContext
from app.config import load_settings
from app.db.mongo import MongoStore
from app.logging_config import setup_logging
from app.security.crypto import CryptoService
from app.services.account_manager import AccountManager
from app.services.archiver import ArchiverService
from app.services.github_client import GitHubClient, build_token_slots
from app.services.health_service import HealthService
from app.services.monitor_service import MonitorService
from app.services.telegraph_service import TelegraphService
from app.web.server import create_web_app

logger = logging.getLogger(__name__)


def build_application():
    settings = load_settings()
    setup_logging(
        level=settings.log_level,
        extra_secrets=[settings.bot_token, settings.encryption_key, settings.github_token or ""],
    )

    store = MongoStore(settings.mongodb_uri, settings.mongodb_db_name)
    crypto = CryptoService(settings.encryption_key)
    github = GitHubClient(token=settings.github_token)
    archiver = ArchiverService(settings.temp_dir)
    telegraph = TelegraphService()
    health = HealthService(settings.temp_dir)

    account_manager = AccountManager(
        api_id=settings.telegram_api_id,
        api_hash=settings.telegram_api_hash,
        store=store,
        crypto=crypto,
        github=github,
        archiver=archiver,
        telegraph=telegraph,
    )
    monitor = MonitorService(
        store=store,
        github=github,
        account_manager=account_manager,
    )
    ctx = BotContext(
        settings=settings,
        store=store,
        crypto=crypto,
        github=github,
        account_manager=account_manager,
        monitor=monitor,
        health=health,
    )
    bot: Optional[Client] = None

    @asynccontextmanager
    async def lifespan(_app):
        nonlocal bot
        logger.info("HTTP server starting; launching background services...")
        stop_supervisor = False
        services_started = False
        db_connected = False
        last_gh_check: Optional[datetime] = None
        last_storage_check: Optional[datetime] = None
        last_auth_cleanup: Optional[datetime] = None

        async def _handle_invalid_github_token(token_id: str, reason: str) -> None:
            logger.warning("Removing invalid/expired GitHub token %s: %s", token_id, reason)
            try:
                app_settings = await store.get_settings()
                changed = False
                if token_id == "legacy" and app_settings.encrypted_github_token is not None:
                    app_settings.encrypted_github_token = None
                    changed = True
                before_len = len(app_settings.encrypted_github_tokens)
                app_settings.encrypted_github_tokens = [
                    e for e in app_settings.encrypted_github_tokens if e.get("token_id") != token_id
                ]
                if len(app_settings.encrypted_github_tokens) != before_len:
                    changed = True
                if changed:
                    await store.save_settings(app_settings)
                slots = build_token_slots(
                    encrypted_tokens=app_settings.encrypted_github_tokens,
                    legacy_encrypted_token=app_settings.encrypted_github_token,
                    env_token=settings.github_token if token_id != "env" else None,
                    decrypt_fn=crypto.decrypt,
                )
                github.set_tokens(slots)
                await account_manager.notify_all_admins(
                    f"⚠️ <b>GitHub API Token Expired / Invalid</b>\n\n"
                    f"• <b>Token ID:</b> <code>{token_id}</code>\n"
                    f"• <b>Reason:</b> {reason}\n"
                    f"• <b>Action:</b> Removed from database. Use /githubtokens to manage tokens."
                )
            except Exception as exc:
                logger.warning("Failed handling invalid GitHub token: %s", exc)

        github.set_token_invalid_callback(_handle_invalid_github_token)

        async def _bootstrap_and_supervise() -> None:
            nonlocal bot, services_started, db_connected, last_gh_check, last_storage_check, last_auth_cleanup
            backoff = 2
            while not stop_supervisor and not services_started:
                try:
                    if not db_connected:
                        await store.connect()
                        db_connected = True

                    app_settings = await store.get_settings(settings.parsed_initial_admin_ids())
                    if app_settings.encrypted_github_token:
                        try:
                            github.set_token(crypto.decrypt(app_settings.encrypted_github_token))
                        except Exception as exc:
                            logger.warning("Failed to decrypt stored GitHub token: %s", exc)
                    if app_settings.telegraph_access_token:
                        telegraph._access_token = app_settings.telegraph_access_token

                    bot_session: Optional[str] = None
                    if app_settings.encrypted_bot_session_string:
                        try:
                            bot_session = crypto.decrypt(app_settings.encrypted_bot_session_string)
                        except Exception as exc:
                            logger.warning("Failed to decrypt stored bot session: %s", exc)

                    if bot is None:
                        bot = create_bot_client(ctx, session_string=bot_session)

                    await github.start()
                    slots = build_token_slots(
                        encrypted_tokens=app_settings.encrypted_github_tokens,
                        legacy_encrypted_token=app_settings.encrypted_github_token,
                        env_token=settings.github_token,
                        decrypt_fn=crypto.decrypt,
                    )
                    valid_slots = []
                    for slot in slots:
                        ok, detail, exp_at = await github.validate_token(slot.token)
                        if ok:
                            slot.expires_at = exp_at
                            valid_slots.append(slot)
                        else:
                            await _handle_invalid_github_token(slot.token_id, detail)
                    github.set_tokens(valid_slots)
                    if app_settings.encrypted_provider_tokens:
                        dec_prov: dict[str, str] = {}
                        for prov_name, enc_tok in app_settings.encrypted_provider_tokens.items():
                            try:
                                dec_prov[prov_name] = crypto.decrypt(enc_tok)
                            except Exception:
                                pass
                        github.set_provider_tokens(dec_prov)
                    try:
                        await bot.start()
                    except (AuthKeyUnregistered, SessionExpired, SessionRevoked) as exc:
                        if bot_session is not None:
                            logger.warning("Stored bot session invalid (%s); re-authorizing with bot token.", exc)
                            app_settings.encrypted_bot_session_string = None
                            await store.save_settings(app_settings)
                            bot = create_bot_client(ctx, session_string=None)
                            await bot.start()
                        else:
                            raise

                    if not app_settings.encrypted_bot_session_string:
                        try:
                            exported = await bot.export_session_string()
                            app_settings.encrypted_bot_session_string = crypto.encrypt(exported)
                            await store.save_settings(app_settings)
                            logger.info("Persisted encrypted bot session string to MongoDB.")
                        except Exception as exc:
                            logger.warning("Could not persist bot session string: %s", exc)

                    bot_me = await bot.get_me()
                    if bot_me and bot_me.username:
                        account_manager.set_bot_relay(bot, bot_me.username)
                        logger.info("Configured user-to-bot file relay via @%s.", bot_me.username)

                    await account_manager.start_all()
                    await monitor.start()
                    services_started = True
                    gc.collect()
                    logger.info("All background services started successfully.")
                except asyncio.CancelledError:
                    return
                except FloodWait as exc:
                    wait_sec = int(exc.value) + 2
                    logger.warning(
                        "Telegram FloodWait on bot startup (%ds); sleeping %ds before retrying...",
                        exc.value,
                        wait_sec,
                    )
                    if bot is not None:
                        try:
                            await bot.stop()
                        except Exception:
                            pass
                    await asyncio.sleep(wait_sec)
                except Exception as exc:
                    logger.exception(
                        "Startup failed (%s); retrying in %ds...", exc, backoff
                    )
                    if bot is not None:
                        try:
                            await bot.stop()
                        except Exception:
                            pass
                    await asyncio.sleep(backoff)
                    backoff = min(backoff * 2, 30)

            while not stop_supervisor:
                await asyncio.sleep(15)
                if stop_supervisor:
                    break
                try:
                    if bot is not None and not getattr(bot, "is_connected", True):
                        logger.warning("Management bot disconnected; reconnecting...")
                        try:
                            await bot.start()
                        except FloodWait as exc:
                            wait_sec = int(exc.value) + 2
                            logger.warning("FloodWait on bot reconnect; sleeping %ds.", wait_sec)
                            await asyncio.sleep(wait_sec)
                        except Exception as exc:
                            logger.error("Bot reconnect failed: %s", exc)
                    if monitor._loop_task is None or monitor._loop_task.done():
                        logger.warning("MonitorService loop stopped unexpectedly; restarting...")
                        await monitor.start()
                    await account_manager.ensure_workers_healthy()
                    now_utc = datetime.now(timezone.utc)
                    if last_auth_cleanup is None or (now_utc - last_auth_cleanup).total_seconds() >= 60:
                        last_auth_cleanup = now_utc
                        try:
                            await account_manager.cleanup_stale_auth_sessions()
                        except Exception as exc:
                            logger.debug("Auth session cleanup check failed: %s", exc)
                    if last_storage_check is None or (now_utc - last_storage_check).total_seconds() >= 300:
                        last_storage_check = now_utc
                        try:
                            s = await store.get_settings()
                            await store.ensure_storage_headroom(float(s.max_mongo_storage_mb))
                        except Exception as exc:
                            logger.warning("MongoDB storage check failed: %s", exc)
                    slots = github.get_token_slots()
                    if slots and (
                        any(s.expires_at and s.expires_at <= now_utc for s in slots)
                        or last_gh_check is None
                        or (now_utc - last_gh_check).total_seconds() >= 300
                    ):
                        last_gh_check = now_utc
                        for slot in slots:
                            ok, detail, exp_at = await github.validate_token(slot.token)
                            if ok:
                                slot.expires_at = exp_at
                            else:
                                await _handle_invalid_github_token(slot.token_id, detail)
                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    logger.warning("Supervisor check error: %s", exc)

        supervisor_task = asyncio.create_task(_bootstrap_and_supervise(), name="service-supervisor")
        try:
            yield
        finally:
            logger.info("Shutting down services...")
            stop_supervisor = True
            supervisor_task.cancel()
            await asyncio.gather(supervisor_task, return_exceptions=True)
            for stop_fn in (monitor.stop, account_manager.stop_all, telegraph.close, github.close, store.close):
                try:
                    await stop_fn()
                except Exception as exc:
                    logger.warning("Error during shutdown (%s): %s", stop_fn.__name__, exc)
            if bot is not None:
                try:
                    await bot.stop()
                except Exception:
                    pass
            logger.info("Shutdown complete.")

    return create_web_app(
        store=store,
        account_manager=account_manager,
        health_service=health,
        github_client=github,
        bot_token=settings.bot_token,
        initial_admin_ids=settings.parsed_initial_admin_ids(),
        lifespan=lifespan,
    )


app = build_application()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "8000")),
    )

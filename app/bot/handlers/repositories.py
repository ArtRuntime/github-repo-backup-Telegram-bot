"""Repository management commands, inline callbacks, and /addrepo wizard."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import html
import secrets
from typing import Any, Optional

from pyrogram import Client, filters
from pyrogram.enums import ParseMode
from pyrogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    KeyboardButtonRequestChat,
    KeyboardButtonRequestUsers,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)

from app.bot.context import BotContext, resolve_telegram_user_target, safe_edit_or_reply
from app.bot.permissions import check_bot_chat_permissions, format_permission_fallback_html
from app.bot.formatters import e, format_repo_details
from app.bot.handlers.start_menu import add_github_token_to_pool, clear_github_token_pool
from app.bot.keyboards import back_to_menu_keyboard, confirm_keyboard, paginated_buttons
from app.models.account import AccountStatus
from app.models.repository import (
    ArchiveSettings,
    GitProvider,
    InitialSyncMode,
    RepositoryConfig,
    parse_repo_input,
)
from app.models.settings import WizardState
from app.services.github_client import GitHubError, GitHubNotFoundError


async def _get_owned_repo(
    ctx: BotContext, user_id: int | None, repo_id: str
) -> tuple[Optional[RepositoryConfig], Optional[str]]:
    repo = await ctx.store.get_repository(repo_id)
    if not repo:
        return None, "Repository not found."
    if not await ctx.can_access_repo(user_id, repo.added_by_admin_id):
        return None, "Access denied: this repository belongs to another user."
    return repo, None


def register_repository_handlers(bot: Client, ctx: BotContext) -> None:
    quick_timers: dict[int, asyncio.Task[None]] = {}

    def _cancel_quick_timer(user_id: int) -> None:
        task = quick_timers.pop(user_id, None)
        if task and not task.done():
            task.cancel()

    @bot.on_message(filters.command(["no", "cancel"]))
    async def cmd_no_cancel(_client: Client, message: Message) -> None:
        if not await ctx.is_authorized(message.from_user.id if message.from_user else None):
            return
        uid = message.from_user.id
        _cancel_quick_timer(uid)
        state = await ctx.store.get_wizard_state(uid)
        if not state:
            await safe_edit_or_reply(message, "No pending setup or confirmation to cancel.")
            return
        await ctx.store.clear_wizard_state(uid)
        await safe_edit_or_reply(
            message,
            "❌ Pending repository setup &amp; sync cancelled.",
            reply_markup=back_to_menu_keyboard("menu:repos:0"),
        )

    @bot.on_message(filters.command("addrepo"))
    async def cmd_addrepo(client: Client, message: Message) -> None:
        if not await ctx.is_authorized(message.from_user.id if message.from_user else None):
            return
        parts = message.text.split()
        if len(parts) == 1:
            await _start_addrepo_wizard(message, ctx, message.from_user.id, message.chat.id)
            return

        repo_input = parts[1].strip()
        explicit_chat_id: int | None = None
        if len(parts) >= 3:
            try:
                explicit_chat_id = int(parts[2].strip())
            except ValueError:
                await safe_edit_or_reply(
                    message,
                    "❌ Invalid chat ID. Usage: <code>/addrepo &lt;repo_url_or_owner/repo&gt; [chat_id]</code>",
                )
                return

        try:
            provider, host_url, owner, repo_name = parse_repo_input(repo_input)
            meta = await ctx.github.get_repository(
                owner, repo_name, provider=provider.value, host_url=host_url
            )
        except ValueError as exc:
            await safe_edit_or_reply(message, f"❌ {html.escape(str(exc))}")
            return
        except GitHubNotFoundError:
            await safe_edit_or_reply(
                message, "❌ Repository not found or is private. Provide a valid public repository."
            )
            return
        except GitHubError as exc:
            await safe_edit_or_reply(message, f"❌ Git API error: {html.escape(str(exc))}")
            return

        uid = message.from_user.id
        existing = await ctx.store.get_repository_by_github_id(meta["id"], owner_id=uid)
        if existing:
            await safe_edit_or_reply(
                message,
                f"⚠️ This repository is already monitored as <code>{existing.repo_id}</code>.",
                reply_markup=back_to_menu_keyboard(f"repo:view:{existing.repo_id}"),
            )
            return

        app_settings = await ctx.store.get_settings()
        default_branch = meta.get("default_branch") or "main"

        state = WizardState(
            user_id=uid,
            chat_id=message.chat.id,
            wizard_type="quick_addrepo",
            step="awaiting_quick_chat" if explicit_chat_id is None else "awaiting_yes_confirm",
            data={
                "provider": provider.value,
                "host_url": host_url,
                "github_repo_id": meta["id"],
                "owner": meta["owner"]["login"],
                "name": meta["name"],
                "full_name": meta["full_name"],
                "repo_url": meta["html_url"],
                "description": meta.get("description") or "",
                "default_branch": default_branch,
                "selected_branches": [default_branch],
                "assigned_account_id": None,
                "pending_chat_ids": [explicit_chat_id] if explicit_chat_id is not None else [],
                "destination_chat_ids": [explicit_chat_id] if explicit_chat_id is not None else [],
                "interval_seconds": app_settings.default_monitoring_interval_seconds,
                "initial_sync_mode": InitialSyncMode.LATEST.value,
                "initial_sync_value": None,
                "publish_telegraph": app_settings.telegraph_enabled,
                "notify_on_upload": True,
            },
        )

        if explicit_chat_id is not None:
            await _proceed_quick_addrepo_chats(message, client, ctx, state, [explicit_chat_id], uid, quick_timers)
            return

        await ctx.store.save_wizard_state(state)
        picker_owner = None if await ctx.is_admin(uid) else uid
        kb = await _build_quick_chat_picker_kb(client, ctx, message.chat.id, owner_id=picker_owner)
        await safe_edit_or_reply(
            message,
            f"{e(':speech_balloon:')} <b>Select Destination Chat for {html.escape(meta['full_name'])}</b>\n\n"
            f"• <b>Provider:</b> {html.escape(provider.value.title())}\n"
            f"• <b>Branch:</b> <code>{html.escape(default_branch)}</code>\n\n"
            "Tap a previously used chat above, pick a <b>Group / Channel / User</b> from the keyboard below, or type a numeric chat ID:",
            reply_markup=kb,
        )
        await client.send_message(
            chat_id=message.chat.id,
            text="👇 Select a Group, Channel, or User from the list below:",
            reply_markup=_chat_picker_reply_kb(),
        )

    @bot.on_message(filters.command("repos"))
    async def cmd_repos(_client: Client, message: Message) -> None:
        if not await ctx.is_authorized(message.from_user.id if message.from_user else None):
            return
        await _send_repos_list(message, ctx, page=0, user_id=message.from_user.id)

    @bot.on_message(filters.command("repoinfo"))
    async def cmd_repoinfo(_client: Client, message: Message) -> None:
        if not await ctx.is_authorized(message.from_user.id if message.from_user else None):
            return
        parts = message.text.split(maxsplit=1)
        if len(parts) < 2:
            await safe_edit_or_reply(message, "Usage: <code>/repoinfo &lt;repo_id&gt;</code>")
            return
        await _send_repo_detail(message, ctx, parts[1].strip(), user_id=message.from_user.id)

    @bot.on_message(filters.command("pauserepo"))
    async def cmd_pauserepo(_client: Client, message: Message) -> None:
        if not await ctx.is_authorized(message.from_user.id if message.from_user else None):
            return
        parts = message.text.split(maxsplit=1)
        if len(parts) < 2:
            await safe_edit_or_reply(message, "Usage: <code>/pauserepo &lt;repo_id&gt;</code>")
            return
        repo, err = await _get_owned_repo(ctx, message.from_user.id, parts[1].strip())
        if not repo:
            await safe_edit_or_reply(message, f"❌ {html.escape(err or 'Repository not found.')}")
            return
        repo.enabled = False
        await ctx.store.save_repository(repo)
        await safe_edit_or_reply(message, f"{e(':pause_button:')} Paused <b>{html.escape(repo.full_name)}</b>.")

    @bot.on_message(filters.command("resumerepo"))
    async def cmd_resumerepo(_client: Client, message: Message) -> None:
        if not await ctx.is_authorized(message.from_user.id if message.from_user else None):
            return
        parts = message.text.split(maxsplit=1)
        if len(parts) < 2:
            await safe_edit_or_reply(message, "Usage: <code>/resumerepo &lt;repo_id&gt;</code>")
            return
        repo, err = await _get_owned_repo(ctx, message.from_user.id, parts[1].strip())
        if not repo:
            await safe_edit_or_reply(message, f"❌ {html.escape(err or 'Repository not found.')}")
            return
        repo.enabled = True
        repo.unavailable_reason = None
        await ctx.store.save_repository(repo)
        await safe_edit_or_reply(message, f"{e(':play_button:')} Resumed <b>{html.escape(repo.full_name)}</b>.")

    @bot.on_message(filters.command("removerepo"))
    async def cmd_removerepo(_client: Client, message: Message) -> None:
        if not await ctx.is_authorized(message.from_user.id if message.from_user else None):
            return
        parts = message.text.split(maxsplit=1)
        if len(parts) < 2:
            await safe_edit_or_reply(message, "Usage: <code>/removerepo &lt;repo_id&gt;</code>")
            return
        repo, err = await _get_owned_repo(ctx, message.from_user.id, parts[1].strip())
        if not repo:
            await safe_edit_or_reply(message, f"❌ {html.escape(err or 'Repository not found.')}")
            return
        await safe_edit_or_reply(
            message,
            f"{e(':warning:')} Remove repository <b>{html.escape(repo.full_name)}</b>?",
            reply_markup=confirm_keyboard(f"repo:remove_confirm:{repo.repo_id}", f"repo:view:{repo.repo_id}"),
        )

    @bot.on_message(filters.command("editrepo"))
    async def cmd_editrepo(_client: Client, message: Message) -> None:
        if not await ctx.is_authorized(message.from_user.id if message.from_user else None):
            return
        parts = message.text.split(maxsplit=1)
        if len(parts) < 2:
            await safe_edit_or_reply(message, "Usage: <code>/editrepo &lt;repo_id&gt;</code>")
            return
        await _send_repo_edit_menu(message, ctx, parts[1].strip(), user_id=message.from_user.id)

    @bot.on_message(filters.command("setbranch"))
    async def cmd_setbranch(_client: Client, message: Message) -> None:
        if not await ctx.is_authorized(message.from_user.id if message.from_user else None):
            return
        parts = message.text.split(maxsplit=2)
        if len(parts) < 3:
            await safe_edit_or_reply(message, "Usage: <code>/setbranch &lt;repo_id&gt; &lt;branch1,branch2&gt;</code>")
            return
        repo, err = await _get_owned_repo(ctx, message.from_user.id, parts[1].strip())
        if not repo:
            await safe_edit_or_reply(message, f"❌ {html.escape(err or 'Repository not found.')}")
            return
        branches = [b.strip() for b in parts[2].split(",") if b.strip()]
        if not branches:
            await safe_edit_or_reply(message, "Provide at least one branch name.")
            return
        repo.monitored_branches = list(dict.fromkeys(branches))
        await ctx.store.save_repository(repo)
        await safe_edit_or_reply(message, f"✅ Updated branches for <b>{html.escape(repo.full_name)}</b>.")

    @bot.on_message(filters.command("setinterval"))
    async def cmd_setinterval(_client: Client, message: Message) -> None:
        if not await ctx.is_authorized(message.from_user.id if message.from_user else None):
            return
        parts = message.text.split()
        if len(parts) < 3:
            await safe_edit_or_reply(message, "Usage: <code>/setinterval &lt;repo_id&gt; &lt;seconds&gt;</code>")
            return
        repo, err = await _get_owned_repo(ctx, message.from_user.id, parts[1].strip())
        if not repo:
            await safe_edit_or_reply(message, f"❌ {html.escape(err or 'Repository not found.')}")
            return
        try:
            sec = int(parts[2])
            if not (15 <= sec <= 86400):
                raise ValueError
        except ValueError:
            await safe_edit_or_reply(message, "Interval must be between 15 and 86400 seconds.")
            return
        repo.monitoring_interval_seconds = sec
        await ctx.store.save_repository(repo)
        await safe_edit_or_reply(message, f"✅ Interval set to {sec}s for <b>{html.escape(repo.full_name)}</b>.")

    @bot.on_message(filters.command("setchat"))
    async def cmd_setchat(client: Client, message: Message) -> None:
        if not await ctx.is_authorized(message.from_user.id if message.from_user else None):
            return
        parts = message.text.split(maxsplit=2)
        if len(parts) < 3:
            await safe_edit_or_reply(message, "Usage: <code>/setchat &lt;repo_id&gt; &lt;chat_id1,chat_id2&gt;</code>")
            return
        repo, err = await _get_owned_repo(ctx, message.from_user.id, parts[1].strip())
        if not repo:
            await safe_edit_or_reply(message, f"❌ {html.escape(err or 'Repository not found.')}")
            return
        try:
            chat_ids = [int(c.strip()) for c in parts[2].split(",") if c.strip()]
        except ValueError:
            await safe_edit_or_reply(message, "Chat IDs must be numeric integers (e.g., -1001234567890).")
            return
        if not chat_ids:
            await safe_edit_or_reply(message, "Provide at least one chat ID.")
            return
        validated: list[int] = []
        unique_chats = list(dict.fromkeys(chat_ids))
        bot_uname = getattr(getattr(client, "me", None), "username", None)
        for cid in unique_chats:
            ok, reason = await check_bot_chat_permissions(client, cid)
            if not ok:
                await ctx.store.save_wizard_state(
                    WizardState(
                        user_id=message.from_user.id,
                        chat_id=message.chat.id,
                        wizard_type="setchat",
                        step="retry_permission",
                        data={"repo_id": repo.repo_id, "pending_chat_ids": unique_chats},
                    )
                )
                await safe_edit_or_reply(
                    message,
                    format_permission_fallback_html(cid, reason, bot_username=bot_uname),
                    reply_markup=InlineKeyboardMarkup(
                        [
                            [
                                InlineKeyboardButton(
                                    f"{e(':arrows_counterclockwise:')} Retry",
                                    callback_data=f"repo:retry_setchat:{repo.repo_id}",
                                ),
                                InlineKeyboardButton(
                                    f"{e(':cross_mark:')} Cancel",
                                    callback_data=f"repo:view:{repo.repo_id}",
                                ),
                            ]
                        ]
                    ),
                )
                return
            validated.append(cid)
        repo.destination_chat_ids = validated
        await ctx.store.save_repository(repo)
        await safe_edit_or_reply(message, f"✅ Updated destination chats for <b>{html.escape(repo.full_name)}</b>.")

    @bot.on_message(filters.command("setrepoaccount"))
    async def cmd_setrepoaccount(_client: Client, message: Message) -> None:
        if not await ctx.is_authorized(message.from_user.id if message.from_user else None):
            return
        parts = message.text.split()
        if len(parts) < 3:
            await safe_edit_or_reply(message, "Usage: <code>/setrepoaccount &lt;repo_id&gt; &lt;account_id&gt;</code>")
            return
        repo, err = await _get_owned_repo(ctx, message.from_user.id, parts[1].strip())
        acc = await ctx.store.get_account(parts[2].strip())
        if not repo or not acc:
            await safe_edit_or_reply(message, f"❌ {html.escape(err or 'Repository or account not found.')}")
            return
        if not await ctx.can_manage_account(message.from_user.id, acc.added_by_admin_id):
            await safe_edit_or_reply(message, "❌ You can only assign Telegram accounts added by you.")
            return
        repo.assigned_account_id = acc.account_id
        await ctx.store.save_repository(repo)
        await safe_edit_or_reply(
            message,
            f"✅ Assigned account <code>{acc.account_id}</code> to <b>{html.escape(repo.full_name)}</b>.",
        )

    @bot.on_callback_query(filters.regex(r"^menu:repos:(\d+)$"))
    async def cb_repos_list(_client: Client, query: CallbackQuery) -> None:
        if not await ctx.is_authorized(query.from_user.id):
            await query.answer("Unauthorized", show_alert=True)
            return
        page = int(query.data.split(":")[2])
        await query.answer()
        await _send_repos_list(query, ctx, page=page, user_id=query.from_user.id)

    @bot.on_callback_query(filters.regex(r"^repo:(.+)$"))
    async def cb_repo_action(client: Client, query: CallbackQuery) -> None:
        if not await ctx.is_authorized(query.from_user.id):
            await query.answer("Unauthorized", show_alert=True)
            return
        uid = query.from_user.id
        parts = query.data.split(":")
        action = parts[1]
        repo_id = parts[2] if len(parts) > 2 else ""
        repo = await ctx.store.get_repository(repo_id)

        if not repo and action != "remove_confirm":
            await query.answer("Repository not found.", show_alert=True)
            return
        if repo and not await ctx.can_access_repo(uid, repo.added_by_admin_id):
            await query.answer("Access denied: this repository belongs to another user.", show_alert=True)
            return

        if action == "view":
            await query.answer()
            await _send_repo_detail(query, ctx, repo_id)
        elif action == "toggle" and repo:
            repo.enabled = not repo.enabled
            if repo.enabled:
                repo.unavailable_reason = None
            await ctx.store.save_repository(repo)
            await query.answer("Enabled" if repo.enabled else "Paused")
            await _send_repo_detail(query, ctx, repo_id)
        elif action == "sync" and repo:
            await query.answer("Checking for new commits...")
            queued = await ctx.monitor.sync_repository(repo_id)
            await safe_edit_or_reply(
                query,
                f"{e(':arrows_counterclockwise:')} Synced <b>{html.escape(repo.full_name)}</b>: "
                f"{queued} new commit(s) queued.",
                reply_markup=back_to_menu_keyboard(f"repo:view:{repo_id}"),
            )
        elif action == "upload_latest" and repo:
            if not repo.destination_chat_ids:
                await query.answer("No destination chats configured for this repository.", show_alert=True)
                return
            await query.answer("Queuing latest commit upload...")
            await safe_edit_or_reply(
                query,
                f"{e(':hourglass_not_done:')} Fetching latest commit for <b>{html.escape(repo.full_name)}</b> "
                f"and queuing async upload...",
                reply_markup=back_to_menu_keyboard(f"repo:view:{repo_id}"),
            )

            async def _run_upload_latest() -> None:
                try:
                    queued = await ctx.monitor.upload_latest_commits(repo_id)
                    if queued > 0:
                        msg = (
                            f"{e(':outbox_tray:')} Queued <b>{queued}</b> latest commit upload(s) for "
                            f"<b>{html.escape(repo.full_name)}</b>.\n"
                            f"Downloads and Telegram uploads are running asynchronously in the background."
                        )
                    else:
                        msg = (
                            f"{e(':warning:')} No latest commit could be queued for "
                            f"<b>{html.escape(repo.full_name)}</b> (branch empty, filtered, or repo unavailable)."
                        )
                except Exception as exc:
                    msg = (
                        f"{e(':cross_mark:')} Failed to queue latest commit for "
                        f"<b>{html.escape(repo.full_name)}</b>: <code>{html.escape(str(exc))}</code>"
                    )
                try:
                    await safe_edit_or_reply(
                        query,
                        msg,
                        reply_markup=back_to_menu_keyboard(f"repo:view:{repo_id}"),
                    )
                except Exception:
                    pass

            asyncio.create_task(_run_upload_latest(), name=f"upload-latest-{repo_id}")
        elif action == "edit" and repo:
            await query.answer()
            await _send_repo_edit_menu(query, ctx, repo_id)
        elif action == "toggle_telegraph" and repo:
            repo.archive_settings.publish_telegraph = not repo.archive_settings.publish_telegraph
            await ctx.store.save_repository(repo)
            await query.answer("Telegraph toggled.")
            await _send_repo_edit_menu(query, ctx, repo_id)
        elif action == "toggle_notify" and repo:
            repo.archive_settings.notify_on_upload = not repo.archive_settings.notify_on_upload
            await ctx.store.save_repository(repo)
            await query.answer("Notifications toggled.")
            await _send_repo_edit_menu(query, ctx, repo_id)
        elif action == "cycle_interval" and repo:
            opts = [30, 60, 120, 300, 600, 1800]
            cur = repo.monitoring_interval_seconds
            repo.monitoring_interval_seconds = opts[(opts.index(cur) + 1) % len(opts)] if cur in opts else 60
            await ctx.store.save_repository(repo)
            await query.answer(f"Interval: {repo.monitoring_interval_seconds}s")
            await _send_repo_edit_menu(query, ctx, repo_id)
        elif action == "change_chat" and repo:
            await query.answer()
            state = WizardState(
                user_id=query.from_user.id,
                chat_id=query.message.chat.id,
                wizard_type="edit_repo_chat",
                step="awaiting_new_chat",
                data={"repo_id": repo_id},
            )
            await ctx.store.save_wizard_state(state)
            picker_owner = None if await ctx.is_admin(uid) else uid
            kb = await _build_quick_chat_picker_kb(
                client,
                ctx,
                query.message.chat.id,
                cb_prefix=f"repo:pick_chat:{repo_id}:",
                cancel_cb=f"repo:edit:{repo_id}",
                owner_id=picker_owner,
            )
            cur_chats = ", ".join(str(c) for c in repo.destination_chat_ids) or "None"
            await safe_edit_or_reply(
                query,
                f"{e(':speech_balloon:')} <b>Change Target Chat — {html.escape(repo.full_name)}</b>\n\n"
                f"• <b>Current:</b> <code>{html.escape(cur_chats)}</code>\n\n"
                "Tap a previously used chat above, pick a <b>Group / Channel / User</b> from the keyboard below, or type numeric chat ID(s) separated by commas:",
                reply_markup=kb,
            )
            await client.send_message(
                chat_id=query.message.chat.id,
                text="👇 Select a Group, Channel, or User from the list below:",
                reply_markup=_chat_picker_reply_kb(),
            )
        elif action == "pick_chat" and repo:
            try:
                cid = int(parts[3])
            except (IndexError, ValueError):
                await query.answer("Invalid chat ID.", show_alert=True)
                return
            await query.answer()
            await _apply_repo_chat_change(query, client, ctx, repo, [cid], query.from_user.id)
        elif action == "remove" and repo:
            await query.answer()
            await safe_edit_or_reply(
                query,
                f"{e(':warning:')} Remove <b>{html.escape(repo.full_name)}</b>?",
                reply_markup=confirm_keyboard(f"repo:remove_confirm:{repo_id}", f"repo:view:{repo_id}"),
            )
        elif action == "remove_confirm":
            if repo and not await ctx.can_access_repo(uid, repo.added_by_admin_id):
                await query.answer("Access denied.", show_alert=True)
                return
            await ctx.store.delete_repository(repo_id)
            await query.answer("Repository removed.")
            await _send_repos_list(query, ctx, page=0, user_id=uid)
        elif action == "retry_setchat" and repo:
            state = await ctx.store.get_wizard_state(query.from_user.id)
            if not state or state.wizard_type != "setchat" or state.data.get("repo_id") != repo_id:
                await query.answer("Retry session expired. Run /setchat again.", show_alert=True)
                return
            pending_chats = state.data.get("pending_chat_ids", [])
            bot_uname = getattr(getattr(client, "me", None), "username", None)
            validated: list[int] = []
            for cid in pending_chats:
                ok, reason = await check_bot_chat_permissions(client, cid)
                if not ok:
                    await query.answer("Still missing permissions — check instructions.", show_alert=True)
                    await safe_edit_or_reply(
                        query,
                        format_permission_fallback_html(cid, reason, bot_username=bot_uname),
                        reply_markup=InlineKeyboardMarkup(
                            [
                                [
                                    InlineKeyboardButton(
                                        f"{e(':arrows_counterclockwise:')} Retry",
                                        callback_data=f"repo:retry_setchat:{repo_id}",
                                    ),
                                    InlineKeyboardButton(
                                        f"{e(':cross_mark:')} Cancel",
                                        callback_data=f"repo:view:{repo_id}",
                                    ),
                                ]
                            ]
                        ),
                    )
                    return
                validated.append(cid)
            repo.destination_chat_ids = validated
            await ctx.store.save_repository(repo)
            await ctx.store.clear_wizard_state(query.from_user.id)
            await query.answer("Destination chats updated!")
            await safe_edit_or_reply(
                query,
                f"✅ Updated destination chats for <b>{html.escape(repo.full_name)}</b>.",
                reply_markup=back_to_menu_keyboard(f"repo:view:{repo_id}"),
            )

    # ------------------------------------------------------------------
    # Interactive /addrepo Wizard Callbacks
    # ------------------------------------------------------------------
    @bot.on_callback_query(filters.regex(r"^wizard:addrepo:(.+)$"))
    async def cb_addrepo_wizard(client: Client, query: CallbackQuery) -> None:
        if not await ctx.is_authorized(query.from_user.id):
            await query.answer("Unauthorized", show_alert=True)
            return
        user_id = query.from_user.id
        action = query.data.split(":", 2)[2]

        if action == "start":
            await query.answer()
            await _start_addrepo_wizard(query, ctx, user_id, query.message.chat.id)
            return
        if action == "cancel":
            _cancel_quick_timer(user_id)
            await ctx.store.clear_wizard_state(user_id)
            await query.answer("Wizard cancelled.")
            await safe_edit_or_reply(
                query,
                "Repository registration cancelled.",
                reply_markup=back_to_menu_keyboard("menu:repos:0"),
            )
            return

        state = await ctx.store.get_wizard_state(user_id)
        if not state or (
            state.wizard_type != "addrepo"
            and not (state.wizard_type == "quick_addrepo" and action in {"retry_chats", "quick_chat"})
        ):
            await query.answer("Wizard session expired. Start again with /addrepo.", show_alert=True)
            return

        if action == "quick_chat":
            try:
                cid = int(parts[3])
            except (IndexError, ValueError):
                await query.answer("Invalid chat ID.", show_alert=True)
                return
            await query.answer()
            await _proceed_quick_addrepo_chats(query, client, ctx, state, [cid], user_id, quick_timers)
            return

        if action == "retry_chats":
            pending_chats = state.data.get("pending_chat_ids", [])
            if not pending_chats:
                await query.answer("No chats to retry.", show_alert=True)
                return
            bot_uname = getattr(getattr(client, "me", None), "username", None)
            validated: list[int] = []
            for cid in pending_chats:
                ok, reason = await check_bot_chat_permissions(client, cid)
                if not ok:
                    await query.answer("Still missing permissions — grant access and click Retry.", show_alert=True)
                    await safe_edit_or_reply(
                        query,
                        format_permission_fallback_html(cid, reason, bot_username=bot_uname),
                        reply_markup=_retry_cancel_kb(),
                    )
                    return
                validated.append(cid)

            await query.answer("Permissions verified!")
            state.data["destination_chat_ids"] = validated
            if state.wizard_type == "quick_addrepo":
                await _proceed_quick_addrepo_chats(query, client, ctx, state, validated, user_id, quick_timers)
                return

            state.step = "select_interval"
            await ctx.store.save_wizard_state(state)
            await _render_interval_step(query)
            return

        await query.answer()
        if action.startswith("branch_idx:"):
            try:
                idx = int(action.split(":", 1)[1])
                avail = state.data.get("available_branches", [])
                branch = avail[idx]
            except (ValueError, IndexError):
                return
            selected: list[str] = state.data.get("selected_branches", [])
            if branch in selected:
                selected.remove(branch)
            else:
                selected.append(branch)
            state.data["selected_branches"] = selected
            await ctx.store.save_wizard_state(state)
            await _render_branch_step(query, state)

        elif action.startswith("branch_toggle:"):
            branch = action.split(":", 1)[1]
            selected = state.data.get("selected_branches", [])
            if branch in selected:
                selected.remove(branch)
            else:
                selected.append(branch)
            state.data["selected_branches"] = selected
            await ctx.store.save_wizard_state(state)
            await _render_branch_step(query, state)

        elif action == "branches_done":
            if not state.data.get("selected_branches"):
                state.data["selected_branches"] = [state.data["default_branch"]]
            state.data["assigned_account_id"] = None
            state.step = "enter_chats"
            await ctx.store.save_wizard_state(state)
            await safe_edit_or_reply(
                query,
                f"{e(':speech_balloon:')} <b>Destination Chats</b>\n\n"
                "Pick a <b>Group / Channel / User</b> from the keyboard below, or send one or more numeric chat IDs separated by commas\n"
                "(e.g., <code>-1001234567890</code> or <code>-100111,-100222</code>):",
                reply_markup=_wizard_cancel_kb("wizard:addrepo:back_to_branches"),
            )
            await client.send_message(
                chat_id=query.message.chat.id,
                text="👇 Select a Group, Channel, or User from the list below:",
                reply_markup=_chat_picker_reply_kb(),
            )

        elif action == "back_to_branches":
            state.step = "select_branches"
            await ctx.store.save_wizard_state(state)
            await _render_branch_step(query, state)

        elif action.startswith("account:"):
            acc_id = action.split(":", 1)[1]
            state.data["assigned_account_id"] = None if acc_id == "default" else acc_id
            state.step = "enter_chats"
            await ctx.store.save_wizard_state(state)
            await safe_edit_or_reply(
                query,
                f"{e(':speech_balloon:')} <b>Destination Chats</b>\n\n"
                "Pick a <b>Group / Channel / User</b> from the keyboard below, or send one or more numeric chat IDs separated by commas\n"
                "(e.g., <code>-1001234567890</code> or <code>-100111,-100222</code>):",
                reply_markup=_wizard_cancel_kb("wizard:addrepo:back_to_branches"),
            )
            await client.send_message(
                chat_id=query.message.chat.id,
                text="👇 Select a Group, Channel, or User from the list below:",
                reply_markup=_chat_picker_reply_kb(),
            )

        elif action.startswith("interval:"):
            sec = int(action.split(":", 1)[1])
            state.data["interval_seconds"] = sec
            state.step = "select_sync_mode"
            await ctx.store.save_wizard_state(state)
            await _render_sync_mode_step(query)

        elif action.startswith("sync_mode:"):
            mode = action.split(":", 1)[1]
            state.data["initial_sync_mode"] = mode
            if mode in (InitialSyncMode.LATEST.value, InitialSyncMode.FUTURE_ONLY.value):
                state.data["initial_sync_value"] = None
                state.step = "archive_options"
                await ctx.store.save_wizard_state(state)
                await _render_archive_options_step(query, state)
            else:
                state.step = "enter_sync_value"
                await ctx.store.save_wizard_state(state)
                prompt_map = {
                    InitialSyncMode.LAST_N.value: "Enter the number of recent commits to archive (e.g. <code>5</code>):",
                    InitialSyncMode.SINCE_SHA.value: "Enter the starting commit SHA:",
                    InitialSyncMode.SINCE_DATE.value: "Enter the starting date (ISO format, e.g. <code>2026-12-01</code>):",
                }
                await safe_edit_or_reply(
                    query,
                    f"{e(':hourglass_flowing_sand:')} <b>Initial Sync Parameter</b>\n\n{prompt_map[mode]}",
                    reply_markup=_wizard_cancel_kb(),
                )

        elif action == "toggle_telegraph":
            state.data["publish_telegraph"] = not state.data.get("publish_telegraph", True)
            await ctx.store.save_wizard_state(state)
            await _render_archive_options_step(query, state)

        elif action == "toggle_notify":
            state.data["notify_on_upload"] = not state.data.get("notify_on_upload", True)
            await ctx.store.save_wizard_state(state)
            await _render_archive_options_step(query, state)

        elif action == "to_summary":
            state.step = "summary"
            await ctx.store.save_wizard_state(state)
            await _render_summary_step(query, state)

        elif action == "confirm_save":
            await _finalize_addrepo(query, ctx, state, query.from_user.id)

    # ------------------------------------------------------------------
    # Shared Text Input Router for Active Wizards
    # ------------------------------------------------------------------
    @bot.on_message((filters.text | filters.chat_shared | filters.users_shared) & ~filters.command([]), group=1)
    async def handle_wizard_text(client: Client, message: Message) -> None:
        if not message.from_user or not await ctx.is_authorized(message.from_user.id):
            return
        if message.text and message.text.startswith("/"):
            return

        shared_ids: list[int] = []
        if getattr(message, "chat_shared", None) and getattr(message.chat_shared, "chat", None):
            shared_ids.append(int(message.chat_shared.chat.id))
        elif getattr(message, "users_shared", None) and getattr(message.users_shared, "users", None):
            shared_ids.extend(
                int(u.id) for u in message.users_shared.users if getattr(u, "id", None) is not None
            )

        if not message.text and not shared_ids:
            return

        state = await ctx.store.get_wizard_state(message.from_user.id)
        if not state:
            return

        if state.wizard_type == "access" and state.step in ("awaiting_allow_user_id", "awaiting_add_admin_id"):
            if not await ctx.is_admin(message.from_user.id):
                await ctx.store.clear_wizard_state(message.from_user.id)
                return
            raw_text = (message.text or "").strip()
            if not shared_ids and (raw_text.lower() == "cancel" or raw_text.upper() == "NO"):
                await ctx.store.clear_wizard_state(message.from_user.id)
                await client.send_message(
                    chat_id=message.chat.id,
                    text="❌ User access update cancelled.",
                    reply_markup=ReplyKeyboardRemove(),
                )
                return

            resolved_targets: list[tuple[int, str]] = []
            if getattr(message, "users_shared", None) and getattr(message.users_shared, "users", None):
                for u in message.users_shared.users:
                    if getattr(u, "id", None) is None:
                        continue
                    uname = f"@{u.username}" if getattr(u, "username", None) else (
                        getattr(u, "first_name", None) or str(u.id)
                    )
                    resolved_targets.append((int(u.id), uname))
                try:
                    await client.send_message(
                        chat_id=message.chat.id,
                        text=f"✅ Selected {len(resolved_targets)} user(s).",
                        reply_markup=ReplyKeyboardRemove(),
                    )
                except Exception:
                    pass
            elif message.forward_from:
                fwd = message.forward_from
                lbl = f"@{fwd.username}" if getattr(fwd, "username", None) else str(fwd.id)
                resolved_targets.append((fwd.id, lbl))
            else:
                uid_res, res_msg = await resolve_telegram_user_target(client, raw_text)
                if uid_res is None:
                    await safe_edit_or_reply(
                        message,
                        f"❌ {res_msg}",
                        reply_markup=back_to_menu_keyboard("menu:users"),
                    )
                    return
                resolved_targets.append((uid_res, res_msg))
                try:
                    await client.send_message(
                        chat_id=message.chat.id,
                        text="✅ Processing user...",
                        reply_markup=ReplyKeyboardRemove(),
                    )
                except Exception:
                    pass

            app_settings = await ctx.store.get_settings()
            added_labels: list[str] = []
            for target_id, label in resolved_targets:
                if state.step == "awaiting_add_admin_id":
                    if target_id not in app_settings.admin_user_ids:
                        app_settings.admin_user_ids.append(target_id)
                    app_settings.allowed_user_ids = [u for u in app_settings.allowed_user_ids if u != target_id]
                else:
                    if target_id not in app_settings.allowed_user_ids and target_id not in app_settings.admin_user_ids:
                        app_settings.allowed_user_ids.append(target_id)
                added_labels.append(f"{html.escape(label)} (<code>{target_id}</code>)")

            role_verb = "administrator" if state.step == "awaiting_add_admin_id" else "allowed user(s)"
            role_msg = f"✅ Added {role_verb}:\n" + "\n".join(f"• {item}" for item in added_labels)
            await ctx.store.save_settings(app_settings)
            await ctx.store.clear_wizard_state(message.from_user.id)
            await safe_edit_or_reply(
                message,
                role_msg,
                reply_markup=back_to_menu_keyboard("menu:users"),
            )
            return

        if state.wizard_type == "settings" and state.step == "awaiting_github_token":
            token_val = message.text.strip()
            try:
                await message.delete()
            except Exception:
                pass
            if token_val.lower() == "clear":
                await clear_github_token_pool(ctx)
                await ctx.store.clear_wizard_state(message.from_user.id)
                await client.send_message(
                    chat_id=message.chat.id,
                    text="✅ All stored GitHub API tokens cleared.",
                    parse_mode=ParseMode.HTML,
                    reply_markup=back_to_menu_keyboard("menu:ghtokens"),
                )
                return

            ok, status_msg = await add_github_token_to_pool(ctx, token_val)
            await ctx.store.clear_wizard_state(message.from_user.id)
            await client.send_message(
                chat_id=message.chat.id,
                text=status_msg,
                parse_mode=ParseMode.HTML,
                reply_markup=back_to_menu_keyboard("menu:ghtokens"),
            )
            return

        if state.wizard_type == "quick_addrepo" and state.step == "awaiting_quick_chat":
            uid = message.from_user.id
            if shared_ids:
                try:
                    await client.send_message(
                        chat_id=message.chat.id,
                        text=f"✅ Selected destination: <code>{', '.join(str(c) for c in shared_ids)}</code>",
                        parse_mode=ParseMode.HTML,
                        reply_markup=ReplyKeyboardRemove(),
                    )
                except Exception:
                    pass
                await _proceed_quick_addrepo_chats(message, client, ctx, state, shared_ids, uid, quick_timers)
                return

            raw_text = (message.text or "").strip()
            if raw_text.upper() == "NO" or raw_text.lower() == "cancel":
                _cancel_quick_timer(uid)
                await ctx.store.clear_wizard_state(uid)
                await safe_edit_or_reply(
                    message,
                    "❌ Repository setup &amp; sync cancelled.",
                    reply_markup=ReplyKeyboardRemove(),
                )
                return
            chat_ids = _parse_chat_ids(raw_text)
            if not chat_ids:
                picker_owner = None if await ctx.is_admin(uid) else uid
                kb = await _build_quick_chat_picker_kb(client, ctx, message.chat.id, owner_id=picker_owner)
                await safe_edit_or_reply(
                    message,
                    "❌ Invalid chat ID. Tap a past chat button, pick from the keyboard below, or type a numeric chat ID (e.g. <code>-1001234567890</code>).",
                    reply_markup=kb,
                )
                return
            try:
                await client.send_message(
                    chat_id=message.chat.id,
                    text=f"✅ Selected destination: <code>{', '.join(str(c) for c in chat_ids)}</code>",
                    parse_mode=ParseMode.HTML,
                    reply_markup=ReplyKeyboardRemove(),
                )
            except Exception:
                pass
            await _proceed_quick_addrepo_chats(message, client, ctx, state, chat_ids, uid, quick_timers)
            return

        if state.wizard_type == "edit_repo_chat" and state.step == "awaiting_new_chat":
            uid = message.from_user.id
            repo_id = state.data.get("repo_id", "")
            repo = await ctx.store.get_repository(repo_id)
            if not repo:
                await ctx.store.clear_wizard_state(uid)
                await safe_edit_or_reply(
                    message,
                    "Repository not found.",
                    reply_markup=ReplyKeyboardRemove(),
                )
                return

            if shared_ids:
                try:
                    await client.send_message(
                        chat_id=message.chat.id,
                        text=f"✅ Selected destination: <code>{', '.join(str(c) for c in shared_ids)}</code>",
                        parse_mode=ParseMode.HTML,
                        reply_markup=ReplyKeyboardRemove(),
                    )
                except Exception:
                    pass
                await _apply_repo_chat_change(message, client, ctx, repo, shared_ids, uid)
                return

            raw_text = (message.text or "").strip()
            if raw_text.lower() == "cancel" or raw_text.upper() == "NO":
                await ctx.store.clear_wizard_state(uid)
                await safe_edit_or_reply(
                    message,
                    "❌ Target chat update cancelled.",
                    reply_markup=ReplyKeyboardRemove(),
                )
                await _send_repo_edit_menu(message, ctx, repo_id)
                return

            chat_ids = _parse_chat_ids(raw_text)
            if not chat_ids:
                picker_owner = None if await ctx.is_admin(uid) else uid
                kb = await _build_quick_chat_picker_kb(
                    client,
                    ctx,
                    message.chat.id,
                    cb_prefix=f"repo:pick_chat:{repo_id}:",
                    cancel_cb=f"repo:edit:{repo_id}",
                    owner_id=picker_owner,
                )
                await safe_edit_or_reply(
                    message,
                    "❌ Invalid chat ID(s). Tap a past chat button, pick from the keyboard below, or type numeric chat ID(s):",
                    reply_markup=kb,
                )
                return
            try:
                await client.send_message(
                    chat_id=message.chat.id,
                    text=f"✅ Selected destination: <code>{', '.join(str(c) for c in chat_ids)}</code>",
                    parse_mode=ParseMode.HTML,
                    reply_markup=ReplyKeyboardRemove(),
                )
            except Exception:
                pass
            await _apply_repo_chat_change(message, client, ctx, repo, chat_ids, uid)
            return

        if state.wizard_type == "quick_addrepo" and state.step == "awaiting_yes_confirm":
            uid = message.from_user.id
            exp_iso = state.data.get("expires_at")
            if exp_iso:
                try:
                    if datetime.fromisoformat(exp_iso) <= datetime.now(timezone.utc):
                        _cancel_quick_timer(uid)
                        await ctx.store.clear_wizard_state(uid)
                        await safe_edit_or_reply(
                            message,
                            "⏱️ <b>Confirmation expired.</b> Run /addrepo again to add this repository.",
                        )
                        return
                except ValueError:
                    pass

            reply = message.text.strip()
            if reply.upper() == "YES":
                _cancel_quick_timer(uid)
                await _finalize_addrepo(message, ctx, state, uid)
                return
            if reply.upper() == "NO" or reply.lower() == "cancel":
                _cancel_quick_timer(uid)
                await ctx.store.clear_wizard_state(uid)
                await safe_edit_or_reply(
                    message,
                    "❌ Repository setup &amp; sync cancelled.",
                    reply_markup=back_to_menu_keyboard("menu:repos:0"),
                )
                return
            await safe_edit_or_reply(
                message,
                "Type <b><code>YES</code></b> to confirm, or <b><code>NO</code></b> / <code>/no</code> to cancel.",
                reply_markup=_wizard_cancel_kb(),
            )
            return

        if state.wizard_type != "addrepo":
            return

        if state.step == "enter_url":
            try:
                provider, host_url, owner, repo_name = parse_repo_input(message.text)
                meta = await ctx.github.get_repository(
                    owner, repo_name, provider=provider.value, host_url=host_url
                )
                branches = await ctx.github.list_branches(
                    meta["owner"]["login"],
                    meta["name"],
                    provider=provider.value,
                    host_url=host_url,
                )
            except ValueError as exc:
                await safe_edit_or_reply(message, f"❌ {exc}", reply_markup=_wizard_cancel_kb())
                return
            except GitHubNotFoundError:
                await safe_edit_or_reply(
                    message,
                    "❌ Repository not found or is private. Please enter a valid public repository:",
                    reply_markup=_wizard_cancel_kb(),
                )
                return
            except GitHubError as exc:
                await safe_edit_or_reply(
                    message, f"❌ Git API error: {html.escape(str(exc))}", reply_markup=_wizard_cancel_kb()
                )
                return

            existing = await ctx.store.get_repository_by_github_id(meta["id"], owner_id=message.from_user.id)
            if existing:
                await safe_edit_or_reply(
                    message,
                    f"⚠️ This repository is already monitored as <code>{existing.repo_id}</code>.",
                    reply_markup=back_to_menu_keyboard(f"repo:view:{existing.repo_id}"),
                )
                await ctx.store.clear_wizard_state(message.from_user.id)
                return

            default_branch = meta.get("default_branch", "main")
            state.data.update(
                {
                    "provider": provider.value,
                    "host_url": host_url,
                    "github_repo_id": meta["id"],
                    "owner": meta["owner"]["login"],
                    "name": meta["name"],
                    "full_name": meta["full_name"],
                    "repo_url": meta["html_url"],
                    "description": meta.get("description") or "",
                    "default_branch": default_branch,
                    "available_branches": branches[:30],
                    "selected_branches": [default_branch],
                }
            )
            state.step = "select_branches"
            await ctx.store.save_wizard_state(state)
            await _render_branch_step(message, state)

        elif state.step == "enter_chats":
            if shared_ids:
                chat_ids = shared_ids
                try:
                    await client.send_message(
                        chat_id=message.chat.id,
                        text=f"✅ Selected destination: <code>{', '.join(str(c) for c in chat_ids)}</code>",
                        parse_mode=ParseMode.HTML,
                        reply_markup=ReplyKeyboardRemove(),
                    )
                except Exception:
                    pass
            else:
                raw_text = (message.text or "").strip()
                if raw_text.lower() == "cancel":
                    await ctx.store.clear_wizard_state(message.from_user.id)
                    await safe_edit_or_reply(
                        message,
                        "❌ Repository registration cancelled.",
                        reply_markup=ReplyKeyboardRemove(),
                    )
                    return
                try:
                    chat_ids = [int(c.strip()) for c in raw_text.split(",") if c.strip()]
                except ValueError:
                    await safe_edit_or_reply(
                        message,
                        "❌ Invalid chat ID(s). Pick from the keyboard or enter numeric Telegram chat IDs separated by commas:",
                        reply_markup=_wizard_cancel_kb(),
                    )
                    return
            if not chat_ids:
                await safe_edit_or_reply(message, "❌ Enter at least one chat ID.", reply_markup=_wizard_cancel_kb())
                return

            # Validate destination permissions using the bot client (which delivers the archives)
            unique_chats = list(dict.fromkeys(chat_ids))
            state.data["pending_chat_ids"] = unique_chats
            await ctx.store.save_wizard_state(state)
            validated: list[int] = []
            bot_uname = getattr(getattr(client, "me", None), "username", None)
            for cid in unique_chats:
                ok, reason = await check_bot_chat_permissions(client, cid)
                if not ok:
                    await safe_edit_or_reply(
                        message,
                        format_permission_fallback_html(cid, reason, bot_username=bot_uname),
                        reply_markup=_retry_cancel_kb(),
                    )
                    return
                validated.append(cid)

            state.data["destination_chat_ids"] = validated
            state.step = "select_interval"
            await ctx.store.save_wizard_state(state)
            await _render_interval_step(message)

        elif state.step == "enter_sync_value":
            val = message.text.strip()
            mode = state.data.get("initial_sync_mode")
            if mode == InitialSyncMode.LAST_N.value:
                try:
                    n = int(val)
                    if n < 1 or n > 100:
                        raise ValueError
                except ValueError:
                    await safe_edit_or_reply(
                        message, "Enter an integer between 1 and 100:", reply_markup=_wizard_cancel_kb()
                    )
                    return
                state.data["initial_sync_value"] = str(n)
            elif mode == InitialSyncMode.SINCE_DATE.value:
                try:
                    parsed_dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
                    if parsed_dt.tzinfo is None:
                        parsed_dt = parsed_dt.replace(tzinfo=timezone.utc)
                except ValueError:
                    await safe_edit_or_reply(
                        message,
                        "❌ Invalid date format. Enter ISO date (e.g., <code>2026-12-01</code> or <code>2026-12-01T12:00:00Z</code>):",
                        reply_markup=_wizard_cancel_kb(),
                    )
                    return
                state.data["initial_sync_value"] = parsed_dt.isoformat()
            elif mode == InitialSyncMode.SINCE_SHA.value:
                if len(val) < 4 or not all(ch in "0123456789abcdefABCDEF" for ch in val):
                    await safe_edit_or_reply(
                        message,
                        "❌ Invalid commit SHA. Enter at least 4 hex characters:",
                        reply_markup=_wizard_cancel_kb(),
                    )
                    return
                try:
                    await ctx.github.get_commit(
                        state.data["owner"],
                        state.data["name"],
                        val,
                        provider=state.data.get("provider", "github"),
                        host_url=state.data.get("host_url", "https://github.com"),
                    )
                except Exception:
                    await safe_edit_or_reply(
                        message,
                        f"❌ Commit SHA <code>{html.escape(val)}</code> not found in repository. Enter a valid SHA:",
                        reply_markup=_wizard_cancel_kb(),
                    )
                    return
                state.data["initial_sync_value"] = val
            else:
                state.data["initial_sync_value"] = val

            state.step = "archive_options"
            await ctx.store.save_wizard_state(state)
            await _render_archive_options_step(message, state)


async def _start_addrepo_wizard(
    target: Message | CallbackQuery, ctx: BotContext, user_id: int, chat_id: int
) -> None:
    app_settings = await ctx.store.get_settings()
    state = WizardState(
        user_id=user_id,
        chat_id=chat_id,
        wizard_type="addrepo",
        step="enter_url",
        data={
            "interval_seconds": app_settings.default_monitoring_interval_seconds,
            "publish_telegraph": app_settings.telegraph_enabled,
            "notify_on_upload": True,
        },
    )
    await ctx.store.save_wizard_state(state)
    await safe_edit_or_reply(
        target,
        f"{e(':plus:')} <b>Add Git Repository (Step 1/13)</b>\n\n"
        "Send a public repository URL or <code>owner/repository</code>:\n"
        "• GitHub (<code>owner/repo</code> or <code>https://github.com/...</code>)\n"
        "• GitLab (<code>https://gitlab.com/...</code> or self-hosted)\n"
        "• Codeberg (<code>https://codeberg.org/...</code>)\n"
        "• Gitea / Forgejo (<code>https://gitea.com/...</code> or custom host)\n"
        "• Bitbucket (<code>https://bitbucket.org/...</code>)\n"
        "• Hugging Face (<code>https://huggingface.co/owner/repo</code>, <code>datasets/...</code>, <code>spaces/...</code>)",
        reply_markup=_wizard_cancel_kb(),
    )


def _wizard_cancel_kb(back_cb: Optional[str] = None) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if back_cb:
        rows.append([InlineKeyboardButton(f"{e(':arrow_left:')} Back", callback_data=back_cb)])
    rows.append([InlineKeyboardButton(f"{e(':cross_mark:')} Cancel", callback_data="wizard:addrepo:cancel")])
    return InlineKeyboardMarkup(rows)


def _retry_cancel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    f"{e(':arrows_counterclockwise:')} Retry",
                    callback_data="wizard:addrepo:retry_chats",
                ),
                InlineKeyboardButton(
                    f"{e(':cross_mark:')} Cancel",
                    callback_data="wizard:addrepo:cancel",
                ),
            ]
        ]
    )


async def _render_branch_step(target: Message | CallbackQuery, state: WizardState) -> None:
    branches = state.data.get("available_branches", [])
    selected = set(state.data.get("selected_branches", []))
    rows: list[list[InlineKeyboardButton]] = []
    for idx, b in enumerate(branches[:12]):
        mark = "✅" if b in selected else "⬜"
        rows.append([InlineKeyboardButton(f"{mark} {b}", callback_data=f"wizard:addrepo:branch_idx:{idx}")])
    rows.append([InlineKeyboardButton("Continue ▶", callback_data="wizard:addrepo:branches_done")])
    rows.append([InlineKeyboardButton(f"{e(':cross_mark:')} Cancel", callback_data="wizard:addrepo:cancel")])

    desc = html.escape(state.data.get("description") or "No description")
    await safe_edit_or_reply(
        target,
        f"{e(':check_mark_button:')} <b>Repository Validated:</b> {html.escape(state.data['full_name'])}\n"
        f"<i>{desc[:150]}</i>\n\n"
        "<b>Step 4/13 — Select branches to monitor:</b>",
        reply_markup=InlineKeyboardMarkup(rows),
    )


async def _render_account_step(
    target: Message | CallbackQuery, ctx: BotContext, state: WizardState
) -> None:
    owner_filter = None if await ctx.is_admin(state.user_id) else state.user_id
    accounts = [
        a for a in await ctx.store.list_accounts(owner_id=owner_filter) if a.status == AccountStatus.ACTIVE
    ]
    rows: list[list[InlineKeyboardButton]] = [
        [InlineKeyboardButton(f"{e(':star:')} Use Default Account", callback_data="wizard:addrepo:account:default")]
    ]
    for acc in accounts:
        rows.append(
            [
                InlineKeyboardButton(
                    f"{acc.display_name} ({acc.account_id})",
                    callback_data=f"wizard:addrepo:account:{acc.account_id}",
                )
            ]
        )
    rows.append([InlineKeyboardButton(f"{e(':cross_mark:')} Cancel", callback_data="wizard:addrepo:cancel")])
    await safe_edit_or_reply(
        target,
        f"{e(':bust_in_silhouette:')} <b>Step 5/13 — Select Telegram Uploading Account:</b>",
        reply_markup=InlineKeyboardMarkup(rows),
    )


async def _render_interval_step(target: Message | CallbackQuery) -> None:
    kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("30s", callback_data="wizard:addrepo:interval:30"),
                InlineKeyboardButton("60s", callback_data="wizard:addrepo:interval:60"),
                InlineKeyboardButton("2m", callback_data="wizard:addrepo:interval:120"),
            ],
            [
                InlineKeyboardButton("5m", callback_data="wizard:addrepo:interval:300"),
                InlineKeyboardButton("15m", callback_data="wizard:addrepo:interval:900"),
                InlineKeyboardButton("30m", callback_data="wizard:addrepo:interval:1800"),
            ],
            [InlineKeyboardButton(f"{e(':cross_mark:')} Cancel", callback_data="wizard:addrepo:cancel")],
        ]
    )
    await safe_edit_or_reply(
        target,
        f"{e(':stopwatch:')} <b>Step 8/13 — Select Monitoring Interval:</b>",
        reply_markup=kb,
    )


async def _render_sync_mode_step(target: Message | CallbackQuery) -> None:
    kb = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("Upload Latest Commit Now", callback_data=f"wizard:addrepo:sync_mode:{InitialSyncMode.LATEST.value}")],
            [InlineKeyboardButton("Monitor Future Commits Only", callback_data=f"wizard:addrepo:sync_mode:{InitialSyncMode.FUTURE_ONLY.value}")],
            [InlineKeyboardButton("Archive Latest N Commits", callback_data=f"wizard:addrepo:sync_mode:{InitialSyncMode.LAST_N.value}")],
            [InlineKeyboardButton("Archive Since Specific SHA", callback_data=f"wizard:addrepo:sync_mode:{InitialSyncMode.SINCE_SHA.value}")],
            [InlineKeyboardButton("Archive Since Date", callback_data=f"wizard:addrepo:sync_mode:{InitialSyncMode.SINCE_DATE.value}")],
            [InlineKeyboardButton(f"{e(':cross_mark:')} Cancel", callback_data="wizard:addrepo:cancel")],
        ]
    )
    await safe_edit_or_reply(
        target,
        f"{e(':arrows_counterclockwise:')} <b>Step 9/13 — Select Initial Synchronization Mode:</b>",
        reply_markup=kb,
    )


async def _render_archive_options_step(target: Message | CallbackQuery, state: WizardState) -> None:
    tg = state.data.get("publish_telegraph", True)
    notif = state.data.get("notify_on_upload", True)
    kb = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(f"Telegraph: {'ON' if tg else 'OFF'}", callback_data="wizard:addrepo:toggle_telegraph")],
            [InlineKeyboardButton(f"Notifications: {'ON' if notif else 'OFF'}", callback_data="wizard:addrepo:toggle_notify")],
            [InlineKeyboardButton("Review Summary ▶", callback_data="wizard:addrepo:to_summary")],
            [InlineKeyboardButton(f"{e(':cross_mark:')} Cancel", callback_data="wizard:addrepo:cancel")],
        ]
    )
    await safe_edit_or_reply(
        target,
        f"{e(':gear:')} <b>Step 10/13 — Optional Archive Settings:</b>",
        reply_markup=kb,
    )


async def _render_summary_step(target: Message | CallbackQuery, state: WizardState) -> None:
    d = state.data
    mode = d.get("initial_sync_mode", InitialSyncMode.LATEST.value)
    val = d.get("initial_sync_value")
    warn = ""
    if mode in (InitialSyncMode.LAST_N.value, InitialSyncMode.SINCE_SHA.value, InitialSyncMode.SINCE_DATE.value):
        warn = f"\n\n{e(':warning:')} <b>Note:</b> Historical archive mode selected ({mode}{' = ' + str(val) if val else ''}). Confirm to proceed."

    text = (
        f"{e(':clipboard:')} <b>Step 11/13 — Configuration Summary</b>\n\n"
        f"• <b>Repository:</b> {html.escape(d['full_name'])}\n"
        f"• <b>Branches:</b> {', '.join(d.get('selected_branches', []))}\n"
        f"• <b>Account:</b> {d.get('assigned_account_id') or 'Auto (managed by bot)'}\n"
        f"• <b>Chats:</b> {', '.join(str(c) for c in d.get('destination_chat_ids', []))}\n"
        f"• <b>Interval:</b> {d.get('interval_seconds', 60)}s\n"
        f"• <b>Initial Sync:</b> {mode}{f' ({val})' if val else ''}\n"
        f"• <b>Telegraph:</b> {'ON' if d.get('publish_telegraph', True) else 'OFF'}"
        f"{warn}"
    )
    kb = confirm_keyboard("wizard:addrepo:confirm_save", "wizard:addrepo:cancel")
    await safe_edit_or_reply(target, text, reply_markup=kb)


async def _finalize_addrepo(
    target: Message | CallbackQuery, ctx: BotContext, state: WizardState, user_id: int
) -> None:
    d = state.data
    repo = RepositoryConfig(
        repo_id=f"repo_{secrets.token_hex(4)}",
        provider=GitProvider(d.get("provider", GitProvider.GITHUB.value)),
        host_url=d.get("host_url", "https://github.com"),
        github_repo_id=d["github_repo_id"],
        owner=d["owner"],
        name=d["name"],
        full_name=d["full_name"],
        repo_url=d["repo_url"],
        default_branch=d["default_branch"],
        description=d.get("description"),
        monitored_branches=d.get("selected_branches", [d["default_branch"]]),
        monitoring_interval_seconds=d.get("interval_seconds", 60),
        assigned_account_id=d.get("assigned_account_id"),
        destination_chat_ids=d.get("destination_chat_ids", []),
        archive_settings=ArchiveSettings(
            publish_telegraph=d.get("publish_telegraph", True),
            notify_on_upload=d.get("notify_on_upload", True),
        ),
        initial_sync_mode=InitialSyncMode(d.get("initial_sync_mode", InitialSyncMode.LATEST.value)),
        initial_sync_value=d.get("initial_sync_value"),
        added_by_admin_id=user_id,
    )
    await ctx.store.create_repository(repo)
    await ctx.store.clear_wizard_state(user_id)

    queued = await ctx.monitor.sync_repository(repo.repo_id)
    user_accounts = await ctx.store.list_accounts(owner_id=user_id)
    app_settings = await ctx.store.get_settings()
    has_active_acc = any(a.status == AccountStatus.ACTIVE for a in user_accounts) or any(
        a.status == AccountStatus.ACTIVE and a.added_by_admin_id in app_settings.admin_user_ids
        for a in await ctx.store.list_accounts()
    )
    extra_note = ""
    if queued > 0 and not has_active_acc:
        extra_note = "\n\n⚠️ <i>No active Telegram user account connected yet. Connect one with /adduseraccount to upload queued archives.</i>"

    await safe_edit_or_reply(
        target,
        f"{e(':check_mark_button:')} <b>Repository Added &amp; Monitoring Started!</b>\n\n"
        f"• <b>ID:</b> <code>{repo.repo_id}</code>\n"
        f"• <b>Repository:</b> {html.escape(repo.full_name)}\n"
        f"• <b>Initial Tasks Queued:</b> {queued}{extra_note}",
        reply_markup=InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(f"{e(':arrow_left:')} Back", callback_data=f"repo:view:{repo.repo_id}"),
                    InlineKeyboardButton(f"{e(':wastebasket:')} Delete", callback_data="msg:delete"),
                ]
            ]
        ),
    )


async def _send_repos_list(
    target: Message | CallbackQuery, ctx: BotContext, page: int, *, user_id: int | None = None
) -> None:
    owner_filter = None if (user_id is None or await ctx.is_admin(user_id)) else user_id
    repos = await ctx.store.list_repositories(owner_id=owner_filter)
    if not repos:
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton(f"{e(':plus:')} Add Repository", callback_data="wizard:addrepo:start")],
                [InlineKeyboardButton(f"{e(':arrow_left:')} Back", callback_data="menu:main")],
            ]
        )
        await safe_edit_or_reply(
            target,
            f"{e(':file_folder:')} <b>Monitored Repositories</b>\n\nNo repositories configured yet.",
            reply_markup=kb,
        )
        return

    items = [
        (
            f"{e(':green_circle:') if r.enabled else e(':pause_button:')} {r.full_name} ({r.repo_id})",
            f"repo:view:{r.repo_id}",
        )
        for r in repos
    ]
    kb = paginated_buttons(
        items,
        page=page,
        per_page=6,
        page_prefix="menu:repos",
        back_callback="menu:main",
        extra_rows=[[InlineKeyboardButton(f"{e(':plus:')} Add Repository", callback_data="wizard:addrepo:start")]],
    )
    await safe_edit_or_reply(
        target,
        f"{e(':file_folder:')} <b>Monitored Repositories ({len(repos)})</b>",
        reply_markup=kb,
    )


async def _send_repo_detail(
    target: Message | CallbackQuery, ctx: BotContext, repo_id: str, *, user_id: int | None = None
) -> None:
    repo = await ctx.store.get_repository(repo_id)
    if not repo or (user_id is not None and not await ctx.can_access_repo(user_id, repo.added_by_admin_id)):
        await safe_edit_or_reply(target, "Repository not found.", reply_markup=back_to_menu_keyboard("menu:repos:0"))
        return

    acc_label = "Default"
    if repo.assigned_account_id:
        acc = await ctx.store.get_account(repo.assigned_account_id)
        acc_label = f"{acc.display_name} ({acc.account_id})" if acc else repo.assigned_account_id

    text = format_repo_details(repo, acc_label)
    toggle_label = f"{e(':pause_button:')} Pause" if repo.enabled else f"{e(':play_button:')} Resume"
    kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(f"{e(':arrows_counterclockwise:')} Sync Now", callback_data=f"repo:sync:{repo_id}"),
                InlineKeyboardButton(f"{e(':outbox_tray:')} Upload Latest", callback_data=f"repo:upload_latest:{repo_id}"),
            ],
            [
                InlineKeyboardButton(toggle_label, callback_data=f"repo:toggle:{repo_id}"),
                InlineKeyboardButton(f"{e(':gear:')} Edit Settings", callback_data=f"repo:edit:{repo_id}"),
            ],
            [
                InlineKeyboardButton(f"{e(':wastebasket:')} Remove", callback_data=f"repo:remove:{repo_id}"),
                InlineKeyboardButton(f"{e(':arrow_left:')} Back", callback_data="menu:repos:0"),
            ],
        ]
    )
    await safe_edit_or_reply(target, text, reply_markup=kb)


async def _send_repo_edit_menu(
    target: Message | CallbackQuery, ctx: BotContext, repo_id: str, *, user_id: int | None = None
) -> None:
    repo = await ctx.store.get_repository(repo_id)
    if not repo or (user_id is not None and not await ctx.can_access_repo(user_id, repo.added_by_admin_id)):
        await safe_edit_or_reply(target, "Repository not found.", reply_markup=back_to_menu_keyboard("menu:repos:0"))
        return
    kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    f"Interval: {repo.monitoring_interval_seconds}s",
                    callback_data=f"repo:cycle_interval:{repo_id}",
                ),
                InlineKeyboardButton(
                    f"{e(':speech_balloon:')} Target Chat",
                    callback_data=f"repo:change_chat:{repo_id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    f"Telegraph: {'ON' if repo.archive_settings.publish_telegraph else 'OFF'}",
                    callback_data=f"repo:toggle_telegraph:{repo_id}",
                ),
                InlineKeyboardButton(
                    f"Notify: {'ON' if repo.archive_settings.notify_on_upload else 'OFF'}",
                    callback_data=f"repo:toggle_notify:{repo_id}",
                ),
            ],
            [InlineKeyboardButton(f"{e(':arrow_left:')} Back", callback_data=f"repo:view:{repo_id}")],
        ]
    )
    cur_chats = ", ".join(str(c) for c in repo.destination_chat_ids) or "None"
    await safe_edit_or_reply(
        target,
        f"{e(':gear:')} <b>Edit Settings — {html.escape(repo.full_name)}</b>\n\n"
        f"• <b>Target Chats:</b> <code>{html.escape(cur_chats)}</code>\n\n"
        f"For branches or account assignment you can also use:\n"
        f"<code>/setbranch {repo_id} main,dev</code>\n"
        f"<code>/setchat {repo_id} -1001234567890</code>\n"
        f"<code>/setrepoaccount {repo_id} acc_id</code>",
        reply_markup=kb,
    )


def _chat_picker_reply_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        [
            [
                KeyboardButton(
                    "Group",
                    request_chat=KeyboardButtonRequestChat(button_id=1, chat_is_channel=False),
                ),
                KeyboardButton(
                    "Channel",
                    request_chat=KeyboardButtonRequestChat(button_id=2, chat_is_channel=True),
                ),
            ],
            [
                KeyboardButton(
                    "User",
                    request_users=KeyboardButtonRequestUsers(button_id=3, user_is_bot=False, max_quantity=1),
                ),
                KeyboardButton("Cancel"),
            ],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
        placeholder="Select Group / Channel / User or type ID...",
    )


async def _build_quick_chat_picker_kb(
    client: Client,
    ctx: BotContext,
    current_chat_id: int,
    *,
    cb_prefix: str = "wizard:addrepo:quick_chat:",
    cancel_cb: str = "wizard:addrepo:cancel",
    owner_id: Optional[int] = None,
) -> InlineKeyboardMarkup:
    repos = await ctx.store.list_repositories(owner_id=owner_id)
    seen: list[int] = []
    for r in repos:
        for cid in r.destination_chat_ids:
            if cid not in seen:
                seen.append(cid)

    rows: list[list[InlineKeyboardButton]] = []
    for cid in seen[:8]:
        label = str(cid)
        try:
            chat = await client.get_chat(cid)
            title = getattr(chat, "title", None) or getattr(chat, "first_name", None)
            if title:
                label = f"{title[:24]} ({cid})"
        except Exception:
            pass
        rows.append(
            [
                InlineKeyboardButton(
                    f"{e(':loudspeaker:')} {label}",
                    callback_data=f"{cb_prefix}{cid}",
                )
            ]
        )

    if current_chat_id not in seen:
        rows.append(
            [
                InlineKeyboardButton(
                    f"{e(':speech_balloon:')} Use This Chat ({current_chat_id})",
                    callback_data=f"{cb_prefix}{current_chat_id}",
                )
            ]
        )
    rows.append([InlineKeyboardButton(f"{e(':cross_mark:')} Cancel", callback_data=cancel_cb)])
    return InlineKeyboardMarkup(rows)


async def _apply_repo_chat_change(
    target: Message | CallbackQuery,
    client: Client,
    ctx: BotContext,
    repo: RepositoryConfig,
    chat_ids: list[int],
    uid: int,
) -> None:
    unique_chats = list(dict.fromkeys(chat_ids))
    bot_uname = getattr(getattr(client, "me", None), "username", None)
    for cid in unique_chats:
        ok, reason = await check_bot_chat_permissions(client, cid)
        if not ok:
            retry_state = WizardState(
                user_id=uid,
                chat_id=target.chat.id if isinstance(target, Message) else target.message.chat.id,
                wizard_type="setchat",
                step="retry_permission",
                data={"repo_id": repo.repo_id, "pending_chat_ids": unique_chats},
            )
            await ctx.store.save_wizard_state(retry_state)
            await safe_edit_or_reply(
                target,
                format_permission_fallback_html(cid, reason, bot_username=bot_uname),
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                f"{e(':arrows_counterclockwise:')} Retry",
                                callback_data=f"repo:retry_setchat:{repo.repo_id}",
                            ),
                            InlineKeyboardButton(
                                f"{e(':cross_mark:')} Cancel",
                                callback_data=f"repo:edit:{repo.repo_id}",
                            ),
                        ]
                    ]
                ),
            )
            return

    repo.destination_chat_ids = unique_chats
    await ctx.store.save_repository(repo)
    await ctx.store.clear_wizard_state(uid)
    await safe_edit_or_reply(
        target,
        f"✅ Updated target chat(s) for <b>{html.escape(repo.full_name)}</b> to "
        f"<code>{', '.join(str(c) for c in unique_chats)}</code>.",
        reply_markup=back_to_menu_keyboard(f"repo:edit:{repo.repo_id}"),
    )


async def _proceed_quick_addrepo_chats(
    target: Message | CallbackQuery,
    client: Client,
    ctx: BotContext,
    state: WizardState,
    chat_ids: list[int],
    uid: int,
    quick_timers: dict[int, asyncio.Task[None]],
) -> None:
    state.data["pending_chat_ids"] = list(chat_ids)
    bot_uname = getattr(getattr(client, "me", None), "username", None)
    for cid in chat_ids:
        ok, reason = await check_bot_chat_permissions(client, cid)
        if not ok:
            state.step = "retry_permission"
            await ctx.store.save_wizard_state(state)
            await safe_edit_or_reply(
                target,
                format_permission_fallback_html(cid, reason, bot_username=bot_uname),
                reply_markup=_retry_cancel_kb(),
            )
            return

    confirm_id = secrets.token_hex(4)
    ttl_seconds = 120
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)
    state.step = "awaiting_yes_confirm"
    state.data["destination_chat_ids"] = list(chat_ids)
    state.data["confirm_id"] = confirm_id
    state.data["expires_at"] = expires_at.isoformat()
    await ctx.store.save_wizard_state(state)

    default_acc = await ctx.store.get_default_account()
    acc_label = (
        f"{html.escape(default_acc.display_name)} (<code>{default_acc.account_id}</code>)"
        if default_acc
        else "Auto (managed by bot)"
    )
    sent_msg = await safe_edit_or_reply(
        target,
        f"{e(':clipboard:')} <b>Confirm Quick Repository Setup</b>\n\n"
        f"• <b>Provider:</b> {html.escape(str(state.data.get('provider', 'github')).title())}\n"
        f"• <b>Repository:</b> {html.escape(state.data['full_name'])}\n"
        f"• <b>Branch:</b> <code>{html.escape(state.data['default_branch'])}</code>\n"
        f"• <b>Upload Account:</b> {acc_label}\n"
        f"• <b>Destination Chat:</b> <code>{', '.join(str(c) for c in chat_ids)}</code>\n"
        f"• <b>Interval:</b> {state.data.get('interval_seconds', 60)}s\n"
        f"• <b>Initial Sync:</b> Latest commit\n\n"
        f"⏱️ Expires in <b>2 minutes</b>.\n"
        f"Type <b><code>YES</code></b> to confirm &amp; start sync, or <b><code>NO</code></b> / <code>/no</code> to cancel.",
        reply_markup=_wizard_cancel_kb(),
    )

    prev = quick_timers.pop(uid, None)
    if prev and not prev.done():
        prev.cancel()

    async def _expire_quick_confirm() -> None:
        try:
            await asyncio.sleep(ttl_seconds)
            cur = await ctx.store.get_wizard_state(uid)
            if not cur or cur.wizard_type != "quick_addrepo":
                return
            if cur.data.get("confirm_id") != confirm_id:
                return
            await ctx.store.clear_wizard_state(uid)
            if sent_msg is not None:
                try:
                    await sent_msg.edit_text(
                        "⏱️ <b>Quick repository confirmation expired.</b>\n"
                        "Run /addrepo again to set up this repository.",
                        parse_mode=ParseMode.HTML,
                        reply_markup=InlineKeyboardMarkup(
                            [[InlineKeyboardButton(f"{e(':wastebasket:')} Delete", callback_data="msg:delete")]]
                        ),
                    )
                except Exception:
                    pass
        except asyncio.CancelledError:
            return
        finally:
            if quick_timers.get(uid) is asyncio.current_task():
                quick_timers.pop(uid, None)

    quick_timers[uid] = asyncio.create_task(
        _expire_quick_confirm(), name=f"quick-addrepo-expire-{uid}"
    )

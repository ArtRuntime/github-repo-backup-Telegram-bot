"""Main menu, /start, /help, /health, /settings, and /admins handlers."""

from __future__ import annotations

import html
import secrets

from pyrogram import Client, filters
from pyrogram.enums import ParseMode
from pyrogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    KeyboardButtonRequestUsers,
    Message,
    ReplyKeyboardMarkup,
)

from app.bot.context import BotContext, resolve_telegram_user_target, safe_edit_or_reply
from app.bot.formatters import e, format_health_report
from app.bot.keyboards import back_to_menu_keyboard, main_menu_keyboard
from app.models.account import AccountStatus
from app.models.settings import WizardState
from app.services.github_client import build_token_slots


def _help_text() -> str:
    return (
        f"{e(':book:')} <b>Available Commands</b>\n\n"
        "<b>Accounts:</b>\n"
        "/adduseraccount — Connect a Telegram user account via secure HTTPS login\n"
        "/useraccounts — List connected accounts\n"
        "/accountstatus — View account status &amp; statistics\n"
        "/pauseuseraccount &lt;id&gt; — Pause an account\n"
        "/resumeuseraccount &lt;id&gt; — Resume an account\n"
        "/setdefaultaccount &lt;id&gt; — Set default upload account\n"
        "/reauthaccount &lt;id&gt; / /loginuseraccount [id] — Login or reauthenticate an account\n"
        "/checkaccount &lt;id&gt; — Verify if an account session is valid\n"
        "/logoutuseraccount &lt;id&gt; — Log out an account session (keeps stats/repos)\n"
        "/removeuseraccount &lt;id&gt; — Disconnect and remove an account\n\n"
        "<b>Repositories:</b>\n"
        "/addrepo [repo] [chat_id] — Quick add with defaults (confirm YES / /no) or interactive wizard\n"
        "/no — Cancel pending repository setup/confirmation\n"
        "/repos — List monitored repositories\n"
        "/repoinfo &lt;id&gt; — Repository details\n"
        "/editrepo &lt;id&gt; — Modify repository settings\n"
        "/pauserepo &lt;id&gt; / /resumerepo &lt;id&gt;\n"
        "/setbranch &lt;id&gt; &lt;branches&gt;\n"
        "/setinterval &lt;id&gt; &lt;seconds&gt;\n"
        "/setchat &lt;id&gt; &lt;chat_ids&gt;\n"
        "/setrepoaccount &lt;repo_id&gt; &lt;acc_id&gt;\n"
        "/removerepo &lt;id&gt;\n\n"
        "<b>Monitoring &amp; Tasks:</b>\n"
        "/sync [repo_id] — Immediately check for new commits\n"
        "/archive &lt;repo_id&gt; &lt;sha&gt; [branch] — Manually archive a commit\n"
        "/history [repo_id] — View archive history\n"
        "/health — System health &amp; resource usage\n"
        "/settings — Application settings\n"
        "/setgithubtoken [token|clear] — Add a GitHub token or clear all\n"
        "/setprovidertoken &lt;provider&gt; &lt;token|clear&gt; — Set token for huggingface/gitlab/codeberg/gitea/bitbucket\n"
        "/githubtokens — Manage multiple GitHub API tokens (rotation)\n"
        "/checkgithubtoken — Check stored GitHub API tokens\n"
        "/users — Manage who can use the bot (Admin only)\n"
        "/allowuser &lt;id_or_@username&gt; / /revokeuser &lt;id_or_@username&gt; (Admin only)\n"
        "/admins — Manage administrator IDs (Admin only)\n"
        "/about — Bot info, open-source repo, and credits\n\n"
        "<i>Open Source: <a href=\"https://github.com/ArtRuntime/github-repo-backup-Telegram-bot\">GitHub</a> | "
        "Created by <a href=\"https://t.me/ALEX5402\">@ALEX5402</a></i>"
    )


def _welcome_text() -> str:
    return (
        f"{e(':package:')} <b>Git Repository Monitor &amp; Telegram Archiver</b>\n\n"
        "Automatically monitors public repositories (GitHub, GitLab, Codeberg, Gitea, Bitbucket, Hugging Face) "
        "and archives every commit as a ZIP to your Telegram chats/channels.\n\n"
        "<i>100% Open Source: <a href=\"https://github.com/ArtRuntime/github-repo-backup-Telegram-bot\">github.com/ArtRuntime/github-repo-backup-Telegram-bot</a>\n"
        "Created by <a href=\"https://t.me/ALEX5402\">t.me/ALEX5402</a></i>\n\n"
        "Use the menu below or /help to view commands."
    )


def _about_text() -> str:
    return (
        f"{e(':information:')} <b>About This Bot</b>\n\n"
        "<b>Purpose:</b> Continuously monitors public Git repositories for new commits, "
        "downloads exact-commit source code ZIPs (with automatic splitting &amp; Telegra.ph changelogs), "
        "and archives them to Telegram chats, groups, or channels.\n\n"
        "<b>Open Source Repository:</b>\n"
        "https://github.com/ArtRuntime/github-repo-backup-Telegram-bot\n\n"
        "<b>Created by:</b> https://t.me/ALEX5402"
    )


def register_start_menu_handlers(bot: Client, ctx: BotContext) -> None:
    @bot.on_message(filters.command(["start", "menu"]))
    async def cmd_start(client: Client, message: Message) -> None:
        uid = message.from_user.id if message.from_user else None
        if not await ctx.is_authorized(uid):
            msg = await ctx.get_unauthorized_message(client, uid)
            await safe_edit_or_reply(message, msg)
            return
        is_admin = await ctx.is_admin(uid)
        await safe_edit_or_reply(
            message,
            _welcome_text(),
            reply_markup=main_menu_keyboard(is_admin=is_admin),
        )

    @bot.on_message(filters.command("about"))
    async def cmd_about(_client: Client, message: Message) -> None:
        if not await ctx.is_authorized(message.from_user.id if message.from_user else None):
            return
        await safe_edit_or_reply(
            message,
            _about_text(),
            reply_markup=back_to_menu_keyboard("menu:main"),
            disable_web_page_preview=False,
        )

    @bot.on_message(filters.command("help"))
    async def cmd_help(_client: Client, message: Message) -> None:
        if not await ctx.is_authorized(message.from_user.id if message.from_user else None):
            return
        await safe_edit_or_reply(message, _help_text(), reply_markup=back_to_menu_keyboard())

    @bot.on_message(filters.command("health"))
    async def cmd_health(_client: Client, message: Message) -> None:
        if not await ctx.is_admin(message.from_user.id if message.from_user else None):
            return
        await _send_health(message, ctx)

    @bot.on_message(filters.command("settings"))
    async def cmd_settings(_client: Client, message: Message) -> None:
        if not await ctx.is_admin(message.from_user.id if message.from_user else None):
            return
        await _send_settings(message, ctx)

    @bot.on_message(filters.command(["setgithubtoken", "setghtoken"]))
    async def cmd_setgithubtoken(_client: Client, message: Message) -> None:
        if not await ctx.is_admin(message.from_user.id if message.from_user else None):
            return
        parts = message.text.split(maxsplit=1)
        if len(parts) < 2 or not parts[1].strip():
            await ctx.store.save_wizard_state(
                WizardState(
                    user_id=message.from_user.id,
                    chat_id=message.chat.id,
                    wizard_type="settings",
                    step="awaiting_github_token",
                )
            )
            await safe_edit_or_reply(
                message,
                "Send your GitHub Personal Access Token (or send <code>clear</code> to remove it).\n"
                "Your message will be deleted immediately after saving.",
                reply_markup=back_to_menu_keyboard("menu:settings"),
            )
            return

        token_val = parts[1].strip()
        try:
            await message.delete()
        except Exception:
            pass

        if token_val.lower() == "clear":
            await clear_github_token_pool(ctx)
            await ctx.store.clear_wizard_state(message.from_user.id)
            status_msg = "✅ All stored GitHub API tokens cleared."
        else:
            ok, status_msg = await add_github_token_to_pool(ctx, token_val)
            await ctx.store.clear_wizard_state(message.from_user.id)
            if not ok:
                await bot.send_message(
                    chat_id=message.chat.id,
                    text=status_msg,
                    parse_mode=ParseMode.HTML,
                    reply_markup=back_to_menu_keyboard("menu:ghtokens"),
                )
                return

        await bot.send_message(
            chat_id=message.chat.id,
            text=status_msg,
            parse_mode=ParseMode.HTML,
            reply_markup=back_to_menu_keyboard("menu:ghtokens"),
        )

    @bot.on_message(filters.command("githubtokens"))
    async def cmd_githubtokens(_client: Client, message: Message) -> None:
        if not await ctx.is_admin(message.from_user.id if message.from_user else None):
            return
        await _send_github_tokens_menu(message, ctx)

    @bot.on_message(filters.command("setprovidertoken"))
    async def cmd_setprovidertoken(_client: Client, message: Message) -> None:
        if not await ctx.is_admin(message.from_user.id if message.from_user else None):
            return
        parts = message.text.split(maxsplit=2)
        valid_providers = {"huggingface", "gitlab", "codeberg", "gitea", "bitbucket"}
        if len(parts) < 3 or parts[1].strip().lower() not in valid_providers:
            await safe_edit_or_reply(
                message,
                "Usage: <code>/setprovidertoken &lt;provider&gt; &lt;token|clear&gt;</code>\n"
                "Providers: <code>huggingface</code>, <code>gitlab</code>, <code>codeberg</code>, <code>gitea</code>, <code>bitbucket</code>",
            )
            return
        provider_name = parts[1].strip().lower()
        token_val = parts[2].strip()
        try:
            await message.delete()
        except Exception:
            pass

        app_settings = await ctx.store.get_settings()
        if token_val.lower() == "clear":
            app_settings.encrypted_provider_tokens.pop(provider_name, None)
            msg_text = f"✅ Cleared API token for <code>{provider_name}</code>."
        else:
            app_settings.encrypted_provider_tokens[provider_name] = ctx.crypto.encrypt(token_val)
            msg_text = f"✅ Saved encrypted API token for <code>{provider_name}</code>."
        await ctx.store.save_settings(app_settings)

        dec_prov: dict[str, str] = {}
        for pname, enc in app_settings.encrypted_provider_tokens.items():
            try:
                dec_prov[pname] = ctx.crypto.decrypt(enc)
            except Exception:
                pass
        ctx.github.set_provider_tokens(dec_prov)
        await bot.send_message(
            chat_id=message.chat.id,
            text=msg_text,
            parse_mode=ParseMode.HTML,
            reply_markup=back_to_menu_keyboard("menu:settings"),
        )

    @bot.on_message(filters.command("checkgithubtoken"))
    async def cmd_checkgithubtoken(_client: Client, message: Message) -> None:
        if not await ctx.is_admin(message.from_user.id if message.from_user else None):
            return
        app_settings = await ctx.store.get_settings()
        slots = await _sync_github_pool(ctx)
        if not slots:
            await safe_edit_or_reply(
                message,
                "No GitHub API tokens configured (using unauthenticated 60 req/hr limit).",
                reply_markup=back_to_menu_keyboard("menu:ghtokens"),
            )
            return

        lines = [f"{e(':key:')} <b>GitHub Token Validation ({len(slots)})</b>", ""]
        removed = 0
        for slot in slots:
            ok, detail, exp_at = await ctx.github.validate_token(slot.token)
            if ok:
                slot.expires_at = exp_at
                lines.append(f"✅ <code>{html.escape(slot.token_id)}</code> ({html.escape(slot.label)}): {html.escape(detail)}")
            else:
                removed += 1
                if slot.token_id == "legacy":
                    app_settings.encrypted_github_token = None
                app_settings.encrypted_github_tokens = [
                    ent for ent in app_settings.encrypted_github_tokens if ent.get("token_id") != slot.token_id
                ]
                lines.append(f"⚠️ <code>{html.escape(slot.token_id)}</code> removed: {html.escape(detail)}")
        if removed:
            await ctx.store.save_settings(app_settings)
            await _sync_github_pool(ctx)

        await safe_edit_or_reply(
            message,
            "\n".join(lines),
            reply_markup=back_to_menu_keyboard("menu:ghtokens"),
        )

    @bot.on_message(filters.command("admins"))
    async def cmd_admins(_client: Client, message: Message) -> None:
        if not await ctx.is_admin(message.from_user.id if message.from_user else None):
            return
        app_settings = await ctx.store.get_settings()
        parts = message.text.split()
        if len(parts) >= 3 and parts[1].lower() in ("add", "remove"):
            try:
                target_id = int(parts[2])
            except ValueError:
                await safe_edit_or_reply(message, "Invalid user ID.")
                return
            if parts[1].lower() == "add":
                if target_id not in app_settings.admin_user_ids:
                    app_settings.admin_user_ids.append(target_id)
                    await ctx.store.save_settings(app_settings)
                await safe_edit_or_reply(message, f"✅ Added admin <code>{target_id}</code>.")
                return
            else:
                if len(app_settings.admin_user_ids) <= 1:
                    await safe_edit_or_reply(message, "⚠️ Cannot remove the last administrator.")
                    return
                app_settings.admin_user_ids = [
                    uid for uid in app_settings.admin_user_ids if uid != target_id
                ]
                await ctx.store.save_settings(app_settings)
                await safe_edit_or_reply(message, f"✅ Removed admin <code>{target_id}</code>.")
                return

        admin_list = "\n".join(f"• <code>{uid}</code>" for uid in app_settings.admin_user_ids)
        await safe_edit_or_reply(
            message,
            f"{e(':shield:')} <b>Administrators</b>\n\n{admin_list}\n\n"
            "Usage:\n<code>/admins add &lt;user_id&gt;</code>\n"
            "<code>/admins remove &lt;user_id&gt;</code>",
            reply_markup=back_to_menu_keyboard(),
        )

    @bot.on_message(filters.command("users"))
    async def cmd_users(_client: Client, message: Message) -> None:
        if not await ctx.is_admin(message.from_user.id if message.from_user else None):
            return
        await _send_users_menu(message, ctx)

    @bot.on_message(filters.command("allowuser"))
    async def cmd_allowuser(client: Client, message: Message) -> None:
        if not await ctx.is_admin(message.from_user.id if message.from_user else None):
            return
        target_id: int | None = None
        target_label: str = ""
        parts = message.text.split(maxsplit=1)
        if len(parts) >= 2:
            target_id, res_msg = await resolve_telegram_user_target(client, parts[1].strip())
            if target_id is None:
                await safe_edit_or_reply(message, f"❌ {res_msg}")
                return
            target_label = res_msg
        elif message.reply_to_message and message.reply_to_message.from_user:
            u = message.reply_to_message.from_user
            target_id = u.id
            target_label = f"@{u.username}" if getattr(u, "username", None) else str(u.id)
        if target_id is None:
            await _start_add_user_prompt(
                message,
                client,
                ctx,
                message.from_user.id,
                message.chat.id,
                step="awaiting_allow_user_id",
                role_label="Allowed User",
            )
            return
        app_settings = await ctx.store.get_settings()
        if target_id not in app_settings.allowed_user_ids and target_id not in app_settings.admin_user_ids:
            app_settings.allowed_user_ids.append(target_id)
            await ctx.store.save_settings(app_settings)
        await safe_edit_or_reply(
            message,
            f"✅ User {html.escape(target_label)} (<code>{target_id}</code>) can now use the bot.",
            reply_markup=back_to_menu_keyboard("menu:users"),
        )

    @bot.on_message(filters.command("revokeuser"))
    async def cmd_revokeuser(client: Client, message: Message) -> None:
        if not await ctx.is_admin(message.from_user.id if message.from_user else None):
            return
        parts = message.text.split(maxsplit=1)
        if len(parts) < 2:
            await safe_edit_or_reply(message, "Usage: <code>/revokeuser &lt;user_id_or_@username&gt;</code>")
            return
        target_id, res_msg = await resolve_telegram_user_target(client, parts[1].strip())
        if target_id is None:
            await safe_edit_or_reply(message, f"❌ {res_msg}")
            return
        app_settings = await ctx.store.get_settings()
        app_settings.allowed_user_ids = [uid for uid in app_settings.allowed_user_ids if uid != target_id]
        await ctx.store.save_settings(app_settings)
        await safe_edit_or_reply(
            message,
            f"✅ Revoked bot access for {html.escape(res_msg)} (<code>{target_id}</code>).",
            reply_markup=back_to_menu_keyboard("menu:users"),
        )

    @bot.on_callback_query(filters.regex(r"^menu:(main|health|settings|users|sync_all|help|ghtokens)$"))
    async def cb_menu(_client: Client, query: CallbackQuery) -> None:
        uid = query.from_user.id
        action = query.data.split(":")[1]
        if action in ("health", "settings", "users", "ghtokens"):
            if not await ctx.is_admin(uid):
                await query.answer("Admin only", show_alert=True)
                return
        elif not await ctx.is_authorized(uid):
            await query.answer("Unauthorized", show_alert=True)
            return
        if action == "sync_all":
            await query.answer("Syncing enabled repositories...")
            owner_filter = None if await ctx.is_admin(uid) else uid
            repos = await ctx.store.list_repositories(only_enabled=True, owner_id=owner_filter)
            total = 0
            for r in repos:
                total += await ctx.monitor.sync_repository(r.repo_id)
            await safe_edit_or_reply(
                query,
                f"{e(':arrows_counterclockwise:')} <b>Sync Complete</b>\n\n"
                f"• Repositories checked: {len(repos)}\n"
                f"• New commits queued: {total}",
                reply_markup=back_to_menu_keyboard("menu:main"),
            )
            return
        await query.answer()
        if action == "main":
            is_admin = await ctx.is_admin(uid)
            await safe_edit_or_reply(
                query,
                _welcome_text(),
                reply_markup=main_menu_keyboard(is_admin=is_admin),
            )
        elif action == "health":
            await _send_health(query, ctx)
        elif action == "settings":
            await _send_settings(query, ctx)
        elif action == "users":
            await _send_users_menu(query, ctx)
        elif action == "ghtokens":
            await _send_github_tokens_menu(query, ctx)
        elif action == "help":
            await safe_edit_or_reply(
                query,
                _help_text(),
                reply_markup=back_to_menu_keyboard("menu:main"),
            )

    @bot.on_callback_query(filters.regex(r"^ghtokens:(.+)$"))
    async def cb_ghtokens(_client: Client, query: CallbackQuery) -> None:
        if not await ctx.is_admin(query.from_user.id):
            await query.answer("Admin only", show_alert=True)
            return
        parts = query.data.split(":")
        action = parts[1]
        if action == "add":
            await query.answer()
            await ctx.store.save_wizard_state(
                WizardState(
                    user_id=query.from_user.id,
                    chat_id=query.message.chat.id,
                    message_id=query.message.id,
                    wizard_type="settings",
                    step="awaiting_github_token",
                )
            )
            await safe_edit_or_reply(
                query,
                f"{e(':key:')} <b>Add GitHub API Token</b>\n\n"
                "Send a GitHub Personal Access Token to add it to the rotation pool "
                "(or send <code>clear</code> to remove all stored tokens).\n"
                "Your message will be deleted immediately after saving.",
                reply_markup=back_to_menu_keyboard("menu:ghtokens"),
            )
        elif action == "check_all":
            await query.answer("Checking all GitHub tokens...")
            app_settings = await ctx.store.get_settings()
            slots = await _sync_github_pool(ctx)
            removed = 0
            for slot in slots:
                ok, _detail, exp_at = await ctx.github.validate_token(slot.token)
                if ok:
                    slot.expires_at = exp_at
                else:
                    removed += 1
                    if slot.token_id == "legacy":
                        app_settings.encrypted_github_token = None
                    app_settings.encrypted_github_tokens = [
                        ent
                        for ent in app_settings.encrypted_github_tokens
                        if ent.get("token_id") != slot.token_id
                    ]
            if removed:
                await ctx.store.save_settings(app_settings)
                await _sync_github_pool(ctx)
            await _send_github_tokens_menu(query, ctx)
        elif action == "remove" and len(parts) > 2:
            tid = parts[2]
            app_settings = await ctx.store.get_settings()
            if tid == "legacy":
                app_settings.encrypted_github_token = None
            app_settings.encrypted_github_tokens = [
                ent for ent in app_settings.encrypted_github_tokens if ent.get("token_id") != tid
            ]
            await ctx.store.save_settings(app_settings)
            await _sync_github_pool(ctx)
            await query.answer(f"Removed token {tid}.")
            await _send_github_tokens_menu(query, ctx)

    @bot.on_callback_query(filters.regex(r"^users:(.+)$"))
    async def cb_users(client: Client, query: CallbackQuery) -> None:
        if not await ctx.is_admin(query.from_user.id):
            await query.answer("Admin only", show_alert=True)
            return
        parts = query.data.split(":")
        action = parts[1]
        if action in ("add_allowed", "add_admin"):
            await query.answer()
            step = "awaiting_allow_user_id" if action == "add_allowed" else "awaiting_add_admin_id"
            role_label = "Allowed User" if action == "add_allowed" else "Administrator"
            await _start_add_user_prompt(
                query,
                client,
                ctx,
                query.from_user.id,
                query.message.chat.id,
                step=step,
                role_label=role_label,
                message_id=query.message.id,
            )
        elif action == "remove_allowed" and len(parts) > 2:
            target_id = int(parts[2])
            app_settings = await ctx.store.get_settings()
            app_settings.allowed_user_ids = [
                uid for uid in app_settings.allowed_user_ids if uid != target_id
            ]
            await ctx.store.save_settings(app_settings)
            await query.answer(f"Removed user {target_id}.")
            await _send_users_menu(query, ctx)
        elif action == "remove_admin" and len(parts) > 2:
            target_id = int(parts[2])
            app_settings = await ctx.store.get_settings()
            if len(app_settings.admin_user_ids) <= 1:
                await query.answer("Cannot remove the last administrator.", show_alert=True)
                return
            app_settings.admin_user_ids = [
                uid for uid in app_settings.admin_user_ids if uid != target_id
            ]
            await ctx.store.save_settings(app_settings)
            await query.answer(f"Removed admin {target_id}.")
            await _send_users_menu(query, ctx)

    @bot.on_callback_query(filters.regex(r"^settings:(.+)$"))
    async def cb_settings(_client: Client, query: CallbackQuery) -> None:
        if not await ctx.is_admin(query.from_user.id):
            await query.answer("Unauthorized", show_alert=True)
            return
        action = query.data.split(":", 1)[1]
        app_settings = await ctx.store.get_settings()

        if action == "toggle_telegraph":
            app_settings.telegraph_enabled = not app_settings.telegraph_enabled
            await ctx.store.save_settings(app_settings)
            await query.answer("Telegraph setting updated.")
            await _send_settings(query, ctx)
        elif action == "cycle_interval":
            intervals = [30, 60, 120, 300, 600]
            cur = app_settings.default_monitoring_interval_seconds
            nxt = intervals[(intervals.index(cur) + 1) % len(intervals)] if cur in intervals else 60
            app_settings.default_monitoring_interval_seconds = nxt
            await ctx.store.save_settings(app_settings)
            await query.answer(f"Default interval: {nxt}s")
            await _send_settings(query, ctx)
        elif action == "cycle_downloads":
            choices = [1, 2, 3, 5]
            cur = app_settings.max_concurrent_downloads
            nxt = choices[(choices.index(cur) + 1) % len(choices)] if cur in choices else 3
            app_settings.max_concurrent_downloads = nxt
            await ctx.store.save_settings(app_settings)
            await query.answer(f"Max concurrent downloads: {nxt}")
            await _send_settings(query, ctx)
        elif action == "set_gh_token":
            if not await ctx.is_admin(query.from_user.id):
                await query.answer("Admin only", show_alert=True)
                return
            await query.answer()
            await ctx.store.save_wizard_state(
                WizardState(
                    user_id=query.from_user.id,
                    chat_id=query.message.chat.id,
                    message_id=query.message.id,
                    wizard_type="settings",
                    step="awaiting_github_token",
                )
            )
            await safe_edit_or_reply(
                query,
                "Send your GitHub Personal Access Token (or send <code>clear</code> to remove it).\n"
                "Your message will be deleted immediately after saving.",
                reply_markup=back_to_menu_keyboard("menu:settings"),
            )
        elif action == "check_gh_token":
            if not await ctx.is_admin(query.from_user.id):
                await query.answer("Admin only", show_alert=True)
                return
            token_to_check = None
            source = "none"
            if app_settings.encrypted_github_token:
                try:
                    token_to_check = ctx.crypto.decrypt(app_settings.encrypted_github_token)
                    source = "database"
                except Exception:
                    app_settings.encrypted_github_token = None
                    await ctx.store.save_settings(app_settings)
                    ctx.github.set_token(ctx.settings.github_token)
                    await query.answer("Stored token corrupted and removed.", show_alert=True)
                    await _send_settings(query, ctx)
                    return
            elif ctx.settings.github_token:
                token_to_check = ctx.settings.github_token
                source = "env"

            if not token_to_check:
                await query.answer("No GitHub token configured (60 req/hr unauthenticated).", show_alert=True)
                return

            ok, detail, _ = await ctx.github.validate_token(token_to_check)
            if not ok and source == "database":
                app_settings.encrypted_github_token = None
                await ctx.store.save_settings(app_settings)
                ctx.github.set_token(ctx.settings.github_token)
                await query.answer(f"Expired/invalid token removed: {detail[:140]}", show_alert=True)
                await _send_settings(query, ctx)
                return
            await query.answer(f"{'Valid' if ok else 'Invalid'} ({source}): {detail[:140]}", show_alert=True)
        elif action == "cycle_fallback":
            accounts = [a for a in await ctx.store.list_accounts() if a.status == AccountStatus.ACTIVE]
            ids = [None, *[a.account_id for a in accounts]]
            cur = app_settings.fallback_account_id
            nxt = ids[(ids.index(cur) + 1) % len(ids)] if cur in ids else None
            app_settings.fallback_account_id = nxt
            await ctx.store.save_settings(app_settings)
            await query.answer(f"Fallback account: {nxt or 'None'}")
            await _send_settings(query, ctx)

    @bot.on_callback_query(filters.regex(r"^noop$"))
    async def cb_noop(_client: Client, query: CallbackQuery) -> None:
        await query.answer()

    @bot.on_callback_query(filters.regex(r"^msg:delete$"))
    async def cb_delete_message(_client: Client, query: CallbackQuery) -> None:
        if not await ctx.is_authorized(query.from_user.id):
            await query.answer("Unauthorized", show_alert=True)
            return
        await query.answer()
        try:
            await query.message.delete()
        except Exception:
            pass


async def _send_health(target: Message | CallbackQuery, ctx: BotContext) -> None:
    snap = ctx.health.snapshot()
    accounts = await ctx.store.list_accounts()
    active_acc = sum(1 for a in accounts if a.status == AccountStatus.ACTIVE)
    repos = await ctx.store.list_repositories()
    enabled_repos = sum(1 for r in repos if r.enabled)
    task_counts = await ctx.store.count_tasks_by_status()

    text = format_health_report(
        health=snap,
        rate_limit=ctx.github.rate_limit,
        task_counts=task_counts,
        active_accounts=active_acc,
        total_accounts=len(accounts),
        enabled_repos=enabled_repos,
        total_repos=len(repos),
    )
    kb = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(f"{e(':arrows_counterclockwise:')} Refresh", callback_data="menu:health")],
            [InlineKeyboardButton(f"{e(':arrow_left:')} Back", callback_data="menu:main")],
        ]
    )
    await safe_edit_or_reply(target, text, reply_markup=kb)


def _select_users_reply_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        [
            [
                KeyboardButton(
                    "👥 Select Users",
                    request_users=KeyboardButtonRequestUsers(
                        button_id=10,
                        user_is_bot=False,
                        max_quantity=10,
                        request_name=True,
                        request_username=True,
                    ),
                ),
                KeyboardButton("Cancel"),
            ]
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
        placeholder="Tap Select Users or enter @username / ID...",
    )


async def _start_add_user_prompt(
    target: Message | CallbackQuery,
    client: Client,
    ctx: BotContext,
    user_id: int,
    chat_id: int,
    *,
    step: str,
    role_label: str,
    message_id: int | None = None,
) -> None:
    await ctx.store.save_wizard_state(
        WizardState(
            user_id=user_id,
            chat_id=chat_id,
            message_id=message_id,
            wizard_type="access",
            step=step,
        )
    )
    await safe_edit_or_reply(
        target,
        f"{e(':shield:')} <b>Add {role_label}</b>\n\n"
        "• Tap <b>👥 Select Users</b> in the keyboard below to pick user(s) from Telegram,\n"
        "• Or send their <b>@username</b> (e.g. <code>@username</code>),\n"
        "• Or send their numeric Telegram <b>user ID</b> / forward a message from them:",
        reply_markup=back_to_menu_keyboard("menu:users"),
    )
    await client.send_message(
        chat_id=chat_id,
        text="👇 Tap <b>👥 Select Users</b> to open Telegram's user selector, or type an @username / ID:",
        parse_mode=ParseMode.HTML,
        reply_markup=_select_users_reply_kb(),
    )


async def _send_users_menu(target: Message | CallbackQuery, ctx: BotContext) -> None:
    s = await ctx.store.get_settings()
    admins_str = "\n".join(f"• <code>{uid}</code> (Admin)" for uid in s.admin_user_ids) or "None"
    allowed_str = "\n".join(f"• <code>{uid}</code> (Allowed User)" for uid in s.allowed_user_ids) or "None"
    text = (
        f"{e(':shield:')} <b>Bot Access &amp; Users</b>\n\n"
        f"<b>Administrators ({len(s.admin_user_ids)}):</b>\n{admins_str}\n\n"
        f"<b>Allowed Users ({len(s.allowed_user_ids)}):</b>\n{allowed_str}"
    )
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(f"{e(':plus:')} Allow User", callback_data="users:add_allowed"),
            InlineKeyboardButton(f"{e(':plus:')} Add Admin", callback_data="users:add_admin"),
        ]
    ]
    for uid in s.allowed_user_ids[:10]:
        rows.append(
            [InlineKeyboardButton(f"Revoke User {uid}", callback_data=f"users:remove_allowed:{uid}")]
        )
    if len(s.admin_user_ids) > 1:
        for uid in s.admin_user_ids[:10]:
            rows.append(
                [InlineKeyboardButton(f"Remove Admin {uid}", callback_data=f"users:remove_admin:{uid}")]
            )
    rows.append([InlineKeyboardButton(f"{e(':arrow_left:')} Back", callback_data="menu:main")])
    await safe_edit_or_reply(target, text, reply_markup=InlineKeyboardMarkup(rows))


async def _sync_github_pool(ctx: BotContext):
    app_settings = await ctx.store.get_settings()
    slots = build_token_slots(
        encrypted_tokens=app_settings.encrypted_github_tokens,
        legacy_encrypted_token=app_settings.encrypted_github_token,
        env_token=ctx.settings.github_token,
        decrypt_fn=ctx.crypto.decrypt,
    )
    ctx.github.set_tokens(slots)
    return slots


async def clear_github_token_pool(ctx: BotContext) -> None:
    app_settings = await ctx.store.get_settings()
    app_settings.encrypted_github_token = None
    app_settings.encrypted_github_tokens = []
    await ctx.store.save_settings(app_settings)
    await _sync_github_pool(ctx)


async def add_github_token_to_pool(ctx: BotContext, token_val: str) -> tuple[bool, str]:
    """Validate, deduplicate, encrypt, and append a GitHub token to the rotation pool."""
    existing_slots = await _sync_github_pool(ctx)
    for s in existing_slots:
        if s.token == token_val:
            return False, f"⚠️ This GitHub token is already in the pool as <code>{html.escape(s.token_id)}</code>."

    ok, detail, _ = await ctx.github.validate_token(token_val)
    if not ok:
        return False, f"❌ <b>GitHub token rejected (not saved):</b>\n{html.escape(detail)}"

    app_settings = await ctx.store.get_settings()
    token_id = f"ght_{secrets.token_hex(3)}"
    app_settings.encrypted_github_tokens.append(
        {
            "token_id": token_id,
            "label": f"Token #{len(app_settings.encrypted_github_tokens) + 1}",
            "encrypted_token": ctx.crypto.encrypt(token_val),
        }
    )
    await ctx.store.save_settings(app_settings)
    slots = await _sync_github_pool(ctx)
    return True, (
        f"✅ Added GitHub API token <code>{token_id}</code>.\n"
        f"{html.escape(detail)}\n"
        f"Active pool size: {len(slots)} token(s)."
    )


async def _send_github_tokens_menu(target: Message | CallbackQuery, ctx: BotContext) -> None:
    slots = await _sync_github_pool(ctx)
    lines = [
        f"{e(':key:')} <b>GitHub API Token Pool ({len(slots)} active)</b>",
        "",
        "Multiple tokens automatically rotate when one reaches its rate limit.",
        "",
    ]
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(f"{e(':plus:')} Add Token", callback_data="ghtokens:add"),
            InlineKeyboardButton(f"{e(':arrows_counterclockwise:')} Validate All", callback_data="ghtokens:check_all"),
        ]
    ]
    if not slots:
        lines.append("<i>No tokens configured (using 60 req/hr unauthenticated limit).</i>")
    else:
        for slot in slots:
            exp = (
                f" | Exp: {slot.expires_at.strftime('%Y-%m-%d')}"
                if slot.expires_at
                else ""
            )
            lines.append(
                f"• <code>{html.escape(slot.token_id)}</code> ({html.escape(slot.label)}) — "
                f"{slot.remaining}/{slot.limit}{exp}"
            )
            if slot.token_id != "env":
                rows.append(
                    [
                        InlineKeyboardButton(
                            f"Remove {slot.label} ({slot.token_id})",
                            callback_data=f"ghtokens:remove:{slot.token_id}",
                        )
                    ]
                )

    rows.append([InlineKeyboardButton(f"{e(':arrow_left:')} Back", callback_data="menu:main")])
    await safe_edit_or_reply(target, "\n".join(lines), reply_markup=InlineKeyboardMarkup(rows))


async def _send_settings(target: Message | CallbackQuery, ctx: BotContext) -> None:
    s = await ctx.store.get_settings()
    gh_status = "Configured" if (s.encrypted_github_token or ctx.settings.github_token) else "Not set"
    fallback_str = html.escape(s.fallback_account_id) if s.fallback_account_id else "None"
    text = (
        f"{e(':gear:')} <b>Application Settings</b>\n\n"
        f"• <b>Default Monitor Interval:</b> {s.default_monitoring_interval_seconds}s\n"
        f"• <b>Max Concurrent Downloads:</b> {s.max_concurrent_downloads}\n"
        f"• <b>Telegraph Publishing:</b> {'Enabled' if s.telegraph_enabled else 'Disabled'}\n"
        f"• <b>GitHub API Token:</b> {gh_status}\n"
        f"• <b>Fallback Account:</b> <code>{fallback_str}</code>\n"
        f"• <b>Admins:</b> {len(s.admin_user_ids)}"
    )
    kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    f"Interval: {s.default_monitoring_interval_seconds}s",
                    callback_data="settings:cycle_interval",
                ),
                InlineKeyboardButton(
                    f"Downloads: {s.max_concurrent_downloads}",
                    callback_data="settings:cycle_downloads",
                ),
            ],
            [
                InlineKeyboardButton(
                    f"Telegraph: {'ON' if s.telegraph_enabled else 'OFF'}",
                    callback_data="settings:toggle_telegraph",
                ),
                InlineKeyboardButton(
                    f"Fallback: {s.fallback_account_id or 'None'}",
                    callback_data="settings:cycle_fallback",
                ),
            ],
            [
                InlineKeyboardButton("Manage GitHub Tokens", callback_data="menu:ghtokens"),
                InlineKeyboardButton("Check Tokens", callback_data="ghtokens:check_all"),
            ],
            [InlineKeyboardButton(f"{e(':arrow_left:')} Back", callback_data="menu:main")],
        ]
    )
    await safe_edit_or_reply(target, text, reply_markup=kb)


def _select_users_reply_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        [
            [
                KeyboardButton(
                    "👥 Select Users",
                    request_users=KeyboardButtonRequestUsers(
                        button_id=10,
                        user_is_bot=False,
                        max_quantity=10,
                        request_name=True,
                        request_username=True,
                    ),
                ),
                KeyboardButton("Cancel"),
            ]
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
        placeholder="Tap Select Users or enter @username / ID...",
    )


async def _start_add_user_prompt(
    target: Message | CallbackQuery,
    client: Client,
    ctx: BotContext,
    user_id: int,
    chat_id: int,
    *,
    step: str,
    role_label: str,
    message_id: int | None = None,
) -> None:
    await ctx.store.save_wizard_state(
        WizardState(
            user_id=user_id,
            chat_id=chat_id,
            message_id=message_id,
            wizard_type="access",
            step=step,
        )
    )
    await safe_edit_or_reply(
        target,
        f"{e(':shield:')} <b>Add {role_label}</b>\n\n"
        "• Tap <b>👥 Select Users</b> in the keyboard below to pick user(s) from Telegram,\n"
        "• Or send their <b>@username</b> (e.g. <code>@username</code>),\n"
        "• Or send their numeric Telegram <b>user ID</b> / forward a message from them:",
        reply_markup=back_to_menu_keyboard("menu:users"),
    )
    await client.send_message(
        chat_id=chat_id,
        text="👇 Tap <b>👥 Select Users</b> to open Telegram's user selector, or type an @username / ID:",
        parse_mode=ParseMode.HTML,
        reply_markup=_select_users_reply_kb(),
    )


async def _send_users_menu(target: Message | CallbackQuery, ctx: BotContext) -> None:
    s = await ctx.store.get_settings()
    admins_str = "\n".join(f"• <code>{uid}</code> (Admin)" for uid in s.admin_user_ids) or "None"
    allowed_str = "\n".join(f"• <code>{uid}</code> (Allowed User)" for uid in s.allowed_user_ids) or "None"
    text = (
        f"{e(':shield:')} <b>Bot Access &amp; Users</b>\n\n"
        f"<b>Administrators ({len(s.admin_user_ids)}):</b>\n{admins_str}\n\n"
        f"<b>Allowed Users ({len(s.allowed_user_ids)}):</b>\n{allowed_str}"
    )
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(f"{e(':plus:')} Allow User", callback_data="users:add_allowed"),
            InlineKeyboardButton(f"{e(':plus:')} Add Admin", callback_data="users:add_admin"),
        ]
    ]
    for uid in s.allowed_user_ids[:10]:
        rows.append(
            [InlineKeyboardButton(f"Revoke User {uid}", callback_data=f"users:remove_allowed:{uid}")]
        )
    if len(s.admin_user_ids) > 1:
        for uid in s.admin_user_ids[:10]:
            rows.append(
                [InlineKeyboardButton(f"Remove Admin {uid}", callback_data=f"users:remove_admin:{uid}")]
            )
    rows.append([InlineKeyboardButton(f"{e(':arrow_left:')} Back", callback_data="menu:main")])
    await safe_edit_or_reply(target, text, reply_markup=InlineKeyboardMarkup(rows))


async def _sync_github_pool(ctx: BotContext):
    app_settings = await ctx.store.get_settings()
    slots = build_token_slots(
        encrypted_tokens=app_settings.encrypted_github_tokens,
        legacy_encrypted_token=app_settings.encrypted_github_token,
        env_token=ctx.settings.github_token,
        decrypt_fn=ctx.crypto.decrypt,
    )
    ctx.github.set_tokens(slots)
    return slots


async def clear_github_token_pool(ctx: BotContext) -> None:
    app_settings = await ctx.store.get_settings()
    app_settings.encrypted_github_token = None
    app_settings.encrypted_github_tokens = []
    await ctx.store.save_settings(app_settings)
    await _sync_github_pool(ctx)


async def add_github_token_to_pool(ctx: BotContext, token_val: str) -> tuple[bool, str]:
    """Validate, deduplicate, encrypt, and append a GitHub token to the rotation pool."""
    existing_slots = await _sync_github_pool(ctx)
    for s in existing_slots:
        if s.token == token_val:
            return False, f"⚠️ This GitHub token is already in the pool as <code>{html.escape(s.token_id)}</code>."

    ok, detail, _ = await ctx.github.validate_token(token_val)
    if not ok:
        return False, f"❌ <b>GitHub token rejected (not saved):</b>\n{html.escape(detail)}"

    app_settings = await ctx.store.get_settings()
    token_id = f"ght_{secrets.token_hex(3)}"
    app_settings.encrypted_github_tokens.append(
        {
            "token_id": token_id,
            "label": f"Token #{len(app_settings.encrypted_github_tokens) + 1}",
            "encrypted_token": ctx.crypto.encrypt(token_val),
        }
    )
    await ctx.store.save_settings(app_settings)
    slots = await _sync_github_pool(ctx)
    return True, (
        f"✅ Added GitHub API token <code>{token_id}</code>.\n"
        f"{html.escape(detail)}\n"
        f"Active pool size: {len(slots)} token(s)."
    )


async def _send_github_tokens_menu(target: Message | CallbackQuery, ctx: BotContext) -> None:
    slots = await _sync_github_pool(ctx)
    lines = [
        f"{e(':key:')} <b>GitHub API Token Pool ({len(slots)} active)</b>",
        "",
        "Multiple tokens automatically rotate when one reaches its rate limit.",
        "",
    ]
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(f"{e(':plus:')} Add Token", callback_data="ghtokens:add"),
            InlineKeyboardButton(f"{e(':arrows_counterclockwise:')} Validate All", callback_data="ghtokens:check_all"),
        ]
    ]
    if not slots:
        lines.append("<i>No tokens configured (using 60 req/hr unauthenticated limit).</i>")
    else:
        for slot in slots:
            exp = (
                f" | Exp: {slot.expires_at.strftime('%Y-%m-%d')}"
                if slot.expires_at
                else ""
            )
            lines.append(
                f"• <code>{html.escape(slot.token_id)}</code> ({html.escape(slot.label)}) — "
                f"{slot.remaining}/{slot.limit}{exp}"
            )
            if slot.token_id != "env":
                rows.append(
                    [
                        InlineKeyboardButton(
                            f"Remove {slot.label} ({slot.token_id})",
                            callback_data=f"ghtokens:remove:{slot.token_id}",
                        )
                    ]
                )

    rows.append([InlineKeyboardButton(f"{e(':arrow_left:')} Back", callback_data="menu:main")])
    await safe_edit_or_reply(target, "\n".join(lines), reply_markup=InlineKeyboardMarkup(rows))

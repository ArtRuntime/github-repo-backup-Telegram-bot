"""Telegram user account management commands and inline callbacks."""

from __future__ import annotations

import html

from pyrogram import Client, filters
from pyrogram.errors import BadRequest
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.bot.context import BotContext, safe_edit_or_reply
from app.bot.formatters import e, format_account_details
from app.bot.keyboards import back_to_menu_keyboard, confirm_keyboard, paginated_buttons
from app.models.account import AccountStatus, AuthSessionPurpose


def register_account_handlers(bot: Client, ctx: BotContext) -> None:
    @bot.on_message(filters.command("adduseraccount"))
    async def cmd_add_account(_client: Client, message: Message) -> None:
        if not await ctx.is_admin(message.from_user.id if message.from_user else None):
            return
        await _start_auth_link(message, ctx, message.from_user.id, message.chat.id)

    @bot.on_message(filters.command(["useraccounts", "accountstatus"]))
    async def cmd_list_accounts(_client: Client, message: Message) -> None:
        if not await ctx.is_admin(message.from_user.id if message.from_user else None):
            return
        await _send_accounts_list(message, ctx, page=0)

    @bot.on_message(filters.command("pauseuseraccount"))
    async def cmd_pause_account(_client: Client, message: Message) -> None:
        if not await ctx.is_admin(message.from_user.id if message.from_user else None):
            return
        parts = message.text.split(maxsplit=1)
        if len(parts) < 2:
            await safe_edit_or_reply(message, "Usage: <code>/pauseuseraccount &lt;account_id&gt;</code>")
            return
        ok = await ctx.account_manager.pause_account(parts[1].strip())
        await safe_edit_or_reply(
            message,
            f"{e(':pause_button:')} Account paused." if ok else "Account not found.",
        )

    @bot.on_message(filters.command("resumeuseraccount"))
    async def cmd_resume_account(_client: Client, message: Message) -> None:
        if not await ctx.is_admin(message.from_user.id if message.from_user else None):
            return
        parts = message.text.split(maxsplit=1)
        if len(parts) < 2:
            await safe_edit_or_reply(message, "Usage: <code>/resumeuseraccount &lt;account_id&gt;</code>")
            return
        ok = await ctx.account_manager.resume_account(parts[1].strip())
        await safe_edit_or_reply(
            message,
            f"{e(':play_button:')} Account resumed." if ok else "Failed to resume account (check status/reauth).",
        )

    @bot.on_message(filters.command("setdefaultaccount"))
    async def cmd_set_default(_client: Client, message: Message) -> None:
        if not await ctx.is_admin(message.from_user.id if message.from_user else None):
            return
        parts = message.text.split(maxsplit=1)
        if len(parts) < 2:
            await safe_edit_or_reply(message, "Usage: <code>/setdefaultaccount &lt;account_id&gt;</code>")
            return
        ok = await ctx.store.set_default_account(parts[1].strip())
        await safe_edit_or_reply(
            message,
            f"{e(':star:')} Default uploading account updated." if ok else "Account not found.",
        )

    @bot.on_message(filters.command(["reauthaccount", "loginuseraccount"]))
    async def cmd_reauth(_client: Client, message: Message) -> None:
        if not await ctx.is_admin(message.from_user.id if message.from_user else None):
            return
        parts = message.text.split(maxsplit=1)
        if len(parts) < 2:
            if message.text.startswith("/loginuseraccount"):
                await _start_auth_link(message, ctx, message.from_user.id, message.chat.id)
                return
            await safe_edit_or_reply(message, "Usage: <code>/reauthaccount &lt;account_id&gt;</code>")
            return
        acc_id = parts[1].strip()
        acc = await ctx.store.get_account(acc_id)
        if not acc:
            await safe_edit_or_reply(message, "Account not found.")
            return
        await _start_auth_link(
            message,
            ctx,
            message.from_user.id,
            message.chat.id,
            purpose=AuthSessionPurpose.REAUTH,
            target_account_id=acc_id,
        )

    @bot.on_message(filters.command(["checkaccount", "validateaccount"]))
    async def cmd_check_account(_client: Client, message: Message) -> None:
        if not await ctx.is_admin(message.from_user.id if message.from_user else None):
            return
        parts = message.text.split(maxsplit=1)
        if len(parts) < 2:
            await safe_edit_or_reply(message, "Usage: <code>/checkaccount &lt;account_id&gt;</code>")
            return
        acc_id = parts[1].strip()
        ok, detail = await ctx.account_manager.validate_account(acc_id)
        icon = "✅" if ok else "⚠️"
        await safe_edit_or_reply(
            message,
            f"{icon} <b>Session Check (<code>{html.escape(acc_id)}</code>):</b>\n{html.escape(detail)}",
            reply_markup=back_to_menu_keyboard(f"acc:view:{acc_id}"),
        )

    @bot.on_message(filters.command("logoutuseraccount"))
    async def cmd_logout_account(_client: Client, message: Message) -> None:
        if not await ctx.is_admin(message.from_user.id if message.from_user else None):
            return
        parts = message.text.split(maxsplit=1)
        if len(parts) < 2:
            await safe_edit_or_reply(message, "Usage: <code>/logoutuseraccount &lt;account_id&gt;</code>")
            return
        acc_id = parts[1].strip()
        acc = await ctx.store.get_account(acc_id)
        if not acc:
            await safe_edit_or_reply(message, "Account not found.")
            return
        await safe_edit_or_reply(
            message,
            f"{e(':warning:')} Log out Telegram session for <code>{html.escape(acc.account_id)}</code> "
            f"({html.escape(acc.display_name)})?\n\n"
            "Repository assignments and statistics will be kept; you can log back in anytime.",
            reply_markup=confirm_keyboard(f"acc:logout_confirm:{acc.account_id}", f"acc:view:{acc.account_id}"),
        )

    @bot.on_message(filters.command("removeuseraccount"))
    async def cmd_remove(_client: Client, message: Message) -> None:
        if not await ctx.is_admin(message.from_user.id if message.from_user else None):
            return
        parts = message.text.split(maxsplit=1)
        if len(parts) < 2:
            await safe_edit_or_reply(message, "Usage: <code>/removeuseraccount &lt;account_id&gt;</code>")
            return
        acc_id = parts[1].strip()
        acc = await ctx.store.get_account(acc_id)
        if not acc:
            await safe_edit_or_reply(message, "Account not found.")
            return
        await safe_edit_or_reply(
            message,
            f"{e(':warning:')} Disconnect and permanently remove account "
            f"<code>{html.escape(acc.account_id)}</code> ({html.escape(acc.display_name)})?",
            reply_markup=confirm_keyboard(f"acc:remove_confirm:{acc.account_id}", f"acc:view:{acc.account_id}"),
        )

    @bot.on_callback_query(filters.regex(r"^menu:accounts:(\d+)$"))
    async def cb_accounts_list(_client: Client, query: CallbackQuery) -> None:
        if not await ctx.is_admin(query.from_user.id):
            await query.answer("Unauthorized", show_alert=True)
            return
        page = int(query.data.split(":")[2])
        await query.answer()
        await _send_accounts_list(query, ctx, page=page)

    @bot.on_callback_query(filters.regex(r"^acc:(.+)$"))
    async def cb_account_action(_client: Client, query: CallbackQuery) -> None:
        if not await ctx.is_admin(query.from_user.id):
            await query.answer("Unauthorized", show_alert=True)
            return
        parts = query.data.split(":")
        action = parts[1]

        if action == "add":
            await query.answer()
            await _start_auth_link(query, ctx, query.from_user.id, query.message.chat.id)
            return

        acc_id = parts[2] if len(parts) > 2 else ""
        if action == "view":
            await query.answer()
            await _send_account_detail(query, ctx, acc_id)
        elif action == "pause":
            await ctx.account_manager.pause_account(acc_id)
            await query.answer("Account paused.")
            await _send_account_detail(query, ctx, acc_id)
        elif action == "resume":
            ok = await ctx.account_manager.resume_account(acc_id)
            await query.answer("Resumed." if ok else "Resume failed; reauth may be required.", show_alert=not ok)
            await _send_account_detail(query, ctx, acc_id)
        elif action == "default":
            await ctx.store.set_default_account(acc_id)
            await query.answer("Default account updated.")
            await _send_account_detail(query, ctx, acc_id)
        elif action == "check":
            ok, detail = await ctx.account_manager.validate_account(acc_id)
            await query.answer(detail[:180], show_alert=True)
            await _send_account_detail(query, ctx, acc_id)
        elif action == "logout":
            await query.answer()
            await safe_edit_or_reply(
                query,
                f"{e(':warning:')} Log out session for <code>{html.escape(acc_id)}</code>?\n"
                "You can log back in later with /loginuseraccount.",
                reply_markup=confirm_keyboard(f"acc:logout_confirm:{acc_id}", f"acc:view:{acc_id}"),
            )
        elif action == "logout_confirm":
            ok, detail = await ctx.account_manager.logout_account(acc_id)
            await query.answer(detail[:180], show_alert=True)
            await _send_account_detail(query, ctx, acc_id)
        elif action == "reauth":
            await query.answer()
            await _start_auth_link(
                query,
                ctx,
                query.from_user.id,
                query.message.chat.id,
                purpose=AuthSessionPurpose.REAUTH,
                target_account_id=acc_id,
            )
        elif action == "cancel_auth":
            await ctx.account_manager.cancel_auth_session(acc_id, edit_bot_message=False)
            await query.answer("Login session cancelled.")
            await _send_accounts_list(query, ctx, page=0)
        elif action == "remove":
            await query.answer()
            await safe_edit_or_reply(
                query,
                f"{e(':warning:')} Remove account <code>{html.escape(acc_id)}</code>?",
                reply_markup=confirm_keyboard(f"acc:remove_confirm:{acc_id}", f"acc:view:{acc_id}"),
            )
        elif action == "remove_confirm":
            await ctx.account_manager.remove_account(acc_id)
            await query.answer("Account removed.")
            await _send_accounts_list(query, ctx, page=0)


async def _start_auth_link(
    target: Message | CallbackQuery,
    ctx: BotContext,
    admin_id: int,
    chat_id: int,
    *,
    purpose: AuthSessionPurpose = AuthSessionPurpose.ADD,
    target_account_id: str | None = None,
) -> None:
    session = await ctx.account_manager.create_auth_session(
        admin_id=admin_id,
        notify_chat_id=chat_id,
        purpose=purpose,
        target_account_id=target_account_id,
    )
    login_url = f"{ctx.settings.public_base_url}/auth/{session.token}"
    ttl_sec = max(60.0, (session.expires_at - session.created_at).total_seconds())
    ttl_min = max(1, round(ttl_sec / 60))

    base_rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(f"{e(':cross_mark:')} Cancel", callback_data=f"acc:cancel_auth:{session.token}"),
            InlineKeyboardButton(f"{e(':arrow_left:')} Back", callback_data=f"acc:cancel_auth:{session.token}"),
        ]
    ]
    rows: list[list[InlineKeyboardButton]] = []
    if login_url.startswith(("https://", "http://")):
        rows.append([InlineKeyboardButton(f"{e(':lock:')} Open Login Session", url=login_url)])
    rows.extend(base_rows)

    title = "Reauthenticate Telegram Account" if purpose == AuthSessionPurpose.REAUTH else "Connect Telegram User Account"
    text = (
        f"{e(':key:')} <b>{title}</b>\n\n"
        f"Open the single-use secure login link below within <b>{ttl_min} minute{'s' if ttl_min != 1 else ''}</b>:\n"
        f"<code>{html.escape(login_url)}</code>\n\n"
        f"{e(':shield:')} <i>Never send phone numbers, OTP codes, or 2FA passwords in Telegram chat.</i>"
    )
    try:
        sent_msg = await safe_edit_or_reply(target, text, reply_markup=InlineKeyboardMarkup(rows))
    except BadRequest as exc:
        if "BUTTON_URL_INVALID" in str(exc) or "URL" in str(exc).upper():
            sent_msg = await safe_edit_or_reply(target, text, reply_markup=InlineKeyboardMarkup(base_rows))
        else:
            raise
    if sent_msg is not None:
        await ctx.account_manager.register_auth_message(session.token, sent_msg.id, ttl_sec)


async def _send_accounts_list(target: Message | CallbackQuery, ctx: BotContext, page: int) -> None:
    accounts = await ctx.store.list_accounts()
    if not accounts:
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton(f"{e(':key:')} Add Telegram Account", callback_data="acc:add")],
                [InlineKeyboardButton(f"{e(':arrow_left:')} Back", callback_data="menu:main")],
            ]
        )
        await safe_edit_or_reply(
            target,
            f"{e(':bust_in_silhouette:')} <b>Connected Accounts</b>\n\nNo Telegram user accounts connected yet.",
            reply_markup=kb,
        )
        return

    items: list[tuple[str, str]] = []
    for acc in accounts:
        status_icon = {
            AccountStatus.ACTIVE: e(":green_circle:"),
            AccountStatus.PAUSED: e(":pause_button:"),
            AccountStatus.REAUTH_REQUIRED: e(":warning:"),
            AccountStatus.ERROR: e(":red_circle:"),
        }.get(acc.status, "")
        star = f" {e(':star:')}" if acc.is_default else ""
        items.append((f"{status_icon} {acc.display_name}{star} ({acc.account_id})", f"acc:view:{acc.account_id}"))

    kb = paginated_buttons(
        items,
        page=page,
        per_page=6,
        page_prefix="menu:accounts",
        back_callback="menu:main",
        extra_rows=[[InlineKeyboardButton(f"{e(':key:')} Add Account", callback_data="acc:add")]],
    )
    await safe_edit_or_reply(
        target,
        f"{e(':bust_in_silhouette:')} <b>Connected Telegram Accounts ({len(accounts)})</b>\n"
        "Select an account to view details or manage it:",
        reply_markup=kb,
    )


async def _send_account_detail(target: Message | CallbackQuery, ctx: BotContext, account_id: str) -> None:
    acc = await ctx.store.get_account(account_id)
    if not acc:
        await safe_edit_or_reply(target, "Account not found.", reply_markup=back_to_menu_keyboard("menu:accounts:0"))
        return

    assigned = await ctx.store.list_repositories_for_account(account_id)
    runtime = ctx.account_manager.get_runtime(account_id)
    active = runtime.active_tasks if runtime else {}
    text = format_account_details(acc, assigned, active)

    rows: list[list[InlineKeyboardButton]] = []
    toggle_btn = (
        InlineKeyboardButton(f"{e(':pause_button:')} Pause", callback_data=f"acc:pause:{account_id}")
        if acc.status == AccountStatus.ACTIVE
        else InlineKeyboardButton(f"{e(':play_button:')} Resume", callback_data=f"acc:resume:{account_id}")
    )
    row1 = [toggle_btn]
    if not acc.is_default:
        row1.append(InlineKeyboardButton(f"{e(':star:')} Set Default", callback_data=f"acc:default:{account_id}"))
    rows.append(row1)
    rows.append(
        [
            InlineKeyboardButton(f"{e(':check_mark_button:')} Validate Session", callback_data=f"acc:check:{account_id}"),
            InlineKeyboardButton(f"{e(':key:')} Login / Reauth", callback_data=f"acc:reauth:{account_id}"),
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(f"{e(':door:')} Logout", callback_data=f"acc:logout:{account_id}"),
            InlineKeyboardButton(f"{e(':wastebasket:')} Remove", callback_data=f"acc:remove:{account_id}"),
        ]
    )
    rows.append([InlineKeyboardButton(f"{e(':arrow_left:')} Back", callback_data="menu:accounts:0")])

    await safe_edit_or_reply(target, text, reply_markup=InlineKeyboardMarkup(rows))

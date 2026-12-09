"""Commands and callbacks for /sync, /archive, /history, and active/pending/failed tasks."""

from __future__ import annotations

import html

from pyrogram import Client, filters
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.bot.context import BotContext, safe_edit_or_reply
from app.bot.formatters import e, format_archive_history_item
from app.bot.keyboards import back_to_menu_keyboard
from app.models.task import TaskStatus


def register_task_handlers(bot: Client, ctx: BotContext) -> None:
    @bot.on_message(filters.command("sync"))
    async def cmd_sync(_client: Client, message: Message) -> None:
        if not await ctx.is_authorized(message.from_user.id if message.from_user else None):
            return
        parts = message.text.split(maxsplit=1)
        if len(parts) == 2:
            repo_id = parts[1].strip()
            repo = await ctx.store.get_repository(repo_id)
            if not repo:
                await safe_edit_or_reply(message, "Repository not found.")
                return
            queued = await ctx.monitor.sync_repository(repo_id)
            await safe_edit_or_reply(
                message,
                f"{e(':arrows_counterclockwise:')} Synced <b>{html.escape(repo.full_name)}</b>: "
                f"{queued} new commit(s) queued.",
            )
        else:
            repos = await ctx.store.list_repositories(only_enabled=True)
            total = 0
            for r in repos:
                total += await ctx.monitor.sync_repository(r.repo_id)
            await safe_edit_or_reply(
                message,
                f"{e(':arrows_counterclockwise:')} Synced {len(repos)} repository(s): "
                f"{total} new commit(s) queued.",
            )

    @bot.on_message(filters.command("archive"))
    async def cmd_archive(_client: Client, message: Message) -> None:
        if not await ctx.is_authorized(message.from_user.id if message.from_user else None):
            return
        parts = message.text.split()
        if len(parts) < 3:
            await safe_edit_or_reply(
                message, "Usage: <code>/archive &lt;repo_id&gt; &lt;commit_sha&gt; [branch]</code>"
            )
            return
        repo_id = parts[1].strip()
        sha = parts[2].strip()
        repo = await ctx.store.get_repository(repo_id)
        if not repo:
            await safe_edit_or_reply(message, "Repository not found.")
            return
        branch = parts[3].strip() if len(parts) >= 4 else repo.default_branch
        try:
            task = await ctx.monitor.archive_specific_commit(repo_id, branch, sha)
            if task:
                await safe_edit_or_reply(
                    message,
                    f"{e(':package:')} Queued manual archive for <b>{html.escape(repo.full_name)}</b> "
                    f"@ <code>{html.escape(task.short_sha)}</code> (Task <code>{task.task_id}</code>).",
                )
        except Exception as exc:
            await safe_edit_or_reply(message, f"❌ Failed to queue commit: {html.escape(str(exc))}")

    @bot.on_message(filters.command("history"))
    async def cmd_history(_client: Client, message: Message) -> None:
        if not await ctx.is_authorized(message.from_user.id if message.from_user else None):
            return
        parts = message.text.split(maxsplit=1)
        repo_id = parts[1].strip() if len(parts) == 2 else None
        await _send_history(message, ctx, page=0, repo_id=repo_id)

    @bot.on_callback_query(filters.regex(r"^menu:history:(\d+)$"))
    async def cb_history(_client: Client, query: CallbackQuery) -> None:
        if not await ctx.is_authorized(query.from_user.id):
            await query.answer("Unauthorized", show_alert=True)
            return
        page = int(query.data.split(":")[2])
        await query.answer()
        await _send_history(query, ctx, page=page)

    @bot.on_callback_query(filters.regex(r"^menu:tasks:(\d+)$"))
    async def cb_tasks(_client: Client, query: CallbackQuery) -> None:
        if not await ctx.is_authorized(query.from_user.id):
            await query.answer("Unauthorized", show_alert=True)
            return
        await query.answer()
        await _send_tasks_overview(query, ctx)

    @bot.on_callback_query(filters.regex(r"^tasks:(retry_failed|cancel_pending)$"))
    async def cb_task_actions(_client: Client, query: CallbackQuery) -> None:
        if not await ctx.is_authorized(query.from_user.id):
            await query.answer("Unauthorized", show_alert=True)
            return
        action = query.data.split(":")[1]
        if action == "retry_failed":
            failed = await ctx.store.list_tasks_by_status([TaskStatus.FAILED], limit=50)
            count = 0
            for t in failed:
                await ctx.store.update_task_fields(
                    t.task_id, {"status": TaskStatus.PENDING.value, "last_error": None}
                )
                t.status = TaskStatus.PENDING
                if await ctx.account_manager.enqueue_task(t):
                    count += 1
            await query.answer(f"Re-queued {count} failed task(s).")
        elif action == "cancel_pending":
            pending = await ctx.store.list_tasks_by_status([TaskStatus.PENDING], limit=100)
            for t in pending:
                await ctx.store.update_task_fields(t.task_id, {"status": TaskStatus.CANCELLED.value})
            await query.answer(f"Cancelled {len(pending)} pending task(s).")
        await _send_tasks_overview(query, ctx)


async def _send_history(
    target: Message | CallbackQuery, ctx: BotContext, *, page: int, repo_id: str | None = None
) -> None:
    per_page = 5
    records, total = await ctx.store.list_archive_history(
        repo_id=repo_id, skip=page * per_page, limit=per_page
    )
    if not records:
        await safe_edit_or_reply(
            target,
            f"{e(':scroll:')} <b>Archive History</b>\n\nNo archives recorded yet.",
            reply_markup=back_to_menu_keyboard(),
        )
        return

    body = "\n\n".join(format_archive_history_item(r) for r in records)
    total_pages = max(1, (total + per_page - 1) // per_page)
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀ Prev", callback_data=f"menu:history:{page - 1}"))
    nav.append(InlineKeyboardButton(f"{page + 1}/{total_pages}", callback_data="noop"))
    if page < total_pages - 1:
        nav.append(InlineKeyboardButton("Next ▶", callback_data=f"menu:history:{page + 1}"))

    kb = InlineKeyboardMarkup(
        [nav, [InlineKeyboardButton(f"{e(':arrow_left:')} Back", callback_data="menu:main")]]
    )
    await safe_edit_or_reply(
        target,
        f"{e(':scroll:')} <b>Archive History ({total} total)</b>\n\n{body}",
        reply_markup=kb,
    )


async def _send_tasks_overview(target: Message | CallbackQuery, ctx: BotContext) -> None:
    active = ctx.account_manager.get_active_uploads_summary()
    pending = await ctx.store.list_tasks_by_status([TaskStatus.PENDING], limit=10)
    failed = await ctx.store.list_tasks_by_status([TaskStatus.FAILED], limit=10)

    lines = [f"{e(':hourglass_flowing_sand:')} <b>Active &amp; Queued Tasks</b>", ""]
    if active:
        lines.append("<b>Active Workers:</b>")
        for acc_id, tasks_map in active.items():
            for tid, desc in tasks_map.items():
                lines.append(f"• <code>{acc_id}</code> [{tid}]: {html.escape(desc)}")
    else:
        lines.append("<b>Active Workers:</b> Idle")

    lines.append(f"\n<b>Pending ({len(pending)}):</b>")
    for t in pending[:5]:
        lines.append(f"• <code>{t.task_id}</code> {html.escape(t.repo_full_name)}@{t.short_sha}")

    lines.append(f"\n<b>Failed ({len(failed)}):</b>")
    for t in failed[:5]:
        err = html.escape((t.last_error or "Unknown error")[:80])
        lines.append(f"• <code>{t.task_id}</code> {html.escape(t.repo_full_name)}@{t.short_sha} — {err}")

    kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(f"{e(':arrows_counterclockwise:')} Retry Failed", callback_data="tasks:retry_failed"),
                InlineKeyboardButton(f"{e(':cross_mark:')} Cancel Pending", callback_data="tasks:cancel_pending"),
            ],
            [
                InlineKeyboardButton("Refresh", callback_data="menu:tasks:0"),
                InlineKeyboardButton(f"{e(':arrow_left:')} Back", callback_data="menu:main"),
            ],
        ]
    )
    await safe_edit_or_reply(target, "\n".join(lines), reply_markup=kb)

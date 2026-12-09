"""Kurigram management bot client initialization."""

from __future__ import annotations

import asyncio
import functools
import logging
from typing import Optional

from pyrogram import Client, StopPropagation, filters
from pyrogram.enums import ParseMode
from pyrogram.errors import FloodWait, MessageNotModified
from pyrogram.types import CallbackQuery, LinkPreviewOptions, Message

from app.bot.context import BotContext
from app.bot.handlers.accounts import register_account_handlers
from app.bot.handlers.repositories import register_repository_handlers
from app.bot.handlers.start_menu import register_start_menu_handlers
from app.bot.handlers.tasks import register_task_handlers

logger = logging.getLogger(__name__)


def create_bot_client(ctx: BotContext, session_string: Optional[str] = None) -> Client:
    """Create and configure the Kurigram management bot client."""
    bot = Client(
        name="github_archiver_bot",
        api_id=ctx.settings.telegram_api_id,
        api_hash=ctx.settings.telegram_api_hash,
        bot_token=ctx.settings.bot_token,
        session_string=session_string,
        in_memory=True,
        workers=8,
        max_message_cache_size=100,
        max_topic_cache_size=1,
        max_sticker_set_name_cache_size=1,
        fetch_topics=False,
        fetch_stories=False,
        fetch_stickers=False,
        sleep_threshold=30,
    )

    orig_add_handler = bot.add_handler

    def _safe_add_handler(handler, group: int = 0):
        orig_cb = handler.callback

        @functools.wraps(orig_cb)
        async def _guarded_callback(client: Client, update, *args, **kwargs):
            try:
                return await orig_cb(client, update, *args, **kwargs)
            except StopPropagation:
                raise
            except FloodWait as exc:
                logger.warning("FloodWait (%ds) in handler %s", exc.value, orig_cb.__name__)
                await asyncio.sleep(min(int(exc.value) + 1, 60))
            except MessageNotModified:
                pass
            except Exception as exc:
                logger.exception("Unhandled error in bot handler %s: %s", orig_cb.__name__, exc)
                if isinstance(update, CallbackQuery):
                    try:
                        await update.answer("An error occurred. Please try again.", show_alert=True)
                    except Exception:
                        pass
                elif isinstance(update, Message):
                    try:
                        await update.reply_text("⚠️ An unexpected error occurred. Please try again.")
                    except Exception:
                        pass

        handler.callback = _guarded_callback
        return orig_add_handler(handler, group)

    bot.add_handler = _safe_add_handler  # type: ignore[method-assign]

    @bot.on_message(filters.private & filters.document, group=-1)
    async def _handle_relay_document(_client: Client, message: Message) -> None:
        caption = message.caption or ""
        if not caption.startswith("__RELAY__:"):
            return
        relay_key = caption.split(":", 1)[1].strip()
        if message.from_user:
            acc = await ctx.store.get_account_by_telegram_id(message.from_user.id)
            if acc is None:
                return
        ctx.account_manager.resolve_relay_message(relay_key, message)
        message.stop_propagation()

    register_start_menu_handlers(bot, ctx)
    register_account_handlers(bot, ctx)
    register_repository_handlers(bot, ctx)
    register_task_handlers(bot, ctx)

    async def notify_admin(chat_id: int, text: str) -> None:
        try:
            await bot.send_message(
                chat_id=chat_id,
                text=text,
                parse_mode=ParseMode.HTML,
                link_preview_options=LinkPreviewOptions(is_disabled=True),
            )
        except Exception as exc:
            logger.warning("Failed to notify admin chat %s: %s", chat_id, exc)

    async def notify_all_admins(text: str) -> None:
        settings = await ctx.store.get_settings()
        for uid in settings.admin_user_ids:
            await notify_admin(uid, text)

    ctx.account_manager.set_notification_callbacks(notify_admin, notify_all_admins)
    return bot

"""Shared bot context and authorization helpers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from pyrogram import Client
from pyrogram.enums import ParseMode
from pyrogram.errors import MessageNotModified
from pyrogram.types import CallbackQuery, InlineKeyboardMarkup, LinkPreviewOptions, Message

from app.config import Settings
from app.db.mongo import MongoStore
from app.security.crypto import CryptoService
from app.services.account_manager import AccountManager
from app.services.github_client import GitHubClient
from app.services.health_service import HealthService
from app.services.monitor_service import MonitorService


@dataclass
class BotContext:
    settings: Settings
    store: MongoStore
    crypto: CryptoService
    github: GitHubClient
    account_manager: AccountManager
    monitor: MonitorService
    health: HealthService

    async def is_admin(self, user_id: Optional[int]) -> bool:
        if user_id is None:
            return False
        app_settings = await self.store.get_settings(self.settings.parsed_initial_admin_ids())
        return user_id in app_settings.admin_user_ids

    async def is_authorized(self, user_id: Optional[int]) -> bool:
        if user_id is None:
            return False
        app_settings = await self.store.get_settings(self.settings.parsed_initial_admin_ids())
        return (
            user_id in app_settings.admin_user_ids
            or user_id in app_settings.allowed_user_ids
        )


async def safe_edit_or_reply(
    target: Message | CallbackQuery,
    text: str,
    *,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
    disable_web_page_preview: bool = True,
) -> Optional[Message]:
    """Edit an existing message on callback queries, or reply on commands."""
    kwargs: dict[str, Any] = {
        "parse_mode": ParseMode.HTML,
        "link_preview_options": LinkPreviewOptions(is_disabled=disable_web_page_preview),
    }
    if reply_markup is not None:
        kwargs["reply_markup"] = reply_markup

    if isinstance(target, CallbackQuery):
        try:
            return await target.message.edit_text(text, **kwargs)
        except MessageNotModified:
            return target.message
        except Exception:
            return await target.message.reply_text(text, **kwargs)
    return await target.reply_text(text, **kwargs)

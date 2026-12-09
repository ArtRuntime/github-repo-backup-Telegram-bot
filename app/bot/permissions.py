"""Telegram chat, group, and channel send-permission verification helpers."""

from __future__ import annotations

import html
from typing import Optional

from pyrogram import Client
from pyrogram.enums import ChatMemberStatus, ChatType


async def _get_bot_mention(client: Client) -> str:
    try:
        me = getattr(client, "me", None) or await client.get_me()
        if getattr(me, "username", None):
            return f"@{me.username}"
    except Exception:
        pass
    return "the bot"


async def check_bot_chat_permissions(client: Client, chat_id: int) -> tuple[bool, str]:
    """Verify the bot can actually send documents into the target chat, group, or channel."""
    bot_ref = await _get_bot_mention(client)

    try:
        chat = await client.get_chat(chat_id)
    except Exception as exc:
        return (
            False,
            f"Cannot access chat {chat_id} ({type(exc).__name__}). "
            f"Make sure {bot_ref} is added to the group/channel (and promoted to Admin in channels).",
        )

    if chat.type in (ChatType.PRIVATE, ChatType.BOT):
        return True, "OK"

    try:
        member = await client.get_chat_member(chat_id, "me")
    except Exception:
        if chat.type == ChatType.CHANNEL:
            return (
                False,
                f"{bot_ref} is not an administrator in this channel. "
                f"Promote {bot_ref} to Admin with 'Post Messages' permission.",
            )
        return (
            False,
            f"{bot_ref} is not a member of this group. "
            f"Add {bot_ref} and grant 'Send Messages' & 'Send Documents' (or promote to Admin).",
        )

    if member.status in (ChatMemberStatus.LEFT, ChatMemberStatus.BANNED):
        return (
            False,
            f"{bot_ref} is not in this chat or was removed/banned. "
            f"Re-add {bot_ref} and promote it to Admin (or allow sending messages & files).",
        )

    if chat.type == ChatType.CHANNEL:
        if member.status not in (ChatMemberStatus.OWNER, ChatMemberStatus.ADMINISTRATOR):
            return (
                False,
                f"{bot_ref} must be promoted to Administrator in this channel with 'Post Messages' permission.",
            )
        if member.status == ChatMemberStatus.ADMINISTRATOR:
            priv = member.privileges
            if not priv or not priv.can_post_messages:
                return (
                    False,
                    f"{bot_ref} is an admin in this channel, but lacks 'Post Messages' permission. "
                    f"Enable 'Post Messages' in channel administrator settings.",
                )
        return True, "OK"

    if chat.type in (ChatType.GROUP, ChatType.SUPERGROUP, ChatType.FORUM):
        if member.status in (ChatMemberStatus.OWNER, ChatMemberStatus.ADMINISTRATOR):
            return True, "OK"
        if member.status == ChatMemberStatus.RESTRICTED:
            perms = member.permissions
            if perms and (perms.can_send_messages is False or perms.can_send_documents is False):
                return (
                    False,
                    f"{bot_ref} is restricted in this group and cannot send messages or files. "
                    f"Promote {bot_ref} to Admin or allow 'Send Messages' & 'Send Files'.",
                )
            return True, "OK"
        chat_perms = getattr(chat, "permissions", None)
        if chat_perms and (chat_perms.can_send_messages is False or chat_perms.can_send_documents is False):
            return (
                False,
                f"This group blocks regular members from sending messages or files. "
                f"Promote {bot_ref} to Admin or enable 'Send Messages' & 'Send Files' permissions.",
            )
        return True, "OK"

    return True, "OK"


def format_permission_fallback_html(
    chat_id: int | str,
    reason: str,
    *,
    repo_name: Optional[str] = None,
    bot_username: Optional[str] = None,
) -> str:
    """Build a clear user-facing HTML fallback message explaining how to grant bot permissions."""
    bot_label = f"@{html.escape(bot_username.lstrip('@'))}" if bot_username else "the bot"
    header = (
        f"⚠️ <b>Permission Required for {html.escape(repo_name)}</b>\n\n"
        if repo_name
        else "⚠️ <b>Bot Lacks Send Permissions</b>\n\n"
    )
    return (
        f"{header}"
        f"• <b>Destination Chat:</b> <code>{html.escape(str(chat_id))}</code>\n"
        f"• <b>Issue:</b> {html.escape(reason)}\n\n"
        f"<b>How to fix:</b>\n"
        f"1. Add {bot_label} to the group or channel.\n"
        f"2. For a <b>Channel</b>: promote {bot_label} to <b>Administrator</b> with <b>Post Messages</b> enabled.\n"
        f"3. For a <b>Group</b>: allow <b>Send Messages</b> &amp; <b>Send Files</b>, or promote {bot_label} to <b>Admin</b>."
    )

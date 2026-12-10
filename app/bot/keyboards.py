"""Reusable inline keyboards with pagination, back, and confirmation dialogs."""

from __future__ import annotations

from typing import Sequence

from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.bot.formatters import e


def main_menu_keyboard(*, is_admin: bool = True) -> InlineKeyboardMarkup:
    if not is_admin:
        return InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(f"{e(':file_folder:')} Repositories", callback_data="menu:repos:0"),
                    InlineKeyboardButton(f"{e(':bust_in_silhouette:')} Accounts", callback_data="menu:accounts:0"),
                ],
                [
                    InlineKeyboardButton(f"{e(':hourglass_flowing_sand:')} Tasks & Queue", callback_data="menu:tasks:0"),
                    InlineKeyboardButton(f"{e(':scroll:')} Archive History", callback_data="menu:history:0"),
                ],
                [
                    InlineKeyboardButton(f"{e(':arrows_counterclockwise:')} Sync All", callback_data="menu:sync_all"),
                    InlineKeyboardButton(f"{e(':question:')} Help", callback_data="menu:help"),
                ],
                [
                    InlineKeyboardButton(f"{e(':plus:')} Add Repository", callback_data="wizard:addrepo:start"),
                    InlineKeyboardButton(f"{e(':lock:')} Add Account", callback_data="acc:add"),
                ],
            ]
        )

    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(f"{e(':file_folder:')} Repositories", callback_data="menu:repos:0"),
                InlineKeyboardButton(f"{e(':bust_in_silhouette:')} Accounts", callback_data="menu:accounts:0"),
            ],
            [
                InlineKeyboardButton(f"{e(':hourglass_flowing_sand:')} Tasks & Queue", callback_data="menu:tasks:0"),
                InlineKeyboardButton(f"{e(':scroll:')} Archive History", callback_data="menu:history:0"),
            ],
            [
                InlineKeyboardButton(f"{e(':heartbeat:')} Health", callback_data="menu:health"),
                InlineKeyboardButton(f"{e(':gear:')} Settings", callback_data="menu:settings"),
            ],
            [
                InlineKeyboardButton(f"{e(':shield:')} Users & Access", callback_data="menu:users"),
                InlineKeyboardButton(f"{e(':plus:')} Allow User", callback_data="users:add_allowed"),
            ],
            [
                InlineKeyboardButton(f"{e(':key:')} GitHub Tokens", callback_data="menu:ghtokens"),
                InlineKeyboardButton(f"{e(':arrows_counterclockwise:')} Sync All", callback_data="menu:sync_all"),
            ],
            [
                InlineKeyboardButton(f"{e(':question:')} Help", callback_data="menu:help"),
            ],
            [
                InlineKeyboardButton(f"{e(':plus:')} Add Repository", callback_data="wizard:addrepo:start"),
                InlineKeyboardButton(f"{e(':lock:')} Add Account", callback_data="acc:add"),
            ],
        ]
    )


def back_to_menu_keyboard(target: str = "menu:main") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton(f"{e(':arrow_left:')} Back", callback_data=target)]]
    )


def confirm_keyboard(confirm_data: str, cancel_data: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(f"{e(':check_mark_button:')} Confirm", callback_data=confirm_data),
                InlineKeyboardButton(f"{e(':cross_mark:')} Cancel", callback_data=cancel_data),
            ]
        ]
    )


def paginated_buttons(
    items: Sequence[tuple[str, str]],
    *,
    page: int,
    per_page: int,
    page_prefix: str,
    back_callback: str = "menu:main",
    extra_rows: Sequence[list[InlineKeyboardButton]] = (),
) -> InlineKeyboardMarkup:
    total = len(items)
    total_pages = max(1, (total + per_page - 1) // per_page)
    page = max(0, min(page, total_pages - 1))
    start = page * per_page
    end = start + per_page

    rows: list[list[InlineKeyboardButton]] = [
        [InlineKeyboardButton(label, callback_data=cb)] for label, cb in items[start:end]
    ]

    nav_row: list[InlineKeyboardButton] = []
    if page > 0:
        nav_row.append(InlineKeyboardButton("◀ Prev", callback_data=f"{page_prefix}:{page - 1}"))
    if total_pages > 1:
        nav_row.append(InlineKeyboardButton(f"{page + 1}/{total_pages}", callback_data="noop"))
    if page < total_pages - 1:
        nav_row.append(InlineKeyboardButton("Next ▶", callback_data=f"{page_prefix}:{page + 1}"))
    if nav_row:
        rows.append(nav_row)

    for row in extra_rows:
        rows.append(list(row))

    rows.append([InlineKeyboardButton(f"{e(':arrow_left:')} Back", callback_data=back_callback)])
    return InlineKeyboardMarkup(rows)

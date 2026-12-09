"""Rich HTML message formatters using the emoji library."""

from __future__ import annotations

import html
import re
from datetime import datetime
from typing import Optional

import emoji

from app.models.account import TelegramAccount
from app.models.commit import CommitInfo
from app.models.repository import RepositoryConfig
from app.models.task import ArchiveRecord
from app.services.github_client import RateLimitState
from app.services.health_service import SystemHealth


def e(shortcode: str) -> str:
    """Convert an emoji shortcode to Unicode."""
    return emoji.emojize(shortcode, language="alias")


def mask_phone_number(phone: Optional[str]) -> str:
    """Mask a phone number so only country code prefix and last 4 digits are visible."""
    if not phone:
        return "Hidden"
    cleaned = phone.strip()
    if len(cleaned) <= 6:
        return "*" * len(cleaned)
    prefix = cleaned[:3] if cleaned.startswith("+") else cleaned[:2]
    suffix = cleaned[-4:]
    return f"{prefix}{'*' * max(3, len(cleaned) - len(prefix) - 4)}{suffix}"


def format_bytes(size: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    val = float(max(0, size))
    for unit in units:
        if val < 1024 or unit == units[-1]:
            return f"{val:.2f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024
    return f"{size} B"


def format_duration(seconds: float) -> str:
    total = int(max(0, seconds))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    mins, secs = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if mins:
        parts.append(f"{mins}m")
    parts.append(f"{secs}s")
    return " ".join(parts)


def _fmt_dt(dt: Optional[datetime]) -> str:
    if not dt:
        return "Never"
    return dt.strftime("%Y-%m-%d %H:%M:%S UTC")


def format_archive_caption(
    *,
    commit: CommitInfo,
    filename: str,
    file_size_bytes: int,
    sha256: str,
    telegraph_url: Optional[str] = None,
    custom_template: Optional[str] = None,
) -> str:
    """Build Telegram document caption for an uploaded source archive."""
    esc = html.escape
    if custom_template:
        mapping = {
            "owner": esc(commit.owner),
            "repo": esc(commit.repo_name),
            "branch": esc(commit.branch),
            "sha": esc(commit.sha),
            "short_sha": esc(commit.short_sha),
            "title": esc(commit.title),
            "author": esc(commit.author_name),
            "filename": esc(filename),
            "size": format_bytes(file_size_bytes),
            "sha256": sha256,
            "commit_url": commit.commit_url,
            "telegraph_url": telegraph_url or "",
        }
        try:
            return custom_template.format(**mapping)[:1024]
        except Exception:
            pass

    lines = [
        f"{e(':package:')} <b>{esc(commit.owner)}/{esc(commit.repo_name)}</b> (<code>{esc(commit.branch)}</code>)",
        f"{e(':bookmark:')} <b>Commit:</b> <a href=\"{esc(commit.commit_url)}\">{esc(commit.short_sha)}</a> — {esc(commit.title[:140])}",
        f"{e(':bust_in_silhouette:')} <b>Author:</b> {esc(commit.author_name)}",
        f"{e(':bar_chart:')} <b>Changes:</b> {commit.changed_files_count} files (+{commit.additions} / -{commit.deletions})",
        f"{e(':file_folder:')} <b>Archive:</b> <code>{esc(filename)}</code> ({format_bytes(file_size_bytes)})",
        f"{e(':lock:')} <b>SHA-256:</b> <code>{sha256[:16]}...{sha256[-8:]}</code>",
    ]
    if telegraph_url:
        lines.append(f"{e(':newspaper:')} <a href=\"{esc(telegraph_url)}\">Full Commit Changelog & Files</a>")
    return "\n".join(lines)[:1024]


def append_html_suffix_safely(
    base_html: str,
    suffix_html: str = "",
    max_len: int = 1024,
) -> str:
    """Append an HTML suffix to a Telegram HTML caption without splitting HTML tags."""
    if not suffix_html:
        combined = base_html
    else:
        combined = f"{base_html}{suffix_html}"
    if len(combined) <= max_len:
        return combined

    budget = max(0, max_len - len(suffix_html))
    lines = base_html.splitlines()
    while len(lines) > 1 and len("\n".join(lines)) > budget:
        lines.pop()
    trimmed = "\n".join(lines)
    if len(trimmed) > budget:
        # Fall back to plain text on oversized single-line captions to avoid broken tags
        plain = html.escape(re.sub(r"<[^>]+>", "", trimmed))
        trimmed = plain[:budget].rstrip()
    return f"{trimmed}{suffix_html}" if suffix_html else trimmed


def format_account_details(
    account: TelegramAccount,
    assigned_repos: list[RepositoryConfig],
    active_uploads: dict[str, str],
) -> str:
    """Format all 14 required account fields."""
    esc = html.escape
    repo_names = ", ".join(r.full_name for r in assigned_repos) if assigned_repos else "None"
    activity = (
        "; ".join(active_uploads.values()) if active_uploads else "Idle"
    )
    default_badge = f" {e(':star:')} <b>Default</b>" if account.is_default else ""
    username_str = f"@{esc(account.username)}" if account.username else "None"

    lines = [
        f"{e(':bust_in_silhouette:')} <b>Account Details</b>{default_badge}",
        "",
        f"• <b>Internal ID:</b> <code>{esc(account.account_id)}</code>",
        f"• <b>Telegram User ID:</b> <code>{account.telegram_user_id}</code>",
        f"• <b>Display Name:</b> {esc(account.display_name)}",
        f"• <b>Username:</b> {username_str}",
        f"• <b>Phone:</b> <code>{esc(account.masked_phone)}</code>",
        f"• <b>Telegram Premium:</b> {'Yes' if account.is_premium else 'No'}",
        f"• <b>Connection Status:</b> <code>{account.status.value}</code>",
        f"• <b>Assigned Repositories:</b> {esc(repo_names)}",
        f"• <b>Successful Uploads:</b> {account.successful_uploads}",
        f"• <b>Failed Uploads:</b> {account.failed_uploads}",
        f"• <b>Total Uploaded Data:</b> {format_bytes(account.total_uploaded_bytes)}",
        f"• <b>Current Upload Activity:</b> {esc(activity)}",
        f"• <b>Date Added:</b> {_fmt_dt(account.date_added)}",
        f"• <b>Last Connected:</b> {_fmt_dt(account.last_successful_connection)}",
    ]
    if account.last_error:
        lines.append(f"• <b>Last Error:</b> <code>{esc(account.last_error[:200])}</code>")
    return "\n".join(lines)


def format_repo_details(repo: RepositoryConfig, account_label: str) -> str:
    esc = html.escape
    status_emoji = e(":green_circle:") if repo.enabled else e(":pause_button:")
    chats_str = ", ".join(f"<code>{cid}</code>" for cid in repo.destination_chat_ids) or "None"
    branches_str = ", ".join(f"<code>{esc(b)}</code>" for b in repo.monitored_branches)
    lines = [
        f"{status_emoji} <b>{esc(repo.full_name)}</b> (<code>{esc(repo.repo_id)}</code>)",
        f"• <b>Provider:</b> {esc(repo.provider.value.title())}",
        f"• <b>Repo ID:</b> <code>{repo.github_repo_id}</code>",
        f"• <b>URL:</b> {esc(repo.repo_url)}",
        f"• <b>Status:</b> {'Enabled' if repo.enabled else 'Paused'}",
        f"• <b>Default Branch:</b> <code>{esc(repo.default_branch)}</code>",
        f"• <b>Monitored Branches:</b> {branches_str}",
        f"• <b>Interval:</b> {repo.monitoring_interval_seconds}s",
        f"• <b>Upload Account:</b> {esc(account_label)}",
        f"• <b>Destination Chats:</b> {chats_str}",
        f"• <b>Telegraph:</b> {'On' if repo.archive_settings.publish_telegraph else 'Off'} | "
        f"<b>Split:</b> {repo.archive_settings.split_size_mb} MB",
        f"• <b>Filename Template:</b> <code>{esc(repo.archive_settings.filename_template)}</code>",
    ]
    if repo.unavailable_reason:
        lines.append(f"• <b>Warning:</b> {esc(repo.unavailable_reason)}")
    return "\n".join(lines)


def format_health_report(
    health: SystemHealth,
    rate_limit: RateLimitState,
    task_counts: dict[str, int],
    active_accounts: int,
    total_accounts: int,
    enabled_repos: int,
    total_repos: int,
) -> str:
    reset_str = _fmt_dt(rate_limit.reset_at) if rate_limit.reset_at else "N/A"
    return "\n".join(
        [
            f"{e(':heartbeat:')} <b>System Health &amp; Resource Usage</b>",
            "",
            f"• <b>Uptime:</b> {format_duration(health.uptime_seconds)}",
            f"• <b>CPU Usage:</b> {health.cpu_percent:.1f}%",
            f"• <b>System RAM:</b> {health.memory_used_mb:.1f} / {health.memory_total_mb:.1f} MB ({health.memory_percent:.1f}%)",
            f"• <b>Process RSS:</b> {health.process_memory_mb:.1f} MB",
            f"• <b>Disk Free:</b> {health.disk_free_mb:.1f} / {health.disk_total_mb:.1f} MB",
            "",
            f"{e(':robot:')} <b>Service Status</b>",
            f"• <b>Telegram Accounts:</b> {active_accounts}/{total_accounts} active",
            f"• <b>Repositories:</b> {enabled_repos}/{total_repos} enabled",
            f"• <b>Tasks:</b> Pending={task_counts.get('pending', 0)}, "
            f"Downloading={task_counts.get('downloading', 0)}, "
            f"Uploading={task_counts.get('uploading', 0)}, "
            f"Failed={task_counts.get('failed', 0)}, "
            f"Completed={task_counts.get('completed', 0)}",
            f"• <b>GitHub API Rate Limit:</b> {rate_limit.remaining}/{rate_limit.limit} (Resets: {reset_str})",
        ]
    )


def format_archive_history_item(rec: ArchiveRecord) -> str:
    esc = html.escape
    return (
        f"• <b>{esc(rec.repo_full_name)}</b> (<code>{esc(rec.branch)}</code> @ "
        f"<a href=\"{esc(rec.commit_url)}\">{esc(rec.short_sha)}</a>)\n"
        f"  {esc(rec.archive_filename)} ({format_bytes(rec.file_size_bytes)}) — {_fmt_dt(rec.created_at)}"
    )

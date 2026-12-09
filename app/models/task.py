"""Models for persistent upload tasks and archive history."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class TaskStatus(str, Enum):
    """Lifecycle status of an archive/upload task."""

    PENDING = "pending"
    DOWNLOADING = "downloading"
    UPLOADING = "uploading"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class UploadTask(BaseModel):
    """Persistent archive & upload task stored in MongoDB."""

    task_id: str = Field(..., description="Unique task ID (e.g., task_xxxxxx)")
    repo_id: str
    repo_full_name: str
    branch: str
    sha: str
    short_sha: str

    account_id: Optional[str] = Field(
        default=None, description="Account ID assigned to execute this upload"
    )
    destination_chat_ids: list[int] = Field(default_factory=list)
    status: TaskStatus = Field(default=TaskStatus.PENDING)
    priority: int = Field(default=0)

    # Progress & metadata
    archive_filename: Optional[str] = None
    file_size_bytes: int = 0
    sha256_checksum: Optional[str] = None
    part_count: int = 1
    telegraph_url: Optional[str] = None
    caption: Optional[str] = None
    notify_on_upload: bool = True

    attempts: int = Field(default=0, ge=0)
    max_attempts: int = Field(default=5, ge=1)
    last_error: Optional[str] = None
    used_fallback_account: bool = False

    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None


class ArchiveRecord(BaseModel):
    """Completed archive upload record for /history."""

    archive_id: str = Field(..., description="Unique archive ID (e.g., arc_xxxxxx)")
    task_id: str
    repo_id: str
    repo_full_name: str
    branch: str
    sha: str
    short_sha: str
    commit_title: str
    commit_url: str
    telegraph_url: Optional[str] = None

    account_id: str
    account_display_name: str
    archive_filename: str
    file_size_bytes: int
    sha256_checksum: str
    part_count: int = 1

    # Mapping of chat_id (as string in JSON/Mongo) -> list of Telegram message IDs
    telegram_messages: dict[str, list[int]] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)

"""Dynamic application settings and bot wizard state models."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class AppSettings(BaseModel):
    """Singleton dynamic configuration stored in MongoDB."""

    settings_id: str = Field(default="global")
    admin_user_ids: list[int] = Field(default_factory=list)
    allowed_user_ids: list[int] = Field(default_factory=list)

    default_monitoring_interval_seconds: int = Field(default=60, ge=15, le=86400)
    max_concurrent_downloads: int = Field(default=3, ge=1, le=10)
    min_free_disk_mb: int = Field(default=512, ge=50, le=50000)
    max_mongo_storage_mb: int = Field(default=450, ge=50, le=50000)
    default_account_concurrency: int = Field(default=2, ge=1, le=10)
    fallback_account_id: Optional[str] = Field(default=None)

    telegraph_enabled: bool = Field(default=True)
    telegraph_access_token: Optional[str] = Field(default=None)
    telegraph_author_name: str = Field(default="GitHub Repo Archiver")

    encrypted_github_token: Optional[str] = Field(default=None)
    encrypted_github_tokens: list[dict[str, Any]] = Field(default_factory=list)
    encrypted_provider_tokens: dict[str, str] = Field(default_factory=dict)
    encrypted_bot_session_string: Optional[str] = Field(default=None)
    large_history_confirm_threshold: int = Field(default=5, ge=1, le=100)
    auth_session_ttl_seconds: int = Field(default=120, ge=60, le=1800)

    updated_at: datetime = Field(default_factory=utc_now)


class WizardState(BaseModel):
    """Interactive multi-step bot wizard state for an admin user."""

    user_id: int
    chat_id: int
    message_id: Optional[int] = None
    wizard_type: str
    step: str
    data: dict[str, Any] = Field(default_factory=dict)
    updated_at: datetime = Field(default_factory=utc_now)

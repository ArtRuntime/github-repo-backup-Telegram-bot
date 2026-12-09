"""Bootstrap environment configuration using pydantic-settings."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Optional

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Bootstrap environment settings.

    Application-level settings (intervals, limits, Telegraph, admins, etc.)
    are stored dynamically in MongoDB and managed via the Telegram bot UI.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    bot_token: str = Field(
        ...,
        validation_alias=AliasChoices("BOT_TOKEN", "TELEGRAM_BOT_TOKEN", "bot_token", "telegram_bot_token"),
        description="Telegram Bot Token from @BotFather (BOT_TOKEN or TELEGRAM_BOT_TOKEN)",
    )
    telegram_api_id: int = Field(..., description="Telegram API ID from my.telegram.org")
    telegram_api_hash: str = Field(..., description="Telegram API Hash from my.telegram.org")

    mongodb_uri: str = Field(..., description="MongoDB connection URI")
    mongodb_db_name: str = Field(default="github_archiver", description="MongoDB database name")

    encryption_key: str = Field(
        ...,
        description="Fernet key or passphrase used to encrypt session strings and secrets",
    )

    initial_admin_ids: str = Field(
        default="",
        description="Comma-separated Telegram user IDs seeded as initial administrators",
    )

    public_base_url: str = Field(
        default="http://localhost:8000",
        description="Public HTTPS URL of this service (used for secure account login links)",
    )

    github_token: Optional[str] = Field(
        default=None,
        description="Optional bootstrap GitHub API token",
    )

    host: str = Field(default="0.0.0.0")
    port: int = Field(default=8000, ge=1, le=65535)
    temp_dir: str = Field(
        default_factory=lambda: str(Path(tempfile.gettempdir()) / "github_archiver")
    )
    log_level: str = Field(default="INFO")

    @field_validator("public_base_url")
    @classmethod
    def _strip_trailing_slash(cls, v: str) -> str:
        return v.rstrip("/")

    def parsed_initial_admin_ids(self) -> list[int]:
        """Parse comma-separated initial admin IDs into integers."""
        result: list[int] = []
        for raw in self.initial_admin_ids.split(","):
            raw = raw.strip()
            if not raw:
                continue
            try:
                result.append(int(raw))
            except ValueError:
                continue
        return result


def load_settings() -> Settings:
    """Load settings from environment / .env file."""
    return Settings()  # type: ignore[call-arg]

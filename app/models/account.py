"""Models for Telegram user accounts and short-lived authentication sessions."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class AccountStatus(str, Enum):
    """Lifecycle status of a connected Telegram user account."""

    ACTIVE = "active"
    PAUSED = "paused"
    REAUTH_REQUIRED = "reauth_required"
    ERROR = "error"


class TelegramAccount(BaseModel):
    """Persistent Telegram user account record stored in MongoDB."""

    account_id: str = Field(..., description="Internal unique account ID (e.g., acc_xxxxxx)")
    telegram_user_id: int = Field(..., description="Telegram numeric user ID")
    display_name: str = Field(..., description="Full display name of the Telegram user")
    username: Optional[str] = Field(default=None, description="Telegram @username if set")
    masked_phone: str = Field(..., description="Masked phone number, e.g. +1******7890")
    is_premium: bool = Field(default=False, description="Telegram Premium status")
    encrypted_session_string: str = Field(..., description="Fernet-encrypted Kurigram session string")
    status: AccountStatus = Field(default=AccountStatus.ACTIVE)
    is_default: bool = Field(default=False, description="Whether this is the default upload account")
    max_concurrent_uploads: int = Field(default=2, ge=1, le=10)

    # Statistics
    successful_uploads: int = Field(default=0, ge=0)
    failed_uploads: int = Field(default=0, ge=0)
    total_uploaded_bytes: int = Field(default=0, ge=0)

    # Timestamps and diagnostics
    added_by_admin_id: int = Field(..., description="Telegram user ID of the admin who added it")
    date_added: datetime = Field(default_factory=utc_now)
    last_successful_connection: Optional[datetime] = Field(default=None)
    last_error: Optional[str] = Field(default=None)


class AuthClientType(str, Enum):
    """Telegram MTProto client library used for interactive login."""

    KURIGRAM = "kurigram"
    TELETHON = "telethon"


class AuthSessionPurpose(str, Enum):
    """Purpose of a short-lived web authentication session."""

    ADD = "add"
    REAUTH = "reauth"


class AuthSessionStep(str, Enum):
    """Current step of an interactive web login session."""

    AWAITING_PHONE = "awaiting_phone"
    AWAITING_CODE = "awaiting_code"
    AWAITING_PASSWORD = "awaiting_password"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class AuthSession(BaseModel):
    """Short-lived, single-use HTTPS authentication session.

    Never stores phone numbers, OTP codes, or 2FA passwords.
    """

    token: str = Field(..., description="Cryptographically random single-use URL token")
    purpose: AuthSessionPurpose = Field(default=AuthSessionPurpose.ADD)
    client_type: AuthClientType = Field(default=AuthClientType.KURIGRAM)
    target_account_id: Optional[str] = Field(
        default=None, description="Account ID when purpose is REAUTH"
    )
    requested_by_admin_id: int = Field(..., description="Admin Telegram user ID")
    notify_chat_id: int = Field(..., description="Chat ID to notify upon completion")
    notify_message_id: Optional[int] = Field(
        default=None, description="Telegram message ID holding the login link"
    )
    step: AuthSessionStep = Field(default=AuthSessionStep.AWAITING_PHONE)
    used: bool = Field(default=False)
    created_at: datetime = Field(default_factory=utc_now)
    expires_at: datetime = Field(..., description="Session expiration timestamp (UTC)")

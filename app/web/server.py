"""FastAPI application factory for health checks and secure Telegram account login."""

from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field, field_validator

from app.db.mongo import MongoStore
from app.models.account import AuthSessionStep
from app.services.account_manager import AccountManager, AuthFlowError, DuplicateAccountError
from app.services.github_client import GitHubClient
from app.services.health_service import HealthService
from app.web.templates import render_auth_page, render_error_page


_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
_PHONE_RE = re.compile(r"^\+[1-9]\d{6,14}$")
_CODE_RE = re.compile(r"^\d{4,8}$")
_SESSION_RE = re.compile(r"^[A-Za-z0-9_=-]{50,2048}$")


def _validate_token_str(token: str) -> str:
    if not _TOKEN_RE.match(token):
        raise HTTPException(status_code=404, detail="Invalid authentication session token.")
    return token


class PhoneRequest(BaseModel):
    phone_number: str = Field(..., min_length=8, max_length=20)

    @field_validator("phone_number")
    @classmethod
    def _check_phone(cls, v: str) -> str:
        cleaned = v.strip().replace(" ", "").replace("-", "")
        if not _PHONE_RE.match(cleaned):
            raise ValueError("Invalid phone number. Use E.164 format (e.g., +15551234567).")
        return cleaned


class CodeRequest(BaseModel):
    code: str = Field(..., min_length=4, max_length=12)

    @field_validator("code")
    @classmethod
    def _check_code(cls, v: str) -> str:
        cleaned = v.strip().replace(" ", "").replace("-", "")
        if not _CODE_RE.match(cleaned):
            raise ValueError("Verification code must be 4 to 8 digits.")
        return cleaned


class PasswordRequest(BaseModel):
    password: str = Field(..., min_length=1, max_length=256)


class SessionStringRequest(BaseModel):
    session_string: str = Field(..., min_length=50, max_length=2048)

    @field_validator("session_string")
    @classmethod
    def _check_session(cls, v: str) -> str:
        cleaned = v.strip()
        if not _SESSION_RE.match(cleaned):
            raise ValueError("Invalid session string format.")
        return cleaned


def create_web_app(
    *,
    store: MongoStore,
    account_manager: AccountManager,
    health_service: HealthService,
    github_client: GitHubClient,
    lifespan: Optional[Any] = None,
) -> FastAPI:
    app = FastAPI(
        title="GitHub Repo Monitor & Telegram Archiver",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )

    @app.get("/health")
    async def health() -> JSONResponse:
        snap = health_service.snapshot()
        db_ok = False
        try:
            db_ok = await store.ping()
        except Exception:
            db_ok = False

        status_code = 200 if db_ok else 503
        return JSONResponse(
            status_code=status_code,
            content={
                "status": "ok" if db_ok else "degraded",
                "mongodb": "connected" if db_ok else "disconnected",
                "uptime_seconds": round(snap.uptime_seconds, 1),
                "memory_mb": round(snap.process_memory_mb, 1),
                "github_rate_limit_remaining": github_client.rate_limit.remaining,
            },
        )

    @app.get("/ready")
    async def ready() -> dict[str, str]:
        await store.ping()
        return {"status": "ready"}

    @app.get("/auth/{token}", response_class=HTMLResponse)
    async def auth_page(token: str) -> HTMLResponse:
        no_cache = {
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
        }
        if not _TOKEN_RE.match(token):
            return HTMLResponse(
                render_error_page("This authentication link is invalid or has expired."),
                status_code=404,
                headers=no_cache,
            )
        session = await store.get_auth_session(token)
        if not session:
            return HTMLResponse(
                render_error_page("This authentication link is invalid or has expired."),
                status_code=404,
                headers=no_cache,
            )
        if session.used or session.step in (
            AuthSessionStep.COMPLETED,
            AuthSessionStep.CANCELLED,
            AuthSessionStep.EXPIRED,
        ):
            return HTMLResponse(
                render_error_page("This single-use authentication link has already been used or cancelled."),
                status_code=410,
                headers=no_cache,
            )
        if session.expires_at <= datetime.now(timezone.utc):
            return HTMLResponse(
                render_error_page("This authentication link has expired. Request a new one from the bot."),
                status_code=410,
                headers=no_cache,
            )

        return HTMLResponse(
            render_auth_page(
                token=token,
                purpose=session.purpose.value,
                expires_iso=session.expires_at.strftime("%Y-%m-%d %H:%M:%S UTC"),
                expires_epoch_ms=int(session.expires_at.timestamp() * 1000),
            ),
            headers=no_cache,
        )

    @app.post("/auth/{token}/send-code")
    async def auth_send_code(token: str, payload: PhoneRequest) -> dict[str, str]:
        _validate_token_str(token)
        try:
            return await account_manager.auth_send_code(token, payload.phone_number)
        except AuthFlowError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/auth/{token}/verify-code")
    async def auth_verify_code(token: str, payload: CodeRequest) -> dict[str, str]:
        _validate_token_str(token)
        try:
            return await account_manager.auth_verify_code(token, payload.code)
        except DuplicateAccountError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except AuthFlowError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/auth/{token}/verify-password")
    async def auth_verify_password(token: str, payload: PasswordRequest) -> dict[str, str]:
        _validate_token_str(token)
        try:
            return await account_manager.auth_verify_password(token, payload.password)
        except DuplicateAccountError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except AuthFlowError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/auth/{token}/import-session")
    async def auth_import_session(token: str, payload: SessionStringRequest) -> dict[str, str]:
        _validate_token_str(token)
        try:
            return await account_manager.auth_import_session_string(token, payload.session_string)
        except DuplicateAccountError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except AuthFlowError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/auth/{token}/cancel")
    async def auth_cancel(token: str) -> dict[str, str]:
        _validate_token_str(token)
        await account_manager.cancel_auth_session(token)
        return {"status": "cancelled"}

    return app

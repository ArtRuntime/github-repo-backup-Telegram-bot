"""FastAPI application factory for health checks and secure Telegram account login."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
import re
import time
from typing import Any, Optional

import aiohttp
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field, field_validator

from app.db.mongo import MongoStore
from app.models.account import AuthSessionStep
from app.services.account_manager import AccountManager, AuthFlowError, DuplicateAccountError
from app.services.github_client import GitHubClient
from app.services.health_service import HealthService
from app.web.templates import render_auth_page, render_error_page, render_home_page


_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
_PHONE_RE = re.compile(r"^\+[1-9]\d{6,14}$")
_CODE_RE = re.compile(r"^\d{4,8}$")
_SESSION_RE = re.compile(r"^[A-Za-z0-9_=-]{50,2048}$")
_STATIC_DIR = Path(__file__).resolve().parent / "static"


def _detect_image_mime(raw: bytes, path_hint: str = "") -> str:
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    if raw.startswith(b"GIF8"):
        return "image/gif"
    if raw.startswith(b"\xff\xd8"):
        return "image/jpeg"
    lower = path_hint.lower()
    if lower.endswith(".png"):
        return "image/png"
    if lower.endswith(".webp"):
        return "image/webp"
    return "image/jpeg"


def _validate_token_str(token: str) -> str:
    if not _TOKEN_RE.match(token):
        raise HTTPException(status_code=404, detail="Invalid authentication session token.")
    return token


class PhoneRequest(BaseModel):
    phone_number: str = Field(..., min_length=8, max_length=20)
    client_type: Optional[str] = Field(default=None, max_length=20)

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
    bot_token: Optional[str] = None,
    initial_admin_ids: Optional[list[int]] = None,
    lifespan: Optional[Any] = None,
) -> FastAPI:
    app = FastAPI(
        title="GitHub Repo Monitor & Telegram Archiver",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )

    cached_bot_username: Optional[str] = None
    cached_bot_name: Optional[str] = None
    cached_bot_id: Optional[int] = None
    cached_avatar_bytes: Optional[bytes] = None
    cached_avatar_mime: str = "image/jpeg"
    avatar_cache_ts: float = 0.0
    avatar_lock = asyncio.Lock()
    cached_admin_username: Optional[str] = None
    cached_admin_name: Optional[str] = None
    cached_admin_id: Optional[int] = None
    admin_cache_ts: float = 0.0

    async def _resolve_bot_identity() -> tuple[Optional[str], Optional[str]]:
        nonlocal cached_bot_username, cached_bot_name, cached_bot_id

        # Prefer live Kurigram client info once connected
        live_username = getattr(account_manager, "_bot_username", None)
        live_client = getattr(account_manager, "_bot_client", None)
        live_me = getattr(live_client, "me", None)
        if not live_username and live_me:
            live_username = getattr(live_me, "username", None)
        if live_username:
            cached_bot_username = live_username
        if live_me and getattr(live_me, "first_name", None):
            cached_bot_name = live_me.first_name
        if live_me and getattr(live_me, "id", None):
            cached_bot_id = live_me.id

        if cached_bot_username:
            return cached_bot_username, cached_bot_name

        # Fallback: fetch bot identity directly via Telegram Bot API getMe using bot_token
        if bot_token:
            try:
                timeout = aiohttp.ClientTimeout(total=8)
                async with aiohttp.ClientSession(timeout=timeout) as session:
                    async with session.get(f"https://api.telegram.org/bot{bot_token}/getMe") as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            if data.get("ok") and isinstance(data.get("result"), dict):
                                result = data["result"]
                                cached_bot_username = result.get("username") or cached_bot_username
                                cached_bot_name = result.get("first_name") or cached_bot_name
                                cached_bot_id = result.get("id") or cached_bot_id
            except Exception:
                pass

        return cached_bot_username, cached_bot_name

    async def _resolve_bot_avatar() -> tuple[Optional[bytes], str]:
        nonlocal cached_avatar_bytes, cached_avatar_mime, avatar_cache_ts, cached_bot_id

        async with avatar_lock:
            now_mono = time.monotonic()
            ttl = 900 if cached_avatar_bytes is not None else 300
            if avatar_cache_ts > 0 and (now_mono - avatar_cache_ts) < ttl:
                return cached_avatar_bytes, cached_avatar_mime

            # 1. Try live Kurigram bot client profile photo
            live_client = getattr(account_manager, "_bot_client", None)
            live_me = getattr(live_client, "me", None)
            photo = getattr(live_me, "photo", None) if live_me else None
            file_id = (
                getattr(photo, "big_file_id", None)
                or getattr(photo, "small_file_id", None)
                if photo
                else None
            )
            if live_client is not None and file_id:
                try:
                    dl_fn = getattr(live_client, "download_media", None)
                    if dl_fn is not None:
                        buf = await dl_fn(file_id, in_memory=True)
                        raw = bytes(buf.getvalue()) if hasattr(buf, "getvalue") else None
                        if raw and len(raw) <= 5 * 1024 * 1024:
                            cached_avatar_bytes = raw
                            cached_avatar_mime = _detect_image_mime(raw)
                            avatar_cache_ts = now_mono
                            return cached_avatar_bytes, cached_avatar_mime
                except Exception:
                    pass

            # 2. Fallback: Telegram Bot API getUserProfilePhotos + getFile using bot_token
            if bot_token:
                try:
                    timeout = aiohttp.ClientTimeout(total=8)
                    async with aiohttp.ClientSession(timeout=timeout) as session:
                        uid = cached_bot_id
                        if not uid:
                            async with session.get(f"https://api.telegram.org/bot{bot_token}/getMe") as rm:
                                if rm.status == 200:
                                    dm = await rm.json()
                                    if dm.get("ok") and isinstance(dm.get("result"), dict):
                                        uid = dm["result"].get("id")
                                        cached_bot_id = uid or cached_bot_id
                        if uid:
                            async with session.get(
                                f"https://api.telegram.org/bot{bot_token}/getUserProfilePhotos",
                                params={"user_id": str(uid), "limit": "1"},
                            ) as rp:
                                dp = await rp.json() if rp.status == 200 else {}
                                photos = (dp.get("result") or {}).get("photos") or []
                                if photos and isinstance(photos[0], list) and photos[0]:
                                    best = photos[0][-1]
                                    fid = best.get("file_id")
                                    if fid:
                                        async with session.get(
                                            f"https://api.telegram.org/bot{bot_token}/getFile",
                                            params={"file_id": fid},
                                        ) as rf:
                                            df = await rf.json() if rf.status == 200 else {}
                                            fpath = (df.get("result") or {}).get("file_path")
                                            if fpath:
                                                async with session.get(
                                                    f"https://api.telegram.org/file/bot{bot_token}/{fpath}"
                                                ) as ri:
                                                    if ri.status == 200:
                                                        raw = await ri.read()
                                                        if raw and len(raw) <= 5 * 1024 * 1024:
                                                            cached_avatar_bytes = raw
                                                            cached_avatar_mime = _detect_image_mime(raw, fpath)
                                                            avatar_cache_ts = now_mono
                                                            return cached_avatar_bytes, cached_avatar_mime
                except Exception:
                    pass

            avatar_cache_ts = now_mono
            return cached_avatar_bytes, cached_avatar_mime

    async def _resolve_admin_identity() -> tuple[Optional[str], Optional[str], Optional[int]]:
        nonlocal cached_admin_username, cached_admin_name, cached_admin_id, admin_cache_ts

        now_mono = time.monotonic()
        if cached_admin_username and (now_mono - admin_cache_ts) < 300:
            return cached_admin_username, cached_admin_name, cached_admin_id

        admin_ids: list[int] = list(initial_admin_ids or [])
        try:
            app_settings = await store.get_settings(admin_ids)
            if app_settings.admin_user_ids:
                admin_ids = list(app_settings.admin_user_ids)
        except Exception:
            pass

        if not admin_ids:
            return None, None, None

        live_client = getattr(account_manager, "_bot_client", None)
        resolved_user: Optional[str] = None
        resolved_name: Optional[str] = None
        resolved_id: Optional[int] = None

        for aid in admin_ids:
            if resolved_id is None:
                resolved_id = aid

            # 1. Try live Kurigram bot client lookup
            if live_client is not None:
                for fn_name in ("get_users", "get_chat"):
                    fn = getattr(live_client, fn_name, None)
                    if fn is None:
                        continue
                    try:
                        entity = await fn(aid)
                        uname = getattr(entity, "username", None)
                        full_name = " ".join(
                            p
                            for p in [
                                getattr(entity, "first_name", "") or "",
                                getattr(entity, "last_name", "") or "",
                            ]
                            if p
                        ).strip() or None
                        if full_name and not resolved_name:
                            resolved_name = full_name
                        if uname:
                            resolved_user = uname
                            resolved_name = full_name or resolved_name
                            resolved_id = aid
                            break
                    except Exception:
                        continue
                if resolved_user:
                    break

            # 2. Check cached connected TelegramAccount record in MongoDB
            get_acc_fn = getattr(store, "get_account_by_telegram_id", None)
            if get_acc_fn is not None:
                try:
                    acc = await get_acc_fn(aid)
                    if acc is not None:
                        if acc.display_name and not resolved_name:
                            resolved_name = acc.display_name
                        if acc.username:
                            resolved_user = acc.username
                            resolved_name = acc.display_name or resolved_name
                            resolved_id = aid
                            break
                except Exception:
                    pass

            # 3. Fallback: Telegram Bot API getChat using bot_token
            if bot_token:
                try:
                    timeout = aiohttp.ClientTimeout(total=6)
                    async with aiohttp.ClientSession(timeout=timeout) as session:
                        async with session.get(
                            f"https://api.telegram.org/bot{bot_token}/getChat",
                            params={"chat_id": str(aid)},
                        ) as resp:
                            if resp.status == 200:
                                data = await resp.json()
                                result = data.get("result") if data.get("ok") else None
                                if isinstance(result, dict):
                                    uname = result.get("username")
                                    full_name = " ".join(
                                        p
                                        for p in [
                                            result.get("first_name") or "",
                                            result.get("last_name") or "",
                                        ]
                                        if p
                                    ).strip() or None
                                    if full_name and not resolved_name:
                                        resolved_name = full_name
                                    if uname:
                                        resolved_user = uname
                                        resolved_name = full_name or resolved_name
                                        resolved_id = aid
                                        break
                except Exception:
                    pass

        if resolved_user or resolved_name:
            cached_admin_username = resolved_user
            cached_admin_name = resolved_name
            cached_admin_id = resolved_id
            admin_cache_ts = now_mono
            return cached_admin_username, cached_admin_name, cached_admin_id

        return None, None, admin_ids[0]

    @app.get("/", response_class=HTMLResponse)
    async def home() -> HTMLResponse:
        snap = health_service.snapshot()
        db_ok = False
        try:
            db_ok = await store.ping()
        except Exception:
            db_ok = False
        bot_username, bot_name = await _resolve_bot_identity()
        admin_username, admin_name, admin_id = await _resolve_admin_identity()
        avatar_bytes, _ = await _resolve_bot_avatar()
        return HTMLResponse(
            render_home_page(
                bot_username=bot_username,
                bot_name=bot_name,
                has_bot_avatar=bool(avatar_bytes),
                admin_username=admin_username,
                admin_name=admin_name,
                admin_id=admin_id,
                db_connected=db_ok,
                uptime_seconds=snap.uptime_seconds,
            )
        )

    @app.get("/static/bot-avatar")
    async def static_bot_avatar() -> Response:
        raw, mime = await _resolve_bot_avatar()
        if not raw:
            raise HTTPException(status_code=404, detail="Bot profile image unavailable.")
        return Response(
            content=raw,
            media_type=mime,
            headers={"Cache-Control": "public, max-age=900"},
        )

    @app.get("/static/banner.jpg")
    async def static_banner() -> FileResponse:
        banner_path = _STATIC_DIR / "banner.jpg"
        if not banner_path.is_file():
            raise HTTPException(status_code=404, detail="Banner image not found.")
        return FileResponse(
            banner_path,
            media_type="image/jpeg",
            headers={"Cache-Control": "public, max-age=86400"},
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

        admin_username, admin_name, admin_id = await _resolve_admin_identity()
        get_ui_state = getattr(account_manager, "get_auth_ui_state", None)
        ui_state = (
            await get_ui_state(token, session)
            if get_ui_state is not None
            else {"step": session.step.value}
        )
        return HTMLResponse(
            render_auth_page(
                token=token,
                purpose=session.purpose.value,
                expires_iso=session.expires_at.strftime("%Y-%m-%d %H:%M:%S UTC"),
                expires_epoch_ms=int(session.expires_at.timestamp() * 1000),
                admin_username=admin_username,
                admin_name=admin_name,
                admin_id=admin_id,
                initial_step=ui_state.get("step", session.step.value),
                initial_client_type=ui_state.get("client_type", session.client_type.value),
                initial_code_info=ui_state.get("code_info"),
                initial_notice=ui_state.get("notice"),
            ),
            headers=no_cache,
        )

    @app.post("/auth/{token}/send-code")
    async def auth_send_code(token: str, payload: PhoneRequest) -> dict[str, Any]:
        _validate_token_str(token)
        try:
            return await account_manager.auth_send_code(
                token,
                payload.phone_number,
                client_type=payload.client_type,
            )
        except AuthFlowError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/auth/{token}/qr/start")
    async def auth_qr_start(token: str) -> dict[str, Any]:
        _validate_token_str(token)
        try:
            return await account_manager.auth_qr_start(token)
        except AuthFlowError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/auth/{token}/qr/status")
    async def auth_qr_status(token: str) -> dict[str, Any]:
        _validate_token_str(token)
        try:
            return await account_manager.auth_qr_status(token)
        except AuthFlowError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/auth/{token}/resend-code")
    async def auth_resend_code(token: str) -> dict[str, Any]:
        _validate_token_str(token)
        try:
            return await account_manager.auth_resend_code(token)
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

    @app.post("/auth/{token}/reset-phone")
    async def auth_reset_phone(token: str) -> dict[str, str]:
        _validate_token_str(token)
        try:
            await account_manager.reset_auth_to_phone(token)
            return {"status": "reset", "step": AuthSessionStep.AWAITING_PHONE.value}
        except AuthFlowError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/auth/{token}/cancel")
    async def auth_cancel(token: str) -> dict[str, str]:
        _validate_token_str(token)
        await account_manager.cancel_auth_session(token)
        return {"status": "cancelled"}

    return app

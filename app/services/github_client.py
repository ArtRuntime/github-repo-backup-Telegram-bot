"""Asynchronous GitHub REST API client using aiohttp with ETag and rate-limit support."""

from __future__ import annotations

import asyncio
import errno
import hashlib
import logging
import shutil
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

import aiohttp
import psutil
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from app.models.commit import CommitInfo, ModifiedFile

logger = logging.getLogger(__name__)


class GitHubError(Exception):
    """Base exception for GitHub API errors."""


class GitHubNotFoundError(GitHubError):
    """Raised when a repository, branch, or commit is not found (404)."""


class GitHubUnavailableError(GitHubError):
    """Raised when a repository is blocked or taken down (e.g., DMCA/451/403 blocked)."""


class GitHubTokenExpiredError(GitHubError):
    """Raised when the configured GitHub API token is invalid, revoked, or expired (401)."""


class InsufficientStorageError(GitHubError):
    """Raised when the archive file size exceeds available disk storage."""


class GitHubRateLimitError(GitHubError):
    """Raised when GitHub API rate limit is exhausted."""

    def __init__(self, message: str, reset_at: Optional[datetime] = None) -> None:
        super().__init__(message)
        self.reset_at = reset_at


class GitHubTransientError(GitHubError):
    """Raised for transient 5xx or network errors suitable for retry."""


@dataclass
class RateLimitState:
    limit: int = 60
    remaining: int = 60
    reset_at: Optional[datetime] = None


@dataclass
class GitHubTokenSlot:
    token_id: str
    label: str
    token: str
    limit: int = 5000
    remaining: int = 5000
    reset_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None
    invalid: bool = False


class GitHubClient:
    """Async GitHub REST API v3 client with multi-token pool rotation."""

    BASE_URL = "https://api.github.com"

    def __init__(self, token: Optional[str] = None, timeout_seconds: int = 30) -> None:
        self._token: Optional[str] = None
        self._token_slots: list[GitHubTokenSlot] = []
        self._provider_tokens: dict[str, str] = {}
        self._timeout = aiohttp.ClientTimeout(total=timeout_seconds, sock_read=timeout_seconds)
        self._session: Optional[aiohttp.ClientSession] = None
        self.rate_limit = RateLimitState()
        self.token_expires_at: Optional[datetime] = None
        self._on_token_invalid: Optional[Any] = None
        if token:
            self.set_token(token)

    def set_provider_tokens(self, tokens: dict[str, str]) -> None:
        """Configure optional API tokens for non-GitHub providers (huggingface, gitlab, codeberg, gitea, bitbucket)."""
        self._provider_tokens = {
            k.lower(): v.strip() for k, v in tokens.items() if v and v.strip()
        }

    def get_provider_token(self, provider: str) -> Optional[str]:
        return self._provider_tokens.get(provider.lower())

    def set_token(self, token: Optional[str]) -> None:
        cleaned = token.strip() if token else None
        self._token = cleaned
        if cleaned:
            self._token_slots = [GitHubTokenSlot(token_id="default", label="Default", token=cleaned)]
        else:
            self._token_slots = []
            self.token_expires_at = None

    def set_tokens(self, slots: list[GitHubTokenSlot]) -> None:
        """Configure multiple GitHub API tokens for automatic rate-limit rotation."""
        self._token_slots = [s for s in slots if s.token and not s.invalid]
        self._token = self._token_slots[0].token if self._token_slots else None
        if not self._token_slots:
            self.token_expires_at = None
            self.rate_limit = RateLimitState(limit=60, remaining=60)

    def get_token_slots(self) -> list[GitHubTokenSlot]:
        return list(self._token_slots)

    def _select_slot(self) -> Optional[GitHubTokenSlot]:
        now = datetime.now(timezone.utc)
        valid = [s for s in self._token_slots if not s.invalid]
        if not valid:
            return None
        for s in valid:
            if s.reset_at and s.reset_at <= now:
                s.remaining = s.limit
                s.reset_at = None
        # Prefer slot with highest remaining quota
        best = max(valid, key=lambda s: s.remaining)
        self._token = best.token
        self.token_expires_at = best.expires_at
        self.rate_limit.limit = best.limit
        self.rate_limit.remaining = best.remaining
        self.rate_limit.reset_at = best.reset_at
        return best

    def set_token_invalid_callback(self, callback: Any) -> None:
        self._on_token_invalid = callback

    async def validate_token(self, token: str) -> tuple[bool, str, Optional[datetime]]:
        """Validate a GitHub API token via GET /rate_limit.

        Returns (is_valid, message, expires_at).
        """
        cleaned = token.strip()
        if not cleaned:
            return False, "Token cannot be empty.", None
        await self.start()
        assert self._session is not None
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "GitHub-Repo-Telegram-Archiver/1.0",
            "Authorization": f"Bearer {cleaned}",
        }
        async with self._session.get(f"{self.BASE_URL}/rate_limit", headers=headers) as resp:
            if resp.status == 401:
                return False, "GitHub rejected the token (401 Unauthorized: invalid or expired).", None
            if resp.status >= 400:
                text = await resp.text()
                return False, f"GitHub API error ({resp.status}): {text[:150]}", None

            exp_raw = resp.headers.get("GitHub-Authentication-Token-Expiration")
            expires_at = _parse_token_expiration(exp_raw)
            if expires_at and expires_at <= datetime.now(timezone.utc):
                return False, "GitHub token has already expired.", expires_at

            data = await resp.json()
            core = (data.get("resources") or {}).get("core") or {}
            limit = core.get("limit", "?")
            remaining = core.get("remaining", "?")
            self.token_expires_at = expires_at
            exp_note = f", expires {expires_at.strftime('%Y-%m-%d %H:%M UTC')}" if expires_at else ""
            return True, f"Valid (rate limit: {remaining}/{limit}{exp_note}).", expires_at

    async def start(self) -> None:
        if self._session is None or self._session.closed:
            connector = aiohttp.TCPConnector(limit=15, ttl_dns_cache=300)
            self._session = aiohttp.ClientSession(timeout=self._timeout, connector=connector)

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
            self._session = None

    def _headers(self, etag: Optional[str] = None, token_override: Optional[str] = None) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "GitHub-Repo-Telegram-Archiver/1.0",
        }
        tok = token_override if token_override is not None else self._token
        if tok:
            headers["Authorization"] = f"Bearer {tok}"
        if etag:
            headers["If-None-Match"] = etag
        return headers

    def _update_rate_limit(
        self,
        headers: aiohttp.typedefs.CIMultiDictProxy[str],
        slot: Optional[GitHubTokenSlot] = None,
    ) -> None:
        if "X-RateLimit-Limit" in headers:
            try:
                val = int(headers["X-RateLimit-Limit"])
                self.rate_limit.limit = val
                if slot:
                    slot.limit = val
            except ValueError:
                pass
        if "X-RateLimit-Remaining" in headers:
            try:
                val = int(headers["X-RateLimit-Remaining"])
                self.rate_limit.remaining = val
                if slot:
                    slot.remaining = val
            except ValueError:
                pass
        if "X-RateLimit-Reset" in headers:
            try:
                ts = int(headers["X-RateLimit-Reset"])
                dt = datetime.fromtimestamp(ts, tz=timezone.utc)
                self.rate_limit.reset_at = dt
                if slot:
                    slot.reset_at = dt
            except ValueError:
                pass

    @retry(
        retry=retry_if_exception_type((GitHubTransientError, aiohttp.ClientError)),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=8),
        reraise=True,
    )
    async def _request_json(
        self,
        path: str,
        *,
        params: Optional[dict[str, Any]] = None,
        etag: Optional[str] = None,
        base_url: Optional[str] = None,
        use_github_auth: bool = True,
        provider_name: Optional[str] = None,
    ) -> tuple[Any, Optional[str], int]:
        await self.start()
        assert self._session is not None
        url = f"{(base_url or self.BASE_URL).rstrip('/')}{path}"
        max_token_attempts = max(1, len(self._token_slots)) if use_github_auth else 1

        for attempt_idx in range(max_token_attempts):
            slot = self._select_slot() if use_github_auth else None
            tok = slot.token if slot else None
            headers = (
                self._headers(etag, token_override=tok)
                if use_github_auth
                else self._public_headers(etag, provider=provider_name, token=self.get_provider_token(provider_name or ""))
            )
            async with self._session.get(url, headers=headers, params=params) as resp:
                if use_github_auth:
                    self._update_rate_limit(resp.headers, slot=slot)
                new_etag = resp.headers.get("ETag")

                if resp.status == 304:
                    return None, new_etag or etag, 304
                if resp.status == 401 and use_github_auth and tok:
                    if slot:
                        slot.invalid = True
                        slot.remaining = 0
                    if self._on_token_invalid:
                        await self._on_token_invalid(
                            slot.token_id if slot else "default",
                            "GitHub API returned 401 Unauthorized.",
                        )
                    if any(not s.invalid for s in self._token_slots) and attempt_idx + 1 < max_token_attempts:
                        logger.warning("GitHub token %s returned 401; rotating to next token.", slot.token_id if slot else "default")
                        continue
                    raise GitHubTokenExpiredError("GitHub API token is invalid or expired (401).")
                if resp.status == 404:
                    raise GitHubNotFoundError(f"Git resource not found: {path}")
                if resp.status == 451:
                    text = await resp.text()
                    raise GitHubUnavailableError(
                        f"Repository unavailable for legal/DMCA reasons (451): {text[:200]}"
                    )
                if resp.status in (403, 429):
                    if (use_github_auth and self.rate_limit.remaining == 0) or resp.status == 429:
                        if slot:
                            slot.remaining = 0
                        if (
                            use_github_auth
                            and any(not s.invalid and s.remaining > 0 for s in self._token_slots)
                            and attempt_idx + 1 < max_token_attempts
                        ):
                            logger.info("GitHub token %s rate-limited; switching to next token.", slot.token_id if slot else "default")
                            continue
                        raise GitHubRateLimitError(
                            "API rate limit exceeded.",
                            reset_at=self.rate_limit.reset_at if use_github_auth else None,
                        )
                    text = await resp.text()
                    lowered = text.lower()
                    if any(kw in lowered for kw in ("blocked", "dmca", "disabled", "takedown")):
                        raise GitHubUnavailableError(
                            f"Repository access blocked ({resp.status}): {text[:200]}"
                        )
                    raise GitHubError(f"API forbidden ({resp.status}): {text[:200]}")
                if resp.status >= 500:
                    raise GitHubTransientError(f"Server error {resp.status} for {path}")
                if resp.status >= 400:
                    text = await resp.text()
                    raise GitHubError(f"API error {resp.status}: {text[:200]}")

                data = await resp.json()
                return data, new_etag, resp.status

        raise GitHubRateLimitError("All GitHub API tokens are rate-limited.")

    @staticmethod
    def _public_headers(
        etag: Optional[str] = None,
        provider: Optional[str] = None,
        token: Optional[str] = None,
    ) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "User-Agent": "Git-Repo-Telegram-Archiver/1.0",
        }
        if token and provider:
            p = provider.lower()
            if p == "gitlab":
                headers["PRIVATE-TOKEN"] = token
            elif p in ("codeberg", "gitea"):
                headers["Authorization"] = f"token {token}"
            else:
                headers["Authorization"] = f"Bearer {token}"
        if etag:
            headers["If-None-Match"] = etag
        return headers

    @staticmethod
    def _api_base(provider: str, host_url: str) -> str:
        p = provider.lower()
        h = host_url.rstrip("/")
        if p == "github":
            return "https://api.github.com"
        if p == "gitlab":
            return f"{h}/api/v4"
        if p in ("codeberg", "gitea"):
            return f"{h}/api/v1"
        if p == "bitbucket":
            return "https://api.bitbucket.org/2.0"
        return f"{h}/api/v1"

    @staticmethod
    def _stable_repo_id(provider: str, raw_id: Any) -> int:
        if provider == "github":
            return int(raw_id)
        digest = hashlib.sha256(f"{provider}:{raw_id}".encode("utf-8")).hexdigest()[:15]
        return int(digest, 16)

    async def get_repository(
        self, owner: str, repo: str, *, provider: str = "github", host_url: str = "https://github.com"
    ) -> dict[str, Any]:
        p = provider.lower()
        if p == "github":
            data, _, _ = await self._request_json(f"/repos/{owner}/{repo}")
            return data

        base = self._api_base(p, host_url)
        if p == "gitlab":
            proj = quote(f"{owner}/{repo}", safe="")
            raw, _, _ = await self._request_json(
                f"/projects/{proj}", base_url=base, use_github_auth=False, provider_name=p
            )
            full_name = raw.get("path_with_namespace") or f"{owner}/{repo}"
            ns_owner = full_name.rsplit("/", 1)[0] if "/" in full_name else owner
            return {
                "id": self._stable_repo_id(p, raw["id"]),
                "provider_raw_id": str(raw["id"]),
                "name": raw.get("path") or repo,
                "full_name": full_name,
                "owner": {"login": ns_owner},
                "html_url": raw.get("web_url") or f"{host_url}/{full_name}",
                "default_branch": raw.get("default_branch") or "main",
                "description": raw.get("description"),
            }

        if p in ("codeberg", "gitea"):
            raw, _, _ = await self._request_json(
                f"/repos/{owner}/{repo}", base_url=base, use_github_auth=False, provider_name=p
            )
            return {
                "id": self._stable_repo_id(p, raw["id"]),
                "provider_raw_id": str(raw["id"]),
                "name": raw.get("name") or repo,
                "full_name": raw.get("full_name") or f"{owner}/{repo}",
                "owner": {"login": (raw.get("owner") or {}).get("login") or owner},
                "html_url": raw.get("html_url") or f"{host_url}/{owner}/{repo}",
                "default_branch": raw.get("default_branch") or "main",
                "description": raw.get("description"),
            }

        if p == "bitbucket":
            raw, _, _ = await self._request_json(
                f"/repositories/{owner}/{repo}", base_url=base, use_github_auth=False, provider_name=p
            )
            full_name = raw.get("full_name") or f"{owner}/{repo}"
            return {
                "id": self._stable_repo_id(p, raw.get("uuid") or full_name),
                "provider_raw_id": str(raw.get("uuid") or full_name),
                "name": raw.get("slug") or repo,
                "full_name": full_name,
                "owner": {"login": (raw.get("workspace") or {}).get("slug") or owner},
                "html_url": ((raw.get("links") or {}).get("html") or {}).get("href")
                or f"https://bitbucket.org/{full_name}",
                "default_branch": (raw.get("mainbranch") or {}).get("name") or "main",
                "description": raw.get("description"),
            }

        if p == "huggingface":
            repo_id, repo_type = _hf_repo_params(owner, repo)
            hf_tok = self.get_provider_token("huggingface")

            def _hf_info():
                from huggingface_hub import HfApi

                api = HfApi(token=hf_tok)
                return api.repo_info(repo_id=repo_id, repo_type=repo_type)

            try:
                info = await asyncio.to_thread(_hf_info)
            except Exception as exc:
                msg = str(exc).lower()
                if "404" in msg or "not found" in msg:
                    raise GitHubNotFoundError(f"Hugging Face repo not found: {repo_id}") from exc
                raise GitHubError(f"Hugging Face error: {exc}") from exc

            prefix = f"{repo_type}s/" if repo_type in ("dataset", "space") else ""
            return {
                "id": self._stable_repo_id(p, f"{repo_type}:{info.id}"),
                "provider_raw_id": str(info.id),
                "name": repo,
                "full_name": f"{prefix}{info.id}",
                "owner": {"login": owner},
                "html_url": f"https://huggingface.co/{prefix}{info.id}",
                "default_branch": "main",
                "description": getattr(getattr(info, "card_data", None), "description", None),
            }

        raise GitHubError(f"Unsupported Git provider: {provider}")

    async def get_repository_by_id(
        self,
        github_repo_id: int,
        *,
        provider: str = "github",
        host_url: str = "https://github.com",
        owner: str = "",
        repo: str = "",
    ) -> dict[str, Any]:
        if provider == "github":
            data, _, _ = await self._request_json(f"/repositories/{github_repo_id}")
            return data
        return await self.get_repository(owner, repo, provider=provider, host_url=host_url)

    async def list_branches(
        self,
        owner: str,
        repo: str,
        per_page: int = 100,
        *,
        provider: str = "github",
        host_url: str = "https://github.com",
    ) -> list[str]:
        p = provider.lower()
        base = self._api_base(p, host_url)
        branches: list[str] = []
        page = 1
        if p == "huggingface":
            repo_id, repo_type = _hf_repo_params(owner, repo)
            hf_tok = self.get_provider_token("huggingface")

            def _hf_branches():
                from huggingface_hub import HfApi

                refs = HfApi(token=hf_tok).list_repo_refs(repo_id=repo_id, repo_type=repo_type)
                return [b.name for b in (refs.branches or [])] or ["main"]

            return await asyncio.to_thread(_hf_branches)

        while True:
            if p == "github":
                data, _, _ = await self._request_json(
                    f"/repos/{owner}/{repo}/branches",
                    params={"per_page": per_page, "page": page},
                )
                items = data or []
                branches.extend(item["name"] for item in items)
            elif p == "gitlab":
                proj = quote(f"{owner}/{repo}", safe="")
                data, _, _ = await self._request_json(
                    f"/projects/{proj}/repository/branches",
                    params={"per_page": per_page, "page": page},
                    base_url=base,
                    use_github_auth=False,
                    provider_name=p,
                )
                items = data or []
                branches.extend(item["name"] for item in items)
            elif p in ("codeberg", "gitea"):
                data, _, _ = await self._request_json(
                    f"/repos/{owner}/{repo}/branches",
                    params={"limit": min(per_page, 50), "page": page},
                    base_url=base,
                    use_github_auth=False,
                    provider_name=p,
                )
                items = data or []
                branches.extend(item["name"] for item in items)
            elif p == "bitbucket":
                data, _, _ = await self._request_json(
                    f"/repositories/{owner}/{repo}/refs/branches",
                    params={"pagelen": min(per_page, 100), "page": page},
                    base_url=base,
                    use_github_auth=False,
                    provider_name=p,
                )
                items = (data or {}).get("values") or []
                branches.extend(item["name"] for item in items)
            else:
                items = []

            if not items or len(items) < min(per_page, 50) or page >= 5:
                break
            page += 1
        return branches

    async def list_commits(
        self,
        owner: str,
        repo: str,
        branch: str,
        *,
        per_page: int = 30,
        page: int = 1,
        since: Optional[datetime] = None,
        etag: Optional[str] = None,
        provider: str = "github",
        host_url: str = "https://github.com",
    ) -> tuple[Optional[list[dict[str, Any]]], Optional[str], int]:
        p = provider.lower()
        if p == "github":
            params: dict[str, Any] = {"sha": branch, "per_page": per_page, "page": page}
            if since is not None:
                params["since"] = since.astimezone(timezone.utc).isoformat()
            return await self._request_json(
                f"/repos/{owner}/{repo}/commits",
                params=params,
                etag=etag,
            )

        base = self._api_base(p, host_url)
        if p == "gitlab":
            proj = quote(f"{owner}/{repo}", safe="")
            params = {"ref_name": branch, "per_page": per_page, "page": page}
            if since is not None:
                params["since"] = since.astimezone(timezone.utc).isoformat()
            data, new_etag, status = await self._request_json(
                f"/projects/{proj}/repository/commits",
                params=params,
                etag=etag,
                base_url=base,
                use_github_auth=False,
                provider_name=p,
            )
            if status == 304 or data is None:
                return None, new_etag, status
            return [_normalize_gitlab_commit(c, host_url, owner, repo) for c in data], new_etag, status

        if p in ("codeberg", "gitea"):
            params = {"sha": branch, "limit": per_page, "page": page}
            data, new_etag, status = await self._request_json(
                f"/repos/{owner}/{repo}/commits",
                params=params,
                etag=etag,
                base_url=base,
                use_github_auth=False,
                provider_name=p,
            )
            if status == 304 or data is None:
                return None, new_etag, status
            return [_normalize_gitea_commit(c, host_url, owner, repo) for c in data], new_etag, status

        if p == "bitbucket":
            data, new_etag, status = await self._request_json(
                f"/repositories/{owner}/{repo}/commits/{quote(branch, safe='')}",
                params={"pagelen": per_page, "page": page},
                etag=etag,
                base_url=base,
                use_github_auth=False,
                provider_name=p,
            )
            if status == 304 or data is None:
                return None, new_etag, status
            return [
                _normalize_bitbucket_commit(c, owner, repo) for c in (data.get("values") or [])
            ], new_etag, status

        if p == "huggingface":
            repo_id, repo_type = _hf_repo_params(owner, repo)
            hf_tok = self.get_provider_token("huggingface")

            def _hf_commits():
                from huggingface_hub import HfApi

                return HfApi(token=hf_tok).list_repo_commits(
                    repo_id=repo_id, repo_type=repo_type, revision=branch
                )

            commits = await asyncio.to_thread(_hf_commits)
            start = (page - 1) * per_page
            sliced = commits[start : start + per_page]
            return [_normalize_hf_commit(c, owner, repo, repo_type) for c in sliced], None, 200

        raise GitHubError(f"Unsupported Git provider: {provider}")

    async def compare_commits(
        self,
        owner: str,
        repo: str,
        base_sha: str,
        head_sha: str,
        *,
        provider: str = "github",
        host_url: str = "https://github.com",
    ) -> dict[str, Any]:
        p = provider.lower()
        if p == "github":
            data, _, _ = await self._request_json(
                f"/repos/{owner}/{repo}/compare/{base_sha}...{head_sha}"
            )
            return data
        if p == "gitlab":
            base = self._api_base(p, host_url)
            proj = quote(f"{owner}/{repo}", safe="")
            data, _, _ = await self._request_json(
                f"/projects/{proj}/repository/compare",
                params={"from": base_sha, "to": head_sha},
                base_url=base,
                use_github_auth=False,
            )
            commits = [{"sha": c["id"]} for c in (data.get("commits") or [])]
            return {
                "status": "ahead" if commits else "diverged",
                "total_commits": len(commits),
                "commits": commits,
                "html_url": data.get("web_url"),
            }
        # Codeberg/Gitea/Bitbucket/Hugging Face: no native compare endpoint
        return {"status": "unsupported", "total_commits": 0, "commits": []}

    async def get_commit(
        self,
        owner: str,
        repo: str,
        sha: str,
        *,
        provider: str = "github",
        host_url: str = "https://github.com",
    ) -> dict[str, Any]:
        p = provider.lower()
        if p == "github":
            data, _, _ = await self._request_json(f"/repos/{owner}/{repo}/commits/{sha}")
            return data
        base = self._api_base(p, host_url)
        if p == "gitlab":
            proj = quote(f"{owner}/{repo}", safe="")
            raw, _, _ = await self._request_json(
                f"/projects/{proj}/repository/commits/{sha}",
                base_url=base,
                use_github_auth=False,
                provider_name=p,
            )
            norm = _normalize_gitlab_commit(raw, host_url, owner, repo)
            stats = raw.get("stats") or {}
            norm["stats"] = {
                "additions": int(stats.get("additions", 0)),
                "deletions": int(stats.get("deletions", 0)),
            }
            return norm
        if p in ("codeberg", "gitea"):
            raw, _, _ = await self._request_json(
                f"/repos/{owner}/{repo}/git/commits/{sha}",
                base_url=base,
                use_github_auth=False,
                provider_name=p,
            )
            return _normalize_gitea_commit(raw, host_url, owner, repo)
        if p == "bitbucket":
            raw, _, _ = await self._request_json(
                f"/repositories/{owner}/{repo}/commit/{sha}",
                base_url=base,
                use_github_auth=False,
                provider_name=p,
            )
            return _normalize_bitbucket_commit(raw, owner, repo)
        if p == "huggingface":
            repo_id, repo_type = _hf_repo_params(owner, repo)
            hf_tok = self.get_provider_token("huggingface")

            def _hf_get_commit():
                from huggingface_hub import HfApi

                commits = HfApi(token=hf_tok).list_repo_commits(
                    repo_id=repo_id, repo_type=repo_type, revision=sha
                )
                for c in commits:
                    if c.commit_id == sha or c.commit_id.startswith(sha):
                        return c
                return commits[0] if commits else None

            c = await asyncio.to_thread(_hf_get_commit)
            if c is None:
                raise GitHubNotFoundError(f"Hugging Face commit not found: {sha}")
            return _normalize_hf_commit(c, owner, repo, repo_type)
        raise GitHubError(f"Unsupported Git provider: {provider}")

    def parse_commit_info(
        self,
        raw: dict[str, Any],
        *,
        repo_id: str,
        github_repo_id: int,
        owner: str,
        repo_name: str,
        branch: str,
        compare_url: Optional[str] = None,
    ) -> CommitInfo:
        """Convert GitHub commit JSON payload into a CommitInfo model."""
        sha = raw["sha"]
        commit_obj = raw.get("commit", {})
        full_message = commit_obj.get("message") or ""
        title = full_message.splitlines()[0].strip() if full_message else sha[:8]

        author_obj = commit_obj.get("author") or {}
        committer_obj = commit_obj.get("committer") or {}
        gh_author = raw.get("author") or {}
        stats = raw.get("stats") or {}
        files_raw = raw.get("files") or []

        modified_files = [
            ModifiedFile(
                filename=f.get("filename", "unknown"),
                status=f.get("status", "modified"),
                additions=int(f.get("additions", 0)),
                deletions=int(f.get("deletions", 0)),
                changes=int(f.get("changes", 0)),
            )
            for f in files_raw
        ]

        return CommitInfo(
            commit_key=f"{github_repo_id}:{branch}:{sha}",
            repo_id=repo_id,
            github_repo_id=github_repo_id,
            owner=owner,
            repo_name=repo_name,
            branch=branch,
            sha=sha,
            short_sha=sha[:8],
            title=title[:200],
            message=full_message,
            author_name=author_obj.get("name") or gh_author.get("login") or "Unknown",
            author_email=author_obj.get("email"),
            author_login=gh_author.get("login"),
            committer_name=committer_obj.get("name") or "Unknown",
            committer_email=committer_obj.get("email"),
            author_timestamp=_parse_iso_dt(author_obj.get("date")),
            committer_timestamp=_parse_iso_dt(committer_obj.get("date")),
            parent_shas=[p["sha"] for p in raw.get("parents", []) if "sha" in p],
            changed_files_count=len(modified_files),
            additions=int(stats.get("additions", 0)),
            deletions=int(stats.get("deletions", 0)),
            modified_files=modified_files,
            commit_url=raw.get("html_url")
            or f"https://github.com/{owner}/{repo_name}/commit/{sha}",
            compare_url=compare_url,
        )

    @retry(
        retry=retry_if_exception_type((GitHubTransientError, aiohttp.ClientError)),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        reraise=True,
    )
    async def download_zipball(
        self,
        owner: str,
        repo: str,
        sha: str,
        dest_path: Path,
        *,
        provider: str = "github",
        host_url: str = "https://github.com",
    ) -> int:
        """Stream exact commit zipball to `dest_path`. Returns total bytes written."""
        await self.start()
        assert self._session is not None
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        p = provider.lower()
        if p == "huggingface":
            return await self._download_huggingface_zip(owner, repo, sha, dest_path)

        slot = self._select_slot() if p == "github" else None
        if p == "github":
            url = f"{self.BASE_URL}/repos/{owner}/{repo}/zipball/{sha}"
            headers = self._headers(token_override=slot.token if slot else None)
        elif p == "gitlab":
            proj = quote(f"{owner}/{repo}", safe="")
            url = f"{host_url.rstrip('/')}/api/v4/projects/{proj}/repository/archive.zip?sha={sha}"
            headers = self._public_headers(provider=p, token=self.get_provider_token(p))
        elif p in ("codeberg", "gitea"):
            url = f"{host_url.rstrip('/')}/api/v1/repos/{owner}/{repo}/archive/{sha}.zip"
            headers = self._public_headers(provider=p, token=self.get_provider_token(p))
        elif p == "bitbucket":
            url = f"https://bitbucket.org/{owner}/{repo}/get/{sha}.zip"
            headers = self._public_headers(provider=p, token=self.get_provider_token(p))
        else:
            raise GitHubError(f"Unsupported Git provider for zipball: {provider}")

        download_timeout = aiohttp.ClientTimeout(total=7200, sock_read=180)

        total_bytes = 0
        async with self._session.get(
            url, headers=headers, timeout=download_timeout, allow_redirects=True
        ) as resp:
            if p == "github":
                self._update_rate_limit(resp.headers, slot=slot)
            if resp.status == 401 and p == "github" and slot:
                slot.invalid = True
                slot.remaining = 0
                if self._on_token_invalid:
                    await self._on_token_invalid(slot.token_id, "GitHub API returned 401 Unauthorized.")
                raise GitHubTokenExpiredError("GitHub API token is invalid or expired (401).")
            if resp.status == 404:
                raise GitHubNotFoundError(f"Zipball not found for {owner}/{repo}@{sha}")
            if resp.status in (403, 429) and (resp.status == 429 or self.rate_limit.remaining == 0):
                raise GitHubRateLimitError(
                    "Rate limit exceeded during zipball download.",
                    reset_at=self.rate_limit.reset_at if p == "github" else None,
                )
            if resp.status >= 500:
                raise GitHubTransientError(f"Server error {resp.status} downloading zipball")
            if resp.status >= 400:
                text = await resp.text()
                raise GitHubError(f"Failed to download zipball ({resp.status}): {text[:200]}")

            content_length = resp.headers.get("Content-Length")
            if content_length:
                try:
                    expected_bytes = int(content_length)
                    free_bytes = psutil.disk_usage(str(dest_path.parent)).free
                    if expected_bytes > max(0, free_bytes - 10 * 1024 * 1024):
                        raise InsufficientStorageError(
                            f"Archive size ({expected_bytes / (1024 * 1024):.1f} MB) exceeds "
                            f"available storage ({free_bytes / (1024 * 1024):.1f} MB)."
                        )
                except ValueError:
                    pass

            try:
                with dest_path.open("wb") as fp:
                    async for chunk in resp.content.iter_chunked(1024 * 256):
                        if chunk:
                            fp.write(chunk)
                            total_bytes += len(chunk)
            except OSError as exc:
                dest_path.unlink(missing_ok=True)
                if exc.errno == errno.ENOSPC:
                    free_mb = psutil.disk_usage(str(dest_path.parent)).free / (1024 * 1024)
                    raise InsufficientStorageError(
                        f"Archive download exceeded available storage ({free_mb:.1f} MB free)."
                    ) from exc
                raise

        return total_bytes

    async def download_filtered_zip(
        self,
        owner: str,
        repo: str,
        sha: str,
        dest_path: Path,
        *,
        max_total_bytes: int,
    ) -> tuple[int, list[tuple[str, int]]]:
        """Download a GitHub commit into a ZIP while skipping oversized files to fit storage.

        Returns `(total_zip_bytes, skipped_files)` where `skipped_files` is `[(path, size_bytes), ...]`.
        """
        tree_data, _, _ = await self._request_json(
            f"/repos/{owner}/{repo}/git/trees/{sha}",
            params={"recursive": "1"},
        )
        blobs = [
            (item["path"], int(item.get("size", 0)))
            for item in (tree_data.get("tree") or [])
            if item.get("type") == "blob"
        ]
        # Sort smallest-first so we keep as many source files as possible and skip the largest blobs
        blobs.sort(key=lambda x: x[1])
        selected: list[tuple[str, int]] = []
        skipped: list[tuple[str, int]] = []
        running = 0
        for path_str, size in blobs:
            if running + size <= max_total_bytes:
                selected.append((path_str, size))
                running += size
            else:
                skipped.append((path_str, size))

        if not selected:
            raise InsufficientStorageError(
                f"Even individual files in {owner}/{repo}@{sha[:8]} exceed available storage "
                f"({max_total_bytes / (1024 * 1024):.1f} MB)."
            )

        await self.start()
        assert self._session is not None
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        slot = self._select_slot()
        headers = self._headers(token_override=slot.token if slot else None)
        root_prefix = f"{repo}-{sha[:8]}"

        try:
            with zipfile.ZipFile(dest_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for path_str, _size in selected:
                    raw_url = f"https://raw.githubusercontent.com/{owner}/{repo}/{sha}/{quote(path_str, safe='/')}"
                    async with self._session.get(raw_url, headers=headers) as resp:
                        if resp.status == 200:
                            content = await resp.read()
                            zf.writestr(f"{root_prefix}/{path_str}", content)
        except OSError as exc:
            dest_path.unlink(missing_ok=True)
            if exc.errno == errno.ENOSPC:
                raise InsufficientStorageError(
                    "Disk filled while building filtered GitHub archive; temp files cleaned up."
                ) from exc
            raise

        return dest_path.stat().st_size, skipped

    async def _download_huggingface_zip(
        self, owner: str, repo: str, sha: str, dest_path: Path
    ) -> int:
        """Download a Hugging Face repository revision via huggingface_hub, skipping files that exceed free storage."""
        repo_id, repo_type = _hf_repo_params(owner, repo)
        hf_tok = self.get_provider_token("huggingface")
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        free_bytes = psutil.disk_usage(str(dest_path.parent)).free
        # Leave margin for staging + zip file
        budget_bytes = max(0, (free_bytes - 20 * 1024 * 1024) // 2)

        def _hf_pack() -> int:
            from huggingface_hub import HfApi, hf_hub_download
            from huggingface_hub.hf_api import RepoFile

            api = HfApi(token=hf_tok)
            entries = list(
                api.list_repo_tree(
                    repo_id=repo_id,
                    repo_type=repo_type,
                    revision=sha,
                    recursive=True,
                )
            )
            files = [
                (e.rfilename, int(e.size or 0))
                for e in entries
                if isinstance(e, RepoFile)
            ]
            files.sort(key=lambda x: x[1])
            selected: list[str] = []
            running = 0
            for fname, fsize in files:
                if running + fsize <= budget_bytes:
                    selected.append(fname)
                    running += fsize
            if not selected:
                raise InsufficientStorageError(
                    f"Hugging Face repo {repo_id} files exceed available storage "
                    f"({free_bytes / (1024 * 1024):.1f} MB free)."
                )

            staging = Path(tempfile.mkdtemp(prefix="hf_stage_", dir=str(dest_path.parent)))
            try:
                with zipfile.ZipFile(dest_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    for fname in selected:
                        local_file = hf_hub_download(
                            repo_id=repo_id,
                            filename=fname,
                            repo_type=repo_type,
                            revision=sha,
                            local_dir=str(staging),
                            token=hf_tok,
                        )
                        zf.write(local_file, arcname=f"{repo}-{sha[:8]}/{fname}")
            finally:
                shutil.rmtree(staging, ignore_errors=True)
            return dest_path.stat().st_size

        try:
            return await asyncio.to_thread(_hf_pack)
        except InsufficientStorageError:
            dest_path.unlink(missing_ok=True)
            raise
        except OSError as exc:
            dest_path.unlink(missing_ok=True)
            if exc.errno == errno.ENOSPC:
                raise InsufficientStorageError(
                    "Disk filled while downloading Hugging Face repository; temp files cleaned up."
                ) from exc
            raise


def _hf_repo_params(owner: str, repo: str) -> tuple[str, str]:
    if owner.startswith("datasets/"):
        return f"{owner[9:]}/{repo}", "dataset"
    if owner.startswith("spaces/"):
        return f"{owner[7:]}/{repo}", "space"
    return f"{owner}/{repo}", "model"


def _normalize_hf_commit(
    commit_obj: Any, owner: str, repo: str, repo_type: str
) -> dict[str, Any]:
    sha = commit_obj.commit_id
    prefix = f"{repo_type}s/" if repo_type in ("dataset", "space") else ""
    authors = getattr(commit_obj, "authors", None) or []
    author_name = authors[0] if authors else "Unknown"
    created_at = getattr(commit_obj, "created_at", None)
    date_iso = created_at.isoformat() if created_at else None
    title = getattr(commit_obj, "title", "") or ""
    msg_body = getattr(commit_obj, "message", "") or ""
    full_msg = f"{title}\n\n{msg_body}".strip() if msg_body and msg_body != title else (title or msg_body)
    return {
        "sha": sha,
        "html_url": f"https://huggingface.co/{prefix}{owner.split('/')[-1] if prefix else owner}/{repo}/commit/{sha}",
        "commit": {
            "message": full_msg,
            "author": {"name": author_name, "email": None, "date": date_iso},
            "committer": {"name": author_name, "email": None, "date": date_iso},
        },
        "author": {"login": author_name},
        "parents": [],
        "stats": {},
        "files": [],
    }


def _normalize_gitlab_commit(
    raw: dict[str, Any], host_url: str, owner: str, repo: str
) -> dict[str, Any]:
    sha = raw["id"]
    return {
        "sha": sha,
        "html_url": raw.get("web_url") or f"{host_url.rstrip('/')}/{owner}/{repo}/-/commit/{sha}",
        "commit": {
            "message": raw.get("message") or raw.get("title") or "",
            "author": {
                "name": raw.get("author_name") or "Unknown",
                "email": raw.get("author_email"),
                "date": raw.get("authored_date") or raw.get("created_at"),
            },
            "committer": {
                "name": raw.get("committer_name") or raw.get("author_name") or "Unknown",
                "email": raw.get("committer_email"),
                "date": raw.get("committed_date") or raw.get("created_at"),
            },
        },
        "author": {"login": raw.get("author_name")},
        "parents": [{"sha": p} for p in (raw.get("parent_ids") or [])],
        "stats": {},
        "files": [],
    }


def _normalize_gitea_commit(
    raw: dict[str, Any], host_url: str, owner: str, repo: str
) -> dict[str, Any]:
    sha = raw["sha"]
    commit_obj = raw.get("commit") or {}
    author_obj = commit_obj.get("author") or {}
    committer_obj = commit_obj.get("committer") or {}
    return {
        "sha": sha,
        "html_url": raw.get("html_url") or f"{host_url.rstrip('/')}/{owner}/{repo}/commit/{sha}",
        "commit": {
            "message": commit_obj.get("message") or "",
            "author": {
                "name": author_obj.get("name") or "Unknown",
                "email": author_obj.get("email"),
                "date": author_obj.get("date") or raw.get("created"),
            },
            "committer": {
                "name": committer_obj.get("name") or author_obj.get("name") or "Unknown",
                "email": committer_obj.get("email"),
                "date": committer_obj.get("date") or raw.get("created"),
            },
        },
        "author": raw.get("author") or {},
        "parents": raw.get("parents") or [],
        "stats": raw.get("stats") or {},
        "files": raw.get("files") or [],
    }


def _normalize_bitbucket_commit(raw: dict[str, Any], owner: str, repo: str) -> dict[str, Any]:
    sha = raw["hash"]
    author_raw = (raw.get("author") or {}).get("raw") or "Unknown"
    user_obj = (raw.get("author") or {}).get("user") or {}
    author_name = user_obj.get("display_name") or author_raw.split("<")[0].strip() or "Unknown"
    return {
        "sha": sha,
        "html_url": ((raw.get("links") or {}).get("html") or {}).get("href")
        or f"https://bitbucket.org/{owner}/{repo}/commits/{sha}",
        "commit": {
            "message": raw.get("message") or "",
            "author": {"name": author_name, "email": None, "date": raw.get("date")},
            "committer": {"name": author_name, "email": None, "date": raw.get("date")},
        },
        "author": {"login": user_obj.get("username") or user_obj.get("nickname")},
        "parents": [{"sha": p["hash"]} for p in (raw.get("parents") or []) if "hash" in p],
        "stats": {},
        "files": [],
    }


def _parse_iso_dt(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _parse_token_expiration(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    cleaned = value.strip()
    # GitHub header format can be "2026-12-31 23:59:59 UTC" or ISO-8601
    for fmt in ("%Y-%m-%d %H:%M:%S %Z", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(cleaned, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return _parse_iso_dt(cleaned)


def build_token_slots(
    *,
    encrypted_tokens: list[dict[str, Any]],
    legacy_encrypted_token: Optional[str],
    env_token: Optional[str],
    decrypt_fn: Any,
) -> list[GitHubTokenSlot]:
    """Decrypt and assemble all configured GitHub token slots."""
    slots: list[GitHubTokenSlot] = []
    seen_values: set[str] = set()

    for idx, entry in enumerate(encrypted_tokens, start=1):
        enc = entry.get("encrypted_token")
        tid = entry.get("token_id") or f"ght_{idx}"
        label = entry.get("label") or tid
        if not enc:
            continue
        try:
            plain = decrypt_fn(enc)
        except Exception:
            continue
        if plain and plain not in seen_values:
            seen_values.add(plain)
            slots.append(GitHubTokenSlot(token_id=tid, label=label, token=plain))

    if legacy_encrypted_token:
        try:
            plain = decrypt_fn(legacy_encrypted_token)
            if plain and plain not in seen_values:
                seen_values.add(plain)
                slots.append(GitHubTokenSlot(token_id="legacy", label="Primary", token=plain))
        except Exception:
            pass

    if env_token and env_token.strip() and env_token.strip() not in seen_values:
        slots.append(GitHubTokenSlot(token_id="env", label="ENV", token=env_token.strip()))

    return slots

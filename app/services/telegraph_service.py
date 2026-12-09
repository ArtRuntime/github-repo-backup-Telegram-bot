"""Telegraph publishing service for extended commit details and changelogs."""

from __future__ import annotations

import asyncio
import html
import logging
from typing import Optional

import httpx
from telegraph.aio import Telegraph
from telegraph.exceptions import TelegraphException

from app.models.commit import CommitInfo

logger = logging.getLogger(__name__)

_DEFAULT_DOMAINS: tuple[str, ...] = ("telegra.ph", "graph.org")


def _format_error(exc: Exception) -> str:
    msg = str(exc).strip()
    return f"{type(exc).__name__}: {msg}" if msg else type(exc).__name__


def _is_transport_error(exc: Exception) -> bool:
    return isinstance(exc, (httpx.HTTPError, TimeoutError, OSError))


class TelegraphService:
    """Publishes rich commit summaries and modified-file tables to Telegra.ph (with graph.org fallback)."""

    def __init__(
        self,
        access_token: Optional[str] = None,
        author_name: str = "GitHub Repo Archiver",
        domains: tuple[str, ...] = _DEFAULT_DOMAINS,
    ) -> None:
        self._access_token = access_token
        self._author_name = author_name
        self._domains = domains or _DEFAULT_DOMAINS
        self._domain = self._domains[0]
        self._client: Optional[Telegraph] = None
        self._client_domain: Optional[str] = None
        self._lock = asyncio.Lock()

    @property
    def access_token(self) -> Optional[str]:
        return self._access_token

    @property
    def domain(self) -> str:
        return self._domain

    def _ordered_domains(self) -> list[str]:
        return [self._domain] + [d for d in self._domains if d != self._domain]

    async def _close_client(self) -> None:
        if self._client is None:
            return
        client = self._client
        self._client = None
        self._client_domain = None
        try:
            session = getattr(getattr(client, "_telegraph", None), "session", None)
            if session is not None:
                await session.aclose()
        except Exception:
            pass

    async def close(self) -> None:
        async with self._lock:
            await self._close_client()

    async def _ensure_client(self, domain: str) -> Telegraph:
        if (
            self._client is not None
            and self._client_domain == domain
            and self._client.get_access_token() == self._access_token
        ):
            return self._client
        await self._close_client()
        self._client = Telegraph(access_token=self._access_token, domain=domain)
        self._client_domain = domain
        return self._client

    async def _create_account_locked(self) -> Optional[str]:
        if self._access_token:
            await self._ensure_client(self._domain)
            return self._access_token

        for domain in self._ordered_domains():
            client = await self._ensure_client(domain)
            try:
                account = await client.create_account(
                    short_name="GHArchiver",
                    author_name=self._author_name,
                )
                token = account.get("access_token")
                if token:
                    self._access_token = token
                    self._domain = domain
                    await self._ensure_client(domain)
                    if domain != _DEFAULT_DOMAINS[0]:
                        logger.info("Connected to Telegraph using mirror domain %s.", domain)
                    return self._access_token
            except Exception as exc:
                logger.warning(
                    "Failed to create Telegraph account on %s: %s",
                    domain,
                    _format_error(exc),
                )
                await self._close_client()
                if not _is_transport_error(exc):
                    return None
        return None

    async def ensure_account(self) -> Optional[str]:
        async with self._lock:
            return await self._create_account_locked()

    async def _create_page_locked(
        self,
        domain: str,
        title: str,
        html_content: str,
        author_url: str,
    ) -> Optional[str]:
        client = await self._ensure_client(domain)
        response = await client.create_page(
            title=title[:256],
            html_content=html_content,
            author_name=self._author_name,
            author_url=author_url,
        )
        self._domain = domain
        return response.get("url")

    async def publish_commit(self, commit: CommitInfo) -> Optional[str]:
        """Create a Telegra.ph page for a commit and return its URL, or None on failure."""
        title = f"{commit.owner}/{commit.repo_name} @ {commit.short_sha}"
        html_content = self._build_html(commit)

        async with self._lock:
            token = await self._create_account_locked()
            if not token:
                return None

            for domain in self._ordered_domains():
                try:
                    return await self._create_page_locked(domain, title, html_content, commit.commit_url)
                except TelegraphException as exc:
                    if "ACCESS_TOKEN_INVALID" in str(exc):
                        logger.warning("Telegraph access token invalid on %s; regenerating account.", domain)
                        self._access_token = None
                        self._domain = domain
                        await self._close_client()
                        if not await self._create_account_locked():
                            return None
                        try:
                            return await self._create_page_locked(
                                self._domain, title, html_content, commit.commit_url
                            )
                        except Exception as retry_exc:
                            logger.warning(
                                "Telegraph publish retry failed for %s: %s",
                                commit.short_sha,
                                _format_error(retry_exc),
                            )
                            return None
                    logger.warning(
                        "Telegraph publish failed for %s on %s: %s",
                        commit.short_sha,
                        domain,
                        _format_error(exc),
                    )
                    return None
                except Exception as exc:
                    logger.warning(
                        "Telegraph publish failed for %s on %s: %s",
                        commit.short_sha,
                        domain,
                        _format_error(exc),
                    )
                    await self._close_client()
                    if not _is_transport_error(exc):
                        return None
            return None

    @staticmethod
    def _build_html(commit: CommitInfo) -> str:
        esc = html.escape
        parts = [
            f"<h3>{esc(commit.title)}</h3>",
            f"<p><b>Repository:</b> {esc(commit.owner)}/{esc(commit.repo_name)}<br/>"
            f"<b>Branch:</b> <code>{esc(commit.branch)}</code><br/>"
            f"<b>Commit SHA:</b> <code>{esc(commit.sha)}</code><br/>"
            f"<b>Author:</b> {esc(commit.author_name)}<br/>"
            f"<b>Committer:</b> {esc(commit.committer_name)}<br/>"
            f"<b>Changes:</b> {commit.changed_files_count} files "
            f"(+{commit.additions} / -{commit.deletions})</p>",
            f"<p><a href=\"{esc(commit.commit_url)}\">View Commit</a></p>",
        ]
        if commit.compare_url:
            parts.append(f"<p><a href=\"{esc(commit.compare_url)}\">View Comparison Diff</a></p>")

        if commit.message:
            parts.append("<h4>Commit Message</h4>")
            parts.append(f"<pre>{esc(commit.message)}</pre>")

        if commit.modified_files:
            parts.append(f"<h4>Modified Files ({len(commit.modified_files)})</h4><ul>")
            for f in commit.modified_files[:150]:
                parts.append(
                    f"<li><code>[{esc(f.status)}]</code> {esc(f.filename)} "
                    f"(+{f.additions}/-{f.deletions})</li>"
                )
            if len(commit.modified_files) > 150:
                parts.append(f"<li>... and {len(commit.modified_files) - 150} more files</li>")
            parts.append("</ul>")

        return "".join(parts)

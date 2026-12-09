"""Telegraph publishing service for extended commit details and changelogs."""

from __future__ import annotations

import html
import logging
from typing import Optional

from telegraph.aio import Telegraph

from app.models.commit import CommitInfo

logger = logging.getLogger(__name__)


class TelegraphService:
    """Publishes rich commit summaries and modified-file tables to Telegra.ph."""

    def __init__(self, access_token: Optional[str] = None, author_name: str = "GitHub Repo Archiver") -> None:
        self._access_token = access_token
        self._author_name = author_name
        self._client: Optional[Telegraph] = None

    @property
    def access_token(self) -> Optional[str]:
        return self._access_token

    async def ensure_account(self) -> Optional[str]:
        if self._client is None:
            self._client = Telegraph(access_token=self._access_token)
        if not self._access_token:
            try:
                account = await self._client.create_account(
                    short_name="GHArchiver",
                    author_name=self._author_name,
                )
                self._access_token = account.get("access_token")
                if self._access_token:
                    self._client = Telegraph(access_token=self._access_token)
            except Exception as exc:
                logger.warning("Failed to create Telegraph account: %s", exc)
                return None
        return self._access_token

    async def publish_commit(self, commit: CommitInfo) -> Optional[str]:
        """Create a Telegra.ph page for a commit and return its URL, or None on failure."""
        token = await self.ensure_account()
        if not token or self._client is None:
            return None

        title = f"{commit.owner}/{commit.repo_name} @ {commit.short_sha}"
        html_content = self._build_html(commit)

        try:
            response = await self._client.create_page(
                title=title[:256],
                html_content=html_content,
                author_name=self._author_name,
                author_url=commit.commit_url,
            )
            return response.get("url")
        except Exception as exc:
            logger.warning("Telegraph publish failed for %s: %s", commit.short_sha, exc)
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
            f"<p><a href=\"{esc(commit.commit_url)}\">View Commit on GitHub</a></p>",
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

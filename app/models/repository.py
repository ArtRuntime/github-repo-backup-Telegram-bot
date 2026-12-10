"""Models for GitHub repository configuration, branches, and sync options."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional
from urllib.parse import urlparse

from pydantic import BaseModel, Field, model_validator


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class GitProvider(str, Enum):
    """Supported public Git hosting providers."""

    GITHUB = "github"
    GITLAB = "gitlab"
    CODEBERG = "codeberg"
    GITEA = "gitea"
    BITBUCKET = "bitbucket"
    HUGGINGFACE = "huggingface"


_SHORTHAND_RE = re.compile(r"^([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")
_PATH_PART_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def parse_repo_input(raw: str) -> tuple[GitProvider, str, str, str]:
    """Parse a repository URL or `owner/repo` shorthand into `(provider, host_url, owner, repo)`.

    Supports GitHub, GitLab (including nested groups & self-hosted), Codeberg,
    Gitea/Forgejo instances, and Bitbucket.
    """
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError("Repository URL or owner/repo cannot be empty.")

    # Shorthand owner/repo -> GitHub
    if "://" not in cleaned:
        match = _SHORTHAND_RE.match(cleaned)
        if not match:
            raise ValueError(
                "Invalid repository format. Use 'owner/repo' or a full HTTPS URL "
                "(GitHub, GitLab, Codeberg, Gitea/Forgejo, Bitbucket)."
            )
        owner, repo = match.group(1), match.group(2)
        if owner in {".", ".."} or repo in {".", ".."}:
            raise ValueError("Invalid repository owner or name.")
        return GitProvider.GITHUB, "https://github.com", owner, repo

    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Invalid repository URL. Must start with https:// or http://.")

    host = parsed.netloc.lower()
    host_url = f"{parsed.scheme}://{parsed.netloc}"
    path = parsed.path.strip("/")
    if path.endswith(".git"):
        path = path[:-4]
    parts = [p for p in path.split("/") if p]
    if len(parts) < 2:
        raise ValueError("Repository URL must include owner and repository name.")
    for p in parts:
        if p in {".", ".."} or not _PATH_PART_RE.match(p):
            raise ValueError("Invalid repository path segment.")

    if host in {"github.com", "www.github.com"}:
        if len(parts) != 2:
            raise ValueError("GitHub URL must be in the format https://github.com/owner/repo.")
        return GitProvider.GITHUB, "https://github.com", parts[0], parts[1]

    if "gitlab" in host:
        # GitLab supports nested groups: group/subgroup/repo
        owner = "/".join(parts[:-1])
        repo = parts[-1]
        return GitProvider.GITLAB, host_url, owner, repo

    if host in {"codeberg.org", "www.codeberg.org"}:
        if len(parts) != 2:
            raise ValueError("Codeberg URL must be in the format https://codeberg.org/owner/repo.")
        return GitProvider.CODEBERG, "https://codeberg.org", parts[0], parts[1]

    if host in {"bitbucket.org", "www.bitbucket.org"}:
        if len(parts) != 2:
            raise ValueError("Bitbucket URL must be in the format https://bitbucket.org/workspace/repo.")
        return GitProvider.BITBUCKET, "https://bitbucket.org", parts[0], parts[1]

    if host in {"huggingface.co", "www.huggingface.co", "hf.co"}:
        if len(parts) == 3 and parts[0] in {"datasets", "spaces"}:
            return GitProvider.HUGGINGFACE, "https://huggingface.co", f"{parts[0]}/{parts[1]}", parts[2]
        if len(parts) == 2:
            return GitProvider.HUGGINGFACE, "https://huggingface.co", parts[0], parts[1]
        raise ValueError(
            "Hugging Face URL must be https://huggingface.co/owner/repo, "
            "https://huggingface.co/datasets/owner/repo, or https://huggingface.co/spaces/owner/repo."
        )

    # Default for gitea.com, Forgejo, and other self-hosted Git instances
    if len(parts) != 2:
        raise ValueError("Repository URL must be in the format https://host/owner/repo.")
    return GitProvider.GITEA, host_url, parts[0], parts[1]


def parse_github_repo_input(raw: str) -> tuple[str, str]:
    """Backwards-compatible GitHub-only parser returning `(owner, repo)`."""
    provider, _host, owner, repo = parse_repo_input(raw)
    if provider != GitProvider.GITHUB:
        raise ValueError("Expected a GitHub repository URL or owner/repo.")
    return owner, repo


class InitialSyncMode(str, Enum):
    """Initial synchronization behavior when adding a repository."""

    LATEST = "latest"
    FUTURE_ONLY = "future_only"
    LAST_N = "last_n"
    SINCE_SHA = "since_sha"
    SINCE_DATE = "since_date"


class CommitFilter(BaseModel):
    """Commit filtering preferences for a repository."""

    ignore_merge_commits: bool = Field(default=False)
    include_authors: list[str] = Field(default_factory=list)
    exclude_authors: list[str] = Field(default_factory=list)
    min_changed_files: int = Field(default=0, ge=0)
    ignore_message_patterns: list[str] = Field(default_factory=list)


class ArchiveSettings(BaseModel):
    """Archive naming, caption, Telegraph, and splitting settings."""

    filename_template: str = Field(
        default="{owner}_{repo}_{branch}_{short_sha}_{datetime}.zip",
        description="Customizable archive filename template",
    )
    caption_template: Optional[str] = Field(
        default=None,
        description="Optional custom caption template; uses default rich format if None",
    )
    publish_telegraph: bool = Field(default=True)
    notify_on_upload: bool = Field(default=True)
    split_enabled: bool = Field(default=True)
    split_size_mb: int = Field(
        default=1800,
        ge=10,
        le=2000,
        description="Split archives exceeding this size in MB (1800 MB default, under 2 GB Telegram Bot limit)",
    )


class BranchState(BaseModel):
    """Independent monitoring state for a single branch."""

    branch_name: str
    last_sha: Optional[str] = None
    etag: Optional[str] = None
    last_checked_at: Optional[datetime] = None
    last_commit_at: Optional[datetime] = None
    initial_sync_completed: bool = False
    known_recent_shas: list[str] = Field(
        default_factory=list,
        description="Recent SHAs processed on this branch to detect force-pushes and prevent duplicates",
    )


def normalize_branch_states(raw: Any) -> dict[str, Any]:
    """Flatten nested branch_states dicts caused by dotted branch names in MongoDB (e.g. '16.0')."""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}

    def _walk(node: Any, prefix: str) -> None:
        if isinstance(node, BranchState):
            out[node.branch_name or prefix] = node
            return
        if not isinstance(node, dict):
            return
        if "branch_name" in node or "initial_sync_completed" in node or "last_sha" in node:
            entry = dict(node)
            bname = entry.get("branch_name") or prefix
            if bname:
                entry["branch_name"] = bname
                out[bname] = entry
            return
        for k, v in node.items():
            next_prefix = f"{prefix}.{k}" if prefix else str(k)
            _walk(v, next_prefix)

    for k, v in raw.items():
        _walk(v, str(k))
    return out


class RepositoryConfig(BaseModel):
    """Monitored Git repository configuration stored in MongoDB."""

    repo_id: str = Field(..., description="Internal unique ID (e.g., repo_xxxxxx)")
    provider: GitProvider = Field(default=GitProvider.GITHUB)
    host_url: str = Field(default="https://github.com")
    github_repo_id: int = Field(..., description="Unique numeric repository ID for rename tracking")
    owner: str
    name: str
    full_name: str
    repo_url: str
    default_branch: str = "main"
    description: Optional[str] = None
    is_private: bool = False

    monitored_branches: list[str] = Field(default_factory=lambda: ["main"])
    branch_states: dict[str, BranchState] = Field(default_factory=dict)

    monitoring_interval_seconds: int = Field(default=60, ge=15, le=86400)
    assigned_account_id: Optional[str] = Field(
        default=None, description="Assigned Telegram account ID; uses default if None"
    )
    destination_chat_ids: list[int] = Field(default_factory=list)

    commit_filter: CommitFilter = Field(default_factory=CommitFilter)
    archive_settings: ArchiveSettings = Field(default_factory=ArchiveSettings)

    enabled: bool = Field(default=True)
    unavailable_reason: Optional[str] = Field(default=None)

    initial_sync_mode: InitialSyncMode = Field(default=InitialSyncMode.LATEST)
    initial_sync_value: Optional[str] = Field(
        default=None, description="N for last_n, SHA for since_sha, ISO date for since_date"
    )

    added_by_admin_id: int
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    @model_validator(mode="before")
    @classmethod
    def _repair_dotted_branch_states(cls, data: Any) -> Any:
        if isinstance(data, dict) and "branch_states" in data:
            data = dict(data)
            data["branch_states"] = normalize_branch_states(data.get("branch_states"))
        return data

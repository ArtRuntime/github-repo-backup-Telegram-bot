"""Models for GitHub commit metadata."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ModifiedFile(BaseModel):
    """Individual modified file summary from a GitHub commit."""

    filename: str
    status: str = "modified"
    additions: int = 0
    deletions: int = 0
    changes: int = 0


class CommitInfo(BaseModel):
    """Complete commit metadata retrieved from GitHub and stored in MongoDB."""

    commit_key: str = Field(..., description="Unique key: {github_repo_id}:{branch}:{sha}")
    repo_id: str
    github_repo_id: int
    owner: str
    repo_name: str
    branch: str

    sha: str
    short_sha: str
    title: str
    message: str
    author_name: str
    author_email: Optional[str] = None
    author_login: Optional[str] = None
    committer_name: str
    committer_email: Optional[str] = None
    author_timestamp: Optional[datetime] = None
    committer_timestamp: Optional[datetime] = None

    parent_shas: list[str] = Field(default_factory=list)
    changed_files_count: int = 0
    additions: int = 0
    deletions: int = 0
    modified_files: list[ModifiedFile] = Field(default_factory=list)

    commit_url: str
    compare_url: Optional[str] = None
    telegraph_url: Optional[str] = None
    detected_at: datetime = Field(default_factory=utc_now)

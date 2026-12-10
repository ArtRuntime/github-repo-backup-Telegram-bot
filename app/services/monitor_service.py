"""Continuous GitHub repository & branch monitoring service."""

from __future__ import annotations

import asyncio
import html
import logging
import re
import secrets
from datetime import datetime, timezone
from typing import Optional

from app.db.mongo import MongoStore
from app.models.commit import CommitInfo
from app.models.repository import (
    BranchState,
    CommitFilter,
    InitialSyncMode,
    RepositoryConfig,
)
from app.models.task import TaskStatus, UploadTask
from app.services.account_manager import AccountManager
from app.services.github_client import (
    GitHubClient,
    GitHubError,
    GitHubNotFoundError,
    GitHubRateLimitError,
    GitHubUnavailableError,
)

logger = logging.getLogger(__name__)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _passes_commit_filter(commit: CommitInfo, cf: CommitFilter) -> bool:
    if cf.ignore_merge_commits and len(commit.parent_shas) > 1:
        return False

    author_candidates = {
        v.lower()
        for v in (commit.author_name, commit.author_login or "")
        if v
    }
    if cf.include_authors:
        allowed = {a.lower() for a in cf.include_authors}
        if not (author_candidates & allowed):
            return False
    if cf.exclude_authors:
        blocked = {a.lower() for a in cf.exclude_authors}
        if author_candidates & blocked:
            return False

    if cf.min_changed_files > 0 and commit.changed_files_count < cf.min_changed_files:
        return False

    if cf.ignore_message_patterns:
        for pattern in cf.ignore_message_patterns:
            try:
                if re.search(pattern, commit.message, re.IGNORECASE):
                    return False
            except re.error:
                if pattern.lower() in commit.message.lower():
                    return False

    return True


class MonitorService:
    """Polls enabled GitHub repositories and schedules commit archive tasks."""

    def __init__(
        self,
        *,
        store: MongoStore,
        github: GitHubClient,
        account_manager: AccountManager,
    ) -> None:
        self._store = store
        self._github = github
        self._account_manager = account_manager
        self._loop_task: Optional[asyncio.Task[None]] = None
        self._repo_locks: dict[str, asyncio.Lock] = {}
        self._stopped = False

    def _get_lock(self, repo_id: str) -> asyncio.Lock:
        if repo_id not in self._repo_locks:
            self._repo_locks[repo_id] = asyncio.Lock()
        return self._repo_locks[repo_id]

    async def start(self) -> None:
        self._stopped = False
        if self._loop_task is None or self._loop_task.done():
            self._loop_task = asyncio.create_task(self._scheduler_loop(), name="github-monitor-loop")
        logger.info("MonitorService started.")

    async def stop(self) -> None:
        self._stopped = True
        if self._loop_task and not self._loop_task.done():
            self._loop_task.cancel()
            await asyncio.gather(self._loop_task, return_exceptions=True)
        logger.info("MonitorService stopped.")

    async def _scheduler_loop(self) -> None:
        while not self._stopped:
            try:
                if (
                    self._github.rate_limit.remaining == 0
                    and self._github.rate_limit.reset_at
                    and self._github.rate_limit.reset_at > utc_now()
                ):
                    wait_sec = min(
                        (self._github.rate_limit.reset_at - utc_now()).total_seconds() + 2,
                        900,
                    )
                    logger.warning("GitHub rate limit exhausted; sleeping %.1fs.", wait_sec)
                    await asyncio.sleep(max(wait_sec, 5))
                    continue

                repos = await self._store.list_repositories(only_enabled=True)
                now = utc_now()
                due_repos = [repo for repo in repos if self._is_repo_due(repo, now)]

                if due_repos and not self._stopped:
                    sem = asyncio.Semaphore(5)

                    async def _sync_guarded(r_id: str) -> None:
                        async with sem:
                            if not self._stopped:
                                await self.sync_repository(r_id)

                    results = await asyncio.gather(
                        *(_sync_guarded(r.repo_id) for r in due_repos),
                        return_exceptions=True,
                    )
                    for res in results:
                        if isinstance(res, Exception) and not isinstance(res, asyncio.CancelledError):
                            logger.warning("Repository sync task raised: %s", res)

            except asyncio.CancelledError:
                break
            except GitHubRateLimitError as exc:
                logger.warning("Rate limit hit in monitor loop: %s", exc)
            except Exception as exc:
                logger.exception("Error in monitor scheduler loop: %s", exc)

            await asyncio.sleep(5)

    @staticmethod
    def _is_repo_due(repo: RepositoryConfig, now: datetime) -> bool:
        if not repo.monitored_branches:
            return False
        for branch in repo.monitored_branches:
            st = repo.branch_states.get(branch)
            if st is None or st.last_checked_at is None:
                return True
            elapsed = (now - st.last_checked_at).total_seconds()
            if elapsed >= repo.monitoring_interval_seconds:
                return True
        return False

    async def sync_repository(self, repo_id: str) -> int:
        """Check all monitored branches of a repository and enqueue new commits.

        Returns total number of new tasks created.
        """
        lock = self._get_lock(repo_id)
        async with lock:
            repo = await self._store.get_repository(repo_id)
            if not repo:
                return 0

            repo = await self._verify_or_update_repo_identity(repo)
            if repo is None or not repo.enabled:
                return 0

            total_queued = 0
            for branch in list(repo.monitored_branches):
                try:
                    queued = await self._sync_branch(repo, branch)
                    total_queued += queued
                except GitHubNotFoundError:
                    logger.warning("Branch '%s' not found in %s.", branch, repo.full_name)
                    st = repo.branch_states.get(branch) or BranchState(branch_name=branch)
                    st.last_checked_at = utc_now()
                    await self._store.update_branch_state(repo.repo_id, branch, st)
                except GitHubRateLimitError:
                    raise
                except GitHubError as exc:
                    logger.warning("GitHub error syncing %s@%s: %s", repo.full_name, branch, exc)
                except Exception as exc:
                    logger.exception("Unexpected error syncing %s@%s: %s", repo.full_name, branch, exc)

            return total_queued

    async def upload_latest_commits(self, repo_id: str) -> int:
        """Force-enqueue the latest commit of each monitored branch for upload.

        Unlike `sync_repository`, this re-uploads the latest commit even if that
        commit SHA was already archived previously.
        """
        lock = self._get_lock(repo_id)
        async with lock:
            repo = await self._store.get_repository(repo_id)
            if not repo:
                return 0

            repo = await self._verify_or_update_repo_identity(repo)
            if repo is None:
                return 0

            branches = list(repo.monitored_branches) or [repo.default_branch]
            total_queued = 0
            now = utc_now()
            for branch in branches:
                try:
                    commits_page, new_etag, _status = await self._github.list_commits(
                        repo.owner,
                        repo.name,
                        branch,
                        per_page=1,
                        page=1,
                        provider=repo.provider.value,
                        host_url=repo.host_url,
                    )
                    if not commits_page:
                        continue
                    head_sha = commits_page[0]["sha"]
                    if await self._process_detected_commit(repo, branch, head_sha, force=True):
                        total_queued += 1
                    st = repo.branch_states.get(branch) or BranchState(branch_name=branch)
                    st.last_sha = head_sha
                    st.last_checked_at = now
                    st.initial_sync_completed = True
                    if new_etag:
                        st.etag = new_etag
                    await self._store.update_branch_state(repo.repo_id, branch, st)
                except GitHubNotFoundError:
                    logger.warning("Branch '%s' not found in %s.", branch, repo.full_name)
                except GitHubRateLimitError:
                    raise
                except GitHubError as exc:
                    logger.warning("GitHub error fetching latest for %s@%s: %s", repo.full_name, branch, exc)
                except Exception as exc:
                    logger.exception("Unexpected error fetching latest for %s@%s: %s", repo.full_name, branch, exc)

            return total_queued

    async def _verify_or_update_repo_identity(
        self, repo: RepositoryConfig
    ) -> Optional[RepositoryConfig]:
        """Detect repository renames/transfers, deletions, or DMCA/DRM takedowns."""
        prov = repo.provider.value
        host = repo.host_url
        try:
            meta = await self._github.get_repository(
                repo.owner, repo.name, provider=prov, host_url=host
            )
        except GitHubUnavailableError as exc:
            await self._handle_removed_repository(
                repo,
                f"DMCA / DRM takedown or repository blocked ({exc})",
            )
            return None
        except GitHubNotFoundError:
            try:
                meta = await self._github.get_repository_by_id(
                    repo.github_repo_id,
                    provider=prov,
                    host_url=host,
                    owner=repo.owner,
                    repo=repo.name,
                )
            except GitHubUnavailableError as exc:
                await self._handle_removed_repository(
                    repo,
                    f"DMCA / DRM takedown or repository blocked ({exc})",
                )
                return None
            except GitHubNotFoundError:
                await self._handle_removed_repository(
                    repo,
                    "Repository was deleted or made private (404).",
                )
                return None

        new_owner = meta["owner"]["login"]
        new_name = meta["name"]
        new_full = meta["full_name"]
        if new_full != repo.full_name or meta.get("default_branch") != repo.default_branch:
            logger.info("Repository updated: %s -> %s", repo.full_name, new_full)
            repo.owner = new_owner
            repo.name = new_name
            repo.full_name = new_full
            repo.repo_url = meta.get("html_url", repo.repo_url)
            repo.default_branch = meta.get("default_branch", repo.default_branch)
            repo.unavailable_reason = None
            await self._store.save_repository(repo)
        return repo

    async def _handle_removed_repository(self, repo: RepositoryConfig, reason: str) -> None:
        """Remove a deleted or DMCA-takedown repository from future syncs and notify admins."""
        await self._store.delete_repository(repo.repo_id)
        logger.warning(
            "Repository %s (%s) removed from future syncs: %s",
            repo.full_name,
            repo.repo_id,
            reason,
        )
        await self._account_manager.notify_all_admins(
            f"⚠️ <b>Repository Removed from Monitoring</b>\n\n"
            f"• <b>Repository:</b> {html.escape(repo.full_name)} (<code>{html.escape(repo.repo_id)}</code>)\n"
            f"• <b>Reason:</b> {html.escape(reason[:300])}\n"
            f"• <b>Action:</b> Automatically removed from future syncs."
        )

    async def _sync_branch(self, repo: RepositoryConfig, branch: str) -> int:
        state = repo.branch_states.get(branch) or BranchState(branch_name=branch)
        now = utc_now()

        if not state.initial_sync_completed:
            return await self._perform_initial_sync(repo, branch, state, now)

        commits_page, new_etag, status = await self._github.list_commits(
            repo.owner,
            repo.name,
            branch,
            per_page=30,
            page=1,
            etag=state.etag,
            provider=repo.provider.value,
            host_url=repo.host_url,
        )
        state.last_checked_at = now
        if status == 304 or commits_page is None:
            await self._store.update_branch_state(repo.repo_id, branch, state)
            return 0

        state.etag = new_etag
        if not commits_page:
            await self._store.update_branch_state(repo.repo_id, branch, state)
            return 0

        head_sha = commits_page[0]["sha"]
        if head_sha == state.last_sha:
            await self._store.update_branch_state(repo.repo_id, branch, state)
            return 0

        shas_to_process: list[str] = []
        compare_url: Optional[str] = None

        if state.last_sha:
            try:
                comp = await self._github.compare_commits(
                    repo.owner,
                    repo.name,
                    state.last_sha,
                    head_sha,
                    provider=repo.provider.value,
                    host_url=repo.host_url,
                )
                compare_url = comp.get("html_url")
                comp_status = comp.get("status")
                if comp_status == "ahead" and comp.get("total_commits", 0) <= 250:
                    shas_to_process = [c["sha"] for c in comp.get("commits", [])]
                elif comp_status == "unsupported":
                    shas_to_process = await self._collect_until_sha(
                        repo,
                        branch,
                        stop_sha=state.last_sha,
                        known_shas=state.known_recent_shas,
                        max_pages=5,
                    )
                elif comp_status in ("diverged", "behind"):
                    logger.warning(
                        "History rewrite/force-push detected on %s@%s (%s -> %s).",
                        repo.full_name,
                        branch,
                        state.last_sha[:8],
                        head_sha[:8],
                    )
                    shas_to_process = await self._collect_unseen_shas(
                        repo, branch, state.known_recent_shas, max_commits=30
                    )
                elif comp_status == "ahead":
                    shas_to_process = await self._collect_until_sha(
                        repo, branch, stop_sha=state.last_sha, max_pages=10
                    )
            except GitHubNotFoundError:
                logger.warning(
                    "Base SHA %s not found on %s@%s (force-push suspected).",
                    state.last_sha[:8],
                    repo.full_name,
                    branch,
                )
                shas_to_process = await self._collect_unseen_shas(
                    repo, branch, state.known_recent_shas, max_commits=30
                )
        else:
            shas_to_process = [head_sha]

        queued = 0
        for sha in shas_to_process:
            created = await self._process_detected_commit(
                repo, branch, sha, compare_url=compare_url
            )
            if created:
                queued += 1
            if sha not in state.known_recent_shas:
                state.known_recent_shas.append(sha)

        state.last_sha = head_sha
        for c in reversed(commits_page[:30]):
            if c["sha"] not in state.known_recent_shas:
                state.known_recent_shas.append(c["sha"])
        state.known_recent_shas = state.known_recent_shas[-100:]
        state.last_commit_at = now
        await self._store.update_branch_state(repo.repo_id, branch, state)
        return queued

    async def _perform_initial_sync(
        self, repo: RepositoryConfig, branch: str, state: BranchState, now: datetime
    ) -> int:
        mode = repo.initial_sync_mode
        commits_page, new_etag, _ = await self._github.list_commits(
            repo.owner,
            repo.name,
            branch,
            per_page=30,
            page=1,
            provider=repo.provider.value,
            host_url=repo.host_url,
        )
        state.last_checked_at = now
        state.etag = new_etag
        state.initial_sync_completed = True

        if not commits_page:
            await self._store.update_branch_state(repo.repo_id, branch, state)
            return 0

        head_sha = commits_page[0]["sha"]
        shas_to_process: list[str] = []

        if mode == InitialSyncMode.FUTURE_ONLY:
            state.last_sha = head_sha
            state.known_recent_shas = [c["sha"] for c in commits_page[:30]]
            await self._store.update_branch_state(repo.repo_id, branch, state)
            return 0

        elif mode == InitialSyncMode.LATEST:
            shas_to_process = [head_sha]

        elif mode == InitialSyncMode.LAST_N:
            try:
                n = max(1, min(int(repo.initial_sync_value or "5"), 100))
            except ValueError:
                n = 5
            collected = await self._collect_n_shas(repo, branch, n)
            shas_to_process = collected

        elif mode == InitialSyncMode.SINCE_SHA:
            target_sha = (repo.initial_sync_value or "").strip()
            if target_sha:
                shas_to_process = await self._collect_until_sha(
                    repo, branch, stop_sha=target_sha, include_stop=True, max_pages=10
                )
            else:
                shas_to_process = [head_sha]

        elif mode == InitialSyncMode.SINCE_DATE:
            since_dt = None
            if repo.initial_sync_value:
                try:
                    since_dt = datetime.fromisoformat(
                        repo.initial_sync_value.replace("Z", "+00:00")
                    )
                    if since_dt.tzinfo is None:
                        since_dt = since_dt.replace(tzinfo=timezone.utc)
                except ValueError:
                    since_dt = None
            shas_to_process = await self._collect_since_date(repo, branch, since_dt)

        queued = 0
        for sha in shas_to_process:
            if await self._process_detected_commit(repo, branch, sha, force=True):
                queued += 1
            if sha not in state.known_recent_shas:
                state.known_recent_shas.append(sha)

        state.last_sha = head_sha
        for c in reversed(commits_page[:30]):
            if c["sha"] not in state.known_recent_shas:
                state.known_recent_shas.append(c["sha"])
        state.known_recent_shas = state.known_recent_shas[-100:]
        state.last_commit_at = now
        await self._store.update_branch_state(repo.repo_id, branch, state)
        return queued

    async def _collect_n_shas(self, repo: RepositoryConfig, branch: str, n: int) -> list[str]:
        shas: list[str] = []
        seen: set[str] = set()
        page = 1
        while len(shas) < n and page <= 10:
            items, _, _ = await self._github.list_commits(
                repo.owner,
                repo.name,
                branch,
                per_page=min(100, n - len(shas)),
                page=page,
                provider=repo.provider.value,
                host_url=repo.host_url,
            )
            if not items:
                break
            added_this_page = 0
            for c in items:
                sha = c["sha"]
                if sha not in seen:
                    seen.add(sha)
                    shas.append(sha)
                    added_this_page += 1
                    if len(shas) >= n:
                        break
            if added_this_page == 0:
                break
            page += 1
        return list(reversed(shas[:n]))

    async def _collect_until_sha(
        self,
        repo: RepositoryConfig,
        branch: str,
        *,
        stop_sha: str,
        include_stop: bool = False,
        known_shas: Optional[list[str]] = None,
        max_pages: int = 10,
    ) -> list[str]:
        shas: list[str] = []
        known_set = set(known_shas or [])
        for page in range(1, max_pages + 1):
            items, _, _ = await self._github.list_commits(
                repo.owner,
                repo.name,
                branch,
                per_page=50,
                page=page,
                provider=repo.provider.value,
                host_url=repo.host_url,
            )
            if not items:
                break
            found = False
            for c in items:
                sha = c["sha"]
                if sha == stop_sha or sha.startswith(stop_sha):
                    if include_stop:
                        shas.append(sha)
                    found = True
                    break
                if sha in known_set:
                    found = True
                    break
                shas.append(sha)
            if found or len(items) < 50:
                break
        return list(reversed(shas))

    async def _collect_since_date(
        self, repo: RepositoryConfig, branch: str, since_dt: Optional[datetime]
    ) -> list[str]:
        shas: list[str] = []
        seen: set[str] = set()
        for page in range(1, 11):
            items, _, _ = await self._github.list_commits(
                repo.owner,
                repo.name,
                branch,
                per_page=50,
                page=page,
                since=since_dt,
                provider=repo.provider.value,
                host_url=repo.host_url,
            )
            if not items:
                break
            reached_older = False
            added_this_page = 0
            for c in items:
                sha = c["sha"]
                if sha in seen:
                    continue
                if since_dt is not None:
                    commit_obj = c.get("commit") or {}
                    date_str = (
                        (commit_obj.get("committer") or {}).get("date")
                        or (commit_obj.get("author") or {}).get("date")
                    )
                    if date_str:
                        try:
                            c_dt = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
                            if c_dt.tzinfo is None:
                                c_dt = c_dt.replace(tzinfo=timezone.utc)
                            if c_dt < since_dt:
                                reached_older = True
                                break
                        except ValueError:
                            pass
                seen.add(sha)
                shas.append(sha)
                added_this_page += 1
            if reached_older or added_this_page == 0:
                break
        return list(reversed(shas))

    async def _collect_unseen_shas(
        self,
        repo: RepositoryConfig,
        branch: str,
        known_shas: list[str],
        max_commits: int = 30,
    ) -> list[str]:
        items, _, _ = await self._github.list_commits(
            repo.owner,
            repo.name,
            branch,
            per_page=max_commits,
            page=1,
            provider=repo.provider.value,
            host_url=repo.host_url,
        )
        if not items:
            return []
        known_set = set(known_shas)
        unseen = [c["sha"] for c in items if c["sha"] not in known_set]
        return list(reversed(unseen))

    async def archive_specific_commit(
        self, repo_id: str, branch: str, sha: str
    ) -> Optional[UploadTask]:
        """Manually archive a specific commit SHA for a repository."""
        repo = await self._store.get_repository(repo_id)
        if not repo:
            return None
        raw = await self._github.get_commit(
            repo.owner,
            repo.name,
            sha,
            provider=repo.provider.value,
            host_url=repo.host_url,
        )
        commit = self._github.parse_commit_info(
            raw,
            repo_id=repo.repo_id,
            github_repo_id=repo.github_repo_id,
            owner=repo.owner,
            repo_name=repo.name,
            branch=branch,
        )
        await self._store.save_commit(commit)
        return await self._create_and_enqueue_task(repo, commit)

    async def _process_detected_commit(
        self,
        repo: RepositoryConfig,
        branch: str,
        sha: str,
        *,
        compare_url: Optional[str] = None,
        force: bool = False,
    ) -> bool:
        commit_key = f"{repo.repo_id}:{branch}:{sha}"
        if not force and await self._store.commit_exists(commit_key):
            return False

        raw = await self._github.get_commit(
            repo.owner,
            repo.name,
            sha,
            provider=repo.provider.value,
            host_url=repo.host_url,
        )
        commit = self._github.parse_commit_info(
            raw,
            repo_id=repo.repo_id,
            github_repo_id=repo.github_repo_id,
            owner=repo.owner,
            repo_name=repo.name,
            branch=branch,
            compare_url=compare_url,
        )
        await self._store.save_commit(commit)

        if not _passes_commit_filter(commit, repo.commit_filter):
            logger.info("Commit %s on %s@%s skipped by commit filter.", commit.short_sha, repo.full_name, branch)
            return False

        if not repo.destination_chat_ids:
            logger.warning("Repository %s has no destination chats; skipping upload.", repo.full_name)
            return False

        await self._create_and_enqueue_task(repo, commit)
        return True

    async def _create_and_enqueue_task(
        self, repo: RepositoryConfig, commit: CommitInfo
    ) -> UploadTask:
        account_id = repo.assigned_account_id
        if not account_id:
            default_acc = await self._store.get_default_account(owner_id=repo.added_by_admin_id)
            account_id = default_acc.account_id if default_acc else None

        task = UploadTask(
            task_id=f"task_{secrets.token_hex(5)}",
            repo_id=repo.repo_id,
            repo_full_name=repo.full_name,
            branch=commit.branch,
            sha=commit.sha,
            short_sha=commit.short_sha,
            account_id=account_id,
            destination_chat_ids=list(repo.destination_chat_ids),
            status=TaskStatus.PENDING,
            notify_on_upload=repo.archive_settings.notify_on_upload,
        )
        await self._store.create_task(task)
        await self._account_manager.enqueue_task(task)
        return task

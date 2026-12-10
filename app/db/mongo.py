"""Exclusive MongoDB storage layer built on PyMongo AsyncMongoClient."""

from __future__ import annotations

import logging
import random
from datetime import datetime, timezone
from typing import Any, Optional

from pymongo import AsyncMongoClient, ASCENDING, DESCENDING
from pymongo.asynchronous.database import AsyncDatabase

from app.models.account import AccountStatus, AuthClientType, AuthSession, AuthSessionStep, TelegramAccount
from app.models.commit import CommitInfo
from app.models.repository import BranchState, RepositoryConfig, normalize_branch_states
from app.models.settings import AppSettings, WizardState
from app.models.task import ArchiveRecord, TaskStatus, UploadTask

logger = logging.getLogger(__name__)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class MongoStore:
    """Asynchronous MongoDB repository for all application state."""

    def __init__(self, uri: str, db_name: str = "github_archiver") -> None:
        self._uri = uri
        self._db_name = db_name
        self._client: Optional[AsyncMongoClient] = None
        self._db: Optional[AsyncDatabase] = None

    @property
    def db(self) -> AsyncDatabase:
        if self._db is None:
            raise RuntimeError("MongoStore is not connected. Call connect() first.")
        return self._db

    async def connect(self) -> None:
        """Connect to MongoDB and ensure all indexes exist."""
        self._client = AsyncMongoClient(
            self._uri, tz_aware=True, maxPoolSize=5, minPoolSize=0
        )
        self._db = self._client[self._db_name]
        await self.ping()
        await self._ensure_indexes()
        logger.info("Connected to MongoDB database '%s'.", self._db_name)

    async def close(self) -> None:
        """Close the MongoDB client connection."""
        if self._client is not None:
            await self._client.close()
            self._client = None
            self._db = None
            logger.info("Closed MongoDB connection.")

    async def ping(self) -> bool:
        """Ping MongoDB to verify connectivity."""
        await self.db.command("ping")
        return True

    async def _ensure_indexes(self) -> None:
        await self.db["accounts"].create_index([("account_id", ASCENDING)], unique=True)
        await self.db["accounts"].create_index([("telegram_user_id", ASCENDING)], unique=True)

        await self.db["auth_sessions"].create_index([("token", ASCENDING)], unique=True)
        await self.db["auth_sessions"].create_index(
            [("expires_at", ASCENDING)], expireAfterSeconds=0
        )

        await self.db["repositories"].create_index([("repo_id", ASCENDING)], unique=True)
        try:
            await self.db["repositories"].drop_index("github_repo_id_1")
        except Exception:
            pass
        await self.db["repositories"].create_index(
            [("added_by_admin_id", ASCENDING), ("github_repo_id", ASCENDING)],
            unique=True,
        )

        await self.db["commits"].create_index([("commit_key", ASCENDING)], unique=True)
        await self.db["commits"].create_index(
            [("repo_id", ASCENDING), ("detected_at", DESCENDING)]
        )

        await self.db["upload_tasks"].create_index([("task_id", ASCENDING)], unique=True)
        await self.db["upload_tasks"].create_index(
            [("status", ASCENDING), ("created_at", ASCENDING)]
        )
        await self.db["upload_tasks"].create_index(
            [("account_id", ASCENDING), ("status", ASCENDING)]
        )

        await self.db["archive_history"].create_index([("archive_id", ASCENDING)], unique=True)
        await self.db["archive_history"].create_index(
            [("repo_id", ASCENDING), ("created_at", DESCENDING)]
        )
        await self.db["archive_history"].create_index([("created_at", DESCENDING)])

        await self.db["app_settings"].create_index([("settings_id", ASCENDING)], unique=True)
        await self.db["wizard_states"].create_index([("user_id", ASCENDING)], unique=True)

    # ------------------------------------------------------------------
    # AppSettings & Admins
    # ------------------------------------------------------------------
    async def get_settings(self, initial_admin_ids: list[int] | None = None) -> AppSettings:
        doc = await self.db["app_settings"].find_one({"settings_id": "global"}, {"_id": 0})
        if doc is None:
            settings = AppSettings(admin_user_ids=list(dict.fromkeys(initial_admin_ids or [])))
            await self.db["app_settings"].insert_one(settings.model_dump())
            return settings
        settings = AppSettings.model_validate(doc)
        if initial_admin_ids:
            merged = list(dict.fromkeys([*settings.admin_user_ids, *initial_admin_ids]))
            if merged != settings.admin_user_ids:
                settings.admin_user_ids = merged
                await self.save_settings(settings)
        return settings

    async def save_settings(self, settings: AppSettings) -> None:
        settings.updated_at = utc_now()
        await self.db["app_settings"].update_one(
            {"settings_id": "global"},
            {"$set": settings.model_dump()},
            upsert=True,
        )

    # ------------------------------------------------------------------
    # Wizard States
    # ------------------------------------------------------------------
    async def get_wizard_state(self, user_id: int) -> Optional[WizardState]:
        doc = await self.db["wizard_states"].find_one({"user_id": user_id}, {"_id": 0})
        return WizardState.model_validate(doc) if doc else None

    async def save_wizard_state(self, state: WizardState) -> None:
        state.updated_at = utc_now()
        await self.db["wizard_states"].update_one(
            {"user_id": state.user_id},
            {"$set": state.model_dump()},
            upsert=True,
        )

    async def clear_wizard_state(self, user_id: int) -> None:
        await self.db["wizard_states"].delete_one({"user_id": user_id})

    # ------------------------------------------------------------------
    # Telegram Accounts
    # ------------------------------------------------------------------
    async def create_account(self, account: TelegramAccount) -> None:
        if account.is_default:
            await self.db["accounts"].update_many(
                {"added_by_admin_id": account.added_by_admin_id},
                {"$set": {"is_default": False}},
            )
        await self.db["accounts"].insert_one(account.model_dump())

    async def get_account(self, account_id: str) -> Optional[TelegramAccount]:
        doc = await self.db["accounts"].find_one({"account_id": account_id}, {"_id": 0})
        return TelegramAccount.model_validate(doc) if doc else None

    async def get_account_by_telegram_id(self, telegram_user_id: int) -> Optional[TelegramAccount]:
        doc = await self.db["accounts"].find_one(
            {"telegram_user_id": telegram_user_id}, {"_id": 0}
        )
        return TelegramAccount.model_validate(doc) if doc else None

    async def list_accounts(self, owner_id: Optional[int] = None) -> list[TelegramAccount]:
        query: dict[str, Any] = {"added_by_admin_id": owner_id} if owner_id is not None else {}
        cursor = self.db["accounts"].find(query, {"_id": 0}).sort("date_added", ASCENDING)
        return [TelegramAccount.model_validate(doc) async for doc in cursor]

    async def get_default_account(self, owner_id: Optional[int] = None) -> Optional[TelegramAccount]:
        if owner_id is not None:
            doc = await self.db["accounts"].find_one(
                {"added_by_admin_id": owner_id, "is_default": True, "status": AccountStatus.ACTIVE.value},
                {"_id": 0},
            )
            if doc:
                return TelegramAccount.model_validate(doc)
            doc = await self.db["accounts"].find_one(
                {"added_by_admin_id": owner_id, "status": AccountStatus.ACTIVE.value},
                {"_id": 0},
            )
            if doc:
                return TelegramAccount.model_validate(doc)

        app_settings = await self.get_settings()
        if app_settings.admin_user_ids:
            cursor = self.db["accounts"].find(
                {
                    "added_by_admin_id": {"$in": app_settings.admin_user_ids},
                    "status": AccountStatus.ACTIVE.value,
                },
                {"_id": 0},
            )
            admin_accounts = [TelegramAccount.model_validate(d) async for d in cursor]
            if admin_accounts:
                return random.choice(admin_accounts)

        if owner_id is None:
            doc = await self.db["accounts"].find_one(
                {"is_default": True, "status": AccountStatus.ACTIVE.value}, {"_id": 0}
            )
            if doc:
                return TelegramAccount.model_validate(doc)
            doc = await self.db["accounts"].find_one(
                {"status": AccountStatus.ACTIVE.value}, {"_id": 0}
            )
            return TelegramAccount.model_validate(doc) if doc else None
        return None

    async def set_default_account(
        self, account_id: str, owner_id: Optional[int] = None
    ) -> bool:
        acc = await self.get_account(account_id)
        if not acc:
            return False
        if owner_id is not None and acc.added_by_admin_id != owner_id:
            return False
        await self.db["accounts"].update_many(
            {"added_by_admin_id": acc.added_by_admin_id},
            {"$set": {"is_default": False}},
        )
        await self.db["accounts"].update_one(
            {"account_id": account_id}, {"$set": {"is_default": True}}
        )
        return True

    async def update_account_fields(self, account_id: str, fields: dict[str, Any]) -> None:
        await self.db["accounts"].update_one({"account_id": account_id}, {"$set": fields})

    async def increment_account_stats(
        self,
        account_id: str,
        *,
        successful: int = 0,
        failed: int = 0,
        uploaded_bytes: int = 0,
    ) -> None:
        inc: dict[str, int] = {}
        if successful:
            inc["successful_uploads"] = successful
        if failed:
            inc["failed_uploads"] = failed
        if uploaded_bytes:
            inc["total_uploaded_bytes"] = uploaded_bytes
        if inc:
            await self.db["accounts"].update_one({"account_id": account_id}, {"$inc": inc})

    async def delete_account(self, account_id: str) -> bool:
        res = await self.db["accounts"].delete_one({"account_id": account_id})
        # Unassign from repositories that pointed to this account
        await self.db["repositories"].update_many(
            {"assigned_account_id": account_id}, {"$set": {"assigned_account_id": None}}
        )
        return res.deleted_count > 0

    # ------------------------------------------------------------------
    # Auth Sessions
    # ------------------------------------------------------------------
    async def create_auth_session(self, session: AuthSession) -> None:
        await self.db["auth_sessions"].insert_one(session.model_dump())

    async def get_auth_session(self, token: str) -> Optional[AuthSession]:
        doc = await self.db["auth_sessions"].find_one({"token": token}, {"_id": 0})
        return AuthSession.model_validate(doc) if doc else None

    async def update_auth_session(
        self,
        token: str,
        *,
        step: Optional[AuthSessionStep] = None,
        client_type: Optional[AuthClientType | str] = None,
        used: Optional[bool] = None,
        notify_message_id: Optional[int] = None,
    ) -> None:
        fields: dict[str, Any] = {}
        if step is not None:
            fields["step"] = step.value
        if client_type is not None:
            fields["client_type"] = (
                client_type.value if isinstance(client_type, AuthClientType) else str(client_type)
            )
        if used is not None:
            fields["used"] = used
        if notify_message_id is not None:
            fields["notify_message_id"] = notify_message_id
        if fields:
            await self.db["auth_sessions"].update_one({"token": token}, {"$set": fields})

    async def delete_auth_session(self, token: str) -> bool:
        res = await self.db["auth_sessions"].delete_one({"token": token})
        return res.deleted_count > 0

    async def pop_admin_auth_sessions(self, admin_id: int) -> list[AuthSession]:
        """Remove and return any unfinished auth sessions created by this admin."""
        cursor = self.db["auth_sessions"].find(
            {"requested_by_admin_id": admin_id},
            {"_id": 0},
        )
        sessions = [AuthSession.model_validate(doc) async for doc in cursor]
        if sessions:
            tokens = [s.token for s in sessions]
            await self.db["auth_sessions"].delete_many({"token": {"$in": tokens}})
        return sessions

    async def cancel_admin_auth_sessions(self, admin_id: int) -> list[str]:
        """Remove prior auth sessions created by this admin and return their tokens."""
        popped = await self.pop_admin_auth_sessions(admin_id)
        return [s.token for s in popped]

    async def list_active_auth_sessions(self) -> list[AuthSession]:
        """Return currently valid, unexpired, unfinished auth sessions."""
        now = utc_now()
        cursor = self.db["auth_sessions"].find(
            {
                "used": False,
                "expires_at": {"$gt": now},
                "step": {
                    "$nin": [
                        AuthSessionStep.COMPLETED.value,
                        AuthSessionStep.CANCELLED.value,
                        AuthSessionStep.EXPIRED.value,
                    ]
                },
            },
            {"_id": 0},
        )
        return [AuthSession.model_validate(doc) async for doc in cursor]

    async def list_stale_auth_sessions(
        self, *, before_utc: Optional[datetime] = None
    ) -> list[AuthSession]:
        """Return expired, completed, cancelled, or used auth sessions ready for cleanup."""
        cutoff = before_utc or utc_now()
        cursor = self.db["auth_sessions"].find(
            {
                "$or": [
                    {"used": True},
                    {
                        "step": {
                            "$in": [
                                AuthSessionStep.COMPLETED.value,
                                AuthSessionStep.CANCELLED.value,
                                AuthSessionStep.EXPIRED.value,
                            ]
                        }
                    },
                    {"expires_at": {"$lte": cutoff}},
                ]
            },
            {"_id": 0},
        )
        return [AuthSession.model_validate(doc) async for doc in cursor]

    async def delete_stale_auth_sessions(
        self, *, before_utc: Optional[datetime] = None
    ) -> int:
        """Delete expired, completed, cancelled, or used auth sessions from MongoDB."""
        cutoff = before_utc or utc_now()
        res = await self.db["auth_sessions"].delete_many(
            {
                "$or": [
                    {"used": True},
                    {
                        "step": {
                            "$in": [
                                AuthSessionStep.COMPLETED.value,
                                AuthSessionStep.CANCELLED.value,
                                AuthSessionStep.EXPIRED.value,
                            ]
                        }
                    },
                    {"expires_at": {"$lte": cutoff}},
                ]
            }
        )
        return res.deleted_count

    # ------------------------------------------------------------------
    # Repositories
    # ------------------------------------------------------------------
    async def create_repository(self, repo: RepositoryConfig) -> None:
        await self.db["repositories"].insert_one(repo.model_dump())

    async def get_repository(self, repo_id: str) -> Optional[RepositoryConfig]:
        doc = await self.db["repositories"].find_one({"repo_id": repo_id}, {"_id": 0})
        return RepositoryConfig.model_validate(doc) if doc else None

    async def get_repository_by_github_id(
        self, github_repo_id: int, owner_id: Optional[int] = None
    ) -> Optional[RepositoryConfig]:
        query: dict[str, Any] = {"github_repo_id": github_repo_id}
        if owner_id is not None:
            query["added_by_admin_id"] = owner_id
        doc = await self.db["repositories"].find_one(query, {"_id": 0})
        return RepositoryConfig.model_validate(doc) if doc else None

    async def list_repositories(
        self, only_enabled: bool = False, owner_id: Optional[int] = None
    ) -> list[RepositoryConfig]:
        query: dict[str, Any] = {}
        if only_enabled:
            query["enabled"] = True
        if owner_id is not None:
            query["added_by_admin_id"] = owner_id
        cursor = self.db["repositories"].find(query, {"_id": 0}).sort("created_at", ASCENDING)
        return [RepositoryConfig.model_validate(doc) async for doc in cursor]

    async def list_repositories_for_account(self, account_id: str) -> list[RepositoryConfig]:
        cursor = self.db["repositories"].find({"assigned_account_id": account_id}, {"_id": 0})
        return [RepositoryConfig.model_validate(doc) async for doc in cursor]

    async def save_repository(self, repo: RepositoryConfig) -> None:
        repo.updated_at = utc_now()
        await self.db["repositories"].update_one(
            {"repo_id": repo.repo_id},
            {"$set": repo.model_dump()},
            upsert=True,
        )

    async def update_branch_state(self, repo_id: str, branch_name: str, state: BranchState) -> None:
        doc = await self.db["repositories"].find_one(
            {"repo_id": repo_id},
            {"_id": 0, "branch_states": 1},
        )
        branch_states = normalize_branch_states((doc or {}).get("branch_states") or {})
        branch_states[branch_name] = state.model_dump()
        await self.db["repositories"].update_one(
            {"repo_id": repo_id},
            {
                "$set": {
                    "branch_states": branch_states,
                    "updated_at": utc_now(),
                }
            },
        )

    async def delete_repository(self, repo_id: str) -> bool:
        res = await self.db["repositories"].delete_one({"repo_id": repo_id})
        await self.db["commits"].delete_many({"repo_id": repo_id})
        await self.db["upload_tasks"].update_many(
            {"repo_id": repo_id, "status": TaskStatus.PENDING.value},
            {"$set": {"status": TaskStatus.CANCELLED.value, "updated_at": utc_now()}},
        )
        return res.deleted_count > 0

    # ------------------------------------------------------------------
    # Commits
    # ------------------------------------------------------------------
    async def commit_exists(self, commit_key: str) -> bool:
        doc = await self.db["commits"].find_one({"commit_key": commit_key}, {"_id": 1})
        return doc is not None

    async def save_commit(self, commit: CommitInfo) -> None:
        await self.db["commits"].update_one(
            {"commit_key": commit.commit_key},
            {"$set": commit.model_dump()},
            upsert=True,
        )

    async def get_commit(self, commit_key: str) -> Optional[CommitInfo]:
        doc = await self.db["commits"].find_one({"commit_key": commit_key}, {"_id": 0})
        return CommitInfo.model_validate(doc) if doc else None

    # ------------------------------------------------------------------
    # Upload Tasks
    # ------------------------------------------------------------------
    async def create_task(self, task: UploadTask) -> None:
        await self.db["upload_tasks"].insert_one(task.model_dump())

    async def get_task(self, task_id: str) -> Optional[UploadTask]:
        doc = await self.db["upload_tasks"].find_one({"task_id": task_id}, {"_id": 0})
        return UploadTask.model_validate(doc) if doc else None

    async def update_task_fields(self, task_id: str, fields: dict[str, Any]) -> None:
        fields["updated_at"] = utc_now()
        await self.db["upload_tasks"].update_one({"task_id": task_id}, {"$set": fields})

    async def list_tasks_by_status(
        self,
        statuses: list[TaskStatus],
        limit: int = 100,
        repo_ids: Optional[list[str]] = None,
    ) -> list[UploadTask]:
        query: dict[str, Any] = {"status": {"$in": [s.value for s in statuses]}}
        if repo_ids is not None:
            if not repo_ids:
                return []
            query["repo_id"] = {"$in": repo_ids}
        cursor = (
            self.db["upload_tasks"]
            .find(query, {"_id": 0})
            .sort("created_at", ASCENDING)
            .limit(limit)
        )
        return [UploadTask.model_validate(doc) async for doc in cursor]

    async def reset_interrupted_tasks(self) -> int:
        """Reset DOWNLOADING/UPLOADING tasks back to PENDING on startup."""
        res = await self.db["upload_tasks"].update_many(
            {"status": {"$in": [TaskStatus.DOWNLOADING.value, TaskStatus.UPLOADING.value]}},
            {"$set": {"status": TaskStatus.PENDING.value, "updated_at": utc_now()}},
        )
        return res.modified_count

    async def count_tasks_by_status(self) -> dict[str, int]:
        pipeline = [{"$group": {"_id": "$status", "count": {"$sum": 1}}}]
        result: dict[str, int] = {}
        cursor = await self.db["upload_tasks"].aggregate(pipeline)
        async for row in cursor:
            result[row["_id"]] = row["count"]
        return result

    # ------------------------------------------------------------------
    # Archive History
    # ------------------------------------------------------------------
    async def create_archive_record(self, record: ArchiveRecord) -> None:
        await self.db["archive_history"].insert_one(record.model_dump())

    async def list_archive_history(
        self,
        repo_id: Optional[str] = None,
        repo_ids: Optional[list[str]] = None,
        skip: int = 0,
        limit: int = 10,
    ) -> tuple[list[ArchiveRecord], int]:
        query: dict[str, Any] = {}
        if repo_id:
            query["repo_id"] = repo_id
        elif repo_ids is not None:
            if not repo_ids:
                return [], 0
            query["repo_id"] = {"$in": repo_ids}
        total = await self.db["archive_history"].count_documents(query)
        cursor = (
            self.db["archive_history"]
            .find(query, {"_id": 0})
            .sort("created_at", DESCENDING)
            .skip(skip)
            .limit(limit)
        )
        items = [ArchiveRecord.model_validate(doc) async for doc in cursor]
        return items, total

    # ------------------------------------------------------------------
    # Storage Management & Auto-Pruning
    # ------------------------------------------------------------------
    async def get_db_storage_mb(self) -> float:
        """Return total MongoDB data + index size in megabytes."""
        stats = await self.db.command("dbStats")
        total_bytes = float(stats.get("dataSize", 0)) + float(stats.get("indexSize", 0))
        return total_bytes / (1024 * 1024)

    async def prune_oldest_records(self, batch_size: int = 200) -> dict[str, int]:
        """Delete oldest archive_history, commits, and finished upload_tasks while keeping recent entries."""
        pruned = {"archive_history": 0, "commits": 0, "upload_tasks": 0}

        # 1. Prune oldest archive_history (keep newest 100)
        hist_count = await self.db["archive_history"].count_documents({})
        if hist_count > 100:
            to_del = min(batch_size, hist_count - 100)
            old_docs = [
                d["_id"]
                async for d in self.db["archive_history"]
                .find({}, {"_id": 1})
                .sort("created_at", ASCENDING)
                .limit(to_del)
            ]
            if old_docs:
                res = await self.db["archive_history"].delete_many({"_id": {"$in": old_docs}})
                pruned["archive_history"] = res.deleted_count

        # 2. Prune oldest commits (keep newest 200; BranchState also tracks recent SHAs)
        commit_count = await self.db["commits"].count_documents({})
        if commit_count > 200:
            to_del = min(batch_size, commit_count - 200)
            old_docs = [
                d["_id"]
                async for d in self.db["commits"]
                .find({}, {"_id": 1})
                .sort("detected_at", ASCENDING)
                .limit(to_del)
            ]
            if old_docs:
                res = await self.db["commits"].delete_many({"_id": {"$in": old_docs}})
                pruned["commits"] = res.deleted_count

        # 3. Prune oldest finished upload_tasks (keep newest 100; never touch pending/active)
        done_query = {
            "status": {
                "$in": [
                    TaskStatus.COMPLETED.value,
                    TaskStatus.FAILED.value,
                    TaskStatus.CANCELLED.value,
                ]
            }
        }
        done_count = await self.db["upload_tasks"].count_documents(done_query)
        if done_count > 100:
            to_del = min(batch_size, done_count - 100)
            old_docs = [
                d["_id"]
                async for d in self.db["upload_tasks"]
                .find(done_query, {"_id": 1})
                .sort("created_at", ASCENDING)
                .limit(to_del)
            ]
            if old_docs:
                res = await self.db["upload_tasks"].delete_many({"_id": {"$in": old_docs}})
                pruned["upload_tasks"] = res.deleted_count

        return pruned

    async def ensure_storage_headroom(self, max_db_mb: float = 450.0) -> int:
        """Prune oldest records automatically if MongoDB usage exceeds `max_db_mb`."""
        total_deleted = 0
        for _ in range(10):
            used_mb = await self.get_db_storage_mb()
            if used_mb <= max_db_mb:
                break
            logger.warning(
                "MongoDB usage (%.1f MB) exceeds limit (%.1f MB); auto-pruning oldest records...",
                used_mb,
                max_db_mb,
            )
            counts = await self.prune_oldest_records(batch_size=300)
            batch_deleted = sum(counts.values())
            total_deleted += batch_deleted
            if batch_deleted == 0:
                break
        if total_deleted:
            logger.info("Auto-pruned %d old MongoDB record(s) to free space.", total_deleted)
        return total_deleted

"""Source code archive validation, hashing, naming, splitting, and cleanup."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import re
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Awaitable, Callable, Optional

import psutil

logger = logging.getLogger(__name__)


_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def sanitize_filename_part(value: str) -> str:
    """Replace path separators and unsafe characters for cross-platform filenames."""
    cleaned = value.replace("/", "-").replace("\\", "-")
    cleaned = _SAFE_FILENAME_RE.sub("_", cleaned).strip("._")
    return cleaned or "unknown"


def render_archive_filename(
    template: str,
    *,
    owner: str,
    repo: str,
    branch: str,
    sha: str,
    timestamp: Optional[datetime] = None,
) -> str:
    """Render an archive filename from a user-customizable template.

    Default format: `{owner}_{repo}_{branch}_{short_sha}_{datetime}.zip`
    Example: `ArtRuntime_example_main_a1b2c3d4_2026-12-09_19-32-00.zip`
    """
    ts = (timestamp or datetime.now(timezone.utc)).astimezone(timezone.utc)
    mapping = {
        "owner": sanitize_filename_part(owner),
        "repo": sanitize_filename_part(repo),
        "repository": sanitize_filename_part(repo),
        "branch": sanitize_filename_part(branch),
        "sha": sha,
        "short_sha": sha[:8],
        "shortSHA": sha[:8],
        "date": ts.strftime("%Y-%m-%d"),
        "time": ts.strftime("%H-%M-%S"),
        "datetime": ts.strftime("%Y-%m-%d_%H-%M-%S"),
    }
    try:
        rendered = template.format(**mapping)
    except (KeyError, ValueError):
        rendered = (
            f"{mapping['owner']}_{mapping['repo']}_{mapping['branch']}_"
            f"{mapping['short_sha']}_{mapping['datetime']}.zip"
        )
    rendered = sanitize_filename_part(rendered)
    if not rendered.lower().endswith(".zip"):
        rendered = f"{rendered}.zip"
    return rendered


@dataclass
class PreparedArchive:
    """Validated archive ready for Telegram upload."""

    original_path: Path
    upload_paths: list[Path]
    filename: str
    total_size_bytes: int
    sha256_checksum: str
    part_count: int


class ArchiveValidationError(Exception):
    """Raised when a downloaded archive fails integrity or size checks."""


def _validate_and_hash_sync(path: Path) -> tuple[int, str]:
    if not path.exists() or not path.is_file():
        raise ArchiveValidationError("Downloaded archive file does not exist.")
    size = path.stat().st_size
    if size == 0:
        raise ArchiveValidationError("Downloaded archive file is empty (0 bytes).")
    if not zipfile.is_zipfile(path):
        raise ArchiveValidationError("Downloaded file is not a valid ZIP archive.")

    try:
        with zipfile.ZipFile(path, "r") as zf:
            bad_file = zf.testzip()
            if bad_file is not None:
                raise ArchiveValidationError(f"Corrupted entry in ZIP archive: {bad_file}")
    except zipfile.BadZipFile as exc:
        raise ArchiveValidationError(f"Invalid ZIP archive: {exc}") from exc

    sha256 = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(1024 * 1024), b""):
            sha256.update(chunk)
    return size, sha256.hexdigest()


def _split_file_sync(path: Path, max_part_bytes: int) -> list[Path]:
    """Split `path` into ordered `.part001..` chunks using in-place tail truncation.

    Splitting from the last chunk backwards and truncating `path` after each chunk keeps
    peak extra disk usage bounded to at most a single part instead of 2x full archive size.
    """
    size = path.stat().st_size
    if size <= max_part_bytes:
        return [path]

    part_count = math.ceil(size / max_part_bytes)
    part_paths = [path.with_name(f"{path.name}.part{i:03d}") for i in range(1, part_count + 1)]
    # Remove any stale partial artifacts in case of retry within the same folder
    for p in part_paths:
        p.unlink(missing_ok=True)

    with path.open("r+b") as src:
        for part_idx in range(part_count, 1, -1):
            start_offset = (part_idx - 1) * max_part_bytes
            src.seek(start_offset)
            part_path = part_paths[part_idx - 1]
            remaining = (
                size - start_offset if part_idx == part_count else max_part_bytes
            )
            with part_path.open("wb") as dst:
                while remaining > 0:
                    chunk = src.read(min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    dst.write(chunk)
                    remaining -= len(chunk)
            if remaining != 0:
                raise ArchiveValidationError(
                    f"Unexpected EOF while splitting {part_path.name} ({remaining} bytes short)."
                )
            src.truncate(start_offset)
            src.flush()

    path.replace(part_paths[0])

    total_parts_size = 0
    for p in part_paths:
        if not p.exists() or not p.is_file():
            raise ArchiveValidationError(f"Split part missing after creation: {p.name}")
        p_size = p.stat().st_size
        if p_size <= 0:
            raise ArchiveValidationError(f"Split part is empty: {p.name}")
        total_parts_size += p_size
    if total_parts_size != size:
        raise ArchiveValidationError(
            f"Split integrity check failed: expected {size} bytes, got {total_parts_size} bytes."
        )
    return part_paths


class ArchiverService:
    """Handles ZIP integrity verification, SHA-256 hashing, splitting, and cleanup."""

    def __init__(self, temp_dir: str) -> None:
        self._temp_dir = Path(temp_dir)
        self._temp_dir.mkdir(parents=True, exist_ok=True)

    def get_free_disk_mb(self) -> float:
        """Return available free disk space in megabytes for the temp directory."""
        target = self._temp_dir if self._temp_dir.exists() else Path.cwd()
        return psutil.disk_usage(str(target)).free / (1024 * 1024)

    async def wait_for_available_storage(
        self,
        min_free_mb: float,
        *,
        poll_interval: float = 5.0,
        stop_check: Optional[Callable[[], bool]] = None,
        on_wait: Optional[Callable[[float, float], Awaitable[None]]] = None,
    ) -> None:
        """Wait until at least `min_free_mb` MB of disk space is available."""
        logged = False
        while True:
            if stop_check and stop_check():
                raise asyncio.CancelledError("Service stopped while waiting for disk space.")
            free_mb = self.get_free_disk_mb()
            if free_mb >= min_free_mb:
                return
            if not logged:
                logger.warning(
                    "Low disk space at %s (%.1f MB free < %.1f MB required); waiting for storage to free up.",
                    self._temp_dir,
                    free_mb,
                    min_free_mb,
                )
                logged = True
            if on_wait:
                await on_wait(free_mb, min_free_mb)
            await asyncio.sleep(poll_interval)

    def make_temp_path(self, task_id: str, filename: str) -> Path:
        task_dir = self._temp_dir / task_id
        task_dir.mkdir(parents=True, exist_ok=True)
        return task_dir / filename

    async def prepare_archive(
        self,
        zip_path: Path,
        filename: str,
        *,
        split_enabled: bool = True,
        split_size_mb: int = 1800,
    ) -> PreparedArchive:
        size, checksum = await asyncio.to_thread(_validate_and_hash_sync, zip_path)
        max_bytes = split_size_mb * 1024 * 1024
        if split_enabled and size > max_bytes:
            free_bytes = psutil.disk_usage(str(zip_path.parent)).free
            needed_extra = min(size - max_bytes, max_bytes) + 10 * 1024 * 1024
            if needed_extra > free_bytes:
                raise ArchiveValidationError(
                    f"Splitting {size / (1024 * 1024):.1f} MB archive needs "
                    f"{needed_extra / (1024 * 1024):.1f} MB extra free storage "
                    f"({free_bytes / (1024 * 1024):.1f} MB free)."
                )
            upload_paths = await asyncio.to_thread(_split_file_sync, zip_path, max_bytes)
        else:
            upload_paths = [zip_path]

        return PreparedArchive(
            original_path=zip_path,
            upload_paths=upload_paths,
            filename=filename,
            total_size_bytes=size,
            sha256_checksum=checksum,
            part_count=len(upload_paths),
        )

    def create_merge_script(
        self,
        task_id: str,
        filename: str,
        part_count: int,
        expected_sha256: str,
        expected_size_bytes: Optional[int] = None,
    ) -> Path:
        """Generate a standalone Python script to reassemble split archive parts."""
        script_name = f"merge_{filename}.py"
        script_path = self.make_temp_path(task_id, script_name)
        script_body = f'''#!/usr/bin/env python3
"""Reassemble split archive parts into {filename} and verify integrity."""

import argparse
import hashlib
import shutil
import sys
import zipfile
from pathlib import Path

ARCHIVE_NAME = {filename!r}
PART_COUNT = {part_count}
EXPECTED_SHA256 = {expected_sha256!r}
EXPECTED_SIZE = {expected_size_bytes!r}


def _find_parts_dir() -> Path:
    candidates = [Path(__file__).resolve().parent, Path.cwd()]
    seen = set()
    for candidate in candidates:
        resolved = candidate.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        if (resolved / f"{{ARCHIVE_NAME}}.part001").exists():
            return resolved
    return Path(__file__).resolve().parent


def main() -> None:
    parser = argparse.ArgumentParser(
        description=f"Merge {{PART_COUNT}} split parts into {{ARCHIVE_NAME}}."
    )
    parser.add_argument(
        "--delete-parts",
        action="store_true",
        help="Delete .part001.. files after verified reassembly.",
    )
    args = parser.parse_args()

    base = _find_parts_dir()
    parts = [base / f"{{ARCHIVE_NAME}}.part{{i:03d}}" for i in range(1, PART_COUNT + 1)]
    missing = [p.name for p in parts if not p.exists()]
    if missing:
        raise FileNotFoundError(
            f"Missing {{len(missing)}} part file(s) in {{base}}: {{', '.join(missing)}}"
        )

    total_parts_size = sum(p.stat().st_size for p in parts)
    if EXPECTED_SIZE is not None and total_parts_size != EXPECTED_SIZE:
        raise RuntimeError(
            f"Total part size mismatch! Expected {{EXPECTED_SIZE}} bytes, found {{total_parts_size}} bytes."
        )

    try:
        free_bytes = shutil.disk_usage(str(base)).free
        if free_bytes < total_parts_size + 1024 * 1024:
            print(
                f"Warning: low disk space ({{free_bytes / (1024 * 1024):.1f}} MB free, "
                f"need {{total_parts_size / (1024 * 1024):.1f}} MB).",
                file=sys.stderr,
            )
    except OSError:
        pass

    out_path = base / ARCHIVE_NAME
    tmp_path = base / f"{{ARCHIVE_NAME}}.merging"
    tmp_path.unlink(missing_ok=True)

    sha256 = hashlib.sha256()
    bytes_written = 0
    try:
        with tmp_path.open("wb") as dst:
            for idx, part in enumerate(parts, start=1):
                print(f"Merging part {{idx}}/{{PART_COUNT}}: {{part.name}}")
                with part.open("rb") as src:
                    while True:
                        chunk = src.read(1024 * 1024)
                        if not chunk:
                            break
                        dst.write(chunk)
                        sha256.update(chunk)
                        bytes_written += len(chunk)

        if EXPECTED_SIZE is not None and bytes_written != EXPECTED_SIZE:
            raise RuntimeError(
                f"Merged size mismatch! Expected {{EXPECTED_SIZE}} bytes, got {{bytes_written}} bytes."
            )

        actual = sha256.hexdigest()
        if actual != EXPECTED_SHA256:
            raise RuntimeError(f"SHA-256 mismatch! Expected {{EXPECTED_SHA256}}, got {{actual}}")

        if not zipfile.is_zipfile(tmp_path):
            raise RuntimeError("Merged file did not pass ZIP header verification.")

        tmp_path.replace(out_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise

    if args.delete_parts:
        for part in parts:
            part.unlink(missing_ok=True)
        print(f"Removed {{len(parts)}} split part file(s).")

    print(f"Success! Created {{out_path.name}} ({{bytes_written}} bytes, SHA-256 verified: {{actual}})")


if __name__ == "__main__":
    main()
'''
        script_path.write_text(script_body, encoding="utf-8")
        return script_path

    async def cleanup_task_dir(self, task_id: str) -> None:
        task_dir = self._temp_dir / task_id
        if not task_dir.exists():
            return
        for item in task_dir.iterdir():
            try:
                item.unlink(missing_ok=True)
            except OSError:
                pass
        try:
            task_dir.rmdir()
        except OSError:
            pass

    async def cleanup_orphaned_dirs(self) -> int:
        """Remove leftover temp task directories from a prior crash."""
        if not self._temp_dir.exists():
            return 0
        removed = 0
        for entry in self._temp_dir.iterdir():
            if entry.is_dir():
                await self.cleanup_task_dir(entry.name)
                removed += 1
        return removed

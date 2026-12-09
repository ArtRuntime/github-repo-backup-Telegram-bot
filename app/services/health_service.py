"""System resource and health monitoring using psutil."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path

import psutil


@dataclass
class SystemHealth:
    uptime_seconds: float
    cpu_percent: float
    memory_used_mb: float
    memory_total_mb: float
    memory_percent: float
    disk_free_mb: float
    disk_total_mb: float
    process_memory_mb: float


class HealthService:
    """Collects process and host resource metrics."""

    def __init__(self, temp_dir: str) -> None:
        self._start_time = time.monotonic()
        self._process = psutil.Process(os.getpid())
        self._temp_dir = Path(temp_dir)

    def snapshot(self) -> SystemHealth:
        vm = psutil.virtual_memory()
        disk_path = str(self._temp_dir if self._temp_dir.exists() else Path.cwd())
        disk = psutil.disk_usage(disk_path)
        proc_mem = self._process.memory_info().rss / (1024 * 1024)
        return SystemHealth(
            uptime_seconds=time.monotonic() - self._start_time,
            cpu_percent=psutil.cpu_percent(interval=None),
            memory_used_mb=vm.used / (1024 * 1024),
            memory_total_mb=vm.total / (1024 * 1024),
            memory_percent=vm.percent,
            disk_free_mb=disk.free / (1024 * 1024),
            disk_total_mb=disk.total / (1024 * 1024),
            process_memory_mb=proc_mem,
        )

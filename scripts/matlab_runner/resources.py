"""Cross-platform system resource monitoring."""

from __future__ import annotations

import os
import platform
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from .models import ResourceBudget, SystemResources

if TYPE_CHECKING:
    from .config import MatlabConfig


class ResourceMonitor:
    """Monitor CPU, memory, and GPU resources.

    Linux: reads /proc/stat, /proc/meminfo, /proc/<pid>/status
    macOS: uses sysctl, vm_stat, ps
    """

    def __init__(self) -> None:
        self._platform = platform.system()  # "Darwin" or "Linux"
        self._cpu_count = os.cpu_count() or 1

    def get_system_resources(self) -> SystemResources:
        total_mb, avail_mb = self.get_memory_info()
        mem_pct = ((total_mb - avail_mb) / total_mb * 100) if total_mb > 0 else 0.0
        gpu_avail, gpu_util, gpu_mem_total, gpu_mem_used = self._get_gpu_info()

        return SystemResources(
            cpu_count=self._cpu_count,
            cpu_percent=self._get_load_percent(),
            memory_total_mb=total_mb,
            memory_available_mb=avail_mb,
            memory_percent=mem_pct,
            gpu_available=gpu_avail,
            gpu_memory_total_mb=gpu_mem_total,
            gpu_memory_used_mb=gpu_mem_used,
            gpu_utilization=gpu_util,
        )

    def get_cpu_count(self) -> int:
        return self._cpu_count

    def get_memory_info(self) -> tuple[float, float]:
        """Return (total_mb, available_mb)."""
        if self._platform == "Darwin":
            return self._macos_memory()
        elif self._platform == "Linux":
            return self._linux_memory()
        return (0.0, 0.0)

    def get_process_memory_mb(self, pid: int) -> float:
        if self._platform == "Darwin":
            return self._macos_process_memory(pid)
        elif self._platform == "Linux":
            return self._linux_process_memory(pid)
        return 0.0

    def get_process_group_stats(self, pgid: int) -> dict:
        """Sum RSS across all processes in the group."""
        total_rss_mb = 0.0
        count = 0

        if self._platform == "Linux":
            for pid_dir in Path("/proc").iterdir():
                if not pid_dir.name.isdigit():
                    continue
                try:
                    stat = (pid_dir / "stat").read_text().split()
                    if int(stat[4]) == pgid:
                        total_rss_mb += self._linux_process_memory(int(pid_dir.name))
                        count += 1
                except (FileNotFoundError, IndexError, ValueError, PermissionError):
                    continue
        elif self._platform == "Darwin":
            try:
                result = subprocess.run(
                    ["ps", "-o", "pid=,pgid=,rss=", "-A"],
                    capture_output=True, text=True, timeout=5,
                )
                for line in result.stdout.strip().splitlines():
                    parts = line.split()
                    if len(parts) >= 3 and int(parts[1]) == pgid:
                        total_rss_mb += int(parts[2]) / 1024.0
                        count += 1
            except (subprocess.TimeoutExpired, ValueError):
                pass

        return {"rss_mb": total_rss_mb, "process_count": count}

    def compute_budget(self, config: MatlabConfig) -> ResourceBudget:
        total_mb, avail_mb = self.get_memory_info()
        return ResourceBudget(
            cpu_budget=max(1, self._cpu_count - config.cpu_reserve),
            mem_budget_mb=avail_mb * config.mem_fraction,
        )

    def get_memory_free_percent(self) -> float:
        total, avail = self.get_memory_info()
        if total <= 0:
            return 100.0
        return (avail / total) * 100.0

    # --- Linux ---

    def _linux_memory(self) -> tuple[float, float]:
        try:
            info: dict[str, int] = {}
            with open("/proc/meminfo") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) >= 2:
                        key = parts[0].rstrip(":")
                        info[key] = int(parts[1])  # kB
            total = info.get("MemTotal", 0) / 1024.0
            avail = info.get("MemAvailable", 0) / 1024.0
            return (total, avail)
        except (FileNotFoundError, ValueError):
            return (0.0, 0.0)

    def _linux_process_memory(self, pid: int) -> float:
        try:
            with open(f"/proc/{pid}/status") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        return int(line.split()[1]) / 1024.0
        except (FileNotFoundError, ValueError, PermissionError):
            pass
        return 0.0

    # --- macOS ---

    def _macos_memory(self) -> tuple[float, float]:
        try:
            # Total memory
            result = subprocess.run(
                ["sysctl", "-n", "hw.memsize"],
                capture_output=True, text=True, timeout=5,
            )
            total_bytes = int(result.stdout.strip())
            total_mb = total_bytes / (1024 * 1024)

            # Available memory via vm_stat
            result = subprocess.run(
                ["vm_stat"],
                capture_output=True, text=True, timeout=5,
            )
            pages: dict[str, int] = {}
            page_size = 4096  # default
            for line in result.stdout.splitlines():
                if "page size of" in line:
                    for word in line.split():
                        if word.isdigit():
                            page_size = int(word)
                            break
                elif ":" in line:
                    key, _, val = line.partition(":")
                    val = val.strip().rstrip(".")
                    if val.isdigit():
                        pages[key.strip()] = int(val)

            free_pages = pages.get("Pages free", 0)
            inactive_pages = pages.get("Pages inactive", 0)
            # purgeable is also considered available
            purgeable_pages = pages.get("Pages purgeable", 0)
            avail_mb = (free_pages + inactive_pages + purgeable_pages) * page_size / (1024 * 1024)

            return (total_mb, avail_mb)
        except (subprocess.TimeoutExpired, ValueError, FileNotFoundError):
            return (0.0, 0.0)

    def _macos_process_memory(self, pid: int) -> float:
        try:
            result = subprocess.run(
                ["ps", "-o", "rss=", "-p", str(pid)],
                capture_output=True, text=True, timeout=5,
            )
            rss_kb = int(result.stdout.strip())
            return rss_kb / 1024.0
        except (subprocess.TimeoutExpired, ValueError):
            return 0.0

    # --- GPU ---

    def _get_gpu_info(self) -> tuple[bool, float, float, float]:
        """Returns (available, utilization%, mem_total_mb, mem_used_mb)."""
        try:
            result = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=utilization.gpu,memory.total,memory.used",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True, text=True, timeout=5,
            )
            if result.returncode == 0:
                parts = result.stdout.strip().split(",")
                if len(parts) >= 3:
                    return (
                        True,
                        float(parts[0].strip()),
                        float(parts[1].strip()),
                        float(parts[2].strip()),
                    )
        except (FileNotFoundError, subprocess.TimeoutExpired, ValueError):
            pass
        return (False, 0.0, 0.0, 0.0)

    # --- Load ---

    def _get_load_percent(self) -> float:
        try:
            load1, _, _ = os.getloadavg()
            return min(100.0, (load1 / self._cpu_count) * 100.0)
        except OSError:
            return 0.0

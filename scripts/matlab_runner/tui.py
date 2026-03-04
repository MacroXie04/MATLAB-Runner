"""Terminal user interface — status bar + scrolling log stream."""

from __future__ import annotations

import os
import select
import sys
import termios
import time
import tty
from collections import deque
from typing import TYPE_CHECKING, Optional

from .models import Job, JobStatus

if TYPE_CHECKING:
    from .config import MatlabConfig
    from .resources import ResourceMonitor
    from .scheduler import Scheduler

# Status icons
ICONS = {
    JobStatus.RUNNING: "\033[92m●\033[0m",      # bright green
    JobStatus.PAUSED: "\033[33m‖\033[0m",        # yellow
    JobStatus.QUEUED: "\033[2m○\033[0m",          # dim
    JobStatus.COMPLETED: "\033[32m✓\033[0m",     # green
    JobStatus.FAILED: "\033[31m✗\033[0m",        # red
    JobStatus.TIMEOUT: "\033[33m⏱\033[0m",       # orange
    JobStatus.CANCELLED: "\033[2m⊘\033[0m",      # dim
    JobStatus.PENDING: "\033[2m○\033[0m",         # dim
}

# ANSI helpers
RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
CLEAR_LINE = "\033[K"
HIDE_CURSOR = "\033[?25l"
SHOW_CURSOR = "\033[?25h"

# Per-job color palette for log prefixes
JOB_COLORS = [
    "\033[36m",   # cyan
    "\033[33m",   # yellow
    "\033[32m",   # green
    "\033[35m",   # magenta
    "\033[34m",   # blue
    "\033[91m",   # bright red
]


class TUI:
    """Terminal UI with fixed status bar at top and scrolling log below.

    Uses ANSI escape codes for in-place status bar updates.
    Does not use curses — preserves scrollback buffer.
    """

    MAX_LOG_LINES = 10000

    def __init__(
        self,
        scheduler: Scheduler,
        monitor: ResourceMonitor,
        config: MatlabConfig,
    ) -> None:
        self.scheduler = scheduler
        self.monitor = monitor
        self.config = config
        self._log_buffer: deque[tuple[int, str, float]] = deque(maxlen=self.MAX_LOG_LINES)
        self._focus_job: Optional[int] = None
        self._term_width = 80
        self._term_height = 24
        self._old_settings: Optional[list] = None
        self._status_lines = 0
        self._last_render = 0.0
        self._last_log_count = 0
        self._running = False
        self._action: Optional[str] = None  # "detach" or "quit"

    def setup(self) -> None:
        """Enter raw mode and initialize screen."""
        self._old_settings = termios.tcgetattr(sys.stdin)
        tty.setcbreak(sys.stdin.fileno())
        self._update_size()
        sys.stdout.write(HIDE_CURSOR)
        sys.stdout.flush()
        self._running = True

    def cleanup(self) -> None:
        """Restore terminal settings."""
        sys.stdout.write(SHOW_CURSOR + "\n")
        sys.stdout.flush()
        if self._old_settings is not None:
            termios.tcsetattr(sys.stdin, termios.TCSADRAIN, self._old_settings)
            self._old_settings = None

    def render(self) -> None:
        """Redraw status bar and new log lines."""
        now = time.time()
        if now - self._last_render < 0.1:
            return
        self._last_render = now
        self._update_size()
        self._render_status_bar()
        self._render_new_logs()

    def handle_input(self) -> Optional[str]:
        """Non-blocking keyboard read. Returns action or None."""
        key = self._read_key()
        if key is None:
            return None

        if key == "q":
            self._action = "detach"
            self._running = False
            return "detach"
        elif key == "Q":
            self._action = "quit"
            self._running = False
            return "quit"
        elif key in "0123456789":
            n = int(key)
            self._focus_job = n if n > 0 else None
        elif key == "p":
            self._do_pause()
        elif key == "r":
            self._do_resume()
        elif key == "c":
            self._do_cancel()
        elif key == "k":
            self._do_kill()
        elif key == "P":
            self.scheduler.pause_all()
        elif key == "R":
            self.scheduler.resume_all()
        elif key == "C":
            self.scheduler.cancel_all()
        elif key == "d":
            self.scheduler.clear_done()

        return None

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def action(self) -> Optional[str]:
        return self._action

    def append_log(self, job_id: int, line: str) -> None:
        """Thread-safe log append."""
        self._log_buffer.append((job_id, line, time.time()))

    def mark_complete(self, job_id: int) -> None:
        """Insert a completion event line."""
        job = self.scheduler.get_job(job_id)
        if job:
            elapsed = self._format_elapsed(job.elapsed)
            status_word = job.status.value.upper()
            self._log_buffer.append((
                job_id,
                f"\033[1m━━ [{job_id}:{job.name}] {status_word} in {elapsed} ━━\033[0m",
                time.time(),
            ))
            if job.result and job.result.mat_files:
                for f in job.result.mat_files:
                    self._log_buffer.append((
                        job_id,
                        f"   Result: {f}",
                        time.time(),
                    ))

    # --- Rendering ---

    def _render_status_bar(self) -> None:
        jobs = self.scheduler.get_all_jobs()
        resources = self.monitor.get_system_resources()

        running = sum(1 for j in jobs if j.status == JobStatus.RUNNING)
        queued = sum(1 for j in jobs if j.status == JobStatus.QUEUED)
        done = sum(1 for j in jobs if j.is_terminal)

        lines: list[str] = []

        # Header
        header = (
            f"{BOLD}MATLAB Runner{RESET} │ "
            f"{running} running · {queued} queued · {done} done │ "
            f"CPU {resources.cpu_percent:.0f}% · "
            f"MEM {(resources.memory_total_mb - resources.memory_available_mb) / 1024:.1f}/"
            f"{resources.memory_total_mb / 1024:.1f}G"
        )
        if resources.gpu_available:
            header += f" · GPU {resources.gpu_utilization:.0f}%"
        lines.append(header)

        # Resource bars
        mem_used = resources.memory_total_mb - resources.memory_available_mb
        cpu_bar = self._bar(resources.cpu_percent, 100, 20)
        mem_bar = self._bar(mem_used, resources.memory_total_mb, 20)
        lines.append(f"  CPU {cpu_bar}  MEM {mem_bar}")

        if resources.gpu_available:
            gpu_bar = self._bar(resources.gpu_memory_used_mb, resources.gpu_memory_total_mb, 20)
            lines.append(f"  GPU {gpu_bar} ({resources.gpu_utilization:.0f}% util)")

        # Separator
        sep = "─" * min(self._term_width, 80)
        lines.append(f"{DIM}{sep}{RESET}")

        # Per-job status
        for job in jobs:
            lines.append(self._format_job_line(job))

        # Key legend
        lines.append("")
        focus_hint = f" focus:[{self._focus_job}]" if self._focus_job else ""
        lines.append(
            f"{DIM}p:pause r:resume c:cancel k:kill "
            f"P/R/C:all d:clear 0-9:focus q:detach Q:quit{focus_hint}{RESET}"
        )

        # Move cursor to top and overwrite
        sys.stdout.write(f"\033[H")  # cursor to (1,1)
        for line in lines:
            sys.stdout.write(f"{line}{CLEAR_LINE}\n")
        # Clear any extra lines from previous render
        for _ in range(max(0, self._status_lines - len(lines))):
            sys.stdout.write(f"{CLEAR_LINE}\n")

        self._status_lines = len(lines)
        sys.stdout.flush()

    def _render_new_logs(self) -> None:
        """Print new log lines below the status bar."""
        current_count = len(self._log_buffer)
        if current_count <= self._last_log_count:
            return

        new_lines = list(self._log_buffer)[self._last_log_count:]
        self._last_log_count = current_count

        # Position cursor below status bar
        sys.stdout.write(f"\033[{self._status_lines + 1};1H")

        for job_id, line, ts in new_lines:
            if self._focus_job is not None and job_id != self._focus_job:
                continue

            timestamp = time.strftime(self.config.timestamp_format, time.localtime(ts))
            job = self.scheduler.get_job(job_id)
            name = job.name if job else f"job{job_id}"
            color = JOB_COLORS[(job_id - 1) % len(JOB_COLORS)]

            # Check if it's an event line (already formatted)
            if line.startswith("\033[1m━━"):
                sys.stdout.write(f"{timestamp} {line}\n")
            else:
                sys.stdout.write(f"{timestamp} {color}[{job_id}:{name}]{RESET} {line}\n")

        sys.stdout.flush()

    def _format_job_line(self, job: Job) -> str:
        icon = ICONS.get(job.status, "?")
        elapsed = self._format_elapsed(job.elapsed)

        parts = [f"  {icon} [{job.job_id}] {job.name:<30s}"]

        status_str = job.status.value.upper()
        parts.append(f"{status_str:<10s}")

        if job.status == JobStatus.RUNNING and job.progress > 0:
            bar = self._progress_bar(job.progress, 20)
            parts.append(f"{bar} ")

        parts.append(f"{elapsed:>8s}")

        if job.status == JobStatus.RUNNING and job.pid:
            rss = self.monitor.get_process_memory_mb(job.pid)
            if rss > 0:
                parts.append(f"  {rss / 1024:.1f}G")

        if job.is_simulink:
            parts.append(f"  {DIM}simulink{RESET}")
        elif job.resources.cores > 1:
            parts.append(f"  {DIM}parpool({job.resources.cores - 1}){RESET}")

        if job.resources.gpu:
            parts.append(f"  {DIM}gpu{RESET}")

        if job.status == JobStatus.QUEUED and job.depends_on:
            parts.append(f"  {DIM}waiting(deps:{','.join(map(str, job.depends_on))}){RESET}")
        elif job.status == JobStatus.QUEUED:
            budget = self.monitor.compute_budget(self.config)
            if not budget.can_fit(job.resources):
                parts.append(f"  {DIM}waiting(resources){RESET}")

        if job.status == JobStatus.FAILED and job.result:
            # Show last non-empty log line as error hint
            for line in reversed(job.log_lines):
                if line.strip():
                    hint = line[:50]
                    parts.append(f'  {DIM}"{hint}"{RESET}')
                    break

        return "".join(parts)

    # --- Helpers ---

    def _bar(self, value: float, total: float, width: int = 20) -> str:
        if total <= 0:
            return f"[{'░' * width}]   0%"
        pct = min(100.0, value / total * 100)
        filled = int(pct / 100 * width)
        return f"[{'█' * filled}{'░' * (width - filled)}] {pct:3.0f}%"

    def _progress_bar(self, progress: float, width: int = 20) -> str:
        filled = int(progress / 100 * width)
        return f"[{'█' * filled}{'░' * (width - filled)}] {progress:.0f}%"

    @staticmethod
    def _format_elapsed(seconds: float) -> str:
        if seconds < 60:
            return f"{seconds:.0f}s"
        elif seconds < 3600:
            m, s = divmod(int(seconds), 60)
            return f"{m:02d}:{s:02d}"
        else:
            h, remainder = divmod(int(seconds), 3600)
            m, s = divmod(remainder, 60)
            return f"{h}:{m:02d}:{s:02d}"

    def _read_key(self) -> Optional[str]:
        """Non-blocking single character read."""
        try:
            if select.select([sys.stdin], [], [], 0)[0]:
                return sys.stdin.read(1)
        except (ValueError, OSError):
            pass
        return None

    def _update_size(self) -> None:
        try:
            size = os.get_terminal_size()
            self._term_width = size.columns
            self._term_height = size.lines
        except OSError:
            pass

    def _do_pause(self) -> None:
        if self._focus_job:
            self.scheduler.pause_job(self._focus_job)
        else:
            # Pause most recent running job
            jobs = self.scheduler.get_all_jobs()
            running = [j for j in jobs if j.status == JobStatus.RUNNING]
            if running:
                running.sort(key=lambda j: j.started_at or 0, reverse=True)
                self.scheduler.pause_job(running[0].job_id)

    def _do_resume(self) -> None:
        if self._focus_job:
            self.scheduler.resume_job(self._focus_job)
        else:
            jobs = self.scheduler.get_all_jobs()
            paused = [j for j in jobs if j.status == JobStatus.PAUSED]
            if paused:
                self.scheduler.resume_job(paused[0].job_id)

    def _do_cancel(self) -> None:
        if self._focus_job:
            self.scheduler.cancel_job(self._focus_job)
        else:
            jobs = self.scheduler.get_all_jobs()
            running = [j for j in jobs if j.status == JobStatus.RUNNING]
            if running:
                running.sort(key=lambda j: j.started_at or 0, reverse=True)
                self.scheduler.cancel_job(running[0].job_id)

    def _do_kill(self) -> None:
        if self._focus_job:
            self.scheduler.kill_job(self._focus_job)
        else:
            jobs = self.scheduler.get_all_jobs()
            running = [j for j in jobs if j.status == JobStatus.RUNNING]
            if running:
                running.sort(key=lambda j: j.started_at or 0, reverse=True)
                self.scheduler.kill_job(running[0].job_id)

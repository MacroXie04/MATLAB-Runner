"""Main daemon process — event loop, IPC dispatch, TUI orchestration."""

from __future__ import annotations

import logging
import os
import signal
import sys
import time
from typing import Optional

from .config import ConfigManager, MatlabConfig
from .ipc import IPCServer
from .models import JobStatus
from .resources import ResourceMonitor
from .scheduler import Scheduler
from .tui import TUI

log = logging.getLogger(__name__)


class Daemon:
    """MATLAB Runner daemon. Owns scheduler, IPC server, and optional TUI.

    Modes:
      - foreground: daemon + TUI combined (default)
      - daemon: headless background, no TUI
      - attach: TUI client connecting to a running daemon (future)
    """

    MEMORY_CHECK_INTERVAL = 5.0
    SCHEDULE_CHECK_INTERVAL = 2.0

    def __init__(self, config: MatlabConfig, plugin_dir: str) -> None:
        self.config = config
        self.plugin_dir = plugin_dir
        self.monitor = ResourceMonitor()
        self.scheduler = Scheduler(
            config=config,
            monitor=self.monitor,
            on_output=self._on_output,
            on_complete=self._on_complete,
        )
        self.ipc_server = IPCServer(config.socket_path, handler=self._handle_request)
        self.tui: Optional[TUI] = None
        self._running = False
        self._pid_file = os.path.join(plugin_dir, ".matlab-runner.pid")
        self._last_memory_check = 0.0
        self._last_schedule_check = 0.0

    def run_foreground(self) -> None:
        """Start daemon with TUI in foreground."""
        self._setup_signals()
        self._write_pid_file()
        self.ipc_server.start()

        self.tui = TUI(self.scheduler, self.monitor, self.config)
        self.tui.setup()
        self._running = True

        # Clear screen
        sys.stdout.write("\033[2J\033[H")
        sys.stdout.flush()

        try:
            self._main_loop_with_tui()
        finally:
            self.tui.cleanup()
            if self.tui.action == "quit":
                self._shutdown_all()
            self._cleanup()

    def run_daemon(self) -> None:
        """Start daemon headless (no TUI)."""
        self._setup_signals()
        self._write_pid_file()
        self.ipc_server.start()
        self._running = True
        log.info("Daemon started (headless mode)")

        try:
            self._main_loop_headless()
        finally:
            self._cleanup()

    def _main_loop_headless(self) -> None:
        while self._running:
            self.ipc_server.poll(timeout=0.5)
            self._periodic_checks()
            time.sleep(0.1)

    def _main_loop_with_tui(self) -> None:
        while self._running and self.tui.is_running:
            self.ipc_server.poll(timeout=0.05)
            self._periodic_checks()
            action = self.tui.handle_input()
            self.tui.render()
            time.sleep(0.05)

    def _periodic_checks(self) -> None:
        now = time.time()
        if now - self._last_memory_check >= self.MEMORY_CHECK_INTERVAL:
            self.scheduler.check_memory_pressure()
            self._last_memory_check = now
        if now - self._last_schedule_check >= self.SCHEDULE_CHECK_INTERVAL:
            self.scheduler.schedule()
            self._last_schedule_check = now

    def _handle_request(self, request: dict) -> dict:
        """Dispatch IPC request to the appropriate scheduler method."""
        cmd = request.get("cmd")

        if cmd == "submit":
            path = request.get("path", "")
            if not path:
                return {"ok": False, "error": "Missing 'path'"}
            if not os.path.exists(path):
                return {"ok": False, "error": f"File not found: {path}"}
            job = self.scheduler.submit(
                path=path,
                cores=request.get("cores", 0),
                mem_mb=request.get("mem_mb", 0),
                depends_on=request.get("depends_on"),
            )
            return {"ok": True, "job_id": job.job_id, "name": job.name}

        elif cmd == "status":
            jobs = self.scheduler.get_all_jobs()
            resources = self.monitor.get_system_resources()
            return {
                "ok": True,
                "jobs": [j.to_dict() for j in jobs],
                "running": self.scheduler.running_count,
                "queued": self.scheduler.queued_count,
                "done": self.scheduler.done_count,
                "cpu_percent": resources.cpu_percent,
                "memory_percent": resources.memory_percent,
            }

        elif cmd == "cancel":
            job_id = request.get("job_id")
            if job_id is None:
                count = self.scheduler.cancel_all()
                return {"ok": True, "cancelled": count}
            return {"ok": self.scheduler.cancel_job(job_id)}

        elif cmd == "pause":
            job_id = request.get("job_id")
            if job_id is None:
                count = self.scheduler.pause_all()
                return {"ok": True, "paused": count}
            return {"ok": self.scheduler.pause_job(job_id)}

        elif cmd == "resume":
            job_id = request.get("job_id")
            if job_id is None:
                count = self.scheduler.resume_all()
                return {"ok": True, "resumed": count}
            return {"ok": self.scheduler.resume_job(job_id)}

        elif cmd == "kill":
            job_id = request.get("job_id")
            if job_id is not None:
                return {"ok": self.scheduler.kill_job(job_id)}
            return {"ok": False, "error": "Missing job_id for kill"}

        elif cmd == "clear":
            count = self.scheduler.clear_done()
            return {"ok": True, "cleared": count}

        elif cmd == "log":
            job_id = request.get("job_id")
            job = self.scheduler.get_job(job_id) if job_id else None
            if job:
                return {"ok": True, "lines": job.log_lines[-100:]}
            return {"ok": False, "error": "Job not found"}

        elif cmd == "shutdown":
            self._running = False
            return {"ok": True}

        else:
            return {"ok": False, "error": f"Unknown command: {cmd}"}

    def _on_output(self, job_id: int, line: str) -> None:
        """Called by executor threads. Fan out to IPC subscribers and TUI."""
        self.ipc_server.broadcast_log(job_id, line)
        if self.tui:
            self.tui.append_log(job_id, line)

    def _on_complete(self, job_id: int, exit_code: int) -> None:
        """Called when a job finishes."""
        job = self.scheduler.get_job(job_id)
        if job and self.tui:
            self.tui.mark_complete(job_id)
        log.info("Job %d completed with exit code %d", job_id, exit_code)

    def _shutdown_all(self) -> None:
        """Cancel all running jobs and wait briefly."""
        self.scheduler.cancel_all()
        # Give jobs a moment to exit
        deadline = time.time() + 3.0
        while time.time() < deadline and self.scheduler.running_count > 0:
            time.sleep(0.1)

    def _setup_signals(self) -> None:
        signal.signal(signal.SIGTERM, lambda *_: self._signal_shutdown())
        signal.signal(signal.SIGINT, lambda *_: self._signal_shutdown())

    def _signal_shutdown(self) -> None:
        self._running = False

    def _write_pid_file(self) -> None:
        with open(self._pid_file, "w") as f:
            f.write(str(os.getpid()))

    def _remove_pid_file(self) -> None:
        try:
            os.unlink(self._pid_file)
        except FileNotFoundError:
            pass

    def _cleanup(self) -> None:
        self.ipc_server.stop()
        self._remove_pid_file()

    @staticmethod
    def is_daemon_running(plugin_dir: str) -> bool:
        """Check if a daemon is already running."""
        pid_file = os.path.join(plugin_dir, ".matlab-runner.pid")
        if not os.path.exists(pid_file):
            return False
        try:
            with open(pid_file) as f:
                pid = int(f.read().strip())
            os.kill(pid, 0)  # Check if process exists
            return True
        except (ValueError, ProcessLookupError, PermissionError, FileNotFoundError):
            return False

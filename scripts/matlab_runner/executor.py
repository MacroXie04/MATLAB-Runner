"""MATLAB process lifecycle management."""

from __future__ import annotations

import logging
import os
import re
import signal
import subprocess
import threading
import time
from typing import TYPE_CHECKING, Callable, Optional

from .models import Job, JobResult, JobStatus

if TYPE_CHECKING:
    from .config import MatlabConfig

log = logging.getLogger(__name__)

PROGRESS_PATTERN = re.compile(r"##PROGRESS:(\d+(?:\.\d+)?)##")


class MatlabExecutor:
    """Manages a single MATLAB process lifecycle.

    Launches MATLAB with appropriate flags, captures output line-by-line
    in a reader thread, parses progress markers, and provides signal-based
    process control (pause/resume/cancel/kill).
    """

    def __init__(
        self,
        job: Job,
        config: MatlabConfig,
        on_output: Callable[[int, str], None],
        on_complete: Callable[[int, int], None],
    ) -> None:
        self.job = job
        self.config = config
        self.on_output = on_output
        self.on_complete = on_complete
        self._process: Optional[subprocess.Popen] = None
        self._reader_thread: Optional[threading.Thread] = None
        self._cancel_timer: Optional[threading.Timer] = None
        self._log_file: Optional[str] = None

    def start(self) -> None:
        """Launch the MATLAB process."""
        cmd = self._build_command()
        log.info("Starting job %d: %s", self.job.job_id, " ".join(cmd))

        # Ensure log directory exists
        log_dir = os.path.join(os.path.dirname(self.job.script_path), ".matlab-logs")
        os.makedirs(log_dir, exist_ok=True)
        self._log_file = os.path.join(log_dir, f"{self.job.name}_{self.job.job_id}.log")

        try:
            self._process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                cwd=os.path.dirname(self.job.script_path),
            )
        except FileNotFoundError:
            self.job.status = JobStatus.FAILED
            self.job.result = JobResult(exit_code=-1)
            self.job.finished_at = time.time()
            self.on_output(self.job.job_id, f"ERROR: MATLAB not found at '{self.config.matlab_path}'")
            self.on_complete(self.job.job_id, -1)
            return

        self.job.pid = self._process.pid
        self.job.pgid = os.getpgid(self._process.pid)
        self.job.status = JobStatus.RUNNING
        self.job.started_at = time.time()

        self._reader_thread = threading.Thread(
            target=self._read_output,
            name=f"reader-{self.job.job_id}",
            daemon=True,
        )
        self._reader_thread.start()

    def _build_command(self) -> list[str]:
        matlab = self.config.matlab_path
        script = self.job.script_path

        if self.job.is_simulink:
            # Simulink needs JVM: use -nodisplay -r
            return [matlab, "-nodisplay", "-r", f"run('{script}')"]
        else:
            return [matlab, "-batch", f"run('{script}')"]

    def _read_output(self) -> None:
        """Reader thread: capture stdout line-by-line, parse progress, write log."""
        assert self._process is not None
        assert self._process.stdout is not None

        log_fh = None
        if self._log_file:
            try:
                log_fh = open(self._log_file, "w")
            except OSError:
                pass

        try:
            for raw_line in self._process.stdout:
                line = raw_line.decode("utf-8", errors="replace").rstrip("\n\r")

                # Parse progress marker
                match = PROGRESS_PATTERN.search(line)
                if match:
                    self.job.progress = min(100.0, float(match.group(1)))

                # Store and broadcast
                self.job.log_lines.append(line)
                if log_fh:
                    log_fh.write(line + "\n")
                    log_fh.flush()

                self.on_output(self.job.job_id, line)
        except (ValueError, OSError):
            pass
        finally:
            if log_fh:
                log_fh.close()

        # Wait for process to finish
        exit_code = self._process.wait()
        self.job.finished_at = time.time()

        # Determine final status
        if self.job.status == JobStatus.CANCELLED:
            pass  # Already set by cancel()
        elif exit_code == 0:
            self.job.status = JobStatus.COMPLETED
            self.job.progress = 100.0
        else:
            self.job.status = JobStatus.FAILED

        # Find result files
        mat_files = self._find_result_files()

        self.job.result = JobResult(
            exit_code=exit_code,
            mat_files=mat_files,
            elapsed_seconds=self.job.elapsed,
            peak_memory_mb=0.0,  # TODO: track peak during execution
        )

        self.on_complete(self.job.job_id, exit_code)

    def pause(self) -> bool:
        """Send SIGSTOP to process group."""
        if not self.is_alive:
            return False
        try:
            os.killpg(self.job.pgid, signal.SIGSTOP)
            self.job.status = JobStatus.PAUSED
            return True
        except (ProcessLookupError, PermissionError):
            return False

    def resume(self) -> bool:
        """Send SIGCONT to process group."""
        if self._process is None or self.job.status != JobStatus.PAUSED:
            return False
        try:
            os.killpg(self.job.pgid, signal.SIGCONT)
            self.job.status = JobStatus.RUNNING
            self.job.auto_paused = False
            return True
        except (ProcessLookupError, PermissionError):
            return False

    def cancel(self) -> bool:
        """Graceful cancel: SIGTERM → wait 5s → SIGKILL."""
        if not self.is_alive:
            return False
        self.job.status = JobStatus.CANCELLED
        try:
            os.killpg(self.job.pgid, signal.SIGTERM)
            # Schedule SIGKILL as fallback
            self._cancel_timer = threading.Timer(5.0, self._force_kill)
            self._cancel_timer.daemon = True
            self._cancel_timer.start()
            return True
        except (ProcessLookupError, PermissionError):
            return False

    def kill(self) -> bool:
        """Immediate SIGKILL to process group."""
        if not self.is_alive:
            return False
        self.job.status = JobStatus.CANCELLED
        return self._force_kill()

    def _force_kill(self) -> bool:
        if self._cancel_timer:
            self._cancel_timer.cancel()
            self._cancel_timer = None
        try:
            os.killpg(self.job.pgid, signal.SIGKILL)
            return True
        except (ProcessLookupError, PermissionError):
            return False

    @property
    def is_alive(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def _find_result_files(self) -> list[str]:
        """Scan the script's directory for .mat files created after job start."""
        if self.job.started_at is None:
            return []
        script_dir = os.path.dirname(self.job.script_path)
        result_files: list[str] = []
        try:
            for entry in os.scandir(script_dir):
                if entry.name.endswith(".mat") and entry.is_file():
                    if entry.stat().st_mtime >= self.job.started_at:
                        result_files.append(entry.path)
        except OSError:
            pass
        return result_files

"""Resource-aware job scheduler with bin-packing and memory pressure management."""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import TYPE_CHECKING, Callable, Optional

from .analyzer import MFileAnalyzer
from .executor import MatlabExecutor
from .models import Job, JobResult, JobStatus, ResourceBudget, ResourceRequest
from .resources import ResourceMonitor
from .simulink import SimulinkWrapper

if TYPE_CHECKING:
    from .config import MatlabConfig

log = logging.getLogger(__name__)


class Scheduler:
    """Bin-packing scheduler with memory pressure management.

    Maintains a queue of pending jobs and launches them when resources
    are available, using first-fit bin-packing on CPU cores and memory.
    """

    def __init__(
        self,
        config: MatlabConfig,
        monitor: ResourceMonitor,
        on_output: Callable[[int, str], None],
        on_complete: Callable[[int, int], None],
    ) -> None:
        self.config = config
        self.monitor = monitor
        self.on_output = on_output
        self.on_complete = on_complete

        self._lock = threading.Lock()
        self._next_id = 1
        self._jobs: dict[int, Job] = {}
        self._executors: dict[int, MatlabExecutor] = {}
        self._budget = ResourceBudget()
        self._analyzer = MFileAnalyzer()
        self._simulink = SimulinkWrapper()

        # DAG scheduler (Phase 3, set externally)
        self.dag: Optional[object] = None
        # History recorder (Phase 3, set externally)
        self.history: Optional[object] = None

    def submit(
        self,
        path: str,
        cores: int = 0,
        mem_mb: int = 0,
        depends_on: list[int] | None = None,
    ) -> Job:
        """Submit a new job. Returns the created Job."""
        path = os.path.abspath(path)

        with self._lock:
            job_id = self._next_id
            self._next_id += 1

        name = os.path.splitext(os.path.basename(path))[0]
        is_simulink = self._simulink.is_simulink_file(path)

        # Determine script path (generate wrapper for Simulink)
        if is_simulink:
            script_path = self._simulink.generate_wrapper(path)
            resources = self._simulink.default_resources()
        else:
            script_path = path
            resources = self._analyzer.analyze(path)

        # Apply explicit overrides
        if cores > 0:
            resources.cores = cores
        if mem_mb > 0:
            resources.memory_mb = mem_mb

        job = Job(
            job_id=job_id,
            name=name,
            script_path=script_path,
            original_path=path,
            status=JobStatus.QUEUED,
            resources=resources,
            is_simulink=is_simulink,
            depends_on=depends_on or [],
        )

        # Register dependencies
        if depends_on and self.dag is not None:
            from .dag import DAGScheduler
            if isinstance(self.dag, DAGScheduler):
                self.dag.add_job(job_id, depends_on)

        with self._lock:
            self._jobs[job_id] = job
            # Update blocks lists of dependency jobs
            for dep_id in job.depends_on:
                dep_job = self._jobs.get(dep_id)
                if dep_job:
                    dep_job.blocks.append(job_id)

        log.info("Submitted job %d: %s (cores=%d, mem=%dMB, gpu=%s)",
                 job_id, name, resources.cores, resources.memory_mb, resources.gpu)

        self.schedule()
        return job

    def schedule(self) -> None:
        """Try to start queued jobs that fit in the resource budget."""
        with self._lock:
            # Recompute budget
            self._budget = self.monitor.compute_budget(self.config)
            # Account for already-running jobs
            for jid, job in self._jobs.items():
                if job.status == JobStatus.RUNNING:
                    self._budget.allocate(job.resources)

            # License cap
            if self.config.license_slots > 0:
                running = sum(1 for j in self._jobs.values() if j.status == JobStatus.RUNNING)
                if running >= self.config.license_slots:
                    return

            # Max concurrent jobs cap
            if self.config.max_concurrent_jobs > 0:
                running = sum(1 for j in self._jobs.values() if j.status == JobStatus.RUNNING)
                if running >= self.config.max_concurrent_jobs:
                    return

            # First-fit bin-packing over queued jobs in submission order
            for job in sorted(
                (j for j in self._jobs.values() if j.status == JobStatus.QUEUED),
                key=lambda j: j.job_id,
            ):
                # Check DAG eligibility
                if job.depends_on:
                    if self.dag is not None:
                        from .dag import DAGScheduler
                        if isinstance(self.dag, DAGScheduler) and not self.dag.is_eligible(job.job_id):
                            continue
                    else:
                        # Without DAG, check if all deps are completed
                        all_done = all(
                            self._jobs.get(d, Job(0, "", "", "")).is_terminal
                            for d in job.depends_on
                        )
                        if not all_done:
                            continue

                if self._budget.can_fit(job.resources):
                    self._start_job(job)

                    # Re-check caps
                    if self.config.license_slots > 0:
                        running = sum(1 for j in self._jobs.values() if j.status == JobStatus.RUNNING)
                        if running >= self.config.license_slots:
                            break
                    if self.config.max_concurrent_jobs > 0:
                        running = sum(1 for j in self._jobs.values() if j.status == JobStatus.RUNNING)
                        if running >= self.config.max_concurrent_jobs:
                            break

    def _start_job(self, job: Job) -> None:
        """Create executor and start MATLAB. Must hold _lock."""
        self._budget.allocate(job.resources)
        executor = MatlabExecutor(
            job=job,
            config=self.config,
            on_output=self.on_output,
            on_complete=self._on_job_complete,
        )
        self._executors[job.job_id] = executor
        executor.start()

    def _on_job_complete(self, job_id: int, exit_code: int) -> None:
        """Called by executor threads when a job finishes."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job:
                self._budget.release(job.resources)
                if self._executors.pop(job_id, None):
                    pass

                # Record in history
                if self.history is not None:
                    from .history import RunHistory
                    if isinstance(self.history, RunHistory):
                        self.history.record(job)

                # Mark DAG complete
                if self.dag is not None:
                    from .dag import DAGScheduler
                    if isinstance(self.dag, DAGScheduler):
                        self.dag.mark_complete(job_id)

        # Notify external callback
        self.on_complete(job_id, exit_code)

        # Try to schedule more jobs
        self.schedule()

    def check_memory_pressure(self) -> None:
        """Pause/resume jobs based on system memory pressure."""
        free_pct = self.monitor.get_memory_free_percent()

        with self._lock:
            if free_pct < self.config.mem_pressure_pause:
                # Pause the most recently started running job
                running = [
                    j for j in self._jobs.values()
                    if j.status == JobStatus.RUNNING and not j.auto_paused
                ]
                if running:
                    # Pause last started first
                    running.sort(key=lambda j: j.started_at or 0, reverse=True)
                    victim = running[0]
                    executor = self._executors.get(victim.job_id)
                    if executor and executor.pause():
                        victim.auto_paused = True
                        log.warning(
                            "MEMORY PRESSURE: paused job %d (%s), free=%.1f%%",
                            victim.job_id, victim.name, free_pct,
                        )
                        self.on_output(
                            victim.job_id,
                            f"WARNING: Auto-paused due to memory pressure (free={free_pct:.1f}%)",
                        )

            elif free_pct > self.config.mem_pressure_resume:
                # Resume auto-paused jobs one at a time
                paused = [
                    j for j in self._jobs.values()
                    if j.status == JobStatus.PAUSED and j.auto_paused
                ]
                if paused:
                    paused.sort(key=lambda j: j.started_at or 0)
                    victim = paused[0]
                    executor = self._executors.get(victim.job_id)
                    if executor and executor.resume():
                        log.info("Memory recovered: resumed job %d (%s)", victim.job_id, victim.name)
                        self.on_output(
                            victim.job_id,
                            f"Resumed: memory pressure relieved (free={free_pct:.1f}%)",
                        )

    def pause_job(self, job_id: int) -> bool:
        with self._lock:
            executor = self._executors.get(job_id)
            if executor:
                return executor.pause()
        return False

    def resume_job(self, job_id: int) -> bool:
        with self._lock:
            executor = self._executors.get(job_id)
            if executor:
                return executor.resume()
        return False

    def cancel_job(self, job_id: int) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return False

            # Cancel queued jobs directly
            if job.status == JobStatus.QUEUED:
                job.status = JobStatus.CANCELLED
                job.finished_at = time.time()
                job.result = JobResult(exit_code=-1)
                return True

            executor = self._executors.get(job_id)
            if executor:
                return executor.cancel()
        return False

    def kill_job(self, job_id: int) -> bool:
        with self._lock:
            executor = self._executors.get(job_id)
            if executor:
                return executor.kill()
        return False

    def cancel_all(self) -> int:
        count = 0
        with self._lock:
            for job_id, job in list(self._jobs.items()):
                if job.status in (JobStatus.RUNNING, JobStatus.PAUSED):
                    executor = self._executors.get(job_id)
                    if executor and executor.cancel():
                        count += 1
                elif job.status == JobStatus.QUEUED:
                    job.status = JobStatus.CANCELLED
                    job.finished_at = time.time()
                    job.result = JobResult(exit_code=-1)
                    count += 1
        return count

    def pause_all(self) -> int:
        count = 0
        with self._lock:
            for job_id, job in self._jobs.items():
                if job.status == JobStatus.RUNNING:
                    executor = self._executors.get(job_id)
                    if executor and executor.pause():
                        count += 1
        return count

    def resume_all(self) -> int:
        count = 0
        with self._lock:
            for job_id, job in self._jobs.items():
                if job.status == JobStatus.PAUSED:
                    executor = self._executors.get(job_id)
                    if executor and executor.resume():
                        count += 1
        return count

    def clear_done(self) -> int:
        """Remove terminal jobs from the list."""
        count = 0
        with self._lock:
            to_remove = [jid for jid, j in self._jobs.items() if j.is_terminal]
            for jid in to_remove:
                del self._jobs[jid]
                count += 1
        return count

    def get_all_jobs(self) -> list[Job]:
        with self._lock:
            return sorted(self._jobs.values(), key=lambda j: j.job_id)

    def get_job(self, job_id: int) -> Optional[Job]:
        with self._lock:
            return self._jobs.get(job_id)

    @property
    def running_count(self) -> int:
        with self._lock:
            return sum(1 for j in self._jobs.values() if j.status == JobStatus.RUNNING)

    @property
    def queued_count(self) -> int:
        with self._lock:
            return sum(1 for j in self._jobs.values() if j.status == JobStatus.QUEUED)

    @property
    def done_count(self) -> int:
        with self._lock:
            return sum(1 for j in self._jobs.values() if j.is_terminal)

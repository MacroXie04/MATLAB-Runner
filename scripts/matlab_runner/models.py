"""Core data structures for MATLAB Runner."""

from __future__ import annotations

import enum
import dataclasses
import time
from typing import Optional


class JobStatus(enum.Enum):
    PENDING = "pending"
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"


@dataclasses.dataclass
class ResourceRequest:
    cores: int = 1
    memory_mb: int = 2048
    gpu: bool = False


@dataclasses.dataclass
class JobResult:
    exit_code: int = -1
    mat_files: list[str] = dataclasses.field(default_factory=list)
    elapsed_seconds: float = 0.0
    peak_memory_mb: float = 0.0


@dataclasses.dataclass
class Job:
    job_id: int
    name: str
    script_path: str
    original_path: str
    status: JobStatus = JobStatus.PENDING
    resources: ResourceRequest = dataclasses.field(default_factory=ResourceRequest)
    result: Optional[JobResult] = None
    pid: Optional[int] = None
    pgid: Optional[int] = None
    progress: float = 0.0
    is_simulink: bool = False
    submitted_at: float = dataclasses.field(default_factory=time.time)
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    log_lines: list[str] = dataclasses.field(default_factory=list)
    depends_on: list[int] = dataclasses.field(default_factory=list)
    blocks: list[int] = dataclasses.field(default_factory=list)
    auto_paused: bool = False  # True if paused by memory pressure

    @property
    def elapsed(self) -> float:
        if self.started_at is None:
            return 0.0
        end = self.finished_at if self.finished_at else time.time()
        return end - self.started_at

    @property
    def is_terminal(self) -> bool:
        return self.status in (
            JobStatus.COMPLETED,
            JobStatus.FAILED,
            JobStatus.CANCELLED,
            JobStatus.TIMEOUT,
        )

    def to_dict(self) -> dict:
        return {
            "job_id": self.job_id,
            "name": self.name,
            "script_path": self.script_path,
            "original_path": self.original_path,
            "status": self.status.value,
            "cores": self.resources.cores,
            "memory_mb": self.resources.memory_mb,
            "gpu": self.resources.gpu,
            "pid": self.pid,
            "progress": self.progress,
            "is_simulink": self.is_simulink,
            "submitted_at": self.submitted_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "elapsed": self.elapsed,
            "exit_code": self.result.exit_code if self.result else None,
            "mat_files": self.result.mat_files if self.result else [],
            "depends_on": self.depends_on,
            "blocks": self.blocks,
        }


@dataclasses.dataclass
class SystemResources:
    cpu_count: int = 0
    cpu_percent: float = 0.0
    memory_total_mb: float = 0.0
    memory_available_mb: float = 0.0
    memory_percent: float = 0.0
    gpu_available: bool = False
    gpu_memory_total_mb: float = 0.0
    gpu_memory_used_mb: float = 0.0
    gpu_utilization: float = 0.0


@dataclasses.dataclass
class ResourceBudget:
    cpu_budget: int = 0
    mem_budget_mb: float = 0.0
    cpu_used: int = 0
    mem_used_mb: float = 0.0

    @property
    def cpu_free(self) -> int:
        return max(0, self.cpu_budget - self.cpu_used)

    @property
    def mem_free_mb(self) -> float:
        return max(0.0, self.mem_budget_mb - self.mem_used_mb)

    def can_fit(self, req: ResourceRequest) -> bool:
        return req.cores <= self.cpu_free and req.memory_mb <= self.mem_free_mb

    def allocate(self, req: ResourceRequest) -> None:
        self.cpu_used += req.cores
        self.mem_used_mb += req.memory_mb

    def release(self, req: ResourceRequest) -> None:
        self.cpu_used = max(0, self.cpu_used - req.cores)
        self.mem_used_mb = max(0.0, self.mem_used_mb - req.memory_mb)

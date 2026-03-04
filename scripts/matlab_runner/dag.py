"""DAG dependency orchestration for job scheduling."""

from __future__ import annotations

from collections import defaultdict
from typing import Optional


class DAGScheduler:
    """Track job dependencies and determine scheduling eligibility.

    A job with depends_on=[1,2] only becomes eligible when jobs 1 and 2
    are both completed successfully.
    """

    def __init__(self) -> None:
        self._deps: dict[int, set[int]] = {}  # job_id → set of dependency job_ids
        self._completed: set[int] = set()
        self._failed: set[int] = set()

    def add_job(self, job_id: int, depends_on: list[int]) -> None:
        """Register a job with its dependencies."""
        self._deps[job_id] = set(depends_on)

    def mark_complete(self, job_id: int, success: bool = True) -> None:
        """Mark a job as finished."""
        if success:
            self._completed.add(job_id)
        else:
            self._failed.add(job_id)

    def is_eligible(self, job_id: int) -> bool:
        """Check if all dependencies are satisfied."""
        deps = self._deps.get(job_id)
        if deps is None:
            return True  # No dependencies registered
        if not deps:
            return True

        # All deps must be completed (not failed)
        for dep in deps:
            if dep in self._failed:
                return False  # Dependency failed → not eligible
            if dep not in self._completed:
                return False  # Dependency not done yet
        return True

    def is_blocked_by_failure(self, job_id: int) -> bool:
        """Check if any dependency has failed."""
        deps = self._deps.get(job_id, set())
        return any(dep in self._failed for dep in deps)

    def get_eligible(self) -> list[int]:
        """Return all job IDs whose dependencies are fully satisfied."""
        return [jid for jid in self._deps if self.is_eligible(jid)
                and jid not in self._completed and jid not in self._failed]

    def get_dependents(self, job_id: int) -> list[int]:
        """Return jobs that depend on the given job."""
        return [jid for jid, deps in self._deps.items() if job_id in deps]

    def detect_cycle(self) -> Optional[list[int]]:
        """Detect cycles using DFS. Returns cycle path if found, None otherwise."""
        WHITE, GRAY, BLACK = 0, 1, 2
        color: dict[int, int] = defaultdict(int)
        parent: dict[int, Optional[int]] = {}

        def dfs(node: int) -> Optional[list[int]]:
            color[node] = GRAY
            for dep in self._deps.get(node, set()):
                if color[dep] == GRAY:
                    # Found cycle — reconstruct path
                    cycle = [dep, node]
                    cur = node
                    while cur != dep and cur in parent and parent[cur] is not None:
                        cur = parent[cur]
                        cycle.append(cur)
                    return cycle
                if color[dep] == WHITE:
                    parent[dep] = node
                    result = dfs(dep)
                    if result:
                        return result
            color[node] = BLACK
            return None

        for node in list(self._deps):
            if color[node] == WHITE:
                parent[node] = None
                result = dfs(node)
                if result:
                    return result

        return None

    def remove_job(self, job_id: int) -> None:
        """Remove a job and all references to it."""
        self._deps.pop(job_id, None)
        self._completed.discard(job_id)
        self._failed.discard(job_id)
        for deps in self._deps.values():
            deps.discard(job_id)

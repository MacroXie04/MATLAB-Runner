"""Static analysis of MATLAB .m files to infer resource requirements."""

from __future__ import annotations

import os
import re

from .models import ResourceRequest


class MFileAnalyzer:
    """Analyze .m files to detect parallelism and resource needs."""

    # parpool(N) or parpool('local', N)
    PARPOOL_EXPLICIT = re.compile(
        r"parpool\s*\(\s*(?:'[^']*'\s*,\s*)?(\d+)\s*\)"
    )
    PARFOR_PATTERN = re.compile(r"\bparfor\b")
    SPMD_PATTERN = re.compile(r"\bspmd\b")
    GPU_PATTERN = re.compile(r"\bgpuArray\b|\bgpuDevice\b")

    # Memory hints: large matrix allocations
    ZEROS_PATTERN = re.compile(r"zeros\s*\(\s*(\d+)\s*[,)]\s*(\d+)?\s*\)?")
    ONES_PATTERN = re.compile(r"ones\s*\(\s*(\d+)\s*[,)]\s*(\d+)?\s*\)?")
    RAND_PATTERN = re.compile(r"rand[n]?\s*\(\s*(\d+)\s*[,)]\s*(\d+)?\s*\)?")

    def __init__(self, default_parfor_cores: int = 4) -> None:
        self.default_parfor_cores = default_parfor_cores

    def analyze(self, m_file_path: str) -> ResourceRequest:
        try:
            with open(m_file_path) as f:
                content = f.read()
        except (FileNotFoundError, PermissionError):
            return ResourceRequest()

        cores = 1
        gpu = False

        # Check explicit parpool(N)
        match = self.PARPOOL_EXPLICIT.search(content)
        if match:
            pool_size = int(match.group(1))
            cores = pool_size + 1  # +1 for main MATLAB process

        # parfor without explicit parpool → default pool
        elif self.PARFOR_PATTERN.search(content) or self.SPMD_PATTERN.search(content):
            cores = self.default_parfor_cores + 1

        # GPU detection
        if self.GPU_PATTERN.search(content):
            gpu = True

        # Memory estimation
        mem_mb = self._estimate_memory(content, cores)

        return ResourceRequest(cores=cores, memory_mb=mem_mb, gpu=gpu)

    def _estimate_memory(self, content: str, cores: int) -> int:
        """Heuristic memory estimate based on code analysis."""
        base_mb = 2048  # MATLAB runtime overhead
        per_core_mb = 512  # per worker overhead

        # Scan for large matrix allocations
        matrix_mb = 0.0
        for pattern in (self.ZEROS_PATTERN, self.ONES_PATTERN, self.RAND_PATTERN):
            for match in pattern.finditer(content):
                rows = int(match.group(1))
                cols = int(match.group(2)) if match.group(2) else rows
                # 8 bytes per double, complex doubles 16 bytes
                is_complex = "complex" in content[max(0, match.start() - 50) : match.end() + 50]
                bytes_per_elem = 16 if is_complex else 8
                matrix_mb += (rows * cols * bytes_per_elem) / (1024 * 1024)

        total = base_mb + (cores - 1) * per_core_mb + int(matrix_mb * 1.5)  # 1.5x safety
        return total

    @staticmethod
    def is_matlab_file(path: str) -> bool:
        return os.path.splitext(path)[1].lower() == ".m"

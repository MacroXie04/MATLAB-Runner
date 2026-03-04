"""Tests for scheduler.py bin-packing and job management."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

from matlab_runner.config import MatlabConfig
from matlab_runner.models import Job, JobStatus, ResourceRequest
from matlab_runner.resources import ResourceMonitor
from matlab_runner.scheduler import Scheduler


class TestScheduler(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.config = MatlabConfig(
            matlab_path="/bin/echo",  # Use echo as mock MATLAB
            cpu_reserve=0,
            mem_fraction=1.0,
        )
        self.monitor = ResourceMonitor()
        self.output_lines: list[tuple[int, str]] = []
        self.completed_jobs: list[tuple[int, int]] = []
        self.scheduler = Scheduler(
            config=self.config,
            monitor=self.monitor,
            on_output=lambda jid, line: self.output_lines.append((jid, line)),
            on_complete=lambda jid, code: self.completed_jobs.append((jid, code)),
        )

    def _create_m_file(self, name: str = "test.m", content: str = "disp('hi');") -> str:
        path = os.path.join(self.tmpdir, name)
        with open(path, "w") as f:
            f.write(content)
        return path

    def test_submit_creates_job(self):
        path = self._create_m_file()
        job = self.scheduler.submit(path)
        self.assertEqual(job.job_id, 1)
        self.assertEqual(job.name, "test")
        self.assertIn(job.status, (JobStatus.QUEUED, JobStatus.RUNNING))

    def test_auto_increment_ids(self):
        path = self._create_m_file("a.m")
        j1 = self.scheduler.submit(path)
        path = self._create_m_file("b.m")
        j2 = self.scheduler.submit(path)
        self.assertEqual(j1.job_id, 1)
        self.assertEqual(j2.job_id, 2)

    def test_resource_override(self):
        path = self._create_m_file()
        job = self.scheduler.submit(path, cores=8, mem_mb=16384)
        self.assertEqual(job.resources.cores, 8)
        self.assertEqual(job.resources.memory_mb, 16384)

    def test_cancel_queued_job(self):
        path = self._create_m_file()
        job = self.scheduler.submit(path)
        # Force to queued status
        job.status = JobStatus.QUEUED
        result = self.scheduler.cancel_job(job.job_id)
        self.assertTrue(result)
        self.assertEqual(job.status, JobStatus.CANCELLED)

    def test_get_all_jobs(self):
        for name in ("a.m", "b.m", "c.m"):
            self.scheduler.submit(self._create_m_file(name))
        jobs = self.scheduler.get_all_jobs()
        self.assertEqual(len(jobs), 3)

    def test_clear_done(self):
        path = self._create_m_file()
        job = self.scheduler.submit(path)
        job.status = JobStatus.COMPLETED
        count = self.scheduler.clear_done()
        self.assertEqual(count, 1)
        self.assertEqual(len(self.scheduler.get_all_jobs()), 0)


if __name__ == "__main__":
    unittest.main()

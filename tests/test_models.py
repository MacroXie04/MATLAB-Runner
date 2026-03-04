"""Tests for models.py data structures."""

import sys
import os
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

from matlab_runner.models import (
    Job, JobResult, JobStatus, ResourceBudget, ResourceRequest, SystemResources,
)


class TestResourceRequest(unittest.TestCase):
    def test_defaults(self):
        r = ResourceRequest()
        self.assertEqual(r.cores, 1)
        self.assertEqual(r.memory_mb, 2048)
        self.assertFalse(r.gpu)

    def test_custom(self):
        r = ResourceRequest(cores=8, memory_mb=16384, gpu=True)
        self.assertEqual(r.cores, 8)
        self.assertTrue(r.gpu)


class TestResourceBudget(unittest.TestCase):
    def test_can_fit(self):
        b = ResourceBudget(cpu_budget=8, mem_budget_mb=16000)
        r = ResourceRequest(cores=4, memory_mb=8000)
        self.assertTrue(b.can_fit(r))

    def test_cannot_fit_cpu(self):
        b = ResourceBudget(cpu_budget=2, mem_budget_mb=16000)
        r = ResourceRequest(cores=4, memory_mb=1000)
        self.assertFalse(b.can_fit(r))

    def test_cannot_fit_mem(self):
        b = ResourceBudget(cpu_budget=8, mem_budget_mb=2000)
        r = ResourceRequest(cores=1, memory_mb=4000)
        self.assertFalse(b.can_fit(r))

    def test_allocate_release(self):
        b = ResourceBudget(cpu_budget=8, mem_budget_mb=16000)
        r = ResourceRequest(cores=4, memory_mb=8000)
        b.allocate(r)
        self.assertEqual(b.cpu_free, 4)
        self.assertAlmostEqual(b.mem_free_mb, 8000)
        b.release(r)
        self.assertEqual(b.cpu_free, 8)
        self.assertAlmostEqual(b.mem_free_mb, 16000)


class TestJob(unittest.TestCase):
    def test_is_terminal(self):
        j = Job(job_id=1, name="test", script_path="/a.m", original_path="/a.m")
        self.assertFalse(j.is_terminal)
        j.status = JobStatus.COMPLETED
        self.assertTrue(j.is_terminal)
        j.status = JobStatus.FAILED
        self.assertTrue(j.is_terminal)
        j.status = JobStatus.RUNNING
        self.assertFalse(j.is_terminal)

    def test_to_dict(self):
        j = Job(job_id=1, name="test", script_path="/a.m", original_path="/a.m")
        d = j.to_dict()
        self.assertEqual(d["job_id"], 1)
        self.assertEqual(d["name"], "test")
        self.assertEqual(d["status"], "pending")


if __name__ == "__main__":
    unittest.main()

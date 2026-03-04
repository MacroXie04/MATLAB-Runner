"""Tests for resources.py platform monitoring."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

from matlab_runner.resources import ResourceMonitor
from matlab_runner.config import MatlabConfig


class TestResourceMonitor(unittest.TestCase):
    def setUp(self):
        self.monitor = ResourceMonitor()

    def test_cpu_count(self):
        count = self.monitor.get_cpu_count()
        self.assertGreater(count, 0)

    def test_memory_info(self):
        total, avail = self.monitor.get_memory_info()
        self.assertGreater(total, 0, "Total memory should be > 0")
        self.assertGreater(avail, 0, "Available memory should be > 0")
        self.assertLessEqual(avail, total, "Available should not exceed total")

    def test_system_resources(self):
        r = self.monitor.get_system_resources()
        self.assertGreater(r.cpu_count, 0)
        self.assertGreater(r.memory_total_mb, 0)
        self.assertGreaterEqual(r.cpu_percent, 0)
        self.assertGreaterEqual(r.memory_percent, 0)

    def test_compute_budget(self):
        config = MatlabConfig(cpu_reserve=2, mem_fraction=0.85)
        budget = self.monitor.compute_budget(config)
        self.assertGreater(budget.cpu_budget, 0)
        self.assertGreater(budget.mem_budget_mb, 0)
        self.assertEqual(budget.cpu_used, 0)
        self.assertEqual(budget.mem_used_mb, 0)

    def test_memory_free_percent(self):
        pct = self.monitor.get_memory_free_percent()
        self.assertGreater(pct, 0)
        self.assertLessEqual(pct, 100)

    def test_process_memory_self(self):
        # Our own process should have measurable memory
        rss = self.monitor.get_process_memory_mb(os.getpid())
        self.assertGreater(rss, 0)


if __name__ == "__main__":
    unittest.main()

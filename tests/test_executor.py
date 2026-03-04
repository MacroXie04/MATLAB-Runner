"""Tests for executor.py MATLAB process lifecycle."""

import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

from matlab_runner.config import MatlabConfig
from matlab_runner.executor import MatlabExecutor, PROGRESS_PATTERN
from matlab_runner.models import Job, JobStatus


class TestProgressPattern(unittest.TestCase):
    def test_integer_progress(self):
        m = PROGRESS_PATTERN.search("##PROGRESS:72##")
        self.assertIsNotNone(m)
        self.assertEqual(float(m.group(1)), 72.0)

    def test_float_progress(self):
        m = PROGRESS_PATTERN.search("##PROGRESS:33.5##")
        self.assertIsNotNone(m)
        self.assertEqual(float(m.group(1)), 33.5)

    def test_in_context(self):
        m = PROGRESS_PATTERN.search("Iteration 50: ##PROGRESS:50## done")
        self.assertIsNotNone(m)
        self.assertEqual(float(m.group(1)), 50.0)

    def test_no_match(self):
        m = PROGRESS_PATTERN.search("progress is 50%")
        self.assertIsNone(m)


class TestMatlabExecutor(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.output: list[tuple[int, str]] = []
        self.completions: list[tuple[int, int]] = []
        self.config = MatlabConfig(matlab_path="/bin/sh")

    def _make_script(self, content: str) -> str:
        path = os.path.join(self.tmpdir, "test_script.sh")
        with open(path, "w") as f:
            f.write(content)
        os.chmod(path, 0o755)
        return path

    def test_successful_execution(self):
        script = self._make_script('#!/bin/sh\necho "hello world"\n')
        job = Job(
            job_id=1, name="test", script_path=script, original_path=script,
        )
        # Override command building for shell script
        config = MatlabConfig(matlab_path="/bin/sh")
        done = threading.Event()

        def on_complete(jid, code):
            self.completions.append((jid, code))
            done.set()

        executor = MatlabExecutor(
            job=job, config=config,
            on_output=lambda jid, line: self.output.append((jid, line)),
            on_complete=on_complete,
        )

        # Monkey-patch to run shell script directly
        executor._build_command = lambda: ["/bin/sh", script]
        executor.start()

        done.wait(timeout=5)
        self.assertEqual(job.status, JobStatus.COMPLETED)
        self.assertTrue(any("hello world" in line for _, line in self.output))

    def test_progress_parsing(self):
        script = self._make_script(
            '#!/bin/sh\n'
            'echo "Starting..."\n'
            'echo "##PROGRESS:25##"\n'
            'echo "##PROGRESS:50##"\n'
            'echo "##PROGRESS:100##"\n'
        )
        job = Job(job_id=2, name="progress", script_path=script, original_path=script)
        config = MatlabConfig(matlab_path="/bin/sh")
        done = threading.Event()

        executor = MatlabExecutor(
            job=job, config=config,
            on_output=lambda jid, line: self.output.append((jid, line)),
            on_complete=lambda jid, code: done.set(),
        )
        executor._build_command = lambda: ["/bin/sh", script]
        executor.start()

        done.wait(timeout=5)
        self.assertEqual(job.progress, 100.0)

    def test_failed_execution(self):
        script = self._make_script('#!/bin/sh\nexit 1\n')
        job = Job(job_id=3, name="fail", script_path=script, original_path=script)
        config = MatlabConfig(matlab_path="/bin/sh")
        done = threading.Event()

        executor = MatlabExecutor(
            job=job, config=config,
            on_output=lambda jid, line: self.output.append((jid, line)),
            on_complete=lambda jid, code: done.set(),
        )
        executor._build_command = lambda: ["/bin/sh", script]
        executor.start()

        done.wait(timeout=5)
        self.assertEqual(job.status, JobStatus.FAILED)


if __name__ == "__main__":
    unittest.main()

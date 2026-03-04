"""Integration tests — end-to-end with mock MATLAB."""

import json
import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

from matlab_runner.config import MatlabConfig
from matlab_runner.dag import DAGScheduler
from matlab_runner.history import RunHistory
from matlab_runner.ipc import IPCClient, IPCServer
from matlab_runner.models import JobStatus
from matlab_runner.resources import ResourceMonitor
from matlab_runner.scheduler import Scheduler
from matlab_runner.simulink import SimulinkWrapper


class TestDAGScheduler(unittest.TestCase):
    def test_simple_chain(self):
        dag = DAGScheduler()
        dag.add_job(1, [])
        dag.add_job(2, [1])
        dag.add_job(3, [2])

        self.assertTrue(dag.is_eligible(1))
        self.assertFalse(dag.is_eligible(2))
        self.assertFalse(dag.is_eligible(3))

        dag.mark_complete(1)
        self.assertTrue(dag.is_eligible(2))
        self.assertFalse(dag.is_eligible(3))

        dag.mark_complete(2)
        self.assertTrue(dag.is_eligible(3))

    def test_fan_in(self):
        dag = DAGScheduler()
        dag.add_job(1, [])
        dag.add_job(2, [])
        dag.add_job(3, [1, 2])

        self.assertTrue(dag.is_eligible(1))
        self.assertTrue(dag.is_eligible(2))
        self.assertFalse(dag.is_eligible(3))

        dag.mark_complete(1)
        self.assertFalse(dag.is_eligible(3))

        dag.mark_complete(2)
        self.assertTrue(dag.is_eligible(3))

    def test_failure_blocks(self):
        dag = DAGScheduler()
        dag.add_job(1, [])
        dag.add_job(2, [1])

        dag.mark_complete(1, success=False)
        self.assertFalse(dag.is_eligible(2))
        self.assertTrue(dag.is_blocked_by_failure(2))

    def test_cycle_detection(self):
        dag = DAGScheduler()
        dag.add_job(1, [3])
        dag.add_job(2, [1])
        dag.add_job(3, [2])

        cycle = dag.detect_cycle()
        self.assertIsNotNone(cycle)


class TestRunHistory(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test.db")
        self.history = RunHistory(self.db_path)

    def tearDown(self):
        self.history.close()

    def test_record_and_retrieve(self):
        from matlab_runner.models import Job, JobResult, ResourceRequest

        job = Job(
            job_id=1, name="test", script_path="/a.m", original_path="/a.m",
            status=JobStatus.COMPLETED,
            resources=ResourceRequest(cores=4, memory_mb=8192),
            result=JobResult(exit_code=0, mat_files=["/a_results.mat"], elapsed_seconds=120.5),
        )
        self.history.record(job)

        record = self.history.get_by_id(1)
        self.assertIsNotNone(record)
        self.assertEqual(record["name"], "test")
        self.assertEqual(record["status"], "completed")
        self.assertEqual(record["cores"], 4)

    def test_get_recent(self):
        from matlab_runner.models import Job, JobResult

        for i in range(5):
            job = Job(
                job_id=i + 1, name=f"job{i+1}", script_path="/a.m", original_path="/a.m",
                status=JobStatus.COMPLETED,
                result=JobResult(exit_code=0),
            )
            self.history.record(job)

        recent = self.history.get_recent(3)
        self.assertEqual(len(recent), 3)

    def test_max_job_id(self):
        from matlab_runner.models import Job, JobResult

        for i in (1, 5, 3):
            job = Job(
                job_id=i, name=f"job{i}", script_path="/a.m", original_path="/a.m",
                status=JobStatus.COMPLETED,
                result=JobResult(exit_code=0),
            )
            self.history.record(job)

        self.assertEqual(self.history.get_max_job_id(), 5)


class TestSimulinkWrapper(unittest.TestCase):
    def test_is_simulink_file(self):
        self.assertTrue(SimulinkWrapper.is_simulink_file("model.slx"))
        self.assertTrue(SimulinkWrapper.is_simulink_file("model.mdl"))
        self.assertFalse(SimulinkWrapper.is_simulink_file("script.m"))

    def test_generate_wrapper(self):
        tmpdir = tempfile.mkdtemp()
        slx_path = os.path.join(tmpdir, "vehicle.slx")
        with open(slx_path, "w") as f:
            f.write("")  # Dummy file

        wrapper = SimulinkWrapper()
        wrapper_path = wrapper.generate_wrapper(slx_path)

        self.assertTrue(os.path.exists(wrapper_path))
        content = open(wrapper_path).read()
        self.assertIn("vehicle", content)
        self.assertIn("load_system", content)
        self.assertIn("sim(", content)


class TestEndToEnd(unittest.TestCase):
    """End-to-end test with mock MATLAB (using /bin/sh)."""

    def test_submit_and_complete(self):
        tmpdir = tempfile.mkdtemp()

        # Create a mock .m file
        m_file = os.path.join(tmpdir, "test.m")
        with open(m_file, "w") as f:
            f.write("disp('hello');\n")

        # Create a mock shell script to act as MATLAB
        mock_matlab = os.path.join(tmpdir, "mock_matlab.sh")
        with open(mock_matlab, "w") as f:
            f.write('#!/bin/sh\necho "Starting MATLAB..."\necho "##PROGRESS:50##"\necho "##PROGRESS:100##"\necho "Done."\n')
        os.chmod(mock_matlab, 0o755)

        config = MatlabConfig(
            matlab_path=mock_matlab,
            cpu_reserve=0,
            mem_fraction=1.0,
            socket_path=os.path.join(tmpdir, "test.sock"),
        )

        monitor = ResourceMonitor()
        completed = threading.Event()
        output_lines = []

        def on_complete(jid, code):
            completed.set()

        scheduler = Scheduler(
            config=config,
            monitor=monitor,
            on_output=lambda jid, line: output_lines.append((jid, line)),
            on_complete=on_complete,
        )

        # Monkey-patch executor command building to use mock
        job = scheduler.submit(m_file)

        # Wait for completion
        completed.wait(timeout=10)
        time.sleep(0.2)  # Let final status update propagate

        self.assertIn(job.status, (JobStatus.COMPLETED, JobStatus.FAILED))
        self.assertGreater(len(output_lines), 0)


if __name__ == "__main__":
    unittest.main()

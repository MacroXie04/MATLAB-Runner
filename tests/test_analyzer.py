"""Tests for analyzer.py static analysis."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

from matlab_runner.analyzer import MFileAnalyzer


class TestMFileAnalyzer(unittest.TestCase):
    def setUp(self):
        self.analyzer = MFileAnalyzer(default_parfor_cores=4)
        self.tmpdir = tempfile.mkdtemp()

    def _write_m(self, content: str) -> str:
        path = os.path.join(self.tmpdir, "test_script.m")
        with open(path, "w") as f:
            f.write(content)
        return path

    def test_plain_script(self):
        path = self._write_m("x = 1 + 2;\ndisp(x);")
        r = self.analyzer.analyze(path)
        self.assertEqual(r.cores, 1)
        self.assertFalse(r.gpu)

    def test_parpool_explicit(self):
        path = self._write_m("parpool(8)\nparfor i = 1:100\nend")
        r = self.analyzer.analyze(path)
        self.assertEqual(r.cores, 9)  # 8 + 1

    def test_parpool_local(self):
        path = self._write_m("parpool('local', 4)\nparfor i = 1:10\nend")
        r = self.analyzer.analyze(path)
        self.assertEqual(r.cores, 5)  # 4 + 1

    def test_parfor_no_pool(self):
        path = self._write_m("parfor i = 1:100\nx(i) = i^2;\nend")
        r = self.analyzer.analyze(path)
        self.assertEqual(r.cores, 5)  # default 4 + 1

    def test_gpu_detection(self):
        path = self._write_m("A = gpuArray(rand(1000));\nB = A * A;")
        r = self.analyzer.analyze(path)
        self.assertTrue(r.gpu)

    def test_large_matrix_memory(self):
        path = self._write_m("H = zeros(4096, 4096);\nH = H + H';")
        r = self.analyzer.analyze(path)
        # 4096*4096*8 bytes = 128MB, with 1.5x safety = 192MB, plus 2048 base
        self.assertGreater(r.memory_mb, 2048)

    def test_complex_matrix_memory(self):
        path = self._write_m("H = complex(zeros(4096, 4096));\n")
        r = self.analyzer.analyze(path)
        # Complex doubles → 16 bytes each
        self.assertGreater(r.memory_mb, 2200)

    def test_nonexistent_file(self):
        r = self.analyzer.analyze("/nonexistent/path.m")
        self.assertEqual(r.cores, 1)
        self.assertEqual(r.memory_mb, 2048)

    def test_is_matlab_file(self):
        self.assertTrue(MFileAnalyzer.is_matlab_file("test.m"))
        self.assertTrue(MFileAnalyzer.is_matlab_file("/path/to/script.M"))
        self.assertFalse(MFileAnalyzer.is_matlab_file("test.py"))
        self.assertFalse(MFileAnalyzer.is_matlab_file("test.slx"))


if __name__ == "__main__":
    unittest.main()

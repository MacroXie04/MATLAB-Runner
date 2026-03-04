"""Tests for ipc.py Unix domain socket protocol."""

import json
import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

from matlab_runner.ipc import IPCClient, IPCServer


class TestIPC(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.socket_path = os.path.join(self.tmpdir, "test.sock")

    def tearDown(self):
        try:
            os.unlink(self.socket_path)
        except FileNotFoundError:
            pass

    def test_request_response(self):
        """Basic request-response roundtrip."""
        def handler(req):
            if req.get("cmd") == "ping":
                return {"ok": True, "pong": True}
            return {"ok": False}

        server = IPCServer(self.socket_path, handler)
        server.start()

        # Poll in background thread
        stop = threading.Event()
        def poll_loop():
            while not stop.is_set():
                server.poll(timeout=0.05)

        t = threading.Thread(target=poll_loop, daemon=True)
        t.start()

        try:
            client = IPCClient(self.socket_path, timeout=2.0)
            result = client.send_command({"cmd": "ping"})
            self.assertTrue(result.get("ok"))
            self.assertTrue(result.get("pong"))
        finally:
            stop.set()
            t.join(timeout=2)
            server.stop()

    def test_multiple_commands(self):
        """Multiple sequential commands."""
        counter = {"n": 0}
        def handler(req):
            counter["n"] += 1
            return {"ok": True, "count": counter["n"]}

        server = IPCServer(self.socket_path, handler)
        server.start()

        stop = threading.Event()
        def poll_loop():
            while not stop.is_set():
                server.poll(timeout=0.05)

        t = threading.Thread(target=poll_loop, daemon=True)
        t.start()

        try:
            client = IPCClient(self.socket_path, timeout=2.0)
            for i in range(5):
                result = client.send_command({"cmd": "test"})
                self.assertTrue(result.get("ok"))
                self.assertEqual(result.get("count"), i + 1)
        finally:
            stop.set()
            t.join(timeout=2)
            server.stop()

    def test_no_daemon(self):
        """Client handles missing daemon gracefully."""
        client = IPCClient("/nonexistent/path.sock", timeout=1.0)
        result = client.send_command({"cmd": "test"})
        self.assertFalse(result.get("ok"))
        self.assertIn("error", result)

    def test_invalid_json(self):
        """Server handles invalid JSON gracefully."""
        import socket

        def handler(req):
            return {"ok": True}

        server = IPCServer(self.socket_path, handler)
        server.start()

        stop = threading.Event()
        def poll_loop():
            while not stop.is_set():
                server.poll(timeout=0.05)

        t = threading.Thread(target=poll_loop, daemon=True)
        t.start()

        try:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.connect(self.socket_path)
            sock.sendall(b"not json\n")
            time.sleep(0.2)
            data = sock.recv(4096)
            if data:
                response = json.loads(data.decode().strip())
                self.assertFalse(response.get("ok"))
            sock.close()
        finally:
            stop.set()
            t.join(timeout=2)
            server.stop()


if __name__ == "__main__":
    unittest.main()

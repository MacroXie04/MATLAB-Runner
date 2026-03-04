"""Unix domain socket IPC — line-delimited JSON protocol."""

from __future__ import annotations

import json
import logging
import os
import selectors
import socket
from typing import Callable, Optional

log = logging.getLogger(__name__)


class IPCServer:
    """Non-blocking Unix domain socket server for the daemon.

    Protocol: each message is a single JSON line terminated by newline.
    Request-response pattern: one request in, one response out.
    Additionally supports push-based log streaming to subscribed clients.
    """

    def __init__(self, socket_path: str, handler: Callable[[dict], dict]) -> None:
        self.socket_path = socket_path
        self.handler = handler
        self._selector = selectors.DefaultSelector()
        self._server_sock: Optional[socket.socket] = None
        self._clients: dict[socket.socket, bytearray] = {}
        self._log_subscribers: dict[int, list[socket.socket]] = {}  # job_id → sockets

    def start(self) -> None:
        # Clean up stale socket
        if os.path.exists(self.socket_path):
            try:
                # Test if another daemon is listening
                test = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                test.settimeout(1)
                test.connect(self.socket_path)
                test.close()
                raise RuntimeError(f"Another daemon is already listening on {self.socket_path}")
            except (ConnectionRefusedError, OSError):
                os.unlink(self.socket_path)

        self._server_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server_sock.bind(self.socket_path)
        self._server_sock.listen(8)
        self._server_sock.setblocking(False)
        self._selector.register(self._server_sock, selectors.EVENT_READ, data="server")
        log.info("IPC server listening on %s", self.socket_path)

    def poll(self, timeout: float = 0.1) -> None:
        """Non-blocking poll: accept connections, read requests, dispatch."""
        if self._server_sock is None:
            return

        events = self._selector.select(timeout=timeout)
        for key, mask in events:
            if key.data == "server":
                self._accept()
            else:
                self._read_client(key.fileobj)

    def broadcast_log(self, job_id: int, line: str) -> None:
        """Push a log line to all subscribers of a job."""
        subs = self._log_subscribers.get(job_id, [])
        if not subs:
            return
        msg = json.dumps({"log": True, "job_id": job_id, "line": line}) + "\n"
        dead: list[socket.socket] = []
        for sock in subs:
            try:
                sock.sendall(msg.encode())
            except (BrokenPipeError, ConnectionResetError, OSError):
                dead.append(sock)
        for sock in dead:
            subs.remove(sock)
            self._disconnect(sock)

    def stop(self) -> None:
        for sock in list(self._clients):
            self._disconnect(sock)
        if self._server_sock:
            self._selector.unregister(self._server_sock)
            self._server_sock.close()
            self._server_sock = None
        if os.path.exists(self.socket_path):
            os.unlink(self.socket_path)
        self._selector.close()

    def _accept(self) -> None:
        try:
            conn, _ = self._server_sock.accept()
            conn.setblocking(False)
            self._clients[conn] = bytearray()
            self._selector.register(conn, selectors.EVENT_READ, data="client")
        except OSError:
            pass

    def _read_client(self, sock: socket.socket) -> None:
        try:
            data = sock.recv(4096)
        except (ConnectionResetError, OSError):
            self._disconnect(sock)
            return

        if not data:
            self._disconnect(sock)
            return

        buf = self._clients.get(sock)
        if buf is None:
            return
        buf.extend(data)

        # Process complete lines
        while b"\n" in buf:
            line, _, remainder = buf.partition(b"\n")
            self._clients[sock] = bytearray(remainder)
            buf = self._clients[sock]
            self._process_line(sock, line.decode("utf-8", errors="replace"))

    def _process_line(self, sock: socket.socket, line: str) -> None:
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            self._send(sock, {"ok": False, "error": "Invalid JSON"})
            return

        # Handle log subscription
        if request.get("cmd") == "log_subscribe":
            job_id = request.get("job_id")
            if job_id is not None:
                self._log_subscribers.setdefault(job_id, []).append(sock)
                self._send(sock, {"ok": True, "subscribed": job_id})
                return  # Keep connection open for push

        response = self.handler(request)
        self._send(sock, response)

        # Close non-subscriber connections after response
        if request.get("cmd") != "log_subscribe":
            self._disconnect(sock)

    def _send(self, sock: socket.socket, data: dict) -> None:
        try:
            sock.sendall((json.dumps(data) + "\n").encode())
        except (BrokenPipeError, ConnectionResetError, OSError):
            self._disconnect(sock)

    def _disconnect(self, sock: socket.socket) -> None:
        try:
            self._selector.unregister(sock)
        except (KeyError, ValueError):
            pass
        self._clients.pop(sock, None)
        # Remove from all subscriber lists
        for subs in self._log_subscribers.values():
            if sock in subs:
                subs.remove(sock)
        try:
            sock.close()
        except OSError:
            pass


class IPCClient:
    """Client for sending commands to the MATLAB Runner daemon."""

    def __init__(self, socket_path: str, timeout: float = 5.0) -> None:
        self.socket_path = socket_path
        self.timeout = timeout

    def send_command(self, cmd: dict) -> dict:
        """Connect, send command, read response, close."""
        try:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.settimeout(self.timeout)
            sock.connect(self.socket_path)
            sock.sendall((json.dumps(cmd) + "\n").encode())

            # Read response
            buf = b""
            while b"\n" not in buf:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                buf += chunk

            sock.close()

            if buf:
                return json.loads(buf.split(b"\n", 1)[0])
            return {"ok": False, "error": "No response from daemon"}

        except FileNotFoundError:
            return {"ok": False, "error": "Daemon not running (socket not found)"}
        except ConnectionRefusedError:
            return {"ok": False, "error": "Daemon not running (connection refused)"}
        except socket.timeout:
            return {"ok": False, "error": "Daemon not responding (timeout)"}
        except json.JSONDecodeError:
            return {"ok": False, "error": "Invalid response from daemon"}

    def submit(self, path: str, cores: int = 0, mem_mb: int = 0,
               depends_on: list[int] | None = None) -> dict:
        cmd: dict = {"cmd": "submit", "path": os.path.abspath(path)}
        if cores > 0:
            cmd["cores"] = cores
        if mem_mb > 0:
            cmd["mem_mb"] = mem_mb
        if depends_on:
            cmd["depends_on"] = depends_on
        return self.send_command(cmd)

    def status(self) -> dict:
        return self.send_command({"cmd": "status"})

    def cancel(self, job_id: int | None = None) -> dict:
        cmd: dict = {"cmd": "cancel"}
        if job_id is not None:
            cmd["job_id"] = job_id
        return self.send_command(cmd)

    def pause(self, job_id: int | None = None) -> dict:
        cmd: dict = {"cmd": "pause"}
        if job_id is not None:
            cmd["job_id"] = job_id
        return self.send_command(cmd)

    def resume(self, job_id: int | None = None) -> dict:
        cmd: dict = {"cmd": "resume"}
        if job_id is not None:
            cmd["job_id"] = job_id
        return self.send_command(cmd)

    def kill(self, job_id: int | None = None) -> dict:
        cmd: dict = {"cmd": "kill"}
        if job_id is not None:
            cmd["job_id"] = job_id
        return self.send_command(cmd)

    def shutdown(self) -> dict:
        return self.send_command({"cmd": "shutdown"})

    def clear(self) -> dict:
        return self.send_command({"cmd": "clear"})

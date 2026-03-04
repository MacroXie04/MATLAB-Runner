"""CLI entry point for MATLAB Runner.

Usage:
    python3 -m matlab_runner                    # foreground (daemon + TUI)
    python3 -m matlab_runner --daemon           # headless daemon
    python3 -m matlab_runner --attach           # attach TUI to running daemon
    python3 -m matlab_runner submit file.m      # submit a job
    python3 -m matlab_runner status             # show job status
    python3 -m matlab_runner cancel [JOB_ID]    # cancel job(s)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

from .config import ConfigManager
from .daemon import Daemon
from .ipc import IPCClient


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="matlab_runner",
        description="MATLAB Runner — resource-aware job scheduler",
    )

    # Mode flags
    parser.add_argument("--daemon", action="store_true",
                        help="Run daemon in background (no TUI)")
    parser.add_argument("--attach", action="store_true",
                        help="Attach TUI to running daemon")
    parser.add_argument("--plugin-dir", default=None,
                        help="Plugin root directory (auto-detected if omitted)")

    subparsers = parser.add_subparsers(dest="command")

    # Submit
    sub = subparsers.add_parser("submit", help="Submit a job")
    sub.add_argument("path", help="Path to .m or .slx file")
    sub.add_argument("--cores", type=int, default=0, help="Number of CPU cores")
    sub.add_argument("--mem", type=int, default=0, help="Memory in MB")
    sub.add_argument("--depends", type=int, nargs="*",
                     help="Job IDs this depends on")
    sub.add_argument("--then", type=int, nargs="*",
                     help="Alias for --depends")

    # Status
    subparsers.add_parser("status", help="Show job status")

    # Control commands
    for cmd in ("cancel", "pause", "resume", "kill"):
        p = subparsers.add_parser(cmd, help=f"{cmd.title()} a job")
        p.add_argument("job_id", type=int, nargs="?",
                        help="Job ID (omit for all)")

    # Clear
    subparsers.add_parser("clear", help="Clear completed jobs")

    # Shutdown
    subparsers.add_parser("shutdown", help="Shut down the daemon")

    args = parser.parse_args()

    # Find plugin directory
    plugin_dir = args.plugin_dir or _find_plugin_dir()
    config_mgr = ConfigManager(plugin_dir)
    config = config_mgr.load()

    # Subcommand dispatch (client mode)
    if args.command == "submit":
        path = os.path.abspath(args.path)
        if not os.path.exists(path):
            print(f"Error: file not found: {path}", file=sys.stderr)
            return 1

        client = IPCClient(config.socket_path)
        depends = args.depends or args.then
        result = client.submit(path, args.cores, args.mem, depends)
        if result.get("ok"):
            print(f"✓ Queued: {result.get('name')} (id={result.get('job_id')})")
            return 0
        else:
            print(f"✗ {result.get('error', 'Unknown error')}", file=sys.stderr)
            return 1

    elif args.command == "status":
        client = IPCClient(config.socket_path)
        result = client.status()
        if result.get("ok"):
            _print_status(result)
            return 0
        else:
            print(f"✗ {result.get('error', 'Unknown error')}", file=sys.stderr)
            return 1

    elif args.command in ("cancel", "pause", "resume", "kill"):
        client = IPCClient(config.socket_path)
        cmd_dict: dict = {"cmd": args.command}
        if args.job_id is not None:
            cmd_dict["job_id"] = args.job_id
        result = client.send_command(cmd_dict)
        if result.get("ok"):
            print(f"✓ {args.command}: ok")
        else:
            print(f"✗ {result.get('error', 'Unknown error')}", file=sys.stderr)
        return 0 if result.get("ok") else 1

    elif args.command == "clear":
        client = IPCClient(config.socket_path)
        result = client.clear()
        if result.get("ok"):
            print(f"✓ Cleared {result.get('cleared', 0)} jobs")
        return 0

    elif args.command == "shutdown":
        client = IPCClient(config.socket_path)
        result = client.shutdown()
        print("✓ Daemon shutting down" if result.get("ok") else f"✗ {result.get('error')}")
        return 0

    elif args.attach:
        # Attach TUI to running daemon
        if not Daemon.is_daemon_running(plugin_dir):
            print("Error: No daemon running. Start with: python3 -m matlab_runner", file=sys.stderr)
            return 1
        # For now, run foreground mode connecting to existing daemon
        # Full attach mode (TUI-only client) is a Phase 2 feature
        print("Attach mode not yet implemented. Use foreground mode.", file=sys.stderr)
        return 1

    elif args.daemon:
        # Headless daemon mode
        if Daemon.is_daemon_running(plugin_dir):
            print("Daemon is already running.", file=sys.stderr)
            return 1
        daemon = Daemon(config, plugin_dir)
        daemon.run_daemon()
        return 0

    else:
        # Default: foreground mode (daemon + TUI)
        if Daemon.is_daemon_running(plugin_dir):
            print("Daemon is already running. Use --attach to connect.", file=sys.stderr)
            return 1
        daemon = Daemon(config, plugin_dir)
        daemon.run_foreground()
        return 0


def _find_plugin_dir() -> str:
    """Walk up from __file__ to find the plugin root (contains .claude-plugin/)."""
    current = os.path.dirname(os.path.abspath(__file__))
    for _ in range(5):
        if os.path.isdir(os.path.join(current, ".claude-plugin")):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent

    # Fallback: two levels up from scripts/matlab_runner/
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _print_status(result: dict) -> None:
    """Pretty-print status response."""
    jobs = result.get("jobs", [])

    if not jobs:
        print("No jobs.")
        return

    # Status icons (plain text for CLI output)
    icons = {
        "running": "●",
        "paused": "‖",
        "queued": "○",
        "completed": "✓",
        "failed": "✗",
        "cancelled": "⊘",
        "timeout": "⏱",
        "pending": "○",
    }

    print(f"{'':2s} {'ID':>3s}  {'Name':<30s}  {'Status':<10s}  {'Elapsed':>8s}  {'Progress':>8s}")
    print("─" * 70)

    for job in jobs:
        status = job.get("status", "?")
        icon = icons.get(status, "?")
        name = job.get("name", "?")
        elapsed = job.get("elapsed", 0)
        progress = job.get("progress", 0)

        if elapsed < 60:
            elapsed_str = f"{elapsed:.0f}s"
        elif elapsed < 3600:
            m, s = divmod(int(elapsed), 60)
            elapsed_str = f"{m:02d}:{s:02d}"
        else:
            h, r = divmod(int(elapsed), 3600)
            m, s = divmod(r, 60)
            elapsed_str = f"{h}:{m:02d}:{s:02d}"

        progress_str = f"{progress:.0f}%" if progress > 0 else ""

        print(f"{icon:2s} {job.get('job_id', '?'):>3}  {name:<30s}  {status:<10s}  {elapsed_str:>8s}  {progress_str:>8s}")

        # Show result files
        mat_files = job.get("mat_files", [])
        for f in mat_files:
            print(f"         → {f}")

    print()
    print(f"Running: {result.get('running', 0)}  Queued: {result.get('queued', 0)}  "
          f"Done: {result.get('done', 0)}  "
          f"CPU: {result.get('cpu_percent', 0):.0f}%  "
          f"MEM: {result.get('memory_percent', 0):.0f}%")


if __name__ == "__main__":
    sys.exit(main())

#!/bin/bash
# Start the MATLAB Runner daemon if not already running
# If in tmux, opens in a split pane; otherwise starts headless

set -e

PLUGIN_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PID_FILE="$PLUGIN_DIR/.matlab-runner.pid"
SCRIPTS_DIR="$PLUGIN_DIR/scripts"

# Check if daemon is already running
if [ -f "$PID_FILE" ]; then
    PID=$(cat "$PID_FILE" 2>/dev/null)
    if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
        exit 0  # Already running
    fi
    # Stale PID file
    rm -f "$PID_FILE"
fi

# Start daemon
if command -v tmux &>/dev/null && [ -n "$TMUX" ]; then
    # In tmux: split pane with TUI
    tmux split-window -v -l 40% \
        "cd '$SCRIPTS_DIR' && python3 -m matlab_runner"
else
    # Not in tmux: start headless daemon
    cd "$SCRIPTS_DIR"
    python3 -m matlab_runner --daemon &
    disown
fi

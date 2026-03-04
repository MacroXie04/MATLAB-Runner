#!/bin/bash
# PostToolUse hook: detect .m/.slx file writes and submit to daemon
# Reads JSON payload from stdin, checks for MATLAB file writes

set -e

INPUT=$(cat)

# Extract tool name and file path from JSON payload
eval "$(echo "$INPUT" | python3 -c "
import json, sys
d = json.load(sys.stdin)
tool = d.get('tool_name', '')
path = d.get('tool_input', {}).get('file_path', '') or d.get('tool_input', {}).get('path', '')
print(f'TOOL_NAME=\"{tool}\"')
print(f'FILE_PATH=\"{path}\"')
" 2>/dev/null)" || exit 0

# Only process Write/Edit of .m or .slx files
case "$TOOL_NAME" in
    Write|Edit|MultiEdit) ;;
    *) exit 0 ;;
esac

case "$FILE_PATH" in
    *.m|*.slx) ;;
    *) exit 0 ;;
esac

# Find plugin directory
PLUGIN_DIR="$(cd "$(dirname "$0")/.." && pwd)"

# Ensure daemon is running
"$PLUGIN_DIR/scripts/ensure_daemon.sh" 2>/dev/null || true

# Submit to daemon (non-blocking)
cd "$PLUGIN_DIR/scripts"
python3 -m matlab_runner submit "$FILE_PATH" 2>/dev/null &

exit 0

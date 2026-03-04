---
description: Open the MATLAB Runner TUI dashboard
---

Open the MATLAB Runner TUI dashboard in a tmux split pane.

Run:
```bash
"$(find_plugin_dir)/scripts/ensure_daemon.sh"
```

If the daemon is already running and in tmux, attach to it:
```bash
cd "$(find_plugin_dir)/scripts" && python3 -m matlab_runner --attach
```

The TUI shows:
- Job status (running/queued/done) with resource usage
- Live log output from all running MATLAB processes
- System CPU/memory/GPU utilization

Keyboard shortcuts in the TUI:
- `0-9`: Focus on a specific job's output
- `p/r`: Pause/resume a job
- `c/k`: Cancel/kill a job
- `P/R/C`: Pause/resume/cancel all
- `d`: Clear completed jobs
- `q`: Detach (jobs keep running)
- `Q`: Quit and kill all jobs

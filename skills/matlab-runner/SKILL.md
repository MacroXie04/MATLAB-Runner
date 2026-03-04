---
name: matlab-runner
description: "Manages MATLAB job execution with resource-aware scheduling. Use when the user writes .m or .slx files, asks to run MATLAB scripts, check job status, or manage running MATLAB processes."
---

# MATLAB Runner Skill

## When to Use
- User writes or modifies a `.m` or `.slx` file and wants to run it
- User asks about MATLAB job status
- User wants to cancel, pause, or resume MATLAB jobs
- User wants to see MATLAB output, logs, or results
- User asks to configure MATLAB Runner settings

## Commands

### Submit a job
```bash
cd scripts && python3 -m matlab_runner submit /path/to/script.m
cd scripts && python3 -m matlab_runner submit /path/to/model.slx --cores 8 --mem 8192
cd scripts && python3 -m matlab_runner submit /path/to/script.m --depends 1 2
```

### Check status
```bash
cd scripts && python3 -m matlab_runner status
```

### Control jobs
```bash
cd scripts && python3 -m matlab_runner pause 3
cd scripts && python3 -m matlab_runner resume 3
cd scripts && python3 -m matlab_runner cancel 3
cd scripts && python3 -m matlab_runner kill 3
cd scripts && python3 -m matlab_runner clear
```

### Open TUI dashboard
```bash
./scripts/ensure_daemon.sh
```

## Progress Reporting
MATLAB scripts can report progress by printing:
```matlab
fprintf('##PROGRESS:%d##\n', percent);
```
The TUI will display this as a progress bar.

## Result Files
After completion, `.mat` result files created during execution are automatically detected and their paths are reported.

## Resource Detection
The scheduler automatically analyzes `.m` files to detect:
- `parpool(N)` → allocates N+1 cores
- `parfor` → allocates default parallel pool
- `gpuArray` → marks as GPU job
- Large matrix allocations → estimates memory needs

## Configuration
Edit `.matlab-config.json` in the plugin root to configure:
- MATLAB path, default resources, timeouts
- Memory pressure thresholds
- License concurrency caps

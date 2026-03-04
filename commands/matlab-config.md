---
description: View or modify MATLAB Runner configuration
---

View or modify the MATLAB Runner configuration.

The configuration file is at `$(find_plugin_dir)/.matlab-config.json`.

Available settings:
- `matlab_path`: Path to MATLAB binary (default: "matlab")
- `default_cores`: Default CPU cores per job (default: 1)
- `default_memory_mb`: Default memory per job in MB (default: 2048)
- `simulink_cores`: Default cores for Simulink models (default: 4)
- `simulink_memory_mb`: Default memory for Simulink in MB (default: 4096)
- `max_concurrent_jobs`: Max concurrent jobs, 0=auto (default: 0)
- `license_slots`: MATLAB license concurrency cap, 0=unlimited (default: 0)
- `timeout_seconds`: Job timeout in seconds (default: 3600)
- `cpu_reserve`: CPU cores reserved for OS (default: 2)
- `mem_fraction`: Fraction of available memory to use (default: 0.85)
- `cpu_affinity`: Enable CPU core pinning on Linux (default: true)

Based on "$ARGUMENTS", read or modify the appropriate settings in `.matlab-config.json`.

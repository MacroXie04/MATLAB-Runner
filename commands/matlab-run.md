---
description: Submit a MATLAB script or Simulink model for execution
---

Submit the file "$ARGUMENTS" to the MATLAB Runner daemon for execution.

Run this command from the plugin's scripts directory:
```bash
cd "$(find_plugin_dir)/scripts" && python3 -m matlab_runner submit "$ARGUMENTS"
```

If the daemon is not running, start it first:
```bash
"$(find_plugin_dir)/scripts/ensure_daemon.sh"
```

Supported arguments:
- `path/to/script.m` — Run a MATLAB script
- `path/to/model.slx` — Run a Simulink model (auto-generates wrapper)
- `path/to/script.m --cores 8` — Override core allocation
- `path/to/script.m --mem 8192` — Override memory allocation (MB)
- `path/to/script.m --depends 1 2` — Run after jobs 1 and 2 complete

Report the job ID and status back to the user.

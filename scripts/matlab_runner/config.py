"""Configuration loading and management."""

from __future__ import annotations

import dataclasses
import json
import os
from typing import Any


@dataclasses.dataclass
class MatlabConfig:
    matlab_path: str = "matlab"
    default_cores: int = 1
    default_memory_mb: int = 2048
    simulink_cores: int = 4
    simulink_memory_mb: int = 4096
    max_concurrent_jobs: int = 0  # 0 = auto (resource-based)
    license_slots: int = 0  # 0 = unlimited
    timeout_seconds: int = 3600
    auto_run: str = "queue"  # "queue" | "prompt" | "off"

    # Resource limits
    cpu_reserve: int = 2
    mem_fraction: float = 0.85
    mem_pressure_pause: float = 10.0  # pause when free% < this
    mem_pressure_resume: float = 20.0  # resume when free% > this

    # Paths (auto-derived if empty)
    socket_path: str = ""
    history_db: str = ""
    log_dir: str = ""

    # TUI
    log_colors: bool = True
    timestamp_format: str = "%H:%M:%S"
    status_refresh_interval_s: float = 2.0
    tmux_pane_size: str = "40%"

    # Advanced
    cpu_affinity: bool = True
    history_retention_days: int = 30


class ConfigManager:
    """Loads config from .matlab-config.json with env var overrides."""

    ENV_MAP = {
        "MATLAB_PATH": "matlab_path",
        "MATLAB_RUNNER_SOCKET": "socket_path",
        "MATLAB_RUNNER_CORES": ("default_cores", int),
        "MATLAB_RUNNER_MEMORY_MB": ("default_memory_mb", int),
        "MATLAB_RUNNER_TIMEOUT": ("timeout_seconds", int),
    }

    def __init__(self, plugin_dir: str):
        self.plugin_dir = plugin_dir
        self.config_path = os.path.join(plugin_dir, ".matlab-config.json")

    def load(self) -> MatlabConfig:
        config = MatlabConfig()

        # Load from file
        if os.path.exists(self.config_path):
            with open(self.config_path) as f:
                data = json.load(f)
            self._apply_dict(config, data)

        # Apply env var overrides
        self._apply_env(config)

        # Derive auto paths
        if not config.socket_path:
            config.socket_path = os.path.join(self.plugin_dir, ".matlab-runner.sock")
        if not config.history_db:
            config.history_db = os.path.join(self.plugin_dir, ".matlab-history.db")
        if not config.log_dir:
            config.log_dir = os.path.join(self.plugin_dir, ".logs")

        return config

    def save(self, config: MatlabConfig) -> None:
        data = dataclasses.asdict(config)
        # Remove auto-derived paths
        for key in ("socket_path", "history_db", "log_dir"):
            data.pop(key, None)
        with open(self.config_path, "w") as f:
            json.dump(data, f, indent=2)
            f.write("\n")

    def _apply_dict(self, config: MatlabConfig, data: dict[str, Any]) -> None:
        # Flatten nested dicts (e.g. "resource_limits": {"cpu_reserve": 2})
        flat: dict[str, Any] = {}
        for key, val in data.items():
            if isinstance(val, dict):
                flat.update(val)
            else:
                flat[key] = val

        for field in dataclasses.fields(config):
            if field.name in flat:
                setattr(config, field.name, flat[field.name])

    def _apply_env(self, config: MatlabConfig) -> None:
        for env_key, mapping in self.ENV_MAP.items():
            val = os.environ.get(env_key)
            if val is None:
                continue
            if isinstance(mapping, tuple):
                attr, converter = mapping
                setattr(config, attr, converter(val))
            else:
                setattr(config, mapping, val)

"""Filesystem conventions for config and runtime data."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path


def ipc_dir(data_dir: Path) -> Path:
    return Path(data_dir) / "ipc"


def supervisor_socket(data_dir: Path) -> Path:
    return ipc_dir(data_dir) / "supervisor.sock"


def brain_events_socket(data_dir: Path) -> Path:
    return ipc_dir(data_dir) / "brain-events.sock"


def worker_socket(data_dir: Path, source_id: str, instance: int) -> Path:
    ipc = ipc_dir(data_dir)
    name = f"w-{source_id}-{instance}.sock"
    # Unix socket paths are limited (~104 bytes on macOS); fall back to a hash.
    if len(str(ipc / name)) > 100:
        digest = hashlib.sha1(name.encode()).hexdigest()[:12]
        name = f"w-{digest}-{instance}.sock"
    return ipc / name


def resolve_config_dir(value: str | None) -> Path:
    if value:
        return Path(value).expanduser().resolve()
    env = os.environ.get("JARVIS_CONFIG_DIR")
    return Path(env).expanduser().resolve() if env else (Path.cwd() / "config").resolve()


def resolve_data_dir(value: str | None) -> Path:
    if value:
        return Path(value).expanduser().resolve()
    env = os.environ.get("JARVIS_DATA_DIR")
    return Path(env).expanduser().resolve() if env else (Path.cwd() / "data").resolve()

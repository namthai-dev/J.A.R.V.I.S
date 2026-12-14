"""Per-source crawl state (e.g. incremental cursors) on disk."""

from __future__ import annotations

import fcntl
import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any


class StateStore:
    def __init__(self, data_dir: Path) -> None:
        self.root = Path(data_dir) / "state"

    def _path(self, source_id: str) -> Path:
        return self.root / f"{source_id}.json"

    @contextmanager
    def _locked(self, source_id: str) -> Iterator[None]:
        self.root.mkdir(parents=True, exist_ok=True)
        lock_path = self.root / f"{source_id}.lock"
        with lock_path.open("a+") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    def _read(self, source_id: str) -> dict[str, Any]:
        path = self._path(source_id)
        if not path.exists():
            return {"endpoints": {}}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"endpoints": {}}
        if not isinstance(data, dict):
            return {"endpoints": {}}
        data.setdefault("endpoints", {})
        return data

    def get_last_success(self, source_id: str, endpoint_name: str) -> str | None:
        data = self._read(source_id)
        endpoint = data.get("endpoints", {}).get(endpoint_name)
        if isinstance(endpoint, dict):
            value = endpoint.get("last_success_at")
            return value if isinstance(value, str) else None
        return None

    def set_last_success(self, source_id: str, endpoint_name: str, timestamp: str) -> None:
        with self._locked(source_id):
            data = self._read(source_id)
            endpoints = data.setdefault("endpoints", {})
            endpoint = endpoints.get(endpoint_name)
            if not isinstance(endpoint, dict):
                endpoint = {}
                endpoints[endpoint_name] = endpoint
            endpoint["last_success_at"] = timestamp
            path = self._path(source_id)
            temp = path.with_suffix(".json.tmp")
            temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            temp.replace(path)

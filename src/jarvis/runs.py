"""Run records, logs, raw captures, and completed-run index on disk."""

from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jarvis.crawlers.base import RawCapture


class RunNotFoundError(LookupError):
    """Raised when a run id has no stored record."""


class RunStore:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self.runs_root = self.data_dir / "runs"
        self.raw_root = self.data_dir / "raw"

    def new_run_id(self, source_id: str) -> str:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
        return f"{source_id}-{stamp}-{secrets.token_hex(3)}"

    def run_dir(self, run_id: str) -> Path:
        return self.runs_root / run_id

    def log_path(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "run.log"

    def raw_path(self, source_id: str, run_id: str) -> Path:
        return self.raw_root / source_id / f"{run_id}.json"

    def write_run(self, run: dict[str, Any]) -> Path:
        run_dir = self.run_dir(run["run_id"])
        run_dir.mkdir(parents=True, exist_ok=True)
        target = run_dir / "run.json"
        temp = run_dir / "run.json.tmp"
        temp.write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(target)
        return target

    def read_run(self, run_id: str) -> dict[str, Any]:
        path = self.run_dir(run_id) / "run.json"
        if not path.exists():
            raise RunNotFoundError(f"run {run_id!r} not found")
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RunNotFoundError(f"run {run_id!r} is unreadable: {exc}") from exc

    def append_index(self, run: dict[str, Any]) -> None:
        self.runs_root.mkdir(parents=True, exist_ok=True)
        with (self.runs_root / "index.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(run, ensure_ascii=False) + "\n")

    def recent_runs(self, limit: int = 20, source_id: str | None = None) -> list[dict[str, Any]]:
        path = self.runs_root / "index.jsonl"
        if not path.exists():
            return []
        runs: list[dict[str, Any]] = []
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                try:
                    run = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if source_id is not None and run.get("source_id") != source_id:
                    continue
                runs.append(run)
        runs.reverse()
        return runs[:limit]

    def save_raw(self, source_id: str, run_id: str, captures: list[RawCapture]) -> Path:
        path = self.raw_path(source_id, run_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = [capture.to_dict() for capture in captures]
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        return path

    def read_run_logs(self, run_id: str, tail: int = 200) -> str:
        path = self.log_path(run_id)
        if not path.exists():
            return ""
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        return "".join(lines[-tail:])

    def append_event(self, event: dict[str, Any]) -> None:
        self.runs_root.mkdir(parents=True, exist_ok=True)
        with (self.runs_root / "events.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")

    def read_events(self) -> list[dict[str, Any]]:
        path = self.runs_root / "events.jsonl"
        if not path.exists():
            return []
        events: list[dict[str, Any]] = []
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return events

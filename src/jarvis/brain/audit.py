"""Audit trail for brain cycles under data/runs/brain/."""

from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


class BrainAuditor:
    def __init__(self, data_dir: Path) -> None:
        self.root = Path(data_dir) / "runs" / "brain"

    def new_cycle_id(self) -> str:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        return f"{stamp}-{secrets.token_hex(2)}"

    def cycle_dir(self, cycle_id: str) -> Path:
        return self.root / cycle_id

    def audit_path(self, cycle_id: str) -> Path:
        return self.cycle_dir(cycle_id) / "audit.jsonl"

    def log(self, cycle_id: str, event: dict[str, Any]) -> None:
        path = self.audit_path(cycle_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        entry = {"ts": datetime.now(UTC).isoformat(), **event}
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")

    def append_index(self, summary: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        with (self.root / "index.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(summary, ensure_ascii=False, default=str) + "\n")

    def recent_cycles(self, limit: int = 20) -> list[dict[str, Any]]:
        path = self.root / "index.jsonl"
        if not path.exists():
            return []
        cycles: list[dict[str, Any]] = []
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                try:
                    cycles.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        cycles.reverse()
        return cycles[:limit]

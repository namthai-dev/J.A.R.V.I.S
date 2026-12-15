"""Persistent investigation requests bridging the web chat and the brain."""

from __future__ import annotations

import json
import re
import secrets
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REQUEST_ID_RE = re.compile(r"^req-[A-Za-z0-9-]+$")


class InvestigationError(ValueError):
    """Raised when an investigation request cannot be created or updated."""


def _now() -> str:
    return datetime.now(UTC).isoformat()


class InvestigationStore:
    def __init__(self, data_dir: Path) -> None:
        self.root = Path(data_dir) / "requests"

    def new_request_id(self) -> str:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
        return f"req-{stamp}-{secrets.token_hex(3)}"

    def _path(self, request_id: str) -> Path:
        if not REQUEST_ID_RE.fullmatch(request_id):
            raise InvestigationError(f"invalid investigation request id: {request_id!r}")
        return self.root / f"{request_id}.json"

    def _write(self, record: dict[str, Any]) -> None:
        path = self._path(str(record["id"]))
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".json.tmp")
        temp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(path)

    def submit(self, topic: str) -> dict[str, Any]:
        cleaned = str(topic or "").strip()
        if not cleaned:
            raise InvestigationError("topic must not be empty")
        if len(cleaned) > 500:
            raise InvestigationError("topic must be at most 500 characters")
        record: dict[str, Any] = {
            "id": self.new_request_id(),
            "topic": cleaned,
            "status": "queued",
            "created_at": _now(),
            "started_at": None,
            "completed_at": None,
            "cycle_id": None,
            "response": None,
            "error": None,
            "cycle_status": None,
            "warning": None,
            "sources_added": [],
            "sources_updated": [],
        }
        self._write(record)
        return record

    def get(self, request_id: str) -> dict[str, Any] | None:
        try:
            path = self._path(str(request_id))
        except InvestigationError:
            return None
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return data if isinstance(data, dict) else None

    def update(self, request_id: str, **fields: Any) -> dict[str, Any]:
        record = self.get(request_id)
        if record is None:
            raise InvestigationError(f"investigation request not found: {request_id!r}")
        record.update(fields)
        self._write(record)
        return record

    def mark_running(self, request_id: str, cycle_id: str) -> dict[str, Any]:
        return self.update(
            request_id, status="running", started_at=_now(), cycle_id=cycle_id
        )

    def finish(
        self,
        request_id: str,
        *,
        cycle_id: str,
        response: str | None,
        error: str | None,
        cycle_status: str,
        warning: str | None = None,
        sources_added: list[str] | None = None,
        sources_updated: list[str] | None = None,
    ) -> dict[str, Any]:
        failed = cycle_status != "ok"
        if failed and not error:
            error = f"cycle {cycle_status}"
        return self.update(
            request_id,
            status="failed" if failed else "completed",
            completed_at=_now(),
            cycle_id=cycle_id,
            response=response,
            error=error,
            cycle_status=cycle_status,
            warning=warning,
            sources_added=list(sources_added or []),
            sources_updated=list(sources_updated or []),
        )

    def recent(self, limit: int = 20) -> list[dict[str, Any]]:
        if not self.root.exists():
            return []
        paths = sorted(
            self.root.glob("req-*.json"),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        records: list[dict[str, Any]] = []
        for path in paths:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(data, dict):
                records.append(data)
            if len(records) >= limit:
                break
        return records

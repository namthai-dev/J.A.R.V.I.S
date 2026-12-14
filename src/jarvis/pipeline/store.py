"""Filesystem-backed record store (JSONL per source) with dedupe."""

from __future__ import annotations

import fcntl
import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class StoreError(RuntimeError):
    """Raised when stored data cannot be read or written."""


@dataclass
class StoreResult:
    stored: list[dict[str, Any]] = field(default_factory=list)
    duplicates: int = 0

    @property
    def new(self) -> int:
        return len(self.stored)


class FilesystemStore:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self.records_root = self.data_dir / "records"

    def _source_dir(self, source_id: str) -> Path:
        return self.records_root / source_id

    def _records_path(self, source_id: str) -> Path:
        return self._source_dir(source_id) / "records.jsonl"

    def _keys_path(self, source_id: str) -> Path:
        return self._source_dir(source_id) / "keys.jsonl"

    def _lock_path(self, source_id: str) -> Path:
        return self._source_dir(source_id) / ".lock"

    @contextmanager
    def _locked(self, source_id: str) -> Iterator[None]:
        source_dir = self._source_dir(source_id)
        source_dir.mkdir(parents=True, exist_ok=True)
        with self._lock_path(source_id).open("a+") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    def _read_keys(self, source_id: str) -> set[str]:
        path = self._keys_path(source_id)
        if not path.exists():
            return set()
        keys: set[str] = set()
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    try:
                        entry = json.loads(line)
                    except json.JSONDecodeError as exc:
                        raise StoreError(f"corrupt dedupe index {path}: {exc}") from exc
                    if isinstance(entry, str):
                        keys.add(entry)
                    elif isinstance(entry, dict) and "id" in entry:
                        keys.add(entry["id"])
        return keys

    def store(self, records: list[dict[str, Any]]) -> StoreResult:
        """Persist new records, skipping ones whose id was already stored."""
        by_source: dict[str, list[dict[str, Any]]] = {}
        for record in records:
            source_id = record.get("source_id")
            if not source_id or "id" not in record or "data" not in record:
                raise StoreError(f"record missing source_id/id/data: {record!r}")
            by_source.setdefault(source_id, []).append(record)

        result = StoreResult()
        for source_id, source_records in by_source.items():
            with self._locked(source_id):
                known = self._read_keys(source_id)
                new_records: list[dict[str, Any]] = []
                for record in source_records:
                    record_id = record["id"]
                    if record_id in known:
                        result.duplicates += 1
                        continue
                    known.add(record_id)
                    new_records.append(record)
                if not new_records:
                    continue
                try:
                    with self._records_path(source_id).open("a", encoding="utf-8") as records_file:
                        for record in new_records:
                            records_file.write(json.dumps(record, ensure_ascii=False) + "\n")
                    with self._keys_path(source_id).open("a", encoding="utf-8") as keys_file:
                        for record in new_records:
                            keys_file.write(json.dumps(record["id"]) + "\n")
                except OSError as exc:
                    raise StoreError(f"failed to write records for {source_id}: {exc}") from exc
                result.stored.extend(new_records)
        return result

    def read_records(
        self,
        source_id: str,
        *,
        limit: int | None = None,
        search: str | None = None,
        newest_first: bool = False,
    ) -> list[dict[str, Any]]:
        path = self._records_path(source_id)
        if not path.exists():
            return []
        records: list[dict[str, Any]] = []
        with path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise StoreError(
                        f"corrupt record in {path} at line {line_number}: {exc}"
                    ) from exc
                if search:
                    haystack = json.dumps(record.get("data", {}), ensure_ascii=False).lower()
                    if search.lower() not in haystack:
                        continue
                records.append(record)
        if newest_first:
            records.reverse()
        if limit is not None:
            records = records[:limit]
        return records

    def count(self, source_id: str) -> int:
        path = self._records_path(source_id)
        if not path.exists():
            return 0
        with path.open("r", encoding="utf-8") as handle:
            return sum(1 for line in handle if line.strip())

    def counts(self) -> dict[str, int]:
        if not self.records_root.exists():
            return {}
        result: dict[str, int] = {}
        for source_dir in sorted(self.records_root.iterdir()):
            if source_dir.is_dir() and (source_dir / "records.jsonl").exists():
                count = self.count(source_dir.name)
                if count:
                    result[source_dir.name] = count
        return result

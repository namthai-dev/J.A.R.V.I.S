"""Filesystem-backed record store (JSONL per source) with identity upsert and dedupe."""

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
    updated: int = 0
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

    def _read_records_strict(self, source_id: str) -> list[dict[str, Any]]:
        path = self._records_path(source_id)
        if not path.exists():
            return []
        records: list[dict[str, Any]] = []
        with path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError as exc:
                    raise StoreError(
                        f"corrupt record in {path} at line {line_number}: {exc}"
                    ) from exc
        return records

    def store(self, records: list[dict[str, Any]]) -> StoreResult:
        """Insert new records, upsert changed records by identity, skip identical ones."""
        by_source: dict[str, list[dict[str, Any]]] = {}
        for record in records:
            source_id = record.get("source_id")
            if not source_id or "id" not in record or "data" not in record:
                raise StoreError(f"record missing source_id/id/data: {record!r}")
            by_source.setdefault(source_id, []).append(record)

        result = StoreResult()
        for source_id, source_records in by_source.items():
            with self._locked(source_id):
                existing = self._read_records_strict(source_id)
                index_by_id: dict[str, int] = {
                    record["id"]: index
                    for index, record in enumerate(existing)
                    if isinstance(record, dict) and "id" in record
                }
                new_records: list[dict[str, Any]] = []
                changed = False
                for record in source_records:
                    record_id = record["id"]
                    if record_id in index_by_id:
                        index = index_by_id[record_id]
                        if existing[index].get("data") == record.get("data"):
                            result.duplicates += 1
                        else:
                            existing[index] = record
                            result.updated += 1
                            changed = True
                        continue
                    index_by_id[record_id] = len(existing)
                    existing.append(record)
                    new_records.append(record)
                    changed = True

                if changed:
                    path = self._records_path(source_id)
                    temp = path.with_suffix(".jsonl.tmp")
                    try:
                        with temp.open("w", encoding="utf-8") as handle:
                            for record in existing:
                                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                        temp.replace(path)
                    except OSError as exc:
                        raise StoreError(
                            f"failed to write records for {source_id}: {exc}"
                        ) from exc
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
        records = self._read_records_strict(source_id)
        if search:
            needle = search.lower()
            records = [
                record
                for record in records
                if needle in json.dumps(record.get("data", {}), ensure_ascii=False).lower()
            ]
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

"""Query helpers over stored records, sources, runs, and supervisor state."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jarvis.config.loader import ConfigError, load_sources
from jarvis.ipc import IPCError
from jarvis.ipc import request as ipc_request
from jarvis.paths import supervisor_socket
from jarvis.pipeline.store import FilesystemStore
from jarvis.runs import RunStore


def list_sources(config_dir: Path, data_dir: Path) -> list[dict[str, Any]]:
    counts = FilesystemStore(data_dir).counts()
    return [
        {
            "id": source.id,
            "name": source.name,
            "enabled": source.enabled,
            "mode": source.mode,
            "schedule": source.schedule,
            "records": counts.get(source.id, 0),
        }
        for source in load_sources(config_dir)
    ]


def query_records(
    data_dir: Path,
    source_id: str,
    *,
    limit: int = 20,
    search: str | None = None,
    newest_first: bool = True,
) -> list[dict[str, Any]]:
    return FilesystemStore(data_dir).read_records(
        source_id, limit=limit, search=search, newest_first=newest_first
    )


def search_records(
    data_dir: Path, query: str, *, limit: int = 50
) -> list[dict[str, Any]]:
    store = FilesystemStore(data_dir)
    results: list[dict[str, Any]] = []
    for source_id in sorted(store.counts()):
        results.extend(
            store.read_records(source_id, search=query, newest_first=True)
        )
    results.sort(key=lambda record: str(record.get("collected_at") or ""), reverse=True)
    return results[:limit]


def format_record(record: dict[str, Any]) -> str:
    data = record.get("data")
    summary = ""
    if isinstance(data, dict):
        preferred = [
            key for key in ("title", "name", "url", "date", "published_at", "status") if key in data
        ]
        remaining = [key for key in data if key not in preferred]
        keys = (preferred + remaining)[:6]
        parts = [f"{key}={str(data[key])[:80]}" for key in keys]
        summary = " | ".join(parts) if parts else json.dumps(data, ensure_ascii=False)[:200]
    else:
        summary = str(data)[:200]
    return f"{record.get('collected_at', '?')} [{record.get('source_id', '?')}] {summary}"


async def collect_status(config_dir: Path, data_dir: Path) -> dict[str, Any]:
    status: dict[str, Any] = {
        "supervisor": {
            "available": False,
            "workers": [],
            "processes": [],
            "error": None,
        },
        "sources": [],
        "recent_runs": [],
        "record_counts": {},
    }
    socket_path = supervisor_socket(data_dir)
    try:
        status["supervisor"]["workers"] = await ipc_request(
            socket_path, "list_workers", timeout=3.0
        )
        status["supervisor"]["processes"] = await ipc_request(
            socket_path, "list_processes", timeout=3.0
        )
        status["supervisor"]["available"] = True
    except IPCError as exc:
        status["supervisor"]["error"] = str(exc)

    try:
        status["sources"] = list_sources(config_dir, data_dir)
    except ConfigError as exc:
        status["sources_error"] = str(exc)

    status["recent_runs"] = RunStore(data_dir).recent_runs(limit=5)
    status["record_counts"] = FilesystemStore(data_dir).counts()
    return status

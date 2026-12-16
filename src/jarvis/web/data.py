"""Read-only data access helpers for the J.A.R.V.I.S. Streamlit app."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jarvis.assistant.queries import collect_status
from jarvis.brain.audit import BrainAuditor
from jarvis.brain.client import LLMClient
from jarvis.insights import InsightStore, generate_insight_sync, insight_version
from jarvis.investigations import InvestigationStore
from jarvis.ipc import IPCError
from jarvis.ipc import request as ipc_request
from jarvis.paths import brain_events_socket
from jarvis.pipeline.store import FilesystemStore
from jarvis.qa import answer_question_sync
from jarvis.runs import RunStore

SOURCE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def _safe_str(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def run_health(enabled: bool, latest_run: dict[str, Any] | None) -> str:
    if not enabled:
        return "disabled"
    if latest_run is None:
        return "idle"
    if latest_run.get("status") == "failed":
        return "failed"
    found = _int(latest_run.get("records_found"))
    stored = _int(latest_run.get("records_stored"))
    duplicates = _int(latest_run.get("records_duplicates"))
    if found >= 5 and (duplicates / found >= 0.5 or stored == 0):
        return "duplicate-heavy"
    if latest_run.get("status") == "ok":
        return "healthy"
    return "idle"


def build_source_rows(
    sources: list[dict[str, Any]],
    workers: list[dict[str, Any]],
    runs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    latest_by_source: dict[str, dict[str, Any]] = {}
    for run in runs:
        source_id = run.get("source_id")
        if source_id and source_id not in latest_by_source:
            latest_by_source[source_id] = run

    workers_by_source: dict[str, list[dict[str, Any]]] = {}
    for worker in workers:
        source_id = worker.get("source_id")
        if source_id:
            workers_by_source.setdefault(source_id, []).append(worker)

    rows: list[dict[str, Any]] = []
    for source in sources:
        source_id = str(source.get("id") or "")
        source_workers = workers_by_source.get(source_id, [])
        statuses = [str(worker.get("status")) for worker in source_workers]
        if not source_workers:
            worker_status = "no worker"
        elif "running" in statuses:
            worker_status = "running"
        elif "starting" in statuses:
            worker_status = "starting"
        else:
            worker_status = statuses[0]

        latest = latest_by_source.get(source_id)
        found = _int(latest.get("records_found")) if latest else 0
        stored = _int(latest.get("records_stored")) if latest else 0
        duplicates = _int(latest.get("records_duplicates")) if latest else 0
        enabled = bool(source.get("enabled"))
        rows.append(
            {
                "id": source_id,
                "name": source.get("name") or source_id,
                "enabled": enabled,
                "mode": source.get("mode"),
                "schedule": source.get("schedule"),
                "records": _int(source.get("records")),
                "worker_status": worker_status,
                "worker_count": len(source_workers),
                "worker_pids": [worker.get("pid") for worker in source_workers],
                "worker_restarts": sum(_int(worker.get("restarts")) for worker in source_workers),
                "latest_run_id": latest.get("run_id") if latest else None,
                "latest_status": latest.get("status") if latest else None,
                "latest_found": found,
                "latest_stored": stored,
                "latest_updated": _int(latest.get("records_updated")) if latest else 0,
                "latest_duplicates": duplicates,
                "latest_error": latest.get("error") if latest else None,
                "last_run_started_at": latest.get("started_at") if latest else None,
                "last_run_duration": latest.get("duration_seconds") if latest else None,
                "duplicate_rate": round(duplicates / found, 3) if found else None,
                "new_rate": round(stored / found, 3) if found else None,
                "health": run_health(enabled, latest),
            }
        )
    return rows


def get_runs(
    data_dir: Path,
    *,
    limit: int = 200,
    source_id: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    runs = RunStore(Path(data_dir)).recent_runs(limit=5000, source_id=source_id)
    if status:
        runs = [run for run in runs if run.get("status") == status]
    return runs[:limit]


def get_records(
    data_dir: Path,
    source_id: str,
    *,
    search: str | None = None,
    limit: int = 50,
    newest_first: bool = True,
) -> list[dict[str, Any]]:
    return FilesystemStore(Path(data_dir)).read_records(
        source_id, limit=limit, search=search or None, newest_first=newest_first
    )


def flatten_records(
    records: list[dict[str, Any]], *, preview_chars: int = 300
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for record in records:
        row: dict[str, Any] = {
            "collected_at": record.get("collected_at"),
            "source_id": record.get("source_id"),
            "run_id": record.get("run_id"),
            "via": record.get("via"),
        }
        data = record.get("data")
        if isinstance(data, dict):
            for key, value in data.items():
                if isinstance(value, str) and len(value) > preview_chars:
                    value = value[:preview_chars].rstrip() + "…"
                elif isinstance(value, (list, dict)):
                    rendered = json.dumps(value, ensure_ascii=False, default=str)
                    if len(rendered) > preview_chars:
                        rendered = rendered[:preview_chars] + "…"
                    value = rendered
                row[str(key)] = value
        else:
            row["data"] = str(data)[:preview_chars]
        rows.append(row)
    return rows


def get_run_detail(data_dir: Path, run_id: str, *, log_tail: int = 200) -> dict[str, Any]:
    store = RunStore(Path(data_dir))
    run = store.read_run(run_id)
    log = store.read_run_logs(run_id, tail=log_tail)
    raw_summary: list[dict[str, Any]] = []
    raw_preview = ""
    raw_path = run.get("raw_path")
    if isinstance(raw_path, str) and Path(raw_path).exists():
        try:
            raw_data = json.loads(Path(raw_path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raw_data = []
        if isinstance(raw_data, list):
            for capture in raw_data[:30]:
                if not isinstance(capture, dict):
                    continue
                body = capture.get("body")
                raw_summary.append(
                    {
                        "endpoint": capture.get("endpoint"),
                        "request_url": capture.get("request_url"),
                        "method": capture.get("method"),
                        "status_code": capture.get("status_code"),
                        "body_chars": (
                            len(json.dumps(body, ensure_ascii=False, default=str))
                            if body is not None
                            else 0
                        ),
                    }
                )
            raw_preview = json.dumps(raw_data[:1], ensure_ascii=False, indent=2, default=str)[:4000]
    return {
        "run": run,
        "log": log,
        "raw_summary": raw_summary,
        "raw_preview": raw_preview,
    }


def load_brain_cycles(data_dir: Path, *, limit: int = 60) -> dict[str, Any]:
    auditor = BrainAuditor(Path(data_dir))
    all_cycles = auditor.recent_cycles(limit=100000)
    return {
        "cycles": all_cycles[:limit],
        "total": len(all_cycles),
        "ok": sum(1 for cycle in all_cycles if cycle.get("status") == "ok"),
        "skipped": sum(1 for cycle in all_cycles if cycle.get("status") == "skipped"),
        "failed": sum(1 for cycle in all_cycles if cycle.get("status") == "failed"),
        "warnings": sum(1 for cycle in all_cycles if cycle.get("warning")),
        "last_cycle": all_cycles[0] if all_cycles else None,
    }


def get_cycle_detail(data_dir: Path, cycle_id: str, *, max_events: int = 500) -> dict[str, Any]:
    auditor = BrainAuditor(Path(data_dir))
    path = auditor.audit_path(cycle_id)
    events: list[dict[str, Any]] = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
            if len(events) >= max_events:
                break
    return {"events": events, "path": str(path)}


def get_source_yaml(config_dir: Path, source_id: str) -> str | None:
    if not SOURCE_ID_RE.fullmatch(source_id):
        return None
    sources_dir = Path(config_dir) / "sources"
    for suffix in (".yml", ".yaml"):
        path = sources_dir / f"{source_id}{suffix}"
        if path.exists():
            try:
                return path.read_text(encoding="utf-8")
            except OSError:
                return None
    return None


def get_settings_yaml(config_dir: Path) -> str | None:
    path = Path(config_dir) / "jarvis.yml"
    if not path.exists():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def get_logs(
    data_dir: Path, *, names: tuple[str, ...] = ("supervisor", "brain"), tail: int = 80
) -> dict[str, str]:
    logs: dict[str, str] = {}
    for name in names:
        path = Path(data_dir) / "logs" / f"{name}.log"
        if not path.exists():
            logs[name] = ""
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        except OSError:
            logs[name] = ""
            continue
        logs[name] = "".join(lines[-tail:])
    return logs


def load_dashboard(config_dir: Path, data_dir: Path, *, runs_limit: int = 500) -> dict[str, Any]:
    try:
        status = asyncio.run(collect_status(Path(config_dir), Path(data_dir)))
    except Exception as exc:
        status = {
            "supervisor": {
                "available": False,
                "workers": [],
                "processes": [],
                "error": f"{type(exc).__name__}: {exc}",
            },
            "sources": [],
            "sources_error": f"{type(exc).__name__}: {exc}",
            "recent_runs": [],
            "record_counts": {},
        }
    runs = get_runs(data_dir, limit=runs_limit)
    brain = load_brain_cycles(data_dir, limit=60)
    supervisor = status.get("supervisor") or {}
    workers = supervisor.get("workers") or []
    source_rows = build_source_rows(status.get("sources") or [], workers, runs)
    record_counts = status.get("record_counts") or {}
    totals = {
        "records": (
            sum(int(row.get("records") or 0) for row in source_rows)
            or sum(_int(value) for value in record_counts.values())
        ),
        "sources": len(source_rows),
        "enabled_sources": sum(1 for row in source_rows if row.get("enabled")),
        "workers_running": sum(1 for worker in workers if worker.get("status") == "running"),
        "workers_total": len(workers),
        "recent_runs": len(runs),
        "recent_failed": sum(1 for run in runs[:50] if run.get("status") == "failed"),
        "brain_cycles": brain["total"],
        "brain_ok": brain["ok"],
        "brain_warnings": brain["warnings"],
        "generated_at": datetime.now(UTC).isoformat(),
    }
    return {
        "supervisor": supervisor,
        "sources": source_rows,
        "configured_sources": status.get("sources") or [],
        "runs": runs[:100],
        "brain": brain,
        "totals": totals,
        "sources_error": status.get("sources_error"),
        "record_counts": record_counts,
    }


def submit_investigation_request(data_dir: Path, topic: str) -> dict[str, Any]:
    """Persist a new chat investigation request and notify the brain over IPC."""
    store = InvestigationStore(Path(data_dir))
    record = store.submit(topic)
    try:
        response = asyncio.run(
            ipc_request(
                brain_events_socket(Path(data_dir)),
                "investigate",
                {"request_id": record["id"], "topic": record["topic"]},
                timeout=5.0,
            )
        )
    except IPCError as exc:
        return store.update(
            record["id"],
            status="failed",
            completed_at=datetime.now(UTC).isoformat(),
            error=f"Brain is not reachable: {exc}",
        )
    if not isinstance(response, dict) or not response.get("accepted"):
        return store.update(
            record["id"],
            status="failed",
            completed_at=datetime.now(UTC).isoformat(),
            error="Brain did not accept the investigation request",
        )
    return record


def get_investigation_request(
    data_dir: Path, request_id: str
) -> dict[str, Any] | None:
    return InvestigationStore(Path(data_dir)).get(request_id)


def get_recent_investigations(
    data_dir: Path, *, limit: int = 12
) -> list[dict[str, Any]]:
    return InvestigationStore(Path(data_dir)).recent(limit=limit)


def get_latest_insight(data_dir: Path) -> dict[str, Any] | None:
    return InsightStore(Path(data_dir)).latest()


def get_recent_insights(data_dir: Path, *, limit: int = 14) -> list[dict[str, Any]]:
    return InsightStore(Path(data_dir)).recent(limit=limit)


def get_insight_version(
    record: dict[str, Any] | None, language: str = "en"
) -> dict[str, Any] | None:
    return insight_version(record, language)


def generate_daily_insight(
    config_dir: Path,
    data_dir: Path,
    *,
    force: bool = False,
    now: datetime | None = None,
    llm: LLMClient | None = None,
    env: dict[str, str] | None = None,
    language: str = "en",
) -> dict[str, Any]:
    return generate_insight_sync(
        Path(config_dir),
        Path(data_dir),
        force=force,
        now=now,
        llm=llm,
        env=env,
        language=language,
    )


def ask_crawled_data(
    config_dir: Path,
    data_dir: Path,
    question: str,
    *,
    language: str = "en",
    llm: LLMClient | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    return answer_question_sync(
        Path(config_dir),
        Path(data_dir),
        question,
        language=language,
        llm=llm,
        env=env,
    )

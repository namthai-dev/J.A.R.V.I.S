import json
from datetime import UTC, datetime
from pathlib import Path

from jarvis.brain.audit import BrainAuditor
from jarvis.config.loader import save_settings, save_source
from jarvis.config.schemas import JarvisSettings, SourceConfig
from jarvis.pipeline.normalize import make_record
from jarvis.pipeline.store import FilesystemStore
from jarvis.runs import RunStore


def make_source(source_id="news", name="News"):
    return SourceConfig.model_validate(
        {
            "id": source_id,
            "name": name,
            "mode": "api",
            "api": {
                "base_url": "https://api.example.com/v1",
                "endpoints": [
                    {
                        "name": "items",
                        "path": "/items",
                        "extract": {"records_path": "$.items", "fields": {"title": "$.title"}},
                    }
                ],
            },
        }
    )


def build_web_env(base: Path):
    config_dir = base / "config"
    data_dir = base / "data"
    save_settings(config_dir, JarvisSettings())
    save_source(config_dir, make_source("news", "News"))
    save_source(config_dir, make_source("blog", "Blog"))
    store = FilesystemStore(data_dir)
    long_summary = "x" * 400
    store.store(
        [
            make_record(
                source_id="news",
                data={
                    "title": "Alpha Story",
                    "url": "https://example.com/a",
                    "summary": long_summary,
                },
                run_id="run-1",
                collected_at="2026-12-15T10:00:00+00:00",
                via="api",
            ),
            make_record(
                source_id="news",
                data={"title": "Beta Report", "url": "https://example.com/b"},
                run_id="run-1",
                collected_at="2026-12-15T11:00:00+00:00",
                via="api",
            ),
        ]
    )
    run_store = RunStore(data_dir)
    run_store.append_index(
        {
            "run_id": "news-1",
            "source_id": "news",
            "status": "ok",
            "via": "api",
            "started_at": "2026-12-15T10:00:00+00:00",
            "finished_at": "2026-12-15T10:00:01+00:00",
            "duration_seconds": 1.0,
            "records_found": 20,
            "records_stored": 0,
            "records_updated": 2,
            "records_duplicates": 18,
            "error": None,
            "chain_depth": 0,
        }
    )
    run_store.append_index(
        {
            "run_id": "blog-1",
            "source_id": "blog",
            "status": "failed",
            "via": None,
            "started_at": "2026-12-15T10:05:00+00:00",
            "finished_at": "2026-12-15T10:05:02+00:00",
            "duration_seconds": 2.0,
            "records_found": 0,
            "records_stored": 0,
            "records_updated": 0,
            "records_duplicates": 0,
            "error": "boom",
            "chain_depth": 0,
        }
    )
    # details for run inspection
    detail_run = {
        "run_id": "news-1",
        "source_id": "news",
        "status": "ok",
        "started_at": "2026-12-15T10:00:00+00:00",
        "finished_at": "2026-12-15T10:00:01+00:00",
        "records_found": 20,
        "records_stored": 0,
        "records_updated": 2,
        "records_duplicates": 18,
        "error": None,
        "raw_path": str(run_store.raw_path("news", "news-1")),
        "log_path": str(run_store.log_path("news-1")),
    }
    run_store.write_run(detail_run)
    log_path = run_store.log_path("news-1")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(
        "\n".join(f'{{"event":"line-{i}"}}' for i in range(1, 11)) + "\n",
        encoding="utf-8",
    )
    run_store.raw_path("news", "news-1").parent.mkdir(parents=True, exist_ok=True)
    run_store.raw_path("news", "news-1").write_text(
        json.dumps(
            [
                {
                    "endpoint": "items",
                    "request_url": "https://api.example.com/v1/items",
                    "method": "GET",
                    "status_code": 200,
                    "body": {"items": []},
                }
            ]
        ),
        encoding="utf-8",
    )

    auditor = BrainAuditor(data_dir)
    auditor.log(
        "cycle-1",
        {
            "type": "cycle_started",
            "cycle_id": "cycle-1",
            "reason": "timer",
            "chain_depth": 0,
            "events": [],
        },
    )
    auditor.log(
        "cycle-1",
        {
            "type": "tool_call",
            "id": "call_1",
            "name": "list_workers",
            "arguments": {},
            "content": "[]",
        },
    )
    auditor.log(
        "cycle-1",
        {"type": "cycle_finished", "status": "ok", "final_content": "All clear."},
    )
    auditor.append_index(
        {
            "cycle_id": "cycle-1",
            "reason": "timer",
            "status": "ok",
            "chain_depth": 0,
            "iterations": 2,
            "tool_calls": 1,
            "discovery_calls": 0,
            "warning": None,
            "error": None,
            "final_content": "All clear.",
            "audit_path": str(auditor.audit_path("cycle-1")),
        }
    )
    auditor.append_index(
        {
            "cycle_id": "cycle-2",
            "reason": "worker_completed",
            "status": "skipped",
            "chain_depth": 4,
            "iterations": 0,
            "tool_calls": 0,
            "discovery_calls": 0,
            "warning": None,
            "error": None,
            "final_content": "",
            "audit_path": str(auditor.audit_path("cycle-2")),
        }
    )

    logs_dir = data_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    (logs_dir / "supervisor.log").write_text('{"event":"supervisor_started"}\n', encoding="utf-8")
    (logs_dir / "brain.log").write_text('{"event":"brain_started"}\n', encoding="utf-8")
    return config_dir, data_dir


def test_build_source_rows_merges_workers_and_latest_runs():
    from jarvis.web.data import build_source_rows

    sources = [
        {
            "id": "news",
            "name": "News",
            "enabled": True,
            "mode": "api",
            "schedule": "0 * * * *",
            "records": 2,
        },
        {
            "id": "blog",
            "name": "Blog",
            "enabled": True,
            "mode": "api",
            "schedule": "",
            "records": 0,
        },
        {"id": "old", "name": "Old", "enabled": False, "mode": "api", "schedule": "", "records": 0},
    ]
    workers = [
        {"source_id": "news", "instance": 0, "status": "running", "pid": 10, "restarts": 1},
        {"source_id": "blog", "instance": 0, "status": "starting", "pid": 11, "restarts": 0},
    ]
    runs = [
        {
            "source_id": "news",
            "run_id": "r2",
            "status": "ok",
            "records_found": 20,
            "records_stored": 0,
            "records_updated": 2,
            "records_duplicates": 18,
            "started_at": "2026-12-15T10:00:00+00:00",
            "duration_seconds": 1.0,
            "error": None,
        },
        {
            "source_id": "blog",
            "run_id": "b1",
            "status": "failed",
            "records_found": 0,
            "records_stored": 0,
            "records_updated": 0,
            "records_duplicates": 0,
            "error": "boom",
        },
    ]
    rows = {row["id"]: row for row in build_source_rows(sources, workers, runs)}
    news = rows["news"]
    assert news["worker_status"] == "running"
    assert news["worker_pids"] == [10]
    assert news["worker_restarts"] == 1
    assert news["latest_run_id"] == "r2"
    assert news["latest_stored"] == 0
    assert news["duplicate_rate"] == 0.9
    assert news["health"] == "duplicate-heavy"
    assert rows["blog"]["health"] == "failed"
    assert rows["blog"]["worker_status"] == "starting"
    assert rows["old"]["health"] == "disabled"
    assert rows["old"]["worker_status"] == "no worker"


def test_load_dashboard_without_supervisor(tmp_path: Path):
    from jarvis.web.data import load_dashboard

    config_dir, data_dir = build_web_env(tmp_path)
    dashboard = load_dashboard(config_dir, data_dir)
    assert dashboard["supervisor"]["available"] is False
    rows = {row["id"]: row for row in dashboard["sources"]}
    assert rows["news"]["records"] == 2
    assert rows["news"]["worker_status"] == "no worker"
    assert rows["news"]["latest_run_id"] == "news-1"
    assert rows["blog"]["health"] == "failed"
    assert dashboard["totals"]["records"] == 2
    assert dashboard["totals"]["sources"] == 2
    assert dashboard["totals"]["workers_total"] == 0
    assert dashboard["brain"]["total"] == 2
    assert dashboard["brain"]["ok"] == 1
    assert dashboard["brain"]["skipped"] == 1


def test_get_runs_filters_and_limit(tmp_path: Path):
    from jarvis.web.data import get_runs

    _, data_dir = build_web_env(tmp_path)
    runs = get_runs(data_dir, limit=10)
    assert [r["run_id"] for r in runs] == ["blog-1", "news-1"]
    assert [r["run_id"] for r in get_runs(data_dir, source_id="news")] == ["news-1"]
    assert [r["run_id"] for r in get_runs(data_dir, status="failed")] == ["blog-1"]
    assert len(get_runs(data_dir, limit=1)) == 1


def test_get_records_and_flatten_records(tmp_path: Path):
    from jarvis.web.data import flatten_records, get_records

    _, data_dir = build_web_env(tmp_path)
    records = get_records(data_dir, "news", limit=1, newest_first=True)
    assert [r["data"]["title"] for r in records] == ["Beta Report"]
    assert get_records(data_dir, "news", search="alpha")[0]["data"]["title"] == "Alpha Story"

    all_records = get_records(data_dir, "news", newest_first=False)
    flattened = flatten_records(all_records, preview_chars=20)
    assert flattened[0]["collected_at"] == "2026-12-15T10:00:00+00:00"
    assert flattened[0]["title"] == "Alpha Story"
    assert flattened[0]["summary"].endswith("…")
    assert len(flattened[0]["summary"]) == 21
    assert set(flattened[0]) >= {"collected_at", "source_id", "run_id", "via", "title", "url"}
    # input not mutated
    assert len(all_records[0]["data"]["summary"]) == 400
    assert "summary" not in flattened[1]


def test_get_run_detail(tmp_path: Path):
    from jarvis.web.data import get_run_detail

    _, data_dir = build_web_env(tmp_path)
    detail = get_run_detail(data_dir, "news-1", log_tail=3)
    assert detail["run"]["run_id"] == "news-1"
    assert '"line-8"' in detail["log"]
    assert '"line-10"' in detail["log"]
    assert '"line-7"' not in detail["log"]
    assert detail["raw_summary"] == [
        {
            "endpoint": "items",
            "request_url": "https://api.example.com/v1/items",
            "method": "GET",
            "status_code": 200,
            "body_chars": 13,
        }
    ]
    assert '"items"' in detail["raw_preview"]


def test_brain_cycles_and_cycle_detail(tmp_path: Path):
    from jarvis.web.data import get_cycle_detail, load_brain_cycles

    _, data_dir = build_web_env(tmp_path)
    brain = load_brain_cycles(data_dir, limit=1)
    assert brain["total"] == 2
    assert brain["ok"] == 1
    assert brain["skipped"] == 1
    assert brain["warnings"] == 0
    assert [c["cycle_id"] for c in brain["cycles"]] == ["cycle-2"]

    detail = get_cycle_detail(data_dir, "cycle-1")
    event_types = [event["type"] for event in detail["events"]]
    assert event_types == ["cycle_started", "tool_call", "cycle_finished"]
    assert detail["events"][1]["name"] == "list_workers"
    assert detail["path"].endswith("cycle-1/audit.jsonl")


def test_source_yaml_and_logs(tmp_path: Path):
    from jarvis.web.data import get_logs, get_settings_yaml, get_source_yaml

    config_dir, data_dir = build_web_env(tmp_path)
    source_yaml = get_source_yaml(config_dir, "news")
    assert "id: news" in source_yaml
    assert get_source_yaml(config_dir, "missing") is None
    assert get_source_yaml(config_dir, "../jarvis") is None
    assert "brain:" in get_settings_yaml(config_dir)
    logs = get_logs(data_dir)
    assert "supervisor_started" in logs["supervisor"]
    assert "brain_started" in logs["brain"]


def test_daily_insight_helpers(tmp_path: Path):
    from jarvis.brain.client import ChatResponse
    from jarvis.web.data import (
        generate_daily_insight,
        get_latest_insight,
        get_recent_insights,
    )

    config_dir, data_dir = build_web_env(tmp_path)
    assert get_latest_insight(data_dir) is None
    assert get_recent_insights(data_dir) == []

    class FakeLLM:
        last_model_used = "fake-model"

        async def chat(self, messages, tools=None, *, session_id=None):
            return ChatResponse(content="### News digest\n\n- Alpha Story", tool_calls=[])

    record = generate_daily_insight(
        config_dir,
        data_dir,
        now=datetime(2026, 12, 15, 12, 0, tzinfo=UTC),
        llm=FakeLLM(),
    )
    assert record["date"] == "2026-12-15"
    assert record["headline"] == "News digest"
    assert get_latest_insight(data_dir) == record
    assert get_recent_insights(data_dir, limit=5) == [record]


def test_submit_investigation_request_marks_failed_when_brain_unavailable(tmp_path: Path):
    from jarvis.web.data import (
        get_investigation_request,
        get_recent_investigations,
        submit_investigation_request,
    )

    _, data_dir = build_web_env(tmp_path)
    record = submit_investigation_request(data_dir, "Vietnamese startup funding")
    assert record["status"] == "failed"
    assert "brain" in (record["error"] or "").lower()
    assert record["topic"] == "Vietnamese startup funding"
    fetched = get_investigation_request(data_dir, record["id"])
    assert fetched == record
    recent = get_recent_investigations(data_dir, limit=5)
    assert recent and recent[0]["id"] == record["id"]

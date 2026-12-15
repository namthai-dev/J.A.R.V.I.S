from pathlib import Path

import pytest

from jarvis.investigations import InvestigationError, InvestigationStore


def test_submit_get_update_roundtrip(tmp_path: Path):
    store = InvestigationStore(tmp_path)
    record = store.submit("Vietnam robotics startups")
    assert record["id"].startswith("req-")
    assert record["status"] == "queued"
    assert record["topic"] == "Vietnam robotics startups"
    assert record["sources_added"] == []
    assert InvestigationStore(tmp_path).get(record["id"]) == record

    store.mark_running(record["id"], "cycle-1")
    running = store.get(record["id"])
    assert running["status"] == "running"
    assert running["cycle_id"] == "cycle-1"
    assert running["started_at"] is not None

    completed = store.finish(
        record["id"],
        cycle_id="cycle-1",
        response="Added a source.",
        error=None,
        cycle_status="ok",
        warning=None,
        sources_added=["vn_funding"],
        sources_updated=["hn_frontpage"],
    )
    assert completed["status"] == "completed"
    assert completed["response"] == "Added a source."
    assert completed["sources_added"] == ["vn_funding"]
    assert completed["completed_at"] is not None
    assert store.get(record["id"])["status"] == "completed"


def test_failed_cycle_marks_request_failed(tmp_path: Path):
    store = InvestigationStore(tmp_path)
    record = store.submit("topic")
    store.mark_running(record["id"], "cycle-1")
    failed = store.finish(
        record["id"],
        cycle_id="cycle-1",
        response=None,
        error="llm down",
        cycle_status="failed",
    )
    assert failed["status"] == "failed"
    assert failed["error"] == "llm down"

    skipped = store.submit("topic 2")
    result = store.finish(
        skipped["id"],
        cycle_id="cycle-2",
        response=None,
        error=None,
        cycle_status="skipped",
    )
    assert result["status"] == "failed"
    assert "skipped" in result["error"]


def test_validation_and_missing_records(tmp_path: Path):
    store = InvestigationStore(tmp_path)
    with pytest.raises(InvestigationError, match="empty"):
        store.submit("   ")
    with pytest.raises(InvestigationError, match="500"):
        store.submit("x" * 501)
    with pytest.raises(InvestigationError, match="not found"):
        store.update("req-missing", status="failed")
    assert store.get("req-missing") is None
    assert store.get("../etc/passwd") is None


def test_recent_returns_newest_first(tmp_path: Path):
    store = InvestigationStore(tmp_path)
    first = store.submit("first topic")
    second = store.submit("second topic")
    # ensure distinct mtimes for deterministic sort
    import os
    import time

    first_path = store.root / f"{first['id']}.json"
    second_path = store.root / f"{second['id']}.json"
    os.utime(first_path, (time.time() - 10, time.time() - 10))
    os.utime(second_path, (time.time(), time.time()))
    recent = store.recent(limit=5)
    assert [item["id"] for item in recent] == [second["id"], first["id"]]
    assert len(store.recent(limit=1)) == 1

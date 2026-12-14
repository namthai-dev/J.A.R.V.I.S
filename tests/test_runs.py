from pathlib import Path

import pytest

from jarvis.crawlers.base import RawCapture
from jarvis.runs import RunNotFoundError, RunStore


def sample_run(run_id="example_news-20261214T120000-abcdef", status="ok"):
    return {
        "run_id": run_id,
        "source_id": "example_news",
        "instance": 0,
        "mode": "api",
        "via": "api",
        "status": status,
        "started_at": "2026-12-14T12:00:00+00:00",
        "finished_at": "2026-12-14T12:00:01+00:00",
        "duration_seconds": 1.0,
        "records_found": 2,
        "records_stored": 2,
        "records_duplicates": 0,
        "error": None,
        "fallback_reason": None,
        "chain_depth": 0,
        "raw_path": None,
        "log_path": None,
    }


class TestRunStore:
    def test_new_run_id_starts_with_source_id(self):
        store = RunStore(Path("/tmp/whatever"))
        run_id = store.new_run_id("example_news")
        assert run_id.startswith("example_news-")
        assert store.new_run_id("example_news") != run_id

    def test_write_and_read_run_roundtrip(self, tmp_path: Path):
        store = RunStore(tmp_path)
        run = sample_run()
        path = store.write_run(run)
        assert path == tmp_path / "runs" / run["run_id"] / "run.json"
        assert store.read_run(run["run_id"]) == run

    def test_read_missing_run_raises(self, tmp_path: Path):
        store = RunStore(tmp_path)
        with pytest.raises(RunNotFoundError, match="does-not-exist"):
            store.read_run("does-not-exist")

    def test_append_index_and_recent_runs(self, tmp_path: Path):
        store = RunStore(tmp_path)
        first = sample_run(run_id="a-1")
        second = sample_run(run_id="b-2", status="failed")
        store.append_index(first)
        store.append_index(second)
        assert store.recent_runs() == [second, first]
        assert store.recent_runs(limit=1) == [second]
        assert store.recent_runs(source_id="other") == []
        assert store.recent_runs(source_id="example_news") == [second, first]

    def test_save_raw_capture(self, tmp_path: Path):
        store = RunStore(tmp_path)
        capture = RawCapture(
            endpoint="articles",
            request_url="https://api.example.com/v1/articles",
            method="GET",
            status_code=200,
            body={"items": []},
        )
        path = store.save_raw("example_news", "run-1", [capture])
        assert path == tmp_path / "raw" / "example_news" / "run-1.json"
        content = path.read_text()
        assert '"articles"' in content
        assert '"status_code": 200' in content

    def test_read_run_logs_returns_tail(self, tmp_path: Path):
        store = RunStore(tmp_path)
        log_path = store.log_path("run-1")
        log_path.parent.mkdir(parents=True)
        log_path.write_text("line1\nline2\nline3\n")
        assert store.read_run_logs("run-1", tail=2) == "line2\nline3\n"
        assert store.read_run_logs("missing") == ""

    def test_append_and_read_events(self, tmp_path: Path):
        store = RunStore(tmp_path)
        store.append_event({"type": "worker_completed", "run_id": "r1"})
        store.append_event({"type": "worker_completed", "run_id": "r2"})
        events = store.read_events()
        assert [e["run_id"] for e in events] == ["r1", "r2"]

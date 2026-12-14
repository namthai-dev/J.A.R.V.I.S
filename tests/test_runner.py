import json
from pathlib import Path

import httpx
import respx

from jarvis.config.schemas import JarvisSettings, SourceConfig
from jarvis.crawlers.base import CrawlResult, RawCapture
from jarvis.pipeline.store import FilesystemStore
from jarvis.runs import RunStore
from jarvis.worker_runtime import CrawlRunner


def api_source(**overrides) -> SourceConfig:
    data = {
        "id": "example_news",
        "name": "Example News",
        "mode": "api",
        "api": {
            "base_url": "https://api.example.com/v1",
            "max_retries": 0,
            "endpoints": [
                {
                    "name": "articles",
                    "path": "/articles",
                    "auth": {"type": "bearer", "token_env": "EXAMPLE_API_TOKEN"},
                    "extract": {
                        "records_path": "$.data.items",
                        "fields": {"title": "$.title", "url": "$.url"},
                    },
                }
            ],
        },
    }
    data.update(overrides)
    return SourceConfig.model_validate(data)


def browser_source_data() -> dict:
    return {
        "start_url": "https://portal.example.com/reports",
        "goal": "Extract rows.",
        "output_schema": {
            "type": "array",
            "items": {"type": "object", "properties": {"title": {"type": "string"}}},
        },
    }


class FakeBrowser:
    def __init__(self, records, error=None):
        self.records = records
        self.error = error
        self.calls = 0

    async def crawl(self):
        self.calls += 1
        if self.error:
            raise self.error
        return CrawlResult(
            records=list(self.records),
            raw=[
                RawCapture(
                    endpoint="browser",
                    request_url="https://portal.example.com/reports",
                    method="GET",
                    status_code=None,
                    body=self.records,
                    steps=[{"tool": "browser_goto"}],
                )
            ],
            via="browser",
        )


class TestCrawlRunner:
    @respx.mock
    async def test_successful_api_run_stores_records_and_metadata(self, tmp_path: Path):
        respx.get("https://api.example.com/v1/articles").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": {
                        "items": [
                            {"title": "One", "url": "https://example.com/1"},
                            {"title": "Two", "url": "https://example.com/2"},
                        ]
                    }
                },
            )
        )
        events = []

        def on_complete(summary):
            events.append(summary)

        runner = CrawlRunner(
            data_dir=tmp_path,
            settings=JarvisSettings(),
            env={"EXAMPLE_API_TOKEN": "tok"},
            on_run_complete=on_complete,
        )
        summary = await runner.run(api_source(), instance=0)

        assert summary["status"] == "ok"
        assert summary["via"] == "api"
        assert summary["records_found"] == 2
        assert summary["records_stored"] == 2
        assert summary["records_duplicates"] == 0
        assert summary["error"] is None
        assert summary["finished_at"] is not None
        assert summary["duration_seconds"] >= 0
        assert events == [summary]

        run_store = RunStore(tmp_path)
        assert run_store.read_run(summary["run_id"]) == summary
        assert run_store.recent_runs() == [summary]
        assert Path(summary["raw_path"]).exists()
        assert "articles" in Path(summary["raw_path"]).read_text()
        log_text = Path(summary["log_path"]).read_text()
        assert "run_started" in log_text
        assert "run_completed" in log_text

        records = FilesystemStore(tmp_path).read_records("example_news")
        assert [r["data"]["title"] for r in records] == ["One", "Two"]
        assert all(r["run_id"] == summary["run_id"] for r in records)
        assert all(r["via"] == "api" for r in records)

    @respx.mock
    async def test_second_run_dedupes_records(self, tmp_path: Path):
        respx.get("https://api.example.com/v1/articles").mock(
            return_value=httpx.Response(200, json={"data": {"items": [{"title": "One"}]}})
        )
        runner = CrawlRunner(
            data_dir=tmp_path,
            settings=JarvisSettings(),
            env={"EXAMPLE_API_TOKEN": "tok"},
        )
        first = await runner.run(api_source())
        second = await runner.run(api_source())
        assert first["records_stored"] == 1
        assert second["records_stored"] == 0
        assert second["records_duplicates"] == 1

    @respx.mock
    async def test_failed_api_run_records_error(self, tmp_path: Path):
        respx.get("https://api.example.com/v1/articles").mock(
            return_value=httpx.Response(404)
        )
        runner = CrawlRunner(
            data_dir=tmp_path,
            settings=JarvisSettings(),
            env={"EXAMPLE_API_TOKEN": "tok"},
        )
        summary = await runner.run(api_source())
        assert summary["status"] == "failed"
        assert "404" in summary["error"]
        assert summary["records_stored"] == 0
        assert RunStore(tmp_path).read_run(summary["run_id"])["status"] == "failed"

    @respx.mock
    async def test_auto_mode_falls_back_to_browser_on_api_error(self, tmp_path: Path):
        respx.get("https://api.example.com/v1/articles").mock(
            return_value=httpx.Response(404)
        )
        browser = FakeBrowser(records=[{"title": "From Browser"}])
        source = api_source(
            mode="auto", browser=browser_source_data()
        )
        runner = CrawlRunner(
            data_dir=tmp_path,
            settings=JarvisSettings(),
            env={"EXAMPLE_API_TOKEN": "tok"},
            browser_factory=lambda src: browser,
        )
        summary = await runner.run(source)
        assert browser.calls == 1
        assert summary["status"] == "ok"
        assert summary["via"] == "browser"
        assert "api failed" in summary["fallback_reason"]
        assert summary["records_stored"] == 1
        records = FilesystemStore(tmp_path).read_records("example_news")
        assert records[0]["via"] == "browser"
        run_log = Path(summary["log_path"]).read_text()
        assert "fallback" in run_log

    @respx.mock
    async def test_auto_mode_falls_back_to_browser_on_zero_records(self, tmp_path: Path):
        respx.get("https://api.example.com/v1/articles").mock(
            return_value=httpx.Response(200, json={"data": {"items": []}})
        )
        browser = FakeBrowser(records=[{"title": "Fallback"}])
        source = api_source(mode="auto", browser=browser_source_data())
        runner = CrawlRunner(
            data_dir=tmp_path,
            settings=JarvisSettings(),
            env={"EXAMPLE_API_TOKEN": "tok"},
            browser_factory=lambda src: browser,
        )
        summary = await runner.run(source)
        assert browser.calls == 1
        assert summary["via"] == "browser"
        assert "zero records" in summary["fallback_reason"]
        raw = json.loads(Path(summary["raw_path"]).read_text())
        endpoints = [capture["endpoint"] for capture in raw]
        assert "articles" in endpoints
        assert "browser" in endpoints

    @respx.mock
    async def test_auto_mode_uses_api_when_api_succeeds(self, tmp_path: Path):
        respx.get("https://api.example.com/v1/articles").mock(
            return_value=httpx.Response(200, json={"data": {"items": [{"title": "API"}]}})
        )
        browser = FakeBrowser(records=[{"title": "Should not run"}])
        source = api_source(mode="auto", browser=browser_source_data())
        runner = CrawlRunner(
            data_dir=tmp_path,
            settings=JarvisSettings(),
            env={"EXAMPLE_API_TOKEN": "tok"},
            browser_factory=lambda src: browser,
        )
        summary = await runner.run(source)
        assert browser.calls == 0
        assert summary["via"] == "api"
        assert summary["fallback_reason"] is None

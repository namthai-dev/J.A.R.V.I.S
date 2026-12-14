import asyncio
import json
from pathlib import Path

from jarvis.assistant.queries import (
    list_sources,
    query_records,
    search_records,
)
from jarvis.cli import main
from jarvis.config.loader import save_settings, save_source
from jarvis.config.schemas import JarvisSettings, SourceConfig
from jarvis.ipc import IPCServer
from jarvis.paths import supervisor_socket
from jarvis.pipeline.normalize import make_record
from jarvis.pipeline.store import FilesystemStore
from jarvis.runs import RunStore


def source_config(source_id="news", name="News", mode="api"):
    data = {
        "id": source_id,
        "name": name,
        "mode": mode,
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
    return SourceConfig.model_validate(data)


def build_env(base: Path):
    config_dir = base / "config"
    data_dir = base / "data"
    save_settings(config_dir, JarvisSettings())
    save_source(config_dir, source_config("news", "News"))
    save_source(config_dir, source_config("blog", "Blog"))
    store = FilesystemStore(data_dir)
    store.store(
        [
            make_record(
                source_id="news",
                data={"title": "Alpha Story", "url": "https://example.com/a"},
                run_id="r1",
                collected_at="2026-12-14T10:00:00+00:00",
                via="api",
            ),
            make_record(
                source_id="news",
                data={"title": "Beta Report", "url": "https://example.com/b"},
                run_id="r1",
                collected_at="2026-12-14T11:00:00+00:00",
                via="api",
            ),
            make_record(
                source_id="blog",
                data={"title": "Gamma Report", "url": "https://example.com/g"},
                run_id="r2",
                collected_at="2026-12-14T12:00:00+00:00",
                via="api",
            ),
        ]
    )
    run_store = RunStore(data_dir)
    run_store.append_index(
        {
            "run_id": "news-20261214T100000-abc123",
            "source_id": "news",
            "instance": 0,
            "mode": "api",
            "via": "api",
            "status": "ok",
            "started_at": "2026-12-14T10:00:00+00:00",
            "finished_at": "2026-12-14T10:00:01+00:00",
            "duration_seconds": 1.0,
            "records_found": 2,
            "records_stored": 2,
            "records_duplicates": 0,
            "error": None,
            "fallback_reason": None,
            "chain_depth": 0,
        }
    )
    return config_dir, data_dir


class TestQueries:
    def test_list_sources(self, tmp_path: Path):
        config_dir, data_dir = build_env(tmp_path)
        sources = list_sources(config_dir, data_dir)
        by_id = {s["id"]: s for s in sources}
        assert set(by_id) == {"news", "blog"}
        assert by_id["news"]["records"] == 2
        assert by_id["blog"]["records"] == 1
        assert by_id["news"]["mode"] == "api"
        assert by_id["news"]["enabled"] is True

    def test_query_records(self, tmp_path: Path):
        _, data_dir = build_env(tmp_path)
        newest = query_records(data_dir, "news", limit=1, newest_first=True)
        assert [r["data"]["title"] for r in newest] == ["Beta Report"]
        filtered = query_records(data_dir, "news", search="alpha")
        assert [r["data"]["title"] for r in filtered] == ["Alpha Story"]

    def test_search_records_across_sources_newest_first(self, tmp_path: Path):
        _, data_dir = build_env(tmp_path)
        results = search_records(data_dir, "report")
        assert [r["data"]["title"] for r in results] == ["Gamma Report", "Beta Report"]
        assert len(search_records(data_dir, "report", limit=1)) == 1


class TestDataCli:
    def test_data_sources_human_and_json(self, tmp_path: Path, capsys):
        config_dir, data_dir = build_env(tmp_path)
        assert main(
            [
                "data",
                "sources",
                "--config-dir",
                str(config_dir),
                "--data-dir",
                str(data_dir),
            ]
        ) == 0
        out = capsys.readouterr().out
        assert "news" in out
        assert "records=2" in out

        assert main(
            [
                "data",
                "sources",
                "--json",
                "--config-dir",
                str(config_dir),
                "--data-dir",
                str(data_dir),
            ]
        ) == 0
        data = json.loads(capsys.readouterr().out)
        assert {item["id"] for item in data} == {"news", "blog"}

    def test_data_records_human_and_json(self, tmp_path: Path, capsys):
        config_dir, data_dir = build_env(tmp_path)
        assert main(
            [
                "data",
                "records",
                "news",
                "--limit",
                "1",
                "--newest-first",
                "--config-dir",
                str(config_dir),
                "--data-dir",
                str(data_dir),
            ]
        ) == 0
        out = capsys.readouterr().out
        assert "Beta Report" in out
        assert "Alpha Story" not in out

        assert main(
            [
                "data",
                "records",
                "news",
                "--search",
                "alpha",
                "--json",
                "--config-dir",
                str(config_dir),
                "--data-dir",
                str(data_dir),
            ]
        ) == 0
        records = json.loads(capsys.readouterr().out)
        assert len(records) == 1
        assert records[0]["data"]["title"] == "Alpha Story"

    def test_data_search_across_sources(self, tmp_path: Path, capsys):
        config_dir, data_dir = build_env(tmp_path)
        assert main(
            [
                "data",
                "search",
                "report",
                "--json",
                "--config-dir",
                str(config_dir),
                "--data-dir",
                str(data_dir),
            ]
        ) == 0
        results = json.loads(capsys.readouterr().out)
        assert [r["data"]["title"] for r in results] == ["Gamma Report", "Beta Report"]

        assert main(
            [
                "data",
                "search",
                "nothing-matches",
                "--config-dir",
                str(config_dir),
                "--data-dir",
                str(data_dir),
            ]
        ) == 0
        assert "No matching records" in capsys.readouterr().out


class TestValidateCli:
    def test_validate_valid_config(self, tmp_path: Path, capsys):
        config_dir, _ = build_env(tmp_path)
        code = main(["validate", "--config-dir", str(config_dir)])
        assert code == 0
        out = capsys.readouterr().out
        assert "OK" in out
        assert "news" in out

    def test_validate_reports_invalid_source(self, tmp_path: Path, capsys):
        config_dir, _ = build_env(tmp_path)
        (config_dir / "sources" / "broken.yml").write_text("id: broken\nname: x\nmode: api\n")
        code = main(["validate", "--config-dir", str(config_dir)])
        assert code == 1
        err = capsys.readouterr().err
        assert "broken.yml" in err or "api" in err


class TestStatusAndTriggerCli:
    async def test_status_with_running_supervisor(self, short_tmp_path: Path, capsys):
        config_dir, data_dir = build_env(short_tmp_path)
        calls = []

        async def handler(action, params):
            calls.append((action, params))
            if action == "list_workers":
                return [
                    {
                        "source_id": "news",
                        "instance": 0,
                        "pid": 4321,
                        "status": "running",
                        "restarts": 0,
                    }
                ]
            if action == "list_processes":
                return [{"pid": 4000, "type": "supervisor"}, {"pid": 4321, "type": "worker"}]
            return {}

        server = IPCServer(supervisor_socket(data_dir), handler)
        await server.start()
        try:
            code = await asyncio.to_thread(
                main,
                [
                    "status",
                    "--config-dir",
                    str(config_dir),
                    "--data-dir",
                    str(data_dir),
                ],
            )
            assert code == 0
            out = capsys.readouterr().out
            assert "news" in out
            assert "running" in out
            assert "news-20261214T100000-abc123" in out

            code = await asyncio.to_thread(
                main,
                [
                    "status",
                    "--json",
                    "--config-dir",
                    str(config_dir),
                    "--data-dir",
                    str(data_dir),
                ],
            )
            assert code == 0
            parsed = json.loads(capsys.readouterr().out)
            assert parsed["supervisor"]["available"] is True
            assert parsed["supervisor"]["workers"][0]["pid"] == 4321
            assert parsed["sources"][0]["id"] in {"news", "blog"}
        finally:
            await server.stop()

    def test_status_when_supervisor_unavailable(self, tmp_path: Path, capsys):
        config_dir, data_dir = build_env(tmp_path)
        code = main(
            ["status", "--config-dir", str(config_dir), "--data-dir", str(data_dir)]
        )
        assert code == 0
        out = capsys.readouterr().out
        assert "unavailable" in out.lower()
        assert "news" in out

    async def test_trigger_cli(self, short_tmp_path: Path, capsys):
        config_dir, data_dir = build_env(short_tmp_path)
        calls = []

        async def handler(action, params):
            calls.append((action, params))
            if action in {"trigger_worker", "trigger_run"}:
                return {
                    "started": True,
                    "run_id": "run-abc",
                    "source_id": params["source_id"],
                    "instance": params.get("instance", 0),
                }
            return {}

        server = IPCServer(supervisor_socket(data_dir), handler)
        await server.start()
        try:
            code = await asyncio.to_thread(
                main,
                [
                    "trigger",
                    "news",
                    "--instance",
                    "1",
                    "--config-dir",
                    str(config_dir),
                    "--data-dir",
                    str(data_dir),
                ],
            )
            assert code == 0
            assert "run-abc" in capsys.readouterr().out
            assert ("trigger_run", {"source_id": "news", "instance": 1, "chain_depth": 0}) in calls
        finally:
            await server.stop()

    async def test_trigger_cli_busy_returns_nonzero(self, short_tmp_path: Path, capsys):
        config_dir, data_dir = build_env(short_tmp_path)

        async def handler(action, params):
            if action == "trigger_worker":
                return {
                    "started": False,
                    "reason": "already_running",
                    "run_id": "run-old",
                    "source_id": "news",
                    "instance": 0,
                }
            return {}

        server = IPCServer(supervisor_socket(data_dir), handler)
        await server.start()
        try:
            code = await asyncio.to_thread(
                main,
                [
                    "trigger",
                    "news",
                    "--config-dir",
                    str(config_dir),
                    "--data-dir",
                    str(data_dir),
                ],
            )
            assert code == 1
            assert "already_running" in capsys.readouterr().out
        finally:
            await server.stop()


class TestBrainCli:
    def test_brain_once_reports_missing_api_key(self, tmp_path: Path, capsys, monkeypatch):
        config_dir, data_dir = build_env(tmp_path)
        monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
        code = main(
            [
                "brain",
                "--once",
                "--config-dir",
                str(config_dir),
                "--data-dir",
                str(data_dir),
            ]
        )
        assert code == 1
        assert "OPENCODE_API_KEY" in capsys.readouterr().err

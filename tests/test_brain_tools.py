from pathlib import Path

import httpx
import pytest
import respx
import yaml

from jarvis.brain.tools import ControlTools
from jarvis.config.loader import (
    ConfigError,
    load_settings,
    load_sources,
    save_settings,
    save_source,
)
from jarvis.config.schemas import JarvisSettings, SourceConfig
from jarvis.ipc import IPCServer
from jarvis.paths import supervisor_socket
from jarvis.pipeline.normalize import make_record
from jarvis.pipeline.store import FilesystemStore
from jarvis.runs import RunStore


def source_dict(source_id="example_news", enabled=True, **overrides):
    data = {
        "id": source_id,
        "name": "Example News",
        "enabled": enabled,
        "schedule": "0 */6 * * *",
        "mode": "api",
        "api": {
            "base_url": "https://api.example.com/v1",
            "endpoints": [
                {
                    "name": "articles",
                    "path": "/articles",
                    "extract": {
                        "records_path": "$.items",
                        "fields": {"title": "$.title"},
                    },
                }
            ],
        },
    }
    data.update(overrides)
    return data


@pytest.fixture
async def env(short_tmp_path: Path):
    config_dir = short_tmp_path / "config"
    data_dir = short_tmp_path / "data"
    (config_dir / "sources").mkdir(parents=True)
    settings = JarvisSettings()
    from jarvis.config.loader import save_settings

    save_settings(config_dir, settings)
    save_source(config_dir, SourceConfig.model_validate(source_dict()))

    supervisor_calls = []
    supervisor_responses = {}

    async def handler(action, params):
        supervisor_calls.append((action, params))
        if action in supervisor_responses:
            value = supervisor_responses[action]
            if isinstance(value, Exception):
                raise value
            return value(params) if callable(value) else value
        if action == "list_workers":
            return [{"source_id": "example_news", "instance": 0, "status": "running"}]
        if action == "list_processes":
            return [{"pid": 123, "type": "supervisor"}, {"pid": 124, "type": "worker"}]
        if action == "spawn_worker":
            return [{"source_id": params["source_id"], "instance": 0, "status": "running"}]
        if action == "restart_worker":
            return [{"source_id": params["source_id"], "instance": 0, "status": "running"}]
        if action == "stop_worker":
            return {"source_id": params["source_id"], "stopped": 1}
        if action == "trigger_worker":
            return {"started": True, "run_id": "run-1", **params}
        if action == "trigger_run":
            return {"started": True, "run_id": "run-2", **params}
        if action == "reload_settings":
            return load_settings(config_dir).model_dump(mode="json")
        return {"ok": True}

    server = IPCServer(supervisor_socket(data_dir), handler)
    await server.start()

    run_store = RunStore(data_dir)
    store = FilesystemStore(data_dir)
    tools = ControlTools(
        config_dir=config_dir,
        data_dir=data_dir,
        run_store=run_store,
        store=store,
        env={},
    )
    result = {
        "config_dir": config_dir,
        "data_dir": data_dir,
        "tools": tools,
        "run_store": run_store,
        "store": store,
        "calls": supervisor_calls,
        "responses": supervisor_responses,
        "server": server,
    }
    try:
        yield result
    finally:
        await server.stop()


async def test_inspect_tools(env):
    tools = env["tools"]
    store = env["store"]
    run_store = env["run_store"]

    workers = await tools.call("list_workers", {})
    assert workers[0]["source_id"] == "example_news"
    assert len(await tools.call("list_processes", {})) == 2
    assert env["calls"][0][0] == "list_workers"

    settings_result = await tools.call("read_settings", {})
    assert settings_result["settings"]["brain"]["model"] == "deepseek-v4.1-flash"

    config_result = await tools.call("read_source_config", {"source_id": "example_news"})
    assert "Example News" in config_result["yaml"]

    record = make_record(
        source_id="example_news",
        data={"title": "Stored Item"},
        run_id="run-1",
        collected_at="2026-12-14T12:00:00+00:00",
        via="api",
    )
    store.store([record])
    records_result = await tools.call(
        "read_records", {"source_id": "example_news", "limit": 5, "search": "stored"}
    )
    assert records_result["total"] == 1
    assert records_result["records"][0]["data"]["title"] == "Stored Item"

    run_store.write_run(
        {
            "run_id": "run-1",
            "source_id": "example_news",
            "status": "ok",
            "log_path": str(run_store.log_path("run-1")),
        }
    )
    run_store.log_path("run-1").parent.mkdir(parents=True, exist_ok=True)
    run_store.log_path("run-1").write_text('{"event":"run_completed"}\n')
    status = await tools.call("get_run_status", {"run_id": "run-1"})
    assert status["status"] == "ok"
    logs = await tools.call("read_run_logs", {"run_id": "run-1", "tail": 10})
    assert "run_completed" in logs["log"]


async def test_trigger_tools_pass_incremented_chain_depth(env):
    tools = env["tools"]
    tools.chain_depth = 2
    result = await tools.call("trigger_worker", {"source_id": "example_news"})
    assert result["started"] is True
    assert env["calls"][-1] == (
        "trigger_worker",
        {"source_id": "example_news", "chain_depth": 3},
    )
    await tools.call("trigger_run", {"source_id": "example_news", "instance": 1})
    assert env["calls"][-1] == (
        "trigger_run",
        {"source_id": "example_news", "instance": 1, "chain_depth": 3},
    )


async def test_lifecycle_tools_forward_to_supervisor(env):
    tools = env["tools"]
    await tools.call("spawn_worker", {"source_id": "example_news", "instances": 2})
    assert env["calls"][-1] == ("spawn_worker", {"source_id": "example_news", "instances": 2})
    await tools.call("scale_workers", {"source_id": "example_news", "count": 3})
    assert env["calls"][-1] == ("scale_workers", {"source_id": "example_news", "count": 3})
    await tools.call("restart_worker", {"source_id": "example_news"})
    assert env["calls"][-1] == ("restart_worker", {"source_id": "example_news"})
    await tools.call("stop_worker", {"source_id": "example_news"})
    assert env["calls"][-1] == ("stop_worker", {"source_id": "example_news"})


async def test_add_worker_validates_saves_and_spawns(env):
    tools = env["tools"]
    config_dir = env["config_dir"]
    new_source = source_dict(source_id="new_feed", name="New Feed")
    result = await tools.call("add_worker", {"yaml": yaml.safe_dump(new_source)})
    assert result["source_id"] == "new_feed"
    assert Path(result["path"]).exists()
    assert result["warning"] is None
    assert env["calls"][-1] == ("spawn_worker", {"source_id": "new_feed", "instances": 1})
    assert {s.id for s in load_sources(config_dir)} == {"example_news", "new_feed"}

    with pytest.raises(ConfigError):
        await tools.call("add_worker", {"yaml": "id: new_feed\nname: x\n"})
    with pytest.raises(ValueError, match="already exists"):
        await tools.call("add_worker", {"yaml": yaml.safe_dump(new_source)})


async def test_add_worker_disabled_does_not_spawn(env):
    tools = env["tools"]
    new_source = source_dict(source_id="disabled_feed", enabled=False)
    calls_before = len(env["calls"])
    result = await tools.call("add_worker", {"yaml": yaml.safe_dump(new_source)})
    assert result["spawned"] == []
    assert len(env["calls"]) == calls_before


async def test_update_worker_merges_snapshots_and_restarts(env):
    tools = env["tools"]
    config_dir = env["config_dir"]
    result = await tools.call(
        "update_worker",
        {
            "source_id": "example_news",
            "patch": {"name": "Renamed News", "schedule": "*/30 * * * *"},
        },
    )
    assert result["warning"] is None
    updated = load_sources(config_dir)[0]
    assert updated.name == "Renamed News"
    assert updated.schedule == "*/30 * * * *"
    assert env["calls"][-1] == ("restart_worker", {"source_id": "example_news"})
    history = list((config_dir / ".history" / "sources" / "example_news").glob("*.yml"))
    assert len(history) == 1
    assert "Example News" in history[0].read_text()

    with pytest.raises(ValueError, match="cannot be changed"):
        await tools.call(
            "update_worker", {"source_id": "example_news", "patch": {"id": "other"}}
        )
    with pytest.raises(ConfigError):
        await tools.call(
            "update_worker", {"source_id": "example_news", "patch": {"schedule": "bad cron"}}
        )
    assert load_sources(config_dir)[0].schedule == "*/30 * * * *"


async def test_update_worker_disabled_stops_workers(env):
    tools = env["tools"]
    await tools.call(
        "update_worker", {"source_id": "example_news", "patch": {"enabled": False}}
    )
    assert env["calls"][-1] == ("stop_worker", {"source_id": "example_news"})


async def test_remove_worker_stops_workers_and_deletes_config(env):
    tools = env["tools"]
    config_dir = env["config_dir"]
    result = await tools.call("remove_worker", {"source_id": "example_news"})
    assert result["removed"] is True
    assert Path(result["snapshot"]).exists()
    assert "Example News" in Path(result["snapshot"]).read_text()
    assert not (config_dir / "sources" / "example_news.yml").exists()
    assert env["calls"][-1] == ("stop_worker", {"source_id": "example_news"})
    with pytest.raises(ValueError, match="not found"):
        await tools.call("remove_worker", {"source_id": "example_news"})


async def test_update_settings_persists_and_notifies_supervisor(env):
    tools = env["tools"]
    config_dir = env["config_dir"]
    result = await tools.call(
        "update_settings", {"patch": {"brain": {"check_interval_minutes": 5}}}
    )
    assert result["warning"] is None
    assert load_settings(config_dir).brain.check_interval_minutes == 5
    assert env["calls"][-1] == ("reload_settings", {})
    history = list((config_dir / ".history" / "jarvis").glob("*.yml"))
    assert len(history) == 1

    with pytest.raises(ConfigError):
        await tools.call(
            "update_settings", {"patch": {"brain": {"check_interval_minutes": -1}}}
        )
    assert load_settings(config_dir).brain.check_interval_minutes == 5


async def test_config_change_succeeds_with_warning_when_supervisor_down(env):
    tools = env["tools"]
    env["responses"]["spawn_worker"] = ConnectionError("supervisor down")
    new_source = source_dict(source_id="offline_feed")
    result = await tools.call("add_worker", {"yaml": yaml.safe_dump(new_source)})
    assert result["spawned"] == []
    assert "supervisor" in result["warning"].lower() or "down" in result["warning"].lower()
    assert (env["config_dir"] / "sources" / "offline_feed.yml").exists()


def test_tool_schemas_cover_all_tools(env):
    tools = env["tools"]
    names = {schema["function"]["name"] for schema in tools.tool_schemas()}
    assert names == {
        "list_workers",
        "list_processes",
        "get_run_status",
        "read_run_logs",
        "read_records",
        "read_source_config",
        "read_settings",
        "trigger_worker",
        "trigger_run",
        "spawn_worker",
        "restart_worker",
        "scale_workers",
        "stop_worker",
        "add_worker",
        "update_worker",
        "remove_worker",
        "update_settings",
        "discover_urls",
        "probe_endpoint",
    }


async def test_missing_required_argument_reported(env):
    tools = env["tools"]
    with pytest.raises(ValueError, match="run_id"):
        await tools.call("get_run_status", {})


@respx.mock
async def test_discover_urls_queries_hacker_news_and_github(env):
    hn_route = respx.get("https://hn.algolia.com/api/v1/search").mock(
        return_value=httpx.Response(
            200,
            json={
                "hits": [
                    {
                        "title": "Show HN: Tech Feed API",
                        "url": "https://feed.example.com/api",
                        "points": 120,
                        "author": "alice",
                        "created_at": "2026-12-14T10:00:00Z",
                        "objectID": "1",
                    },
                    {
                        "title": "Ask HN: Best APIs?",
                        "url": None,
                        "points": 50,
                        "author": "bob",
                        "created_at": "2026-12-14T09:00:00Z",
                        "objectID": "2",
                    },
                ]
            },
        )
    )
    gh_route = respx.get("https://api.github.com/search/repositories").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "full_name": "acme/tech-api",
                        "html_url": "https://github.com/acme/tech-api",
                        "description": "Tech data API",
                        "stargazers_count": 999,
                        "language": "Python",
                        "homepage": "https://tech.example.com",
                    }
                ]
            },
        )
    )
    result = await env["tools"].call(
        "discover_urls", {"query": "tech data api", "limit": 5}
    )
    assert result["query"] == "tech data api"
    assert result["errors"] == []
    urls = [candidate["url"] for candidate in result["candidates"]]
    assert "https://feed.example.com/api" in urls
    assert "https://news.ycombinator.com/item?id=2" in urls
    assert "https://github.com/acme/tech-api" in urls
    assert result["candidates"][0]["source"] == "hacker_news"
    github_candidate = next(c for c in result["candidates"] if c["source"] == "github")
    assert github_candidate["homepage"] == "https://tech.example.com"
    assert github_candidate["stars"] == 999
    assert hn_route.calls[0].request.url.params["query"] == "tech data api"
    assert gh_route.calls[0].request.url.params["q"] == "tech data api"


@respx.mock
async def test_discover_urls_reports_partial_source_failure(env):
    respx.get("https://hn.algolia.com/api/v1/search").mock(
        return_value=httpx.Response(503)
    )
    respx.get("https://api.github.com/search/repositories").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "full_name": "acme/only",
                        "html_url": "https://github.com/acme/only",
                        "description": "Only result",
                        "stargazers_count": 10,
                    }
                ]
            },
        )
    )
    result = await env["tools"].call("discover_urls", {"query": "api"})
    assert len(result["candidates"]) == 1
    assert result["errors"]
    assert "hacker_news" in result["errors"][0]


@respx.mock
async def test_probe_endpoint_returns_json_summary_and_jsonpath(env):
    route = respx.get("https://api.example.com/items").mock(
        return_value=httpx.Response(
            200,
            json={"items": [{"title": "A"}, {"title": "B"}], "page": 1},
        )
    )
    result = await env["tools"].call(
        "probe_endpoint",
        {
            "url": "https://api.example.com/items",
            "params": {"limit": 2},
            "jsonpath": "$.items",
        },
    )
    assert result["status_code"] == 200
    assert result["top_level"] == "object"
    assert "items" in result["keys"]
    assert "title" in result["preview"]
    assert result["jsonpath"]["match_count"] == 1
    assert "A" in result["jsonpath"]["preview"]
    assert "B" in result["jsonpath"]["preview"]
    assert route.calls[0].request.url.params["limit"] == "2"


@respx.mock
async def test_probe_endpoint_handles_text_response(env):
    respx.get("https://example.com/plain").mock(
        return_value=httpx.Response(
            200, text="<html>hello</html>", headers={"content-type": "text/html"}
        )
    )
    result = await env["tools"].call(
        "probe_endpoint", {"url": "https://example.com/plain"}
    )
    assert result["status_code"] == 200
    assert "hello" in result["preview"]
    assert "jsonpath" not in result


async def test_probe_endpoint_validates_url_and_jsonpath(env):
    with pytest.raises(ValueError, match="http"):
        await env["tools"].call("probe_endpoint", {"url": "ftp://example.com/x"})
    with pytest.raises(ValueError, match="JSONPath"):
        await env["tools"].call(
            "probe_endpoint",
            {"url": "https://api.example.com/x", "jsonpath": "$.[bad"},
        )


async def test_add_worker_enforces_max_sources(env):
    save_settings(
        env["config_dir"], JarvisSettings.model_validate({"brain": {"max_sources": 1}})
    )
    with pytest.raises(ValueError, match="max_sources"):
        await env["tools"].call(
            "add_worker",
            {"yaml": yaml.safe_dump(source_dict(source_id="extra_feed"))},
        )
    assert not (env["config_dir"] / "sources" / "extra_feed.yml").exists()

import asyncio
import copy
import json
from pathlib import Path

import pytest
import yaml

from jarvis.brain.client import ChatResponse, ToolCall
from jarvis.brain.loop import Brain, build_user_prompt
from jarvis.brain.tools import ControlTools
from jarvis.config.loader import save_settings, save_source
from jarvis.config.schemas import JarvisSettings, SourceConfig
from jarvis.ipc import IPCServer, request
from jarvis.paths import brain_events_socket, supervisor_socket
from jarvis.pipeline.normalize import make_record
from jarvis.pipeline.store import FilesystemStore
from jarvis.runs import RunStore


class FakeLLM:
    def __init__(self, responses=None, *, error=None):
        self.responses = list(responses or [])
        self.error = error
        self.calls = []

    async def chat(self, messages, tools=None, session_id=None):
        self.calls.append(
            {"messages": copy.deepcopy(messages), "tools": tools, "session_id": session_id}
        )
        if self.error is not None:
            raise self.error
        if not self.responses:
            return ChatResponse(content="done", tool_calls=[])
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def source_dict(source_id="example_news"):
    return {
        "id": source_id,
        "name": "Example News",
        "enabled": True,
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


@pytest.fixture
async def env(short_tmp_path: Path):
    config_dir = short_tmp_path / "config"
    data_dir = short_tmp_path / "data"
    config_dir.mkdir()
    settings = JarvisSettings()
    save_settings(config_dir, settings)
    save_source(config_dir, SourceConfig.model_validate(source_dict()))

    calls = []

    async def handler(action, params):
        calls.append((action, params))
        if action == "list_workers":
            return [{"source_id": "example_news", "instance": 0, "status": "running"}]
        if action == "list_processes":
            return [
                {"pid": 1, "type": "supervisor"},
                {"pid": 2, "type": "worker", "source_id": "example_news", "instance": 0},
            ]
        if action == "trigger_worker":
            return {"started": True, "run_id": "run-triggered", **params}
        return {"ok": True}

    server = IPCServer(supervisor_socket(data_dir), handler)
    await server.start()

    store = FilesystemStore(data_dir)
    store.store(
        [
            make_record(
                source_id="example_news",
                data={"title": "Existing"},
                run_id="run-0",
                collected_at="2026-12-14T12:00:00+00:00",
                via="api",
            )
        ]
    )
    run_store = RunStore(data_dir)
    tools = ControlTools(
        config_dir=config_dir,
        data_dir=data_dir,
        run_store=run_store,
        store=store,
        env={},
    )
    try:
        yield {
            "config_dir": config_dir,
            "data_dir": data_dir,
            "settings": settings,
            "tools": tools,
            "store": store,
            "run_store": run_store,
            "calls": calls,
            "server": server,
        }
    finally:
        await server.stop()


def make_brain(env, llm, *, settings=None, max_tool_iterations=20):
    return Brain(
        config_dir=env["config_dir"],
        data_dir=env["data_dir"],
        settings=settings or env["settings"],
        llm=llm,
        tools=env["tools"],
        run_store=env["run_store"],
        max_tool_iterations=max_tool_iterations,
    )


def read_index(data_dir: Path) -> list[dict]:
    path = data_dir / "runs" / "brain" / "index.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def read_audit(data_dir: Path, cycle_id: str) -> list[dict]:
    path = data_dir / "runs" / "brain" / cycle_id / "audit.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


async def test_cycle_executes_tool_and_writes_audit(env):
    llm = FakeLLM(
        [
            ChatResponse(
                content="Checking workers first.",
                tool_calls=[ToolCall(id="call_1", name="list_workers", arguments={})],
            ),
            ChatResponse(content="Everything looks healthy.", tool_calls=[]),
        ]
    )
    brain = make_brain(env, llm)
    summary = await brain.run_cycle(reason="timer")

    assert summary["status"] == "ok"
    assert summary["final_content"] == "Everything looks healthy."
    assert summary["warning"] is None
    assert summary["discovery_calls"] == 0
    assert summary["iterations"] == 2
    assert summary["tool_calls"] == 1
    assert summary["reason"] == "timer"
    assert brain.tools.chain_depth == 0

    first_call = llm.calls[0]
    assert first_call["session_id"] == f"brain-{summary['cycle_id']}"
    assert llm.calls[1]["session_id"] == f"brain-{summary['cycle_id']}"
    assert first_call["messages"][0]["role"] == "system"
    system_prompt = first_call["messages"][0]["content"]
    for expected in (
        "dedupe_fields",
        "pagination",
        "incremental",
        "discover_urls",
        "probe_endpoint",
        "max_discovery_calls_per_cycle",
        "duplicate-heavy",
    ):
        assert expected in system_prompt
    assert first_call["messages"][1]["role"] == "user"
    assert "discovery_topics" in first_call["messages"][1]["content"]
    assert "example_news" in first_call["messages"][1]["content"]
    assert "Existing" not in first_call["messages"][1]["content"]  # records aren't inlined
    assert '"example_news": 1' in first_call["messages"][1]["content"]
    tool_names = {tool["function"]["name"] for tool in first_call["tools"]}
    assert "update_worker" in tool_names
    assert "add_worker" in tool_names

    second_call = llm.calls[1]
    messages = second_call["messages"]
    assert messages[-2]["role"] == "assistant"
    assert messages[-2]["tool_calls"][0]["function"]["name"] == "list_workers"
    assert messages[-1]["role"] == "tool"
    assert messages[-1]["tool_call_id"] == "call_1"
    assert "running" in messages[-1]["content"]

    audit = read_audit(env["data_dir"], summary["cycle_id"])
    types = [entry["type"] for entry in audit]
    assert "cycle_started" in types
    assert "observation" in types
    assert "llm_response" in types
    assert "tool_call" in types
    assert "cycle_finished" in types
    assert any(entry.get("content") == "Checking workers first." for entry in audit)
    assert any(entry.get("content") == "Everything looks healthy." for entry in audit)
    assert read_index(env["data_dir"])[-1]["cycle_id"] == summary["cycle_id"]


async def test_cycle_reports_tool_errors_to_model(env):
    llm = FakeLLM(
        [
            ChatResponse(
                content=None,
                tool_calls=[ToolCall(id="call_1", name="not_a_tool", arguments={})],
            ),
            ChatResponse(content="Recovered.", tool_calls=[]),
        ]
    )
    brain = make_brain(env, llm)
    summary = await brain.run_cycle(reason="timer")
    assert summary["status"] == "ok"
    tool_message = llm.calls[1]["messages"][-1]
    assert tool_message["role"] == "tool"
    assert "unknown tool" in tool_message["content"]


async def test_cycle_reports_invalid_tool_arguments(env):
    llm = FakeLLM(
        [
            ChatResponse(
                content=None,
                tool_calls=[
                    ToolCall(
                        id="call_1",
                        name="trigger_worker",
                        arguments={},
                        raw_arguments="{bad",
                        parse_error="bad json",
                    )
                ],
            ),
            ChatResponse(content="Sorry, bad args.", tool_calls=[]),
        ]
    )
    brain = make_brain(env, llm)
    await brain.run_cycle(reason="timer")
    tool_message = llm.calls[1]["messages"][-1]
    assert "invalid JSON arguments" in tool_message["content"]


async def test_cycle_skips_when_chain_depth_exceeded(env):
    settings = JarvisSettings.model_validate({"brain": {"max_chain_depth": 2}})
    llm = FakeLLM([ChatResponse(content="should not be called", tool_calls=[])])
    brain = make_brain(env, llm, settings=settings)
    summary = await brain.run_cycle(
        reason="worker_completed",
        events=[{"run_id": "r", "chain_depth": 3}],
        chain_depth=3,
    )
    assert summary["status"] == "skipped"
    assert llm.calls == []
    audit = read_audit(env["data_dir"], summary["cycle_id"])
    assert audit[0]["type"] == "cycle_skipped"
    assert read_index(env["data_dir"])[-1]["status"] == "skipped"


async def test_cycle_stops_at_max_tool_iterations(env):
    llm = FakeLLM(
        [
            ChatResponse(
                content=None,
                tool_calls=[ToolCall(id=f"c{i}", name="list_workers", arguments={})],
            )
            for i in range(5)
        ]
    )
    brain = make_brain(env, llm, max_tool_iterations=2)
    summary = await brain.run_cycle(reason="timer")
    assert len(llm.calls) == 2
    assert summary["status"] == "ok"
    assert summary["warning"] == "max_tool_iterations_reached"
    assert "max tool iterations" in summary["final_content"].lower()


async def test_cycle_catches_llm_failure(env):
    llm = FakeLLM(error=RuntimeError("llm down"))
    brain = make_brain(env, llm)
    summary = await brain.run_cycle(reason="timer")
    assert summary["status"] == "failed"
    assert "llm down" in summary["error"]
    audit = read_audit(env["data_dir"], summary["cycle_id"])
    assert any(entry["type"] == "cycle_failed" for entry in audit)


async def test_trigger_tool_uses_cycle_chain_depth(env):
    llm = FakeLLM(
        [
            ChatResponse(
                content=None,
                tool_calls=[
                    ToolCall(
                        id="call_1",
                        name="trigger_worker",
                        arguments={"source_id": "example_news"},
                    )
                ],
            ),
            ChatResponse(content="Triggered.", tool_calls=[]),
        ]
    )
    brain = make_brain(env, llm)
    await brain.run_cycle(
        reason="worker_completed",
        events=[{"run_id": "prev", "chain_depth": 1}],
        chain_depth=1,
    )
    trigger_calls = [c for c in env["calls"] if c[0] == "trigger_worker"]
    assert trigger_calls[-1][1] == {"source_id": "example_news", "chain_depth": 2}


async def test_observation_handles_supervisor_down(env):
    await env["server"].stop()
    llm = FakeLLM([ChatResponse(content="Supervisor is down.", tool_calls=[])])
    brain = make_brain(env, llm)
    summary = await brain.run_cycle(reason="timer")
    assert summary["status"] == "ok"
    user_prompt = llm.calls[0]["messages"][1]["content"]
    assert '"available": false' in user_prompt


async def test_brain_loop_wakes_on_timer_and_worker_events(short_tmp_path: Path):
    config_dir = short_tmp_path / "config"
    data_dir = short_tmp_path / "data"
    config_dir.mkdir()
    settings = JarvisSettings.model_validate(
        {
            "brain": {
                "check_interval_minutes": 0.002,  # 0.12 seconds
                "cooldown_seconds": 0.05,
                "on_worker_complete": True,
            }
        }
    )
    save_settings(config_dir, settings)
    save_source(config_dir, SourceConfig.model_validate(source_dict()))

    calls = []

    async def handler(action, params):
        calls.append((action, params))
        if action == "list_workers":
            return []
        if action == "list_processes":
            return [{"pid": 1, "type": "supervisor"}]
        return {"ok": True}

    supervisor_server = IPCServer(supervisor_socket(data_dir), handler)
    await supervisor_server.start()

    llm = FakeLLM([ChatResponse(content="tick", tool_calls=[]) for _ in range(20)])
    tools = ControlTools(
        config_dir=config_dir,
        data_dir=data_dir,
        run_store=RunStore(data_dir),
        store=FilesystemStore(data_dir),
        env={},
    )
    brain = Brain(
        config_dir=config_dir,
        data_dir=data_dir,
        settings=settings,
        llm=llm,
        tools=tools,
    )
    task = asyncio.create_task(brain.run_until_shutdown())
    try:
        async def wait_index(predicate, timeout=5.0):
            deadline = asyncio.get_running_loop().time() + timeout
            while asyncio.get_running_loop().time() < deadline:
                entries = read_index(data_dir)
                if predicate(entries):
                    return entries
                await asyncio.sleep(0.02)
            raise AssertionError(f"condition not met; index={read_index(data_dir)}")

        await wait_index(lambda entries: any(e["reason"] == "timer" for e in entries))

        response = await request(
            brain_events_socket(data_dir),
            "worker_completed",
            {
                "type": "worker_completed",
                "run_id": "run-event-1",
                "source_id": "example_news",
                "instance": 0,
                "status": "ok",
                "chain_depth": 1,
            },
        )
        assert response == {"accepted": True}

        entries = await wait_index(
            lambda entries: any(
                e["reason"] == "worker_completed" and e["chain_depth"] == 1
                for e in entries
            )
        )
        event_cycle = next(
            e for e in entries if e["reason"] == "worker_completed" and e["chain_depth"] == 1
        )
        audits = read_audit(data_dir, event_cycle["cycle_id"])
        assert any("run-event-1" in json.dumps(entry) for entry in audits)
    finally:
        await brain.stop()
        await asyncio.wait_for(task, timeout=5)
        await supervisor_server.stop()


async def test_events_ignored_when_on_worker_complete_disabled(short_tmp_path: Path):
    config_dir = short_tmp_path / "config"
    data_dir = short_tmp_path / "data"
    config_dir.mkdir()
    settings = JarvisSettings.model_validate({"brain": {"on_worker_complete": False}})
    save_settings(config_dir, settings)
    tools = ControlTools(
        config_dir=config_dir,
        data_dir=data_dir,
        run_store=RunStore(data_dir),
        store=FilesystemStore(data_dir),
        env={},
    )
    brain = Brain(
        config_dir=config_dir,
        data_dir=data_dir,
        settings=settings,
        llm=FakeLLM(),
        tools=tools,
    )
    response = await brain._handle_event("worker_completed", {"run_id": "r1"})
    assert response == {"accepted": False}
    assert brain._pending_events == []


async def test_cycle_enforces_discovery_tool_budget(env):
    settings = JarvisSettings.model_validate(
        {"brain": {"max_discovery_calls_per_cycle": 2}}
    )
    llm = FakeLLM(
        [
            ChatResponse(
                content=None,
                tool_calls=[
                    ToolCall(id="c1", name="probe_endpoint", arguments={"url": "ftp://x"}),
                    ToolCall(id="c2", name="probe_endpoint", arguments={"url": "ftp://x"}),
                    ToolCall(id="c3", name="probe_endpoint", arguments={"url": "ftp://x"}),
                ],
            ),
            ChatResponse(content="Done.", tool_calls=[]),
        ]
    )
    brain = make_brain(env, llm, settings=settings)
    summary = await brain.run_cycle(reason="timer")
    assert summary["discovery_calls"] == 2
    tool_messages = [
        message for message in llm.calls[1]["messages"] if message.get("role") == "tool"
    ]
    assert len(tool_messages) == 3
    assert "discovery budget exhausted" in tool_messages[2]["content"]


def test_user_prompt_flags_duplicate_heavy_events():
    prompt = build_user_prompt(
        reason="worker_completed",
        events=[
            {
                "source_id": "lobsters_hottest",
                "records_found": 50,
                "records_stored": 0,
                "records_updated": 4,
                "records_duplicates": 46,
            }
        ],
        chain_depth=1,
        observation={"coverage": {"duplicate_heavy_sources": []}},
    )
    assert "Coverage signal" in prompt
    assert "lobsters_hottest" in prompt
    assert "discover_urls" in prompt


async def test_observation_flags_duplicate_heavy_sources(env):
    env["run_store"].append_index(
        {
            "run_id": "example_news-duplicate-run",
            "source_id": "example_news",
            "status": "ok",
            "records_found": 20,
            "records_stored": 0,
            "records_updated": 0,
            "records_duplicates": 20,
        }
    )
    llm = FakeLLM([ChatResponse(content="Noted.", tool_calls=[])])
    brain = make_brain(env, llm)
    await brain.run_cycle(reason="timer")
    user_prompt = llm.calls[0]["messages"][1]["content"]
    assert '"duplicate_heavy_sources"' in user_prompt
    assert "example_news" in user_prompt
    assert "Coverage signal" in user_prompt


async def test_investigate_event_queues_request(env):
    brain = make_brain(env, FakeLLM())
    response = await brain._handle_event(
        "investigate", {"request_id": "req-123", "topic": "Vietnam robotics"}
    )
    assert response == {"accepted": True, "request_id": "req-123"}
    assert brain._pending_events[-1]["type"] == "investigation_request"
    assert brain._pending_events[-1]["topic"] == "Vietnam robotics"


async def test_cycle_completes_investigation_and_records_added_source(env):
    from jarvis.investigations import InvestigationStore

    store = InvestigationStore(env["data_dir"])
    request = store.submit("Vietnam robotics funding")
    llm = FakeLLM(
        [
            ChatResponse(
                content="Searching for a robotics funding source.",
                tool_calls=[
                    ToolCall(
                        id="call_add",
                        name="add_worker",
                        arguments={
                            "yaml": yaml.safe_dump(
                                source_dict(source_id="robotics_funding")
                            )
                        },
                    )
                ],
            ),
            ChatResponse(
                content="Added robotics_funding and validated it.", tool_calls=[]
            ),
        ]
    )
    brain = make_brain(env, llm)
    summary = await brain.run_cycle(
        reason="investigation",
        events=[
            {
                "type": "investigation_request",
                "request_id": request["id"],
                "topic": request["topic"],
            }
        ],
        chain_depth=0,
    )
    assert summary["status"] == "ok"
    prompt = llm.calls[0]["messages"][1]["content"]
    assert "User investigation request" in prompt
    assert "Vietnam robotics funding" in prompt
    assert "discover_urls" in prompt
    assert "add_worker" in prompt

    finished = store.get(request["id"])
    assert finished["status"] == "completed"
    assert finished["cycle_id"] == summary["cycle_id"]
    assert finished["response"] == "Added robotics_funding and validated it."
    assert finished["sources_added"] == ["robotics_funding"]
    assert finished["error"] is None


async def test_cycle_marks_investigation_failed_on_llm_error(env):
    from jarvis.investigations import InvestigationStore

    store = InvestigationStore(env["data_dir"])
    request = store.submit("a topic")
    llm = FakeLLM(error=RuntimeError("llm down"))
    brain = make_brain(env, llm)
    summary = await brain.run_cycle(
        reason="investigation",
        events=[
            {
                "type": "investigation_request",
                "request_id": request["id"],
                "topic": request["topic"],
            }
        ],
        chain_depth=0,
    )
    assert summary["status"] == "failed"
    finished = store.get(request["id"])
    assert finished["status"] == "failed"
    assert "llm down" in finished["error"]

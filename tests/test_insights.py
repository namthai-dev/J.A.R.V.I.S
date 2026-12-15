from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from jarvis.brain.client import ChatResponse, LLMConfigError
from jarvis.config.loader import save_settings, save_source
from jarvis.config.schemas import JarvisSettings, SourceConfig
from jarvis.insights import (
    InsightError,
    InsightStore,
    build_insight_payload,
    generate_insight,
)
from jarvis.pipeline.normalize import make_record
from jarvis.pipeline.store import FilesystemStore
from jarvis.runs import RunStore

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


class FakeLLM:
    def __init__(self, content: str = "### Daily headline\n\n- Point one") -> None:
        self.content = content
        self.calls: list[dict[str, Any]] = []
        self.last_model_used = "fake-model"

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        *,
        session_id: str | None = None,
    ) -> ChatResponse:
        self.calls.append({"messages": messages, "session_id": session_id})
        return ChatResponse(content=self.content, tool_calls=[])


def make_source(source_id: str = "news") -> SourceConfig:
    return SourceConfig.model_validate(
        {
            "id": source_id,
            "name": f"{source_id.title()} Source",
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


def make_env(base: Path, *, records: bool = True, include_old: bool = True):
    config_dir = base / "config"
    data_dir = base / "data"
    save_settings(config_dir, JarvisSettings())
    save_source(config_dir, make_source("news"))
    if records:
        items = [
            make_record(
                source_id="news",
                data={
                    "title": "Alpha Story",
                    "url": "https://example.com/a",
                    "summary": "<p>Fresh <b>summary</b> today.</p>",
                },
                run_id="run-1",
                collected_at="2026-12-15T10:00:00+00:00",
                via="api",
            )
        ]
        if include_old:
            items.append(
                make_record(
                    source_id="news",
                    data={"title": "Old Story", "url": "https://example.com/old"},
                    run_id="run-0",
                    collected_at="2026-12-10T10:00:00+00:00",
                    via="api",
                )
            )
        FilesystemStore(data_dir).store(items)
    run_store = RunStore(data_dir)
    run_store.append_index(
        {
            "run_id": "run-1",
            "source_id": "news",
            "status": "ok",
            "started_at": "2026-12-15T09:55:00+00:00",
            "records_found": 5,
            "records_stored": 1,
            "records_updated": 0,
            "records_duplicates": 4,
            "error": None,
        }
    )
    run_store.append_index(
        {
            "run_id": "run-fail",
            "source_id": "news",
            "status": "failed",
            "started_at": "2026-12-15T11:00:00+00:00",
            "records_found": 0,
            "records_stored": 0,
            "records_updated": 0,
            "records_duplicates": 0,
            "error": "connection reset",
        }
    )
    return config_dir, data_dir


def test_insight_store_roundtrip_ordering_and_validation(tmp_path: Path):
    store = InsightStore(tmp_path)
    assert store.latest() is None
    assert store.get("2026-12-15") is None
    assert store.recent() == []

    store.save({"date": "2026-12-14", "content": "old", "generated_at": "t1"})
    store.save({"date": "2026-12-15", "content": "new", "generated_at": "t2"})
    assert store.get("2026-12-15")["content"] == "new"
    assert store.latest()["date"] == "2026-12-15"
    assert [record["date"] for record in store.recent(limit=1)] == ["2026-12-15"]
    assert [record["date"] for record in store.recent()] == ["2026-12-15", "2026-12-14"]
    with pytest.raises(InsightError):
        store.get("../etc/passwd")
    with pytest.raises(InsightError):
        store.save({"date": "not-a-date"})


def test_build_insight_payload_collects_window_records_and_health(tmp_path: Path):
    config_dir, data_dir = make_env(tmp_path)
    payload, stats = build_insight_payload(data_dir, config_dir, now=NOW)

    assert payload["date"] == "2026-12-15"
    assert payload["window"]["fallback_to_recent"] is False
    assert stats["records_in_window"] == 1
    assert stats["records_total"] == 2
    assert stats["records_used"] == 1
    assert stats["runs_in_window"] == 2
    assert stats["runs_failed"] == 1
    assert payload["run_health"]["failed_runs"] == [
        {"source_id": "news", "error": "connection reset"}
    ]
    source = payload["sources"][0]
    assert source["id"] == "news"
    assert source["name"] == "News Source"
    assert source["records_total"] == 2
    assert source["records_in_window"] == 1
    assert payload["records"][0]["title"] == "Alpha Story"
    assert payload["records"][0]["summary"] == "Fresh summary today."


def test_build_insight_payload_falls_back_to_recent_records(tmp_path: Path):
    config_dir, data_dir = make_env(tmp_path, include_old=True)
    later = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    payload, stats = build_insight_payload(data_dir, config_dir, now=later)
    assert payload["window"]["fallback_to_recent"] is True
    assert stats["records_in_window"] == 0
    assert stats["records_used"] == 2
    assert [item["title"] for item in payload["records"]] == ["Alpha Story", "Old Story"]


async def test_generate_insight_caches_and_force_regenerates(tmp_path: Path):
    config_dir, data_dir = make_env(tmp_path)
    llm = FakeLLM("### AI and climate lead the day\n\n- Point one\n- Point two")
    record = await generate_insight(config_dir, data_dir, now=NOW, llm=llm)

    assert record["date"] == "2026-12-15"
    assert record["headline"] == "AI and climate lead the day"
    assert record["content"].startswith("### AI and climate")
    assert record["model"] == "fake-model"
    assert record["stats"]["records_used"] == 1
    assert len(llm.calls) == 1
    assert llm.calls[0]["session_id"] == "insight-2026-12-15"
    assert "Alpha Story" in llm.calls[0]["messages"][1]["content"]
    assert InsightStore(data_dir).get("2026-12-15") == record

    cached = await generate_insight(config_dir, data_dir, now=NOW, llm=llm)
    assert cached == record
    assert len(llm.calls) == 1

    llm.content = "### Fresh take\n\n- Updated insight"
    regenerated = await generate_insight(
        config_dir, data_dir, now=NOW, force=True, llm=llm
    )
    assert regenerated["headline"] == "Fresh take"
    assert len(llm.calls) == 2
    assert InsightStore(data_dir).get("2026-12-15")["headline"] == "Fresh take"


async def test_generate_insight_without_records_skips_llm(tmp_path: Path):
    config_dir, data_dir = make_env(tmp_path, records=False)
    llm = FakeLLM()
    record = await generate_insight(config_dir, data_dir, now=NOW, llm=llm)
    assert record["headline"] == "No records collected yet"
    assert record["model"] is None
    assert llm.calls == []
    assert InsightStore(data_dir).get("2026-12-15") == record


async def test_generate_insight_requires_api_key_without_injected_llm(tmp_path: Path):
    config_dir, data_dir = make_env(tmp_path)
    with pytest.raises(LLMConfigError):
        await generate_insight(config_dir, data_dir, now=NOW, env={})


async def test_generate_insight_rejects_empty_llm_response(tmp_path: Path):
    config_dir, data_dir = make_env(tmp_path)
    llm = FakeLLM("   ")
    with pytest.raises(InsightError, match="empty"):
        await generate_insight(config_dir, data_dir, now=NOW, llm=llm)
    assert InsightStore(data_dir).get("2026-12-15") is None

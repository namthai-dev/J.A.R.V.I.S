from pathlib import Path
from typing import Any

import pytest

from jarvis.brain.client import ChatResponse
from jarvis.config.loader import save_settings, save_source
from jarvis.config.schemas import JarvisSettings, SourceConfig
from jarvis.pipeline.normalize import make_record
from jarvis.pipeline.store import FilesystemStore
from jarvis.qa import (
    QAError,
    answer_question,
    answer_question_sync,
    fold_text,
    search_crawled_records,
    tokenize_question,
)


class FakeLLM:
    def __init__(self, content: str = "Grounded answer") -> None:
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


def make_source(source_id: str, name: str) -> SourceConfig:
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
                        "extract": {
                            "records_path": "$.items",
                            "fields": {"title": "$.title"},
                        },
                    }
                ],
            },
        }
    )


def make_env(base: Path):
    config_dir = base / "config"
    data_dir = base / "data"
    save_settings(config_dir, JarvisSettings())
    save_source(config_dir, make_source("chip_news", "Chip News"))
    save_source(config_dir, make_source("gadget_blog", "Gadget Blog"))
    FilesystemStore(data_dir).store(
        [
            make_record(
                source_id="chip_news",
                data={
                    "title": "Renesas opens Vietnam semiconductor design center",
                    "url": "https://example.com/renesas-vn",
                    "summary": "<p>Renesas expands chip design in Vietnam.</p>",
                    "tags": ["semiconductor", "vietnam", "renesas"],
                },
                run_id="run-1",
                collected_at="2026-12-15T10:00:00+00:00",
                via="api",
            ),
            make_record(
                source_id="chip_news",
                data={
                    "title": "Vietnam semiconductor investment report",
                    "url": "https://example.com/vn-semi",
                    "summary": "Report on Vietnam semiconductor industry investment.",
                },
                run_id="run-1",
                collected_at="2026-12-15T11:00:00+00:00",
                via="api",
            ),
            make_record(
                source_id="gadget_blog",
                data={
                    "title": "Mini PC review: compact desktop",
                    "url": "https://example.com/mini-pc",
                    "summary": "Hands-on review of a new mini PC.",
                },
                run_id="run-2",
                collected_at="2026-12-15T12:00:00+00:00",
                via="api",
            ),
        ]
    )
    return config_dir, data_dir


def test_tokenize_question_folds_vietnamese_and_removes_stopwords():
    assert fold_text("Điện thoại mới") == "dien thoai moi"
    assert tokenize_question("Đánh giá điện thoại mới nhất?") == [
        "danh",
        "gia",
        "dien",
        "thoai",
    ]
    assert tokenize_question("What is the latest AI news?") == ["ai"]
    assert tokenize_question("the and of") == []


def test_search_crawled_records_ranks_matches_and_cleans_snippets(tmp_path: Path):
    config_dir, data_dir = make_env(tmp_path)
    result = search_crawled_records(
        data_dir,
        "Renesas Vietnam semiconductor investment",
        config_dir=config_dir,
    )
    assert result["tokens"] == [
        "renesas",
        "vietnam",
        "semiconductor",
        "investment",
    ]
    by_title = {record["title"]: record for record in result["records"]}
    assert set(by_title) == {
        "Renesas opens Vietnam semiconductor design center",
        "Vietnam semiconductor investment report",
    }
    renesas = by_title["Renesas opens Vietnam semiconductor design center"]
    assert renesas["source_name"] == "Chip News"
    assert renesas["snippet"] == "Renesas expands chip design in Vietnam."
    assert renesas["url"] == "https://example.com/renesas-vn"
    assert result["total_records"] == 3
    assert result["matched_records"] == 2
    assert result["token_coverage"] == 1.0
    assert result["insufficient"] is False
    assert all(not key.startswith("_") for record in result["records"] for key in record)


def test_search_marks_insufficient_evidence_for_missing_or_thin_queries(tmp_path: Path):
    config_dir, data_dir = make_env(tmp_path)
    missing = search_crawled_records(
        data_dir, "quantum unicorn", config_dir=config_dir
    )
    assert missing["records"] == []
    assert missing["insufficient"] is True

    thin = search_crawled_records(
        data_dir, "Renesas Mars mission", config_dir=config_dir
    )
    assert len(thin["records"]) == 1
    assert thin["insufficient"] is True


async def test_answer_question_uses_llm_with_evidence_and_localized_prompts(
    tmp_path: Path,
):
    config_dir, data_dir = make_env(tmp_path)
    llm = FakeLLM("Renesas is expanding chip design in Vietnam.")
    result = await answer_question(
        config_dir,
        data_dir,
        "What is Renesas doing in Vietnam?",
        language="en",
        llm=llm,
    )
    assert result["answer"] == "Renesas is expanding chip design in Vietnam."
    assert result["model"] == "fake-model"
    assert result["records"]
    assert result["insufficient"] is True  # one strong record -> still thin
    assert len(llm.calls) == 1
    assert llm.calls[0]["session_id"] == "jarvis-ask-en"
    system_prompt = llm.calls[0]["messages"][0]["content"]
    user_prompt = llm.calls[0]["messages"][1]["content"]
    assert "Write your answer in English." in system_prompt
    assert "Question: What is Renesas doing in Vietnam?" in user_prompt
    assert "Renesas opens Vietnam semiconductor design center" in user_prompt

    vi_llm = FakeLLM("Renesas đang mở rộng thiết kế chip tại Việt Nam.")
    vi_result = await answer_question(
        config_dir,
        data_dir,
        "Renesas đang làm gì tại Việt Nam?",
        language="vi",
        llm=vi_llm,
    )
    assert vi_result["answer"] == "Renesas đang mở rộng thiết kế chip tại Việt Nam."
    assert vi_llm.calls[0]["session_id"] == "jarvis-ask-vi"
    assert "tiếng Việt" in vi_llm.calls[0]["messages"][0]["content"]
    assert "Câu hỏi:" in vi_llm.calls[0]["messages"][1]["content"]


async def test_answer_question_without_matches_skips_llm(tmp_path: Path):
    config_dir, data_dir = make_env(tmp_path)
    llm = FakeLLM()
    result = await answer_question(
        config_dir, data_dir, "quantum unicorn", language="en", llm=llm
    )
    assert llm.calls == []
    assert result["model"] is None
    assert result["insufficient"] is True
    assert "couldn't find relevant records" in result["answer"]

    vi_result = await answer_question(
        config_dir, data_dir, "quantum unicorn", language="vi", llm=llm
    )
    assert llm.calls == []
    assert "chưa tìm thấy bản ghi" in vi_result["answer"]


async def test_answer_question_validates_input_and_empty_llm_response(tmp_path: Path):
    config_dir, data_dir = make_env(tmp_path)
    with pytest.raises(QAError, match="must not be empty"):
        await answer_question(config_dir, data_dir, "   ", llm=FakeLLM())
    with pytest.raises(QAError, match="at most"):
        await answer_question(config_dir, data_dir, "x" * 1001, llm=FakeLLM())
    with pytest.raises(QAError, match="unsupported QA language"):
        await answer_question(
            config_dir, data_dir, "Renesas Vietnam", language="fr", llm=FakeLLM()
        )
    with pytest.raises(QAError, match="empty answer"):
        await answer_question(
            config_dir,
            data_dir,
            "Renesas Vietnam",
            llm=FakeLLM("   "),
        )


def test_answer_question_sync_wrapper(tmp_path: Path):
    config_dir, data_dir = make_env(tmp_path)
    result = answer_question_sync(
        config_dir,
        data_dir,
        "Mini PC review",
        llm=FakeLLM("A compact mini PC."),
    )
    assert result["answer"] == "A compact mini PC."
    assert result["records"]
    assert result["records"][0]["title"] == "Mini PC review: compact desktop"

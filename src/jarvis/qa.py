"""Grounded question answering over already-crawled records."""

from __future__ import annotations

import asyncio
import html
import json
import math
import os
import re
import unicodedata
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jarvis.brain.client import LLMClient, create_llm_client
from jarvis.config.loader import ConfigError, load_settings, load_sources
from jarvis.pipeline.store import FilesystemStore, StoreError

SUPPORTED_QA_LANGUAGES = ("en", "vi")
MIN_EVIDENCE_RECORDS = 2
MIN_TOKEN_COVERAGE = 0.5
MAX_QUESTION_CHARS = 1000
DEFAULT_EVIDENCE_LIMIT = 18
MAX_PER_SOURCE = 4
MAX_SNIPPET_CHARS = 420
MAX_CONTEXT_CHARS = 14000

TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9+#._-]*")
HTML_TAG_RE = re.compile(r"<[^>]+>")
WHITESPACE_RE = re.compile(r"\s+")

TITLE_FIELDS = ("title", "name", "headline", "crate_id", "cve_id", "ghsa_id", "doi")
URL_FIELDS = ("url", "html_url", "link", "paper_id", "permalink")
SUMMARY_FIELDS = ("summary", "description", "abstract", "content", "selftext", "text")
META_FIELDS = (
    "category",
    "tags",
    "job_type",
    "company",
    "company_name",
    "author",
    "location",
    "region",
    "subreddit",
    "flair",
)

STOPWORDS = {
    # English
    "a",
    "an",
    "and",
    "any",
    "are",
    "about",
    "as",
    "at",
    "be",
    "been",
    "by",
    "can",
    "could",
    "data",
    "did",
    "do",
    "does",
    "doing",
    "done",
    "find",
    "for",
    "from",
    "had",
    "has",
    "have",
    "how",
    "i",
    "in",
    "info",
    "information",
    "is",
    "it",
    "latest",
    "me",
    "my",
    "new",
    "news",
    "of",
    "on",
    "or",
    "please",
    "recent",
    "show",
    "tell",
    "that",
    "the",
    "their",
    "there",
    "these",
    "this",
    "to",
    "was",
    "were",
    "what",
    "whats",
    "when",
    "where",
    "which",
    "who",
    "why",
    "with",
    "would",
    "you",
    # Vietnamese (diacritic-folded forms)
    # Note: "ai" is kept searchable because it is a meaningful tech term
    # (artificial intelligence) as well as a Vietnamese pronoun.
    "ban",
    "bao",
    "cac",
    "cho",
    "co",
    "cua",
    "dang",
    "day",
    "de",
    "den",
    "du",
    "duoc",
    "gi",
    "hoi",
    "khong",
    "la",
    "biet",
    "hay",
    "lam",
    "lieu",
    "luon",
    "muon",
    "nay",
    "tai",
    "ma",
    "moi",
    "mot",
    "nao",
    "nhat",
    "nhung",
    "o",
    "qua",
    "sao",
    "thi",
    "thong",
    "tin",
    "toi",
    "trong",
    "tu",
    "va",
    "van",
    "ve",
    "vi",
    "voi",
    "xem",
}

SYSTEM_PROMPTS: dict[str, str] = {
    "en": """\
You are J.A.R.V.I.S., answering the owner's question using ONLY the crawled data \
records provided below. These records were collected from public sources by the \
observatory's crawler workers.

Rules:
- Ground every statement in the provided crawled records. Do not use outside \
knowledge, do not invent facts, numbers, quotes, or URLs.
- Cite the source id/source name and include the record's Markdown link when a URL \
is available.
- Be concise (under ~250 words) and use clear Markdown.
- If the provided records only partially answer the question or the evidence is thin, \
say so plainly instead of guessing.
- If the evidence is insufficient, tell the owner they can ask the brain to crawl more \
data about the question.
- Write your answer in English.
""",
    "vi": """\
Bạn là J.A.R.V.I.S., trả lời câu hỏi của chủ sở hữu CHỈ dựa trên các bản ghi dữ liệu đã \
thu thập được cung cấp bên dưới. Đây là các bản ghi công khai do worker của đài quan sát \
thu thập.

Quy tắc:
- Mọi nhận định phải dựa trên các bản ghi được cung cấp. Không dùng kiến thức bên ngoài, \
không bịa đặt sự kiện, số liệu, trích dẫn hoặc URL.
- Trích dẫn mã/tên nguồn và kèm liên kết Markdown của bản ghi nếu có URL.
- Trả lời ngắn gọn (dưới ~250 từ), dùng Markdown rõ ràng.
- Nếu các bản ghi chỉ trả lời được một phần hoặc dẫn chứng còn mỏng, hãy nói rõ thay vì \
suy đoán.
- Nếu dẫn chứng chưa đủ, hãy cho chủ sở hữu biết họ có thể yêu cầu bộ não thu thập thêm \
dữ liệu về câu hỏi này.
- Viết câu trả lời bằng tiếng Việt.
""",
}

NO_RECORDS_ANSWER: dict[str, str] = {
    "en": (
        "I couldn't find relevant records in the crawled data for this question yet. "
        "You can ask the brain to crawl more data about it using the option below."
    ),
    "vi": (
        "Tôi chưa tìm thấy bản ghi phù hợp trong dữ liệu đã thu thập cho câu hỏi này. "
        "Bạn có thể yêu cầu bộ não thu thập thêm dữ liệu bằng tùy chọn bên dưới."
    ),
}


class QAError(RuntimeError):
    """Raised when a question cannot be answered from crawled records."""


def normalize_qa_language(language: str | None) -> str:
    value = str(language or "en").strip().lower()
    if value not in SUPPORTED_QA_LANGUAGES:
        raise QAError(f"unsupported QA language: {language!r}")
    return value


def fold_text(value: Any) -> str:
    text = str(value or "").lower().replace("đ", "d")
    normalized = unicodedata.normalize("NFKD", text)
    return "".join(char for char in normalized if not unicodedata.combining(char))


def tokenize_question(question: str) -> list[str]:
    tokens: list[str] = []
    for raw in TOKEN_RE.findall(fold_text(question)):
        token = raw.strip("._-")
        if len(token) < 2 or token in STOPWORDS or token in tokens:
            continue
        tokens.append(token)
        if len(tokens) >= 12:
            break
    return tokens


def _first_scalar(data: Mapping[str, Any], fields: tuple[str, ...]) -> str:
    for field in fields:
        value = data.get(field)
        if isinstance(value, (str, int, float)) and str(value).strip():
            return str(value).strip()
    return ""


def _clean_snippet(value: str, *, limit: int = MAX_SNIPPET_CHARS) -> str:
    text = html.unescape(HTML_TAG_RE.sub(" ", value))
    text = WHITESPACE_RE.sub(" ", text).strip()
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def _record_brief(
    record: Mapping[str, Any],
    *,
    source_id: str,
    source_name: str,
    snippet_chars: int = MAX_SNIPPET_CHARS,
) -> dict[str, Any]:
    data = record.get("data")
    data_map: Mapping[str, Any] = data if isinstance(data, Mapping) else {}
    title = _first_scalar(data_map, TITLE_FIELDS) or str(record.get("id") or "")
    url = _first_scalar(data_map, URL_FIELDS)
    summary = _first_scalar(data_map, SUMMARY_FIELDS)
    meta_values: list[str] = []
    for field in META_FIELDS:
        value = data_map.get(field)
        if isinstance(value, (str, int, float)):
            meta_values.append(str(value))
        elif isinstance(value, list):
            meta_values.extend(str(item) for item in value if isinstance(item, (str, int, float)))
    title_folded = fold_text(title)
    meta_folded = fold_text(" ".join(meta_values))
    all_text = json.dumps(data_map, ensure_ascii=False, default=str)[:6000]
    all_folded = fold_text(all_text)
    published_at = _first_scalar(
        data_map, ("published_at", "created_at", "updated_at", "pubDate", "date")
    )
    return {
        "record_id": record.get("id"),
        "source_id": source_id,
        "source_name": source_name,
        "title": title,
        "url": url or None,
        "published_at": published_at or None,
        "collected_at": record.get("collected_at"),
        "snippet": _clean_snippet(summary, limit=snippet_chars),
        "score": 0,
        "_title_f": title_folded,
        "_meta_f": meta_folded,
        "_all_f": all_folded,
        "_matched_tokens": set(),
    }


def _score_record(
    tokens: list[str], title_folded: str, meta_folded: str, all_folded: str
) -> tuple[int, set[str]]:
    score = 0
    matched: set[str] = set()
    for token in tokens:
        token_score = 0
        if token in title_folded:
            token_score = 6
        elif token in meta_folded:
            token_score = 3
        elif token in all_folded:
            token_score = 1
        if token_score:
            score += token_score
            matched.add(token)
    return score, matched


def search_crawled_records(
    data_dir: Path,
    question: str,
    *,
    config_dir: Path | None = None,
    limit: int = DEFAULT_EVIDENCE_LIMIT,
    max_per_source: int = MAX_PER_SOURCE,
) -> dict[str, Any]:
    """Keyword-search stored records across all sources and rank by relevance."""
    tokens = tokenize_question(question)
    empty_result: dict[str, Any] = {
        "question": question,
        "tokens": tokens,
        "records": [],
        "matched_records": 0,
        "total_records": 0,
        "token_coverage": 0.0,
        "insufficient": True,
    }
    if not tokens:
        return empty_result

    source_names: dict[str, str] = {}
    if config_dir is not None:
        try:
            source_names = {source.id: source.name for source in load_sources(Path(config_dir))}
        except ConfigError:
            source_names = {}

    store = FilesystemStore(Path(data_dir))
    counts = store.counts()
    total_records = 0
    matched_records = 0
    per_source: list[list[dict[str, Any]]] = []
    for source_id in sorted(counts):
        try:
            records = store.read_records(source_id)
        except StoreError:
            continue
        total_records += len(records)
        candidates: list[dict[str, Any]] = []
        for record in records:
            brief = _record_brief(
                record,
                source_id=source_id,
                source_name=source_names.get(source_id, source_id),
            )
            score, matched = _score_record(
                tokens, brief["_title_f"], brief["_meta_f"], brief["_all_f"]
            )
            if score <= 0:
                continue
            matched_records += 1
            brief["score"] = score
            brief["_matched_tokens"] = matched
            candidates.append(brief)
        if candidates:
            candidates.sort(
                key=lambda item: (item["score"], str(item.get("collected_at") or "")),
                reverse=True,
            )
            per_source.append(candidates[: max(1, max_per_source)])

    merged = [item for group in per_source for item in group]
    merged.sort(
        key=lambda item: (item["score"], str(item.get("collected_at") or "")),
        reverse=True,
    )
    selected = merged[: max(1, limit)]
    required_tokens = (
        1 if len(tokens) <= 1 else max(2, math.ceil(len(tokens) * MIN_TOKEN_COVERAGE))
    )
    covered_tokens: set[str] = set()
    strong_matches = 0
    cleaned_records: list[dict[str, Any]] = []
    for item in selected:
        matched_tokens = item.get("_matched_tokens") or set()
        covered_tokens.update(matched_tokens)
        if len(matched_tokens) >= required_tokens:
            strong_matches += 1
        cleaned_records.append(
            {key: value for key, value in item.items() if not key.startswith("_")}
        )
    coverage = len(covered_tokens) / len(tokens) if tokens else 0.0
    insufficient = (
        not cleaned_records
        or strong_matches < MIN_EVIDENCE_RECORDS
        or coverage < MIN_TOKEN_COVERAGE
    )
    return {
        "question": question,
        "tokens": tokens,
        "records": cleaned_records,
        "matched_records": matched_records,
        "strong_matches": strong_matches,
        "total_records": total_records,
        "token_coverage": round(coverage, 3),
        "insufficient": insufficient,
    }


def build_answer_messages(
    question: str,
    records: list[dict[str, Any]],
    *,
    language: str = "en",
) -> list[dict[str, Any]]:
    lang = normalize_qa_language(language)
    context_records: list[dict[str, Any]] = []
    used_chars = 0
    fields = (
        "source_id",
        "source_name",
        "title",
        "url",
        "published_at",
        "collected_at",
        "snippet",
    )
    for record in records:
        entry = {
            field: record.get(field)
            for field in fields
            if record.get(field) not in (None, "")
        }
        rendered = json.dumps(entry, ensure_ascii=False, default=str)
        if context_records and used_chars + len(rendered) > MAX_CONTEXT_CHARS:
            break
        context_records.append(entry)
        used_chars += len(rendered)
    context_text = json.dumps(context_records, ensure_ascii=False, indent=2, default=str)
    if lang == "vi":
        user_content = (
            f"Câu hỏi: {question}\n\n"
            f"Các bản ghi đã thu thập (JSON, xếp theo độ liên quan):\n{context_text}"
        )
    else:
        user_content = (
            f"Question: {question}\n\n"
            f"Crawled records (JSON, ranked by relevance):\n{context_text}"
        )
    return [
        {"role": "system", "content": SYSTEM_PROMPTS[lang]},
        {"role": "user", "content": user_content},
    ]


async def answer_question(
    config_dir: Path,
    data_dir: Path,
    question: str,
    *,
    language: str = "en",
    llm: LLMClient | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    cleaned = str(question or "").strip()
    if not cleaned:
        raise QAError("question must not be empty")
    if len(cleaned) > MAX_QUESTION_CHARS:
        raise QAError(f"question must be at most {MAX_QUESTION_CHARS} characters")
    lang = normalize_qa_language(language)
    search = search_crawled_records(
        Path(data_dir), cleaned, config_dir=Path(config_dir)
    )
    searched_at = datetime.now(UTC).isoformat()
    base_result = {
        "question": cleaned,
        "language": lang,
        "tokens": search["tokens"],
        "records": search["records"],
        "matched_records": search["matched_records"],
        "total_records": search["total_records"],
        "token_coverage": search["token_coverage"],
        "insufficient": search["insufficient"],
        "searched_at": searched_at,
    }
    if not search["records"]:
        return {**base_result, "answer": NO_RECORDS_ANSWER[lang], "model": None}

    settings = load_settings(Path(config_dir))
    client = llm or create_llm_client(
        settings.brain, env if env is not None else os.environ
    )
    response = await client.chat(
        build_answer_messages(cleaned, search["records"], language=lang),
        session_id=f"jarvis-ask-{lang}",
    )
    answer = (response.content or "").strip()
    if not answer:
        raise QAError("the LLM returned an empty answer")
    model = getattr(client, "last_model_used", None) or settings.brain.model
    return {**base_result, "answer": answer, "model": model}


def answer_question_sync(
    config_dir: Path,
    data_dir: Path,
    question: str,
    *,
    language: str = "en",
    llm: LLMClient | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Synchronous wrapper for CLI and scripting callers."""
    return asyncio.run(
        answer_question(
            config_dir,
            data_dir,
            question,
            language=language,
            llm=llm,
            env=env,
        )
    )

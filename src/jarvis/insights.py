"""Daily insight generation: LLM briefings synthesized from stored records."""

from __future__ import annotations

import asyncio
import html
import json
import os
import re
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from jarvis.brain.client import LLMClient, create_llm_client
from jarvis.config.loader import ConfigError, load_settings, load_sources
from jarvis.pipeline.store import FilesystemStore, StoreError
from jarvis.runs import RunStore

INSIGHT_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
HTML_TAG_RE = re.compile(r"<[^>]+>")
WHITESPACE_RE = re.compile(r"\s+")

MAX_RECORD_TITLE_CHARS = 200
MAX_RECORD_URL_CHARS = 300
MAX_RECORD_EXCERPT_CHARS = 240
MAX_PAYLOAD_RECORD_CHARS = 28000
MAX_FAILED_RUNS = 10

TITLE_FIELDS = ("title", "name", "headline", "crate_id", "cve_id", "ghsa_id", "doi")
URL_FIELDS = ("url", "html_url", "link", "paper_id")
DATE_FIELDS = ("published_at", "created_at", "updated_at", "date")
EXCERPT_FIELDS = ("summary", "description", "abstract", "content", "selftext", "text")

SYSTEM_PROMPT = """\
You are the J.A.R.V.I.S. daily analyst. You write the daily insight briefing for the owner \
of a personal data-collection observatory. The input is a JSON payload of records that \
crawler workers stored from public sources, plus source and crawl-run statistics.

Rules:
- Ground every statement in the supplied payload. Never invent facts, numbers, quotes, \
or URLs. If the data is thin or empty, say so plainly.
- Be concise and useful: surface what actually changed or matters today, not a restatement \
of every record.
- Return GitHub-flavored Markdown, under ~350 words, with this structure:
  1. A single short headline as a level-3 heading (`### ...`).
  2. `**In brief**` — 3-5 bullet points covering the most important developments across \
sources, naming the sources.
  3. `**Themes**` — 2-4 bullets identifying patterns or connections across sources.
  4. `**Worth a look**` — up to 5 notable items as bullets, each with the item title and a \
markdown link when a URL is present.
  5. `**Data notes**` — only when relevant: failed crawls, quiet sources, or fallback to \
older records visible in the payload.
Write in English.
"""


VIETNAMESE_SYSTEM_PROMPT = """\
Bạn là chuyên viên phân tích hằng ngày của J.A.R.V.I.S. Bạn viết bản góc nhìn hằng ngày \
cho chủ sở hữu đài quan sát thu thập dữ liệu cá nhân. Đầu vào là một payload JSON gồm các \
bản ghi mà worker thu thập từ các nguồn công khai, kèm thống kê nguồn và lượt thu thập.

Quy tắc:
- Mọi nhận định phải dựa trên payload được cung cấp. Không bịa đặt sự kiện, số liệu, \
trích dẫn hoặc URL. Nếu dữ liệu mỏng hoặc trống, hãy nói rõ điều đó.
- Ngắn gọn và hữu ích: nêu những gì thực sự thay đổi hoặc đáng chú ý hôm nay, không liệt kê \
lại toàn bộ bản ghi.
- Trả về Markdown chuẩn GitHub, dưới ~350 từ, với cấu trúc:
  1. Một tiêu đề ngắn dạng tiêu đề cấp 3 (`### ...`).
  2. `**Tóm tắt**` — 3-5 gạch đầu dòng về các diễn biến quan trọng nhất trên các nguồn, \
nêu rõ tên nguồn.
  3. `**Chủ đề**` — 2-4 gạch đầu dòng nêu xu hướng hoặc mối liên hệ giữa các nguồn.
  4. `**Đáng chú ý**` — tối đa 5 mục nổi bật dạng gạch đầu dòng, mỗi mục có tiêu đề và liên \
kết Markdown nếu có URL.
  5. `**Ghi chú dữ liệu**` — chỉ khi cần: lượt thu thập lỗi, nguồn ít dữ liệu hoặc việc \
phải dùng bản ghi cũ hơn.
Viết bằng tiếng Việt.
"""

SYSTEM_PROMPTS: dict[str, str] = {
    "en": SYSTEM_PROMPT,
    "vi": VIETNAMESE_SYSTEM_PROMPT,
}

SUPPORTED_INSIGHT_LANGUAGES = ("en", "vi")

NO_DATA_CONTENT: dict[str, dict[str, str]] = {
    "en": {
        "headline": "No records collected yet",
        "content": (
            "_No records have been collected yet. Once workers crawl data, "
            "regenerate this insight._"
        ),
    },
    "vi": {
        "headline": "Chưa có bản ghi nào được thu thập",
        "content": (
            "_Chưa có bản ghi nào được thu thập. Khi worker thu thập dữ liệu, "
            "hãy tạo lại góc nhìn này._"
        ),
    },
}


class InsightError(RuntimeError):
    """Raised when a daily insight cannot be generated or stored."""


def normalize_insight_language(language: str | None) -> str:
    value = str(language or "en").strip().lower()
    if value not in SUPPORTED_INSIGHT_LANGUAGES:
        raise InsightError(f"unsupported insight language: {language!r}")
    return value


class InsightStore:
    """Persistent daily insights stored as JSON under `<data_dir>/insights/`."""

    def __init__(self, data_dir: Path) -> None:
        self.root = Path(data_dir) / "insights"

    def _path(self, date_key: str) -> Path:
        if not INSIGHT_DATE_RE.fullmatch(str(date_key)):
            raise InsightError(f"invalid insight date: {date_key!r}")
        return self.root / f"insight-{date_key}.json"

    def save(self, record: dict[str, Any]) -> dict[str, Any]:
        path = self._path(str(record.get("date") or ""))
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".json.tmp")
        temp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(path)
        return record

    def get(self, date_key: str) -> dict[str, Any] | None:
        path = self._path(str(date_key))
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return data if isinstance(data, dict) else None

    def _paths_newest_first(self) -> list[Path]:
        if not self.root.exists():
            return []
        return sorted(self.root.glob("insight-*.json"), key=lambda path: path.stem, reverse=True)

    def latest(self) -> dict[str, Any] | None:
        for path in self._paths_newest_first():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(data, dict):
                return data
        return None

    def recent(self, limit: int = 14) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        for path in self._paths_newest_first():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(data, dict):
                records.append(data)
            if len(records) >= limit:
                break
        return records


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _clean_text(value: Any, *, limit: int) -> str:
    if value is None:
        return ""
    text = value if isinstance(value, str) else str(value)
    text = html.unescape(HTML_TAG_RE.sub(" ", text))
    text = WHITESPACE_RE.sub(" ", text).strip()
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def _first_field(data: Mapping[str, Any], names: tuple[str, ...]) -> str:
    for name in names:
        value = data.get(name)
        if isinstance(value, (str, int, float)) and str(value).strip():
            return str(value).strip()
    return ""


def _record_brief(record: Mapping[str, Any], *, excerpt_chars: int) -> dict[str, Any] | None:
    data = record.get("data")
    if not isinstance(data, Mapping):
        return None
    title = _first_field(data, TITLE_FIELDS)
    excerpt = _first_field(data, EXCERPT_FIELDS)
    url = _first_field(data, URL_FIELDS)
    if not (title or excerpt or url):
        return None
    brief: dict[str, Any] = {"source_id": record.get("source_id")}
    if title:
        brief["title"] = _clean_text(title, limit=MAX_RECORD_TITLE_CHARS)
    if url:
        brief["url"] = url[:MAX_RECORD_URL_CHARS]
    published = _first_field(data, DATE_FIELDS)
    if published:
        brief["published_at"] = published[:80]
    collected = record.get("collected_at")
    if isinstance(collected, str) and collected:
        brief["collected_at"] = collected[:40]
    if excerpt:
        brief["summary"] = _clean_text(excerpt, limit=excerpt_chars)
    return brief


def build_insight_payload(
    data_dir: Path,
    config_dir: Path | None = None,
    *,
    now: datetime | None = None,
    lookback_hours: int = 24,
    max_records_per_source: int = 10,
    max_total_records: int = 120,
    excerpt_chars: int = MAX_RECORD_EXCERPT_CHARS,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Collect records and run statistics into a bounded LLM payload plus stats."""
    period_end = (now or datetime.now(UTC)).astimezone(UTC)
    period_start = period_end - timedelta(hours=lookback_hours)

    configured: dict[str, Any] = {}
    if config_dir is not None:
        try:
            configured = {source.id: source for source in load_sources(Path(config_dir))}
        except ConfigError:
            configured = {}

    store = FilesystemStore(Path(data_dir))
    counts = store.counts()
    source_ids = sorted(set(counts) | set(configured))

    source_entries: dict[str, list[tuple[datetime, dict[str, Any]]]] = {}
    in_window_by_source: dict[str, int] = {}
    source_stats: list[dict[str, Any]] = []
    read_errors: list[dict[str, str]] = []
    records_total = 0
    records_in_window = 0
    for source_id in source_ids:
        try:
            records = store.read_records(source_id)
        except StoreError as exc:
            read_errors.append({"source_id": source_id, "error": str(exc)[:160]})
            records = []
        entries: list[tuple[datetime, dict[str, Any]]] = []
        in_window = 0
        for record in records:
            timestamp = _parse_time(record.get("collected_at"))
            if timestamp is not None and timestamp >= period_start:
                in_window += 1
            entries.append((timestamp or datetime.min.replace(tzinfo=UTC), record))
        entries.sort(key=lambda item: item[0], reverse=True)
        source = configured.get(source_id)
        source_entries[source_id] = entries
        in_window_by_source[source_id] = in_window
        records_total += len(records)
        records_in_window += in_window
        source_stats.append(
            {
                "id": source_id,
                "name": getattr(source, "name", None) or source_id,
                "enabled": bool(getattr(source, "enabled", True)),
                "mode": getattr(source, "mode", None),
                "records_total": len(records),
                "records_in_window": in_window,
            }
        )

    fallback_to_recent = records_in_window == 0 and records_total > 0
    per_source_briefs: dict[str, list[dict[str, Any]]] = {}
    for source_id in source_ids:
        entries = source_entries.get(source_id, [])
        if not fallback_to_recent:
            entries = [item for item in entries if item[0] >= period_start]
        briefs: list[dict[str, Any]] = []
        for _, record in entries[:max_records_per_source]:
            brief = _record_brief(record, excerpt_chars=excerpt_chars)
            if brief is not None:
                briefs.append(brief)
        if briefs:
            per_source_briefs[source_id] = briefs

    selected: list[dict[str, Any]] = []
    used_chars = 0
    depth = 0
    while len(selected) < max_total_records:
        progressed = False
        for source_id in source_ids:
            briefs = per_source_briefs.get(source_id, [])
            if depth >= len(briefs):
                continue
            brief = briefs[depth]
            size = len(json.dumps(brief, ensure_ascii=False))
            if selected and used_chars + size > MAX_PAYLOAD_RECORD_CHARS:
                continue
            selected.append(brief)
            used_chars += size
            progressed = True
            if len(selected) >= max_total_records:
                break
        if not progressed:
            break
        depth += 1

    run_store = RunStore(Path(data_dir))
    window_runs: list[dict[str, Any]] = []
    for run in run_store.recent_runs(limit=2000):
        started = _parse_time(run.get("started_at"))
        if started is None or started >= period_start:
            window_runs.append(run)
    failed_runs = [run for run in window_runs if run.get("status") == "failed"]

    payload = {
        "date": period_end.strftime("%Y-%m-%d"),
        "window": {
            "start": period_start.isoformat(),
            "end": period_end.isoformat(),
            "hours": lookback_hours,
            "fallback_to_recent": fallback_to_recent,
        },
        "sources": source_stats,
        "run_health": {
            "runs_in_window": len(window_runs),
            "ok": sum(1 for run in window_runs if run.get("status") == "ok"),
            "failed": len(failed_runs),
            "failed_runs": [
                {
                    "source_id": run.get("source_id"),
                    "error": _clean_text(run.get("error"), limit=160),
                }
                for run in failed_runs[:MAX_FAILED_RUNS]
            ],
            "read_errors": read_errors,
        },
        "records": selected,
    }
    stats = {
        "sources": len(source_ids),
        "sources_with_records": sum(1 for item in source_stats if item["records_total"] > 0),
        "records_total": records_total,
        "records_in_window": records_in_window,
        "records_used": len(selected),
        "runs_in_window": len(window_runs),
        "runs_failed": len(failed_runs),
        "fallback_to_recent": fallback_to_recent,
        "lookback_hours": lookback_hours,
    }
    return payload, stats


def build_insight_messages(
    date_key: str, payload: Mapping[str, Any], *, language: str = "en"
) -> list[dict[str, Any]]:
    lang = normalize_insight_language(language)
    payload_text = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
    if lang == "vi":
        user_content = (
            f"Viết góc nhìn hằng ngày cho ngày {date_key} từ dữ liệu đã thu thập sau:\n\n"
            f"{payload_text}"
        )
    else:
        user_content = (
            f"Write the daily insight for {date_key} from this collected data:\n\n"
            f"{payload_text}"
        )
    return [
        {"role": "system", "content": SYSTEM_PROMPTS[lang]},
        {"role": "user", "content": user_content},
    ]


def _extract_headline(content: str) -> str:
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        stripped = stripped.lstrip("#").strip().strip("*_ ").strip()
        if stripped:
            return stripped[:200]
    return "Daily insight"


def insight_version(
    record: Mapping[str, Any] | None, language: str = "en"
) -> dict[str, Any] | None:
    """Return the version of an insight record for `language` (legacy-safe)."""
    if not record:
        return None
    lang = normalize_insight_language(language)
    versions = record.get("versions")
    if isinstance(versions, Mapping):
        version = versions.get(lang)
        if isinstance(version, Mapping):
            return dict(version)
    if lang == "en":
        content = record.get("content")
        if isinstance(content, str) and content.strip():
            return {
                "headline": record.get("headline") or _extract_headline(content),
                "content": content,
                "generated_at": record.get("generated_at"),
                "model": record.get("model"),
            }
    return None


def _record_versions(record: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    versions: dict[str, dict[str, Any]] = {}
    if record:
        raw_versions = record.get("versions")
        if isinstance(raw_versions, Mapping):
            for key, value in raw_versions.items():
                if key in SUPPORTED_INSIGHT_LANGUAGES and isinstance(value, Mapping):
                    versions[str(key)] = dict(value)
        if not versions and isinstance(record.get("content"), str) and record["content"]:
            content = str(record["content"])
            versions["en"] = {
                "headline": record.get("headline") or _extract_headline(content),
                "content": content,
                "generated_at": record.get("generated_at"),
                "model": record.get("model"),
            }
    return versions


def _build_insight_record(
    *,
    date_key: str,
    existing: Mapping[str, Any] | None,
    language: str,
    version: Mapping[str, Any],
    window: Mapping[str, Any],
    stats: Mapping[str, Any],
) -> dict[str, Any]:
    versions = _record_versions(existing)
    versions[language] = dict(version)
    canonical = versions.get("en") or versions[language]
    return {
        "id": f"insight-{date_key}",
        "date": date_key,
        "status": "ok",
        "generated_at": canonical.get("generated_at"),
        "period_start": window.get("start"),
        "period_end": window.get("end"),
        "model": canonical.get("model"),
        "headline": canonical.get("headline"),
        "content": canonical.get("content"),
        "languages": sorted(versions),
        "versions": versions,
        "stats": dict(stats),
    }


async def generate_insight(
    config_dir: Path,
    data_dir: Path,
    *,
    force: bool = False,
    now: datetime | None = None,
    llm: LLMClient | None = None,
    env: Mapping[str, str] | None = None,
    language: str = "en",
) -> dict[str, Any]:
    """Generate (or return cached) daily insight in `language` for the date of `now`."""
    lang = normalize_insight_language(language)
    period_end = (now or datetime.now(UTC)).astimezone(UTC)
    date_key = period_end.strftime("%Y-%m-%d")
    store = InsightStore(Path(data_dir))
    existing = store.get(date_key)
    if (
        not force
        and existing is not None
        and existing.get("status") == "ok"
        and insight_version(existing, lang) is not None
    ):
        return existing

    payload, stats = build_insight_payload(
        Path(data_dir), Path(config_dir), now=period_end
    )
    window = payload["window"]
    if not payload["records"]:
        no_data = NO_DATA_CONTENT[lang]
        version = {
            "headline": no_data["headline"],
            "content": no_data["content"],
            "generated_at": period_end.isoformat(),
            "model": None,
        }
        record = _build_insight_record(
            date_key=date_key,
            existing=existing,
            language=lang,
            version=version,
            window=window,
            stats=stats,
        )
        store.save(record)
        return record

    settings = load_settings(Path(config_dir))
    client = llm or create_llm_client(settings.brain, env if env is not None else os.environ)
    session_id = (
        f"insight-{date_key}" if lang == "en" else f"insight-{date_key}-{lang}"
    )
    response = await client.chat(
        build_insight_messages(date_key, payload, language=lang),
        session_id=session_id,
    )
    content = (response.content or "").strip()
    if not content:
        raise InsightError("the LLM returned an empty insight")
    model_used = getattr(client, "last_model_used", None) or settings.brain.model
    version = {
        "headline": _extract_headline(content),
        "content": content,
        "generated_at": datetime.now(UTC).isoformat(),
        "model": model_used,
    }
    record = _build_insight_record(
        date_key=date_key,
        existing=existing,
        language=lang,
        version=version,
        window=window,
        stats=stats,
    )
    store.save(record)
    return record


def generate_insight_sync(
    config_dir: Path,
    data_dir: Path,
    *,
    force: bool = False,
    now: datetime | None = None,
    llm: LLMClient | None = None,
    env: Mapping[str, str] | None = None,
    language: str = "en",
) -> dict[str, Any]:
    """Synchronous wrapper for CLI and Streamlit callers."""
    return asyncio.run(
        generate_insight(
            config_dir,
            data_dir,
            force=force,
            now=now,
            llm=llm,
            env=env,
            language=language,
        )
    )

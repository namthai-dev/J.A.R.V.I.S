"""JSON API backing the Next.js web observatory."""

from __future__ import annotations

import csv
import io
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from jarvis.config.loader import ConfigError, load_settings
from jarvis.insights import generate_insight
from jarvis.investigations import InvestigationError
from jarvis.paths import resolve_config_dir, resolve_data_dir
from jarvis.pipeline.store import FilesystemStore, StoreError
from jarvis.qa import answer_question
from jarvis.runs import RunNotFoundError
from jarvis.web import data as web_data
from jarvis.web.i18n import DEFAULT_LANGUAGE, SUPPORTED_LANGUAGES, TRANSLATIONS

REPORT_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _paths() -> tuple[Path, Path]:
    return resolve_config_dir(None), resolve_data_dir(None)


def _error(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


async def _json_body(request: Request) -> dict[str, Any]:
    try:
        payload = await request.json()
    except (ValueError, TypeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _dashboard_payload() -> dict[str, Any]:
    config_dir, data_dir = _paths()
    dashboard = web_data.load_dashboard(config_dir, data_dir)
    settings = None
    try:
        settings = load_settings(config_dir).model_dump(mode="json")
    except ConfigError:
        settings = None
    return {
        **dashboard,
        "settings": settings,
        "config_dir": str(config_dir),
        "data_dir": str(data_dir),
    }


def _insight_payload(language: str) -> dict[str, Any]:
    config_dir, data_dir = _paths()
    language = language if language in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE
    latest = web_data.get_latest_insight(data_dir)
    today = datetime.now(UTC).strftime("%Y-%m-%d")
    version = web_data.get_insight_version(latest, language) if latest is not None else None
    shown_language = language
    if latest is not None and version is None:
        fallback = "en" if language == "vi" else "vi"
        version = web_data.get_insight_version(latest, fallback)
        if version is not None:
            shown_language = fallback

    history: list[dict[str, Any]] = []
    for item in web_data.get_recent_insights(data_dir, limit=14):
        item_version = web_data.get_insight_version(item, language)
        if item_version is None:
            fallback = "en" if language == "vi" else "vi"
            item_version = web_data.get_insight_version(item, fallback) or {}
        stats = item.get("stats") or {}
        history.append(
            {
                "date": item.get("date"),
                "generated_at": item_version.get("generated_at") or item.get("generated_at"),
                "headline": item_version.get("headline") or item.get("headline"),
                "model": item_version.get("model") or item.get("model") or "—",
                "records_used": stats.get("records_used"),
                "records_in_window": stats.get("records_in_window"),
            }
        )

    needs_generation = (
        latest is None
        or latest.get("date") != today
        or web_data.get_insight_version(latest, language) is None
    )
    return {
        "latest": latest,
        "version": version,
        "shown_language": shown_language,
        "today": today,
        "history": history,
        "needs_generation": needs_generation,
    }


async def health(_request: Request) -> JSONResponse:
    return JSONResponse({"ok": True})


async def i18n(_request: Request) -> JSONResponse:
    return JSONResponse(
        {
            "default": DEFAULT_LANGUAGE,
            "languages": SUPPORTED_LANGUAGES,
            "translations": TRANSLATIONS,
        }
    )


async def dashboard(_request: Request) -> JSONResponse:
    try:
        return JSONResponse(await run_in_threadpool(_dashboard_payload))
    except Exception as exc:  # pragma: no cover - defensive API boundary
        return _error(f"{type(exc).__name__}: {exc}", 500)


async def insight(request: Request) -> JSONResponse:
    language = request.query_params.get("language") or DEFAULT_LANGUAGE
    try:
        return JSONResponse(await run_in_threadpool(_insight_payload, language))
    except Exception as exc:
        return _error(f"{type(exc).__name__}: {exc}", 500)


async def insight_generate(request: Request) -> JSONResponse:
    body = await _json_body(request)
    language = str(body.get("language") or DEFAULT_LANGUAGE)
    if language not in SUPPORTED_LANGUAGES:
        language = DEFAULT_LANGUAGE
    force = bool(body.get("force"))
    config_dir, data_dir = _paths()
    try:
        await generate_insight(
            config_dir,
            data_dir,
            force=force,
            language=language,
        )
        return JSONResponse(await run_in_threadpool(_insight_payload, language))
    except Exception as exc:
        return _error(f"{type(exc).__name__}: {exc}", 500)


def _record_query(request: Request) -> tuple[str, str | None, int]:
    source_id = request.query_params.get("source_id") or ""
    if not web_data.SOURCE_ID_RE.fullmatch(source_id):
        raise ValueError("invalid source_id")
    search = (request.query_params.get("search") or "").strip() or None
    try:
        limit = int(request.query_params.get("limit") or 50)
    except ValueError:
        limit = 50
    limit = max(1, min(limit, 1000))
    return source_id, search, limit


async def records(request: Request) -> JSONResponse:
    try:
        source_id, search, limit = _record_query(request)
    except ValueError as exc:
        return _error(str(exc))
    _config_dir, data_dir = _paths()

    def load() -> dict[str, Any]:
        fetched = web_data.get_records(
            data_dir,
            source_id,
            search=search,
            limit=limit,
            newest_first=True,
        )
        total = FilesystemStore(Path(data_dir)).count(source_id)
        return {
            "source_id": source_id,
            "total": total,
            "shown": len(fetched),
            "records": fetched,
            "rows": web_data.flatten_records(fetched),
        }

    try:
        return JSONResponse(await run_in_threadpool(load))
    except StoreError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(f"{type(exc).__name__}: {exc}", 500)


def _csv_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return str(value)


async def records_export(request: Request) -> Response:
    try:
        source_id, search, limit = _record_query(request)
    except ValueError as exc:
        return _error(str(exc))
    export_format = (request.query_params.get("format") or "json").lower()
    if export_format not in {"csv", "json"}:
        return _error("format must be csv or json")
    _config_dir, data_dir = _paths()
    try:
        fetched = await run_in_threadpool(
            web_data.get_records,
            data_dir,
            source_id,
            search=search,
            limit=limit,
            newest_first=True,
        )
    except StoreError as exc:
        return _error(str(exc), 400)
    if export_format == "json":
        body = json.dumps(fetched, ensure_ascii=False, indent=2)
        media_type = "application/json"
    else:
        rows = await run_in_threadpool(web_data.flatten_records, fetched)
        fieldnames: list[str] = []
        seen: set[str] = set()
        for row in rows:
            for key in row:
                if key not in seen:
                    seen.add(key)
                    fieldnames.append(key)
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _csv_cell(row.get(key)) for key in fieldnames})
        body = buffer.getvalue()
        media_type = "text/csv; charset=utf-8"
    response = Response(body, media_type=media_type)
    response.headers["Content-Disposition"] = (
        f'attachment; filename="jarvis_{source_id}.{export_format}"'
    )
    return response


async def runs(request: Request) -> JSONResponse:
    _config_dir, data_dir = _paths()
    source_id = request.query_params.get("source_id") or None
    status_filter = request.query_params.get("status") or None
    try:
        limit = int(request.query_params.get("limit") or 100)
    except ValueError:
        limit = 100
    limit = max(1, min(limit, 1000))
    try:
        payload = await run_in_threadpool(
            web_data.get_runs,
            data_dir,
            limit=limit,
            source_id=source_id,
            status=status_filter,
        )
        return JSONResponse({"runs": payload})
    except Exception as exc:
        return _error(f"{type(exc).__name__}: {exc}", 500)


async def run_detail(request: Request) -> JSONResponse:
    run_id = request.path_params.get("run_id") or ""
    if not REPORT_ID_RE.fullmatch(run_id):
        return _error("invalid run_id")
    _config_dir, data_dir = _paths()
    try:
        return JSONResponse(await run_in_threadpool(web_data.get_run_detail, data_dir, run_id))
    except RunNotFoundError as exc:
        return _error(str(exc), 404)
    except Exception as exc:
        return _error(f"{type(exc).__name__}: {exc}", 500)


async def brain_cycles(_request: Request) -> JSONResponse:
    _config_dir, data_dir = _paths()
    try:
        return JSONResponse(await run_in_threadpool(web_data.load_brain_cycles, data_dir))
    except Exception as exc:
        return _error(f"{type(exc).__name__}: {exc}", 500)


async def cycle_detail(request: Request) -> JSONResponse:
    cycle_id = request.path_params.get("cycle_id") or ""
    if not REPORT_ID_RE.fullmatch(cycle_id):
        return _error("invalid cycle_id")
    _config_dir, data_dir = _paths()
    try:
        return JSONResponse(await run_in_threadpool(web_data.get_cycle_detail, data_dir, cycle_id))
    except Exception as exc:
        return _error(f"{type(exc).__name__}: {exc}", 500)


async def investigations(request: Request) -> JSONResponse:
    _config_dir, data_dir = _paths()
    try:
        limit = int(request.query_params.get("limit") or 12)
    except ValueError:
        limit = 12
    limit = max(1, min(limit, 100))
    try:
        return JSONResponse(
            await run_in_threadpool(web_data.get_recent_investigations, data_dir, limit=limit)
        )
    except Exception as exc:
        return _error(f"{type(exc).__name__}: {exc}", 500)


async def investigation_create(request: Request) -> JSONResponse:
    body = await _json_body(request)
    topic = str(body.get("topic") or "").strip()
    if not topic:
        return _error("topic must not be empty")
    _config_dir, data_dir = _paths()
    try:
        record = await run_in_threadpool(
            web_data.submit_investigation_request, data_dir, topic
        )
        return JSONResponse(record, status_code=201)
    except InvestigationError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(f"{type(exc).__name__}: {exc}", 500)


async def investigation_detail(request: Request) -> JSONResponse:
    request_id = request.path_params.get("request_id") or ""
    _config_dir, data_dir = _paths()
    record = await run_in_threadpool(web_data.get_investigation_request, data_dir, request_id)
    if record is None:
        return _error("investigation request not found", 404)
    return JSONResponse(record)


async def ask(request: Request) -> JSONResponse:
    body = await _json_body(request)
    question = str(body.get("question") or "").strip()
    if not question:
        return _error("question must not be empty")
    language = str(body.get("language") or DEFAULT_LANGUAGE)
    if language not in SUPPORTED_LANGUAGES:
        language = DEFAULT_LANGUAGE
    config_dir, data_dir = _paths()
    try:
        result = await answer_question(
            config_dir,
            data_dir,
            question,
            language=language,
        )
        return JSONResponse(result)
    except Exception as exc:
        return _error(f"{type(exc).__name__}: {exc}", 500)


async def source_yaml(request: Request) -> JSONResponse:
    source_id = request.path_params.get("source_id") or ""
    config_dir, _data_dir = _paths()
    yaml_text = await run_in_threadpool(web_data.get_source_yaml, config_dir, source_id)
    if yaml_text is None:
        return _error("source YAML not found", 404)
    return JSONResponse({"source_id": source_id, "yaml": yaml_text})


async def settings_yaml(_request: Request) -> JSONResponse:
    config_dir, _data_dir = _paths()
    yaml_text = await run_in_threadpool(web_data.get_settings_yaml, config_dir)
    if yaml_text is None:
        return _error("settings file not found", 404)
    return JSONResponse({"yaml": yaml_text})


async def logs(request: Request) -> JSONResponse:
    _config_dir, data_dir = _paths()
    try:
        tail = int(request.query_params.get("tail") or 80)
    except ValueError:
        tail = 80
    tail = max(1, min(tail, 500))
    try:
        payload = await run_in_threadpool(web_data.get_logs, data_dir, tail=tail)
        return JSONResponse(payload)
    except Exception as exc:
        return _error(f"{type(exc).__name__}: {exc}", 500)


routes = [
    Route("/api/health", health),
    Route("/api/i18n", i18n),
    Route("/api/dashboard", dashboard),
    Route("/api/insight", insight),
    Route("/api/insight/generate", insight_generate, methods=["POST"]),
    Route("/api/records", records),
    Route("/api/records/export", records_export),
    Route("/api/runs", runs),
    Route("/api/runs/{run_id}", run_detail),
    Route("/api/brain/cycles", brain_cycles),
    Route("/api/brain/cycles/{cycle_id}", cycle_detail),
    Route("/api/investigations", investigations),
    Route("/api/investigations", investigation_create, methods=["POST"]),
    Route("/api/investigations/{request_id}", investigation_detail),
    Route("/api/ask", ask, methods=["POST"]),
    Route("/api/source-yaml/{source_id}", source_yaml),
    Route("/api/settings-yaml", settings_yaml),
    Route("/api/logs", logs),
]

app = Starlette(debug=False, routes=routes)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

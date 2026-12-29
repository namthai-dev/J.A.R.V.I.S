"""Build a compact read-only data snapshot for the static/Vercel Next.js app."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jarvis.config.loader import load_settings
from jarvis.paths import resolve_config_dir, resolve_data_dir
from jarvis.web import data as web_data
from jarvis.web.i18n import DEFAULT_LANGUAGE, SUPPORTED_LANGUAGES


def _insight_payload(data_dir: Path, language: str) -> dict[str, Any]:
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
    return {
        "latest": latest,
        "version": version,
        "shown_language": shown_language,
        "today": today,
        "history": history,
        "needs_generation": False,
    }


def build_snapshot(
    config_dir: Path,
    data_dir: Path,
    *,
    records_per_source: int = 15,
    run_detail_count: int = 20,
    cycle_detail_count: int = 8,
) -> dict[str, Any]:
    config_dir = Path(config_dir)
    data_dir = Path(data_dir)
    dashboard = web_data.load_dashboard(config_dir, data_dir)
    dashboard.pop("configured_sources", None)
    try:
        settings = load_settings(config_dir).model_dump(mode="json")
    except Exception:
        settings = None
    dashboard["settings"] = settings
    dashboard["config_dir"] = "config"
    dashboard["data_dir"] = "data"

    records: dict[str, list[dict[str, Any]]] = {}
    for row in dashboard.get("sources") or []:
        source_id = str(row.get("id") or "")
        if not source_id:
            continue
        try:
            records[source_id] = web_data.get_records(
                data_dir, source_id, limit=records_per_source, newest_first=True
            )
        except Exception:
            records[source_id] = []

    runs = dashboard.get("runs") or []
    run_details: dict[str, Any] = {}
    for run in runs[:run_detail_count]:
        run_id = str(run.get("run_id") or "")
        if not run_id:
            continue
        try:
            detail = web_data.get_run_detail(data_dir, run_id, log_tail=120)
            run_details[run_id] = {
                "run": detail["run"],
                "log": detail["log"],
                "raw_summary": detail["raw_summary"],
                "raw_preview": detail["raw_preview"],
            }
        except Exception:
            continue

    cycles = (dashboard.get("brain") or {}).get("cycles") or []
    cycle_details: dict[str, Any] = {}
    for cycle in cycles[:cycle_detail_count]:
        cycle_id = str(cycle.get("cycle_id") or "")
        if not cycle_id:
            continue
        try:
            cycle_details[cycle_id] = web_data.get_cycle_detail(
                data_dir, cycle_id, max_events=200
            )
        except Exception:
            continue

    source_yaml: dict[str, str] = {}
    for row in dashboard.get("sources") or []:
        source_id = str(row.get("id") or "")
        if not source_id:
            continue
        yaml_text = web_data.get_source_yaml(config_dir, source_id)
        if yaml_text is not None:
            source_yaml[source_id] = yaml_text

    insights: dict[str, Any] = {}
    for code in SUPPORTED_LANGUAGES:
        insights[code] = _insight_payload(data_dir, code)
    if DEFAULT_LANGUAGE not in insights:
        insights[DEFAULT_LANGUAGE] = _insight_payload(data_dir, DEFAULT_LANGUAGE)

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "dashboard": dashboard,
        "insights": insights,
        "records": records,
        "runs": runs,
        "run_details": run_details,
        "brain": dashboard.get("brain") or {},
        "cycle_details": cycle_details,
        "source_yaml": source_yaml,
        "settings_yaml": web_data.get_settings_yaml(config_dir),
        "logs": web_data.get_logs(data_dir, tail=80),
        "investigations": web_data.get_recent_investigations(data_dir, limit=10),
    }


def main() -> None:
    config_dir = resolve_config_dir(None)
    data_dir = resolve_data_dir(None)
    output = Path(__file__).resolve().parents[3] / "web" / "public" / "snapshot.json"
    snapshot = build_snapshot(config_dir, data_dir)
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.with_suffix(".json.tmp")
    temp.write_text(json.dumps(snapshot, ensure_ascii=False, default=str), encoding="utf-8")
    temp.replace(output)
    print(
        f"wrote {output} ({output.stat().st_size / 1024:.0f} KiB, "
        f"{len(snapshot['records'])} sources, {len(snapshot['runs'])} runs)"
    )


if __name__ == "__main__":
    main()

"""Streamlit web app for the J.A.R.V.I.S. data observatory."""

from __future__ import annotations

import html
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

from jarvis.config.loader import ConfigError, load_settings
from jarvis.paths import resolve_config_dir, resolve_data_dir
from jarvis.pipeline.store import StoreError
from jarvis.runs import RunNotFoundError
from jarvis.web.data import (
    ask_crawled_data,
    flatten_records,
    generate_daily_insight,
    get_cycle_detail,
    get_insight_version,
    get_investigation_request,
    get_latest_insight,
    get_logs,
    get_recent_insights,
    get_recent_investigations,
    get_records,
    get_run_detail,
    get_runs,
    get_settings_yaml,
    get_source_yaml,
    load_dashboard,
    submit_investigation_request,
)
from jarvis.web.i18n import (
    DEFAULT_LANGUAGE,
    SUPPORTED_LANGUAGES,
    translate,
)

CSS = """
@import url('https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,600;12..96,700;12..96,800&family=IBM+Plex+Mono:wght@400;500&family=IBM+Plex+Sans:wght@400;500;600&display=swap');

:root {
  --paper: #EDF2F1;
  --panel: #F7FAF9;
  --ink: #102A33;
  --muted: #58717A;
  --line: #C4D3D6;
  --blue: #1F5FA9;
  --moss: #2F6F55;
  --amber: #B46B12;
  --red: #A33F32;
}

html, body, [class*="css"] { font-family: 'IBM Plex Sans', sans-serif; }

.stApp {
  background-color: var(--paper);
  background-image:
    linear-gradient(rgba(16, 42, 51, 0.028) 1px, transparent 1px),
    linear-gradient(90deg, rgba(16, 42, 51, 0.028) 1px, transparent 1px);
  background-size: 32px 32px;
  color: var(--ink);
}

.block-container {
  padding-top: 1.5rem;
  padding-bottom: 4rem;
  max-width: 1440px;
}

section[data-testid="stSidebar"] {
  background-color: #E1EBEB;
  border-right: 1px solid var(--line);
}
section[data-testid="stSidebar"] .block-container,
section[data-testid="stSidebar"] [data-testid="stSidebarContent"] {
  padding-top: 1.4rem;
}

h1, h2, h3, .jv-wordmark, .jv-metric-value, .jv-section-title {
  font-family: 'Bricolage Grotesque', sans-serif;
  letter-spacing: -0.025em;
  color: var(--ink);
}

a { color: var(--blue); }

/* Sidebar */
.jv-side-brand { padding: 0 0.25rem 1.1rem; }
.jv-side-mark {
  font-family: 'Bricolage Grotesque', sans-serif;
  font-weight: 800;
  font-size: 1.35rem;
  letter-spacing: -0.03em;
  line-height: 1;
}
.jv-side-sub {
  font-size: 0.78rem;
  color: var(--muted);
  margin-top: 0.25rem;
}
.jv-side-rule { height: 1px; background: var(--line); margin: 0.65rem 0 0.9rem; }
.jv-side-live {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  font-size: 0.82rem;
  color: var(--ink);
  padding: 0 0.25rem;
}
.jv-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  display: inline-block;
  flex: 0 0 auto;
}
.jv-dot-moss { background: var(--moss); }
.jv-dot-amber { background: var(--amber); }
.jv-dot-red { background: var(--red); }
.jv-dot-muted { background: #91A5AB; }
.jv-dot-blue { background: var(--blue); }
.jv-side-meta {
  font-size: 0.75rem;
  color: var(--muted);
  line-height: 1.55;
  padding: 0.2rem 0.25rem 0;
  overflow-wrap: anywhere;
}
section[data-testid="stSidebar"] [role="radiogroup"] > label {
  padding: 0.5rem 0.65rem;
  border-radius: 2px;
  margin-bottom: 0.15rem;
  border-left: 3px solid transparent;
  transition: background 120ms ease, border-color 120ms ease;
}
section[data-testid="stSidebar"] [role="radiogroup"] > label:hover {
  background: rgba(31, 95, 169, 0.07);
}
section[data-testid="stSidebar"] [role="radiogroup"] > label:has(input:checked) {
  background: rgba(31, 95, 169, 0.11);
  border-left-color: var(--blue);
}
section[data-testid="stSidebar"] [role="radiogroup"] label p {
  font-family: 'IBM Plex Sans', sans-serif !important;
  font-size: 0.92rem !important;
  font-weight: 500;
  color: var(--ink) !important;
}

/* Widgets */
.stButton > button, .stDownloadButton > button {
  border-radius: 2px;
  border: 1px solid var(--ink);
  background: transparent;
  color: var(--ink);
  font-family: 'IBM Plex Sans', sans-serif;
  font-weight: 600;
  transition: background 120ms ease, color 120ms ease, border-color 120ms ease;
}
.stButton > button:hover, .stDownloadButton > button:hover {
  background: var(--ink);
  color: var(--paper);
  border-color: var(--ink);
}
[data-baseweb="input"], [data-baseweb="select"] > div, .stTextInput input {
  border-radius: 2px !important;
  border-color: var(--line) !important;
  background: var(--panel) !important;
  color: var(--ink) !important;
  font-family: 'IBM Plex Sans', sans-serif !important;
}
.stSelectbox label p, .stTextInput label p, .stMultiSelect label p {
  color: var(--muted);
  font-size: 0.78rem;
  font-weight: 500;
}
.stTextInput label p, .stSelectbox label p { text-transform: none; }
[data-testid="stDataFrame"] {
  border: 1px solid var(--line);
  border-radius: 2px;
}
.stCodeBlock, pre {
  border-radius: 2px !important;
  border: 1px solid var(--line);
}
code, .jv-mono {
  font-family: 'IBM Plex Mono', monospace;
}

/* Hero */
.jv-hero {
  border-top: 2px solid var(--ink);
  border-bottom: 1px solid var(--line);
  padding: 1.15rem 0 1.2rem;
  margin-bottom: 1.35rem;
}
.jv-hero-top {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 1.5rem;
  flex-wrap: wrap;
}
.jv-wordmark {
  font-size: clamp(2.5rem, 5vw, 4.2rem);
  font-weight: 800;
  line-height: 0.92;
  letter-spacing: -0.045em;
  margin: 0;
}
.jv-tagline {
  margin-top: 0.55rem;
  font-size: 0.95rem;
  color: var(--muted);
  letter-spacing: 0.01em;
}
.jv-hero-status {
  display: flex;
  align-items: center;
  gap: 0.55rem;
  font-size: 0.9rem;
  font-weight: 500;
  padding-top: 0.45rem;
  color: var(--ink);
}
.jv-signal-band {
  display: flex;
  align-items: flex-end;
  gap: 3px;
  height: 62px;
  margin-top: 1.25rem;
  border-bottom: 1px solid var(--ink);
  padding-bottom: 3px;
}
.jv-signal {
  flex: 1 1 0;
  min-width: 5px;
  max-width: 42px;
  border-radius: 1px 1px 0 0;
  opacity: 0.92;
  transition: opacity 120ms ease;
}
.jv-signal:hover { opacity: 1; }
.jv-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 0.85rem 1.25rem;
  align-items: center;
  margin-top: 0.55rem;
  font-size: 0.76rem;
  color: var(--muted);
}
.jv-legend-item { display: inline-flex; align-items: center; gap: 0.38rem; }
.jv-legend-note { margin-left: auto; }

.jv-metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 0;
  margin-top: 1.15rem;
}
.jv-metric {
  flex: 1 1 150px;
  padding: 0.15rem 1rem 0.1rem 0;
  border-left: 1px solid var(--line);
  padding-left: 0.95rem;
}
.jv-metric:first-child { border-left: 0; padding-left: 0; }
.jv-metric-value {
  font-size: 1.85rem;
  font-weight: 700;
  line-height: 1.05;
  font-variant-numeric: tabular-nums;
}
.jv-metric-label {
  margin-top: 0.28rem;
  color: var(--muted);
  font-size: 0.78rem;
}
.jv-metric-detail {
  margin-top: 0.12rem;
  color: var(--muted);
  font-size: 0.72rem;
}

/* Sections */
.jv-section-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 1rem;
  border-top: 1px solid var(--ink);
  padding-top: 0.6rem;
  margin: 1.1rem 0 0.7rem;
  flex-wrap: wrap;
}
.jv-section-title {
  font-size: 1.2rem;
  font-weight: 700;
  margin: 0;
}
.jv-section-desc {
  font-size: 0.8rem;
  color: var(--muted);
  margin: 0;
}

/* Ledger table */
.jv-table-wrap { width: 100%; overflow-x: auto; }
.jv-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.83rem;
}
.jv-table th {
  text-align: left;
  font-weight: 500;
  color: var(--muted);
  font-size: 0.75rem;
  padding: 0.35rem 0.55rem 0.45rem;
  border-bottom: 1px solid var(--ink);
  white-space: nowrap;
}
.jv-table td {
  padding: 0.55rem 0.55rem;
  border-bottom: 1px solid var(--line);
  vertical-align: top;
}
.jv-table tr:last-child td { border-bottom: 0; }
.jv-source-name { font-weight: 600; color: var(--ink); }
.jv-source-sub { color: var(--muted); font-size: 0.73rem; margin-top: 0.1rem; }
.jv-num { font-variant-numeric: tabular-nums; white-space: nowrap; }
.jv-status { display: inline-flex; align-items: center; gap: 0.4rem; white-space: nowrap; }
.jv-status-text { font-weight: 500; }
.jv-muted { color: var(--muted); }

.jv-yield { display: flex; align-items: center; gap: 0.45rem; white-space: nowrap; }
.jv-bar {
  width: 54px;
  height: 5px;
  background: var(--line);
  position: relative;
  overflow: hidden;
  border-radius: 1px;
}
.jv-bar-fill {
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  background: var(--moss);
}
.jv-bar-fill.jv-bar-warn { background: var(--amber); }
.jv-bar-fill.jv-bar-bad { background: var(--red); }

.jv-list { margin: 0; padding: 0; list-style: none; }
.jv-list li {
  padding: 0.55rem 0;
  border-bottom: 1px solid var(--line);
  font-size: 0.83rem;
}
.jv-list li:last-child { border-bottom: 0; }
.jv-list-head {
  display: flex;
  justify-content: space-between;
  gap: 0.75rem;
  align-items: baseline;
}
.jv-list-title { font-weight: 600; color: var(--ink); }
.jv-list-sub { color: var(--muted); font-size: 0.75rem; margin-top: 0.15rem; }
.jv-list-meta { color: var(--muted); font-size: 0.75rem; white-space: nowrap; }

.jv-tags { display: flex; flex-wrap: wrap; gap: 0.4rem; margin-top: 0.6rem; }
.jv-tag {
  border: 1px solid var(--line);
  border-radius: 2px;
  padding: 0.18rem 0.45rem;
  font-size: 0.74rem;
  color: var(--muted);
  background: var(--panel);
}

.jv-callout {
  border-left: 3px solid var(--amber);
  background: var(--panel);
  padding: 0.75rem 0.95rem;
  font-size: 0.86rem;
  margin: 0.6rem 0 1rem;
}
.jv-callout.jv-callout-bad { border-left-color: var(--red); }
.jv-callout-title { font-weight: 600; margin-bottom: 0.2rem; }
.jv-panel {
  border: 1px solid var(--line);
  background: var(--panel);
  padding: 0.95rem 1.05rem;
  border-radius: 2px;
}
.jv-prose {
  white-space: pre-wrap;
  font-size: 0.9rem;
  line-height: 1.62;
  color: var(--ink);
  max-width: 78ch;
}
.jv-kv {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(128px, 1fr));
  gap: 0.55rem 1.1rem;
  margin: 0.4rem 0 0.8rem;
}
.jv-kv-item { border-left: 1px solid var(--line); padding-left: 0.7rem; }
.jv-kv-item:first-child { border-left: 0; padding-left: 0; }
.jv-kv-label { font-size: 0.72rem; color: var(--muted); }
.jv-kv-value { font-size: 0.9rem; font-weight: 500; font-variant-numeric: tabular-nums; word-break: break-word; }

.jv-empty {
  border-top: 1px solid var(--line);
  border-bottom: 1px solid var(--line);
  padding: 1.4rem 0;
  color: var(--muted);
  font-size: 0.9rem;
}

@media (max-width: 700px) {
  .jv-wordmark { font-size: 2.5rem; }
  .jv-metric { flex-basis: 45%; }
}
[data-testid="stChatMessage"] {
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 2px;
  padding: 0.8rem 1rem;
  margin-bottom: 0.55rem;
}
[data-testid="stChatMessage"] p {
  font-family: 'IBM Plex Sans', sans-serif;
  color: var(--ink);
}
[data-testid="stChatInput"] {
  border: 1px solid var(--line);
  border-radius: 2px;
  background: var(--panel);
}
.jv-chat-meta {
  font-size: 0.74rem;
  color: var(--muted);
  margin-top: 0.45rem;
}

@media (prefers-reduced-motion: reduce) {
  * { transition: none !important; }
}
"""

HEALTH_COLORS = {
    "healthy": "var(--moss)",
    "duplicate-heavy": "var(--amber)",
    "failed": "var(--red)",
    "disabled": "#91A5AB",
    "idle": "#91A5AB",
}
HEALTH_DOTS = {
    "healthy": "jv-dot-moss",
    "duplicate-heavy": "jv-dot-amber",
    "failed": "jv-dot-red",
    "disabled": "jv-dot-muted",
    "idle": "jv-dot-muted",
}
HEALTH_LABELS = {
    "healthy": "health.healthy",
    "duplicate-heavy": "health.duplicate-heavy",
    "failed": "health.failed",
    "disabled": "health.disabled",
    "idle": "health.idle",
}
WORKER_DOTS = {
    "running": "jv-dot-moss",
    "starting": "jv-dot-amber",
    "no worker": "jv-dot-muted",
    "stopped": "jv-dot-muted",
    "failed": "jv-dot-red",
}
RUN_DOTS = {
    "ok": "jv-dot-moss",
    "failed": "jv-dot-red",
    "skipped": "jv-dot-muted",
    "running": "jv-dot-blue",
}
STATUS_KEYS = {
    "ok": "status.ok",
    "failed": "status.failed",
    "skipped": "status.skipped",
    "running": "status.running",
    "starting": "status.starting",
    "no worker": "status.no_worker",
    "stopped": "status.stopped",
    "unknown": "status.unknown",
}
REASON_KEYS = {
    "timer": "reason.timer",
    "worker_completed": "reason.worker_completed",
    "investigation": "reason.investigation",
    "manual": "reason.manual",
}
VIEW_KEYS = {
    "Overview": "view.overview",
    "Chat": "view.chat",
    "Ask": "view.ask",
    "Records": "view.records",
    "Crawls": "view.crawls",
    "Brain": "view.brain",
    "Sources": "view.sources",
}
RECORD_COLUMN_KEYS = {
    "collected_at": "col.collected_at",
    "source_id": "col.source_id",
    "run_id": "col.run_id",
    "via": "col.via",
    "title": "col.title",
    "url": "col.url",
    "summary": "col.summary_text",
    "author": "col.author",
    "published_at": "col.published_at",
    "description": "col.description",
    "name": "col.name",
    "score": "col.score",
    "comments": "col.comments",
    "category": "col.category",
    "tags": "col.tags",
    "location": "col.location",
    "company": "col.company",
    "salary": "col.salary",
    "job_type": "col.job_type",
}
INSIGHT_COLUMN_KEYS = {
    "date": "col.date",
    "generated_at": "col.generated_at",
    "headline": "col.headline",
    "model": "col.model",
    "records_used": "col.records_used",
    "records_in_window": "col.records_in_window",
}
CRAWL_COLUMN_KEYS = {
    "started_at": "col.started_at",
    "source": "col.source",
    "status": "col.status",
    "run_id": "col.run_id",
    "found": "col.found",
    "stored": "col.stored",
    "updated": "col.updated",
    "duplicates": "col.duplicates",
    "duration_s": "col.duration_s",
    "error": "col.error",
}
BRAIN_COLUMN_KEYS = {
    "cycle_id": "col.cycle_id",
    "reason": "col.reason",
    "status": "col.status",
    "depth": "col.depth",
    "iterations": "col.iterations",
    "tools": "col.tools",
    "discovery": "col.discovery",
    "warning": "col.warning",
    "error": "col.error",
    "started_at": "col.started_at",
    "summary": "col.summary",
}
CHAT_COLUMN_KEYS = {
    "created": "col.created",
    "topic": "col.topic",
    "status": "col.status",
    "sources_added": "col.sources_added",
    "summary": "col.summary",
}
ASK_EVIDENCE_COLUMN_KEYS = {
    "source_name": "col.source_name",
    "title": "col.title",
    "url": "col.url",
    "published_at": "col.published_at",
    "collected_at": "col.collected_at",
    "snippet": "col.snippet",
    "score": "col.score",
}


def current_language() -> str:
    try:
        lang = str(st.session_state.get("jv_lang", DEFAULT_LANGUAGE))
    except Exception:
        return DEFAULT_LANGUAGE
    return lang if lang in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE


def t(key: str, *, default: str | None = None, **params: Any) -> str:
    return translate(current_language(), key, default=default, **params)


def configured_model_label(settings: Any) -> str:
    brain = getattr(settings, "brain", None)
    model = str(getattr(brain, "model", "") or "").strip()
    if not model or model.lower() == "auto":
        return t("model.auto")
    return model


def health_label(health: str | None, *, lang: str | None = None) -> str:
    if not health:
        return "—"
    key = HEALTH_LABELS.get(health)
    language = lang or current_language()
    return translate(language, key, default=str(health)) if key else str(health)


def status_label(status: str | None, *, lang: str | None = None) -> str:
    if not status:
        return "—"
    key = STATUS_KEYS.get(status)
    language = lang or current_language()
    return translate(language, key, default=str(status)) if key else str(status)


def reason_label(reason: Any, *, lang: str | None = None) -> str:
    value = str(reason or "")
    key = REASON_KEYS.get(value)
    language = lang or current_language()
    return translate(language, key, default=value) if key else value


def localize_columns(
    frame: pd.DataFrame, keys: dict[str, str]
) -> pd.DataFrame:
    return frame.rename(
        columns={column: t(key) for column, key in keys.items() if column in frame.columns}
    )


def esc(value: Any) -> str:
    return html.escape("—" if value is None or value == "" else str(value))


def fmt_int(value: Any) -> str:
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return "0"


def fmt_time(value: Any) -> str:
    if not value:
        return "—"
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return parsed.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
        except ValueError:
            return value[:19]
    return str(value)


def short_path(path: Path) -> str:
    try:
        return "~/" + str(Path(path).resolve().relative_to(Path.home().resolve()))
    except ValueError:
        return str(path)


def sidebar_path(path: Path) -> str:
    return esc(short_path(path)).replace("/", "/<wbr>")


def health_markup(health: str) -> str:
    dot = HEALTH_DOTS.get(health, "jv-dot-muted")
    return (
        f'<span class="jv-status"><span class="jv-dot {dot}"></span>'
        f'<span class="jv-status-text">{esc(health_label(health))}</span></span>'
    )


def status_markup(status: str | None, dots: dict[str, str] | None = None) -> str:
    if not status:
        return '<span class="jv-muted">—</span>'
    mapping = dots or RUN_DOTS
    dot = mapping.get(status, "jv-dot-muted")
    return (
        f'<span class="jv-status"><span class="jv-dot {dot}"></span>'
        f'<span class="jv-status-text">{esc(status_label(status))}</span></span>'
    )


def worker_markup(status: str) -> str:
    if status == "running":
        dot = "jv-dot-moss"
    elif status == "starting":
        dot = "jv-dot-amber"
    elif status == "failed":
        dot = "jv-dot-red"
    else:
        dot = "jv-dot-muted"
    return (
        f'<span class="jv-status"><span class="jv-dot {dot}"></span>'
        f'<span class="jv-status-text">{esc(status_label(status))}</span></span>'
    )


def yield_markup(row: dict[str, Any]) -> str:
    found = int(row.get("latest_found") or 0)
    stored = int(row.get("latest_stored") or 0)
    if not found:
        return f'<span class="jv-muted">{esc(t("yield.none"))}</span>'
    new_pct = min(100, max(0, round(stored / found * 100)))
    health = row.get("health")
    fill_class = "jv-bar-fill"
    if health == "duplicate-heavy":
        fill_class += " jv-bar-warn"
    elif health == "failed":
        fill_class += " jv-bar-bad"
    duplicates = int(row.get("latest_duplicates") or 0)
    return (
        f'<span class="jv-yield"><span class="jv-bar">'
        f'<span class="{fill_class}" style="width:{new_pct}%"></span></span>'
        f'<span class="jv-num jv-muted">{esc(t("yield.new_pct", pct=new_pct))}</span></span>'
        f'<div class="jv-source-sub">'
        f'{esc(t("yield.detail", stored=fmt_int(stored), duplicates=fmt_int(duplicates)))}</div>'
    )


def render_sidebar(dashboard: dict[str, Any], config_dir: Path, data_dir: Path) -> str:
    supervisor = dashboard.get("supervisor") or {}
    totals = dashboard.get("totals") or {}
    with st.sidebar:
        st.markdown(
            '<div class="jv-side-brand"><div class="jv-side-mark">J.A.R.V.I.S.</div>'
            f'<div class="jv-side-sub">{esc(t("sidebar.data_observatory"))}</div></div>'
            '<div class="jv-side-rule"></div>',
            unsafe_allow_html=True,
        )
        if "jv_lang" not in st.session_state:
            st.session_state["jv_lang"] = DEFAULT_LANGUAGE
        st.selectbox(
            t("sidebar.language"),
            options=list(SUPPORTED_LANGUAGES),
            format_func=lambda code: SUPPORTED_LANGUAGES[code],
            key="jv_lang",
        )
        st.markdown('<div class="jv-side-rule"></div>', unsafe_allow_html=True)
        if supervisor.get("available"):
            running = totals.get("workers_running", 0)
            total = totals.get("workers_total", 0)
            beacon = "jv-dot-moss" if running == total and total else "jv-dot-amber"
            text = t("sidebar.supervisor_online", running=running, total=total)
        else:
            beacon = "jv-dot-red"
            text = t("sidebar.supervisor_unavailable")
        st.markdown(
            f'<div class="jv-side-live"><span class="jv-dot {beacon}"></span>'
            f'<span>{esc(text)}</span></div><div class="jv-side-rule"></div>',
            unsafe_allow_html=True,
        )
        lang = current_language()

        def format_view(key: Any) -> str:
            value = str(key)
            return translate(lang, VIEW_KEYS.get(value, value), default=value)

        view = st.radio(
            t("sidebar.view"),
            list(VIEW_KEYS),
            format_func=format_view,
            label_visibility="collapsed",
            key="jv_view",
        )
        st.markdown('<div class="jv-side-rule"></div>', unsafe_allow_html=True)
        if st.button(t("sidebar.refresh"), key="jv_refresh"):
            st.rerun()
        st.markdown(
            f'<div class="jv-side-meta">{esc(t("sidebar.last_read", time=fmt_time(totals.get("generated_at"))))}'
            f"<br>{esc(t('sidebar.config'))}: {sidebar_path(config_dir)}"
            f"<br>{esc(t('sidebar.data'))}: {sidebar_path(data_dir)}</div>",
            unsafe_allow_html=True,
        )
    return str(view)


def render_hero(dashboard: dict[str, Any]) -> None:
    supervisor = dashboard.get("supervisor") or {}
    totals = dashboard.get("totals") or {}
    rows = dashboard.get("sources") or []

    if supervisor.get("available"):
        running = int(totals.get("workers_running") or 0)
        total = int(totals.get("workers_total") or 0)
        if total and running == total:
            beacon = "jv-dot-moss"
        else:
            beacon = "jv-dot-amber"
        status_text = t("hero.supervisor_online_status", running=running, total=total)
    else:
        beacon, status_text = "jv-dot-red", t("hero.supervisor_offline_status")

    max_records = max((int(row.get("records") or 0) for row in rows), default=0) or 1
    bars: list[str] = []
    for row in sorted(rows, key=lambda item: int(item.get("records") or 0), reverse=True):
        records = int(row.get("records") or 0)
        height = 6 + int(48 * (records / max_records) ** 0.5)
        color = HEALTH_COLORS.get(row.get("health", "idle"), "#91A5AB")
        tip = t(
            "hero.bar_tip",
            name=row.get("name"),
            records=fmt_int(records),
            worker=status_label(str(row.get("worker_status") or "")),
            health=health_label(str(row.get("health") or "")),
        )
        bars.append(
            f'<div class="jv-signal" style="height:{height}px;background:{color}" '
            f'title="{esc(tip)}" aria-label="{esc(tip)}"></div>'
        )
    if not bars:
        bars.append('<div class="jv-signal" style="height:6px;background:var(--line)"></div>')

    failed_runs = int(totals.get("recent_failed") or 0)
    enabled_sources = int(totals.get("enabled_sources") or 0)
    source_count = int(totals.get("sources") or 0)
    brain_cycles = int(totals.get("brain_cycles") or 0)
    brain_ok = int(totals.get("brain_ok") or 0)
    metrics = [
        (
            fmt_int(totals.get("records")),
            t("hero.metric.records_collected"),
            t("hero.metric.records_collected_detail"),
        ),
        (
            f"{enabled_sources}/{source_count}",
            t("hero.metric.sources_enabled"),
            t("hero.metric.sources_enabled_detail"),
        ),
        (
            fmt_int(failed_runs),
            t("hero.metric.recent_failed"),
            t(
                "hero.metric.recent_failed_detail",
                count=min(int(totals.get("recent_runs") or 0), 50),
            ),
        ),
        (
            fmt_int(brain_cycles),
            t("hero.metric.brain_cycles"),
            t(
                "hero.metric.brain_cycles_detail",
                ok=brain_ok,
                warnings=totals.get("brain_warnings", 0),
            ),
        ),
    ]
    metrics_html = "".join(
        f'<div class="jv-metric"><div class="jv-metric-value">{esc(value)}</div>'
        f'<div class="jv-metric-label">{esc(label)}</div>'
        f'<div class="jv-metric-detail">{esc(detail)}</div></div>'
        for value, label, detail in metrics
    )
    legend = "".join(
        f'<span class="jv-legend-item"><span class="jv-dot {HEALTH_DOTS.get(key)}"></span>{esc(label)}</span>'
        for key, label in (
            ("healthy", health_label("healthy")),
            ("duplicate-heavy", health_label("duplicate-heavy")),
            ("failed", health_label("failed")),
            ("disabled", t("health.legend_disabled_idle")),
        )
    )
    st.markdown(
        f"""
        <header class="jv-hero">
          <div class="jv-hero-top">
            <div>
              <div class="jv-wordmark">J.A.R.V.I.S.</div>
              <div class="jv-tagline">{esc(t("hero.tagline"))}</div>
            </div>
            <div class="jv-hero-status"><span class="jv-dot {beacon}"></span><span>{esc(status_text)}</span></div>
          </div>
          <div class="jv-signal-band" role="img" aria-label="{esc(t("hero.signal_aria"))}">
            {"".join(bars)}
          </div>
          <div class="jv-legend">{legend}<span class="jv-legend-note">{esc(t("hero.legend_note"))}</span></div>
          <div class="jv-metrics">{metrics_html}</div>
        </header>
        """,
        unsafe_allow_html=True,
    )


def section_head(title: str, description: str = "") -> None:
    st.markdown(
        f'<div class="jv-section-head"><h2 class="jv-section-title">{esc(title)}</h2>'
        f'<p class="jv-section-desc">{esc(description)}</p></div>',
        unsafe_allow_html=True,
    )


def callout(title: str, message: str, *, bad: bool = False) -> None:
    kind = " jv-callout-bad" if bad else ""
    st.markdown(
        f'<div class="jv-callout{kind}"><div class="jv-callout-title">{esc(title)}</div>'
        f"<div>{esc(message)}</div></div>",
        unsafe_allow_html=True,
    )


def render_daily_insight(config_dir: Path, data_dir: Path) -> None:
    today = datetime.now(UTC).strftime("%Y-%m-%d")
    lang = current_language()
    latest = get_latest_insight(data_dir)
    version = get_insight_version(latest, lang) if latest is not None else None
    generation_error: str | None = None
    attempted_key = f"jv_insight_attempted_{today}_{lang}"

    header_col, action_col = st.columns([4, 1.1], gap="medium")
    with header_col:
        section_head(
            t("insight.section.title"),
            t("insight.section.desc"),
        )
    with action_col:
        st.markdown('<div style="height:1.35rem"></div>', unsafe_allow_html=True)
        regenerate = st.button(
            t("insight.regenerate"),
            key="jv_insight_regenerate",
            width="stretch",
            help=t("insight.regenerate_help"),
        )

    if regenerate:
        st.session_state[attempted_key] = True
        with st.spinner(t("insight.spinner")):
            try:
                latest = generate_daily_insight(
                    config_dir, data_dir, force=True, language=lang
                )
                version = get_insight_version(latest, lang)
            except Exception as exc:
                generation_error = f"{type(exc).__name__}: {exc}"
    elif not st.session_state.get(attempted_key) and (
        latest is None or latest.get("date") != today or version is None
    ):
        st.session_state[attempted_key] = True
        with st.spinner(t("insight.spinner_today")):
            try:
                latest = generate_daily_insight(config_dir, data_dir, language=lang)
                version = get_insight_version(latest, lang)
            except Exception as exc:
                generation_error = f"{type(exc).__name__}: {exc}"

    if generation_error:
        hint = ""
        if "OPENCODE_API_KEY" in generation_error or "api_key" in generation_error.lower():
            hint = t("insight.error.api_key_hint")
        callout(t("insight.error.title"), generation_error + hint, bad=True)

    if latest is None:
        st.markdown(
            f'<div class="jv-empty">{esc(t("insight.empty"))}</div>',
            unsafe_allow_html=True,
        )
        return

    shown_language = lang
    if version is None:
        fallback_language = "en" if lang == "vi" else "vi"
        version = get_insight_version(latest, fallback_language)
        if version is not None:
            shown_language = fallback_language
    if version is None:
        st.markdown(
            f'<div class="jv-empty">{esc(t("insight.empty"))}</div>',
            unsafe_allow_html=True,
        )
        return

    stats = latest.get("stats") or {}
    kv = "".join(
        f'<div class="jv-kv-item"><div class="jv-kv-label">{esc(label)}</div>'
        f'<div class="jv-kv-value">{esc(value)}</div></div>'
        for label, value in (
            (t("insight.kv.date"), latest.get("date")),
            (t("insight.kv.generated"), fmt_time(version.get("generated_at"))),
            (t("insight.kv.model"), version.get("model") or "—"),
            (t("insight.kv.sources"), fmt_int(stats.get("sources"))),
            (
                t("insight.kv.in_window"),
                t(
                    "insight.kv.in_window_value",
                    window=fmt_int(stats.get("records_in_window")),
                    total=fmt_int(stats.get("records_total")),
                ),
            ),
            (t("insight.kv.records_reviewed"), fmt_int(stats.get("records_used"))),
            (t("insight.kv.failed_crawls"), fmt_int(stats.get("runs_failed"))),
        )
    )
    st.markdown(f'<div class="jv-panel"><div class="jv-kv">{kv}</div></div>', unsafe_allow_html=True)
    if latest.get("date") != today:
        st.markdown(
            f'<div class="jv-list-sub" style="margin:.5rem 0 .2rem">'
            f'{esc(t("insight.showing_old", date=latest.get("date")))}</div>',
            unsafe_allow_html=True,
        )
    elif shown_language != lang:
        st.markdown(
            f'<div class="jv-list-sub" style="margin:.5rem 0 .2rem">'
            f'{esc(t(f"insight.fallback_to_{shown_language}"))}</div>',
            unsafe_allow_html=True,
        )
    with st.container(border=True):
        st.markdown(str(version.get("content") or ""))

    history = get_recent_insights(data_dir, limit=14)
    if len(history) > 1:
        with st.expander(t("insight.history", days=len(history)), expanded=False):
            rows = []
            for item in history:
                item_stats = item.get("stats") or {}
                item_version = get_insight_version(item, lang)
                if item_version is None:
                    fallback = "en" if lang == "vi" else "vi"
                    item_version = get_insight_version(item, fallback) or {}
                rows.append(
                    {
                        "date": item.get("date"),
                        "generated_at": fmt_time(
                            item_version.get("generated_at") or item.get("generated_at")
                        ),
                        "headline": item_version.get("headline") or item.get("headline"),
                        "model": item_version.get("model")
                        or item.get("model")
                        or "—",
                        "records_used": item_stats.get("records_used"),
                        "records_in_window": item_stats.get("records_in_window"),
                    }
                )
            history_frame = localize_columns(pd.DataFrame(rows), INSIGHT_COLUMN_KEYS)
            st.dataframe(history_frame, width="stretch", hide_index=True)


def render_overview(
    dashboard: dict[str, Any],
    settings: Any,
    config_dir: Path,
    data_dir: Path,
) -> None:
    if dashboard.get("sources_error"):
        callout(t("main.sources_error"), str(dashboard["sources_error"]), bad=True)

    render_daily_insight(config_dir, data_dir)

    rows = sorted(
        dashboard.get("sources") or [],
        key=lambda row: (
            {"failed": 0, "duplicate-heavy": 1, "healthy": 2, "idle": 3, "disabled": 4}.get(
                str(row.get("health")), 5
            ),
            row.get("id") or "",
        ),
    )
    runs = dashboard.get("runs") or []
    brain = dashboard.get("brain") or {}

    left, right = st.columns([1.6, 1], gap="large")
    with left:
        section_head(
            t("overview.sources.title"),
            t("overview.sources.desc", count=len(rows)),
        )
        if not rows:
            st.markdown(
                f'<div class="jv-empty">{esc(t("overview.sources.empty"))}</div>',
                unsafe_allow_html=True,
            )
        else:
            body_rows = []
            for row in rows:
                health = str(row.get("health") or "idle")
                health_dot = HEALTH_DOTS.get(health, "jv-dot-muted")
                error_line = (
                    f'<div class="jv-source-sub jv-muted">{esc(str(row.get("latest_error"))[:80])}</div>'
                    if row.get("latest_error")
                    else ""
                )
                body_rows.append(
                    f"<tr>"
                    f'<td><div class="jv-source-name">'
                    f'<span class="jv-dot {health_dot}" style="display:inline-block;margin-right:.45rem"></span>'
                    f'{esc(row.get("name"))}</div>'
                    f'<div class="jv-source-sub">{esc(row.get("id"))} · {esc(row.get("mode"))} · {esc(health_label(health))}</div>'
                    f"{error_line}</td>"
                    f"<td>{worker_markup(str(row.get('worker_status')))}"
                    f"<div style=\"margin-top:.28rem\">{status_markup(row.get('latest_status'), RUN_DOTS)}</div></td>"
                    f'<td class="jv-num">{fmt_int(row.get("records"))}</td>'
                    f"<td>{yield_markup(row)}</td>"
                    f"</tr>"
                )
            st.markdown(
                '<div class="jv-table-wrap"><table class="jv-table"><thead><tr>'
                f'<th>{esc(t("overview.table.source"))}</th>'
                f'<th>{esc(t("overview.table.worker_latest"))}</th>'
                f'<th>{esc(t("overview.table.records"))}</th>'
                f'<th>{esc(t("overview.table.new_yield"))}</th>'
                f"</tr></thead><tbody>{''.join(body_rows)}</tbody></table></div>",
                unsafe_allow_html=True,
            )

    with right:
        section_head(t("overview.crawls.title"), t("overview.crawls.desc"))
        if not runs:
            st.markdown(
                f'<div class="jv-empty">{esc(t("overview.crawls.empty"))}</div>',
                unsafe_allow_html=True,
            )
        else:
            items = []
            for run in runs[:8]:
                status = str(run.get("status") or "unknown")
                dot = RUN_DOTS.get(status, "jv-dot-muted")
                counts = t(
                    "overview.crawls.counts",
                    stored=fmt_int(run.get("records_stored")),
                    updated=fmt_int(run.get("records_updated")),
                    duplicates=fmt_int(run.get("records_duplicates")),
                )
                items.append(
                    f'<li><div class="jv-list-head">'
                    f'<span class="jv-list-title"><span class="jv-dot {dot}" style="display:inline-block;margin-right:.42rem"></span>{esc(run.get("source_id"))}</span>'
                    f'<span class="jv-list-meta">{esc(fmt_time(run.get("started_at")))}</span></div>'
                    f'<div class="jv-list-sub">{esc(counts)}'
                    + (
                        f' · <span style="color:var(--red)">{esc(str(run.get("error"))[:80])}</span>'
                        if run.get("error")
                        else ""
                    )
                    + "</div></li>"
                )
            st.markdown(f'<ul class="jv-list">{"".join(items)}</ul>', unsafe_allow_html=True)

        section_head(t("overview.brain.title"), t("overview.brain.desc"))
        cycles = brain.get("cycles") or []
        brain_items = []
        for cycle in cycles[:4]:
            status = str(cycle.get("status") or "unknown")
            dot = RUN_DOTS.get(status, "jv-dot-muted")
            meta = t(
                "overview.brain.meta",
                reason=reason_label(cycle.get("reason")),
                iterations=cycle.get("iterations"),
                tools=cycle.get("tool_calls"),
            )
            if cycle.get("warning"):
                meta += f" · {cycle.get('warning')}"
            final = str(cycle.get("final_content") or "").replace("\n", " ").strip()
            if not final:
                final = t("overview.brain.no_summary")
            brain_items.append(
                f'<li><div class="jv-list-head">'
                f'<span class="jv-list-title"><span class="jv-dot {dot}" style="display:inline-block;margin-right:.42rem"></span>{esc(cycle.get("cycle_id"))}</span>'
                f'<span class="jv-list-meta">{esc(meta)}</span></div>'
                f'<div class="jv-list-sub">{esc(final[:190])}</div></li>'
            )
        if brain_items:
            st.markdown(f'<ul class="jv-list">{"".join(brain_items)}</ul>', unsafe_allow_html=True)
        else:
            st.markdown(
                f'<div class="jv-empty">{esc(t("overview.brain.empty"))}</div>',
                unsafe_allow_html=True,
            )

        if settings is not None:
            topics = getattr(settings.brain, "discovery_topics", [])
            tags = "".join(f'<span class="jv-tag">{esc(topic)}</span>' for topic in topics)
            st.markdown(
                f'<div class="jv-tags">{tags}</div>'
                f'<div class="jv-list-sub" style="margin-top:.45rem">'
                f'{esc(t("overview.active_model", model=configured_model_label(settings)))}'
                + (
                    esc(t("overview.fallback", models=", ".join(settings.brain.fallback_models)))
                    if settings.brain.fallback_models
                    else ""
                )
                + "</div>",
                unsafe_allow_html=True,
            )


def render_records(dashboard: dict[str, Any], data_dir: Path) -> None:
    source_ids = sorted(
        {str(row["id"]) for row in dashboard.get("sources") or [] if row.get("id")}
        | {str(key) for key in (dashboard.get("record_counts") or {}).keys()}
    )
    section_head(t("records.section.title"), t("records.section.desc"))
    if not source_ids:
        st.markdown(
            f'<div class="jv-empty">{esc(t("records.empty_sources"))}</div>',
            unsafe_allow_html=True,
        )
        return

    controls = st.columns([1.15, 1.6, 0.55], gap="medium")
    with controls[0]:
        source_id = st.selectbox(t("records.source"), source_ids, key="jv_records_source")
    with controls[1]:
        search = st.text_input(
            t("records.search.label"),
            placeholder=t("records.search.placeholder"),
            key="jv_records_search",
        )
    with controls[2]:
        limit = st.selectbox(
            t("records.limit"), [25, 50, 100, 250], index=1, key="jv_records_limit"
        )

    row: dict[str, Any] = next(
        (item for item in dashboard.get("sources") or [] if item.get("id") == source_id),
        {},
    )
    total = int(row.get("records") or (dashboard.get("record_counts") or {}).get(source_id, 0))
    try:
        records = get_records(
            data_dir, source_id, search=search.strip() or None, limit=int(limit), newest_first=True
        )
    except StoreError as exc:
        callout(t("records.error.read"), str(exc), bad=True)
        return

    shown = len(records)
    kv = "".join(
        f'<div class="jv-kv-item"><div class="jv-kv-label">{esc(label)}</div>'
        f'<div class="jv-kv-value">{esc(value)}</div></div>'
        for label, value in (
            (t("records.kv.total"), fmt_int(total)),
            (t("records.kv.showing"), fmt_int(shown)),
            (t("records.kv.filter"), search.strip() or t("records.filter.none")),
            (t("records.kv.health"), health_label(str(row.get("health") or ""))),
        )
    )
    st.markdown(f'<div class="jv-kv">{kv}</div>', unsafe_allow_html=True)

    if not records:
        st.markdown(
            f'<div class="jv-empty">{esc(t("records.empty_match"))}</div>',
            unsafe_allow_html=True,
        )
        return

    display_rows = flatten_records(records)
    frame = pd.DataFrame(display_rows)
    localized_frame = localize_columns(frame, RECORD_COLUMN_KEYS)
    st.dataframe(localized_frame, width="stretch", height=520, hide_index=True)

    actions = st.columns([1, 1, 2.5], gap="small")
    csv_data = frame.to_csv(index=False).encode("utf-8")
    with actions[0]:
        st.download_button(
            t("records.download_csv"),
            data=csv_data,
            file_name=f"jarvis_{source_id}.csv",
            mime="text/csv",
            key="jv_download_csv",
            width="stretch",
        )
    with actions[1]:
        st.download_button(
            t("records.download_json"),
            data=json.dumps(records, ensure_ascii=False, indent=2).encode("utf-8"),
            file_name=f"jarvis_{source_id}.json",
            mime="application/json",
            key="jv_download_json",
            width="stretch",
        )
    with actions[2]:
        selected = st.selectbox(
            t("records.inspect"),
            options=list(range(len(records))),
            format_func=lambda index: (
                f"{records[index].get('collected_at', '')} · "
                f"{str((records[index].get('data') or {}).get('title') or (records[index].get('data') or {}).get('name') or records[index].get('id'))[:90]}"
            ),
            key="jv_record_inspect",
        )
    st.code(json.dumps(records[int(selected)], ensure_ascii=False, indent=2), language="json")


def render_crawls(dashboard: dict[str, Any], data_dir: Path) -> None:
    section_head(t("crawls.section.title"), t("crawls.section.desc"))
    lang = current_language()
    source_ids = sorted({str(row["id"]) for row in dashboard.get("sources") or [] if row.get("id")})

    def format_filter_source(value: str) -> str:
        return translate(lang, "crawls.filter.all_sources") if value == "all" else value

    def format_filter_status(value: str) -> str:
        return (
            translate(lang, "crawls.filter.all_statuses")
            if value == "all"
            else status_label(str(value), lang=lang)
        )

    controls = st.columns([1.2, 1, 0.6], gap="medium")
    with controls[0]:
        source_filter = st.selectbox(
            t("crawls.filter.source"),
            ["all", *source_ids],
            format_func=format_filter_source,
            key="jv_crawl_source_v2",
        )
    with controls[1]:
        status_choices = ["all", "ok", "failed"]
        status_filter = st.selectbox(
            t("crawls.filter.status"),
            status_choices,
            format_func=format_filter_status,
            key="jv_crawl_status_v2",
        )
    with controls[2]:
        limit = st.selectbox(
            t("crawls.limit"), [25, 50, 100, 250], index=1, key="jv_crawl_limit"
        )

    runs = get_runs(
        data_dir,
        limit=int(limit),
        source_id=None if source_filter == "all" else source_filter,
        status=None if status_filter == "all" else status_filter,
    )
    if not runs:
        st.markdown(
            f'<div class="jv-empty">{t("crawls.empty")}</div>',
            unsafe_allow_html=True,
        )
        return

    frame = pd.DataFrame(
        [
            {
                "started_at": run.get("started_at"),
                "source": run.get("source_id"),
                "status": status_label(str(run.get("status") or "")),
                "run_id": run.get("run_id"),
                "found": run.get("records_found"),
                "stored": run.get("records_stored"),
                "updated": run.get("records_updated"),
                "duplicates": run.get("records_duplicates"),
                "duration_s": run.get("duration_seconds"),
                "error": (str(run.get("error"))[:120] if run.get("error") else ""),
            }
            for run in runs
        ]
    )
    frame = localize_columns(frame, CRAWL_COLUMN_KEYS)
    st.dataframe(frame, width="stretch", height=300, hide_index=True)

    run_options = [str(run.get("run_id")) for run in runs]

    def format_run(run_id: str) -> str:
        return next(
            (
                f"{status_label(run.get('status'), lang=lang)} · {run.get('source_id')} · "
                f"{fmt_time(run.get('started_at'))} · {run_id}"
                for run in runs
                if run.get("run_id") == run_id
            ),
            run_id,
        )

    selected_run_id = st.selectbox(
        t("crawls.inspect"),
        options=run_options,
        format_func=format_run,
        key="jv_run_inspect",
    )
    if not selected_run_id:
        return
    try:
        detail = get_run_detail(data_dir, selected_run_id)
    except RunNotFoundError as exc:
        callout(t("crawls.not_found"), str(exc), bad=True)
        return
    run = detail["run"]
    if run.get("error"):
        callout(t("crawls.run_failed"), str(run["error"]), bad=True)

    duration = (
        t("crawls.duration_value", seconds=run.get("duration_seconds"))
        if run.get("duration_seconds") is not None
        else "—"
    )
    kv_items = [
        (t("kv.source"), run.get("source_id")),
        (t("kv.status"), status_label(run.get("status"))),
        (t("kv.via"), run.get("via") or "—"),
        (t("kv.started"), fmt_time(run.get("started_at"))),
        (t("kv.duration"), duration),
        (t("kv.found"), fmt_int(run.get("records_found"))),
        (t("kv.stored"), fmt_int(run.get("records_stored"))),
        (t("kv.updated"), fmt_int(run.get("records_updated"))),
        (t("kv.duplicates"), fmt_int(run.get("records_duplicates"))),
    ]
    kv_html = "".join(
        f'<div class="jv-kv-item"><div class="jv-kv-label">{esc(label)}</div>'
        f'<div class="jv-kv-value">{esc(value)}</div></div>'
        for label, value in kv_items
    )
    st.markdown(
        f'<div class="jv-panel"><div class="jv-mono" style="font-size:.8rem;color:var(--muted)">{esc(run.get("run_id"))}</div>'
        f'<div class="jv-kv">{kv_html}</div></div>',
        unsafe_allow_html=True,
    )

    log_col, raw_col = st.columns([1.15, 1], gap="large")
    with log_col:
        section_head(t("crawls.log.title"), t("crawls.log.desc"))
        if detail["log"]:
            st.code(detail["log"], language="json")
        else:
            st.markdown(
                f'<div class="jv-empty">{esc(t("crawls.log.empty"))}</div>',
                unsafe_allow_html=True,
            )
    with raw_col:
        section_head(
            t("crawls.raw.title"),
            t("crawls.raw.desc", count=len(detail["raw_summary"])),
        )
        if detail["raw_summary"]:
            raw_frame = pd.DataFrame(detail["raw_summary"])
            st.dataframe(raw_frame, width="stretch", height=220, hide_index=True)
            with st.expander(t("crawls.raw.preview"), expanded=False):
                st.code(detail["raw_preview"] or "{}", language="json")
        else:
            st.markdown(
                f'<div class="jv-empty">{esc(t("crawls.raw.empty"))}</div>',
                unsafe_allow_html=True,
            )


def render_brain(dashboard: dict[str, Any], data_dir: Path, settings: Any) -> None:
    brain = dashboard.get("brain") or {}
    cycles = brain.get("cycles") or []
    section_head(t("brain.section.title"), t("brain.section.desc"))

    avg_iterations = (
        round(sum(int(cycle.get("iterations") or 0) for cycle in cycles) / len(cycles), 1)
        if cycles
        else 0
    )
    kv = "".join(
        f'<div class="jv-kv-item"><div class="jv-kv-label">{esc(label)}</div>'
        f'<div class="jv-kv-value">{esc(value)}</div></div>'
        for label, value in (
            (t("brain.kv.total"), fmt_int(brain.get("total"))),
            (t("brain.kv.ok"), fmt_int(brain.get("ok"))),
            (t("brain.kv.skipped"), fmt_int(brain.get("skipped"))),
            (t("brain.kv.failed"), fmt_int(brain.get("failed"))),
            (t("brain.kv.warnings"), fmt_int(brain.get("warnings"))),
            (t("brain.kv.avg_iterations"), str(avg_iterations)),
        )
    )
    st.markdown(
        f'<div class="jv-panel"><div class="jv-kv">{kv}</div></div>', unsafe_allow_html=True
    )

    if settings is not None:
        topics = getattr(settings.brain, "discovery_topics", [])
        tags = "".join(f'<span class="jv-tag">{esc(topic)}</span>' for topic in topics)
        st.markdown(
            f'<div class="jv-list-sub" style="margin:.7rem 0 .2rem">'
            f'{esc(t("brain.model_line", model=configured_model_label(settings)))}'
            + (
                esc(t("brain.fallback", models=", ".join(settings.brain.fallback_models)))
                if settings.brain.fallback_models
                else ""
            )
            + esc(
                t(
                    "brain.cap_line",
                    cap=settings.brain.max_sources,
                    budget=settings.brain.max_discovery_calls_per_cycle,
                )
            )
            + "</div>"
            f'<div class="jv-tags">{tags}</div>',
            unsafe_allow_html=True,
        )

    section_head(t("brain.cycles.title"), t("brain.cycles.desc"))
    if not cycles:
        st.markdown(
            f'<div class="jv-empty">{esc(t("brain.cycles.empty"))}</div>',
            unsafe_allow_html=True,
        )
        return

    cycle_frame = pd.DataFrame(
        [
            {
                "cycle_id": cycle.get("cycle_id"),
                "reason": reason_label(cycle.get("reason")),
                "status": status_label(str(cycle.get("status") or "")),
                "depth": cycle.get("chain_depth"),
                "iterations": cycle.get("iterations"),
                "tools": cycle.get("tool_calls"),
                "discovery": cycle.get("discovery_calls"),
                "warning": cycle.get("warning") or "",
                "error": (str(cycle.get("error"))[:80] if cycle.get("error") else ""),
                "started_at": cycle.get("started_at"),
                "summary": str(cycle.get("final_content") or "").replace("\n", " ")[:160],
            }
            for cycle in cycles
        ]
    )
    cycle_frame = localize_columns(cycle_frame, BRAIN_COLUMN_KEYS)
    st.dataframe(cycle_frame, width="stretch", height=280, hide_index=True)

    cycle_ids = [str(cycle.get("cycle_id")) for cycle in cycles]
    lang = current_language()

    def format_cycle(cycle_id: str) -> str:
        return next(
            (
                translate(
                    lang,
                    "brain.inspect_option",
                    status=status_label(cycle.get("status"), lang=lang),
                    reason=reason_label(cycle.get("reason"), lang=lang),
                    iterations=cycle.get("iterations"),
                    cycle_id=cycle_id,
                )
                for cycle in cycles
                if cycle.get("cycle_id") == cycle_id
            ),
            cycle_id,
        )

    selected_cycle_id = st.selectbox(
        t("brain.inspect"),
        options=cycle_ids,
        format_func=format_cycle,
        key="jv_cycle_inspect",
    )
    selected_cycle = next(
        (cycle for cycle in cycles if str(cycle.get("cycle_id")) == selected_cycle_id),
        None,
    )
    if selected_cycle is None:
        return
    if selected_cycle.get("error"):
        callout(t("brain.cycle.failed"), str(selected_cycle["error"]), bad=True)
    if selected_cycle.get("warning"):
        callout(t("brain.cycle.flagged"), str(selected_cycle["warning"]))

    summary = str(selected_cycle.get("final_content") or t("brain.no_final_summary"))
    st.markdown(
        f'<div class="jv-panel"><div class="jv-kv-label">{esc(t("brain.final_summary"))}</div>'
        f'<div class="jv-prose" style="margin-top:.35rem">{esc(summary)}</div></div>',
        unsafe_allow_html=True,
    )

    detail = get_cycle_detail(data_dir, selected_cycle_id)
    events = detail["events"]
    tool_calls = [event for event in events if event.get("type") == "tool_call"]
    llm_turns = [event for event in events if event.get("type") == "llm_response"]
    observation_events = [event for event in events if event.get("type") == "observation"]

    left, right = st.columns([1, 1], gap="large")
    with left:
        section_head(
            t("brain.tool_calls.title"),
            t("brain.tool_calls.desc", count=len(tool_calls)),
        )
        if not tool_calls:
            st.markdown(
                f'<div class="jv-empty">{esc(t("brain.tool_calls.empty"))}</div>',
                unsafe_allow_html=True,
            )
        for index, event in enumerate(tool_calls[:60], start=1):
            name = str(event.get("name") or "tool")
            arguments = event.get("arguments") or {}
            args_preview = json.dumps(arguments, ensure_ascii=False, default=str)[:90]
            with st.expander(f"{index}. {name} — {args_preview}", expanded=False):
                st.markdown(t("brain.tool.arguments"))
                st.code(
                    json.dumps(arguments, ensure_ascii=False, indent=2, default=str),
                    language="json",
                )
                st.markdown(t("brain.tool.result"))
                st.code(str(event.get("content") or ""), language="json")
    with right:
        section_head(t("brain.reasoning.title"), t("brain.reasoning.desc"))
        if observation_events:
            with st.expander(t("brain.observation"), expanded=False):
                st.code(
                    json.dumps(
                        observation_events[0].get("observation") or {},
                        ensure_ascii=False,
                        indent=2,
                        default=str,
                    )[:12000],
                    language="json",
                )
        if llm_turns:
            with st.expander(t("brain.model_turns", count=len(llm_turns)), expanded=False):
                for index, turn in enumerate(llm_turns, start=1):
                    content = str(turn.get("content") or "").strip()
                    calls = [str(call.get("name")) for call in turn.get("tool_calls") or []]
                    st.markdown(
                        t(
                            "brain.turn_line",
                            index=index,
                            calls=", ".join(calls) if calls else t("brain.turn_none"),
                        )
                    )
                    if content:
                        st.markdown(content)
                    if content or calls:
                        st.divider()
        with st.expander(t("brain.raw_events"), expanded=False):
            st.code(
                json.dumps(events, ensure_ascii=False, indent=2, default=str)[:15000],
                language="json",
            )


@st.fragment(run_every=3)
def render_chat_feed(history: list[dict[str, Any]], data_dir: Path) -> None:
    for message in history:
        role = str(message.get("role") or "assistant")
        with st.chat_message(role):
            if role == "user":
                st.markdown(str(message.get("content") or ""))
                continue
            request_id = message.get("request_id")
            if not request_id:
                st.markdown(str(message.get("content") or ""))
                continue
            record = get_investigation_request(data_dir, str(request_id))
            if record is None:
                st.warning(t("chat.request_not_found"))
                continue
            status = str(record.get("status") or "queued")
            if status == "completed":
                st.markdown(str(record.get("response") or t("chat.finished")))
                added = record.get("sources_added") or []
                updated = record.get("sources_updated") or []
                if added:
                    st.markdown(
                        t(
                            "chat.sources_added",
                            sources=", ".join(f"`{source}`" for source in added),
                        )
                    )
                if updated:
                    st.markdown(
                        t(
                            "chat.sources_updated",
                            sources=", ".join(f"`{source}`" for source in updated),
                        )
                    )
                meta = t(
                    "chat.meta",
                    id=record.get("id"),
                    cycle=record.get("cycle_id"),
                )
                if record.get("warning"):
                    meta += f" · {record.get('warning')}"
                st.caption(meta)
            elif status == "failed":
                st.error(str(record.get("error") or t("chat.failed")))
                st.caption(t("chat.request", id=record.get("id")))
            else:
                state = (
                    t("chat.state.queued")
                    if status == "queued"
                    else t("chat.state.running")
                )
                st.markdown(t("chat.running_line", state=state))
                st.caption(
                    t(
                        "chat.status_line",
                        id=record.get("id"),
                        status=status_label(status),
                    )
                )


def render_chat(data_dir: Path) -> None:
    section_head(t("chat.section.title"), t("chat.section.desc"))
    history = st.session_state.setdefault("jv_chat_history", [])
    if not history:
        st.markdown(
            f'<div class="jv-empty">{esc(t("chat.empty"))}</div>',
            unsafe_allow_html=True,
        )
    render_chat_feed(history, data_dir)

    prompt = st.chat_input(t("chat.input.placeholder"), key="jv_chat_prompt")
    if prompt is not None:
        cleaned = str(prompt).strip()
        if cleaned:
            history.append({"role": "user", "content": cleaned})
            try:
                record = submit_investigation_request(data_dir, cleaned)
                history.append({"role": "assistant", "request_id": record["id"]})
            except Exception as exc:
                history.append(
                    {
                        "role": "assistant",
                        "content": t("chat.submit_error", error=exc),
                    }
                )
            st.rerun()

    recent = get_recent_investigations(data_dir, limit=10)
    if recent:
        with st.expander(t("chat.recent.title"), expanded=False):
            rows = [
                {
                    "created": fmt_time(item.get("created_at")),
                    "topic": item.get("topic"),
                    "status": status_label(item.get("status")),
                    "sources_added": ", ".join(item.get("sources_added") or []),
                    "summary": str(item.get("response") or item.get("error") or "")
                    .replace("\n", " ")[:160],
                }
                for item in recent
            ]
            recent_frame = localize_columns(pd.DataFrame(rows), CHAT_COLUMN_KEYS)
            st.dataframe(recent_frame, width="stretch", hide_index=True)


def render_sources(
    dashboard: dict[str, Any], config_dir: Path, data_dir: Path, settings: Any
) -> None:
    section_head(t("sources.section.title"), t("sources.section.desc"))
    rows = dashboard.get("sources") or []
    source_ids = [str(row.get("id")) for row in rows if row.get("id")]
    if source_ids:
        selected_id = st.selectbox(
            t("sources.select"), options=source_ids, key="jv_source_config_select"
        )
        row: dict[str, Any] = next(
            (item for item in rows if item.get("id") == selected_id), {}
        )
        source_yaml = get_source_yaml(config_dir, selected_id)
        left, right = st.columns([1.15, 1], gap="large")
        with left:
            section_head(t("sources.config.title"), t("sources.config.desc"))
            if source_yaml:
                st.code(source_yaml, language="yaml")
            else:
                st.markdown(
                    f'<div class="jv-empty">{esc(t("sources.config.not_found"))}</div>',
                    unsafe_allow_html=True,
                )
        with right:
            section_head(t("sources.state.title"), t("sources.state.desc"))
            kv = "".join(
                f'<div class="jv-kv-item"><div class="jv-kv-label">{esc(label)}</div>'
                f'<div class="jv-kv-value">{esc(value)}</div></div>'
                for label, value in (
                    (t("kv.worker"), status_label(row.get("worker_status"))),
                    (t("kv.records"), fmt_int(row.get("records"))),
                    (t("kv.health"), health_label(str(row.get("health") or ""))),
                    (t("kv.latest_run"), status_label(row.get("latest_status"))),
                    (t("kv.found"), fmt_int(row.get("latest_found"))),
                    (t("kv.stored"), fmt_int(row.get("latest_stored"))),
                    (t("kv.updated"), fmt_int(row.get("latest_updated"))),
                    (t("kv.duplicates"), fmt_int(row.get("latest_duplicates"))),
                    (t("kv.schedule"), row.get("schedule")),
                    (t("kv.mode"), row.get("mode")),
                )
            )
            st.markdown(
                f'<div class="jv-panel"><div class="jv-kv">{kv}</div></div>', unsafe_allow_html=True
            )
    else:
        st.markdown(
            f'<div class="jv-empty">{esc(t("sources.empty"))}</div>', unsafe_allow_html=True
        )

    section_head(t("sources.processes.title"), t("sources.processes.desc"))
    processes = (dashboard.get("supervisor") or {}).get("processes") or []
    if processes:
        st.dataframe(pd.DataFrame(processes), width="stretch", height=240, hide_index=True)
    else:
        st.markdown(
            f'<div class="jv-empty">{esc(t("sources.processes.unavailable"))}</div>',
            unsafe_allow_html=True,
        )

    section_head(t("sources.settings.title"), "config/jarvis.yml")
    settings_yaml = get_settings_yaml(config_dir)
    if settings_yaml:
        st.code(settings_yaml, language="yaml")
    else:
        st.markdown(
            f'<div class="jv-empty">{esc(t("sources.settings.not_found"))}</div>',
            unsafe_allow_html=True,
        )

    section_head(t("sources.logs.title"), t("sources.logs.desc"))
    logs = get_logs(data_dir)
    log_cols = st.columns([1, 1], gap="large")
    with log_cols[0]:
        st.markdown(t("sources.logs.supervisor"))
        st.code(logs.get("supervisor") or t("sources.logs.no_supervisor"), language="json")
    with log_cols[1]:
        st.markdown(t("sources.logs.brain"))
        st.code(logs.get("brain") or t("sources.logs.no_brain"), language="json")


def render_ask(config_dir: Path, data_dir: Path) -> None:
    section_head(t("ask.section.title"), t("ask.section.desc"))
    history = st.session_state.setdefault("jv_ask_history", [])
    if not history:
        st.markdown(
            f'<div class="jv-empty">{esc(t("ask.empty"))}</div>',
            unsafe_allow_html=True,
        )
    for index, message in enumerate(history):
        role = str(message.get("role") or "assistant")
        with st.chat_message(role):
            if role == "user":
                st.markdown(str(message.get("content") or ""))
                continue
            if message.get("error"):
                st.error(str(message.get("content") or t("ask.error", error="")))
                continue
            st.markdown(str(message.get("answer") or ""))
            matched = int(message.get("matched_records") or 0)
            total = int(message.get("total_records") or 0)
            coverage = round(float(message.get("token_coverage") or 0.0) * 100)
            st.caption(
                t(
                    "ask.match_stats",
                    matched=fmt_int(matched),
                    total=fmt_int(total),
                    coverage=coverage,
                )
            )
            records = message.get("records") or []
            if records:
                with st.expander(t("ask.evidence", count=len(records)), expanded=False):
                    rows = [
                        {
                            "source_name": record.get("source_name")
                            or record.get("source_id"),
                            "title": record.get("title"),
                            "url": record.get("url"),
                            "published_at": record.get("published_at"),
                            "collected_at": record.get("collected_at"),
                            "snippet": record.get("snippet"),
                            "score": record.get("score"),
                        }
                        for record in records
                    ]
                    frame = localize_columns(pd.DataFrame(rows), ASK_EVIDENCE_COLUMN_KEYS)
                    st.dataframe(frame, width="stretch", hide_index=True)
            if message.get("insufficient"):
                st.markdown(
                    f'<div class="jv-list-sub" style="margin:.4rem 0 .3rem">'
                    f'{esc(t("ask.insufficient"))}</div>',
                    unsafe_allow_html=True,
                )
                crawl_request = message.get("crawl_request")
                submitted = False
                if isinstance(crawl_request, dict):
                    request_id = crawl_request.get("id")
                    if request_id:
                        latest_request = get_investigation_request(data_dir, str(request_id))
                        if latest_request is not None:
                            crawl_request = latest_request
                            message["crawl_request"] = latest_request
                    request_status = str(crawl_request.get("status") or "queued")
                    if request_status == "failed":
                        st.warning(
                            t(
                                "ask.crawl_failed",
                                error=crawl_request.get("error")
                                or status_label(request_status),
                            )
                        )
                    else:
                        st.success(
                            t(
                                "ask.crawl_submitted",
                                id=crawl_request.get("id") or "—",
                                status=status_label(request_status),
                            )
                        )
                        submitted = True
                if not submitted:
                    if st.button(
                        t("ask.crawl_more"),
                        key=f"jv_ask_crawl_{index}",
                        width="stretch",
                    ):
                        question = str(message.get("question") or "")
                        try:
                            request_record = submit_investigation_request(
                                data_dir, question
                            )
                        except Exception as exc:
                            request_record = {
                                "status": "failed",
                                "error": f"{type(exc).__name__}: {exc}",
                            }
                        message["crawl_request"] = request_record
                        st.rerun()

    prompt = st.chat_input(t("ask.input.placeholder"), key="jv_ask_prompt")
    if prompt is not None:
        cleaned = str(prompt).strip()
        if cleaned:
            history.append({"role": "user", "content": cleaned})
            with st.spinner(t("ask.spinner")):
                try:
                    result = ask_crawled_data(
                        config_dir,
                        data_dir,
                        cleaned,
                        language=current_language(),
                    )
                    history.append(
                        {
                            "role": "assistant",
                            "question": result.get("question") or cleaned,
                            "answer": result.get("answer") or "",
                            "records": result.get("records") or [],
                            "insufficient": bool(result.get("insufficient")),
                            "matched_records": result.get("matched_records", 0),
                            "total_records": result.get("total_records", 0),
                            "token_coverage": result.get("token_coverage", 0.0),
                        }
                    )
                except Exception as exc:
                    history.append(
                        {
                            "role": "assistant",
                            "error": True,
                            "content": t(
                                "ask.error",
                                error=f"{type(exc).__name__}: {exc}",
                            ),
                        }
                    )
            st.rerun()


def main() -> None:
    if "jv_lang" not in st.session_state:
        st.session_state["jv_lang"] = DEFAULT_LANGUAGE
    st.set_page_config(
        page_title=t("page.title"),
        page_icon="🛰️",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    st.markdown(f"<style>{CSS}</style>", unsafe_allow_html=True)

    config_dir = resolve_config_dir(None)
    data_dir = resolve_data_dir(None)

    settings = None
    try:
        settings = load_settings(config_dir)
    except ConfigError:
        settings = None

    with st.spinner(t("main.spinner")):
        dashboard = load_dashboard(config_dir, data_dir)

    view = render_sidebar(dashboard, config_dir, data_dir)
    render_hero(dashboard)

    if view == "Overview":
        render_overview(dashboard, settings, config_dir, data_dir)
    elif view == "Chat":
        render_chat(data_dir)
    elif view == "Ask":
        render_ask(config_dir, data_dir)
    elif view == "Records":
        render_records(dashboard, data_dir)
    elif view == "Crawls":
        render_crawls(dashboard, data_dir)
    elif view == "Brain":
        render_brain(dashboard, data_dir, settings)
    elif view == "Sources":
        render_sources(dashboard, config_dir, data_dir, settings)


if __name__ == "__main__":
    main()

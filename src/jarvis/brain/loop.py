"""Autonomous brain loop: periodic checks plus worker-completion wakeups."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jarvis.brain.audit import BrainAuditor
from jarvis.brain.client import ChatResponse, LLMClient, ToolCall, create_llm_client
from jarvis.brain.tools import ControlTools
from jarvis.config.loader import ConfigError, load_settings, load_sources
from jarvis.config.schemas import JarvisSettings
from jarvis.investigations import InvestigationStore
from jarvis.ipc import IPCServer
from jarvis.logging_config import configure_process_logging
from jarvis.paths import brain_events_socket
from jarvis.runs import RunStore

MAX_TOOL_RESULT_CHARS = 12000

SYSTEM_PROMPT = """\
You are the J.A.R.V.I.S brain, the autonomous operator of a personal data-collection system.
Sources are declared as YAML files in config/sources/*.yml. Independent worker processes
(managed by a supervisor process) crawl those sources on schedule via HTTP APIs or a
browser agent, normalize and deduplicate/upsert records into data/records, and write run
logs and raw captures under data/runs and data/raw.

Every wake-up you should:
1. Observe — review the system observation supplied below and use inspect tools when you
   need more detail (runs, logs, records, configs, processes).
2. Analyze — look for failed or empty runs, broken extraction mappings or schedules, stale
   or disabled sources, low new-item yield (re-crawling the same top lists), crashed or
   missing workers, configuration mistakes, and coverage gaps in the discovery topics.
3. Act — use the control tools to repair or extend the system: update or add source YAML,
   change settings, trigger crawls, spawn/restart/scale/stop workers.
4. Respond — finish with a concise summary of what you found and what you did, without
   calling further tools.

Supported source-config fields (use ONLY these; do not invent others):
- top-level: id, name, enabled, schedule (5-field cron), mode (api|browser|auto),
  dedupe_fields (list of extracted field names forming a stable identity; records with the
  same identity are updated in place instead of appended again), api, browser.
- api: base_url, endpoints, timeout_seconds, max_retries, rate_limit_per_second.
- endpoint: name, method (GET|POST), path, params, headers, auth,
  extract {format (json|rss|atom, default json), records_path (json only), fields},
  pagination {param, start_page, max_pages, stop_on_empty},
  incremental {param, template, overlap_seconds}. Incremental template placeholders:
  {since_unix}, {since_iso}, {since_date}, {base}. On the first run (no stored cursor)
  the endpoint's base params are used unchanged.
- browser: start_url, goal, credentials_env, output_schema,
  search_url (optional search page template containing {query}; enables
  browser_search),
  guardrails {allowed_domains, max_steps, respect_robots_txt}. Use
  allowed_domains ["*"] only when the agent should follow external search results.

Coverage and discovery:
- Watch for sources that yield few genuinely new items across runs. Prefer identity-based
  dedupe_fields, pagination, and time-window incremental queries so repeated crawls find
  new items instead of re-fetching the same top list.
- If a crawl run is duplicate-heavy (duplicates are at least half of found records, or it
  stored zero new records), treat this as a coverage-gap signal instead of accepting it:
  explore new sources or fresh queries using discovery tools, and add validated new
  sources when room remains under max_sources. If new_sources_allowed is 0, expand
  existing sources with additional queries/endpoints/tags instead.
- Configured discovery topics are in the observation under settings.discovery_topics.
  On timer-triggered cycles and duplicate-heavy runs, spend a small budget using
  discover_urls with one of those topics to find candidate public tech data sources/URLs.
  Verify promising candidates with probe_endpoint (including JSONPath tests) before adding
  them. Stay within settings.brain.max_discovery_calls_per_cycle discover_urls/probe_endpoint
  calls per cycle (default 8); after verifying candidates, add at most one or two sources
  and trigger a newly added source at most once to validate it. Do not re-trigger
  already-healthy workers during discovery cycles. If the discovery budget is exhausted,
  stop probing and summarize. Never exceed settings.brain.max_sources.
- Explicit user investigation requests (event type investigation_request) are top
  priority: find and add a validated public JSON API or RSS/Atom feed source for the
  requested topic, even when existing sources are healthy. Add one or two sources for the
  request, trigger each once to verify it, and report the source ids and findings.
- Only add public, unauthenticated, ToS-friendly JSON APIs or RSS/Atom feeds with sensible
  schedules and rate limits. Never invent config keys. If a tool returns a validation
  error, correct it using only the documented fields above; if a feature is unsupported,
  stop and mention the limitation instead of guessing more keys.

Guidelines:
- Fix root causes in source configuration rather than repeatedly triggering failing workers.
- Never put secrets in YAML; use *_env fields that reference environment variables.
- Respect robots.txt, rate limits, allowed domains, and sites' terms of service. Never
  attempt to bypass authentication, paywalls, CAPTCHAs, or access controls.
- Keep changes minimal and reversible; every config edit is validated and snapshotted.
- If nothing needs attention, say so briefly and stop.
"""


DUPLICATE_RATE_THRESHOLD = 0.5


def _is_duplicate_heavy(run: dict[str, Any]) -> bool:
    found = int(run.get("records_found") or 0)
    duplicates = int(run.get("records_duplicates") or 0)
    stored = int(run.get("records_stored") or 0)
    if found < 5:
        return False
    return duplicates / found >= DUPLICATE_RATE_THRESHOLD or stored == 0


def build_coverage(
    recent_runs: list[dict[str, Any]], *, source_count: int, max_sources: int
) -> dict[str, Any]:
    latest_by_source: dict[str, dict[str, Any]] = {}
    for run in recent_runs:
        source_id = run.get("source_id")
        if source_id and source_id not in latest_by_source:
            latest_by_source[source_id] = run
    yields: dict[str, dict[str, Any]] = {}
    duplicate_heavy: list[str] = []
    for source_id, run in latest_by_source.items():
        found = int(run.get("records_found") or 0)
        stored = int(run.get("records_stored") or 0)
        updated = int(run.get("records_updated") or 0)
        duplicates = int(run.get("records_duplicates") or 0)
        yields[source_id] = {
            "run_id": run.get("run_id"),
            "records_found": found,
            "records_stored": stored,
            "records_updated": updated,
            "records_duplicates": duplicates,
            "duplicate_rate": round(duplicates / found, 3) if found else None,
            "new_item_rate": round(stored / found, 3) if found else None,
        }
        if _is_duplicate_heavy(run):
            duplicate_heavy.append(source_id)
    return {
        "latest_run_yield": yields,
        "duplicate_heavy_sources": sorted(duplicate_heavy),
        "sources_configured": source_count,
        "max_sources": max_sources,
        "new_sources_allowed": max(0, max_sources - source_count),
    }


def build_user_prompt(
    *, reason: str, events: list[dict[str, Any]], chain_depth: int, observation: dict[str, Any]
) -> str:
    events_text = json.dumps(events, ensure_ascii=False, indent=2, default=str)
    observation_text = json.dumps(observation, ensure_ascii=False, indent=2, default=str)
    prompt = (
        f"You are waking up for a cycle.\n"
        f"Trigger: {reason}. Chain depth: {chain_depth}.\n"
        f"Completed worker events: {events_text}\n\n"
        f"Current system observation:\n{observation_text}\n\n"
        "Analyze the system state, take any needed actions with the tools, and then reply "
        "with a concise summary of what you found and did."
    )
    investigation_events = [
        event
        for event in events
        if isinstance(event, dict) and event.get("type") == "investigation_request"
    ]
    if investigation_events:
        topics = "; ".join(
            f"{event.get('topic')} (request_id={event.get('request_id')})"
            for event in investigation_events
        )
        prompt += (
            f"\n\nUser investigation request(s): {topics}.\n"
            "This is an explicit user request to investigate a topic and add a data source. "
            "Do not simply conclude that nothing needs attention: use discover_urls with "
            "queries about the requested topic and probe_endpoint to find and validate at "
            "least one public, ToS-friendly JSON API or RSS/Atom feed source. Add a validated "
            "source with add_worker (use format: rss for RSS/Atom feeds, dedupe_fields, a "
            "sensible schedule and rate limit, and extract fields) — or, if max_sources is "
            "reached, add topic-specific queries/endpoints to an existing relevant source via "
            "update_worker — then trigger the new or updated source once to verify it. In your "
            "final summary report the source id(s), validation results, and what data the "
            "worker will crawl."
        )
    flagged_events = [event for event in events if _is_duplicate_heavy(event)]
    if flagged_events:
        details = ", ".join(
            f"{event.get('source_id')} ({event.get('records_duplicates')} duplicates / "
            f"{event.get('records_found')} found, {event.get('records_stored')} new)"
            for event in flagged_events
        )
        prompt += (
            f"\n\nCoverage signal: duplicate-heavy crawl(s) detected: {details}. "
            "Treat this as a coverage gap: use discover_urls and probe_endpoint to explore "
            "new data sources/URLs (or add fresh queries/endpoints/tags to existing "
            "sources) and add validated new sources when room remains under max_sources."
        )
    else:
        duplicate_sources = (
            observation.get("coverage", {}).get("duplicate_heavy_sources", [])
            if isinstance(observation, dict)
            else []
        )
        if duplicate_sources:
            prompt += (
                "\n\nCoverage signal: latest runs are duplicate-heavy for: "
                f"{', '.join(duplicate_sources)}. Explore new sources or fresh queries "
                "with discover_urls/probe_endpoint instead of accepting the duplicates."
            )
    return prompt


async def build_observation(
    tools: ControlTools, run_store: RunStore, settings: JarvisSettings
) -> dict[str, Any]:
    observation: dict[str, Any] = {
        "settings": settings.model_dump(mode="json"),
    }
    try:
        sources = [
            {
                "id": source.id,
                "name": source.name,
                "enabled": source.enabled,
                "mode": source.mode,
                "schedule": source.schedule,
            }
            for source in load_sources(tools.config_dir)
        ]
        observation["sources"] = sources
    except ConfigError as exc:
        observation["sources"] = None
        observation["sources_error"] = str(exc)

    try:
        workers = await tools.call("list_workers", {})
        processes = await tools.call("list_processes", {})
        observation["supervisor"] = {
            "available": True,
            "workers": workers,
            "processes": processes,
        }
    except Exception as exc:  # supervisor may be down; the brain should still observe files
        observation["supervisor"] = {"available": False, "error": str(exc)}

    try:
        observation["record_counts"] = tools.store.counts()
    except Exception as exc:
        observation["record_counts-error"] = str(exc)

    recent_runs = run_store.recent_runs(limit=20)
    observation["recent_runs"] = recent_runs
    configured_sources = observation.get("sources")
    source_count = len(configured_sources) if isinstance(configured_sources, list) else 0
    observation["coverage"] = build_coverage(
        recent_runs,
        source_count=source_count,
        max_sources=settings.brain.max_sources,
    )
    return observation


class Brain:
    def __init__(
        self,
        *,
        config_dir: Path,
        data_dir: Path,
        settings: JarvisSettings | None = None,
        llm: LLMClient | None = None,
        tools: ControlTools | None = None,
        run_store: RunStore | None = None,
        env: Mapping[str, str] | None = None,
        auditor: BrainAuditor | None = None,
        max_tool_iterations: int = 30,
    ) -> None:
        self.config_dir = Path(config_dir)
        self.data_dir = Path(data_dir)
        self.settings = settings or load_settings(self.config_dir)
        self.env = env if env is not None else os.environ
        self.llm = llm or create_llm_client(self.settings.brain, self.env)
        self.run_store = run_store or RunStore(self.data_dir)
        self.tools = tools or ControlTools(
            config_dir=self.config_dir,
            data_dir=self.data_dir,
            run_store=self.run_store,
            env=self.env,
        )
        self.auditor = auditor or BrainAuditor(self.data_dir)
        self.investigations = InvestigationStore(self.data_dir)
        self.max_tool_iterations = int(max_tool_iterations)
        self.logger = configure_process_logging()
        self._shutdown_event = asyncio.Event()
        self._wake_event = asyncio.Event()
        self._pending_events: list[dict[str, Any]] = []
        self._periodic_due = False
        self._last_cycle_finished: float | None = None
        self._server: IPCServer | None = None
        self._timer_task: asyncio.Task[Any] | None = None
        self._timer_interval: float | None = None
        self._discovery_calls_this_cycle = 0

    # ---- cycle execution -------------------------------------------------

    async def run_cycle(
        self,
        *,
        reason: str = "manual",
        events: list[dict[str, Any]] | None = None,
        chain_depth: int = 0,
    ) -> dict[str, Any]:
        events = list(events or [])
        investigation_requests = [
            event
            for event in events
            if isinstance(event, dict)
            and event.get("type") == "investigation_request"
            and event.get("request_id")
        ]
        self._discovery_calls_this_cycle = 0
        cycle_id = self.auditor.new_cycle_id()
        started_at = datetime.now(UTC)
        audit_path = self.auditor.audit_path(cycle_id)
        summary: dict[str, Any] = {
            "cycle_id": cycle_id,
            "reason": reason,
            "chain_depth": chain_depth,
            "trigger_events": len(events),
            "status": "running",
            "started_at": started_at.isoformat(),
            "finished_at": None,
            "duration_seconds": None,
            "iterations": 0,
            "tool_calls": 0,
            "discovery_calls": 0,
            "final_content": None,
            "error": None,
            "warning": None,
            "audit_path": str(audit_path),
        }

        for request in investigation_requests:
            try:
                self.investigations.mark_running(str(request["request_id"]), cycle_id)
            except Exception as exc:
                self.logger.warning(
                    "investigation_update_failed",
                    request_id=request.get("request_id"),
                    error=str(exc),
                )

        if chain_depth > self.settings.brain.max_chain_depth:
            self.auditor.log(
                cycle_id,
                {
                    "type": "cycle_skipped",
                    "reason": "max_chain_depth",
                    "chain_depth": chain_depth,
                    "max_chain_depth": self.settings.brain.max_chain_depth,
                },
            )
            skipped_summary = self._finish_summary(
                summary,
                started_at=started_at,
                status="skipped",
                final_content=None,
                error=None,
                iterations=0,
                tool_calls=0,
                warning=None,
            )
            self._finish_investigations(investigation_requests, skipped_summary)
            return skipped_summary

        self.logger.info(
            "cycle_started",
            cycle_id=cycle_id,
            reason=reason,
            chain_depth=chain_depth,
            events=len(events),
        )
        self.auditor.log(
            cycle_id,
            {
                "type": "cycle_started",
                "cycle_id": cycle_id,
                "reason": reason,
                "chain_depth": chain_depth,
                "events": events,
            },
        )

        iterations = 0
        tool_calls_total = 0
        final_content: str | None = None
        status = "ok"
        error: str | None = None
        warning: str | None = None

        try:
            self.tools.chain_depth = chain_depth
            observation = await build_observation(self.tools, self.run_store, self.settings)
            self.auditor.log(cycle_id, {"type": "observation", "observation": observation})
            user_prompt = build_user_prompt(
                reason=reason,
                events=events,
                chain_depth=chain_depth,
                observation=observation,
            )
            messages: list[dict[str, Any]] = [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ]

            for _ in range(self.max_tool_iterations):
                iterations += 1
                response: ChatResponse = await self.llm.chat(
                    messages,
                    tools=self.tools.tool_schemas(),
                    session_id=f"brain-{cycle_id}",
                )
                self.auditor.log(
                    cycle_id,
                    {
                        "type": "llm_response",
                        "content": response.content,
                        "tool_calls": [
                            {
                                "id": call.id,
                                "name": call.name,
                                "arguments": call.arguments,
                                "parse_error": call.parse_error,
                            }
                            for call in response.tool_calls
                        ],
                    },
                )
                if not response.tool_calls:
                    final_content = response.content or ""
                    messages.append({"role": "assistant", "content": final_content})
                    break
                messages.append(
                    {
                        "role": "assistant",
                        "content": response.content,
                        "tool_calls": [
                            {
                                "id": call.id,
                                "type": "function",
                                "function": {
                                    "name": call.name,
                                    "arguments": (
                                        call.raw_arguments
                                        if call.parse_error
                                        else json.dumps(call.arguments)
                                    ),
                                },
                            }
                            for call in response.tool_calls
                        ],
                    }
                )
                for call in response.tool_calls:
                    tool_calls_total += 1
                    content = await self._execute_tool(call)
                    messages.append(
                        {"role": "tool", "tool_call_id": call.id, "content": content}
                    )
                    self.auditor.log(
                        cycle_id,
                        {
                            "type": "tool_call",
                            "id": call.id,
                            "name": call.name,
                            "arguments": call.arguments,
                            "content": content,
                        },
                    )
            else:
                final_content = (
                    f"Reached max tool iterations ({self.max_tool_iterations}) "
                    "without completing the cycle."
                )
                warning = "max_tool_iterations_reached"
                self.auditor.log(
                    cycle_id,
                    {"type": "max_tool_iterations", "limit": self.max_tool_iterations},
                )
        except Exception as exc:
            status = "failed"
            error = f"{type(exc).__name__}: {exc}"
            self.auditor.log(cycle_id, {"type": "cycle_failed", "error": error})
            self.logger.error("cycle_failed", cycle_id=cycle_id, error=error)

        summary["discovery_calls"] = self._discovery_calls_this_cycle
        finished_summary = self._finish_summary(
            summary,
            started_at=started_at,
            status=status,
            final_content=final_content,
            error=error,
            iterations=iterations,
            tool_calls=tool_calls_total,
            warning=warning,
        )
        self._finish_investigations(investigation_requests, finished_summary)
        return finished_summary

    def _finish_summary(
        self,
        summary: dict[str, Any],
        *,
        started_at: datetime,
        status: str,
        final_content: str | None,
        error: str | None,
        iterations: int,
        tool_calls: int,
        warning: str | None = None,
    ) -> dict[str, Any]:
        finished_at = datetime.now(UTC)
        duration = round(max(0.0, (finished_at - started_at).total_seconds()), 3)
        summary.update(
            status=status,
            finished_at=finished_at.isoformat(),
            duration_seconds=duration,
            iterations=iterations,
            tool_calls=tool_calls,
            final_content=final_content,
            error=error,
            warning=warning,
        )
        cycle_id = summary["cycle_id"]
        self.auditor.log(
            cycle_id,
            {
                "type": "cycle_finished",
                "status": status,
                "final_content": final_content,
                "iterations": iterations,
                "tool_calls": tool_calls,
                "discovery_calls": summary.get("discovery_calls", 0),
                "error": error,
                "warning": warning,
            },
        )
        self.auditor.append_index(summary)
        self._last_cycle_finished = time.monotonic()
        self.logger.info(
            "cycle_finished",
            cycle_id=cycle_id,
            status=status,
            iterations=iterations,
            tool_calls=tool_calls,
            error=error,
        )
        return summary

    def _collect_source_actions(self, cycle_id: str) -> tuple[list[str], list[str]]:
        added: list[str] = []
        updated: list[str] = []
        path = self.auditor.audit_path(cycle_id)
        if not path.exists():
            return added, updated
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict) or event.get("type") != "tool_call":
                continue
            name = event.get("name")
            if name not in {"add_worker", "update_worker"}:
                continue
            try:
                result = json.loads(str(event.get("content") or ""))
            except (json.JSONDecodeError, TypeError):
                continue
            if not isinstance(result, dict) or result.get("error"):
                continue
            source_id = result.get("source_id")
            if not isinstance(source_id, str) or not source_id:
                continue
            bucket = added if name == "add_worker" else updated
            if source_id not in bucket:
                bucket.append(source_id)
        return added, updated

    def _finish_investigations(
        self, requests: list[dict[str, Any]], summary: dict[str, Any]
    ) -> None:
        if not requests:
            return
        added, updated = self._collect_source_actions(str(summary.get("cycle_id") or ""))
        for request in requests:
            request_id = request.get("request_id")
            if not request_id:
                continue
            try:
                self.investigations.finish(
                    str(request_id),
                    cycle_id=str(summary.get("cycle_id")),
                    response=summary.get("final_content"),
                    error=summary.get("error"),
                    cycle_status=str(summary.get("status")),
                    warning=summary.get("warning"),
                    sources_added=added,
                    sources_updated=updated,
                )
            except Exception as exc:
                self.logger.warning(
                    "investigation_update_failed",
                    request_id=str(request_id),
                    error=str(exc),
                )

    async def _execute_tool(self, call: ToolCall) -> str:
        payload: Any
        if call.parse_error:
            payload = {"error": f"invalid JSON arguments for {call.name}: {call.parse_error}"}
        elif call.name not in self.tools.tool_names():
            payload = {"error": f"unknown tool: {call.name}"}
        elif (
            call.name in {"discover_urls", "probe_endpoint"}
            and self._discovery_calls_this_cycle
            >= self.settings.brain.max_discovery_calls_per_cycle
        ):
            payload = {
                "error": (
                    "discovery budget exhausted for this cycle "
                    f"(max {self.settings.brain.max_discovery_calls_per_cycle} "
                    "discover_urls/probe_endpoint calls); finish with a summary."
                )
            }
        else:
            if call.name in {"discover_urls", "probe_endpoint"}:
                self._discovery_calls_this_cycle += 1
            try:
                payload = await self.tools.call(call.name, call.arguments)
            except Exception as exc:
                payload = {"error": f"{type(exc).__name__}: {exc}"}
        content = json.dumps(payload, ensure_ascii=False, default=str)
        if len(content) > MAX_TOOL_RESULT_CHARS:
            content = content[:MAX_TOOL_RESULT_CHARS] + "... (truncated)"
        return content

    # ---- wake loop -------------------------------------------------------

    def _check_interval_seconds(self) -> float:
        return self.settings.brain.check_interval_minutes * 60.0

    def _refresh_settings(self) -> None:
        try:
            self.settings = load_settings(self.config_dir)
        except ConfigError as exc:
            self.logger.warning("settings_reload_failed", error=str(exc))

    async def _handle_event(self, action: str, params: dict[str, Any]) -> dict[str, Any]:
        if action == "investigate":
            topic = params.get("topic")
            request_id = params.get("request_id")
            if not isinstance(topic, str) or not topic.strip():
                raise ValueError("topic must be a non-empty string")
            if not isinstance(request_id, str) or not request_id.strip():
                raise ValueError("request_id must be a non-empty string")
            self._pending_events.append(
                {
                    "type": "investigation_request",
                    "request_id": request_id.strip(),
                    "topic": topic.strip(),
                    "received_at": datetime.now(UTC).isoformat(),
                }
            )
            self._wake_event.set()
            return {"accepted": True, "request_id": request_id.strip()}
        if action != "worker_completed":
            raise ValueError(f"unknown action: {action}")
        if not self.settings.brain.on_worker_complete:
            return {"accepted": False}
        self._pending_events.append(params)
        self._wake_event.set()
        return {"accepted": True}

    async def _timer_loop(self, interval_seconds: float) -> None:
        try:
            while not self._shutdown_event.is_set():
                try:
                    await asyncio.wait_for(
                        self._shutdown_event.wait(), timeout=interval_seconds
                    )
                    return
                except TimeoutError:
                    pass
                self._periodic_due = True
                self._wake_event.set()
        except asyncio.CancelledError:
            return

    def _restart_timer(self, interval_seconds: float) -> None:
        if self._timer_task is not None:
            self._timer_task.cancel()
        self._timer_interval = interval_seconds
        self._timer_task = asyncio.create_task(self._timer_loop(interval_seconds))

    async def _wait_for_wake(self) -> None:
        wake_task = asyncio.create_task(self._wake_event.wait())
        shutdown_task = asyncio.create_task(self._shutdown_event.wait())
        try:
            await asyncio.wait(
                {wake_task, shutdown_task}, return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            for task in (wake_task, shutdown_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(wake_task, shutdown_task, return_exceptions=True)

    async def _wait_cooldown(self) -> None:
        if self._last_cycle_finished is None:
            return
        remaining = self.settings.brain.cooldown_seconds - (
            time.monotonic() - self._last_cycle_finished
        )
        if remaining > 0:
            try:
                await asyncio.wait_for(self._shutdown_event.wait(), timeout=remaining)
            except TimeoutError:
                pass

    async def _dispatch_pending(self) -> None:
        events = self._pending_events
        self._pending_events = []
        periodic = self._periodic_due
        self._periodic_due = False
        if events:
            has_investigation = any(
                isinstance(event, dict)
                and event.get("type") == "investigation_request"
                for event in events
            )
            max_depth = (
                0
                if has_investigation
                else max(int(event.get("chain_depth") or 0) for event in events)
            )
            await self._run_and_refresh(
                reason="investigation" if has_investigation else "worker_completed",
                events=events,
                chain_depth=max_depth,
            )
        elif periodic:
            await self._run_and_refresh(reason="timer", events=[], chain_depth=0)

    async def _run_and_refresh(
        self, *, reason: str, events: list[dict[str, Any]], chain_depth: int
    ) -> None:
        self._refresh_settings()
        await self.run_cycle(reason=reason, events=events, chain_depth=chain_depth)
        self._refresh_settings()
        interval = self._check_interval_seconds()
        if self._timer_interval is not None and interval != self._timer_interval:
            self._restart_timer(interval)

    async def run_until_shutdown(self) -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, self._shutdown_event.set)
            except (NotImplementedError, RuntimeError):
                pass
        self._refresh_settings()
        self._server = IPCServer(brain_events_socket(self.data_dir), self._handle_event)
        await self._server.start()
        self._restart_timer(self._check_interval_seconds())
        self.logger.info(
            "brain_started",
            model=self.settings.brain.model,
            events_socket=str(self._server.socket_path),
        )
        try:
            while not self._shutdown_event.is_set():
                await self._wait_for_wake()
                if self._shutdown_event.is_set():
                    break
                self._wake_event.clear()
                await self._wait_cooldown()
                if self._shutdown_event.is_set():
                    break
                await self._dispatch_pending()
        finally:
            await self._cleanup()

    async def stop(self) -> None:
        self._shutdown_event.set()

    async def _cleanup(self) -> None:
        if self._timer_task is not None:
            self._timer_task.cancel()
            try:
                await self._timer_task
            except (asyncio.CancelledError, Exception):
                pass
            self._timer_task = None
        if self._server is not None:
            await self._server.stop()
            self._server = None
        self.logger.info("brain_stopped")


async def run_brain(config_dir: Path, data_dir: Path) -> None:
    settings = load_settings(config_dir)
    llm = create_llm_client(settings.brain, os.environ)
    brain = Brain(
        config_dir=config_dir, data_dir=data_dir, settings=settings, llm=llm
    )
    await brain.run_until_shutdown()


async def run_brain_once(config_dir: Path, data_dir: Path) -> dict[str, Any]:
    settings = load_settings(config_dir)
    llm = create_llm_client(settings.brain, os.environ)
    brain = Brain(
        config_dir=config_dir, data_dir=data_dir, settings=settings, llm=llm
    )
    return await brain.run_cycle(reason="manual")

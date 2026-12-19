"""Command-line entrypoint for J.A.R.V.I.S."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from jarvis.assistant.queries import (
    collect_status,
    format_record,
    list_sources,
    query_records,
    search_records,
)
from jarvis.brain.client import LLMConfigError
from jarvis.config.loader import ConfigError, load_settings, load_source_file
from jarvis.ipc import IPCError
from jarvis.ipc import request as ipc_request
from jarvis.paths import (
    resolve_config_dir,
    resolve_data_dir,
    supervisor_socket,
)


def _add_dir_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--config-dir", default=None, help="config directory (default: ./config)"
    )
    parser.add_argument(
        "--data-dir", default=None, help="data directory (default: ./data)"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="jarvis", description="J.A.R.V.I.S data assistant")
    subparsers = parser.add_subparsers(dest="command", required=True)

    worker = subparsers.add_parser("worker", help="run a crawl worker process")
    worker.add_argument("--source", required=True, help="source id")
    worker.add_argument("--instance", type=int, default=0, help="worker instance number")
    _add_dir_options(worker)
    worker.set_defaults(func=_cmd_worker)

    supervisor = subparsers.add_parser("supervisor", help="run the worker supervisor process")
    _add_dir_options(supervisor)
    supervisor.set_defaults(func=_cmd_supervisor)

    validate = subparsers.add_parser("validate", help="validate settings and source YAML")
    _add_dir_options(validate)
    validate.set_defaults(func=_cmd_validate)

    brain = subparsers.add_parser("brain", help="run the autonomous brain loop")
    brain.add_argument(
        "--once", action="store_true", help="run a single brain cycle and exit"
    )
    _add_dir_options(brain)
    brain.set_defaults(func=_cmd_brain)

    trigger = subparsers.add_parser("trigger", help="trigger a crawl run via the supervisor")
    trigger.add_argument("source_id")
    trigger.add_argument("--instance", type=int, default=None)
    _add_dir_options(trigger)
    trigger.set_defaults(func=_cmd_trigger)

    status = subparsers.add_parser("status", help="show supervisor, sources, and recent runs")
    status.add_argument("--json", action="store_true")
    _add_dir_options(status)
    status.set_defaults(func=_cmd_status)

    desktop = subparsers.add_parser(
        "desktop", help="desktop agent (currently restricted to Brave Browser only)"
    )
    desktop_sub = desktop.add_subparsers(dest="desktop_command", required=True)
    desktop_run = desktop_sub.add_parser("run", help="run a goal in Brave Browser")
    desktop_run.add_argument("goal")
    desktop_run.add_argument("--url", default=None, help="initial URL to open in Brave")
    desktop_run.add_argument(
        "--search-url",
        default=None,
        help="site search URL template containing {query}, e.g. https://site/search?q={query}",
    )
    desktop_run.add_argument(
        "--allowed-domain",
        action="append",
        default=[],
        help="restrict Brave navigation to this domain (repeatable; default any http/https)",
    )
    desktop_run.add_argument("--max-steps", type=int, default=20)
    desktop_run.add_argument(
        "--headless", action="store_true", help="run Brave headless (no visible window)"
    )
    desktop_run.add_argument("--json", action="store_true")
    _add_dir_options(desktop_run)
    desktop_run.set_defaults(func=_cmd_desktop_run)

    desktop_capture = desktop_sub.add_parser(
        "capture",
        help="open Brave and capture public page text/links/screenshots (no LLM agent)",
    )
    desktop_capture.add_argument("urls", nargs="+")
    desktop_capture.add_argument(
        "--wait", type=float, default=2.0, dest="wait_seconds",
        help="Seconds to wait after page load (default 2)",
    )
    desktop_capture.add_argument(
        "--headless", action="store_true", help="run Brave without a visible window"
    )
    desktop_capture.add_argument(
        "--allowed-domain",
        action="append",
        default=[],
        help="restrict capture to this domain (repeatable; default any http/https)",
    )
    desktop_capture.add_argument(
        "--no-screenshot", action="store_false", dest="screenshot", default=True,
        help="skip saving a page screenshot",
    )
    desktop_capture.add_argument("--max-chars", type=int, default=50000)
    desktop_capture.add_argument(
        "--manual-verification",
        action="store_true",
        help=(
            "if a CAPTCHA/verification wall appears, wait for you to solve it "
            "manually in visible Brave"
        ),
    )
    desktop_capture.add_argument(
        "--manual-timeout",
        type=float,
        default=180.0,
        help="Seconds to wait for manual verification (default 180)",
    )
    desktop_capture.add_argument(
        "--ingest", action="store_true",
        help="store successful captures as JARVIS records (brave_public_capture)",
    )
    desktop_capture.add_argument("--json", action="store_true")
    _add_dir_options(desktop_capture)
    desktop_capture.set_defaults(func=_cmd_desktop_capture)

    data = subparsers.add_parser("data", help="query collected data")
    data_sub = data.add_subparsers(dest="data_command", required=True)

    data_sources = data_sub.add_parser("sources", help="list configured sources and counts")
    data_sources.add_argument("--json", action="store_true")
    _add_dir_options(data_sources)
    data_sources.set_defaults(func=_cmd_data_sources)

    data_records = data_sub.add_parser("records", help="show stored records for a source")
    data_records.add_argument("source_id")
    data_records.add_argument("--limit", type=int, default=20)
    data_records.add_argument("--search", default=None)
    data_records.add_argument("--newest-first", action="store_true")
    data_records.add_argument("--json", action="store_true")
    _add_dir_options(data_records)
    data_records.set_defaults(func=_cmd_data_records)

    data_search = data_sub.add_parser("search", help="search records across all sources")
    data_search.add_argument("query")
    data_search.add_argument("--limit", type=int, default=50)
    data_search.add_argument("--json", action="store_true")
    _add_dir_options(data_search)
    data_search.set_defaults(func=_cmd_data_search)

    return parser


def _cmd_worker(args: argparse.Namespace) -> int:
    from jarvis.worker import run_worker

    config_dir = resolve_config_dir(args.config_dir)
    data_dir = resolve_data_dir(args.data_dir)
    asyncio.run(run_worker(args.source, args.instance, config_dir, data_dir))
    return 0


def _cmd_supervisor(args: argparse.Namespace) -> int:
    from jarvis.supervisor import run_supervisor

    config_dir = resolve_config_dir(args.config_dir)
    data_dir = resolve_data_dir(args.data_dir)
    asyncio.run(run_supervisor(config_dir, data_dir))
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    config_dir = resolve_config_dir(args.config_dir)
    errors = 0
    settings_path = config_dir / "jarvis.yml"
    try:
        settings = load_settings(config_dir)
    except ConfigError as exc:
        print(f"ERROR {settings_path}: {exc}", file=sys.stderr)
        errors += 1
    else:
        print(f"OK {settings_path} (brain model: {settings.brain.model})")

    sources_dir = config_dir / "sources"
    paths = (
        sorted([*sources_dir.glob("*.yml"), *sources_dir.glob("*.yaml")])
        if sources_dir.exists()
        else []
    )
    seen: dict[str, object] = {}
    for path in paths:
        try:
            source = load_source_file(path)
        except ConfigError as exc:
            print(f"ERROR {exc}", file=sys.stderr)
            errors += 1
            continue
        if source.id in seen:
            print(
                f"ERROR duplicate source id '{source.id}' in {seen[source.id]} and {path}",
                file=sys.stderr,
            )
            errors += 1
            continue
        seen[source.id] = path
        print(
            f"OK {path} (source: {source.id}, mode={source.mode}, enabled={source.enabled})"
        )
    if errors:
        print(f"{errors} configuration error(s) found", file=sys.stderr)
        return 1
    return 0


def _cmd_brain(args: argparse.Namespace) -> int:
    config_dir = resolve_config_dir(args.config_dir)
    data_dir = resolve_data_dir(args.data_dir)
    if args.once:
        from jarvis.brain.loop import run_brain_once

        summary = asyncio.run(run_brain_once(config_dir, data_dir))
        if summary.get("final_content"):
            print(summary["final_content"])
        if summary.get("error"):
            print(f"error: {summary['error']}", file=sys.stderr)
        return 0 if summary.get("status") == "ok" else 1
    from jarvis.brain.loop import run_brain

    asyncio.run(run_brain(config_dir, data_dir))
    return 0


def _cmd_trigger(args: argparse.Namespace) -> int:
    data_dir = resolve_data_dir(args.data_dir)
    params: dict[str, object] = {"source_id": args.source_id, "chain_depth": 0}
    action = "trigger_worker"
    if args.instance is not None:
        action = "trigger_run"
        params["instance"] = args.instance
    try:
        result = asyncio.run(
            ipc_request(supervisor_socket(data_dir), action, params, timeout=10.0)
        )
    except IPCError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if result.get("started"):
        print(
            f"triggered {result.get('source_id', args.source_id)} "
            f"instance {result.get('instance', 0)} run {result.get('run_id')}"
        )
        return 0
    print(
        f"not triggered: {result.get('reason', 'unknown reason')} "
        f"(source={args.source_id}, instance={result.get('instance', 0)}, "
        f"run={result.get('run_id')})"
    )
    return 1


def _cmd_status(args: argparse.Namespace) -> int:
    config_dir = resolve_config_dir(args.config_dir)
    data_dir = resolve_data_dir(args.data_dir)
    status = asyncio.run(collect_status(config_dir, data_dir))
    if args.json:
        print(json.dumps(status, ensure_ascii=False, indent=2, default=str))
        return 0

    lines: list[str] = []
    supervisor = status["supervisor"]
    if supervisor["available"]:
        supervisor_pids = [
            process.get("pid")
            for process in supervisor["processes"]
            if process.get("type") == "supervisor"
        ]
        pid = supervisor_pids[0] if supervisor_pids else "?"
        lines.append(f"Supervisor: running (pid {pid})")
        lines.append(f"Workers ({len(supervisor['workers'])}):")
        for worker in supervisor["workers"]:
            lines.append(
                f"  {worker.get('source_id')}#{worker.get('instance')} "
                f"status={worker.get('status')} pid={worker.get('pid')} "
                f"restarts={worker.get('restarts', 0)}"
            )
    else:
        lines.append(f"Supervisor: unavailable ({supervisor.get('error')})")

    if status.get("sources_error"):
        lines.append(f"Sources error: {status['sources_error']}")
    lines.append(f"Sources ({len(status['sources'])}):")
    for source in status["sources"]:
        lines.append(
            f"  {source['id']} [{source['mode']}] enabled={source['enabled']} "
            f"schedule={source['schedule']!r} records={source['records']} "
            f"({source['name']})"
        )

    lines.append(f"Recent runs ({len(status['recent_runs'])}):")
    for run in status["recent_runs"]:
        lines.append(
            f"  {run.get('run_id')} status={run.get('status')} "
            f"source={run.get('source_id')} via={run.get('via')} "
            f"stored={run.get('records_stored')} found={run.get('records_found')} "
            f"error={run.get('error')}"
        )
    print("\n".join(lines))
    return 0


def _cmd_desktop_run(args: argparse.Namespace) -> int:
    from jarvis.desktop import DesktopAgent, DesktopError

    config_dir = resolve_config_dir(args.config_dir)
    data_dir = resolve_data_dir(args.data_dir)
    try:
        settings = load_settings(config_dir)
        agent = DesktopAgent(
            data_dir=data_dir,
            settings=settings,
            headless=args.headless,
            start_url=args.url,
            search_url=args.search_url,
            allowed_domains=args.allowed_domain or None,
            max_steps=args.max_steps,
        )
        record = asyncio.run(agent.run(args.goal))
    except (ConfigError, DesktopError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(record, ensure_ascii=False, indent=2))
        return 0
    print(record.get("result") or "")
    print(
        f"\nrun_id: {record.get('run_id')} | model: {record.get('model')} | "
        f"log: {record.get('log_path')}",
        file=sys.stderr,
    )
    return 0



def _cmd_desktop_capture(args: argparse.Namespace) -> int:
    from jarvis.desktop import DesktopError, capture_brave_pages, ingest_brave_capture

    data_dir = resolve_data_dir(args.data_dir)
    try:
        capture = asyncio.run(
            capture_brave_pages(
                args.urls,
                data_dir=data_dir,
                headless=args.headless,
                wait_seconds=args.wait_seconds,
                screenshot=args.screenshot,
                max_chars=args.max_chars,
                allowed_domains=args.allowed_domain or None,
                manual_verification=args.manual_verification,
                manual_timeout=args.manual_timeout,
                notify=lambda message: print(message, file=sys.stderr, flush=True),
            )
        )
        ingested = (
            ingest_brave_capture(data_dir, capture) if args.ingest else None
        )
    except DesktopError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if ingested is not None:
        capture["ingested"] = ingested
        Path(capture["log_path"]).write_text(
            json.dumps(capture, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    if args.json:
        print(json.dumps(capture, ensure_ascii=False, indent=2))
        return 0
    for page in capture["pages"]:
        print(
            f"[{page.get('status')}] {page.get('requested_url')} -> "
            f"{page.get('final_url') or ''} | {str(page.get('title') or '')[:80]} | "
            f"chars={page.get('char_count', 0)} links={len(page.get('links') or [])}"
        )
        if page.get("error"):
            print(f"  error: {page['error']}")
        if page.get("screenshot_path"):
            print(f"  screenshot: {page['screenshot_path']}")
    print(f"\ncapture_id: {capture['capture_id']} | log: {capture['log_path']}")
    if ingested is not None:
        print(f"ingested: {ingested}")
    return 0


def _cmd_data_sources(args: argparse.Namespace) -> int:
    config_dir = resolve_config_dir(args.config_dir)
    data_dir = resolve_data_dir(args.data_dir)
    sources = list_sources(config_dir, data_dir)
    if args.json:
        print(json.dumps(sources, ensure_ascii=False, indent=2))
        return 0
    if not sources:
        print("No sources configured.")
        return 0
    for source in sources:
        print(
            f"{source['id']}  enabled={source['enabled']}  mode={source['mode']}  "
            f"schedule={source['schedule']!r}  records={source['records']}  "
            f"name={source['name']}"
        )
    return 0


def _cmd_data_records(args: argparse.Namespace) -> int:
    data_dir = resolve_data_dir(args.data_dir)
    records = query_records(
        data_dir,
        args.source_id,
        limit=args.limit,
        search=args.search,
        newest_first=args.newest_first,
    )
    if args.json:
        print(json.dumps(records, ensure_ascii=False, indent=2))
    elif not records:
        print("No records found.")
    else:
        print("\n".join(format_record(record) for record in records))
    return 0


def _cmd_data_search(args: argparse.Namespace) -> int:
    data_dir = resolve_data_dir(args.data_dir)
    records = search_records(data_dir, args.query, limit=args.limit)
    if args.json:
        print(json.dumps(records, ensure_ascii=False, indent=2))
    elif not records:
        print("No matching records.")
    else:
        print("\n".join(format_record(record) for record in records))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (ConfigError, LLMConfigError, IPCError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

"""Crawl execution logic shared by worker processes."""

from __future__ import annotations

import inspect
import os
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jarvis.config.schemas import JarvisSettings, SourceConfig
from jarvis.crawlers.api import ApiCrawler
from jarvis.crawlers.base import CrawlError, CrawlResult
from jarvis.logging_config import get_json_logger
from jarvis.pipeline.normalize import make_record
from jarvis.pipeline.store import FilesystemStore
from jarvis.runs import RunStore
from jarvis.state import StateStore

BrowserFactory = Callable[[SourceConfig], Any]
RunCallback = Callable[[dict[str, Any]], Any]


class CrawlRunner:
    """Runs one crawl for a source, writes records, and records run metadata."""

    def __init__(
        self,
        *,
        data_dir: Path,
        settings: JarvisSettings | None = None,
        env: Mapping[str, str] | None = None,
        browser_factory: BrowserFactory | None = None,
        on_run_complete: RunCallback | None = None,
        run_store: RunStore | None = None,
        store: FilesystemStore | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.settings = settings or JarvisSettings()
        self.env = env if env is not None else os.environ
        self.browser_factory = browser_factory
        self.on_run_complete = on_run_complete
        self.run_store = run_store or RunStore(self.data_dir)
        self.store = store or FilesystemStore(self.data_dir)
        self.state_store = StateStore(self.data_dir)
        self.now = now or (lambda: datetime.now(UTC))

    async def run(
        self,
        source: SourceConfig,
        *,
        instance: int = 0,
        run_id: str | None = None,
        chain_depth: int = 0,
    ) -> dict[str, Any]:
        run_id = run_id or self.run_store.new_run_id(source.id)
        started_at = self.now()
        log_path = self.run_store.log_path(run_id)
        log_path.parent.mkdir(parents=True, exist_ok=True)

        summary: dict[str, Any] = {
            "run_id": run_id,
            "source_id": source.id,
            "instance": instance,
            "mode": source.mode,
            "via": None,
            "status": "running",
            "started_at": started_at.isoformat(),
            "finished_at": None,
            "duration_seconds": None,
            "records_found": 0,
            "records_stored": 0,
            "records_updated": 0,
            "records_duplicates": 0,
            "error": None,
            "fallback_reason": None,
            "chain_depth": chain_depth,
            "raw_path": None,
            "log_path": str(log_path),
        }
        self.run_store.write_run(summary)

        with log_path.open("a", encoding="utf-8", buffering=1) as log_file:
            logger = get_json_logger(log_file)
            try:
                logger.info(
                    "run_started",
                    run_id=run_id,
                    source_id=source.id,
                    instance=instance,
                    mode=source.mode,
                )
                result, fallback_reason = await self._crawl_with_mode(source, logger)
                summary["via"] = result.via
                summary["fallback_reason"] = fallback_reason
                summary["records_found"] = len(result.records)
                logger.info(
                    "crawl_completed",
                    records_found=len(result.records),
                    via=result.via,
                    raw_captures=len(result.raw),
                )

                collected_at = self.now()
                envelopes = [
                    make_record(
                        source_id=source.id,
                        data=record,
                        run_id=run_id,
                        collected_at=collected_at,
                        via=result.via,
                        dedupe_fields=source.dedupe_fields,
                    )
                    for record in result.records
                    if isinstance(record, dict)
                ]
                store_result = self.store.store(envelopes)
                summary["records_stored"] = store_result.new
                summary["records_updated"] = store_result.updated
                summary["records_duplicates"] = store_result.duplicates
                raw_path = self.run_store.save_raw(source.id, run_id, result.raw)
                summary["raw_path"] = str(raw_path)
                summary["status"] = "ok"
                logger.info(
                    "records_stored",
                    records_stored=store_result.new,
                    records_updated=store_result.updated,
                    records_duplicates=store_result.duplicates,
                )
            except Exception as exc:  # a failed crawl is recorded, not fatal to the worker
                error_message = (
                    str(exc)
                    if isinstance(exc, CrawlError)
                    else f"{type(exc).__name__}: {exc}"
                )
                summary["status"] = "failed"
                summary["error"] = error_message
                logger.error("run_failed", error=error_message)

            finished_at = self.now()
            summary["finished_at"] = finished_at.isoformat()
            summary["duration_seconds"] = max(
                0.0, round((finished_at - started_at).total_seconds(), 3)
            )
            self.run_store.write_run(summary)
            self.run_store.append_index(summary)
            logger.info(
                "run_completed",
                run_id=run_id,
                status=summary["status"],
                records_stored=summary["records_stored"],
                records_updated=summary["records_updated"],
                records_duplicates=summary["records_duplicates"],
                error=summary["error"],
            )

        if self.on_run_complete is not None:
            result = self.on_run_complete(summary)
            if inspect.isawaitable(result):
                await result
        return summary

    async def _crawl_with_mode(
        self, source: SourceConfig, logger: Any
    ) -> tuple[CrawlResult, str | None]:
        if source.mode == "api":
            return await ApiCrawler(
                source, env=self.env, state_store=self.state_store
            ).crawl(), None
        if source.mode == "browser":
            return await self._crawl_with_browser(source), None

        # auto mode: try API first, fall back to browser agent on error or zero records
        try:
            api_result = await ApiCrawler(
                source, env=self.env, state_store=self.state_store
            ).crawl()
        except CrawlError as exc:
            reason = f"api failed: {exc}"
            logger.warning("fallback_to_browser", reason=reason)
            return await self._crawl_with_browser(source), reason

        if api_result.records or api_result.incremental_applied:
            return api_result, None

        reason = "api produced zero records"
        logger.warning("fallback_to_browser", reason=reason)
        browser_result = await self._crawl_with_browser(source)
        combined = CrawlResult(
            records=browser_result.records,
            raw=[*api_result.raw, *browser_result.raw],
            via=browser_result.via,
        )
        return combined, reason

    async def _crawl_with_browser(self, source: SourceConfig) -> CrawlResult:
        if source.browser is None:
            raise CrawlError(f"source {source.id!r} has no browser config")
        if self.browser_factory is not None:
            crawler = self.browser_factory(source)
        else:
            from jarvis.crawlers.browser import BrowserCrawler

            crawler = BrowserCrawler(source, settings=self.settings, env=self.env)
        return await crawler.crawl()

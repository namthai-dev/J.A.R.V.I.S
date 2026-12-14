"""Worker process: one crawl worker with its own scheduler and control socket."""

from __future__ import annotations

import asyncio
import os
import signal
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from jarvis.config.loader import ConfigError, load_settings, load_sources
from jarvis.config.schemas import JarvisSettings, SourceConfig
from jarvis.ipc import IPCError, IPCServer
from jarvis.ipc import request as ipc_request
from jarvis.logging_config import configure_process_logging
from jarvis.paths import supervisor_socket, worker_socket
from jarvis.runs import RunStore
from jarvis.worker_runtime import CrawlRunner

JOB_ID = "crawl"


class Worker:
    def __init__(
        self,
        source_id: str,
        instance: int,
        *,
        config_dir: Path,
        data_dir: Path,
        settings: JarvisSettings | None = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self.source_id = source_id
        self.instance = instance
        self.config_dir = Path(config_dir)
        self.data_dir = Path(data_dir)
        self.settings = settings or load_settings(self.config_dir)
        self.env = env if env is not None else os.environ
        self.socket_path = worker_socket(self.data_dir, self.source_id, self.instance)
        self.run_store = RunStore(self.data_dir)
        self.logger = configure_process_logging()
        self._source: SourceConfig | None = None
        self._server: IPCServer | None = None
        self._scheduler: AsyncIOScheduler | None = None
        self._shutdown_event = asyncio.Event()
        self._current_task: asyncio.Task[Any] | None = None
        self._current_run_id: str | None = None
        self._runner = CrawlRunner(
            data_dir=self.data_dir,
            settings=self.settings,
            env=self.env,
            on_run_complete=self._notify_complete,
        )

    def _find_source(self) -> SourceConfig:
        for source in load_sources(self.config_dir):
            if source.id == self.source_id:
                return source
        raise ConfigError(f"source config not found: {self.source_id!r}")

    async def start(self) -> None:
        self._source = self._find_source()
        self._server = IPCServer(self.socket_path, self._handle_ipc)
        await self._server.start()
        self._scheduler = AsyncIOScheduler(timezone="UTC")
        self._reschedule()
        self._scheduler.start()
        self.logger.info(
            "worker_started",
            source_id=self.source_id,
            instance=self.instance,
            pid=os.getpid(),
            enabled=self._source.enabled,
            schedule=self._source.schedule,
        )

    def _reschedule(self) -> None:
        assert self._scheduler is not None and self._source is not None
        if self._scheduler.get_job(JOB_ID) is not None:
            self._scheduler.remove_job(JOB_ID)
        if self._source.enabled:
            trigger = CronTrigger.from_crontab(self._source.schedule, timezone="UTC")
            self._scheduler.add_job(
                self._scheduled_crawl,
                trigger,
                id=JOB_ID,
                max_instances=1,
                coalesce=True,
                replace_existing=True,
            )

    def _is_busy(self) -> bool:
        return self._current_task is not None and not self._current_task.done()

    def _launch_run(self, run_id: str, chain_depth: int) -> asyncio.Task[Any]:
        task = asyncio.create_task(self._execute_run(run_id, chain_depth))
        self._current_task = task
        self._current_run_id = run_id

        def _clear(finished: asyncio.Task[Any]) -> None:
            if self._current_task is finished:
                self._current_task = None
                self._current_run_id = None

        task.add_done_callback(_clear)
        return task

    async def _execute_run(self, run_id: str, chain_depth: int) -> dict[str, Any] | None:
        assert self._source is not None
        try:
            return await self._runner.run(
                self._source, instance=self.instance, run_id=run_id, chain_depth=chain_depth
            )
        except Exception as exc:  # keep the worker alive even if persistence/callback fails
            self.logger.error(
                "run_task_error",
                run_id=run_id,
                error=f"{type(exc).__name__}: {exc}",
            )
            return None

    async def _scheduled_crawl(self) -> None:
        if self._source is None or not self._source.enabled:
            return
        if self._is_busy():
            self.logger.warning(
                "scheduled_run_skipped",
                source_id=self.source_id,
                reason="worker_busy",
                current_run_id=self._current_run_id,
            )
            return
        run_id = self.run_store.new_run_id(self.source_id)
        task = self._launch_run(run_id, 0)
        await task

    async def _notify_complete(self, summary: dict[str, Any]) -> None:
        try:
            await ipc_request(
                supervisor_socket(self.data_dir),
                "notify_run_complete",
                summary,
                timeout=5.0,
            )
        except IPCError as exc:
            self.logger.warning(
                "notify_supervisor_failed",
                run_id=summary.get("run_id"),
                error=str(exc),
            )

    async def _handle_ipc(self, action: str, params: dict[str, Any]) -> Any:
        if action == "ping":
            return {
                "source_id": self.source_id,
                "instance": self.instance,
                "pid": os.getpid(),
                "running": self._is_busy(),
                "current_run_id": self._current_run_id,
            }
        if action == "trigger":
            chain_depth = int(params.get("chain_depth") or 0)
            if self._is_busy():
                return {
                    "started": False,
                    "reason": "already_running",
                    "run_id": self._current_run_id,
                    "source_id": self.source_id,
                    "instance": self.instance,
                }
            if self._source is None or not self._source.enabled:
                return {
                    "started": False,
                    "reason": "disabled",
                    "run_id": None,
                    "source_id": self.source_id,
                    "instance": self.instance,
                }
            run_id = self.run_store.new_run_id(self.source_id)
            self._launch_run(run_id, chain_depth)
            self.logger.info(
                "run_triggered",
                run_id=run_id,
                source_id=self.source_id,
                instance=self.instance,
                chain_depth=chain_depth,
            )
            return {
                "started": True,
                "run_id": run_id,
                "source_id": self.source_id,
                "instance": self.instance,
            }
        if action == "reload":
            source = self._find_source()
            self._source = source
            self._reschedule()
            self.logger.info(
                "config_reloaded",
                source_id=self.source_id,
                enabled=source.enabled,
                schedule=source.schedule,
            )
            return {"reloaded": True, "enabled": source.enabled, "schedule": source.schedule}
        if action == "shutdown":
            self._shutdown_event.set()
            return {"stopping": True, "source_id": self.source_id, "instance": self.instance}
        raise ValueError(f"unknown action: {action}")

    async def run_until_shutdown(self) -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, self._shutdown_event.set)
            except (NotImplementedError, RuntimeError):
                pass
        await self.start()
        try:
            await self._shutdown_event.wait()
        finally:
            await self._cleanup()

    async def _cleanup(self) -> None:
        self.logger.info("worker_stopping", source_id=self.source_id, instance=self.instance)
        if self._scheduler is not None:
            try:
                self._scheduler.shutdown(wait=False)
            except Exception:
                pass
        task = self._current_task
        if task is not None and not task.done():
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=5.0)
            except TimeoutError:
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
            except Exception:
                pass
        if self._server is not None:
            await self._server.stop()
        self.logger.info("worker_stopped", source_id=self.source_id, instance=self.instance)


async def run_worker(source_id: str, instance: int, config_dir: Path, data_dir: Path) -> None:
    worker = Worker(source_id, instance, config_dir=config_dir, data_dir=data_dir)
    await worker.run_until_shutdown()

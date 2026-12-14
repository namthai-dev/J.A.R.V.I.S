"""Supervisor process: owns worker process lifecycle and the control socket."""

from __future__ import annotations

import asyncio
import os
import signal
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jarvis.config.loader import load_settings, load_sources
from jarvis.config.schemas import JarvisSettings, SourceConfig
from jarvis.ipc import IPCError, IPCServer
from jarvis.ipc import request as ipc_request
from jarvis.logging_config import configure_process_logging
from jarvis.paths import brain_events_socket, supervisor_socket, worker_socket
from jarvis.runs import RunStore


@dataclass
class WorkerHandle:
    source_id: str
    instance: int
    socket_path: Path
    process: asyncio.subprocess.Process | None = None
    status: str = "starting"
    started_at: str | None = None
    restarts: int = 0
    consecutive_failures: int = 0
    last_exit_code: int | None = None
    last_error: str | None = None
    stop_requested: bool = False
    log_path: Path | None = None
    restart_task: asyncio.Task[Any] | None = None

    def summary(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "instance": self.instance,
            "pid": self.process.pid if self.process is not None else None,
            "status": self.status,
            "socket_path": str(self.socket_path),
            "started_at": self.started_at,
            "restarts": self.restarts,
            "last_exit_code": self.last_exit_code,
            "last_error": self.last_error,
        }


class Supervisor:
    def __init__(
        self,
        *,
        config_dir: Path,
        data_dir: Path,
        settings: JarvisSettings | None = None,
        env: Mapping[str, str] | None = None,
        startup_timeout_seconds: float = 15.0,
        monitor_interval_seconds: float = 0.3,
        restart_backoff_seconds: float = 0.5,
        max_restart_attempts: int = 5,
    ) -> None:
        self.config_dir = Path(config_dir)
        self.data_dir = Path(data_dir)
        self.settings = settings or load_settings(self.config_dir)
        self.env = env if env is not None else os.environ
        self.socket_path = supervisor_socket(self.data_dir)
        self.run_store = RunStore(self.data_dir)
        self.logger = configure_process_logging()
        self.workers: dict[tuple[str, int], WorkerHandle] = {}
        self._server: IPCServer | None = None
        self._monitor_task: asyncio.Task[Any] | None = None
        self._shutdown_event = asyncio.Event()
        self._stopping = False
        self.startup_timeout_seconds = startup_timeout_seconds
        self.monitor_interval_seconds = monitor_interval_seconds
        self.restart_backoff_seconds = restart_backoff_seconds
        self.max_restart_attempts = max_restart_attempts

    # ---- lifecycle -------------------------------------------------------

    async def start(self) -> None:
        self._server = IPCServer(self.socket_path, self._handle_ipc)
        await self._server.start()
        self._monitor_task = asyncio.create_task(self._monitor_loop())
        if self.settings.workers.autostart:
            sources = self._load_sources_map()
            count = min(
                self.settings.workers.default_instances,
                self.settings.workers.max_instances_per_source,
            )
            if count > 0:
                for source in sources.values():
                    if source.enabled:
                        try:
                            await self._spawn_workers(source.id, count)
                        except Exception as exc:
                            self.logger.error(
                                "autostart_failed", source_id=source.id, error=str(exc)
                            )
        self.logger.info(
            "supervisor_started", pid=os.getpid(), socket=str(self.socket_path)
        )

    async def stop(self) -> None:
        self._stopping = True
        self._shutdown_event.set()
        if self._monitor_task is not None:
            self._monitor_task.cancel()
            try:
                await self._monitor_task
            except (asyncio.CancelledError, Exception):
                pass
            self._monitor_task = None
        handles = sorted(
            self.workers.values(), key=lambda h: (h.source_id, -h.instance)
        )
        if handles:
            await asyncio.gather(
                *(self._stop_handle(h, remove=True) for h in handles),
                return_exceptions=True,
            )
        if self._server is not None:
            await self._server.stop()
            self._server = None
        self.logger.info("supervisor_stopped", pid=os.getpid())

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
            await self.stop()

    # ---- config helpers --------------------------------------------------

    def _load_sources_map(self) -> dict[str, SourceConfig]:
        return {source.id: source for source in load_sources(self.config_dir)}

    def _get_source(self, source_id: str) -> SourceConfig:
        sources = self._load_sources_map()
        if source_id not in sources:
            raise ValueError(f"unknown source: {source_id!r}")
        return sources[source_id]

    def _handles_for(self, source_id: str) -> list[WorkerHandle]:
        return sorted(
            (h for h in self.workers.values() if h.source_id == source_id),
            key=lambda h: h.instance,
        )

    def _next_instance(self, source_id: str) -> int:
        used = {h.instance for h in self.workers.values() if h.source_id == source_id}
        instance = 0
        while instance in used:
            instance += 1
        return instance

    # ---- process management ---------------------------------------------

    async def _spawn_worker(self, source_id: str, instance: int) -> WorkerHandle:
        handle = WorkerHandle(
            source_id=source_id,
            instance=instance,
            socket_path=worker_socket(self.data_dir, source_id, instance),
        )
        self.workers[(source_id, instance)] = handle
        try:
            await self._start_process(handle)
        except Exception:
            self.workers.pop((source_id, instance), None)
            raise
        return handle

    async def _spawn_workers(self, source_id: str, count: int) -> list[WorkerHandle]:
        spawned: list[WorkerHandle] = []
        for _ in range(count):
            handle = await self._spawn_worker(source_id, self._next_instance(source_id))
            spawned.append(handle)
        return spawned

    async def _start_process(self, handle: WorkerHandle) -> None:
        handle.status = "starting"
        log_path = self.run_store.runs_root / f"worker-{handle.source_id}-{handle.instance}.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handle.log_path = log_path
        command = [
            sys.executable,
            "-m",
            "jarvis",
            "worker",
            "--source",
            handle.source_id,
            "--instance",
            str(handle.instance),
            "--config-dir",
            str(self.config_dir),
            "--data-dir",
            str(self.data_dir),
        ]
        with log_path.open("a", encoding="utf-8") as log_file:
            process = await asyncio.create_subprocess_exec(
                *command,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=log_file,
                stderr=asyncio.subprocess.STDOUT,
                env=dict(self.env),
            )
        handle.process = process

        deadline = time.monotonic() + self.startup_timeout_seconds
        last_error = "no response"
        while time.monotonic() < deadline:
            if process.returncode is not None:
                raise RuntimeError(
                    f"worker {handle.source_id}#{handle.instance} exited during startup "
                    f"with code {process.returncode}; see {log_path}"
                )
            try:
                await ipc_request(handle.socket_path, "ping", timeout=0.5)
            except IPCError as exc:
                last_error = str(exc)
                await asyncio.sleep(0.05)
                continue
            handle.status = "running"
            handle.started_at = datetime.now(UTC).isoformat()
            handle.last_error = None
            return

        process.terminate()
        try:
            await asyncio.wait_for(process.wait(), timeout=3.0)
        except TimeoutError:
            process.kill()
            await process.wait()
        raise RuntimeError(
            f"worker {handle.source_id}#{handle.instance} did not become ready within "
            f"{self.startup_timeout_seconds}s: {last_error}"
        )

    async def _stop_handle(self, handle: WorkerHandle, *, remove: bool) -> None:
        handle.stop_requested = True
        restart_task = handle.restart_task
        if restart_task is not None and not restart_task.done():
            restart_task.cancel()
            try:
                await restart_task
            except (asyncio.CancelledError, Exception):
                pass
        process = handle.process
        if process is not None and process.returncode is None:
            try:
                await ipc_request(handle.socket_path, "shutdown", timeout=1.0)
            except IPCError:
                pass
            try:
                await asyncio.wait_for(process.wait(), timeout=5.0)
            except TimeoutError:
                process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), timeout=3.0)
                except TimeoutError:
                    process.kill()
                    await process.wait()
        handle.last_exit_code = process.returncode if process is not None else None
        handle.status = "stopped"
        if remove and self.workers.get((handle.source_id, handle.instance)) is handle:
            self.workers.pop((handle.source_id, handle.instance), None)

    async def _monitor_loop(self) -> None:
        while not self._stopping:
            try:
                for handle in list(self.workers.values()):
                    if handle.stop_requested:
                        continue
                    if handle.restart_task is not None and not handle.restart_task.done():
                        continue
                    process = handle.process
                    if process is None:
                        # initial process spawn is still in progress
                        continue
                    if process.returncode is not None:
                        if handle.status != "crashed":
                            handle.last_exit_code = process.returncode
                            handle.status = "crashed"
                            self.logger.warning(
                                "worker_exited_unexpectedly",
                                source_id=handle.source_id,
                                instance=handle.instance,
                                pid=process.pid,
                                returncode=process.returncode,
                            )
                        if handle.consecutive_failures >= self.max_restart_attempts:
                            if handle.status != "failed":
                                handle.status = "failed"
                                handle.last_error = (
                                    handle.last_error
                                    or f"exceeded {self.max_restart_attempts} restart attempts"
                                )
                                self.logger.error(
                                    "worker_restart_limit_reached",
                                    source_id=handle.source_id,
                                    instance=handle.instance,
                                )
                            continue
                        handle.restart_task = asyncio.create_task(
                            self._restart_worker(handle)
                        )
            except Exception as exc:
                self.logger.error(
                    "monitor_error", error=f"{type(exc).__name__}: {exc}"
                )
            await asyncio.sleep(self.monitor_interval_seconds)

    async def _restart_worker(self, handle: WorkerHandle) -> None:
        try:
            delay = min(
                self.restart_backoff_seconds * (2**handle.consecutive_failures), 30.0
            )
            if delay > 0:
                await asyncio.sleep(delay)
            if handle.stop_requested or self._stopping:
                return
            handle.consecutive_failures += 1
            handle.restarts += 1
            handle.status = "restarting"
            try:
                await self._start_process(handle)
            except Exception as exc:
                handle.status = "crashed"
                handle.last_error = str(exc)
                self.logger.error(
                    "worker_restart_failed",
                    source_id=handle.source_id,
                    instance=handle.instance,
                    attempt=handle.consecutive_failures,
                    error=str(exc),
                )
                return
            self.logger.info(
                "worker_restarted",
                source_id=handle.source_id,
                instance=handle.instance,
                pid=handle.process.pid if handle.process is not None else None,
                restarts=handle.restarts,
            )
        finally:
            handle.restart_task = None

    # ---- IPC handlers ----------------------------------------------------

    async def _handle_ipc(self, action: str, params: dict[str, Any]) -> Any:
        if action == "ping":
            return {"ok": True, "pid": os.getpid(), "socket": str(self.socket_path)}
        if action == "list_workers":
            return [
                h.summary()
                for h in sorted(
                    self.workers.values(), key=lambda h: (h.source_id, h.instance)
                )
            ]
        if action == "list_processes":
            return self._list_processes()
        if action == "spawn_worker":
            return await self._op_spawn(params)
        if action == "scale_workers":
            return await self._op_scale(params)
        if action == "stop_worker":
            return await self._op_stop(params)
        if action == "restart_worker":
            return await self._op_restart(params)
        if action == "trigger_worker":
            return await self._op_trigger_worker(params)
        if action == "trigger_run":
            return await self._op_trigger_run(params)
        if action == "notify_run_complete":
            return await self._op_notify_complete(params)
        if action == "reload_settings":
            self.settings = load_settings(self.config_dir)
            return self.settings.model_dump(mode="json")
        raise ValueError(f"unknown action: {action}")

    def _list_processes(self) -> list[dict[str, Any]]:
        processes: list[dict[str, Any]] = [
            {
                "pid": os.getpid(),
                "type": "supervisor",
                "source_id": None,
                "instance": None,
                "status": "running",
                "started_at": None,
                "restarts": 0,
                "last_exit_code": None,
            }
        ]
        for handle in sorted(
            self.workers.values(), key=lambda h: (h.source_id, h.instance)
        ):
            processes.append(
                {
                    "pid": handle.process.pid if handle.process is not None else None,
                    "type": "worker",
                    "source_id": handle.source_id,
                    "instance": handle.instance,
                    "status": handle.status,
                    "started_at": handle.started_at,
                    "restarts": handle.restarts,
                    "last_exit_code": handle.last_exit_code,
                }
            )
        return processes

    async def _op_spawn(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        source_id = params["source_id"]
        instances = int(params.get("instances", 1))
        if instances < 1:
            raise ValueError("instances must be >= 1")
        source = self._get_source(source_id)
        if not source.enabled:
            raise ValueError(f"source {source_id!r} is disabled")
        current = self._handles_for(source_id)
        max_instances = self.settings.workers.max_instances_per_source
        if len(current) + instances > max_instances:
            raise ValueError(
                f"cannot spawn {instances} worker(s) for {source_id!r}: "
                f"{len(current)} running, max_instances_per_source is {max_instances}"
            )
        spawned = await self._spawn_workers(source_id, instances)
        self.logger.info(
            "workers_spawned",
            source_id=source_id,
            count=len(spawned),
            pids=[h.process.pid if h.process else None for h in spawned],
        )
        return [h.summary() for h in self._handles_for(source_id)]

    async def _op_scale(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        source_id = params["source_id"]
        count = int(params["count"])
        if count < 0:
            raise ValueError("count must be >= 0")
        source = self._get_source(source_id)
        max_instances = self.settings.workers.max_instances_per_source
        if count > max_instances:
            raise ValueError(
                f"count {count} exceeds max_instances_per_source ({max_instances})"
            )
        current = self._handles_for(source_id)
        if count > len(current):
            if not source.enabled:
                raise ValueError(f"source {source_id!r} is disabled")
            await self._spawn_workers(source_id, count - len(current))
        elif count < len(current):
            for handle in reversed(current[count:]):
                await self._stop_handle(handle, remove=True)
        self.logger.info("workers_scaled", source_id=source_id, count=count)
        return [h.summary() for h in self._handles_for(source_id)]

    async def _op_stop(self, params: dict[str, Any]) -> dict[str, Any]:
        source_id = params["source_id"]
        handles = self._handles_for(source_id)
        for handle in reversed(handles):
            await self._stop_handle(handle, remove=True)
        self.logger.info("workers_stopped", source_id=source_id, count=len(handles))
        return {"source_id": source_id, "stopped": len(handles)}

    async def _op_restart(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        source_id = params["source_id"]
        source = self._get_source(source_id)
        handles = self._handles_for(source_id)
        count = len(handles)
        for handle in reversed(handles):
            await self._stop_handle(handle, remove=True)
        if count == 0 and source.enabled:
            count = min(
                self.settings.workers.default_instances,
                self.settings.workers.max_instances_per_source,
            )
        if count > 0:
            if not source.enabled:
                count = 0
            else:
                await self._spawn_workers(source_id, count)
        self.logger.info("workers_restarted", source_id=source_id, count=count)
        return [h.summary() for h in self._handles_for(source_id)]

    async def _op_trigger_worker(self, params: dict[str, Any]) -> dict[str, Any]:
        source_id = params["source_id"]
        chain_depth = int(params.get("chain_depth") or 0)
        handles = [h for h in self._handles_for(source_id) if h.status == "running"]
        if not handles:
            raise ValueError(f"no running workers for source {source_id!r}")
        last_response: dict[str, Any] | None = None
        errors: list[str] = []
        for handle in handles:
            try:
                response = await ipc_request(
                    handle.socket_path,
                    "trigger",
                    {"chain_depth": chain_depth},
                    timeout=5.0,
                )
            except IPCError as exc:
                errors.append(f"instance {handle.instance}: {exc}")
                continue
            if response.get("started"):
                return response
            last_response = response
        if last_response is not None:
            return last_response
        raise ValueError(
            f"could not trigger any worker for source {source_id!r}: {'; '.join(errors)}"
        )

    async def _op_trigger_run(self, params: dict[str, Any]) -> dict[str, Any]:
        source_id = params["source_id"]
        instance = int(params["instance"])
        chain_depth = int(params.get("chain_depth") or 0)
        handle = self.workers.get((source_id, instance))
        if handle is None:
            raise ValueError(
                f"no worker running for source {source_id!r} instance {instance}"
            )
        if handle.status != "running":
            raise ValueError(
                f"worker for source {source_id!r} instance {instance} is not running "
                f"(status={handle.status})"
            )
        return await ipc_request(
            handle.socket_path,
            "trigger",
            {"chain_depth": chain_depth},
            timeout=5.0,
        )

    async def _op_notify_complete(self, params: dict[str, Any]) -> dict[str, Any]:
        event = {
            "type": "worker_completed",
            "received_at": datetime.now(UTC).isoformat(),
            **params,
        }
        self.run_store.append_event(event)
        if event.get("status") == "ok":
            source_id = event.get("source_id")
            instance = event.get("instance")
            if isinstance(source_id, str) and isinstance(instance, int):
                handle = self.workers.get((source_id, instance))
                if handle is not None:
                    handle.consecutive_failures = 0
        self.logger.info(
            "worker_run_completed",
            run_id=event.get("run_id"),
            source_id=event.get("source_id"),
            status=event.get("status"),
        )
        try:
            await ipc_request(
                brain_events_socket(self.data_dir),
                "worker_completed",
                event,
                timeout=2.0,
            )
        except IPCError:
            pass  # brain may not be running; its periodic check catches up
        return {"received": True}


async def run_supervisor(config_dir: Path, data_dir: Path) -> None:
    supervisor = Supervisor(config_dir=config_dir, data_dir=data_dir)
    await supervisor.run_until_shutdown()

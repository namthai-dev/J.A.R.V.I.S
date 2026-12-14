import asyncio
from pathlib import Path

import pytest

from jarvis.config.loader import save_settings
from jarvis.config.schemas import JarvisSettings
from jarvis.supervisor import Supervisor, WorkerHandle


def make_supervisor(tmp_path: Path) -> Supervisor:
    config_dir = tmp_path / "config"
    data_dir = tmp_path / "data"
    config_dir.mkdir(parents=True)
    save_settings(config_dir, JarvisSettings())
    return Supervisor(config_dir=config_dir, data_dir=data_dir)


async def test_monitor_ignores_handle_awaiting_initial_process_spawn(tmp_path: Path):
    supervisor = make_supervisor(tmp_path)
    handle = WorkerHandle(
        source_id="example_api",
        instance=0,
        socket_path=tmp_path / "worker.sock",
        process=None,
        status="starting",
    )
    supervisor.workers[("example_api", 0)] = handle

    monitor = asyncio.create_task(supervisor._monitor_loop())
    try:
        await asyncio.sleep(0.7)
        assert handle.restart_task is None
        assert handle.restarts == 0
        assert handle.status == "starting"
        assert len(supervisor.workers) == 1
    finally:
        supervisor._stopping = True
        monitor.cancel()
        await asyncio.gather(monitor, return_exceptions=True)


async def test_trigger_worker_skips_workers_that_are_not_running(tmp_path: Path):
    supervisor = make_supervisor(tmp_path)
    supervisor.workers[("example_api", 0)] = WorkerHandle(
        source_id="example_api",
        instance=0,
        socket_path=tmp_path / "worker.sock",
        process=None,
        status="starting",
    )
    with pytest.raises(ValueError, match="no running workers"):
        await supervisor._op_trigger_worker({"source_id": "example_api"})


async def test_trigger_run_rejects_worker_that_is_not_running(tmp_path: Path):
    supervisor = make_supervisor(tmp_path)
    supervisor.workers[("example_api", 0)] = WorkerHandle(
        source_id="example_api",
        instance=0,
        socket_path=tmp_path / "worker.sock",
        process=None,
        status="starting",
    )
    with pytest.raises(ValueError, match="not running"):
        await supervisor._op_trigger_run({"source_id": "example_api", "instance": 0})

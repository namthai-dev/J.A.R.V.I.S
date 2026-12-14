import asyncio
import json
import os
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

from jarvis.ipc import IPCError, IPCServer, request
from jarvis.paths import brain_events_socket, supervisor_socket
from jarvis.pipeline.store import FilesystemStore
from jarvis.runs import RunStore


class _JsonHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path.startswith("/v1/items"):
            payload = {"items": [{"title": "Alpha"}, {"title": "Beta"}]}
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format, *args):  # noqa: A002
        return


@pytest.fixture
def runtime_env(short_tmp_path: Path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _JsonHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    config_dir = short_tmp_path / "config"
    data_dir = short_tmp_path / "data"
    sources_dir = config_dir / "sources"
    sources_dir.mkdir(parents=True)
    (config_dir / "jarvis.yml").write_text(
        yaml.safe_dump(
            {
                "brain": {"check_interval_minutes": 15},
                "workers": {
                    "default_instances": 1,
                    "max_instances_per_source": 2,
                    "autostart": True,
                },
            }
        )
    )
    source = {
        "id": "example_api",
        "name": "Example API",
        "enabled": True,
        "schedule": "*/5 * * * *",
        "mode": "api",
        "api": {
            "base_url": f"http://127.0.0.1:{port}/v1",
            "max_retries": 1,
            "endpoints": [
                {
                    "name": "items",
                    "path": "/items",
                    "extract": {
                        "records_path": "$.items",
                        "fields": {"title": "$.title"},
                    },
                }
            ],
        },
    }
    (sources_dir / "example_api.yml").write_text(yaml.safe_dump(source))

    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "jarvis",
            "supervisor",
            "--config-dir",
            str(config_dir),
            "--data-dir",
            str(data_dir),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    sock = supervisor_socket(data_dir)
    deadline = time.time() + 15
    ready = False
    while time.time() < deadline:
        if proc.poll() is not None:
            break
        if sock.exists():
            ready = True
            break
        time.sleep(0.05)

    if not ready:
        out, err = proc.communicate(timeout=5)
        proc.kill()
        server.shutdown()
        pytest.fail(
            f"supervisor did not start: rc={proc.returncode}\n"
            f"{out.decode()}\n{err.decode()}"
        )

    env = {
        "config_dir": config_dir,
        "data_dir": data_dir,
        "sock": sock,
        "proc": proc,
        "port": port,
        "server": server,
    }
    try:
        yield env
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        server.shutdown()
        thread.join(timeout=2)


async def wait_until(predicate, *, timeout: float = 10.0, interval: float = 0.05):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = await predicate()
        if last:
            return last
        await asyncio.sleep(interval)
    raise AssertionError(f"condition not met within {timeout}s (last={last!r})")


async def test_supervisor_autostarts_worker_and_trigger_runs_crawl(runtime_env):
    sock = runtime_env["sock"]
    data_dir = runtime_env["data_dir"]

    workers = await wait_until(
        lambda: _workers_ready(sock),
        timeout=15,
    )
    assert len(workers) == 1
    assert workers[0]["source_id"] == "example_api"
    assert workers[0]["instance"] == 0
    assert workers[0]["status"] == "running"
    assert workers[0]["restarts"] == 0

    processes = await request(sock, "list_processes")
    pids = [p["pid"] for p in processes]
    assert runtime_env["proc"].pid in pids
    assert workers[0]["pid"] in pids

    trigger = await request(sock, "trigger_worker", {"source_id": "example_api"})
    assert trigger["started"] is True
    run_id = trigger["run_id"]

    run_store = RunStore(data_dir)
    summary = await wait_until(
        lambda: _finished_run(run_store, run_id),
        timeout=15,
    )
    assert summary["status"] == "ok"
    assert summary["records_stored"] == 2

    records = FilesystemStore(data_dir).read_records("example_api")
    assert [r["data"]["title"] for r in records] == ["Alpha", "Beta"]

    event = await wait_until(
        lambda: _completed_event(run_store, run_id),
        timeout=5,
    )
    assert event["source_id"] == "example_api"
    assert event["status"] == "ok"
    assert event["log_path"].endswith("run.log")

    # worker socket also answers ping
    from jarvis.ipc import request as ipc_request
    from jarvis.paths import worker_socket

    ping = await ipc_request(worker_socket(data_dir, "example_api", 0), "ping")
    assert ping["source_id"] == "example_api"
    assert ping["instance"] == 0


async def _workers_ready(sock):
    try:
        workers = await request(sock, "list_workers")
    except IPCError:
        return None
    if len(workers) == 1 and workers[0]["status"] == "running":
        return workers
    return None


async def _finished_run(run_store: RunStore, run_id: str):
    for run in run_store.recent_runs(limit=50):
        if run["run_id"] == run_id and run["status"] in {"ok", "failed"}:
            return run
    return None


async def _completed_event(run_store: RunStore, run_id: str):
    for event in run_store.read_events():
        if event.get("run_id") == run_id:
            return event
    return None


async def test_scale_spawn_stop_and_restart(runtime_env):
    sock = runtime_env["sock"]
    await wait_until(lambda: _workers_ready(sock), timeout=15)

    scaled = await request(sock, "scale_workers", {"source_id": "example_api", "count": 2})
    assert [w["instance"] for w in scaled] == [0, 1]
    assert all(w["status"] == "running" for w in scaled)

    with pytest.raises(IPCError, match="max"):
        await request(sock, "spawn_worker", {"source_id": "example_api", "instances": 1})

    stopped = await request(sock, "stop_worker", {"source_id": "example_api"})
    assert stopped["stopped"] == 2
    assert await request(sock, "list_workers") == []
    for worker in scaled:
        _wait_pid_gone(worker["pid"], timeout=10)

    spawned = await request(sock, "spawn_worker", {"source_id": "example_api", "instances": 1})
    assert len(spawned) == 1
    first_pid = spawned[0]["pid"]

    restarted = await request(sock, "restart_worker", {"source_id": "example_api"})
    assert len(restarted) == 1
    assert restarted[0]["pid"] != first_pid
    _wait_pid_gone(first_pid, timeout=10)


def _wait_pid_gone(pid: int, *, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        except PermissionError:
            return
        time.sleep(0.05)
    raise AssertionError(f"pid {pid} still alive")


async def test_crashed_worker_is_restarted(runtime_env):
    sock = runtime_env["sock"]
    workers = await wait_until(lambda: _workers_ready(sock), timeout=15)
    old_pid = workers[0]["pid"]
    os.kill(old_pid, signal.SIGKILL)

    async def restarted():
        current = await request(sock, "list_workers")
        if current and current[0]["pid"] != old_pid and current[0]["status"] == "running":
            return current[0]
        return None

    new_worker = await wait_until(restarted, timeout=15)
    assert new_worker["restarts"] >= 1
    assert new_worker["pid"] != old_pid


async def test_supervisor_forwards_completion_event_to_brain(runtime_env):
    sock = runtime_env["sock"]
    data_dir = runtime_env["data_dir"]
    await wait_until(lambda: _workers_ready(sock), timeout=15)

    received = []
    event_received = asyncio.Event()

    async def brain_handler(action, params):
        received.append((action, params))
        event_received.set()
        return {"accepted": True}

    brain_server = IPCServer(brain_events_socket(data_dir), brain_handler)
    await brain_server.start()
    try:
        trigger = await request(sock, "trigger_worker", {"source_id": "example_api"})
        await asyncio.wait_for(event_received.wait(), timeout=15)
        assert received[0][0] == "worker_completed"
        event = received[0][1]
        assert event["run_id"] == trigger["run_id"]
        assert event["status"] == "ok"
        assert event["source_id"] == "example_api"
        assert event["records_stored"] == 2
    finally:
        await brain_server.stop()

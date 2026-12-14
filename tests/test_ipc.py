import asyncio
from pathlib import Path

import pytest

from jarvis.ipc import IPCError, IPCServer, request


async def test_request_and_handler_roundtrip(short_tmp_path: Path):
    socket_path = short_tmp_path / "control.sock"

    async def handler(action: str, params: dict):
        return {"action": action, "echo": params}

    server = IPCServer(socket_path, handler)
    await server.start()
    try:
        result = await request(socket_path, "ping", {"value": 3})
        assert result == {"action": "ping", "echo": {"value": 3}}
    finally:
        await server.stop()


async def test_handler_errors_are_returned_as_ipc_error(short_tmp_path: Path):
    socket_path = short_tmp_path / "control.sock"

    async def handler(action: str, params: dict):
        raise ValueError("boom")

    server = IPCServer(socket_path, handler)
    await server.start()
    try:
        with pytest.raises(IPCError, match="boom"):
            await request(socket_path, "explode")
    finally:
        await server.stop()


async def test_concurrent_requests(short_tmp_path: Path):
    socket_path = short_tmp_path / "control.sock"

    async def handler(action: str, params: dict):
        await asyncio.sleep(0.02)
        return params["n"] * 2

    server = IPCServer(socket_path, handler)
    await server.start()
    try:
        results = await asyncio.gather(
            *[request(socket_path, "double", {"n": n}) for n in range(5)]
        )
        assert results == [0, 2, 4, 6, 8]
    finally:
        await server.stop()


async def test_stop_removes_socket_file(short_tmp_path: Path):
    socket_path = short_tmp_path / "control.sock"

    async def handler(action: str, params: dict):
        return "ok"

    server = IPCServer(socket_path, handler)
    await server.start()
    assert socket_path.exists()
    await server.stop()
    assert not socket_path.exists()


async def test_connection_error_raised_when_no_server(short_tmp_path: Path):
    with pytest.raises(IPCError, match="connect"):
        await request(short_tmp_path / "missing.sock", "ping", timeout=1.0)


async def test_server_restarts_over_stale_socket(short_tmp_path: Path):
    socket_path = short_tmp_path / "control.sock"
    socket_path.write_text("stale")

    async def handler(action: str, params: dict):
        return "ok"

    server = IPCServer(socket_path, handler)
    await server.start()
    try:
        assert await request(socket_path, "ping") == "ok"
    finally:
        await server.stop()

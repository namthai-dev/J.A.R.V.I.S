"""Unix domain socket JSON-line RPC used between brain, supervisor, and workers."""

from __future__ import annotations

import asyncio
import inspect
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any


class IPCError(RuntimeError):
    """Raised when an IPC request fails or the remote handler returns an error."""


Handler = Callable[[str, dict[str, Any]], Any | Awaitable[Any]]


async def request(
    socket_path: Path,
    action: str,
    params: dict[str, Any] | None = None,
    *,
    timeout: float = 10.0,
) -> Any:
    payload = json.dumps({"action": action, "params": params or {}}) + "\n"
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_unix_connection(str(socket_path)), timeout=timeout
        )
    except (OSError, TimeoutError) as exc:
        raise IPCError(f"cannot connect to {socket_path}: {exc}") from exc

    try:
        writer.write(payload.encode("utf-8"))
        await writer.drain()
        try:
            line = await asyncio.wait_for(reader.readline(), timeout=timeout)
        except (OSError, TimeoutError) as exc:
            raise IPCError(f"timed out waiting for response from {socket_path}: {exc}") from exc
    except OSError as exc:
        raise IPCError(f"error communicating with {socket_path}: {exc}") from exc
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass

    if not line:
        raise IPCError(f"{socket_path} closed the connection without responding")
    try:
        response = json.loads(line)
    except json.JSONDecodeError as exc:
        raise IPCError(f"invalid response from {socket_path}: {exc}") from exc
    if not response.get("ok"):
        raise IPCError(response.get("error", "unknown IPC error"))
    return response.get("result")


class IPCServer:
    def __init__(self, socket_path: Path, handler: Handler) -> None:
        self.socket_path = Path(socket_path)
        self.handler = handler
        self._server: asyncio.AbstractServer | None = None

    async def start(self) -> None:
        self.socket_path.parent.mkdir(parents=True, exist_ok=True)
        if self.socket_path.exists():
            self.socket_path.unlink()
        self._server = await asyncio.start_unix_server(
            self._handle_client, path=str(self.socket_path)
        )

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            line = await reader.readline()
            if not line:
                return
            try:
                payload = json.loads(line)
                action = payload["action"]
                params = payload.get("params") or {}
                if not isinstance(params, dict):
                    raise ValueError("params must be an object")
            except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
                response: dict[str, Any] = {"ok": False, "error": f"invalid request: {exc}"}
            else:
                try:
                    result = self.handler(action, params)
                    if inspect.isawaitable(result):
                        result = await result
                    response = {"ok": True, "result": result}
                except Exception as exc:  # handler failures are reported over IPC
                    response = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            writer.write((json.dumps(response, default=str) + "\n").encode("utf-8"))
            await writer.drain()
        except OSError:
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        try:
            self.socket_path.unlink()
        except FileNotFoundError:
            pass

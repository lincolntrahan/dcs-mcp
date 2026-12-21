# SPDX-License-Identifier: GPL-3.0-or-later
"""Mock DCS endpoint: asyncio TCP server speaking the JSON-lines protocol."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any

Handler = Callable[[str, dict[str, Any]], Any]


class MockEndpoint:
    def __init__(self, handler: Handler) -> None:
        self.handler = handler
        self.requests: list[dict[str, Any]] = []
        self.raw_responder: Callable[[dict[str, Any], asyncio.StreamWriter], Awaitable[bool]] | None = None
        self._server: asyncio.Server | None = None
        self.port = 0

    async def start(self) -> MockEndpoint:
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            await self._server.wait_closed()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while line := await reader.readline():
                req = json.loads(line)
                self.requests.append(req)
                if self.raw_responder and await self.raw_responder(req, writer):
                    continue
                try:
                    result = self.handler(req["cmd"], req.get("params") or {})
                    resp = {"id": req["id"], "ok": True, "result": result}
                except MockError as e:
                    resp = {"id": req["id"], "ok": False, "error": {"code": e.code, "message": e.message}}
                writer.write((json.dumps(resp) + "\n").encode())
                await writer.drain()
        except ConnectionError:
            pass
        finally:
            writer.close()


class MockError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code, self.message = code, message

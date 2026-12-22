# SPDX-License-Identifier: GPL-3.0-or-later
"""Async JSON-lines client for the dcs-mcp DCS-side endpoints (see docs/protocol.md)."""

from __future__ import annotations

import asyncio
import ipaddress
import itertools
import json
import os
import socket
from dataclasses import dataclass
from typing import Any

DEFAULT_HOST = "127.0.0.1"
DEFAULT_HOOK_PORT = 7790
DEFAULT_EXPORT_PORT = 7791
DEFAULT_TIMEOUT = 5.0
STREAM_LIMIT = 64 * 1024 * 1024

NOT_RUNNING_MSG = (
    "DCS is not running or no mission is loaded (the dcs-mcp hook only listens "
    "during a mission). Check docs/install.md."
)


class DcsError(Exception):
    """Any failure talking to DCS; the message is safe to show to an LLM."""


class DcsProtocolError(DcsError):
    """DCS answered ok:false."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"DCS error {code}: {message}")
        self.code = code
        self.message = message


def validate_loopback(host: str) -> str:
    """Return host if it is (or resolves only to) loopback addresses, else raise."""
    try:
        addrs = {ipaddress.ip_address(host)}
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, None)
        except OSError as exc:
            raise DcsError(f"Cannot resolve DCS_MCP_HOST {host!r}: {exc}") from exc
        addrs = {ipaddress.ip_address(i[4][0].split("%")[0]) for i in infos}
    if not addrs or not all(a.is_loopback for a in addrs):
        raise DcsError(f"DCS_MCP_HOST must be a loopback address, got {host!r}")
    return host


@dataclass(frozen=True)
class Config:
    host: str = DEFAULT_HOST
    hook_port: int = DEFAULT_HOOK_PORT
    export_port: int = DEFAULT_EXPORT_PORT

    def __post_init__(self) -> None:
        validate_loopback(self.host)

    @classmethod
    def from_env(cls) -> Config:
        def port(name: str, default: int) -> int:
            raw = os.environ.get(name)
            if raw is None or raw == "":
                return default
            try:
                value = int(raw)
            except ValueError:
                raise DcsError(f"{name} must be an integer, got {raw!r}") from None
            if not 0 < value < 65536:
                raise DcsError(f"{name} out of range: {value}")
            return value

        return cls(
            host=os.environ.get("DCS_MCP_HOST") or DEFAULT_HOST,
            hook_port=port("DCS_MCP_HOOK_PORT", DEFAULT_HOOK_PORT),
            export_port=port("DCS_MCP_EXPORT_PORT", DEFAULT_EXPORT_PORT),
        )


class DcsClient:
    """Connect-per-request client for one endpoint.

    The DCS sockets only exist while a mission runs, so a fresh connection per
    request is the most robust approach: nothing goes stale across missions.
    """

    def __init__(self, host: str, port: int, name: str = "dcs") -> None:
        self.host = validate_loopback(host)
        self.port = port
        self.name = name
        self._ids = itertools.count(1)

    async def request(
        self,
        cmd: str,
        params: dict[str, Any] | None = None,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> Any:
        try:
            return await asyncio.wait_for(self._request(cmd, params), timeout)
        except asyncio.TimeoutError:
            raise DcsError(
                f"Timed out after {timeout:g}s waiting for DCS ({self.name} endpoint, "
                f"command {cmd!r}). DCS may be paused, loading, or busy."
            ) from None

    async def _request(self, cmd: str, params: dict[str, Any] | None) -> Any:
        try:
            reader, writer = await asyncio.open_connection(
                self.host, self.port, limit=STREAM_LIMIT
            )
        except (ConnectionRefusedError, OSError) as exc:
            if isinstance(exc, ConnectionRefusedError) or getattr(exc, "winerror", None) == 1225:
                raise DcsError(NOT_RUNNING_MSG) from None
            raise DcsError(f"Cannot connect to DCS at {self.host}:{self.port}: {exc}") from exc
        try:
            req_id = next(self._ids)
            msg: dict[str, Any] = {"id": req_id, "cmd": cmd}
            if params:
                msg["params"] = params
            writer.write((json.dumps(msg, separators=(",", ":")) + "\n").encode())
            await writer.drain()
            while True:
                try:
                    line = await reader.readline()
                except (ValueError, asyncio.LimitOverrunError) as exc:
                    raise DcsError(f"DCS response too large: {exc}") from exc
                except ConnectionError as exc:
                    raise DcsError(f"Connection to DCS lost: {exc}") from exc
                if not line:
                    raise DcsError(
                        "DCS closed the connection before answering (mission may have "
                        "ended, or the connection limit was reached)."
                    )
                if not line.strip():
                    continue
                resp = self._parse(line)
                rid = resp.get("id")
                if rid is not None and rid != req_id:
                    continue  # stale/out-of-order response; keep waiting for ours
                return self._unwrap(resp)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:  # noqa: BLE001 - best-effort close
                pass

    @staticmethod
    def _parse(line: bytes) -> dict[str, Any]:
        try:
            resp = json.loads(line)
        except (ValueError, UnicodeDecodeError) as exc:
            raise DcsError(f"Malformed response from DCS (invalid JSON): {exc}") from exc
        if not isinstance(resp, dict) or "ok" not in resp:
            raise DcsError("Malformed response from DCS (not a protocol object)")
        return resp

    @staticmethod
    def _unwrap(resp: dict[str, Any]) -> Any:
        if resp["ok"]:
            return resp.get("result")
        err = resp.get("error")
        if isinstance(err, dict):
            raise DcsProtocolError(str(err.get("code", "UNKNOWN")), str(err.get("message", "")))
        raise DcsProtocolError("UNKNOWN", str(err))

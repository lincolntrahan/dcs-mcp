# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import asyncio
import json
import socket

import pytest

from dcs_mcp.client import Config, DcsClient, DcsError, DcsProtocolError, validate_loopback
from mock_dcs import MockEndpoint, MockError


async def test_roundtrip_and_ids_increment():
    ep = await MockEndpoint(lambda c, p: {"echo": c, "p": p}).start()
    try:
        c = DcsClient("127.0.0.1", ep.port)
        assert await c.request("ping") == {"echo": "ping", "p": {}}
        assert await c.request("x", {"a": 1}) == {"echo": "x", "p": {"a": 1}}
        assert [r["id"] for r in ep.requests] == [1, 2]
        assert "params" not in ep.requests[0]
    finally:
        await ep.stop()


async def test_skips_stale_responses_and_pipelined_lines():
    ep = await MockEndpoint(lambda c, p: {}).start()

    async def responder(req, writer):
        stale = {"id": 999, "ok": True, "result": "stale"}
        good = {"id": req["id"], "ok": True, "result": "good"}
        # two lines in a single write, stale first
        writer.write((json.dumps(stale) + "\n" + json.dumps(good) + "\n").encode())
        await writer.drain()
        return True

    ep.raw_responder = responder
    try:
        assert await DcsClient("127.0.0.1", ep.port).request("x") == "good"
    finally:
        await ep.stop()


async def test_large_response():
    big = "x" * (5 * 1024 * 1024)
    ep = await MockEndpoint(lambda c, p: {"blob": big}).start()
    try:
        r = await DcsClient("127.0.0.1", ep.port).request("x", timeout=20)
        assert len(r["blob"]) == len(big)
    finally:
        await ep.stop()


async def test_connection_refused_message():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    with pytest.raises(DcsError, match="DCS is not running or no mission is loaded.*docs/install.md"):
        await DcsClient("127.0.0.1", port).request("ping")


async def test_timeout():
    ep = await MockEndpoint(lambda c, p: {}).start()

    async def silent(req, writer):
        return True

    ep.raw_responder = silent
    try:
        with pytest.raises(DcsError, match="Timed out after 0.2s"):
            await DcsClient("127.0.0.1", ep.port).request("x", timeout=0.2)
    finally:
        await ep.stop()


async def test_ok_false_mapping():
    def h(c, p):
        raise MockError("FORBIDDEN", "no omniscient in MP")

    ep = await MockEndpoint(h).start()
    try:
        with pytest.raises(DcsProtocolError, match="FORBIDDEN.*no omniscient in MP") as ei:
            await DcsClient("127.0.0.1", ep.port).request("x")
        assert ei.value.code == "FORBIDDEN"
    finally:
        await ep.stop()


@pytest.mark.parametrize("payload", [b"not json\n", b"[1,2]\n", b'{"id":1}\n'])
async def test_malformed_response(payload):
    ep = await MockEndpoint(lambda c, p: {}).start()

    async def bad(req, writer):
        writer.write(payload)
        await writer.drain()
        return True

    ep.raw_responder = bad
    try:
        with pytest.raises(DcsError, match="Malformed"):
            await DcsClient("127.0.0.1", ep.port).request("x")
    finally:
        await ep.stop()


async def test_connection_closed_without_answer():
    ep = await MockEndpoint(lambda c, p: {}).start()

    async def close(req, writer):
        writer.close()
        return True

    ep.raw_responder = close
    try:
        with pytest.raises(DcsError, match="closed the connection"):
            await DcsClient("127.0.0.1", ep.port).request("x")
    finally:
        await ep.stop()


def test_loopback_only():
    assert validate_loopback("127.0.0.1") == "127.0.0.1"
    assert validate_loopback("::1") == "::1"
    assert validate_loopback("localhost")
    for bad in ("192.168.1.5", "0.0.0.0", "8.8.8.8"):
        with pytest.raises(DcsError, match="loopback"):
            validate_loopback(bad)
    with pytest.raises(DcsError):
        Config(host="10.0.0.1")
    with pytest.raises(DcsError):
        DcsClient("10.0.0.1", 7790)


def test_config_from_env(monkeypatch):
    monkeypatch.setenv("DCS_MCP_HOOK_PORT", "1234")
    monkeypatch.setenv("DCS_MCP_EXPORT_PORT", "2345")
    c = Config.from_env()
    assert (c.host, c.hook_port, c.export_port) == ("127.0.0.1", 1234, 2345)
    monkeypatch.setenv("DCS_MCP_HOST", "example.com")
    with pytest.raises(DcsError):
        Config.from_env()
    monkeypatch.setenv("DCS_MCP_HOST", "127.0.0.1")
    monkeypatch.setenv("DCS_MCP_HOOK_PORT", "abc")
    with pytest.raises(DcsError, match="integer"):
        Config.from_env()

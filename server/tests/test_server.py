# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import pytest
from mcp.shared.memory import create_connected_server_and_client_session as connect

from dcs_mcp.client import Config
from dcs_mcp.server import create_server

EXPECTED = {
    "get_status", "get_mission", "get_export_permissions", "get_chat", "get_ownship",
    "enter_keypresses", "job_status", "cancel_keypresses", "read_cockpit_display",
}
STEP = {"device": 17, "command": 3003, "value": 1}


async def call(config, name, args=None):
    async with connect(create_server(config)._mcp_server) as session:
        return await session.call_tool(name, args or {})


async def test_tool_list(config):
    async with connect(create_server(config)._mcp_server) as session:
        tools = {t.name: t for t in (await session.list_tools()).tools}
    assert set(tools) == EXPECTED
    assert all(t.description for t in tools.values())


async def test_hook_tools(config, hook):
    r = await call(config, "get_status")
    assert not r.isError and r.structuredContent["player"]["unit_type"] == "F-16C_50"
    r = await call(config, "get_mission")
    assert r.structuredContent["mission"]["theatre"] == "Caucasus"
    assert hook.requests[-1]["params"] == {"omniscient": False}
    r = await call(config, "get_mission", {"omniscient": True})
    assert hook.requests[-1]["params"] == {"omniscient": True}
    r = await call(config, "get_export_permissions")
    assert r.structuredContent["object"] is False
    r = await call(config, "get_chat", {"since": 4})
    assert r.structuredContent["next_index"] == 4


async def test_export_tools(config, export):
    assert (await call(config, "get_ownship")).structuredContent["mach"] == 0.5
    r = await call(config, "enter_keypresses", {"steps": [STEP, STEP], "label": "t"})
    assert r.structuredContent["job_id"] == "j1" and r.structuredContent["queued_steps"] == 2
    sent = export.requests[-1]
    assert sent["cmd"] == "click_sequence" and sent["params"]["label"] == "t"
    assert (await call(config, "job_status", {"job_id": "j1"})).structuredContent["state"] == "queued"
    r = await call(config, "cancel_keypresses", {"job_id": "j1"})
    assert r.structuredContent["state"] == "cancelled"
    assert export.requests[-1]["cmd"] == "cancel_job"
    r = await call(config, "read_cockpit_display", {"device": 26})
    assert r.structuredContent["fields"] == {"a": "b"}
    assert export.requests[-1]["cmd"] == "read_indication"


async def test_label_omitted(config, export):
    await call(config, "enter_keypresses", {"steps": [STEP]})
    assert "label" not in export.requests[-1]["params"]


async def test_validation_error_is_tool_error(config, export):
    r = await call(config, "enter_keypresses", {"steps": [{**STEP, "device": 0}]})
    assert r.isError and "device" in r.content[0].text
    assert not export.requests


async def test_protocol_error_is_tool_error(config):
    r = await call(config, "job_status", {"job_id": "nope"})
    assert r.isError and "NOT_FOUND" in r.content[0].text


async def test_not_running_is_tool_error(hook):
    port = hook.port
    await hook.stop()
    r = await call(Config(hook_port=port), "get_status")
    assert r.isError and "DCS is not running" in r.content[0].text


async def test_bad_device(config):
    r = await call(config, "read_cockpit_display", {"device": -1})
    assert r.isError

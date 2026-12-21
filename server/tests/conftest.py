# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

from typing import Any

import pytest_asyncio

from dcs_mcp.client import Config
from mock_dcs import MockEndpoint, MockError

JOBS: dict[str, dict[str, Any]] = {}


def hook_handler(cmd: str, params: dict[str, Any]) -> Any:
    if cmd == "get_status":
        return {"in_mission": True, "is_multiplayer": True, "player": {"unit_type": "F-16C_50"}}
    if cmd == "get_mission":
        return {"omniscient": params.get("omniscient", False), "mission": {"theatre": "Caucasus"}}
    if cmd == "get_export_permissions":
        return {"ownship": True, "object": False, "sensor": None}
    if cmd == "get_chat":
        return {"messages": [], "next_index": params.get("since", 0)}
    raise MockError("UNKNOWN_COMMAND", cmd)


def export_handler(cmd: str, params: dict[str, Any]) -> Any:
    if cmd == "get_ownship":
        return {"self": {"Name": "F-16C_50"}, "mach": 0.5}
    if cmd == "click_sequence":
        jid = f"j{len(JOBS) + 1}"
        JOBS[jid] = {"job_id": jid, "state": "queued", "total": len(params["steps"])}
        return {"job_id": jid, "queued_steps": len(params["steps"]), "position": 0}
    if cmd in ("job_status", "cancel_job"):
        if params["job_id"] not in JOBS:
            raise MockError("NOT_FOUND", "unknown job")
        if cmd == "cancel_job":
            JOBS[params["job_id"]]["state"] = "cancelled"
        return JOBS[params["job_id"]]
    if cmd == "read_indication":
        return {"device": params["device"], "raw": "x", "fields": {"a": "b"}}
    raise MockError("UNKNOWN_COMMAND", cmd)


@pytest_asyncio.fixture
async def hook():
    ep = await MockEndpoint(hook_handler).start()
    yield ep
    await ep.stop()


@pytest_asyncio.fixture
async def export():
    JOBS.clear()
    ep = await MockEndpoint(export_handler).start()
    yield ep
    await ep.stop()


@pytest_asyncio.fixture
async def config(hook, export):
    return Config(hook_port=hook.port, export_port=export.port)

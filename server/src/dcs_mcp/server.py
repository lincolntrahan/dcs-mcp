# SPDX-License-Identifier: GPL-3.0-or-later
"""FastMCP server exposing DCS mission data and cockpit keypress tools."""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from .client import Config, DcsClient, DcsError
from .validation import validate_steps

GET_MISSION_TIMEOUT = 30.0

INSTRUCTIONS = (
    "Tools for a DCS World briefer. Data comes from the player's running mission. "
    "Fair play: on multiplayer servers only own-coalition data is available; never try "
    "to extract enemy info. Keypresses act only on the player's own cockpit."
)


def create_server(config: Config | None = None) -> FastMCP:
    cfg = config or Config.from_env()
    hook = DcsClient(cfg.host, cfg.hook_port, "hook")
    export = DcsClient(cfg.host, cfg.export_port, "export")
    mcp = FastMCP("dcs-mcp", instructions=INSTRUCTIONS)

    @mcp.tool()
    async def get_status() -> dict[str, Any]:
        """Current DCS status: mission name, model time, in-game date/time of day, paused,
        multiplayer flag, and the player's coalition, slot, aircraft type and callsign.
        Call this first to learn which jet is selected and whether the session is multiplayer."""
        return await hook.request("get_status")

    @mcp.tool()
    async def get_mission(omniscient: bool = False) -> dict[str, Any]:
        """Mission data (theatre, date, weather, tasks, own-coalition groups, routes, waypoints,
        airbases, bullseye, drawings). Can be several MB.
        Fair play: by default returns only the player's OWN coalition view (enemy groups,
        triggers and other side's tasks removed). omniscient=true returns the full mission but
        is only allowed offline / single-player; on a multiplayer server it is refused."""
        return await hook.request(
            "get_mission", {"omniscient": omniscient}, timeout=GET_MISSION_TIMEOUT
        )

    @mcp.tool()
    async def get_export_permissions() -> dict[str, Any]:
        """Which exports the server allows (ownship, object, sensor); null means unknown.
        Public servers may disable ownship export, which makes get_ownship fail."""
        return await hook.request("get_export_permissions")

    @mcp.tool()
    async def get_chat(since: int = 0) -> dict[str, Any]:
        """Multiplayer chat messages since the given index. Pass the previous call's
        next_index to read only new messages."""
        return await hook.request("get_chat", {"since": since})

    @mcp.tool()
    async def get_ownship() -> dict[str, Any]:
        """Live data about the player's own aircraft: position, heading, speeds, altitude,
        route, navigation info, payload and engine. Own aircraft only. May be refused
        (NOT_ALLOWED) if the server disables ownship export."""
        return await export.request("get_ownship")

    @mcp.tool()
    async def enter_keypresses(
        steps: list[dict[str, Any]], label: str | None = None
    ) -> dict[str, Any]:
        """Queue cockpit button/switch actions in the player's OWN aircraft (for example to
        enter waypoints on the UFC/DED/CDU as a data-cartridge substitute). Runs asynchronously:
        returns a job_id immediately; poll job_status until state is done/failed, and use
        read_cockpit_display to verify what was entered.
        Each step: {device, command, value, press_ms?, release_value?, release_ms?}.
        device/command are positive integers from the aircraft's clickabledata; value is the
        pressed value (usually 1). press_ms/release_ms (0-10000, default 80). The control is
        released to release_value (default 0) after press_ms; pass release_value null for
        knobs/toggles that must not be released. Max 2000 steps per job; jobs run FIFO.
        Only acts on your own cockpit; never use it for anything but the player's jet."""
        payload: dict[str, Any] = {"steps": validate_steps(steps)}
        if label is not None:
            payload["label"] = label
        return await export.request("click_sequence", payload)

    @mcp.tool()
    async def job_status(job_id: str) -> dict[str, Any]:
        """Status of a keypress job: state (queued/running/done/failed/cancelled), step, total,
        and error if it failed. Poll every second or two until finished."""
        return await export.request("job_status", {"job_id": job_id})

    @mcp.tool()
    async def cancel_keypresses(job_id: str) -> dict[str, Any]:
        """Cancel a queued or running keypress job. Finished jobs are returned unchanged."""
        return await export.request("cancel_job", {"job_id": job_id})

    @mcp.tool()
    async def read_cockpit_display(device: int) -> dict[str, Any]:
        """Read the text of a cockpit display/indicator device (list_indication), returned as
        raw text plus parsed fields. Use it to verify entries made with enter_keypresses
        (for example the UFC scratchpad or DED). Own aircraft only."""
        if isinstance(device, bool) or not isinstance(device, int) or device < 0:
            raise DcsError(f"device must be a non-negative integer, got {device!r}")
        return await export.request("read_indication", {"device": device})

    return mcp


def main() -> None:
    create_server().run(transport="stdio")


if __name__ == "__main__":
    main()

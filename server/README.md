# dcs-mcp server

Python MCP server (stdio) that talks to the DCS-side Lua endpoints described in
[`../docs/protocol.md`](../docs/protocol.md). Licensed GPL-3.0-or-later.

## Install

```powershell
python -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
```

Requires Python 3.11+ and the `mcp` SDK (v1.x, which provides `FastMCP`).
The DCS-side scripts must be installed first (see `../docs/install.md`).

## Run

```powershell
.venv\Scripts\dcs-mcp.exe        # stdio MCP server
.venv\Scripts\python -m pytest tests -q
```

### Claude Desktop / Claude Code

```json
{
  "mcpServers": {
    "dcs": {
      "command": "C:\\path\\to\\dcs-mcp\\server\\.venv\\Scripts\\dcs-mcp.exe",
      "env": { "DCS_MCP_HOOK_PORT": "7790", "DCS_MCP_EXPORT_PORT": "7791" }
    }
  }
}
```

Claude Code: `claude mcp add dcs -- C:\path\to\dcs-mcp\server\.venv\Scripts\dcs-mcp.exe`

## Environment variables

| Variable | Default | Notes |
|---|---|---|
| `DCS_MCP_HOST` | `127.0.0.1` | Must resolve to loopback only; anything else is rejected |
| `DCS_MCP_HOOK_PORT` | `7790` | Hook endpoint (status, mission, chat, permissions) |
| `DCS_MCP_EXPORT_PORT` | `7791` | Export endpoint (ownship, keypresses, displays) |

The DCS sockets only exist while a mission runs. The server connects per request, so it
survives missions starting and stopping; with no mission you get a clear "DCS is not running
or no mission is loaded" error.

## Tools

| Tool | Purpose |
|---|---|
| `get_status` | Mission/time/multiplayer flag and the player's coalition, slot, aircraft |
| `get_mission(omniscient=False)` | Mission data, own-coalition view (fair play); `omniscient` only offline |
| `get_export_permissions` | Server export permissions (ownship/object/sensor) |
| `get_chat(since=0)` | Chat messages since an index |
| `get_ownship` | Live data for the player's own aircraft |
| `enter_keypresses(steps, label?)` | Queue cockpit clicks (async, returns `job_id`) |
| `job_status(job_id)` | Poll a keypress job |
| `cancel_keypresses(job_id)` | Cancel a keypress job |
| `read_cockpit_display(device)` | Read a cockpit indicator to verify entries |

Each keypress step is `{device, command, value, press_ms?, release_value?, release_ms?}`;
steps are validated client-side (1-2000 steps, positive integer device/command, numeric
value, ms integers 0-10000, `release_value` a number or null).

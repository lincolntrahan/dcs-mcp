# dcs-mcp bridge protocol (v0.1)

The bridge has two DCS-side endpoints and one MCP server. They talk **JSON-lines over TCP on 127.0.0.1 only**.

| Endpoint | Lua file (installed under `Saved Games\DCS\`) | Lua state | Port | Listening while |
|---|---|---|---|---|
| **hook** | `Scripts\Hooks\dcs-mcp-hook.lua` | GUI hooks state (`DCS.*` / `Sim.*`, `net.*`, `Export.*`) | **7790** | a mission is running: opened in `onSimulationStart`, closed in `onSimulationStop` |
| **export** | `Scripts\dcs-mcp-export.lua`, loaded by one line in `Scripts\Export.lua` | Export state (`LoGet*`, `GetDevice`, `list_indication`) | **7791** | `LuaExportStart` … `LuaExportStop` (that is, while in a mission) |

Because each socket only exists while a mission runs, **"connection refused" means DCS isn't running or not in a mission**. The MCP server reports it that way.

## 1. Framing

- UTF-8 JSON, **one object per line**, terminated by `\n`. No pretty-printing on the wire.
- Request: `{"id": <int|string>, "cmd": "<command>", "params": { ... }}` (`params` is optional).
- Success: `{"id": <same>, "ok": true, "result": { ... }}`
- Failure: `{"id": <same or null>, "ok": false, "error": {"code": "<CODE>", "message": "<human text>"}}`
- Requests on one connection are answered **in order**. A client may pipeline.
- Max request line: **256 KiB** (enough for a 2000-step `click_sequence`) (longer → `BAD_REQUEST`, then the connection is closed). Responses may be large (`get_mission` can be several MB). The Lua side must buffer partial `send()` writes across frames.
- Max **4** simultaneous client connections per endpoint. Extra connections are accepted and immediately closed.
- The Lua side must never block a frame: `settimeout(0)` on every socket, and service at most a bounded amount of work per frame (for example ≤ 8 requests and ≤ 256 KiB of output per connection per frame).

### Error codes

| Code | Meaning |
|---|---|
| `BAD_REQUEST` | Unparseable JSON, missing `cmd`, wrong param types, line over 256 KiB |
| `UNKNOWN_COMMAND` | `cmd` isn't implemented by this endpoint |
| `NOT_IN_MISSION` | Needs a running mission or player unit, and there isn't one |
| `NO_COALITION` | The player is a spectator or the side is unknown, so there's no own-coalition view |
| `FORBIDDEN` | Not allowed by fair-play rules (for example `omniscient` in multiplayer) |
| `NOT_ALLOWED` | Blocked by the server's export permission (`allow_ownship_export`, …) |
| `DEVICE_UNAVAILABLE` | `GetDevice(n)` returned nil (wrong aircraft or device id) |
| `NOT_FOUND` | Unknown job id |
| `QUEUE_FULL` | Too many queued keypress steps (limit: 4000 steps total) |
| `INTERNAL` | A Lua error was caught by `pcall`; `message` carries the Lua error text |

## 2. Common command (both endpoints)

### `ping`
Result: `{"pong": true, "component": "hook"|"export", "protocol": "0.1", "dcs_version": "<string or null>"}`

## 3. Hook endpoint (port 7790)

### `get_status`
Result:
```json
{
  "in_mission": true,
  "paused": false,
  "mission_name": "string|null",
  "model_time": 1234.5,
  "mission_start_time": 28800,
  "mission_date": {"year": 2016, "month": 6, "day": 21},
  "time_of_day": 30034.5,
  "is_multiplayer": true,
  "is_server": false,
  "player": {
    "player_id": 3,
    "side": 2,
    "coalition": "blue",
    "slot_id": "123",
    "unit_type": "F-16C_50",
    "unit_name": "string|null",
    "group_name": "string|null",
    "callsign": "string|null"
  }
}
```
- `time_of_day` = `mission_start_time + model_time` (seconds since local midnight, may exceed 86400).
- `side`: 0 = spectators, 1 = red, 2 = blue (as `net.get_player_info`). `coalition` is `"red"`, `"blue"` or `null`.
- Fill fields via `pcall`. Anything unavailable is `null`; never fail the whole call because one field is missing.

### `get_mission`
Params: `{"omniscient": false}`
- Default (`omniscient` false or absent): returns the **own-coalition view** (filter rules below). If there is no own coalition (spectator) → `NO_COALITION`.
- `omniscient: true` is allowed **only when not multiplayer** (single-player or own hosted mission). Otherwise → `FORBIDDEN`. In that case the unfiltered mission is returned.

Result:
```json
{"omniscient": false, "coalition": "blue", "source": "getCurrentMission", "mission": { ... }}
```
`DCS.getCurrentMission()` (or `Sim.getCurrentMission()`) may return either the mission table itself or a wrapper `{mission = ..., ...}`. Handle both. If a dictionary is available (`DictKey_*` strings), resolve those strings. Otherwise pass them through unchanged.

**Own-coalition filter (fair play).** Starting from the mission table:
- `coalition`: keep only the own side's key (`"blue"` or `"red"`); drop the other side and `"neutrals"`.
- `descriptionBlueTask` / `descriptionRedTask` / `descriptionNeutralsTask`: keep only the own side's.
- `bullseye` (if present as a per-side table): keep only own side.
- Drop entirely: `trig`, `trigrules`, `triggers`, `goals`, `result`, `failures`.
- `drawings`: keep layers named `"Common"` and the own side (`"Blue"` / `"Red"`); drop `"Author"` and the other side.
- Keep everything else (`theatre`, `date`, `start_time`, `weather`, `descriptionText`, `sortie`, `coalitions`, `forcedOptions`, `requiredModules`, `groundControl`, …).

### `get_export_permissions`
Result: `{"ownship": bool|null, "object": bool|null, "sensor": bool|null}`, from `Export.LoIsOwnshipExportAllowed()`, `LoIsObjectExportAllowed()` and `LoIsSensorExportAllowed()`. `null` if the function is unavailable.

### `get_chat`
Params: `{"since": 0}` (index returned by the previous call)
Result: `{"messages": [{"abstime": 123.4, "side": 2, "player": "name", "message": "text"}], "next_index": 17}`, from `net.get_chat_history(since)`.

## 4. Export endpoint (port 7791)

### `get_ownship`
If `LoIsOwnshipExportAllowed` exists and returns false → `NOT_ALLOWED`. If there is no player aircraft → `NOT_IN_MISSION`.
Result (each field filled via `pcall`, `null` if unavailable):
```json
{
  "self": { "...": "LoGetSelfData() as-is (Name, Type, Country, Coalition, LatLongAlt, Heading, Pitch, Bank, Position, ...)" },
  "ias_mps": 0, "tas_mps": 0, "mach": 0,
  "alt_asl_m": 0, "alt_agl_m": 0,
  "route": "LoGetRoute()",
  "nav": "LoGetNavigationInfo()",
  "payload": "LoGetPayloadInfo()",
  "engine": "LoGetEngineInfo()",
  "model_time": 0
}
```

### `click_sequence`
Queues cockpit clickable actions. They're executed **non-blocking**, one phase per frame check, by wall clock (`socket.gettime()`), in `LuaExportAfterNextFrame`.

Params:
```json
{
  "label": "F-16 STPT 1-5",
  "steps": [
    {"device": 17, "command": 3003, "value": 1, "press_ms": 80, "release_value": 0, "release_ms": 80}
  ]
}
```
For each step:
1. `GetDevice(device):performClickableAction(command, value)`
2. wait `press_ms` (default 80)
3. if `release_value` isn't JSON `null` (default `0`), send `performClickableAction(command, release_value)`. Send `"release_value": null` for knobs or toggles that must not be released.
4. wait `release_ms` (default 80) before the next step.

Validation: `steps` is a non-empty array of at most 2000 steps. `device` and `command` are positive integers, `value` is a number, and the ms values are integers from 0 to 10000. Invalid → `BAD_REQUEST`.

Jobs run one at a time, FIFO. Result: `{"job_id": "j3", "queued_steps": 5, "position": 0}` (`position` = jobs ahead of it).
If `GetDevice` returns nil at run time, the job fails with `DEVICE_UNAVAILABLE` recorded in its status. When the mission stops (`LuaExportStop`), all jobs are cancelled.

### `job_status`
Params: `{"job_id": "j3"}`
Result: `{"job_id": "j3", "label": "...", "state": "queued"|"running"|"done"|"failed"|"cancelled", "step": 2, "total": 5, "error": null | {"code": "...", "message": "..."}}`
Unknown id → `NOT_FOUND`. Keep at least the last 50 finished jobs.

### `cancel_job`
Params: `{"job_id": "j3"}`. Result: `{"job_id": "j3", "state": "cancelled"}`. If the job already finished, its final state is returned unchanged.

### `read_indication`
Params: `{"device": 26}`
Result: `{"device": 26, "raw": "<list_indication(device) string>", "fields": {"name": "value", ...}}`.
`list_indication(n)` returns blocks separated by lines of dashes (`-----------------------------------------`). Each block is a name line followed by the value (which may span lines). Parse into `fields`; if the same name repeats, keep the last value. On an empty or nil result, return `raw: ""` and `fields: {}`.

## 5. Export.lua chaining

`dcs-mcp-export.lua` must save any existing `LuaExportStart`, `LuaExportStop`, `LuaExportBeforeNextFrame`, `LuaExportAfterNextFrame` and `LuaExportActivityNextEvent`, and call them from its own versions (wrapped in `pcall` so a broken upstream exporter can't kill ours, and vice versa). It is loaded with a single line in `Saved Games\DCS\Scripts\Export.lua` (see `lua/Scripts/Export.lua.snippet`), and must be safe to load twice (guard with a global flag).

## 6. MCP server mapping

| MCP tool | Endpoint, command |
|---|---|
| `get_status` | hook `get_status` |
| `get_mission` | hook `get_mission` |
| `get_export_permissions` | hook `get_export_permissions` |
| `get_chat` | hook `get_chat` |
| `get_ownship` | export `get_ownship` |
| `enter_keypresses` | export `click_sequence` |
| `job_status` | export `job_status` |
| `cancel_keypresses` | export `cancel_job` |
| `read_cockpit_display` | export `read_indication` |

Host and ports can be overridden with the environment variables `DCS_MCP_HOST` (must resolve to loopback), `DCS_MCP_HOOK_PORT` and `DCS_MCP_EXPORT_PORT`.

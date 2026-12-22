# Handoff: dcs-mcp

*Written 2026-12-21. Start here if you're picking up this project.*

## What this project is

An MCP server that lets an LLM act as a **mission briefer for DCS World**:
1. write a text briefing,
2. produce kneeboard cards (PNG),
3. load waypoints and settings into the player's jet.

**The main use case is joining public multiplayer servers as a client, often mid-mission.** That one constraint drives most of the design:
- **No server-side APIs.** As a client you can't use the mission scripting environment (`a_do_script`, `coalition.*`, `world.*`), and object/sensor export is usually off.
- **Cockpit keypress entry for every jet** that has a nav system, because native DTC cartridges can only be imported *before* spawning.
- **Fair play.** The mission file a client downloads contains *both* sides' units, including hidden enemy SAMs. The briefer must use own-coalition data only by default, or players could get banned. The "omniscient" mode is single-player only.

Background reading, in order:
1. [`docs/research.md`](docs/research.md): data sources and constraints. §8 (MP client) and §9 (keypress entry, per-jet table) are the most important.
2. [`docs/protocol.md`](docs/protocol.md): the wire protocol between the MCP server and DCS.
3. [`docs/install.md`](docs/install.md): installing the Lua side into `Saved Games\DCS`.

## Current state

| Piece | Where | State |
|---|---|---|
| Research | `docs/research.md` (on `main`) | Done |
| License | GPL-3.0 (on `main`) | Chosen so DCS-DTC's GPL-3.0 keypress sequences can be ported with attribution |
| Protocol spec | `docs/protocol.md` | v0.1 written |
| DCS hook (port 7790) | `lua/Hooks/dcs-mcp-hook.lua` | Written; unit-tested with stubs; **not run in DCS yet** |
| Export add-on (port 7791) | `lua/Scripts/dcs-mcp-export.lua` + `Export.lua.snippet` | Written; unit-tested with stubs; **not run in DCS yet** |
| MCP server | `server/` (Python, FastMCP, stdio, `mcp>=1.9,<2`) | Written; 37 tests pass against a mock DCS |
| Lua tests | `lua/tests/check_lua.py` | 132/132 pass on PUC Lua 5.1 via `lupa` |

> **Branch note:** the bridge and server live on the **`feat/bridge`** branch in **PR #1**, which isn't merged yet. `main` has only the research, README and license. Check out `feat/bridge`, or merge PR #1 first.

### Decisions already made
- **Python, not TypeScript, for the server.** Node wasn't installed on the original dev machine. `mcp` 2.x renamed `FastMCP`, so the dependency is pinned to `<2` until someone migrates it.
- **Hooks plus an `Export.lua` add-on, not DCS-gRPC.** DCS-gRPC requires editing `MissionScripting.lua` and only works server-side. Our approach touches nothing in the DCS install folder.
- **Sockets exist only while a mission runs, on 127.0.0.1 only.** "Connection refused" means not in a mission.
- **A custom JSON codec in both Lua files.** DCS's built-in JSON drops `null` (needed for `release_value: null`) and chokes on mixed tables.
- **The keypress queue is non-blocking**: at most one clickable action per frame, timed by `socket.gettime()`. DCS-DTC busy-waits inside the frame, which stutters the sim; don't copy that part.
- **DCS The Way has no license.** Don't copy its code; behavior reference only.

## How to run the tests

```powershell
# Server
python -m venv server\.venv
server\.venv\Scripts\pip install -e "server[dev]"
server\.venv\Scripts\python -m pytest server\tests -q

# Lua (no DCS needed)
python -m venv .luacheck-venv
.luacheck-venv\Scripts\pip install lupa
.luacheck-venv\Scripts\python -I lua\tests\check_lua.py
```

## Next steps (in order)

### 1. Live test in single-player (nobody has run this in DCS yet)
Install per `docs/install.md`. Launch DCS **windowed**: `bin\DCS.exe --force_disable_VR` (the original dev machine has VR enabled in options; don't launch it in VR). Load a single-player mission, then check:
- [ ] `dcs.log` shows `DCS-MCP: hook listening on 127.0.0.1:7790` and the same for the export add-on on 7791.
- [ ] LuaSocket loads in both states (`require("socket")` with the `.\LuaSocket\` paths).
- [ ] `get_status` player fields are right. They're filled with `getUnitProperty` using the numeric part of the slot id, which is a guess.
- [ ] The shape of `get_mission`: does `getCurrentMission()` return the mission or a wrapper, and where is the `DictKey_` dictionary? Check the own-coalition filter on a real mission.
- [ ] Frame hitch when encoding a multi-MB mission. The encode runs in one frame (sends are already spread). If it stutters, make the encode incremental or cache it per mission.
- [ ] `read_indication` against a real `list_indication` output (F-16 DED is device 26; F/A-18 UFC is 25). The parser assumes a dashes line, then a name line, then value lines.
- [ ] `click_sequence` at 80 ms press/release spacing works on the F-16 ICP (device 17).
- [ ] Coexistence with DCS-BIOS, SRS and Tacview in `Export.lua`.

### 2. Live test as a client on a public server
- [ ] **The biggest unknown:** does `DCS.getCurrentMission()` return the full mission on an MP client? If not, fall back to the mission temp folder (`lfs.tempdir()` / `tempMissionPath`).
- [ ] What `get_export_permissions` reports on a few popular servers.
- [ ] The shape of `net.get_chat_history` (the code accepts several field names).
- [ ] Keypresses go through on a server with the integrity check enabled. `Saved Games` scripts aren't IC-checked, so this should work.

### 3. Per-jet keypress sequences (roadmap item 3)
Port from [DCS-DTC](https://github.com/the-paid-actor/dcs-dtc) (GPL-3.0; `dcs-dtc/New/Presets/V2/Aircrafts/<jet>/Systems/UploadSystem.cs`) for the **F-16C, F/A-18C, F-15E, AH-64D and F-14**, with attribution in each file. Write the **M-2000C** (PCN, device 9) and **F-4E** (nav computer, device 16) sequences ourselves. Device ids for every jet are in the table in `docs/research.md` §9. Command ids come from each module's `Cockpit\...\command_defs.lua` / `clickabledata.lua`.
Suggested shape: a `server/src/dcs_mcp/aircraft/<jet>.py` that turns `[{lat, lon, alt, name}]` into a step list, with readback checks between waypoints, and an MCP tool like `load_waypoints(aircraft, waypoints)`. Also chunk any job over about 1500 steps.

### 4. Native DTC builders
Generate `.dtc` JSON into `Saved Games\DCS\DTC\` for the F-16C, F/A-18C and AH-64D, so the pilot can import it at slot selection or briefing (MP supports this). The schemas aren't documented. Export one cartridge per jet from the in-game DTC manager to capture real samples, and cross-check against `CoreMods\aircraft\<jet>\DTC\**\*.lua` in the DCS install.

### 5. Briefing and kneeboard
- A briefing builder from the own-coalition mission view: flight plan, package, comms ladder, weather, airfields/TACAN, threats *only as stated in the coalition briefing*.
- A kneeboard renderer (HTML/SVG → PNG) writing to `Saved Games\DCS\Kneeboard\<unit type>\`. Folder names are case-sensitive, and some modules want an `IMAGES` subfolder.

## Known gaps and nice-to-haves
- No CI yet. A GitHub Actions workflow running both test suites on Windows (lupa and pytest) would be easy.
- An install script that copies the Lua files and appends the `Export.lua` line safely.
- Migrating to `mcp` 2.x (`FastMCP` → `MCPServer`).
- Optional per-server intel adapters (DCSServerBot, Olympus, campaign web maps), and Tacview real-time telemetry as an alternate source for own-server use.

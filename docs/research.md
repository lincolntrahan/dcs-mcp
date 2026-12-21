# DCS MCP Server: Data Source Research

*Researched 2026-12-20 against DCS World 2.9.30.28738 (local install at `G:\DCS World`).*

**Goal:** an MCP server that lets an LLM act as a mission **briefer**:
1. write a text briefing,
2. produce kneeboard cards,
3. load waypoints and settings into the player's jet (via the native DTC where the jet supports it).

---

## 1. TL;DR

| Need | Best source | Live or file | Effort |
|---|---|---|---|
| Mission content (routes, units, freqs, weather, tasks, briefing text) | `.miz` file (zip containing Lua tables), or `Sim.getCurrentMission()` from a GUI hook | Both | Low |
| Live world state (unit positions, health, coalitions, airbases, events) | Mission scripting environment (SSE) reached through a **GUI hook + `a_do_script`**, or DCS-gRPC | Live | Medium |
| Own-ship state (position, fuel, payload, route, nav) | `Export.lua` `LoGet*` API (also usable from hooks as `Export.Lo*`) | Live | Low |
| Cockpit switch states, and **pushing** button presses | DCS-BIOS (UDP), or `GetDevice(n):performClickableAction()` from Export.lua | Live | Medium |
| Waypoints and settings into the jet | **Native DTC `.dtc` JSON files** (F/A-18C, F-16C, AH-64D, F-14, CH-47F, MiG-29) | File (before or during mission) | Low–medium |
| Kneeboard cards | PNG/JPG in `Saved Games\DCS\Kneeboard\<type>\` or `KNEEBOARD\<type>\IMAGES\` inside the `.miz` | File | Low |
| Recorded or real-time tactical picture | Tacview real-time telemetry (ACMI over TCP 42674) | Live | Low (if Tacview is installed) |

**Recommended architecture:** a small **Lua hook** (`Saved Games\DCS\Scripts\Hooks\dcs-mcp-hook.lua`) that opens a localhost TCP/JSON socket, plus an **MCP server** (TypeScript or Python) that connects to it. The hook gets the full mission table, Export API, chat, events, and SSE access through `a_do_script` (newer DCS no longer needs `net.dostring_in`), and **it doesn't require editing `MissionScripting.lua`**. Briefing and DTC generation also work **offline** from a `.miz`, so the server stays useful when DCS isn't running.

---

## 2. Local install findings

### 2.1 Paths
- Install: `G:\DCS World` (registry `HKCU\Software\Eagle Dynamics\DCS World`)
- Write dir: `%USERPROFILE%\Saved Games\DCS` (also `DCS_F14`, a separate profile)
- Note: `options.lua` has **VR enabled**. To run windowed for testing, launch with `bin\DCS.exe --force_disable_VR` (or toggle VR off in options) — never launch in VR.
- Owned aircraft: A-10A, AH-64D, F-100D, F-15C, F-15E, F-16C, F-4E, F-86, F-14 (A/B + B Upgrade), F4U-1D, FA-18C, M-2000C, Mi-24P, MiG-29, Su-25T, Su-33, TF-51D
- Terrains: Caucasus, Falklands, Marianas (+WWII), Persian Gulf, Sinai, Syria
- `Saved Games\DCS\Scripts\` doesn't exist yet, so there's no existing Export.lua or hooks to conflict with.

### 2.2 Official scripting docs shipped with the game
`G:\DCS World\API\Sim_ControlAPI.md` documents the **GUI hook** environment (`Scripts/Hooks/*.lua`):
- `Sim.getCurrentMission()` returns **the full mission table** (routes, units, weather, triggers, briefings)
- `Sim.getMissionName/Filename/Description/Options()`, `Sim.getAvailableSlots(coalition)`, `Sim.getModelTime()`, `Sim.getUnitProperty(id, …)`
- `Sim.getLogHistory()`, `net.get_chat_history()`, `net.get_player_list/info()`, `net.lua2json()` / `json2lua()`
- `Export.Lo*` functions (own-ship, world objects, sensors). On MP clients these are gated by the server's `allow_ownship_export`, `allow_object_export` and `allow_sensor_export`.
- **`a_do_script("lua")` runs code in the mission scripting env and returns values directly.** This is our bridge to the full SSE (`coalition.getGroups`, `Unit:getPoint`, `world.getAirbases`, `env.mission`, …).
- Callbacks: `onSimulationStart/Stop/Frame`, `onGameEvent` (takeoff, landing, kill, eject, …), `onMissionLoadEnd`, `onPlayerChangeSlot`, `onChatMessage`, `onRadioMessage`, `onTriggerMessage`.
- Full lfs/io/os are available in hooks. LuaSocket is shipped (`G:\DCS World\LuaSocket`, `Scripts\socket.lua`), and so is `Scripts\WebSocket.lua`.

`Scripts\MissionScripting.lua` sanitizes `os`, `io`, `lfs` and `require` in the SSE by default. This is why DCS-gRPC and similar tools have users **edit that file** (a security trade-off). Our hook-based approach avoids it.

### 2.3 Native DTC (Data Transfer Cartridge)
Shipped for: **FA-18C, F-16C, AH-64D, F-14 (BU), CH-47F, MiG-29**, plus China Asset Pack (`G:\DCS World\CoreMods\aircraft\<type>\DTC\`).

- **Format:** plain JSON `.dtc` files `{ "type": "F-16C_50", "name": "...", "data": { <partition>: {...} } }` (see `CoreMods\aircraft\F-16C\DTC\defaults\test1.json`).
- **Where they live:**
  - User library: `Saved Games\DCS\DTC\*.dtc` (exported via the in-game DTC manager; currently empty here)
  - In a mission: `DTC/<name>.dtc` inside the `.miz` zip, referenced from each unit as `unit.DTC.Cartridges` (`MissionEditor\modules\me_managerDTC.lua`)
- **Partitions (schemas defined by the Lua UI files in each folder):**
  - **F-16C:** `CMDS`, `COMM1/2`, `COLR`, `ELINT/RWR`, `MPD/NAV_PTS` (steerpoints `STPT1..n`, types STPT/IP/TGT), `MPD/DEST`, `MPD/NAV_Routes`, `MPD/VIPVRP`, `MPD/GEO_LINES`, `MPD/THREAT_PTS`, `MPD/ROE`
  - **FA-18C:** `WYPT/WYPT_NAV` (`data.WYPT.NAV_PTS`), `WYPT/ROUTE_SEQ`, `WYPT/NAV_SETTINGS`, `GPS WYPT` (JDAM/GPS targets), `COMM1/2`, `TCN`, `ALR67` (RWR/CMDS), `HARM`, `SA` (CAP points, corridors, FAOR/FLOT, MEZ threats)
  - **AH-64D:** `NAV` (Points/Routes/Lines/Areas/Zones), `COMM` (Presets/Radios), `Weapon`, `Laser`, `Radio/ADF`, `MISCELLANEOUS` (ASE/RFI/RLWR/PERF)
  - **F-14:** `CMDS` (NAV/LINES are stubs at the moment)
- **Implication:** the LLM can **generate a valid `.dtc` JSON** for the selected jet and either drop it in `Saved Games\DCS\DTC\` (pilot loads it from the DTC manager) or inject it into the `.miz` and bind it to the player's unit. The exact field names for each partition should be reverse-engineered from the `*.lua` UI files plus a few hand-exported `.dtc` samples. **Next step:** export one cartridge per jet from the game to capture the real schema.

### 2.4 Kneeboard
- `Saved Games\DCS\Kneeboard\` exists (empty). Per-aircraft pages go in `Kneeboard\<unit type>\` (some modules want an `IMAGES` subfolder; folder names are case-sensitive, for example `FA-18C_hornet`, `F-16C_50`).
- Mission-specific pages: `KNEEBOARD\<type>\IMAGES\*.png|jpg` inside the `.miz`, or `KNEEBOARD\IMAGES\` for every aircraft.
- So our kneeboard output is **rendered PNGs** (HTML→PNG or SVG→PNG). The pipeline is simple: template → render → write to folder or zip into `.miz`.

---

## 3. Existing community tools (prior art)

| Project | What it gives us | Notes |
|---|---|---|
| **DCS Lua Runner MCP** (`sevenfifty777/dcs-lua-runner-mcp`) | An existing MCP that runs arbitrary Lua in DCS via **DCS Fiddle** | Proves the concept. It's generic ("run Lua"); we want typed, briefing-oriented tools. Check its license and patterns. |
| **DCS-gRPC** (`DCS-gRPC/rust-server`) | Typed RPC over the SSE: units, groups, coalitions, events stream, airbases, markpanels, chat, etc. Has .proto files with many language bindings. | Mature and server-oriented. Requires editing `MissionScripting.lua` plus a mission trigger. A good optional backend for multiplayer servers. |
| **DCS-BIOS** (`DCS-Skunkworks/dcs-bios`) | Full cockpit state export (UDP multicast 239.255.50.10:5010) and text commands in (UDP 7778). JSON control reference for every module. | Best path for reading cockpit state and for **typing waypoints into jets without native DTC** (F-15E, A-10, F-4E, M-2000C…). |
| **DCS-DTC** (`the-paid-actor/dcs-dtc`) | Pre-native DTC app: F-16, F/A-18, F-15E, AH-64, A-10C II, AV-8B, CH-47F… Uploads by simulating cockpit button presses (Export.lua + hook) | Good reference for the **keypress sequences** for each jet's waypoint entry. |
| **DCS The Way** (`aronCiucu/DCSTheWay`) | Pick coords on the F10 map and push them into the jet as keypresses | Same mechanism as DCS-DTC, with broader jet coverage. |
| **Tacview real-time telemetry** | ACMI 2.x stream over TCP 42674 with every object, position and attributes | Read-only. An easy "tactical picture" source if Tacview is installed. |
| **Kneeboard / briefing generators**: DCS Web Editor kneeboard module, `MirabelleBenou/dcs-briefing-generator`, DCS Mission Briefing Reader (`JRouss1975`), BriefingRoom | `.miz` parsing and kneeboard layouts | Useful references for `.miz` parsing and card layout. |

---

## 4. What data we can pull (by briefing need)

**Situation / threat picture**
- Coalition units, groups and statics with types and positions: `coalition.getGroups(side)` (SSE), `Export.LoGetWorldObjects()`, or the mission table
- SAM/threat types → threat ranges from `CoreMods\...\DTC\threat_base.lua` (each DTC'd jet ships a threat DB with ranges)
- Airbases, runways, frequencies, TACAN/ILS: `world.getAirbases()`, `Airbase:getRunways()`, terrain beacon data in `Mods\terrains\<map>\beacons.lua` and `radio.lua`

**Mission / tasking**
- Mission description, per-coalition briefings, goals: `mission.descriptionText`, `descriptionBlueTask`, `descriptionRedTask`, `goals`
- Flight plan per group: `mission.coalition.*.country[].plane.group[].route.points` (alt, speed, ETA, action, tasks such as tanker/AWACS/CAP/strike, plus targets)
- Package: other flights, tankers and AWACS with callsigns, frequencies, TACAN and orbit points (all in the group tasks)

**Comms / ladder**
- Group frequencies, the player aircraft's radio presets (`unit.Radio`), tanker TACAN, ATC frequencies from airbase data, carrier ICLS/TACAN/link4 from ship tasks

**Weather / environment**
- `mission.weather` (wind at ground, 2000 and 8000 m, clouds or preset, visibility, fog, QNH, temperature), `mission.start_time`, `mission.date`; live: `Export.LoGetWindAtPoint`, `atmosphere.getWind()`
- Sunrise and sunset can be computed from date and theatre lat/long

**Own jet**
- Payload: `unit.payload` (pylons, fuel, chaff and flare) in the mission; live: `LoGetPayloadInfo()`
- Live position, fuel and route: `LoGetSelfData()`, `LoGetEngineInfo()`, `LoGetRoute()`, `LoGetNavigationInfo()`

**Events (for live updates or debrief)**
- `onGameEvent` (takeoff, landing, kill, eject, crash) and SSE `world.addEventHandler` (shot, hit, dead, mark-added on the F10 map, so a pilot could place a map mark and ask the briefer about it)

---

## 5. Proposed architecture

```
 LLM client (Claude etc.)
        │  MCP (stdio)
 ┌──────▼──────────────────────────┐
 │  dcs-mcp server (TS or Python)  │
 │  - offline: .miz parser         │──► Saved Games\DCS\DTC\*.dtc
 │  - DTC builders per jet         │──► Saved Games\DCS\Kneeboard\<type>\*.png
 │  - kneeboard renderer           │──► patched .miz (DTC + KNEEBOARD)
 └──────▲──────────────────────────┘
        │  TCP JSON-lines, 127.0.0.1 only
 ┌──────┴──────────────────────────┐
 │  Scripts\Hooks\dcs-mcp-hook.lua │  GUI state: Sim.*, net.*, Export.*,
 │  (LuaSocket, non-blocking,      │  a_do_script → SSE (coalition/world/env)
 │   polled in onSimulationFrame)  │
 └─────────────────────────────────┘
   (optional) DCS-BIOS for cockpit keypress waypoint entry on non-DTC jets
   (optional) DCS-gRPC / Tacview as alternate backends
```

**Candidate MCP tools (first cut)**
- `get_status`: is DCS running, mission name, model time, player slot or aircraft type
- `get_mission` / `load_miz(path)`: parsed mission (live via hook, or offline from file)
- `get_flight(group)`: route, tasks, payload, radios, callsigns for a flight
- `get_threats(area?)`: enemy units with types and threat rings
- `get_airbases()`, `get_weather()`, `get_comms_plan()`
- `get_units(coalition?, category?)` (live SSE)
- `get_ownship()` (live Export)
- `build_dtc(aircraft, waypoints, comms, cmds…)` → writes a `.dtc` and/or injects it into the `.miz`
- `render_kneeboard(cards[])` → PNGs into the Kneeboard folder or `.miz`
- `send_message(text)` (in-game outText or chat, for delivering the briefing in the cockpit)

---

## 6. Constraints and open questions
- **Multiplayer:** on clients, Export functions are gated by server settings, and `a_do_script` (SSE) only works on the server or in single-player. The `.miz` itself is available to clients as a temp file in SP only (`Sim.getMissionFilename()` returns nil for MP clients), but `Sim.getCurrentMission()` still returns the table.
- **DTC loading in-flight:** the native DTC is loaded from the mission or the ramp DTC manager. We still need to confirm whether a new `.dtc` can be pushed mid-mission without a restart. If not, the fallback is DCS-BIOS/clickable-action keypress entry.
- **DTC schemas aren't documented.** We'll derive them from the `CoreMods\aircraft\*\DTC\**\*.lua` UI code plus exported samples. They may change between DCS patches, so version-check against `autoupdate.cfg`.
- **Integrity check / IC:** writing to `Saved Games` (hooks, DTC, kneeboard) doesn't touch the install, so pure-server IC is unaffected. Don't modify files under `G:\DCS World`.
- **Security:** bind the hook socket to 127.0.0.1, and don't expose arbitrary `a_do_script` as an MCP tool by default (or gate it behind an env flag).

## 7. Suggested next steps
1. Init the public GitHub repo with this doc, a license (MIT) and a README.
2. Write the hook (`dcs-mcp-hook.lua`) with `ping`, `get_mission`, `get_units` and `get_ownship`, and verify it in a windowed, non-VR DCS session.
3. Write the offline `.miz` parser and the `get_flight` / `get_weather` / `get_comms_plan` tools.
4. Export sample `.dtc` files for the F-16C and FA-18C from the game, then write the DTC builder.
5. Write the kneeboard renderer (HTML templates → PNG).

## Sources
- Local: `G:\DCS World\API\Sim_ControlAPI.md`, `Scripts\Export.lua`, `Scripts\MissionScripting.lua`, `CoreMods\aircraft\*\DTC\`, `MissionEditor\modules\me_managerDTC.lua`, `Scripts\UI\DTC_manager\`
- [DCS Lua Runner MCP](https://lobehub.com/mcp/sevenfifty777-dcs-lua-runner-mcp)
- [DCS-gRPC rust-server](https://github.com/dcs-grpc/rust-server) · [API docs](https://github.com/DCS-gRPC/rust-server/wiki/api-documentation)
- [DCS-BIOS developer guide](https://github.com/DCS-Skunkworks/dcs-bios/blob/master/Scripts/DCS-BIOS/doc/developerguide.adoc)
- [DCS-DTC (the-paid-actor)](https://github.com/the-paid-actor/dcs-dtc) · [DCS The Way](https://github.com/aronCiucu/DCSTheWay)
- [ED: Data Transfer Cartridge announcement](https://digitalcombatsimulator.com/en/news/2025-04-11) · [DTC quick-start guide](https://forum.dcs.world/topic/371995-quick-start-guide-data-transfer-cartridge-dtc)
- [Tacview real-time telemetry protocol](https://raia-software-inc.gitbook.io/tacview/technical-documentation/real-time-telemetry-public-protocol) · [ACMI format](https://raia-software-inc.gitbook.io/tacview/technical-documentation/acmi-telemetry-file-format)
- [Kneeboard custom pages (forum)](https://forum.dcs.world/topic/367919-does-anyone-know-where-i-should-place-my-custom-kneeboard-now) · [flyawaysimulation kneeboard guide](https://flyawaysimulation.com/ask/answers/dcs-world-kneeboard-files-custom-pages/)
- [DCS Briefing Generator](https://mirabellebenou.github.io/dcs-briefing-generator/docs/DCS_World_Briefing_Generator_User_Guide_EN.html) · [BriefingRoom](https://dcs-br-tools.github.io/briefing-room-for-dcs) · [Mission Briefing Reader](https://www.digitalcombatsimulator.com/en/files/3348532)

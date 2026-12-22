# dcs-mcp

An [MCP](https://modelcontextprotocol.io) server for **DCS World** that lets an LLM read live and mission data from the sim and act as your mission **briefer**.

> **Status:** early development. The DCS bridge and a first MCP server exist, with tests against stubs and a mock DCS, but they **haven't been tested inside live DCS yet**. See [docs/research.md](docs/research.md) for the background.

**New to the project? Read [HANDOFF.md](HANDOFF.md) first.** It covers the current state, the decisions made so far, and the next steps.

## Repository layout

| Path | What |
|---|---|
| [`lua/`](lua) | DCS-side scripts: a GUI hook (port 7790) and an `Export.lua` add-on (port 7791). Install with [docs/install.md](docs/install.md). |
| [`server/`](server) | Python MCP server (stdio) that talks to the two DCS sockets. See [server/README.md](server/README.md). |
| [`docs/protocol.md`](docs/protocol.md) | The JSON-lines protocol between the server and DCS. |
| [`lua/tests/check_lua.py`](lua/tests/check_lua.py) | Lua 5.1 syntax check and stubbed unit tests (`pip install lupa`). |

**Primary use case:** joining **public multiplayer servers as a client**, including missions already in progress. Everything must work without server-side access, and the briefer only uses information your coalition is meant to have.

## Goals

- **Text briefing:** situation, threats, tasking, flight plan, comms ladder, weather, generated from the mission and the live world state.
- **Kneeboard cards:** rendered as PNGs and dropped into the DCS kneeboard folder or the mission file.
- **Jet setup:** waypoints and comms entered by **simulated cockpit button presses** for every aircraft with a nav system, so it works after spawning mid-mission. Native **DTC** cartridges (`.dtc`) are also written for supported aircraft (F/A-18C, F-16C, AH-64D, …), for import at slot selection.

## Planned architecture

```
LLM client ──MCP──► dcs-mcp server ──TCP (localhost)──► Saved Games\DCS\Scripts\Hooks\dcs-mcp-hook.lua
                        │
                        ├─► offline .miz parser
                        ├─► DTC builder  → Saved Games\DCS\DTC\*.dtc / .miz
                        └─► kneeboard renderer → Saved Games\DCS\Kneeboard\<type>\*.png
```

- Uses only the DCS **GUI hooks** API and the files in `Saved Games`. It doesn't modify the DCS install or `MissionScripting.lua`.
- Works offline from a `.miz` file when DCS isn't running.

## Roadmap

1. Lua hook + Export add-on with a localhost JSON socket (`ping`, `get_mission`, `get_ownship`, export permissions), verified as an MP client
2. Mission parser with own-coalition filtering and briefing data tools
3. Keypress entry engine (non-blocking queue + cockpit readback), then per-jet sequences: F-16C, F/A-18C, F-15E, AH-64D, F-14, M-2000C, F-4E
4. DTC builders (F-16C, F/A-18C, AH-64D)
5. Kneeboard renderer

## License

Copyright (C) 2026 lincolntrahan

This program is free software: you can redistribute it and/or modify it under the terms of the [GNU General Public License v3.0](LICENSE) (or, at your option, any later version).

## Credits

Cockpit keypress sequences for the F-16C, F/A-18C, F-15E, AH-64D and F-14 will be adapted from [DCS-DTC](https://github.com/the-paid-actor/dcs-dtc) by the-paid-actor and contributors (GPL-3.0). Each ported file will note its origin.

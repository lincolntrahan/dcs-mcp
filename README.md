# dcs-mcp

An [MCP](https://modelcontextprotocol.io) server for **DCS World** that lets an LLM read live and mission data from the sim and act as your mission **briefer**.

> **Status:** early research / design. Nothing runnable yet. See [docs/research.md](docs/research.md).

## Goals

- **Text briefing:** situation, threats, tasking, flight plan, comms ladder, weather, generated from the mission and the live world state.
- **Kneeboard cards:** rendered as PNGs and dropped into the DCS kneeboard folder or the mission file.
- **Jet setup:** waypoints, comms and countermeasure programs written as native **DTC** cartridges (`.dtc`) for supported aircraft (F/A-18C, F-16C, AH-64D, …). Other jets get cockpit keypress entry instead.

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

1. Lua hook with a localhost JSON socket (`ping`, `get_mission`, `get_units`, `get_ownship`)
2. Offline `.miz` parser and briefing data tools
3. DTC builders (F-16C, FA-18C first)
4. Kneeboard renderer
5. Keypress-based waypoint entry for non-DTC aircraft

## License

[MIT](LICENSE)

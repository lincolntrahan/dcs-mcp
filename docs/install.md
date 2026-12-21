# Installing the DCS side of dcs-mcp

Two small Lua files run inside DCS and expose local sockets for the MCP server (see [protocol.md](protocol.md)).

| File in this repo | Copy to (under `Saved Games\DCS`, or `Saved Games\DCS.openbeta`) |
|---|---|
| `lua/Hooks/dcs-mcp-hook.lua` | `Scripts\Hooks\dcs-mcp-hook.lua` |
| `lua/Scripts/dcs-mcp-export.lua` | `Scripts\dcs-mcp-export.lua` |
| `lua/Scripts/Export.lua.snippet` | its contents get **appended** to `Scripts\Export.lua` |

## Install

1. Close DCS.
2. Create `Saved Games\DCS\Scripts\Hooks\` if it doesn't exist, and copy `dcs-mcp-hook.lua` into it.
3. Copy `dcs-mcp-export.lua` to `Saved Games\DCS\Scripts\`.
4. Open `Saved Games\DCS\Scripts\Export.lua`. If the file doesn't exist, create it (an empty file is fine). Append the contents of `Export.lua.snippet` on its own line at the **end** of the file. The snippet is wrapped in `pcall`, so a failure to load it cannot break other exporters.
   - Put it after any other exporter lines that define `LuaExportStart`, `LuaExportAfterNextFrame` and so on, or make sure those exporters chain to the previous functions. Our file chains the functions that exist when it loads.
5. Start DCS.

Launch DCS **windowed** when testing (not in VR):

```
"<DCS install>\bin\DCS.exe" --force_disable_VR
```

After a mission loads, `DCS.log` should contain lines like `DCS-MCP: hook listening on 127.0.0.1:7790` and `DCS-MCP: export listening on 127.0.0.1:7791`. If they are missing, look for `DCS-MCP` errors in `Saved Games\DCS\Logs\dcs.log`.

## Uninstall

1. Delete `Scripts\Hooks\dcs-mcp-hook.lua` and `Scripts\dcs-mcp-export.lua`.
2. Remove the `dcs-mcp` line from `Scripts\Export.lua`. If you created that file just for this, delete it.

## Notes

- **Nothing under the DCS install folder is modified.** All files live under `Saved Games`.
- Both sockets bind `127.0.0.1` only, and exist only while a mission is running (hook: `onSimulationStart` to `onSimulationStop`; export: `LuaExportStart` to `LuaExportStop`). "Connection refused" means DCS isn't running or isn't in a mission.
- Ports: hook **7790**, export **7791**. At most 4 clients per port.
- Multiplayer fair play: `get_mission` returns only the player's own coalition view. The unfiltered mission is refused (`FORBIDDEN`) in multiplayer. Own-ship data obeys the server's export permissions (`allow_ownship_export`).
- Keypress entry uses `GetDevice(n):performClickableAction`, driven frame by frame with a wall-clock state machine. It never sleeps or busy-waits inside the sim.
- Cockpit clickable actions affect only your own cockpit. Nothing here touches the server.

# SPDX-License-Identifier: GPL-3.0-or-later
"""Syntax check and stubbed unit tests for the dcs-mcp Lua files.

Usage: python -I lua/tests/check_lua.py [repo_root]   (requires: pip install lupa)
"""
import json, sys, pathlib, re
RUNTIME = None
try:
    import lupa.lua51 as lupa_rt; RUNTIME = "lupa.lua51 (PUC Lua 5.1)"
except Exception:
    try:
        import lupa.luajit21 as lupa_rt; RUNTIME = "lupa.luajit21"
    except Exception:
        import lupa.luajit20 as lupa_rt; RUNTIME = "lupa.luajit20"

ROOT = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parents[2]
HOOK = (ROOT / "lua/Hooks/dcs-mcp-hook.lua").read_text(encoding="utf-8")
EXPORT = (ROOT / "lua/Scripts/dcs-mcp-export.lua").read_text(encoding="utf-8")
SNIPPET = (ROOT / "lua/Scripts/Export.lua.snippet").read_text(encoding="utf-8")

PRELUDE = r'''
T = {}
local clock_now = 1000.0
T.clients = {}
local function new_client()
    local c = { inq = "", out = {}, closed_by_us = false, peer_closed = false, send_limit = nil, sends = 0 }
    local sock = {}
    function sock:settimeout(t) c.timeout = t end
    function sock:setoption() return true end
    function sock:close() c.closed_by_us = true end
    function sock:receive(n)
        if #c.inq == 0 then
            if c.peer_closed then return nil, "closed", "" end
            return nil, "timeout", ""
        end
        if #c.inq >= n then
            local d = c.inq:sub(1, n); c.inq = c.inq:sub(n + 1); return d
        end
        local d = c.inq; c.inq = ""
        return nil, "timeout", d
    end
    function sock:send(data, i, j)
        i = i or 1; j = j or #data
        c.sends = c.sends + 1
        if c.send_limit then
            if c.send_limit == 0 then return nil, "timeout", i - 1 end
            if j - i + 1 > c.send_limit then
                local last = i + c.send_limit - 1
                c.out[#c.out + 1] = data:sub(i, last)
                return nil, "timeout", last
            end
        end
        c.out[#c.out + 1] = data:sub(i, j)
        return j
    end
    c.sock = sock
    return c
end
local server = { accepts = {}, closed = false }
function server:settimeout(t) server.timeout = t end
function server:accept()
    local c = table.remove(server.accepts, 1)
    if c then return c.sock end
    return nil, "timeout"
end
function server:close() server.closed = true end
T.server = server
T.binds = {}
local fake_socket = {
    bind = function(host, port) T.binds[#T.binds + 1] = { host, port }; server.closed = false; return server end,
    gettime = function() return clock_now end,
}
package.loaded.socket = fake_socket
function T.connect() local c = new_client(); T.clients[#T.clients + 1] = c; server.accepts[#server.accepts + 1] = c; return c end
function T.push(c, s) c.inq = c.inq .. s end
function T.take(c) local s = table.concat(c.out); c.out = {}; return s end
function T.tick(dt) clock_now = clock_now + dt end
function T.now() return clock_now end
function T.set_limit(c, n) c.send_limit = n end
function T.peer_close(c) c.peer_closed = true end
function T.is_closed(c) return c.closed_by_us end
function T.timeout_of(c) return c.timeout end
function T.sends(c) return c.sends end
T.logs = {}
log = { INFO = 1, ERROR = 2, write = function(_, _, msg) T.logs[#T.logs + 1] = msg end }
DCS_MCP_TEST = true
'''

results = []
def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))
    if not cond:
        print("FAIL:", name, str(detail)[:400])

def new_rt():
    lua = lupa_rt.LuaRuntime(unpack_returned_tuples=True)
    lua.execute(PRELUDE)
    return lua

def lines(s):
    return [json.loads(l) for l in s.split("\n") if l]

def pylist(t):
    return [t[i] for i in range(1, len(t) + 1)]

# ---------------------------------------------------------------- syntax
lua0 = lupa_rt.LuaRuntime(unpack_returned_tuples=True)
loadstring = lua0.eval("function(s, n) local f, e = loadstring(s, n) return {f ~= nil, e} end")
for name, src in (("hook", HOOK), ("export", EXPORT), ("snippet", SNIPPET)):
    res = loadstring(src, name)
    check(f"syntax:{name}", res[1], res[2])
for name, src in (("hook", HOOK), ("export", EXPORT)):
    code = re.sub(r"--\[\[.*?\]\]", "", src, flags=re.S)
    code = re.sub(r'"[^"\n]*"', '""', re.sub(r"--.*", "", code))
    check(f"no-goto:{name}", not re.search(r"\bgoto\b", code))
    check(f"no-5.3-ops:{name}", not re.search(r"<<|>>|//|~[^=]", code))

# ---------------------------------------------------------------- hook fixture
HOOK_SETUP = r'''
SIDE = 2
MP = true
MISSION = {
  mission = {
    theatre = "Caucasus", start_time = 28800, date = { Year = 2016, Month = 6, Day = 21 },
    coalition = { blue = { name = "blue", country = { { name = "USA" } } },
                  red = { name = "red", country = { { name = "Russia", secret = "SA-10 at X" } } },
                  neutrals = { name = "neutrals" } },
    trig = { actions = { "x" } }, trigrules = { 1 }, triggers = { zones = {} }, goals = { 1 }, result = { 2 }, failures = { 3 },
    descriptionText = "DictKey_1", descriptionBlueTask = "blue task", descriptionRedTask = "RED SECRET TASK",
    descriptionNeutralsTask = "neutral task",
    bullseye = { blue = { x = 1, y = 2 }, red = { x = 3, y = 4 } },
    drawings = { layers = { { name = "Common" }, { name = "Author" }, { name = "Blue" }, { name = "Red" } } },
    weather = { wind = { atGround = { speed = 3 } } }, sortie = "Test sortie",
    coalitions = { blue = { 2 }, red = { 1 } }, forcedOptions = {}, requiredModules = {}, groundControl = {},
    sparse = { [1] = "a", [3] = "c" },
  },
  dictionary = { DictKey_1 = "Hello world" },
}
local registered
DCS = {
  setUserCallbacks = function(t) registered = t end,
  isMultiplayer = function() return MP end,
  isServer = function() return false end,
  getPause = function() return false end,
  getModelTime = function() return 1234.5 end,
  getMissionName = function() return "Test Mission" end,
  getCurrentMission = function() return MISSION end,
  UNIT_TYPE = "t", UNIT_NAME = "n", UNIT_GROUPNAME = "g", UNIT_CALLSIGN = "c", UNIT_COALITION = "co",
  getUnitProperty = function(id, p)
    local m = { t = "F-16C_50", n = "Viper 1-1", g = "Viper 1", c = "Enfield11", co = "blue" }
    return m[p]
  end,
}
net = {
  get_my_player_id = function() return 3 end,
  get_player_info = function(id) return { side = SIDE, slot = "123", name = "pilot" } end,
  get_chat_history = function(since) return { { abstime = 5.5, side = 2, playerName = "bob", message = "hi" } }, 7 end,
}
Export = { LoIsOwnshipExportAllowed = function() return true end, LoIsObjectExportAllowed = function() return false end }
function T.registered() return registered end
function T.hook_frame() registered.onSimulationFrame() end
function T.start() registered.onSimulationStart() end
function T.stop() registered.onSimulationStop() end
function T.mission_untouched()
  local m = MISSION.mission
  return m.trig ~= nil and m.coalition.red ~= nil and m.descriptionRedTask == "RED SECRET TASK"
     and m.descriptionText == "DictKey_1" and #m.drawings.layers == 4
end
'''

def hook_rt(mp=True, side=2):
    lua = new_rt()
    lua.execute(HOOK_SETUP)
    lua.execute(f"MP = {str(mp).lower()}; SIDE = {side}")
    lua.execute(HOOK)
    return lua

def converse(lua, c, *payloads, frames=3):
    T = lua.globals().T
    for p in payloads:
        T.push(c, p if isinstance(p, str) else json.dumps(p) + "\n")
    for _ in range(frames):
        T.hook_frame()
    return T.take(c)

# ---- registration / lifecycle
lua = hook_rt()
T = lua.globals().T
check("hook:registers-callbacks", T.registered() is not None and all(
    T.registered()[k] is not None for k in ("onSimulationStart", "onSimulationStop", "onSimulationFrame")))
check("hook:no-socket-before-start", len(T.binds) == 0)
T.start()
check("hook:bind-loopback-7790", len(T.binds) == 1 and T.binds[1][1] == "127.0.0.1" and T.binds[1][2] == 7790)
check("hook:server-timeout-0", T.server.timeout == 0)
c = T.connect()
out = converse(lua, c, {"id": 1, "cmd": "ping"})
r = lines(out)
check("hook:ping", len(r) == 1 and r[0]["ok"] and r[0]["id"] == 1 and r[0]["result"]["pong"] is True
      and r[0]["result"]["component"] == "hook" and r[0]["result"]["protocol"] == "0.1" and "dcs_version" in r[0]["result"], out)
check("hook:client-timeout-0", T.timeout_of(c) == 0)
out = converse(lua, c, json.dumps({"id": "a", "cmd": "ping"}) + "\n" + json.dumps({"id": 2, "cmd": "get_export_permissions"}) + "\n")
r = lines(out)
check("hook:pipelined-in-order", [x["id"] for x in r] == ["a", 2], out)
raw = json.dumps({"id": 9, "cmd": "ping"}) + "\n"
T.push(c, raw[:7]); T.hook_frame(); mid = T.take(c)
T.push(c, raw[7:]); T.hook_frame(); end = T.take(c)
check("hook:split-request", mid == "" and lines(end)[0]["id"] == 9)
r = lines(converse(lua, c, "not json\n"))
check("hook:bad-json", r[0]["ok"] is False and r[0]["error"]["code"] == "BAD_REQUEST" and r[0]["id"] is None, r)
r = lines(converse(lua, c, {"id": 5, "params": {}}))
check("hook:missing-cmd", r[0]["error"]["code"] == "BAD_REQUEST" and r[0]["id"] == 5)
r = lines(converse(lua, c, {"id": 6, "cmd": "nope"}))
check("hook:unknown-command", r[0]["error"]["code"] == "UNKNOWN_COMMAND" and r[0]["id"] == 6)
r = lines(converse(lua, c, {"id": 8, "cmd": "get_chat", "params": {"since": "x"}}))
check("hook:bad-param-type", r[0]["error"]["code"] == "BAD_REQUEST")
r = lines(converse(lua, c, '{"id": 10, "cmd": "ping"}\r\n'))
check("hook:crlf", r and r[0]["id"] == 10)
for i in range(20):
    T.push(c, json.dumps({"id": 100 + i, "cmd": "ping"}) + "\n")
T.hook_frame()
n1 = len(lines(T.take(c)))
check("hook:max-8-requests-per-frame", n1 == 8, n1)
for _ in range(5): T.hook_frame()
check("hook:rest-served-later", len(lines(T.take(c))) == 12)

c2 = T.connect()
T.push(c2, "x" * 270000)
for _ in range(6): T.hook_frame()
r = lines(T.take(c2))
check("hook:oversize-bad-request-then-close", r and r[0]["error"]["code"] == "BAD_REQUEST" and T.is_closed(c2), r)

live = [c]
for _ in range(3): live.append(T.connect())
T.hook_frame()
fifth = T.connect(); T.hook_frame()
check("hook:fifth-client-closed", T.is_closed(fifth) and not any(T.is_closed(x) for x in live))
T.peer_close(live[1]); T.hook_frame()
check("hook:peer-close-handled", T.is_closed(live[1]))
sixth = T.connect(); T.hook_frame()
check("hook:slot-freed", not T.is_closed(sixth))

T.stop()
check("hook:stop-closes-server-and-clients", T.server.closed and T.is_closed(live[0]) and T.is_closed(sixth))
T.hook_frame()

# ---- get_status
lua = hook_rt(); T = lua.globals().T; T.start(); c = T.connect()
r = lines(converse(lua, c, {"id": 1, "cmd": "get_status"}))[0]
s = r["result"]
check("hook:status", r["ok"] and s["in_mission"] is True and s["mission_name"] == "Test Mission" and s["model_time"] == 1234.5
      and s["mission_start_time"] == 28800 and s["time_of_day"] == 28800 + 1234.5
      and s["mission_date"] == {"year": 2016, "month": 6, "day": 21} and s["is_multiplayer"] is True
      and s["player"]["coalition"] == "blue" and s["player"]["side"] == 2 and s["player"]["slot_id"] == "123"
      and s["player"]["unit_type"] == "F-16C_50" and s["player"]["callsign"] == "Enfield11" and s["paused"] is False, r)

# ---- get_mission filter
r = lines(converse(lua, c, {"id": 2, "cmd": "get_mission"}))[0]
m = r["result"]["mission"]
check("mission:ok-shape", r["ok"] and r["result"]["omniscient"] is False and r["result"]["coalition"] == "blue"
      and r["result"]["source"] == "getCurrentMission", r)
check("mission:other-coalition-removed", list(m["coalition"].keys()) == ["blue"])
check("mission:dropped-keys", all(k not in m for k in ("trig", "trigrules", "triggers", "goals", "result", "failures")))
check("mission:only-own-task-text", m.get("descriptionBlueTask") == "blue task" and "descriptionRedTask" not in m and "descriptionNeutralsTask" not in m)
check("mission:bullseye-own", m["bullseye"] == {"blue": {"x": 1, "y": 2}})
check("mission:drawings", [l["name"] for l in m["drawings"]["layers"]] == ["Common", "Blue"])
check("mission:kept-fields", m["theatre"] == "Caucasus" and m["sortie"] == "Test sortie" and "weather" in m and "coalitions" in m and m["start_time"] == 28800)
check("mission:dict-resolved", m["descriptionText"] == "Hello world")
check("mission:no-secret-leak", "RED SECRET" not in json.dumps(r) and "SA-10" not in json.dumps(r))
check("mission:source-not-mutated", lua.eval("T.mission_untouched()"))
check("mission:sparse-table-encodes", isinstance(m["sparse"], dict))
lua = hook_rt(side=1); T = lua.globals().T; T.start(); c = T.connect()
r = lines(converse(lua, c, {"id": 2, "cmd": "get_mission"}))[0]
m = r["result"]["mission"]
check("mission:red-view", r["result"]["coalition"] == "red" and list(m["coalition"].keys()) == ["red"]
      and m["descriptionRedTask"] == "RED SECRET TASK" and "descriptionBlueTask" not in m
      and [l["name"] for l in m["drawings"]["layers"]] == ["Common", "Red"] and m["bullseye"] == {"red": {"x": 3, "y": 4}})
lua = hook_rt(side=0); T = lua.globals().T; T.start(); c = T.connect()
r = lines(converse(lua, c, {"id": 2, "cmd": "get_mission"}))[0]
check("mission:spectator-no-coalition", r["error"]["code"] == "NO_COALITION", r)
lua = hook_rt(mp=True); T = lua.globals().T; T.start(); c = T.connect()
r = lines(converse(lua, c, {"id": 2, "cmd": "get_mission", "params": {"omniscient": True}}))[0]
check("mission:omniscient-forbidden-in-mp", r["error"]["code"] == "FORBIDDEN" and "RED SECRET" not in json.dumps(r), r)
lua = hook_rt(mp=False); T = lua.globals().T; T.start(); c = T.connect()
r = lines(converse(lua, c, {"id": 2, "cmd": "get_mission", "params": {"omniscient": True}}))[0]
check("mission:omniscient-ok-in-sp", r["ok"] and r["result"]["omniscient"] is True and "trig" in r["result"]["mission"]
      and "red" in r["result"]["mission"]["coalition"], r)
lua = hook_rt(); T = lua.globals().T; lua.execute("DCS.isMultiplayer = nil"); T.start(); c = T.connect()
r = lines(converse(lua, c, {"id": 2, "cmd": "get_mission", "params": {"omniscient": True}}))[0]
check("mission:omniscient-fail-closed", r["error"]["code"] == "FORBIDDEN")
r = lines(converse(lua, c, {"id": 3, "cmd": "get_mission", "params": {"omniscient": "yes"}}))[0]
check("mission:omniscient-type", r["error"]["code"] == "BAD_REQUEST")
lua = hook_rt(); T = lua.globals().T
lua.execute("MISSION = MISSION.mission; MISSION.dictionary = { DictKey_1 = 'Plain' }")
T.start(); c = T.connect()
r = lines(converse(lua, c, {"id": 2, "cmd": "get_mission"}))[0]
check("mission:unwrapped-shape", r["ok"] and r["result"]["mission"]["descriptionText"] == "Plain", r)

# ---- permissions + chat
lua = hook_rt(); T = lua.globals().T; T.start(); c = T.connect()
r = lines(converse(lua, c, {"id": 1, "cmd": "get_export_permissions"}))[0]["result"]
check("hook:permissions", r == {"ownship": True, "object": False, "sensor": None}, r)
r = lines(converse(lua, c, {"id": 1, "cmd": "get_chat", "params": {"since": 3}}))[0]["result"]
check("hook:chat", r == {"messages": [{"abstime": 5.5, "side": 2, "player": "bob", "message": "hi"}], "next_index": 7}, r)
r = lines(converse(lua, c, {"id": 1, "cmd": "get_chat"}))[0]
check("hook:chat-default-since", r["ok"])
lua.execute("net.get_chat_history = function() return {}, 4 end")
r = lines(converse(lua, c, {"id": 1, "cmd": "get_chat"}))[0]["result"]
check("hook:chat-empty-is-array", r == {"messages": [], "next_index": 4}, r)
lua = hook_rt(); T = lua.globals().T
lua.execute("DCS.getModelTime=nil; DCS.getMissionName=nil; net=nil; Export=nil")
T.start(); c = T.connect()
r = lines(converse(lua, c, {"id": 1, "cmd": "get_status"}))[0]
check("hook:missing-apis-null-not-crash", r["ok"] and r["result"]["model_time"] is None and r["result"]["mission_name"] is None
      and r["result"]["time_of_day"] is None and r["result"]["player"]["coalition"] is None, r)
r = lines(converse(lua, c, {"id": 1, "cmd": "get_export_permissions"}))[0]["result"]
check("hook:permissions-null", r == {"ownship": None, "object": None, "sensor": None})
lua = hook_rt(); T = lua.globals().T
lua.execute("DCS.getCurrentMission = function() error('boom') end")
T.start(); c = T.connect()
r = lines(converse(lua, c, {"id": 1, "cmd": "get_mission"}))[0]
check("hook:api-error-contained", not r["ok"] and r["error"]["code"] in ("NOT_IN_MISSION", "INTERNAL"), r)
lua = hook_rt(); T = lua.globals().T
lua.execute("MISSION.mission.descriptionText = string.rep('abcdefghij', 40000)")
T.start(); c = T.connect(); T.set_limit(c, 1000)
T.push(c, json.dumps({"id": 1, "cmd": "get_mission"}) + "\n" + json.dumps({"id": 2, "cmd": "ping"}) + "\n")
chunks = []
i = 0
for i in range(2000):
    T.hook_frame()
    chunks.append(T.take(c))
    if "".join(chunks).count("\n") >= 2: break
full = "".join(chunks)
rs = lines(full)
check("hook:partial-sends-resumed-in-order", [x["id"] for x in rs] == [1, 2] and len(rs[0]["result"]["mission"]["descriptionText"]) == 400000, len(full))
check("hook:large-response-took-many-frames", i > 100 and len(full) > 400000, i)
lua = hook_rt(); T = lua.globals().T; T.start(); c = T.connect(); T.set_limit(c, 0)
for _ in range(3): converse(lua, c, {"id": 1, "cmd": "ping"})
T.set_limit(c, None)
T.hook_frame(); r = lines(T.take(c))
check("hook:zero-progress-send-retried", len(r) >= 1 and not T.is_closed(c))

lua = new_rt()
lua.execute(HOOK_SETUP)
lua.execute("Sim = DCS; DCS = nil")
lua.execute(HOOK)
check("hook:sim-fallback-registers", lua.eval("T.registered()") is not None)

lua = hook_rt(); T = lua.globals().T
lua.execute("T.n = 0; local old = DCS.setUserCallbacks; DCS.setUserCallbacks = function(t) T.n = T.n + 1; old(t) end")
lua.execute(HOOK)
check("hook:double-load-guard", T.n == 0)

# ---------------------------------------------------------------- codec tests (via hook internals)
lua = hook_rt(); H = lua.eval("DCS_MCP_HOOK")
enc, dec, NULL = H.json_encode, H.json_decode, H.NULL
check("json:encode-escapes", json.loads(enc("a\"b\\c\n\t\x01\u00e9")) == "a\"b\\c\n\t\x01\u00e9")
bad_enc = lua.eval("function(e) return e('ok\\255\\254end') end")
check("json:invalid-utf8-replaced", json.loads(bad_enc(enc)) == "ok??end")
check("json:nan-null", enc(float("nan")) == "null" and enc(float("inf")) == "null")
check("json:numbers", enc(3) == "3" and enc(0.5) == "0.5" and enc(-12) == "-12")
check("json:empty-table-object", enc(lua.table()) == "{}")
d = dec('{"a":[1,2,{"b":null}],"s":"\\u00e9\\ud83d\\ude00","n":-1.5e2,"t":true,"f":false}')
check("json:decode", d["a"][1] == 1 and lua.eval("function(d, n) return d.a[3].b == n end")(d, NULL) and d["s"] == "\u00e9\U0001F600" and d["n"] == -150 and d["t"] is True and d["f"] is False)
pc = lua.eval("pcall")
check("json:decode-trailing-garbage-errors", pc(dec, '{"a":1} x')[0] is False)
check("json:decode-truncated-errors", pc(dec, '{"a":')[0] is False)
cyc = lua.eval("(function() local t = {} t.self = t return t end)()")
check("json:cyclic-raises", pc(enc, cyc)[0] is False)

# ---------------------------------------------------------------- export fixture
EXPORT_SETUP = r'''
T.actions = {}
T.devices = { [17] = true }
T.upstream = { Start = 0, Stop = 0, Before = 0, After = 0, Activity = 0 }
function LuaExportStart() T.upstream.Start = T.upstream.Start + 1 end
function LuaExportStop() T.upstream.Stop = T.upstream.Stop + 1 end
function LuaExportBeforeNextFrame() T.upstream.Before = T.upstream.Before + 1 end
function LuaExportAfterNextFrame() T.upstream.After = T.upstream.After + 1 end
function LuaExportActivityNextEvent(t) T.upstream.Activity = T.upstream.Activity + 1; return t + 5 end
function GetDevice(n)
    if n ~= 17 and n ~= 99 then return nil end
    if n == 99 then return nil end
    return { performClickableAction = function(self, cmd, val)
        T.actions[#T.actions + 1] = { t = T.now(), device = n, cmd = cmd, val = val }
    end }
end
T.selfdata = { Name = "Pilot", Type = { level1 = 1 }, LatLongAlt = { Lat = 1, Long = 2, Alt = 3 } }
function LoGetSelfData() return T.selfdata end
function LoGetIndicatedAirSpeed() return 100 end
function LoGetTrueAirSpeed() return 120 end
function LoGetMachNumber() return 0.3 end
function LoGetAltitudeAboveSeaLevel() return 1000 end
function LoGetAltitudeAboveGroundLevel() return 500 end
function LoGetRoute() return { goto_point = { x = 1 } } end
function LoGetNavigationInfo() return { SystemMode = { master = "NAV" } } end
function LoGetPayloadInfo() return { CurrentStation = 1 } end
function LoGetEngineInfo() return { RPM = { left = 90 } } end
function LoGetModelTime() return 12.5 end
T.allowed = true
function LoIsOwnshipExportAllowed() return T.allowed end
T.indication = nil
function list_indication(n) if n == 98 then error("bad device") end return T.indication end
function T.frame() LuaExportAfterNextFrame() end
function T.xstart() LuaExportStart() end
function T.xstop() LuaExportStop() end
function T.xactions() local o = {} for i, a in ipairs(T.actions) do o[i] = a end return o end
function T.reset_actions() T.actions = {} end
'''

def export_rt():
    lua = new_rt()
    lua.execute(EXPORT_SETUP)
    lua.execute(EXPORT)
    return lua

def xframe(lua, n=1, dt=0.0):
    T = lua.globals().T
    for _ in range(n):
        T.tick(dt); T.frame()

def xconv(lua, c, *payloads, frames=2):
    T = lua.globals().T
    for p in payloads:
        T.push(c, json.dumps(p) + "\n")
    xframe(lua, frames)
    return lines(T.take(c))

def actions(lua):
    t = lua.globals().T.xactions()
    return [(a["t"], a["device"], a["cmd"], a["val"]) for a in pylist(t)]

step = lambda cmd, **kw: dict({"device": 17, "command": cmd, "value": 1}, **kw)

lua = export_rt(); T = lua.globals().T
check("export:no-socket-before-start", len(T.binds) == 0)
T.xstart()
check("export:upstream-start-called", T.upstream.Start == 1)
check("export:bind-loopback-7791", len(T.binds) == 1 and T.binds[1][1] == "127.0.0.1" and T.binds[1][2] == 7791 and T.server.timeout == 0)
c = T.connect()
r = xconv(lua, c, {"id": 1, "cmd": "ping"})[0]
check("export:ping", r["ok"] and r["result"]["component"] == "export" and r["result"]["protocol"] == "0.1")
xframe(lua, 3)
check("export:upstream-frame-callbacks", T.upstream.After >= 4)
lua.execute("LuaExportBeforeNextFrame()")
check("export:upstream-before-activity", T.upstream.Before == 1 and lua.eval("LuaExportActivityNextEvent(10)") == 15 and T.upstream.Activity == 1)

r = xconv(lua, c, {"id": 2, "cmd": "get_ownship"})[0]["result"]
check("export:ownship", r["self"]["Name"] == "Pilot" and r["ias_mps"] == 100 and r["tas_mps"] == 120 and r["mach"] == 0.3 and r["alt_agl_m"] == 500
      and r["alt_asl_m"] == 1000 and r["route"]["goto_point"]["x"] == 1 and r["model_time"] == 12.5 and r["payload"] == {"CurrentStation": 1}
      and r["engine"]["RPM"]["left"] == 90 and r["nav"]["SystemMode"]["master"] == "NAV", r)
lua.execute("T.allowed = false")
r = xconv(lua, c, {"id": 3, "cmd": "get_ownship"})[0]
check("export:ownship-not-allowed", r["error"]["code"] == "NOT_ALLOWED")
lua.execute("T.allowed = true; T.selfdata = nil")
r = xconv(lua, c, {"id": 3, "cmd": "get_ownship"})[0]
check("export:ownship-no-aircraft", r["error"]["code"] == "NOT_IN_MISSION")
lua.execute("T.selfdata = { Name = 'P' }; LoGetEngineInfo = function() error('x') end; LoGetRoute = nil")
r = xconv(lua, c, {"id": 3, "cmd": "get_ownship"})[0]
check("export:ownship-missing-apis-null", r["ok"] and r["result"]["engine"] is None and r["result"]["route"] is None, r)

T.reset_actions()
r = xconv(lua, c, {"id": 4, "cmd": "click_sequence", "params": {"label": "L", "steps": [step(3003), step(3004, press_ms=200, release_value=0.5, release_ms=40)]}}, frames=1)[0]
check("click:queued-result", r["ok"] and r["result"] == {"job_id": "j1", "queued_steps": 2, "position": 0}, r)
before = T.now()
xframe(lua, 500, dt=0.0)
acts = actions(lua)
check("click:frozen-clock-no-blocking", T.now() == before and len(acts) == 1 and acts[0][2:] == (3003, 1), acts)
st = xconv(lua, c, {"id": 5, "cmd": "job_status", "params": {"job_id": "j1"}})[0]["result"]
check("click:status-running", st["state"] == "running" and st["label"] == "L" and st["total"] == 2 and st["error"] is None and st["step"] == 0, st)
xframe(lua, 5, dt=0.01)
check("click:no-release-before-press_ms", len(actions(lua)) == 1)
xframe(lua, 5, dt=0.01)
acts = actions(lua)
check("click:release-after-press_ms", len(acts) == 2 and acts[1][2:] == (3003, 0) and acts[1][0] - acts[0][0] >= 0.08 - 1e-9, acts)
xframe(lua, 40, dt=0.01)
acts = actions(lua)
check("click:order-press-release-press-release", [a[2:] for a in acts] == [(3003, 1), (3003, 0), (3004, 1), (3004, 0.5)], acts)
check("click:gap-between-steps", len(acts) >= 3 and acts[2][0] - acts[1][0] >= 0.08 - 1e-9, acts)
check("click:custom-press-ms", len(acts) == 4 and acts[3][0] - acts[2][0] >= 0.2 - 1e-9, acts)
xframe(lua, 20, dt=0.01)
st = xconv(lua, c, {"id": 6, "cmd": "job_status", "params": {"job_id": "j1"}})[0]["result"]
check("click:done", st["state"] == "done" and st["step"] == 2, st)
xconv(lua, c, {"id": 7, "cmd": "click_sequence", "params": {"steps": [step(1, press_ms=0, release_ms=0), step(2, press_ms=0, release_ms=0)]}}, frames=0)
per_frame = []
for _ in range(12):
    T.reset_actions(); xframe(lua, 1, dt=0.001); per_frame.append(len(actions(lua)))
check("click:max-one-action-per-frame", max(per_frame) <= 1 and sum(per_frame) == 4, per_frame)
too_many = lua.eval("function() local s = {} for i = 1, 2001 do s[i] = {device = 17, command = 1, value = 1} end local r, code = DCS_MCP_EXPORT.handlers.click_sequence({steps = s}) return code end")
check("click:bad-request:too-many", too_many() == "BAD_REQUEST")
raw_big = json.dumps({"id": 1, "cmd": "ping", "pad": "x" * 270000}) + "\n"
cb = T.connect(); T.push(cb, raw_big); xframe(lua, 6)
rb = lines(T.take(cb))
check("export:oversize-line-rejected-and-closed", rb and rb[0]["error"]["code"] == "BAD_REQUEST" and T.is_closed(cb), rb)
T.reset_actions()
r1 = xconv(lua, c, {"id": 8, "cmd": "click_sequence", "params": {"steps": [step(10)]}}, frames=1)[0]["result"]
r2 = xconv(lua, c, {"id": 9, "cmd": "click_sequence", "params": {"steps": [step(11)]}}, frames=1)[0]["result"]
check("click:position", r1["position"] == 0 and r2["position"] == 1, (r1, r2))
xframe(lua, 100, dt=0.01)
check("click:fifo", [a[2] for a in actions(lua) if a[3] == 1] == [10, 11], actions(lua))
T.reset_actions()
xconv(lua, c, {"id": 10, "cmd": "click_sequence", "params": {"steps": [step(20, release_value=None)]}}, frames=1)
xframe(lua, 60, dt=0.01)
check("click:null-release-value-skips-release", [a[2:] for a in actions(lua)] == [(20, 1)], actions(lua))
bad_cases = {
    "empty": {"steps": []}, "missing": {}, "not-array": {"steps": {"a": 1}},
    "device-zero": {"steps": [step(1, device=0)]}, "device-float": {"steps": [step(1, device=1.5)]},
    "cmd-str": {"steps": [step(1, command="x")]}, "value-str": {"steps": [step(1, value="1")]},
    "ms-neg": {"steps": [step(1, press_ms=-1)]}, "ms-big": {"steps": [step(1, release_ms=10001)]},
    "rv-str": {"steps": [step(1, release_value="0")]},
    "step-not-object": {"steps": [5]},
}
for name, p in bad_cases.items():
    r = xconv(lua, c, {"id": 11, "cmd": "click_sequence", "params": p}, frames=1)
    check(f"click:bad-request:{name}", r and r[0]["ok"] is False and r[0]["error"]["code"] == "BAD_REQUEST", r)
T.reset_actions()
rj = xconv(lua, c, {"id": 12, "cmd": "click_sequence", "params": {"steps": [step(1, device=99)]}}, frames=1)[0]["result"]["job_id"]
xframe(lua, 30, dt=0.01)
st = xconv(lua, c, {"id": 13, "cmd": "job_status", "params": {"job_id": rj}})[0]["result"]
check("click:device-unavailable-fails-job", st["state"] == "failed" and st["error"]["code"] == "DEVICE_UNAVAILABLE", st)
T.reset_actions()
xconv(lua, c, {"id": 14, "cmd": "click_sequence", "params": {"steps": [step(30)]}}, frames=1)
xframe(lua, 30, dt=0.01)
check("click:runs-after-failure", len(actions(lua)) == 2)
T.reset_actions()
a = xconv(lua, c, {"id": 15, "cmd": "click_sequence", "params": {"steps": [step(40, press_ms=500), step(41)]}}, frames=1)[0]["result"]["job_id"]
b = xconv(lua, c, {"id": 16, "cmd": "click_sequence", "params": {"steps": [step(42)]}}, frames=1)[0]["result"]["job_id"]
xframe(lua, 3, dt=0.01)
r = xconv(lua, c, {"id": 17, "cmd": "cancel_job", "params": {"job_id": b}})[0]["result"]
check("cancel:queued", r == {"job_id": b, "state": "cancelled"})
r = xconv(lua, c, {"id": 18, "cmd": "cancel_job", "params": {"job_id": a}})[0]["result"]
check("cancel:running", r["state"] == "cancelled")
check("cancel:running-releases-held-control", [x[2:] for x in actions(lua)] == [(40, 1), (40, 0)], actions(lua))
xframe(lua, 100, dt=0.01)
check("cancel:nothing-more-runs", len(actions(lua)) == 2)
r = xconv(lua, c, {"id": 19, "cmd": "cancel_job", "params": {"job_id": "j1"}})[0]["result"]
check("cancel:finished-unchanged", r["state"] == "done")
r = xconv(lua, c, {"id": 20, "cmd": "cancel_job", "params": {"job_id": "zzz"}})[0]
check("cancel:not-found", r["error"]["code"] == "NOT_FOUND")
r = xconv(lua, c, {"id": 21, "cmd": "job_status", "params": {"job_id": "zzz"}})[0]
check("status:not-found", r["error"]["code"] == "NOT_FOUND")
r = xconv(lua, c, {"id": 22, "cmd": "job_status", "params": {}})[0]
check("status:bad-request", r["error"]["code"] == "BAD_REQUEST")

lua = export_rt(); T = lua.globals().T; T.xstart(); c = T.connect()
big = {"steps": [step(1)] * 500}
ids = []
for i in range(9):
    ids.append(xconv(lua, c, {"id": i, "cmd": "click_sequence", "params": big}, frames=1)[0])
check("queue:full-after-4000", all(x["ok"] for x in ids[:8]) and ids[8]["error"]["code"] == "QUEUE_FULL", [x.get("error") for x in ids])
xframe(lua, 3, dt=0.01)
T.xstop()
check("stop:upstream-stop-called-and-server-closed", T.upstream.Stop == 1 and T.server.closed and T.is_closed(c))
q = lua.eval("DCS_MCP_EXPORT.queue")
check("stop:all-jobs-cancelled", q.jobs["j1"].state == "cancelled" and q.jobs["j2"].state == "cancelled" and q.running is None and len(pylist(q.pending)) == 0)
T.reset_actions(); xframe(lua, 20, dt=0.01)
check("stop:frames-after-stop-do-nothing", len(actions(lua)) == 0)
T.xstart(); check("stop:restart-binds-again", len(T.binds) == 2)

lua = export_rt(); T = lua.globals().T; T.xstart(); c = T.connect()
for i in range(60):
    xconv(lua, c, {"id": i, "cmd": "click_sequence", "params": {"steps": [step(1, press_ms=0, release_ms=0)]}}, frames=1)
    xframe(lua, 6, dt=0.001)
r_old = xconv(lua, c, {"id": 1, "cmd": "job_status", "params": {"job_id": "j60"}})[0]
r_mid = xconv(lua, c, {"id": 1, "cmd": "job_status", "params": {"job_id": "j11"}})[0]
r_gone = xconv(lua, c, {"id": 1, "cmd": "job_status", "params": {"job_id": "j1"}})[0]
check("jobs:keeps-last-50", r_old["ok"] and r_old["result"]["state"] == "done" and r_mid["ok"] and not r_gone["ok"], (r_mid, r_gone))

SAMPLE = ("-----------------------------------------\n"
          "txt_UP\n" "  CRS  123\n"
          "-----------------------------------------\n"
          "txt_DOWN\n" "line1\nline2\n\n"
          "-----------------------------------------\n"
          "txt_UP\n" "overridden\n"
          "-----------------------------------------\n"
          "empty_one\n"
          "-----------------------------------------\n")
lua.globals().T.indication = SAMPLE
r = xconv(lua, c, {"id": 1, "cmd": "read_indication", "params": {"device": 26}})[0]["result"]
check("indication:parse", r["device"] == 26 and r["raw"] == SAMPLE and r["fields"] == {"txt_UP": "overridden", "txt_DOWN": "line1\nline2", "empty_one": ""}, r)
r2 = SAMPLE.replace("\n", "\r\n")
lua.globals().T.indication = r2
r = xconv(lua, c, {"id": 1, "cmd": "read_indication", "params": {"device": 26}})[0]["result"]
check("indication:crlf", r["fields"]["txt_DOWN"] == "line1\nline2", r)
lua.globals().T.indication = None
r = xconv(lua, c, {"id": 1, "cmd": "read_indication", "params": {"device": 26}})[0]["result"]
check("indication:nil", r == {"device": 26, "raw": "", "fields": {}}, r)
lua.globals().T.indication = ""
r = xconv(lua, c, {"id": 1, "cmd": "read_indication", "params": {"device": 26}})[0]["result"]
check("indication:empty", r["fields"] == {})
r = xconv(lua, c, {"id": 1, "cmd": "read_indication", "params": {"device": 98}})[0]
check("indication:lua-error-internal", r["error"]["code"] == "INTERNAL")
r = xconv(lua, c, {"id": 1, "cmd": "read_indication", "params": {"device": "x"}})[0]
check("indication:bad-device", r["error"]["code"] == "BAD_REQUEST")

lua = new_rt(); lua.execute(EXPORT_SETUP)
lua.execute("function LuaExportStart() T.upstream.Start = T.upstream.Start + 1; error('upstream boom') end")
lua.execute("function LuaExportAfterNextFrame() error('upstream frame boom') end")
lua.execute(EXPORT)
T = lua.globals().T
T.xstart()
check("chain:upstream-error-does-not-stop-ours", T.upstream.Start == 1 and len(T.binds) == 1)
c = T.connect()
r = xconv(lua, c, {"id": 1, "cmd": "ping"})
check("chain:frame-upstream-error-contained", r and r[0]["ok"])
lua.execute(EXPORT)
T.xstop(); T.xstart()
check("chain:double-load-guard", T.upstream.Start == 2 and len(T.binds) == 2, (T.upstream.Start, len(T.binds)))
lua = export_rt(); T = lua.globals().T
lua.execute("package.loaded.socket.bind = function() error('port busy') end")
T.xstart()
check("chain:ours-error-does-not-stop-upstream", T.upstream.Start == 1)
lua = new_rt()
lua.execute(EXPORT)
lua.execute("LuaExportStart(); LuaExportBeforeNextFrame(); LuaExportAfterNextFrame(); LuaExportStop()")
check("chain:works-without-upstream", True)

lua = new_rt()
lua.execute('lfs = { writedir = function() return "C:\\\\Saved Games\\\\DCS\\\\" end }')
lua.execute('dofile = function(p) T.loaded = p end')
lua.execute(SNIPPET)
check("snippet:dofile-path", lua.eval("T.loaded") == "C:\\Saved Games\\DCS\\Scripts\\dcs-mcp-export.lua", lua.eval("T.loaded"))
lua.execute('dofile = function(p) error("nope") end')
lua.execute(SNIPPET)
check("snippet:failure-contained", True)

failed = [r for r in results if not r[1]]
print(f"runtime: {RUNTIME}")
print(f"{len(results) - len(failed)}/{len(results)} checks passed")
for n, ok, d in failed: print("  FAIL", n, str(d)[:300])
sys.exit(1 if failed else 0)

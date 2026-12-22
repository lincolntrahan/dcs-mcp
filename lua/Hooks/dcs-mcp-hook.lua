--[[
dcs-mcp-hook.lua - GUI hook endpoint of dcs-mcp (port 7790).

Install to: Saved Games\DCS\Scripts\Hooks\dcs-mcp-hook.lua
Protocol:   docs/protocol.md (JSON lines over TCP, 127.0.0.1 only)

Copyright (C) 2026 dcs-mcp contributors

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version. This program is distributed in the hope that it will be useful, but
WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or
FITNESS FOR A PARTICULAR PURPOSE. See the GNU General Public License for more
details. You should have received a copy of the GNU General Public License
along with this program. If not, see <https://www.gnu.org/licenses/>.
]]

-- Lua 5.1 only. Everything that touches a DCS API is wrapped in pcall.

if rawget(_G, "__dcs_mcp_hook_loaded") then return end
_G.__dcs_mcp_hook_loaded = true

local HOOK_PORT = 7790

-- ---------------------------------------------------------------------------
-- Shared helpers (duplicated in dcs-mcp-hook.lua and dcs-mcp-export.lua on
-- purpose: the two files load in different Lua states and share no modules).
-- ---------------------------------------------------------------------------

local PROTOCOL = "0.1"
local MAX_CLIENTS = 4
local MAX_LINE = 256 * 1024        -- longest accepted request line
local MAX_REQUESTS_PER_FRAME = 8  -- per client
local MAX_SEND_PER_FRAME = 256 * 1024
local READ_CHUNK = 8192
local MAX_JSON_DEPTH = 100

-- Logging -------------------------------------------------------------------

local function log_line(level, text)
    local ok = pcall(function()
        local lvl = log[level] or log.INFO
        log.write("DCS-MCP", lvl, text)
    end)
    if not ok then pcall(print, "DCS-MCP: " .. text) end
end

local function log_info(text) log_line("INFO", text) end
local function log_error(text) log_line("ERROR", text) end

-- JSON ----------------------------------------------------------------------
-- Small self-contained codec. Own implementation because we need a real
-- null value (decoders in DCS drop nulls) and arrays that stay arrays.

local NULL = setmetatable({}, { __tostring = function() return "null" end })
local ARRAY = {}  -- metatable marking a table as a JSON array (even if empty)

local function as_array(t)
    return setmetatable(t or {}, ARRAY)
end

local ESCAPES = {
    ['"'] = '\\"', ["\\"] = "\\\\", ["\b"] = "\\b", ["\f"] = "\\f",
    ["\n"] = "\\n", ["\r"] = "\\r", ["\t"] = "\\t",
}

local function escape_char(c)
    return ESCAPES[c] or string.format("\\u%04x", string.byte(c))
end

-- Replace byte sequences that are not valid UTF-8 with "?".
local function clean_utf8(s)
    if not s:find("[\128-\255]") then return s end
    local out, i, n = {}, 1, #s
    while i <= n do
        local b = s:byte(i)
        local len = 0
        if b < 128 then len = 1
        elseif b >= 194 and b <= 223 then len = 2
        elseif b >= 224 and b <= 239 then len = 3
        elseif b >= 240 and b <= 244 then len = 4 end
        local ok = len > 0 and i + len - 1 <= n
        if ok then
            for k = i + 1, i + len - 1 do
                local cb = s:byte(k)
                if cb < 128 or cb > 191 then ok = false break end
            end
        end
        if ok then
            out[#out + 1] = s:sub(i, i + len - 1)
            i = i + len
        else
            out[#out + 1] = "?"
            i = i + 1
        end
    end
    return table.concat(out)
end

local function encode_number(v)
    if v ~= v or v == math.huge or v == -math.huge then return "null" end
    if v == math.floor(v) and math.abs(v) < 1e15 then return string.format("%d", v) end
    return string.format("%.14g", v)
end

-- A table is a JSON array if it is marked, or has keys exactly 1..n (n > 0).
local function array_length(t)
    if getmetatable(t) == ARRAY then return #t end
    local count, max = 0, 0
    for k in pairs(t) do
        if type(k) ~= "number" or k < 1 or k ~= math.floor(k) then return nil end
        count = count + 1
        if k > max then max = k end
    end
    if count > 0 and count == max then return max end
    return nil
end

local function encode_value(v, buf, depth)
    if depth > MAX_JSON_DEPTH then error("JSON encode: nesting too deep or cyclic", 0) end
    local t = type(v)
    if v == nil or v == NULL then
        buf[#buf + 1] = "null"
    elseif t == "string" then
        buf[#buf + 1] = '"' .. clean_utf8(v):gsub('[%c"\\]', escape_char) .. '"'
    elseif t == "number" then
        buf[#buf + 1] = encode_number(v)
    elseif t == "boolean" then
        buf[#buf + 1] = v and "true" or "false"
    elseif t == "table" then
        local n = array_length(v)
        if n then
            buf[#buf + 1] = "["
            for i = 1, n do
                if i > 1 then buf[#buf + 1] = "," end
                encode_value(v[i], buf, depth + 1)
            end
            buf[#buf + 1] = "]"
        else
            buf[#buf + 1] = "{"
            local first = true
            for k, val in pairs(v) do
                local kt = type(k)
                if kt == "string" or kt == "number" or kt == "boolean" then
                    if not first then buf[#buf + 1] = "," end
                    first = false
                    buf[#buf + 1] = '"' .. clean_utf8(tostring(k)):gsub('[%c"\\]', escape_char) .. '":'
                    encode_value(val, buf, depth + 1)
                end
            end
            buf[#buf + 1] = "}"
        end
    else
        buf[#buf + 1] = "null"  -- functions, userdata, threads
    end
end

local function json_encode(v)
    local buf = {}
    encode_value(v, buf, 0)
    return table.concat(buf)
end

local function utf8_encode(cp)
    if cp < 0x80 then return string.char(cp) end
    if cp < 0x800 then
        return string.char(0xC0 + math.floor(cp / 64), 0x80 + cp % 64)
    end
    if cp < 0x10000 then
        return string.char(0xE0 + math.floor(cp / 4096),
            0x80 + math.floor(cp / 64) % 64, 0x80 + cp % 64)
    end
    return string.char(0xF0 + math.floor(cp / 262144),
        0x80 + math.floor(cp / 4096) % 64,
        0x80 + math.floor(cp / 64) % 64, 0x80 + cp % 64)
end

local function json_decode(s)
    local pos = 1
    local parse_value

    local function fail(msg) error("JSON decode: " .. msg .. " at " .. pos, 0) end

    local function skip_ws()
        pos = s:find("[^ \t\r\n]", pos) or (#s + 1)
    end

    local function parse_string()
        local out = {}
        pos = pos + 1
        while true do
            local i = s:find('["\\]', pos)
            if not i then fail("unterminated string") end
            out[#out + 1] = s:sub(pos, i - 1)
            if s:sub(i, i) == '"' then
                pos = i + 1
                break
            end
            local e = s:sub(i + 1, i + 1)
            if e == "u" then
                local hex = s:match("^%x%x%x%x", i + 2)
                if not hex then pos = i fail("bad \\u escape") end
                local cp = tonumber(hex, 16)
                pos = i + 6
                if cp >= 0xD800 and cp <= 0xDBFF then
                    local lo = s:match("^\\u(%x%x%x%x)", pos)
                    local locp = lo and tonumber(lo, 16)
                    if locp and locp >= 0xDC00 and locp <= 0xDFFF then
                        cp = 0x10000 + (cp - 0xD800) * 1024 + (locp - 0xDC00)
                        pos = pos + 6
                    else
                        cp = 0xFFFD
                    end
                elseif cp >= 0xDC00 and cp <= 0xDFFF then
                    cp = 0xFFFD
                end
                out[#out + 1] = utf8_encode(cp)
            else
                local map = { b = "\b", f = "\f", n = "\n", r = "\r", t = "\t",
                    ['"'] = '"', ["\\"] = "\\", ["/"] = "/" }
                local ch = map[e]
                if not ch then pos = i fail("bad escape") end
                out[#out + 1] = ch
                pos = i + 2
            end
        end
        return table.concat(out)
    end

    local function parse_number()
        local text = s:match("^-?%d+%.?%d*[eE]?[+-]?%d*", pos)
        local n = text and tonumber(text)
        if not n then fail("bad number") end
        pos = pos + #text
        return n
    end

    local function parse_array(depth)
        local arr = as_array({})
        pos = pos + 1
        skip_ws()
        if s:sub(pos, pos) == "]" then pos = pos + 1 return arr end
        while true do
            arr[#arr + 1] = parse_value(depth + 1)
            skip_ws()
            local c = s:sub(pos, pos)
            pos = pos + 1
            if c == "]" then return arr end
            if c ~= "," then pos = pos - 1 fail("expected , or ]") end
        end
    end

    local function parse_object(depth)
        local obj = {}
        pos = pos + 1
        skip_ws()
        if s:sub(pos, pos) == "}" then pos = pos + 1 return obj end
        while true do
            skip_ws()
            if s:sub(pos, pos) ~= '"' then fail("expected string key") end
            local key = parse_string()
            skip_ws()
            if s:sub(pos, pos) ~= ":" then fail("expected :") end
            pos = pos + 1
            obj[key] = parse_value(depth + 1)
            skip_ws()
            local c = s:sub(pos, pos)
            pos = pos + 1
            if c == "}" then return obj end
            if c ~= "," then pos = pos - 1 fail("expected , or }") end
        end
    end

    parse_value = function(depth)
        if depth > 64 then fail("nesting too deep") end
        skip_ws()
        local c = s:sub(pos, pos)
        if c == "{" then return parse_object(depth) end
        if c == "[" then return parse_array(depth) end
        if c == '"' then return parse_string() end
        if c == "-" or c:match("%d") then return parse_number() end
        if s:sub(pos, pos + 3) == "true" then pos = pos + 4 return true end
        if s:sub(pos, pos + 4) == "false" then pos = pos + 5 return false end
        if s:sub(pos, pos + 3) == "null" then pos = pos + 4 return NULL end
        fail("unexpected character")
    end

    local value = parse_value(0)
    skip_ws()
    if pos <= #s then fail("trailing characters") end
    return value
end

-- Value helpers ---------------------------------------------------------------

-- nil -> NULL so the key survives in a Lua table and is emitted as null.
local function nn(v)
    if v == nil then return NULL end
    return v
end

-- Call fn(...) under pcall; return its first result, or nil on error.
local function safe(fn, ...)
    if type(fn) ~= "function" then return nil end
    local ok, result = pcall(fn, ...)
    if ok then return result end
    return nil
end

local function is_int(v, min, max)
    return type(v) == "number" and v == math.floor(v) and v >= min and v <= max
end

-- Line-framed TCP endpoint ----------------------------------------------------
-- cfg: { port, component, socket, now, handlers = { cmd = fn(params) } }
-- A handler returns a result table, or nil, CODE, message.

local function new_endpoint(cfg)
    local ep = { port = cfg.port, server = nil, clients = {} }

    local function pending_output(c) return #c.out - c.off end

    local function close_client(c)
        pcall(function() c.sock:close() end)
        c.dead = true
    end

    local function reply(c, id, ok, payload, code, message)
        local envelope
        if ok then
            envelope = { id = nn(id), ok = true, result = payload }
        else
            envelope = { id = nn(id), ok = false, error = { code = code, message = message } }
        end
        local good, text = pcall(json_encode, envelope)
        if not good then
            log_error("encode failed: " .. tostring(text))
            text = json_encode({ id = nn(id), ok = false,
                error = { code = "INTERNAL", message = "response encoding failed: " .. tostring(text) } })
        end
        if c.off > 0 then c.out, c.off = c.out:sub(c.off + 1), 0 end
        c.out = c.out .. text .. "\n"
    end

    local function dispatch(c, line)
        local good, req = pcall(json_decode, line)
        if not good or type(req) ~= "table" or getmetatable(req) == ARRAY then
            return reply(c, nil, false, nil, "BAD_REQUEST", "request is not a valid JSON object")
        end
        local id = req.id
        if type(id) ~= "number" and type(id) ~= "string" then id = nil end
        if type(req.cmd) ~= "string" then
            return reply(c, id, false, nil, "BAD_REQUEST", "missing or invalid cmd")
        end
        local params = req.params
        if params == nil or params == NULL then params = {} end
        if type(params) ~= "table" then
            return reply(c, id, false, nil, "BAD_REQUEST", "params must be an object")
        end
        local handler = cfg.handlers[req.cmd]
        if not handler then
            return reply(c, id, false, nil, "UNKNOWN_COMMAND", "unknown command: " .. req.cmd)
        end
        local ran, result, code, message = pcall(handler, params)
        if not ran then
            log_error("handler " .. req.cmd .. " failed: " .. tostring(result))
            return reply(c, id, false, nil, "INTERNAL", tostring(result))
        end
        if result == nil then
            return reply(c, id, false, nil, code or "INTERNAL", message or "unspecified error")
        end
        return reply(c, id, true, result)
    end

    local function read_client(c)
        for _ = 1, 8 do
            if #c.inbuf > 2 * MAX_LINE then break end
            local data, err, partial = c.sock:receive(READ_CHUNK)
            data = data or partial
            if data and #data > 0 then c.inbuf = c.inbuf .. data end
            if err == "closed" then c.peer_closed = true break end
            if err then break end  -- "timeout": nothing more right now
        end
    end

    local function process_requests(c)
        local handled = 0
        while handled < MAX_REQUESTS_PER_FRAME and not c.closing
            and pending_output(c) <= MAX_SEND_PER_FRAME do
            local nl = c.inbuf:find("\n", 1, true)
            if not nl then
                if #c.inbuf > MAX_LINE then
                    reply(c, nil, false, nil, "BAD_REQUEST", "request line exceeds 64 KiB")
                    c.inbuf = ""
                    c.closing = true
                end
                break
            end
            local line = c.inbuf:sub(1, nl - 1)
            c.inbuf = c.inbuf:sub(nl + 1)
            if #line > MAX_LINE then
                reply(c, nil, false, nil, "BAD_REQUEST", "request line exceeds 64 KiB")
                c.inbuf = ""
                c.closing = true
            else
                line = line:gsub("\r$", "")
                if line:find("%S") then
                    dispatch(c, line)
                    handled = handled + 1
                end
            end
        end
    end

    local function flush_client(c)
        local pending = pending_output(c)
        if pending <= 0 then return end
        local first, last = c.off + 1, c.off + math.min(pending, MAX_SEND_PER_FRAME)
        local sent, err, partial_last = c.sock:send(c.out, first, last)
        if sent then
            c.off = sent
        elseif err == "timeout" then
            if partial_last then c.off = partial_last end
        else
            close_client(c)  -- "closed" or a hard error
            return
        end
        if c.off >= #c.out then c.out, c.off = "", 0 end
    end

    local function accept_clients()
        for _ = 1, MAX_CLIENTS do
            local ok, s = pcall(function() return ep.server:accept() end)
            if not ok or not s then break end
            if #ep.clients >= MAX_CLIENTS then
                pcall(function() s:close() end)
            else
                pcall(function() s:settimeout(0) end)
                pcall(function() s:setoption("tcp-nodelay", true) end)
                ep.clients[#ep.clients + 1] = { sock = s, inbuf = "", out = "", off = 0 }
            end
        end
    end

    function ep.start()
        if ep.server then return true end
        local ok, server = pcall(cfg.socket.bind, "127.0.0.1", cfg.port)
        if not ok or not server then
            log_error("cannot bind 127.0.0.1:" .. cfg.port .. " (" .. tostring(server) .. ")")
            return false
        end
        pcall(function() server:settimeout(0) end)
        ep.server = server
        log_info(cfg.component .. " listening on 127.0.0.1:" .. cfg.port)
        return true
    end

    function ep.stop()
        for _, c in ipairs(ep.clients) do pcall(function() c.sock:close() end) end
        ep.clients = {}
        if ep.server then
            pcall(function() ep.server:close() end)
            ep.server = nil
            log_info(cfg.component .. " stopped")
        end
    end

    -- Call once per frame. Never blocks: all sockets have timeout 0.
    function ep.service()
        if not ep.server then return end
        accept_clients()
        for i = #ep.clients, 1, -1 do
            local c = ep.clients[i]
            if not c.closing then read_client(c) end
            if c.peer_closed then
                close_client(c)
            else
                process_requests(c)
                flush_client(c)
                if c.closing and not c.dead and pending_output(c) <= 0 then close_client(c) end
            end
            if c.dead then table.remove(ep.clients, i) end
        end
    end

    return ep
end

local function load_socket()
    package.path = package.path .. ";.\\LuaSocket\\?.lua"
    package.cpath = package.cpath .. ";.\\LuaSocket\\?.dll"
    return require("socket")
end

-- DCS API access ---------------------------------------------------------------

-- Find a function by name in DCS (preferred) or Sim.
local function sim_fn(name)
    if type(DCS) == "table" and type(DCS[name]) == "function" then return DCS[name] end
    if type(Sim) == "table" and type(Sim[name]) == "function" then return Sim[name] end
    return nil
end

local function sim_const(name)
    if type(DCS) == "table" and DCS[name] ~= nil then return DCS[name] end
    if type(Sim) == "table" and Sim[name] ~= nil then return Sim[name] end
    return nil
end

local function sim_call(name, ...) return safe(sim_fn(name), ...) end

local function net_call(name, ...)
    if type(net) ~= "table" then return nil end
    return safe(net[name], ...)
end

local state = { in_mission = false }
local version_cache

local function dcs_version()
    if version_cache then return version_cache end
    local info = type(Export) == "table" and safe(Export.LoGetVersionInfo) or nil
    local v
    if type(info) == "table" then
        v = info.FileVersion
        if not v and type(info.ProductVersion) == "table" then
            local p = info.ProductVersion
            v = table.concat({ tostring(p[1]), tostring(p[2]), tostring(p[3]), tostring(p[4]) }, ".")
        end
    end
    if v == nil then v = safe(sim_fn("getProductVersion")) end
    version_cache = v
    return v
end

-- The mission table plus its dictionary, tolerating both return shapes.
local function current_mission()
    local raw = sim_call("getCurrentMission")
    if type(raw) ~= "table" then return nil end
    if type(raw.mission) == "table" then
        local dict = raw.dictionary
        if type(dict) ~= "table" then dict = raw.mission.dictionary end
        return raw.mission, (type(dict) == "table") and dict or nil
    end
    return raw, (type(raw.dictionary) == "table") and raw.dictionary or nil
end

local SIDE_NAMES = { [1] = "red", [2] = "blue" }

local function player_info()
    local pid = net_call("get_my_player_id")
    local info = pid ~= nil and net_call("get_player_info", pid) or nil
    if type(info) ~= "table" then info = nil end
    return pid, info
end

local function unit_mission_id(slot)
    if slot == nil then return nil end
    return tonumber(tostring(slot):match("^(%d+)"))
end

local function unit_property(unit_id, const_name)
    local const = sim_const(const_name)
    if unit_id == nil or const == nil then return nil end
    return sim_call("getUnitProperty", unit_id, const)
end

-- Own coalition as "blue" / "red", or nil for spectators / unknown.
local function own_coalition()
    local _, info = player_info()
    local side = info and tonumber(info.side) or nil
    if SIDE_NAMES[side] then return SIDE_NAMES[side], side end
    if side == 0 then return nil, 0 end
    local unit_id = unit_mission_id(info and info.slot)
    local name = unit_property(unit_id, "UNIT_COALITION")
    if name == "blue" then return "blue", 2 end
    if name == "red" then return "red", 1 end
    return nil, side
end

-- Mission filtering (fair play) --------------------------------------------------

local function deep_copy(v, dict, depth)
    if type(v) == "string" then
        if dict and v:sub(1, 8) == "DictKey_" and type(dict[v]) == "string" then return dict[v] end
        return v
    end
    if type(v) ~= "table" then
        if type(v) == "function" or type(v) == "userdata" or type(v) == "thread" then return nil end
        return v
    end
    if depth > 200 then return nil end
    local copy = {}
    for k, val in pairs(v) do copy[k] = deep_copy(val, dict, depth + 1) end
    return copy
end

local DROPPED_KEYS = { "trig", "trigrules", "triggers", "goals", "result", "failures" }
local TASK_KEYS = {
    blue = "descriptionBlueTask", red = "descriptionRedTask", neutrals = "descriptionNeutralsTask",
}

local function keep_only_key(t, wanted)
    for k in pairs(t) do
        if k ~= wanted then t[k] = nil end
    end
end

-- Mutates and returns a COPY of the mission (callers pass deep_copy output).
local function filter_mission(m, own)
    for _, key in ipairs(DROPPED_KEYS) do m[key] = nil end
    if type(m.coalition) == "table" then keep_only_key(m.coalition, own) end
    for side, key in pairs(TASK_KEYS) do
        if side ~= own then m[key] = nil end
    end
    if type(m.bullseye) == "table" and (m.bullseye.blue ~= nil or m.bullseye.red ~= nil
        or m.bullseye.neutrals ~= nil) then
        keep_only_key(m.bullseye, own)
    end
    if type(m.drawings) == "table" and type(m.drawings.layers) == "table" then
        local own_layer = own:sub(1, 1):upper() .. own:sub(2)
        local kept = {}
        for _, layer in ipairs(m.drawings.layers) do
            local name = type(layer) == "table" and layer.name or nil
            if name == "Common" or name == own_layer then kept[#kept + 1] = layer end
        end
        m.drawings.layers = kept
    end
    return m
end

-- Command handlers -----------------------------------------------------------------

local handlers = {}

function handlers.ping()
    return { pong = true, component = "hook", protocol = PROTOCOL, dcs_version = nn(dcs_version()) }
end

function handlers.get_status()
    local mission = current_mission()
    local start = type(mission) == "table" and tonumber(mission.start_time) or nil
    local date = type(mission) == "table" and mission.date or nil
    local model_time = tonumber(sim_call("getModelTime"))
    local pid, info = player_info()
    local side = info and tonumber(info.side) or nil
    local slot = info and info.slot
    if slot == "" then slot = nil end
    local unit_id = unit_mission_id(slot)
    local mp = sim_call("isMultiplayer")
    local server = sim_call("isServer")
    local paused = sim_call("getPause")
    local mission_date = NULL
    if type(date) == "table" then
        mission_date = { year = nn(date.Year), month = nn(date.Month), day = nn(date.Day) }
    end
    return {
        in_mission = state.in_mission,
        paused = nn(paused),
        mission_name = nn(sim_call("getMissionName")),
        model_time = nn(model_time),
        mission_start_time = nn(start),
        mission_date = mission_date,
        time_of_day = (start and model_time) and (start + model_time) or NULL,
        is_multiplayer = nn(mp),
        is_server = nn(server),
        player = {
            player_id = nn(pid),
            side = nn(side),
            coalition = nn(SIDE_NAMES[side]),
            slot_id = nn(slot ~= nil and tostring(slot) or nil),
            unit_type = nn(unit_property(unit_id, "UNIT_TYPE")),
            unit_name = nn(unit_property(unit_id, "UNIT_NAME")),
            group_name = nn(unit_property(unit_id, "UNIT_GROUPNAME")),
            callsign = nn(unit_property(unit_id, "UNIT_CALLSIGN")),
        },
    }
end

function handlers.get_mission(params)
    local omniscient = params.omniscient
    if omniscient == nil or omniscient == NULL then omniscient = false end
    if type(omniscient) ~= "boolean" then
        return nil, "BAD_REQUEST", "omniscient must be a boolean"
    end
    -- Fail closed: if we cannot tell whether this is multiplayer, treat it as such.
    if omniscient and sim_call("isMultiplayer") ~= false then
        return nil, "FORBIDDEN", "omniscient mission data is only available outside multiplayer"
    end
    if not state.in_mission then return nil, "NOT_IN_MISSION", "no mission is running" end
    local mission, dict = current_mission()
    if not mission then return nil, "NOT_IN_MISSION", "no mission table available" end

    local own = own_coalition()
    if not omniscient and not own then
        return nil, "NO_COALITION", "player has no coalition (spectator or unknown)"
    end
    local copy = deep_copy(mission, dict, 0)
    if not omniscient then filter_mission(copy, own) end
    return {
        omniscient = omniscient,
        coalition = nn(own),
        source = "getCurrentMission",
        mission = copy,
    }
end

function handlers.get_export_permissions()
    local function flag(name)
        if type(Export) ~= "table" then return NULL end
        local v = safe(Export[name])
        if type(v) == "boolean" then return v end
        return NULL
    end
    return {
        ownship = flag("LoIsOwnshipExportAllowed"),
        object = flag("LoIsObjectExportAllowed"),
        sensor = flag("LoIsSensorExportAllowed"),
    }
end

function handlers.get_chat(params)
    local since = params.since
    if since == nil or since == NULL then since = 0 end
    if type(since) ~= "number" then return nil, "BAD_REQUEST", "since must be a number" end
    local messages = as_array({})
    local next_index = since
    if type(net) == "table" and type(net.get_chat_history) == "function" then
        local ok, history, last = pcall(net.get_chat_history, since)
        if ok and type(history) == "table" then
            for _, m in ipairs(history) do
                if type(m) == "table" then
                    messages[#messages + 1] = {
                        abstime = nn(m.abstime or m.time),
                        side = nn(m.side or m.coalition),
                        player = nn(m.playerName or m.player or m.name),
                        message = nn(m.message or m.msg or m.text),
                    }
                end
            end
            next_index = tonumber(last) or (since + #messages)
        end
    end
    return { messages = messages, next_index = next_index }
end

-- Lifecycle ---------------------------------------------------------------------------

local endpoint

local function make_endpoint()
    return new_endpoint({
        port = HOOK_PORT, component = "hook", socket = load_socket(), handlers = handlers,
    })
end

local callbacks = {}

function callbacks.onSimulationStart()
    local ok, err = pcall(function()
        state.in_mission = true
        if not endpoint then endpoint = make_endpoint() end
        endpoint.start()
    end)
    if not ok then log_error("onSimulationStart: " .. tostring(err)) end
end

function callbacks.onSimulationStop()
    local ok, err = pcall(function()
        state.in_mission = false
        if endpoint then endpoint.stop() end
    end)
    if not ok then log_error("onSimulationStop: " .. tostring(err)) end
end

function callbacks.onSimulationFrame()
    if not endpoint then return end
    local ok, err = pcall(endpoint.service)
    if not ok then log_error("onSimulationFrame: " .. tostring(err)) end
end

local function register()
    local registrar = sim_fn("setUserCallbacks")
    if registrar then
        local ok, err = pcall(registrar, callbacks)
        if not ok then log_error("setUserCallbacks failed: " .. tostring(err)) end
    else
        log_error("no setUserCallbacks available; hook inactive")
    end
end

if rawget(_G, "DCS_MCP_TEST") then
    _G.DCS_MCP_HOOK = {
        callbacks = callbacks, handlers = handlers, filter_mission = filter_mission,
        deep_copy = deep_copy, json_encode = json_encode, json_decode = json_decode, NULL = NULL,
        new_endpoint = new_endpoint,
    }
end

register()

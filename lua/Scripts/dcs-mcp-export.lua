--[[
dcs-mcp-export.lua - Export-state endpoint of dcs-mcp (port 7791).

Install to: Saved Games\DCS\Scripts\dcs-mcp-export.lua and load it with the
single line in Export.lua.snippet appended to Saved Games\DCS\Scripts\Export.lua.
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

if rawget(_G, "__dcs_mcp_export_loaded") then return end
_G.__dcs_mcp_export_loaded = true

local EXPORT_PORT = 7791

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

-- Keypress job queue ------------------------------------------------------------------
-- One job runs at a time (FIFO). The running job is a small state machine that is
-- advanced at most one phase per frame, comparing wall-clock time. It never waits.

local MAX_STEPS_PER_JOB = 2000
local MAX_QUEUED_STEPS = 4000
local KEEP_FINISHED = 50
local DEFAULT_PRESS_MS = 80
local DEFAULT_RELEASE_MS = 80

local socket_lib
local clock = function() return os.clock() end  -- replaced once LuaSocket is loaded

local queue = {
    jobs = {},       -- id -> job (queued, running and recent finished)
    pending = {},    -- FIFO of queued jobs
    finished = {},   -- ids of finished jobs, oldest first
    running = nil,
    counter = 0,
}

local function job_error(code, message) return { code = code, message = message } end

local function remaining_steps()
    local total = 0
    for _, job in ipairs(queue.pending) do total = total + job.total end
    local running = queue.running
    if running then total = total + (running.total - running.done_steps) end
    return total
end

local function finish_job(job, state, err)
    job.state = state
    job.error = err
    job.phase = nil
    queue.finished[#queue.finished + 1] = job.id
    while #queue.finished > KEEP_FINISHED do
        queue.jobs[table.remove(queue.finished, 1)] = nil
    end
    if queue.running == job then queue.running = nil end
end

local function perform_action(device_id, command, value)
    local device = safe(GetDevice, device_id)
    if device == nil then
        return nil, job_error("DEVICE_UNAVAILABLE", "GetDevice(" .. tostring(device_id) .. ") returned nil")
    end
    local ok, err = pcall(function() device:performClickableAction(command, value) end)
    if not ok then return nil, job_error("INTERNAL", tostring(err)) end
    return true
end

-- Advance the running job by at most one phase: press -> hold -> gap -> next step.
local function advance_running(now)
    local job = queue.running
    if not job then
        job = table.remove(queue.pending, 1)
        if not job then return end
        job.state, job.phase, job.idx, job.wait_until = "running", "press", 1, now
        queue.running = job
    end
    if now < job.wait_until then return end

    local step = job.steps[job.idx]
    if job.phase == "press" then
        local ok, err = perform_action(step.device, step.command, step.value)
        if not ok then return finish_job(job, "failed", err) end
        job.phase, job.wait_until = "hold", now + step.press_ms / 1000
    elseif job.phase == "hold" then
        if step.release_value ~= nil then
            local ok, err = perform_action(step.device, step.command, step.release_value)
            if not ok then return finish_job(job, "failed", err) end
        end
        job.done_steps = job.idx
        job.phase, job.wait_until = "gap", now + step.release_ms / 1000
    else  -- "gap"
        if job.idx >= job.total then return finish_job(job, "done", nil) end
        job.idx = job.idx + 1
        job.phase = "press"
    end
end

local function cancel_job(job)
    if job.state == "queued" then
        for i, queued in ipairs(queue.pending) do
            if queued == job then table.remove(queue.pending, i) break end
        end
    elseif job.state == "running" then
        if job.phase == "hold" then
            -- Don't leave a control pressed.
            local step = job.steps[job.idx]
            if step.release_value ~= nil then
                perform_action(step.device, step.command, step.release_value)
            end
        end
    else
        return  -- already finished: report the final state unchanged
    end
    finish_job(job, "cancelled", nil)
end

local function cancel_all_jobs()
    local running = queue.running
    local pending = queue.pending
    queue.pending = {}
    for _, job in ipairs(pending) do finish_job(job, "cancelled", nil) end
    if running then finish_job(running, "cancelled", nil) end
end

-- Validate one step from the wire; returns a normalized step or nil, message.
local function parse_step(raw, n)
    if type(raw) ~= "table" then return nil, "step " .. n .. " is not an object" end
    if not is_int(raw.device, 1, math.huge) then return nil, "step " .. n .. ": device must be a positive integer" end
    if not is_int(raw.command, 1, math.huge) then return nil, "step " .. n .. ": command must be a positive integer" end
    if type(raw.value) ~= "number" or raw.value ~= raw.value then
        return nil, "step " .. n .. ": value must be a number"
    end
    local step = { device = raw.device, command = raw.command, value = raw.value }
    local function ms_field(key, default)
        local v = raw[key]
        if v == nil or v == NULL then return default end
        if not is_int(v, 0, 10000) then return nil end
        return v
    end
    step.press_ms = ms_field("press_ms", DEFAULT_PRESS_MS)
    step.release_ms = ms_field("release_ms", DEFAULT_RELEASE_MS)
    if not step.press_ms or not step.release_ms then
        return nil, "step " .. n .. ": press_ms/release_ms must be integers 0..10000"
    end
    local rv = raw.release_value
    if rv == nil then
        step.release_value = 0
    elseif rv == NULL then
        step.release_value = nil  -- knob/toggle: no release action
    elseif type(rv) == "number" and rv == rv then
        step.release_value = rv
    else
        return nil, "step " .. n .. ": release_value must be a number or null"
    end
    return step
end

-- Command handlers ------------------------------------------------------------------------

local handlers = {}

function handlers.ping()
    local version
    local info = safe(LoGetVersionInfo)
    if type(info) == "table" then version = info.FileVersion end
    return { pong = true, component = "export", protocol = PROTOCOL, dcs_version = nn(version) }
end

local function ownship_export_allowed()
    local fn = rawget(_G, "LoIsOwnshipExportAllowed")
    if type(fn) ~= "function" and type(Export) == "table" then fn = Export.LoIsOwnshipExportAllowed end
    if type(fn) ~= "function" then return true end  -- no gate available
    local ok, allowed = pcall(fn)
    if ok and allowed == false then return false end
    return true
end

function handlers.get_ownship()
    if not ownship_export_allowed() then
        return nil, "NOT_ALLOWED", "server disallows own-ship export (allow_ownship_export)"
    end
    local self_data = safe(LoGetSelfData)
    if type(self_data) ~= "table" then return nil, "NOT_IN_MISSION", "no player aircraft" end
    return {
        self = self_data,
        ias_mps = nn(safe(LoGetIndicatedAirSpeed)),
        tas_mps = nn(safe(LoGetTrueAirSpeed)),
        mach = nn(safe(LoGetMachNumber)),
        alt_asl_m = nn(safe(LoGetAltitudeAboveSeaLevel)),
        alt_agl_m = nn(safe(LoGetAltitudeAboveGroundLevel)),
        route = nn(safe(LoGetRoute)),
        nav = nn(safe(LoGetNavigationInfo)),
        payload = nn(safe(LoGetPayloadInfo)),
        engine = nn(safe(LoGetEngineInfo)),
        model_time = nn(safe(LoGetModelTime)),
    }
end

function handlers.click_sequence(params)
    local raw_steps = params.steps
    if type(raw_steps) ~= "table" then
        return nil, "BAD_REQUEST", "steps must be a non-empty array"
    end
    if #raw_steps == 0 or #raw_steps > MAX_STEPS_PER_JOB then
        return nil, "BAD_REQUEST", "steps must contain 1.." .. MAX_STEPS_PER_JOB .. " entries"
    end
    local label = params.label
    if label ~= nil and label ~= NULL and type(label) ~= "string" then
        return nil, "BAD_REQUEST", "label must be a string"
    end
    local steps = {}
    for i, raw in ipairs(raw_steps) do
        local step, message = parse_step(raw, i)
        if not step then return nil, "BAD_REQUEST", message end
        steps[i] = step
    end
    if remaining_steps() + #steps > MAX_QUEUED_STEPS then
        return nil, "QUEUE_FULL", "more than " .. MAX_QUEUED_STEPS .. " queued keypress steps"
    end
    queue.counter = queue.counter + 1
    local job = {
        id = "j" .. queue.counter,
        label = (type(label) == "string") and label or nil,
        steps = steps, total = #steps, done_steps = 0, state = "queued",
    }
    local position = #queue.pending + (queue.running and 1 or 0)
    queue.jobs[job.id] = job
    queue.pending[#queue.pending + 1] = job
    return { job_id = job.id, queued_steps = job.total, position = position }
end

local function find_job(params)
    local id = params.job_id
    if type(id) ~= "string" then return nil, "BAD_REQUEST", "job_id must be a string" end
    local job = queue.jobs[id]
    if not job then return nil, "NOT_FOUND", "unknown job: " .. id end
    return job
end

function handlers.job_status(params)
    local job, code, message = find_job(params)
    if not job then return nil, code, message end
    return {
        job_id = job.id, label = nn(job.label), state = job.state,
        step = job.done_steps, total = job.total, error = nn(job.error),
    }
end

function handlers.cancel_job(params)
    local job, code, message = find_job(params)
    if not job then return nil, code, message end
    cancel_job(job)
    return { job_id = job.id, state = job.state }
end

-- list_indication text: blocks separated by dash lines; each block is a name line
-- followed by the (possibly multi-line) value.
local function parse_indication(raw)
    local fields = {}
    local lines, name, value = {}, nil, {}
    local function flush()
        if name then
            fields[name] = (table.concat(value, "\n"):gsub("\n+$", ""))
        end
        name, value = nil, {}
    end
    for line in (raw .. "\n"):gmatch("(.-)\r?\n") do lines[#lines + 1] = line end
    local expect_name = false
    for _, line in ipairs(lines) do
        if line:match("^%-%-%-%-+%s*$") then
            flush()
            expect_name = true
        elseif expect_name then
            if line:find("%S") then
                name = line
                expect_name = false
            end
        elseif name then
            value[#value + 1] = line
        end
    end
    flush()
    return fields
end

function handlers.read_indication(params)
    local device = params.device
    if not is_int(device, 0, math.huge) then
        return nil, "BAD_REQUEST", "device must be a non-negative integer"
    end
    local raw = ""
    if type(list_indication) == "function" then
        local ok, text = pcall(list_indication, device)
        if not ok then return nil, "INTERNAL", tostring(text) end
        if type(text) == "string" then raw = text end
    end
    return { device = device, raw = raw, fields = parse_indication(raw) }
end

-- Lifecycle and Export.lua chaining ---------------------------------------------------------

local endpoint

local function ensure_endpoint()
    if endpoint then return end
    socket_lib = load_socket()
    clock = function() return socket_lib.gettime() end
    endpoint = new_endpoint({
        port = EXPORT_PORT, component = "export", socket = socket_lib, handlers = handlers,
    })
end

local function ours_start()
    ensure_endpoint()
    endpoint.start()
end

local function ours_stop()
    cancel_all_jobs()
    if endpoint then endpoint.stop() end
end

local function ours_after_frame()
    if not endpoint then return end
    endpoint.service()
    advance_running(clock())
end

local function chain(name, ours, ours_first)
    local upstream = rawget(_G, name)
    _G[name] = function(...)
        local result
        if ours_first then
            local ok, err = pcall(ours, ...)
            if not ok then log_error(name .. ": " .. tostring(err)) end
        end
        if type(upstream) == "function" then
            local ok, value = pcall(upstream, ...)
            if ok then result = value else log_error("upstream " .. name .. ": " .. tostring(value)) end
        end
        if not ours_first then
            local ok, err = pcall(ours, ...)
            if not ok then log_error(name .. ": " .. tostring(err)) end
        end
        return result
    end
end

local function noop() end

chain("LuaExportStart", ours_start, false)
chain("LuaExportStop", ours_stop, true)
chain("LuaExportBeforeNextFrame", noop, false)
chain("LuaExportAfterNextFrame", ours_after_frame, false)
-- We schedule nothing ourselves; only keep an existing exporter's timer working.
if type(rawget(_G, "LuaExportActivityNextEvent")) == "function" then
    chain("LuaExportActivityNextEvent", noop, false)
end

if rawget(_G, "DCS_MCP_TEST") then
    _G.DCS_MCP_EXPORT = {
        handlers = handlers, queue = queue, advance_running = advance_running,
        parse_indication = parse_indication, json_encode = json_encode, json_decode = json_decode,
        NULL = NULL, new_endpoint = new_endpoint,
        set_clock = function(fn) clock = fn end,
        set_endpoint = function(e) endpoint = e end,
    }
end

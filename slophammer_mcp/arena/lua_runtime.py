"""Sandboxed Lua 5.4 runtime (via lupa.lua54) with 50,000 VM instruction budget per hook.

Used symmetrically for:
  - Defender AI Commander playbooks (100% compatible with UE5 LUA_API.md, including
    codex-rook.lua, meridian-gen0.lua, and apex-gen2.lua unmodified)
  - Attacker AI Operative playbooks (OPERATIVE_LUA_API.md)
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Callable

import lupa.lua54 as lua54

DEFAULT_INSTRUCTION_LIMIT = 50_000


def py_to_lua(rt: lua54.LuaRuntime, val: Any) -> Any:
    """Recursively convert Python dict/list primitives into native Lua 5.4 tables (1-indexed lists)."""
    if val is None or isinstance(val, (bool, int, float, str)):
        return val
    if isinstance(val, dict):
        tbl = rt.table()
        for k, v in val.items():
            tbl[k] = py_to_lua(rt, v)
        return tbl
    if isinstance(val, (list, tuple)):
        # rt.table_from(list) creates 1-indexed Lua array table
        return rt.table_from([py_to_lua(rt, item) for item in val])
    return val


def lua_to_py(val: Any, _depth: int = 0, _seen: set[int] | None = None) -> Any:
    """Convert a Lua table returned from script calls into Python list or dict (cycle & depth safe)."""
    if val is None or isinstance(val, (bool, int, float, str)):
        return val
    if _depth >= 12:
        return None
    if lua54.lua_type(val) == "table":
        seen = _seen if _seen is not None else set()
        oid = id(val)
        if oid in seen:
            return None
        seen.add(oid)
        try:
            keys = list(val.keys())
            if not keys:
                return []
            if all(isinstance(k, int) for k in keys):
                skeys = sorted(keys)
                if skeys == list(range(1, len(skeys) + 1)):
                    return [lua_to_py(val[k], _depth + 1, seen) for k in skeys]
            return {str(k): lua_to_py(val[k], _depth + 1, seen) for k in keys}
        finally:
            seen.discard(oid)
    return val


_SANDBOX_BOOTSTRAP = r"""
local _debug = debug
local _load = load
local _pcall = pcall
local _xpcall = xpcall
local _type = type
local _tostring = tostring
local _error = error
local _srep = string.rep

local function copy_table(src)
  local dst = {}
  for k, v in pairs(src) do dst[k] = v end
  return dst
end

return {
  make_env = function(cmd_tbl)
    local budget_tripped = false
    local function safe_pcall(fn, ...)
      if budget_tripped then _error("INSTRUCTION_BUDGET_EXCEEDED") end
      local ok, a, b, c, d = _pcall(fn, ...)
      if budget_tripped then _error("INSTRUCTION_BUDGET_EXCEEDED") end
      return ok, a, b, c, d
    end
    local function safe_xpcall(fn, msgh, ...)
      if budget_tripped then _error("INSTRUCTION_BUDGET_EXCEEDED") end
      local ok, a, b, c, d = _xpcall(fn, msgh, ...)
      if budget_tripped then _error("INSTRUCTION_BUDGET_EXCEEDED") end
      return ok, a, b, c, d
    end
    local safe_string = copy_table(string)
    safe_string.rep = function(s, n, sep)
      if _type(n) == "number" and n > 65536 then _error("STRING_REP_LIMIT_EXCEEDED") end
      return _srep(s, n, sep)
    end
    -- Protect cmd_tbl with a read-only proxy so scripts cannot overwrite bindings across reloads
    local cmd_proxy = setmetatable({}, {
      __index = cmd_tbl,
      __newindex = function() _error("cmd table is read-only") end,
      __metatable = false,
    })
    local env = {
      _VERSION = _VERSION,
      assert = assert,
      error = _error,
      ipairs = ipairs,
      pairs = pairs,
      next = next,
      pcall = safe_pcall,
      xpcall = safe_xpcall,
      select = select,
      tonumber = tonumber,
      tostring = _tostring,
      type = _type,
      math = copy_table(math),
      string = safe_string,
      table = copy_table(table),
      utf8 = copy_table(utf8),
      rawget = rawget,
      rawset = rawset,
      rawequal = rawequal,
      rawlen = rawlen,
      cmd = cmd_proxy,
    }
    env._G = env
    local state = {
      env = env,
      set_tripped = function(v) budget_tripped = v end,
      is_tripped = function() return budget_tripped end,
    }
    return state
  end,

  compile_and_exec = function(src, state, limit)
    local fn, err = _load(src, "playbook.lua", "t", state.env)
    if not fn then
      return false, "COMPILE_ERROR: " .. _tostring(err), 0
    end
    local count = 0
    state.set_tripped(false)
    _debug.sethook(function()
      count = count + 50
      if count > limit then
        state.set_tripped(true)
        _error("INSTRUCTION_BUDGET_EXCEEDED>" .. _tostring(limit))
      end
    end, "", 50)
    local ok, res = _pcall(fn)
    _debug.sethook()
    if state.is_tripped() or not ok then
      return false, _tostring(res), count
    end
    return true, nil, count
  end,

  call_hook = function(state, hook_name, limit, arg1, arg2)
    local fn = state.env[hook_name]
    if _type(fn) ~= "function" then
      return true, nil, 0, false
    end
    local count = 0
    state.set_tripped(false)
    _debug.sethook(function()
      count = count + 50
      if count > limit then
        state.set_tripped(true)
        _error("INSTRUCTION_BUDGET_EXCEEDED>" .. _tostring(limit))
      end
    end, "", 50)
    local ok, res
    if arg2 ~= nil then
      ok, res = _pcall(fn, arg1, arg2)
    else
      ok, res = _pcall(fn, arg1)
    end
    _debug.sethook()
    if state.is_tripped() or not ok then
      return false, _tostring(res), count, true
    end
    return true, nil, count, true
  end,

  has_hook = function(state, hook_name)
    return _type(state.env[hook_name]) == "function"
  end,

  make_readonly_list = function(tbl)
    return setmetatable({}, {
      __index = tbl,
      __newindex = function() _error("static context table is read-only") end,
      __len = function() return #tbl end,
      __pairs = function() return pairs(tbl) end,
      __ipairs = function() return ipairs(tbl) end,
      __metatable = false,
    })
  end,
}
"""


@dataclass
class HookStats:
    calls: int = 0
    errors: int = 0
    peak_instructions: int = 0
    last_error: str = ""


class SandboxedLuaVM:
    """Isolated Lua 5.4 VM with 50k instruction cap and strict stdlib whitelist."""

    def __init__(
        self,
        cmd_bindings: dict[str, Callable[..., Any]],
        instruction_limit: int = DEFAULT_INSTRUCTION_LIMIT,
        default_noop_missing: bool = True,
    ) -> None:
        self.instruction_limit = instruction_limit
        self.rt = lua54.LuaRuntime(unpack_returned_tuples=True)
        self._bridge = self.rt.execute(_SANDBOX_BOOTSTRAP)
        self.cmd_tbl = self.rt.table()
        for name, fn in cmd_bindings.items():
            self.cmd_tbl[name] = fn
        if default_noop_missing:
            # Graceful fallback for any optional/future cmd.* stubs
            mt_setter = self.rt.eval("function(t, fallback) setmetatable(t, { __index = function() return fallback end }) end")
            mt_setter(self.cmd_tbl, lambda *args: (False, "unimplemented"))

        self.env = self._bridge.make_env(self.cmd_tbl)
        self._static_lua_cache: dict[str, Any] = {}
        self.script_sha256: str = ""
        self.loaded: bool = False
        self.compile_error: str = ""
        self.stats: dict[str, HookStats] = {
            "load": HookStats(),
            "on_match_start": HookStats(),
            "on_round_start": HookStats(),
            "on_reload": HookStats(),
            "on_tick": HookStats(),
            "on_event": HookStats(),
        }

    def load_script(self, script: str) -> tuple[bool, str]:
        self.script_sha256 = hashlib.sha256(script.encode("utf-8")).hexdigest()
        # Fresh env on reload/load while keeping same cmd bindings
        new_env = self._bridge.make_env(self.cmd_tbl)
        ok, err, ins = self._bridge.compile_and_exec(script, new_env, self.instruction_limit * 2)
        st = self.stats["load"]
        st.calls += 1
        st.peak_instructions = max(st.peak_instructions, int(ins or 0))
        if not ok:
            st.errors += 1
            st.last_error = str(err)
            self.compile_error = str(err)
            return False, str(err)
        self.env = new_env
        self.loaded = True
        self.compile_error = ""
        return True, ""

    def set_static_ctx_fields(self, static_fields: dict[str, Any]) -> None:
        """Pre-convert large immutable tables (zones, cover_nodes) to read-only Lua tables once per round."""
        self._static_lua_cache = {
            k: self._bridge.make_readonly_list(py_to_lua(self.rt, v))
            for k, v in static_fields.items()
        }

    def call_hook(self, hook_name: str, ctx_dict: dict[str, Any], ev_dict: dict[str, Any] | None = None) -> tuple[bool, str]:
        if not self.loaded:
            return True, ""
        lua_ctx = py_to_lua(self.rt, ctx_dict)
        for k, v in self._static_lua_cache.items():
            lua_ctx[k] = v
        lua_ev = py_to_lua(self.rt, ev_dict) if ev_dict is not None else None
        ok, err, ins, existed = self._bridge.call_hook(self.env, hook_name, self.instruction_limit, lua_ctx, lua_ev)
        if existed:
            st = self.stats.setdefault(hook_name, HookStats())
            st.calls += 1
            st.peak_instructions = max(st.peak_instructions, max(1, int(ins or 0)))
            if not ok:
                st.errors += 1
                st.last_error = str(err)
                return False, str(err)
        return True, ""

    def has_hook(self, hook_name: str) -> bool:
        if not self.loaded:
            return False
        return bool(self._bridge.has_hook(self.env, hook_name))

    def stats_dict(self) -> dict[str, Any]:
        return {
            k: {
                "calls": v.calls,
                "errors": v.errors,
                "peak_instructions": v.peak_instructions,
                "last_error": v.last_error,
            }
            for k, v in self.stats.items()
            if not (k == "on_round_start" and v.calls == 0)
        }

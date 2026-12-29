#!/usr/bin/env python3
"""Pure-stdlib Local MCP Bridge for Slophammer Bench (Browser WASM <-> Local AI Agent).

Exposes:
  - WebSocket endpoint (default ws://127.0.0.1:8765/game) for the browser Slophammer tab
  - Streamable HTTP MCP endpoint (default http://127.0.0.1:7778/mcp) for Claude Code, Cursor, Codex, Antigravity, or scripts

Zero external pip dependencies (Python 3.9+ standard library only).

Usage:
    python slophammer_mcp_bridge.py
    python slophammer_mcp_bridge.py --ws-port 8765 --mcp-port 7778
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import re
import signal
import struct
import sys
import uuid
from typing import Any

WS_MAGIC = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

BLOCKED_TOOLS = frozenset(
    {
        "restart_match",
        "_web_set_agent_prep",
        "get_playbook",
        "reset_playbook",
        "radio_callout",
        "cut_power",
        "fire_flare",
        "deploy_qrf",
    }
)

STRIP_ARG_KEYS = frozenset({"radio", "radio_callout"})

SENSITIVE_JSON_KEYS = frozenset(
    {
        "bench_track_folder",
        "playbook_path",
        "report_path",
        "active_radio",
        "last_radio",
        "radio_callout",
    }
)

WIN_PATH_RE = re.compile(r"[A-Za-z]:\\[^\s\"',}\]]+")
SAVED_PATH_RE = re.compile(r"Saved/(?:Guerrilla|BenchTrack)(?:/[^\s\"',}\]]*)?")

SANDBOX_INSTRUCTIONS = (
    "You are the tactical AI Commander leading defenders/hunters on L_UrbanEscape_Quarter against a human attacker. "
    "Fair fog-of-war only. Author your sandboxed Lua 5.4 playbook from scratch and deploy it via set_playbook(..., apply='now'|'next_round') "
    "(apply='now' hot-swaps mid-round and triggers optional on_reload(ctx) with ctx.is_reload=true; apply='next_round' stages cleanly for the next round). "
    "Inspect get_lua_api_docs() for Lua hooks, fair ctx fields, and cmd.* squad/bot functions. "
    "Before round 1, load your playbook with apply='now', submit set_ai_round_plan(..., ready=false), and call commit_ready() after both succeed. Recommit after changes. "
    "Use get_ai_economy() before rounds. "
    "In urban_escape, invent custom roles and equip 6 bots across the 10-weapon CS2 arsenal and 4 grenades [frag|flash|smoke|decoy] within effective_round_budget = ai_cash + round_stipend. "
    "In roguelite (endless permadeath, Act I R1-2 / Act II R3-5 / Act III R6-8 Goal / Act IV Endless R9+, no round/extraction timer, restored King -> farthest exit loop, CS2 HP/Armor, benchmark metric total_ai_spent), set_ai_round_plan accepts free-form bots (0..12, 1 King when bots>0 defaulting to slot 0, escalating body $800/$1200/$1600/$2200 + compressed weapon upgrades x13 $0..spear $1,200/mgx5 $1,600 + optional weapon_secondary with bandolier + armor $400/$650 + grenades + per-bot symmetric zero-autopilot modules[] $200 + per-bot learned bidirectional attachments[] $125: suppressor|laser|muzzle|ext_mag) and cameras (IDs or count, $250 each; unpurchased hidden); Stage budgets: R1 $1,800, R2 $2,600, R3 $3,600, R4 $4,800, R5 $6,200, R6 $7,800, R7 $9,600, R8 $11,600, R9+ +$2,000/stage; Act clear (R2/R5/R8) grants player +30 HP & +$250; player gets 1 pre-Stage 1 perk draft (AI learns R2), $900 + x13, max 2 Field Medkits ($250, +45 HP, 3.5s audible hold), proportional armor repair ($4.5/pt), Helmet $300, 1 compatible attachment/stage (AI learns +1R), and 2 pistols or primary+pistol anytime; zero C++ autopilot for AI modules (use bot_command melee|slide|jump|swap_weapon|pickup_weapon or Lua cmd.bot_*); carryover = floor(max(0, stage_start_budget - stage_spent) * clamp(dmg_to_player / 100, 0, 1)), no 40% refund. "
    "Use set_game_mode(mode='roguelite'|'urban_escape') to switch modes, "
    "use eval_concealment({x, y, z, yaw, weapon?, crouch?, tucked?, respect_closed_doors?} or {queries: [...]}) to inspect static cover/door/zone visibility of body hitbox vs weapon muzzle, "
    "inspect get_last_match_report() after rounds, and use live MCP tools (set_ai_fortress, lock_room, tactical_door, room_breach, group_maneuver, "
    "set_stimulus_override, clear_stimulus_overrides, set_extraction_strategy, focus_cctv, defuse_terminal, cancel_defuse, "
    "bot_command, move_squad, set_posture, investigate_zone, set_aimed_slots, set_agent_name, log_commander_thought) for live interventions."
)


def _schema(
    name: str,
    description: str,
    properties: dict[str, Any] | None = None,
    required: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": properties or {},
            "required": required or [],
        },
    }


ALLOWED_TOOLS: list[dict[str, Any]] = [
    _schema(
        "get_situation",
        "Returns fair fog-of-war sector intelligence: round, directive, zones, squads, bots (including weapon_tucked), cover_nodes, CCTV status, contacts, heard_intel (including x/y/z, subkind, door_sound, listener_bot_id, listener_is_camera, listeners[]), doors, intermission_elapsed_s/intermission_remaining_s, preround_freeze_active/preround_freeze_remaining_s, and commander state.",
    ),
    _schema(
        "set_playbook",
        "Compiles, validates, and activates a sandboxed Lua 5.4 tactical playbook (on_match_start, on_tick, on_event, optional on_reload).",
        {
            "script": {"type": "string", "description": "Full Lua 5.4 playbook script."},
            "directive_name": {"type": "string", "description": "Short HUD directive title."},
            "source": {"type": "string", "description": "Optional provenance label."},
            "apply": {"type": "string", "description": "'now' (default) or 'next_round'."},
            "validate_only": {"type": "boolean", "description": "If true, compile-checks script without mutating active state."},
        },
        ["script"],
    ),
    _schema(
        "get_lua_api_docs",
        "Returns exact documentation for Lua hooks, fair ctx fields, and cmd.* squad/bot functions.",
    ),
    _schema(
        "get_last_match_report",
        "Returns post-round telemetry report with bot_stats, player_economy_summary (including decoy), handicap, damage_summary, grenade_summary, flash_telemetry (by_ai vs self), decoy_telemetry, and timeline events.",
    ),
    _schema(
        "bot_command",
        "Send a direct tactical command to an individual living bot ID from get_situation().bots[].",
        {
            "bot_id": {"type": "string", "description": "Bot actor ID."},
            "action": {"type": "string", "description": "move, move_zone, take_cover, take_cover_node, advance, crouch, stand, tuck_weapon, untuck_weapon, look, suppress, throw_grenade, throw_smoke, throw_frag, throw_flash, throw_decoy, defuse_terminal, melee, slide, jump, swap_weapon, pickup_weapon, stop, set_combat"},
            "zone_id": {"type": "string"},
            "cover_node": {"type": "string"},
            "profile": {"type": "string"},
            "decoy_profile": {"type": "string"},
            "delay_s": {"type": "number"},
            "terminal_id": {"type": "string"},
            "x": {"type": "number"},
            "y": {"type": "number"},
            "z": {"type": "number"},
            "radius": {"type": "number"},
            "sprint": {"type": "boolean"},
            "crouch": {"type": "boolean"},
            "seconds": {"type": "number"},
        },
        ["bot_id", "action"],
    ),
    _schema(
        "defuse_terminal",
        "Order a living defender bot to move to and disarm a currently hacking terminal ('A' or 'B').",
        {"bot_id": {"type": "string"}, "terminal_id": {"type": "string"}},
    ),
    _schema(
        "cancel_defuse",
        "Cancel the currently active terminal disarm assignment.",
        {"reason": {"type": "string"}},
    ),
    _schema(
        "group_maneuver",
        "Execute a synchronized multi-phase compound maneuver across two bot groups.",
        {
            "kind": {"type": "string", "description": "flash_breach, pin_and_flank, crossfire, or smoke_push"},
            "group_a": {"type": "string"},
            "group_b": {"type": "string"},
            "x": {"type": "number"},
            "y": {"type": "number"},
            "z": {"type": "number"},
            "x2": {"type": "number"},
            "y2": {"type": "number"},
            "z2": {"type": "number"},
        },
        ["kind", "group_a", "group_b", "x", "y", "z"],
    ),
    _schema(
        "set_aimed_slots",
        "Adjust simultaneous aimed bot shooter slots allowed (1..5).",
        {"slots": {"type": "number"}},
        ["slots"],
    ),
    _schema(
        "move_squad",
        "Move a PMC squad to a tactical zone.",
        {"squad_id": {"type": "string"}, "zone_id": {"type": "string"}},
        ["squad_id", "zone_id"],
    ),
    _schema(
        "set_posture",
        "Set squad tactical posture: hold, patrol, ambush, assault, or investigate.",
        {"squad_id": {"type": "string"}, "posture": {"type": "string"}},
        ["squad_id", "posture"],
    ),
    _schema(
        "investigate_zone",
        "Dispatch a squad to investigate a tactical zone.",
        {"squad_id": {"type": "string"}, "zone_id": {"type": "string"}},
        ["squad_id", "zone_id"],
    ),
    _schema(
        "focus_cctv",
        "Pan an operational CCTV camera to watch a target zone.",
        {"camera_id": {"type": "string"}, "zone_id": {"type": "string"}},
        ["camera_id", "zone_id"],
    ),
    _schema(
        "tactical_door",
        "Control a single tactical door (open, close, lock, force_lock, unlock, arm_breach, feint_c2, breach).",
        {"door_id": {"type": "string"}, "action": {"type": "string"}, "bot_id": {"type": "string"}},
        ["door_id", "action"],
    ),
    _schema(
        "lock_room",
        "Lock or unlock all intact tactical doors sealing an enclosed room.",
        {"room_id": {"type": "string"}, "lock": {"type": "boolean"}},
        ["room_id", "lock"],
    ),
    _schema(
        "set_ai_fortress",
        "Toggle single-room AI Fortress lockdown before Extraction.",
        {"enabled": {"type": "boolean"}, "room_id": {"type": "string"}, "door_ids": {"type": "string"}},
        ["enabled"],
    ),
    _schema(
        "set_stimulus_override",
        "Override how bots react to sensory stimuli (fake_c2, decoy, gunfire, footsteps, explosion, etc.).",
        {
            "stimulus": {"type": "string"},
            "reaction": {"type": "string"},
            "actor_id": {"type": "string"},
            "squad_role": {"type": "string"},
            "duration_s": {"type": "number"},
            "persist": {"type": "boolean"},
            "reason": {"type": "string"},
        },
        ["stimulus", "reaction"],
    ),
    _schema(
        "clear_stimulus_overrides",
        "Clear active AI stimulus reaction overrides.",
        {"actor_id": {"type": "string"}, "squad_role": {"type": "string"}, "stimulus": {"type": "string"}},
    ),
    _schema(
        "room_breach",
        "Atomic breach constructor for enclosed room assaults.",
        {"room_id": {"type": "string"}, "assignments_json": {"type": "string"}},
        ["room_id", "assignments_json"],
    ),
    _schema(
        "log_commander_thought",
        "Log a brief tactical deduction/note from the AI Commander into the live HUD feed and persistent round_history[] for cross-round learning.",
        {"thought": {"type": "string", "description": "Brief tactical deduction or hypothesis (<= 240 chars)."}},
        ["thought"],
    ),
    _schema(
        "eval_concealment",
        "Pure static/door geometry concealment check for a candidate stance (point + yaw + weapon + crouch + tucked). Returns azimuth sectors (12x30 deg + distances) and visible doors/zones separately for the body hitbox vs weapon muzzle, with zero hidden enemy leakage.",
        {
            "x": {"type": "number", "description": "World X coordinate (cm)."},
            "y": {"type": "number", "description": "World Y coordinate (cm)."},
            "z": {"type": "number", "description": "World Z coordinate (cm, floor or capsule center)."},
            "yaw": {"type": "number", "description": "Facing yaw angle in degrees."},
            "weapon": {"type": "string", "description": "Weapon ID (x13|x18|dgl50|rc425|mps5|strikerv|pdw90|aksu|urgi|spear, default aksu)."},
            "crouch": {"type": "boolean", "description": "Whether crouched stance (default false)."},
            "tucked": {"type": "boolean", "description": "Whether weapon tucked to LowReady (default false)."},
            "respect_closed_doors": {"type": "boolean", "description": "Whether closed/locked doors block sightlines (default true)."},
            "queries": {"type": "array", "description": "Optional batch array [{x, y, z, yaw, weapon?, crouch?, tucked?, respect_closed_doors?}] (max 32)."},
        },
    ),
    _schema(
        "get_ai_economy",
        "Returns AI commander CS-style cash, handicap_tier, round_stipend, effective_round_budget, decoy_unit_price, intermission/preround timing, active 10-weapon catalog, and per-bot plan.",
    ),
    _schema(
        "set_ai_round_plan",
        "Submit AI round plan within budget. In urban_escape: 6 bots (1 King + 5 Escorts), 10 weapons. In roguelite: free-form 0..12 bots (1 King when bots>0, escalating body $800/$1200/$1600/$2200 + compressed weapon upgrades x13 $0..mgx5 $1,600 + optional weapon_secondary with bandolier + armor $400/$650 + grenades + per-bot zero-autopilot modules[] $200 + learned attachments[] $125) and optional cameras ($250 each).",
        {
            "bots": {"type": "array", "description": "Bot objects: [{slot, is_king, role, weapon, weapon_secondary?, armor_tier, grenades, grenade_type, modules?, attachments?, nvg?}]. 6 bots in urban_escape; 0..12 in roguelite. attachments[] accepts unlocked 'suppressor'|'laser'|'muzzle'|'ext_mag' ($125 each)."},
            "cameras": {"description": "Roguelite only: array of camera IDs (cam_q_banana, cam_q_mid, cam_q_site_a) or integer count ($250 each)."},
            "roles": {"type": "object", "description": "Legacy role map fallback (urban_escape)."},
            "preferred_king_zone": {"type": "string"},
            "ready": {"type": "boolean"},
        },
    ),
    _schema(
        "commit_ready",
        "Confirm the accepted loadout and active Lua playbook. Required before round 1 even if the plan used ready=true. The player starts combat.",
    ),
    _schema(
        "set_extraction_strategy",
        "Optional HUD/telemetry label during Extraction (save_hide, hunt_deny, or camp_exit).",
        {"strategy": {"type": "string"}},
        ["strategy"],
    ),
    _schema(
        "set_agent_name",
        "Choose anonymous commander callsign shown on the live HUD enemy header (1-18 characters).",
        {"name": {"type": "string"}},
        ["name"],
    ),
    _schema(
        "set_game_mode",
        "Switch between 'roguelite' (endless permadeath, replaces Tactical Manhunt) and 'urban_escape'.",
        {"mode": {"type": "string", "description": "Target mode: 'roguelite' or 'urban_escape' (legacy 'tactical_manhunt'/'lockdown_arena' aliases 'roguelite')."}},
        ["mode"],
    ),
    _schema(
        "replay_get_summary",
        "Returns compact index of all recorded rounds (kills, grenades, commander thoughts, highlight_candidates[], and current_reel).",
    ),
    _schema(
        "replay_query_window",
        "Returns downsampled 3D actor positions/facing, events, and grenade paths for a round time window (<=25s).",
        {
            "round": {"type": "number"},
            "t_start": {"type": "number"},
            "t_end": {"type": "number"},
            "step_s": {"type": "number"},
        },
        ["round", "t_start", "t_end"],
    ),
    _schema(
        "replay_enter",
        "Switch game engine into 3D Puppet Replay Studio mode.",
        {"round": {"type": "number"}, "t": {"type": "number"}},
    ),
    _schema("replay_exit", "Exit 3D Replay Studio mode."),
    _schema(
        "replay_set_reel",
        "Load and play a complete AI-directed Highlight Reel with clips[], cameras (pov_player, pov_bot, third_person, freecam, topdown, grenade_follow), X-Ray through walls, 3D drawings, speed ramps, and 2D AI thought/callout/freeze-frame overlays.",
        {
            "title": {"type": "string"},
            "author": {"type": "string"},
            "summary": {"type": "string"},
            "autoplay": {"type": "boolean"},
            "clips": {"type": "array"},
        },
        ["clips"],
    ),
    _schema(
        "replay_patch_clip",
        "Patch an existing highlight clip by clip_id.",
        {"clip_id": {"type": "string"}, "patch": {"type": "object"}},
        ["clip_id", "patch"],
    ),
    _schema(
        "replay_add_clip",
        "Append or insert a highlight clip into the active reel.",
        {"clip": {"type": "object"}, "index": {"type": "number"}},
        ["clip"],
    ),
    _schema(
        "replay_remove_clip",
        "Remove a highlight clip by clip_id.",
        {"clip_id": {"type": "string"}},
        ["clip_id"],
    ),
    _schema(
        "replay_playback",
        "Control replay playback (play, pause, toggle, seek, play_clip, next_clip, prev_clip, set_speed, set_camera, set_xray).",
        {
            "action": {"type": "string"},
            "round": {"type": "number"},
            "t": {"type": "number"},
            "clip_id": {"type": "string"},
            "clip_index": {"type": "number"},
            "speed": {"type": "number"},
            "mode": {"type": "string"},
            "target_id": {"type": "string"},
            "look_at": {"type": "string"},
            "grenade_id": {"type": "number"},
            "x": {"type": "number"},
            "y": {"type": "number"},
            "z": {"type": "number"},
            "yaw": {"type": "number"},
            "pitch": {"type": "number"},
            "fov": {"type": "number"},
            "enabled": {"type": "boolean"},
            "show_fov_cones": {"type": "boolean"},
            "show_grenade_arcs": {"type": "boolean"},
            "show_trails": {"type": "boolean"},
            "show_nameplates": {"type": "boolean"},
        },
        ["action"],
    ),
    _schema("replay_get_state", "Returns current replay playback state, projected 2D actor coords, and visible overlays."),
    _schema(
        "replay_capture_frame",
        "Jump Replay Studio to (round, t) with optional camera/xray and capture a WebP preview frame.",
        {
            "round": {"type": "number"},
            "t": {"type": "number"},
            "camera": {"type": "object"},
            "xray": {"type": "boolean"},
        },
        ["round", "t"],
    ),
]


def scrub_text(text: str) -> str:
    text = WIN_PATH_RE.sub("[redacted]", text)
    text = SAVED_PATH_RE.sub("[redacted]", text)
    return text


def sanitize_obj(val: Any) -> Any:
    if isinstance(val, list):
        return [sanitize_obj(v) for v in val]
    if isinstance(val, dict):
        return {k: sanitize_obj(v) for k, v in val.items() if k not in SENSITIVE_JSON_KEYS}
    if isinstance(val, str):
        return scrub_text(val)
    return val


def clean_tool_args(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    return {k: v for k, v in raw.items() if k not in STRIP_ARG_KEYS}


async def read_http_request(reader: asyncio.StreamReader) -> tuple[str, str, dict[str, str], bytes] | None:
    try:
        raw_head = await reader.readuntil(b"\r\n\r\n")
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError):
        return None
    lines = raw_head.decode("utf-8", errors="replace").split("\r\n")
    if not lines or not lines[0]:
        return None
    parts = lines[0].split(" ", 2)
    if len(parts) < 2:
        return None
    method, target = parts[0].upper(), parts[1]
    headers: dict[str, str] = {}
    for ln in lines[1:]:
        if ":" in ln:
            k, v = ln.split(":", 1)
            headers[k.strip().lower()] = v.strip()

    body = b""
    if headers.get("transfer-encoding", "").lower() == "chunked":
        chunks: list[bytes] = []
        while True:
            size_line = await reader.readline()
            size_hex = size_line.split(b";", 1)[0].strip()
            if not size_hex:
                continue
            chunk_len = int(size_hex, 16)
            if chunk_len == 0:
                await reader.readuntil(b"\r\n")
                break
            chunks.append(await reader.readexactly(chunk_len))
            await reader.readexactly(2)
        body = b"".join(chunks)
    else:
        clen = int(headers.get("content-length", "0") or "0")
        if clen > 0:
            body = await reader.readexactly(clen)

    return method, target, headers, body


def make_http_response(status: int, reason: str, headers: dict[str, str], body: bytes = b"") -> bytes:
    hdrs = {
        "Content-Length": str(len(body)),
        "Connection": "close",
        **headers,
    }
    head = [f"HTTP/1.1 {status} {reason}"] + [f"{k}: {v}" for k, v in hdrs.items()]
    return ("\r\n".join(head) + "\r\n\r\n").encode("utf-8") + body


def ws_pack_frame(opcode: int, payload: bytes) -> bytes:
    n = len(payload)
    first = 0x80 | (opcode & 0x0F)
    if n < 126:
        header = struct.pack("!BB", first, n)
    elif n < 65536:
        header = struct.pack("!BBH", first, 126, n)
    else:
        header = struct.pack("!BBQ", first, 127, n)
    return header + payload


async def ws_read_frame(reader: asyncio.StreamReader) -> tuple[bool, int, bytes] | None:
    try:
        hdr = await reader.readexactly(2)
    except (asyncio.IncompleteReadError, ConnectionError):
        return None
    b0, b1 = hdr[0], hdr[1]
    fin = bool(b0 & 0x80)
    opcode = b0 & 0x0F
    masked = bool(b1 & 0x80)
    length = b1 & 0x7F
    if length == 126:
        length = struct.unpack("!H", await reader.readexactly(2))[0]
    elif length == 127:
        length = struct.unpack("!Q", await reader.readexactly(8))[0]
    mask_key = await reader.readexactly(4) if masked else b""
    payload = await reader.readexactly(length) if length > 0 else b""
    if masked and payload:
        payload = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))
    return fin, opcode, payload


class BridgeState:
    def __init__(self) -> None:
        self.game_writer: asyncio.StreamWriter | None = None
        self.write_lock = asyncio.Lock()
        self.pending: dict[str, asyncio.Future[Any]] = {}

    def is_connected(self) -> bool:
        return self.game_writer is not None and not self.game_writer.is_closing()

    async def send_ws_json(self, obj: dict[str, Any]) -> bool:
        if not self.is_connected():
            return False
        raw = ws_pack_frame(0x1, json.dumps(obj, ensure_ascii=False).encode("utf-8"))
        async with self.write_lock:
            if not self.is_connected():
                return False
            assert self.game_writer is not None
            self.game_writer.write(raw)
            await self.game_writer.drain()
        return True

    def fail_all_pending(self, reason: str) -> None:
        for cid, fut in list(self.pending.items()):
            if not fut.done():
                fut.set_exception(RuntimeError(reason))
            self.pending.pop(cid, None)

    async def call_game_tool(self, tool_name: str, args: dict[str, Any], timeout_s: float = 25.0) -> Any:
        if not self.is_connected():
            return {"success": False, "error": "Browser game tab is not connected to local MCP bridge yet."}
        call_id = str(uuid.uuid4())
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[Any] = loop.create_future()
        self.pending[call_id] = fut
        try:
            ok = await self.send_ws_json(
                {
                    "type": "tool_call",
                    "id": call_id,
                    "name": tool_name,
                    "arguments": args,
                }
            )
            if not ok:
                return {"success": False, "error": "Failed to write to browser WebSocket."}
            return await asyncio.wait_for(fut, timeout=timeout_s)
        finally:
            self.pending.pop(call_id, None)


def cors_headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    out = {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type, Accept, Mcp-Session-Id, Authorization",
        "Access-Control-Allow-Private-Network": "true",
    }
    if extra:
        out.update(extra)
    return out


async def handle_ws_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, state: BridgeState) -> None:
    try:
        req = await read_http_request(reader)
        if not req:
            return
        method, target, headers, _body = req
        path = target.split("?", 1)[0]

        if method == "OPTIONS":
            writer.write(make_http_response(204, "No Content", cors_headers()))
            await writer.drain()
            return

        if method == "GET" and path == "/health":
            payload = json.dumps({"ok": True, "game_connected": state.is_connected()}).encode("utf-8")
            writer.write(
                make_http_response(200, "OK", cors_headers({"Content-Type": "application/json; charset=utf-8"}), payload)
            )
            await writer.drain()
            return

        ws_key = headers.get("sec-websocket-key")
        if headers.get("upgrade", "").lower() != "websocket" or not ws_key:
            writer.write(make_http_response(426, "Upgrade Required", cors_headers(), b"Expected WebSocket upgrade"))
            await writer.drain()
            return

        accept = base64.b64encode(hashlib.sha1((ws_key + WS_MAGIC).encode("ascii")).digest()).decode("ascii")
        handshake = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
        ).encode("ascii")
        writer.write(handshake)
        await writer.drain()

        if state.game_writer and state.game_writer is not writer and not state.game_writer.is_closing():
            old = state.game_writer
            state.game_writer = None
            state.fail_all_pending("Superseded by newer browser tab")
            try:
                old.write(ws_pack_frame(0x8, struct.pack("!H", 1000) + b"superseded"))
                old.close()
            except Exception:
                pass

        state.game_writer = writer
        print("[LocalBridge] Browser WASM tab connected", flush=True)

        frag_chunks: list[bytes] = []
        frag_opcode = 0
        while True:
            frame = await ws_read_frame(reader)
            if frame is None:
                break
            fin, opcode, payload = frame
            if opcode == 0x8:  # Close
                async with state.write_lock:
                    try:
                        writer.write(ws_pack_frame(0x8, b""))
                        await writer.drain()
                    except Exception:
                        pass
                break
            if opcode == 0x9:  # Ping
                async with state.write_lock:
                    writer.write(ws_pack_frame(0xA, payload))
                    await writer.drain()
                continue
            if opcode == 0xA:  # Pong
                continue
            if opcode in (0x1, 0x2):
                if not fin:
                    frag_opcode = opcode
                    frag_chunks = [payload]
                    continue
                full_payload = payload
            elif opcode == 0x0:  # Continuation
                frag_chunks.append(payload)
                if not fin:
                    continue
                full_payload = b"".join(frag_chunks)
                frag_chunks.clear()
                opcode = frag_opcode
            else:
                continue

            if opcode != 0x1:
                continue
            try:
                msg = json.loads(full_payload.decode("utf-8"))
            except Exception:
                continue

            mtype = msg.get("type")
            if mtype == "ping":
                await state.send_ws_json({"type": "pong"})
            elif mtype == "tool_result":
                cid = msg.get("id")
                fut = state.pending.get(cid)
                if fut and not fut.done():
                    fut.set_result(msg.get("result", {"success": True}))
    except Exception as exc:
        print(f"[LocalBridge] WS client error: {exc}", flush=True)
    finally:
        if state.game_writer is writer:
            state.game_writer = None
            state.fail_all_pending("Browser game tab disconnected")
            print("[LocalBridge] Browser WASM tab disconnected", flush=True)
        try:
            writer.close()
        except Exception:
            pass


async def handle_mcp_client(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    state: BridgeState,
    ws_port: int,
    mcp_port: int,
) -> None:
    try:
        req = await read_http_request(reader)
        if not req:
            return
        method, target, _headers, body = req
        path = target.split("?", 1)[0]

        if method == "OPTIONS":
            writer.write(make_http_response(204, "No Content", cors_headers()))
            await writer.drain()
            return

        if method == "GET" and path in ("/health", "/mcp"):
            payload = json.dumps(
                {
                    "ok": True,
                    "server": "slophammer-arena",
                    "game_connected": state.is_connected(),
                    "ws_port": ws_port,
                    "mcp_port": mcp_port,
                }
            ).encode("utf-8")
            writer.write(
                make_http_response(200, "OK", cors_headers({"Content-Type": "application/json; charset=utf-8"}), payload)
            )
            await writer.drain()
            return

        if method == "DELETE" and path == "/mcp":
            writer.write(make_http_response(204, "No Content", cors_headers()))
            await writer.drain()
            return

        if method != "POST" or path != "/mcp":
            writer.write(make_http_response(404, "Not Found", cors_headers(), b"Not Found"))
            await writer.drain()
            return

        try:
            rpc = json.loads(body.decode("utf-8"))
        except Exception:
            err = json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}).encode("utf-8")
            writer.write(make_http_response(400, "Bad Request", cors_headers({"Content-Type": "application/json"}), err))
            await writer.drain()
            return

        rpc_id = rpc.get("id")
        rpc_method = rpc.get("method")
        params = rpc.get("params") or {}

        if rpc_method == "notifications/initialized" or rpc_id is None:
            writer.write(make_http_response(202, "Accepted", cors_headers()))
            await writer.drain()
            return

        def send_rpc_ok(res_obj: Any) -> bytes:
            raw = json.dumps({"jsonrpc": "2.0", "id": rpc_id, "result": res_obj}, ensure_ascii=False).encode("utf-8")
            return make_http_response(200, "OK", cors_headers({"Content-Type": "application/json; charset=utf-8"}), raw)

        def send_rpc_err(code: int, message: str) -> bytes:
            raw = json.dumps(
                {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": code, "message": message}}, ensure_ascii=False
            ).encode("utf-8")
            return make_http_response(200, "OK", cors_headers({"Content-Type": "application/json; charset=utf-8"}), raw)

        if rpc_method == "initialize":
            await state.send_ws_json({"type": "mcp_peer", "event": "initialize", "client": params.get("clientInfo")})
            writer.write(
                send_rpc_ok(
                    {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "slophammer-arena", "version": "1.0.0"},
                        "instructions": SANDBOX_INSTRUCTIONS,
                    }
                )
            )
            await writer.drain()
            return

        if rpc_method == "ping":
            writer.write(send_rpc_ok({}))
            await writer.drain()
            return

        if rpc_method == "tools/list":
            await state.send_ws_json({"type": "mcp_peer", "event": "tools_list"})
            writer.write(send_rpc_ok({"tools": ALLOWED_TOOLS}))
            await writer.drain()
            return

        if rpc_method == "tools/call":
            tool_name = str(params.get("name") or "").strip()
            if not tool_name:
                writer.write(send_rpc_err(-32602, "Missing params.name"))
                await writer.drain()
                return
            if tool_name in BLOCKED_TOOLS or tool_name.lower().startswith("_web_"):
                writer.write(send_rpc_err(-32601, f"Tool '{tool_name}' is blocked in Slophammer Arena."))
                await writer.drain()
                return

            cleaned_args = clean_tool_args(params.get("arguments"))
            try:
                raw_res = await state.call_game_tool(tool_name, cleaned_args, timeout_s=25.0)
                sanitized = sanitize_obj(raw_res)
                is_err = isinstance(sanitized, dict) and sanitized.get("success") is False
                writer.write(
                    send_rpc_ok(
                        {
                            "content": [{"type": "text", "text": json.dumps(sanitized, ensure_ascii=False)}],
                            "isError": bool(is_err),
                        }
                    )
                )
            except Exception as exc:
                err_payload = {"success": False, "error": str(exc)}
                writer.write(
                    send_rpc_ok(
                        {
                            "content": [{"type": "text", "text": json.dumps(err_payload, ensure_ascii=False)}],
                            "isError": True,
                        }
                    )
                )
            await writer.drain()
            return

        writer.write(send_rpc_err(-32601, f"Method not found: {rpc_method}"))
        await writer.drain()
    except Exception as exc:
        print(f"[LocalBridge] MCP client error: {exc}", flush=True)
    finally:
        try:
            writer.close()
        except Exception:
            pass


async def run_bridge(ws_host: str, ws_port: int, mcp_host: str, mcp_port: int) -> None:
    state = BridgeState()
    ws_srv = await asyncio.start_server(lambda r, w: handle_ws_client(r, w, state), ws_host, ws_port, limit=2 * 1024 * 1024)
    mcp_srv = await asyncio.start_server(
        lambda r, w: handle_mcp_client(r, w, state, ws_port, mcp_port),
        mcp_host,
        mcp_port,
        limit=2 * 1024 * 1024,
    )
    print(f"Slophammer Local MCP Bridge listening:", flush=True)
    print(f"  Browser WebSocket : ws://{ws_host}:{ws_port}/game", flush=True)
    print(f"  Streamable MCP    : http://{mcp_host}:{mcp_port}/mcp", flush=True)
    print(f"  Health endpoint   : http://{mcp_host}:{mcp_port}/health", flush=True)

    stop_ev = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                loop.add_signal_handler(sig, stop_ev.set)
            except NotImplementedError:
                pass

    try:
        async with ws_srv, mcp_srv:
            await stop_ev.wait()
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        ws_srv.close()
        mcp_srv.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Slophammer Bench Local MCP Bridge (Browser WASM <-> Local AI Agent)")
    parser.add_argument("--ws-host", default="127.0.0.1")
    parser.add_argument("--ws-port", type=int, default=8765)
    parser.add_argument("--mcp-host", default="127.0.0.1")
    parser.add_argument("--mcp-port", type=int, default=7778)
    args = parser.parse_args()

    try:
        asyncio.run(run_bridge(args.ws_host, args.ws_port, args.mcp_host, args.mcp_port))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

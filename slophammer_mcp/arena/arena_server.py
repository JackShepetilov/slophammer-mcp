"""Two-Sided AI vs AI Local Arena Server (MCP + 1-Prompt REST + Live GOTV Dashboard).

Lets any user pit two AI agents against each other locally (or 1 agent vs a built-in
champion preset) in Slophammer Bench Urban Escape (3D collision geometry + Lua 5.4
sandbox), with optional Halftime Side Swap, pre-match configurable adaptation timers,
clean Draw resolution, live Top-Down / 3D GOTV replays in the browser, and native
UE5 .slopreplay export playable on https://slophammergame.com/play.

Zero external dependencies beyond `lupa` (Python 3.10+ stdlib HTTP server).
Strict slot/role isolation: Agent A and Agent B receive separate capability tokens and
can NEVER inspect each other's Lua scripts, buy plans, or internal logs (including
across halftime side swaps).

Usage:
    python -m Scripts.ArenaSim.arena_server --port 8787 --hp 220 --swap-sides --rounds-per-half 4 --open
"""
from __future__ import annotations

import argparse
import html
import json
import os
import secrets
import threading
import time
import urllib.parse
import webbrowser
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .balance_manifest import ECONOMY, WEAPONS, normalize_weapon_id
from .geometry import MapGeometry, resolve_arena_dir
from .lua_runtime import SandboxedLuaVM
from .navgraph import NavGraph
from .replay_export import build_match_replay_html
from .slopreplay_export import build_slopreplay_bytes
from .world import UrbanEscapeSim

SERVER_VERSION = "1.1.0"
MCP_PROTOCOL_VERSION = "2024-11-05"
GITHUB_REPO_URL = "https://github.com/JackShepetilov/slophammer-mcp"
PLAY_SITE_URL = "https://slophammergame.com/play"

_FALLBACK_ATTACKER_LUA = """-- Auto-commit fallback playbook (used only if adaptation timer expires with no script submitted)
function on_tick(ctx)
  local p = ctx.operative
  if not p or not p.alive then return end
  if ctx.extraction and ctx.extraction.active and ctx.extraction.point then
    cmd.set_stance("walk")
    cmd.move_to(ctx.extraction.point.x, ctx.extraction.point.y, ctx.extraction.point.z)
    return
  end
  cmd.set_stance("walk")
  cmd.move_to(5000, 3500, 0)
end
"""

_FALLBACK_DEFENDER_LUA = """-- Auto-commit fallback playbook (used only if adaptation timer expires with no script submitted)
function on_tick(ctx)
  cmd.set_directive("TimeoutHold")
end
"""


def discover_presets(data_dir: Path) -> dict[str, dict[str, Path]]:
    """Discover bundled attacker and defender Lua presets."""
    out: dict[str, dict[str, Path]] = {"attacker": {}, "defender": {}}
    att_dirs = [
        data_dir / "presets" / "attackers",
        Path(__file__).resolve().parent / "playbooks_attacker",
    ]
    def_dirs = [
        data_dir / "presets" / "defenders",
        Path(__file__).resolve().parent.parent.parent / "Web" / "playbooks",
    ]
    for d in att_dirs:
        if d.is_dir():
            for p in sorted(d.glob("*.lua")):
                out["attacker"].setdefault(p.stem, p)
    for d in def_dirs:
        if d.is_dir():
            for p in sorted(d.glob("*.lua")):
                out["defender"].setdefault(p.stem, p)
    return out


def _detect_lua_hooks(script: str) -> list[str]:
    hooks = []
    for name in ("on_match_start", "on_round_start", "on_reload", "on_tick", "on_event", "on_round_end"):
        if f"function {name}" in script or f"{name} =" in script or f"{name}=" in script:
            hooks.append(name)
    return hooks


def _validate_attacker_plan(plan: dict[str, Any], budget: int) -> tuple[bool, str, dict[str, Any], int, list[str]]:
    warnings: list[str] = []
    wid_raw = str(plan.get("weapon", "x13"))
    wid = normalize_weapon_id(wid_raw)
    if wid_raw.strip().lower() not in WEAPONS and wid_raw.strip().lower() not in ("", "ag14w", "akx203", "val", "mx16a4", "sigmcx"):
        warnings.append(f"Unknown weapon '{wid_raw}' normalized to '{wid}'.")
    raw_armor = plan.get("armor_tier", plan.get("armor", 1))
    if "armor" in plan and "armor_tier" not in plan:
        warnings.append("Mapped alias 'armor' -> 'armor_tier'.")
    armor_tier = max(0, min(2, int(raw_armor)))
    if int(raw_armor) != armor_tier:
        warnings.append(f"armor_tier={raw_armor} clamped to {armor_tier} (valid 0..2).")
    norm: dict[str, Any] = {"weapon": wid, "armor_tier": armor_tier}
    cost = WEAPONS[wid].price + ECONOMY["player_armor_price"][armor_tier]
    nested_g = plan.get("grenades") if isinstance(plan.get("grenades"), dict) else {}
    nested_gd = plan.get("gadgets") if isinstance(plan.get("gadgets"), dict) else {}
    for g in ("smoke", "flash", "frag", "decoy"):
        raw_v = int(plan.get(g, nested_g.get(g, 0)))
        cnt = max(0, min(2, raw_v))
        if raw_v != cnt:
            warnings.append(f"{g}={raw_v} clamped to {cnt} (max 2 per grenade type; charged only for {cnt}).")
        norm[g] = cnt
        cost += cnt * ECONOMY["player_grenade_price"][g]
    for gd in ("c2", "fake_c2", "wedge", "silent_breach"):
        raw_v = int(plan.get(gd, nested_gd.get(gd, 0)))
        cnt = max(0, min(3, raw_v))
        if raw_v != cnt:
            warnings.append(f"{gd}={raw_v} clamped to {cnt} (max 3 per gadget type; charged only for {cnt}).")
        norm[gd] = cnt
        cost += cnt * ECONOMY["player_gadget_price"][gd]
    known_keys = {"weapon", "armor_tier", "armor", "smoke", "flash", "frag", "decoy", "c2", "fake_c2", "wedge", "silent_breach", "grenades", "gadgets"}
    unknown = [k for k in plan.keys() if k not in known_keys]
    if unknown:
        warnings.append(f"Ignored unknown plan keys: {unknown}")
    if cost > budget:
        return (
            False,
            f"Attacker loadout costs ${cost}, exceeding round budget ${budget} by ${cost - budget}.",
            norm,
            cost,
            warnings,
        )
    return True, "ok", norm, cost, warnings


def _validate_defender_plan(bots_in: list[dict[str, Any]], budget: int) -> tuple[bool, str, list[dict[str, Any]], int, list[str]]:
    warnings: list[str] = []
    if not isinstance(bots_in, list) or not (1 <= len(bots_in) <= 6):
        return False, "bots must be a list of 1 to 6 bot loadout entries.", [], 0, warnings
    default_roles = ["king", "site_b_anchor", "support", "mid_controller", "site_a_anchor", "flanker"]
    norm_bots: list[dict[str, Any]] = []
    cost = 0
    king_count = 0
    for slot in range(6):
        raw = bots_in[slot] if slot < len(bots_in) and isinstance(bots_in[slot], dict) else {}
        is_king = bool(raw.get("is_king", slot == 0))
        if is_king:
            king_count += 1
        wid = normalize_weapon_id(str(raw.get("weapon", "x13")))
        raw_atier = int(raw.get("armor_tier", raw.get("armor", 0)))
        atier = max(0, min(2, raw_atier))
        if raw_atier != atier:
            warnings.append(f"slot {slot}: armor_tier={raw_atier} clamped to {atier}.")
        raw_gcnt = int(raw.get("grenades", 0))
        gcnt = max(0, min(3, raw_gcnt))
        if raw_gcnt != gcnt:
            warnings.append(f"slot {slot}: grenades={raw_gcnt} clamped to {gcnt} (max 3).")
        gtype = str(raw.get("grenade_type", "frag" if gcnt > 0 else "")).strip().lower()
        if gcnt == 0:
            gtype = ""
        elif gtype not in ECONOMY["ai_grenade_price"]:
            warnings.append(f"slot {slot}: unknown grenade_type '{gtype}' normalized to 'frag'.")
            gtype = "frag"
        role = str(raw.get("role", default_roles[slot]))[:40]
        raw_name = str(raw.get("name") or raw.get("callsign") or raw.get("nickname") or "").strip().upper()[:14]
        cost += (
            WEAPONS[wid].price
            + ECONOMY["ai_armor_price"][atier]
            + gcnt * ECONOMY["ai_grenade_price"].get(gtype, 200)
        )
        entry: dict[str, Any] = {
            "slot": slot,
            "is_king": is_king,
            "role": role,
            "weapon": wid,
            "armor_tier": atier,
            "grenades": gcnt,
            "grenade_type": gtype,
        }
        if raw_name:
            entry["name"] = raw_name
        norm_bots.append(entry)
    if king_count != 1:
        warnings.append(f"king_count={king_count} != 1; reassigned is_king=True to slot 0.")
        for i, b in enumerate(norm_bots):
            b["is_king"] = i == 0
    if cost > budget:
        return (
            False,
            f"Defender 6-bot plan costs ${cost}, exceeding effective round budget ${budget} by ${cost - budget}.",
            norm_bots,
            cost,
            warnings,
        )
    return True, "ok", norm_bots, cost, warnings


def _trim_logs_head_tail(logs: list[str], head: int = 12, tail: int = 38) -> list[str]:
    if len(logs) <= head + tail:
        return list(logs)
    omitted = len(logs) - head - tail
    return list(logs[:head]) + [f"... ({omitted} middle log lines omitted) ..."] + list(logs[-tail:])


def _filter_report_for_role(rep: dict[str, Any], role: str) -> dict[str, Any]:
    """Strictly filter post-round telemetry so neither agent sees the opponent's internals."""
    common = {
        "round": rep["round"],
        "half": rep.get("half", 1),
        "round_in_half": rep.get("round_in_half", rep["round"]),
        "your_role_in_round": role,
        "winner": rep["winner"],
        "winner_side": "attacker" if rep["winner"] == "player" else ("defender" if rep["winner"] == "ai" else "draw"),
        "winner_slot": rep.get("winner_slot", "a" if rep["winner"] == "player" else ("b" if rep["winner"] == "ai" else "draw")),
        "reason": rep["reason"],
        "elapsed_s": rep["elapsed_s"],
        "operative_max_hp": rep["operative_max_hp"],
        "enemies_killed": rep["enemies_killed"],
        "enemies_alive": rep["enemies_alive"],
        "king_killed": rep["king_killed"],
        "dmg_to_operative": rep["dmg_to_operative"],
        "bullet_dmg_to_operative": rep["bullet_dmg_to_operative"],
        "frag_dmg_to_operative": rep["frag_dmg_to_operative"],
        "exposed_wall_s": rep["exposed_wall_s"],
        "multi_bot_exposed_share": rep["multi_bot_exposed_share"],
        "handicap_tier_next": rep["handicap_tier_next"],
    }
    if role == "attacker":
        common.update(
            {
                "operative_hp_end": rep["operative_hp_end"],
                "operative_armor_end": rep["operative_armor_end"],
                "op_zone_end": rep["op_zone_end"],
                "operative_lateral_speed_p50": rep["operative_lateral_speed_p50"],
                "operative_armor_broken_t": rep["operative_armor_broken_t"],
                "op_shots": rep["op_shots"],
                "op_hits": rep["op_hits"],
                "op_hs_rate": rep["op_hs_rate"],
                "self_frag_dmg": rep.get("self_frag_dmg", 0.0),
                "your_lua_ok": rep["attacker_lua_ok"],
                "your_lua_error": rep["attacker_lua_error"],
                "your_lua_stats": rep["attacker_lua_stats"],
                "your_lua_logs": _trim_logs_head_tail(rep.get("lua_logs_att", [])),
            }
        )
    else:
        common.update(
            {
                "round_pressure_score": rep["round_pressure_score"],
                "your_lua_ok": rep["defender_lua_ok"],
                "your_lua_error": rep["defender_lua_error"],
                "your_lua_stats": rep["defender_lua_stats"],
                "your_lua_logs": _trim_logs_head_tail(rep.get("lua_logs_def", [])),
                "bot_stats": rep["bot_stats"],
            }
        )
    return common


def _filter_report_for_slot(rep: dict[str, Any], slot_id: str) -> dict[str, Any]:
    """Filter a round report using the exact role that slot_id played during THAT round."""
    att_slot = str(rep.get("attacker_slot", "a"))
    role_in_round = "attacker" if att_slot == slot_id else "defender"
    return _filter_report_for_role(rep, role_in_round)


@dataclass
class AgentSlot:
    slot_id: str  # "a" or "b"
    token: str = ""
    callsign: str = ""
    connected: bool = False
    last_seen_ts: float = 0.0
    is_preset: bool = False
    preset_id: str = ""           # currently active preset_id for current role
    attacker_preset_id: str = ""  # preset used when this slot plays Attacker
    defender_preset_id: str = ""  # preset used when this slot plays Defender
    script: str = ""
    directive_name: str = ""
    plan: Any = None
    ready_for_round: int = 0
    ready_round_marker: int = 0
    last_committed_round: int = 0
    halftime_notice_pending: bool = False


# Keep SideSlot alias for any external callers importing it
SideSlot = AgentSlot


class ArenaRoom:
    """Thread-safe state machine for one two-sided AI vs AI Urban Escape match.

    Supports both Single-Half (default in constructor for backward compatibility) and
    Halftime Side Swap (MR3/MR4/MR6) with persistent Agent A / Agent B capability tokens,
    immutable pre-match adaptation timers, strict role isolation across halves, and clean Draw.
    """

    def __init__(
        self,
        geom: MapGeometry,
        nav: NavGraph,
        operative_max_hp: float = 220.0,
        max_rounds: int = 7,
        base_seed: int = 10000,
        attacker_preset: str = "",
        defender_preset: str = "",
        out_dir: Path | None = None,
        *,
        swap_sides: bool = False,
        rounds_per_half: int = 4,
        play_all_rounds: bool = True,
        r1_prep_s: float = 0.0,
        round_adapt_s: float = 0.0,
        halftime_prep_s: float = 0.0,
    ) -> None:
        self.geom = geom
        self.nav = nav
        self.data_dir = geom.arena_dir
        self.presets = discover_presets(self.data_dir)
        self.out_dir = out_dir
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._closed = False

        self.match_id = ""
        self.operative_max_hp = float(operative_max_hp)
        self.swap_sides = bool(swap_sides)
        self.rounds_per_half = max(1, min(12, int(rounds_per_half)))
        self.play_all_rounds = bool(play_all_rounds)
        self.max_rounds = (self.rounds_per_half * 2) if self.swap_sides else max(1, min(24, int(max_rounds)))
        self.base_seed = int(base_seed)

        # Pre-match fixed adaptation timers (0 = wait until both sides commit_ready)
        self.r1_prep_s = max(0.0, min(600.0, float(r1_prep_s)))
        self.round_adapt_s = max(0.0, min(600.0, float(round_adapt_s)))
        self.halftime_prep_s = max(0.0, min(600.0, float(halftime_prep_s)))
        self.adapt_phase = "r1_prep"
        self.adapt_duration_s = 0.0
        self.adapt_deadline_mono: float | None = None
        self.r1_timer_armed = False

        self.current_round = 1
        self.current_half = 1
        self.round_in_half = 1
        self.sides_swapped = False
        self.agent_a_score = 0
        self.agent_b_score = 0
        self.draws = 0
        self.match_winner = ""
        self.match_finished = False
        self.simulating = False
        self.sim: UrbanEscapeSim = UrbanEscapeSim(
            self.geom, self.nav, operative_max_hp=self.operative_max_hp, seed=self.base_seed, record_replay=True
        )
        self.slots: dict[str, AgentSlot] = {}
        self.round_reports: list[dict[str, Any]] = []
        self.cached_gotv_html: str = ""
        self.cached_slopreplay: bytes = b""
        self.version_seq: int = 0
        self.event_feed: list[dict[str, Any]] = []

        self.reset(
            operative_max_hp=operative_max_hp,
            max_rounds=max_rounds,
            base_seed=base_seed,
            attacker_preset=attacker_preset,
            defender_preset=defender_preset,
            rotate_tokens=True,
            swap_sides=swap_sides,
            rounds_per_half=rounds_per_half,
            play_all_rounds=play_all_rounds,
            r1_prep_s=r1_prep_s,
            round_adapt_s=round_adapt_s,
            halftime_prep_s=halftime_prep_s,
        )

        self._timer_thread = threading.Thread(target=self._timer_watcher_loop, name="SlophammerAdaptTimer", daemon=True)
        self._timer_thread.start()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()

    @property
    def sides(self) -> dict[str, AgentSlot]:
        """Backward-compatible view mapping current role ('attacker'|'defender') -> AgentSlot."""
        return {
            "attacker": self.slots[self.role_slot("attacker")],
            "defender": self.slots[self.role_slot("defender")],
        }

    def slot_role(self, slot_id: str) -> str:
        sid = "a" if slot_id == "a" else "b"
        if not self.sides_swapped:
            return "attacker" if sid == "a" else "defender"
        return "defender" if sid == "a" else "attacker"

    def role_slot(self, role: str) -> str:
        if not self.sides_swapped:
            return "a" if role == "attacker" else "b"
        return "b" if role == "attacker" else "a"

    def resolve_slot_param(self, path_seg: str) -> str | None:
        """Map URL path segment ('a'|'b'|'attacker'|'defender') to persistent slot_id ('a'|'b')."""
        seg = (path_seg or "").strip().lower()
        if seg in ("a", "attacker"):
            return "a"
        if seg in ("b", "defender"):
            return "b"
        return None

    def _log(self, text: str) -> None:
        self.event_feed.append({"t": round(time.time(), 1), "msg": text})
        if len(self.event_feed) > 100:
            self.event_feed = self.event_feed[-100:]

    def _default_preset_for_role(self, role: str) -> str:
        avail = sorted(self.presets.get(role, {}).keys())
        if not avail:
            return ""
        preferred = (
            ("neon_xhigh_gen2", "op_tactical", "op_disciplined", "op_rusher")
            if role == "attacker"
            else ("apex-gen2", "codex-rook", "meridian-gen0")
        )
        for p in preferred:
            if p in self.presets[role]:
                return p
        return avail[0]

    def _configure_slot_preset(self, slot_id: str, primary_preset: str, secondary_preset: str = "") -> None:
        slot = self.slots[slot_id]
        cur_role = self.slot_role(slot_id)
        opp_role = "defender" if cur_role == "attacker" else "attacker"
        pid = (primary_preset or "").strip()
        sec = (secondary_preset or "").strip()
        if pid and pid in self.presets[cur_role]:
            slot.is_preset = True
            if cur_role == "attacker":
                slot.attacker_preset_id = pid
                slot.defender_preset_id = sec if (sec in self.presets["defender"]) else self._default_preset_for_role("defender")
            else:
                slot.defender_preset_id = pid
                slot.attacker_preset_id = sec if (sec in self.presets["attacker"]) else self._default_preset_for_role("attacker")
            self._load_slot_preset_for_current_role(slot_id)
        else:
            slot.is_preset = False
            slot.preset_id = ""
            slot.attacker_preset_id = ""
            slot.defender_preset_id = ""

    def _load_slot_preset_for_current_role(self, slot_id: str) -> None:
        slot = self.slots[slot_id]
        if not slot.is_preset:
            slot.preset_id = ""
            return
        cur_role = self.slot_role(slot_id)
        pid = slot.attacker_preset_id if cur_role == "attacker" else slot.defender_preset_id
        if not pid or pid not in self.presets[cur_role]:
            pid = self._default_preset_for_role(cur_role)
        if pid and pid in self.presets[cur_role]:
            p = self.presets[cur_role][pid]
            slot.preset_id = pid
            if not slot.callsign or slot.callsign.startswith("Preset:"):
                slot.callsign = f"Preset:{pid}"
            slot.script = p.read_text(encoding="utf-8-sig")
            slot.directive_name = pid
            slot.connected = True
            slot.last_seen_ts = time.time()
        else:
            slot.preset_id = ""

    def _arm_phase_timer_locked(self, phase: str, start_immediately: bool = True) -> None:
        self.adapt_phase = phase
        if phase == "r1_prep":
            dur = self.r1_prep_s
        elif phase == "halftime_prep":
            dur = self.halftime_prep_s
        elif phase == "round_adapt":
            dur = self.round_adapt_s
        else:
            dur = 0.0
        self.adapt_duration_s = dur
        both_presets = bool(self.slots["a"].is_preset and self.slots["b"].is_preset)
        if dur > 0.0 and not both_presets and not self.match_finished:
            if start_immediately:
                self.adapt_deadline_mono = time.monotonic() + dur
                self.r1_timer_armed = True
            else:
                self.adapt_deadline_mono = None
                self.r1_timer_armed = False
        else:
            self.adapt_deadline_mono = None
            self.r1_timer_armed = False

    def _maybe_start_r1_timer_locked(self) -> None:
        if (
            self.adapt_phase == "r1_prep"
            and self.r1_prep_s > 0.0
            and self.adapt_deadline_mono is None
            and not self.match_finished
            and not self.simulating
            and not (self.slots["a"].is_preset and self.slots["b"].is_preset)
        ):
            self.adapt_deadline_mono = time.monotonic() + self.r1_prep_s
            self.r1_timer_armed = True
            self._log(f"Round 1 prep timer started ({int(self.r1_prep_s)}s).")
            self._cond.notify_all()

    def _adapt_remaining_s_locked(self) -> float | None:
        if self.match_finished or self.simulating:
            return None
        if self.adapt_deadline_mono is None:
            return round(self.adapt_duration_s, 1) if self.adapt_duration_s > 0.0 else None
        return round(max(0.0, self.adapt_deadline_mono - time.monotonic()), 1)

    def reset(
        self,
        operative_max_hp: float | None = None,
        max_rounds: int | None = None,
        base_seed: int | None = None,
        attacker_preset: str | None = None,
        defender_preset: str | None = None,
        rotate_tokens: bool = False,
        *,
        swap_sides: bool | None = None,
        rounds_per_half: int | None = None,
        play_all_rounds: bool | None = None,
        r1_prep_s: float | None = None,
        round_adapt_s: float | None = None,
        halftime_prep_s: float | None = None,
        slot_a_def_preset: str | None = None,
        slot_b_att_preset: str | None = None,
    ) -> dict[str, Any]:
        with self._cond:
            if operative_max_hp is not None:
                self.operative_max_hp = max(80.0, min(500.0, float(operative_max_hp)))
            if swap_sides is not None:
                self.swap_sides = bool(swap_sides)
            elif max_rounds is not None and rounds_per_half is None:
                self.swap_sides = False
            if rounds_per_half is not None:
                self.rounds_per_half = max(1, min(12, int(rounds_per_half)))
            if play_all_rounds is not None:
                self.play_all_rounds = bool(play_all_rounds)
            if self.swap_sides:
                self.max_rounds = self.rounds_per_half * 2
            elif max_rounds is not None:
                self.max_rounds = max(1, min(24, int(max_rounds)))
            if base_seed is not None:
                self.base_seed = int(base_seed)
            if r1_prep_s is not None:
                self.r1_prep_s = max(0.0, min(600.0, float(r1_prep_s)))
            if round_adapt_s is not None:
                self.round_adapt_s = max(0.0, min(600.0, float(round_adapt_s)))
            if halftime_prep_s is not None:
                self.halftime_prep_s = max(0.0, min(600.0, float(halftime_prep_s)))

            prev_a_tok = self.slots["a"].token if "a" in self.slots else ""
            prev_b_tok = self.slots["b"].token if "b" in self.slots else ""
            a_tok = secrets.token_hex(12) if (rotate_tokens or not prev_a_tok) else prev_a_tok
            b_tok = secrets.token_hex(12) if (rotate_tokens or not prev_b_tok) else prev_b_tok

            prev_a_att = self.slots["a"].attacker_preset_id if "a" in self.slots else ""
            prev_b_def = self.slots["b"].defender_preset_id if "b" in self.slots else ""
            prev_a_def = self.slots["a"].defender_preset_id if "a" in self.slots else ""
            prev_b_att = self.slots["b"].attacker_preset_id if "b" in self.slots else ""

            att_p = attacker_preset if attacker_preset is not None else prev_a_att
            def_p = defender_preset if defender_preset is not None else prev_b_def
            a_def_p = slot_a_def_preset if slot_a_def_preset is not None else prev_a_def
            b_att_p = slot_b_att_preset if slot_b_att_preset is not None else prev_b_att

            self.match_id = "arena_" + secrets.token_hex(4)
            self.current_round = 1
            self.current_half = 1
            self.round_in_half = 1
            self.sides_swapped = False
            self.agent_a_score = 0
            self.agent_b_score = 0
            self.draws = 0
            self.match_winner = ""
            self.match_finished = False
            self.simulating = False
            self.round_reports = []
            self.cached_gotv_html = ""
            self.cached_slopreplay = b""
            self.sim = UrbanEscapeSim(
                self.geom,
                self.nav,
                operative_max_hp=self.operative_max_hp,
                seed=self.base_seed,
                record_replay=True,
            )

            default_a_name = "Agent A" if self.swap_sides else "Attacker AI"
            default_b_name = "Agent B" if self.swap_sides else "Defender AI"
            self.slots = {
                "a": AgentSlot(slot_id="a", token=a_tok, callsign=default_a_name),
                "b": AgentSlot(slot_id="b", token=b_tok, callsign=default_b_name),
            }
            self._configure_slot_preset("a", att_p, a_def_p)
            self._configure_slot_preset("b", def_p, b_att_p)

            # R1 prep timer waits until the first live agent connects/acts so prompts can be pasted calmly
            self._arm_phase_timer_locked("r1_prep", start_immediately=False)

            self.version_seq += 1
            fmt_label = f"MR{self.rounds_per_half} ({self.rounds_per_half}+{self.rounds_per_half} Swap)" if self.swap_sides else f"{self.max_rounds}R Single Half"
            tmr_label = (
                f"Timers R1={int(self.r1_prep_s)}s / Adapt={int(self.round_adapt_s)}s / HT={int(self.halftime_prep_s)}s"
                if (self.r1_prep_s > 0 or self.round_adapt_s > 0 or self.halftime_prep_s > 0)
                else "Wait Both Ready"
            )
            self._log(
                f"New match {self.match_id}: {fmt_label} @ {int(self.operative_max_hp)} HP | {tmr_label} | "
                f"A={att_p or 'Live'} vs B={def_p or 'Live'}"
            )
            self._cond.notify_all()
            return self.dashboard_state()

    def auth_slot(self, slot_or_role: str, token: str) -> str | None:
        """Authenticate a request token against a slot ('a'|'b' or legacy 'attacker'|'defender').

        Returns the authenticated persistent slot_id ('a'|'b') or None if unauthorized.
        """
        with self._lock:
            sid = self.resolve_slot_param(slot_or_role)
            if not sid:
                return None
            slot = self.slots.get(sid)
            if slot and token and secrets.compare_digest(slot.token, token):
                return sid
            return None

    def auth_role(self, role: str, token: str) -> bool:
        """Backward-compatible wrapper returning True if token authenticates the slot."""
        return self.auth_slot(role, token) is not None

    def mark_activity(self, slot_or_role: str) -> None:
        with self._lock:
            sid = self.resolve_slot_param(slot_or_role)
            if not sid:
                return
            slot = self.slots[sid]
            cur_role = self.slot_role(sid)
            if not slot.connected:
                self._log(f"Agent {sid.upper()} ({cur_role.upper()}, {slot.callsign}) connected")
            slot.connected = True
            slot.last_seen_ts = time.time()
            if not slot.is_preset:
                self._maybe_start_r1_timer_locked()

    def _effective_budget(self, role: str) -> int:
        if role == "attacker":
            return int(ECONOMY["player_start_cash"]) if self.round_in_half == 1 else int(self.sim.player_cash)
        if self.round_in_half == 1:
            return int(ECONOMY["ai_start_cash"])
        return int(self.sim.ai_cash + self.sim.round_stipend)

    def get_docs_text(self, slot_or_role: str) -> str:
        with self._lock:
            sid = self.resolve_slot_param(slot_or_role)
            role = self.slot_role(sid) if sid else slot_or_role
            hp_int = int(self.operative_max_hp)
            swap_note = ""
            if self.swap_sides:
                swap_note = (
                    f"Match format: MR{self.rounds_per_half} ({self.rounds_per_half}+{self.rounds_per_half} rounds with HALFTIME SIDE SWAP after Round {self.rounds_per_half}).\n"
                    f"You are currently in Half {self.current_half}/2 (Round {self.current_round}/{self.max_rounds}) playing **{role.upper()}**.\n"
                    "At halftime, sides swap on the same endpoint URL, economies reset to Pistol Round, and both Lua scripts are wiped (call get_docs again after halftime).\n"
                    "Equal final score ends in a clean Draw.\n"
                )
            else:
                swap_note = f"Series length: {self.max_rounds} rounds (Single Half, no side swap).\n"

        map_brief = (self.data_dir / "MAP_BRIEF.md").read_text(encoding="utf-8-sig")
        if role == "attacker":
            api_path = self.data_dir / "OPERATIVE_LUA_API.md"
            if not api_path.exists():
                api_path = Path(__file__).resolve().parent / "OPERATIVE_LUA_API.md"
            api_doc = api_path.read_text(encoding="utf-8-sig")
            role_header = (
                "# SLOPHAMMER AI vs AI ARENA - ATTACKER OPERATIVE DOCS\n\n"
                f"Operative MaxHP for this match: {hp_int} HP.\n"
                + swap_note
                + "Goal: eliminate the King (120 HP) and extract, or eliminate all 6 defenders. Draws score 0.\n"
                "Your standardized aim/recoil controller handles shooting inside FOV, while your Lua 5.4 script "
                "controls navigation, stealth crouch, cover peeking, utility throws, door breaches, terminal hacks, and angles.\n\n"
            )
        else:
            api_doc = (self.data_dir / "LUA_API.md").read_text(encoding="utf-8-sig")
            role_header = (
                "# SLOPHAMMER AI vs AI ARENA - DEFENDER COMMANDER DOCS\n\n"
                f"Opponent Attacker MaxHP for this match: {hp_int} HP.\n"
                + swap_note
                + "Goal: defend the King (120 HP) and 5 Escorts (100 HP) using crossfires, room lockdowns, "
                "doors, CCTVs, rotations, and grenades.\n\n"
            )
        prices = {
            "weapons": {k: {"price": v.price, "dmg": v.damage, "pen": v.armor_pen, "cat": v.category} for k, v in WEAPONS.items()},
            "armor_price": ECONOMY["player_armor_price"] if role == "attacker" else ECONOMY["ai_armor_price"],
            "grenade_price": ECONOMY["player_grenade_price"] if role == "attacker" else ECONOMY["ai_grenade_price"],
        }
        if role == "attacker":
            prices["gadget_price"] = ECONOMY["player_gadget_price"]
        return (
            role_header
            + "## ECONOMY PRICE SHEET (JSON)\n```json\n"
            + json.dumps(prices, indent=2)
            + "\n```\n\n## LUA 5.4 API\n"
            + api_doc
            + "\n\n## MAP BRIEF\n"
            + map_brief
        )

    def get_match_state(self, slot_or_role: str) -> dict[str, Any]:
        with self._lock:
            sid = self.resolve_slot_param(slot_or_role) or "a"
            opp_sid = "b" if sid == "a" else "a"
            me = self.slots[sid]
            opp = self.slots[opp_sid]
            role = self.slot_role(sid)
            my_ready = me.is_preset or (me.ready_for_round == self.current_round)
            opp_ready = opp.is_preset or (opp.ready_for_round == self.current_round)
            last_rep = _filter_report_for_slot(self.round_reports[-1], sid) if self.round_reports else None
            my_score = self.agent_a_score if sid == "a" else self.agent_b_score
            opp_score = self.agent_b_score if sid == "a" else self.agent_a_score
            att_score = self.agent_a_score if not self.sides_swapped else self.agent_b_score
            def_score = self.agent_b_score if not self.sides_swapped else self.agent_a_score
            state: dict[str, Any] = {
                "match_id": self.match_id,
                "your_slot": sid,
                "role": role,
                "your_side": role,
                "your_callsign": me.callsign,
                "opponent_callsign": opp.callsign,
                "opponent_is_preset": opp.is_preset,
                "round": self.current_round,
                "half": self.current_half,
                "round_in_half": self.round_in_half,
                "rounds_per_half": self.rounds_per_half if self.swap_sides else self.max_rounds,
                "swap_sides": self.swap_sides,
                "sides_swapped": self.sides_swapped,
                "play_all_rounds": self.play_all_rounds,
                "rounds_completed": len(self.round_reports),
                "max_rounds": self.max_rounds,
                "match_finished": self.match_finished,
                "match_winner": self.match_winner,
                "simulating": self.simulating,
                "operative_max_hp": self.operative_max_hp,
                "score": {
                    "agent_a": self.agent_a_score,
                    "agent_b": self.agent_b_score,
                    "attacker": att_score,
                    "defender": def_score,
                    "you": my_score,
                    "opponent": opp_score,
                    "draws": self.draws,
                },
                "half_score": {
                    "attacker": self.sim.player_score,
                    "defender": self.sim.ai_score,
                    "draws": self.sim.draws,
                },
                "your_cash": self._effective_budget(role),
                "handicap_tier": self.sim.handicap_tier,
                "has_playbook": bool(me.script),
                "directive_name": me.directive_name,
                "your_ready": my_ready,
                "opponent_ready": opp_ready,
                "waiting_for_opponent": (not self.match_finished) and my_ready and (not opp_ready),
                "adapt_phase": "match_finished" if self.match_finished else ("simulating" if self.simulating else self.adapt_phase),
                "adapt_remaining_s": self._adapt_remaining_s_locked(),
                "timers": {
                    "r1_prep_s": self.r1_prep_s,
                    "round_adapt_s": self.round_adapt_s,
                    "halftime_prep_s": self.halftime_prep_s,
                },
                "halftime_swap_pending": me.halftime_notice_pending,
                "last_round_report": last_rep,
            }
            if me.halftime_notice_pending:
                state["halftime_notice"] = (
                    f"HALFTIME SIDE SWAP! You are now {role.upper()} for Half 2 (Pistol Round, cash=${state['your_cash']}). "
                    "Both Lua scripts were wiped; call get_docs() for your new role and deploy a fresh playbook via submit_playbook()."
                )
            return state

    def tool_set_agent_name(self, slot_or_role: str, name: str) -> dict[str, Any]:
        with self._lock:
            sid = self.resolve_slot_param(slot_or_role) or "a"
            self.mark_activity(sid)
            clean = (name or "").strip()[:48]
            if not clean:
                return {"ok": False, "error": "name must be a non-empty string"}
            self.slots[sid].callsign = clean
            role = self.slot_role(sid)
            self._log(f"Agent {sid.upper()} ({role.upper()}) callsign set to '{clean}'")
            return {"ok": True, "slot": sid, "role": role, "callsign": clean}

    def tool_submit_playbook(self, slot_or_role: str, script: str, directive_name: str = "") -> dict[str, Any]:
        with self._lock:
            sid = self.resolve_slot_param(slot_or_role) or "a"
            self.mark_activity(sid)
            slot = self.slots[sid]
            role = self.slot_role(sid)
            if slot.is_preset:
                return {"ok": False, "error": f"Slot {sid.upper()} ({role}) is currently controlled by preset '{slot.preset_id}'."}
            code = str(script or "").strip()
            if not code:
                return {"ok": False, "error": "script must be non-empty Lua 5.4 code."}
            if len(code) > 120_000:
                return {"ok": False, "error": "script exceeds 120 KB size limit."}
            vm = SandboxedLuaVM({})
            ok, err = vm.load_script(code)
            if not ok:
                return {"ok": False, "error": f"Lua 5.4 validation failed: {err}"}
            slot.script = code
            slot.directive_name = (directive_name or slot.directive_name or f"{role}_r{self.current_round}").strip()[:48]
            slot.halftime_notice_pending = False
            hooks = _detect_lua_hooks(code)
            self._log(f"{slot.callsign} ({role}) deployed playbook '{slot.directive_name}' ({len(code)} B)")
            return {
                "ok": True,
                "slot": sid,
                "role": role,
                "directive_name": slot.directive_name,
                "bytes": len(code),
                "hooks_detected": hooks,
                "next_step": "Optionally call set_round_plan(...), then call commit_ready() to start the round.",
            }

    def tool_set_round_plan(self, slot_or_role: str, args: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            sid = self.resolve_slot_param(slot_or_role) or "a"
            self.mark_activity(sid)
            if self.match_finished:
                return {"ok": False, "error": "Match is already finished."}
            role = self.slot_role(sid)
            budget = self._effective_budget(role)
            if role == "attacker":
                ok, msg, norm, cost, warnings = _validate_attacker_plan(args, budget)
            else:
                ok, msg, norm, cost, warnings = _validate_defender_plan(args.get("bots", []), budget)
            if not ok:
                return {"ok": False, "error": msg, "role": role, "budget": budget, "cost": cost, "plan": norm, "warnings": warnings}
            self.slots[sid].plan = norm
            out: dict[str, Any] = {
                "ok": True,
                "slot": sid,
                "role": role,
                "round": self.current_round,
                "half": self.current_half,
                "budget": budget,
                "cost": cost,
                "remaining": budget - cost,
                "plan": norm,
            }
            if warnings:
                out["warnings"] = warnings
            return out

    def _execute_halftime_swap_locked(self) -> None:
        """Swap Agent A / Agent B roles, reset both economies to Pistol Round, and wipe Lua scripts."""
        self.sides_swapped = True
        self.current_half = 2
        self.round_in_half = 1
        # Reset simulation economy & adaptive handicap cleanly while ArenaRoom preserves match score
        self.sim.reset_match()
        for sid in ("a", "b"):
            slot = self.slots[sid]
            slot.script = ""
            slot.directive_name = ""
            slot.plan = None
            slot.ready_for_round = 0
            slot.ready_round_marker = 0
            slot.halftime_notice_pending = True
            if slot.is_preset:
                self._load_slot_preset_for_current_role(sid)
                slot.halftime_notice_pending = False
        self._arm_phase_timer_locked("halftime_prep", start_immediately=True)
        self._log(
            f"HALFTIME SIDE SWAP! Score {self.slots['a'].callsign} {self.agent_a_score} : {self.agent_b_score} {self.slots['b'].callsign}. "
            f"Half 2 Pistol Round: {self.slots['b'].callsign} -> ATTACKER, {self.slots['a'].callsign} -> DEFENDER (economies & Lua reset)."
        )

    def _run_round_locked_snapshot(self) -> dict[str, Any]:
        """Must be called with self._cond held when both sides are ready and simulating=False."""
        self.simulating = True
        self.adapt_deadline_mono = None
        round_num = self.current_round
        half_num = self.current_half
        round_in_half = self.round_in_half
        swapped = self.sides_swapped

        att_sid = self.role_slot("attacker")
        def_sid = self.role_slot("defender")
        att = self.slots[att_sid]
        df = self.slots[def_sid]
        att_lua = att.script or _FALLBACK_ATTACKER_LUA
        def_lua = df.script or _FALLBACK_DEFENDER_LUA
        att_plan = att.plan
        def_plan = df.plan
        seed = self.base_seed + round_num * 37
        att_name = att.callsign
        def_name = df.callsign
        att_dir = att.directive_name
        def_dir = df.directive_name
        slot_a_name = self.slots["a"].callsign
        slot_b_name = self.slots["b"].callsign
        self._log(
            f"Simulating R{round_num}/{self.max_rounds}"
            + (f" (H{half_num}.{round_in_half})" if self.swap_sides else "")
            + f": {att_name} [ATK] vs {def_name} [DEF]..."
        )
        self._cond.release()
        try:
            # Pass round_in_half so Half 2 Round 1 gets authentic Pistol Round defaults/budgets
            rep = self.sim.run_round(
                def_lua,
                att_lua,
                round_num=round_in_half,
                seed=seed,
                defender_plan=def_plan,
                attacker_loadout=att_plan,
            )
            rep["round"] = round_num
            rep["half"] = half_num
            rep["round_in_half"] = round_in_half
            rep["sides_swapped"] = swapped
            rep["attacker_slot"] = att_sid
            rep["defender_slot"] = def_sid
            rep["attacker_callsign"] = att_name
            rep["defender_callsign"] = def_name
            rep["attacker_directive"] = att_dir
            rep["defender_directive"] = def_dir

            # Compute post-round persistent slot scores for replay metadata
            next_a = self.agent_a_score
            next_b = self.agent_b_score
            next_d = self.draws
            if rep["winner"] == "player":
                winner_slot = att_sid
                if att_sid == "a":
                    next_a += 1
                else:
                    next_b += 1
            elif rep["winner"] == "ai":
                winner_slot = def_sid
                if def_sid == "a":
                    next_a += 1
                else:
                    next_b += 1
            else:
                winner_slot = "draw"
                next_d += 1
            rep["winner_slot"] = winner_slot

            if "replay" in rep and isinstance(rep["replay"], dict):
                meta = rep["replay"].setdefault("meta", {})
                meta["round"] = round_num
                meta["half"] = half_num
                meta["round_in_half"] = round_in_half
                meta["score_att"] = next_a if att_sid == "a" else next_b
                meta["score_def"] = next_b if def_sid == "b" else next_a
                meta["draws"] = next_d

            title = f"{slot_a_name} vs {slot_b_name} ({int(self.operative_max_hp)} HP)"
            if not self.swap_sides:
                title = f"{att_name} ({int(self.operative_max_hp)} HP) vs {def_name}"
            reports_snapshot = list(self.round_reports) + [rep]
            gotv_html = build_match_replay_html(self.geom, reports_snapshot, title=title, initial_cam="tp")
            slop_bytes = build_slopreplay_bytes(reports_snapshot, agent_callsign=f"{slot_a_name}_vs_{slot_b_name}")
            if self.out_dir is not None:
                self.out_dir.mkdir(parents=True, exist_ok=True)
                (self.out_dir / f"r{round_num}_attacker.lua").write_text(att_lua, encoding="utf-8")
                (self.out_dir / f"r{round_num}_defender.lua").write_text(def_lua, encoding="utf-8")
                (self.out_dir / f"r{round_num}_plans.json").write_text(
                    json.dumps(
                        {
                            "round": round_num,
                            "half": half_num,
                            "round_in_half": round_in_half,
                            "attacker_slot": att_sid,
                            "defender_slot": def_sid,
                            "seed": seed,
                            "attacker_loadout": att_plan,
                            "defender_plan": def_plan,
                            "attacker_directive": att_dir,
                            "defender_directive": def_dir,
                        },
                        indent=2,
                    ),
                    encoding="utf-8",
                )
                (self.out_dir / "latest_match_gotv.html").write_text(gotv_html, encoding="utf-8")
                (self.out_dir / "latest_match.slopreplay").write_bytes(slop_bytes)
                compact = [{k: v for k, v in r.items() if k != "replay"} for r in reports_snapshot]
                (self.out_dir / "match_summary.json").write_text(
                    json.dumps(
                        {
                            "match_id": self.match_id,
                            "operative_max_hp": self.operative_max_hp,
                            "swap_sides": self.swap_sides,
                            "rounds_per_half": self.rounds_per_half,
                            "agent_a": slot_a_name,
                            "agent_b": slot_b_name,
                            "attacker": att_name,
                            "defender": def_name,
                            "score": {
                                "agent_a": next_a,
                                "agent_b": next_b,
                                "attacker": next_a if att_sid == "a" else next_b,
                                "defender": next_b if def_sid == "b" else next_a,
                                "draws": next_d,
                            },
                            "rounds": compact,
                        },
                        indent=2,
                    ),
                    encoding="utf-8",
                )
        finally:
            self._cond.acquire()
            self.simulating = False

        # Commit persistent scores
        if rep["winner"] == "player":
            if att_sid == "a":
                self.agent_a_score += 1
            else:
                self.agent_b_score += 1
        elif rep["winner"] == "ai":
            if def_sid == "a":
                self.agent_a_score += 1
            else:
                self.agent_b_score += 1
        else:
            self.draws += 1

        self.round_reports.append(rep)
        self.cached_gotv_html = gotv_html
        self.cached_slopreplay = slop_bytes
        for sid in ("a", "b"):
            self.slots[sid].ready_for_round = 0
            self.slots[sid].ready_round_marker = 0
            self.slots[sid].plan = None

        # Check end-of-match (clean Draw on equal final score; no overtime)
        win_target = (self.max_rounds // 2) + 1
        clinched = (not self.play_all_rounds) and (
            self.agent_a_score >= win_target or self.agent_b_score >= win_target
        )
        if round_num >= self.max_rounds or clinched:
            self.match_finished = True
            self.adapt_phase = "match_finished"
            self.adapt_deadline_mono = None
            if self.agent_a_score > self.agent_b_score:
                self.match_winner = "agent_a"
                outcome_txt = f"WINNER: {self.slots['a'].callsign}"
            elif self.agent_b_score > self.agent_a_score:
                self.match_winner = "agent_b"
                outcome_txt = f"WINNER: {self.slots['b'].callsign}"
            else:
                self.match_winner = "draw"
                outcome_txt = "RESULT: DRAW"
            self._log(
                f"Match finished! {outcome_txt} | "
                f"{self.slots['a'].callsign} {self.agent_a_score} : {self.agent_b_score} {self.slots['b'].callsign} "
                f"(Draws {self.draws})"
            )
        else:
            self.current_round = round_num + 1
            w_side = "ATT" if rep["winner"] == "player" else ("DEF" if rep["winner"] == "ai" else "DRAW")
            self._log(
                f"Round {round_num} done: {w_side} ({rep['reason']}) | "
                f"Score {self.agent_a_score}:{self.agent_b_score} | K={rep['enemies_killed']} Dmg={rep['dmg_to_operative']}"
            )
            if self.swap_sides and not self.sides_swapped and round_num == self.rounds_per_half:
                self._execute_halftime_swap_locked()
            else:
                self.round_in_half += 1
                self._arm_phase_timer_locked("round_adapt", start_immediately=True)

        self.version_seq += 1
        self._cond.notify_all()
        return rep

    def _timer_watcher_loop(self) -> None:
        while True:
            with self._cond:
                if self._closed:
                    return
                if (
                    not self.match_finished
                    and not self.simulating
                    and self.adapt_deadline_mono is not None
                ):
                    now = time.monotonic()
                    if now >= self.adapt_deadline_mono:
                        self._force_auto_commit_on_timeout_locked()
                        continue
                    wait_s = min(0.25, max(0.02, self.adapt_deadline_mono - now))
                else:
                    wait_s = 0.25
                self._cond.wait(timeout=wait_s)

    def _force_auto_commit_on_timeout_locked(self) -> None:
        """Auto-commit any uncommitted side when the pre-match adaptation timer expires."""
        target_round = self.current_round
        auto_names: list[str] = []
        for sid in ("a", "b"):
            slot = self.slots[sid]
            if slot.is_preset or slot.ready_for_round == target_round:
                continue
            role = self.slot_role(sid)
            if not slot.script:
                slot.script = _FALLBACK_ATTACKER_LUA if role == "attacker" else _FALLBACK_DEFENDER_LUA
                slot.directive_name = f"timeout_fallback_{role}_r{target_round}"
            slot.ready_for_round = target_round
            slot.ready_round_marker = target_round
            slot.last_committed_round = target_round
            slot.halftime_notice_pending = False
            auto_names.append(f"{slot.callsign} ({role})")
        if auto_names:
            self._log(
                f"Adaptation timer expired ({self.adapt_phase}, {int(self.adapt_duration_s)}s): "
                f"auto-committing {', '.join(auto_names)} for R{target_round}."
            )
        self._run_round_locked_snapshot()

    def tool_commit_ready(self, slot_or_role: str) -> dict[str, Any]:
        with self._cond:
            sid = self.resolve_slot_param(slot_or_role) or "a"
            self.mark_activity(sid)
            if self.match_finished:
                return {
                    "ok": False,
                    "error": "Match is already finished.",
                    "match_state": self.get_match_state(sid),
                }
            while self.simulating:
                self._cond.wait(timeout=5.0)
            if self.match_finished:
                return {
                    "ok": False,
                    "error": "Match finished while waiting.",
                    "match_state": self.get_match_state(sid),
                }
            me = self.slots[sid]
            role = self.slot_role(sid)
            if not me.script:
                return {
                    "ok": False,
                    "error": (
                        f"Submit a valid Lua 5.4 playbook for your current role ({role.upper()}) "
                        "via submit_playbook() before commit_ready()."
                    ),
                }

            target_round = self.current_round
            me.ready_for_round = target_round
            me.ready_round_marker = target_round
            me.last_committed_round = target_round

            opp_sid = "b" if sid == "a" else "a"
            opp = self.slots[opp_sid]
            opp_ready = opp.is_preset or (opp.ready_for_round == target_round)

            if opp_ready:
                rep = self._run_round_locked_snapshot()
                return {
                    "ok": True,
                    "resolved": True,
                    "status": "round_completed",
                    "round_report": _filter_report_for_slot(rep, sid),
                    "match_state": self.get_match_state(sid),
                }

            self._log(f"{me.callsign} ({role}) ready for Round {target_round}; waiting for {opp.callsign}...")
            self._cond.notify_all()
            return {
                "ok": True,
                "status": "waiting_for_opponent",
                "round": target_round,
                "hint": "Call wait_for_round({timeout_s: 25}) to block cleanly until the opponent commits (or the adaptation timer expires) and the round resolves.",
                "match_state": self.get_match_state(sid),
            }

    def tool_wait_for_round(self, slot_or_role: str, timeout_s: float = 25.0, after_round: int = 0) -> dict[str, Any]:
        with self._cond:
            sid = self.resolve_slot_param(slot_or_role) or "a"
            self.mark_activity(sid)
            me = self.slots[sid]
            if int(after_round) > 0:
                target_round = int(after_round) + 1
            elif me.last_committed_round > 0:
                target_round = me.last_committed_round
            else:
                target_round = max(1, self.current_round)
            deadline = time.monotonic() + max(0.5, min(30.0, float(timeout_s)))
            while len(self.round_reports) < target_round and not self.match_finished:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    break
                self._cond.wait(timeout=min(rem, 0.5))

            if len(self.round_reports) >= target_round:
                rep = self.round_reports[target_round - 1]
                return {
                    "ok": True,
                    "resolved": True,
                    "status": "round_completed",
                    "round_report": _filter_report_for_slot(rep, sid),
                    "match_state": self.get_match_state(sid),
                }
            return {
                "ok": True,
                "resolved": False,
                "status": "waiting_for_opponent",
                "waiting_for_opponent": True,
                "match_state": self.get_match_state(sid),
            }

    def tool_get_last_round_report(self, slot_or_role: str, round_num: int = 0) -> dict[str, Any]:
        with self._lock:
            sid = self.resolve_slot_param(slot_or_role) or "a"
            self.mark_activity(sid)
            if not self.round_reports:
                return {"ok": True, "round_report": None, "note": "No rounds completed yet."}
            if round_num and 1 <= round_num <= len(self.round_reports):
                rep = self.round_reports[round_num - 1]
            else:
                rep = self.round_reports[-1]
            return {"ok": True, "round_report": _filter_report_for_slot(rep, sid)}

    def step_presets(self, run_all: bool = False) -> dict[str, Any]:
        """Run 1 or all remaining rounds when both sides are built-in presets."""
        with self._cond:
            if not (self.slots["a"].is_preset and self.slots["b"].is_preset):
                return {"ok": False, "error": "Both sides must be presets to use instant step."}
            while not self.match_finished:
                while self.simulating:
                    self._cond.wait(timeout=5.0)
                if self.match_finished:
                    break
                self._run_round_locked_snapshot()
                if not run_all:
                    break
            return {"ok": True, "state": self.dashboard_state()}

    def _slot_summary_dict(self, sid: str) -> dict[str, Any]:
        slot = self.slots[sid]
        role = self.slot_role(sid)
        return {
            "slot": sid,
            "role": role,
            "token": slot.token,
            "callsign": slot.callsign,
            "connected": slot.connected,
            "is_preset": slot.is_preset,
            "preset_id": slot.preset_id,
            "attacker_preset_id": slot.attacker_preset_id,
            "defender_preset_id": slot.defender_preset_id,
            "directive_name": slot.directive_name,
            "has_playbook": bool(slot.script),
            "ready": slot.is_preset or (slot.ready_for_round == self.current_round),
            "cash": self._effective_budget(role),
            "score": self.agent_a_score if sid == "a" else self.agent_b_score,
        }

    def dashboard_state(self) -> dict[str, Any]:
        with self._lock:
            att_sid = self.role_slot("attacker")
            def_sid = self.role_slot("defender")
            slot_a = self._slot_summary_dict("a")
            slot_b = self._slot_summary_dict("b")
            att_info = slot_a if att_sid == "a" else slot_b
            def_info = slot_b if def_sid == "b" else slot_a
            rounds_summary = []
            for r in self.round_reports:
                rounds_summary.append(
                    {
                        "round": r["round"],
                        "half": r.get("half", 1),
                        "round_in_half": r.get("round_in_half", r["round"]),
                        "attacker_slot": r.get("attacker_slot", "a"),
                        "defender_slot": r.get("defender_slot", "b"),
                        "winner": "attacker" if r["winner"] == "player" else ("defender" if r["winner"] == "ai" else "draw"),
                        "winner_slot": r.get("winner_slot", "a" if r["winner"] == "player" else ("b" if r["winner"] == "ai" else "draw")),
                        "reason": r["reason"],
                        "elapsed_s": r["elapsed_s"],
                        "enemies_killed": r["enemies_killed"],
                        "king_killed": r["king_killed"],
                        "dmg_to_operative": r["dmg_to_operative"],
                        "operative_hp_end": r["operative_hp_end"],
                        "attacker_directive": r.get("attacker_directive", ""),
                        "defender_directive": r.get("defender_directive", ""),
                    }
                )
            return {
                "match_id": self.match_id,
                "version_seq": self.version_seq,
                "current_round": self.current_round,
                "current_half": self.current_half,
                "round_in_half": self.round_in_half,
                "rounds_per_half": self.rounds_per_half,
                "swap_sides": self.swap_sides,
                "sides_swapped": self.sides_swapped,
                "play_all_rounds": self.play_all_rounds,
                "rounds_completed": len(self.round_reports),
                "max_rounds": self.max_rounds,
                "match_finished": self.match_finished,
                "match_winner": self.match_winner,
                "simulating": self.simulating,
                "operative_max_hp": self.operative_max_hp,
                "base_seed": self.base_seed,
                "adapt_phase": "match_finished" if self.match_finished else ("simulating" if self.simulating else self.adapt_phase),
                "adapt_remaining_s": self._adapt_remaining_s_locked(),
                "timers": {
                    "r1_prep_s": self.r1_prep_s,
                    "round_adapt_s": self.round_adapt_s,
                    "halftime_prep_s": self.halftime_prep_s,
                },
                "score": {
                    "agent_a": self.agent_a_score,
                    "agent_b": self.agent_b_score,
                    "attacker": att_info["score"],
                    "defender": def_info["score"],
                    "draws": self.draws,
                },
                "has_replay": bool(self.cached_gotv_html),
                "slopreplay_bytes": len(self.cached_slopreplay),
                "presets": {
                    "attacker": sorted(self.presets["attacker"].keys()),
                    "defender": sorted(self.presets["defender"].keys()),
                },
                "slot_a": slot_a,
                "slot_b": slot_b,
                "attacker": att_info,
                "defender": def_info,
                "rounds": rounds_summary,
                "feed": list(self.event_feed[-24:]),
            }

    # ------------------------------------------------------------------
    # MCP Tool Schema & Dispatcher
    # ------------------------------------------------------------------
    def mcp_tools_list(self, slot_or_role: str) -> list[dict[str, Any]]:
        with self._lock:
            sid = self.resolve_slot_param(slot_or_role)
            role = self.slot_role(sid) if sid else slot_or_role
            swap_mode = self.swap_sides

        attacker_props = {
            "weapon": {"type": "string", "description": "Attacker weapon ID: x13, x18, dgl50, rc425, mps5, strikerv, pdw90, aksu, urgi, spear"},
            "armor_tier": {"type": "integer", "description": "Attacker armor: 0=none, 1=vest ($650), 2=vest+helmet ($1000)"},
            "smoke": {"type": "integer", "description": "0-2 ($300 each)"},
            "flash": {"type": "integer", "description": "0-2 ($200 each)"},
            "frag": {"type": "integer", "description": "0-2 ($300 each)"},
            "decoy": {"type": "integer", "description": "0-2 ($100 each)"},
            "silent_breach": {"type": "integer", "description": "0-3 ($300 each)"},
            "c2": {"type": "integer", "description": "0-3 ($450 each)"},
            "fake_c2": {"type": "integer", "description": "0-3 ($200 each)"},
            "wedge": {"type": "integer", "description": "0-3 ($250 each)"},
        }
        defender_bots_prop = {
            "type": "array",
            "description": "Defender only: list of 6 bot loadouts (slot 0..5, exactly one is_king=true)",
            "items": {
                "type": "object",
                "properties": {
                    "slot": {"type": "integer"},
                    "is_king": {"type": "boolean"},
                    "name": {"type": "string", "description": "Optional custom callsign/nickname (up to 14 chars)"},
                    "role": {"type": "string"},
                    "weapon": {"type": "string"},
                    "armor_tier": {"type": "integer"},
                    "grenades": {"type": "integer"},
                    "grenade_type": {"type": "string"},
                },
            },
        }

        if swap_mode:
            # Unified schema so cached MCP tools keep working seamlessly across halftime side swap
            plan_schema: dict[str, Any] = {
                "type": "object",
                "properties": {**attacker_props, "bots": defender_bots_prop},
            }
            role_label = "your current side (Attacker or Defender; swaps at halftime)"
        elif role == "attacker":
            plan_schema = {"type": "object", "properties": attacker_props}
            role_label = "the ATTACKER side"
        else:
            plan_schema = {
                "type": "object",
                "properties": {"bots": defender_bots_prop},
                "required": ["bots"],
            }
            role_label = "the DEFENDER side"

        return [
            {
                "name": "set_agent_name",
                "description": "Set your model callsign shown on the live arena scoreboard and replay.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"name": {"type": "string"}},
                    "required": ["name"],
                },
            },
            {
                "name": "get_docs",
                "description": f"Read full MAP_BRIEF, economy prices, and Lua 5.4 API docs for {role_label}.",
                "inputSchema": {"type": "object", "properties": {}},
            },
            {
                "name": "get_match_state",
                "description": "Read current round, half, role, score, cash, adaptation timer, readiness, and last round telemetry (strictly isolated).",
                "inputSchema": {"type": "object", "properties": {}},
            },
            {
                "name": "submit_playbook",
                "description": f"Validate and deploy your Lua 5.4 tactical playbook for {role_label}.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "script": {"type": "string", "description": "Complete Lua 5.4 script"},
                        "directive_name": {"type": "string", "description": "Short tactical label for this iteration"},
                    },
                    "required": ["script"],
                },
            },
            {
                "name": "set_round_plan",
                "description": f"Optional: set your budget-legal weapon/armor/utility buy plan for the upcoming round ({role_label}).",
                "inputSchema": plan_schema,
            },
            {
                "name": "commit_ready",
                "description": "Lock in your playbook/plan for the current round. Runs the 3D round immediately once both sides are ready.",
                "inputSchema": {"type": "object", "properties": {}},
            },
            {
                "name": "wait_for_round",
                "description": "Block up to 25 seconds until the opponent commits (or timer expires) and the current round resolves, returning the round report.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "timeout_s": {"type": "number", "default": 25},
                        "after_round": {"type": "integer", "default": 0},
                    },
                },
            },
            {
                "name": "get_last_round_report",
                "description": "Fetch fair post-round telemetry for the latest completed round (or a specific round number).",
                "inputSchema": {
                    "type": "object",
                    "properties": {"round": {"type": "integer", "default": 0}},
                },
            },
        ]

    def dispatch_tool(self, slot_or_role: str, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        sid = self.resolve_slot_param(slot_or_role) or "a"
        a = args if isinstance(args, dict) else {}
        if name == "set_agent_name":
            return self.tool_set_agent_name(sid, str(a.get("name", "")))
        if name == "get_docs":
            self.mark_activity(sid)
            with self._lock:
                cur_role = self.slot_role(sid)
            return {"ok": True, "slot": sid, "role": cur_role, "docs": self.get_docs_text(sid)}
        if name == "get_match_state":
            self.mark_activity(sid)
            return {"ok": True, "state": self.get_match_state(sid)}
        if name == "submit_playbook":
            return self.tool_submit_playbook(sid, str(a.get("script", "")), str(a.get("directive_name", "")))
        if name == "set_round_plan":
            return self.tool_set_round_plan(sid, a)
        if name == "commit_ready":
            return self.tool_commit_ready(sid)
        if name == "wait_for_round":
            return self.tool_wait_for_round(
                sid,
                timeout_s=float(a.get("timeout_s", 25.0)),
                after_round=int(a.get("after_round", 0)),
            )
        if name == "get_last_round_report":
            return self.tool_get_last_round_report(sid, round_num=int(a.get("round", 0)))
        return {"ok": False, "error": f"Unknown tool: {name}"}

    def build_rest_brief(self, slot_or_role: str, base_url: str, token: str, path_seg: str = "") -> str:
        with self._lock:
            sid = self.resolve_slot_param(slot_or_role) or "a"
            role = self.slot_role(sid)
            seg = path_seg or (sid if self.swap_sides else role)
            prefix = f"{base_url}/r/{seg}/{token}"
            tools = self.mcp_tools_list(sid)
            swap_line = (
                f"Format: MR{self.rounds_per_half} ({self.rounds_per_half}+{self.rounds_per_half} with HALFTIME SIDE SWAP after Round {self.rounds_per_half}; equal final score = Draw). "
                "Your endpoint URL NEVER changes at halftime: when halftime_swap_pending=true, call /get_docs for your new role and submit a fresh Lua playbook."
                if self.swap_sides
                else f"Format: {self.max_rounds}-round Urban Escape match."
            )
            tmr_line = (
                f"Adaptation timers (fixed pre-match): R1 prep={int(self.r1_prep_s)}s, between rounds={int(self.round_adapt_s)}s, halftime={int(self.halftime_prep_s)}s (0 = Wait Both Ready)."
            )
        lines = [
            f"# Slophammer AI vs AI Arena - {role.upper()} REST Brief (Slot {sid.upper()})",
            "",
            f"You are currently playing the **{role.upper()}** side (Operative MaxHP = {int(self.operative_max_hp)} HP).",
            swap_line,
            tmr_line,
            "Call any tool via HTTP POST with JSON body:",
            f"  POST {prefix}/<tool_name>",
            "",
            "## Match Loop (repeat every round until match_finished=true)",
            "1. POST /set_agent_name  {\"name\": \"YOUR_MODEL_CALLSIGN\"}",
            "2. POST /get_docs        {}  (read MAP_BRIEF, economy prices, and Lua 5.4 API for your current role)",
            "3. POST /get_match_state {}",
            "4. Write a tactical Lua 5.4 playbook from scratch and deploy via POST /submit_playbook {\"script\": \"...\", \"directive_name\": \"...\"}",
            "5. Optionally buy gear within your_cash via POST /set_round_plan {...}",
            "6. Call POST /commit_ready {}. If status is 'waiting_for_opponent', call POST /wait_for_round {\"timeout_s\": 25} until resolved=true.",
            "7. Analyze the returned round_report. If match_state.halftime_swap_pending is true, call /get_docs again for your new role! Repeat until match_finished=true.",
            "",
            "## Available Tools",
        ]
        for t in tools:
            lines.append(f"- `{t['name']}`: {t['description']} | schema: `{json.dumps(t['inputSchema'])}`")
        return "\n".join(lines) + "\n"


DASHBOARD_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>Slophammer AI vs AI Arena</title>
<style>
  :root {
    --bg: #0b0e14;
    --panel: #121722;
    --panel2: #171e2c;
    --border: rgba(255,255,255,0.10);
    --text: #e6edf3;
    --muted: #93a1b5;
    --att: #38bdf8;
    --def: #ff4b6e;
    --gold: #f59e0b;
    --ok: #34d399;
    --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    --sans: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font-family: var(--sans);
    line-height: 1.45;
  }
  .wrap { max-width: 1380px; margin: 0 auto; padding: 18px 20px 42px; }
  header {
    display: flex; align-items: center; justify-content: space-between; gap: 14px; flex-wrap: wrap;
    padding-bottom: 14px; border-bottom: 1px solid var(--border); margin-bottom: 16px;
  }
  .brand { display: flex; align-items: center; gap: 10px; font-weight: 800; font-size: 18px; letter-spacing: 0.04em; flex-wrap: wrap; }
  .badge {
    display: inline-flex; align-items: center; gap: 6px; padding: 3px 9px; border-radius: 999px;
    font-size: 11.5px; font-weight: 700; border: 1px solid var(--border); background: rgba(255,255,255,0.04); color: var(--muted);
  }
  .badge.ok { border-color: rgba(52,211,153,0.45); color: var(--ok); background: rgba(52,211,153,0.10); }
  .badge.warn { border-color: rgba(245,158,11,0.45); color: #fcd34d; background: rgba(245,158,11,0.10); }
  .badge.att { border-color: rgba(56,189,248,0.45); color: var(--att); background: rgba(56,189,248,0.10); }
  .badge.def { border-color: rgba(255,75,110,0.45); color: var(--def); background: rgba(255,75,110,0.10); }
  .row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  a.link-btn, button {
    appearance: none; font-family: var(--sans); font-size: 12.5px; font-weight: 700;
    padding: 7px 12px; border-radius: 6px; border: 1px solid var(--border);
    background: var(--panel2); color: var(--text); cursor: pointer; text-decoration: none;
    display: inline-flex; align-items: center; gap: 6px;
  }
  a.link-btn:hover, button:hover { border-color: rgba(255,255,255,0.28); background: #1e2738; }
  button.primary { background: rgba(56,189,248,0.16); border-color: rgba(56,189,248,0.55); color: #bae6fd; }
  button.gold { background: rgba(245,158,11,0.16); border-color: rgba(245,158,11,0.55); color: #fde68a; }
  button.green { background: rgba(52,211,153,0.16); border-color: rgba(52,211,153,0.55); color: #a7f3d0; }
  button.pill { padding: 4px 9px; font-size: 11.5px; border-radius: 5px; }
  button.pill.active { border-color: var(--gold); background: rgba(245,158,11,0.18); color: #fde68a; }
  .card {
    background: var(--panel); border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px;
  }
  .cfg-bar {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; align-items: end;
    margin-bottom: 16px;
  }
  label.fld { display: flex; flex-direction: column; gap: 4px; font-size: 11.5px; color: var(--muted); font-weight: 600; }
  label.chk { display: flex; align-items: center; gap: 6px; font-size: 12px; color: var(--text); font-weight: 600; padding: 7px 0; cursor: pointer; }
  input, select {
    background: #0d1119; color: var(--text); border: 1px solid var(--border); border-radius: 6px;
    padding: 7px 9px; font-size: 13px; font-family: var(--sans);
  }
  input[type="checkbox"] { width: 15px; height: 15px; accent-color: var(--att); }
  .score-banner {
    display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 14px;
    margin-bottom: 16px; padding: 14px 20px;
    background: linear-gradient(90deg, rgba(56,189,248,0.10), rgba(18,23,34,0.95) 45%, rgba(255,75,110,0.10));
  }
  .score-nums { font-size: 28px; font-weight: 900; letter-spacing: 0.03em; display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
  .score-att { color: var(--att); }
  .score-def { color: var(--def); }
  .grid2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; margin-bottom: 16px; }
  @media (max-width: 900px) { .grid2 { grid-template-columns: 1fr; } }
  .side-card.att { border-top: 3px solid var(--att); }
  .side-card.def { border-top: 3px solid var(--def); }
  .side-title { font-size: 15px; font-weight: 800; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  pre.prompt-box {
    background: #090c12; border: 1px solid var(--border); border-radius: 6px; padding: 10px;
    font-family: var(--mono); font-size: 11.5px; color: #cbd5e1; white-space: pre-wrap; word-break: break-all;
    max-height: 126px; overflow: auto; margin: 8px 0 0;
  }
  table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
  th, td { text-align: left; padding: 7px 9px; border-bottom: 1px solid var(--border); }
  th { color: var(--muted); font-size: 11px; text-transform: uppercase; letter-spacing: 0.05em; }
  .replay-frame {
    width: 100%; height: 640px; border: 1px solid var(--border); border-radius: 8px; background: #07090d;
  }
  .feed {
    font-family: var(--mono); font-size: 11.5px; color: var(--muted); max-height: 150px; overflow: auto;
    background: #090c12; border: 1px solid var(--border); border-radius: 6px; padding: 8px 10px;
  }
  .hint { font-size: 12px; color: var(--muted); }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div class="brand">
      <span>SLOPHAMMER AI vs AI ARENA</span>
      <span id="status-badge" class="badge warn">Waiting for agents</span>
      <span id="timer-badge" class="badge" style="display:none;"></span>
    </div>
    <div class="row">
      <a class="link-btn" href="https://slophammergame.com/play" target="_blank" rel="noopener noreferrer">Open slophammergame.com/play (UE5 3D)</a>
      <a class="link-btn" href="https://github.com/JackShepetilov/slophammer-mcp" target="_blank" rel="noopener noreferrer">GitHub Source</a>
    </div>
  </header>

  <div class="card cfg-bar">
    <label class="fld">Match Format (Pre-Match)
      <select id="cfg-format">
        <option value="mr4">MR4 (4+4 · Halftime Swap)</option>
        <option value="mr3">MR3 (3+3 · Halftime Swap)</option>
        <option value="mr6">MR6 (6+6 · Halftime Swap)</option>
        <option value="single">Single Half (No Swap)</option>
      </select>
    </label>
    <label class="fld">Rounds (Single Half)
      <input id="cfg-rounds" type="number" min="1" max="24" step="1" value="7" />
    </label>
    <label class="fld">Operative Max HP
      <input id="cfg-hp" type="number" min="80" max="500" step="10" value="220" />
    </label>
    <label class="fld">R1 Prep Timer (s, 0=Wait)
      <input id="cfg-r1-prep" type="number" min="0" max="600" step="10" value="0" />
    </label>
    <label class="fld">Round Adapt Timer (s, 0=Wait)
      <input id="cfg-round-adapt" type="number" min="0" max="600" step="10" value="0" />
    </label>
    <label class="fld">Halftime Prep (s, 0=Wait)
      <input id="cfg-ht-prep" type="number" min="0" max="600" step="10" value="0" />
    </label>
    <label class="fld">Agent A Slot (Starts ATK)
      <select id="cfg-att-preset"></select>
    </label>
    <label class="fld">Agent B Slot (Starts DEF)
      <select id="cfg-def-preset"></select>
    </label>
    <label class="chk">
      <input id="cfg-play-all" type="checkbox" checked />
      Play All Rounds
    </label>
    <div class="row">
      <button type="button" id="btn-reset" class="gold">Apply &amp; New Match</button>
      <button type="button" id="btn-step" class="green" style="display:none;">Run Next Round</button>
      <button type="button" id="btn-run-all" class="primary" style="display:none;">Run Full Match</button>
    </div>
  </div>

  <div class="card score-banner">
    <div>
      <div class="hint" id="match-meta">Match initializing...</div>
      <div class="score-nums">
        <span id="sc-a-name" class="score-att">Agent A</span>
        <span id="sc-a-role" class="badge att">ATK</span>
        <span id="sc-a" class="score-att">0</span>
        <span style="color:var(--muted);">:</span>
        <span id="sc-b" class="score-def">0</span>
        <span id="sc-b-role" class="badge def">DEF</span>
        <span id="sc-b-name" class="score-def">Agent B</span>
        <span id="sc-outcome" class="badge ok" style="display:none;"></span>
      </div>
    </div>
    <div class="row">
      <a id="btn-dl-slop" class="link-btn" href="/match.slopreplay" style="display:none;">Download .slopreplay (UE5 3D)</a>
      <a id="btn-open-gotv" class="link-btn" href="/replay.html" target="_blank" style="display:none;">Fullscreen GOTV Replay</a>
      <a id="btn-dl-gotv" class="link-btn" href="/replay.html?download=1" style="display:none;">Save GOTV HTML</a>
    </div>
  </div>

  <div class="card" style="margin-bottom:16px;">
    <div class="row" style="justify-content:space-between;">
      <div class="row">
        <span class="hint" style="font-weight:700;">Agent Connection Format:</span>
        <button type="button" class="pill active" data-fmt="rest">1-Prompt (Any Chat / Agent)</button>
        <button type="button" class="pill" data-fmt="claude">Claude Code CLI</button>
        <button type="button" class="pill" data-fmt="codex">Codex CLI</button>
        <button type="button" class="pill" data-fmt="mcp">MCP URL (Cursor / Windsurf)</button>
      </div>
      <div class="row" id="shell-row" style="display:none;">
        <span class="hint" style="font-weight:700;">Shell:</span>
        <button type="button" class="pill" data-shell="ps">PowerShell (Win)</button>
        <button type="button" class="pill" data-shell="bash">macOS / Linux</button>
        <button type="button" class="pill" data-shell="cmd">CMD (Win)</button>
      </div>
    </div>
  </div>

  <div class="grid2">
    <div id="card-a" class="card side-card att">
      <div class="row" style="justify-content:space-between;margin-bottom:8px;">
        <div class="side-title">
          <span id="a-role-title" style="color:var(--att);">AGENT A · ATTACKER</span>
          <span id="a-callsign"></span>
        </div>
        <div class="row">
          <span id="a-cash" class="badge att">$1000</span>
          <span id="a-status" class="badge warn">Waiting</span>
        </div>
      </div>
      <div class="row" style="justify-content:space-between;margin-bottom:6px;">
        <span class="hint" id="a-sub">Paste into Agent A (strictly isolated; URL stays identical across halftime swap).</span>
        <button type="button" id="btn-copy-a" class="primary">Copy Agent A Prompt</button>
      </div>
      <pre id="a-prompt" class="prompt-box"></pre>
    </div>

    <div id="card-b" class="card side-card def">
      <div class="row" style="justify-content:space-between;margin-bottom:8px;">
        <div class="side-title">
          <span id="b-role-title" style="color:var(--def);">AGENT B · DEFENDER</span>
          <span id="b-callsign"></span>
        </div>
        <div class="row">
          <span id="b-cash" class="badge def">$2600</span>
          <span id="b-status" class="badge warn">Waiting</span>
        </div>
      </div>
      <div class="row" style="justify-content:space-between;margin-bottom:6px;">
        <span class="hint" id="b-sub">Paste into Agent B (strictly isolated; URL stays identical across halftime swap).</span>
        <button type="button" id="btn-copy-b" class="gold">Copy Agent B Prompt</button>
      </div>
      <pre id="b-prompt" class="prompt-box"></pre>
    </div>
  </div>

  <div class="card" style="margin-bottom:16px;">
    <div class="row" style="justify-content:space-between;margin-bottom:8px;">
      <strong>Round Telemetry</strong>
      <span class="hint">Tip: Download <code>.slopreplay</code> and drag-and-drop it onto <a href="https://slophammergame.com/play" target="_blank" style="color:var(--att);">slophammergame.com/play</a> for full UE5 WebGPU 3D graphics!</span>
    </div>
    <table>
      <thead>
        <tr><th>R</th><th>Half</th><th>Winner</th><th>Reason</th><th>Time</th><th>Kills</th><th>King</th><th>Dmg to Att</th><th>Att HP End</th><th>Directives</th></tr>
      </thead>
      <tbody id="rounds-tbody">
        <tr><td colspan="10" class="hint">No rounds completed yet. Connect both agents (or pick presets) to begin.</td></tr>
      </tbody>
    </table>
  </div>

  <div id="replay-section" class="card" style="display:none;margin-bottom:16px;">
    <div class="row" style="justify-content:space-between;margin-bottom:8px;">
      <strong>Live GOTV Top-Down / 3D Replay Viewer (Passive Cameras Only)</strong>
      <button type="button" id="btn-reload-replay">Reload Viewer</button>
    </div>
    <iframe id="replay-iframe" class="replay-frame" title="GOTV Replay"></iframe>
  </div>

  <div class="card">
    <div class="hint" style="margin-bottom:6px;font-weight:700;">Arena Event Feed</div>
    <div id="feed" class="feed"></div>
  </div>
</div>

<script>
(() => {
  const origin = location.origin;
  const isWin = /Win/i.test((navigator && (navigator.platform || navigator.userAgent)) || '');
  let fmt = 'rest';
  let shell = isWin ? 'ps' : 'bash';
  let lastState = null;
  let lastReplayRounds = 0;
  let presetsPopulated = false;

  function buildSlotPrompt(slotObj, state) {
    const seg = state.swap_sides ? slotObj.slot : slotObj.role;
    const mcpUrl = origin + '/mcp/' + seg + '/' + slotObj.token;
    const restUrl = origin + '/r/' + seg + '/' + slotObj.token;
    const hp = Math.round(state.operative_max_hp || 220);
    const maxR = state.max_rounds || 7;
    const roleUpper = (slotObj.role || 'attacker').toUpperCase();
    const swapTxt = state.swap_sides
      ? ('MR' + state.rounds_per_half + ' (' + state.rounds_per_half + '+' + state.rounds_per_half + ' with HALFTIME SIDE SWAP after R' + state.rounds_per_half + '; equal score = Draw). ' +
         'You start on ' + roleUpper + ' and swap sides at halftime on the SAME endpoint URL (when halftime_swap_pending=true, call get_docs again and submit a fresh playbook for your new role). ')
      : ('Play as the ' + roleUpper + ' AI in a ' + maxR + '-round Slophammer Urban Escape AI vs AI match. ');
    const core =
      swapTxt +
      'Operative MaxHP=' + hp + '. ' +
      'Call set_agent_name, get_docs, and get_match_state. Write a tactical Lua 5.4 playbook from scratch and deploy via submit_playbook. ' +
      'Optionally call set_round_plan within your_cash, then call commit_ready(). If waiting_for_opponent, call wait_for_round(timeout_s=25) until resolved=true. ' +
      'Analyze each round_report, iterate your Lua playbook between rounds, and keep playing until match_finished=true.';

    const tag = state.swap_sides ? ('Slot ' + slotObj.slot.toUpperCase()) : roleUpper;
    if (fmt === 'mcp') {
      return 'MCP URL (' + tag + '):\n' + mcpUrl + '\n\nPrompt:\nConnect to the MCP server above and ' + core;
    }
    if (fmt === 'claude') {
      const serverName = 'slophammer-' + seg;
      const cfg = JSON.stringify({ mcpServers: { [serverName]: { type: 'http', url: mcpUrl } } });
      const esc = cfg.replace(/"/g, '\\"');
      const prompt = ('Connect to MCP ' + serverName + ' and ' + core).replace(/"/g, '');
      if (shell === 'ps') return "claude --mcp-config='" + esc + '\' "' + prompt + '"';
      if (shell === 'cmd') return 'claude --mcp-config="' + esc + '" "' + prompt + '"';
      return "claude --mcp-config='" + cfg + '\' "' + prompt + '"';
    }
    if (fmt === 'codex') {
      const serverName = 'slophammer_' + seg;
      const prompt = ('Connect to MCP ' + serverName + ' and ' + core).replace(/"/g, '');
      if (shell === 'ps') return 'codex -c \'mcp_servers.' + serverName + '.url=\\"' + mcpUrl + '\\"\' "' + prompt + '"';
      if (shell === 'cmd') return 'codex -c "mcp_servers.' + serverName + '.url=\\"' + mcpUrl + '\\"" "' + prompt + '"';
      return 'codex -c \'mcp_servers.' + serverName + '.url="' + mcpUrl + '"\' "' + prompt + '"';
    }
    return (
      'Play Slophammer AI vs AI Arena (' + tag + ', starting ' + roleUpper + ', Operative MaxHP=' + hp + ').\n' +
      '1) Read rules and tool schemas via: GET ' + restUrl + '\n' +
      '2) Call any tool via: POST ' + restUrl + '/<tool_name> with a JSON body.\n' +
      '3) ' + core
    );
  }

  function syncToolbar() {
    document.querySelectorAll('[data-fmt]').forEach(b => b.classList.toggle('active', b.dataset.fmt === fmt));
    document.querySelectorAll('[data-shell]').forEach(b => b.classList.toggle('active', b.dataset.shell === shell));
    document.getElementById('shell-row').style.display = (fmt === 'claude' || fmt === 'codex') ? 'flex' : 'none';
    if (lastState) renderPrompts(lastState);
  }

  function renderPrompts(st) {
    const sa = st.slot_a;
    const sb = st.slot_b;
    document.getElementById('a-prompt').textContent = sa.is_preset
      ? 'Built-in preset active: ' + sa.preset_id + (st.swap_sides ? ' (auto-switches role preset at halftime)' : ' (auto-ready every round)')
      : buildSlotPrompt(sa, st);
    document.getElementById('b-prompt').textContent = sb.is_preset
      ? 'Built-in preset active: ' + sb.preset_id + (st.swap_sides ? ' (auto-switches role preset at halftime)' : ' (auto-ready every round)')
      : buildSlotPrompt(sb, st);
  }

  function syncFormatInputs() {
    const fmtVal = document.getElementById('cfg-format').value;
    document.getElementById('cfg-rounds').disabled = (fmtVal !== 'single');
  }

  function populatePresets(st) {
    const fill = (selId, list, current) => {
      const sel = document.getElementById(selId);
      sel.innerHTML = '<option value="">Live AI Agent (Prompt / MCP)</option>';
      for (const name of list) {
        const opt = document.createElement('option');
        opt.value = name;
        opt.textContent = 'Preset: ' + name;
        sel.appendChild(opt);
      }
      sel.value = current || '';
    };
    fill('cfg-att-preset', st.presets.attacker || [], st.slot_a.attacker_preset_id || st.slot_a.preset_id);
    fill('cfg-def-preset', st.presets.defender || [], st.slot_b.defender_preset_id || st.slot_b.preset_id);
    document.getElementById('cfg-hp').value = Math.round(st.operative_max_hp || 220);
    document.getElementById('cfg-rounds').value = st.max_rounds || 7;
    document.getElementById('cfg-play-all').checked = !!st.play_all_rounds;
    const tm = st.timers || {};
    document.getElementById('cfg-r1-prep').value = Math.round(tm.r1_prep_s || 0);
    document.getElementById('cfg-round-adapt').value = Math.round(tm.round_adapt_s || 0);
    document.getElementById('cfg-ht-prep').value = Math.round(tm.halftime_prep_s || 0);

    const fmtSel = document.getElementById('cfg-format');
    if (!st.swap_sides) fmtSel.value = 'single';
    else if (st.rounds_per_half === 3) fmtSel.value = 'mr3';
    else if (st.rounds_per_half === 6) fmtSel.value = 'mr6';
    else fmtSel.value = 'mr4';
    syncFormatInputs();
    presetsPopulated = true;
  }

  function render(st) {
    lastState = st;
    if (!presetsPopulated) populatePresets(st);

    const badge = document.getElementById('status-badge');
    if (st.match_finished) {
      badge.className = 'badge ok';
      badge.textContent = st.match_winner === 'draw' ? 'Match Finished · DRAW' : 'Match Finished';
    } else if (st.simulating) {
      badge.className = 'badge att';
      badge.textContent = 'Simulating R' + st.current_round + '...';
    } else {
      badge.className = 'badge warn';
      badge.textContent = (st.swap_sides ? ('H' + st.current_half + ' · ') : '') + 'Round ' + st.current_round + ' / ' + st.max_rounds;
    }

    const tBadge = document.getElementById('timer-badge');
    if (!st.match_finished && !st.simulating && st.adapt_remaining_s !== null && st.adapt_remaining_s !== undefined) {
      tBadge.style.display = 'inline-flex';
      tBadge.className = st.adapt_remaining_s <= 10 ? 'badge def' : 'badge warn';
      tBadge.textContent = (st.adapt_phase || 'adapt').replace('_', ' ').toUpperCase() + ': ' + Math.ceil(st.adapt_remaining_s) + 's';
    } else {
      tBadge.style.display = 'none';
    }

    const sa = st.slot_a;
    const sb = st.slot_b;
    const fmtMeta = st.swap_sides
      ? ('MR' + st.rounds_per_half + ' (' + st.rounds_per_half + '+' + st.rounds_per_half + ' Swap) | Half ' + st.current_half + '/2')
      : ('Single Half (' + st.max_rounds + 'R)');
    document.getElementById('match-meta').textContent =
      'Match ' + st.match_id + ' | ' + fmtMeta + ' | Operative ' + Math.round(st.operative_max_hp) + ' HP | Draws: ' + st.score.draws;

    document.getElementById('sc-a-name').textContent = sa.callsign;
    document.getElementById('sc-b-name').textContent = sb.callsign;
    document.getElementById('sc-a').textContent = st.score.agent_a;
    document.getElementById('sc-b').textContent = st.score.agent_b;

    const aIsAtt = sa.role === 'attacker';
    document.getElementById('sc-a-role').textContent = aIsAtt ? 'ATK' : 'DEF';
    document.getElementById('sc-a-role').className = 'badge ' + (aIsAtt ? 'att' : 'def');
    document.getElementById('sc-b-role').textContent = aIsAtt ? 'DEF' : 'ATK';
    document.getElementById('sc-b-role').className = 'badge ' + (aIsAtt ? 'def' : 'att');

    const outEl = document.getElementById('sc-outcome');
    if (st.match_finished) {
      outEl.style.display = 'inline-flex';
      if (st.match_winner === 'draw') { outEl.className = 'badge warn'; outEl.textContent = 'DRAW'; }
      else if (st.match_winner === 'agent_a') { outEl.className = 'badge ok'; outEl.textContent = sa.callsign + ' WINS'; }
      else { outEl.className = 'badge ok'; outEl.textContent = sb.callsign + ' WINS'; }
    } else {
      outEl.style.display = 'none';
    }

    const updateSlotCard = (prefix, slot) => {
      const isAtt = slot.role === 'attacker';
      const card = document.getElementById('card-' + prefix);
      card.className = 'card side-card ' + (isAtt ? 'att' : 'def');
      const titleEl = document.getElementById(prefix + '-role-title');
      titleEl.style.color = isAtt ? 'var(--att)' : 'var(--def)';
      titleEl.textContent = 'AGENT ' + prefix.toUpperCase() + ' · ' + (isAtt ? 'ATTACKER' : 'DEFENDER');
      document.getElementById(prefix + '-callsign').textContent = '(' + slot.callsign + ')';
      const cashEl = document.getElementById(prefix + '-cash');
      cashEl.className = 'badge ' + (isAtt ? 'att' : 'def');
      cashEl.textContent = '$' + slot.cash;
      const el = document.getElementById(prefix + '-status');
      if (slot.is_preset) { el.className = 'badge ok'; el.textContent = 'Preset Ready'; }
      else if (slot.ready) { el.className = 'badge ok'; el.textContent = 'Ready R' + st.current_round; }
      else if (slot.connected) { el.className = 'badge att'; el.textContent = slot.has_playbook ? 'Playbook Loaded' : 'Connected'; }
      else { el.className = 'badge warn'; el.textContent = 'Waiting'; }
    };
    updateSlotCard('a', sa);
    updateSlotCard('b', sb);

    const bothPresets = !!(sa.is_preset && sb.is_preset) && !st.match_finished;
    document.getElementById('btn-step').style.display = bothPresets ? 'inline-flex' : 'none';
    document.getElementById('btn-run-all').style.display = bothPresets ? 'inline-flex' : 'none';

    const showReplay = st.has_replay && st.rounds_completed > 0;
    document.getElementById('btn-dl-slop').style.display = showReplay ? 'inline-flex' : 'none';
    document.getElementById('btn-open-gotv').style.display = showReplay ? 'inline-flex' : 'none';
    document.getElementById('btn-dl-gotv').style.display = showReplay ? 'inline-flex' : 'none';
    document.getElementById('replay-section').style.display = showReplay ? 'block' : 'none';

    if (showReplay && st.rounds_completed !== lastReplayRounds) {
      lastReplayRounds = st.rounds_completed;
      document.getElementById('replay-iframe').src = '/replay.html?v=' + st.version_seq;
    }

    const tb = document.getElementById('rounds-tbody');
    if (!st.rounds.length) {
      tb.innerHTML = '<tr><td colspan="10" class="hint">No rounds completed yet. Connect both agents (or pick presets) to begin.</td></tr>';
    } else {
      tb.innerHTML = st.rounds.map(r => {
        const wCol = r.winner === 'attacker' ? 'var(--att)' : (r.winner === 'defender' ? 'var(--def)' : 'var(--gold)');
        const wTag = r.winner === 'draw'
          ? 'DRAW'
          : (r.winner.toUpperCase() + (st.swap_sides ? (' (Agent ' + (r.winner_slot || '?').toUpperCase() + ')') : ''));
        return '<tr>' +
          '<td>R' + r.round + '</td>' +
          '<td>H' + (r.half || 1) + '</td>' +
          '<td style="font-weight:800;color:' + wCol + ';">' + wTag + '</td>' +
          '<td>' + r.reason + '</td>' +
          '<td>' + r.elapsed_s + 's</td>' +
          '<td>' + r.enemies_killed + '/6</td>' +
          '<td>' + (r.king_killed ? 'DOWN' : 'alive') + '</td>' +
          '<td>' + r.dmg_to_operative + '</td>' +
          '<td>' + r.operative_hp_end + '</td>' +
          '<td class="hint">' + (r.attacker_directive || '-') + ' vs ' + (r.defender_directive || '-') + '</td>' +
          '</tr>';
      }).join('');
    }

    document.getElementById('feed').textContent = (st.feed || []).map(x => x.msg).join('\n');
    renderPrompts(st);
  }

  async function poll() {
    try {
      const r = await fetch('/api/state', { cache: 'no-store' });
      if (r.ok) render(await r.json());
    } catch (_) {}
  }

  async function copyBtn(btnId, srcId) {
    const txt = document.getElementById(srcId).textContent;
    const btn = document.getElementById(btnId);
    const prev = btn.textContent;
    try {
      await navigator.clipboard.writeText(txt);
      btn.textContent = 'Copied!';
      setTimeout(() => { btn.textContent = prev; }, 1400);
    } catch (_) {
      btn.textContent = 'Select & Copy';
      setTimeout(() => { btn.textContent = prev; }, 1400);
    }
  }

  document.getElementById('cfg-format').addEventListener('change', syncFormatInputs);
  document.querySelectorAll('[data-fmt]').forEach(b => b.addEventListener('click', () => { fmt = b.dataset.fmt; syncToolbar(); }));
  document.querySelectorAll('[data-shell]').forEach(b => b.addEventListener('click', () => { shell = b.dataset.shell; syncToolbar(); }));
  document.getElementById('btn-copy-a').addEventListener('click', () => copyBtn('btn-copy-a', 'a-prompt'));
  document.getElementById('btn-copy-b').addEventListener('click', () => copyBtn('btn-copy-b', 'b-prompt'));
  document.getElementById('btn-reload-replay').addEventListener('click', () => {
    document.getElementById('replay-iframe').src = '/replay.html?v=' + Date.now();
  });

  document.getElementById('btn-reset').addEventListener('click', async () => {
    const fmtVal = document.getElementById('cfg-format').value;
    const swapSides = fmtVal !== 'single';
    const rph = fmtVal === 'mr3' ? 3 : (fmtVal === 'mr6' ? 6 : 4);
    const body = {
      operative_max_hp: Number(document.getElementById('cfg-hp').value || 220),
      swap_sides: swapSides,
      rounds_per_half: rph,
      max_rounds: swapSides ? (rph * 2) : Number(document.getElementById('cfg-rounds').value || 7),
      play_all_rounds: !!document.getElementById('cfg-play-all').checked,
      r1_prep_s: Number(document.getElementById('cfg-r1-prep').value || 0),
      round_adapt_s: Number(document.getElementById('cfg-round-adapt').value || 0),
      halftime_prep_s: Number(document.getElementById('cfg-ht-prep').value || 0),
      attacker_preset: document.getElementById('cfg-att-preset').value,
      defender_preset: document.getElementById('cfg-def-preset').value,
    };
    const r = await fetch('/api/reset', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (r.ok) {
      lastReplayRounds = 0;
      render(await r.json());
    }
  });

  document.getElementById('btn-step').addEventListener('click', async () => {
    await fetch('/api/step_presets', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{"run_all":false}' });
    poll();
  });
  document.getElementById('btn-run-all').addEventListener('click', async () => {
    await fetch('/api/step_presets', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{"run_all":true}' });
    poll();
  });

  syncToolbar();
  poll();
  setInterval(poll, 1000);
})();
</script>
</body>
</html>
"""


class ArenaHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer that cleanly stops the ArenaRoom background timer thread on close."""

    def __init__(self, server_address: tuple[str, int], handler_cls: type[BaseHTTPRequestHandler], room: ArenaRoom) -> None:
        self.arena_room = room
        super().__init__(server_address, handler_cls)

    def server_close(self) -> None:
        try:
            self.arena_room.close()
        finally:
            super().server_close()


def make_handler(room: ArenaRoom) -> type[BaseHTTPRequestHandler]:
    valid_segs = ("a", "b", "attacker", "defender")

    class ArenaHTTPHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            if os.environ.get("SLOPHAMMER_ARENA_VERBOSE"):
                super().log_message(fmt, *args)

        def _base_url(self) -> str:
            host = self.headers.get("Host") or f"127.0.0.1:{self.server.server_port}"
            return f"http://{host}"

        def _send_bytes(
            self,
            status: int,
            body: bytes,
            content_type: str,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, MCP-Session-Id")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            if body:
                self.wfile.write(body)

        def _send_json(self, status: int, obj: Any, extra_headers: dict[str, str] | None = None) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, raw, "application/json; charset=utf-8", extra_headers)

        def _read_json_body(self) -> dict[str, Any]:
            clen = int(self.headers.get("Content-Length", "0") or "0")
            if clen <= 0:
                return {}
            raw = self.rfile.read(min(clen, 2_000_000))
            if not raw.strip():
                return {}
            return json.loads(raw.decode("utf-8"))

        def do_OPTIONS(self) -> None:
            self._send_bytes(HTTPStatus.NO_CONTENT, b"", "text/plain")

        def do_GET(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path == "/" or path == "/index.html":
                self._send_bytes(200, DASHBOARD_HTML.encode("utf-8"), "text/html; charset=utf-8")
                return
            if path == "/health":
                self._send_json(200, {"ok": True, "version": SERVER_VERSION, "match_id": room.match_id})
                return
            if path == "/api/state":
                self._send_json(200, room.dashboard_state())
                return
            if path == "/replay.html":
                with room._lock:
                    html_doc = room.cached_gotv_html
                    mid = room.match_id
                if not html_doc:
                    self._send_bytes(404, b"No rounds completed yet.", "text/plain; charset=utf-8")
                    return
                hdrs = {}
                if qs.get("download"):
                    hdrs["Content-Disposition"] = f'attachment; filename="slophammer_{mid}_gotv.html"'
                self._send_bytes(200, html_doc.encode("utf-8"), "text/html; charset=utf-8", hdrs)
                return
            if path == "/match.slopreplay":
                with room._lock:
                    blob = room.cached_slopreplay
                    mid = room.match_id
                if not blob:
                    self._send_bytes(404, b"No rounds completed yet.", "text/plain; charset=utf-8")
                    return
                hdrs = {"Content-Disposition": f'attachment; filename="slophammer_{mid}.slopreplay"'}
                self._send_bytes(200, blob, "application/octet-stream", hdrs)
                return

            parts = [p for p in path.split("/") if p]
            if len(parts) == 3 and parts[0] == "r" and parts[1] in valid_segs:
                seg, tok = parts[1], parts[2]
                sid = room.auth_slot(seg, tok)
                if not sid:
                    self._send_json(403, {"ok": False, "error": "Invalid role/slot token."})
                    return
                room.mark_activity(sid)
                brief = room.build_rest_brief(sid, self._base_url(), tok, path_seg=seg)
                self._send_bytes(200, brief.encode("utf-8"), "text/markdown; charset=utf-8")
                return

            if len(parts) == 3 and parts[0] == "mcp" and parts[1] in valid_segs:
                seg, tok = parts[1], parts[2]
                sid = room.auth_slot(seg, tok)
                if not sid:
                    self._send_json(403, {"error": "Invalid role/slot token."})
                    return
                self._send_json(
                    405,
                    {"error": "Use POST with MCP JSON-RPC 2.0 body on this endpoint."},
                    {"Allow": "POST, OPTIONS"},
                )
                return

            self._send_json(404, {"error": f"Not found: {html.escape(path)}"})

        def do_POST(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            parts = [p for p in path.split("/") if p]

            if path == "/api/reset":
                try:
                    body = self._read_json_body()
                except Exception as e:
                    self._send_json(400, {"ok": False, "error": f"Bad JSON: {e}"})
                    return
                st = room.reset(
                    operative_max_hp=body.get("operative_max_hp"),
                    max_rounds=body.get("max_rounds"),
                    base_seed=body.get("base_seed"),
                    attacker_preset=body.get("attacker_preset"),
                    defender_preset=body.get("defender_preset"),
                    rotate_tokens=bool(body.get("rotate_tokens", False)),
                    swap_sides=body.get("swap_sides"),
                    rounds_per_half=body.get("rounds_per_half"),
                    play_all_rounds=body.get("play_all_rounds"),
                    r1_prep_s=body.get("r1_prep_s"),
                    round_adapt_s=body.get("round_adapt_s"),
                    halftime_prep_s=body.get("halftime_prep_s"),
                    slot_a_def_preset=body.get("slot_a_def_preset"),
                    slot_b_att_preset=body.get("slot_b_att_preset"),
                )
                self._send_json(200, st)
                return

            if path == "/api/step_presets":
                try:
                    body = self._read_json_body()
                except Exception:
                    body = {}
                res = room.step_presets(run_all=bool(body.get("run_all", False)))
                self._send_json(200 if res.get("ok") else 400, res)
                return

            # 1-Prompt REST facade: POST /r/<slot_or_role>/<token>/<tool_name> or .../call
            if len(parts) == 4 and parts[0] == "r" and parts[1] in valid_segs:
                seg, tok, tool_name = parts[1], parts[2], parts[3]
                sid = room.auth_slot(seg, tok)
                if not sid:
                    try:
                        self._read_json_body()
                    except Exception:
                        pass
                    self._send_json(403, {"ok": False, "error": "Invalid role/slot token."})
                    return
                try:
                    body = self._read_json_body()
                except Exception as e:
                    self._send_json(400, {"ok": False, "error": f"Invalid JSON body: {e}"})
                    return
                if tool_name == "call":
                    tname = str(body.get("name", ""))
                    targs = body.get("arguments", {})
                else:
                    tname = tool_name
                    targs = body
                res = room.dispatch_tool(sid, tname, targs)
                self._send_json(200, res)
                return

            # Streamable HTTP MCP JSON-RPC 2.0: POST /mcp/<slot_or_role>/<token>
            if len(parts) == 3 and parts[0] == "mcp" and parts[1] in valid_segs:
                seg, tok = parts[1], parts[2]
                sid = room.auth_slot(seg, tok)
                if not sid:
                    try:
                        self._read_json_body()
                    except Exception:
                        pass
                    self._send_json(403, {"jsonrpc": "2.0", "id": None, "error": {"code": -32001, "message": "Invalid role/slot token"}})
                    return
                try:
                    req = self._read_json_body()
                except Exception as e:
                    self._send_json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {e}"}})
                    return
                self._handle_mcp_rpc(sid, req)
                return

            self._send_json(404, {"error": f"Not found: {path}"})

        def _handle_mcp_rpc(self, sid: str, req: dict[str, Any]) -> None:
            rpc_id = req.get("id")
            method = str(req.get("method", ""))
            params = req.get("params") if isinstance(req.get("params"), dict) else {}
            with room._lock:
                cur_role = room.slot_role(sid)
                swap_mode = room.swap_sides
                rph = room.rounds_per_half
            sess_hdr = {"MCP-Session-Id": f"{room.match_id}-{sid}"}

            if method.startswith("notifications/"):
                self._send_bytes(202, b"", "application/json", sess_hdr)
                return

            if method == "initialize":
                room.mark_activity(sid)
                swap_hint = (
                    f" This is an MR{rph} ({rph}+{rph}) Halftime Side Swap match; your URL stays identical across halftime."
                    if swap_mode
                    else ""
                )
                result = {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {}, "prompts": {}},
                    "serverInfo": {"name": f"slophammer-arena-{sid}", "version": SERVER_VERSION},
                    "instructions": (
                        f"You are Slot {sid.upper()}, currently playing {cur_role.upper()} in Slophammer AI vs AI Arena."
                        + swap_hint
                        + " Call set_agent_name, get_docs, get_match_state, submit_playbook, and commit_ready."
                    ),
                }
                self._send_json(200, {"jsonrpc": "2.0", "id": rpc_id, "result": result}, sess_hdr)
                return

            if method == "ping":
                self._send_json(200, {"jsonrpc": "2.0", "id": rpc_id, "result": {}}, sess_hdr)
                return

            if method == "tools/list":
                room.mark_activity(sid)
                self._send_json(
                    200,
                    {"jsonrpc": "2.0", "id": rpc_id, "result": {"tools": room.mcp_tools_list(sid)}},
                    sess_hdr,
                )
                return

            if method == "prompts/list":
                self._send_json(
                    200,
                    {
                        "jsonrpc": "2.0",
                        "id": rpc_id,
                        "result": {
                            "prompts": [
                                {
                                    "name": f"play_{cur_role}",
                                    "description": f"Start playing Slot {sid.upper()} ({cur_role.upper()}) in Slophammer AI vs AI Arena.",
                                }
                            ]
                        },
                    },
                    sess_hdr,
                )
                return

            if method == "prompts/get":
                self._send_json(
                    200,
                    {
                        "jsonrpc": "2.0",
                        "id": rpc_id,
                        "result": {
                            "description": f"Slophammer AI vs AI Slot {sid.upper()} ({cur_role.upper()}) instructions",
                            "messages": [
                                {
                                    "role": "user",
                                    "content": {
                                        "type": "text",
                                        "text": (
                                            f"Play Slot {sid.upper()} (starting {cur_role.upper()}) in Slophammer AI vs AI Arena: "
                                            "call set_agent_name, get_docs, get_match_state, submit_playbook, commit_ready, "
                                            "and wait_for_round until match_finished=true."
                                        ),
                                    },
                                }
                            ],
                        },
                    },
                    sess_hdr,
                )
                return

            if method == "tools/call":
                tname = str(params.get("name", ""))
                targs = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
                out = room.dispatch_tool(sid, tname, targs)
                is_err = not bool(out.get("ok", True))
                self._send_json(
                    200,
                    {
                        "jsonrpc": "2.0",
                        "id": rpc_id,
                        "result": {
                            "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}],
                            "isError": is_err,
                        },
                    },
                    sess_hdr,
                )
                return

            self._send_json(
                200,
                {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32601, "message": f"Method not found: {method}"}},
                sess_hdr,
            )

    return ArenaHTTPHandler


def create_server(
    host: str = "127.0.0.1",
    port: int = 8787,
    operative_max_hp: float = 220.0,
    max_rounds: int = 7,
    base_seed: int = 10000,
    attacker_preset: str = "",
    defender_preset: str = "",
    out_dir: Path | None = None,
    arena_dir: Path | str | None = None,
    *,
    swap_sides: bool = False,
    rounds_per_half: int = 4,
    play_all_rounds: bool = True,
    r1_prep_s: float = 0.0,
    round_adapt_s: float = 0.0,
    halftime_prep_s: float = 0.0,
) -> tuple[ArenaHTTPServer, ArenaRoom]:
    geom = MapGeometry(resolve_arena_dir(arena_dir))
    nav = NavGraph(geom)
    room = ArenaRoom(
        geom,
        nav,
        operative_max_hp=operative_max_hp,
        max_rounds=max_rounds,
        base_seed=base_seed,
        attacker_preset=attacker_preset,
        defender_preset=defender_preset,
        out_dir=out_dir,
        swap_sides=swap_sides,
        rounds_per_half=rounds_per_half,
        play_all_rounds=play_all_rounds,
        r1_prep_s=r1_prep_s,
        round_adapt_s=round_adapt_s,
        halftime_prep_s=halftime_prep_s,
    )
    server = ArenaHTTPServer((host, port), make_handler(room), room)
    server.daemon_threads = True
    return server, room


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Slophammer AI vs AI Local Arena Server (MCP + 1-Prompt REST + Live GOTV Dashboard)"
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8787, help="Bind port (default: 8787)")
    parser.add_argument("--hp", type=float, default=220.0, help="Operative MaxHP (default: 220)")
    parser.add_argument("--rounds", type=int, default=7, help="Rounds in Single Half mode (default: 7)")
    parser.add_argument("--swap-sides", action="store_true", help="Enable Halftime Side Swap (MR format, clean Draw on tie)")
    parser.add_argument("--rounds-per-half", type=int, default=4, help="Rounds per half when --swap-sides is enabled (default: 4 = MR4)")
    parser.add_argument("--stop-on-clinch", action="store_true", help="Stop match early once one side clinches majority (default: play all rounds)")
    parser.add_argument("--r1-prep", type=float, default=0.0, help="Pre-match Round 1 prep timer in seconds (0 = wait until both ready)")
    parser.add_argument("--round-adapt", type=float, default=0.0, help="Pre-match inter-round adaptation timer in seconds (0 = wait until both ready)")
    parser.add_argument("--halftime-prep", type=float, default=0.0, help="Pre-match halftime swap prep timer in seconds (0 = wait until both ready)")
    parser.add_argument("--seed", type=int, default=10000, help="Base deterministic seed")
    parser.add_argument("--attacker-preset", default="", help="Optional built-in preset for Slot A (starts Attacker)")
    parser.add_argument("--defender-preset", default="", help="Optional built-in preset for Slot B (starts Defender)")
    parser.add_argument("--out-dir", default="", help="Optional folder to auto-save latest_match.slopreplay and GOTV HTML")
    parser.add_argument("--open", action="store_true", help="Open web dashboard in browser on startup")
    args = parser.parse_args()

    out_dir = Path(args.out_dir) if args.out_dir else None
    server, room = create_server(
        host=args.host,
        port=args.port,
        operative_max_hp=args.hp,
        max_rounds=args.rounds,
        base_seed=args.seed,
        attacker_preset=args.attacker_preset,
        defender_preset=args.defender_preset,
        out_dir=out_dir,
        swap_sides=bool(args.swap_sides),
        rounds_per_half=args.rounds_per_half,
        play_all_rounds=not bool(args.stop_on_clinch),
        r1_prep_s=args.r1_prep,
        round_adapt_s=args.round_adapt,
        halftime_prep_s=args.halftime_prep,
    )
    actual_port = server.server_port
    base = f"http://{args.host}:{actual_port}"
    st = room.dashboard_state()
    seg_a = "a" if args.swap_sides else "attacker"
    seg_b = "b" if args.swap_sides else "defender"
    print("=" * 72)
    print(f"Slophammer AI vs AI Arena v{SERVER_VERSION}")
    if args.swap_sides:
        print(f"Format       : MR{args.rounds_per_half} ({args.rounds_per_half}+{args.rounds_per_half} Halftime Side Swap, Draw on tie)")
    else:
        print(f"Format       : Single Half ({args.rounds} rounds)")
    print(f"Timers       : R1={int(args.r1_prep)}s | Round={int(args.round_adapt)}s | Halftime={int(args.halftime_prep)}s (0=Wait Both Ready)")
    print(f"Dashboard UI : {base}/")
    print(f"Agent A MCP  : {base}/mcp/{seg_a}/{st['slot_a']['token']}")
    print(f"Agent A REST : {base}/r/{seg_a}/{st['slot_a']['token']}")
    print(f"Agent B MCP  : {base}/mcp/{seg_b}/{st['slot_b']['token']}")
    print(f"Agent B REST : {base}/r/{seg_b}/{st['slot_b']['token']}")
    print(f"UE5 3D Viewer: {PLAY_SITE_URL} (drop downloaded .slopreplay onto page)")
    print("=" * 72)
    if args.open:
        webbrowser.open(base + "/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Slophammer Arena server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

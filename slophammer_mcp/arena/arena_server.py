"""Two-Sided AI vs AI Local Arena Server (MCP + 1-Prompt REST + Live GOTV Dashboard).

Lets any user pit two AI agents against each other locally (or 1 agent vs a built-in
champion preset) in Slophammer Bench Urban Escape (3D collision geometry + Lua 5.4
sandbox), view live Top-Down / 3D GOTV replays in the browser, and export native
UE5 .slopreplay archives playable on https://slophammergame.com/play.

Zero external dependencies beyond `lupa` (Python 3.10+ stdlib HTTP server).
Strict role isolation: Attacker and Defender receive separate capability tokens and
can NEVER inspect each other's Lua scripts, buy plans, or internal logs.

Usage:
    python -m Scripts.ArenaSim.arena_server --port 8787 --hp 220 --open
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
from dataclasses import dataclass, field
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

SERVER_VERSION = "1.0.0"
MCP_PROTOCOL_VERSION = "2024-11-05"
GITHUB_REPO_URL = "https://github.com/JackShepetilov/slophammer-mcp"
PLAY_SITE_URL = "https://slophammergame.com/play"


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
        cost += (
            WEAPONS[wid].price
            + ECONOMY["ai_armor_price"][atier]
            + gcnt * ECONOMY["ai_grenade_price"].get(gtype, 200)
        )
        norm_bots.append(
            {
                "slot": slot,
                "is_king": is_king,
                "role": role,
                "weapon": wid,
                "armor_tier": atier,
                "grenades": gcnt,
                "grenade_type": gtype,
            }
        )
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
        "winner": rep["winner"],
        "winner_side": "attacker" if rep["winner"] == "player" else ("defender" if rep["winner"] == "ai" else "draw"),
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


@dataclass
class SideSlot:
    role: str
    token: str = ""
    callsign: str = ""
    connected: bool = False
    last_seen_ts: float = 0.0
    preset_id: str = ""
    script: str = ""
    directive_name: str = ""
    plan: Any = None
    ready_for_round: int = 0
    ready_round_marker: int = 0
    last_committed_round: int = 0


class ArenaRoom:
    """Thread-safe state machine for one two-sided AI vs AI Urban Escape match."""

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
    ) -> None:
        self.geom = geom
        self.nav = nav
        self.data_dir = geom.arena_dir
        self.presets = discover_presets(self.data_dir)
        self.out_dir = out_dir
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)

        self.match_id = ""
        self.operative_max_hp = float(operative_max_hp)
        self.max_rounds = max(1, min(15, int(max_rounds)))
        self.base_seed = int(base_seed)
        self.current_round = 1
        self.match_finished = False
        self.simulating = False
        self.sim: UrbanEscapeSim = UrbanEscapeSim(
            self.geom, self.nav, operative_max_hp=self.operative_max_hp, seed=self.base_seed, record_replay=True
        )
        self.sides: dict[str, SideSlot] = {}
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
        )

    def _log(self, text: str) -> None:
        self.event_feed.append({"t": round(time.time(), 1), "msg": text})
        if len(self.event_feed) > 80:
            self.event_feed = self.event_feed[-80:]

    def reset(
        self,
        operative_max_hp: float | None = None,
        max_rounds: int | None = None,
        base_seed: int | None = None,
        attacker_preset: str | None = None,
        defender_preset: str | None = None,
        rotate_tokens: bool = False,
    ) -> dict[str, Any]:
        with self._cond:
            if operative_max_hp is not None:
                self.operative_max_hp = max(80.0, min(500.0, float(operative_max_hp)))
            if max_rounds is not None:
                self.max_rounds = max(1, min(15, int(max_rounds)))
            if base_seed is not None:
                self.base_seed = int(base_seed)

            prev_att_tok = self.sides.get("attacker").token if "attacker" in self.sides else ""
            prev_def_tok = self.sides.get("defender").token if "defender" in self.sides else ""
            att_tok = secrets.token_hex(12) if (rotate_tokens or not prev_att_tok) else prev_att_tok
            def_tok = secrets.token_hex(12) if (rotate_tokens or not prev_def_tok) else prev_def_tok

            att_p = attacker_preset if attacker_preset is not None else (
                self.sides["attacker"].preset_id if "attacker" in self.sides else ""
            )
            def_p = defender_preset if defender_preset is not None else (
                self.sides["defender"].preset_id if "defender" in self.sides else ""
            )

            self.match_id = "arena_" + secrets.token_hex(4)
            self.current_round = 1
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

            self.sides = {
                "attacker": SideSlot(role="attacker", token=att_tok, callsign="Attacker AI"),
                "defender": SideSlot(role="defender", token=def_tok, callsign="Defender AI"),
            }
            self._apply_preset("attacker", att_p)
            self._apply_preset("defender", def_p)
            self.version_seq += 1
            self._log(
                f"New match {self.match_id}: {self.max_rounds}R @ {int(self.operative_max_hp)} HP "
                f"(Att={att_p or 'Live Agent'} vs Def={def_p or 'Live Agent'})"
            )
            self._cond.notify_all()
            return self.dashboard_state()

    def _apply_preset(self, role: str, preset_id: str) -> None:
        slot = self.sides[role]
        pid = (preset_id or "").strip()
        if pid and pid in self.presets[role]:
            p = self.presets[role][pid]
            slot.preset_id = pid
            slot.callsign = f"Preset:{pid}"
            slot.script = p.read_text(encoding="utf-8-sig")
            slot.directive_name = pid
            slot.connected = True
            slot.last_seen_ts = time.time()
        else:
            slot.preset_id = ""

    def auth_role(self, role: str, token: str) -> bool:
        with self._lock:
            slot = self.sides.get(role)
            return bool(slot and token and secrets.compare_digest(slot.token, token))

    def mark_activity(self, role: str) -> None:
        with self._lock:
            slot = self.sides[role]
            if not slot.connected:
                self._log(f"{role.capitalize()} agent connected ({slot.callsign})")
            slot.connected = True
            slot.last_seen_ts = time.time()

    def _effective_budget(self, role: str) -> int:
        if role == "attacker":
            return 1000 if self.current_round == 1 else int(self.sim.player_cash)
        if self.current_round == 1:
            return int(ECONOMY["ai_start_cash"])
        return int(self.sim.ai_cash + self.sim.round_stipend)

    def get_docs_text(self, role: str) -> str:
        map_brief = (self.data_dir / "MAP_BRIEF.md").read_text(encoding="utf-8-sig")
        if role == "attacker":
            api_path = self.data_dir / "OPERATIVE_LUA_API.md"
            if not api_path.exists():
                api_path = Path(__file__).resolve().parent / "OPERATIVE_LUA_API.md"
            api_doc = api_path.read_text(encoding="utf-8-sig")
            role_header = (
                "# SLOPHAMMER AI vs AI ARENA - ATTACKER OPERATIVE DOCS\n\n"
                f"Operative MaxHP for this match: {int(self.operative_max_hp)} HP. "
                f"Series length: {self.max_rounds} rounds.\n"
                "Goal: eliminate the King (120 HP) and extract, or eliminate all 6 defenders. Draws score 0.\n"
                "Your standardized aim/recoil controller handles shooting inside FOV, while your Lua 5.4 script "
                "controls navigation, stealth crouch, cover peeking, utility throws, door breaches, terminal hacks, and angles.\n\n"
            )
        else:
            api_doc = (self.data_dir / "LUA_API.md").read_text(encoding="utf-8-sig")
            role_header = (
                "# SLOPHAMMER AI vs AI ARENA - DEFENDER COMMANDER DOCS\n\n"
                f"Opponent Attacker MaxHP for this match: {int(self.operative_max_hp)} HP. "
                f"Series length: {self.max_rounds} rounds.\n"
                "Goal: defend the King (120 HP) and 5 Escorts (100 HP) using crossfires, room lockdowns, "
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

    def get_match_state(self, role: str) -> dict[str, Any]:
        with self._lock:
            me = self.sides[role]
            opp_role = "defender" if role == "attacker" else "attacker"
            opp = self.sides[opp_role]
            my_ready = bool(me.preset_id) or (me.ready_for_round == self.current_round)
            opp_ready = bool(opp.preset_id) or (opp.ready_for_round == self.current_round)
            last_rep = _filter_report_for_role(self.round_reports[-1], role) if self.round_reports else None
            return {
                "match_id": self.match_id,
                "role": role,
                "your_callsign": me.callsign,
                "opponent_callsign": opp.callsign,
                "opponent_is_preset": bool(opp.preset_id),
                "round": self.current_round,
                "rounds_completed": len(self.round_reports),
                "max_rounds": self.max_rounds,
                "match_finished": self.match_finished,
                "simulating": self.simulating,
                "operative_max_hp": self.operative_max_hp,
                "score": {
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
                "last_round_report": last_rep,
            }

    def tool_set_agent_name(self, role: str, name: str) -> dict[str, Any]:
        with self._lock:
            self.mark_activity(role)
            clean = (name or "").strip()[:48]
            if not clean:
                return {"ok": False, "error": "name must be a non-empty string"}
            self.sides[role].callsign = clean
            self._log(f"{role.capitalize()} callsign set to '{clean}'")
            return {"ok": True, "role": role, "callsign": clean}

    def tool_submit_playbook(self, role: str, script: str, directive_name: str = "") -> dict[str, Any]:
        with self._lock:
            self.mark_activity(role)
            if self.sides[role].preset_id:
                return {"ok": False, "error": f"{role} slot is currently controlled by preset '{self.sides[role].preset_id}'."}
            code = str(script or "").strip()
            if not code:
                return {"ok": False, "error": "script must be non-empty Lua 5.4 code."}
            if len(code) > 120_000:
                return {"ok": False, "error": "script exceeds 120 KB size limit."}
            vm = SandboxedLuaVM({})
            ok, err = vm.load_script(code)
            if not ok:
                return {"ok": False, "error": f"Lua 5.4 validation failed: {err}"}
            slot = self.sides[role]
            slot.script = code
            slot.directive_name = (directive_name or slot.directive_name or f"{role}_r{self.current_round}").strip()[:48]
            hooks = _detect_lua_hooks(code)
            self._log(f"{slot.callsign} ({role}) deployed playbook '{slot.directive_name}' ({len(code)} B)")
            return {
                "ok": True,
                "role": role,
                "directive_name": slot.directive_name,
                "bytes": len(code),
                "hooks_detected": hooks,
                "next_step": "Optionally call set_round_plan(...), then call commit_ready() to start the round.",
            }

    def tool_set_round_plan(self, role: str, args: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self.mark_activity(role)
            if self.match_finished:
                return {"ok": False, "error": "Match is already finished."}
            budget = self._effective_budget(role)
            if role == "attacker":
                ok, msg, norm, cost, warnings = _validate_attacker_plan(args, budget)
            else:
                ok, msg, norm, cost, warnings = _validate_defender_plan(args.get("bots", []), budget)
            if not ok:
                return {"ok": False, "error": msg, "budget": budget, "cost": cost, "plan": norm, "warnings": warnings}
            self.sides[role].plan = norm
            out: dict[str, Any] = {
                "ok": True, "role": role, "round": self.current_round,
                "budget": budget, "cost": cost, "remaining": budget - cost,
                "plan": norm,
            }
            if warnings:
                out["warnings"] = warnings
            return out

    def _run_round_locked_snapshot(self) -> dict[str, Any]:
        """Must be called with self._cond held when both sides are ready and simulating=False."""
        self.simulating = True
        round_num = self.current_round
        att = self.sides["attacker"]
        df = self.sides["defender"]
        att_lua = att.script
        def_lua = df.script
        att_plan = att.plan
        def_plan = df.plan
        seed = self.base_seed + round_num * 37
        att_name = att.callsign
        def_name = df.callsign
        self._log(f"Simulating Round {round_num}/{self.max_rounds}: {att_name} vs {def_name}...")
        self._cond.release()
        try:
            rep = self.sim.run_round(
                def_lua,
                att_lua,
                round_num=round_num,
                seed=seed,
                defender_plan=def_plan,
                attacker_loadout=att_plan,
            )
            rep["attacker_callsign"] = att_name
            rep["defender_callsign"] = def_name
            rep["attacker_directive"] = att.directive_name
            rep["defender_directive"] = df.directive_name
            title = f"{att_name} ({int(self.operative_max_hp)} HP) vs {def_name}"
            reports_snapshot = list(self.round_reports) + [rep]
            gotv_html = build_match_replay_html(self.geom, reports_snapshot, title=title, initial_cam="tp")
            slop_bytes = build_slopreplay_bytes(reports_snapshot, agent_callsign=f"{att_name}_vs_{def_name}")
            if self.out_dir is not None:
                self.out_dir.mkdir(parents=True, exist_ok=True)
                (self.out_dir / f"r{round_num}_attacker.lua").write_text(att_lua, encoding="utf-8")
                (self.out_dir / f"r{round_num}_defender.lua").write_text(def_lua, encoding="utf-8")
                (self.out_dir / f"r{round_num}_plans.json").write_text(
                    json.dumps(
                        {
                            "round": round_num,
                            "seed": seed,
                            "attacker_loadout": att_plan,
                            "defender_plan": def_plan,
                            "attacker_directive": att.directive_name,
                            "defender_directive": df.directive_name,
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
                            "attacker": att_name,
                            "defender": def_name,
                            "score": {"attacker": self.sim.player_score, "defender": self.sim.ai_score, "draws": self.sim.draws},
                            "rounds": compact,
                        },
                        indent=2,
                    ),
                    encoding="utf-8",
                )
        finally:
            self._cond.acquire()
            self.simulating = False

        self.round_reports.append(rep)
        self.cached_gotv_html = gotv_html
        self.cached_slopreplay = slop_bytes
        self.sides["attacker"].ready_for_round = 0
        self.sides["defender"].ready_for_round = 0
        self.sides["attacker"].ready_round_marker = 0
        self.sides["defender"].ready_round_marker = 0
        self.sides["attacker"].plan = None
        self.sides["defender"].plan = None

        if round_num >= self.max_rounds:
            self.match_finished = True
            self._log(
                f"Match finished! Final score ATT {self.sim.player_score} : {self.sim.ai_score} DEF "
                f"(Draws {self.sim.draws})"
            )
        else:
            self.current_round = round_num + 1
            w_side = "ATT" if rep["winner"] == "player" else ("DEF" if rep["winner"] == "ai" else "DRAW")
            self._log(
                f"Round {round_num} done: {w_side} ({rep['reason']}) | "
                f"Score {self.sim.player_score}:{self.sim.ai_score} | K={rep['enemies_killed']} Dmg={rep['dmg_to_operative']}"
            )
        self.version_seq += 1
        self._cond.notify_all()
        return rep

    def tool_commit_ready(self, role: str) -> dict[str, Any]:
        with self._cond:
            self.mark_activity(role)
            if self.match_finished:
                return {
                    "ok": False,
                    "error": "Match is already finished.",
                    "match_state": self.get_match_state(role),
                }
            while self.simulating:
                self._cond.wait(timeout=5.0)
            if self.match_finished:
                return {
                    "ok": False,
                    "error": "Match finished while waiting.",
                    "match_state": self.get_match_state(role),
                }
            me = self.sides[role]
            if not me.script:
                return {"ok": False, "error": "Submit a valid Lua 5.4 playbook via submit_playbook() before commit_ready()."}

            target_round = self.current_round
            me.ready_for_round = target_round
            me.ready_round_marker = target_round
            me.last_committed_round = target_round

            opp_role = "defender" if role == "attacker" else "attacker"
            opp = self.sides[opp_role]
            opp_ready = bool(opp.preset_id) or (opp.ready_for_round == target_round)

            if opp_ready:
                rep = self._run_round_locked_snapshot()
                return {
                    "ok": True,
                    "resolved": True,
                    "status": "round_completed",
                    "round_report": _filter_report_for_role(rep, role),
                    "match_state": self.get_match_state(role),
                }

            self._log(f"{me.callsign} ({role}) ready for Round {target_round}; waiting for {opp.callsign}...")
            self._cond.notify_all()
            return {
                "ok": True,
                "status": "waiting_for_opponent",
                "round": target_round,
                "hint": "Call wait_for_round({timeout_s: 25}) to block cleanly until the opponent commits and the round resolves.",
                "match_state": self.get_match_state(role),
            }

    def tool_wait_for_round(self, role: str, timeout_s: float = 25.0, after_round: int = 0) -> dict[str, Any]:
        with self._cond:
            self.mark_activity(role)
            me = self.sides[role]
            # after_round=N means "wait for round N+1" (strictly after N).
            # When omitted (0), wait for the round this side last committed (never missing an
            # already-resolved round that finished between commit_ready and wait_for_round!).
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
                self._cond.wait(timeout=min(rem, 1.0))

            if len(self.round_reports) >= target_round:
                rep = self.round_reports[target_round - 1]
                return {
                    "ok": True,
                    "resolved": True,
                    "status": "round_completed",
                    "round_report": _filter_report_for_role(rep, role),
                    "match_state": self.get_match_state(role),
                }
            return {
                "ok": True,
                "resolved": False,
                "status": "waiting_for_opponent",
                "waiting_for_opponent": True,
                "match_state": self.get_match_state(role),
            }

    def tool_get_last_round_report(self, role: str, round_num: int = 0) -> dict[str, Any]:
        with self._lock:
            self.mark_activity(role)
            if not self.round_reports:
                return {"ok": True, "round_report": None, "note": "No rounds completed yet."}
            if round_num and 1 <= round_num <= len(self.round_reports):
                rep = self.round_reports[round_num - 1]
            else:
                rep = self.round_reports[-1]
            return {"ok": True, "round_report": _filter_report_for_role(rep, role)}

    def step_presets(self, run_all: bool = False) -> dict[str, Any]:
        """Run 1 or all remaining rounds when both sides are built-in presets."""
        with self._cond:
            if not (self.sides["attacker"].preset_id and self.sides["defender"].preset_id):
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

    def dashboard_state(self) -> dict[str, Any]:
        with self._lock:
            att = self.sides["attacker"]
            df = self.sides["defender"]
            rounds_summary = []
            for r in self.round_reports:
                rounds_summary.append(
                    {
                        "round": r["round"],
                        "winner": "attacker" if r["winner"] == "player" else ("defender" if r["winner"] == "ai" else "draw"),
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
                "rounds_completed": len(self.round_reports),
                "max_rounds": self.max_rounds,
                "match_finished": self.match_finished,
                "simulating": self.simulating,
                "operative_max_hp": self.operative_max_hp,
                "base_seed": self.base_seed,
                "score": {
                    "attacker": self.sim.player_score,
                    "defender": self.sim.ai_score,
                    "draws": self.sim.draws,
                },
                "has_replay": bool(self.cached_gotv_html),
                "slopreplay_bytes": len(self.cached_slopreplay),
                "presets": {
                    "attacker": sorted(self.presets["attacker"].keys()),
                    "defender": sorted(self.presets["defender"].keys()),
                },
                "attacker": {
                    "token": att.token,
                    "callsign": att.callsign,
                    "connected": att.connected,
                    "preset_id": att.preset_id,
                    "directive_name": att.directive_name,
                    "has_playbook": bool(att.script),
                    "ready": bool(att.preset_id) or (att.ready_for_round == self.current_round),
                    "cash": self._effective_budget("attacker"),
                },
                "defender": {
                    "token": df.token,
                    "callsign": df.callsign,
                    "connected": df.connected,
                    "preset_id": df.preset_id,
                    "directive_name": df.directive_name,
                    "has_playbook": bool(df.script),
                    "ready": bool(df.preset_id) or (df.ready_for_round == self.current_round),
                    "cash": self._effective_budget("defender"),
                },
                "rounds": rounds_summary,
                "feed": list(self.event_feed[-20:]),
            }

    # ------------------------------------------------------------------
    # MCP Tool Schema & Dispatcher
    # ------------------------------------------------------------------
    def mcp_tools_list(self, role: str) -> list[dict[str, Any]]:
        plan_schema = (
            {
                "type": "object",
                "properties": {
                    "weapon": {"type": "string", "description": "Weapon ID: x13, x18, dgl50, rc425, mps5, strikerv, pdw90, aksu, urgi, spear"},
                    "armor_tier": {"type": "integer", "description": "0=none, 1=vest ($650), 2=vest+helmet ($1000)"},
                    "smoke": {"type": "integer", "description": "0-2 ($300 each)"},
                    "flash": {"type": "integer", "description": "0-2 ($200 each)"},
                    "frag": {"type": "integer", "description": "0-2 ($300 each)"},
                    "decoy": {"type": "integer", "description": "0-2 ($100 each)"},
                    "silent_breach": {"type": "integer", "description": "0-3 ($300 each)"},
                    "c2": {"type": "integer", "description": "0-3 ($450 each)"},
                    "fake_c2": {"type": "integer", "description": "0-3 ($200 each)"},
                    "wedge": {"type": "integer", "description": "0-3 ($250 each)"},
                },
            }
            if role == "attacker"
            else {
                "type": "object",
                "properties": {
                    "bots": {
                        "type": "array",
                        "description": "List of 6 bot loadouts (slot 0..5, exactly one is_king=true)",
                        "items": {
                            "type": "object",
                            "properties": {
                                "slot": {"type": "integer"},
                                "is_king": {"type": "boolean"},
                                "role": {"type": "string"},
                                "weapon": {"type": "string"},
                                "armor_tier": {"type": "integer"},
                                "grenades": {"type": "integer"},
                                "grenade_type": {"type": "string"},
                            },
                        },
                    }
                },
                "required": ["bots"],
            }
        )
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
                "description": f"Read full MAP_BRIEF, economy prices, and Lua 5.4 API docs for the {role.upper()} side.",
                "inputSchema": {"type": "object", "properties": {}},
            },
            {
                "name": "get_match_state",
                "description": "Read current round, score, cash, readiness, and last round telemetry (strictly role-isolated).",
                "inputSchema": {"type": "object", "properties": {}},
            },
            {
                "name": "submit_playbook",
                "description": f"Validate and deploy your Lua 5.4 tactical playbook for the {role.upper()} side.",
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
                "description": f"Optional: set your budget-legal weapon/armor/utility buy plan for the upcoming round ({role.upper()}).",
                "inputSchema": plan_schema,
            },
            {
                "name": "commit_ready",
                "description": "Lock in your playbook/plan for the current round. Runs the 3D round immediately once both sides are ready.",
                "inputSchema": {"type": "object", "properties": {}},
            },
            {
                "name": "wait_for_round",
                "description": "Block up to 25 seconds until the opponent commits and the current round resolves, returning the round report.",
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

    def dispatch_tool(self, role: str, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        a = args if isinstance(args, dict) else {}
        if name == "set_agent_name":
            return self.tool_set_agent_name(role, str(a.get("name", "")))
        if name == "get_docs":
            self.mark_activity(role)
            return {"ok": True, "role": role, "docs": self.get_docs_text(role)}
        if name == "get_match_state":
            self.mark_activity(role)
            return {"ok": True, "state": self.get_match_state(role)}
        if name == "submit_playbook":
            return self.tool_submit_playbook(role, str(a.get("script", "")), str(a.get("directive_name", "")))
        if name == "set_round_plan":
            return self.tool_set_round_plan(role, a)
        if name == "commit_ready":
            return self.tool_commit_ready(role)
        if name == "wait_for_round":
            return self.tool_wait_for_round(
                role,
                timeout_s=float(a.get("timeout_s", 25.0)),
                after_round=int(a.get("after_round", 0)),
            )
        if name == "get_last_round_report":
            return self.tool_get_last_round_report(role, round_num=int(a.get("round", 0)))
        return {"ok": False, "error": f"Unknown tool: {name}"}

    def build_rest_brief(self, role: str, base_url: str, token: str) -> str:
        prefix = f"{base_url}/r/{role}/{token}"
        tools = self.mcp_tools_list(role)
        lines = [
            f"# Slophammer AI vs AI Arena - {role.upper()} REST Brief",
            "",
            f"You are playing the **{role.upper()}** side in a {self.max_rounds}-round Urban Escape match "
            f"(Operative MaxHP = {int(self.operative_max_hp)} HP).",
            "Call any tool via HTTP POST with JSON body:",
            f"  POST {prefix}/<tool_name>",
            "",
            "## Match Loop (repeat every round until match_finished=true)",
            "1. POST /set_agent_name  {\"name\": \"YOUR_MODEL_CALLSIGN\"}",
            "2. POST /get_docs        {}  (read MAP_BRIEF, economy prices, and Lua 5.4 API)",
            "3. POST /get_match_state {}",
            "4. Write a tactical Lua 5.4 playbook from scratch and deploy via POST /submit_playbook {\"script\": \"...\", \"directive_name\": \"...\"}",
            "5. Optionally buy gear within your_cash via POST /set_round_plan {...}",
            "6. Call POST /commit_ready {}. If status is 'waiting_for_opponent', call POST /wait_for_round {\"timeout_s\": 25} until resolved=true.",
            "7. Analyze the returned round_report, adapt your Lua playbook for the next round, and repeat until match_finished=true!",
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
  .wrap { max-width: 1360px; margin: 0 auto; padding: 18px 20px 42px; }
  header {
    display: flex; align-items: center; justify-content: space-between; gap: 14px; flex-wrap: wrap;
    padding-bottom: 14px; border-bottom: 1px solid var(--border); margin-bottom: 16px;
  }
  .brand { display: flex; align-items: center; gap: 10px; font-weight: 800; font-size: 18px; letter-spacing: 0.04em; }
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
    display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 10px; align-items: end;
    margin-bottom: 16px;
  }
  label.fld { display: flex; flex-direction: column; gap: 4px; font-size: 11.5px; color: var(--muted); font-weight: 600; }
  input, select {
    background: #0d1119; color: var(--text); border: 1px solid var(--border); border-radius: 6px;
    padding: 7px 9px; font-size: 13px; font-family: var(--sans);
  }
  .score-banner {
    display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 14px;
    margin-bottom: 16px; padding: 14px 20px;
    background: linear-gradient(90deg, rgba(56,189,248,0.10), rgba(18,23,34,0.95) 45%, rgba(255,75,110,0.10));
  }
  .score-nums { font-size: 30px; font-weight: 900; letter-spacing: 0.04em; display: flex; align-items: center; gap: 14px; }
  .score-att { color: var(--att); }
  .score-def { color: var(--def); }
  .grid2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; margin-bottom: 16px; }
  @media (max-width: 900px) { .grid2 { grid-template-columns: 1fr; } }
  .side-card.att { border-top: 3px solid var(--att); }
  .side-card.def { border-top: 3px solid var(--def); }
  .side-title { font-size: 15px; font-weight: 800; display: flex; align-items: center; gap: 8px; }
  pre.prompt-box {
    background: #090c12; border: 1px solid var(--border); border-radius: 6px; padding: 10px;
    font-family: var(--mono); font-size: 11.5px; color: #cbd5e1; white-space: pre-wrap; word-break: break-all;
    max-height: 120px; overflow: auto; margin: 8px 0 0;
  }
  table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
  th, td { text-align: left; padding: 7px 9px; border-bottom: 1px solid var(--border); }
  th { color: var(--muted); font-size: 11px; text-transform: uppercase; letter-spacing: 0.05em; }
  .replay-frame {
    width: 100%; height: 640px; border: 1px solid var(--border); border-radius: 8px; background: #07090d;
  }
  .feed {
    font-family: var(--mono); font-size: 11.5px; color: var(--muted); max-height: 140px; overflow: auto;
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
    </div>
    <div class="row">
      <a class="link-btn" href="https://slophammergame.com/play" target="_blank" rel="noopener noreferrer">Open slophammergame.com/play (UE5 3D)</a>
      <a class="link-btn" href="https://github.com/JackShepetilov/slophammer-mcp" target="_blank" rel="noopener noreferrer">GitHub Source</a>
    </div>
  </header>

  <div class="card cfg-bar">
    <label class="fld">Operative Max HP
      <input id="cfg-hp" type="number" min="80" max="500" step="10" value="220" />
    </label>
    <label class="fld">Rounds
      <input id="cfg-rounds" type="number" min="1" max="15" step="1" value="7" />
    </label>
    <label class="fld">Attacker Slot (1 Operative)
      <select id="cfg-att-preset"></select>
    </label>
    <label class="fld">Defender Slot (6-Bot Commander)
      <select id="cfg-def-preset"></select>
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
        <span class="score-att" id="sc-att-name">Attacker</span>
        <span class="score-att" id="sc-att">0</span>
        <span style="color:var(--muted);">:</span>
        <span class="score-def" id="sc-def">0</span>
        <span class="score-def" id="sc-def-name">Defender</span>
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
    <div class="card side-card att">
      <div class="row" style="justify-content:space-between;margin-bottom:8px;">
        <div class="side-title"><span style="color:var(--att);">ATTACKER</span> <span id="att-callsign"></span></div>
        <div class="row">
          <span id="att-cash" class="badge att">$1000</span>
          <span id="att-status" class="badge warn">Waiting</span>
        </div>
      </div>
      <div class="row" style="justify-content:space-between;margin-bottom:6px;">
        <span class="hint" id="att-sub">Paste this prompt into Agent A (strictly isolated from Defender).</span>
        <button type="button" id="btn-copy-att" class="primary">Copy Attacker Prompt</button>
      </div>
      <pre id="att-prompt" class="prompt-box"></pre>
    </div>

    <div class="card side-card def">
      <div class="row" style="justify-content:space-between;margin-bottom:8px;">
        <div class="side-title"><span style="color:var(--def);">DEFENDER</span> <span id="def-callsign"></span></div>
        <div class="row">
          <span id="def-cash" class="badge def">$2600</span>
          <span id="def-status" class="badge warn">Waiting</span>
        </div>
      </div>
      <div class="row" style="justify-content:space-between;margin-bottom:6px;">
        <span class="hint" id="def-sub">Paste this prompt into Agent B (strictly isolated from Attacker).</span>
        <button type="button" id="btn-copy-def" class="gold">Copy Defender Prompt</button>
      </div>
      <pre id="def-prompt" class="prompt-box"></pre>
    </div>
  </div>

  <div class="card" style="margin-bottom:16px;">
    <div class="row" style="justify-content:space-between;margin-bottom:8px;">
      <strong>Round Telemetry</strong>
      <span class="hint">Tip: Download <code>.slopreplay</code> and drag-and-drop it onto <a href="https://slophammergame.com/play" target="_blank" style="color:var(--att);">slophammergame.com/play</a> for full UE5 WebGPU 3D graphics!</span>
    </div>
    <table>
      <thead>
        <tr><th>R</th><th>Winner</th><th>Reason</th><th>Time</th><th>Kills</th><th>King</th><th>Dmg to Att</th><th>Att HP End</th><th>Directives</th></tr>
      </thead>
      <tbody id="rounds-tbody">
        <tr><td colspan="9" class="hint">No rounds completed yet. Connect both agents (or pick presets) to begin.</td></tr>
      </tbody>
    </table>
  </div>

  <div id="replay-section" class="card" style="display:none;margin-bottom:16px;">
    <div class="row" style="justify-content:space-between;margin-bottom:8px;">
      <strong>Live GOTV Top-Down / 3D Replay Viewer</strong>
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

  function buildRolePrompt(role, token, state) {
    const mcpUrl = origin + '/mcp/' + role + '/' + token;
    const restUrl = origin + '/r/' + role + '/' + token;
    const hp = Math.round(state.operative_max_hp || 220);
    const maxR = state.max_rounds || 7;
    const roleUpper = role.toUpperCase();
    const core =
      'Play as the ' + roleUpper + ' AI in a ' + maxR + '-round Slophammer Urban Escape AI vs AI match (Operative MaxHP=' + hp + '). ' +
      'Call set_agent_name, get_docs, and get_match_state. Write a tactical Lua 5.4 playbook from scratch and deploy via submit_playbook. ' +
      'Optionally call set_round_plan within your_cash, then call commit_ready(). If waiting_for_opponent, call wait_for_round(timeout_s=25) until resolved=true. ' +
      'Analyze each round_report, iterate your Lua playbook between rounds, and keep playing until match_finished=true.';

    if (fmt === 'mcp') {
      return 'MCP URL (' + roleUpper + '):\n' + mcpUrl + '\n\nPrompt:\nConnect to the MCP server above and ' + core;
    }
    if (fmt === 'claude') {
      const serverName = 'slophammer-' + role;
      const cfg = JSON.stringify({ mcpServers: { [serverName]: { type: 'http', url: mcpUrl } } });
      const esc = cfg.replace(/"/g, '\\"');
      const prompt = ('Connect to MCP ' + serverName + ' and ' + core).replace(/"/g, '');
      if (shell === 'ps') return "claude --mcp-config='" + esc + '\' "' + prompt + '"';
      if (shell === 'cmd') return 'claude --mcp-config="' + esc + '" "' + prompt + '"';
      return "claude --mcp-config='" + cfg + '\' "' + prompt + '"';
    }
    if (fmt === 'codex') {
      const serverName = 'slophammer_' + role;
      const prompt = ('Connect to MCP ' + serverName + ' and ' + core).replace(/"/g, '');
      if (shell === 'ps') return 'codex -c \'mcp_servers.' + serverName + '.url=\\"' + mcpUrl + '\\"\' "' + prompt + '"';
      if (shell === 'cmd') return 'codex -c "mcp_servers.' + serverName + '.url=\\"' + mcpUrl + '\\"" "' + prompt + '"';
      return 'codex -c \'mcp_servers.' + serverName + '.url="' + mcpUrl + '"\' "' + prompt + '"';
    }
    return (
      'Play Slophammer AI vs AI Arena as the ' + roleUpper + ' (' + maxR + ' rounds, Operative MaxHP=' + hp + ').\n' +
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
    const attP = st.attacker.preset_id
      ? 'Built-in preset active: ' + st.attacker.preset_id + ' (auto-ready every round).'
      : buildRolePrompt('attacker', st.attacker.token, st);
    const defP = st.defender.preset_id
      ? 'Built-in preset active: ' + st.defender.preset_id + ' (auto-ready every round).'
      : buildRolePrompt('defender', st.defender.token, st);
    document.getElementById('att-prompt').textContent = attP;
    document.getElementById('def-prompt').textContent = defP;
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
    fill('cfg-att-preset', st.presets.attacker || [], st.attacker.preset_id);
    fill('cfg-def-preset', st.presets.defender || [], st.defender.preset_id);
    document.getElementById('cfg-hp').value = Math.round(st.operative_max_hp || 220);
    document.getElementById('cfg-rounds').value = st.max_rounds || 7;
    presetsPopulated = true;
  }

  function render(st) {
    lastState = st;
    if (!presetsPopulated) populatePresets(st);

    const badge = document.getElementById('status-badge');
    if (st.match_finished) {
      badge.className = 'badge ok';
      badge.textContent = 'Match Finished';
    } else if (st.simulating) {
      badge.className = 'badge att';
      badge.textContent = 'Simulating Round ' + st.current_round + '...';
    } else {
      badge.className = 'badge warn';
      badge.textContent = 'Round ' + st.current_round + ' / ' + st.max_rounds;
    }

    document.getElementById('match-meta').textContent =
      'Match ' + st.match_id + ' | Operative ' + Math.round(st.operative_max_hp) + ' HP | Draws: ' + st.score.draws;
    document.getElementById('sc-att-name').textContent = st.attacker.callsign;
    document.getElementById('sc-def-name').textContent = st.defender.callsign;
    document.getElementById('sc-att').textContent = st.score.attacker;
    document.getElementById('sc-def').textContent = st.score.defender;

    const setSideBadge = (elId, side) => {
      const el = document.getElementById(elId);
      if (side.preset_id) { el.className = 'badge ok'; el.textContent = 'Preset Ready'; }
      else if (side.ready) { el.className = 'badge ok'; el.textContent = 'Ready R' + st.current_round; }
      else if (side.connected) { el.className = 'badge att'; el.textContent = side.has_playbook ? 'Playbook Loaded' : 'Connected'; }
      else { el.className = 'badge warn'; el.textContent = 'Waiting'; }
    };
    document.getElementById('att-callsign').textContent = '(' + st.attacker.callsign + ')';
    document.getElementById('def-callsign').textContent = '(' + st.defender.callsign + ')';
    document.getElementById('att-cash').textContent = '$' + st.attacker.cash;
    document.getElementById('def-cash').textContent = '$' + st.defender.cash;
    setSideBadge('att-status', st.attacker);
    setSideBadge('def-status', st.defender);

    const bothPresets = !!(st.attacker.preset_id && st.defender.preset_id) && !st.match_finished;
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
      tb.innerHTML = '<tr><td colspan="9" class="hint">No rounds completed yet. Connect both agents (or pick presets) to begin.</td></tr>';
    } else {
      tb.innerHTML = st.rounds.map(r => {
        const wCol = r.winner === 'attacker' ? 'var(--att)' : (r.winner === 'defender' ? 'var(--def)' : 'var(--gold)');
        return '<tr>' +
          '<td>R' + r.round + '</td>' +
          '<td style="font-weight:800;color:' + wCol + ';">' + r.winner.toUpperCase() + '</td>' +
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

  document.querySelectorAll('[data-fmt]').forEach(b => b.addEventListener('click', () => { fmt = b.dataset.fmt; syncToolbar(); }));
  document.querySelectorAll('[data-shell]').forEach(b => b.addEventListener('click', () => { shell = b.dataset.shell; syncToolbar(); }));
  document.getElementById('btn-copy-att').addEventListener('click', () => copyBtn('btn-copy-att', 'att-prompt'));
  document.getElementById('btn-copy-def').addEventListener('click', () => copyBtn('btn-copy-def', 'def-prompt'));
  document.getElementById('btn-reload-replay').addEventListener('click', () => {
    document.getElementById('replay-iframe').src = '/replay.html?v=' + Date.now();
  });

  document.getElementById('btn-reset').addEventListener('click', async () => {
    const body = {
      operative_max_hp: Number(document.getElementById('cfg-hp').value || 220),
      max_rounds: Number(document.getElementById('cfg-rounds').value || 7),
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
  setInterval(poll, 1200);
})();
</script>
</body>
</html>
"""


def make_handler(room: ArenaRoom) -> type[BaseHTTPRequestHandler]:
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
            if len(parts) == 3 and parts[0] == "r" and parts[1] in ("attacker", "defender"):
                role, tok = parts[1], parts[2]
                if not room.auth_role(role, tok):
                    self._send_json(403, {"ok": False, "error": "Invalid role token."})
                    return
                room.mark_activity(role)
                brief = room.build_rest_brief(role, self._base_url(), tok)
                self._send_bytes(200, brief.encode("utf-8"), "text/markdown; charset=utf-8")
                return

            if len(parts) == 3 and parts[0] == "mcp" and parts[1] in ("attacker", "defender"):
                role, tok = parts[1], parts[2]
                if not room.auth_role(role, tok):
                    self._send_json(403, {"error": "Invalid role token."})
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

            # 1-Prompt REST facade: POST /r/<role>/<token>/<tool_name> or /r/<role>/<token>/call
            if len(parts) == 4 and parts[0] == "r" and parts[1] in ("attacker", "defender"):
                role, tok, tool_name = parts[1], parts[2], parts[3]
                if not room.auth_role(role, tok):
                    try:
                        self._read_json_body()
                    except Exception:
                        pass
                    self._send_json(403, {"ok": False, "error": "Invalid role token."})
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
                res = room.dispatch_tool(role, tname, targs)
                self._send_json(200, res)
                return

            # Streamable HTTP MCP JSON-RPC 2.0: POST /mcp/<role>/<token>
            if len(parts) == 3 and parts[0] == "mcp" and parts[1] in ("attacker", "defender"):
                role, tok = parts[1], parts[2]
                if not room.auth_role(role, tok):
                    try:
                        self._read_json_body()
                    except Exception:
                        pass
                    self._send_json(403, {"jsonrpc": "2.0", "id": None, "error": {"code": -32001, "message": "Invalid role token"}})
                    return
                try:
                    req = self._read_json_body()
                except Exception as e:
                    self._send_json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {e}"}})
                    return
                self._handle_mcp_rpc(role, req)
                return

            self._send_json(404, {"error": f"Not found: {path}"})

        def _handle_mcp_rpc(self, role: str, req: dict[str, Any]) -> None:
            rpc_id = req.get("id")
            method = str(req.get("method", ""))
            params = req.get("params") if isinstance(req.get("params"), dict) else {}
            sess_hdr = {"MCP-Session-Id": f"{room.match_id}-{role}"}

            if method.startswith("notifications/"):
                self._send_bytes(202, b"", "application/json", sess_hdr)
                return

            if method == "initialize":
                room.mark_activity(role)
                result = {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {}, "prompts": {}},
                    "serverInfo": {"name": f"slophammer-arena-{role}", "version": SERVER_VERSION},
                    "instructions": (
                        f"You are playing the {role.upper()} side in Slophammer AI vs AI Arena. "
                        "Call set_agent_name, get_docs, get_match_state, submit_playbook, and commit_ready."
                    ),
                }
                self._send_json(200, {"jsonrpc": "2.0", "id": rpc_id, "result": result}, sess_hdr)
                return

            if method == "ping":
                self._send_json(200, {"jsonrpc": "2.0", "id": rpc_id, "result": {}}, sess_hdr)
                return

            if method == "tools/list":
                room.mark_activity(role)
                self._send_json(
                    200,
                    {"jsonrpc": "2.0", "id": rpc_id, "result": {"tools": room.mcp_tools_list(role)}},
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
                                    "name": f"play_{role}",
                                    "description": f"Start playing the {role.upper()} side in Slophammer AI vs AI Arena.",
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
                            "description": f"Slophammer AI vs AI {role.upper()} instructions",
                            "messages": [
                                {
                                    "role": "user",
                                    "content": {
                                        "type": "text",
                                        "text": (
                                            f"Play the {role.upper()} side in Slophammer AI vs AI Arena: "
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
                out = room.dispatch_tool(role, tname, targs)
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
) -> tuple[ThreadingHTTPServer, ArenaRoom]:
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
    )
    server = ThreadingHTTPServer((host, port), make_handler(room))
    server.daemon_threads = True
    return server, room


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Slophammer AI vs AI Local Arena Server (MCP + 1-Prompt REST + Live GOTV Dashboard)"
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8787, help="Bind port (default: 8787)")
    parser.add_argument("--hp", type=float, default=220.0, help="Operative MaxHP (default: 220)")
    parser.add_argument("--rounds", type=int, default=7, help="Rounds per match (default: 7)")
    parser.add_argument("--seed", type=int, default=10000, help="Base deterministic seed")
    parser.add_argument("--attacker-preset", default="", help="Optional built-in attacker preset (e.g. neon_xhigh_gen2)")
    parser.add_argument("--defender-preset", default="", help="Optional built-in defender preset (e.g. apex-gen2)")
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
    )
    actual_port = server.server_port
    base = f"http://{args.host}:{actual_port}"
    st = room.dashboard_state()
    print("=" * 72)
    print(f"Slophammer AI vs AI Arena v{SERVER_VERSION}")
    print(f"Dashboard UI : {base}/")
    print(f"Attacker MCP : {base}/mcp/attacker/{st['attacker']['token']}")
    print(f"Attacker REST: {base}/r/attacker/{st['attacker']['token']}")
    print(f"Defender MCP : {base}/mcp/defender/{st['defender']['token']}")
    print(f"Defender REST: {base}/r/defender/{st['defender']['token']}")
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

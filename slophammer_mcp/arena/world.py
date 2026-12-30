"""Core Urban Escape AI vs AI 3D-geometry simulation engine.

Runs unmodified UE5 Defender Lua 5.4 playbooks (LUA_API.md) against an Attacker AI Operative
(controlled via symmetric Attacker Lua 5.4 playbook or direct AttackerActionAPI + ctrl_v1 hands)
on the real L_UrbanEscape_Quarter 3D geometry & multi-floor NavGraph.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Any

from .balance_manifest import (
    CTRL_V1,
    ECONOMY,
    EXPOSURE,
    GRENADES,
    MOVEMENT,
    OBJECTIVES,
    WEAPONS,
    normalize_weapon_id,
    player_adaptive_draw_income,
    player_adaptive_round_income,
)
from .combat import (
    ExposureBudgetState,
    angle_diff_deg,
    apply_bot_bullet_to_operative,
    clamp,
    compute_base_bot_dps,
    compute_dodge_mult,
    compute_flank_mult,
    compute_flash_effect,
    compute_frag_effect,
    cs_falloff,
    dist_factor_exposure,
    lerp,
    plan_grenade_dir,
    plan_grenade_throw,
    predict_grenade_sim,
    yaw_between,
)
from .geometry import MapGeometry
from .lua_runtime import SandboxedLuaVM, lua_to_py, py_to_lua
from .navgraph import NavGraph
from .operative_controller import OperativeCommands, OperativeState, step_operative_hands

DEFAULT_PRIORITIES: dict[str, int] = {
    "grenade_escape": 100,
    "combat": 90,
    "defuse": 75,
    "suppression": 65,
    "movement": 60,
    "hold_look": 55,
    "cover": 50,
    "investigation": 20,
}

PRIORITY_ALIASES = {
    "grenade": "grenade_escape",
    "suppress": "suppression",
    "move": "movement",
    "hold": "hold_look",
    "look": "hold_look",
    "investigate": "investigation",
}


@dataclass
class BotState:
    slot: int
    id: str
    role: str
    is_king: bool
    squad: str
    x: float
    y: float
    z: float
    name: str = ""
    yaw: float = 180.0
    vx: float = 0.0
    vy: float = 0.0
    hp: float = 100.0
    max_hp: float = 100.0
    armor: float = 0.0
    has_helmet: bool = False
    armor_tier: int = 0
    alive: bool = True

    weapon_id: str = "x13"
    grenades: int = 0
    grenade_type: str = ""
    grenades_thrown: int = 0
    grenade_cd_s: float = 0.0
    throw_anim_until: float = -1.0
    last_grenade_blocked_reason: str = ""
    spent_cash: int = 0

    # Combat & exposure tracking
    sees_enemy: bool = False
    in_view_time_s: float = 0.0
    last_exposure_ev_t: float = -10.0
    next_shot_t: float = 0.0
    burst_shots: int = 0
    burst_cd_until: float = -1.0
    is_shooting: bool = False
    stress: float = 0.0
    last_alert_t: float = -100.0
    hold_volley_until: float = -1.0
    effective_reaction_s: float = 0.32
    seen_target_yaw: float = 0.0
    seen_target_facing_deg: float = 0.0
    seen_target_facing: str = "toward"

    # Orders & Lua overrides
    move_target: tuple[float, float, float] | None = None
    path: list[tuple[float, float, float]] = field(default_factory=list)
    sprinting: bool = False
    move_override_until: float = -1.0
    stop_hold_until: float = -1.0
    look_target: tuple[float, float, float] | None = None
    look_until: float = -1.0
    look_force: bool = False
    crouch: bool = False
    crouch_until: float = -1.0
    combat_profile: str = "normal"  # "pin"|"aimed"|"assault"|"hold_fire"|"normal"
    combat_profile_until: float = -1.0
    cover_policy: str = "baked_auto"
    cover_node_id: str = ""
    in_cover: bool = False
    weapon_tucked: bool = False
    weapon_raise_until: float = -1.0
    suppress_target: tuple[float, float, float] | None = None
    suppress_until: float = -1.0
    defuse_terminal_id: str = ""
    defuse_progress_s: float = 0.0
    priorities: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_PRIORITIES))
    active_action: str = "idle"
    active_priority: int = 0
    interrupted_action: str = ""
    last_interrupt_reason: str = ""

    # Status
    blind_remaining_s: float = 0.0
    concuss_remaining_s: float = 0.0
    stun_remaining_s: float = 0.0
    flash_turn_pending_t: float = -1.0
    flash_turn_target_yaw: float = 0.0

    # Telemetry
    dmg_dealt: float = 0.0
    bullet_dmg_dealt: float = 0.0
    frag_dmg_dealt: float = 0.0
    hits_landed: int = 0
    hp_dmg_taken: float = 0.0
    hs_dmg_taken: float = 0.0
    armor_absorbed_dmg: float = 0.0
    death_t: float = -1.0
    death_cause: str = ""
    last_exposure_lost_t: float = -10.0

    @property
    def eye_z(self) -> float:
        return self.z + (MOVEMENT["crouch_eye_z_cm"] if self.crouch else MOVEMENT["stand_eye_z_cm"])


@dataclass
class DoorState:
    id: str
    room: str
    secondary_room: str
    zone_a: str
    zone_b: str
    x: float
    y: float
    z: float
    nx: float
    ny: float
    width_cm: float
    state: str = "open"  # "open"|"closed"|"locked"|"wedged"|"breach_armed"|"breached"
    hp: float = 220.0
    max_hp: float = 220.0
    has_wedge: bool = False
    locked_by_player_override: bool = False
    feint_c2_active: bool = False
    breach_remaining_s: float = 0.0
    breach_by_player: bool = False
    lock_cd_until: float = -100.0
    lock_expire_t: float = 1e9
    remote_close_cd_until: float = -100.0
    silent_breach_immune_until: float = -100.0

    @property
    def blocks_los(self) -> bool:
        return self.state in ("closed", "locked", "wedged", "breach_armed")

    @property
    def blocks_nav(self) -> bool:
        return self.state in ("locked", "wedged", "breach_armed")


@dataclass
class TerminalState:
    id: str
    zone: str
    x: float
    y: float
    z: float
    status: str = "idle"  # "idle"|"hacking"|"secured"|"unlocked"
    hack_remaining_s: float = 0.0
    hack_paused: bool = False
    secured: bool = False
    unlocked: bool = False


@dataclass
class CctvState:
    id: str
    zone: str
    x: float
    y: float
    z: float
    base_yaw: float
    yaw: float
    max_pan: float
    sweep_half: float
    focus_target_yaw: float | None = None
    operational: bool = True
    hacked: bool = False
    destroyed: bool = False
    spotting: bool = False
    last_spotted_zone: str = ""
    last_spotted_t: float = -100.0


@dataclass
class ActiveGrenade:
    gtype: str
    by_player: bool
    thrower_id: str
    start: tuple[float, float, float]
    pos: tuple[float, float, float]
    det_pos: tuple[float, float, float]
    spawn_t: float
    det_t: float
    gid: int = 1
    speed: float = 0.0
    path: tuple[tuple[float, float, float, float, float], ...] = ()
    decoy_profile: str = "footsteps"
    spotted_by_bots: set[str] = field(default_factory=set)


@dataclass
class ActiveSmoke:
    zone: str
    x: float
    y: float
    z: float
    by_player: bool
    spawn_t: float
    expire_t: float
    radius_cm: float = GRENADES["smoke_radius_cm"]

    def current_radius(self, now: float) -> float:
        age = now - self.spawn_t
        if age < GRENADES["smoke_grow_s"]:
            return self.radius_cm * clamp(age / GRENADES["smoke_grow_s"], 0.25, 1.0)
        rem = self.expire_t - now
        if rem < GRENADES["smoke_fade_s"]:
            return self.radius_cm * clamp(rem / GRENADES["smoke_fade_s"], 0.0, 1.0)
        return self.radius_cm


@dataclass
class ActiveDecoy:
    id: str
    by_player: bool
    x: float
    y: float
    z: float
    zone: str
    profile: str
    expire_t: float
    spotted: bool = False
    alive: bool = True


@dataclass
class IntelEntry:
    source: str
    subkind: str
    zone: str
    listener_zone: str
    listener_bot_id: str
    listener_is_camera: bool
    x: float
    y: float
    z: float
    created_t: float
    deliver_t: float
    uncertainty_m: float
    walls: int
    suppressed: bool = False
    delivered: bool = False


class UrbanEscapeSim:
    """Single-round or 7-round Urban Escape 3D simulation engine."""

    DT = 0.05               # 20 Hz combat & physics simulation
    LUA_TICK_S = 0.50       # 2 Hz Lua on_tick (exact UE5 parity)
    REPLAY_STEP_S = 0.10    # 10 Hz smooth 3D replay frames (interpolated to 60 FPS in WebGL viewer)

    def __init__(
        self,
        geom: MapGeometry,
        nav: NavGraph,
        operative_max_hp: float = 220.0,
        operative_dmg_mult: float = 1.0,
        seed: int = 42,
        record_replay: bool = False,
    ) -> None:
        self.geom = geom
        self.nav = nav
        self.operative_max_hp = float(operative_max_hp)
        self.operative_dmg_mult = float(operative_dmg_mult)
        self.base_seed = seed
        self.record_replay = record_replay

        # Default playable spawn points verified on NavGraph
        self.attacker_spawn = nav.nodes[nav.nearest_node(900.0, 8600.0, 0.0)]
        self.defender_spawns = [
            nav.nodes[nav.nearest_node(9400.0, 2900.0, 480.0)],
            nav.nodes[nav.nearest_node(9750.0, 2500.0, 480.0)],
            nav.nodes[nav.nearest_node(10100.0, 3400.0, 480.0)],
            nav.nodes[nav.nearest_node(9100.0, 2400.0, 480.0)],
            nav.nodes[nav.nearest_node(10550.0, 3300.0, 480.0)],
            nav.nodes[nav.nearest_node(8800.0, 3300.0, 480.0)],
        ]

        # Persistent match state
        self.reset_match()

    def reset_match(self) -> None:
        self.match_round = 0
        self.player_score = 0
        self.ai_score = 0
        self.draws = 0
        self.player_points = 0.0
        self.ai_points = 0.0
        self.handicap_tier = 0
        self.ai_cash = ECONOMY["ai_start_cash"]
        self.player_cash = ECONOMY["player_start_cash"]
        self.round_stipend = 0
        self.observed_signals: list[dict[str, Any]] = []
        self.round_reports: list[dict[str, Any]] = []

    def _init_round_state(
        self,
        round_num: int,
        rng: random.Random,
        defender_plan: list[dict[str, Any]] | None = None,
        attacker_loadout: dict[str, Any] | None = None,
    ) -> None:
        self.rng = rng
        self.time_s = 0.0
        self.phase = "infiltration"
        self.round_time_remaining_s = OBJECTIVES["round_duration_s"]
        self.extraction_active = False
        self.extraction_time_remaining_s = OBJECTIVES["extraction_duration_s"]
        self.active_extraction_id = ""
        self.extraction_strategy = "camp_exit"
        self.promotion_active = False
        self.promotion_count = 0
        self.active_protocols: list[str] = []
        self.override_pick_count = 0
        self.assault_pick_count = 0
        self.aimed_slots = EXPOSURE["max_aimed_shooters"]
        self.directive = "Default"

        # Lockdown & Fortress state
        self.lock_mode = "none"  # "none"|"windup"|"funnel_doors"|"room_lockdown"|"ai_fortress"
        self.locked_room = ""
        self.pending_room = ""
        self.lock_windup_rem = 0.0
        self.lock_overheat_rem = 0.0
        self.lock_circuit_cd_rem = 0.0
        self.fortress_active = False
        self.fortress_room = ""
        self.fortress_doors: list[str] = []
        self.funnel_locked_doors: list[str] = []
        self.fortress_switch_cd_rem = 0.0
        self.fortress_credit_granted = False
        self.timer_paused = False

        # World objects
        self.doors: dict[str, DoorState] = {}
        for d in self.geom.doors:
            self.doors[d["id"]] = DoorState(
                id=d["id"], room=d["room"], secondary_room=d.get("secondary_room", ""),
                zone_a=d["zone_a"], zone_b=d["zone_b"],
                x=float(d["x"]), y=float(d["y"]), z=float(d["z"]),
                nx=float(d["nx"]), ny=float(d["ny"]), width_cm=float(d["width_cm"]),
            )
        self.terminals: dict[str, TerminalState] = {}
        for t in self.geom.terminals:
            self.terminals[t["id"]] = TerminalState(
                id=t["id"], zone=t["zone_id"], x=float(t["x"]), y=float(t["y"]), z=float(t["z"]),
            )
        self.cctvs: dict[str, CctvState] = {}
        for c in self.geom.cctvs:
            by = float(c["yaw"])
            self.cctvs[c["id"]] = CctvState(
                id=c["id"], zone=c["zone_id"], x=float(c["x"]), y=float(c["y"]), z=float(c["z"]),
                base_yaw=by, yaw=by,
                max_pan=float(c.get("max_yaw_pan_half_angle_deg", 85.0)),
                sweep_half=float(c.get("patrol_sweep_half_angle_deg", 65.0)),
            )

        self.active_grenades: list[ActiveGrenade] = []
        self.next_grenade_id: int = 1
        self.active_smokes: list[ActiveSmoke] = []
        self.active_decoys: list[ActiveDecoy] = []
        self.def_heard_intel: list[IntelEntry] = []
        self.att_heard_intel: list[IntelEntry] = []
        self.def_contacts: dict[str, dict[str, Any]] = {}  # visual sightings of operative
        self.att_contacts: dict[str, dict[str, Any]] = {}  # visual sightings of bots
        self.stimulus_overrides: list[dict[str, Any]] = []
        self.lua_logs_def: list[str] = []
        self.lua_logs_att: list[str] = []
        self.events_log: list[dict[str, Any]] = []
        self.tracers_frame: list[dict[str, Any]] = []
        self.replay_frames: list[dict[str, Any]] = []
        self.exp_budget = ExposureBudgetState()
        self.exp_budget.reset(rng)

        # Operative spawn & loadout
        ax, ay, az = self.attacker_spawn
        self.op = OperativeState(
            x=ax, y=ay, z=az, yaw=0.0,
            hp=self.operative_max_hp, max_hp=self.operative_max_hp,
            cash=self.player_cash,
        )
        load = attacker_loadout or self._default_attacker_loadout(round_num)
        self._apply_attacker_loadout(load)

        # 6 Defender bots spawn & loadout
        squads = ["q1_ct", "q1_b", "q1_b", "q1_mid", "q1_a", "q1_a"]
        default_roles = ["king", "site_b_anchor", "support", "mid_controller", "site_a_anchor", "flanker"]
        plan = defender_plan or self._default_defender_plan(round_num)
        self.bots: list[BotState] = []
        for slot in range(6):
            p = plan[slot] if slot < len(plan) else {}
            is_king = bool(p.get("is_king", slot == 0))
            role = str(p.get("role", default_roles[slot]))
            wid = normalize_weapon_id(str(p.get("weapon", "x13")))
            atier = clamp(int(p.get("armor_tier", 0)), 0, 2)
            gcnt = clamp(int(p.get("grenades", 0)), 0, 3)
            gtype = str(p.get("grenade_type", "frag" if gcnt > 0 else "")).lower()
            if gcnt == 0:
                gtype = ""
            sx, sy, sz = self.defender_spawns[slot]
            max_hp = ECONOMY["king_hp"] if is_king else ECONOMY["escort_hp"]
            cost = (
                WEAPONS[wid].price
                + ECONOMY["ai_armor_price"][atier]
                + gcnt * ECONOMY["ai_grenade_price"].get(gtype, 200)
            )
            default_callsigns = ("BARON", "VIPER", "ROOK", "KESTREL", "SLEDGE", "WRAITH")
            raw_callsign = str(p.get("name") or p.get("callsign") or p.get("nickname") or "").strip().upper()[:14]
            callsign = raw_callsign if raw_callsign else ("BARON" if is_king else default_callsigns[slot % len(default_callsigns)])
            self.bots.append(
                BotState(
                    slot=slot, id=f"bot_{slot}", name=callsign, role=role, is_king=is_king, squad=squads[slot],
                    x=sx, y=sy, z=sz, yaw=180.0, hp=max_hp, max_hp=max_hp,
                    armor=100.0 if atier >= 1 else 0.0, has_helmet=(atier >= 2), armor_tier=atier,
                    weapon_id=wid, grenades=gcnt, grenade_type=gtype, spent_cash=cost,
                )
            )
        self.bots_by_id: dict[str, BotState] = {b.id: b for b in self.bots}
        self.defuser_bot_id: str = ""
        self.squad_postures: dict[str, str] = {sq: "hold" for sq in set(squads)}

        # Round metrics
        self.total_dmg_to_op = 0.0
        self.bullet_dmg_to_op = 0.0
        self.frag_dmg_to_op = 0.0
        self.self_frag_dmg_to_op = 0.0
        self.exposed_wall_s = 0.0
        self.multi_bot_exposed_s = 0.0
        self.channel_under_fire_dmg = 0.0
        self.channel_survived_under_fire = False
        self.armor_broken_t: float | None = None
        self.op_lateral_speeds: list[float] = []
        self.op_shots = 0
        self.op_hits = 0
        self.op_hs = 0
        self.raycast_budget_def = 0
        self.raycast_budget_att = 0

    def _default_attacker_loadout(self, round_num: int) -> dict[str, Any]:
        """Budget-legal UE5 tactical loadout spending player_cash at exact ECONOMY prices."""
        budget = 1000 if round_num == 1 else int(self.player_cash)
        if round_num == 1:
            # Pistol round ($1000): X13 ($0) + Armor1 ($650) + Flash ($200) + Decoy ($100) = $950
            return {
                "weapon": "x13", "armor_tier": 1,
                "flash": 1, "smoke": 0, "frag": 0, "decoy": 1,
                "c2": 0, "silent_breach": 0, "wedge": 0,
            }
        # Round 2+: pick best weapon + armor leaving room for core tactical utility
        if budget >= 4400:
            w, arm, spent = "urgi", 2, 2700 + 1000
        elif budget >= 3600:
            w, arm, spent = "aksu", 2, 2200 + 1000
        elif budget >= 3150:
            w, arm, spent = "aksu", 1, 2200 + 650
        elif budget >= 2150:
            w, arm, spent = "mps5", 1, 1200 + 650
        else:
            w, arm, spent = "x13", 1 if budget >= 650 else 0, 650 if budget >= 650 else 0

        rem = max(0, budget - spent)
        load: dict[str, Any] = {
            "weapon": w, "armor_tier": arm,
            "flash": 0, "smoke": 0, "frag": 0, "decoy": 0,
            "c2": 0, "silent_breach": 0, "wedge": 0,
        }
        # Spend remaining cash in realistic human tactical priority order (exact ECONOMY prices)
        buy_order = [
            ("smoke", ECONOMY["player_grenade_price"]["smoke"]),
            ("flash", ECONOMY["player_grenade_price"]["flash"]),
            ("silent_breach", ECONOMY["player_gadget_price"]["silent_breach"]),
            ("frag", ECONOMY["player_grenade_price"]["frag"]),
            ("smoke", ECONOMY["player_grenade_price"]["smoke"]),
            ("flash", ECONOMY["player_grenade_price"]["flash"]),
            ("c2", ECONOMY["player_gadget_price"]["c2"]),
            ("decoy", ECONOMY["player_grenade_price"]["decoy"]),
        ]
        for item, price in buy_order:
            if rem >= price:
                load[item] += 1
                rem -= price
        return load

    def _apply_attacker_loadout(self, load: dict[str, Any]) -> None:
        wid = normalize_weapon_id(str(load.get("weapon", "x13")))
        atier = int(clamp(int(load.get("armor_tier", 1)), 0, 2))
        self.op.equip_weapon(wid)
        self.op.armor_tier = atier
        self.op.armor = 100.0 if atier >= 1 else 0.0
        self.op.has_helmet = atier >= 2
        for g in ("flash", "smoke", "frag", "decoy"):
            self.op.grenades[g] = int(clamp(int(load.get(g, 0)), 0, 2))
        for gd in ("c2", "fake_c2", "wedge", "silent_breach"):
            self.op.gadgets[gd] = int(clamp(int(load.get(gd, 0)), 0, 3))

    def _default_defender_plan(self, round_num: int) -> list[dict[str, Any]]:
        if round_num == 1:
            return [
                {"slot": 0, "is_king": True, "role": "king", "weapon": "x13", "armor_tier": 1, "grenades": 0, "grenade_type": ""},
                {"slot": 1, "is_king": False, "role": "site_b_anchor", "weapon": "mps5", "armor_tier": 0, "grenades": 1, "grenade_type": "flash"},
                {"slot": 2, "is_king": False, "role": "support", "weapon": "x13", "armor_tier": 0, "grenades": 1, "grenade_type": "frag"},
                {"slot": 3, "is_king": False, "role": "mid_controller", "weapon": "x18", "armor_tier": 0, "grenades": 0, "grenade_type": ""},
                {"slot": 4, "is_king": False, "role": "site_a_anchor", "weapon": "x13", "armor_tier": 0, "grenades": 1, "grenade_type": "frag"},
                {"slot": 5, "is_king": False, "role": "flanker", "weapon": "x13", "armor_tier": 0, "grenades": 0, "grenade_type": ""},
            ]
        # Scaled full-buy respecting handicap tier
        rif = "urgi" if self.handicap_tier >= 1 else "aksu"
        smg = "aksu" if self.handicap_tier >= 1 else "mps5"
        return [
            {"slot": 0, "is_king": True, "role": "king", "weapon": smg, "armor_tier": 2, "grenades": 1, "grenade_type": "flash"},
            {"slot": 1, "is_king": False, "role": "site_b_anchor", "weapon": rif, "armor_tier": 1, "grenades": 1, "grenade_type": "frag"},
            {"slot": 2, "is_king": False, "role": "support", "weapon": smg, "armor_tier": 1, "grenades": 1, "grenade_type": "smoke"},
            {"slot": 3, "is_king": False, "role": "mid_controller", "weapon": rif, "armor_tier": 1, "grenades": 1, "grenade_type": "flash"},
            {"slot": 4, "is_king": False, "role": "site_a_anchor", "weapon": rif, "armor_tier": 1, "grenades": 1, "grenade_type": "frag"},
            {"slot": 5, "is_king": False, "role": "flanker", "weapon": smg, "armor_tier": 0, "grenades": 1, "grenade_type": "frag"},
        ]

    # -----------------------------------------------------------------------
    # Helpers: live geometry masks, events, intel
    # -----------------------------------------------------------------------
    def _closed_doors(self) -> set[str]:
        return {did for did, d in self.doors.items() if d.blocks_los}

    def _impassable_doors(self) -> set[str]:
        return {did for did, d in self.doors.items() if d.blocks_nav}

    def _closed_unlocked_doors(self) -> set[str]:
        return {did for did, d in self.doors.items() if d.state == "closed"}

    def _live_smoke_cylinders(self) -> list[tuple[float, float, float, float, float]]:
        out = []
        for s in self.active_smokes:
            r = s.current_radius(self.time_s)
            if r > 20.0:
                out.append((s.x, s.y, s.z - 20.0, s.z + GRENADES["smoke_height_cm"], r))
        return out

    def _emit_event(self, ev: dict[str, Any], def_vm: SandboxedLuaVM | None, att_vm: SandboxedLuaVM | None, to_def: bool = True, to_att: bool = False) -> None:
        self.events_log.append({"t": round(self.time_s, 2), **ev})
        if to_def and def_vm is not None:
            def_vm.call_hook("on_event", self._build_defender_ctx(), ev)
        if to_att and att_vm is not None:
            att_vm.call_hook("on_event", self._build_attacker_ctx(), ev)

    def _emit_sound(
        self,
        by_player: bool,
        source: str,
        subkind: str,
        x: float, y: float, z: float,
        base_range_cm: float,
        suppressed: bool = False,
    ) -> None:
        """Emit acoustic intel with 3D wall occlusion, uncertainty noise, and 0.45 s report delay."""
        closed = self._closed_doors()
        zn = self.geom.zone_at(x, y, z)
        if by_player:
            # Bots & unhacked CCTVs listen to attacker sounds
            listeners: list[tuple[str, float, float, float, bool]] = [
                (b.id, b.x, b.y, b.eye_z, False) for b in self.bots if b.alive
            ] + [
                (c.id, c.x, c.y, c.z, True) for c in self.cctvs.values() if c.operational and not c.hacked and not c.destroyed
            ]
            best: IntelEntry | None = None
            for lid, lx, ly, lz, is_cam in listeners:
                d = math.sqrt((lx - x) ** 2 + (ly - y) ** 2 + (lz - (z + 80.0)) ** 2)
                max_r = min(base_range_cm, OBJECTIVES["cctv_hear_cm"]) if is_cam else base_range_cm
                if d > max_r:
                    continue
                walls = self.geom.count_walls_crossed(x, y, z + 90.0, lx, ly, lz, closed_doors=closed)
                atten = 1.0 if walls == 0 else (0.65 if walls == 1 else 0.38)
                if suppressed and source == "shot_heard":
                    atten *= 0.50
                if d > max_r * atten:
                    continue
                unc_m = clamp((d / 750.0) * (1.0 + 0.85 * walls), 0.8, 11.0)
                if best is None or unc_m < best.uncertainty_m:
                    nx = x + self.rng.gauss(0.0, unc_m * 45.0)
                    ny = y + self.rng.gauss(0.0, unc_m * 45.0)
                    best = IntelEntry(
                        source=source, subkind=subkind, zone=zn,
                        listener_zone=self.geom.zone_at(lx, ly, lz),
                        listener_bot_id=lid, listener_is_camera=is_cam,
                        x=nx, y=ny, z=z, created_t=self.time_s,
                        deliver_t=self.time_s + CTRL_V1["noise_report_delay_s"],
                        uncertainty_m=round(unc_m, 2), walls=walls, suppressed=suppressed,
                    )
            if best is not None:
                self.def_heard_intel.append(best)
                if len(self.def_heard_intel) > 32:
                    self.def_heard_intel = self.def_heard_intel[-32:]
        else:
            # Attacker hears defender gunfire / uncrouched sprint / door / explosions
            if not self.op.alive:
                return
            d = math.sqrt((self.op.x - x) ** 2 + (self.op.y - y) ** 2 + (self.op.eye_z - (z + 80.0)) ** 2)
            if d > base_range_cm:
                return
            walls = self.geom.count_walls_crossed(x, y, z + 90.0, self.op.x, self.op.y, self.op.eye_z, closed_doors=closed)
            atten = 1.0 if walls == 0 else (0.65 if walls == 1 else 0.38)
            if d > base_range_cm * atten:
                return
            unc_m = clamp((d / 750.0) * (1.0 + 0.85 * walls), 0.8, 12.0)
            nx = x + self.rng.gauss(0.0, unc_m * 45.0)
            ny = y + self.rng.gauss(0.0, unc_m * 45.0)
            self.att_heard_intel.append(
                IntelEntry(
                    source=source, subkind=subkind, zone=zn,
                    listener_zone=self.geom.zone_at(self.op.x, self.op.y, self.op.z),
                    listener_bot_id="operative", listener_is_camera=False,
                    x=nx, y=ny, z=z, created_t=self.time_s,
                    deliver_t=self.time_s + CTRL_V1["noise_report_delay_s"],
                    uncertainty_m=round(unc_m, 2), walls=walls, suppressed=suppressed,
                )
            )
            if len(self.att_heard_intel) > 32:
                self.att_heard_intel = self.att_heard_intel[-32:]

    # -----------------------------------------------------------------------
    # Defender Lua cmd.* Bindings (UE5 LUA_API.md parity)
    # -----------------------------------------------------------------------
    def _make_defender_cmds(self, def_vm_holder: list[SandboxedLuaVM | None]) -> dict[str, Any]:
        def _get_bot(bid: Any) -> BotState | None:
            return self.bots_by_id.get(str(bid))

        def _order_move(b: BotState, x: float, y: float, z: float, sprint: bool, hold_sec: float, keep_defuse: bool = False) -> bool:
            if not b.alive:
                return False
            # Cancel active defuse if overridden by a normal move command
            if not keep_defuse and b.defuse_terminal_id:
                b.defuse_terminal_id = ""
                b.defuse_progress_s = 0.0
                if self.defuser_bot_id == b.id:
                    self.defuser_bot_id = ""
            b.move_target = (float(x), float(y), float(z))
            b.sprinting = bool(sprint)
            b.move_override_until = self.time_s + max(0.5, float(hold_sec or 4.0))
            b.stop_hold_until = -1.0
            b.path = self.nav.find_path(
                (b.x, b.y, b.z), b.move_target,
                impassable_doors=self._impassable_doors(),
                closed_unlocked_doors=self._closed_unlocked_doors(),
            )
            return True

        def bot_move(bid: Any, x: Any, y: Any, z: Any, sprint: Any = False, hold_sec: Any = 4.0) -> bool:
            b = _get_bot(bid)
            if not b:
                return False
            return _order_move(b, float(x), float(y), float(z), bool(sprint), float(hold_sec or 4.0))

        def bot_move_zone(bid: Any, zone_id: Any, sprint: Any = False, hold_sec: Any = 5.0) -> bool:
            b = _get_bot(bid)
            zn = self.geom.zone_by_id.get(str(zone_id))
            if not b or not zn:
                return False
            pt = self.nav.nodes[self.nav.nearest_node(float(zn["x"]), float(zn["y"]), float(zn["z"]))]
            return _order_move(b, pt[0], pt[1], pt[2], bool(sprint), float(hold_sec or 5.0))

        def bot_take_cover_node(bid: Any, cover_id: Any, hold_sec: Any = 5.0) -> bool:
            b = _get_bot(bid)
            cn = self.geom.cover_by_id.get(str(cover_id))
            if not b or not cn:
                return False
            b.cover_node_id = str(cover_id)
            tx, ty, tz = float(cn["x"]), float(cn["y"]), float(cn["z"])
            # For tall corner cover (low=False), use the baked peek position when standing & ready
            # so bots actually have overwatch LOS along their documented sees_doors!
            if not b.crouch and not b.weapon_tucked and "px" in cn:
                px, py, pz = float(cn["px"]), float(cn["py"]), float(cn["pz"])
                if (px != tx or py != ty) and self.geom.capsule_fits(px, py, pz, radius=22.0):
                    tx, ty, tz = px, py, pz
            return _order_move(b, tx, ty, tz, True, float(hold_sec or 5.0))

        def bot_take_cover(bid: Any, a: Any, b_: Any = None, c: Any = None, r: Any = 400.0, hold_sec: Any = 5.0) -> bool:
            bot = _get_bot(bid)
            if not bot:
                return False
            if isinstance(a, str):
                zn = self.geom.zone_by_id.get(a)
                if not zn:
                    return False
                tx, ty, tz = float(zn["x"]), float(zn["y"]), float(zn["z"])
            else:
                tx, ty, tz = float(a), float(b_ or bot.y), float(c or bot.z)
            # Pick nearest cover node to target
            best_cn = min(self.geom.cover_nodes, key=lambda n: (float(n["x"]) - tx) ** 2 + (float(n["y"]) - ty) ** 2 + ((float(n["z"]) - tz) * 3.0) ** 2)
            bot.cover_node_id = best_cn["id"]
            return _order_move(bot, float(best_cn["x"]), float(best_cn["y"]), float(best_cn["z"]), True, float(hold_sec or 5.0))

        def bot_stop(bid: Any, hold_sec: Any = 2.0) -> bool:
            b = _get_bot(bid)
            if not b or not b.alive:
                return False
            b.move_target = None
            b.path = []
            b.sprinting = False
            b.stop_hold_until = self.time_s + max(0.2, float(hold_sec or 2.0))
            return True

        def bot_crouch(bid: Any, flag: Any = True, hold_sec: Any = 2.0) -> bool:
            b = _get_bot(bid)
            if not b or not b.alive:
                return False
            b.crouch = bool(flag)
            b.crouch_until = self.time_s + max(0.2, float(hold_sec or 2.0))
            return True

        def bot_look(bid: Any, x: Any, y: Any, z: Any, sec: Any = 1.5, force: Any = False) -> bool:
            b = _get_bot(bid)
            if not b or not b.alive:
                return False
            b.look_target = (float(x), float(y), float(z))
            b.look_until = self.time_s + max(0.2, float(sec or 1.5))
            b.look_force = bool(force)
            return True

        def bot_suppress(bid: Any, x: Any, y: Any, z: Any, sec: Any = 2.0) -> bool:
            b = _get_bot(bid)
            if not b or not b.alive:
                return False
            b.suppress_target = (float(x), float(y), float(z))
            b.suppress_until = self.time_s + max(0.3, float(sec or 2.0))
            return True

        def _parse_throw_opts(opts: Any) -> tuple[bool, bool, float, str]:
            d = lua_to_py(opts) if opts is not None else {}
            if not isinstance(d, dict):
                return True, False, 0.0, "auto"
            allow_ff = True
            if "safe" in d and bool(d["safe"]):
                allow_ff = False
            if "allow_ff" in d:
                allow_ff = bool(d["allow_ff"])
            force = bool(d.get("force", False))
            power = float(d.get("power", 0.0) or 0.0)
            arc = str(d.get("arc", "auto") or "auto").lower()
            return allow_ff, force, power, arc

        def _commit_bot_grenade(b: BotState, gt: str, plan: Any, target_xyz: tuple[float, float, float], profile: str = "footsteps") -> tuple[bool, str]:
            b.grenades -= 1
            if b.grenades == 0:
                b.grenade_type = ""
            b.grenades_thrown += 1
            b.grenade_cd_s = GRENADES["bot_personal_cd_s"]
            b.throw_anim_until = self.time_s + 0.45
            b.last_grenade_blocked_reason = ""
            gid = self.next_grenade_id
            self.next_grenade_id += 1
            init_spd = plan.path[0][4] if plan.path else math.sqrt(plan.velocity[0]**2 + plan.velocity[1]**2 + plan.velocity[2]**2)
            self.active_grenades.append(
                ActiveGrenade(
                    gtype=gt, by_player=False, thrower_id=b.id,
                    start=plan.start_pos, pos=plan.start_pos, det_pos=plan.detonate_pos,
                    spawn_t=self.time_s, det_t=self.time_s + plan.flight_time_s,
                    gid=gid, speed=init_spd, path=plan.path,
                    decoy_profile=profile,
                )
            )
            self.events_log.append({
                "t": round(self.time_s, 2),
                "type": "grenade_throw",
                "gid": gid,
                "by_player": False,
                "thrower_id": b.id,
                "grenade_type": gt,
                "x": round(plan.start_pos[0], 1),
                "y": round(plan.start_pos[1], 1),
                "z": round(plan.start_pos[2], 1),
                "tx": round(plan.detonate_pos[0], 1),
                "ty": round(plan.detonate_pos[1], 1),
                "tz": round(plan.detonate_pos[2], 1),
            })
            vm_def = def_vm_holder[0]
            if vm_def is not None:
                ev_gt: dict[str, Any] = {
                    "type": "bot_grenade_thrown", "bot_id": b.id, "role": b.role,
                    "grenade_type": gt, "x": round(target_xyz[0], 1), "y": round(target_xyz[1], 1), "z": round(target_xyz[2], 1),
                    "remaining_grenades": b.grenades,
                }
                if gt == "decoy":
                    ev_gt["profile"] = profile
                    ev_gt["delay_s"] = 0.0
                vm_def.call_hook("on_event", self._build_defender_ctx(), ev_gt)
            return True, "ok"

        def _throw(bid: Any, x: Any, y: Any, z: Any, gtype: str | None = None, profile: str = "footsteps", opts: Any = None) -> tuple[bool, str]:
            b = _get_bot(bid)
            if not b:
                return False, "bot_not_found"
            if not b.alive:
                return False, "bot_dead"
            if b.grenades <= 0:
                b.last_grenade_blocked_reason = "no_grenades"
                return False, "no_grenades"
            gt = (gtype or b.grenade_type or "frag").lower()
            if b.grenade_type and gtype and b.grenade_type != gt:
                b.last_grenade_blocked_reason = "no_grenades"
                return False, "no_grenades"
            if b.grenade_cd_s > 0.0:
                b.last_grenade_blocked_reason = "cooldown"
                return False, "cooldown"
            allow_ff, force, power, arc = _parse_throw_opts(opts)
            allies = [(ob.x, ob.y, ob.z) for ob in self.bots if ob.alive and ob.id != b.id]
            plan = plan_grenade_throw(
                self.geom, (b.x, b.y, b.z), (float(x), float(y), float(z)), gt, self._closed_doors(), allies,
                allow_ff=allow_ff, force=force, power=power, arc=arc,
            )
            if not plan.ok:
                b.last_grenade_blocked_reason = plan.reason
                return False, plan.reason
            return _commit_bot_grenade(b, gt, plan, (float(x), float(y), float(z)), profile)

        def bot_throw_dir(bid: Any, gtype: Any, yaw: Any, pitch: Any, power: Any = 1.0, opts: Any = None) -> tuple[bool, str]:
            b = _get_bot(bid)
            if not b:
                return False, "bot_not_found"
            if not b.alive:
                return False, "bot_dead"
            if b.grenades <= 0:
                b.last_grenade_blocked_reason = "no_grenades"
                return False, "no_grenades"
            gt_raw = str(gtype or "default").lower().strip()
            gt = (b.grenade_type or "frag").lower() if gt_raw in ("", "default") else gt_raw
            if b.grenade_type and gt_raw not in ("", "default") and b.grenade_type != gt:
                b.last_grenade_blocked_reason = "no_grenades"
                return False, "no_grenades"
            if b.grenade_cd_s > 0.0:
                b.last_grenade_blocked_reason = "cooldown"
                return False, "cooldown"
            prof = "footsteps"
            d_opts = lua_to_py(opts) if opts is not None else {}
            if isinstance(d_opts, dict) and d_opts.get("profile"):
                prof = str(d_opts["profile"])
            plan = plan_grenade_dir(self.geom, (b.x, b.y, b.z), float(yaw), float(pitch), float(power or 1.0), gt, self._closed_doors())
            return _commit_bot_grenade(b, gt, plan, plan.detonate_pos, prof)

        def can_throw_grenade(bid: Any, x: Any, y: Any, z: Any, gtype: Any = "flash", opts: Any = None) -> tuple[bool, str]:
            b = _get_bot(bid)
            if not b or not b.alive:
                return False, "bot_dead"
            allow_ff, force, power, arc = _parse_throw_opts(opts)
            allies = [(ob.x, ob.y, ob.z) for ob in self.bots if ob.alive and ob.id != b.id]
            plan = plan_grenade_throw(
                self.geom, (b.x, b.y, b.z), (float(x), float(y), float(z)), str(gtype or "flash").lower(),
                self._closed_doors(), allies, allow_ff=allow_ff, force=force, power=power, arc=arc,
            )
            return plan.ok, plan.reason

        def predict_grenade_lua(spec_raw: Any) -> Any:
            spec = lua_to_py(spec_raw) if spec_raw is not None else {}
            if not isinstance(spec, dict):
                return py_to_lua(def_vm_holder[0].rt, {"valid": False, "ok": False, "reason": "invalid_args"})
            b = _get_bot(spec.get("bot_id")) if spec.get("bot_id") else None
            gt = str(spec.get("type") or (b.grenade_type if b and b.grenade_type else "frag")).lower()
            if gt == "default":
                gt = (b.grenade_type if b and b.grenade_type else "frag").lower()
            closed = self._closed_doors()
            has_orig = ("x" in spec and "y" in spec and spec["x"] is not None and spec["y"] is not None)
            if "yaw" in spec and "pitch" in spec and spec["yaw"] is not None and spec["pitch"] is not None:
                pwr = float(spec.get("power") or 1.0)
                if has_orig:
                    orig = (float(spec["x"]), float(spec["y"]), float(spec.get("z", 0.0)))
                    yr = math.radians(float(spec["yaw"]))
                    pr = math.radians(max(-85.0, min(85.0, float(spec["pitch"]))))
                    spd = GRENADES["throw_speed_cms"] * max(0.25, min(1.0, pwr))
                    vel = (spd * math.cos(pr) * math.cos(yr), spd * math.cos(pr) * math.sin(yr), spd * math.sin(pr))
                elif b:
                    p = plan_grenade_dir(self.geom, (b.x, b.y, b.z), float(spec["yaw"]), float(spec["pitch"]), pwr, gt, closed)
                    orig, vel = p.start_pos, p.velocity
                else:
                    return py_to_lua(def_vm_holder[0].rt, {"valid": False, "ok": False, "reason": "missing_origin"})
                solved, reason = True, "ok"
            else:
                tx = float(spec.get("target_x", 0.0))
                ty = float(spec.get("target_y", 0.0))
                tz = float(spec.get("target_z", 0.0))
                tpos = (float(spec["x"]), float(spec["y"]), float(spec.get("z", 0.0)) - 145.0) if has_orig else ((b.x, b.y, b.z) if b else None)
                if tpos is None:
                    return py_to_lua(def_vm_holder[0].rt, {"valid": False, "ok": False, "reason": "missing_origin_or_bot_id"})
                p = plan_grenade_throw(
                    self.geom, tpos, (tx, ty, tz), gt, closed, None,
                    allow_ff=True, force=True, power=float(spec.get("power") or 0.0), arc=str(spec.get("arc") or "auto"),
                )
                orig, vel, solved, reason = p.start_pos, p.velocity, p.ok, p.reason
            allies_info = [
                {"bot_id": ob.id, "is_self": (b is not None and ob.id == b.id), "x": ob.x, "y": ob.y, "z": ob.z, "yaw": ob.yaw, "armor": ob.armor}
                for ob in self.bots if ob.alive
            ]
            probes = spec.get("probes") if isinstance(spec.get("probes"), list) else []
            res = predict_grenade_sim(self.geom, orig, vel, gt, closed, allies_info, probes, solved=solved, reason=reason)
            return py_to_lua(def_vm_holder[0].rt, res)

        def bot_defuse_terminal(bid: Any, tid: Any = None) -> tuple[bool, str]:
            b = _get_bot(bid)
            if not b or not b.alive:
                return False, "bot_dead"
            term = None
            if tid:
                term = self.terminals.get(str(tid))
            else:
                for t in self.terminals.values():
                    if t.status == "hacking":
                        term = t
                        break
            if not term or term.status != "hacking":
                return False, "no_active_hack"
            self.defuser_bot_id = b.id
            b.defuse_terminal_id = term.id
            b.defuse_progress_s = 0.0
            _order_move(b, term.x, term.y, term.z, True, 12.0, keep_defuse=True)
            return True, "ok"

        def cancel_defuse(_reason: Any = "manual_cancel") -> bool:
            if self.defuser_bot_id and self.defuser_bot_id in self.bots_by_id:
                b = self.bots_by_id[self.defuser_bot_id]
                b.defuse_terminal_id = ""
                b.defuse_progress_s = 0.0
            self.defuser_bot_id = ""
            return True

        def door_action(did: Any, act: Any) -> tuple[bool, str]:
            d = self.doors.get(str(did))
            if not d:
                return False, "door_not_found"
            if d.state == "breached":
                return False, "already_breached"
            a = str(act or "").lower()
            if d.locked_by_player_override and a in ("open", "close", "lock", "force_lock", "unlock"):
                return False, "door_locked_by_player_override"
            if a in ("lock", "force_lock"):
                if d.has_wedge:
                    return False, "door_wedged"
                if self.time_s < d.lock_cd_until or self.time_s < d.silent_breach_immune_until:
                    return False, "cooldown"
                if not self.fortress_active and (self.lock_mode in ("windup", "room_lockdown") or self.lock_circuit_cd_rem > 0.0):
                    return False, "circuit_busy"
                if not self.fortress_active:
                    self.funnel_locked_doors = [
                        fd for fd in self.funnel_locked_doors
                        if fd in self.doors and self.doors[fd].state == "locked" and not self.doors[fd].locked_by_player_override
                    ]
                    if d.id not in self.funnel_locked_doors:
                        while len(self.funnel_locked_doors) >= 2:
                            old_id = self.funnel_locked_doors.pop(0)
                            old_d = self.doors.get(old_id)
                            if old_d and old_d.state == "locked" and not old_d.locked_by_player_override:
                                old_d.state = "closed"
                                old_d.lock_expire_t = 1e9
                                old_d.lock_cd_until = self.time_s + OBJECTIVES["door_lock_cd_s"]
                        self.funnel_locked_doors.append(d.id)
                d.state = "locked"
                d.lock_expire_t = (
                    self.time_s + OBJECTIVES["lock_room_overheat_ext_s"]
                    if (self.extraction_active and not self.fortress_active)
                    else 1e9
                )
                # UE5 parity: sealing all intact doors of a tactical room auto-escalates to RoomLockdown with overheat!
                if not self.fortress_active:
                    for cand_rid in (d.room, d.secondary_room):
                        if not cand_rid:
                            continue
                        rm = self.geom.room_by_id.get(cand_rid)
                        if not rm:
                            continue
                        intact = [self.doors[rd] for rd in rm.get("doors", []) if rd in self.doors and self.doors[rd].state != "breached"]
                        if intact and all(dd.state in ("locked", "wedged") for dd in intact):
                            for fd in list(self.funnel_locked_doors):
                                if fd not in rm.get("doors", []):
                                    fdd = self.doors.get(fd)
                                    if fdd and fdd.state == "locked" and not fdd.locked_by_player_override:
                                        fdd.state = "open"
                                        fdd.lock_expire_t = 1e9
                            self.funnel_locked_doors.clear()
                            self.lock_mode = "room_lockdown"
                            self.locked_room = cand_rid
                            self.lock_overheat_rem = OBJECTIVES["lock_room_overheat_ext_s"] if self.extraction_active else OBJECTIVES["lock_room_overheat_s"]
                            break
                return True, "ok"
            if a == "unlock":
                if d.state == "locked":
                    d.state = "closed"
                    d.lock_cd_until = self.time_s + OBJECTIVES["door_lock_cd_s"]
                return True, "ok"
            if a == "close":
                if d.state != "open":
                    return False, "not_open"
                if self.time_s < d.remote_close_cd_until or self.time_s < d.silent_breach_immune_until:
                    return False, "cooldown"
                d.state = "closed"
                return True, "ok"
            if a == "open":
                if d.state in ("closed", "locked"):
                    d.state = "open"
                    return True, "ok"
                return False, "cannot_open"
            if a in ("arm_breach", "explosive_breach", "breach"):
                # Must have living bot within 260 cm 2D & |dZ| <= 180 cm
                near = any(
                    b.alive and math.hypot(b.x - d.x, b.y - d.y) <= OBJECTIVES["door_breach_reach_cm"] and abs(b.z - d.z) <= OBJECTIVES["door_max_dz_cm"]
                    for b in self.bots
                )
                if not near:
                    return False, "no_bot_in_breach_reach_260cm"
                d.state = "breach_armed"
                d.breach_remaining_s = OBJECTIVES["door_c2_fuse_s"]
                d.breach_by_player = False
                return True, "ok"
            return False, "invalid_action"

        def bot_door(bid: Any, did: Any, act: Any) -> tuple[bool, str]:
            b = _get_bot(bid)
            d = self.doors.get(str(did))
            if not b or not b.alive or not d:
                return False, "invalid"
            if math.hypot(b.x - d.x, b.y - d.y) > OBJECTIVES["door_bot_interact_cm"] or abs(b.z - d.z) > OBJECTIVES["door_max_dz_cm"]:
                return False, "too_far"
            if d.locked_by_player_override or d.state == "breached":
                return False, "blocked"
            a = str(act or "").lower()
            if a == "open" and d.state in ("closed", "locked"):
                d.state = "open"
                return True, "ok"
            if a == "close" and d.state == "open":
                d.state = "closed"
                return True, "ok"
            return False, "invalid_state"

        def lock_room(room_id: Any, lock: Any = True) -> tuple[bool, Any]:
            rid = str(room_id)
            rm = self.geom.room_by_id.get(rid)
            if not rm:
                return False, None
            want_lock = bool(lock)
            vm = def_vm_holder[0]
            if not want_lock:
                if self.locked_room == rid or self.pending_room == rid:
                    self._release_room_lockdown()
                return True, py_to_lua(vm.rt, {"room_id": rid, "lock": False, "windup_s": 0.0}) if vm else True
            if self.lock_mode in ("windup", "room_lockdown") or self.lock_circuit_cd_rem > 0.0 or self.fortress_active:
                return False, None
            self.lock_mode = "windup"
            self.pending_room = rid
            self.lock_windup_rem = OBJECTIVES["lock_room_windup_s"]
            friends = [b.id for b in self.bots if b.alive and self.geom.room_at(b.x, b.y, b.z) == rid]
            info = {"room_id": rid, "lock": True, "windup_s": OBJECTIVES["lock_room_windup_s"], "blocks_active_defuser": False, "friendly_bots_inside": friends}
            return True, py_to_lua(vm.rt, info) if vm else info

        def set_ai_fortress(enabled: Any, room_id: Any = "", _door_ids: Any = None) -> bool:
            if not bool(enabled):
                self._disable_fortress()
                return True
            if self.extraction_active:
                return False
            rid = str(room_id)
            rm = self.geom.room_by_id.get(rid)
            if not rm:
                return False
            if self.fortress_active and self.fortress_room == rid:
                return True
            if self.fortress_switch_cd_rem > 0.0:
                return False
            has_def = any(b.alive and self.geom.room_at(b.x, b.y, b.z) == rid for b in self.bots)
            has_att = self.op.alive and self.geom.room_at(self.op.x, self.op.y, self.op.z) == rid
            if not has_def or has_att:
                return False
            if self.fortress_active:
                self._disable_fortress()
            self.fortress_active = True
            self.fortress_room = rid
            self.fortress_switch_cd_rem = OBJECTIVES["fortress_switch_cd_s"]
            self.fortress_doors = []
            for did in rm.get("doors", [])[: OBJECTIVES["fortress_max_doors"]]:
                d = self.doors.get(did)
                if d and d.state != "breached" and not d.has_wedge and not d.locked_by_player_override and self.time_s >= d.silent_breach_immune_until:
                    d.state = "locked"
                    self.fortress_doors.append(did)
            if not self.fortress_credit_granted:
                self.fortress_credit_granted = True
                self.op.breach_credit += OBJECTIVES["fortress_breach_credit"]
                # Auto-buy a C2 or Silent Breach if operative has none and gets breach credit
                if self.op.gadgets["c2"] == 0 and self.op.gadgets["silent_breach"] == 0:
                    self.op.gadgets["c2"] += 1
                    self.op.breach_credit = max(0, self.op.breach_credit - 450)
            return True

        def set_bot_combat(bid: Any, profile: Any, sec: Any = 3.0) -> bool:
            prof = str(profile or "normal").lower()
            if prof in ("holdfire", "stealth"):
                prof = "hold_fire"
            targets = self.bots if str(bid) == "all" else ([_get_bot(bid)] if _get_bot(bid) else [])
            for b in targets:
                b.combat_profile = prof
                b.combat_profile_until = self.time_s + max(0.3, float(sec or 3.0))
            return bool(targets)

        def set_bot_priorities(bid: Any, tbl: Any) -> tuple[bool, str]:
            d = lua_to_py(tbl)
            if not isinstance(d, dict):
                return False, "invalid_table"
            targets = self.bots if str(bid) == "all" else ([_get_bot(bid)] if _get_bot(bid) else [])
            for b in targets:
                for k, v in d.items():
                    ch = PRIORITY_ALIASES.get(str(k).lower(), str(k).lower())
                    if ch in b.priorities:
                        b.priorities[ch] = int(clamp(int(v), 0, 100))
            return True, "ok"

        def reset_bot_priorities(bid: Any = "all") -> bool:
            targets = self.bots if str(bid or "all") == "all" else ([_get_bot(bid)] if _get_bot(bid) else [])
            for b in targets:
                b.priorities = dict(DEFAULT_PRIORITIES)
            return True

        def set_bot_cover_policy(bid: Any, pol: Any) -> bool:
            targets = self.bots if str(bid) == "all" else ([_get_bot(bid)] if _get_bot(bid) else [])
            for b in targets:
                b.cover_policy = str(pol or "baked_auto")
            return True

        def bot_tuck_weapon(bid: Any, tucked: Any) -> bool:
            b = _get_bot(bid)
            if not b:
                return False
            was = b.weapon_tucked
            b.weapon_tucked = bool(tucked)
            if was and not b.weapon_tucked:
                b.weapon_raise_until = self.time_s + EXPOSURE["low_ready_raise_s"]
            return True

        def focus_cctv(cid: Any, zone_id: Any) -> bool:
            c = self.cctvs.get(str(cid))
            zn = self.geom.zone_by_id.get(str(zone_id))
            if not c or not zn or not c.operational or c.hacked or c.destroyed:
                return False
            want = yaw_between(c.x, c.y, float(zn["x"]), float(zn["y"]))
            delta = clamp(angle_diff_deg(c.base_yaw, want), -c.max_pan, c.max_pan)
            c.focus_target_yaw = (c.base_yaw + delta) % 360.0
            return True

        def move_squad(sq_id: Any, zone_id: Any) -> bool:
            zn = self.geom.zone_by_id.get(str(zone_id))
            if not zn:
                return False
            pt = self.nav.nodes[self.nav.nearest_node(float(zn["x"]), float(zn["y"]), float(zn["z"]))]
            ok = False
            for b in self.bots:
                if b.alive and b.squad == str(sq_id):
                    ok = _order_move(b, pt[0], pt[1], pt[2], True, 6.0) or ok
            return ok

        def set_posture(sq_id: Any, posture: Any) -> bool:
            self.squad_postures[str(sq_id)] = str(posture or "hold")
            return True

        def set_aimed_slots(slots: Any) -> bool:
            self.aimed_slots = int(clamp(int(slots or 2), 1, 5))
            return True

        def set_extraction_strategy(strat: Any) -> bool:
            self.extraction_strategy = str(strat or "camp_exit")
            return True

        def set_directive(name: Any) -> bool:
            self.directive = str(name or "")[:64]
            return True

        def log_msg(msg: Any) -> bool:
            if len(self.lua_logs_def) < 250:
                self.lua_logs_def.append(f"[{round(self.time_s, 2):5.1f}s] {msg}")
            return True

        def raycast_cmd(x1: Any, y1: Any, z1: Any, x2: Any, y2: Any, z2: Any) -> Any:
            if self.raycast_budget_def >= 16:
                return False, "budget_exceeded"
            self.raycast_budget_def += 1
            h = self.geom.raycast(float(x1), float(y1), float(z1), float(x2), float(y2), float(z2), closed_doors=self._closed_doors())
            vm = def_vm_holder[0]
            res = {"hit": h.hit, "dist_cm": round(h.dist, 1), "x": round(h.x, 1), "y": round(h.y, 1), "z": round(h.z, 1), "nx": round(h.nx, 3), "ny": round(h.ny, 3), "nz": round(h.nz, 3), "surface_type": h.surface_type, "door_id": h.door_id}
            return py_to_lua(vm.rt, res) if vm else res

        def eval_concealment_cmd(x: Any, y: Any, z: Any, yaw: Any, weapon: Any = "aksu", crouch: Any = False, tucked: Any = False, respect_closed: Any = True) -> Any:
            if self.raycast_budget_def >= 16:
                return False, "budget_exceeded"
            self.raycast_budget_def += 1
            res = self.geom.eval_concealment(float(x), float(y), float(z), float(yaw), str(weapon or "aksu"), bool(crouch), bool(tucked), bool(respect_closed), self._closed_doors())
            vm = def_vm_holder[0]
            return py_to_lua(vm.rt, res) if vm else res

        def group_crossfire(left_ids: Any, right_ids: Any, x: Any, y: Any, z: Any) -> bool:
            lids = lua_to_py(left_ids) or []
            rids = lua_to_py(right_ids) or []
            tx, ty, tz = float(x), float(y), float(z)
            for bid in (lids if isinstance(lids, list) else []):
                b = _get_bot(bid)
                if b and b.alive:
                    _order_move(b, tx - 350.0, ty + 200.0, tz, True, 4.0)
                    bot_look(bid, tx, ty, tz + 100.0, 4.0, False)
            for bid in (rids if isinstance(rids, list) else []):
                b = _get_bot(bid)
                if b and b.alive:
                    _order_move(b, tx + 350.0, ty - 200.0, tz, True, 4.0)
                    bot_look(bid, tx, ty, tz + 100.0, 4.0, False)
            return True

        def group_pin_and_flank(pin_ids: Any, flank_ids: Any, x: Any, y: Any, z: Any, fx: Any = None, fy: Any = None, fz: Any = None) -> bool:
            pids = lua_to_py(pin_ids) or []
            fids = lua_to_py(flank_ids) or []
            for bid in (pids if isinstance(pids, list) else []):
                bot_suppress(bid, x, y, z, 3.0)
            for bid in (fids if isinstance(fids, list) else []):
                _order_move(_get_bot(bid), float(fx or x), float(fy or y), float(fz or z), True, 5.0) if _get_bot(bid) else None
            return True

        def group_flash_breach(sup_ids: Any, br_ids: Any, x: Any, y: Any, z: Any) -> bool:
            for bid in (lua_to_py(sup_ids) or []):
                _throw(bid, x, y, z, "flash")
            for bid in (lua_to_py(br_ids) or []):
                b = _get_bot(bid)
                if b:
                    _order_move(b, float(x), float(y), float(z), True, 4.0)
            return True

        def group_room_breach(room_id: Any, plan_tbl: Any) -> bool:
            items = lua_to_py(plan_tbl) or []
            if not isinstance(items, list):
                return False
            for entry in items:
                if not isinstance(entry, dict):
                    continue
                did = str(entry.get("door", ""))
                d = self.doors.get(did)
                mode = str(entry.get("mode", "hold_outside"))
                crouch_sil = bool(entry.get("crouch_silent", False))
                bots_l = entry.get("bots", [])
                if not isinstance(bots_l, list):
                    continue
                for bid in bots_l:
                    b = _get_bot(bid)
                    if not b or not b.alive or not d:
                        continue
                    if crouch_sil:
                        bot_crouch(bid, True, 4.0)
                    _order_move(b, d.x, d.y, d.z, not crouch_sil, 4.0)
                    if mode == "explosive_breach":
                        door_action(did, "explosive_breach")
                    elif mode == "throw_flash":
                        _throw(bid, d.x, d.y, d.z, "flash")
            return True

        return {
            "move_squad": move_squad,
            "set_posture": set_posture,
            "investigate_zone": move_squad,
            "form_group": lambda sqs, zid, pos="hold": [move_squad(s, zid) for s in (lua_to_py(sqs) or [])] and True,
            "focus_cctv": focus_cctv,
            "set_extraction_strategy": set_extraction_strategy,
            "bot_move": bot_move,
            "bot_move_zone": bot_move_zone,
            "bot_advance": lambda bid, x, y, z, sec=4.0: bot_move(bid, x, y, z, False, sec),
            "bot_take_cover": bot_take_cover,
            "bot_take_cover_node": bot_take_cover_node,
            "set_bot_cover_policy": set_bot_cover_policy,
            "bot_crouch": bot_crouch,
            "bot_look": bot_look,
            "bot_suppress": bot_suppress,
            "bot_stop": bot_stop,
            "bot_tuck_weapon": bot_tuck_weapon,
            "bot_throw_grenade": lambda bid, x, y, z, opts=None: _throw(bid, x, y, z, None, "footsteps", opts),
            "bot_throw_frag": lambda bid, x, y, z, opts=None: _throw(bid, x, y, z, "frag", "footsteps", opts),
            "bot_throw_flash": lambda bid, x, y, z, opts=None: _throw(bid, x, y, z, "flash", "footsteps", opts),
            "bot_throw_smoke": lambda bid, x, y, z, opts=None: _throw(bid, x, y, z, "smoke", "footsteps", opts),
            "bot_throw_dir": bot_throw_dir,
            "bot_throw_decoy": lambda bid, x, y, z, prof="footsteps", _delay=0.0, _opts=None: _throw(bid, x, y, z, "decoy", str(prof or "footsteps")),
            "can_throw_grenade": can_throw_grenade,
            "predict_grenade": predict_grenade_lua,
            "bot_defuse_terminal": bot_defuse_terminal,
            "cancel_defuse": cancel_defuse,
            "set_auto_defuse": lambda _flag: False,
            "set_bot_combat": set_bot_combat,
            "set_bot_priorities": set_bot_priorities,
            "reset_bot_priorities": reset_bot_priorities,
            "set_aimed_slots": set_aimed_slots,
            "door_action": door_action,
            "bot_door": bot_door,
            "lock_room": lock_room,
            "set_ai_fortress": set_ai_fortress,
            "set_stimulus_override": lambda *args: True,
            "clear_stimulus_overrides": lambda *args: True,
            "group_crossfire": group_crossfire,
            "group_pin_and_flank": group_pin_and_flank,
            "group_flash_breach": group_flash_breach,
            "group_smoke_push": lambda sm, ru, sx, sy, sz, dx, dy, dz: ([_throw(b, sx, sy, sz, "smoke") for b in (lua_to_py(sm) or [])], [bot_move(b, dx, dy, dz, True, 5.0) for b in (lua_to_py(ru) or [])]) and True,
            "group_room_breach": group_room_breach,
            "raycast": raycast_cmd,
            "eval_concealment": eval_concealment_cmd,
            "set_directive": set_directive,
            "log": log_msg,
        }

    # -----------------------------------------------------------------------
    # Attacker Lua cmd.* Bindings (Symmetric AttackerActionAPI)
    # -----------------------------------------------------------------------
    def _make_attacker_cmds(self, att_vm_holder: list[SandboxedLuaVM | None]) -> dict[str, Any]:
        def move_to(x: Any, y: Any, z: Any, stance: Any = "walk") -> bool:
            if not self.op.alive:
                return False
            st = str(stance or "walk").lower()
            if st not in ("walk", "crouch", "sprint"):
                st = "walk"
            self.op.cmd.stance = st
            goal = (float(x), float(y), float(z))
            self.op.cmd.move_target = goal
            self.op.cmd.stop_hold_until = -1.0
            self.op.cmd.want_plant_terminal = ""
            self.op.cmd.want_extract = False
            self.op.cmd.want_hack_cctv = ""
            if self.op.path_goal is None or math.hypot(goal[0] - self.op.path_goal[0], goal[1] - self.op.path_goal[1]) > 75.0 or not self.op.path:
                self.op.path_goal = goal
                self.op.path = self.nav.find_path(
                    (self.op.x, self.op.y, self.op.z), goal,
                    impassable_doors=self._impassable_doors(),
                    closed_unlocked_doors=self._closed_unlocked_doors(),
                )
            return bool(self.op.path)

        def move_zone(zone_id: Any, stance: Any = "walk") -> bool:
            zn = self.geom.zone_by_id.get(str(zone_id))
            if not zn:
                return False
            pt = self.nav.nodes[self.nav.nearest_node(float(zn["x"]), float(zn["y"]), float(zn["z"]))]
            return move_to(pt[0], pt[1], pt[2], stance)

        def take_cover_node(cover_id: Any, stance: Any = "crouch") -> bool:
            cn = self.geom.cover_by_id.get(str(cover_id))
            if not cn:
                return False
            return move_to(float(cn["x"]), float(cn["y"]), float(cn["z"]), stance)

        def stop(hold_sec: Any = 1.0) -> bool:
            self.op.cmd.move_target = None
            self.op.path = []
            self.op.path_goal = None
            self.op.cmd.stop_hold_until = self.time_s + max(0.1, float(hold_sec or 1.0))
            return True

        def set_stance(stance: Any) -> bool:
            st = str(stance or "walk").lower()
            if st in ("walk", "crouch", "sprint"):
                self.op.cmd.stance = st
                return True
            return False

        def set_ads(flag: Any) -> bool:
            self.op.cmd.ads = bool(flag)
            return True

        def set_strafe(mode: Any) -> bool:
            m = str(mode or "none").lower()
            if m in ("none", "left", "right", "adad"):
                self.op.cmd.strafe_mode = m
                return True
            return False

        def look_at(x: Any, y: Any, z: Any) -> bool:
            self.op.cmd.look_target = (float(x), float(y), float(z))
            self.op.cmd.look_yaw = None
            return True

        def look_yaw(deg: Any) -> bool:
            self.op.cmd.look_yaw = float(deg) % 360.0
            self.op.cmd.look_target = None
            return True

        def set_fire_mode(mode: Any) -> bool:
            m = str(mode or "auto").lower()
            if m in ("auto", "burst", "tap", "hold_fire"):
                self.op.cmd.fire_mode = m
                return True
            return False

        def set_target_policy(policy: Any, priority_bot_id: Any = "") -> bool:
            p = str(policy or "nearest_angle").lower()
            if p in ("nearest_angle", "nearest_dist", "king_first", "lowest_hp"):
                self.op.cmd.target_policy = p
            self.op.cmd.priority_bot_id = str(priority_bot_id or "")
            return True

        def throw_grenade(gtype: Any, x: Any, y: Any, z: Any) -> tuple[bool, str]:
            gt = str(gtype or "flash").lower()
            if not self.op.alive:
                return False, "dead"
            if self.op.grenades.get(gt, 0) <= 0:
                return False, "no_grenades"
            if self.op.grenade_cd_s > 0.0 or self.op.throw_windup_s > 0.0 or self.op.throw_recover_s > 0.0:
                return False, "cooldown"
            if self.op.reload_remaining_s > 0.0:
                return False, "reloading"
            plan = plan_grenade_throw(self.geom, (self.op.x, self.op.y, self.op.z), (float(x), float(y), float(z)), gt, self._closed_doors(), None)
            if not plan.ok:
                return False, plan.reason
            # UE5 parity: strict 2-stage throw (0.42s windup -> release -> 0.48s weapon re-equip recovery).
            # Zero firing, ADS, sprint, or reload permitted across the full 0.90s throw window!
            self.op.grenades[gt] -= 1
            self.op.grenade_cd_s = 1.65
            self.op.throw_windup_s = 0.42
            self.op.refire_cd_s = max(self.op.refire_cd_s, 0.92)
            self.op.is_sprinting_now = False
            self.op.ads_alpha = 0.0
            self.op.pending_throw = {
                "gt": gt,
                "tx": float(x),
                "ty": float(y),
                "tz": float(z),
                "plan": plan,
            }
            return True, "ok"

        def door_interact(did: Any, action: Any) -> tuple[bool, str]:
            d = self.doors.get(str(did))
            if not d or not self.op.alive:
                return False, "invalid"
            if math.hypot(self.op.x - d.x, self.op.y - d.y) > 260.0 or abs(self.op.z - d.z) > 180.0:
                return False, "too_far"
            a = str(action or "open").lower()
            if a == "open" and d.state == "closed":
                d.state = "open"
                d.remote_close_cd_until = self.time_s + OBJECTIVES["door_remote_close_player_cd_s"]
                self._emit_sound(True, "door_sound", "door_open", d.x, d.y, d.z, 1600.0)
                return True, "ok"
            if a == "close" and d.state == "open":
                d.state = "closed"
                self._emit_sound(True, "door_sound", "door_close", d.x, d.y, d.z, 1600.0)
                return True, "ok"
            if a == "c2" and d.state != "breached":
                if self.op.gadgets.get("c2", 0) <= 0:
                    return False, "no_c2"
                self.op.gadgets["c2"] -= 1
                d.state = "breach_armed"
                d.breach_remaining_s = OBJECTIVES["door_c2_fuse_s"]
                d.breach_by_player = True
                self._emit_sound(True, "door_sound", "c2_plant", d.x, d.y, d.z, 3200.0)
                return True, "ok"
            if a == "silent_breach" and d.state in ("locked", "closed", "wedged"):
                if self.op.gadgets.get("silent_breach", 0) <= 0:
                    return False, "no_silent_breach"
                old_st = d.state
                self.op.gadgets["silent_breach"] -= 1
                d.state = "open"
                d.has_wedge = False
                d.silent_breach_immune_until = self.time_s + OBJECTIVES["door_silent_breach_immunity_s"]
                # UE5 LUA_API.md parity: electronic Locked -> Open emits tactical_door_changed!
                if old_st == "locked":
                    vm_d = self._active_def_vm
                    if vm_d is not None:
                        self._emit_event({
                            "type": "tactical_door_changed", "door_id": d.id, "room_id": d.room,
                            "old_state": old_st, "new_state": "open",
                        }, vm_d, None, True, False)
                return True, "ok"
            if a == "wedge" and d.state in ("open", "closed"):
                if self.op.gadgets.get("wedge", 0) <= 0:
                    return False, "no_wedge"
                self.op.gadgets["wedge"] -= 1
                d.state = "wedged"
                d.has_wedge = True
                self._emit_sound(True, "door_sound", "door_wedge", d.x, d.y, d.z, 1200.0)
                return True, "ok"
            return False, "invalid_state"

        def plant_terminal(tid: Any) -> tuple[bool, str]:
            t = self.terminals.get(str(tid))
            if not t:
                return False, "invalid_terminal"
            if t.status != "idle":
                return False, f"status_{t.status}"
            already_planting = (self.op.plant_terminal_id == t.id and self.op.plant_progress_s > 0.0)
            self.op.cmd.want_plant_terminal = t.id
            if not self._has_terminal_access(self.op.x, self.op.y, self.op.z, self.op.eye_z, t, OBJECTIVES["terminal_interact_cm"], self._closed_doors()):
                move_to(t.x, t.y, t.z, self.op.cmd.stance)
                self.op.cmd.want_plant_terminal = t.id
            return True, ("planting" if already_planting else "ok")

        def extract() -> bool:
            if not self.extraction_active or not self.active_extraction_id:
                return False
            ez = next((e for e in self.geom.extraction_zones if e["id"] == self.active_extraction_id), None)
            if not ez:
                return False
            self.op.cmd.want_extract = True
            if math.hypot(self.op.x - float(ez["x"]), self.op.y - float(ez["y"])) > OBJECTIVES["extraction_pad_cm"]:
                move_to(float(ez["x"]), float(ez["y"]), float(ez["z"]), self.op.cmd.stance)
                self.op.cmd.want_extract = True
            return True

        def choose_promotion(proto: Any) -> tuple[bool, str]:
            if self.promotion_count >= 2:
                return False, "already_promoted"
            p = str(proto or "assault").lower()
            if p in ("assault", "sonar", "echolocation", "override"):
                norm = "sonar" if p == "echolocation" else p
                if norm == "sonar" and "sonar" in self.active_protocols:
                    return False, "already_active"
                self.op.cmd.promotion_choice = norm
                return True, "ok"
            return False, "invalid_protocol"

        def raycast_cmd(x1: Any, y1: Any, z1: Any, x2: Any, y2: Any, z2: Any) -> Any:
            if self.raycast_budget_att >= 16:
                return False, "budget_exceeded"
            self.raycast_budget_att += 1
            h = self.geom.raycast(float(x1), float(y1), float(z1), float(x2), float(y2), float(z2), closed_doors=self._closed_doors())
            vm = att_vm_holder[0]
            res = {"hit": h.hit, "dist_cm": round(h.dist, 1), "x": round(h.x, 1), "y": round(h.y, 1), "z": round(h.z, 1), "surface_type": h.surface_type, "door_id": h.door_id}
            return py_to_lua(vm.rt, res) if vm else res

        def eval_concealment_cmd(x: Any, y: Any, z: Any, yaw: Any, crouch: Any = False) -> Any:
            if self.raycast_budget_att >= 16:
                return False, "budget_exceeded"
            self.raycast_budget_att += 1
            # Fair FoW: attacker static concealment query does NOT leak remote closed door states across the map
            vis_closed = {
                did for did, d in self.doors.items()
                if d.blocks_los and math.hypot(self.op.x - d.x, self.op.y - d.y) <= 1200.0 and abs(self.op.z - d.z) <= 180.0
            }
            res = self.geom.eval_concealment(float(x), float(y), float(z), float(yaw), self.op.weapon_id, bool(crouch), False, True, vis_closed)
            vm = att_vm_holder[0]
            return py_to_lua(vm.rt, res) if vm else res

        def reload_weapon() -> tuple[bool, str]:
            if not self.op.alive:
                return False, "dead"
            if self.op.throw_windup_s > 0.0 or self.op.throw_recover_s > 0.0:
                return False, "throwing_grenade"
            if self.op.reload_remaining_s > 0.0:
                return False, "already_reloading"
            w = WEAPONS[self.op.weapon_id]
            if self.op.ammo_in_mag >= w.mag_size:
                return False, "mag_full"
            if self.op.reserve_ammo <= 0:
                return False, "no_reserve_ammo"
            reload_mult = 0.75 if self.op.assault_active else 1.0
            self.op.reload_remaining_s = w.reload_s * reload_mult
            self._emit_sound(True, "movement_heard", "reload", self.op.x, self.op.y, self.op.z, 1350.0)
            return True, "ok"

        def can_throw_grenade(gtype: Any, x: Any, y: Any, z: Any) -> tuple[bool, str]:
            if not self.op.alive:
                return False, "dead"
            gt = str(gtype or "frag").lower()
            plan = plan_grenade_throw(
                self.geom, (self.op.x, self.op.y, self.op.z), (float(x), float(y), float(z)),
                gt, self._closed_doors(), [],
            )
            return plan.ok, plan.reason

        def log_msg(msg: Any) -> bool:
            if len(self.lua_logs_att) < 250:
                self.lua_logs_att.append(f"[{round(self.time_s, 2):5.1f}s] {msg}")
            return True

        return {
            "move_to": move_to,
            "move_zone": move_zone,
            "take_cover_node": take_cover_node,
            "stop": stop,
            "set_stance": set_stance,
            "set_ads": set_ads,
            "set_strafe": set_strafe,
            "look_at": look_at,
            "look_yaw": look_yaw,
            "set_fire_mode": set_fire_mode,
            "set_target_policy": set_target_policy,
            "reload": reload_weapon,
            "can_throw_grenade": can_throw_grenade,
            "throw_grenade": throw_grenade,
            "throw_flash": lambda x, y, z: throw_grenade("flash", x, y, z),
            "throw_smoke": lambda x, y, z: throw_grenade("smoke", x, y, z),
            "throw_frag": lambda x, y, z: throw_grenade("frag", x, y, z),
            "throw_decoy": lambda x, y, z: throw_grenade("decoy", x, y, z),
            "door_interact": door_interact,
            "plant_terminal": plant_terminal,
            "extract": extract,
            "choose_promotion": choose_promotion,
            "raycast": raycast_cmd,
            "eval_concealment": eval_concealment_cmd,
            "log": log_msg,
        }

    # -----------------------------------------------------------------------
    # Fair Fog-of-War Context Builders (Symmetric, Zero Leaks!)
    # -----------------------------------------------------------------------
    def _build_defender_ctx(self) -> dict[str, Any]:
        alive_bots = [b for b in self.bots if b.alive]
        king_alive = any(b.alive and b.is_king for b in self.bots)
        defuser_dist = 9999.0
        defuse_state = "idle"
        defuse_blocked_reason = ""
        if self.defuser_bot_id and self.defuser_bot_id in self.bots_by_id:
            db = self.bots_by_id[self.defuser_bot_id]
            if not db.alive:
                defuse_state = "blocked"
                defuse_blocked_reason = "no_alive_defuser"
            elif db.defuse_terminal_id in self.terminals:
                t = self.terminals[db.defuse_terminal_id]
                defuser_dist = math.hypot(db.x - t.x, db.y - t.y)
                if db.defuse_progress_s > 0.0:
                    defuse_state = "defusing"
                else:
                    # Check if a locked/wedged door blocks full reachability to the terminal
                    full_p = self.nav.find_path(
                        (db.x, db.y, db.z), (t.x, t.y, t.z),
                        impassable_doors=self._impassable_doors(),
                        allow_partial=False,
                    )
                    if not full_p and defuser_dist > OBJECTIVES["terminal_disarm_cm"]:
                        defuse_state = "blocked"
                        t_room = self.geom.room_at(t.x, t.y, t.z)
                        rm_obj = self.geom.room_by_id.get(t_room, {}) if t_room else {}
                        t_doors = [self.doors[did] for did in rm_obj.get("doors", []) if did in self.doors]
                        if t_doors and all(d.blocks_nav for d in t_doors):
                            defuse_blocked_reason = "room_locked"
                        else:
                            defuse_blocked_reason = "transit_room_locked"
                    elif not db.path and defuser_dist > OBJECTIVES["terminal_disarm_cm"]:
                        defuse_state = "blocked"
                        defuse_blocked_reason = "path_stuck"
                    else:
                        defuse_state = "moving"

        # Contacts (fog-of-war filtered)
        contacts_list = []
        for c in self.def_contacts.values():
            age = max(0.0, self.time_s - c["t"])
            if age <= 12.0:
                entry = {
                    "id": c["id"], "zone": c["zone"], "x": c["x"], "y": c["y"], "z": c["z"],
                    "age_s": round(age, 2), "seen_now": bool(c["seen_now"]),
                    "uncertainty_m": c["uncertainty_m"], "source": c["source"],
                }
                if c["seen_now"]:
                    entry["yaw"] = c["yaw"]
                contacts_list.append(entry)

        heard_list = []
        for h in self.def_heard_intel:
            if h.delivered and (self.time_s - h.created_t) <= 10.0:
                heard_list.append({
                    "zone": h.zone, "listener_zone": h.listener_zone,
                    "listener_bot_id": h.listener_bot_id, "listener_is_camera": h.listener_is_camera,
                    "x": round(h.x, 1), "y": round(h.y, 1), "z": round(h.z, 1),
                    "age_s": round(self.time_s - h.created_t, 2),
                    "reported_time": round(h.deliver_t, 2),
                    "uncertainty_m": h.uncertainty_m, "source": h.source,
                    "subkind": h.subkind, "suppressed": h.suppressed, "walls": h.walls,
                    "listener_count": 1,
                })

        # Room summaries (fair fog-of-war!)
        tactical_rooms = []
        room_by_id_ctx = {}
        for r in self.geom.rooms:
            rid = r["id"]
            d_ids = r.get("doors", [])
            d_objs = [self.doors[did] for did in d_ids if did in self.doors]
            friends_in = sum(1 for b in alive_bots if self.geom.room_at(b.x, b.y, b.z) == rid)
            nearby_br = sum(1 for b in alive_bots if math.hypot(b.x - float(r["x"]), b.y - float(r["y"])) <= 1200.0)
            known_hostiles_in = sum(
                1 for c in contacts_list
                if c["age_s"] <= 3.0 and self.geom.room_at(c["x"], c["y"], c["z"]) == rid
            )
            rm_obj = {
                "id": rid, "x": float(r["x"]), "y": float(r["y"]), "z": float(r["z"]),
                "total_doors": len(d_objs),
                "open_doors": sum(1 for d in d_objs if d.state == "open"),
                "closed_doors": sum(1 for d in d_objs if d.state == "closed"),
                "locked_doors": sum(1 for d in d_objs if d.state == "locked"),
                "breach_armed_doors": sum(1 for d in d_objs if d.state == "breach_armed"),
                "breached_doors": sum(1 for d in d_objs if d.state == "breached"),
                "has_wedged_door": any(d.has_wedge for d in d_objs),
                "fully_sealed": all(d.state in ("locked", "wedged") for d in d_objs) and len(d_objs) > 0,
                "known_hostiles_inside": known_hostiles_in,
                "known_hostiles_outside": 0,
                "split_trap": False,
                "observed_now": any(b.sees_enemy for b in alive_bots if self.geom.room_at(b.x, b.y, b.z) == rid),
                "friendly_inside": friends_in,
                "nearby_breach_bots": nearby_br,
                "door_ids": list(d_ids),
            }
            tactical_rooms.append(rm_obj)
            room_by_id_ctx[rid] = rm_obj

        squads_ctx = []
        for sq_id in sorted(self.squad_postures.keys()):
            s_bots = [b for b in self.bots if b.squad == sq_id]
            s_alive = [b for b in s_bots if b.alive]
            squads_ctx.append({
                "id": sq_id,
                "zone": self.geom.zone_at(s_alive[0].x, s_alive[0].y, s_alive[0].z) if s_alive else "Q1_CT",
                "posture": self.squad_postures[sq_id],
                "alive": len(s_alive),
                "initial": len(s_bots),
                "in_contact": any(b.sees_enemy for b in s_alive),
                "last_order_age_s": 0.0,
            })

        bots_ctx = []
        for b in self.bots:
            bz = self.geom.zone_at(b.x, b.y, b.z)
            bots_ctx.append({
                "slot": b.slot, "id": b.id, "bot_id": b.id, "name": b.name or b.id, "role": b.role,
                "is_king": b.is_king, "is_commander": b.is_king,
                "weapon": b.weapon_id, "armor_tier": b.armor_tier,
                "armor": round(b.armor, 1), "max_armor": 100.0 if b.armor_tier >= 1 else 0.0,
                "has_helmet": b.has_helmet,
                "grenade_type": (b.grenade_type if b.grenades > 0 else ""), "grenades": b.grenades,
                "squad": b.squad, "alive": b.alive,
                "hp": round(b.hp, 1), "max_hp": b.max_hp,
                "shield": round(b.armor, 1), "max_shield": 100.0 if b.armor_tier >= 1 else 0.0,
                "x": round(b.x, 1), "y": round(b.y, 1), "z": round(b.z, 1), "yaw": round(b.yaw, 1),
                "zone": bz, "zone_id": bz,
                "sees_enemy": b.sees_enemy, "is_shooting": b.is_shooting,
                "seen_target_yaw": round(b.seen_target_yaw, 1),
                "seen_target_facing_deg": round(b.seen_target_facing_deg, 1),
                "seen_target_facing": b.seen_target_facing,
                "in_cover": b.in_cover, "is_crouching": b.crouch,
                "flashed": b.blind_remaining_s > 0.1,
                "flash_blind_remaining_s": round(b.blind_remaining_s, 2),
                "concussed": b.concuss_remaining_s > 0.1,
                "concuss_remaining_s": round(b.concuss_remaining_s, 2),
                "sprinting": b.sprinting,
                "order_state": b.active_action,
                "cover_policy": b.cover_policy,
                "weapon_tucked": b.weapon_tucked,
                "last_grenade_blocked_reason": b.last_grenade_blocked_reason,
                "priorities": dict(b.priorities),
                "active_priority": b.active_priority,
                "active_action": b.active_action,
                "interrupted_action": b.interrupted_action,
                "last_interrupt_reason": b.last_interrupt_reason,
            })

        return {
            "time": round(self.time_s, 2),
            "mode": "urban_escape",
            "phase": self.phase,
            "round_number": self.match_round,
            "match_round": self.match_round,
            "max_match_rounds": 7,
            "play_all_rounds": True,
            "player_score": self.player_score,
            "ai_score": self.ai_score,
            "draws": self.draws,
            "player_points": self.player_points,
            "ai_points": self.ai_points,
            "adaptive_handicap": True,
            "handicap_tier": self.handicap_tier,
            "round_stipend": self.round_stipend,
            "stipend_granted": self.round_stipend,
            "stipend_spent": min(self.round_stipend, sum(b.spent_cash for b in self.bots)),
            "last_stipend_spent": min(self.round_stipend, sum(b.spent_cash for b in self.bots)),
            "stipend_expired": False,
            "effective_round_budget": int(self.ai_cash + self.round_stipend),
            "ai_cash": self.ai_cash,
            "round_time_remaining_s": round(self.round_time_remaining_s, 2),
            "auto_defuse_enabled": False,
            "promotion_active": self.promotion_active,
            "promotion_count": self.promotion_count,
            "active_protocols": list(self.active_protocols),
            "extraction_active": self.extraction_active,
            "extraction_time_remaining_s": round(self.extraction_time_remaining_s, 2),
            "extraction_timer_paused": bool(self.extraction_active and self.timer_paused),
            "extraction_strategy": self.extraction_strategy,
            "active_extraction_id": self.active_extraction_id,
            "defuser_bot_id": self.defuser_bot_id,
            "defuse_progress": round(self.bots_by_id[self.defuser_bot_id].defuse_progress_s / OBJECTIVES["terminal_disarm_s"], 2) if self.defuser_bot_id in self.bots_by_id else 0.0,
            "defuser_distance_cm": round(defuser_dist, 1),
            "defuse_state": defuse_state,
            "defuse_blocked_reason": defuse_blocked_reason,
            "enemies_alive": len(alive_bots),
            "enemies_killed": 6 - len(alive_bots),
            "enemies_total": 6,
            "commander_alive": king_alive,
            "directive": self.directive,
            "is_reload": False,
            "squads": squads_ctx,
            "bots": bots_ctx,
            "contacts": contacts_list,
            "heard_intel": heard_list,
            "doors": [
                {
                    "id": t.id, "zone": t.zone, "status": t.status,
                    "unlocked": t.unlocked, "secured": t.secured,
                    "hacking": t.status == "hacking", "hack_paused": t.hack_paused,
                    "hack_remaining_s": round(t.hack_remaining_s, 2),
                    "x": t.x, "y": t.y, "z": t.z,
                }
                for t in self.terminals.values()
            ],
            "cctvs": [
                {
                    "id": c.id, "camera_id": c.id, "zone": c.zone,
                    "operational": c.operational, "hacked": c.hacked, "destroyed": c.destroyed,
                    "jammed": False, "powered": True, "spotting": c.spotting,
                    "last_spotted_zone": c.last_spotted_zone,
                    "last_spotted_age_s": round(self.time_s - c.last_spotted_t, 2),
                }
                for c in self.cctvs.values()
            ],
            "tactical_doors": [
                {
                    "id": d.id, "room": d.room, "secondary_room": d.secondary_room,
                    "zone_a": d.zone_a, "zone_b": d.zone_b, "state": d.state,
                    "hp": d.hp, "max_hp": d.max_hp, "x": d.x, "y": d.y, "z": d.z,
                    "nx": d.nx, "ny": d.ny, "breach_remaining_s": round(d.breach_remaining_s, 2),
                    "has_wedge": d.has_wedge, "locked_by_player_override": d.locked_by_player_override,
                    "can_lock": d.state in ("open", "closed") and self.time_s >= d.lock_cd_until,
                }
                for d in self.doors.values()
            ],
            "tactical_rooms": tactical_rooms,
            "tactical_room_by_id": room_by_id_ctx,
            "extraction_zones": [
                {
                    "id": e["id"], "label": e["label"], "zone": e["zone_id"],
                    "active": (self.extraction_active and e["id"] == self.active_extraction_id),
                    "x": float(e["x"]), "y": float(e["y"]), "z": float(e["z"]),
                    "radius": float(e["radius_cm"]),
                }
                for e in self.geom.extraction_zones
            ],
            "lockdown_circuit": {
                "mode": self.lock_mode,
                "locked_room": self.locked_room,
                "pending_room": self.pending_room,
                "windup_remaining_s": round(self.lock_windup_rem, 2),
                "overheat_remaining_s": round(self.lock_overheat_rem, 2),
                "cooldown_remaining_s": round(self.lock_circuit_cd_rem, 2),
                "timer_paused": bool(self.timer_paused),
            },
            "ai_fortress": {
                "active": self.fortress_active,
                "room_id": self.fortress_room,
                "locked_door_count": len(self.fortress_doors),
                "max_locked_doors": OBJECTIVES["fortress_max_doors"],
                "locked_doors": list(self.fortress_doors),
            },
            "active_smokes": [
                {"zone": s.zone, "x": s.x, "y": s.y, "z": s.z, "radius_cm": round(s.current_radius(self.time_s), 1), "remaining_s": round(s.expire_t - self.time_s, 2), "by_player": s.by_player}
                for s in self.active_smokes
            ],
            "active_grenades": [],
            "active_decoys": [
                {"x": dc.x, "y": dc.y, "z": dc.z, "zone": dc.zone, "profile": dc.profile, "by_player": dc.by_player, "spotted": dc.spotted, "remaining_s": round(dc.expire_t - self.time_s, 2)}
                for dc in self.active_decoys if not dc.by_player or dc.spotted
            ],
            "observed_signals": list(self.observed_signals),
        }

    def _build_attacker_ctx(self) -> dict[str, Any]:
        """Strict Fair Fog-of-War context for the Attacker Operative (ZERO hidden enemy leaks)."""
        op = self.op
        op_zone = self.geom.zone_at(op.x, op.y, op.z)
        op_room = self.geom.room_at(op.x, op.y, op.z)

        visible_enemies = []
        recent_contacts = []
        for c in self.att_contacts.values():
            tb = self.bots_by_id.get(c["id"])
            if tb is None or not tb.alive:
                continue
            age = max(0.0, self.time_s - c["t"])
            if c["seen_now"]:
                visible_enemies.append({
                    "id": c["id"], "is_king": c["is_king"], "zone": c["zone"],
                    "x": round(c["x"], 1), "y": round(c["y"], 1), "z": round(c["z"], 1),
                    "dist_cm": round(c["dist_cm"], 1), "rel_angle_deg": round(c["rel_angle_deg"], 1),
                    "weapon": c["weapon"], "crouching": c["crouching"],
                })
            elif age <= 8.0:
                recent_contacts.append({
                    "id": c["id"], "is_king": c["is_king"], "zone": c["zone"],
                    "x": round(c["x"], 1), "y": round(c["y"], 1), "z": round(c["z"], 1),
                    "age_s": round(age, 2),
                })

        # Echolocation occluded clouds (if Echolocation promotion active)
        echo_clouds = []
        if op.echolocation_active:
            closed = self._closed_doors()
            for b in self.bots:
                if not b.alive:
                    continue
                d = math.sqrt((b.x - op.x) ** 2 + (b.y - op.y) ** 2 + (b.z - op.z) ** 2)
                ang = abs(angle_diff_deg(op.yaw, yaw_between(op.x, op.y, b.x, b.y)))
                max_r = OBJECTIVES["echo_ads_range_cm"] if (op.ads_alpha > 0.5 and ang <= OBJECTIVES["echo_ads_half_deg"]) else (
                    OBJECTIVES["echo_ads_periph_cm"] if op.ads_alpha > 0.5 else OBJECTIVES["echo_hip_range_cm"]
                )
                if d <= max_r:
                    walls = self.geom.count_walls_crossed(op.x, op.y, op.eye_z, b.x, b.y, b.eye_z, closed_doors=closed)
                    spread_cm = 120.0 + walls * 110.0
                    echo_clouds.append({
                        "x": round(b.x + self.rng.gauss(0.0, spread_cm * 0.35), 1),
                        "y": round(b.y + self.rng.gauss(0.0, spread_cm * 0.35), 1),
                        "z": round(b.z, 1),
                        "dist_cm": round(d, 1),
                        "walls": walls,
                        "is_king": b.is_king if walls == 0 else False,
                    })

        heard_list = []
        for h in self.att_heard_intel:
            if h.delivered and (self.time_s - h.created_t) <= 8.0:
                heard_list.append({
                    "source": h.source, "subkind": h.subkind, "zone": h.zone,
                    "x": round(h.x, 1), "y": round(h.y, 1), "z": round(h.z, 1),
                    "age_s": round(self.time_s - h.created_t, 2),
                    "uncertainty_m": h.uncertainty_m, "walls": h.walls,
                })

        return {
            "time": round(self.time_s, 2),
            "phase": self.phase,
            "match_round": self.match_round,
            "round_time_remaining_s": round(self.round_time_remaining_s, 2),
            "extraction_active": self.extraction_active,
            "extraction_time_remaining_s": round(self.extraction_time_remaining_s, 2),
            "active_extraction_id": self.active_extraction_id,
            "enemies_alive": sum(1 for b in self.bots if b.alive),
            "king_alive": any(b.alive and b.is_king for b in self.bots),
            "self": {
                "x": round(op.x, 1), "y": round(op.y, 1), "z": round(op.z, 1), "yaw": round(op.yaw, 1),
                "zone": op_zone, "room": op_room,
                "hp": round(op.hp, 1), "max_hp": op.max_hp,
                "armor": round(op.armor, 1), "has_helmet": op.has_helmet,
                "weapon": op.weapon_id, "ammo": op.ammo_in_mag, "reserve_ammo": op.reserve_ammo,
                "reloading": op.reload_remaining_s > 0.0,
                "stance": op.cmd.stance, "ads": op.ads_alpha > 0.5,
                "blind": op.blind_remaining_s > 0.1, "concussed": op.concuss_remaining_s > 0.1,
                "grenades": dict(op.grenades), "gadgets": dict(op.gadgets),
                "assault_active": op.assault_active, "echolocation_active": op.echolocation_active,
            },
            "visible_enemies": visible_enemies,
            "recent_contacts": recent_contacts,
            "heard_intel": heard_list,
            "echo_clouds": echo_clouds,
            "terminals": [
                {
                    "id": t.id, "zone": t.zone, "status": t.status,
                    "hack_remaining_s": round(t.hack_remaining_s, 2),
                    "x": t.x, "y": t.y, "z": t.z,
                }
                for t in self.terminals.values()
            ],
            "extraction_zones": [
                {
                    "id": e["id"], "zone": e["zone_id"],
                    "active": (self.extraction_active and e["id"] == self.active_extraction_id),
                    "x": float(e["x"]), "y": float(e["y"]), "z": float(e["z"]),
                }
                for e in self.geom.extraction_zones
            ],
            "nearby_doors": [
                {
                    "id": d.id, "room": d.room, "state": d.state,
                    "x": d.x, "y": d.y, "z": d.z,
                    "dist_cm": round(math.hypot(op.x - d.x, op.y - d.y), 1),
                }
                for d in self.doors.values()
                if math.hypot(op.x - d.x, op.y - d.y) <= 1200.0
                and abs(op.z - d.z) <= 180.0
                and (math.hypot(op.x - d.x, op.y - d.y) <= 320.0 or self.geom.has_los(op.x, op.y, op.eye_z, d.x, d.y, d.z + 100.0, closed_doors=self._closed_doors() - {d.id}))
            ],
            "active_smokes": [
                {"x": s.x, "y": s.y, "z": s.z, "radius_cm": round(s.current_radius(self.time_s), 1)}
                for s in self.active_smokes
                if math.hypot(op.x - s.x, op.y - s.y) <= 2600.0
            ],
        }

    # -----------------------------------------------------------------------
    # Physics & Combat Substeps (20 Hz)
    # -----------------------------------------------------------------------
    def _release_room_lockdown(self) -> None:
        rid = self.locked_room or self.pending_room
        if rid and rid in self.geom.room_by_id:
            for did in self.geom.room_by_id[rid].get("doors", []):
                d = self.doors.get(did)
                if d and d.state == "locked" and not d.locked_by_player_override:
                    d.state = "open"
                    d.lock_cd_until = self.time_s + OBJECTIVES["door_lock_cd_s"]
                    d.remote_close_cd_until = self.time_s + OBJECTIVES["door_lock_cd_s"]
        if self.lock_mode == "room_lockdown":
            self.lock_circuit_cd_rem = OBJECTIVES["lock_circuit_cd_s"]
        elif self.lock_mode == "windup":
            self.lock_circuit_cd_rem = max(self.lock_circuit_cd_rem, 4.0)
        self.lock_mode = "none"
        self.locked_room = ""
        self.pending_room = ""
        self.lock_windup_rem = 0.0
        self.lock_overheat_rem = 0.0

    def _disable_fortress(self) -> None:
        for did in self.fortress_doors:
            d = self.doors.get(did)
            if d and d.state == "locked" and not d.locked_by_player_override:
                d.state = "open"
        self.fortress_active = False
        self.fortress_room = ""
        self.fortress_doors = []

    def _step_doors_and_circuits(self, dt: float, def_vm: SandboxedLuaVM | None, att_vm: SandboxedLuaVM | None) -> None:
        self.lock_circuit_cd_rem = max(0.0, self.lock_circuit_cd_rem - dt)
        self.fortress_switch_cd_rem = max(0.0, self.fortress_switch_cd_rem - dt)

        # Windup -> Room Lockdown seal
        if self.lock_mode == "windup":
            self.lock_windup_rem -= dt
            if self.lock_windup_rem <= 0.0:
                rid = self.pending_room
                rm = self.geom.room_by_id.get(rid)
                sealed = 0
                if rm:
                    for did in rm.get("doors", []):
                        d = self.doors.get(did)
                        if d and d.state in ("open", "closed") and not d.has_wedge and not d.locked_by_player_override and self.time_s >= d.silent_breach_immune_until:
                            d.state = "locked"
                            sealed += 1
                if sealed > 0:
                    self.lock_mode = "room_lockdown"
                    self.locked_room = rid
                    self.pending_room = ""
                    self.lock_overheat_rem = OBJECTIVES["lock_room_overheat_ext_s"] if self.extraction_active else OBJECTIVES["lock_room_overheat_s"]
                else:
                    self.lock_mode = "none"
                    self.pending_room = ""
        elif self.lock_mode == "room_lockdown":
            self.lock_overheat_rem -= dt
            if self.lock_overheat_rem <= 0.0:
                self._release_room_lockdown()

        # Check Fortress alive-defender invariant
        if self.fortress_active:
            has_def = any(b.alive and self.geom.room_at(b.x, b.y, b.z) == self.fortress_room for b in self.bots)
            if not has_def or self.extraction_active:
                self._disable_fortress()

        # Funnel lock overheat timers during Extraction (prevents permanent 60s single-door softlock)
        for d in self.doors.values():
            if d.state == "locked" and not d.locked_by_player_override and self.time_s >= d.lock_expire_t:
                d.state = "open"
                d.lock_expire_t = 1e9
                d.lock_cd_until = self.time_s + OBJECTIVES["door_lock_cd_s"]
                if d.id in self.funnel_locked_doors:
                    self.funnel_locked_doors.remove(d.id)

        # C2 Breach timers
        closed = self._closed_doors()
        for d in self.doors.values():
            if d.state == "breach_armed":
                d.breach_remaining_s -= dt
                if d.breach_remaining_s <= 0.0:
                    d.state = "breached"
                    d.has_wedge = False
                    d.locked_by_player_override = False
                    self._emit_sound(d.breach_by_player, "explosion", "breach_explosion", d.x, d.y, d.z, 3400.0)
                    # C2 blast stun + 25 dmg within 650 cm
                    for b in self.bots:
                        if b.alive and math.hypot(b.x - d.x, b.y - d.y) <= OBJECTIVES["door_c2_stun_cm"]:
                            if self.geom.has_los(d.x, d.y, d.z + 100.0, b.x, b.y, b.eye_z, closed_doors=closed - {d.id}):
                                b.hp -= OBJECTIVES["door_c2_dmg"]
                                b.stun_remaining_s = max(b.stun_remaining_s, 1.8)
                                if b.hp <= 0.0:
                                    self._on_bot_killed(b, def_vm, att_vm, cause="c2")
                    self._emit_event({"type": "tactical_door_changed", "door_id": d.id, "room_id": d.room, "old_state": "breach_armed", "new_state": "breached"}, def_vm, att_vm, True, False)
                    self._emit_event({"type": "tactical_door_breached", "door_id": d.id, "room_id": d.room}, def_vm, att_vm, True, True)

    def _step_grenades_and_smokes(self, dt: float, def_vm: SandboxedLuaVM | None, att_vm: SandboxedLuaVM | None) -> None:
        self.active_smokes = [s for s in self.active_smokes if s.expire_t > self.time_s]
        self.active_decoys = [dc for dc in self.active_decoys if dc.alive and dc.expire_t > self.time_s]
        closed = self._closed_doors()

        # Advance 2-stage operative grenade windup -> physical release -> 0.48s weapon-draw lockout
        if self.op.pending_throw is not None:
            if not self.op.alive:
                self.op.pending_throw = None
                self.op.throw_windup_s = 0.0
            else:
                self.op.throw_windup_s = max(0.0, self.op.throw_windup_s - dt)
                if self.op.throw_windup_s <= 0.0:
                    pt = self.op.pending_throw
                    self.op.pending_throw = None
                    gt = str(pt["gt"])
                    fresh_plan = plan_grenade_throw(
                        self.geom, (self.op.x, self.op.y, self.op.z),
                        (float(pt["tx"]), float(pt["ty"]), float(pt["tz"])),
                        gt, closed, None,
                    )
                    plan = fresh_plan if fresh_plan.ok else pt["plan"]
                    self.op.throw_recover_s = 0.48
                    self.op.refire_cd_s = max(self.op.refire_cd_s, 0.48)
                    gid = self.next_grenade_id
                    self.next_grenade_id += 1
                    init_spd = plan.path[0][4] if plan.path else math.sqrt(plan.velocity[0]**2 + plan.velocity[1]**2 + plan.velocity[2]**2)
                    self.active_grenades.append(
                        ActiveGrenade(
                            gtype=gt, by_player=True, thrower_id="operative",
                            start=plan.start_pos, pos=plan.start_pos, det_pos=plan.detonate_pos,
                            spawn_t=self.time_s, det_t=self.time_s + plan.flight_time_s,
                            gid=gid, speed=init_spd, path=plan.path,
                        )
                    )
                    self.events_log.append({
                        "t": round(self.time_s, 2),
                        "type": "grenade_throw",
                        "gid": gid,
                        "by_player": True,
                        "thrower_id": "operative",
                        "grenade_type": gt,
                        "x": round(plan.start_pos[0], 1),
                        "y": round(plan.start_pos[1], 1),
                        "z": round(plan.start_pos[2], 1),
                        "tx": round(plan.detonate_pos[0], 1),
                        "ty": round(plan.detonate_pos[1], 1),
                        "tz": round(plan.detonate_pos[2], 1),
                    })

        still_flying: list[ActiveGrenade] = []
        for g in self.active_grenades:
            # Evaluate exact physical parabolic trajectory (with real wall/floor bounces!)
            t_rel = max(0.0, self.time_s - g.spawn_t)
            if len(g.path) >= 2:
                if t_rel <= g.path[0][0]:
                    g.pos = (g.path[0][1], g.path[0][2], g.path[0][3])
                    g.speed = g.path[0][4]
                elif t_rel >= g.path[-1][0]:
                    g.pos = (g.path[-1][1], g.path[-1][2], g.path[-1][3])
                    g.speed = g.path[-1][4]
                else:
                    for pi in range(1, len(g.path)):
                        if g.path[pi][0] >= t_rel:
                            p0, p1 = g.path[pi - 1], g.path[pi]
                            seg_dt = max(1e-5, p1[0] - p0[0])
                            a = clamp((t_rel - p0[0]) / seg_dt, 0.0, 1.0)
                            g.pos = (lerp(p0[1], p1[1], a), lerp(p0[2], p1[2], a), lerp(p0[3], p1[3], a))
                            g.speed = lerp(p0[4], p1[4], a)
                            break
            else:
                frac = clamp(t_rel / max(0.05, g.det_t - g.spawn_t), 0.0, 1.0)
                g.pos = (
                    lerp(g.start[0], g.det_pos[0], frac),
                    lerp(g.start[1], g.det_pos[1], frac),
                    lerp(g.start[2], g.det_pos[2], frac) + 120.0 * 4.0 * frac * (1.0 - frac),
                )
            # Bot flash spotting (75 deg FOV + LOS -> 0.20s reaction before look-away!)
            if g.gtype == "flash" and g.by_player:
                for b in self.bots:
                    if not b.alive or b.blind_remaining_s > 0.2 or b.id in g.spotted_by_bots:
                        continue
                    d_fl = math.hypot(g.pos[0] - b.x, g.pos[1] - b.y)
                    if d_fl <= 1600.0:
                        ang = abs(angle_diff_deg(b.yaw, yaw_between(b.x, b.y, g.pos[0], g.pos[1])))
                        if ang <= GRENADES["flash_spot_fov_half_deg"] and self.geom.has_los(b.x, b.y, b.eye_z, g.pos[0], g.pos[1], g.pos[2], closed_doors=closed):
                            g.spotted_by_bots.add(b.id)
                            self._emit_event({
                                "type": "grenade_spotted", "bot_id": b.id, "name": b.name or b.id, "role": b.role,
                                "grenade_type": "flash", "x": round(g.pos[0], 1), "y": round(g.pos[1], 1), "z": round(g.pos[2], 1),
                                "zone_id": self.geom.zone_at(g.pos[0], g.pos[1], g.pos[2]),
                                "bot_zone_id": self.geom.zone_at(b.x, b.y, b.z),
                                "distance_cm": round(d_fl, 1), "remaining_s": round(g.det_t - self.time_s, 2),
                                "reaction_delay_s": GRENADES["flash_turn_react_s"],
                            }, def_vm, att_vm, True, False)

            if self.time_s < g.det_t:
                still_flying.append(g)
                continue

            # Detonate!
            dx, dy, dz = g.det_pos
            zn = self.geom.zone_at(dx, dy, dz)
            self.events_log.append({
                "t": round(self.time_s, 2),
                "type": "grenade_detonate",
                "gid": g.gid,
                "by_player": g.by_player,
                "thrower_id": g.thrower_id,
                "grenade_type": g.gtype,
                "x": round(dx, 1),
                "y": round(dy, 1),
                "z": round(dz, 1),
                "zone_id": zn,
            })
            if g.gtype == "smoke":
                self.active_smokes.append(ActiveSmoke(zn, dx, dy, dz, g.by_player, self.time_s, self.time_s + GRENADES["smoke_duration_s"]))
                self._emit_event({"type": "smoke_deployed", "zone_id": zn, "x": round(dx, 1), "y": round(dy, 1), "z": round(dz, 1), "by_player": g.by_player}, def_vm, att_vm, True, True)
            elif g.gtype == "decoy":
                self.active_decoys.append(ActiveDecoy(f"dec_{len(self.active_decoys)}", g.by_player, dx, dy, dz, zn, g.decoy_profile, self.time_s + GRENADES["decoy_duration_s"]))
            elif g.gtype == "frag":
                self._emit_sound(g.by_player, "explosion", "explosion", dx, dy, dz, 3200.0)
                # Damage Operative
                if self.op.alive:
                    hd, new_arm, stun = compute_frag_effect(self.geom, g.det_pos, (self.op.x, self.op.y, self.op.z), self.op.armor, closed, self.operative_dmg_mult)
                    if hd > 0.0:
                        self.op.hp = max(0.0, self.op.hp - hd)
                        self.op.armor = new_arm
                        if self.op.hp <= 0.0:
                            self.op.alive = False
                            self.events_log.append({
                                "t": round(self.time_s, 2), "type": "player_killed",
                                "killer_id": "player" if g.by_player else (g.thrower_id or "bot_0"),
                                "weapon": "frag", "hs": False,
                                "kx": round(dx, 1), "ky": round(dy, 1), "kz": round(dz, 1),
                                "x": round(self.op.x, 1), "y": round(self.op.y, 1),
                                "z": round(self.op.z + (60.0 if self.op.is_crouching else 90.0), 1),
                            })
                        if g.by_player:
                            self.self_frag_dmg_to_op += hd
                        else:
                            self.total_dmg_to_op += hd
                            self.frag_dmg_to_op += hd
                            tb_thrower = self.bots_by_id.get(g.thrower_id)
                            if tb_thrower is not None:
                                tb_thrower.dmg_dealt += hd
                                tb_thrower.frag_dmg_dealt += hd
                                tb_thrower.hits_landed += 1
                                d_gr = math.hypot(self.op.x - dx, self.op.y - dy)
                                self._emit_event({
                                    "type": "bot_hit_player", "bot_id": tb_thrower.id, "name": tb_thrower.name or tb_thrower.id, "role": tb_thrower.role,
                                    "weapon": "frag", "zone_id": self.geom.zone_at(self.op.x, self.op.y, self.op.z),
                                    "distance_cm": round(d_gr, 1), "source": "grenade",
                                }, def_vm, att_vm, True, False)
                        self.op.stun_remaining_s = max(self.op.stun_remaining_s, stun)
                        self._emit_event({
                            "type": "took_damage", "dmg": round(hd, 1), "hp": round(self.op.hp, 1),
                            "from_dir_yaw": round(yaw_between(self.op.x, self.op.y, dx, dy), 1),
                            "source": "frag", "is_self": bool(g.by_player),
                        }, def_vm, att_vm, False, True)
                # Damage Bots (including friendly fire)
                for b in self.bots:
                    if not b.alive:
                        continue
                    hd, new_arm, stun = compute_frag_effect(self.geom, g.det_pos, (b.x, b.y, b.z), b.armor, closed, 1.0)
                    if hd > 0.0:
                        b.hp -= hd
                        b.armor = new_arm
                        b.hp_dmg_taken += hd
                        b.stun_remaining_s = max(b.stun_remaining_s, stun)
                        if b.hp <= 0.0:
                            self._on_bot_killed(b, def_vm, att_vm, cause="frag")
            elif g.gtype == "flash":
                self._emit_sound(g.by_player, "explosion", "flash", dx, dy, dz, 2400.0)
                if self.op.alive:
                    bs, cs, att = compute_flash_effect(self.geom, g.det_pos, (self.op.x, self.op.y, self.op.eye_z), self.op.yaw, closed)
                    if bs > 0.0 or cs > 0.0:
                        self.op.blind_remaining_s = max(self.op.blind_remaining_s, bs)
                        self.op.concuss_remaining_s = max(self.op.concuss_remaining_s, cs)
                        if bs > 0.05:
                            self.events_log.append({
                                "t": round(self.time_s, 2), "type": "player_flashed",
                                "by_player": g.by_player, "thrower_id": g.thrower_id,
                                "blind_s": round(bs, 2), "concuss_s": round(cs, 2),
                                "x": round(dx, 1), "y": round(dy, 1), "z": round(dz, 1),
                                "vx": round(self.op.x, 1), "vy": round(self.op.y, 1), "vz": round(self.op.z + 90.0, 1),
                                "zone_id": self.geom.zone_at(self.op.x, self.op.y, self.op.z),
                            })
                for b in self.bots:
                    if not b.alive:
                        continue
                    bs, cs, att = compute_flash_effect(self.geom, g.det_pos, (b.x, b.y, b.eye_z), b.yaw, closed)
                    if bs > 0.0 or cs > 0.0:
                        b.blind_remaining_s = max(b.blind_remaining_s, bs)
                        b.concuss_remaining_s = max(b.concuss_remaining_s, cs)
                        if b.defuse_terminal_id:
                            b.defuse_progress_s = 0.0
                            self._emit_event({"type": "defuse_interrupted", "door_id": b.defuse_terminal_id, "bot_id": b.id, "name": b.name or b.id, "role": b.role, "reason": "flashed"}, def_vm, att_vm, True, False)
                        self._emit_event({
                            "type": "bot_flashed", "bot_id": b.id, "name": b.name or b.id, "role": b.role,
                            "source": "player" if g.by_player else "ai",
                            "by_player": g.by_player, "thrower_id": g.thrower_id,
                            "x": round(dx, 1), "y": round(dy, 1), "z": round(dz, 1),
                            "vx": round(b.x, 1), "vy": round(b.y, 1), "vz": round(b.z + 90.0, 1),
                            "blind_s": round(bs, 2), "concuss_s": round(cs, 2), "attenuation": round(att, 2),
                            "blinded": bs > 0.2, "concussed": cs > 0.2, "zone_id": self.geom.zone_at(b.x, b.y, b.z),
                        }, def_vm, att_vm, True, False)

        self.active_grenades = still_flying

    def _move_entity_along_path(
        self,
        x: float, y: float, z: float,
        path: list[tuple[float, float, float]],
        max_speed: float,
        dt: float,
        can_open_closed_doors: bool = True,
        is_player: bool = False,
    ) -> tuple[float, float, float, float, float, bool]:
        """Advance entity smoothly along 3D NavGraph waypoints; auto-opens unlocked closed doors with sound."""
        if not path or max_speed <= 1.0:
            return x, y, z, 0.0, 0.0, False
        rem = max_speed * dt
        ox, oy = x, y
        moved = False
        while path and rem > 1e-3:
            tx, ty, tz = path[0]
            did = self.geom.doorway_crossed_by_segment(x, y, z, tx, ty, tz)
            if did and did in self.doors:
                d = self.doors[did]
                if d.blocks_nav:
                    path.clear()
                    break
                if d.state == "closed":
                    if can_open_closed_doors:
                        d.state = "open"
                        if is_player:
                            d.remote_close_cd_until = self.time_s + OBJECTIVES["door_remote_close_player_cd_s"]
                        self._emit_sound(is_player, "door_sound", "door_open", d.x, d.y, d.z, 1600.0)
                    else:
                        path.clear()
                        break
            dx, dy, dz = tx - x, ty - y, tz - z
            dist = math.sqrt(dx * dx + dy * dy + dz * dz)
            if dist <= rem:
                x, y, z = tx, ty, tz
                rem -= dist
                path.pop(0)
                moved = True
            else:
                frac = rem / dist
                x += dx * frac
                y += dy * frac
                z += dz * frac
                rem = 0.0
                moved = True
        vx = (x - ox) / dt
        vy = (y - oy) / dt
        return x, y, z, vx, vy, moved

    def _step_movement(self, dt: float) -> None:
        # 1. Operative movement + physical strafe inertia (UE5 parity: NO omni-sprint!)
        op = self.op
        if op.alive:
            was_sprinting = op.is_sprinting_now
            op.is_sprinting_now = False
            w_spec = WEAPONS[op.weapon_id]
            walk_cap = MOVEMENT["player_walk_cms"] * w_spec.walk_speed_scale * (1.18 if op.assault_active else 1.0)
            max_spd = op.max_move_speed()
            throwing_now = (op.throw_windup_s > 0.0) or (op.throw_recover_s > 0.0)
            if op.plant_progress_s > 0.0 or op.extract_progress_s > 0.0 or op.cctv_hack_progress_s > 0.0:
                op.vx, op.vy = 0.0, 0.0
                op.path.clear()
            elif op.path and self.time_s >= op.cmd.stop_hold_until:
                # Stop at pad/terminal once inside interaction radius so we don't overshoot
                at_obj = False
                if op.cmd.want_extract and self.extraction_active and self.active_extraction_id:
                    ez = next((e for e in self.geom.extraction_zones if e["id"] == self.active_extraction_id), None)
                    if ez and math.hypot(op.x - float(ez["x"]), op.y - float(ez["y"])) <= OBJECTIVES["extraction_pad_cm"] - 35.0:
                        at_obj = True
                if op.cmd.want_plant_terminal in self.terminals:
                    tt = self.terminals[op.cmd.want_plant_terminal]
                    if tt.status == "idle" and math.hypot(op.x - tt.x, op.y - tt.y) <= OBJECTIVES["terminal_interact_cm"] - 40.0:
                        at_obj = True
                if at_obj:
                    op.path.clear()
                    op.vx = op.vy = 0.0
                else:
                    # Forward-only sprint gate + realistic directional walk/strafe/backpedal speed caps!
                    tx, ty, _tz = op.path[0]
                    mdx, mdy = tx - op.x, ty - op.y
                    mdist = math.hypot(mdx, mdy)
                    path_spd = max_spd
                    if mdist > 1e-3:
                        rad_y = math.radians(op.yaw)
                        fwd_dot = (mdx / mdist) * math.cos(rad_y) + (mdy / mdist) * math.sin(rad_y)
                        firing_veto = (
                            (op.refire_cd_s > 0.0)
                            or (op.burst_pause_s > 0.0)
                            or ((self.time_s - op.last_shot_t) < 0.30)
                            or (op.sprint_out_s > 0.0)
                            or (op.reload_remaining_s > 0.0)
                            or throwing_now
                        )
                        if fwd_dot < 0.75 or op.ads_alpha > 0.15 or firing_veto or op.is_crouching:
                            path_spd = min(path_spd, walk_cap)
                        elif op.cmd.stance == "sprint" and path_spd > walk_cap + 10.0:
                            op.is_sprinting_now = True
                        if not op.is_sprinting_now and not op.is_crouching:
                            if fwd_dot < -0.25:
                                path_spd = min(path_spd, walk_cap * 0.70)
                            elif fwd_dot < 0.55:
                                path_spd = min(path_spd, walk_cap * 0.78)
                            if op.reload_remaining_s > 0.0 or throwing_now:
                                path_spd = min(path_spd, walk_cap * 0.78)
                            elif firing_veto:
                                path_spd = min(path_spd, walk_cap * 0.84)
                    op.x, op.y, op.z, op.vx, op.vy, _ = self._move_entity_along_path(op.x, op.y, op.z, op.path, path_spd, dt, True, is_player=True)
            elif op.cmd.strafe_mode != "none":
                # Tactical combat strafe perpendicular to facing yaw (never sprint speed laterally!)
                strafe_mult = 0.72 if (op.reload_remaining_s > 0.0 or throwing_now) else 0.78
                strafe_spd = min(max_spd, walk_cap * strafe_mult)
                if op.cmd.strafe_mode == "adad":
                    op.strafe_flip_timer_s -= dt
                    if op.strafe_flip_timer_s <= 0.0:
                        op.strafe_sign *= -1.0
                        op.strafe_flip_timer_s = self.rng.uniform(0.35, 0.65)
                        op.counter_strafe_penalty_s = CTRL_V1["counter_strafe_settle_s"]
                else:
                    want_s = -1.0 if op.cmd.strafe_mode == "left" else 1.0
                    if want_s != op.strafe_sign:
                        op.strafe_sign = want_s
                        op.counter_strafe_penalty_s = CTRL_V1["counter_strafe_settle_s"]
                rad = math.radians(op.yaw)
                rx, ry = -math.sin(rad) * op.strafe_sign, math.cos(rad) * op.strafe_sign
                target_vx, target_vy = rx * strafe_spd, ry * strafe_spd
                dv = CTRL_V1["strafe_accel_cms2"] * dt
                op.vx += clamp(target_vx - op.vx, -dv, dv)
                op.vy += clamp(target_vy - op.vy, -dv, dv)
                nx, ny = op.x + op.vx * dt, op.y + op.vy * dt
                if self.geom.capsule_fits(nx, ny, op.z, radius=24.0, height=160.0, closed_doors=self._closed_doors()):
                    floors = self.geom.floor_surfaces_at(nx, ny)
                    if floors:
                        bf = min(floors, key=lambda f: abs(f - op.z))
                        if abs(bf - op.z) <= 45.0:
                            op.x, op.y, op.z = nx, ny, bf
                        else:
                            op.vx = op.vy = 0.0
                            op.strafe_sign *= -1.0
                else:
                    op.vx = op.vy = 0.0
                    op.strafe_sign *= -1.0
            else:
                op.vx *= 0.4
                op.vy *= 0.4

            if was_sprinting and not op.is_sprinting_now:
                op.sprint_out_s = max(op.sprint_out_s, 0.16)

            # Footstep acoustics (crouch is 100% silent!)
            spd = math.hypot(op.vx, op.vy)
            if spd > 80.0 and not op.is_crouching and int(self.time_s * 20) % 11 == 0:
                rng_cm = 2800.0 if op.is_sprinting_now else 1650.0
                self._emit_sound(True, "movement_heard", "sprint" if op.is_sprinting_now else "walk", op.x, op.y, op.z, rng_cm)

        # 2. Defender bots movement & 8-channel priority arbitration
        for b in self.bots:
            if not b.alive:
                b.vx = b.vy = 0.0
                continue
            b.grenade_cd_s = max(0.0, b.grenade_cd_s - dt)
            b.blind_remaining_s = max(0.0, b.blind_remaining_s - dt)
            b.concuss_remaining_s = max(0.0, b.concuss_remaining_s - dt)
            b.stun_remaining_s = max(0.0, b.stun_remaining_s - dt)
            b.stress = max(0.0, b.stress - 0.22 * dt)
            if self.time_s > b.crouch_until:
                b.crouch = False
            if self.time_s > b.combat_profile_until:
                b.combat_profile = "normal"

            # Resolve active priority channel
            want_combat = b.sees_enemy and b.blind_remaining_s <= 0.1 and b.combat_profile != "hold_fire" and not (b.look_force and self.time_s < b.look_until)
            p_combat = b.priorities["combat"] if want_combat else 0
            p_defuse = b.priorities["defuse"] if b.defuse_terminal_id else 0
            p_move = b.priorities["movement"] if (b.path and self.time_s < b.move_override_until) else 0
            p_hold = b.priorities["hold_look"] if (self.time_s < b.stop_hold_until or self.time_s < b.look_until) else 0

            pause_for_combat = (p_combat > max(p_defuse, p_move))
            if pause_for_combat:
                b.active_action = "combat"
                b.active_priority = p_combat
                if b.defuse_progress_s > 0.0:
                    b.defuse_progress_s = 0.0
                    b.interrupted_action = "defuse"
                    b.last_interrupt_reason = "preempted_by_combat"
            elif p_defuse >= p_move and p_defuse > 0:
                b.active_action = "defusing" if b.defuse_progress_s > 0.0 else "defuse"
                b.active_priority = p_defuse
            elif p_move > 0:
                b.active_action = "sprinting" if b.sprinting else "moving"
                b.active_priority = p_move
            elif p_hold > 0:
                b.active_action = "holding"
                b.active_priority = p_hold
            else:
                b.active_action = "idle"
                b.active_priority = 0

            # Execute movement if not paused by combat/stop/stun/defusing
            can_move = (
                bool(b.path)
                and not pause_for_combat
                and self.time_s >= b.stop_hold_until
                and b.stun_remaining_s <= 0.0
                and b.defuse_progress_s <= 0.0
            )
            if can_move:
                allow_bot_sprint = b.sprinting and b.concuss_remaining_s <= 0.0 and not b.is_shooting
                if allow_bot_sprint and b.path:
                    btx, bty, _btz = b.path[0]
                    bmdx, bmdy = btx - b.x, bty - b.y
                    bmd = math.hypot(bmdx, bmdy)
                    if bmd > 1e-3:
                        brad = math.radians(b.yaw)
                        if ((bmdx / bmd) * math.cos(brad) + (bmdy / bmd) * math.sin(brad)) < 0.64:
                            allow_bot_sprint = False
                spd = MOVEMENT["bot_crouch_cms"] if b.crouch else (MOVEMENT["bot_sprint_cms"] if allow_bot_sprint else MOVEMENT["bot_walk_cms"])
                if b.weapon_tucked:
                    spd *= EXPOSURE["low_ready_speed_scale"]
                if self.lock_mode == "room_lockdown":
                    spd *= MOVEMENT["bot_breach_sprint_mult"]
                if b.concuss_remaining_s > 0.0:
                    spd *= 0.55
                b.x, b.y, b.z, b.vx, b.vy, _ = self._move_entity_along_path(b.x, b.y, b.z, b.path, spd, dt, True)
                # Uncrouched bot footsteps heard by operative
                if math.hypot(b.vx, b.vy) > 120.0 and not b.crouch and int(self.time_s * 20) % 12 == 0:
                    self._emit_sound(False, "movement_heard", "sprint" if b.sprinting else "walk", b.x, b.y, b.z, 2200.0 if b.sprinting else 1450.0)
            else:
                b.vx = b.vy = 0.0

            # Bot facing update
            if b.look_force and b.look_target is not None and self.time_s < b.look_until:
                want_yaw = yaw_between(b.x, b.y, b.look_target[0], b.look_target[1])
            elif want_combat:
                want_yaw = yaw_between(b.x, b.y, self.op.x, self.op.y)
            elif b.look_target is not None and self.time_s < b.look_until:
                want_yaw = yaw_between(b.x, b.y, b.look_target[0], b.look_target[1])
            elif b.path:
                want_yaw = yaw_between(b.x, b.y, b.path[0][0], b.path[0][1])
            else:
                want_yaw = b.yaw
            diff = angle_diff_deg(b.yaw, want_yaw)
            max_turn = 340.0 * dt
            b.yaw = (want_yaw if abs(diff) <= max_turn else b.yaw + math.copysign(max_turn, diff)) % 360.0

            # Update cover flag (accepts both tucked cover point and baked peek point)
            if b.cover_node_id and b.cover_node_id in self.geom.cover_by_id:
                cn = self.geom.cover_by_id[b.cover_node_id]
                d_cov = math.hypot(b.x - float(cn["x"]), b.y - float(cn["y"]))
                if "px" in cn:
                    d_cov = min(d_cov, math.hypot(b.x - float(cn["px"]), b.y - float(cn["py"])))
                b.in_cover = d_cov <= 115.0
            else:
                b.in_cover = False

        # 3. Physical bot-to-bot separation (prevents multiple defenders stacking on identical coordinates)
        alive_b = [b for b in self.bots if b.alive]
        min_sep = 62.0
        closed_d = self._closed_doors()
        for i in range(len(alive_b)):
            bi = alive_b[i]
            for j in range(i + 1, len(alive_b)):
                bj = alive_b[j]
                if abs(bi.z - bj.z) > 120.0:
                    continue
                dx_s = bj.x - bi.x
                dy_s = bj.y - bi.y
                dist_s = math.hypot(dx_s, dy_s)
                if dist_s < min_sep:
                    if dist_s < 1.0:
                        ang = (bi.slot * 1.1 + bj.slot * 2.3)
                        ux, uy = math.cos(ang), math.sin(ang)
                    else:
                        ux, uy = dx_s / dist_s, dy_s / dist_s
                    push = min(14.0, (min_sep - dist_s) * 0.55)
                    for target_b, sgn in ((bj, 1.0), (bi, -1.0)):
                        if target_b.defuse_progress_s > 0.0:
                            continue
                        nx, ny = target_b.x + ux * push * sgn, target_b.y + uy * push * sgn
                        if self.geom.capsule_fits(nx, ny, target_b.z, radius=24.0, height=160.0, closed_doors=closed_d):
                            fls = self.geom.floor_surfaces_at(nx, ny)
                            if fls:
                                bf = min(fls, key=lambda f: abs(f - target_b.z))
                                if abs(bf - target_b.z) <= 40.0:
                                    target_b.x, target_b.y, target_b.z = nx, ny, bf

    def _step_sensors_and_combat(self, dt: float, def_vm: SandboxedLuaVM | None, att_vm: SandboxedLuaVM | None) -> None:
        closed = self._closed_doors()
        smokes = self._live_smoke_cylinders()
        op = self.op

        # Deliver delayed acoustic intel
        for h in self.def_heard_intel:
            if not h.delivered and self.time_s >= h.deliver_t:
                # Cancel callout if listener bot died before 0.45 s delay!
                if not h.listener_is_camera and h.listener_bot_id in self.bots_by_id and not self.bots_by_id[h.listener_bot_id].alive:
                    h.delivered = True
                    h.created_t = -999.0
                    continue
                h.delivered = True
                # Alert nearby bots
                for b in self.bots:
                    if b.alive and math.hypot(b.x - h.x, b.y - h.y) <= 2200.0:
                        b.last_alert_t = self.time_s
                self._emit_event({
                    "type": "heard_intel", "source": h.source, "subkind": h.subkind,
                    "zone": h.zone, "listener_zone": h.listener_zone, "listener_bot_id": h.listener_bot_id,
                    "x": round(h.x, 1), "y": round(h.y, 1), "z": round(h.z, 1),
                    "uncertainty_m": h.uncertainty_m, "walls": h.walls, "suppressed": h.suppressed,
                }, def_vm, att_vm, True, False)

        for h in self.att_heard_intel:
            if not h.delivered and self.time_s >= h.deliver_t:
                h.delivered = True
                self._emit_event({
                    "type": "heard_intel", "source": h.source, "subkind": h.subkind,
                    "zone": h.zone, "x": round(h.x, 1), "y": round(h.y, 1), "z": round(h.z, 1),
                    "uncertainty_m": h.uncertainty_m, "walls": h.walls,
                }, def_vm, att_vm, False, True)

        # Reset live seen_now flags
        for c in self.def_contacts.values():
            c["seen_now"] = False
        for c in self.att_contacts.values():
            c["seen_now"] = False

        # 1. CCTV sweeps & spotting
        for c in self.cctvs.values():
            c.spotting = False
            if not c.operational or c.destroyed:
                continue
            if c.focus_target_yaw is not None:
                diff = angle_diff_deg(c.yaw, c.focus_target_yaw)
                c.yaw = (c.yaw + clamp(diff, -95.0 * dt, 95.0 * dt)) % 360.0
            else:
                c.yaw = (c.base_yaw + math.sin(self.time_s * 0.55) * c.sweep_half) % 360.0
            if not c.hacked and op.alive:
                d = math.sqrt((op.x - c.x) ** 2 + (op.y - c.y) ** 2 + (op.eye_z - c.z) ** 2)
                ang = abs(angle_diff_deg(c.yaw, yaw_between(c.x, c.y, op.x, op.y)))
                if d <= OBJECTIVES["cctv_vision_cm"] and ang <= OBJECTIVES["cctv_half_angle_deg"]:
                    if self.geom.has_los(c.x, c.y, c.z, op.x, op.y, op.eye_z, closed_doors=closed, smokes=smokes):
                        c.spotting = True
                        oz = self.geom.zone_at(op.x, op.y, op.z)
                        c.last_spotted_zone = oz
                        c.last_spotted_t = self.time_s
                        self.def_contacts["operative"] = {
                            "id": "operative", "zone": oz, "x": op.x, "y": op.y, "z": op.z,
                            "t": self.time_s, "seen_now": True, "uncertainty_m": 0.4,
                            "source": "cctv", "yaw": op.yaw,
                        }

        # 2. Bot <-> Operative 3D LOS, 5-point BodySamples, and Exposure Budget!
        op_visible_bots: list[dict[str, Any]] = []
        active_threat_bots: list[tuple[BotState, float, float, float, bool]] = []  # (bot, dist, body_factor, flank_mult, is_rear)

        for b in self.bots:
            b.is_shooting = False
            was_seeing = b.sees_enemy
            b.sees_enemy = False
            if not b.alive or not op.alive:
                b.in_view_time_s = 0.0
                continue

            d3 = math.sqrt((op.x - b.x) ** 2 + (op.y - b.y) ** 2 + (op.eye_z - b.eye_z) ** 2)
            if d3 > MOVEMENT["bot_sight_range_cm"]:
                b.in_view_time_s = 0.0
                continue

            # Check if Operative sees Bot (within 110 deg peripheral FOV AND not flash-blinded!)
            ang_op_to_bot = angle_diff_deg(op.yaw, yaw_between(op.x, op.y, b.x, b.y))
            if op.blind_remaining_s <= 0.25 and abs(ang_op_to_bot) <= CTRL_V1["fov_periph_half_deg"]:
                vc_b, _tot_b, head_vis, aim_pos = self.geom.visible_body_aim_point(
                    op.x, op.y, op.eye_z, b.x, b.y, b.z, b.yaw,
                    t_crouch=b.crouch, t_is_player=False, closed_doors=closed, smokes=smokes,
                )
                if vc_b > 0:
                    op_visible_bots.append({
                        "bot": b, "dist_cm": d3, "rel_angle_deg": ang_op_to_bot,
                        "body_vis_count": vc_b, "head_visible": head_vis, "aim_pos": aim_pos,
                    })
                    self.att_contacts[b.id] = {
                        "id": b.id, "is_king": b.is_king, "zone": self.geom.zone_at(b.x, b.y, b.z),
                        "x": b.x, "y": b.y, "z": b.z, "t": self.time_s, "seen_now": True,
                        "dist_cm": d3, "rel_angle_deg": ang_op_to_bot, "weapon": b.weapon_id, "crouching": b.crouch,
                    }

            # Check if Bot sees Operative (FOV 65 deg half-angle, unless blind)
            ang_bot_to_op = abs(angle_diff_deg(b.yaw, yaw_between(b.x, b.y, op.x, op.y)))
            if b.blind_remaining_s > 0.25 or ang_bot_to_op > MOVEMENT["bot_fov_half_deg"]:
                if was_seeing:
                    b.last_exposure_lost_t = self.time_s
                    self._emit_event({
                        "type": "player_exposure", "phase": "end", "bot_id": b.id, "role": b.role,
                        "zone_id": self.geom.zone_at(op.x, op.y, op.z), "bot_zone_id": self.geom.zone_at(b.x, b.y, b.z),
                        "visible_fraction": 0.0, "exposure_profile": "none",
                        "exposure_duration_s": round(b.in_view_time_s, 2), "duration_s": round(b.in_view_time_s, 2),
                        "distance_cm": round(d3, 1), "dz": round(op.z - b.z, 1), "player_crouching": op.is_crouching,
                    }, def_vm, att_vm, True, False)
                b.in_view_time_s = 0.0
                continue

            vc, tot_s, body_f, prof = self.geom.visible_body_fraction(
                b.x, b.y, b.eye_z, op.x, op.y, op.z, op.yaw,
                t_crouch=op.is_crouching, t_is_player=True, closed_doors=closed, smokes=smokes,
                muzzle_drop_cm=8.0,
            )
            if vc == 0:
                if was_seeing:
                    b.last_exposure_lost_t = self.time_s
                    self._emit_event({
                        "type": "player_exposure", "phase": "end", "bot_id": b.id, "role": b.role,
                        "zone_id": self.geom.zone_at(op.x, op.y, op.z), "bot_zone_id": self.geom.zone_at(b.x, b.y, b.z),
                        "visible_fraction": 0.0, "exposure_profile": "none",
                        "exposure_duration_s": round(b.in_view_time_s, 2), "duration_s": round(b.in_view_time_s, 2),
                        "distance_cm": round(d3, 1), "dz": round(op.z - b.z, 1), "player_crouching": op.is_crouching,
                    }, def_vm, att_vm, True, False)
                b.in_view_time_s = 0.0
                continue

            b.sees_enemy = True
            oz = self.geom.zone_at(op.x, op.y, op.z)
            self.def_contacts["operative"] = {
                "id": "operative", "zone": oz, "x": op.x, "y": op.y, "z": op.z,
                "t": self.time_s, "seen_now": True, "uncertainty_m": 0.2,
                "source": "bot_los", "yaw": op.yaw,
            }
            # Compute relative facing of operative toward this bot
            op_face_deg = abs(angle_diff_deg(op.yaw, yaw_between(op.x, op.y, b.x, b.y)))
            b.seen_target_yaw = op.yaw
            b.seen_target_facing_deg = op_face_deg
            b.seen_target_facing = "toward" if op_face_deg <= 55.0 else ("away" if op_face_deg >= 125.0 else "side")

            if not was_seeing:
                # Compute reaction time when sight starts (exact AICombatCoordinator.cpp: Hold requires real alert within 5s!)
                is_holding = (
                    (self.time_s < b.stop_hold_until or b.active_action == "holding" or b.in_cover)
                    and ang_bot_to_op <= EXPOSURE["hold_half_angle_deg"]
                    and (self.time_s - b.last_alert_t <= EXPOSURE["hold_alert_window_s"])
                )
                if is_holding:
                    react = EXPOSURE["hold_reaction_s"]
                    b.hold_volley_until = self.time_s + react + EXPOSURE["claim_hold_volley_s"]
                else:
                    is_alert = (self.time_s - b.last_alert_t <= 10.0)
                    base_r = EXPOSURE["reaction_s"] * (EXPOSURE["alert_reaction_scale"] if is_alert else 1.0)
                    turn_r = EXPOSURE["turn_reaction_max_s"] * clamp(ang_bot_to_op / 65.0, 0.0, 1.0)
                    react = base_r + turn_r
                    b.hold_volley_until = -1.0
                if b.weapon_tucked:
                    b.weapon_tucked = False
                    react = max(react, EXPOSURE["low_ready_raise_s"])
                b.effective_reaction_s = react
                b.in_view_time_s = 0.0
                b.next_shot_t = react
                b.burst_shots = 0

            b.last_alert_t = self.time_s
            b.in_view_time_s += dt
            fresh_start = (not was_seeing) and (self.time_s - b.last_exposure_lost_t >= 0.20)
            if fresh_start or (self.time_s - b.last_exposure_ev_t >= 0.50):
                b.last_exposure_ev_t = self.time_s
                self._emit_event({
                    "type": "player_exposure", "phase": "start" if fresh_start else "update",
                    "bot_id": b.id, "role": b.role,
                    "zone_id": oz, "bot_zone_id": self.geom.zone_at(b.x, b.y, b.z),
                    "visible_fraction": round(vc / max(1, tot_s), 2), "exposure_profile": prof,
                    "exposure_duration_s": round(b.in_view_time_s, 2), "duration_s": round(b.in_view_time_s, 2),
                    "distance_cm": round(d3, 1), "dz": round(op.z - b.z, 1), "player_crouching": op.is_crouching,
                }, def_vm, att_vm, True, False)
            if b.combat_profile != "hold_fire" and b.stun_remaining_s <= 0.0 and self.time_s >= b.throw_anim_until and not (b.look_force and self.time_s < b.look_until):
                flank_m, is_rear = compute_flank_mult(op.yaw, op.x, op.y, b.x, b.y)
                active_threat_bots.append((b, d3, body_f, flank_m, is_rear, prof))

        # 3. Exposure Budget Accumulation, Decay & Bot Claim Firing (Exact AICombatCoordinator.cpp!)
        if active_threat_bots and op.alive:
            self.exposed_wall_s += dt
            if len(active_threat_bots) >= 2:
                self.multi_bot_exposed_s += dt
            # Log lateral speed in combat
            b0 = active_threat_bots[0][0]
            ddx, ddy = b0.x - op.x, b0.y - op.y
            dn = max(1.0, math.hypot(ddx, ddy))
            self.op_lateral_speeds.append(abs(op.vx * (-ddy / dn) + op.vy * (ddx / dn)))

            ready_bots = [t for t in active_threat_bots if t[0].in_view_time_s >= t[0].effective_reaction_s]
            rate = 0.0
            max_shot_dmg = 24.0
            dirs_2d: list[tuple[float, float]] = []
            for b, d3, body_f, flank_m, _rear, _prof in ready_bots:
                bdps = compute_base_bot_dps(b.weapon_id)
                w = WEAPONS[b.weapon_id]
                max_shot_dmg = max(max_shot_dmg, w.damage)
                df = dist_factor_exposure(d3)
                dodge_m = compute_dodge_mult(op.vx, op.vy, op.x, op.y, b.x, b.y)
                stress_m = lerp(1.0, 0.82, clamp(b.stress, 0.0, 1.0))
                b_spd = math.hypot(b.vx, b.vy)
                self_move_div = clamp(1.0 + (b_spd / 550.0) * 0.60, 1.0, 1.60)
                if b.concuss_remaining_s > 0.0:
                    self_move_div = min(2.25, self_move_div * 1.45)
                rate += (bdps * stress_m / self_move_div) * body_f * df * dodge_m * flank_m
                vlen = max(1.0, math.hypot(b.x - op.x, b.y - op.y))
                dirs_2d.append(((b.x - op.x) / vlen, (b.y - op.y) / vlen))

            if len(ready_bots) >= 2:
                min_dot = 1.0
                for i in range(len(dirs_2d)):
                    for j in range(i + 1, len(dirs_2d)):
                        min_dot = min(min_dot, dirs_2d[i][0] * dirs_2d[j][0] + dirs_2d[i][1] * dirs_2d[j][1])
                cf = EXPOSURE["crossfire_wide"] if min_dot <= EXPOSURE["crossfire_wide_dot"] else EXPOSURE["crossfire_same_side"]
                rate *= cf

            rate = min(EXPOSURE["effective_max_rate_dps"], rate)
            self.exp_budget.current_rate_dps = rate
            if ready_bots:
                dyn_cap = clamp(EXPOSURE["dynamic_cap_mult"] * max_shot_dmg, EXPOSURE["dynamic_cap_min"], EXPOSURE["dynamic_cap_max"])
                self.exp_budget.accumulated_dmg = min(dyn_cap, self.exp_budget.accumulated_dmg + rate * dt)
                self.exp_budget.last_exposed_time = self.time_s
                self.exp_budget.last_exposed_pos = (op.x, op.y, op.z)

                # Claim budget & fire bullets (UE5 parity: no CQB b_dump bypass, skip burst-CD bots before eating aimed slots!)
                aimed_used = 0
                for b, d3, _bf, _fm, is_rear, eprof in sorted(ready_bots, key=lambda item: item[1]):
                    if not op.alive:
                        break
                    if self.time_s < b.burst_cd_until:
                        continue
                    pb = d3 <= EXPOSURE["point_blank_cm"]
                    if aimed_used < self.aimed_slots or pb:
                        if not pb:
                            aimed_used += 1
                        b.is_shooting = True
                        w = WEAPONS[b.weapon_id]
                        while b.in_view_time_s >= b.next_shot_t and op.alive:
                            b.next_shot_t += w.refire_s
                            b.burst_shots += 1
                            if b.burst_shots == 1:
                                self._emit_sound(False, "shot_heard", "gunshot", b.x, b.y, b.z, 3600.0, suppressed=w.suppressed_default)

                            est_shot = max(5.0, w.damage * cs_falloff(w.range_mod, d3))
                            cs = 1.0
                            if self.time_s <= b.hold_volley_until:
                                cs *= EXPOSURE["claim_hold_scale"]
                            if d3 <= EXPOSURE["claim_cqb_cm"]:
                                cs *= EXPOSURE["claim_cqb_scale"]
                            if is_rear:
                                cs *= EXPOSURE["claim_rear_scale"]
                            cs = max(EXPOSURE["claim_floor"], cs)
                            eff_cost = max(5.0, est_shot * cs)

                            if self.exp_budget.accumulated_dmg >= eff_cost * self.exp_budget.jitter:
                                self.exp_budget.accumulated_dmg = max(0.0, self.exp_budget.accumulated_dmg - eff_cost)
                                self.exp_budget.jitter = self.rng.uniform(EXPOSURE["jitter_min"], EXPOSURE["jitter_max"])
                                prev_arm = op.armor
                                op.hp, op.armor, op.has_helmet, hd, is_hs = apply_bot_bullet_to_operative(
                                    self.rng, op.hp, op.max_hp, op.armor, op.has_helmet,
                                    b.weapon_id, d3, b.in_view_time_s, self.operative_dmg_mult,
                                    exposure_profile=eprof,
                                )
                                op.hp = max(0.0, op.hp)
                                if op.hp <= 0.0:
                                    op.alive = False
                                    self.events_log.append({
                                        "t": round(self.time_s, 2), "type": "player_killed",
                                        "killer_id": b.id, "weapon": b.weapon_id, "hs": bool(is_hs),
                                        "kx": round(b.x, 1), "ky": round(b.y, 1), "kz": round(b.eye_z, 1),
                                        "x": round(op.x, 1), "y": round(op.y, 1),
                                        "z": round(op.z + (60.0 if op.is_crouching else 90.0), 1),
                                    })
                                if prev_arm > 0.0 and op.armor <= 0.0 and self.armor_broken_t is None:
                                    self.armor_broken_t = self.time_s
                                self.total_dmg_to_op += hd
                                self.bullet_dmg_to_op += hd
                                if op.extract_progress_s > 0.0 or op.plant_progress_s > 0.0:
                                    self.channel_under_fire_dmg += hd
                                b.dmg_dealt += hd
                                b.bullet_dmg_dealt += hd
                                b.hits_landed += 1
                                self.tracers_frame.append({
                                    "by": "bot", "bot_id": b.id, "weapon": b.weapon_id, "hit": True, "hs": is_hs,
                                    "x1": round(b.x, 1), "y1": round(b.y, 1), "z1": round(b.eye_z - 12.0, 1),
                                    "x2": round(op.x, 1), "y2": round(op.y, 1), "z2": round(op.z + (152.0 if is_hs else 110.0), 1),
                                })
                                self._emit_event({
                                    "type": "bot_hit_player", "bot_id": b.id, "name": b.name or b.id, "role": b.role,
                                    "weapon": b.weapon_id, "zone_id": self.geom.zone_at(op.x, op.y, op.z),
                                    "distance_cm": round(d3, 1), "source": "bullet",
                                }, def_vm, att_vm, True, False)
                                self._emit_event({
                                    "type": "took_damage", "dmg": round(hd, 1), "hp": round(op.hp, 1),
                                    "from_dir_yaw": round(yaw_between(op.x, op.y, b.x, b.y), 1), "source": "bullet",
                                }, def_vm, att_vm, False, True)
                                if not op.alive:
                                    break
                            if b.burst_shots >= EXPOSURE["burst_shot_count"]:
                                b.burst_shots = 0
                                b.burst_cd_until = self.time_s + EXPOSURE["burst_cooldown_s"]
                                b.next_shot_t = b.in_view_time_s + EXPOSURE["burst_cooldown_s"]
                                break
        else:
            # Decay exposure debt outside LOS (0 for 0.85 s if within 240 cm, 14 DPS still, 35 DPS repositioned)
            self.exp_budget.current_rate_dps = 0.0
            if self.exp_budget.accumulated_dmg > 0.0:
                lx, ly, lz = self.exp_budget.last_exposed_pos
                repositioned = math.sqrt((op.x - lx) ** 2 + (op.y - ly) ** 2 + (op.z - lz) ** 2) > EXPOSURE["reposition_dist_cm"]
                if repositioned:
                    self.exp_budget.accumulated_dmg = max(0.0, self.exp_budget.accumulated_dmg - EXPOSURE["decay_repositioned_dps"] * dt)
                elif (self.time_s - self.exp_budget.last_exposed_time) > EXPOSURE["decay_grace_still_s"]:
                    self.exp_budget.accumulated_dmg = max(0.0, self.exp_budget.accumulated_dmg - EXPOSURE["decay_still_dps"] * dt)

        # 4. Standardized Operative Hands (ctrl_v1) firing & kills!
        if op.alive:
            shot_evs = step_operative_hands(
                op, dt, self.time_s, op_visible_bots, self.bots_by_id, self.rng,
                geom=self.geom, closed_doors=closed,
            )
            for se in shot_evs:
                if se["kind"] == "reload":
                    self._emit_sound(True, "movement_heard", "reload", op.x, op.y, op.z, 1350.0)
                elif se["kind"] == "shot":
                    self.op_shots += 1
                    self._emit_sound(True, "shot_heard", "gunshot", op.x, op.y, op.z, 3800.0, suppressed=se["suppressed"])
                    self.tracers_frame.append({
                        "by": "op", "weapon": op.weapon_id, "hit": se["hit"], "hs": se["is_head"],
                        "x1": round(se["from"][0], 1), "y1": round(se["from"][1], 1), "z1": round(se["from"][2] - 8.0, 1),
                        "x2": round(se["to"][0], 1), "y2": round(se["to"][1], 1), "z2": round(se["to"][2], 1),
                    })
                    if se["hit"]:
                        self.op_hits += 1
                        if se["is_head"]:
                            self.op_hs += 1
                    if se["killed"]:
                        tb = self.bots_by_id[se["target_id"]]
                        self._on_bot_killed(tb, def_vm, att_vm, cause="bullet")

    def _on_bot_killed(self, tb: BotState, def_vm: SandboxedLuaVM | None, att_vm: SandboxedLuaVM | None, cause: str = "bullet") -> None:
        """Unified death handler (bullet, frag, C2): clears stale visibility BEFORE emitting events."""
        tb.alive = False
        tb.hp = 0.0
        tb.sees_enemy = False
        tb.is_shooting = False
        if tb.death_t < 0.0:
            tb.death_t = self.time_s
        if not tb.death_cause:
            tb.death_cause = cause
        self.att_contacts.pop(tb.id, None)
        bz = self.geom.zone_at(tb.x, tb.y, tb.z)
        if tb.defuse_terminal_id:
            self._emit_event({"type": "defuse_interrupted", "door_id": tb.defuse_terminal_id, "bot_id": tb.id, "name": tb.name or tb.id, "role": tb.role, "reason": "bot_down"}, def_vm, att_vm, True, False)
            tb.defuse_terminal_id = ""
            tb.defuse_progress_s = 0.0
            if self.defuser_bot_id == tb.id:
                self.defuser_bot_id = ""
        self._emit_event({
            "type": "enemy_killed", "bot_id": tb.id, "name": tb.name or tb.id, "role": tb.role, "is_king": tb.is_king, "zone_id": bz,
            "cause": tb.death_cause,
            "weapon": self.op.weapon_id if tb.death_cause == "bullet" else tb.death_cause,
            "x": round(tb.x, 1), "y": round(tb.y, 1), "z": round(tb.z + (60.0 if tb.crouch else 90.0), 1),
        }, def_vm, att_vm, True, True)
        alive_rem = sum(1 for b in self.bots if b.alive)
        if tb.is_king and alive_rem > 0 and not self.extraction_active:
            self._trigger_extraction(tb, def_vm, att_vm)

    def _trigger_extraction(self, king: BotState, def_vm: SandboxedLuaVM | None, att_vm: SandboxedLuaVM | None) -> None:
        self.extraction_active = True
        self.phase = "extraction"
        self.extraction_time_remaining_s = OBJECTIVES["extraction_duration_s"]
        self._disable_fortress()
        # Cap active RoomLockdown & Funnel locks to Extraction overheat duration (10.0s)
        if self.lock_mode == "room_lockdown":
            self.lock_overheat_rem = min(self.lock_overheat_rem, OBJECTIVES["lock_room_overheat_ext_s"])
        for fd in list(self.funnel_locked_doors):
            fdd = self.doors.get(fd)
            if fdd and fdd.state == "locked" and not fdd.locked_by_player_override:
                fdd.lock_expire_t = min(fdd.lock_expire_t, self.time_s + OBJECTIVES["lock_room_overheat_ext_s"])
        # Activate ONLY the exit farthest from the operative!
        farthest = max(
            self.geom.extraction_zones,
            key=lambda e: (float(e["x"]) - self.op.x) ** 2 + (float(e["y"]) - self.op.y) ** 2 + (float(e["z"]) - self.op.z) ** 2,
        )
        self.active_extraction_id = farthest["id"]
        ev_kd = {
            "type": "commander_down", "bot_id": king.id, "name": king.name or king.id, "role": king.role,
            "zone_id": self.geom.zone_at(king.x, king.y, king.z),
            "alive_remaining": sum(1 for b in self.bots if b.alive),
            "exit_id": self.active_extraction_id, "active_exit_id": self.active_extraction_id,
            "active_exit_zone": farthest["zone_id"],
        }
        ev_ex = {
            "type": "extraction_started", "active_exit_id": self.active_extraction_id,
            "active_exit_label": farthest["label"], "active_exit_zone": farthest["zone_id"],
            "active_exit_x": float(farthest["x"]), "active_exit_y": float(farthest["y"]), "active_exit_z": float(farthest["z"]),
            "alive": sum(1 for b in self.bots if b.alive), "time_s": OBJECTIVES["extraction_duration_s"],
        }
        self._emit_event(ev_kd, def_vm, att_vm, True, True)
        self._emit_event(ev_ex, def_vm, att_vm, True, True)

    def _has_terminal_access(self, x: float, y: float, floor_z: float, eye_z: float, t: TerminalState, max_dist_cm: float, closed_doors: set[str]) -> bool:
        """Check distance + 3D LOS to a 65 cm standoff in front of the terminal pedestal.

        Stopping 65 cm short avoids false self-occlusion by the terminal's own static console
        AABB while still blocking interaction through walls, ceilings, or wedged/locked doors.
        """
        d2 = math.hypot(x - t.x, y - t.y)
        if d2 > max_dist_cm or abs(floor_z - t.z) > 180.0:
            return False
        if d2 <= 75.0:
            return True
        ux, uy = (t.x - x) / d2, (t.y - y) / d2
        sx, sy = t.x - ux * 65.0, t.y - uy * 65.0
        return self.geom.has_los(x, y, eye_z, sx, sy, t.z + 115.0, closed_doors=closed_doors)

    def _step_objectives_and_timers(self, dt: float, def_vm: SandboxedLuaVM | None, att_vm: SandboxedLuaVM | None) -> tuple[str, str] | None:
        """Advance terminals, defuse, extraction, and round timers. Returns (winner, reason) if round ends."""
        op = self.op
        alive_bots = [b for b in self.bots if b.alive]

        # Win/Loss by elimination
        if not op.alive:
            reason = "extraction_killed" if self.extraction_active else "player_wiped"
            return "ai", reason
        if not alive_bots:
            reason = "extraction_wipe" if self.extraction_active else "regicide_wipe"
            return "player", reason

        # Terminal planting by operative (requires clear standoff LOS so walls/wedged doors block,
        # without the terminal console's own pedestal AABB blocking valid adjacent plants)
        closed_obj = self._closed_doors()
        if op.cmd.want_plant_terminal in self.terminals:
            t = self.terminals[op.cmd.want_plant_terminal]
            if (
                t.status == "idle"
                and self._has_terminal_access(op.x, op.y, op.z, op.eye_z, t, OBJECTIVES["terminal_interact_cm"], closed_obj)
            ):
                op.plant_terminal_id = t.id
                op.plant_progress_s += dt
                if op.plant_progress_s >= OBJECTIVES["terminal_plant_s"]:
                    t.status = "hacking"
                    t.hack_remaining_s = OBJECTIVES["terminal_hack_s"]
                    op.plant_progress_s = 0.0
                    op.cmd.want_plant_terminal = ""
                    self._emit_sound(True, "door_sound", "terminal_hack", t.x, t.y, t.z, 2600.0)
                    self._emit_event({"type": "door_hack_started", "door_id": t.id, "zone_id": t.zone, "auto_defuse": False}, def_vm, att_vm, True, True)
            else:
                op.plant_progress_s = 0.0
        else:
            op.plant_progress_s = 0.0

        # Active terminal hack countdown & defender defuse
        any_unpaused_hack = False
        for t in self.terminals.values():
            if t.status != "hacking":
                continue
            t_room = self.geom.room_at(t.x, t.y, t.z)
            t.hack_paused = (self.lock_mode == "room_lockdown" and self.locked_room == t_room)
            if not t.hack_paused:
                any_unpaused_hack = True
                t.hack_remaining_s -= dt
                if t.hack_remaining_s <= 0.0:
                    t.status = "unlocked"
                    t.unlocked = True
                    if self.extraction_active:
                        self.extraction_time_remaining_s = max(self.extraction_time_remaining_s, 35.0)
                    else:
                        self.round_time_remaining_s = max(self.round_time_remaining_s, 35.0)
                    if self.promotion_count < 2:
                        proto = op.cmd.promotion_choice
                        if proto == "sonar" and "sonar" in self.active_protocols:
                            proto = "assault"
                        self.promotion_active = True
                        self.promotion_count += 1
                        if proto not in self.active_protocols:
                            self.active_protocols.append(proto)
                        slug = proto
                        if proto == "assault":
                            b_repeat = self.assault_pick_count >= 1
                            self.assault_pick_count += 1
                            op.assault_active = True
                            op.hp = min(op.max_hp, op.hp + (25.0 if b_repeat else OBJECTIVES["assault_heal_hp"]))
                            op.armor = 100.0
                            if not b_repeat:
                                op.gadgets["c2"] = min(3, op.gadgets["c2"] + 1)
                            op.grenades["flash"] = min(2, op.grenades["flash"] + 1)
                            slug = "assault_refill" if b_repeat else "assault"
                        elif proto == "sonar":
                            op.echolocation_active = True
                        elif proto == "override":
                            b_repeat = self.override_pick_count >= 1
                            self.override_pick_count += 1
                            if not b_repeat:
                                op.override_locks_remaining = OBJECTIVES["override_max_locks"]
                                op.breach_credit += 450
                            else:
                                op.override_locks_remaining += 2
                                op.breach_credit += 300
                                slug = "override_repeat"
                        self._emit_event({"type": "system_promotion_triggered", "door_id": t.id, "zone_id": t.zone, "protocol": slug}, def_vm, att_vm, True, True)

        # Bot defusing (requires 3D LOS so disarming cannot happen through walls or wedged/locked doors!)
        if self.defuser_bot_id and self.defuser_bot_id in self.bots_by_id:
            db = self.bots_by_id[self.defuser_bot_id]
            if db.alive and db.defuse_terminal_id in self.terminals:
                t = self.terminals[db.defuse_terminal_id]
                if t.status == "hacking" and db.blind_remaining_s <= 0.1 and db.active_action != "combat":
                    if self._has_terminal_access(db.x, db.y, db.z, db.eye_z, t, OBJECTIVES["terminal_disarm_cm"], closed_obj):
                        db.defuse_progress_s += dt
                        if db.defuse_progress_s >= OBJECTIVES["terminal_disarm_s"]:
                            t.status = "secured"
                            t.secured = True
                            db.defuse_progress_s = 0.0
                            db.defuse_terminal_id = ""
                            self.defuser_bot_id = ""
                            self._emit_event({"type": "door_hack_disarmed", "door_id": t.id, "zone_id": t.zone, "secured": "true", "secured_until": "round_end"}, def_vm, att_vm, True, True)

        # Extraction channel (1.8 s hold, blocked ONLY by defender inside 250 cm pad!)
        if self.extraction_active and self.active_extraction_id:
            ez = next(e for e in self.geom.extraction_zones if e["id"] == self.active_extraction_id)
            ex, ey, ez_z = float(ez["x"]), float(ez["y"]), float(ez["z"])
            in_pad = math.hypot(op.x - ex, op.y - ey) <= OBJECTIVES["extraction_pad_cm"] and abs(op.z - ez_z) <= 180.0
            contested = any(math.hypot(b.x - ex, b.y - ey) <= OBJECTIVES["extraction_pad_cm"] and abs(b.z - ez_z) <= 180.0 for b in alive_bots)
            if op.cmd.want_extract and in_pad and not contested:
                op.extract_progress_s += dt
                if op.extract_progress_s >= OBJECTIVES["extraction_hold_s"]:
                    if self.channel_under_fire_dmg > 1.0:
                        self.channel_survived_under_fire = True
                    return "player", "extracted"
            else:
                op.extract_progress_s = 0.0

        # Timers (paused while operative is ACTUALLY sealed inside locked room, or main timer paused during unpaused hack)
        trapped_in_lock = False
        if self.lock_mode == "room_lockdown" and self.locked_room and self.geom.room_at(op.x, op.y, op.z) == self.locked_room:
            rm = self.geom.room_by_id.get(self.locked_room, {})
            d_objs = [self.doors[did] for did in rm.get("doors", []) if did in self.doors]
            trapped_in_lock = bool(d_objs) and all(d.state in ("locked", "wedged") for d in d_objs)
        self.timer_paused = bool(trapped_in_lock or (not self.extraction_active and any_unpaused_hack))
        if self.extraction_active:
            if not trapped_in_lock:
                self.extraction_time_remaining_s -= dt
                if self.extraction_time_remaining_s <= 0.0:
                    return "ai", "extraction_timeout"
        else:
            if not trapped_in_lock and not any_unpaused_hack:
                self.round_time_remaining_s -= dt
                if self.round_time_remaining_s <= 0.0:
                    return "draw", "time_expired"

        return None

    def _record_replay_frame(self) -> None:
        w_mag = WEAPONS[self.op.weapon_id].mag_size if self.op.weapon_id in WEAPONS else 30
        defuse_p = max(
            (b.defuse_progress_s / max(0.1, OBJECTIVES["terminal_disarm_s"]) for b in self.bots if b.alive and b.defuse_progress_s > 0.0),
            default=0.0,
        )
        self.replay_frames.append({
            "t": round(self.time_s, 2),
            "phase": self.phase,
            "rt": round(self.extraction_time_remaining_s if self.extraction_active else self.round_time_remaining_s, 1),
            "tp": bool(self.timer_paused),
            "ext_id": self.active_extraction_id,
            "defuse_p": round(defuse_p, 2),
            "debt": round(self.exp_budget.accumulated_dmg, 1),
            "rate": round(self.exp_budget.current_rate_dps, 1),
            "op": {
                "x": round(self.op.x, 1), "y": round(self.op.y, 1), "z": round(self.op.z, 1),
                "yaw": round((self.op.yaw + self.op.recoil_yaw_deg) % 360.0, 2),
                "pitch": round(clamp(self.op.pitch + self.op.recoil_pitch_deg, -75.0, 75.0), 2),
                "hp": round(self.op.hp, 1), "max_hp": self.op.max_hp,
                "arm": round(self.op.armor, 0), "alive": self.op.alive, "crouch": self.op.is_crouching,
                "sprint": bool(self.op.is_sprinting_now),
                "ads": self.op.ads_alpha > 0.5, "w": self.op.weapon_id,
                "ammo": self.op.ammo_in_mag, "res": self.op.reserve_ammo, "mag": w_mag,
                "reload": self.op.reload_remaining_s > 0.0,
                "fg": int(self.op.grenades.get("frag", 0)),
                "fl": int(self.op.grenades.get("flash", 0)),
                "sm": int(self.op.grenades.get("smoke", 0)),
                "c2": int(self.op.gadgets.get("c2", 0)),
                "blind": round(self.op.blind_remaining_s, 2),
                "shoot": any(tr["by"] == "op" for tr in self.tracers_frame),
                "plant_p": round(self.op.plant_progress_s / max(0.1, OBJECTIVES["terminal_plant_s"]), 2),
                "plant_tid": self.op.plant_terminal_id if self.op.plant_progress_s > 0.0 else "",
                "ext_p": round(self.op.extract_progress_s / max(0.1, OBJECTIVES["extraction_hold_s"]), 2),
                "ch": round(max(self.op.extract_progress_s / OBJECTIVES["extraction_hold_s"], self.op.plant_progress_s / OBJECTIVES["terminal_plant_s"]), 2),
            },
            "bots": [
                {
                    "id": b.id, "slot": b.slot, "role": b.role, "king": b.is_king, "alive": b.alive,
                    "x": round(b.x, 1), "y": round(b.y, 1), "z": round(b.z, 1), "yaw": round(b.yaw, 1),
                    "pitch": round(
                        clamp(math.degrees(math.atan2(self.op.eye_z - b.eye_z, max(30.0, math.hypot(self.op.x - b.x, self.op.y - b.y)))), -50.0, 50.0), 1
                    ) if b.sees_enemy else 0.0,
                    "hp": round(b.hp, 0), "max_hp": b.max_hp, "arm": round(b.armor, 0),
                    "w": b.weapon_id, "crouch": b.crouch, "see": b.sees_enemy, "shoot": b.is_shooting,
                    "blind": round(b.blind_remaining_s, 2), "act": b.active_action,
                }
                for b in self.bots
            ],
            "doors": {did: d.state for did, d in self.doors.items() if d.state != "open"},
            "all_door_ids": list(self.doors.keys()) if not self.replay_frames else None,
            "smokes": [[round(s.x, 0), round(s.y, 0), round(s.z, 0), round(s.current_radius(self.time_s), 0)] for s in self.active_smokes],
            "grens": [
                [g.gtype, round(g.pos[0], 1), round(g.pos[1], 1), round(g.pos[2], 1), g.gid, ("operative" if g.by_player else g.thrower_id), round(g.speed, 1)]
                for g in self.active_grenades
            ],
            "terms": {tid: [t.status, round(t.hack_remaining_s, 1)] for tid, t in self.terminals.items()},
            "tracers": list(self.tracers_frame),
        })
        self.tracers_frame.clear()

    # -----------------------------------------------------------------------
    # Public Entrypoint: Run One Complete Round
    # -----------------------------------------------------------------------
    def run_round(
        self,
        defender_lua: str,
        attacker_lua: str,
        round_num: int = 1,
        seed: int | None = None,
        defender_plan: list[dict[str, Any]] | None = None,
        attacker_loadout: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.match_round = round_num
        rng = random.Random(seed if seed is not None else (self.base_seed + round_num * 1009))
        self._init_round_state(round_num, rng, defender_plan=defender_plan, attacker_loadout=attacker_loadout)

        def_vm_holder: list[SandboxedLuaVM | None] = [None]
        att_vm_holder: list[SandboxedLuaVM | None] = [None]
        def_vm = SandboxedLuaVM(self._make_defender_cmds(def_vm_holder))
        att_vm = SandboxedLuaVM(self._make_attacker_cmds(att_vm_holder))
        map_tactics_ctx = {
            "loaded": True,
            "map": self.geom.map_raw.get("map", "L_UrbanEscape_Quarter"),
            "cover_count": len(self.geom.cover_nodes),
            "door_overwatch": self.geom.map_raw.get("door_overwatch", {}),
        }
        def_vm.set_static_ctx_fields({
            "zones": self.geom.zones,
            "zone_by_id": self.geom.zone_by_id,
            "cover_nodes": self.geom.cover_nodes,
            "map_tactics": map_tactics_ctx,
        })
        att_vm.set_static_ctx_fields({"zones": self.geom.zones, "cover_nodes": self.geom.cover_nodes})
        def_vm_holder[0] = def_vm
        att_vm_holder[0] = att_vm
        self._active_def_vm = def_vm

        ok_d, err_d = def_vm.load_script(defender_lua)
        ok_a, err_a = att_vm.load_script(attacker_lua)

        self.raycast_budget_def = 0
        self.raycast_budget_att = 0
        if ok_d:
            def_vm.call_hook("on_match_start", self._build_defender_ctx())
        if ok_a:
            if att_vm.has_hook("on_match_start"):
                att_vm.call_hook("on_match_start", self._build_attacker_ctx())
            elif att_vm.has_hook("on_round_start"):
                att_vm.call_hook("on_round_start", self._build_attacker_ctx())

        next_lua_t = 0.0
        next_rep_t = 0.0
        winner, reason = "draw", "time_expired"

        max_steps = int((OBJECTIVES["round_duration_s"] + OBJECTIVES["extraction_duration_s"] + 40.0) / self.DT)
        for _ in range(max_steps):
            # Lua 0.5 s tactical tick (symmetric for both sides!)
            if self.time_s + 1e-6 >= next_lua_t:
                self.raycast_budget_def = 0
                self.raycast_budget_att = 0
                if ok_d:
                    def_vm.call_hook("on_tick", self._build_defender_ctx())
                if ok_a:
                    att_vm.call_hook("on_tick", self._build_attacker_ctx())
                next_lua_t += self.LUA_TICK_S

            self._step_doors_and_circuits(self.DT, def_vm, att_vm)
            self._step_grenades_and_smokes(self.DT, def_vm, att_vm)
            self._step_movement(self.DT)
            self._step_sensors_and_combat(self.DT, def_vm, att_vm)
            ended = self._step_objectives_and_timers(self.DT, def_vm, att_vm)

            if self.record_replay and (self.time_s + 1e-6 >= next_rep_t or ended is not None):
                self._record_replay_frame()
                next_rep_t += self.REPLAY_STEP_S

            if ended is not None:
                winner, reason = ended
                break
            self.time_s += self.DT

        # Update match score, Adaptive Handicap (-2..+2), and Economy
        self._apply_round_end_economy(winner, reason)
        self.phase = "round_won" if winner == "player" else ("round_lost" if winner == "ai" else "round_draw")
        self._emit_event({
            "type": "round_ended", "winner": winner, "reason": reason,
            "intermission_active": True, "preround_freeze_active": False,
            "next_preround_freeze_seconds": 0.0, "play_all_rounds": True,
        }, def_vm, att_vm, True, True)

        def_stats = def_vm.stats_dict()
        att_stats = att_vm.stats_dict()
        def_rt_errs = [f"{hk}: {st['last_error']}" for hk, st in def_stats.items() if st.get("errors", 0) > 0]
        att_rt_errs = [f"{hk}: {st['last_error']}" for hk, st in att_stats.items() if st.get("errors", 0) > 0]
        def_ok_final = bool(ok_d and not def_rt_errs)
        att_ok_final = bool(ok_a and not att_rt_errs)
        def_err_final = err_d or (def_rt_errs[0] if def_rt_errs else "")
        att_err_final = err_a or (att_rt_errs[0] if att_rt_errs else "")

        kills = sum(1 for b in self.bots if not b.alive)
        lat_p50 = sorted(self.op_lateral_speeds)[len(self.op_lateral_speeds) // 2] if self.op_lateral_speeds else 0.0
        report = {
            "round": round_num,
            "seed": seed if seed is not None else (self.base_seed + round_num * 1009),
            "winner": winner,
            "reason": reason,
            "elapsed_s": round(self.time_s, 2),
            "operative_max_hp": self.operative_max_hp,
            "operative_hp_end": round(self.op.hp, 1),
            "operative_armor_end": round(self.op.armor, 1),
            "op_zone_end": self.geom.zone_at(self.op.x, self.op.y, self.op.z),
            "enemies_killed": kills,
            "enemies_alive": 6 - kills,
            "king_killed": any(b.is_king and not b.alive for b in self.bots),
            "dmg_to_operative": round(self.total_dmg_to_op, 1),
            "bullet_dmg_to_operative": round(self.bullet_dmg_to_op, 1),
            "frag_dmg_to_operative": round(self.frag_dmg_to_op, 1),
            "self_frag_dmg": round(self.self_frag_dmg_to_op, 1),
            "round_pressure_score": round(min(1.0, self.total_dmg_to_op / (1.2 * self.operative_max_hp)), 3),
            "exposed_wall_s": round(self.exposed_wall_s, 2),
            "multi_bot_exposed_share": round(self.multi_bot_exposed_s / max(0.05, self.exposed_wall_s), 3),
            "operative_lateral_speed_p50": round(lat_p50, 1),
            "channel_under_fire_dmg": round(self.channel_under_fire_dmg, 1),
            "channel_survived_under_fire": self.channel_survived_under_fire,
            "operative_armor_broken_t": round(self.armor_broken_t, 2) if self.armor_broken_t is not None else None,
            "op_shots": self.op_shots,
            "op_hits": self.op_hits,
            "op_hs_rate": round(self.op_hs / max(1, self.op_hits), 3),
            "handicap_tier_next": self.handicap_tier,
            "defender_lua_ok": def_ok_final,
            "defender_lua_error": def_err_final,
            "defender_lua_stats": def_stats,
            "attacker_lua_ok": att_ok_final,
            "attacker_lua_error": att_err_final,
            "attacker_lua_stats": att_stats,
            "lua_logs_def": self.lua_logs_def,
            "lua_logs_att": self.lua_logs_att,
            "bot_stats": [
                {
                    "id": b.id, "name": b.name or b.id, "role": b.role, "is_king": b.is_king, "weapon": b.weapon_id,
                    "grenades": b.grenades, "grenade_type": (b.grenade_type if b.grenades > 0 else ""),
                    "alive": b.alive, "hp": round(b.hp, 1), "dmg_dealt": round(b.dmg_dealt, 1),
                    "bullet_dmg_dealt": round(b.bullet_dmg_dealt, 1), "frag_dmg_dealt": round(b.frag_dmg_dealt, 1),
                    "hits_landed": b.hits_landed, "death_t": round(b.death_t, 2), "death_cause": b.death_cause,
                }
                for b in self.bots
            ],
        }
        if self.record_replay:
            report["replay"] = {
                "meta": {
                    "round": round_num, "winner": winner, "reason": reason,
                    "operative_max_hp": self.operative_max_hp, "elapsed_s": round(self.time_s, 2),
                    "directive": self.directive,
                    "score_att": self.player_score, "score_def": self.ai_score, "draws": self.draws,
                },
                "events": list(self.events_log),
                "logs_def": list(self.lua_logs_def),
                "logs_att": list(self.lua_logs_att),
                "frames": self.replay_frames,
            }
        self.round_reports.append(report)
        return report

    def run_match(
        self,
        defender_lua: str,
        attacker_lua: str,
        num_rounds: int = 7,
        base_seed: int | None = None,
    ) -> dict[str, Any]:
        """Run a full multi-round Urban Escape series (default 7 rounds) with Economy & Adaptive Handicap."""
        self.reset_match()
        bseed = base_seed if base_seed is not None else self.base_seed
        rounds = []
        for r in range(1, num_rounds + 1):
            rep = self.run_round(defender_lua, attacker_lua, round_num=r, seed=bseed + r * 37)
            rounds.append(rep)
        return {
            "num_rounds": num_rounds,
            "operative_max_hp": self.operative_max_hp,
            "attacker_score": self.player_score,
            "defender_score": self.ai_score,
            "draws": self.draws,
            "attacker_points": self.player_points,
            "defender_points": self.ai_points,
            "rounds": rounds,
        }

    def _apply_round_end_economy(self, winner: str, reason: str) -> None:
        kills = sum(1 for b in self.bots if not b.alive)
        salvage = int(sum(b.spent_cash * ECONOMY["ai_surviving_refund_rate"] for b in self.bots if b.alive))
        if winner == "player":
            self.player_score += 1
            self.player_points += 1.0
            self.handicap_tier = min(2, self.handicap_tier + 1)
            self.ai_cash = max(0, ECONOMY["ai_loss_base"] + salvage - ECONOMY["handicap_tax"][self.handicap_tier])
            self.player_cash += player_adaptive_round_income(self.handicap_tier, True) + kills * ECONOMY["player_kill_reward"]
        elif winner == "ai":
            self.ai_score += 1
            self.ai_points += 1.0
            self.handicap_tier = max(-2, self.handicap_tier - 1)
            kb = ECONOMY["ai_kill_win_bonus"] if reason in ("player_wiped", "extraction_killed") else 0
            self.ai_cash = max(0, ECONOMY["ai_win_base"] + kb + salvage - ECONOMY["handicap_tax"][self.handicap_tier])
            self.player_cash += player_adaptive_round_income(self.handicap_tier, False) + kills * ECONOMY["player_kill_reward"]
        else:
            self.draws += 1
            self.player_points += 0.5
            self.ai_points += 0.5
            self.ai_cash = max(0, ECONOMY["ai_draw_base"] + salvage)
            self.player_cash += player_adaptive_draw_income(self.handicap_tier) + kills * ECONOMY["player_kill_reward"]
        self.round_stipend = ECONOMY["handicap_stipend"][self.handicap_tier]
        self.player_cash = min(8000, self.player_cash)

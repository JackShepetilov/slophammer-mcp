"""Standardized Low-Level Operative Controller (ctrl_v1).

Enforces the strict architectural boundary between:
  - Standardized "hands" (movement along 3D NavGraph, bounded turn rate, fair 90/110 deg FOV,
    reaction times, realistic ADS/hipfire accuracy, spread/bloom, counter-strafe settle, reloading)
  - LLM Tactical "brain" (route choice, crouch/stealth, pre-aim look direction, cover/retreat,
    target policy, grenade throws, door actions, terminal plant, promotions, extraction).

Zero hidden tactical autopilot: the controller NEVER auto-turns to unseen rear flankers,
NEVER auto-peeks or auto-retreats on damage, and NEVER auto-uses utility.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Any

from .balance_manifest import CTRL_V1, MOVEMENT, WEAPONS, normalize_weapon_id
from .combat import angle_diff_deg, apply_operative_bullet_to_bot, clamp, yaw_between


@dataclass
class OperativeCommands:
    move_target: tuple[float, float, float] | None = None
    stance: str = "walk"            # "walk" | "crouch" | "sprint"
    ads: bool = False
    strafe_mode: str = "none"       # "none" | "left" | "right" | "adad"
    look_target: tuple[float, float, float] | None = None
    look_yaw: float | None = None
    fire_mode: str = "auto"         # "auto" | "burst" | "tap" | "hold_fire"
    target_policy: str = "nearest_angle"  # "nearest_angle" | "nearest_dist" | "king_first" | "lowest_hp"
    priority_bot_id: str = ""
    want_plant_terminal: str = ""   # "A" | "B" | ""
    want_extract: bool = False
    want_hack_cctv: str = ""
    promotion_choice: str = "assault"  # "assault" | "sonar" | "override"
    stop_hold_until: float = -1.0


@dataclass
class OperativeState:
    x: float
    y: float
    z: float
    yaw: float = 0.0
    pitch: float = 0.0
    recoil_pitch_deg: float = 0.0
    recoil_yaw_deg: float = 0.0
    last_shot_t: float = -10.0
    vx: float = 0.0
    vy: float = 0.0
    hp: float = 220.0
    max_hp: float = 220.0
    armor: float = 100.0
    has_helmet: bool = True
    alive: bool = True

    weapon_id: str = "x13"
    ammo_in_mag: int = 13
    reserve_ammo: int = 65
    reload_remaining_s: float = 0.0
    refire_cd_s: float = 0.0
    ads_alpha: float = 0.0
    bloom_deg: float = 0.0
    burst_count: int = 0
    burst_pause_s: float = 0.0

    # Strafe & physical inertia state
    strafe_sign: float = 1.0
    strafe_flip_timer_s: float = 0.0
    counter_strafe_penalty_s: float = 0.0
    is_sprinting_now: bool = False
    sprint_out_s: float = 0.0
    throw_windup_s: float = 0.0
    throw_recover_s: float = 0.0
    pending_throw: dict[str, Any] | None = None

    # Status effects & promotion buffs
    blind_remaining_s: float = 0.0
    concuss_remaining_s: float = 0.0
    stun_remaining_s: float = 0.0
    assault_active: bool = False
    echolocation_active: bool = False
    override_locks_remaining: int = 0

    # Gadgets & Grenades inventory
    grenades: dict[str, int] = field(default_factory=lambda: {"flash": 0, "smoke": 0, "frag": 0, "decoy": 0})
    gadgets: dict[str, int] = field(default_factory=lambda: {"c2": 0, "fake_c2": 0, "wedge": 0, "silent_breach": 0})
    grenade_cd_s: float = 0.0

    # Pathing state
    path: list[tuple[float, float, float]] = field(default_factory=list)
    path_goal: tuple[float, float, float] | None = None
    repath_cd_s: float = 0.0

    # Per-target reaction tracking (bot_id -> time continuously visible + initial entry angle!)
    target_seen_s: dict[str, float] = field(default_factory=dict)
    target_init_angle: dict[str, float] = field(default_factory=dict)
    current_target_id: str = ""
    target_switch_cd_s: float = 0.0

    # Objective interaction progress
    plant_progress_s: float = 0.0
    plant_terminal_id: str = ""
    extract_progress_s: float = 0.0
    cctv_hack_progress_s: float = 0.0
    cctv_hack_id: str = ""

    # Economy
    cash: int = 1000
    breach_credit: int = 0
    armor_tier: int = 0

    # Commands from Brain
    cmd: OperativeCommands = field(default_factory=OperativeCommands)

    @property
    def is_crouching(self) -> bool:
        return self.cmd.stance == "crouch"

    @property
    def eye_z(self) -> float:
        return self.z + (MOVEMENT["crouch_eye_z_cm"] if self.is_crouching else MOVEMENT["stand_eye_z_cm"])

    def equip_weapon(self, weapon_id: str) -> None:
        wid = normalize_weapon_id(weapon_id)
        w = WEAPONS[wid]
        self.weapon_id = wid
        self.ammo_in_mag = w.mag_size
        self.reserve_ammo = w.mag_size * 5
        self.reload_remaining_s = 0.0
        self.refire_cd_s = 0.0
        self.bloom_deg = 0.0

    def max_move_speed(self) -> float:
        w = WEAPONS[self.weapon_id]
        throwing = (self.throw_windup_s > 0.0) or (self.throw_recover_s > 0.0)
        if self.cmd.stance == "crouch":
            base = MOVEMENT["player_crouch_cms"] * w.walk_speed_scale
        elif (
            self.cmd.stance == "sprint"
            and not self.cmd.ads
            and self.reload_remaining_s <= 0.0
            and not throwing
            and self.sprint_out_s <= 0.0
            and self.concuss_remaining_s <= 0.0
        ):
            base = MOVEMENT["player_sprint_cms"] * w.walk_speed_scale
        else:
            base = MOVEMENT["player_walk_cms"] * w.walk_speed_scale
        if self.ads_alpha > 0.35:
            base = min(base, MOVEMENT["player_ads_cms"] * w.ads_speed_scale)
        if self.assault_active:
            base *= 1.18
        if self.concuss_remaining_s > 0.0:
            base *= 0.80
        if self.stun_remaining_s > 0.0:
            base *= 0.35
        return base


def step_operative_hands(
    op: OperativeState,
    dt: float,
    now_s: float,
    visible_bots: list[dict[str, Any]],
    bots_by_id: dict[str, Any],
    rng: random.Random,
    geom: Any = None,
    closed_doors: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Advance standardized ctrl_v1 aiming, turning, firing, and reloading for one dt tick.

    visible_bots: list of dicts {bot, dist_cm, rel_angle_deg, body_vis_count, head_visible, aim_pos}
                  already filtered by 3D LOS, barrel clearance, and operative's 110-deg max peripheral FOV!
    Returns list of shot events emitted this tick (for damage, tracer replay, and acoustic intel).
    """
    events: list[dict[str, Any]] = []
    if not op.alive:
        return events

    # Timers & realistic recoil / bloom recovery (bloom ONLY recovers after a 0.16s pause between shots!)
    op.refire_cd_s = max(0.0, op.refire_cd_s - dt)
    op.grenade_cd_s = max(0.0, op.grenade_cd_s - dt)
    op.blind_remaining_s = max(0.0, op.blind_remaining_s - dt)
    op.concuss_remaining_s = max(0.0, op.concuss_remaining_s - dt)
    op.stun_remaining_s = max(0.0, op.stun_remaining_s - dt)
    op.target_switch_cd_s = max(0.0, op.target_switch_cd_s - dt)
    op.counter_strafe_penalty_s = max(0.0, op.counter_strafe_penalty_s - dt)
    op.burst_pause_s = max(0.0, op.burst_pause_s - dt)
    op.sprint_out_s = max(0.0, op.sprint_out_s - dt)
    op.throw_recover_s = max(0.0, op.throw_recover_s - dt)
    throwing_now = (op.throw_windup_s > 0.0) or (op.throw_recover_s > 0.0)
    if (now_s - op.last_shot_t) >= 0.15:
        op.bloom_deg = max(0.0, op.bloom_deg - CTRL_V1["bloom_decay_dps"] * dt)
    # Realistic human pull-down recoil compensation (active pull-down during spray + fast reset on burst release)
    pull_p = 9.5 * dt if (now_s - op.last_shot_t) >= 0.13 else 4.2 * dt
    op.recoil_pitch_deg = max(0.0, op.recoil_pitch_deg - pull_p)
    pull_y = 7.5 * dt
    if abs(op.recoil_yaw_deg) <= pull_y:
        op.recoil_yaw_deg = 0.0
    else:
        op.recoil_yaw_deg -= math.copysign(pull_y, op.recoil_yaw_deg)

    # Reload handling (strictly blocked while throwing a grenade!)
    w = WEAPONS[op.weapon_id]
    if op.reload_remaining_s > 0.0:
        op.reload_remaining_s -= dt
        if op.reload_remaining_s <= 0.0:
            need = w.mag_size - op.ammo_in_mag
            take = min(need, op.reserve_ammo)
            op.ammo_in_mag += take
            op.reserve_ammo -= take
            op.reload_remaining_s = 0.0
    elif not throwing_now and op.ammo_in_mag <= 0 and op.reserve_ammo > 0:
        reload_mult = 0.75 if op.assault_active else 1.0
        op.reload_remaining_s = w.reload_s * reload_mult
        events.append({"kind": "reload", "x": op.x, "y": op.y, "z": op.z})

    # Update per-target continuous FOV visibility timers & freeze entry angle at first sight!
    vis_ids = {v["bot"].id for v in visible_bots}
    for bid in list(op.target_seen_s.keys()):
        if bid not in vis_ids:
            op.target_seen_s[bid] = max(0.0, op.target_seen_s[bid] - dt * 1.5)
            if op.target_seen_s[bid] <= 0.0:
                del op.target_seen_s[bid]
                op.target_init_angle.pop(bid, None)
    for v in visible_bots:
        bid = v["bot"].id
        if bid not in op.target_init_angle:
            op.target_init_angle[bid] = abs(v["rel_angle_deg"])
        op.target_seen_s[bid] = op.target_seen_s.get(bid, 0.0) + dt

    # Choose active target from visible bots in FOV (if not blinded and not hold_fire)
    chosen: dict[str, Any] | None = None
    if visible_bots and op.blind_remaining_s <= 0.25 and op.cmd.fire_mode != "hold_fire":
        # Priority bot ID override from Brain
        if op.cmd.priority_bot_id:
            for v in visible_bots:
                if v["bot"].id == op.cmd.priority_bot_id:
                    chosen = v
                    break
        if chosen is None:
            pol = op.cmd.target_policy
            if pol == "nearest_dist":
                chosen = min(visible_bots, key=lambda v: v["dist_cm"])
            elif pol == "king_first":
                chosen = min(visible_bots, key=lambda v: (0 if v["bot"].is_king else 1, abs(v["rel_angle_deg"])))
            elif pol == "lowest_hp":
                chosen = min(visible_bots, key=lambda v: (v["bot"].hp, v["dist_cm"]))
            else:
                chosen = min(visible_bots, key=lambda v: abs(v["rel_angle_deg"]))

    # Target switch delay when acquiring a new bot
    if chosen is not None:
        new_id = chosen["bot"].id
        if op.current_target_id and op.current_target_id != new_id:
            op.target_switch_cd_s = max(op.target_switch_cd_s, CTRL_V1["target_switch_base_s"])
            op.burst_count = 0
        op.current_target_id = new_id
    else:
        op.current_target_id = ""
        op.burst_count = 0

    # Determine desired 3D yaw + pitch toward ACTUALLY VISIBLE aim point or Lua look target
    turn_mult = 0.35 if op.concuss_remaining_s > 0.0 else 1.0
    desired_pitch = 0.0
    if op.pending_throw is not None and op.throw_windup_s > 0.0:
        tx = float(op.pending_throw["tx"])
        ty = float(op.pending_throw["ty"])
        tz = float(op.pending_throw["tz"])
        desired_yaw = yaw_between(op.x, op.y, tx, ty)
        d2_th = max(25.0, math.hypot(tx - op.x, ty - op.y))
        desired_pitch = clamp(math.degrees(math.atan2((tz + 90.0) - op.eye_z, d2_th)), -35.0, 35.0)
        max_turn = CTRL_V1["turn_rate_flick_dps"] * turn_mult * dt
    elif chosen is not None:
        tgt_bot = chosen["bot"]
        ax, ay, az = chosen.get("aim_pos", (tgt_bot.x, tgt_bot.y, tgt_bot.z + (96.0 if tgt_bot.crouch else 134.0)))
        desired_yaw = yaw_between(op.x, op.y, ax, ay)
        d2_aim = max(15.0, math.hypot(ax - op.x, ay - op.y))
        desired_pitch = clamp(math.degrees(math.atan2(az - op.eye_z, d2_aim)), -55.0, 55.0)
        max_turn = CTRL_V1["turn_rate_flick_dps"] * turn_mult * dt
    elif op.cmd.look_target is not None:
        lx, ly, lz = op.cmd.look_target
        desired_yaw = yaw_between(op.x, op.y, lx, ly)
        d2_look = max(25.0, math.hypot(lx - op.x, ly - op.y))
        desired_pitch = clamp(math.degrees(math.atan2(lz - op.eye_z, d2_look)), -45.0, 45.0)
        max_turn = CTRL_V1["turn_rate_scan_dps"] * turn_mult * dt
    elif op.cmd.look_yaw is not None:
        desired_yaw = op.cmd.look_yaw
        desired_pitch = 0.0
        max_turn = CTRL_V1["turn_rate_scan_dps"] * turn_mult * dt
    elif op.path:
        nxt = op.path[0]
        if math.hypot(nxt[0] - op.x, nxt[1] - op.y) > 25.0:
            desired_yaw = yaw_between(op.x, op.y, nxt[0], nxt[1])
            desired_pitch = clamp(math.degrees(math.atan2((nxt[2] - op.z) * 0.6, max(40.0, math.hypot(nxt[0] - op.x, nxt[1] - op.y)))), -30.0, 30.0)
        else:
            desired_yaw = op.yaw
        max_turn = CTRL_V1["turn_rate_scan_dps"] * turn_mult * dt
    else:
        desired_yaw = op.yaw
        max_turn = 0.0

    diff = angle_diff_deg(op.yaw, desired_yaw)
    if abs(diff) <= max_turn:
        op.yaw = desired_yaw % 360.0
    else:
        op.yaw = (op.yaw + math.copysign(max_turn, diff)) % 360.0

    pdiff = desired_pitch - op.pitch
    max_pturn = max(90.0 * dt, max_turn * 0.75)
    if abs(pdiff) <= max_pturn:
        op.pitch = desired_pitch
    else:
        op.pitch += math.copysign(max_pturn, pdiff)

    # ADS interpolation (blocked during sprint, reload, or grenade throw)
    ads_step = dt / max(0.05, CTRL_V1["ads_enter_s"])
    if op.cmd.ads and op.cmd.stance != "sprint" and op.reload_remaining_s <= 0.0 and not throwing_now:
        op.ads_alpha = min(1.0, op.ads_alpha + ads_step)
    else:
        op.ads_alpha = max(0.0, op.ads_alpha - ads_step * 1.6)

    # Firing logic (requires reaction threshold + alignment + ammo + not throwing/reloading/channeling objective)
    if chosen is None or throwing_now or op.reload_remaining_s > 0.0 or op.ammo_in_mag <= 0:
        return events
    if op.plant_progress_s > 0.0 or op.extract_progress_s > 0.0 or op.cctv_hack_progress_s > 0.0:
        return events

    tgt_bot = chosen["bot"]
    ax, ay, az = chosen.get("aim_pos", (tgt_bot.x, tgt_bot.y, tgt_bot.z + (96.0 if tgt_bot.crouch else 134.0)))
    rel_ang_now = abs(angle_diff_deg(op.yaw, yaw_between(op.x, op.y, ax, ay)))
    # Reaction threshold uses FROZEN angle at first FOV entry (preserves peripheral 0.45s penalty!)
    init_ang = op.target_init_angle.get(tgt_bot.id, abs(chosen["rel_angle_deg"]))
    if init_ang <= CTRL_V1["preaim_half_deg"]:
        req_react = CTRL_V1["react_preaim_s"]
    elif init_ang <= CTRL_V1["fov_main_half_deg"]:
        req_react = CTRL_V1["react_main_s"]
    else:
        req_react = CTRL_V1["react_periph_s"]

    seen_s = op.target_seen_s.get(tgt_bot.id, 0.0)
    if seen_s < req_react or op.target_switch_cd_s > 0.0 or rel_ang_now > 8.5:
        return events

    # UE5 parity (ShooterWeapon.cpp SprintToFire): NEVER shoot while sprinting!
    # Cancel sprint on fire intent and enforce 0.18s sprint-to-fire raise time.
    if op.is_sprinting_now:
        op.is_sprinting_now = False
        op.sprint_out_s = max(op.sprint_out_s, 0.18)
    if op.sprint_out_s > 0.0:
        return events

    if op.refire_cd_s > 0.0 or op.burst_pause_s > 0.0:
        return events

    # Fire one shot!
    op.ammo_in_mag -= 1
    op.refire_cd_s = w.refire_s
    op.last_shot_t = now_s
    op.burst_count += 1
    if op.cmd.fire_mode == "tap":
        op.burst_pause_s = max(w.refire_s, 0.24)
    elif op.cmd.fire_mode == "burst" and op.burst_count >= 4:
        op.burst_count = 0
        op.burst_pause_s = 0.26

    # Compute angular dispersion sigma (degrees) including real spray bloom + residual recoil climb!
    spd = math.hypot(op.vx, op.vy)
    moving = spd > 55.0
    in_ads = op.ads_alpha >= 0.55
    if in_ads:
        sigma = CTRL_V1["sigma_ads_move_deg"] if moving else CTRL_V1["sigma_ads_still_deg"]
    else:
        sigma = CTRL_V1["sigma_hip_move_deg"] if moving else CTRL_V1["sigma_hip_still_deg"]
    sigma = math.sqrt(sigma * sigma + (w.base_spread_deg * (0.25 if in_ads else 1.15)) ** 2)
    sigma += op.bloom_deg
    if op.counter_strafe_penalty_s > 0.0:
        sigma += 0.55
    if op.stun_remaining_s > 0.0:
        sigma *= 2.5
    if op.blind_remaining_s > 0.0:
        sigma *= 3.5

    # Accumulate real spray bloom + visible recoil climb (weapon-class scaled, matches CTRL_V1 bloom_max_deg)
    kick_p = {"pistol": 0.72, "smg": 0.55, "rifle": 0.88}.get(w.category, 0.75) * (0.75 if in_ads else 1.20)
    kick_y = {"pistol": 0.20, "smg": 0.34, "rifle": 0.38}.get(w.category, 0.30) * (0.75 if in_ads else 1.15)
    bloom_add = (CTRL_V1["bloom_per_shot_deg"] * (0.95 if in_ads else 1.85))
    op.bloom_deg = min(CTRL_V1["bloom_max_deg"], op.bloom_deg + bloom_add)
    max_recoil_p = 3.8 if in_ads else 5.5
    op.recoil_pitch_deg = min(max_recoil_p, op.recoil_pitch_deg + kick_p)
    op.recoil_yaw_deg = clamp(op.recoil_yaw_deg + rng.gauss(0.0, kick_y), -1.8, 1.8)

    # 2D Gaussian shot deviation around the ACTUAL visible aim point (ax, ay, az)
    dist = max(80.0, chosen["dist_cm"])
    vis_scale = clamp(chosen["body_vis_count"] / 3.0, 0.45, 1.0)
    torso_half_deg = math.degrees(math.atan2(32.0 * vis_scale, dist))
    head_half_deg = math.degrees(math.atan2(12.5, dist))

    err_yaw = rng.gauss(0.0, sigma) + op.recoil_yaw_deg * 0.14
    err_pitch = rng.gauss(0.0, sigma) + op.recoil_pitch_deg * 0.14
    err_deg = math.hypot(err_yaw, err_pitch)

    hs_aim_p = (CTRL_V1["hs_prob_ads_move"] if moving else CTRL_V1["hs_prob_ads_still"]) if in_ads else CTRL_V1["hs_prob_hip"]
    aiming_head = chosen.get("head_visible", True) and (rng.random() < hs_aim_p)

    hit = False
    is_head = False
    is_leg = False
    if aiming_head:
        if err_deg <= head_half_deg * 1.15:
            hit = True
            is_head = True
        elif err_deg <= torso_half_deg * 0.85:
            hit = True
    else:
        if err_deg <= torso_half_deg * 1.15:
            hit = True
            if chosen.get("head_visible", True) and err_deg <= head_half_deg * 0.85 and rng.random() < 0.25:
                is_head = True
            elif rng.random() < 0.10:
                is_leg = True

    # Real 3D ballistic raycast check: if the deviated shot ray clips a wall/crate/door BEFORE the bot -> MISS!
    shot_origin = (op.x, op.y, op.eye_z - 8.0)
    shot_yaw_r = math.radians(op.yaw + err_yaw)
    shot_pitch_r = math.radians(clamp(op.pitch + err_pitch, -70.0, 70.0))
    ray_dx = math.cos(shot_pitch_r) * math.cos(shot_yaw_r)
    ray_dy = math.cos(shot_pitch_r) * math.sin(shot_yaw_r)
    ray_dz = math.sin(shot_pitch_r)
    ray_end = (
        shot_origin[0] + ray_dx * (dist + 40.0),
        shot_origin[1] + ray_dy * (dist + 40.0),
        shot_origin[2] + ray_dz * (dist + 40.0),
    )
    tracer_to = (ax, ay, tgt_bot.z + (152.0 if is_head else 118.0)) if hit else ray_end
    if geom is not None:
        wall_hit = geom.raycast(
            shot_origin[0], shot_origin[1], shot_origin[2],
            ray_end[0], ray_end[1], ray_end[2],
            closed_doors=closed_doors,
        )
        if wall_hit.hit and wall_hit.dist < max(20.0, dist - 22.0):
            hit = False
            is_head = False
            is_leg = False
            tracer_to = (
                shot_origin[0] + ray_dx * wall_hit.dist,
                shot_origin[1] + ray_dy * wall_hit.dist,
                shot_origin[2] + ray_dz * wall_hit.dist,
            )

    hp_dmg = 0.0
    killed = False
    if hit:
        new_hp, new_arm, new_helm, hp_dmg, arm_abs = apply_operative_bullet_to_bot(
            tgt_bot.hp, tgt_bot.armor, tgt_bot.has_helmet,
            op.weapon_id, dist, is_head=is_head, is_leg=is_leg,
        )
        tgt_bot.hp = new_hp
        tgt_bot.armor = new_arm
        tgt_bot.has_helmet = new_helm
        tgt_bot.hp_dmg_taken += hp_dmg
        tgt_bot.armor_absorbed_dmg += arm_abs
        if is_head:
            tgt_bot.hs_dmg_taken += hp_dmg
        tgt_bot.stress = min(1.0, tgt_bot.stress + 0.35)
        if tgt_bot.hp <= 0.0 and tgt_bot.alive:
            tgt_bot.alive = False
            tgt_bot.hp = 0.0
            killed = True

    events.append({
        "kind": "shot",
        "weapon": op.weapon_id,
        "suppressed": w.suppressed_default,
        "target_id": tgt_bot.id,
        "hit": hit,
        "is_head": is_head,
        "hp_dmg": round(hp_dmg, 2),
        "killed": killed,
        "from": shot_origin,
        "to": tracer_to,
    })
    return events

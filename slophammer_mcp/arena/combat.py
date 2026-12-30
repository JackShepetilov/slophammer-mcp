"""Exact 1:1 port of UE5 combat math: Exposure Budget, CS2 armor/ballistics, and 3D grenade physics."""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Any

from .balance_manifest import EXPOSURE, GRENADES, MOVEMENT, WEAPONS, normalize_weapon_id
from .geometry import MapGeometry


def clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else (hi if v > hi else v)


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def angle_diff_deg(a: float, b: float) -> float:
    d = (b - a + 180.0) % 360.0 - 180.0
    return d


def yaw_between(x1: float, y1: float, x2: float, y2: float) -> float:
    return math.degrees(math.atan2(y2 - y1, x2 - x1))


def cs_falloff(range_mod: float, dist_cm: float) -> float:
    return clamp(range_mod ** (dist_cm / 1270.0), 0.25, 1.0)


def dist_factor_exposure(dist_cm: float) -> float:
    if dist_cm < 450.0:
        return 1.50 - 0.50 * clamp((dist_cm - 200.0) / 250.0, 0.0, 1.0)
    if dist_cm > 1400.0:
        return 1.0 - 0.42 * clamp((dist_cm - 1400.0) / 3600.0, 0.0, 1.0)
    return 1.0


def apply_bot_bullet_to_operative(
    rng: random.Random,
    hp: float,
    max_hp: float,
    armor: float,
    has_helmet: bool,
    weapon_id: str,
    dist_cm: float,
    in_view_time_s: float,
    dmg_mult: float = 1.0,
    exposure_profile: str = "full",
) -> tuple[float, float, bool, float, bool]:
    """Exact ShooterCharacter.cpp:2842-2919 CS2 bullet damage from AI bot -> Operative.

    Returns (new_hp, new_armor, new_has_helmet, hp_damage, is_headshot).
    """
    w = WEAPONS[normalize_weapon_id(weapon_id)]
    raw = w.damage * cs_falloff(w.range_mod, dist_cm)

    # Hit zone respects visible exposure_profile (head_only -> high HS share, upper -> no leg hits)
    u = rng.random()
    is_head = False
    is_leg = False
    if exposure_profile == "head_only":
        hs_cut = 0.78
        stom_cut = 0.78
        leg_cut = 0.78
    elif exposure_profile == "limb_only":
        hs_cut = 0.0
        stom_cut = 0.0
        leg_cut = 0.0
    elif exposure_profile == "upper":
        hs_cut = 0.24
        stom_cut = 0.42
        leg_cut = 0.42
    else:
        hs_cut = 0.14
        stom_cut = 0.42
        leg_cut = 0.54

    if u < hs_cut:
        is_head = True
        if in_view_time_s < EXPOSURE["ai_hs_grace_s"]:
            hs_m = 1.0
        else:
            hs_m = w.ai_hs_helmet if (has_helmet and armor > 0.0) else w.ai_hs_no_helmet
        zone_dmg = raw * hs_m
    elif u < stom_cut:
        zone_dmg = raw * 1.25  # stomach
    elif u < leg_cut:
        is_leg = True
        zone_dmg = raw * 0.75  # legs bypass armor
    else:
        zone_dmg = raw

    had_helmet = has_helmet and armor > 0.0
    covered = False if is_leg else (had_helmet if is_head else (armor > 0.0))
    hp_dmg = zone_dmg
    if covered and zone_dmg > 0.0:
        mitigated = zone_dmg * (1.0 - w.armor_pen)
        armor_cost = mitigated * 0.5
        if armor >= armor_cost:
            armor = max(0.0, armor - armor_cost)
            hp_dmg = zone_dmg - mitigated
        else:
            cov = clamp(armor / armor_cost, 0.0, 1.0) if armor_cost > 0.0 else 0.0
            armor = 0.0
            has_helmet = False
            hp_dmg = zone_dmg - mitigated * cov

    # Exact UE5 ShooterCharacter.cpp:2911 SingleShotCap (active at CurrentHP >= 85.0)
    if hp >= EXPOSURE["single_shot_cap_hp_abs"]:
        cap = (w.ai_cap_head_helmet if had_helmet else w.ai_cap_head_no_helmet) if is_head else EXPOSURE["single_shot_cap_body"]
        hp_dmg = min(hp_dmg, cap)

    hp_dmg *= dmg_mult
    hp -= hp_dmg
    return hp, armor, has_helmet, hp_dmg, is_head


def apply_operative_bullet_to_bot(
    hp: float,
    armor: float,
    has_helmet: bool,
    weapon_id: str,
    dist_cm: float,
    is_head: bool,
    is_leg: bool = False,
) -> tuple[float, float, bool, float, float]:
    """Exact CS2 damage from Operative -> Defender Bot (full 2.80-3.90x Attacker HS mult).

    Returns (new_hp, new_armor, new_has_helmet, hp_damage, armor_absorbed).
    """
    w = WEAPONS[normalize_weapon_id(weapon_id)]
    raw = w.damage * cs_falloff(w.range_mod, dist_cm)
    if is_head:
        zone_dmg = raw * w.player_hs_mult
    elif is_leg:
        zone_dmg = raw * 0.75
    else:
        zone_dmg = raw

    had_helmet = has_helmet and armor > 0.0
    covered = False if is_leg else (had_helmet if is_head else (armor > 0.0))
    hp_dmg = zone_dmg
    absorbed = 0.0
    if covered and zone_dmg > 0.0:
        mitigated = zone_dmg * (1.0 - w.armor_pen)
        armor_cost = mitigated * 0.5
        if armor >= armor_cost:
            armor = max(0.0, armor - armor_cost)
            hp_dmg = zone_dmg - mitigated
            absorbed = mitigated
        else:
            cov = clamp(armor / armor_cost, 0.0, 1.0) if armor_cost > 0.0 else 0.0
            armor = 0.0
            has_helmet = False
            hp_dmg = zone_dmg - mitigated * cov
            absorbed = mitigated * cov

    hp -= hp_dmg
    return hp, armor, has_helmet, hp_dmg, absorbed


@dataclass
class ExposureBudgetState:
    accumulated_dmg: float = 0.0
    current_rate_dps: float = 0.0
    last_exposed_time: float = -100.0
    last_exposed_pos: tuple[float, float, float] = (0.0, 0.0, 0.0)
    jitter: float = 1.0

    def reset(self, rng: random.Random) -> None:
        self.accumulated_dmg = 0.0
        self.current_rate_dps = 0.0
        self.last_exposed_time = -100.0
        self.last_exposed_pos = (0.0, 0.0, 0.0)
        self.jitter = rng.uniform(EXPOSURE["jitter_min"], EXPOSURE["jitter_max"])


def compute_base_bot_dps(weapon_id: str) -> float:
    w = WEAPONS[normalize_weapon_id(weapon_id)]
    raw_fr = clamp(1.0 / max(0.08, w.refire_s), 0.4, 10.0)
    return clamp(
        w.damage * raw_fr * EXPOSURE["aimed_share"] * EXPOSURE["hit_chance_still"] * 1.35,
        EXPOSURE["base_dps_min"],
        EXPOSURE["base_dps_max"],
    )


def compute_flank_mult(op_yaw_deg: float, op_x: float, op_y: float, bot_x: float, bot_y: float) -> tuple[float, bool]:
    """Return (FlankMult, is_rear_dot_neg) using exact dot(PlayerForward2D, PlayerToBot2D)."""
    dx, dy = bot_x - op_x, bot_y - op_y
    d = math.hypot(dx, dy)
    if d < 1e-4:
        return 1.0, False
    rad = math.radians(op_yaw_deg)
    dot = math.cos(rad) * (dx / d) + math.sin(rad) * (dy / d)
    if dot < EXPOSURE["flank_rear_dot"]:
        return EXPOSURE["flank_rear_mult"], True
    if dot < EXPOSURE["flank_side_dot"]:
        return EXPOSURE["flank_side_mult"], (dot < 0.0)
    return 1.0, (dot < 0.0)


def compute_dodge_mult(op_vx: float, op_vy: float, op_x: float, op_y: float, bot_x: float, bot_y: float) -> float:
    """Exact perpendicular lateral velocity DodgeMult = lerp(1.0, 0.72, clamp(Across/400, 0, 1))."""
    dx, dy = bot_x - op_x, bot_y - op_y
    d = math.hypot(dx, dy)
    if d < 1e-4:
        return 1.0
    # Perpendicular unit vector
    px, py = -dy / d, dx / d
    across = abs(op_vx * px + op_vy * py)
    t = clamp(across / EXPOSURE["dodge_ref_speed_cms"], 0.0, 1.0)
    return lerp(1.0, EXPOSURE["dodge_min_mult"], t)


# ---------------------------------------------------------------------------
# 3D Parabolic Grenade Physics & Planning
# ---------------------------------------------------------------------------
@dataclass
class GrenadePlan:
    ok: bool
    reason: str
    start_pos: tuple[float, float, float] = (0.0, 0.0, 0.0)
    velocity: tuple[float, float, float] = (0.0, 0.0, 0.0)
    first_hit_pos: tuple[float, float, float] = (0.0, 0.0, 0.0)
    detonate_pos: tuple[float, float, float] = (0.0, 0.0, 0.0)
    flight_time_s: float = 0.0
    path: tuple[tuple[float, float, float, float, float], ...] = ()


def _solve_ballistic_vel(
    sx: float, sy: float, sz: float,
    tx: float, ty: float, tz: float,
    speed: float, g_abs: float, high_arc: bool = False,
) -> tuple[float, float, float] | None:
    dx, dy, dz = tx - sx, ty - sy, tz - sz
    horiz = math.hypot(dx, dy)
    if horiz < 10.0:
        return (0.0, 0.0, speed * 0.4)
    v2 = speed * speed
    v4 = v2 * v2
    disc = v4 - g_abs * (g_abs * horiz * horiz + 2.0 * dz * v2)
    if disc < 0.0:
        return None
    sq = math.sqrt(disc)
    tan_th = (v2 + sq) / (g_abs * horiz) if high_arc else (v2 - sq) / (g_abs * horiz)
    th = math.atan(tan_th)
    vh = speed * math.cos(th)
    vz = speed * math.sin(th)
    return (vh * dx / horiz, vh * dy / horiz, vz)


def simulate_grenade_arc(
    geom: MapGeometry,
    start: tuple[float, float, float],
    vel: tuple[float, float, float],
    gtype: str,
    closed_doors: set[str] | None,
) -> tuple[tuple[float, float, float], tuple[float, float, float], float, bool, tuple[tuple[float, float, float, float, float], ...]]:
    """Simulate 3D parabolic flight with 8 cm sphere pad & bounces.

    Returns (first_hit_pos, detonate_pos, detonate_time_s, blocked_near_hand, path_samples).
    """
    g = GRENADES["gravity_cms2"] * (GRENADES["smoke_gravity_scale"] if gtype == "smoke" else 1.0)
    if gtype == "frag":
        fuse = GRENADES["frag_fuse_s"]
    elif gtype == "flash":
        fuse = GRENADES["flash_fuse_s"]
    elif gtype == "smoke":
        fuse = GRENADES["smoke_deploy_s"]
    else:
        fuse = GRENADES["decoy_fuse_s"]

    x, y, z = start
    vx, vy, vz = vel
    dt = 0.04
    t = 0.0
    bounces = 0
    first_hit: tuple[float, float, float] | None = None
    blocked_near_hand = False
    dist_traveled = 0.0
    samples: list[tuple[float, float, float, float, float]] = [
        (0.0, x, y, z, math.sqrt(vx * vx + vy * vy + vz * vz))
    ]

    while t < fuse:
        step = min(dt, fuse - t)
        nx = x + vx * step
        ny = y + vy * step
        nz = z + vz * step + 0.5 * g * step * step
        hit = geom.raycast(x, y, z, nx, ny, nz, closed_doors=closed_doors, pad=GRENADES["radius_cm"])
        if hit.hit:
            dist_traveled += hit.dist
            if first_hit is None:
                first_hit = (hit.x, hit.y, hit.z)
                if dist_traveled < 160.0:
                    blocked_near_hand = True
            # Step back slightly along normal
            x = hit.x + hit.nx * 9.0
            y = hit.y + hit.ny * 9.0
            z = hit.z + hit.nz * 9.0
            vn = vx * hit.nx + vy * hit.ny + vz * hit.nz
            # Reflect with bounciness + tangential friction
            b = GRENADES["bounciness"]
            fric = 0.45 if gtype == "smoke" else 0.40
            vtx = vx - vn * hit.nx
            vty = vy - vn * hit.ny
            vtz = vz - vn * hit.nz
            vx = vtx * (1.0 - fric) - vn * hit.nx * b
            vy = vty * (1.0 - fric) - vn * hit.ny * b
            vz = vtz * (1.0 - fric) - vn * hit.nz * b
            bounces += 1
            if gtype == "flash" and bounces == 1:
                fuse = min(fuse, t + GRENADES["flash_post_bounce_cap_s"])
            elif gtype == "smoke" and hit.nz > 0.65:
                # Floor bounce deploys smoke quickly
                fuse = min(fuse, t + 0.20)
            stop_spd = 140.0 if gtype == "smoke" else 40.0
            cur_spd = math.sqrt(vx * vx + vy * vy + vz * vz)
            samples.append((t + step, x, y, z, cur_spd))
            if cur_spd < stop_spd and hit.nz > 0.6:
                vx = vy = vz = 0.0
                t = fuse
                samples.append((fuse, x, y, z, 0.0))
                break
        else:
            dist_traveled += math.sqrt((nx - x) ** 2 + (ny - y) ** 2 + (nz - z) ** 2)
            x, y, z = nx, ny, nz
            vz += g * step
            samples.append((t + step, x, y, z, math.sqrt(vx * vx + vy * vy + vz * vz)))
        t += step

    if first_hit is None:
        first_hit = (x, y, z)
    return first_hit, (x, y, z), fuse, blocked_near_hand, tuple(samples)


def plan_grenade_throw(
    geom: MapGeometry,
    thrower_pos: tuple[float, float, float],
    target_pos: tuple[float, float, float],
    gtype: str,
    closed_doors: set[str] | None = None,
    ally_positions: list[tuple[float, float, float]] | None = None,
) -> GrenadePlan:
    """Multi-origin 3-pass grenade throw planner matching UE5 AGENT_BRIEF §4.4."""
    tx, ty, tz = target_pos
    px, py, pz = thrower_pos
    d3 = math.sqrt((tx - px) ** 2 + (ty - py) ** 2 + (tz - pz) ** 2)
    if d3 < 120.0 or d3 > 3200.0:
        return GrenadePlan(False, "range_invalid")

    yaw = yaw_between(px, py, tx, ty)
    rad = math.radians(yaw)
    rx, ry = -math.sin(rad), math.cos(rad)
    fx, fy = math.cos(rad), math.sin(rad)

    origins = [
        (px + fx * 28.0, py + fy * 28.0, pz + 142.0),
        (px + fx * 28.0, py + fy * 28.0, pz + 170.0),
        (px + rx * 42.0, py + ry * 42.0, pz + 154.0),
        (px - rx * 42.0, py - ry * 42.0, pz + 154.0),
    ]
    g_abs = abs(GRENADES["gravity_cms2"] * (GRENADES["smoke_gravity_scale"] if gtype == "smoke" else 1.0))
    passes: list[tuple[float, bool]] = [
        (GRENADES["throw_speed_cms"], False),
        (GRENADES["throw_speed_soft_cms"], False),
        (GRENADES["throw_speed_cms"], True),
    ]

    best_blocked = "trajectory_blocked"
    for spd, high in passes:
        for orig in origins:
            vel = _solve_ballistic_vel(orig[0], orig[1], orig[2], tx, ty, tz + 30.0, spd, g_abs, high_arc=high)
            if vel is None:
                continue
            fh, det, ftime, near_blocked, path_pts = simulate_grenade_arc(geom, orig, vel, gtype, closed_doors)
            if near_blocked:
                best_blocked = "trajectory_blocked"
                continue
            # Check self-blast / ally-blast safety for frag
            if gtype == "frag":
                d_self = math.sqrt((det[0] - px) ** 2 + (det[1] - py) ** 2 + (det[2] - (pz + 90.0)) ** 2)
                self_safe_r = 560.0 if gtype == "frag" else 420.0
                if d_self < self_safe_r and geom.has_los(det[0], det[1], det[2] + 15.0, px, py, pz + 120.0, closed_doors=closed_doors):
                    # Only report self_too_close when the intended target is genuinely close (<=650cm);
                    # a long-range throw (>650cm) bouncing off a wall back to the thrower is trajectory_blocked!
                    best_blocked = "self_too_close" if d3 <= 650.0 else "trajectory_blocked"
                    continue
                if ally_positions:
                    ally_hit = False
                    for ax, ay, az in ally_positions:
                        da = math.sqrt((det[0] - ax) ** 2 + (det[1] - ay) ** 2 + (det[2] - (az + 90.0)) ** 2)
                        if da < 420.0 and geom.has_los(det[0], det[1], det[2] + 15.0, ax, ay, az + 120.0, closed_doors=closed_doors):
                            ally_hit = True
                            break
                    if ally_hit:
                        best_blocked = "ally_too_close"
                        continue
            # Acceptable proximity to target (within 520 cm for flash/smoke, 480 cm for frag/decoy)
            err = math.sqrt((det[0] - tx) ** 2 + (det[1] - ty) ** 2 + (det[2] - tz) ** 2)
            tol = 580.0 if gtype in ("flash", "smoke") else 480.0
            if err <= tol:
                return GrenadePlan(True, "ok", orig, vel, fh, det, ftime, path_pts)

    return GrenadePlan(False, best_blocked)


def compute_frag_effect(
    geom: MapGeometry,
    det_pos: tuple[float, float, float],
    target_pos: tuple[float, float, float],
    armor: float,
    closed_doors: set[str] | None = None,
    dmg_mult: float = 1.0,
) -> tuple[float, float, float]:
    """Return (hp_dmg, new_armor, stun_s) for an occlusion-checked Frag detonation."""
    dx = target_pos[0] - det_pos[0]
    dy = target_pos[1] - det_pos[1]
    dz = (target_pos[2] + 90.0) - det_pos[2]
    d = math.sqrt(dx * dx + dy * dy + dz * dz)
    if d > GRENADES["frag_outer_cm"]:
        return 0.0, armor, 0.0
    if not geom.has_los(det_pos[0], det_pos[1], det_pos[2] + 15.0, target_pos[0], target_pos[1], target_pos[2] + 110.0, closed_doors=closed_doors):
        return 0.0, armor, 0.0
    if d <= GRENADES["frag_inner_cm"]:
        raw = GRENADES["frag_base_dmg"]
    else:
        frac = (d - GRENADES["frag_inner_cm"]) / (GRENADES["frag_outer_cm"] - GRENADES["frag_inner_cm"])
        raw = lerp(GRENADES["frag_base_dmg"], GRENADES["frag_min_dmg"], clamp(frac, 0.0, 1.0))

    if armor > 0.0:
        hp_dmg = min(50.0, raw * GRENADES["frag_armor_pen"])
        armor = max(0.0, armor - raw * 0.25)
    else:
        hp_dmg = raw
    hp_dmg *= dmg_mult
    stun_s = 0.0
    if d <= GRENADES["frag_stun_cm"]:
        stun_s = lerp(3.0, 1.5, d / GRENADES["frag_stun_cm"])
    return hp_dmg, armor, stun_s


def compute_flash_effect(
    geom: MapGeometry,
    det_pos: tuple[float, float, float],
    eye_pos: tuple[float, float, float],
    facing_yaw_deg: float,
    closed_doors: set[str] | None = None,
) -> tuple[float, float, float]:
    """Return (blind_s, concuss_s, attenuation) for an occlusion-checked Flashbang."""
    dx = det_pos[0] - eye_pos[0]
    dy = det_pos[1] - eye_pos[1]
    dz = det_pos[2] - eye_pos[2]
    d = math.sqrt(dx * dx + dy * dy + dz * dz)
    if d > GRENADES["flash_max_cm"]:
        return 0.0, 0.0, 0.0
    if not geom.has_los(det_pos[0], det_pos[1], det_pos[2] + 10.0, eye_pos[0], eye_pos[1], eye_pos[2], closed_doors=closed_doors):
        return 0.0, 0.0, 0.0

    if d <= GRENADES["flash_full_cm"]:
        dist_f = 1.0
    else:
        dist_f = clamp(1.0 - (d - GRENADES["flash_full_cm"]) / (GRENADES["flash_max_cm"] - GRENADES["flash_full_cm"]), 0.15, 1.0)

    to_flash_yaw = math.degrees(math.atan2(dy, dx))
    ang = abs(angle_diff_deg(facing_yaw_deg, to_flash_yaw))
    if ang <= 70.0:
        ang_f = 1.0
    elif ang <= 100.0:
        ang_f = lerp(1.0, 0.22, (ang - 70.0) / 30.0)
    else:
        ang_f = 0.22

    att = clamp(dist_f * ang_f, 0.0, 1.0)
    if att < 0.15:
        return 0.0, 0.0, 0.0
    blind_s = (3.4 * att) if ang <= 100.0 else (0.55 * att)
    concuss_s = 3.6 * dist_f
    return blind_s, concuss_s, att

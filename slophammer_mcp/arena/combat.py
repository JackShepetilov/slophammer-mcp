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


def simulate_grenade_arc_full(
    geom: MapGeometry,
    start: tuple[float, float, float],
    vel: tuple[float, float, float],
    gtype: str,
    closed_doors: set[str] | None,
) -> tuple[
    tuple[float, float, float],
    tuple[float, float, float],
    float,
    bool,
    tuple[tuple[float, float, float, float, float], ...],
    list[dict[str, Any]],
]:
    """Simulate 3D parabolic flight with 8 cm sphere pad & bounces, including bounce metadata."""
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
    bounce_list: list[dict[str, Any]] = []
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
            if len(bounce_list) < 6:
                bounce_list.append({
                    "x": round(hit.x, 1), "y": round(hit.y, 1), "z": round(hit.z, 1),
                    "nx": round(hit.nx, 3), "ny": round(hit.ny, 3), "nz": round(hit.nz, 3),
                    "t": round(t + step, 3),
                    "surface": "door" if hit.door_id else "world_static",
                    "door_id": hit.door_id or "",
                })
            # Step back slightly along normal
            x = hit.x + hit.nx * 9.0
            y = hit.y + hit.ny * 9.0
            z = hit.z + hit.nz * 9.0
            vn = vx * hit.nx + vy * hit.ny + vz * hit.nz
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
    return first_hit, (x, y, z), fuse, blocked_near_hand, tuple(samples), bounce_list


def simulate_grenade_arc(
    geom: MapGeometry,
    start: tuple[float, float, float],
    vel: tuple[float, float, float],
    gtype: str,
    closed_doors: set[str] | None,
) -> tuple[tuple[float, float, float], tuple[float, float, float], float, bool, tuple[tuple[float, float, float, float, float], ...]]:
    """Simulate 3D parabolic flight with 8 cm sphere pad & bounces."""
    fh, det, fuse, blocked, samples, _ = simulate_grenade_arc_full(geom, start, vel, gtype, closed_doors)
    return fh, det, fuse, blocked, samples


def commander_throw_origin(
    geom: MapGeometry,
    thrower_pos: tuple[float, float, float],
    yaw_deg: float,
    closed_doors: set[str] | None = None,
) -> tuple[float, float, float]:
    px, py, pz = thrower_pos
    rad = math.radians(yaw_deg)
    fx, fy = math.cos(rad), math.sin(rad)
    chest = (px, py, pz + 145.0)
    desired = (px + fx * 48.0, py + fy * 48.0, pz + 145.0)
    h = geom.raycast(chest[0], chest[1], chest[2], desired[0], desired[1], desired[2], closed_doors=closed_doors, pad=8.0)
    if h.hit:
        safe_d = max(0.0, h.dist - 4.0)
        return (px + fx * safe_d, py + fy * safe_d, pz + 145.0)
    return desired


def plan_grenade_dir(
    geom: MapGeometry,
    thrower_pos: tuple[float, float, float],
    yaw_deg: float,
    pitch_deg: float,
    power: float,
    gtype: str,
    closed_doors: set[str] | None = None,
) -> GrenadePlan:
    """Direct CS-style directional throw (zero safety/range/trajectory bans)."""
    clamped_pitch = clamp(float(pitch_deg), -85.0, 85.0)
    clamped_power = clamp(float(power) if float(power) > 0.0 else 1.0, 0.25, 1.0)
    orig = commander_throw_origin(geom, thrower_pos, float(yaw_deg), closed_doors)
    yr = math.radians(float(yaw_deg))
    pr = math.radians(clamped_pitch)
    spd = GRENADES["throw_speed_cms"] * clamped_power
    vel = (spd * math.cos(pr) * math.cos(yr), spd * math.cos(pr) * math.sin(yr), spd * math.sin(pr))
    fh, det, ftime, _near, path_pts = simulate_grenade_arc(geom, orig, vel, gtype, closed_doors)
    return GrenadePlan(True, "ok", orig, vel, fh, det, ftime, path_pts)


def plan_grenade_throw(
    geom: MapGeometry,
    thrower_pos: tuple[float, float, float],
    target_pos: tuple[float, float, float],
    gtype: str,
    closed_doors: set[str] | None = None,
    ally_positions: list[tuple[float, float, float]] | None = None,
    *,
    allow_ff: bool = True,
    force: bool = False,
    power: float = 0.0,
    arc: str = "auto",
    min_range_cm: float = 0.0,
) -> GrenadePlan:
    """Multi-origin grenade throw planner with Commander freedom (no forced ally/self bans unless allow_ff=False)."""
    tx, ty, tz = target_pos
    px, py, pz = thrower_pos
    d3 = math.sqrt((tx - px) ** 2 + (ty - py) ** 2 + (tz - pz) ** 2)
    if not force and (d3 < min_range_cm or d3 > 3400.0):
        return GrenadePlan(False, "range_invalid")

    yaw = yaw_between(px, py, tx, ty)
    rad = math.radians(yaw)
    rx, ry = -math.sin(rad), math.cos(rad)
    base_orig = commander_throw_origin(geom, thrower_pos, yaw, closed_doors)

    origins = [
        base_orig,
        (base_orig[0], base_orig[1], base_orig[2] + 24.0),
        (px + rx * 42.0, py + ry * 42.0, pz + 154.0),
        (px - rx * 42.0, py - ry * 42.0, pz + 154.0),
    ]
    g_abs = abs(GRENADES["gravity_cms2"] * (GRENADES["smoke_gravity_scale"] if gtype == "smoke" else 1.0))
    arc_norm = str(arc or "auto").lower()
    passes: list[tuple[float, bool]] = []
    if power > 0.0:
        spd = GRENADES["throw_speed_cms"] * clamp(power, 0.25, 1.0)
        if arc_norm in ("auto", "low"):
            passes.append((spd, False))
        if arc_norm in ("auto", "high"):
            passes.append((spd, True))
    else:
        if arc_norm in ("auto", "low"):
            passes.extend([
                (GRENADES["throw_speed_cms"], False),
                (GRENADES["throw_speed_soft_cms"], False),
                (GRENADES["throw_speed_cms"] * 0.65, False),
                (GRENADES["throw_speed_cms"] * 0.35, False),
            ])
        if arc_norm in ("auto", "high"):
            passes.append((GRENADES["throw_speed_cms"], True))

    best_blocked = "trajectory_blocked"
    best_fallback: tuple[float, GrenadePlan] | None = None

    for spd, high in passes:
        for orig in origins:
            vel = _solve_ballistic_vel(orig[0], orig[1], orig[2], tx, ty, tz + 30.0, spd, g_abs, high_arc=high)
            if vel is None:
                continue
            fh, det, ftime, near_blocked, path_pts = simulate_grenade_arc(geom, orig, vel, gtype, closed_doors)
            err = math.sqrt((det[0] - tx) ** 2 + (det[1] - ty) ** 2 + (det[2] - tz) ** 2)
            if force and (best_fallback is None or err < best_fallback[0]):
                best_fallback = (err, GrenadePlan(True, "ok", orig, vel, fh, det, ftime, path_pts))
            if not allow_ff and gtype == "frag":
                if near_blocked:
                    best_blocked = "trajectory_blocked"
                    continue
                d_self = math.sqrt((det[0] - px) ** 2 + (det[1] - py) ** 2 + (det[2] - (pz + 90.0)) ** 2)
                if d_self < 560.0 and geom.has_los(det[0], det[1], det[2] + 15.0, px, py, pz + 120.0, closed_doors=closed_doors):
                    best_blocked = "self_too_close" if d3 <= 650.0 else "trajectory_blocked"
                    continue
                if ally_positions:
                    ally_hit = False
                    for ax, ay, az in ally_positions:
                        da = math.sqrt((det[0] - ax) ** 2 + (det[1] - ay) ** 2 + (det[2] - (az + 90.0)) ** 2)
                        dt_ally = math.sqrt((tx - ax) ** 2 + (ty - ay) ** 2 + (tz - az) ** 2)
                        if (da < 650.0 and geom.has_los(det[0], det[1], det[2] + 15.0, ax, ay, az + 120.0, closed_doors=closed_doors)) or (
                            dt_ally < 650.0 and geom.has_los(tx, ty, tz + 30.0, ax, ay, az + 120.0, closed_doors=closed_doors)
                        ):
                            ally_hit = True
                            break
                    if ally_hit:
                        best_blocked = "ally_too_close"
                        continue
            tol = 580.0 if gtype in ("flash", "smoke") else 550.0
            if err <= tol:
                return GrenadePlan(True, "ok", orig, vel, fh, det, ftime, path_pts)

    if force:
        if best_fallback is not None:
            return best_fallback[1]
        horiz = max(1.0, math.hypot(tx - base_orig[0], ty - base_orig[1]))
        pitch_deg = clamp(math.degrees(math.atan2(tz - base_orig[2], horiz)) + 16.0, -60.0, 70.0)
        return plan_grenade_dir(geom, thrower_pos, yaw, pitch_deg, power if power > 0.0 else 1.0, gtype, closed_doors)

    return GrenadePlan(False, best_blocked)


def predict_grenade_sim(
    geom: MapGeometry,
    origin: tuple[float, float, float],
    vel: tuple[float, float, float],
    gtype: str,
    closed_doors: set[str] | None,
    allies: list[dict[str, Any]] | None = None,
    probes: list[dict[str, Any]] | None = None,
    *,
    solved: bool = True,
    reason: str = "ok",
) -> dict[str, Any]:
    """Exact multi-bounce predictor returning UE5-parity dict (bounces, detonation, ally risk, probe damage/flash)."""
    fh, det, fuse, near_blocked, samples, bounces = simulate_grenade_arc_full(geom, origin, vel, gtype, closed_doors)
    spd = math.sqrt(vel[0] ** 2 + vel[1] ** 2 + vel[2] ** 2)
    horiz = max(1e-5, math.hypot(vel[0], vel[1]))
    yaw_deg = math.degrees(math.atan2(vel[1], vel[0]))
    pitch_deg = math.degrees(math.atan2(vel[2], horiz))
    pwr = clamp(spd / max(1.0, GRENADES["throw_speed_cms"]), 0.25, 1.0)

    allies_out: list[dict[str, Any]] = []
    for a in (allies or []):
        ax, ay, az = float(a["x"]), float(a["y"]), float(a["z"])
        d = math.sqrt((det[0] - ax) ** 2 + (det[1] - ay) ** 2 + (det[2] - (az + 90.0)) ** 2)
        los = geom.has_los(det[0], det[1], det[2] + 15.0, ax, ay, az + 110.0, closed_doors=closed_doors)
        if not los:
            continue
        hp_est = 0.0
        blind_est = 0.0
        in_stun = False
        if gtype == "frag":
            hp_est, _, stun_s = compute_frag_effect(geom, det, (ax, ay, az), float(a.get("armor", 0.0)), closed_doors)
            in_stun = stun_s > 0.0
        elif gtype == "flash":
            blind_est, _, _ = compute_flash_effect(geom, det, (ax, ay, az + 150.0), float(a.get("yaw", 0.0)), closed_doors)
        if hp_est > 0.1 or blind_est > 0.05 or in_stun:
            allies_out.append({
                "bot_id": str(a.get("bot_id", "")),
                "is_self": bool(a.get("is_self", False)),
                "dist_cm": round(d, 1),
                "los": True,
                "hp_dmg_est": round(hp_est, 1),
                "blind_s_est": round(blind_est, 3),
                "in_stun": in_stun,
            })

    probes_out: list[dict[str, Any]] = []
    for pr in (probes or [])[:16]:
        px, py, pz = float(pr.get("x", 0.0)), float(pr.get("y", 0.0)), float(pr.get("z", 0.0))
        d = math.sqrt((det[0] - px) ** 2 + (det[1] - py) ** 2 + (det[2] - (pz + 90.0)) ** 2)
        los = geom.has_los(det[0], det[1], det[2] + 15.0, px, py, pz + 110.0, closed_doors=closed_doors)
        unarm, _, stun_s = compute_frag_effect(geom, det, (px, py, pz), 0.0, closed_doors) if gtype == "frag" else (0.0, 0.0, 0.0)
        arm, _, _ = compute_frag_effect(geom, det, (px, py, pz), 100.0, closed_doors) if gtype == "frag" else (0.0, 0.0, 0.0)
        fl_face = 0.0
        fl_yaw = 0.0
        fl_conc = 0.0
        if gtype == "flash" and los:
            to_y = yaw_between(px, py, det[0], det[1])
            fl_face, fl_conc, _ = compute_flash_effect(geom, det, (px, py, pz + 150.0), to_y, closed_doors)
            if "yaw" in pr and pr["yaw"] is not None:
                fl_yaw, _, _ = compute_flash_effect(geom, det, (px, py, pz + 150.0), float(pr["yaw"]), closed_doors)
            else:
                fl_yaw = fl_face
        in_smoke = (gtype == "smoke" and math.hypot(det[0] - px, det[1] - py) <= GRENADES["smoke_radius_cm"])
        probes_out.append({
            "x": round(px, 1), "y": round(py, 1), "z": round(pz, 1),
            "dist_cm": round(d, 1),
            "los": los,
            "frag_raw_dmg": round(unarm, 1),
            "frag_hp_unarmored": round(unarm, 1),
            "frag_hp_armored": round(arm, 1),
            "in_stun": stun_s > 0.0,
            "flash_exp_facing": round(fl_face / 3.0, 3) if fl_face > 0.0 else 0.0,
            "flash_exp_at_yaw": round(fl_yaw / 3.0, 3) if fl_yaw > 0.0 else 0.0,
            "flash_burn_s": round(fl_yaw * 1.33, 3),
            "flash_concuss_s": round(fl_conc, 3),
            "flash_ai_blind_s": round(fl_yaw, 3),
            "in_smoke": in_smoke,
        })

    step_n = max(1, len(samples) // 16)
    compact_path = [{"t": round(s[0], 3), "x": round(s[1], 1), "y": round(s[2], 1), "z": round(s[3], 1)} for s in samples[::step_n]]
    return {
        "valid": True,
        "ok": bool(solved),
        "reason": reason,
        "type": gtype,
        "origin": {"x": round(origin[0], 1), "y": round(origin[1], 1), "z": round(origin[2], 1)},
        "velocity": {"x": round(vel[0], 1), "y": round(vel[1], 1), "z": round(vel[2], 1)},
        "yaw": round(yaw_deg, 1),
        "pitch": round(pitch_deg, 1),
        "speed": round(spd, 1),
        "power": round(pwr, 3),
        "first_hit": {"x": round(fh[0], 1), "y": round(fh[1], 1), "z": round(fh[2], 1)},
        "detonation": {"x": round(det[0], 1), "y": round(det[1], 1), "z": round(det[2], 1)},
        "detonate_t": round(fuse, 3),
        "near_hand_blocked": near_blocked,
        "bounces": bounces,
        "path": compact_path,
        "allies_affected": allies_out,
        "probes": probes_out,
    }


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

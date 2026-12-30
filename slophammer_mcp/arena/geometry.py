"""Exact 3D spatial geometry engine for L_UrbanEscape_Quarter.

Loads:
  - C:/SlophammerArena/maps/L_UrbanEscape_Quarter_collision.json (944 AABBs, 55 OBBs, 27 rotated doorway OBBs)
  - C:/SlophammerArena/map_data.json (8 zones, 15 rooms, 27 doors, 124 cover_nodes, 3 cctvs, 2 terminals, 2 exits)

Provides:
  - Spatial-hash accelerated exact analytical 3D ray-AABB and 3D ray-OBB slab intersections
  - Live door-state filtering (open/breached doors are transparent; closed/locked/wedged/breach_armed block LOS & bullets)
  - Live smoke cylinder LOS occlusion
  - Exact 5-point BodySamples (player) / 4-point (bot) visibility & BodyFactor
  - Exact eval_concealment(x, y, z, yaw, weapon, crouch, tucked, respect_closed_doors)
  - Z-aware 3D room containment (prevents 1F/2F leakage in Room_Boiler / Room_DarkRoom2F / Room_TAptsStair)
  - 3D wall-crossing counter for acoustic attenuation
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .balance_manifest import MOVEMENT, WEAPONS, normalize_weapon_id


def resolve_arena_dir(arena_dir: Path | str | None = None) -> Path:
    """Resolve map & docs directory: explicit arg -> env -> bundled data/ -> C:/SlophammerArena."""
    candidates: list[Path] = []
    if arena_dir is not None:
        candidates.append(Path(arena_dir))
    env_dir = os.environ.get("SLOPHAMMER_ARENA_DATA", "").strip()
    if env_dir:
        candidates.append(Path(env_dir))
    pkg_data = Path(__file__).resolve().parent / "data"
    candidates.append(pkg_data)
    candidates.append(Path("C:/SlophammerArena"))
    for c in candidates:
        if (c / "map_data.json").exists() and (c / "maps" / "L_UrbanEscape_Quarter_collision.json").exists():
            return c
    return candidates[0]


DEFAULT_ARENA_DIR = resolve_arena_dir()
EPS = 1e-6


@dataclass(frozen=True)
class AABB:
    min_x: float
    min_y: float
    min_z: float
    max_x: float
    max_y: float
    max_z: float


@dataclass(frozen=True)
class OBB:
    cx: float
    cy: float
    cz: float
    hx: float
    hy: float
    hz: float
    # 3 unit axis rows: ax, ay, az
    ax: tuple[float, float, float]
    ay: tuple[float, float, float]
    az: tuple[float, float, float]
    # Broadphase world AABB
    min_x: float
    min_y: float
    min_z: float
    max_x: float
    max_y: float
    max_z: float
    tag: str = ""


@dataclass(frozen=True)
class RayHit:
    hit: bool
    dist: float
    x: float
    y: float
    z: float
    nx: float = 0.0
    ny: float = 0.0
    nz: float = 0.0
    surface_type: str = ""  # "world_static" | "door" | "smoke" | ""
    door_id: str = ""


def _obb_from_dict(d: dict[str, Any], tag: str = "") -> OBB:
    c = d["c"] if "c" in d else d["center"]
    h = d["h"] if "h" in d else d["half_extents"]
    axes = d["axes"]
    ax = (float(axes[0][0]), float(axes[0][1]), float(axes[0][2]))
    ay = (float(axes[1][0]), float(axes[1][1]), float(axes[1][2]))
    az = (float(axes[2][0]), float(axes[2][1]), float(axes[2][2]))
    cx, cy, cz = float(c[0]), float(c[1]), float(c[2])
    hx, hy, hz = float(h[0]), float(h[1]), float(h[2])
    ex = abs(ax[0]) * hx + abs(ay[0]) * hy + abs(az[0]) * hz
    ey = abs(ax[1]) * hx + abs(ay[1]) * hy + abs(az[1]) * hz
    ez = abs(ax[2]) * hx + abs(ay[2]) * hy + abs(az[2]) * hz
    return OBB(
        cx, cy, cz, hx, hy, hz, ax, ay, az,
        cx - ex, cy - ey, cz - ez, cx + ex, cy + ey, cz + ez,
        tag=tag,
    )


def ray_aabb(
    ox: float, oy: float, oz: float,
    dx: float, dy: float, dz: float,
    max_t: float,
    b: AABB,
    pad: float = 0.0,
) -> tuple[float, float, float, float] | None:
    """Analytical slab intersection. Returns (t, nx, ny, nz) or None."""
    tmin = 0.0
    tmax = max_t
    nx = ny = nz = 0.0

    # X slab
    bmin, bmax = b.min_x - pad, b.max_x + pad
    if abs(dx) < EPS:
        if ox < bmin or ox > bmax:
            return None
    else:
        inv = 1.0 / dx
        t1 = (bmin - ox) * inv
        t2 = (bmax - ox) * inv
        sign = -1.0
        if t1 > t2:
            t1, t2 = t2, t1
            sign = 1.0
        if t1 > tmin:
            tmin = t1
            nx, ny, nz = sign, 0.0, 0.0
        if t2 < tmax:
            tmax = t2
        if tmin > tmax:
            return None

    # Y slab
    bmin, bmax = b.min_y - pad, b.max_y + pad
    if abs(dy) < EPS:
        if oy < bmin or oy > bmax:
            return None
    else:
        inv = 1.0 / dy
        t1 = (bmin - oy) * inv
        t2 = (bmax - oy) * inv
        sign = -1.0
        if t1 > t2:
            t1, t2 = t2, t1
            sign = 1.0
        if t1 > tmin:
            tmin = t1
            nx, ny, nz = 0.0, sign, 0.0
        if t2 < tmax:
            tmax = t2
        if tmin > tmax:
            return None

    # Z slab
    bmin, bmax = b.min_z - pad, b.max_z + pad
    if abs(dz) < EPS:
        if oz < bmin or oz > bmax:
            return None
    else:
        inv = 1.0 / dz
        t1 = (bmin - oz) * inv
        t2 = (bmax - oz) * inv
        sign = -1.0
        if t1 > t2:
            t1, t2 = t2, t1
            sign = 1.0
        if t1 > tmin:
            tmin = t1
            nx, ny, nz = 0.0, 0.0, sign
        if t2 < tmax:
            tmax = t2
        if tmin > tmax:
            return None

    if tmin < 0.0 or tmin > max_t:
        return None
    return tmin, nx, ny, nz


def ray_obb(
    ox: float, oy: float, oz: float,
    dx: float, dy: float, dz: float,
    max_t: float,
    o: OBB,
    pad: float = 0.0,
) -> tuple[float, float, float, float] | None:
    """Exact analytical ray-OBB intersection using o's local orthonormal frame."""
    rx, ry, rz = ox - o.cx, oy - o.cy, oz - o.cz
    ax, ay, az = o.ax, o.ay, o.az
    lox = rx * ax[0] + ry * ax[1] + rz * ax[2]
    loy = rx * ay[0] + ry * ay[1] + rz * ay[2]
    loz = rx * az[0] + ry * az[1] + rz * az[2]
    ldx = dx * ax[0] + dy * ax[1] + dz * ax[2]
    ldy = dx * ay[0] + dy * ay[1] + dz * ay[2]
    ldz = dx * az[0] + dy * az[1] + dz * az[2]

    local_box = AABB(-o.hx, -o.hy, -o.hz, o.hx, o.hy, o.hz)
    hit = ray_aabb(lox, loy, loz, ldx, ldy, ldz, max_t, local_box, pad=pad)
    if hit is None:
        return None
    t, lnx, lny, lnz = hit
    wnx = lnx * ax[0] + lny * ay[0] + lnz * az[0]
    wny = lnx * ax[1] + lny * ay[1] + lnz * az[1]
    wnz = lnx * ax[2] + lny * ay[2] + lnz * az[2]
    return t, wnx, wny, wnz


def point_in_obb(px: float, py: float, pz: float, o: OBB, pad: float = 0.0) -> bool:
    rx, ry, rz = px - o.cx, py - o.cy, pz - o.cz
    ax, ay, az = o.ax, o.ay, o.az
    if abs(rx * ax[0] + ry * ax[1] + rz * ax[2]) > o.hx + pad:
        return False
    if abs(rx * ay[0] + ry * ay[1] + rz * ay[2]) > o.hy + pad:
        return False
    if abs(rx * az[0] + ry * az[1] + rz * az[2]) > o.hz + pad:
        return False
    return True


def ray_cylinder_z(
    ox: float, oy: float, oz: float,
    dx: float, dy: float, dz: float,
    max_t: float,
    cx: float, cy: float, z_bot: float, z_top: float, radius: float,
) -> float | None:
    """Intersect ray with vertical finite cylinder (used for smoke clouds)."""
    rx, ry = ox - cx, oy - cy
    a = dx * dx + dy * dy
    b = 2.0 * (rx * dx + ry * dy)
    c = rx * rx + ry * ry - radius * radius

    t_cand: list[float] = []
    if a > EPS:
        disc = b * b - 4.0 * a * c
        if disc >= 0.0:
            sq = math.sqrt(disc)
            for t in ((-b - sq) / (2.0 * a), (-b + sq) / (2.0 * a)):
                if 0.0 <= t <= max_t:
                    z = oz + dz * t
                    if z_bot <= z <= z_top:
                        t_cand.append(t)
    elif c <= 0.0:
        # Vertical ray inside cylinder XY
        if z_bot <= oz <= z_top:
            return 0.0

    # Check endcaps & starting inside cylinder
    if c <= 0.0 and z_bot <= oz <= z_top:
        return 0.0
    if abs(dz) > EPS:
        for zcap in (z_bot, z_top):
            t = (zcap - oz) / dz
            if 0.0 <= t <= max_t:
                px = ox + dx * t - cx
                py = oy + dy * t - cy
                if px * px + py * py <= radius * radius:
                    t_cand.append(t)

    return min(t_cand) if t_cand else None


class MapGeometry:
    """3D Spatial Acceleration + Tactical Atlas for L_UrbanEscape_Quarter."""

    CELL_SIZE = 400.0  # 4 m XY grid cells for fast DDA ray traversal

    def __init__(self, arena_dir: Path | str | None = None) -> None:
        self.arena_dir = resolve_arena_dir(arena_dir)
        col_path = self.arena_dir / "maps" / "L_UrbanEscape_Quarter_collision.json"
        map_path = self.arena_dir / "map_data.json"
        self.col_raw: dict[str, Any] = json.loads(col_path.read_text(encoding="utf-8-sig"))
        self.map_raw: dict[str, Any] = json.loads(map_path.read_text(encoding="utf-8-sig"))

        self.aabbs: list[AABB] = [
            AABB(float(b[0]), float(b[1]), float(b[2]), float(b[3]), float(b[4]), float(b[5]))
            for b in self.col_raw["aabbs"]
        ]
        self.obbs: list[OBB] = [_obb_from_dict(o) for o in self.col_raw["obbs"]]
        self.door_obbs: dict[str, OBB] = {
            d["door_id"]: _obb_from_dict(d, tag=d["door_id"])
            for d in self.col_raw["doorways"]
        }

        # Map atlas indexing
        self.zones: list[dict[str, Any]] = self.map_raw["zones"]
        self.zone_by_id: dict[str, dict[str, Any]] = {z["id"]: z for z in self.zones}
        self.rooms: list[dict[str, Any]] = self.map_raw["rooms"]
        self.room_by_id: dict[str, dict[str, Any]] = {r["id"]: r for r in self.rooms}
        self.doors: list[dict[str, Any]] = self.map_raw["doors"]
        self.door_by_id: dict[str, dict[str, Any]] = {d["id"]: d for d in self.doors}
        self.cctvs: list[dict[str, Any]] = self.map_raw["cctvs"]
        self.terminals: list[dict[str, Any]] = self.map_raw["terminals"]
        self.extraction_zones: list[dict[str, Any]] = self.map_raw["extraction_zones"]
        self.cover_nodes: list[dict[str, Any]] = self.map_raw["cover_nodes"]
        self.cover_by_id: dict[str, dict[str, Any]] = {c["id"]: c for c in self.cover_nodes}

        # Build XY spatial hash for AABBs, OBBs, and Door OBBs
        self.aabb_grid: dict[tuple[int, int], list[int]] = {}
        self.obb_grid: dict[tuple[int, int], list[int]] = {}
        self.door_grid: dict[tuple[int, int], list[str]] = {}
        self._build_spatial_hash()

        # Build Z-aware 3D room bounding boxes from each room's doors + cover_nodes + center
        self.room_bounds: dict[str, tuple[float, float, float, float, float, float]] = {}
        self._build_room_bounds()

    def _cell(self, v: float) -> int:
        return int(math.floor(v / self.CELL_SIZE))

    def _build_spatial_hash(self) -> None:
        for idx, b in enumerate(self.aabbs):
            for cx in range(self._cell(b.min_x - 20.0), self._cell(b.max_x + 20.0) + 1):
                for cy in range(self._cell(b.min_y - 20.0), self._cell(b.max_y + 20.0) + 1):
                    self.aabb_grid.setdefault((cx, cy), []).append(idx)
        for idx, o in enumerate(self.obbs):
            for cx in range(self._cell(o.min_x - 20.0), self._cell(o.max_x + 20.0) + 1):
                for cy in range(self._cell(o.min_y - 20.0), self._cell(o.max_y + 20.0) + 1):
                    self.obb_grid.setdefault((cx, cy), []).append(idx)
        for did, o in self.door_obbs.items():
            for cx in range(self._cell(o.min_x - 20.0), self._cell(o.max_x + 20.0) + 1):
                for cy in range(self._cell(o.min_y - 20.0), self._cell(o.max_y + 20.0) + 1):
                    self.door_grid.setdefault((cx, cy), []).append(did)

    def _build_room_bounds(self) -> None:
        """Estimate Z-aware 3D room compartments from doors + cover nodes + center."""
        for r in self.rooms:
            rid = r["id"]
            pts: list[tuple[float, float, float]] = [(float(r["x"]), float(r["y"]), float(r["z"]))]
            for did in r.get("doors", []):
                d = self.door_by_id.get(did)
                if d:
                    pts.append((float(d["x"]), float(d["y"]), float(d["z"])))
            for cn in self.cover_nodes:
                if cn.get("room") == rid:
                    pts.append((float(cn["x"]), float(cn["y"]), float(cn["z"])))
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            zs = [p[2] for p in pts]
            # Tighten Z bounds carefully so 2F rooms (Z>=650) never capture 1F entities below!
            pad_xy = 260.0 if len(pts) <= 3 else 180.0
            min_z = min(zs) - 65.0
            max_z = max(zs) + 230.0
            if "2F" in rid or rid in ("Room_DarkRoom2F", "Room_LongHall2F", "Room_TApts2F"):
                min_z = max(min_z, min(zs) - 45.0)
            self.room_bounds[rid] = (
                min(xs) - pad_xy, min(ys) - pad_xy, min_z,
                max(xs) + pad_xy, max(ys) + pad_xy, max_z,
            )

    def _traverse_cells_2d(self, x1: float, y1: float, x2: float, y2: float) -> list[tuple[int, int]]:
        """2D Amanatides-Woo grid traversal returning all visited cells along segment."""
        cs = self.CELL_SIZE
        cx = int(math.floor(x1 / cs))
        cy = int(math.floor(y1 / cs))
        ex = int(math.floor(x2 / cs))
        ey = int(math.floor(y2 / cs))
        cells = [(cx, cy)]
        if cx == ex and cy == ey:
            return cells
        dx = x2 - x1
        dy = y2 - y1
        step_x = 1 if dx > 0 else (-1 if dx < 0 else 0)
        step_y = 1 if dy > 0 else (-1 if dy < 0 else 0)
        t_delta_x = abs(cs / dx) if abs(dx) > EPS else 1e30
        t_delta_y = abs(cs / dy) if abs(dy) > EPS else 1e30
        if step_x > 0:
            t_max_x = ((cx + 1) * cs - x1) / dx
        elif step_x < 0:
            t_max_x = (cx * cs - x1) / dx
        else:
            t_max_x = 1e30
        if step_y > 0:
            t_max_y = ((cy + 1) * cs - y1) / dy
        elif step_y < 0:
            t_max_y = (cy * cs - y1) / dy
        else:
            t_max_y = 1e30

        max_steps = abs(ex - cx) + abs(ey - cy) + 4
        for _ in range(max_steps):
            if cx == ex and cy == ey:
                break
            if t_max_x < t_max_y:
                cx += step_x
                t_max_x += t_delta_x
            else:
                cy += step_y
                t_max_y += t_delta_y
            cells.append((cx, cy))
        return cells

    def raycast(
        self,
        x1: float, y1: float, z1: float,
        x2: float, y2: float, z2: float,
        closed_doors: set[str] | None = None,
        smokes: list[tuple[float, float, float, float, float]] | None = None,
        pad: float = 0.0,
    ) -> RayHit:
        """Exact 3D raycast from (x1,y1,z1) to (x2,y2,z2).

        closed_doors: set of door_ids currently blocking (closed|locked|wedged|breach_armed).
        smokes: list of (x, y, z_bot, z_top, radius) live smoke cylinders.
        pad: optional sphere sweep padding (e.g. 8.0 cm for grenades).
        """
        vx, vy, vz = x2 - x1, y2 - y1, z2 - z1
        length = math.sqrt(vx * vx + vy * vy + vz * vz)
        if length < EPS:
            return RayHit(False, 0.0, x2, y2, z2)
        dx, dy, dz = vx / length, vy / length, vz / length
        cells = self._traverse_cells_2d(x1, y1, x2, y2)

        best_t = length + 1.0
        best_n = (0.0, 0.0, 0.0)
        best_surf = ""
        best_door = ""

        seen_aabb: set[int] = set()
        seen_obb: set[int] = set()
        seen_door: set[str] = set()

        for cell in cells:
            for idx in self.aabb_grid.get(cell, ()):
                if idx in seen_aabb:
                    continue
                seen_aabb.add(idx)
                hit = ray_aabb(x1, y1, z1, dx, dy, dz, min(length, best_t), self.aabbs[idx], pad=pad)
                if hit is not None and hit[0] < best_t:
                    best_t = hit[0]
                    best_n = (hit[1], hit[2], hit[3])
                    best_surf = "world_static"
                    best_door = ""
            for idx in self.obb_grid.get(cell, ()):
                if idx in seen_obb:
                    continue
                seen_obb.add(idx)
                hit = ray_obb(x1, y1, z1, dx, dy, dz, min(length, best_t), self.obbs[idx], pad=pad)
                if hit is not None and hit[0] < best_t:
                    best_t = hit[0]
                    best_n = (hit[1], hit[2], hit[3])
                    best_surf = "world_static"
                    best_door = ""
            if closed_doors:
                for did in self.door_grid.get(cell, ()):
                    if did in seen_door or did not in closed_doors:
                        continue
                    seen_door.add(did)
                    hit = ray_obb(x1, y1, z1, dx, dy, dz, min(length, best_t), self.door_obbs[did], pad=pad)
                    if hit is not None and hit[0] < best_t:
                        best_t = hit[0]
                        best_n = (hit[1], hit[2], hit[3])
                        best_surf = "door"
                        best_door = did

        if smokes:
            for sx, sy, sz_bot, sz_top, srad in smokes:
                t_sm = ray_cylinder_z(x1, y1, z1, dx, dy, dz, min(length, best_t), sx, sy, sz_bot, sz_top, srad)
                if t_sm is not None and t_sm < best_t:
                    best_t = t_sm
                    best_n = (-dx, -dy, -dz)
                    best_surf = "smoke"
                    best_door = ""

        if best_t <= length:
            return RayHit(
                True, best_t,
                x1 + dx * best_t, y1 + dy * best_t, z1 + dz * best_t,
                best_n[0], best_n[1], best_n[2],
                best_surf, best_door,
            )
        return RayHit(False, length, x2, y2, z2)

    def has_los(
        self,
        x1: float, y1: float, z1: float,
        x2: float, y2: float, z2: float,
        closed_doors: set[str] | None = None,
        smokes: list[tuple[float, float, float, float, float]] | None = None,
    ) -> bool:
        return not self.raycast(x1, y1, z1, x2, y2, z2, closed_doors=closed_doors, smokes=smokes).hit

    def body_samples(
        self,
        x: float, y: float, floor_z: float, yaw_deg: float,
        crouch: bool = False, is_player: bool = True,
    ) -> list[tuple[float, float, float]]:
        """Exact UE5 BodySamples.h offsets (5 pts for player, 4 pts for NPC)."""
        rad = math.radians(yaw_deg)
        rx, ry = -math.sin(rad), math.cos(rad)  # right vector in UE Z-up
        if crouch:
            z_waist = floor_z + 50.0
            z_sh = floor_z + 72.0
            z_head = floor_z + 85.0        # Exact UE5 BodySamples.h: Waist(50) + (50 - 15) = 85 cm
            z_cam = floor_z + MOVEMENT["crouch_eye_z_cm"]  # 117 cm
        else:
            z_waist = floor_z + 88.0
            z_sh = floor_z + 134.0
            z_head = floor_z + 161.0
            z_cam = floor_z + MOVEMENT["stand_eye_z_cm"]   # 158 cm
        pts = [
            (x, y, z_waist),
            (x, y, z_head),
            (x + rx * 18.0, y + ry * 18.0, z_sh),
            (x - rx * 18.0, y - ry * 18.0, z_sh),
        ]
        # Include eye/camera crown for players AND crouched bots so crouched eye_z (+117 cm)
        # can never create a one-way head-glitch above 90-110 cm cover!
        if is_player or crouch:
            pts.append((x, y, z_cam))
        return pts

    def visible_body_fraction(
        self,
        ex: float, ey: float, ez: float,
        tx: float, ty: float, t_floor_z: float, t_yaw_deg: float,
        t_crouch: bool = False, t_is_player: bool = True,
        closed_doors: set[str] | None = None,
        smokes: list[tuple[float, float, float, float, float]] | None = None,
        muzzle_drop_cm: float = 0.0,
    ) -> tuple[int, int, float, str]:
        """Return (visible_count, total_count, body_factor, exposure_profile)."""
        pts = self.body_samples(tx, ty, t_floor_z, t_yaw_deg, crouch=t_crouch, is_player=t_is_player)
        mz = ez - muzzle_drop_cm
        vis_idx: list[int] = []
        for idx, (px, py, pz) in enumerate(pts):
            if self.has_los(ex, ey, ez, px, py, pz, closed_doors=closed_doors, smokes=smokes):
                if muzzle_drop_cm <= 0.0 or self.has_los(ex, ey, mz, px, py, pz, closed_doors=closed_doors, smokes=smokes):
                    vis_idx.append(idx)
        vc = len(vis_idx)
        tot = len(pts)
        if vc == 0:
            return 0, tot, 0.0, "none"
        dist = math.sqrt((ex - tx) ** 2 + (ey - ty) ** 2 + (ez - (t_floor_z + 90.0)) ** 2)
        if dist < 320.0 or vc >= 3:
            bf = 1.0
        elif vc == 2:
            bf = 0.72
        else:
            bf = 0.45
        # Profile: waist is idx 0, head is idx 1, eye/cam is idx 4
        has_head = (1 in vis_idx) or (4 in vis_idx)
        if 0 in vis_idx and vc >= 3:
            prof = "full"
        elif vc <= 2 and 0 not in vis_idx and has_head and (2 not in vis_idx and 3 not in vis_idx):
            prof = "head_only"
        elif not has_head and 0 not in vis_idx:
            prof = "limb_only"
        else:
            prof = "upper"
        return vc, tot, bf, prof

    def visible_body_aim_point(
        self,
        ex: float, ey: float, ez: float,
        tx: float, ty: float, t_floor_z: float, t_yaw_deg: float,
        t_crouch: bool = False, t_is_player: bool = False,
        closed_doors: set[str] | None = None,
        smokes: list[tuple[float, float, float, float, float]] | None = None,
        muzzle_drop_cm: float = 8.0,
    ) -> tuple[int, int, bool, tuple[float, float, float]]:
        """Return (vis_count, total_count, head_visible, (aim_x, aim_y, aim_z)) using real barrel clearance.

        Ensures the operative aims directly at the actually visible part of a peeking enemy
        (e.g. exposed shoulder or head over cover), never into an occluding wall center!
        """
        pts = self.body_samples(tx, ty, t_floor_z, t_yaw_deg, crouch=t_crouch, is_player=t_is_player)
        mz = ez - muzzle_drop_cm
        vis_pts: list[tuple[int, tuple[float, float, float]]] = []
        for idx, pt in enumerate(pts):
            if self.has_los(ex, ey, ez, pt[0], pt[1], pt[2], closed_doors=closed_doors, smokes=smokes):
                # Also require barrel clearance so crouched chest-high walls genuinely block shots
                if self.has_los(ex, ey, mz, pt[0], pt[1], pt[2], closed_doors=closed_doors, smokes=smokes):
                    vis_pts.append((idx, pt))
        vc = len(vis_pts)
        if vc == 0:
            return 0, len(pts), False, (tx, ty, t_floor_z + (90.0 if t_crouch else 130.0))
        vis_ids = {i for i, _ in vis_pts}
        head_vis = 1 in vis_ids
        # Prefer upper chest midpoint when full/upper torso is visible; otherwise aim squarely at visible point(s)
        if 0 in vis_ids and 1 in vis_ids:
            p0 = pts[0]
            p1 = pts[1]
            aim = ((p0[0] + p1[0]) * 0.5, (p0[1] + p1[1]) * 0.5, p0[2] * 0.42 + p1[2] * 0.58)
        else:
            ax = sum(p[0] for _, p in vis_pts) / vc
            ay = sum(p[1] for _, p in vis_pts) / vc
            az = sum(p[2] for _, p in vis_pts) / vc
            aim = (ax, ay, az)
        return vc, len(pts), head_vis, aim

    def count_walls_crossed(
        self,
        x1: float, y1: float, z1: float,
        x2: float, y2: float, z2: float,
        closed_doors: set[str] | None = None,
        max_walls: int = 3,
    ) -> int:
        """Count distinct solid obstacles intersected along acoustic line."""
        vx, vy, vz = x2 - x1, y2 - y1, z2 - z1
        length = math.sqrt(vx * vx + vy * vy + vz * vz)
        if length < EPS:
            return 0
        dx, dy, dz = vx / length, vy / length, vz / length
        cur_t = 0.0
        walls = 0
        while cur_t < length - 20.0 and walls < max_walls:
            sx, sy, sz = x1 + dx * cur_t, y1 + dy * cur_t, z1 + dz * cur_t
            hit = self.raycast(sx, sy, sz, x2, y2, z2, closed_doors=closed_doors)
            if not hit.hit:
                break
            walls += 1
            cur_t += hit.dist + 55.0  # step past wall thickness
        return walls

    def eval_concealment(
        self,
        x: float, y: float, floor_z: float, yaw_deg: float,
        weapon: str = "aksu", crouch: bool = False, tucked: bool = False,
        respect_closed_doors: bool = True, closed_doors: set[str] | None = None,
    ) -> dict[str, Any]:
        """Static concealment evaluation matching UE5 LUA_API cmd.eval_concealment."""
        wid = normalize_weapon_id(weapon)
        wlen = 26.0 if tucked else WEAPONS[wid].weapon_length_cm
        rad = math.radians(yaw_deg)
        fx, fy = math.cos(rad), math.sin(rad)
        rx, ry = -fy, fx
        z_sh = floor_z + (78.0 if crouch else 134.0)
        z_knee = floor_z + (36.0 if crouch else 55.0)
        mx, my, mz = x + fx * wlen, y + fy * wlen, z_sh - 6.0

        hitbox_pts = [
            (x, y, z_sh),
            (x + rx * 38.0, y + ry * 38.0, z_sh),
            (x - rx * 38.0, y - ry * 38.0, z_sh),
            (x, y, z_knee),
        ]
        doors_mask = closed_doors if respect_closed_doors else None
        hb_sectors: list[int] = []
        wp_sectors: list[int] = []
        hb_dists: list[dict[str, Any]] = []
        wp_dists: list[dict[str, Any]] = []
        probe_dist = 2400.0
        for deg in range(0, 360, 30):
            ar = math.radians(deg)
            ux, uy = math.cos(ar), math.sin(ar)
            max_hb = 0.0
            for px, py, pz in hitbox_pts:
                h = self.raycast(px, py, pz, px + ux * probe_dist, py + uy * probe_dist, pz, closed_doors=doors_mask)
                if h.dist > max_hb:
                    max_hb = h.dist
            hm = self.raycast(mx, my, mz, mx + ux * probe_dist, my + uy * probe_dist, mz, closed_doors=doors_mask)
            if max_hb >= 350.0:
                hb_sectors.append(deg)
                hb_dists.append({"angle_deg": deg, "clear_dist_cm": round(max_hb, 1)})
            if hm.dist >= 350.0:
                wp_sectors.append(deg)
                wp_dists.append({"angle_deg": deg, "clear_dist_cm": round(hm.dist, 1)})

        hb_doors: list[str] = []
        wp_doors: list[str] = []
        for d in self.doors:
            dx_, dy_, dz_ = float(d["x"]), float(d["y"]), float(d["z"]) + 110.0
            if (dx_ - x) ** 2 + (dy_ - y) ** 2 > 2800.0 ** 2:
                continue
            if any(self.has_los(px, py, pz, dx_, dy_, dz_, closed_doors=doors_mask) for px, py, pz in hitbox_pts):
                hb_doors.append(d["id"])
            if self.has_los(mx, my, mz, dx_, dy_, dz_, closed_doors=doors_mask):
                wp_doors.append(d["id"])

        is_valid = self.capsule_fits(
            x, y, floor_z,
            height=(108.0 if crouch else 166.0),
            closed_doors=doors_mask,
        )
        return {
            "valid": bool(is_valid),
            "weapon": wid,
            "weapon_length_cm": wlen,
            "crouch": bool(crouch),
            "tucked": bool(tucked),
            "floor_z": float(floor_z),
            "muzzle": {"x": round(mx, 1), "y": round(my, 1), "z": round(mz, 1)},
            "hitbox_sectors": hb_sectors,
            "weapon_sectors": wp_sectors,
            "hitbox_sector_dists": hb_dists,
            "weapon_sector_dists": wp_dists,
            "hitbox_doors": hb_doors,
            "weapon_doors": wp_doors,
            "hitbox_zones": [self.zone_at(x, y, floor_z)],
            "weapon_zones": [self.zone_at(mx, my, floor_z)],
        }

    def point_blocked_3d(
        self, x: float, y: float, z: float,
        pad_xy: float = 0.0, pad_z: float = 0.0,
        closed_doors: set[str] | None = None,
    ) -> bool:
        """Check whether point (x,y,z) lies inside any solid AABB, OBB, or closed door."""
        cell = (self._cell(x), self._cell(y))
        for idx in self.aabb_grid.get(cell, ()):
            b = self.aabbs[idx]
            if (b.min_x - pad_xy <= x <= b.max_x + pad_xy and
                b.min_y - pad_xy <= y <= b.max_y + pad_xy and
                b.min_z - pad_z <= z <= b.max_z + pad_z):
                return True
        for idx in self.obb_grid.get(cell, ()):
            if point_in_obb(x, y, z, self.obbs[idx], pad=max(pad_xy, pad_z)):
                return True
        if closed_doors:
            for did in self.door_grid.get(cell, ()):
                if did in closed_doors and point_in_obb(x, y, z, self.door_obbs[did], pad=pad_xy):
                    return True
        return False

    def capsule_fits(
        self, x: float, y: float, floor_z: float,
        radius: float = 28.0, height: float = 166.0,
        closed_doors: set[str] | None = None,
    ) -> bool:
        """Verify standing capsule clearance above floor_z (sample 4 vertical rings)."""
        # Sample 35 cm above floor up to height so slight ramp/step lips don't falsely reject
        for z_off in (38.0, 82.0, 126.0, height - 6.0):
            if self.point_blocked_3d(x, y, floor_z + z_off, pad_xy=radius * 0.72, pad_z=4.0, closed_doors=closed_doors):
                return False
        return True

    def floor_surfaces_at(self, x: float, y: float) -> list[float]:
        """Return all valid walkable floor Z levels at (x, y) from AABBs and OBBs (max slope 42 deg)."""
        zs: list[float] = []
        cell = (self._cell(x), self._cell(y))
        # AABB top faces
        for idx in self.aabb_grid.get(cell, ()):
            b = self.aabbs[idx]
            if b.min_x <= x <= b.max_x and b.min_y <= y <= b.max_y:
                if -50.0 <= b.max_z <= 800.0:
                    zs.append(b.max_z)
        # OBB top faces (ramps / stairs) via vertical downward raycast from above each OBB
        for idx in self.obb_grid.get(cell, ()):
            o = self.obbs[idx]
            if o.min_x <= x <= o.max_x and o.min_y <= y <= o.max_y:
                hit = ray_obb(x, y, o.max_z + 10.0, 0.0, 0.0, -1.0, (o.max_z - o.min_z) + 20.0, o)
                if hit is not None and hit[3] >= 0.72:  # cos(44 deg) -> walkable ramp
                    fz = (o.max_z + 10.0) - hit[0]
                    if -50.0 <= fz <= 800.0:
                        zs.append(fz)
        if not zs:
            return []
        # Deduplicate close Zs (within 25 cm keep highest top surface in that cluster)
        zs.sort()
        merged: list[float] = []
        for z in zs:
            if not merged or z - merged[-1] > 28.0:
                merged.append(z)
            else:
                merged[-1] = z
        return merged

    def zone_at(self, x: float, y: float, z: float) -> str:
        """Return nearest tactical zone ID (Z-weighted for 2F Skybridge vs 1F Mid/A_Approach)."""
        best_id = "Q1_Mid"
        best_d = 1e18
        for zn in self.zones:
            dx = x - float(zn["x"])
            dy = y - float(zn["y"])
            dz = (z - float(zn["z"])) * 4.5  # strong Z separation for 2F Apartments vs 1F
            d = math.sqrt(dx * dx + dy * dy + dz * dz) / max(1.0, float(zn.get("radius", 1800.0)))
            if d < best_d:
                best_d = d
                best_id = zn["id"]
        return best_id

    def room_at(self, x: float, y: float, z: float) -> str:
        """Z-aware room membership check."""
        best_rid = ""
        best_d = 1e18
        for rid, (x0, y0, z0, x1, y1, z1) in self.room_bounds.items():
            if x0 <= x <= x1 and y0 <= y <= y1 and z0 <= z <= z1:
                r = self.room_by_id[rid]
                d = (x - float(r["x"])) ** 2 + (y - float(r["y"])) ** 2 + ((z - float(r["z"])) * 3.0) ** 2
                if d < best_d:
                    best_d = d
                    best_rid = rid
        return best_rid

    def doorway_crossed_by_segment(self, x1: float, y1: float, z1: float, x2: float, y2: float, z2: float) -> str:
        """Directly test segment against all rotated doorway OBBs ONLY (never masked by static walls/frames!)."""
        vx, vy = x2 - x1, y2 - y1
        vz = (z2 + 85.0) - (z1 + 85.0)
        length = math.sqrt(vx * vx + vy * vy + vz * vz)
        if length < EPS:
            return ""
        dx, dy, dz = vx / length, vy / length, vz / length
        cells = self._traverse_cells_2d(x1, y1, x2, y2)
        best_t = length + 1.0
        best_did = ""
        seen: set[str] = set()
        for cell in cells:
            for did in self.door_grid.get(cell, ()):
                if did in seen:
                    continue
                seen.add(did)
                hit = ray_obb(x1, y1, z1 + 85.0, dx, dy, dz, min(length, best_t), self.door_obbs[did], pad=12.0)
                if hit is not None and hit[0] < best_t:
                    best_t = hit[0]
                    best_did = did
        return best_did

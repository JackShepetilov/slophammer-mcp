"""Multi-floor 3D Walkable NavGraph baked from L_UrbanEscape_Quarter_collision.json.

Features:
  - Samples walkable surfaces on 1F, 2F Apartments, Skybridge, ramps, and stairs (up to 42 deg slope).
  - Automatically strips unreachable sealed roofs via flood-fill from known floor anchors
    (Q1_Start, Q1_CT, 124 cover_nodes, 27 doorways, 2 terminals, 2 extraction zones).
  - Tags edges crossing any of the 27 TacticalDoors with `door_id` so A* dynamically respects
    closed/locked/wedged/breached door states!
  - Caches baked graph to disk for <100 ms load time on subsequent runs.
"""
from __future__ import annotations

import heapq
import json
import math
from collections import deque
from pathlib import Path
from typing import Any

from .geometry import MapGeometry


class NavGraph:
    STEP_CM = 90.0          # 0.9 m multi-floor navigation grid
    MAX_STEP_DZ_CM = 68.0   # Allows smooth traversal of 37-deg ramps over 90 cm step (90 * tan(37) = 68 cm)
    CACHE_VERSION = 2

    def __init__(self, geom: MapGeometry, cache_path: Path | None = None, rebuild: bool = False) -> None:
        self.geom = geom
        if cache_path is not None:
            self.cache_path = cache_path
        else:
            local_cache = Path(__file__).resolve().parent / "cache" / "navgraph_quarter_v1.json"
            bundled_cache = Path(__file__).resolve().parent / "data" / "navgraph_quarter_v2.json"
            user_cache = Path.home() / ".slophammer_arena" / "cache" / "navgraph_quarter_v2.json"
            if local_cache.exists():
                self.cache_path = local_cache
            elif bundled_cache.exists():
                self.cache_path = bundled_cache
            else:
                self.cache_path = user_cache
        self.nodes: list[tuple[float, float, float]] = []
        # adj[u] = list of (v, cost_cm, door_id_or_empty)
        self.adj: list[list[tuple[int, float, str]]] = []
        self.spatial: dict[tuple[int, int], list[int]] = {}
        self._cell_sz = 200.0

        if not rebuild and self.cache_path.exists():
            try:
                self._load_cache()
                return
            except Exception:
                pass
        self._bake()
        self._save_cache()

    def _cell(self, v: float) -> int:
        return int(math.floor(v / self._cell_sz))

    def _rebuild_spatial(self) -> None:
        self.spatial.clear()
        for idx, (x, y, _z) in enumerate(self.nodes):
            self.spatial.setdefault((self._cell(x), self._cell(y)), []).append(idx)

    def _save_cache(self) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": self.CACHE_VERSION,
            "step_cm": self.STEP_CM,
            "nodes": [[round(x, 1), round(y, 1), round(z, 1)] for x, y, z in self.nodes],
            "adj": [[[v, round(c, 1), d] for v, c, d in nbrs] for nbrs in self.adj],
        }
        self.cache_path.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")

    def _load_cache(self) -> None:
        raw = json.loads(self.cache_path.read_text(encoding="utf-8"))
        if raw.get("version") != self.CACHE_VERSION:
            raise ValueError("NavGraph cache version mismatch")
        self.nodes = [(float(n[0]), float(n[1]), float(n[2])) for n in raw["nodes"]]
        self.adj = [[(int(e[0]), float(e[1]), str(e[2])) for e in nbrs] for nbrs in raw["adj"]]
        self._rebuild_spatial()

    def _bake(self) -> None:
        geom = self.geom
        step = self.STEP_CM
        raw_nodes: list[tuple[float, float, float]] = []
        grid_lookup: dict[tuple[int, int], list[int]] = {}

        # 1. Sample 3D multi-layer walkable surfaces across entire playable bounds
        gx_min, gx_max = int(350 // step), int(11400 // step)
        gy_min, gy_max = int(300 // step), int(11150 // step)

        for gx in range(gx_min, gx_max + 1):
            x = gx * step + step * 0.5
            for gy in range(gy_min, gy_max + 1):
                y = gy * step + step * 0.5
                for fz in geom.floor_surfaces_at(x, y):
                    if fz < -25.0 or fz > 760.0:
                        continue
                    if geom.capsule_fits(x, y, fz, radius=24.0, height=164.0):
                        idx = len(raw_nodes)
                        raw_nodes.append((x, y, fz))
                        grid_lookup.setdefault((gx, gy), []).append(idx)

        # 2. Inject exact tactical anchor nodes (doors + both sides of doors, cover nodes, terminals, exits)
        # Skip raw zone centroids since zone centers may sit inside fountains/walls (e.g. Site B fountain).
        anchor_pts: list[tuple[float, float, float]] = []
        for cn in geom.cover_nodes:
            anchor_pts.append((float(cn["x"]), float(cn["y"]), float(cn["z"])))
        for t in geom.terminals:
            anchor_pts.append((float(t["x"]), float(t["y"]), float(t["z"])))
        for ez in geom.extraction_zones:
            anchor_pts.append((float(ez["x"]), float(ez["y"]), float(ez["z"])))
        for d in geom.doors:
            dx_, dy_, dz_ = float(d["x"]), float(d["y"]), float(d["z"])
            nx_, ny_ = float(d["nx"]), float(d["ny"])
            anchor_pts.append((dx_, dy_, dz_))
            # Add approach anchors 110 cm on both sides of doorway normal
            anchor_pts.append((dx_ + nx_ * 110.0, dy_ + ny_ * 110.0, dz_))
            anchor_pts.append((dx_ - nx_ * 110.0, dy_ - ny_ * 110.0, dz_))

        for ax, ay, az in anchor_pts:
            floors = geom.floor_surfaces_at(ax, ay)
            if floors:
                best_f = min(floors, key=lambda f: abs(f - az))
                if abs(best_f - az) <= 80.0:
                    az = best_f
            gx, gy = int(ax // step), int(ay // step)
            found = -1
            for cand in grid_lookup.get((gx, gy), ()):
                cx, cy, cz = raw_nodes[cand]
                if (cx - ax) ** 2 + (cy - ay) ** 2 <= 42.0 ** 2 and abs(cz - az) <= 35.0:
                    found = cand
                    break
            if found == -1:
                found = len(raw_nodes)
                raw_nodes.append((ax, ay, az))
                grid_lookup.setdefault((gx, gy), []).append(found)

        # 3. Connect 8-neighborhood edges across multi-floor cells with LOS + headroom verification
        raw_adj: list[list[tuple[int, float, str]]] = [[] for _ in range(len(raw_nodes))]
        offsets = [(-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1)]
        seen_pairs: set[tuple[int, int]] = set()

        for (gx, gy), idxs in grid_lookup.items():
            # Connect within same cell (anchors <-> grid center) and 8 neighboring cells
            for ox, oy in [(0, 0)] + offsets:
                nbrs = grid_lookup.get((gx + ox, gy + oy))
                if not nbrs:
                    continue
                for u in idxs:
                    ux, uy, uz = raw_nodes[u]
                    for v in nbrs:
                        if u >= v:
                            continue
                        pair = (u, v)
                        if pair in seen_pairs:
                            continue
                        vx, vy, vz = raw_nodes[v]
                        dxy = math.hypot(vx - ux, vy - uy)
                        if dxy > step * 1.65 or dxy < 1.0:
                            continue
                        dz = abs(vz - uz)
                        # Slope check: max ~43 deg or small step <= 45 cm
                        if dz > self.MAX_STEP_DZ_CM:
                            continue
                        if dxy > 20.0 and (dz / dxy) > 0.96 and dz > 45.0:
                            continue
                        # Verify clear chest & head line between u and v (ignoring open doors!)
                        z_mid_u = uz + 95.0
                        z_mid_v = vz + 95.0
                        if not geom.has_los(ux, uy, z_mid_u, vx, vy, z_mid_v, closed_doors=None):
                            continue
                        if not geom.has_los(ux, uy, uz + 148.0, vx, vy, vz + 148.0, closed_doors=None):
                            continue
                        # Verify midpoint isn't floating over empty drop > 100 cm
                        mx, my = 0.5 * (ux + vx), 0.5 * (uy + vy)
                        mz_exp = 0.5 * (uz + vz)
                        m_floors = geom.floor_surfaces_at(mx, my)
                        if not m_floors or min(abs(f - mz_exp) for f in m_floors) > 85.0:
                            continue
                        # Tag edge if it crosses any static TacticalDoor OBB
                        door_id = geom.doorway_crossed_by_segment(ux, uy, uz, vx, vy, vz)
                        cost = math.sqrt(dxy * dxy + dz * dz)
                        raw_adj[u].append((v, cost, door_id))
                        raw_adj[v].append((u, cost, door_id))
                        seen_pairs.add(pair)

        # 4. Keep ONLY the single largest connected component (strips all sealed roofs & stray ledges!)
        comp_seen: set[int] = set()
        largest: set[int] = set()
        for start_u in range(len(raw_nodes)):
            if start_u in comp_seen or not raw_adj[start_u]:
                continue
            cur_comp: set[int] = {start_u}
            comp_seen.add(start_u)
            q = deque([start_u])
            while q:
                u = q.popleft()
                for v, _c, _d in raw_adj[u]:
                    if v not in comp_seen:
                        comp_seen.add(v)
                        cur_comp.add(v)
                        q.append(v)
            if len(cur_comp) > len(largest):
                largest = cur_comp
        visited = largest

        # Compact surviving connected playable graph
        old_to_new: dict[int, int] = {}
        self.nodes = []
        for u in sorted(visited):
            old_to_new[u] = len(self.nodes)
            self.nodes.append(raw_nodes[u])

        self.adj = [[] for _ in range(len(self.nodes))]
        for u_old, u_new in old_to_new.items():
            for v_old, cost, door_id in raw_adj[u_old]:
                v_new = old_to_new.get(v_old)
                if v_new is not None:
                    self.adj[u_new].append((v_new, cost, door_id))

        self._rebuild_spatial()

    def nearest_node(self, x: float, y: float, z: float, max_radius_cells: int = 3) -> int:
        cx, cy = self._cell(x), self._cell(y)
        best = -1
        best_d = 1e18
        for r in range(max_radius_cells + 1):
            for dx in range(-r, r + 1):
                for dy in range(-r, r + 1):
                    if r > 0 and abs(dx) < r and abs(dy) < r:
                        continue
                    for idx in self.spatial.get((cx + dx, cy + dy), ()):
                        nx, ny, nz = self.nodes[idx]
                        d = (nx - x) ** 2 + (ny - y) ** 2 + ((nz - z) * 4.5) ** 2
                        if d < best_d:
                            best_d = d
                            best = idx
            if best != -1 and best_d <= (320.0 ** 2):
                break
        if best != -1:
            return best
        # Fallback global scan
        return min(
            range(len(self.nodes)),
            key=lambda i: (self.nodes[i][0] - x) ** 2 + (self.nodes[i][1] - y) ** 2 + ((self.nodes[i][2] - z) * 4.5) ** 2,
        )

    def find_path(
        self,
        start: tuple[float, float, float],
        goal: tuple[float, float, float],
        impassable_doors: set[str] | None = None,
        closed_door_penalty_cm: float = 160.0,
        closed_unlocked_doors: set[str] | None = None,
        allow_partial: bool = True,
    ) -> list[tuple[float, float, float]]:
        """3D A* pathfinding respecting live locked/wedged doors and optional closed-door cost.

        When `allow_partial=True` and `goal` is unreachable due to locked doors (or sits inside
        a locked doorway OBB), falls back to the closest reachable node on the start side so
        agents walk cleanly up to locked doors to breach/open them instead of freezing in place.
        """
        s_idx = self.nearest_node(*start)
        g_idx = self.nearest_node(*goal)
        if s_idx == g_idx:
            return [self.nodes[g_idx]]

        gx, gy, gz = self.nodes[g_idx]
        sx, sy, sz = self.nodes[s_idx]
        best_u = s_idx
        best_d2 = (sx - goal[0]) ** 2 + (sy - goal[1]) ** 2 + ((sz - goal[2]) * 3.0) ** 2
        best_door_u = -1
        best_door_score = 1e18

        open_heap: list[tuple[float, int]] = [(0.0, s_idx)]
        g_score: dict[int, float] = {s_idx: 0.0}
        came_from: dict[int, int] = {}
        closed: set[int] = set()

        while open_heap:
            _f, u = heapq.heappop(open_heap)
            if u in closed:
                continue
            if u == g_idx:
                path: list[tuple[float, float, float]] = []
                cur = u
                while cur in came_from:
                    path.append(self.nodes[cur])
                    cur = came_from[cur]
                path.reverse()
                return path
            closed.add(u)
            ux, uy, uz = self.nodes[u]
            ud2 = (ux - goal[0]) ** 2 + (uy - goal[1]) ** 2 + ((uz - goal[2]) * 3.0) ** 2
            if ud2 < best_d2:
                best_d2 = ud2
                best_u = u
            gu = g_score[u]
            for v, cost, door_id in self.adj[u]:
                if v in closed:
                    continue
                if door_id and impassable_doors and door_id in impassable_doors:
                    vx, vy, vz = self.nodes[v]
                    rem_h = math.sqrt((vx - goal[0]) ** 2 + (vy - goal[1]) ** 2 + ((vz - goal[2]) * 3.0) ** 2)
                    dscore = gu + cost + rem_h
                    if dscore < best_door_score:
                        best_door_score = dscore
                        best_door_u = u
                    continue
                extra = closed_door_penalty_cm if (door_id and closed_unlocked_doors and door_id in closed_unlocked_doors) else 0.0
                ng = gu + cost + extra
                if ng < g_score.get(v, 1e18):
                    g_score[v] = ng
                    came_from[v] = u
                    vx, vy, vz = self.nodes[v]
                    h = math.sqrt((vx - gx) ** 2 + (vy - gy) ** 2 + (vz - gz) ** 2)
                    heapq.heappush(open_heap, (ng + h, v))

        if allow_partial:
            # Prefer walking up to the locked/wedged doorway leading toward goal (so breach reach works!)
            # rather than pressing against a solid brick wall closer to goal in Euclidean distance.
            target_u = best_door_u if best_door_u != -1 else best_u
            if target_u != s_idx:
                path = []
                cur = target_u
                while cur in came_from:
                    path.append(self.nodes[cur])
                    cur = came_from[cur]
                path.reverse()
                return path
        return []

    def path_length(self, path: list[tuple[float, float, float]], start: tuple[float, float, float]) -> float:
        if not path:
            return float("inf")
        tot = 0.0
        px, py, pz = start
        for x, y, z in path:
            tot += math.sqrt((x - px) ** 2 + (y - py) ** 2 + (z - pz) ** 2)
            px, py, pz = x, y, z
        return tot

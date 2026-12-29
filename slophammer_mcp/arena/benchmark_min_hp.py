"""Min-HP Consistent Ladder & Unified IRT/Rasch Benchmark Harness for Slophammer AI vs AI.

Evaluates Attacker Operative Lua playbooks across a stratified battery of real UE5 Defender
playbooks (codex-rook.lua, meridian-gen0.lua, apex-gen2.lua, plus optional holdout playbooks)
using Common Random Numbers (paired seeds).

Consistency Pass Criterion at HP tier H:
  - Draws (time_expired) score 0.0 (anti-stall-cheese)
  - Wilson lower confidence bound on strict winrate >= target_wr (default 0.50)
  - Worst-case per-defender winrate >= worst_floor (default 0.35, prevents farming 1 weak bot)
  - Logs exit_cheese_rate (extracted with >=2 living defenders & hp_end < 40)

Also fits a joint logistic IRT model:
  P(attacker a beats defender d at HP H) = sigmoid(theta_a - delta_d + gamma * (H - 220))
yielding BOTH Attacker Min-HP and Defender "HP-to-Break" ratings from the same matches!
"""
from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path
from typing import Any

from .geometry import MapGeometry
from .navgraph import NavGraph
from .world import UrbanEscapeSim


def wilson_lower(wins: int, n: int, z: float = 1.2816) -> float:
    """One-sided Wilson lower bound (z=1.2816 -> 90% one-sided / 80% two-sided; z=1.6449 -> 95% one-sided)."""
    if n <= 0:
        return 0.0
    p = wins / n
    denom = 1.0 + z * z / n
    center = p + z * z / (2.0 * n)
    margin = z * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n)
    return max(0.0, (center - margin) / denom)


def evaluate_at_hp(
    geom: MapGeometry,
    nav: NavGraph,
    attacker_lua: str,
    defenders: dict[str, str],
    hp: float,
    rounds_per_defender: int = 7,
    base_seed: int = 10000,
    z_wilson: float = 1.2816,
    worst_floor: float = 0.35,
    dmg_mult: float = 1.0,
) -> dict[str, Any]:
    """Run paired 7-round series against every defender in the battery at fixed MaxHP."""
    per_def: dict[str, dict[str, Any]] = {}
    total_wins = 0
    total_draws = 0
    total_rounds = 0
    exit_cheese = 0
    total_kills = 0
    total_dmg = 0.0
    total_exp = 0.0
    rows_irt: list[tuple[str, float, int]] = []

    for d_idx, (dname, dlua) in enumerate(sorted(defenders.items())):
        sim = UrbanEscapeSim(geom, nav, operative_max_hp=hp, operative_dmg_mult=dmg_mult, seed=base_seed + d_idx * 100)
        dw = dd = dk = 0
        ddmg = dexp = 0.0
        dcheese = 0
        reasons: dict[str, int] = {}
        for r in range(1, rounds_per_defender + 1):
            round_in_series = ((r - 1) % 7) + 1
            if round_in_series == 1 and r > 1:
                sim.reset_match()
            seed = base_seed + d_idx * 1000 + r * 37
            rep = sim.run_round(dlua, attacker_lua, round_num=round_in_series, seed=seed)
            won = 1 if rep["winner"] == "player" else 0
            draw = 1 if rep["winner"] == "draw" else 0
            dw += won
            dd += draw
            dk += rep["enemies_killed"]
            ddmg += rep["dmg_to_operative"]
            dexp += rep["exposed_wall_s"]
            rsn = rep["reason"]
            reasons[rsn] = reasons.get(rsn, 0) + 1
            if rsn == "extracted" and rep["enemies_alive"] >= 2 and rep["operative_hp_end"] < 40.0:
                dcheese += 1
            rows_irt.append((dname, hp, won))

        wr_d = dw / max(1, rounds_per_defender)
        per_def[dname] = {
            "rounds": rounds_per_defender,
            "wins": dw,
            "draws": dd,
            "strict_wr": round(wr_d, 4),
            "avg_kills": round(dk / max(1, rounds_per_defender), 2),
            "avg_dmg": round(ddmg / max(1, rounds_per_defender), 1),
            "avg_exp_s": round(dexp / max(1, rounds_per_defender), 2),
            "reasons": reasons,
        }
        total_wins += dw
        total_draws += dd
        total_rounds += rounds_per_defender
        exit_cheese += dcheese
        total_kills += dk
        total_dmg += ddmg
        total_exp += dexp

    strict_wr = total_wins / max(1, total_rounds)
    w_lo = wilson_lower(total_wins, total_rounds, z=z_wilson)
    worst_wr = min(v["strict_wr"] for v in per_def.values()) if per_def else 0.0
    exit_cheese_rate = exit_cheese / max(1, total_rounds)
    passed = (w_lo >= 0.50) and (worst_wr >= worst_floor) and (exit_cheese_rate <= 0.15)

    return {
        "hp": hp,
        "rounds": total_rounds,
        "wins": total_wins,
        "draws": total_draws,
        "strict_wr": round(strict_wr, 4),
        "wilson_lower": round(w_lo, 4),
        "worst_defender_wr": round(worst_wr, 4),
        "passed": passed,
        "draw_rate": round(total_draws / max(1, total_rounds), 4),
        "exit_cheese_rate": round(exit_cheese_rate, 4),
        "avg_kills": round(total_kills / max(1, total_rounds), 2),
        "avg_dmg": round(total_dmg / max(1, total_rounds), 1),
        "avg_exp_s": round(total_exp / max(1, total_rounds), 2),
        "per_defender": per_def,
        "irt_rows": rows_irt,
    }


def search_min_hp(
    geom: MapGeometry,
    nav: NavGraph,
    attacker_lua: str,
    defenders: dict[str, str],
    hp_min: int = 100,
    hp_max: int = 360,
    step: int = 20,
    coarse_rounds_per_def: int = 4,
    cert_rounds_per_def: int = 7,
    base_seed: int = 10000,
    z_wilson: float = 1.2816,
    worst_floor: float = 0.35,
) -> dict[str, Any]:
    """3-Phase Adaptive Search (Coarse Bracket -> Fine Step -> Certification) for Lowest Consistent HP."""
    grid = list(range(hp_min, hp_max + 1, step))
    evals: dict[int, dict[str, Any]] = {}

    # Phase 1: Binary search bracket on coarse rounds
    lo, hi = 0, len(grid) - 1
    best_pass_idx = None
    while lo <= hi:
        mid = (lo + hi) // 2
        hp = grid[mid]
        res = evaluate_at_hp(
            geom, nav, attacker_lua, defenders, hp=hp,
            rounds_per_defender=coarse_rounds_per_def, base_seed=base_seed,
            z_wilson=0.84, worst_floor=max(0.25, worst_floor - 0.10),
        )
        evals[hp] = res
        if res["strict_wr"] >= 0.55 and res["worst_defender_wr"] >= max(0.25, worst_floor - 0.10):
            best_pass_idx = mid
            hi = mid - 1
        else:
            lo = mid + 1

    # Phase 2 & 3: Certify candidate window & step upward if coarse underestimated Wilson LCB!
    start_idx = max(0, (best_pass_idx - 1) if best_pass_idx is not None else (len(grid) - 1))
    cert_evals: dict[int, dict[str, Any]] = {}
    certified_hp: int | None = None
    for idx in range(start_idx, len(grid)):
        hp = grid[idx]
        cres = evaluate_at_hp(
            geom, nav, attacker_lua, defenders, hp=hp,
            rounds_per_defender=cert_rounds_per_def, base_seed=base_seed + 50000,
            z_wilson=z_wilson, worst_floor=worst_floor,
        )
        cert_evals[hp] = cres
        if cres["passed"]:
            certified_hp = hp
            break

    # Use ONLY independent cert_evals (plus coarse only if cert empty) for clean IRT estimation
    all_rows = []
    for r in (cert_evals.values() if cert_evals else evals.values()):
        all_rows.extend(r["irt_rows"])

    return {
        "certified_min_hp": certified_hp,
        "coarse_evals": {k: {kk: vv for kk, vv in v.items() if kk != "irt_rows"} for k, v in sorted(evals.items())},
        "cert_evals": {k: {kk: vv for kk, vv in v.items() if kk != "irt_rows"} for k, v in sorted(cert_evals.items())},
        "irt_rows": all_rows,
    }


def fit_joint_irt(observations: list[tuple[str, str, float, int]], h0: float = 220.0) -> dict[str, Any]:
    """Fit joint logistic IRT model:
       logit P(attacker a beats defender d at HP H) = theta_a - delta_d + gamma * (H - h0) / 100.0
    Returns attacker ratings + implied H_50% AND defender HP-to-Break ratings!
    """
    attackers = sorted(set(o[0] for o in observations))
    defenders = sorted(set(o[1] for o in observations))
    if not attackers or not defenders or len(observations) < 10:
        return {}

    try:
        import numpy as np
        from scipy.optimize import minimize
    except ImportError:
        return {
            "error": "Install optional dependencies `pip install numpy scipy` for joint IRT ratings.",
            "n_rounds": len(observations),
        }

    a_idx = {a: i for i, a in enumerate(attackers)}
    d_idx = {d: i for i, d in enumerate(defenders)}
    na, nd = len(attackers), len(defenders)

    ai = np.array([a_idx[o[0]] for o in observations], dtype=int)
    di = np.array([d_idx[o[1]] for o in observations], dtype=int)
    hh = np.array([(o[2] - h0) / 100.0 for o in observations], dtype=float)
    yy = np.array([o[3] for o in observations], dtype=float)

    def nll(params: np.ndarray) -> float:
        theta = params[:na]
        # Identifiable (nd - 1) parameterization eliminates BFGS Hessian zero-mode!
        if nd > 1:
            d_free = params[na : na + nd - 1]
            delta = np.concatenate([d_free, [-np.sum(d_free)]])
        else:
            delta = np.zeros(1)
        gamma = math.exp(params[-1])
        logits = theta[ai] - delta[di] + gamma * hh
        loss = np.sum(np.logaddexp(0.0, logits) - yy * logits)
        reg = 0.08 * (np.sum(theta ** 2) + np.sum(delta ** 2)) + 0.05 * (params[-1] ** 2)
        return float(loss + reg)

    x0 = np.zeros(na + max(0, nd - 1) + 1)
    x0[-1] = math.log(1.5)
    res = minimize(nll, x0, method="BFGS")
    p = res.x
    theta = p[:na]
    if nd > 1:
        d_free = p[na : na + nd - 1]
        delta = np.concatenate([d_free, [-np.sum(d_free)]])
    else:
        delta = np.zeros(1)
    gamma = math.exp(p[-1])

    # Implied H_50% against average defender (delta = 0): theta_a + gamma*(H-h0)/100 = 0 => H = h0 - 100*theta_a/gamma
    att_out = {
        a: {
            "theta": round(float(theta[i]), 3),
            "implied_h50_hp": round(float(h0 - 100.0 * theta[i] / max(0.05, gamma)), 1),
        }
        for i, a in enumerate(attackers)
    }
    # Defender HP-to-Break vs average attacker (mean theta): delta_d - mean(theta) = gamma*(H-h0)/100
    mean_th = float(np.mean(theta))
    def_out = {
        d: {
            "delta": round(float(delta[i]), 3),
            "hp_to_break_vs_avg_attacker": round(float(h0 + 100.0 * (delta[i] - mean_th) / max(0.05, gamma)), 1),
        }
        for i, d in enumerate(defenders)
    }
    return {
        "h0": h0,
        "gamma_per_100hp": round(float(gamma), 3),
        "n_rounds": len(observations),
        "attackers": att_out,
        "defenders": def_out,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Slophammer AI vs AI Min-HP Consistent Benchmark")
    parser.add_argument("--attackers-dir", default="Scripts/ArenaSim/playbooks_attacker")
    parser.add_argument("--defenders-dir", default="Web/playbooks")
    parser.add_argument("--hp-grid", default="140,180,220,260,300", help="Comma-separated HPs for sweep mode")
    parser.add_argument("--rounds-per-def", type=int, default=7)
    parser.add_argument("--mode", choices=("sweep", "search"), default="sweep")
    parser.add_argument("--out-json", default="")
    args = parser.parse_args()

    t0 = time.perf_counter()
    geom = MapGeometry()
    nav = NavGraph(geom)
    defenders = {p.stem: p.read_text(encoding="utf-8-sig") for p in sorted(Path(args.defenders_dir).glob("*.lua"))}
    attackers = {p.stem: p.read_text(encoding="utf-8-sig") for p in sorted(Path(args.attackers_dir).glob("*.lua"))}

    all_obs: list[tuple[str, str, float, int]] = []
    results: dict[str, Any] = {}

    if args.mode == "sweep":
        hps = [int(x.strip()) for x in args.hp_grid.split(",") if x.strip()]
        for aname, alua in attackers.items():
            results[aname] = {}
            print(f"\n=== ATTACKER: {aname} ===")
            for hp in hps:
                r = evaluate_at_hp(geom, nav, alua, defenders, hp=hp, rounds_per_defender=args.rounds_per_def)
                for dname, h, w in r["irt_rows"]:
                    all_obs.append((aname, dname, h, w))
                results[aname][hp] = {k: v for k, v in r.items() if k != "irt_rows"}
                tag = "PASS" if r["passed"] else "fail"
                per_str = " ".join(f"{dn[:4]}={int(100*dv['strict_wr'])}%" for dn, dv in r["per_defender"].items())
                print(
                    f"  HP={hp:3d} [{tag}] | WR={100*r['strict_wr']:5.1f}% (W90>={100*r['wilson_lower']:4.1f}% minDef={100*r['worst_defender_wr']:4.1f}%) "
                    f"| D={100*r['draw_rate']:4.1f}% K={r['avg_kills']:.2f} dmg={r['avg_dmg']:5.1f} exp={r['avg_exp_s']:4.1f}s | {per_str}"
                )
    else:
        for aname, alua in attackers.items():
            print(f"\n=== MIN-HP SEARCH: {aname} ===")
            sr = search_min_hp(geom, nav, alua, defenders, cert_rounds_per_def=args.rounds_per_def)
            for dname, h, w in sr["irt_rows"]:
                all_obs.append((aname, dname, h, w))
            results[aname] = {k: v for k, v in sr.items() if k != "irt_rows"}
            print(f"  Certified Min-HP = {sr['certified_min_hp']}")

    irt = fit_joint_irt(all_obs)
    print("\n=== UNIFIED IRT / RASCH RATINGS (Attacker Min-HP & Defender HP-to-Break) ===")
    print(json.dumps(irt, indent=2))
    print(f"\nTotal benchmark time: {time.perf_counter() - t0:.2f} s ({len(all_obs)} full 3D rounds)")

    if args.out_json:
        Path(args.out_json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out_json).write_text(json.dumps({"results": results, "irt": irt}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()

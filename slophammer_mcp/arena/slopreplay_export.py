"""Export Slophammer ArenaSim matches directly to native UE5 .slopreplay (SLPR v1) archives.

Byte-for-byte compatible with UGuerrillaReplaySubsystem::DeserializeArchiveFromBytes
(Source/Polarity/Variant_Shooter/Guerrilla/GuerrillaReplaySubsystem.cpp) so any AI vs AI
match simulated in Python can be loaded directly via 'Load .slopreplay' inside the live
UE5 WebGPU Replay Studio on slophammergame.com (full 3D graphics, animations, X-Ray,
POV/3P/Freecam/TopDown, video export, and AI Highlight Director MCP).
"""
from __future__ import annotations

import json
import math
import struct
from pathlib import Path
from typing import Any

ARCHIVE_MAGIC = 0x52504C53  # "SLPR"
ARCHIVE_VERSION = 1

# GuerrillaReplayFlags bitmask (GuerrillaReplayTypes.h)
FLAG_ALIVE = 1 << 0
FLAG_CROUCHED = 1 << 1
FLAG_SPRINTING = 1 << 2
FLAG_AIMING_ADS = 1 << 3
FLAG_FIRING = 1 << 4
FLAG_RELOADING = 1 << 5
FLAG_FLASHED = 1 << 6
FLAG_IS_KING = 1 << 7
FLAG_IS_PLAYER = 1 << 8
FLAG_TUCKED = 1 << 9
FLAG_DEAD = 1 << 10

# EGuerrillaReplayEventKind (GuerrillaReplayTypes.h)
EV_SHOT = 0
EV_HIT = 1
EV_KILL = 2
EV_GRENADE_THROW = 3
EV_GRENADE_BOUNCE = 4
EV_GRENADE_DETONATE = 5
EV_SMOKE_DEPLOY = 6
EV_FLASH_BLIND = 7
EV_DOOR_STATE = 8
EV_COMMANDER_THOUGHT = 9
EV_COMMANDER_ORDER = 10
EV_ROUND_MARKER = 11

GRENADE_KIND_ID = {"frag": 0, "flash": 1, "smoke": 2, "decoy": 3}


def _pack_fstring(s: str) -> bytes:
    """Serialize Unreal FString matching FArchive::operator<<(FString&)."""
    if not s:
        return struct.pack("<i", 0)
    try:
        raw = s.encode("ascii")
        return struct.pack("<i", len(raw) + 1) + raw + b"\x00"
    except UnicodeEncodeError:
        raw16 = s.encode("utf-16-le")
        num_chars = (len(raw16) // 2) + 1
        return struct.pack("<i", -num_chars) + raw16 + b"\x00\x00"


def _pack_bool(val: bool) -> bytes:
    """Unreal FArchive serializes bool as 4-byte uint32 (UBOOL)."""
    return struct.pack("<I", 1 if val else 0)


def _pack_fvector(x: float, y: float, z: float) -> bytes:
    """Unreal Engine 5 LWC FVector serializes as 3x float64."""
    return struct.pack("<3d", float(x), float(y), float(z))


def _quant_angle(deg: float) -> int:
    norm = float(deg) % 360.0
    if norm < 0.0:
        norm += 360.0
    return max(0, min(65535, int(round((norm / 360.0) * 65535.0))))


def _clamp_u8(v: float) -> int:
    return max(0, min(255, int(round(v))))


def _clamp_i16(v: float) -> int:
    return max(-32768, min(32767, int(round(v))))


def _pack_actor_frame(
    t: float,
    slot: int,
    w_idx: int,
    hp: float,
    arm: float,
    x: float,
    y: float,
    z: float,
    yaw: float,
    pitch: float,
    vx: float,
    vy: float,
    vz: float,
    flags: int,
) -> bytes:
    return struct.pack(
        "<fBBBBfffHHhhhH",
        float(t),
        slot & 0xFF,
        w_idx & 0xFF,
        _clamp_u8(hp),
        _clamp_u8(arm),
        float(x),
        float(y),
        float(z),
        _quant_angle(yaw),
        _quant_angle(pitch),
        _clamp_i16(vx),
        _clamp_i16(vy),
        _clamp_i16(vz),
        flags & 0xFFFF,
    )


def _pack_proj_frame(
    t: float,
    gid: int,
    thrower_slot: int,
    gkind: int,
    x: float,
    y: float,
    z: float,
    aux: float = 0.0,
) -> bytes:
    return struct.pack(
        "<fHBBffff",
        float(t),
        gid & 0xFFFF,
        thrower_slot & 0xFF,
        gkind & 0xFF,
        float(x),
        float(y),
        float(z),
        float(aux),
    )


def build_slopreplay_bytes(
    rounds_reports: list[dict[str, Any]],
    agent_callsign: str = "ArenaSim_AI_vs_AI",
    map_name: str = "L_UrbanEscape_Quarter",
    mode_name: str = "urban_escape",
    reel_override: dict[str, Any] | None = None,
) -> bytes:
    """Pack recorded ArenaSim round reports (with report['replay']) into native .slopreplay bytes."""
    weapon_palette: list[str] = ["x13"]
    w_index: dict[str, int] = {"x13": 0}

    def get_w_idx(slug: str) -> int:
        s = str(slug or "x13").lower()
        if s not in w_index:
            w_index[s] = len(weapon_palette)
            weapon_palette.append(s)
        return w_index[s]

    # Pre-scan weapons so palette is complete before header write
    for rep in rounds_reports:
        rp = rep.get("replay") or {}
        for fr in rp.get("frames", []):
            get_w_idx(fr.get("op", {}).get("w", "x13"))
            for b in fr.get("bots", []):
                get_w_idx(b.get("w", "x13"))

    buf = bytearray()
    buf += struct.pack("<IH", ARCHIVE_MAGIC, ARCHIVE_VERSION)
    buf += _pack_fstring(map_name)
    buf += _pack_fstring(mode_name)
    buf += _pack_fstring(agent_callsign)

    buf += struct.pack("<i", len(weapon_palette))
    for w in weapon_palette:
        buf += _pack_fstring(w)

    valid_rounds = [r for r in rounds_reports if r.get("replay") and r["replay"].get("frames")]
    buf += struct.pack("<i", len(valid_rounds))

    for idx, rep in enumerate(valid_rounds, start=1):
        rp = rep["replay"]
        meta = rp.get("meta") or {}
        frames = rp.get("frames") or []
        rnum = int(meta.get("round", idx))
        winner = str(meta.get("winner", rep.get("winner", "draw")))
        reason = str(meta.get("reason", rep.get("reason", "unknown")))
        linger_s = 1.8 if frames else 0.0
        dur = (float(frames[-1]["t"]) + linger_s) if frames else 0.0

        buf += struct.pack("<i", rnum)
        buf += _pack_fstring(reason)
        buf += _pack_bool(winner == "player")
        buf += _pack_bool(winner == "draw")
        buf += struct.pack("<i", int(meta.get("score_att", 0)))
        buf += struct.pack("<i", int(meta.get("score_def", 0)))
        buf += struct.pack("<f", dur)

        # Actors roster: slot 0 = player (AI Operative), slots 1..6 = bots
        f0 = frames[0]
        op0 = f0["op"]
        bots0 = f0.get("bots", [])
        actors = [
            (0, True, False, "player", "operative", str(op0.get("w", "x13")))
        ]
        bot_id_to_slot: dict[str, int] = {}
        for bi, b in enumerate(bots0):
            sl = bi + 1
            bid = str(b.get("id", f"bot_{bi}"))
            bot_id_to_slot[bid] = sl
            actors.append((sl, False, bool(b.get("king", False)), bid, str(b.get("role", "escort")), str(b.get("w", "x13"))))

        buf += struct.pack("<i", len(actors))
        for sl, is_pl, is_kg, aid, role, wep in actors:
            buf += struct.pack("<B", sl)
            buf += _pack_bool(is_pl)
            buf += _pack_bool(is_kg)
            buf += _pack_fstring(aid)
            buf += _pack_fstring(role)
            buf += _pack_fstring(wep)

        # ActorFrames (interpolate velocities from adjacent frames; 10 Hz native frames play smoothly at 60 FPS via UE lerp!)
        actor_frames_bytes = bytearray()
        num_actor_frames = 0
        proj_frames_bytes = bytearray()
        num_proj_frames = 0
        prev_pos: dict[int, tuple[float, float, float, float]] = {}

        def _is_forward_sprint(vx_: float, vy_: float, yaw_deg_: float, speed_thresh: float) -> bool:
            spd_ = math.hypot(vx_, vy_)
            if spd_ <= speed_thresh:
                return False
            rad_ = math.radians(yaw_deg_)
            fwd_dot_ = (vx_ / spd_) * math.cos(rad_) + (vy_ / spd_) * math.sin(rad_)
            return fwd_dot_ >= 0.75

        # Pre-scan shot timestamps for Slot 0 so FLAG_SPRINTING is NEVER emitted around shooting!
        op_shot_times: list[float] = []
        for fr_s in frames:
            ft_s = float(fr_s["t"])
            if fr_s.get("op", {}).get("shoot") or any(tr.get("by") == "op" for tr in fr_s.get("tracers", [])):
                op_shot_times.append(ft_s)

        def _near_op_shot(t_: float) -> bool:
            for st_ in op_shot_times:
                if (t_ - 0.30) <= st_ <= (t_ + 0.15):
                    return True
                if st_ > (t_ + 0.15):
                    break
            return False

        # Append +1.8s post-round linger frames (18 frames at 10 Hz) so death ragdolls fall and settle visibly!
        padded_frames = list(frames)
        if frames:
            last_fr = frames[-1]
            last_t = float(last_fr["t"])
            for step_i in range(1, 19):
                hold_op = dict(last_fr["op"])
                hold_op["shoot"] = False
                hold_op["sprint"] = False
                hold_op["reload"] = False
                hold_bots = []
                for b_item in last_fr.get("bots", []):
                    hb = dict(b_item)
                    hb["shoot"] = False
                    hold_bots.append(hb)
                padded_frames.append({
                    "t": round(last_t + step_i * 0.10, 2),
                    "op": hold_op,
                    "bots": hold_bots,
                    "grens": [],
                    "tracers": [],
                })

        for fr in padded_frames:
            t = float(fr["t"])
            # Slot 0: Operative (UE5 capsule center Z: floor + 60 cm crouched vs floor + 90 cm standing)
            # Compute vz strictly from floor_z (NEVER capsule half-height delta!) and clamp ground ramp vz
            # below UE5's 190 cm/s MOVE_Falling threshold so crouch/ramps never trigger fake jump animations!
            op = fr["op"]
            op_alive = bool(op.get("alive", True)) and float(op.get("hp", 0)) > 0.0
            op_crouch = op_alive and bool(op.get("crouch"))
            op_reload = op_alive and bool(op.get("reload", False))
            op_fz = float(op["z"])
            ox, oy, oz = float(op["x"]), float(op["y"]), op_fz + (60.0 if op_crouch else 90.0)
            vx = vy = vz = 0.0
            if 0 in prev_pos:
                pt, px, py, pfz = prev_pos[0]
                dt = max(0.01, t - pt)
                vx, vy = (ox - px) / dt, (oy - py) / dt
                raw_vz = (op_fz - pfz) / dt
                vz = max(-55.0, min(55.0, raw_vz))
            prev_pos[0] = (t, ox, oy, op_fz)
            fl = FLAG_IS_PLAYER | (FLAG_ALIVE if op_alive else FLAG_DEAD)
            if op_crouch:
                fl |= FLAG_CROUCHED
            op_explicit_sprint = op.get("sprint")
            want_op_sprint = (
                bool(op_explicit_sprint)
                if op_explicit_sprint is not None
                else _is_forward_sprint(vx, vy, float(op.get("yaw", 0.0)), 615.0)
            )
            if (
                op_alive
                and want_op_sprint
                and not op_crouch
                and not op_reload
                and not op.get("ads")
                and not op.get("shoot")
                and not _near_op_shot(t)
                and _is_forward_sprint(vx, vy, float(op.get("yaw", 0.0)), 490.0)
            ):
                fl |= FLAG_SPRINTING
            if op_alive and op.get("ads"):
                fl |= FLAG_AIMING_ADS
            if op_alive and op.get("shoot"):
                fl |= FLAG_FIRING
            if op_reload:
                fl |= FLAG_RELOADING
            if op_alive and float(op.get("blind", 0.0)) > 0.15:
                fl |= FLAG_FLASHED
            actor_frames_bytes += _pack_actor_frame(
                t, 0, get_w_idx(op.get("w", "x13")),
                float(op.get("hp", 0)) if op_alive else 0.0, float(op.get("arm", 0)),
                ox, oy, oz, float(op.get("yaw", 0.0)), float(op.get("pitch", 0.0)),
                vx if op_alive else 0.0, vy if op_alive else 0.0, vz if op_alive else 0.0, fl,
            )
            num_actor_frames += 1

            # Slots 1..6: Defenders
            for bi, b in enumerate(fr.get("bots", [])):
                sl = bi + 1
                b_alive = bool(b.get("alive", True)) and float(b.get("hp", 0)) > 0.0
                b_crouch = b_alive and bool(b.get("crouch"))
                b_fz = float(b["z"])
                bx, by, bz = float(b["x"]), float(b["y"]), b_fz + (60.0 if b_crouch else 90.0)
                bvx = bvy = bvz = 0.0
                if sl in prev_pos:
                    pt, px, py, pfz = prev_pos[sl]
                    dt = max(0.01, t - pt)
                    bvx, bvy = (bx - px) / dt, (by - py) / dt
                    raw_bvz = (b_fz - pfz) / dt
                    bvz = max(-55.0, min(55.0, raw_bvz))
                prev_pos[sl] = (t, bx, by, b_fz)
                bfl = FLAG_ALIVE if b_alive else FLAG_DEAD
                if b.get("king"):
                    bfl |= FLAG_IS_KING
                if b_crouch:
                    bfl |= FLAG_CROUCHED
                if b_alive and not b_crouch and not b.get("shoot") and _is_forward_sprint(bvx, bvy, float(b.get("yaw", 0.0)), 490.0):
                    bfl |= FLAG_SPRINTING
                if b_alive and b.get("shoot"):
                    bfl |= FLAG_FIRING
                if b_alive and float(b.get("blind", 0.0)) > 0.15:
                    bfl |= FLAG_FLASHED
                actor_frames_bytes += _pack_actor_frame(
                    t, sl, get_w_idx(b.get("w", "x13")),
                    float(b.get("hp", 0)) if b_alive else 0.0, float(b.get("arm", 0)),
                    bx, by, bz, float(b.get("yaw", 0.0)), float(b.get("pitch", 0.0)),
                    bvx if b_alive else 0.0, bvy if b_alive else 0.0, bvz if b_alive else 0.0, bfl,
                )
                num_actor_frames += 1

            # Flying grenades (persistent monotonic gid, real thrower_slot, real speed!)
            for gi, g in enumerate(fr.get("grens", [])):
                gk = GRENADE_KIND_ID.get(str(g[0]).lower(), 4)
                gid = int(g[4]) if len(g) >= 5 else (gi + 1)
                t_raw = str(g[5]) if len(g) >= 6 else ""
                if t_raw == "operative":
                    t_slot = 0
                elif t_raw:
                    t_slot = bot_id_to_slot.get(t_raw, 255)
                else:
                    t_slot = 255
                g_spd = float(g[6]) if len(g) >= 7 else 0.0
                proj_frames_bytes += _pack_proj_frame(t, gid, t_slot, gk, float(g[1]), float(g[2]), float(g[3]), g_spd)
                num_proj_frames += 1

        buf += struct.pack("<i", num_actor_frames)
        buf += actor_frames_bytes
        buf += struct.pack("<i", num_proj_frames)
        buf += proj_frames_bytes

        # Discrete Events (Doors + Shots from tracers + Kills + Grenades + Smokes + Flash + Commander)
        evs: list[tuple[float, int, int, int, tuple[float, float, float], tuple[float, float, float], float, int, int, str, str]] = []
        # Emit t=0 initial snapshot of all tactical doors + all state transitions!
        prev_doors: dict[str, str] = {}
        init_door_ids = (frames[0].get("all_door_ids") or []) if frames else []
        if frames and init_door_ids:
            d0 = frames[0].get("doors") or {}
            for did in sorted(init_door_ids):
                st0 = d0.get(did, "open")
                ue_st0 = "closed" if st0 == "breach_armed" else st0
                evs.append((0.0, EV_DOOR_STATE, 255, 255, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), 0.0, 0, 0, str(did), str(ue_st0)))
                prev_doors[did] = st0
        for fr in frames:
            t = float(fr["t"])
            cur_doors: dict[str, str] = fr.get("doors") or {}
            all_dids = set(prev_doors.keys()) | set(cur_doors.keys())
            for did in sorted(all_dids):
                new_st = cur_doors.get(did, "open")
                old_st = prev_doors.get(did, "open")
                if new_st != old_st:
                    ue_st = "closed" if new_st == "breach_armed" else new_st
                    evs.append((t, EV_DOOR_STATE, 255, 255, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), 0.0, 0, 0, str(did), str(ue_st)))
            prev_doors = {did: cur_doors.get(did, "open") for did in all_dids}
            for tr in fr.get("tracers", []):
                by_op = tr.get("by") == "op"
                if by_op:
                    sub = 0
                else:
                    sub = bot_id_to_slot.get(str(tr.get("bot_id", "")), 1)
                fl = (1 if tr.get("hs") else 0) | (4 if by_op else 0)
                wlbl = str(tr.get("weapon") or "shot")
                evs.append((
                    t, EV_SHOT, sub, 255,
                    (float(tr.get("x1", 0)), float(tr.get("y1", 0)), float(tr.get("z1", 500))),
                    (float(tr.get("x2", 0)), float(tr.get("y2", 0)), float(tr.get("z2", 500))),
                    0.0, fl, 0, wlbl, "",
                ))
        for ev in rp.get("events", []):
            et = float(ev.get("t", 0.0))
            kind = str(ev.get("type", ""))
            if kind == "enemy_killed":
                tslot = bot_id_to_slot.get(str(ev.get("bot_id", "")), 255)
                cause_lbl = str(ev.get("weapon") or ev.get("cause") or ev.get("role") or "")
                vx_k = float(ev.get("x", 0.0))
                vy_k = float(ev.get("y", 0.0))
                vz_k = float(ev.get("z", 0.0))
                evs.append((et, EV_KILL, 0, tslot, (0.0, 0.0, 0.0), (vx_k, vy_k, vz_k), 0.0, 6, 0, cause_lbl, str(ev.get("zone_id", ""))))
            elif kind == "player_killed":
                kid = str(ev.get("killer_id", ""))
                kslot = 0 if kid == "player" else bot_id_to_slot.get(kid, 255)
                cause_lbl = str(ev.get("weapon") or "gun")
                efl_k = 2 | (1 if ev.get("hs") else 0) | (4 if kslot == 0 else 0)
                evs.append((
                    et, EV_KILL, kslot, 0,
                    (float(ev.get("kx", 0.0)), float(ev.get("ky", 0.0)), float(ev.get("kz", 0.0))),
                    (float(ev.get("x", 0.0)), float(ev.get("y", 0.0)), float(ev.get("z", 0.0))),
                    0.0, efl_k, 0, cause_lbl, "",
                ))
            elif kind == "grenade_throw":
                by_pl = bool(ev.get("by_player", False))
                sub = 0 if by_pl else bot_id_to_slot.get(str(ev.get("thrower_id", "")), 255)
                glabel = str(ev.get("grenade_type", "frag")).lower()
                gid_ev = int(ev.get("gid", 0)) or GRENADE_KIND_ID.get(glabel, 0)
                evs.append((
                    et, EV_GRENADE_THROW, sub, 255,
                    (float(ev.get("x", 0)), float(ev.get("y", 0)), float(ev.get("z", 0))),
                    (float(ev.get("tx", 0)), float(ev.get("ty", 0)), float(ev.get("tz", 0))),
                    0.0, 4 if by_pl else 0, gid_ev, glabel, "",
                ))
            elif kind == "grenade_detonate":
                by_pl = bool(ev.get("by_player", False))
                sub = 0 if by_pl else bot_id_to_slot.get(str(ev.get("thrower_id", "")), 255)
                glabel = str(ev.get("grenade_type", "frag")).lower()
                gid_ev = int(ev.get("gid", 0)) or GRENADE_KIND_ID.get(glabel, 0)
                evs.append((
                    et, EV_GRENADE_DETONATE, sub, 255,
                    (float(ev.get("x", 0)), float(ev.get("y", 0)), float(ev.get("z", 0))),
                    (0, 0, 0), 0.0, 4 if by_pl else 0, gid_ev, glabel, str(ev.get("zone_id", "")),
                ))
            elif kind == "bot_flashed":
                tslot = bot_id_to_slot.get(str(ev.get("bot_id", "")), 255)
                by_pl = bool(ev.get("by_player", ev.get("source") == "player"))
                sub = 0 if by_pl else bot_id_to_slot.get(str(ev.get("thrower_id", "")), 255)
                evs.append((
                    et, EV_FLASH_BLIND, sub, tslot,
                    (float(ev.get("x", 0)), float(ev.get("y", 0)), float(ev.get("z", 0))),
                    (float(ev.get("vx", 0)), float(ev.get("vy", 0)), float(ev.get("vz", 0))),
                    float(ev.get("blind_s", 0.0)), 4 if by_pl else 0, 0, "flash", str(ev.get("zone_id", "")),
                ))
            elif kind == "player_flashed":
                by_pl = bool(ev.get("by_player", False))
                sub = 0 if by_pl else bot_id_to_slot.get(str(ev.get("thrower_id", "")), 255)
                evs.append((
                    et, EV_FLASH_BLIND, sub, 0,
                    (float(ev.get("x", 0)), float(ev.get("y", 0)), float(ev.get("z", 0))),
                    (float(ev.get("vx", 0)), float(ev.get("vy", 0)), float(ev.get("vz", 0))),
                    float(ev.get("blind_s", 0.0)), 4 if by_pl else 0, 0, "flash", str(ev.get("zone_id", "")),
                ))
            elif kind == "smoke_deployed":
                evs.append((et, EV_SMOKE_DEPLOY, 0 if ev.get("by_player") else 1, 255, (float(ev.get("x", 0)), float(ev.get("y", 0)), float(ev.get("z", 0))), (0, 0, 0), 460.0, 0, 0, "smoke", str(ev.get("zone_id", ""))))
            elif kind == "commander_down":
                evs.append((et, EV_ROUND_MARKER, 0, 1, (0, 0, 0), (0, 0, 0), 0.0, 6, 0, "commander_down", str(ev.get("active_exit_id", ""))))

        # Compact tactical HUD state snapshots (round clock, phase, terminals, plant/extract/defuse, ammo, grenades)
        last_hud_sig = ""
        last_hud_t = -99.0
        for fr in frames:
            t_h = float(fr["t"])
            op_h = fr.get("op") or {}
            terms_h = fr.get("terms") or {}
            tm_parts = []
            for tid_h in sorted(terms_h.keys()):
                tv = terms_h[tid_h]
                t_st = str(tv[0]) if isinstance(tv, (list, tuple)) and len(tv) > 0 else "idle"
                t_rem = float(tv[1]) if isinstance(tv, (list, tuple)) and len(tv) > 1 else 0.0
                tm_parts.append(f"{tid_h}:{t_st}:{t_rem:.1f}")
            tm_str = ",".join(tm_parts)
            am_h = int(op_h.get("ammo", -1))
            rs_h = int(op_h.get("res", -1))
            mg_h = int(op_h.get("mag", -1))
            fg_h = int(op_h.get("fg", -1))
            fl_h = int(op_h.get("fl", -1))
            sm_h = int(op_h.get("sm", -1))
            c2_h = int(op_h.get("c2", -1))
            pl_h = float(op_h.get("plant_p", 0.0))
            pt_h = str(op_h.get("plant_tid", "") or "")
            ex_h = float(op_h.get("ext_p", 0.0))
            ee_h = str(fr.get("ext_id", "") or "")
            df_h = float(fr.get("defuse_p", 0.0))
            ph_h = str(fr.get("phase", "combat") or "combat")
            tp_h = 1 if fr.get("tp") else 0
            rt_h = float(fr.get("rt", max(0.0, 150.0 - t_h)))
            # Change-detect on non-clock fields OR every 0.5s for smooth clock/progress bars
            core_sig = f"{ph_h}|{tp_h}|{am_h}|{rs_h}|{mg_h}|{fg_h}|{fl_h}|{sm_h}|{c2_h}|{pl_h:.2f}|{pt_h}|{ex_h:.2f}|{ee_h}|{df_h:.2f}|{tm_str}"
            if core_sig != last_hud_sig or (t_h - last_hud_t) >= 0.50:
                last_hud_sig = core_sig
                last_hud_t = t_h
                detail_str = (
                    f"rt={rt_h:.1f};tp={tp_h};ph={ph_h};am={am_h};rs={rs_h};mg={mg_h};"
                    f"fg={fg_h};fl={fl_h};sm={sm_h};c2={c2_h};"
                    f"pl={pl_h:.2f};pt={pt_h};ex={ex_h:.2f};ee={ee_h};df={df_h:.2f};tm={tm_str}"
                )
                evs.append((t_h, EV_ROUND_MARKER, 0, 255, (0, 0, 0), (0, 0, 0), rt_h, 0, 0, "hud_state", detail_str))

        evs.sort(key=lambda x: x[0])
        buf += struct.pack("<i", len(evs))
        for et, ek, sub, tgt, org, tpos, val, efl, aux, lbl, det in evs:
            buf += struct.pack("<fBBB", et, ek, sub, tgt)
            buf += _pack_fvector(*org)
            buf += _pack_fvector(*tpos)
            buf += struct.pack("<fBH", val, efl, aux)
            buf += _pack_fstring(lbl)
            buf += _pack_fstring(det)

    # Optional Highlight Reel JSON footer (empty clips => starts in clean Full-Match mode!)
    reel_json = json.dumps(reel_override or {"title": agent_callsign, "author": agent_callsign, "summary": "AI vs AI Full Match Replay", "clips": []}, ensure_ascii=True)
    buf += _pack_fstring(reel_json)
    return bytes(buf)


def export_slopreplay(
    rounds_reports: list[dict[str, Any]],
    out_path: str | Path,
    agent_callsign: str = "ArenaSim_AI_vs_AI",
) -> Path:
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = build_slopreplay_bytes(rounds_reports, agent_callsign=agent_callsign)
    p.write_bytes(data)
    return p

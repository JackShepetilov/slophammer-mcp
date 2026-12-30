"""Single source of truth for UE5 Urban Escape combat, economy, and ctrl_v1 parameters.

All combat constants match our audit of:
  - Source/Polarity/AI/Coordination/AICombatCoordinator.cpp (lines 3259-3585)
  - Source/Polarity/AI/Components/AIAccuracyComponent.cpp (lines 146-153)
  - Source/Polarity/Variant_Shooter/ShooterCharacter.cpp (lines 2842-2919)
  - Source/Polarity/Variant_Shooter/Weapons/ShooterWeapon.cpp (lines 2518-2620)
  - Source/Polarity/Variant_Shooter/Guerrilla/GuerrillaProgression.cpp
  - Source/Polarity/Variant_Shooter/Guerrilla/GuerrillaMatchSubsystem.cpp
  - C:/SlophammerArena/AGENT_BRIEF.md & MAP_BRIEF.md
"""
from __future__ import annotations
from dataclasses import dataclass

# ---------------------------------------------------------------------------
# 1. Symmetric 10-Weapon CS2 Arsenal
# Note: X18 uses real C++ ShooterWeapon.cpp:2586 values (dmg=22, pen=0.72),
# flagged explicitly alongside brief values so discrepancies are transparent.
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class WeaponSpec:
    id: str
    category: str          # "pistol" | "smg" | "rifle"
    price: int
    damage: float
    armor_pen: float
    range_mod: float       # falloff per 1270 cm (500 in)
    player_hs_mult: float
    ai_hs_helmet: float
    ai_hs_no_helmet: float
    ai_cap_head_helmet: float
    ai_cap_head_no_helmet: float
    mag_size: int
    refire_s: float
    reload_s: float
    weapon_length_cm: float
    walk_speed_scale: float
    ads_speed_scale: float
    base_spread_deg: float
    suppressed_default: bool = False


WEAPONS: dict[str, WeaponSpec] = {
    "x13": WeaponSpec("x13", "pistol", 0, 28.0, 0.62, 0.91, 3.20, 1.25, 1.50, 55.0, 70.0, 13, 0.170, 1.75, 42.0, 1.00, 1.00, 0.75),
    "x18": WeaponSpec("x18", "pistol", 650, 22.0, 0.72, 0.78, 3.00, 1.25, 1.50, 55.0, 70.0, 19, 0.075, 1.85, 42.0, 1.00, 1.00, 1.25),
    "dgl50": WeaponSpec("dgl50", "pistol", 650, 39.0, 0.76, 0.91, 2.80, 1.25, 1.50, 55.0, 70.0, 7, 0.300, 2.05, 42.0, 0.98, 0.98, 0.65),
    "rc425": WeaponSpec("rc425", "pistol", 700, 42.0, 0.62, 0.94, 3.90, 1.25, 1.50, 55.0, 70.0, 6, 0.450, 2.30, 42.0, 0.98, 0.98, 0.55),
    "mps5": WeaponSpec("mps5", "smg", 1250, 26.0, 0.62, 0.86, 3.85, 1.25, 1.50, 55.0, 70.0, 30, 0.080, 2.15, 62.0, 0.97, 0.97, 1.00),
    "strikerv": WeaponSpec("strikerv", "smg", 1550, 26.0, 0.58, 0.80, 3.60, 1.25, 1.50, 55.0, 70.0, 25, 0.090, 2.10, 62.0, 0.97, 0.97, 0.95, True),
    "pdw90": WeaponSpec("pdw90", "smg", 2050, 25.0, 0.72, 0.86, 3.60, 1.25, 1.50, 55.0, 70.0, 50, 0.070, 2.45, 62.0, 0.96, 0.96, 1.05),
    "aksu": WeaponSpec("aksu", "rifle", 1950, 29.0, 0.74, 0.89, 3.80, 1.45, 1.70, 60.0, 75.0, 30, 0.092, 2.35, 72.0, 0.92, 0.92, 0.85),
    "urgi": WeaponSpec("urgi", "rifle", 2350, 33.0, 0.72, 0.97, 3.85, 1.60, 1.85, 65.0, 75.0, 30, 0.090, 2.30, 82.0, 0.91, 0.91, 0.72),
    "spear": WeaponSpec("spear", "rifle", 2800, 39.0, 0.84, 0.98, 3.55, 1.85, 2.05, 70.0, 80.0, 20, 0.108, 2.45, 88.0, 0.89, 0.89, 0.68),
}

WEAPON_ALIASES: dict[str, str] = {
    "ag14w": "aksu",
    "akx203": "aksu",
    "val": "urgi",
    "mx16a4": "urgi",
    "sigmcx": "spear",
}

def normalize_weapon_id(wid: str) -> str:
    w = (wid or "x13").strip().lower()
    w = WEAPON_ALIASES.get(w, w)
    return w if w in WEAPONS else "x13"


# ---------------------------------------------------------------------------
# 2. Exposure Budget & Bot Combat Constants (Standard Preset)
# ---------------------------------------------------------------------------
EXPOSURE = {
    "reaction_s": 0.32,
    "hold_reaction_s": 0.10,
    "hold_half_angle_deg": 15.0,
    "hold_alert_window_s": 5.0,
    "alert_reaction_scale": 0.70,
    "turn_reaction_max_s": 0.30,
    "aimed_share": 0.62,
    "hit_chance_still": 0.70,
    "hit_chance_moving": 0.46,
    "stress_gain_scale": 0.85,
    "max_aimed_shooters": 2,
    "point_blank_cm": 550.0,
    "base_dps_min": 26.0,
    "base_dps_max": 82.0,
    "effective_max_rate_dps": 160.0,
    "dynamic_cap_min": 48.0,
    "dynamic_cap_max": 85.0,
    "dynamic_cap_mult": 1.85,
    "decay_grace_still_s": 0.85,
    "reposition_dist_cm": 240.0,
    "decay_still_dps": 14.0,
    "decay_repositioned_dps": 35.0,
    "crossfire_same_side": 1.22,
    "crossfire_wide": 1.38,
    "crossfire_wide_dot": 0.15,   # >= 81.4 deg
    "flank_side_dot": 0.25,
    "flank_rear_dot": -0.25,
    "flank_side_mult": 1.35,
    "flank_rear_mult": 1.75,
    "dodge_ref_speed_cms": 400.0,
    "dodge_min_mult": 0.72,
    "claim_hold_volley_s": 0.50,
    "claim_hold_scale": 0.72,
    "claim_cqb_cm": 400.0,
    "claim_cqb_scale": 0.60,
    "claim_rear_scale": 0.65,
    "claim_floor": 0.50,
    "jitter_min": 0.88,
    "jitter_max": 1.12,
    "ai_hs_grace_s": 0.40,
    "single_shot_cap_body": 65.0,
    "single_shot_cap_hp_abs": 85.0,   # Exact UE5 ShooterCharacter.cpp:2911 absolute threshold (>= 85 HP)
    "burst_shot_count": 5,
    "burst_cooldown_s": 1.50,
    "cqb_dump_cm": 650.0,
    "low_ready_raise_s": 0.22,
    "low_ready_muzzle_cm": 26.0,
    "low_ready_speed_scale": 0.45,
}

# ---------------------------------------------------------------------------
# 3. Movement, Vision & Capsule Constants (cm, cm/s)
# ---------------------------------------------------------------------------
MOVEMENT = {
    "player_walk_cms": 470.0,
    "player_sprint_cms": 680.0,
    "player_crouch_cms": 340.0,
    "player_ads_cms": 300.0,
    "bot_walk_cms": 440.0,
    "bot_sprint_cms": 580.0,
    "bot_crouch_cms": 260.0,
    "bot_breach_sprint_mult": 1.35,
    "capsule_radius_cm": 34.0,
    "stand_height_cm": 176.0,
    "stand_eye_z_cm": 158.0,
    "crouch_height_cm": 100.0,
    "crouch_eye_z_cm": 117.0,   # Exact UE5 BodySamples.h crouched camera offset!
    "bot_fov_half_deg": 65.0,
    "bot_sight_range_cm": 4800.0,
}

# ---------------------------------------------------------------------------
# 4. Standardized Low-Level Operative Controller (ctrl_v1)
# Separates standardized "hands" from LLM tactical "brain".
# ---------------------------------------------------------------------------
CTRL_V1 = {
    "version": "ctrl_v1",
    "fov_main_half_deg": 45.0,        # 90 deg full crisp focus cone
    "fov_periph_half_deg": 55.0,      # 110 deg peripheral awareness
    "turn_rate_scan_dps": 260.0,      # deg/s commanded look turns (no instant spinbot)
    "turn_rate_flick_dps": 480.0,     # deg/s flick to visible enemy in FOV
    "react_preaim_s": 0.20,           # target within <=12 deg of crosshair
    "preaim_half_deg": 12.0,
    "react_main_s": 0.28,             # target within 12..45 deg
    "react_periph_s": 0.45,           # target within 45..55 deg
    "target_switch_base_s": 0.24,     # switching to next visible bot after kill
    "ads_enter_s": 0.20,
    "counter_strafe_settle_s": 0.10,  # brief spread bump after strafe reversal
    "sigma_ads_still_deg": 0.42,      # calibrated standardized strong aim (~0.40-0.50s TTK @ 12-15m, non-aimbot)
    "sigma_ads_move_deg": 0.62,
    "sigma_hip_still_deg": 1.95,
    "sigma_hip_move_deg": 3.80,
    "bloom_per_shot_deg": 0.11,
    "bloom_max_deg": 1.35,
    "bloom_decay_dps": 4.80,
    "hs_prob_ads_still": 0.30,
    "hs_prob_ads_move": 0.20,
    "hs_prob_hip": 0.08,
    "strafe_accel_cms2": 2200.0,      # physical acceleration (no 1-tick teleport ADAD)
    "hearing_range_mult": 1.0,
    "noise_report_delay_s": 0.45,     # symmetric acoustic report delay
}

# ---------------------------------------------------------------------------
# 5. Grenades, Objectives, Doors, Timers & Economy
# ---------------------------------------------------------------------------
GRENADES = {
    "gravity_cms2": -980.0,
    "smoke_gravity_scale": 0.85,
    "throw_speed_cms": 1500.0,
    "throw_speed_soft_cms": 1170.0,
    "radius_cm": 8.0,
    "bounciness": 0.35,
    "bot_personal_cd_s": 4.0,
    "frag_fuse_s": 1.60,
    "frag_inner_cm": 250.0,
    "frag_outer_cm": 650.0,
    "frag_base_dmg": 100.0,
    "frag_min_dmg": 15.0,
    "frag_armor_pen": 0.50,
    "frag_stun_cm": 450.0,
    "flash_fuse_s": 1.30,
    "flash_post_bounce_cap_s": 0.70,
    "flash_full_cm": 250.0,
    "flash_max_cm": 1500.0,
    "flash_spot_fov_half_deg": 75.0,
    "flash_turn_react_s": 0.20,
    "smoke_deploy_s": 1.00,
    "smoke_radius_cm": 460.0,
    "smoke_height_cm": 380.0,
    "smoke_grow_s": 0.85,
    "smoke_duration_s": 18.0,
    "smoke_fade_s": 2.20,
    "decoy_fuse_s": 1.15,
    "decoy_duration_s": 11.0,
    "decoy_max_per_side": 2,
}

OBJECTIVES = {
    "round_duration_s": 135.0,
    "extraction_duration_s": 60.0,
    "terminal_plant_s": 1.5,
    "terminal_hack_s": 18.0,
    "terminal_disarm_s": 2.6,
    "terminal_interact_cm": 300.0,
    "terminal_disarm_cm": 320.0,
    "extraction_hold_s": 1.8,
    "extraction_pad_cm": 250.0,
    "cctv_hack_s": 2.5,
    "cctv_hack_cm": 380.0,
    "cctv_vision_cm": 2400.0,
    "cctv_half_angle_deg": 42.0,
    "cctv_hear_cm": 1400.0,
    "door_bot_interact_cm": 220.0,
    "door_breach_reach_cm": 260.0,
    "door_max_dz_cm": 180.0,
    "door_c2_fuse_s": 1.6,
    "door_c2_dmg": 25.0,
    "door_c2_stun_cm": 650.0,
    "door_silent_breach_immunity_s": 20.0,
    "door_lock_cd_s": 12.0,
    "door_remote_close_player_cd_s": 10.0,
    "lock_room_windup_s": 1.2,
    "lock_room_overheat_s": 16.0,
    "lock_room_overheat_ext_s": 10.0,
    "lock_circuit_cd_s": 25.0,
    "fortress_max_doors": 5,
    "fortress_switch_windup_s": 2.5,
    "fortress_switch_cd_s": 25.0,
    "fortress_breach_credit": 450,
    "assault_heal_hp": 35.0,
    "assault_speed_mult": 1.18,
    "assault_reload_mult": 0.75,
    "override_max_locks": 4,
    "override_timer_freeze_s": 20.0,
    "echo_hip_range_cm": 2400.0,
    "echo_ads_range_cm": 4440.0,
    "echo_ads_periph_cm": 1728.0,
    "echo_ads_half_deg": 18.0,
}

ECONOMY = {
    "ai_start_cash": 2600,
    "player_start_cash": 1000,
    "ai_win_base": 5000,
    "ai_kill_win_bonus": 1200,
    "ai_loss_base": 3600,
    "ai_draw_base": 4200,
    "ai_surviving_refund_rate": 0.40,
    "ai_armor_price": {0: 0, 1: 450, 2: 700},
    "player_armor_price": {0: 0, 1: 650, 2: 1000},
    "ai_grenade_price": {"frag": 200, "flash": 200, "smoke": 200, "decoy": 100},
    "player_grenade_price": {"frag": 300, "flash": 200, "smoke": 300, "decoy": 100},
    "player_gadget_price": {"c2": 450, "fake_c2": 200, "wedge": 250, "silent_breach": 300},
    "king_hp": 120.0,
    "escort_hp": 100.0,
    "handicap_stipend": {-2: 0, -1: 0, 0: 0, 1: 2200, 2: 4700},
    "handicap_tax": {-2: 1900, -1: 950, 0: 0, 1: 0, 2: 0},
    "player_kill_reward": 200,
    "player_terminal_bonus": 250,
}

def player_adaptive_round_income(next_tier: int, player_won: bool) -> int:
    if next_tier >= 2:
        return 900 if player_won else 1000
    if next_tier == 1:
        return 1150 if player_won else 1100
    if next_tier == 0:
        return 1400 if player_won else 1200
    if next_tier == -1:
        return 1800 if player_won else 1700
    return 2200

def player_adaptive_draw_income(cur_tier: int) -> int:
    if cur_tier >= 2:
        return 950
    if cur_tier == 1:
        return 1125
    if cur_tier == 0:
        return 1300
    if cur_tier == -1:
        return 1750
    return 2200

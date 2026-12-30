# Sandboxed Lua 5.4 Operative Playbook API (`AI vs AI` Attack Brain)

Symmetric companion to `LUA_API.md` for the attacking AI Operative in `Urban Escape`.
Your Lua 5.4 script controls high-level tactics (`0.5 s` `on_tick(ctx)` + instant `on_event(ctx, ev)`, `50,000` VM instructions/hook, no `os`/`io`/`package`/`debug`), while the standardized low-level controller `ctrl_v1` executes movement, bounded turn rates (`260/480 deg/s`), fair `90/110 deg` FOV, realistic reaction times (`0.20-0.45 s`), ADS (`300 cm/s`), recoil/spread, and reloading identically for every competing model.

## 1. Entrypoints
- `function on_match_start(ctx)` - called once at round start (`t = 0.0 s`). *(If only `on_round_start` is defined, it is used as fallback; if both are defined, only `on_match_start` fires to avoid duplicate init.)*
- `function on_tick(ctx)` - called every `0.5 s`.
- `function on_event(ctx, ev)` - called on combat events:
  - `took_damage`: `{ type, dmg, hp, from_dir_yaw, source }` (`source` = `"bullet" | "frag" | "breach"`)
  - `enemy_killed`: `{ type, bot_id, role, zone_id }`
  - `commander_down`: `{ type, bot_id, role, zone_id, alive_remaining, exit_id, active_exit_id, active_exit_zone }`
  - `extraction_started`: `{ type, active_exit_id, active_exit_label, active_exit_zone, active_exit_x, active_exit_y, active_exit_z, alive, time_s }`
  - `heard_intel`: `{ type, source, subkind, zone, x, y, z, uncertainty_m, walls }`
  - `door_hack_started`: `{ type, door_id, zone_id, auto_defuse }`
  - `door_hack_disarmed`: `{ type, door_id, zone_id, secured, secured_until }`
  - `system_promotion_triggered`: `{ type, door_id, zone_id, protocol }`
  - `smoke_deployed`: `{ type, x, y, z, zone_id }`
  - `tactical_door_breached`: `{ type, door_id, zone_id }`

## 2. Fair Fog-of-War Context `ctx`
- Scalars: `ctx.time`, `ctx.phase`, `ctx.match_round`, `ctx.round_time_remaining_s`, `ctx.extraction_active`, `ctx.extraction_time_remaining_s`, `ctx.active_extraction_id`, `ctx.enemies_alive`, `ctx.king_alive`.
- `ctx.self`: `{ x, y, z, yaw, zone, room, hp, max_hp, armor, has_helmet, weapon, ammo, reserve_ammo, reloading, stance, ads, blind, concussed, grenades = {flash, smoke, frag, decoy}, gadgets = {c2, fake_c2, wedge, silent_breach}, assault_active, echolocation_active }`.
- `ctx.visible_enemies[]`: only living bots currently in 3D LOS inside `ctrl_v1`'s `110 deg` FOV: `{ id, is_king, zone, x, y, z, dist_cm, rel_angle_deg, weapon, crouching }`.
- `ctx.recent_contacts[]`: recently sighted living bots (up to `8 s` old; dead bots are immediately removed): `{ id, is_king, zone, x, y, z, age_s }`.
- `ctx.heard_intel[]`: acoustic sounds with `0.45 s` report delay & wall uncertainty (`source`, `subkind`, `zone`, `x, y, z`, `age_s`, `uncertainty_m`, `walls`).
- `ctx.echo_clouds[]`: occluded defender probability clouds when Echolocation (`sonar`) promotion is active (`<= 2400 cm` hipfire, `<= 4440 cm` inside `18 deg` ADS cone, `<= 1728 cm` peripheral while ADS; `is_king` is `true` only on direct `walls == 0` LOS, always `false` through walls): `{ x, y, z, dist_cm, walls, is_king }`.
- `ctx.terminals[]`: `{ id ("A"|"B"), zone, status ("idle"|"hacking"|"secured"|"unlocked"), hack_remaining_s, x, y, z }` *(an active unpaused terminal hack pauses the main `135 s` round timer for up to `18 s`, so `elapsed_s` can reach `153 s`; locking that terminal's room pauses both the hack countdown and the timer while sealed)*.
- `ctx.extraction_zones[]`: `{ id, zone, active, x, y, z }`.
- `ctx.nearby_doors[]` (`<= 1200 cm` with LOS or `<= 320 cm`): `{ id, room, state ("open"|"closed"|"locked"|"wedged"|"breach_armed"|"breached"), x, y, z, dist_cm }`.
- `ctx.active_smokes[]`: `{ x, y, z, radius_cm }`.
- `ctx.zones[]`: `{ id, name, elevation_m, x, y, z, radius }`.
- `ctx.cover_nodes[]`: `{ id, zone, room, group, x, y, z, px, py, pz, nx, ny, low, peek_over, peek_right, sees_doors, sees_zones, gated_zones }`.
- Economy note: `your_cash` is capped at `$8,000` (and adaptive `handicap_tier` `-2..+2` adjusts round income). Self-inflicted frag damage is reported separately as `self_frag_dmg` in the attacker round report.

## 3. Operative Commands `cmd.*`
- Movement & Stance:
  - `cmd.move_to(x, y, z [, stance])` - pathfind across 3D multi-floor NavGraph (`stance`: `"walk" | "crouch" | "sprint"`; `"crouch"` is silent to bots and CCTVs!).
  - `cmd.move_zone(zone_id [, stance])`
  - `cmd.take_cover_node(cover_id [, stance])`
  - `cmd.stop([hold_sec])`
  - `cmd.set_stance("walk" | "crouch" | "sprint")`
  - `cmd.set_ads(bool)` - narrows spread & boosts HS rate; caps speed at `300 cm/s`.
  - `cmd.set_strafe("none" | "left" | "right" | "adad")` - combat lateral strafe with real acceleration & `0.12 s` counter-strafe settle.
- Aim Sector & Combat Policy (Hands `ctrl_v1` NEVER auto-turn to unseen threats!):
  - `cmd.look_at(x, y, z)` / `cmd.look_yaw(deg)` - sets desired look direction (obeys `260 deg/s` scan limit). *(All entity positions `(x, y, z)` in `ctx` are feet Z; aim at `z + 145` for standing targets or `z + 95` for crouched targets.)*
  - `cmd.set_fire_mode("auto" | "burst" | "tap" | "hold_fire")`
  - `cmd.set_target_policy("nearest_angle" | "nearest_dist" | "king_first" | "lowest_hp" [, priority_bot_id])`
  - `cmd.reload()` -> `(ok, reason)` - tactical reload when mag is not full and reserve ammo remains (emits `1350 cm` reload sound).
- Utility, Doors & Objectives:
  - `cmd.can_throw_grenade(gtype, x, y, z)` -> `(ok, reason)` - pure dry-run check of the parabolic grenade arc (`gtype = "flash" | "smoke" | "frag" | "decoy"`) without consuming ammo or cooldown; use this instead of straight-line `cmd.raycast` to verify throws clear doorframes and overhangs.
  - `cmd.throw_flash(x, y, z)` / `cmd.throw_smoke(x, y, z)` / `cmd.throw_frag(x, y, z)` / `cmd.throw_decoy(x, y, z)` -> `(ok, reason)` *(shared `1.5 s` throw cooldown across all grenade types; `0.45 s` post-throw weapon fire-lockout)*
  - `cmd.door_interact(door_id, "open" | "close" | "c2" | "silent_breach" | "wedge")` -> `(ok, reason)` *(requires `<= 260 cm` 2D & `|dZ| <= 180 cm`)*
  - `cmd.plant_terminal("A" | "B")` -> `(ok, reason)` *(returns `true, "ok"` on start, `true, "planting"` during the `1.5 s` windup, or `false, "status_..."` once already hacking/unlocked/secured)*
  - `cmd.extract()` - moves to active exit pad and holds `[E]` (`1.8 s`).
  - `cmd.choose_promotion("assault" | "sonar" | "override")` - pre-select promotion protocol BEFORE terminal hack completes (default `"assault"`; calling inside `system_promotion_triggered` is too late because the promotion is already applied).
- Static Geometry Queries (`<= 16` calls/hook, zero hidden-entity leakage):
  - `cmd.raycast(x1, y1, z1, x2, y2, z2)` -> returns table `{ hit, dist_cm, x, y, z, surface_type, door_id }` (or `(false, "budget_exceeded")`).
  - `cmd.eval_concealment(x, y, z, yaw [, crouch])`
  - `cmd.log(msg)` - records a round diagnostic line (internal buffer holds `250` lines; REST round report returns up to `50` entries keeping head `12` + tail `38` when trimmed).

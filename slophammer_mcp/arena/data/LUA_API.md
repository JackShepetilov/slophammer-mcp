# Sandboxed Lua 5.4 Playbook API Reference

For live web commanders in round 1, the host must activate Lua with `set_playbook(apply="now")`, submit an accepted squad loadout and call `commit_ready()`. Validation and staging do not activate a script. These are host actions outside the Lua callbacks.

Your Lua script executes inside the game simulation at deterministic speed (`0.5 s` tick interval + instant event callbacks), with zero LLM round-trip latency. External MCP calls do not pause `on_tick`.

## 1. Sandbox Constraints
- **Lua version**: `5.4`.
- **Disabled libraries**: `os`, `io`, `package`, `debug`.
- **Instruction budget**: `50,000` VM instructions per hook invocation (`on_match_start`, `on_reload`, `on_tick`, `on_event`). Exceeding the budget aborts that hook call and records a runtime error, so keep loops tight and cache lookups inside locals/tables when appropriate.
- **Starting template (build everything else from scratch)**:
  ```lua
  function on_match_start(ctx)
  end

  -- Optional: called only after mid-round hot-swap via set_playbook(apply="now")
  function on_reload(ctx)
  end

  function on_tick(ctx)
  end

  function on_event(ctx, ev)
  end
  ```

---

## 2. Entrypoint Hooks
- `function on_match_start(ctx)` — called when a round begins (or if loaded before combat starts; `ctx.is_reload == false`).
- `function on_reload(ctx)` *(optional)* — called immediately when `set_playbook(..., apply="now")` hot-swaps a script mid-round (`ctx.is_reload == true`), so you can bind to live `ctx.bots[]`, doors, and Extraction state without re-running `t = 0` spawn logic.
- `function on_tick(ctx)` — called every `0.5 s` during active combat / extraction.
- `function on_event(ctx, ev)` — called immediately when a tracked combat event occurs (`ev.type` + event-specific fields).

### Event Types (`ev.type`)
- `door_hack_started` (`ev.door_id`, `ev.zone_id`, `ev.defuser_bot_id`, `ev.auto_defuse`)
- `door_hack_disarmed` (`ev.door_id`, `ev.zone_id`, `ev.secured`, `ev.secured_until`) — completed defuse secures that terminal for the rest of the round (`secured = "true"`, `secured_until = "round_end"`)
- `defuse_interrupted` (`ev.door_id`, `ev.bot_id`, `ev.name`, `ev.role`, `ev.reason`) — emitted when an active defuser is disrupted, killed, or cancelled (`reason` e.g. `"flashed"`, `"knockback"`, `"manual_cancel"`, `"bot_down"`)
- `system_promotion_triggered` (`ev.door_id`, `ev.zone_id`, `ev.protocol`) — `ev.protocol` is `"sonar"` (**Echolocation** `[X]`, irreversible for the rest of the round in `urban_escape`: black world + white outlines + `460 cm` white torch + muffled world audio, `2400 cm` hipfire / narrow ADS `18 deg / sqrt(zoom)` beam up to `~4440 cm` while peripheral shrinks to `1728 cm`, visible-only silhouettes on direct LOS, breathing probability-density clouds on occluded bots inside range even when stationary, louder/closer tightens clouds & pings minimap, expanding 3D shockwaves on flashbangs/explosions/breaches/gunshots/decoys/smoke, **no heal** and **no CCTV auto-hack**; full spec in `AGENT_BRIEF.md` §5.2), `"assault"` (**Assault** `[Z]`: `+35 HP`, full armor, `+18%` speed, `+25%` reload, `+2` reserve mags, `+1` C2, `+1` Flash), or `"override"` (**Override / Lockdown** `[C]`: `4` indefinite door locks on tactical map `[C]`/`[M]` including CT spawn doors, cannot hijack AI Fortress doors, `+$450` Breach Shop credit `[B]`, freezes main `135 s` timer at `0:20` while any living bot is sealed behind a player-locked door; never freezes `60 s` Extraction timer). (`"emp"` / `Blade Fury` is temporarily removed from the selection pool.)
- `cctv_destroyed` (`ev.camera_id`, `ev.zone_id`) — camera permanently broken for the rest of the round (`1` hit / grenade splash in all modes; resets at round start)
- `cctv_jammed` (`ev.camera_id`, `ev.zone_id`, `ev.reboot_s:num`) — legacy/optional jam hook (`14 s` reboot)
- `cctv_restored` (`ev.camera_id`, `ev.zone_id`) — jammed camera restored
- `cctv_hacked` (`ev.camera_id`, `ev.zone_id`)
- `commander_down` (`ev.bot_id`, `ev.name`, `ev.role`, `ev.zone_id`, `ev.alive_remaining`, `ev.exit_id`, `ev.active_exit_id`, `ev.active_exit_zone`) — fires only when the King dies with `alive_remaining > 0`; if King was the last living bot, the round ends directly in `regicide_wipe` without `commander_down`
- `extraction_started` (`ev.king_zone`, `ev.alive`, `ev.refund_value`, `ev.player_match_point`, `ev.strategy`, `ev.time_s`, `ev.active_exit_id`, `ev.active_exit_label`, `ev.active_exit_zone`, `ev.active_exit_x`, `ev.active_exit_y`, `ev.active_exit_z`)
- `enemy_killed` (`ev.bot_id`, `ev.name`, `ev.role`, `ev.is_king:bool`, `ev.zone_id`)
- `bot_grenade_thrown` (`ev.bot_id`, `ev.role`, `ev.grenade_type`, `ev.x:num`, `ev.y:num`, `ev.z:num`, `ev.remaining_grenades:num` [, `ev.profile`, `ev.delay_s:num` when `grenade_type == "decoy"`])
- `bot_flashed` (`ev.bot_id`, `ev.name`, `ev.role`, `ev.source`, `ev.blind_s:num`, `ev.concuss_s:num`, `ev.attenuation:num`, `ev.blinded:bool`, `ev.concussed:bool`, `ev.zone_id`, plus aliases `ev.blind_duration_s:num`, `ev.concuss_duration_s:num`) — bot was blinded/concussed by a flashbang with unobstructed LOS (both blinding and concussion scale down smoothly with distance from `250..1500 cm` and look-away angle)
- `grenade_spotted` (`ev.bot_id`, `ev.name`, `ev.role`, `ev.grenade_type`, `ev.x:num`, `ev.y:num`, `ev.z:num`, `ev.zone_id`, `ev.bot_zone_id`, `ev.distance_cm:num`, `ev.remaining_s:num`, `ev.reaction_delay_s:num`) — emitted instantly when a player flashbang enters a living non-blinded bot's `75 deg` FOV cone with unobstructed LOS (`cmd.bot_look` applies the `0.20 s` human reaction delay before turning away)
- `decoy_spotted` (`ev.bot_id`, `ev.role`, `ev.x:num`, `ev.y:num`, `ev.z:num`, `ev.zone_id`, `ev.decoy_mode`) — bot visually identified a player acoustic decoy within `1800 cm` / `70 deg` cone + LOS
- `decoy_destroyed` (`ev.decoy_id`, `ev.team`, `ev.reason`, `ev.profile`, `ev.zone_id`, `ev.x:num`, `ev.y:num`, `ev.z:num`, `ev.by_player:bool`, `ev.destroyed_by_player:bool`) — acoustic decoy broken or expired (`ev.reason`: `"shot_by_player" | "shot_by_ai" | "expired"`)
- `heard_intel` (`ev.source`, `ev.subkind`, `ev.zone`, `ev.listener_zone`, `ev.listener_bot_id`, `ev.listener_is_camera:bool`, `ev.listener_count:num`, `ev.listener_ids` CSV, `ev.x:num`, `ev.y:num`, `ev.z:num`, `ev.uncertainty_m:num`, `ev.walls:num`, `ev.suppressed:bool`, `ev.age_s:num`) — emitted when a new or merged acoustic/indirect intel report is radioed in by surviving bots or operational unhacked CCTVs (after `0.45 s` `NoiseReportDelay`)
- `smoke_deployed` (`ev.zone_id`, `ev.x`, `ev.y`, `ev.z`, `ev.by_player`)
- `tactical_door_changed` (`ev.door_id`, `ev.room_id`, `ev.new_state`, `ev.old_state`) — for player door actions, emitted only when observed inside a bot/CCTV sight cone + LOS, on `breached`, or on electronic `Locked -> Open`; unseen unlocked open/close/wedge reports only locally via `heard_intel` (`source = "door_sound"`)
- `tactical_door_breached` (`ev.door_id`, `ev.room_id`)
- `player_c2_triggered` (`ev.door_id`, `ev.room_id`)
- `player_fake_c2_triggered` (`ev.door_id`, `ev.room_id`)
- `tactical_door_feint_fizzled` (`ev.door_id`, `ev.room_id`)
- `ai_fortress_changed` (`ev.active`, `ev.room_id`)
- `player_exposure` (`ev.phase = "start"|"update"|"end"`, `ev.bot_id`, `ev.role`, `ev.zone_id`, `ev.bot_zone_id`, `ev.visible_fraction:num`, `ev.exposure_profile = "head_only"|"upper"|"full"`, `ev.exposure_duration_s:num`, `ev.duration_s:num`, `ev.distance_cm:num`, `ev.dz:num`, `ev.player_crouching:bool`)
- `bot_hit_player` (`ev.bot_id`, `ev.name`, `ev.role`, `ev.weapon`, `ev.zone_id`, `ev.distance_cm:num`, `ev.source = "bullet"|"grenade"`) — fair firing/splash hit sensor (strictly no `dmg`, `remaining_hp`, `hit_zone`, `headshot`, or `armored` leak)
- `bot_aimed_at` (`ev.bot_id`, `ev.role`, `ev.zone_id`, `ev.rel_angle_deg:num`) — Roguelite `sixth_sense` module warning when the player aims at a bot outside its FOV (zero auto-turn)
- `bot_adrenaline` (`ev.bot_id`, `ev.role`, `ev.zone_id`, `ev.duration_s:num`) — Roguelite `adrenaline_break` module trigger when a bot takes `>= 40` dmg in `2 s` or drops below `40 HP` (`12 s` CD; zero auto-retreat)
- `round_ended` (`ev.winner` `"player"|"ai"|"draw"`, `ev.reason`, `ev.intermission_active:bool`, `ev.preround_freeze_active:bool`, `ev.next_preround_freeze_seconds:num`, `ev.play_all_rounds:bool`) — e.g. `time_expired` (draw) / `player_wiped` / `extracted` in `urban_escape`, or permadeath / stage extraction / `regicide_wipe` in `roguelite`

*(Note: verify optional fields in `ev` defensively with `ev.field` checks in Lua, as some fields depend on the specific event emitter.)*

---

## 3. Fair Fog-of-War Context Table `ctx`

### Scalar Match & Economy Fields
- `ctx.time`, `ctx.mode`, `ctx.phase` (`"infiltration"|"combat"|"extraction"|"extracted"|"round_won"|"round_lost"|"round_draw"|"match_finished"`), `ctx.round_number`, `ctx.match_round`, `ctx.max_match_rounds`, `ctx.play_all_rounds`
- `ctx.player_score`, `ctx.ai_score`, `ctx.draws`, `ctx.player_points`, `ctx.ai_points`, `ctx.adaptive_handicap`, `ctx.handicap_tier`, `ctx.round_stipend`, `ctx.stipend_granted`, `ctx.stipend_spent`, `ctx.last_stipend_spent`, `ctx.stipend_expired`, `ctx.effective_round_budget`, `ctx.round_time_remaining_s` *(note: `ctx.round_stipend` reflects unspent stipend remaining pre-round and drops to `0` once spent at round start; use `ctx.stipend_spent` / `ctx.last_stipend_spent` during active combat)*
- `ctx.intermission_active`, `ctx.next_preround_freeze_seconds`, `ctx.auto_defuse_enabled` *(always `false` while AI Commander controls the match; C++ auto-defuse is disabled; MCP JSON responses from `get_situation()`, `get_ai_economy()`, and `set_playbook()` also expose `intermission_elapsed_s`, `intermission_remaining_s`, `preround_freeze_active`, and `preround_freeze_remaining_s`)*
- `ctx.promotion_active`, `ctx.promotion_count` (`0..2`), `ctx.active_protocols[]` (`"sonar"`, `"assault"`, `"override"`), `ctx.extraction_active`, `ctx.extraction_time_remaining_s`, `ctx.extraction_timer_paused`, `ctx.extraction_strategy`, `ctx.active_extraction_id`
- `ctx.defuser_bot_id`, `ctx.defuse_progress`, `ctx.defuser_distance_cm`, `ctx.defuse_state` (`"idle"|"unassigned"|"moving"|"defusing"|"blocked"`), `ctx.defuse_blocked_reason` (`""` during normal movement/defusing; non-empty only on real blocks such as `"path_stuck"`, `"no_alive_defuser"`, or `"room_locked"`)
- `ctx.king_escalation_tier`, `ctx.king_has_bandolier`
- `ctx.surviving_gear_refund`, `ctx.ai_cash`, `ctx.preferred_king_zone`
- `ctx.difficulty_preset`, `ctx.party_size`, `ctx.directive`, `ctx.playbook_version`, `ctx.playbook_source`, `ctx.playbook_script_sha256`, `ctx.is_reload`
- `ctx.enemies_alive`, `ctx.enemies_killed`, `ctx.enemies_total`, `ctx.commander_alive`

### World, Squad, Sensor & Tactical Tables
- `ctx.observed_signals[]` -> `{ signal_id, zone_id, round, source, summary, count }` *(includes `observed_cctv_hack` with persistent count across rounds)*
- `ctx.zones[]` & `ctx.zone_by_id[id]` -> `{ id, name, elevation_m, x, y, z, radius }`
- `ctx.squads[]` -> `{ id, zone, posture, alive, initial, in_contact, last_order_age_s }`
- `ctx.bots[]` -> `{ slot, id, bot_id, name, role, is_king, weapon, secondary_weapon, armor_tier, grenade_type, squad, alive, hp, max_hp, shield, max_shield, x, y, z, yaw, zone, zone_id, observed_rooms, visible_doors, sees_enemy, seen_target_yaw, seen_target_facing_deg, seen_target_facing, in_cover, is_shooting, is_commander, grenades, is_crouching, flashed, flash_blind_remaining_s, concussed, concuss_remaining_s, under_lua_override, order_state, sprinting, move_override_remaining_s, hold_remaining_s, look_override_active, look_force_active, holding_fire, hold_fire_remaining_s, cover_policy, weapon_tucked, last_grenade_blocked_reason, priorities, active_priority, active_action, interrupted_action, last_interrupt_reason, modules, attachments, adrenaline_remaining_s, aimed_at_warning }` *(note: `name` is the fighter's callsign from `set_ai_round_plan` `name`/`callsign`/`nickname` or default tactical callsign; `priorities` is `{ grenade_escape, combat, defuse, suppression, movement, hold_look, cover, investigation }` in `0..100`, `active_priority` is the weight of `active_action`, `interrupted_action` is the last preempted channel or `""`, `last_interrupt_reason` is e.g. `"preempted_by_combat"`/`"preempted_by_grenade_escape"`/`"preempted_by_movement"`/`"knockback"`; `order_state` is `"defusing"|"escaping_grenade"|"suppressing"|"sprinting"|"moving"|"holding"|"idle"`; `role` is the custom role name submitted in `set_ai_round_plan`; `zone` and `zone_id` carry the same value for parity across Lua and REST/MCP `get_situation()`; `grenade_type` is `""` when `grenades == 0`; `secondary_weapon`, `modules[]`, `attachments[]`, `adrenaline_remaining_s`, and `aimed_at_warning` support Roguelite symmetric modules & bidirectional attachments; `observed_rooms[]` lists room IDs inside the bot's fair sight sector; `visible_doors[]` holds `{ id, state, dist_cm }` within LOS; REST `GET /situation` and MCP `get_situation()` share the exact same payload including `alive: true` and `last_grenade_blocked_reason` on alive bots)*
- `ctx.contacts[]` -> `{ id, zone, x, y, z, age_s, seen_now, uncertainty_m, source, yaw? }` *(`yaw` is present strictly when `seen_now == true` from direct sight or CCTV)*
- `ctx.heard_intel[]` -> `{ zone, listener_zone, listener_bot_id, listener_is_camera, x, y, z, age_s, reported_time, uncertainty_m, source ("movement_heard"|"shot_heard"|"explosion"|"hit_direction"|"decoy"|"door_sound"), subkind, suppressed, walls, listener_count, listeners ({ id, zone, x, y, z, uncertainty_m, walls, is_camera }[]) }` *(crouched/prone attacker movement emits no footstep intel; instant `on_event("heard_intel", ev)` also fires on completion after the `0.45 s` report delay)*
- `ctx.doors[]` -> `{ id, zone, status (idle|hacking|secured|unlocked), unlocked, secured, secured_until, hacking, hack_paused, hack_remaining_s, x, y, z }` *(Terminals A / B; `hack_paused = true` pauses hack countdown while that terminal's room is sealed)*
- `ctx.cctvs[]` -> `{ id, camera_id, zone, operational, hacked, destroyed, jammed, jam_remaining_s, powered, spotting, last_spotted_zone, last_spotted_age_s }`
- `ctx.cover_nodes[]` -> `{ id, zone, room, group, x, y, z, px, py, pz, nx, ny, low, peek_over, peek_right, claimed, sees_doors, sees_zones, gated_zones, live_sees_zones }`
- `ctx.map_tactics` -> `{ loaded, map, cover_count, door_overwatch = { [door_id] = { cover_id, ... } } }`
- `ctx.active_grenades[]` -> `{ type, x, y, z, radius_cm, remaining_s, working }` *(fair sensor-filtered: live enemy flashbangs appear immediately upon entering a living non-blinded bot's `75 deg` FOV cone with unobstructed LOS; unspotted player decoys are excluded)*
- `ctx.active_decoys[]` -> `{ x, y, z, zone, profile, by_player, spotted, working, remaining_s }` *(active AI decoys and visually spotted player decoys)*
- `ctx.active_maneuvers[]` -> `{ id, kind, zone, room, target_x, target_y, phase2, phase3, age_s }`
- `ctx.active_smokes[]` -> `{ zone, x, y, z, radius_cm, height_scale, remaining_s, opacity, by_player, blast_cleared }` *(sensor-filtered)*
- `ctx.tactical_doors[]` -> `{ id, room, secondary_room, zone_a, zone_b, state (open|closed|locked|wedged|breach_armed|breached), hp, max_hp, x, y, z, nx, ny, breach_remaining_s, can_lock, lock_cooldown_remaining_s, has_wedge, locked_by_player_override, feint_c2_active }`
- `ctx.player_override_locked_doors[]` -> string array of door IDs currently locked indefinitely by the player's `[C]` `OVERRIDE` protocol (also `ctx.override_locks_remaining` int and `ctx.timer_frozen_by_player_lock` bool).
- `ctx.lockdown_circuit` -> `{ mode (none|windup|funnel_doors|room_lockdown|ai_fortress), locked_room, pending_room, windup_remaining_s, overheat_remaining_s, cooldown_remaining_s, timer_paused, timer_frozen_by_player_lock }` *(1.2 s windup before non-Fortress lock seals; 16 s pre-Extraction / 10 s Extraction overheat in `urban_escape`; pauses Round / Extraction / terminal hack timers where applicable; `0:20` freeze on main timer when a living bot is behind a player-locked door)*
- `ctx.ai_fortress` -> `{ active, room_id, locked_door_count, max_locked_doors, locked_doors }`
- `ctx.stimulus_overrides[]` -> `{ rule_id, target_actor_id, squad_role, stimulus, reaction, expires_at_s, persist, reason }`
- `ctx.tactical_rooms[]` & `ctx.tactical_room_by_id[id]` -> `{ id:str, x:num, y:num, z:num, total_doors:int, open_doors:int, closed_doors:int, locked_doors:int, breach_armed_doors:int, breached_doors:int, has_wedged_door:bool, fully_sealed:bool, known_hostiles_inside:int, known_hostiles_outside:int, split_trap:bool, observed_now:bool, last_observed_s:num|nil, friendly_inside:int, nearby_breach_bots:int, door_ids:str[] }` *(`friendly_inside` is an `int` count, `last_observed_s` is `nil` if unseen this round, and `split_trap` is always `false` when `party_size <= 1`)*
- `ctx.extraction_zones[]` -> `{ id:str, label:str, zone:str, active:bool, x:num, y:num, z:num, radius:num }` *(only the single exit farthest from the player activates in Extraction; requires holding `[E]` for `1.8 s` and is blocked/interrupted while any living defender stands inside the `250 cm` pad radius)*
- `ctx.roguelite` *(present when `ctx.mode == "roguelite"`, replaces `tactical_manhunt`)* -> `{ active:bool, stage:int, act:int, act_name:str, total_ai_spent:int, stage_base_income:int, stage_start_budget:int, last_unspent:int, last_dmg_ratio:num, last_carryover:int, player_ult_charges:int, max_ult_charges:int, active_ult_remaining_s:num, active_ult_name:str, unlocked_modules:str[], pending_modules:str[], unlocked_attachments:str[], pending_attachments:str[], active_cameras:str[] }` *(`active_ult_name` is `""`, `"TACTICAL ECHO"` [`14 s`], `"GREATER ECHO"` [full stage], `"TACTICAL ASSAULT"` [`16 s`], or `"GREATER ASSAULT"` [`35 s`]; unpurchased CCTVs are omitted from `ctx.cctvs[]`; no round or extraction timer; King -> farthest exit loop restored with `0` bots opening exits immediately and full wipe ending the stage immediately)*
- `ctx.chess_moves[]` -> `{ move, t_start, t_end, player_move, zone, agent_response, reaction_s, bots_lost, eval_score, grade, reason }` *(live fog-of-war omits `dmg_to_player`; ground-truth `dmg_to_player` is in post-round `get_last_match_report()`)*

---

## 4. Command Functions `cmd.*`

### Squad, CCTV & Extraction
- `cmd.move_squad(squad_id, zone_id)`
- `cmd.set_posture(squad_id, posture)` — `"hold" | "patrol" | "ambush" | "assault" | "investigate"`
- `cmd.investigate_zone(squad_id, zone_id)`
- `cmd.form_group({squad_id1, ...}, zone_id, posture)`
- `cmd.focus_cctv(camera_id, zone_id)`
- `cmd.set_extraction_strategy("save_hide" | "hunt_deny" | "camp_exit")` — optional HUD/telemetry label during Extraction; does NOT force autopilot on bots when Lua or MCP controls the commander (design your own Extraction tactics freely via `bot_*`, `move_squad`, `lock_room`, etc.)

### Individual Bot Control & Terminal Disarming
- `cmd.bot_move(bot_id, x, y, z [, sprint_bool, hold_sec])` — sovereign move/sprint order (never hard-aborted by combat proximity or sight; pauses to fight while seeing an enemy if `combat > movement`, then resumes automatically when contact ends, or sticks the sprint/move past enemies when `movement >= combat`; explicit commands override active defuse)
- `cmd.bot_move_zone(bot_id, zone_id [, sprint_bool, hold_sec])`
- `cmd.bot_take_cover(bot_id, x, y, z [, radius, hold_sec])` OR `cmd.bot_take_cover(bot_id, zone_id [, radius, hold_sec])`
- `cmd.bot_take_cover_node(bot_id, cover_node_id_or_tag [, hold_sec])`
- `cmd.set_bot_cover_policy(bot_id_or_all, "baked_auto" | "lua_only" | "off")`
- `cmd.bot_advance(bot_id, x, y, z [, hold_sec])`
- `cmd.bot_crouch(bot_id, crouch_bool [, hold_sec])` — locks crouch/stand for `hold_sec` (StateTree will not auto-stand or auto-crouch); crouched movement is silent (`~1.8 m` muffled audio, inaudible through walls, no minimap ping)
- `cmd.bot_look(bot_id, x, y, z [, sec, force_bool])` — holds exact commanded facing without auto-turning away from walls; StateTree will not overwrite focus while active; `force_bool=true` overrides enemy focus and stops firing *(after `grenade_spotted`, enforces a `0.20 s` human reaction delay before executing the turn and forces override over active enemy focus so the bot genuinely turns away from a flashbang)*
- `cmd.bot_suppress(bot_id, x, y, z [, sec])`
- `cmd.bot_throw_grenade(bot_id, x, y, z [, opts])` -> returns `(ok, reason)`
- `cmd.bot_throw_smoke(bot_id, x, y, z [, opts])` -> returns `(ok, reason)`
- `cmd.bot_throw_frag(bot_id, x, y, z [, opts])` -> returns `(ok, reason)`
- `cmd.bot_throw_flash(bot_id, x, y, z [, opts])` -> returns `(ok, reason)` *(4.0 s personal per-bot cooldown, no AI team cooldown; multi-bounce trajectory validation; **NO forced `ally_too_close`, `self_too_close`, or `750 cm` min-range bans by default** — full Commander 6v1 trade freedom! Optional `opts` table: `{ safe = false, allow_ff = true, force = false, power = 0.25..1.0, arc = "auto"|"low"|"high" }`; pass `safe = true` only if you want C++ ally/self safety refusal, `force = true` to execute best-effort even if landing error exceeds tolerance; reasons: `"ok"|"bot_not_found"|"bot_dead"|"no_authority"|"no_world"|"no_grenades"|"no_def"|"cooldown"|"anim_busy"|"range_invalid"|"ally_too_close"|"self_too_close"|"trajectory_blocked"`)*
- `cmd.bot_throw_dir(bot_id, type, yaw, pitch [, power, decoy_opts])` -> returns `(ok, reason)` — **direct CS-style physical throw** (`type = "frag"|"flash"|"smoke"|"decoy"|"default"`, `yaw` world degrees, `pitch` `-85..+85` deg, `power` `0.25..1.0` default `1.0` [weak `0.30`, medium `0.65`, strong `1.00`]). **Zero safety, range, or trajectory bans** — full freedom for wall-bank lineups, doorframe pop-flashes, underhand doorway lobs, and sacrifice trades.
- `cmd.can_throw_grenade(bot_id, x, y, z [, type, opts])` -> returns `(ok, reason)` *(pure dry-run check without consuming ammo or cooldown; `type = "flash"|"frag"|"smoke"|"decoy"`, default `"flash"`)*
- `cmd.predict_grenade(spec)` -> returns table *(budgeted `<= 16/hook`, `<= 48/s`, pure `WorldStatic + TacticalDoor` multi-bounce simulation with **zero hidden-enemy leakage**)*:
  - Input `spec`: `{ bot_id? (or x, y, z), type="frag"|"flash"|"smoke"|"decoy", yaw+pitch+power? OR target_x+target_y+target_z+arc?, probes={{x, y, z, yaw?}, ...} (max 16) }`
  - Returns: `{ valid, ok, reason, type, origin={x,y,z}, velocity={x,y,z}, yaw, pitch, speed, power, first_hit={x,y,z}, detonation={x,y,z}, detonate_t, near_hand_blocked, bounces={{x,y,z,nx,ny,nz,t,surface,door_id},...}, path={{t,x,y,z},...}, allies_affected={{bot_id,is_self,dist_cm,los,hp_dmg_est,blind_s_est,in_stun},...}, probes={{x,y,z,dist_cm,los,frag_raw_dmg,frag_hp_unarmored,frag_hp_armored,in_stun,flash_exp_facing,flash_exp_at_yaw,flash_burn_s,flash_concuss_s,flash_ai_blind_s,in_smoke},...} }`
  - *(For offline pre-computation of bank shots, damage-probability grids, and 6v1 trade-EV tables outside live combat, import `arena_geom.ArenaGeom` in custom scripts run via `python arena_watch.py run-tool <script.py>`.)*
- `cmd.bot_throw_decoy(bot_id, x, y, z [, profile, delay_s, opts])` -> returns `(ok, reason)` — launches a programmed decoy (`profile = "footsteps"|"gunfire"|"door_cue"|"reload"|"breathing"|"patrol_steps"`, `delay_s = 0..4`, optional `opts = { waypoints={{x,y,z},...}, dest_x, dest_y, dest_z, speed=240, ping_pong=true }`). **`breathing`** renders behind walls as an indistinguishable stationary breathing Echolocation cloud until Direct LOS reveals the 1-shot grenade; **`patrol_steps`** physically rolls along NavMesh emitting footsteps, minimap pings, and a moving cloud until Direct LOS. Respects side cap of `2` active decoys and `4.0 s` personal per-bot cooldown, no AI team cooldown.
- `cmd.bot_defuse_terminal(bot_id [, terminal_id])` -> returns `(ok, reason)` — orders a living unblinded bot to move to and disarm `terminal_id` (`"A"` | `"B"`, or active hacking terminal if omitted). Respects `defuse` vs `combat` / `grenade_escape` priorities (pauses to fight when `combat > defuse`, sticks the defuse when `defuse >= combat`); explicit Lua/MCP `bot_move`/`bot_take_cover`/`bot_suppress`/`bot_stop` commands always override and cancel active defuse (`defuse_interrupted`). *(C++ auto-defuse and hidden defuser auto-smoke are disabled for AI Commanders; react to `door_hack_started` / `defuse_interrupted` events manually. Legacy `cmd.set_auto_defuse` is kept only as a disabled compatibility stub returning `false` for `true`.)*
- `cmd.cancel_defuse([reason])` — cancels any active terminal disarm assignment (`defuse_interrupted`)
- `cmd.bot_stop(bot_id [, hold_sec])` — clears active move order and holds exact position for `hold_sec` (StateTree will not side-strafe or wander; still shoots visible enemies unless `force` look is active)
- `cmd.bot_tuck_weapon(bot_id, tucked_bool)` — lowers weapon to `LowReady` (`26 cm` muzzle reach vs `42..88 cm`, `0.45x` walk speed, `0.22 s` raise delay before firing) so the barrel does not protrude past cover edges; `false` restores `CombatReady` (firing also auto-clears `weapon_tucked` with the same `0.22 s` raise delay unless raised earlier)
- `cmd.bot_melee(bot_id)` -> returns `(ok, reason)` — Roguelite zero-autopilot `combat_melee` strike (`+ melee_disarm` applies `2.0 s` fire-lock on hit)
- `cmd.bot_slide(bot_id, x, y, z)` -> returns `(ok, reason)` — Roguelite zero-autopilot `slide` dash (`+ slide_ads` / `slide_mag` reserve-shot window)
- `cmd.bot_jump(bot_id)` -> returns `(ok, reason)` — Roguelite zero-autopilot `airborne_ads` jump
- `cmd.bot_swap_weapon(bot_id)` -> returns `(ok, reason)` — Roguelite zero-autopilot `bandolier` swap to secondary primary weapon (`+ swap_strike` spread window)
- `cmd.bot_pickup_weapon(bot_id)` -> returns `(ok, reason)` — Roguelite zero-autopilot `bandolier` pickup of nearby dropped weapon into secondary slot
- `cmd.eval_concealment(x, y, z, yaw [, weapon, crouch, tucked, respect_closed_doors])` — pure static/door geometry check (`<= 16` calls per hook) returning `{ valid, weapon, weapon_length_cm, crouch, tucked, floor_z, muzzle = { x, y, z }, hitbox_sectors, weapon_sectors, hitbox_sector_dists ({ angle_deg, clear_dist_cm }), weapon_sector_dists ({ angle_deg, clear_dist_cm }), hitbox_doors, weapon_doors, hitbox_zones, weapon_zones }` (with zero hidden enemy leakage)
- `cmd.raycast(x1, y1, z1, x2, y2, z2)` — budgeted `Simple Collision` line trace strictly against `WorldStatic` + `TacticalDoor` actors (`<= 16` calls per hook, `<= 64` calls/sec, `max_dist_cm = 4000`, zero Pawn/hidden-entity leakage) returning `{ hit, dist_cm, x, y, z, nx, ny, nz, surface_type ("world_static"|"door"|""), door_id }` or `(false, "budget_exceeded")` / `(false, "invalid_args")`
- `cmd.set_bot_combat(bot_id_or_all, "pin" | "aimed" | "assault" | "hold_fire" | "normal" [, sec])` — `"hold_fire"` (aliases: `"holdfire"`, `"stealth"`) keeps tracking and obeys `bot_crouch`/`bot_move` silently without firing until `sec` expires or another profile / `bot_suppress` is issued
- `cmd.set_bot_priorities(bot_id_or_all, { channel = weight, ... })` -> returns `(ok, reason)` — overrides per-bot tactical priority weights (`0..100`, `0` disables channel; accepts single `bot_id` or `"all"`). See Section 5 for defaults and conflict rules.
- `cmd.reset_bot_priorities([bot_id_or_all])` -> returns `ok` — resets priority weights back to engine defaults (default `"all"`).
- `cmd.set_aimed_slots(slots)` — integer `1..5` simultaneous aimed bots targeting the player

### Compound Maneuvers & Room Breach Constructors
- `cmd.group_flash_breach(suppressor_ids, breacher_ids, x, y, z)`
- `cmd.group_pin_and_flank(pin_ids, flank_ids, x, y, z [, flank_x, flank_y, flank_z])`
- `cmd.group_crossfire(left_ids, right_ids, x, y, z)`
- `cmd.group_smoke_push(smoker_ids, rusher_ids, smoke_x, smoke_y, smoke_z, dest_x, dest_y, dest_z)`
- `cmd.group_room_breach(room_id, { {door=id, mode="explosive_breach"|"feint_c2"|"quiet_open"|"throw_flash"|"throw_smoke"|"throw_decoy"|"grenade_and_push"|"hold_outside"|"rear_guard", delay_s=0.0, decoy_profile="footsteps", decoy_delay_s=0.0, crouch_silent=false, bots={...}}, ... })` *(when `crouch_silent=true`, bots stage/enter crouched and silent: `~1.8 m` muffled audio, inaudible through walls, no minimap ping)*

### Tactical Doors, Locks, Fortress & Stimulus Overrides
- `cmd.door_action(door_id, "open" | "close" | "lock" | "force_lock" | "unlock" | "arm_breach" | "explosive_breach" | "feint_c2" | "breach")` -> returns `(ok, reason)` — outside Fortress: max 2 funnel locks, `force_lock` respects cooldowns (`12 s` door / `20 s` Silent Breach) and wedges, sealing a room auto-escalates to `16 s` pre-Extraction / `10 s` Extraction RoomLockdown, and `close` respects remote-close cooldowns (`10 s` player open, `12 s` overheat/force-unlock, `20 s` Silent Breach) and doorway occupancy. Player-override doors (`locked_by_player_override = true`) reject AI `open`/`close`/`lock`/`force_lock`/`unlock` (`door_locked_by_player_override`). All AI breach actions (`arm_breach`, `explosive_breach`, `breach`) require a living active bot physically within `<= 260 cm` 2D & `|dZ| <= 180 cm` (`no_bot_in_breach_reach_260cm`) and arm a physical C2 charge.
- `cmd.bot_door(bot_id, door_id, "open" | "close")` -> returns `(ok, reason)` — orders a specific living active bot to open or close `door_id` when physically within `<= 220 cm` 2D & `|dZ| <= 180 cm`.
- `cmd.lock_room(room_id, lock_bool)` -> returns `(ok, info)` where `info = { room_id, lock, windup_s, blocks_active_defuser, friendly_bots_inside }` — non-Fortress `true` triggers a `1.2 s` audible/HUD windup before sealing; cannot re-trigger while winding up or active; manually cancelling a pending windup (`false`) applies a `4.0 s` circuit cooldown; `16 s` pre-Extraction / `10 s` Extraction overheat -> `25 s` unified circuit cooldown on any release; pauses Round/Extraction timers in `urban_escape` while a living attacker is sealed inside.
- `cmd.set_ai_fortress(enabled_bool, room_id [, door_ids_table_or_csv])` — single-room Bunker Fortress mode before Extraction (`room_id` required when `enabled=true`, requires `>= 1` living defender and `0` living players inside `room_id`; no mandatory King anchor; max `5` doors belonging to `room_id`; switching room unlocks previous with `2.5 s` windup; disabled during Extraction or when no defenders remain; respects wedges and `20 s` Silent Breach immunity; terminals completely decoupled [`18 s` hack]; directly grants `$450` Breach Credit on seal for Field Breach Shop `[B]` with `C2`/`Fake C2`/`Silent Breach`/`Flash`/`Smoke`, no Lite protocols; defenders open doors via `cmd.bot_door`). Player `Medkit` use emits `heard_intel` with `subkind="medkit"`.
- `cmd.set_stimulus_override(stimulus, reaction [, actor_id, squad_role, duration_s, persist_bool, reason])` — `reaction`: `"default"` | `"hold_angle"` (no turn/shout, preserves `heard_intel[]`) | `"ignore"` (suppresses reaction and `heard_intel[]`) | `"alert_only"` | `"investigate_cautious"` | `"aggressive_push"`
- `cmd.clear_stimulus_overrides([actor_id, squad_role, stimulus])`

### Directive & Debug Log
- `cmd.set_directive(name)` — sets the live HUD directive label
- `cmd.log(msg)` — logs a diagnostic line to the engine log and records a `lua_log` entry in `lua_logs[]` and round report `events[]` (no silent time-interval drop; capped at `40` per round)

---

## 5. Bot Action Priority & Conflict Resolution Specification

Every bot has `8` overridable priority channels (`0..100`, `0` = disabled). Priorities reset to engine defaults at the start of every round and can be tuned anytime via Lua (`cmd.set_bot_priorities`, `cmd.reset_bot_priorities`) or MCP (`set_bot_priorities`, `bot_command(action="set_priorities"|"reset_priorities")`).

| Channel | Default | Controls |
|---|---:|---|
| `grenade_escape` | `100` | Autonomous fleeing from spotted/heard live grenades |
| `combat` | `90` | Engaging visible enemies in LOS (firing, focusing threats) |
| `defuse` | `75` | Moving to and channeling terminal disarm (`2.6 s` within `320 cm`) |
| `suppression` | `65` | Blind suppressive fire (`cmd.bot_suppress`) |
| `movement` | `60` | Sovereign move/sprint orders (`cmd.bot_move`, `cmd.bot_move_zone`, `cmd.bot_advance`) |
| `hold_look` | `55` | Position hold (`cmd.bot_stop`) and look locks (`cmd.bot_look`) |
| `cover` | `50` | Cover orders (`cmd.bot_take_cover`, `cmd.bot_take_cover_node`), autonomous `CoverFinderComponent` cover search, CS-combat defensive strafing/kiting |
| `investigation` | `20` | Autonomous acoustic turns, stimulus auto-moves, and `TickSearchForTarget` |

*(Accepted aliases in `set_bot_priorities`: `grenade`, `suppress`, `move`, `hold`/`look`, `investigate`.)*

### Conflict Resolution Rules
1. **Pause-and-resume (`combat > movement` / `defuse` / `cover`)**:
   - When a bot sees a live enemy in LOS (not `hold_fire`, not flash-blinded, not blocked by `hold_look > combat`) and `combat` strictly exceeds the active move/defuse/cover channel, it pauses the sprint/defuse channel (resetting defuse channel progress and emitting `defuse_interrupted` with `reason = "preempted_by_combat"` once on transition from `defusing`), stops to fight the enemy, and automatically resumes the unexpired order once contact ends.
   - When `movement >= combat`, `defuse >= combat`, or `cover >= combat`, the bot sticks the sprint/defuse/cover move without pausing for combat.
2. **Explicit Lua/MCP commands always override `defuse`**:
   - Hardcoded rejections on active defusers are removed. Issuing `bot_move`, `bot_take_cover`, `bot_take_cover_node`, `bot_suppress`, `bot_stop`, or compound maneuvers on an active defuser cleanly cancels the defuse (`defuse_interrupted` with `reason = "preempted_by_<channel>"`) and executes the new command. Non-cancelling modifiers (`bot_crouch`, `bot_look`, `bot_tuck_weapon`, `set_bot_combat`) apply directly.
3. **Autonomous behaviors obey priorities**:
   - `grenade_escape` only interrupts an active action when `grenade_escape > active_priority` (and `grenade_escape > 0`). Explicit move/suppress commands with priority `>= grenade_escape` cancel an active escape.
   - `investigation` only reacts autonomously (turn/search/move) when `investigation > active_priority` (while `heard_intel[]` reporting remains active for fog-of-war awareness).
   - `suppression` continues under threat only when `suppression >= combat`; otherwise `combat` interrupts it (`preempted_by_combat`).
   - `hold_look` holds facing through enemy contact when `force_bool=true` or `hold_look > combat`; `bot_stop` resists CS-combat strafing/kiting when `hold_look >= cover`.
4. **Non-overridable physical invariants**:
   - Death, incapacitation, buy-menu freeze, knockback, explosion stun, knockdown, capture/launch, shove stun, flinch.
   - Flash blindness (`flashed`) and concussion (`concussed` blocks sprint).
   - Weapon mechanics (magazine, reload timing, burst cooldown, `0.22 s` `LowReady` raise delay, grenade throw animation/cooldown, aim-error and muzzle-clearance checks).
   - Fog of war and human reaction delays (`PerceptionDelay`, `0.20 s` flash look delay, `0.45 s` noise report delay, `0.25..0.60 s` grenade react delay).
   - Physical collision and navmesh reachability.

### Telemetry Fields (`ctx.bots[]` and `get_situation().bots[]`)
- `bot.priorities` — table of all `8` current channel weights.
- `bot.active_priority` — numeric priority of the currently active channel.
- `bot.active_action` — `"idle" | "grenade_escape" | "combat" | "defuse" | "suppression" | "movement" | "hold_look" | "cover" | "investigation"`.
- `bot.interrupted_action` — last interrupted channel name (or `""`).
- `bot.last_interrupt_reason` — reason string (e.g. `"preempted_by_combat"`, `"preempted_by_grenade_escape"`, `"preempted_by_movement"`, `"knockback"`).

### Example Presets
```lua
-- Last-second disarm: stick defuse through gunfire & grenades
cmd.set_bot_priorities(defuser_id, { defuse = 100, combat = 50, grenade_escape = 40 })

-- Extraction denial: sprint straight to exit pad without stopping to duel
cmd.set_bot_priorities(denier_id, { movement = 95, combat = 60, investigation = 0 })

-- Silent flank: ignore noises, keep moving quietly
cmd.set_bot_priorities(flanker_id, { movement = 85, investigation = 0, combat = 60 })

-- Restore engine defaults
cmd.reset_bot_priorities(defuser_id)
```

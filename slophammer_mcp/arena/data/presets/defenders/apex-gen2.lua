-- APEX Gen-2 Dual-Mode Tactical Playbook (urban_escape + tactical_manhunt)
-- Evolved from APEX Gen-1 + match_002 cross-round tactical lessons on L_UrbanEscape_Quarter (Lua 5.4)

local CFG = {
  directive_ue = "APEX: Iron Vice v2",
  directive_mh = "APEX: Pinch Sweep v2",
  aimed_slots_default = 5,             -- always maximize aimed-fire slots from t=0
  -- Anchors & King safety
  king_anchor_cover = "cov_242_2",     -- Room_CT central 3-exit full-height hub
  king_fallback_north = "cov_204_1",   -- Room_Church (when threat is A/Mid/South)
  king_fallback_south = "cov_271_1",   -- Room_Library East (when threat is B/Banana/North)
  king_danger_dist_cm = 2100,
  -- 11-door outer perimeter tripwire (urban_escape only; Manhunt doors start closed)
  enable_perimeter_door_tripwire = true,
  door_friendly_ignore_cm = 320,
  -- Dynamic early-warning lane reinforcement
  enable_lane_lean = true,
  lane_lean_duration_s = 28.0,
  -- Iron Hold outer containment & anti-conga-line rules
  choke_death_contain_limit = 1,
  zone_death_contain_limit = 1,        -- stop pushing any zone after 1 death
  combat_advance_dist_cm = 1900,       -- weapon-up bot_advance inside 19m (never sprint-feed)
  retake_sprint_dist_cm = 1150,        -- sprint escorts ahead of distant terminal defuser outside 11.5m
  -- Locks, traps & endgame Fortress
  enable_auto_lock_room = true,
  enable_longhall_tripwire_lock = true,-- trap Room_LongHall2F on TD_S26 tripwire before Balcony2F exit
  enable_funnel_locks = true,
  lock_room_max_doors_ue = 3,          -- never lock 4-5 door halls (Room_Ruins/Room_Boiler) in UE
  lock_room_min_nearby_bots = 2,
  lock_room_in_extraction = false,
  fortress_when_both_secured = true,   -- zero Breach-Shop downside once A & B are both SECURED
  -- Anti-SONAR solo/duo King evasion & second-wave interior door sealing
  enable_sonar_kite = true,
  sonar_kite_period_s = 9.0,
  sonar_door_close_cd_s = 20.0,
  -- Deception & stealth
  fake_c2_ignore_after = 1,
  decoy_ignore_after = 1,
  silent_flank_enabled = true,
  silent_flank_dist_min = 700,
  silent_flank_dist_max = 1850,
  -- Utility & endgame clamp
  grenade_max_contact_age_s = 4.5,
  grenade_min_dist_cm = 380,
  grenade_max_dist_cm = 2650,
  grenade_team_cd_s = 2.5,
  ally_blast_safe_cm = 420,
  wounded_hp_threshold = 55,
  endgame_clamp_hp = 70,               -- pair King + remaining escort(s) to trade 2v1/3v1
  extraction_save_when_hopeless = false,
  -- Tactical Manhunt
  manhunt_lock_min_bots = 2,
  manhunt_door_open_dist_cm = 210,
  manhunt_door_dz_max_cm = 165,
}

local ZONES = {
  Q1_Start      = { x = 2400, y = 8200, z = 100 },
  Q1_B_Tunnel   = { x = 5350, y = 5300, z = 420 },
  Q1_B_Depot    = { x = 5500, y = 2200, z = 570 },
  Q1_CT         = { x = 9400, y = 2900, z = 500 },
  Q1_Mid        = { x = 6750, y = 8000, z = 420 },
  Q1_A_Approach = { x = 4600, y = 9650, z = 300 },
  Q1_Skybridge  = { x = 7600, y = 9850, z = 720 },
  Q1_A_Metro    = { x = 9900, y = 8300, z = 570 },
}

local TERMINALS = {
  A = { id = "A", zone = "Q1_A_Metro", room = "Room_SiteA", x = 9650, y = 7620, z = 555, covers = { "cov_679_1", "cov_575_2", "cov_547_2" } },
  B = { id = "B", zone = "Q1_B_Depot", room = "Room_SiteB", x = 4740, y = 2300, z = 555, covers = { "cov_199_1", "cov_204_1", "cov_197_1" } },
}

local EXITS = {
  EXT_APTS = {
    id = "EXT_APTS", zone = "Q1_Skybridge", x = 9440, y = 10280, z = 705,
    overwatch = { "cov_667_1", "cov_551_1", "cov_679_1", "cov_575_2" },
    funnel_door = "TD_S26_LongHall_West",
  },
  EXT_CHURCH = {
    id = "EXT_CHURCH", zone = "Q1_B_Depot", x = 6220, y = 320, z = 555,
    overwatch = { "cov_204_1", "cov_179_2", "cov_199_1", "cov_206_1" },
    funnel_door = "TD_S02_SiteB_Church",
  },
}

local CAM_INFO = {
  cam_q_banana = { zone = "Q1_B_Tunnel", x = 6965, y = 2940, z = 555, lean = "B" },
  cam_q_mid    = { zone = "Q1_Mid",      x = 7970, y = 9220, z = 500, lean = "A" },
  cam_q_site_a = { zone = "Q1_A_Metro",  x = 10815, y = 8290, z = 560, lean = "A" },
}

-- 11 outer attacker-facing doors closed at t=0 in urban_escape (CT->A & CT->B remain open)
local PERIMETER_CLOSE_DOORS = {
  "TD_S11_Banana_Entry",
  "TD_S07_Banana_Mid",
  "TD_S14_Mid_Boiler",
  "TD_S19_AltMid_Boiler",
  "TD_S18_LongHall2F_West",
  "TD_S15_Short_Porch",
  "TD_S13_TApts_North",
  "TD_S22_AltMid_Midway",
  "TD_S26_LongHall_West",
  "TD_S20_Balcony2F_East",
  "TD_S16_SiteA_South",
}

-- Interior barrier doors closed behind solo/duo King during enemy SONAR/Promotion
local SONAR_BARRIER_DOORS = {
  "TD_S08_CT_Arch",
  "TD_S09_Library_South",
  "TD_S10_Arch_Mid",
  "TD_S27_Speedway_West",
  "TD_S06_Ruins_CT_South",
  "TD_S04_Ruins_CT_North",
}

-- Doors whose opening signals a committed lane execute (TD_S11 intentionally excluded to resist Banana fakes)
local DOOR_LEAN = {
  TD_S07_Banana_Mid         = "B",
  TD_S05_SiteB_Construction = "B",
  TD_S02_SiteB_Church       = "B",
  TD_S14_Mid_Boiler         = "A",
  TD_S19_AltMid_Boiler      = "A",
  TD_S18_LongHall2F_West    = "A",
  TD_S15_Short_Porch        = "A",
  TD_S22_AltMid_Midway      = "A",
  TD_S26_LongHall_West      = "A",
  TD_S20_Balcony2F_East     = "A",
  TD_S16_SiteA_South        = "A",
  TD_S12_SiteA_East         = "A",
}

local DOOR_FALLBACK = {
  TD_S11_Banana_Entry       = { x = 4980,  y = 6850,  z = 345, zone = "Q1_B_Tunnel",   room = "Room_Banana" },
  TD_S07_Banana_Mid         = { x = 5610,  y = 4590,  z = 475, zone = "Q1_B_Tunnel",   room = "Room_Ruins" },
  TD_S05_SiteB_Construction = { x = 6250,  y = 2660,  z = 555, zone = "Q1_B_Depot",    room = "Room_SiteB" },
  TD_S02_SiteB_Church       = { x = 5850,  y = 1410,  z = 555, zone = "Q1_B_Depot",    room = "Room_Church" },
  TD_S01_Church_East        = { x = 6990,  y = 800,   z = 480, zone = "Q1_B_Depot",    room = "Room_Church" },
  TD_S03_Construction_East  = { x = 7700,  y = 1650,  z = 480, zone = "Q1_CT",         room = "Room_Construction" },
  TD_S04_Ruins_CT_North     = { x = 8620,  y = 2250,  z = 480, zone = "Q1_CT",         room = "Room_Ruins" },
  TD_S06_Ruins_CT_South     = { x = 9030,  y = 2830,  z = 480, zone = "Q1_CT",         room = "Room_CT" },
  TD_S27_Speedway_West      = { x = 8774,  y = 4580,  z = 480, zone = "Q1_CT",         room = "Room_Library" },
  TD_S08_CT_Arch            = { x = 10610, y = 4540,  z = 480, zone = "Q1_CT",         room = "Room_CT" },
  TD_S09_Library_South      = { x = 10570, y = 5430,  z = 555, zone = "Q1_A_Metro",    room = "Room_Library" },
  TD_S10_Arch_Mid           = { x = 9270,  y = 5520,  z = 555, zone = "Q1_A_Metro",    room = "Room_Library" },
  TD_S14_Mid_Boiler         = { x = 6770,  y = 8530,  z = 375, zone = "Q1_Mid",        room = "Room_Boiler" },
  TD_S19_AltMid_Boiler      = { x = 6250,  y = 9620,  z = 350, zone = "Q1_Mid",        room = "Room_Boiler" },
  TD_S18_LongHall2F_West    = { x = 7080,  y = 9580,  z = 705, zone = "Q1_Skybridge",  room = "Room_DarkRoom2F" },
  TD_S15_Short_Porch        = { x = 7760,  y = 9200,  z = 705, zone = "Q1_Skybridge",  room = "Room_DarkRoom2F" },
  TD_S13_TApts_North        = { x = 3290,  y = 8350,  z = 310, zone = "Q1_A_Approach", room = "Room_TAptsStair" },
  TD_S22_AltMid_Midway      = { x = 5520,  y = 10010, z = 380, zone = "Q1_A_Approach", room = "Room_AptsEntry" },
  TD_S26_LongHall_West      = { x = 7920,  y = 10110, z = 705, zone = "Q1_Skybridge",  room = "Room_LongHall2F" },
  TD_S20_Balcony2F_East     = { x = 9820,  y = 9780,  z = 705, zone = "Q1_A_Metro",    room = "Room_LongHall2F" },
  TD_S12_SiteA_East         = { x = 10090, y = 8040,  z = 555, zone = "Q1_A_Metro",    room = "Room_SiteA" },
  TD_S16_SiteA_South        = { x = 9550,  y = 8850,  z = 555, zone = "Q1_A_Metro",    room = "Room_SiteA" },
}

-- { base_dmg, armor_pen, range_mod } per 10-weapon CS2 arsenal
local WEAPON_STATS = {
  x13      = { 28, 0.62, 0.91 },
  x18      = { 22, 0.72, 0.85 },
  dgl50    = { 39, 0.76, 0.91 },
  rc425    = { 42, 0.91, 0.94 },
  mps5     = { 26, 0.62, 0.86 },
  strikerv = { 31, 0.66, 0.80 },
  pdw90    = { 25, 0.72, 0.86 },
  aksu     = { 29, 0.74, 0.94 },
  urgi     = { 33, 0.72, 0.97 },
  spear    = { 39, 0.84, 0.98 },
}

-- ALL FULL-HEIGHT (low=False) flash-proof spaced anchors verified in map_data.json
-- Supports both semantic role names and Meridian legacy aliases
local ROLE_CANON = {
  king = "king", jade = "king",
  site_a_anchor = "site_a_anchor", opal = "site_a_anchor",
  site_b_anchor = "site_b_anchor", quartz = "site_b_anchor",
  mid_controller = "mid_controller", onyx = "mid_controller",
  flanker = "flanker", indigo = "flanker",
  support = "support", lime = "support",
  roamer = "roamer", amber = "roamer",
}

local ROLE_COVER_BASE = {
  king           = "cov_242_2", -- Room_CT hub (full-height, 3 exits)
  site_a_anchor  = "cov_679_1", -- Room_SiteA deep NE corner (full-height, watches TD_S16 & Q1_A_Metro)
  flanker        = "cov_575_2", -- Q1_A_Metro East off-angle (full-height, 90-deg crossfire on TD_S12)
  mid_controller = "cov_283_2", -- Room_Library elevated z=557 (full-height, watches TD_S10_Arch_Mid)
  site_b_anchor  = "cov_199_1", -- Room_SiteB North (full-height, watches TD_S05 & Term B)
  support        = "cov_204_1", -- Room_Church (full-height, flash-separated B trade & EXT_CHURCH)
  roamer         = "cov_256_1", -- Room_Ruins East (full-height, deeper TD_S04 crossfire linking CT & B)
}

-- Early-warning dynamic shift when Mid/A/Skybridge triggers (keeps Site B anchored by site_b_anchor)
local ROLE_COVER_LEAN_A = {
  king           = "cov_242_2",
  site_a_anchor  = "cov_679_1",
  flanker        = "cov_575_2",
  mid_controller = "cov_547_2", -- Q1_A_Metro SE (10m from Term A: instant 3-bot A crossfire & utility!)
  roamer         = "cov_283_2", -- Room_Library z=557 watching TD_S10_Arch_Mid
  support        = "cov_271_1", -- Room_Library East watching TD_S09_Library_South
  site_b_anchor  = "cov_199_1", -- stays pinned on Site B against fakes
}

-- Early-warning dynamic shift when deep Banana/B triggers (keeps Site A anchored by site_a_anchor)
local ROLE_COVER_LEAN_B = {
  king           = "cov_271_1", -- Room_Library East (proactive King evac out of Banana->CT corridor)
  site_b_anchor  = "cov_199_1",
  support        = "cov_204_1",
  mid_controller = "cov_206_1", -- Room_Construction watching TD_S03 (instant 4-bot B wall!)
  roamer         = "cov_256_1", -- Room_Ruins East watching TD_S04 (trades with flanker & mid_controller)
  flanker        = "cov_238_1", -- Room_CT West backing up Ruins/CT (TD_S06)
  site_a_anchor  = "cov_679_1", -- stays pinned on Site A against fakes
}

local SLOT_FALLBACK_COVER = {
  "cov_242_2", "cov_679_1", "cov_199_1", "cov_283_2", "cov_575_2", "cov_204_1", "cov_256_1"
}

local SONAR_KITE_NORTH = { "cov_204_1", "cov_206_1", "cov_238_1" } -- Church / Construction / CT West
local SONAR_KITE_SOUTH = { "cov_575_2", "cov_271_1", "cov_679_1" } -- A-East / Library East / Site A NE

local ST = {}

local function dist2d(x1, y1, x2, y2)
  local dx = (x1 or 0) - (x2 or 0)
  local dy = (y1 or 0) - (y2 or 0)
  return math.sqrt(dx * dx + dy * dy)
end

local function bot_id_of(b)
  if not b then return nil end
  return b.id or b.bot_id
end

local function is_king_bot(b)
  if not b then return false end
  return b.is_king == true or b.is_commander == true or b.role == "king" or b.role == "jade"
end

local function canon_role(b)
  if is_king_bot(b) then return "king" end
  local r = (b and b.role) or ""
  return ROLE_CANON[r] or r
end

local function is_engaged_in_duel(b)
  return b and (b.sees_enemy == true or b.is_shooting == true)
end

local function reset_state(ctx)
  local round_num = (ctx and (ctx.match_round or ctx.round_number)) or 1
  ST = {
    initialized = true,
    mode = (ctx and ctx.mode) or "urban_escape",
    round_num = round_num,
    est_hp = 100.0,
    armor_prior = (round_num <= 1) and 0.55 or 0.85,
    last_exposure = { profile = "upper", duration_s = 0, t = -99 },
    threat = nil,
    lane_lean = nil,
    lane_lean_t = -99,
    bot_cmd = {},
    zone_deaths = {},
    tripwire_armed = false,
    tripwire_tripped = {},
    last_maneuver_t = -99,
    last_grenade_t = -99,
    last_cctv_t = -99,
    last_lock_t = -99,
    last_funnel_t = -99,
    longhall_trap_t = -99,
    smoke_cleared_t = -99,
    fake_c2_count = 0,
    decoy_count = 0,
    override_fake_c2 = false,
    override_decoy = false,
    active_exit_id = (ctx and ctx.active_extraction_id) or "",
    extraction_active = (ctx and ctx.extraction_active == true) or false,
    extraction_strat_set = false,
    manhunt_released = false,
    door_action_cd = {},
  }
end

local function ensure_state(ctx)
  if not ST or not ST.initialized then
    reset_state(ctx)
  end
  if ctx and ctx.mode then
    ST.mode = ctx.mode
  end
  ST.zone_deaths = ST.zone_deaths or {}
  ST.tripwire_tripped = ST.tripwire_tripped or {}
  ST.door_action_cd = ST.door_action_cd or {}
end

local function can_issue(bid, key, now, cd)
  local rec = ST.bot_cmd[bid]
  if not rec then return true end
  if rec.key ~= key then return true end
  return (now - rec.t) >= (cd or 4.0)
end

local function mark_issue(bid, key, now)
  ST.bot_cmd[bid] = { key = key, t = now }
end

-- Active-gunfight guard: never cancel a bot's live firing stance unless force=true
local function issue_cover_node(b, node_id, now, hold_s, cd, force)
  if not b or not node_id then return false end
  if not force and is_engaged_in_duel(b) then return false end
  local bid = bot_id_of(b)
  local key = "cov:" .. tostring(node_id)
  if can_issue(bid, key, now, cd or 6.0) then
    cmd.bot_take_cover_node(bid, node_id, hold_s or 8.0)
    mark_issue(bid, key, now)
    return true
  end
  return false
end

local function issue_move(b, x, y, z, sprint, now, key, hold_s, cd, force)
  if not b then return false end
  if not force and is_engaged_in_duel(b) then return false end
  local bid = bot_id_of(b)
  if can_issue(bid, key, now, cd or 3.5) then
    cmd.bot_move(bid, x, y, z, sprint == true, hold_s or 5.0)
    mark_issue(bid, key, now)
    return true
  end
  return false
end

-- Tactical combat movement: sprint only outside combat distance, weapon-up bot_advance inside 19m
local function issue_combat_move(b, x, y, z, now, key, hold_s, cd, force)
  if not b then return false end
  if not force and is_engaged_in_duel(b) then return false end
  local bid = bot_id_of(b)
  local d = dist2d(b.x, b.y, x, y)
  if d > CFG.combat_advance_dist_cm then
    return issue_move(b, x, y, z, true, now, key, hold_s or 4.5, cd or 3.0, force)
  end
  if can_issue(bid, key, now, cd or 3.0) then
    cmd.bot_advance(bid, x, y, z, hold_s or 4.0)
    mark_issue(bid, key, now)
    return true
  end
  return false
end

local function set_lane_lean(lane, now)
  if not CFG.enable_lane_lean or not lane then return end
  if ST.lane_lean ~= lane then
    cmd.log("LANE_LEAN " .. tostring(lane))
  end
  ST.lane_lean = lane
  ST.lane_lean_t = now
end

local function active_lane_lean(now)
  if not ST.lane_lean then return nil end
  if (now - (ST.lane_lean_t or -99)) > CFG.lane_lean_duration_s then
    ST.lane_lean = nil
    return nil
  end
  return ST.lane_lean
end

local function set_threat(x, y, z, zone, room, now, conf, src)
  if not x or not y then return end
  local cur = ST.threat
  if cur then
    local age = now - cur.t
    if age < 3.5 and conf < cur.conf then
      return
    end
  end
  ST.threat = {
    x = x, y = y, z = z or 500,
    zone = zone or "",
    room = room or "",
    t = now,
    conf = conf or 1,
    src = src or "sensor",
  }
end

local function collect_bots(ctx)
  local alive = {}
  local king = nil
  local escorts = {}
  local bots = (ctx and ctx.bots) or {}
  for i = 1, #bots do
    local b = bots[i]
    local bid = bot_id_of(b)
    if b and bid and b.alive then
      alive[#alive + 1] = b
      if is_king_bot(b) then
        king = b
      else
        escorts[#escorts + 1] = b
      end
    end
  end
  return alive, king, escorts
end

local function sort_by_dist(list, tx, ty)
  local copy = {}
  for i = 1, #list do copy[i] = list[i] end
  table.sort(copy, function(a, b)
    return dist2d(a.x, a.y, tx, ty) < dist2d(b.x, b.y, tx, ty)
  end)
  return copy
end

local function is_protected_defuser(ctx, bid)
  if not ctx or not bid then return false end
  if ctx.defuser_bot_id ~= bid then return false end
  local ds = ctx.defuse_state or ""
  local blk = ctx.defuse_blocked_reason or ""
  return (ds == "moving" or ds == "defusing") and blk == ""
end

local function arm_perimeter_tripwires(ctx)
  if not CFG.enable_perimeter_door_tripwire then return end
  if (ctx and ctx.mode) == "tactical_manhunt" then return end
  if ST.tripwire_armed then return end
  for i = 1, #PERIMETER_CLOSE_DOORS do
    cmd.door_action(PERIMETER_CLOSE_DOORS[i], "close")
  end
  ST.tripwire_armed = true
end

local function lookup_door_pos(ctx, door_id)
  if not door_id or door_id == "" then return nil end
  local doors = (ctx and ctx.tactical_doors) or {}
  for i = 1, #doors do
    local d = doors[i]
    if d and d.id == door_id then
      return { x = d.x, y = d.y, z = d.z, zone = d.zone_b or d.zone_a or "", room = d.room or "" }
    end
  end
  return DOOR_FALLBACK[door_id]
end

local function any_friendly_near(alive, x, y, radius_cm)
  for i = 1, #alive do
    local a = alive[i]
    if dist2d(a.x, a.y, x, y) <= radius_cm then
      return true
    end
  end
  return false
end

local function both_terminals_secured(ctx)
  local doors = (ctx and ctx.doors) or {}
  local a_sec, b_sec = false, false
  for i = 1, #doors do
    local d = doors[i]
    if d and d.secured then
      if d.id == "A" then a_sec = true end
      if d.id == "B" then b_sec = true end
    end
  end
  return a_sec and b_sec
end

local function active_hack_room(ctx)
  local doors = (ctx and ctx.doors) or {}
  for i = 1, #doors do
    local d = doors[i]
    if d and (d.hacking or d.status == "hacking") then
      local t = TERMINALS[d.id]
      return t and t.room or nil
    end
  end
  return nil
end

local function update_threat_from_sensors(ctx, now)
  -- 1. Direct visual contacts (Confidence 3)
  local contacts = (ctx and ctx.contacts) or {}
  local best_c = nil
  for i = 1, #contacts do
    local c = contacts[i]
    if c and c.x and c.y then
      local age = tonumber(c.age_s) or 99
      if c.seen_now or age <= 4.0 then
        if not best_c or age < (tonumber(best_c.age_s) or 99) then
          best_c = c
        end
      end
    end
  end
  if best_c then
    local age = tonumber(best_c.age_s) or 0
    set_threat(best_c.x, best_c.y, best_c.z, best_c.zone, "", now - age, 3, best_c.source or "sight")
    if best_c.zone == "Q1_A_Metro" or best_c.zone == "Q1_Skybridge" or best_c.zone == "Q1_Mid" then
      set_lane_lean("A", now)
    elseif best_c.zone == "Q1_B_Depot" then
      set_lane_lean("B", now)
    end
  end

  -- 2. Tactical rooms with confirmed hostiles
  local rooms = (ctx and ctx.tactical_rooms) or {}
  for i = 1, #rooms do
    local r = rooms[i]
    if r and (tonumber(r.known_hostiles_inside) or 0) > 0 then
      if ST.threat and (now - ST.threat.t) <= 3.0 and dist2d(ST.threat.x, ST.threat.y, r.x, r.y) <= 1400 then
        ST.threat.room = r.id
      else
        set_threat(r.x, r.y, r.z, "", r.id, now, 3, "room_sight")
      end
      break
    end
  end

  -- 3. Operational CCTV spotting (Confidence 3)
  local cctvs = (ctx and ctx.cctvs) or {}
  for i = 1, #cctvs do
    local cam = cctvs[i]
    if cam and cam.spotting and cam.operational and not cam.hacked then
      local z = cam.last_spotted_zone or cam.zone or ""
      local zc = ZONES[z]
      if zc then
        set_threat(zc.x, zc.y, zc.z, z, "", now, 3, "cctv")
      end
    end
  end

  -- 4. Heard intel (Confidence 1-2; filter decoys)
  local heard = (ctx and ctx.heard_intel) or {}
  for i = 1, #heard do
    local h = heard[i]
    if h and h.x and h.y then
      local age = tonumber(h.age_s) or 99
      local src = h.source or ""
      if src == "decoy" then
        if age <= 1.0 then
          ST.decoy_count = ST.decoy_count + 1
          if ST.decoy_count >= CFG.decoy_ignore_after and not ST.override_decoy then
            ST.override_decoy = true
            cmd.set_stimulus_override("decoy", "ignore", "*", "*", 0, true, "Ignore decoys")
          end
        end
      elseif age <= 3.5 then
        local conf = (src == "gunfire" or src == "explosion" or src == "breach_explosion" or src == "door_sound") and 2 or 1
        set_threat(h.x, h.y, h.z, h.zone, "", now - age, conf, src)
      end
    end
  end

  -- 5. Detect blast-cleared smoke (frag counter-smoke signal)
  local smokes = (ctx and ctx.active_smokes) or {}
  for i = 1, #smokes do
    local sm = smokes[i]
    if sm and sm.blast_cleared then
      ST.smoke_cleared_t = now
      break
    end
  end
end

local function record_hit_damage(ev)
  if not ev then return end
  local src = ev.source or "bullet"
  if src == "grenade" then
    ST.est_hp = math.max(5.0, ST.est_hp - 35.0)
    return
  end
  local w = WEAPON_STATS[ev.weapon or "x13"] or WEAPON_STATS.x13
  local base_dmg, ap, rmod = w[1], w[2], w[3]
  local d_cm = tonumber(ev.distance_cm) or 1200
  local range_steps = math.max(0, d_cm / 1270.0)
  local raw = base_dmg * (rmod ^ range_steps)
  local armor_mult = (1.0 - ST.armor_prior) + ST.armor_prior * ap
  local hs_mult = 1.0
  local le = ST.last_exposure
  if le and le.profile == "head_only" and (le.duration_s or 0) > 0.35 then
    hs_mult = 1.45
  end
  local est = math.min(50.0, raw * armor_mult * hs_mult)
  ST.est_hp = math.max(5.0, ST.est_hp - est)
end

local function ally_too_close(alive, skip_id, tx, ty, min_cm)
  for i = 1, #alive do
    local a = alive[i]
    local aid = bot_id_of(a)
    if aid ~= skip_id and dist2d(a.x, a.y, tx, ty) < min_cm then
      return true
    end
  end
  return false
end

local function exec_throw_cmd(bid, gt, want_type, tx, ty, tz)
  if gt == "frag" or want_type == "frag" then
    return cmd.bot_throw_frag(bid, tx, ty, tz)
  elseif gt == "flash" or want_type == "flash" then
    return cmd.bot_throw_flash(bid, tx, ty, tz)
  elseif gt == "smoke" or want_type == "smoke" then
    return cmd.bot_throw_smoke(bid, tx, ty, tz)
  end
  return cmd.bot_throw_grenade(bid, tx, ty, tz)
end

local function try_throw_utility(b, tx, ty, tz, alive, now, want_type, allow_while_seen)
  if not b or (tonumber(b.grenades) or 0) <= 0 then return false end
  if b.is_shooting == true then return false end
  if not allow_while_seen and b.sees_enemy == true then return false end
  if (now - ST.last_grenade_t) < CFG.grenade_team_cd_s then return false end
  local bid = bot_id_of(b)
  local gt = b.grenade_type or ""
  if want_type and gt ~= "" and gt ~= want_type then return false end
  local d = dist2d(b.x, b.y, tx, ty)
  if d < CFG.grenade_min_dist_cm or d > CFG.grenade_max_dist_cm then return false end
  if (gt == "frag" or want_type == "frag") and ally_too_close(alive, bid, tx, ty, CFG.ally_blast_safe_cm) then
    return false
  end
  local target_z = tz or 500
  local ok, reason = exec_throw_cmd(bid, gt, want_type, tx, ty, target_z)
  if not ok and (reason == "nav_z_mismatch" or reason == "trajectory_blocked") and b.z and math.abs(target_z - b.z) > 60 then
    ok = exec_throw_cmd(bid, gt, want_type, tx, ty, b.z)
  end
  if ok then
    ST.last_grenade_t = now
    cmd.log("UTIL_THROW " .. tostring(gt ~= "" and gt or want_type) .. " by=" .. tostring(canon_role(b)))
    return true
  end
  return false
end

local function try_throw_combat_util_from(candidates, tx, ty, tz, alive, now, allow_while_seen)
  if (now - ST.last_grenade_t) < CFG.grenade_team_cd_s then return false end
  local sorted = sort_by_dist(candidates, tx, ty)
  -- Prefer non-engaged allies first; Pass 2 reaches seeing-enemy bots not actively shooting
  for pass = 1, (allow_while_seen and 2 or 1) do
    local allow = (pass == 2)
    for i = 1, #sorted do
      if try_throw_utility(sorted[i], tx, ty, tz, alive, now, "frag", allow) then return true end
    end
    for i = 1, #sorted do
      if try_throw_utility(sorted[i], tx, ty, tz, alive, now, "flash", allow) then return true end
    end
  end
  return false
end

local function pan_cctvs_toward(ctx, zone_id, now)
  if not zone_id or zone_id == "" or (now - ST.last_cctv_t) < 3.0 then return end
  local cctvs = (ctx and ctx.cctvs) or {}
  for i = 1, #cctvs do
    local cam = cctvs[i]
    if cam and cam.operational and not cam.hacked and not cam.destroyed and not cam.jammed then
      local cid = cam.camera_id or cam.id
      if cid == "cam_q_banana" and (zone_id == "Q1_B_Tunnel" or zone_id == "Q1_B_Depot" or zone_id == "Q1_CT") then
        cmd.focus_cctv(cid, zone_id)
        ST.last_cctv_t = now
      elseif cid == "cam_q_mid" and (zone_id == "Q1_Mid" or zone_id == "Q1_A_Approach" or zone_id == "Q1_A_Metro") then
        cmd.focus_cctv(cid, zone_id)
        ST.last_cctv_t = now
      elseif cid == "cam_q_site_a" and (zone_id == "Q1_A_Metro" or zone_id == "Q1_Skybridge" or zone_id == "Q1_Mid") then
        cmd.focus_cctv(cid, zone_id)
        ST.last_cctv_t = now
      end
    end
  end
end

local function find_active_exit(ctx)
  local ezs = (ctx and ctx.extraction_zones) or {}
  for i = 1, #ezs do
    local ez = ezs[i]
    if ez and ez.active then
      local ref = EXITS[ez.id] or EXITS.EXT_CHURCH
      return {
        id = ez.id,
        zone = ez.zone or ref.zone,
        x = ez.x or ref.x,
        y = ez.y or ref.y,
        z = ez.z or ref.z,
        overwatch = ref.overwatch,
        funnel_door = ref.funnel_door,
      }
    end
  end
  local eid = (ctx and ctx.active_extraction_id) or ST.active_exit_id or ""
  if eid ~= "" and EXITS[eid] then
    return EXITS[eid]
  end
  return EXITS.EXT_CHURCH
end

local function try_room_lockdown_and_breach(ctx, hunters, now, is_manhunt)
  if not CFG.enable_auto_lock_room then return false end
  local lc = (ctx and ctx.lockdown_circuit) or {}
  if (lc.mode or "none") ~= "none" or (tonumber(lc.cooldown_remaining_s) or 0) > 0 then
    return false
  end
  if (now - ST.last_lock_t) < 8.0 then return false end

  local hack_rm = active_hack_room(ctx)
  local rooms = (ctx and ctx.tactical_rooms) or {}
  local max_doors = is_manhunt and 5 or CFG.lock_room_max_doors_ue
  local target_room = nil
  for i = 1, #rooms do
    local r = rooms[i]
    local skip_banana = (not is_manhunt) and r and r.id == "Room_Banana" and (ST.zone_deaths["Q1_B_Tunnel"] or 0) >= 1
    local skip_hack = (not is_manhunt) and r and hack_rm and r.id == hack_rm
    local dcnt = (r and tonumber(r.total_doors)) or 0
    if r and not skip_banana and not skip_hack
      and (tonumber(r.known_hostiles_inside) or 0) > 0
      and (tonumber(r.friendly_inside) or 0) == 0
      and dcnt >= 2 and dcnt <= max_doors
      and (tonumber(r.breached_doors) or 0) == 0
      and not r.has_wedged_door then
      target_room = r
      break
    end
  end
  if not target_room then return false end

  local near = {}
  local sorted = sort_by_dist(hunters, target_room.x, target_room.y)
  for i = 1, #sorted do
    local b = sorted[i]
    local bid = bot_id_of(b)
    if not is_protected_defuser(ctx, bid) and dist2d(b.x, b.y, target_room.x, target_room.y) <= 2500 then
      near[#near + 1] = b
    end
  end
  local min_needed = is_manhunt and CFG.manhunt_lock_min_bots or CFG.lock_room_min_nearby_bots
  if #near < min_needed then return false end

  if not is_manhunt and CFG.fortress_when_both_secured and not ctx.extraction_active and both_terminals_secured(ctx) then
    cmd.set_ai_fortress(true, target_room.id)
  else
    cmd.lock_room(target_room.id, true)
  end
  ST.last_lock_t = now

  local dids = target_room.door_ids or {}
  if #dids >= 2 then
    local b1 = bot_id_of(near[1])
    local b2 = bot_id_of(near[2])
    local assigns = {}
    if is_manhunt then
      assigns[1] = { door = dids[1], mode = "hold_outside", delay_s = 0.0, crouch_silent = false, bots = { b1 } }
      assigns[2] = { door = dids[2], mode = "grenade_and_push", delay_s = 5.1, crouch_silent = false, bots = { b2 } }
      if #near >= 3 then
        assigns[3] = { door = dids[1], mode = "quiet_open", delay_s = 5.2, crouch_silent = false, bots = { bot_id_of(near[3]) } }
      end
    else
      assigns[1] = { door = dids[1], mode = "hold_outside", delay_s = 0.0, crouch_silent = false, bots = { b1 } }
      local m2 = ((tonumber(near[2].grenades) or 0) > 0) and "grenade_and_push" or "hold_outside"
      assigns[2] = { door = dids[2], mode = m2, delay_s = 1.6, crouch_silent = false, bots = { b2 } }
      if #near >= 3 then
        assigns[3] = { door = dids[1], mode = "explosive_breach", delay_s = 2.2, crouch_silent = false, bots = { bot_id_of(near[3]) } }
      end
    end
    cmd.group_room_breach(target_room.id, assigns)
    mark_issue(b1, "breach:" .. target_room.id, now)
    mark_issue(b2, "breach:" .. target_room.id, now)
    cmd.log("LOCK_BREACH " .. tostring(target_room.id))
  end
  return true
end

local function orient_overwatch_escorts(ctx, alive, tx, ty, tz, max_dist, limit, now)
  local sorted = sort_by_dist(alive, tx, ty)
  local count = 0
  for i = 1, #sorted do
    local b = sorted[i]
    local bid = bot_id_of(b)
    if bid and not is_king_bot(b) and not is_engaged_in_duel(b) and not is_protected_defuser(ctx, bid) then
      if dist2d(b.x, b.y, tx, ty) <= max_dist then
        cmd.set_bot_combat(bid, "aimed", 4.0)
        cmd.bot_look(bid, tx, ty, tz or 555, 4.0)
        mark_issue(bid, "ow_look", now)
        count = count + 1
        if count >= limit then break end
      end
    end
  end
end

-- Trap fast Room_LongHall2F rushes on TD_S26 tripwire before attacker clears Balcony2F East
local function try_longhall_tripwire_lock(ctx, alive, now)
  if not CFG.enable_longhall_tripwire_lock then return false end
  if (ctx and ctx.mode) == "tactical_manhunt" then return false end
  if not ctx or ctx.extraction_active or ctx.promotion_active then return false end
  if (now - ST.last_lock_t) < 8.0 or active_hack_room(ctx) then return false end
  local lc = ctx.lockdown_circuit or {}
  if (lc.mode or "none") ~= "none" or (tonumber(lc.cooldown_remaining_s) or 0) > 0 then
    return false
  end

  local balc_closed = false
  local doors = ctx.tactical_doors or {}
  for i = 1, #doors do
    local d = doors[i]
    if d and d.id == "TD_S20_Balcony2F_East" then
      balc_closed = (d.state == "closed")
      break
    end
  end
  if not balc_closed then return false end

  local rm = (ctx.tactical_room_by_id and ctx.tactical_room_by_id["Room_LongHall2F"]) or nil
  if not rm then
    local rooms = ctx.tactical_rooms or {}
    for i = 1, #rooms do
      if rooms[i] and rooms[i].id == "Room_LongHall2F" then rm = rooms[i]; break end
    end
  end
  if not rm or (tonumber(rm.friendly_inside) or 0) > 0 or (tonumber(rm.breached_doors) or 0) > 0 or rm.has_wedged_door then
    return false
  end

  cmd.lock_room("Room_LongHall2F", true)
  ST.last_lock_t = now
  ST.longhall_trap_t = now
  cmd.log("TRAP_LOCK Room_LongHall2F")
  orient_overwatch_escorts(ctx, alive, 9820, 9780, 705, 2600, 2, now)
  return true
end

local function try_endgame_king_fortress(ctx, alive, king, now)
  if not CFG.fortress_when_both_secured or ctx.extraction_active then return false end
  if #alive ~= 1 or not king then return false end
  if not both_terminals_secured(ctx) then return false end
  if (tonumber(ctx.round_time_remaining_s) or 99) > 22.0 then return false end
  local fort = (ctx and ctx.ai_fortress) or {}
  if fort.active then return false end

  local rooms = (ctx and ctx.tactical_rooms) or {}
  for i = 1, #rooms do
    local r = rooms[i]
    if r and (tonumber(r.friendly_inside) or 0) >= 1
      and (tonumber(r.known_hostiles_inside) or 0) == 0
      and (tonumber(r.total_doors) or 0) >= 2 and (tonumber(r.total_doors) or 0) <= 5
      and (tonumber(r.breached_doors) or 0) == 0 then
      cmd.set_ai_fortress(true, r.id)
      cmd.log("FORTRESS_BUNKER " .. tostring(r.id))
      return true
    end
  end
  return false
end

local function try_close_sonar_doors(ctx, alive, now)
  if not CFG.enable_sonar_kite or ctx.mode == "tactical_manhunt" then return end
  local doors = (ctx and ctx.tactical_doors) or {}
  local state_by_id = {}
  for i = 1, #doors do
    local d = doors[i]
    if d and d.id then state_by_id[d.id] = d end
  end
  for i = 1, #SONAR_BARRIER_DOORS do
    local did = SONAR_BARRIER_DOORS[i]
    local d = state_by_id[did]
    local last_t = ST.door_action_cd[did] or -99
    if d and d.state == "open" and (now - last_t) >= CFG.sonar_door_close_cd_s then
      if not any_friendly_near(alive, d.x, d.y, 350) then
        cmd.door_action(did, "close")
        ST.door_action_cd[did] = now
      end
    end
  end
end

local function handle_extraction(ctx, alive, now)
  if #alive == 0 then return end
  local ex = find_active_exit(ctx)
  local sorted = sort_by_dist(alive, ex.x, ex.y)

  if CFG.extraction_save_when_hopeless and #sorted == 1 and (tonumber(ctx.stipend_spent) or 0) == 0 then
    local sole = sorted[1]
    local w = sole.weapon or ""
    local expensive = (w == "spear" or w == "urgi" or w == "aksu" or w == "pdw90")
    if expensive and dist2d(sole.x, sole.y, ex.x, ex.y) > 3800 and ST.est_hp > 60 then
      if not ST.extraction_strat_set then
        cmd.set_extraction_strategy("save_hide")
        ST.extraction_strat_set = true
      end
      local hide_cov = (ex.id == "EXT_APTS") and "cov_204_1" or "cov_679_1"
      issue_cover_node(sole, hide_cov, now, 10.0, 8.0, false)
      return
    end
  end

  if not ST.extraction_strat_set then
    cmd.set_extraction_strategy("camp_exit")
    ST.extraction_strat_set = true
  end
  cmd.set_aimed_slots(CFG.aimed_slots_default)

  -- Bot 1: Pad Blocker (contests 250 cm extraction pad so [E] channel cannot complete)
  local anchor = sorted[1]
  local aid = bot_id_of(anchor)
  if dist2d(anchor.x, anchor.y, ex.x, ex.y) > 165 then
    issue_move(anchor, ex.x, ex.y, ex.z, true, now, "ext_pad:" .. ex.id, 4.0, 2.5, true)
  else
    if can_issue(aid, "ext_hold:" .. ex.id, now, 3.0) then
      cmd.bot_stop(aid, 3.0)
      cmd.bot_crouch(aid, true, 3.0)
      cmd.set_bot_combat(aid, "aimed", 3.5)
      if ST.threat and (now - ST.threat.t) <= 8.0 and not is_engaged_in_duel(anchor) then
        cmd.bot_look(aid, ST.threat.x, ST.threat.y, ST.threat.z, 3.0)
      end
      mark_issue(aid, "ext_hold:" .. ex.id, now)
    end
  end

  -- Bots 2..3: Exit Overwatch Crossfire
  local ow = ex.overwatch or {}
  for i = 2, math.min(#sorted, 3) do
    local b = sorted[i]
    local bid = bot_id_of(b)
    local cov = ow[i - 1]
    if cov then
      issue_cover_node(b, cov, now, 6.0, 4.5, false)
    else
      issue_combat_move(b, ex.x, ex.y, ex.z, now, "ext_sup:" .. ex.id, 4.0, 3.5, false)
    end
    cmd.set_bot_combat(bid, "aimed", 3.5)
  end

  -- Bots 4+: Cutoff / Silent Flank
  for i = 4, #sorted do
    local b = sorted[i]
    local bid = bot_id_of(b)
    if ST.threat and (now - ST.threat.t) <= 6.0 then
      local dt = dist2d(b.x, b.y, ST.threat.x, ST.threat.y)
      local silent = CFG.silent_flank_enabled and dt >= CFG.silent_flank_dist_min and dt <= CFG.silent_flank_dist_max
      cmd.bot_crouch(bid, silent, 4.0)
      issue_combat_move(b, ST.threat.x, ST.threat.y, ST.threat.z, now, "ext_cut:" .. tostring(ST.threat.zone), 4.0, 3.5, false)
    else
      local cov = ow[i - 1] or ow[1]
      if cov then
        issue_cover_node(b, cov, now, 6.0, 5.0, false)
      end
    end
  end

  if ST.threat and (now - ST.threat.t) <= CFG.grenade_max_contact_age_s then
    try_throw_combat_util_from(sorted, ST.threat.x, ST.threat.y, ST.threat.z, alive, now, false)
    if dist2d(ST.threat.x, ST.threat.y, ex.x, ex.y) <= 1300 then
      for i = 1, #sorted do
        if try_throw_utility(sorted[i], ex.x, ex.y, ex.z, alive, now, "smoke", false) then break end
      end
    end
  end

  if CFG.enable_funnel_locks and ex.funnel_door and (now - ST.last_funnel_t) >= 15.0 then
    local lc = (ctx and ctx.lockdown_circuit) or {}
    if (lc.mode or "none") == "none" and (tonumber(lc.cooldown_remaining_s) or 0) <= 0 then
      if ST.threat and dist2d(ST.threat.x, ST.threat.y, ex.x, ex.y) <= 2600 then
        cmd.door_action(ex.funnel_door, "lock")
        ST.last_funnel_t = now
      end
    end
  end
end

local function handle_terminal_hack(ctx, alive, king, escorts, now)
  local doors = (ctx and ctx.doors) or {}
  local hacked = nil
  for i = 1, #doors do
    local d = doors[i]
    if d and (d.hacking or d.status == "hacking") then
      hacked = d
      break
    end
  end
  if not hacked then return false end

  local term = TERMINALS[hacked.id] or { x = hacked.x, y = hacked.y, z = hacked.z, zone = hacked.zone, covers = {} }
  local tx, ty, tz = hacked.x or term.x, hacked.y or term.y, hacked.z or term.z
  set_lane_lean(hacked.id, now)
  local sorted_esc = sort_by_dist(escorts, tx, ty)
  local ds = (ctx and ctx.defuse_state) or "idle"
  local blk = (ctx and ctx.defuse_blocked_reason) or ""
  local cur_def = (ctx and ctx.defuser_bot_id) or ""

  -- Pre-defuse smoke from ANY alive non-shooting bot in range (including King)
  for i = 1, #alive do
    if try_throw_utility(alive[i], tx, ty, tz, alive, now, "smoke", false) then break end
  end

  -- Proactive frag/flash onto hacked terminal / confirmed hacker
  if ST.threat and (now - ST.threat.t) <= 5.0 and dist2d(ST.threat.x, ST.threat.y, tx, ty) <= 2200 then
    try_throw_combat_util_from(alive, ST.threat.x, ST.threat.y, ST.threat.z, alive, now, true)
  else
    try_throw_combat_util_from(alive, tx, ty, tz, alive, now, true)
  end

  -- Backup defuser push if engine defuser is blocked or unassigned
  local assigned_backup = nil
  if cur_def == "" or ds == "blocked" or blk ~= "" then
    for i = 1, #sorted_esc do
      local b = sorted_esc[i]
      local bid = bot_id_of(b)
      if bid ~= cur_def or blk ~= "" then
        issue_move(b, tx, ty, tz, true, now, "defuse_push:" .. tostring(hacked.id), 4.0, 2.0, false)
        assigned_backup = bid
        break
      end
    end
  end

  -- Synchronized Retake Wave: sprint escorts ahead of defuser outside 11.5m & converge with flash/pinch
  local guards = {}
  for i = 1, #sorted_esc do
    local b = sorted_esc[i]
    local bid = bot_id_of(b)
    if bid ~= cur_def and bid ~= assigned_backup then
      guards[#guards + 1] = b
    end
  end

  if #guards >= 2 and (now - ST.last_maneuver_t) >= 6.5 then
    local g1 = bot_id_of(guards[1])
    local flank_ids = { bot_id_of(guards[2]) }
    local has_flash = false
    for i = 1, #guards do
      local g = guards[i]
      if (tonumber(g.grenades) or 0) > 0 and g.grenade_type == "flash" then
        has_flash = true
      end
    end
    if guards[3] then
      flank_ids[2] = bot_id_of(guards[3])
    end
    local aim_x = (ST.threat and (now - ST.threat.t) <= 4.0) and ST.threat.x or tx
    local aim_y = (ST.threat and (now - ST.threat.t) <= 4.0) and ST.threat.y or ty
    local aim_z = (ST.threat and (now - ST.threat.t) <= 4.0) and ST.threat.z or tz
    if has_flash then
      cmd.group_flash_breach({ g1 }, flank_ids, aim_x, aim_y, aim_z)
    else
      cmd.group_pin_and_flank({ g1 }, flank_ids, aim_x, aim_y, aim_z)
    end
    ST.last_maneuver_t = now
  end

  for i = 1, math.min(#guards, 3) do
    local b = guards[i]
    local bid = bot_id_of(b)
    cmd.set_bot_combat(bid, "assault", 3.5)
    local cov = term.covers and term.covers[i]
    local dist_t = dist2d(b.x, b.y, tx, ty)
    if dist_t > CFG.retake_sprint_dist_cm then
      issue_move(b, tx, ty, tz, true, now, "def_sprint:" .. tostring(hacked.id), 4.0, 2.0, false)
    elseif dist_t > 700 then
      issue_combat_move(b, tx, ty, tz, now, "def_escort:" .. tostring(hacked.id), 3.5, 2.0, false)
    elseif cov then
      issue_cover_node(b, cov, now, 5.0, 4.0, false)
    end
  end

  -- King joins retake clamp when <= 2 escorts remain (<= 3 alive total) and attacker is wounded or 1 escort left
  if king and not is_protected_defuser(ctx, bot_id_of(king)) then
    local kid = bot_id_of(king)
    if #escorts <= 1 or (#alive <= 3 and ST.est_hp <= CFG.endgame_clamp_hp) then
      cmd.set_bot_combat(kid, "assault", 3.5)
      issue_combat_move(king, tx, ty, tz, now, "king_clamp:" .. tostring(hacked.id), 4.0, 2.5, false)
    else
      local kcov = (hacked.id == "A") and CFG.king_fallback_north or CFG.king_fallback_south
      issue_cover_node(king, kcov, now, 8.0, 5.0, false)
    end
  elseif king and (now - ST.smoke_cleared_t) <= 2.5 then
    cmd.set_bot_combat(bot_id_of(king), "assault", 3.5)
  end

  pan_cctvs_toward(ctx, term.zone, now)
  return true
end

local function deploy_anchor_web(ctx, alive, now)
  local lean = active_lane_lean(now)
  local tbl = (lean == "A") and ROLE_COVER_LEAN_A or ((lean == "B") and ROLE_COVER_LEAN_B or ROLE_COVER_BASE)
  for i = 1, #alive do
    local b = alive[i]
    local bid = bot_id_of(b)
    if not is_protected_defuser(ctx, bid) then
      local cr = canon_role(b)
      local cov = tbl[cr] or ROLE_COVER_BASE[cr]
      if not cov then
        local idx = ((tonumber(b.slot) or (i - 1)) % #SLOT_FALLBACK_COVER) + 1
        cov = is_king_bot(b) and CFG.king_anchor_cover or SLOT_FALLBACK_COVER[idx]
      end
      issue_cover_node(b, cov, now, 9.0, 6.5, false)
    end
  end
end

local function handle_sonar_evasion(ctx, alive, king, now)
  if not CFG.enable_sonar_kite or not ctx.promotion_active or not king then return false end
  if #alive > 2 then return false end
  -- Seal interior CT/Library doors behind King to break wallhack pre-fires & create 2nd-wave tripwires
  try_close_sonar_doors(ctx, alive, now)

  if #alive == 1 then
    local kid = bot_id_of(king)
    local th = ST.threat
    local threat_south = (not th) or (th.y > 5000)
    local ring = threat_south and SONAR_KITE_NORTH or SONAR_KITE_SOUTH
    local idx = (math.floor(now / CFG.sonar_kite_period_s) % #ring) + 1
    local cov = ring[idx]
    local near_enemy = th and (now - th.t) <= 5.0 and dist2d(king.x, king.y, th.x, th.y) <= 1850
    if near_enemy then
      cmd.bot_crouch(kid, false, 2.0)
      cmd.set_bot_combat(kid, "assault", 3.5)
      try_throw_utility(king, th.x, th.y, th.z, alive, now, "smoke", true)
    else
      cmd.bot_crouch(kid, true, 4.0)
      cmd.set_bot_combat(kid, "aimed", 3.5)
      issue_cover_node(king, cov, now, 7.0, 6.0, false)
    end
    return true
  end
  return false
end

local function handle_urban_escape(ctx, now)
  if not ST.tripwire_armed and now <= 3.0 then
    arm_perimeter_tripwires(ctx)
  end

  local alive, king, escorts = collect_bots(ctx)
  if #alive == 0 then return end

  update_threat_from_sensors(ctx, now)
  cmd.set_aimed_slots(CFG.aimed_slots_default)

  -- Priority 1: Extraction phase
  if ctx.extraction_active or ST.extraction_active then
    ST.extraction_active = true
    handle_extraction(ctx, alive, now)
    return
  end

  -- Priority 2: Active Terminal Hack synchronized disarm & retake
  if handle_terminal_hack(ctx, alive, king, escorts, now) then
    return
  end

  -- Priority 2.5: Zero-downside Endgame King Fortress when both A & B are SECURED
  if try_endgame_king_fortress(ctx, alive, king, now) then
    return
  end

  -- Priority 2.7: Anti-SONAR Solo King kite & interior door sealing
  if handle_sonar_evasion(ctx, alive, king, now) then
    return
  end

  local th = ST.threat
  local th_zone = (th and th.zone) or ""
  local th_zd = (th_zone ~= "" and ST.zone_deaths[th_zone]) or 0
  local contain_limit = (th_zone == "Q1_B_Tunnel") and CFG.choke_death_contain_limit or CFG.zone_death_contain_limit

  -- Priority 3: Confirmed 2-3 door room trap + breach (skip if enemy has Promotion C2 or containment triggered)
  if th_zd < contain_limit and not ctx.promotion_active and try_room_lockdown_and_breach(ctx, escorts, now, false) then
    return
  end

  -- Priority 4: Fresh threat response, proactive utility, endgame 2v1/3v1 clamp & Iron Hold containment
  if th and (now - th.t) <= 8.0 then
    pan_cctvs_toward(ctx, th_zone, now)
    local age = now - th.t

    if age <= CFG.grenade_max_contact_age_s then
      try_throw_combat_util_from(alive, th.x, th.y, th.z, alive, now, true)
    end

    -- Endgame 2v1 / 3v1 Clamp: pair King + escort(s) together instead of sequential 1v1s
    if #alive <= 3 and #alive >= 2 and age <= 5.0 and (th.conf or 1) >= 2 and (ST.est_hp <= CFG.endgame_clamp_hp or #escorts <= 1) then
      local sorted_all = sort_by_dist(alive, th.x, th.y)
      if (now - ST.last_maneuver_t) >= 7.0 then
        cmd.group_crossfire({ bot_id_of(sorted_all[1]) }, { bot_id_of(sorted_all[2]) }, th.x, th.y, th.z)
        ST.last_maneuver_t = now
      end
      for i = 1, #sorted_all do
        local b = sorted_all[i]
        local bid = bot_id_of(b)
        if not is_protected_defuser(ctx, bid) then
          cmd.set_bot_combat(bid, "assault", 3.5)
          issue_combat_move(b, th.x, th.y, th.z, now, "clamp:" .. tostring(th_zone), 4.0, 2.5, false)
        end
      end
      return
    end

    -- King survival repositioning while escorts still hold the web
    if king and #escorts >= 1 then
      local kd = dist2d(king.x, king.y, th.x, th.y)
      if kd < CFG.king_danger_dist_cm or (th_zone ~= "" and king.zone == th_zone) then
        local safe_cov = (th.y > 5200) and CFG.king_fallback_north or CFG.king_fallback_south
        issue_cover_node(king, safe_cov, now, 7.0, 4.0, false)
        try_throw_utility(king, th.x, th.y, th.z, alive, now, "smoke", true)
      end
    elseif king then
      cmd.set_bot_combat(bot_id_of(king), "aimed", 3.5)
    end

    -- Iron Hold Outer Containment: NEVER chase into outer corridors/Skybridge unless attacker is wounded
    local outer_choke = (th_zone == "Q1_B_Tunnel" or th_zone == "Q1_Mid" or th_zone == "Q1_A_Approach" or th_zone == "Q1_Skybridge")
    local hold_outer = outer_choke and (ST.est_hp > CFG.wounded_hp_threshold)
    if th_zd >= contain_limit or hold_outer then
      deploy_anchor_web(ctx, alive, now)
      local sorted_esc = sort_by_dist(escorts, th.x, th.y)
      for i = 1, math.min(#sorted_esc, 3) do
        local b = sorted_esc[i]
        local bid = bot_id_of(b)
        cmd.set_bot_combat(bid, "aimed", 3.5)
        if not is_engaged_in_duel(b) and can_issue(bid, "contain_look:" .. tostring(th_zone), now, 3.0) then
          cmd.bot_look(bid, th.x, th.y, th.z, 3.0)
          mark_issue(bid, "contain_look:" .. tostring(th_zone), now)
        end
      end
      return
    end

    -- Inner-zone crossfire response (keep far-site anchor pinned on low-confidence noise)
    local sorted = sort_by_dist(escorts, th.x, th.y)
    local keep_anchor_id = nil
    if #sorted >= 4 and (th.conf or 1) <= 2 then
      keep_anchor_id = bot_id_of(sorted[#sorted])
    end

    local engaged = {}
    for i = 1, #sorted do
      local b = sorted[i]
      local bid = bot_id_of(b)
      local cr = canon_role(b)
      local pin_far_a = (cr == "site_a_anchor") and th_zone == "Q1_B_Depot"
      local pin_far_b = (cr == "site_b_anchor") and th_zone == "Q1_A_Metro"
      if pin_far_a or pin_far_b then
        issue_cover_node(b, ROLE_COVER_BASE[cr], now, 8.0, 6.0, false)
      elseif bid ~= keep_anchor_id and not is_protected_defuser(ctx, bid) then
        engaged[#engaged + 1] = b
      end
    end

    if #engaged >= 2 and age <= 3.0 and (th.conf or 1) >= 2 and (now - ST.last_maneuver_t) >= 7.5 then
      local b1, b2 = engaged[1], engaged[2]
      if dist2d(b1.x, b1.y, th.x, th.y) <= 2400 and dist2d(b2.x, b2.y, th.x, th.y) <= 2800 then
        local id1, id2 = bot_id_of(b1), bot_id_of(b2)
        if ST.est_hp <= CFG.wounded_hp_threshold then
          cmd.group_pin_and_flank({ id1 }, { id2 }, th.x, th.y, th.z)
        else
          cmd.group_crossfire({ id1 }, { id2 }, th.x, th.y, th.z)
        end
        mark_issue(id1, "maneuver", now)
        mark_issue(id2, "maneuver", now)
        ST.last_maneuver_t = now
      end
    end

    for i = 1, math.min(#engaged, 3) do
      local b = engaged[i]
      local bid = bot_id_of(b)
      local d = dist2d(b.x, b.y, th.x, th.y)
      if i <= 2 then
        cmd.set_bot_combat(bid, (ST.est_hp <= CFG.wounded_hp_threshold) and "assault" or "aimed", 3.0)
        if d > 1350 then
          cmd.bot_crouch(bid, false, 2.0)
          issue_combat_move(b, th.x, th.y, th.z, now, "converge:" .. tostring(th_zone), 4.0, 3.0, false)
        elseif not is_engaged_in_duel(b) and can_issue(bid, "look:" .. tostring(th_zone), now, 2.5) then
          cmd.bot_look(bid, th.x, th.y, th.z, 2.5)
          mark_issue(bid, "look:" .. tostring(th_zone), now)
        end
      else
        local silent = CFG.silent_flank_enabled and d >= CFG.silent_flank_dist_min and d <= CFG.silent_flank_dist_max
        cmd.bot_crouch(bid, silent, 4.5)
        if silent then
          issue_move(b, th.x, th.y, th.z, false, now, "flank:" .. tostring(th_zone), 4.5, 3.5, false)
        else
          issue_combat_move(b, th.x, th.y, th.z, now, "flank:" .. tostring(th_zone), 4.5, 3.5, false)
        end
      end
    end
    return
  end

  -- Priority 5: Hold full-height dynamic anchor web (with active A/B lane lean)
  deploy_anchor_web(ctx, alive, now)
end

-- ==================== Tactical Manhunt Mode ====================

local function try_manhunt_open_near_door(ctx, b, now)
  local bid = bot_id_of(b)
  local doors = (ctx and ctx.tactical_doors) or {}
  for i = 1, #doors do
    local d = doors[i]
    if d and d.state == "closed" then
      local last_t = ST.door_action_cd[d.id] or -99
      if (now - last_t) >= 3.0 then
        local d2 = dist2d(b.x, b.y, d.x, d.y)
        local dz = math.abs((b.z or 0) - (d.z or 0))
        if d2 <= CFG.manhunt_door_open_dist_cm and dz <= CFG.manhunt_door_dz_max_cm then
          local ok = cmd.bot_door(bid, d.id, "open")
          if ok then
            ST.door_action_cd[d.id] = now
            cmd.set_bot_combat(bid, "assault", 3.0)
            return true
          end
        end
      end
    end
  end
  return false
end

local function build_nearest_pairs(alive)
  local used = {}
  local pairs_out = {}
  for i = 1, #alive do
    if not used[i] then
      used[i] = true
      local a = alive[i]
      local best_j = nil
      local best_d = 999999
      for j = i + 1, #alive do
        if not used[j] then
          local d = dist2d(a.x, a.y, alive[j].x, alive[j].y)
          if d < best_d then
            best_d = d
            best_j = j
          end
        end
      end
      if best_j then
        used[best_j] = true
        pairs_out[#pairs_out + 1] = { a, alive[best_j] }
      else
        pairs_out[#pairs_out + 1] = { a }
      end
    end
  end
  return pairs_out
end

local function handle_tactical_manhunt(ctx, now)
  local mh = ctx.tactical_manhunt or ctx.lockdown_arena or {}
  local alive = collect_bots(ctx)
  if #alive == 0 then return end

  cmd.set_aimed_slots(CFG.aimed_slots_default)

  if mh.headstart_active then
    for i = 1, #alive do
      local b = alive[i]
      local bid = bot_id_of(b)
      if can_issue(bid, "mh_orient", now, 5.0) then
        cmd.bot_look(bid, 6800, 5600, 480, 5.0)
        mark_issue(bid, "mh_orient", now)
      end
    end
    return
  end

  update_threat_from_sensors(ctx, now)

  -- Priority 1: Lock trapped fugitive inside room + 5s 1.38x outer staging combo
  if try_room_lockdown_and_breach(ctx, alive, now, true) then
    return
  end

  -- Priority 2: Fresh contact pinch (weapon-up advance + silent flank)
  local th = ST.threat
  if th and (now - th.t) <= 7.0 then
    pan_cctvs_toward(ctx, th.zone, now)
    local sorted = sort_by_dist(alive, th.x, th.y)

    if (now - th.t) <= CFG.grenade_max_contact_age_s then
      try_throw_combat_util_from(sorted, th.x, th.y, th.z, alive, now, false)
    end

    if #sorted >= 2 and (now - th.t) <= 3.0 and (now - ST.last_maneuver_t) >= 7.0 then
      cmd.group_pin_and_flank({ bot_id_of(sorted[1]) }, { bot_id_of(sorted[2]) }, th.x, th.y, th.z)
      ST.last_maneuver_t = now
    end

    for i = 1, #sorted do
      local b = sorted[i]
      local bid = bot_id_of(b)
      try_manhunt_open_near_door(ctx, b, now)
      local d = dist2d(b.x, b.y, th.x, th.y)
      local silent = (i >= 3) and CFG.silent_flank_enabled and d >= CFG.silent_flank_dist_min and d <= CFG.silent_flank_dist_max
      cmd.bot_crouch(bid, silent, 4.0)
      cmd.set_bot_combat(bid, (i <= 2) and "assault" or "aimed", 3.0)
      if silent then
        issue_move(b, th.x, th.y, th.z, false, now, "mh_hunt:" .. tostring(th.zone), 4.0, 2.5, false)
      else
        issue_combat_move(b, th.x, th.y, th.z, now, "mh_hunt:" .. tostring(th.zone), 4.0, 2.5, false)
      end
    end
    return
  end

  -- Priority 3: Nearest-neighbor buddy pairs sweeping stalest nearby unseen rooms
  local rooms = (ctx and ctx.tactical_rooms) or {}
  local pairs_list = build_nearest_pairs(alive)
  local claimed_room = {}

  for p = 1, #pairs_list do
    local grp = pairs_list[p]
    local lead = grp[1]
    local best_r = nil
    local best_score = -999999
    for i = 1, #rooms do
      local r = rooms[i]
      if r and not r.observed_now and not claimed_room[r.id] then
        local stale = (r.last_observed_s == nil) and 120.0 or math.max(0.0, now - tonumber(r.last_observed_s))
        local score = stale - (dist2d(lead.x, lead.y, r.x, r.y) / 400.0)
        if score > best_score then
          best_score = score
          best_r = r
        end
      end
    end
    if best_r then
      claimed_room[best_r.id] = true
      for k = 1, #grp do
        local b = grp[k]
        local bid = bot_id_of(b)
        local opened = try_manhunt_open_near_door(ctx, b, now)
        cmd.bot_crouch(bid, false, 1.5)
        if opened then
          cmd.bot_advance(bid, best_r.x, best_r.y, best_r.z, 3.5)
          mark_issue(bid, "mh_enter:" .. best_r.id, now)
        else
          issue_combat_move(b, best_r.x, best_r.y, best_r.z, now, "mh_sweep:" .. best_r.id, 5.0, 3.5, false)
        end
      end
    end
  end
end

-- ==================== Engine Entrypoints ====================

function on_match_start(ctx)
  reset_state(ctx)
  local mode = (ctx and ctx.mode) or "urban_escape"
  cmd.set_directive((mode == "tactical_manhunt") and CFG.directive_mh or CFG.directive_ue)
  cmd.set_aimed_slots(CFG.aimed_slots_default)
  cmd.set_bot_cover_policy("all", "baked_auto")

  if mode ~= "tactical_manhunt" then
    arm_perimeter_tripwires(ctx)
    local alive = collect_bots(ctx)
    deploy_anchor_web(ctx, alive, (ctx and ctx.time) or 0)
  end
end

function on_reload(ctx)
  ensure_state(ctx)
  local mode = (ctx and ctx.mode) or "urban_escape"
  cmd.set_directive((mode == "tactical_manhunt") and CFG.directive_mh or CFG.directive_ue)
  cmd.set_aimed_slots(CFG.aimed_slots_default)
  cmd.set_bot_cover_policy("all", "baked_auto")
  ST.tripwire_armed = true
  if ctx and ctx.extraction_active then
    ST.extraction_active = true
    if ctx.active_extraction_id and ctx.active_extraction_id ~= "" then
      ST.active_exit_id = ctx.active_extraction_id
    end
  end
  cmd.log("RELOAD_SYNC mode=" .. tostring(mode))
end

function on_tick(ctx)
  if not ctx then return end
  ensure_state(ctx)
  local now = tonumber(ctx.time) or 0
  if (ctx.mode or "urban_escape") == "tactical_manhunt" then
    handle_tactical_manhunt(ctx, now)
  else
    handle_urban_escape(ctx, now)
  end
end

function on_event(ctx, ev)
  if not ev then return end
  ensure_state(ctx)
  local now = (ctx and tonumber(ctx.time)) or 0
  local et = ev.type or ""

  if et == "player_exposure" then
    ST.last_exposure = {
      profile = ev.exposure_profile or "upper",
      duration_s = tonumber(ev.exposure_duration_s or ev.duration_s) or 0,
      t = now,
    }
  elseif et == "bot_hit_player" then
    record_hit_damage(ev)
    local zc = ZONES[ev.zone_id or ""]
    if zc then
      set_threat(zc.x, zc.y, zc.z, ev.zone_id, "", now, 3, "hit_confirm")
    end
  elseif et == "tactical_door_changed" then
    local old_s = ev.old_state or ""
    local new_s = ev.new_state or ""
    local did = ev.door_id or ""
    local dp = lookup_door_pos(ctx, did)
    if dp then
      local alive = collect_bots(ctx)
      if not any_friendly_near(alive, dp.x, dp.y, CFG.door_friendly_ignore_cm) then
        if old_s == "closed" and new_s == "open" then
          ST.tripwire_tripped[did] = now
          set_threat(dp.x, dp.y, dp.z, dp.zone, ev.room_id or dp.room, now, 3, "door_tripwire")
          if DOOR_LEAN[did] then
            set_lane_lean(DOOR_LEAN[did], now)
          end
          pan_cctvs_toward(ctx, dp.zone, now)
          if did == "TD_S26_LongHall_West" then
            try_longhall_tripwire_lock(ctx, alive, now)
          elseif did == "TD_S20_Balcony2F_East" then
            orient_overwatch_escorts(ctx, alive, 9820, 9780, 705, 2400, 2, now)
          end
          local threw = try_throw_combat_util_from(alive, dp.x, dp.y, dp.z, alive, now, true)
          if not threw and did == "TD_S20_Balcony2F_East" then
            try_throw_combat_util_from(alive, 9820, 9400, 555, alive, now, true)
          end
          cmd.log("TRIPWIRE " .. tostring(did))
        elseif old_s == "open" and new_s == "closed" and now > 3.5 then
          set_threat(dp.x, dp.y, dp.z, dp.zone, ev.room_id or dp.room, now, 2, "door_closed_by_enemy")
          pan_cctvs_toward(ctx, dp.zone, now)
        end
      end
    end
  elseif et == "system_promotion_triggered" then
    if ev.protocol == "assault" then
      ST.est_hp = math.min(100.0, ST.est_hp + 35.0)
      ST.armor_prior = 1.0
    end
    local alive, king = collect_bots(ctx)
    if king and #alive > 2 then
      issue_cover_node(king, CFG.king_anchor_cover, now, 8.0, 2.0, false)
    end
  elseif et == "cctv_destroyed" or et == "cctv_jammed" or et == "cctv_hacked" then
    local ci = CAM_INFO[ev.camera_id or ""]
    if ci then
      set_threat(ci.x, ci.y, ci.z, ev.zone_id or ci.zone, "", now, 2, et)
      if ci.lean then
        set_lane_lean(ci.lean, now)
      end
      pan_cctvs_toward(ctx, ev.zone_id or ci.zone, now)
    end
  elseif et == "door_hack_started" then
    local term = TERMINALS[ev.door_id or ""]
    if term then
      set_lane_lean(ev.door_id, now)
      set_threat(term.x, term.y, term.z, term.zone, term.room, now, 3, "terminal_hack")
    end
  elseif et == "door_hack_disarmed" then
    cmd.log("TERMINAL_SECURED " .. tostring(ev.door_id))
  elseif et == "tactical_door_breached" or et == "player_c2_triggered" then
    local dp = lookup_door_pos(ctx, ev.door_id)
    if dp then
      set_threat(dp.x, dp.y, dp.z, dp.zone, ev.room_id or dp.room, now, 2, et)
    end
  elseif et == "player_fake_c2_triggered" or et == "tactical_door_feint_fizzled" then
    ST.fake_c2_count = ST.fake_c2_count + 1
    if ST.fake_c2_count >= CFG.fake_c2_ignore_after and not ST.override_fake_c2 then
      ST.override_fake_c2 = true
      cmd.set_stimulus_override("fake_c2", "alert_only", "*", "*", 0, true, "Counter Fake C2 feints")
    end
  elseif et == "enemy_killed" then
    local z = ev.zone_id or ""
    if z ~= "" then
      ST.zone_deaths[z] = (ST.zone_deaths[z] or 0) + 1
    end
    local zc = ZONES[z]
    if zc then
      set_threat(zc.x, zc.y, zc.z, z, "", now, 2, "bot_killed")
    end
  elseif et == "commander_down" or et == "extraction_started" then
    ST.extraction_active = true
    local eid = ev.active_exit_id or ev.exit_id or (ctx and ctx.active_extraction_id) or ""
    if eid ~= "" then
      ST.active_exit_id = eid
    end
    local alive = collect_bots(ctx)
    handle_extraction(ctx, alive, now)
  elseif et == "manhunt_headstart_ended" then
    ST.manhunt_released = true
    cmd.log("MANHUNT_RELEASE " .. tostring(ev.reason))
  elseif et == "round_ended" then
    ST.bot_cmd = {}
  end
end

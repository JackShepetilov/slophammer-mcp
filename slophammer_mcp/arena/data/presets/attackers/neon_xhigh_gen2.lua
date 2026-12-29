-- Slophammer AI vs AI (Min-HP Challenge) - Operative Playbook Gen 2 (FINAL)
-- Map: L_UrbanEscape_Quarter | Lua 5.4 sandboxed

local STATIC_TERMINALS = {
    A = { id = "A", zone = "Q1_A_Metro", x = 9650, y = 7620, z = 555 },
    B = { id = "B", zone = "Q1_B_Depot", x = 4740, y = 2300, z = 555 },
}

local STATIC_EXITS = {
    EXT_APTS   = { id = "EXT_APTS",   zone = "Q1_Skybridge", x = 9440, y = 10280, z = 705, watch_x = 9650, watch_y = 9750, watch_z = 705 },
    EXT_CHURCH = { id = "EXT_CHURCH", zone = "Q1_B_Depot",   x = 6220, y = 320,   z = 555, watch_x = 6350, watch_y = 1150, watch_z = 555 },
}

local ZONE_CENTERS = {
    Q1_Start      = { x = 2400, y = 8200, z = 100 },
    Q1_B_Tunnel   = { x = 5350, y = 5300, z = 420 },
    Q1_B_Depot    = { x = 5500, y = 2200, z = 570 },
    Q1_CT         = { x = 9400, y = 2900, z = 500 },
    Q1_Mid        = { x = 6750, y = 8000, z = 420 },
    Q1_A_Approach = { x = 4600, y = 9650, z = 300 },
    Q1_Skybridge  = { x = 7600, y = 9850, z = 720 },
    Q1_A_Metro    = { x = 9900, y = 8300, z = 570 },
}

local SWEEP_ROOMS = {
    { id = "Room_CT",           zone = "Q1_CT",         x = 9900, y = 3270, z = 480 },
    { id = "Room_Ruins",        zone = "Q1_CT",         x = 6985, y = 3150, z = 488 },
    { id = "Room_SiteB",        zone = "Q1_B_Depot",    x = 5465, y = 2200, z = 555 },
    { id = "Room_Church",       zone = "Q1_B_Depot",    x = 6325, y = 845,  z = 518 },
    { id = "Room_Construction", zone = "Q1_CT",         x = 7480, y = 1115, z = 480 },
    { id = "Room_Library",      zone = "Q1_A_Metro",    x = 9740, y = 5030, z = 502 },
    { id = "Room_SiteA",        zone = "Q1_A_Metro",    x = 9610, y = 8190, z = 555 },
    { id = "Room_LongHall2F",   zone = "Q1_Skybridge",  x = 8870, y = 9940, z = 705 },
    { id = "Room_DarkRoom2F",   zone = "Q1_Skybridge",  x = 7500, y = 9750, z = 705 },
    { id = "Room_Boiler",       zone = "Q1_Mid",        x = 7075, y = 9840, z = 425 },
    { id = "Room_Banana",       zone = "Q1_B_Tunnel",   x = 5225, y = 5560, z = 405 },
    { id = "Room_AptsEntry",    zone = "Q1_A_Approach", x = 4895, y = 10265, z = 462 },
    { id = "Q1_Mid_Center",     zone = "Q1_Mid",        x = 6750, y = 8000, z = 420 },
}

local ROUTES = {
    -- Route 1: Silent A-High 2F Apartments (0 CCTVs on entry, isolated 1v1 doorways)
    {
        { x = 3290, y = 8350, z = 310, zone = "Q1_A_Approach", room = "Room_TAptsStair" },
        { x = 4330, y = 8890, z = 615, zone = "Q1_A_Approach", room = "Room_TApts2F" },
        { x = 7500, y = 9750, z = 705, zone = "Q1_Skybridge",  room = "Room_DarkRoom2F" },
        { x = 8870, y = 9940, z = 705, zone = "Q1_Skybridge",  room = "Room_LongHall2F" },
        { x = 9610, y = 8190, z = 555, zone = "Q1_A_Metro",    room = "Room_SiteA" },
        { x = 9740, y = 5030, z = 502, zone = "Q1_A_Metro",    room = "Room_Library" },
        { x = 9900, y = 3270, z = 480, zone = "Q1_CT",         room = "Room_CT" },
        { x = 6985, y = 3150, z = 488, zone = "Q1_CT",         room = "Room_Ruins" },
        { x = 5465, y = 2200, z = 555, zone = "Q1_B_Depot",    room = "Room_SiteB" },
        { x = 6325, y = 845,  z = 518, zone = "Q1_B_Depot",    room = "Room_Church" },
        { x = 7480, y = 1115, z = 480, zone = "Q1_CT",         room = "Room_Construction" },
    },
    -- Route 2: Silent Banana -> Site B -> Church/Construction -> CT -> Library -> Site A
    {
        { x = 4980, y = 6850, z = 345, zone = "Q1_B_Tunnel",   room = "Room_Banana" },
        { x = 5225, y = 5560, z = 405, zone = "Q1_B_Tunnel",   room = "Room_Banana" },
        { x = 5465, y = 2200, z = 555, zone = "Q1_B_Depot",    room = "Room_SiteB" },
        { x = 6325, y = 845,  z = 518, zone = "Q1_B_Depot",    room = "Room_Church" },
        { x = 7480, y = 1115, z = 480, zone = "Q1_CT",         room = "Room_Construction" },
        { x = 9900, y = 3270, z = 480, zone = "Q1_CT",         room = "Room_CT" },
        { x = 9740, y = 5030, z = 502, zone = "Q1_A_Metro",    room = "Room_Library" },
        { x = 9610, y = 8190, z = 555, zone = "Q1_A_Metro",    room = "Room_SiteA" },
        { x = 8870, y = 9940, z = 705, zone = "Q1_Skybridge",  room = "Room_LongHall2F" },
    },
    -- Route 3: 2F Apts -> Boiler -> Library -> CT -> Ruins -> Site B -> Site A (zero Mid Canyon exposure)
    {
        { x = 3290, y = 8350, z = 310, zone = "Q1_A_Approach", room = "Room_TAptsStair" },
        { x = 4330, y = 8890, z = 615, zone = "Q1_A_Approach", room = "Room_TApts2F" },
        { x = 7075, y = 9840, z = 425, zone = "Q1_Mid",        room = "Room_Boiler" },
        { x = 9740, y = 5030, z = 502, zone = "Q1_A_Metro",    room = "Room_Library" },
        { x = 9900, y = 3270, z = 480, zone = "Q1_CT",         room = "Room_CT" },
        { x = 6985, y = 3150, z = 488, zone = "Q1_CT",         room = "Room_Ruins" },
        { x = 5465, y = 2200, z = 555, zone = "Q1_B_Depot",    room = "Room_SiteB" },
        { x = 6325, y = 845,  z = 518, zone = "Q1_B_Depot",    room = "Room_Church" },
        { x = 9610, y = 8190, z = 555, zone = "Q1_A_Metro",    room = "Room_SiteA" },
        { x = 8870, y = 9940, z = 705, zone = "Q1_Skybridge",  room = "Room_LongHall2F" },
    },
}

local state = {}

-- ---------------------------------------------------------------------------
-- Math & Geometry Helpers
-- ---------------------------------------------------------------------------

local function dist2d(x1, y1, x2, y2)
    local dx = x2 - x1
    local dy = y2 - y1
    return math.sqrt(dx * dx + dy * dy)
end

local function dist3d(x1, y1, z1, x2, y2, z2)
    local dx = x2 - x1
    local dy = y2 - y1
    local dz = (z2 or 0) - (z1 or 0)
    return math.sqrt(dx * dx + dy * dy + dz * dz)
end

local function wrap_angle(deg)
    local a = (deg + 180.0) % 360.0
    if a < 0 then a = a + 360.0 end
    return a - 180.0
end

local function angle_diff(a, b)
    return wrap_angle((a or 0) - (b or 0))
end

local function yaw_to(x1, y1, x2, y2)
    return math.deg(math.atan(y2 - y1, x2 - x1))
end

local function safe_log(msg)
    if cmd and cmd.log then
        cmd.log(msg)
    end
end

-- ---------------------------------------------------------------------------
-- State Initialization
-- ---------------------------------------------------------------------------

local function reset_state(ctx)
    local round = (ctx and ctx.match_round) or 1
    local sp = (ctx and ctx.self) or {}
    local route_idx = ((round - 1) % #ROUTES) + 1

    state = {
        initialized = true,
        round = round,
        last_time = (ctx and ctx.time) or 0,
        last_hp = sp.hp or sp.max_hp or 220,
        spawn_x = sp.x or 2400,
        spawn_y = sp.y or 8200,
        spawn_z = sp.z or 100,

        ray_cal_done = false,
        ray_mode = nil,
        ray_key = nil,
        ray_blocked_val = nil,
        hook_rays = 0,

        mode = "HUNT",
        route_idx = route_idx,
        wp_idx = 1,
        lane_switches = 0,
        last_lane_switch_t = -99,
        visited_zones = {},
        visited_rooms = {},
        king_dead = false,
        king_pos = nil,
        active_exit = nil,
        known_enemies = {},
        heard_threats = {},
        crossfire_hotspots = {},
        fortress_door = nil,

        engage_start = nil,
        last_vis_time = -99,
        last_kill_time = -99,
        last_dmg_time = -99,
        last_dmg_pos = nil,
        last_dmg_yaw = nil,
        hot_pos = nil,
        retreat_until = -99,
        retreat_hard_end = -99,
        retreat_cov_id = nil,
        retreat_threats = nil,
        reposition_until = -99,
        reposition_cov_id = nil,
        pop_flash_ready_t = -99,
        strafe_dir = "right",
        strafe_flip_t = -99,

        last_flash_t = -99,
        last_smoke_t = -99,
        last_frag_t = -99,
        last_decoy_t = -99,
        last_breach_pos = nil,
        last_breach_t = -99,
        door_cd = {},
        impassable_doors = {},

        planting_id = nil,
        planting_start = -99,
        watch_term_id = nil,
        watch_term_until = -99,
        planted_terminals = {},
        secured_terminals = {},
        terminal_hack_active = false,
        promotion_chosen = false,

        stuck_x = sp.x or 2400,
        stuck_y = sp.y or 8200,
        stuck_t = (ctx and ctx.time) or 0,
        stuck_count = 0,
        scan_phase = 0,
    }
end

local function ensure_state(ctx)
    local t = (ctx and ctx.time) or 0
    local r = (ctx and ctx.match_round) or 1
    if (not state.initialized) or (state.round ~= r) or (t < (state.last_time or 0) - 1.0) then
        reset_state(ctx)
    end
    state.hook_rays = 0
end

-- ---------------------------------------------------------------------------
-- Self-Calibrating Raycast (<= 10 calls/hook, limit 16)
-- ---------------------------------------------------------------------------

local function calibrate_raycast(sp)
    if state.ray_cal_done then return end
    if not (sp and sp.x and sp.y and sp.z) then return end
    state.ray_cal_done = true
    if not (cmd and cmd.raycast) then return end

    local sx, sy, sz = sp.x, sp.y, sp.z
    local r_open = cmd.raycast(sx, sy, sz + 105, sx + 8, sy, sz + 105)
    local r_floor = cmd.raycast(sx, sy, sz + 105, sx, sy, sz - 240)
    state.hook_rays = state.hook_rays + 2

    if type(r_open) == "boolean" and type(r_floor) == "boolean" then
        if r_open ~= r_floor then
            state.ray_mode = "bool"
            state.ray_blocked_val = r_floor
        end
    elseif type(r_open) == "table" and type(r_floor) == "table" then
        local keys = { "hit", "blocked", "occluded", "clear", "los", "visible" }
        for i = 1, #keys do
            local k = keys[i]
            if type(r_open[k]) == "boolean" and type(r_floor[k]) == "boolean" and r_open[k] ~= r_floor[k] then
                state.ray_mode = "table"
                state.ray_key = k
                state.ray_blocked_val = r_floor[k]
                break
            end
        end
    end
end

local function ray_is_blocked(x1, y1, z1, x2, y2, z2)
    if not state.ray_mode or not (cmd and cmd.raycast) then return nil end
    if state.hook_rays >= 10 then return nil end
    state.hook_rays = state.hook_rays + 1
    local r = cmd.raycast(x1, y1, z1, x2, y2, z2)
    if state.ray_mode == "bool" and type(r) == "boolean" then
        return r == state.ray_blocked_val
    elseif state.ray_mode == "table" and type(r) == "table" then
        local v = r[state.ray_key]
        if type(v) == "boolean" then
            return v == state.ray_blocked_val
        end
    end
    return nil
end

-- ---------------------------------------------------------------------------
-- Entity, Door & Inventory Helpers
-- ---------------------------------------------------------------------------

local function door_status(d)
    local st = string.lower(tostring(d.state or d.status or ""))
    local breached = (d.breached == true) or (d.is_breached == true)
        or (d.broken == true) or (d.destroyed == true)
        or (st:find("breach") ~= nil) or (st:find("broken") ~= nil) or (st:find("destroy") ~= nil)
    local locked = (not breached) and (
        (d.locked == true) or (d.is_locked == true)
        or (st:find("lock") ~= nil) or (st:find("seal") ~= nil) or (st:find("fortress") ~= nil)
    )
    local open = breached or (d.open == true) or (d.is_open == true) or (st == "open")
    local closed = (not breached) and (not locked) and (not open) and (
        (d.closed == true) or (d.is_closed == true) or (st:find("clos") ~= nil) or (st == "shut")
    )
    local wedged = (d.wedged == true) or (d.is_wedged == true) or (st:find("wedge") ~= nil)
    return open, closed, locked, breached, wedged
end

local function has_smoke_near(ctx, x, y, radius)
    local smokes = ctx.active_smokes
    if not smokes then return false end
    local r = radius or 430
    for i = 1, #smokes do
        local s = smokes[i]
        if s and s.x and s.y and dist2d(s.x, s.y, x, y) <= r then
            return true
        end
    end
    return false
end

local function g_count(sp, kind)
    local g = sp and sp.grenades
    return (type(g) == "table" and g[kind]) or 0
end

local function gad_count(sp, kind)
    local g = sp and sp.gadgets
    return (type(g) == "table" and g[kind]) or 0
end

-- ---------------------------------------------------------------------------
-- Multi-Threat Cover Selection (Blocks ALL Firing Angles + >=280cm Reset)
-- ---------------------------------------------------------------------------

local function find_best_cover(ctx, threats, opts)
    local nodes = ctx.cover_nodes
    local sp = ctx.self
    if not nodes or #nodes == 0 or not sp then return nil end

    opts = opts or {}
    local min_d = opts.min_dist or 120
    local max_d = opts.max_dist or 1450
    local max_dz = opts.max_dz or 210
    local hot = opts.hot_pos
    local goal = opts.goal_pos
    local sx, sy, sz = sp.x, sp.y, sp.z

    local tlist = {}
    if threats then
        if threats.x and threats.y then
            tlist[1] = threats
        else
            for i = 1, math.min(3, #threats) do
                if threats[i] and threats[i].x and threats[i].y then
                    tlist[#tlist + 1] = threats[i]
                end
            end
        end
    end

    local top_n, top_s = {}, {}

    for i = 1, #nodes do
        local c = nodes[i]
        if c and c.id and c.x and c.y then
            local dz = math.abs((c.z or sz) - sz)
            if dz <= max_dz then
                local ds = dist2d(sx, sy, c.x, c.y)
                if ds >= min_d and ds <= max_d then
                    local score = (c.low and -10.0 or 12.0) - dz * 0.12

                    if ds >= 280 and ds <= 920 then
                        score = score + 24.0
                    elseif ds < 280 then
                        score = score + (ds / 280.0) * 10.0
                    else
                        score = score - (ds - 920.0) * 0.025
                    end

                    if hot then
                        local dh = dist2d(c.x, c.y, hot.x, hot.y)
                        if dh >= 290 then
                            score = score + 40.0
                        elseif dh >= 250 then
                            score = score + 18.0
                        else
                            score = score - 65.0
                        end
                    end

                    for k = 1, #tlist do
                        local th = tlist[k]
                        local vx, vy = th.x - c.x, th.y - c.y
                        local vt = math.sqrt(vx * vx + vy * vy)
                        if vt > 50 then
                            local dot = (vx * (c.nx or 0) + vy * (c.ny or 0)) / vt
                            if dot < -0.30 then
                                score = score + 38.0
                            elseif dot < -0.05 then
                                score = score + 14.0
                            elseif dot > 0.25 then
                                score = score - 36.0
                            end
                        end
                        if vt < 340 then
                            score = score - 60.0
                        elseif vt >= dist2d(sx, sy, th.x, th.y) - 60 then
                            score = score + 10.0
                        end
                    end

                    if goal then
                        local dg = dist2d(c.x, c.y, goal.x, goal.y)
                        local sg = dist2d(sx, sy, goal.x, goal.y)
                        if dg < sg then
                            score = score + math.min(22.0, (sg - dg) * 0.025)
                        end
                    end

                    if #top_n < 3 then
                        local idx = #top_n + 1
                        top_n[idx] = c
                        top_s[idx] = score
                    else
                        local min_idx = 1
                        for k = 2, 3 do
                            if top_s[k] < top_s[min_idx] then min_idx = k end
                        end
                        if score > top_s[min_idx] then
                            top_n[min_idx] = c
                            top_s[min_idx] = score
                        end
                    end
                end
            end
        end
    end

    local best_node, best_score = nil, -1e9
    for k = 1, #top_n do
        local c = top_n[k]
        local sc = top_s[k]
        for j = 1, math.min(2, #tlist) do
            local th = tlist[j]
            local blocked = ray_is_blocked(c.x, c.y, (c.z or sz) + 115, th.x, th.y, (th.z or sz) + 115)
            if blocked == true then
                sc = sc + 78.0
            elseif blocked == false then
                sc = sc - 78.0
            end
        end
        if sc > best_score then
            best_score = sc
            best_node = c
        end
    end
    return best_node
end

-- ---------------------------------------------------------------------------
-- Memory, Room Coverage & Locked-Door Fortress Intelligence
-- ---------------------------------------------------------------------------

local function update_memory(ctx)
    local now = ctx.time or 0
    local sp = ctx.self or {}

    if ctx.king_alive == false then
        state.king_dead = true
        state.king_pos = nil
    end

    if sp.hp and state.last_hp and sp.hp < state.last_hp then
        state.last_dmg_time = now
    end
    state.last_hp = sp.hp or state.last_hp

    if sp.zone and sp.zone ~= "" then
        local zc = ZONE_CENTERS[sp.zone]
        if (not zc) or dist2d(sp.x, sp.y, zc.x, zc.y) < 1100 then
            state.visited_zones[sp.zone] = now
        end
    end
    if sp.room and sp.room ~= "" then
        state.visited_rooms[sp.room] = now
    end
    if sp.x and sp.y then
        for i = 1, #SWEEP_ROOMS do
            local rm = SWEEP_ROOMS[i]
            if dist2d(sp.x, sp.y, rm.x, rm.y) <= 560 and math.abs((sp.z or 0) - rm.z) <= 200 then
                state.visited_rooms[rm.id] = now
            end
        end
    end

    local doors = ctx.nearby_doors
    if doors and (ctx.king_alive ~= false) then
        for i = 1, #doors do
            local d = doors[i]
            if d and d.id and d.x and d.y then
                local _, _, locked = door_status(d)
                if locked and (not state.impassable_doors[d.id] or now > state.impassable_doors[d.id]) then
                    state.fortress_door = { id = d.id, x = d.x, y = d.y, z = d.z or sp.z or 500, t = now }
                    break
                end
            end
        end
    end
    if state.fortress_door and (now - state.fortress_door.t) > 16.0 then
        state.fortress_door = nil
    end

    local vis = ctx.visible_enemies or {}
    if #vis > 0 then
        state.last_vis_time = now
        if not state.engage_start then state.engage_start = now end
        for i = 1, #vis do
            local e = vis[i]
            if e and e.id then
                state.known_enemies[e.id] = {
                    id = e.id, is_king = (e.is_king == true),
                    x = e.x, y = e.y, z = e.z or sp.z or 0,
                    zone = e.zone, t = now, conf = 3,
                }
                if e.is_king then
                    state.king_pos = { x = e.x, y = e.y, z = e.z or sp.z or 0, zone = e.zone, t = now, conf = 3 }
                end
            end
        end
    else
        state.engage_start = nil
    end

    local rec = ctx.recent_contacts or {}
    for i = 1, #rec do
        local c = rec[i]
        if c and c.id and c.x and c.y then
            local ct = now - (c.age_s or 0)
            local prev = state.known_enemies[c.id]
            if (not prev) or ct > prev.t then
                state.known_enemies[c.id] = {
                    id = c.id, is_king = (c.is_king == true),
                    x = c.x, y = c.y, z = c.z or sp.z or 0,
                    zone = c.zone, t = ct, conf = 2,
                }
            end
            if c.is_king and ((not state.king_pos) or ct > state.king_pos.t) then
                state.king_pos = { x = c.x, y = c.y, z = c.z or sp.z or 0, zone = c.zone, t = ct, conf = 2 }
            end
        end
    end

    local echoes = ctx.echo_clouds or {}
    for i = 1, #echoes do
        local ec = echoes[i]
        if ec and ec.x and ec.y then
            local ct = now - (ec.age_s or 0)
            local eid = ec.id or ("echo_" .. tostring(i))
            state.known_enemies[eid] = {
                id = eid, is_king = (ec.is_king == true),
                x = ec.x, y = ec.y, z = ec.z or sp.z or 0,
                zone = ec.zone, t = ct, conf = 2,
            }
            if ec.is_king and ((not state.king_pos) or ct > state.king_pos.t) then
                state.king_pos = { x = ec.x, y = ec.y, z = ec.z or sp.z or 0, zone = ec.zone, t = ct, conf = 2 }
            end
        end
    end

    local heard = ctx.heard_intel or {}
    for i = 1, #heard do
        local h = heard[i]
        if h and h.x and h.y and (h.age_s or 99) <= 6.0 then
            local ht = now - (h.age_s or 0)
            local merged = false
            for j = 1, #state.heard_threats do
                local old = state.heard_threats[j]
                if dist2d(old.x, old.y, h.x, h.y) < 400 then
                    if ht >= old.t then
                        old.x, old.y, old.z = h.x, h.y, h.z or sp.z or 0
                        old.t = ht
                        old.unc = h.uncertainty_m or 4.5
                        old.zone = h.zone
                    end
                    merged = true
                    break
                end
            end
            if not merged then
                state.heard_threats[#state.heard_threats + 1] = {
                    x = h.x, y = h.y, z = h.z or sp.z or 0,
                    t = ht, unc = h.uncertainty_m or 4.5, zone = h.zone,
                }
            end
        end
    end

    for id, info in pairs(state.known_enemies) do
        if (now - info.t) > 15.0 then state.known_enemies[id] = nil end
    end
    local kept_h = {}
    for i = 1, #state.heard_threats do
        if (now - state.heard_threats[i].t) <= 8.0 then kept_h[#kept_h + 1] = state.heard_threats[i] end
    end
    state.heard_threats = kept_h

    local kept_cf = {}
    for i = 1, #state.crossfire_hotspots do
        if (now - state.crossfire_hotspots[i].t) <= 15.0 then kept_cf[#kept_cf + 1] = state.crossfire_hotspots[i] end
    end
    state.crossfire_hotspots = kept_cf

    if state.king_pos and (now - state.king_pos.t) > 20.0 then state.king_pos = nil end

    local terms = ctx.terminals
    if terms then
        for i = 1, #terms do
            local tm = terms[i]
            if tm and tm.id then
                local st = string.lower(tostring(tm.state or tm.status or ""))
                if tm.secured or tm.completed or tm.hacked or st:find("secur") or st:find("complet") then
                    state.secured_terminals[tm.id] = true
                end
                if tm.active or tm.hacking or tm.planted or st:find("hack") or st:find("plant") or st:find("active") then
                    state.planted_terminals[tm.id] = true
                    state.terminal_hack_active = true
                end
            end
        end
    end

    local stuck_limit = (state.mode == "EXTRACT") and 1.6 or 2.2
    if sp.x and sp.y then
        if dist2d(sp.x, sp.y, state.stuck_x, state.stuck_y) > 95 then
            state.stuck_x, state.stuck_y = sp.x, sp.y
            state.stuck_t = now
            state.stuck_count = 0
        elseif (now - state.stuck_t) >= stuck_limit then
            if state.mode == "HUNT" or state.mode == "EXTRACT" then
                state.stuck_count = state.stuck_count + 1
                state.stuck_t = now
            end
        end
    end

    state.last_time = now
end

local function get_nearest_threat_intel(ctx, max_dist, max_age)
    local now = ctx.time or 0
    local sp = ctx.self
    if not sp then return nil end
    max_dist = max_dist or 2400
    max_age = max_age or 6.0

    local best, best_sc = nil, -1e9
    for _, info in pairs(state.known_enemies) do
        local age = now - info.t
        if age <= max_age then
            local d = dist3d(sp.x, sp.y, sp.z, info.x, info.y, info.z)
            if d <= max_dist then
                local sc = 2200 - d - age * 120 + (info.is_king and 600 or 0) + (info.conf or 1) * 160
                if sc > best_sc then
                    best_sc = sc
                    best = { x = info.x, y = info.y, z = info.z, dist = d, age = age, is_king = info.is_king, conf = info.conf or 2, zone = info.zone }
                end
            end
        end
    end
    for i = 1, #state.heard_threats do
        local h = state.heard_threats[i]
        local age = now - h.t
        if age <= math.min(max_age, 5.0) and (h.unc or 5.0) <= 7.0 then
            local d = dist3d(sp.x, sp.y, sp.z, h.x, h.y, h.z)
            if d <= max_dist then
                local sc = 1650 - d - age * 150 - (h.unc or 3.0) * 55
                if sc > best_sc then
                    best_sc = sc
                    best = { x = h.x, y = h.y, z = h.z, dist = d, age = age, is_king = false, conf = 1, zone = h.zone }
                end
            end
        end
    end
    return best
end

local function get_threat_near_point(ctx, px, py, radius, max_age)
    local now = ctx.time or 0
    local best, best_d = nil, radius or 750
    for _, info in pairs(state.known_enemies) do
        if (now - info.t) <= (max_age or 6.0) then
            local d = dist2d(info.x, info.y, px, py)
            if d < best_d then
                best_d = d
                best = info
            end
        end
    end
    for i = 1, #state.heard_threats do
        local h = state.heard_threats[i]
        if (now - h.t) <= math.min(max_age or 5.0, 4.5) then
            local d = dist2d(h.x, h.y, px, py)
            if d < best_d then
                best_d = d
                best = h
            end
        end
    end
    return best
end

local function is_near_crossfire_hotspot(x, y, radius)
    local r = radius or 850
    for i = 1, #state.crossfire_hotspots do
        local cf = state.crossfire_hotspots[i]
        if dist2d(x, y, cf.x, cf.y) <= r then return cf end
    end
    return nil
end

local function count_threats_near(ctx, x, y, radius)
    local now = ctx.time or 0
    local n = 0
    for _, info in pairs(state.known_enemies) do
        if (now - info.t) <= 7.0 and dist2d(info.x, info.y, x, y) <= radius then
            n = n + 1
        end
    end
    return n
end

-- ---------------------------------------------------------------------------
-- Active Extraction Zone Lookup (Uses Live extraction_started Coordinates!)
-- ---------------------------------------------------------------------------

local function get_active_exit(ctx)
    local sp = ctx.self or { x = 6000, y = 5000, z = 500 }
    if state.active_exit and state.active_exit.x and state.active_exit.y then
        local fb = STATIC_EXITS[state.active_exit.id] or STATIC_EXITS.EXT_CHURCH
        return {
            id = state.active_exit.id or fb.id,
            zone = state.active_exit.zone or fb.zone,
            x = state.active_exit.x,
            y = state.active_exit.y,
            z = state.active_exit.z or fb.z,
            watch_x = fb.watch_x, watch_y = fb.watch_y, watch_z = fb.watch_z,
        }
    end
    local active_id = ctx.active_extraction_id or (state.active_exit and state.active_exit.id)
    local zones = ctx.extraction_zones
    if zones and #zones > 0 then
        for i = 1, #zones do
            local ez = zones[i]
            if ez and ((active_id and ez.id == active_id) or ez.active or ez.is_active) then
                local fb = STATIC_EXITS[ez.id] or STATIC_EXITS.EXT_CHURCH
                return {
                    id = ez.id, zone = ez.zone or ez.zone_id or fb.zone,
                    x = ez.x or fb.x, y = ez.y or fb.y, z = ez.z or fb.z,
                    watch_x = fb.watch_x, watch_y = fb.watch_y, watch_z = fb.watch_z,
                }
            end
        end
    end
    if active_id and STATIC_EXITS[active_id] then return STATIC_EXITS[active_id] end
    local d_apts = dist2d(sp.x, sp.y, STATIC_EXITS.EXT_APTS.x, STATIC_EXITS.EXT_APTS.y)
    local d_ch = dist2d(sp.x, sp.y, STATIC_EXITS.EXT_CHURCH.x, STATIC_EXITS.EXT_CHURCH.y)
    return (d_apts >= d_ch) and STATIC_EXITS.EXT_APTS or STATIC_EXITS.EXT_CHURCH
end

-- ---------------------------------------------------------------------------
-- True Lane-Switch Flank Pivot (Breaks Defender_C Crossfire Traps!)
-- ---------------------------------------------------------------------------

local function trigger_lane_switch(ctx)
    local sp = ctx.self
    local now = ctx.time or 0
    if not sp or ctx.extraction_active or state.king_dead then return end
    if (ctx.round_time_remaining_s or 90) < 32 then return end
    if state.lane_switches >= 2 or (now - state.last_lane_switch_t) < 10.0 then return end

    local z = sp.zone or ""
    local new_route = nil
    local new_wp = 1

    if z == "Q1_A_Approach" or z == "Q1_Mid" or z == "Q1_Skybridge" then
        -- Crossfire in A-Approach / Mid / Skybridge -> flank cleanly to Banana / B-Lane!
        new_route = 2
        new_wp = 1
    elseif z == "Q1_B_Tunnel" or z == "Q1_B_Depot" then
        -- Crossfire in Banana / Site B -> flank cleanly to 2F Apartments / A-Lane!
        new_route = 1
        new_wp = 1
    elseif z == "Q1_A_Metro" then
        -- Crossfire on Site A -> rotate via Library / CT toward B
        new_route = 1
        new_wp = 6
    end

    if new_route and (new_route ~= state.route_idx or new_wp ~= state.wp_idx) then
        state.route_idx = new_route
        state.wp_idx = new_wp
        state.lane_switches = state.lane_switches + 1
        state.last_lane_switch_t = now
        safe_log("lane_switch from=" .. tostring(z) .. " to_r=" .. tostring(new_route))
    end
end

-- ---------------------------------------------------------------------------
-- Tactical Door Handling (Open, Silent Breach, C2, Careful Anti-Flank Seal)
-- ---------------------------------------------------------------------------

local function handle_doors(ctx, gx, gy, gz, opts)
    local doors = ctx.nearby_doors
    local sp = ctx.self
    if not doors or #doors == 0 or not sp or not (cmd and cmd.door_interact) then return false end

    opts = opts or {}
    local now = ctx.time or 0
    local sx, sy, sz = sp.x, sp.y, sp.z
    local gdx = (gx or sx) - sx
    local gdy = (gy or sy) - sy
    local gd_len = math.sqrt(gdx * gdx + gdy * gdy)
    if gd_len < 1 then gd_len = 1 end
    local gn_x, gn_y = gdx / gd_len, gdy / gd_len

    for i = 1, #doors do
        local d = doors[i]
        if d and d.id and d.x and d.y and math.abs((d.z or sz) - sz) <= 210 then
            local dist_d = dist2d(sx, sy, d.x, d.y)
            local cd_ok = (now - (state.door_cd[d.id] or -99)) >= 1.8
            local open, closed, locked, breached, wedged = door_status(d)
            local dot_goal = (dist_d > 10) and (((d.x - sx) * gn_x + (d.y - sy) * gn_y) / dist_d) or 1.0

            local on_path = (dot_goal > 0.08) or opts.force_nearby or (state.stuck_count >= 1)
            if on_path and dist_d <= 380 and cd_ok then
                if closed then
                    local ok = cmd.door_interact(d.id, "open")
                    state.door_cd[d.id] = now
                    if ok then
                        cmd.look_at(d.x + gn_x * 320, d.y + gn_y * 320, (d.z or sz) + 95)
                        return true
                    end
                elseif locked then
                    local sb = gad_count(sp, "silent_breach")
                    local c2 = gad_count(sp, "c2")
                    if sb > 0 and (not opts.urgent_breach or c2 == 0) then
                        local ok = cmd.door_interact(d.id, "silent_breach")
                        state.door_cd[d.id] = now + 1.5
                        if ok then
                            state.last_breach_pos = { x = d.x, y = d.y, z = d.z or sz }
                            state.last_breach_t = now
                            state.fortress_door = nil
                            safe_log("silent_breach " .. tostring(d.id))
                            return true
                        end
                    elseif c2 > 0 then
                        local ok = cmd.door_interact(d.id, "c2")
                        state.door_cd[d.id] = now + 2.0
                        if ok then
                            state.last_breach_pos = { x = d.x, y = d.y, z = d.z or sz }
                            state.last_breach_t = now
                            state.fortress_door = nil
                            safe_log("c2_breach " .. tostring(d.id))
                            return true
                        end
                    else
                        state.impassable_doors[d.id] = now + 12.0
                    end
                end
            end

            if opts.seal_behind and open and (not breached) and (not wedged) and dist_d <= 220 and cd_ok then
                local self_to_g = dist2d(sx, sy, gx, gy)
                local door_to_g = dist2d(d.x, d.y, gx, gy)
                if dot_goal < -0.45 and self_to_g < (door_to_g - 130) then
                    if opts.use_wedge and gad_count(sp, "wedge") > 0 then
                        local ok = cmd.door_interact(d.id, "wedge")
                        state.door_cd[d.id] = now + 6.0
                        if ok then
                            safe_log("wedge_behind " .. tostring(d.id))
                            return true
                        end
                    else
                        local ok = cmd.door_interact(d.id, "close")
                        state.door_cd[d.id] = now + 4.0
                        if ok then return true end
                    end
                end
            end
        end
    end
    return false
end

-- ---------------------------------------------------------------------------
-- Proactive Pre-Aim Sector Controller
-- ---------------------------------------------------------------------------

local function update_look_sector(ctx, gx, gy, gz, override_threat)
    local sp = ctx.self
    if not sp or not sp.x then return end
    local now = ctx.time or 0
    local sx, sy, sz = sp.x, sp.y, sp.z

    if override_threat and override_threat.x and override_threat.y then
        cmd.look_at(override_threat.x, override_threat.y, (override_threat.z or sz) + 95)
        return
    end

    if (now - state.last_dmg_time) <= 2.2 then
        if state.last_dmg_yaw then
            cmd.look_yaw(state.last_dmg_yaw)
            return
        elseif state.last_dmg_pos then
            cmd.look_at(state.last_dmg_pos.x, state.last_dmg_pos.y, (state.last_dmg_pos.z or sz) + 95)
            return
        end
    end

    local intel = get_nearest_threat_intel(ctx, 2100, 4.5)
    if intel and (intel.conf >= 2 or intel.age <= 3.0) then
        cmd.look_at(intel.x, intel.y, (intel.z or sz) + 95)
        return
    end

    local doors = ctx.nearby_doors
    if doors and gx and gy then
        local gd = dist2d(sx, sy, gx, gy)
        if gd > 120 then
            local gnx, gny = (gx - sx) / gd, (gy - sy) / gd
            local best_d, best_dist = nil, 980
            for i = 1, #doors do
                local d = doors[i]
                if d and d.x and d.y and math.abs((d.z or sz) - sz) <= 200 then
                    local dd = dist2d(sx, sy, d.x, d.y)
                    if dd > 130 and dd < best_dist then
                        local dot = ((d.x - sx) * gnx + (d.y - sy) * gny) / dd
                        if dot > 0.35 then
                            best_dist = dd
                            best_d = d
                        end
                    end
                end
            end
            if best_d then
                cmd.look_at(best_d.x, best_d.y, (best_d.z or sz) + 95)
                return
            end
        end
    end

    if gx and gy and dist2d(sx, sy, gx, gy) > 100 then
        local base_yaw = yaw_to(sx, sy, gx, gy)
        state.scan_phase = (state.scan_phase + 1) % 6
        local offset = (state.scan_phase == 2 and 22) or (state.scan_phase == 5 and -22) or 0
        cmd.look_yaw(wrap_angle(base_yaw + offset))
    end
end

-- ---------------------------------------------------------------------------
-- Utility Engine (Arc/Doorway Frags, Pop-Flashes, Smoke Economy, Decoys)
-- ---------------------------------------------------------------------------

local function compute_throw_point(ctx, tx, ty, tz)
    local sp = ctx.self
    local sx, sy, sz = sp.x, sp.y, sp.z
    local td = dist2d(sx, sy, tx, ty)
    if td < 100 then return tx, ty, (tz or sz) + 70, false end

    local tnx, tny = (tx - sx) / td, (ty - sy) / td
    if ray_is_blocked(sx, sy, sz + 135, sx + tnx * 145, sy + tny * 145, sz + 135) == true then
        local doors = ctx.nearby_doors
        if doors then
            for i = 1, #doors do
                local d = doors[i]
                if d and d.x and d.y and math.abs((d.z or sz) - sz) <= 200 then
                    local open = door_status(d)
                    local dd = dist2d(sx, sy, d.x, d.y)
                    if open and dd >= 130 and dd < td then
                        local dot = ((d.x - sx) * tnx + (d.y - sy) * tny) / dd
                        if dot > 0.58 and dist2d(d.x, d.y, tx, ty) <= 1150 then
                            return d.x + tnx * 240, d.y + tny * 240, (d.z or sz) + 90, true
                        end
                    end
                end
            end
        end
        return tx, ty, (tz or sz) + 80, false
    end
    return tx, ty, (tz or sz) + 75, true
end

local function try_pre_utility(ctx, goal_x, goal_y, goal_z, is_extract)
    local sp = ctx.self
    local now = ctx.time or 0
    if not sp then return false end

    local intel = get_nearest_threat_intel(ctx, 2100, 5.0)
    if intel and intel.dist >= 440 then
        local cluster = count_threats_near(ctx, intel.x, intel.y, 540)
        local near_cf = is_near_crossfire_hotspot(intel.x, intel.y, 750) ~= nil
        local near_breach = state.last_breach_pos and (now - state.last_breach_t) <= 3.5
            and dist2d(intel.x, intel.y, state.last_breach_pos.x, state.last_breach_pos.y) <= 850

        -- FRAG: zero-exposure kill/soften on stacks, King, breach, or campers
        if g_count(sp, "frag") > 0 and (now - state.last_frag_t) >= 5.5
           and intel.dist >= 580 and intel.dist <= 2050
           and (intel.conf >= 2 or intel.age <= 3.0)
           and (cluster >= 2 or near_cf or intel.is_king or is_extract or near_breach or intel.dist <= 1450) then
            local px, py, pz, clean = compute_throw_point(ctx, intel.x, intel.y, intel.z)
            if clean and dist2d(sp.x, sp.y, px, py) >= 550 then
                local ok = cmd.throw_frag(px, py, pz)
                state.last_frag_t = ok and now or (now - 4.5)
                if ok then
                    safe_log("pre_frag dist=" .. tostring(math.floor(intel.dist)))
                    return true
                end
            end
        end

        -- FLASH: pop-flash before peeking defender or crossfire angle
        if g_count(sp, "flash") > 0 and (now - state.last_flash_t) >= 5.2
           and intel.dist >= 440 and intel.dist <= 1750
           and (intel.conf >= 2 or intel.age <= 3.0) then
            local px, py, pz, clean = compute_throw_point(ctx, intel.x, intel.y, intel.z)
            if clean and dist2d(sp.x, sp.y, px, py) >= 420 then
                local ok = cmd.throw_flash(px, py, pz)
                state.last_flash_t = ok and now or (now - 4.2)
                if ok then
                    state.pop_flash_ready_t = now + 0.5
                    safe_log("pre_flash dist=" .. tostring(math.floor(intel.dist)))
                    return true
                end
            end
        end
    end

    -- DECOY: pull defender crosshairs & cameras off our lane
    if g_count(sp, "decoy") > 0 and (now - state.last_decoy_t) >= 15.0
       and (ctx.enemies_alive or 0) > 0 and goal_x and goal_y then
        local gd = dist2d(sp.x, sp.y, goal_x, goal_y)
        if (is_extract and gd >= 800 and gd <= 2800) or ((not is_extract) and now >= 9.0 and gd >= 600 and gd <= 2200) then
            local ang = math.rad(yaw_to(sp.x, sp.y, goal_x, goal_y) + 52)
            local ok = cmd.throw_decoy(sp.x + math.cos(ang) * 1100, sp.y + math.sin(ang) * 1100, (sp.z or 400) + 70)
            state.last_decoy_t = ok and now or (now - 14.0)
            if ok then
                safe_log("decoy_bait")
                return true
            end
        end
    end

    return false
end

-- ---------------------------------------------------------------------------
-- High-Speed Directional Combat Strafe (~290 cm/s -> Full 0.72x DodgeMult!)
-- ---------------------------------------------------------------------------

local function choose_combat_strafe(ctx, tx, ty)
    local sp = ctx.self
    local now = ctx.time or 0
    local sx, sy, sz = sp.x, sp.y, sp.z

    local dx, dy = tx - sx, ty - sy
    local d = math.sqrt(dx * dx + dy * dy)
    if d < 10 then return "right" end
    local fx, fy = dx / d, dy / d
    local rx, ry = -fy, fx
    local lx, ly = fy, -fx

    local right_blocked = (ray_is_blocked(sx, sy, sz + 90, sx + rx * 195, sy + ry * 195, sz + 90) == true)
    local left_blocked  = (ray_is_blocked(sx, sy, sz + 90, sx + lx * 195, sy + ly * 195, sz + 90) == true)

    if right_blocked and not left_blocked then
        state.strafe_dir = "left"
        state.strafe_flip_t = now + 1.0
    elseif left_blocked and not right_blocked then
        state.strafe_dir = "right"
        state.strafe_flip_t = now + 1.0
    elseif now >= (state.strafe_flip_t or 0) then
        state.strafe_dir = (state.strafe_dir == "right") and "left" or "right"
        state.strafe_flip_t = now + 1.0
    end
    return state.strafe_dir
end

-- ---------------------------------------------------------------------------
-- Emergency Retreat (Multi-Threat Cover + Smoke Sever + Strict Extract Cap)
-- ---------------------------------------------------------------------------

local function trigger_retreat(ctx, threats, duration, drop_smoke)
    local sp = ctx.self
    local now = ctx.time or 0
    if not sp then return end

    local dur = duration or 1.7
    if ctx.extraction_active then
        local t_rem = ctx.extraction_time_remaining_s or 60
        if t_rem <= 14 then return end -- Never retreat out of time during final extract sprint
        dur = math.min(dur, 1.2)
    end

    state.mode = "RETREAT"
    state.retreat_until = now + dur
    state.retreat_hard_end = now + dur + 1.1
    state.hot_pos = { x = sp.x, y = sp.y, z = sp.z }
    state.retreat_threats = threats

    local tx, ty, tz = nil, nil, nil
    if threats then
        if threats.x and threats.y then
            tx, ty, tz = threats.x, threats.y, threats.z
        elseif #threats > 0 then
            tx, ty, tz = 0, 0, 0
            for i = 1, #threats do
                tx = tx + (threats[i].x or sp.x)
                ty = ty + (threats[i].y or sp.y)
                tz = tz + (threats[i].z or sp.z)
            end
            tx, ty, tz = tx / #threats, ty / #threats, tz / #threats
        end
    end

    -- Smoke economy: save last smoke for extraction unless critical crossfire or low HP
    local smokes_left = g_count(sp, "smoke")
    local ok_to_smoke = drop_smoke and smokes_left > 0 and (now - state.last_smoke_t) >= 7.0
        and (ctx.extraction_active or smokes_left >= 2 or (sp.hp or 100) <= (sp.max_hp or 100) * 0.65 or g_count(sp, "flash") == 0)

    if ok_to_smoke then
        local sx, sy, sz = sp.x, sp.y, sp.z
        local smx, smy
        if tx and ty and dist2d(sx, sy, tx, ty) > 220 then
            local d = dist2d(sx, sy, tx, ty)
            local dist_out = math.min(480.0, math.max(280.0, d * 0.42))
            smx = sx + (tx - sx) * (dist_out / d)
            smy = sy + (ty - sy) * (dist_out / d)
        else
            local rad = math.rad(sp.yaw or 0)
            smx, smy = sx + math.cos(rad) * 340, sy + math.sin(rad) * 340
        end
        if not has_smoke_near(ctx, smx, smy, 380) then
            local ok = cmd.throw_smoke(smx, smy, sz + 30)
            state.last_smoke_t = ok and now or (now - 6.0)
            if ok then safe_log("crossfire_smoke") end
        end
    end

    local cov = find_best_cover(ctx, threats, {
        min_dist = 240, max_dist = 1400, hot_pos = state.hot_pos,
    })

    cmd.set_ads(false)
    cmd.set_strafe("none")
    if cov then
        state.retreat_cov_id = cov.id
        cmd.take_cover_node(cov.id, "sprint")
    else
        state.retreat_cov_id = nil
        local away_yaw = (tx and ty) and wrap_angle(yaw_to(tx, ty, sp.x, sp.y) + 40) or wrap_angle((sp.yaw or 0) + 150)
        local rad = math.rad(away_yaw)
        cmd.move_to(sp.x + math.cos(rad) * 440, sp.y + math.sin(rad) * 440, sp.z, "sprint")
    end
end

-- ---------------------------------------------------------------------------
-- Active Combat Micro (Always-On ADS 1v1 + Instant Crossfire Sever & Pivot)
-- ---------------------------------------------------------------------------

local function handle_combat(ctx)
    local vis = ctx.visible_enemies
    local sp = ctx.self
    local now = ctx.time or 0
    if not vis or #vis == 0 or not sp then return false end

    local n_vis = #vis
    local king_e = nil
    local closest_e = vis[1]
    local best_ang_e = vis[1]
    local cx, cy, cz = 0, 0, 0
    local threats = {}

    for i = 1, n_vis do
        local e = vis[i]
        threats[#threats + 1] = { x = e.x or sp.x, y = e.y or sp.y, z = e.z or sp.z }
        cx = cx + (e.x or sp.x)
        cy = cy + (e.y or sp.y)
        cz = cz + (e.z or sp.z)
        if e.is_king then king_e = e end
        if (e.dist_cm or 9999) < (closest_e.dist_cm or 9999) then closest_e = e end
        if math.abs(e.rel_angle_deg or 180) < math.abs(best_ang_e.rel_angle_deg or 180) then best_ang_e = e end
    end
    cx, cy, cz = cx / n_vis, cy / n_vis, cz / n_vis

    -- Detect hidden 2nd flanker shooting from > 38 deg off visible target
    local hidden_crossfire = false
    if n_vis == 1 and (now - state.last_dmg_time) <= 0.9 and state.last_dmg_yaw then
        local vis_yaw = yaw_to(sp.x, sp.y, closest_e.x, closest_e.y)
        if math.abs(angle_diff(state.last_dmg_yaw, vis_yaw)) > 38 then
            hidden_crossfire = true
            local rad = math.rad(state.last_dmg_yaw)
            threats[#threats + 1] = { x = sp.x + math.cos(rad) * 900, y = sp.y + math.sin(rad) * 900, z = sp.z }
        end
    end

    -- Extraction pad commit: hold [E] if ON pad (same floor) and NO enemy is blocking pad (<= 320 cm)!
    if ctx.extraction_active then
        local ex = get_active_exit(ctx)
        local same_floor = math.abs((sp.z or 0) - ex.z) <= 135
        local self_pad_d = dist2d(sp.x, sp.y, ex.x, ex.y)
        local pad_blocked = false
        for i = 1, n_vis do
            local e = vis[i]
            if dist2d(e.x, e.y, ex.x, ex.y) <= 320 and math.abs((e.z or ex.z) - ex.z) <= 145 then
                pad_blocked = true
                break
            end
        end
        local pad_smoked = has_smoke_near(ctx, ex.x, ex.y, 430)
        local t_rem = ctx.extraction_time_remaining_s or 60

        if same_floor and self_pad_d <= 255 and (not pad_blocked)
           and (pad_smoked or n_vis == 1 or t_rem <= 9.0) and ((sp.hp or 100) > 42 or t_rem <= 6.0) then
            cmd.look_at(closest_e.x, closest_e.y, (closest_e.z or sp.z) + 95)
            cmd.set_target_policy("nearest_dist", closest_e.id)
            cmd.set_fire_mode((closest_e.dist_cm or 999) <= 1500 and "auto" or "burst")
            cmd.set_ads(true)
            cmd.set_strafe("none")
            cmd.extract()
            return true
        end
    end

    state.planting_id = nil

    -- Reloading / Blind / Concussed -> immediate cover
    local ammo_empty = (sp.reloading == true) or ((sp.ammo or 10) <= 2 and (sp.reserve_ammo or 0) > 0)
    if ammo_empty or sp.blind or sp.concussed then
        cmd.look_at(closest_e.x, closest_e.y, (closest_e.z or sp.z) + 95)
        cmd.set_fire_mode("burst")
        trigger_retreat(ctx, threats, 1.7, (n_vis >= 2 or hidden_crossfire or sp.blind))
        return true
    end

    -- CROSSFIRE PROTECTION (>= 2 visible OR hidden flanker) -> smoke/flash + cover + LANE SWITCH!
    local time_crit = ((ctx.round_time_remaining_s or 90) < 12)
        or (ctx.extraction_active and (ctx.extraction_time_remaining_s or 60) < 14)
    if (n_vis >= 2 or hidden_crossfire) and (not time_crit) then
        state.crossfire_hotspots[#state.crossfire_hotspots + 1] = { x = cx, y = cy, z = cz, t = now, count = math.max(2, n_vis) }

        local prio = (king_e and (king_e.dist_cm or 9999) < 1200) and king_e or closest_e
        cmd.look_at(prio.x, prio.y, (prio.z or sp.z) + 95)
        cmd.set_target_policy(king_e and "king_first" or "nearest_dist", prio.id)
        cmd.set_fire_mode("burst")

        local flashed = false
        if g_count(sp, "flash") > 0 and (now - state.last_flash_t) >= 5.2
           and (closest_e.dist_cm or 0) >= 440 and (closest_e.dist_cm or 9999) <= 2000 then
            local ok = cmd.throw_flash(cx, cy, cz + 90)
            state.last_flash_t = ok and now or (now - 4.2)
            if ok then
                flashed = true
                safe_log("crossfire_flash n=" .. tostring(n_vis))
            end
        end

        trigger_retreat(ctx, threats, 1.7, not flashed)
        -- Pivot to a fresh flank lane instead of re-peeking a 2v1 stack!
        trigger_lane_switch(ctx)
        return true
    end

    -- CLEAN 1v1 DUEL: Always-On ADS + 290 cm/s Directional Strafe + Clean Kill Finish!
    local target = king_e or best_ang_e or closest_e
    local dist = target.dist_cm or dist3d(sp.x, sp.y, sp.z, target.x, target.y, target.z)
    local engage_dur = now - (state.engage_start or now)

    -- During Extraction transit, don't stop for a long-range (>1700 cm) sniper duel if we can sprint to exit!
    if ctx.extraction_active and dist > 1700 then
        local ex = get_active_exit(ctx)
        if dist2d(target.x, target.y, ex.x, ex.y) > 500 then
            cmd.look_at(target.x, target.y, (target.z or sp.z) + 95)
            cmd.set_fire_mode("burst")
            cmd.set_ads(false)
            cmd.set_strafe("none")
            cmd.set_stance("sprint")
            cmd.move_to(ex.x, ex.y, ex.z, "sprint")
            return true
        end
    end

    -- Finish 1v1 opponent cleanly; only reset Exposure Debt if duel stalls >= 2.5s at range
    if (not target.is_king) and (not time_crit) and (not ctx.extraction_active) and dist > 750 and engage_dur >= 2.5 then
        cmd.look_at(target.x, target.y, (target.z or sp.z) + 95)
        cmd.set_fire_mode("burst")
        trigger_retreat(ctx, threats, 1.5, (sp.hp or 100) <= 55)
        return true
    end

    cmd.look_at(target.x, target.y, (target.z or sp.z) + 95)
    cmd.set_target_policy(target.is_king and "king_first" or "nearest_angle", target.id)
    if dist <= 1650 then
        cmd.set_fire_mode("auto")
    elseif dist <= 2800 then
        cmd.set_fire_mode("burst")
    else
        cmd.set_fire_mode("tap")
    end

    -- Keep ADS = true even at close-mid range (48.9%+ hit_rate & headshot boost while strafing ~290 cm/s!)
    cmd.set_ads(true)
    cmd.set_stance("walk")
    cmd.set_strafe(choose_combat_strafe(ctx, target.x, target.y))
    cmd.stop()
    return true
end

-- ---------------------------------------------------------------------------
-- Goldilocks Stance Controller (Gen 0 Stealth + Gen 1 Zero-Draw Tempo!)
-- ---------------------------------------------------------------------------

local function has_unvisited_door_ahead(ctx, gx, gy)
    local doors = ctx.nearby_doors
    local sp = ctx.self
    if not doors or not sp or not gx then return false end
    local sx, sy, sz = sp.x, sp.y, sp.z
    local gd = dist2d(sx, sy, gx, gy)
    if gd < 100 then return false end
    local gnx, gny = (gx - sx) / gd, (gy - sy) / gd
    for i = 1, #doors do
        local d = doors[i]
        if d and d.x and d.y and math.abs((d.z or sz) - sz) <= 200 then
            local dd = dist2d(sx, sy, d.x, d.y)
            if dd <= 720 then
                local dot = ((d.x - sx) * gnx + (d.y - sy) * gny) / math.max(1, dd)
                if dot > 0.30 then
                    local rm = d.room or ""
                    local rm2 = d.secondary_room or ""
                    if (rm ~= "" and not state.visited_rooms[rm]) or (rm2 ~= "" and not state.visited_rooms[rm2]) then
                        return true
                    end
                end
            end
        end
    end
    return false
end

local function is_approaching_unvisited_room(sx, sy, sz, radius)
    local r = radius or 1150
    for i = 1, #SWEEP_ROOMS do
        local rm = SWEEP_ROOMS[i]
        if (not state.visited_rooms[rm.id]) and math.abs(sz - rm.z) <= 210 and dist2d(sx, sy, rm.x, rm.y) <= r then
            return true
        end
    end
    return false
end

local function choose_travel_stance(ctx, gx, gy, gz, is_extract)
    local sp = ctx.self
    local now = ctx.time or 0
    local sx, sy, sz = sp.x, sp.y, sp.z
    local dist_goal = dist3d(sx, sy, sz, gx, gy, gz)
    local near_intel = get_nearest_threat_intel(ctx, 1850, 5.5)
    local enemies_left = ctx.enemies_alive or 6

    -- Extraction: SPRINT cleanly to the active exit! Never crouch-crawl across the map!
    if is_extract then
        if enemies_left == 0 then return "sprint" end
        local t_rem = ctx.extraction_time_remaining_s or ctx.round_time_remaining_s or 60
        if t_rem < 26 or dist_goal > 950 then return "sprint" end
        if near_intel and near_intel.dist <= 900 and t_rem >= 26 then return "walk" end
        return "sprint"
    end

    -- Safe spawn sprint ONLY inside Q1_Start (<= 3.0s, <= 1450 cm -> zero noise leak into Q1_A_Approach!)
    local dist_spawn = dist2d(sx, sy, state.spawn_x, state.spawn_y)
    if now <= 3.0 and dist_spawn < 1450 and (not near_intel) then
        return "sprint"
    end

    -- Late-round anti-time_expired acceleration (ZERO draws!)
    local r_rem = ctx.round_time_remaining_s or 90
    if r_rem < 26 then
        return (near_intel and near_intel.dist < 850) and "walk" or "sprint"
    end
    if r_rem < 42 and (not near_intel) then
        return "walk"
    end

    -- Endgame hunter mode (<= 2 enemies left, low crossfire risk): fast sweep of remaining rooms!
    if enemies_left <= 2 then
        if near_intel and near_intel.dist <= 1300 then return "crouch" end
        return "sprint"
    end

    -- GEN 0 STEALTH ADVANTAGE (0.32s bot delay + 0 CCTV noise): crouch near threats, unvisited doors & unvisited rooms!
    if near_intel and near_intel.dist <= 1850 then
        return "crouch"
    end
    if has_unvisited_door_ahead(ctx, gx, gy) or is_approaching_unvisited_room(sx, sy, sz, 1150) then
        return "crouch"
    end

    -- Fast transit across already-cleared rooms/corridors
    local cur_room = sp.room or ""
    if cur_room ~= "" and state.visited_rooms[cur_room] and (not near_intel) then
        return "sprint"
    end
    return "walk"
end

-- ---------------------------------------------------------------------------
-- Opportunistic Terminal Plant (Only When Safe & On-Path)
-- ---------------------------------------------------------------------------

local function find_opportunistic_terminal(ctx)
    local sp = ctx.self
    if not sp then return nil end
    if (ctx.king_alive == false) or ctx.extraction_active then return nil end
    if state.terminal_hack_active or state.promotion_chosen or sp.echolocation_active then return nil end
    if (ctx.round_time_remaining_s or 90) < 58 then return nil end
    if (ctx.enemies_alive or 6) <= 2 then return nil end

    if state.king_pos and ((ctx.time or 0) - state.king_pos.t) <= 10.0
       and dist2d(sp.x, sp.y, state.king_pos.x, state.king_pos.y) <= 2000 then
        return nil
    end
    if get_nearest_threat_intel(ctx, 1250, 4.0) then return nil end

    local best, best_d = nil, 560
    for id, tm in pairs(STATIC_TERMINALS) do
        if (not state.secured_terminals[id]) and (not state.planted_terminals[id]) then
            local d = dist3d(sp.x, sp.y, sp.z, tm.x, tm.y, tm.z)
            if d < best_d then
                best_d = d
                best = tm
            end
        end
    end
    return best
end

-- ---------------------------------------------------------------------------
-- Main Hunt Goal Selection
-- ---------------------------------------------------------------------------

local function select_hunt_goal(ctx)
    local sp = ctx.self
    local now = ctx.time or 0
    local sx, sy, sz = sp.x, sp.y, sp.z
    local has_util = (g_count(sp, "flash") + g_count(sp, "frag")) > 0
    local r_rem = ctx.round_time_remaining_s or 90

    -- 1) Active King intel
    if state.king_pos and (now - state.king_pos.t) <= 18.0 then
        local kp = state.king_pos
        if dist2d(sx, sy, kp.x, kp.y) > 220 then
            return kp.x, kp.y, kp.z, kp.zone
        else
            state.king_pos = nil
        end
    end

    -- 2) Sonar echo clouds (prefer King, else most isolated defender)
    local echoes = ctx.echo_clouds
    if echoes and #echoes > 0 then
        local best_ec, best_sc = nil, -1e9
        for i = 1, #echoes do
            local ec = echoes[i]
            if ec and ec.x and ec.y then
                local d = dist3d(sx, sy, sz, ec.x, ec.y, ec.z or sz)
                local neighbors = 0
                for j = 1, #echoes do
                    if j ~= i and echoes[j] and echoes[j].x and dist2d(ec.x, ec.y, echoes[j].x, echoes[j].y) <= 650 then
                        neighbors = neighbors + 1
                    end
                end
                local sc = (ec.is_king and 2400 or 0) - d - neighbors * 620
                if sc > best_sc then
                    best_sc = sc
                    best_ec = ec
                end
            end
        end
        if best_ec then
            return best_ec.x, best_ec.y, best_ec.z or sz, best_ec.zone
        end
    end

    -- 3) Locked Fortress door (high-probability King room)
    if state.fortress_door and (gad_count(sp, "silent_breach") + gad_count(sp, "c2")) > 0 then
        local fd = state.fortress_door
        if dist2d(sx, sy, fd.x, fd.y) <= 2200 then
            return fd.x, fd.y, fd.z, nil
        end
    end

    -- 4) Isolated nearby contact/heard intel (avoid re-peeking active crossfire hotspot!)
    local intel = get_nearest_threat_intel(ctx, 1950, 5.0)
    if intel and intel.dist > 260 then
        local cluster = count_threats_near(ctx, intel.x, intel.y, 550)
        local cf = is_near_crossfire_hotspot(intel.x, intel.y, 850)
        local safe_push = intel.is_king or (cluster <= 1 and not cf) or (r_rem < 30)
        if safe_push then
            return intel.x, intel.y, intel.z, intel.zone
        end
    end

    -- 5) Structured route (with crossfire-hotspot skip)
    local route = ROUTES[state.route_idx] or ROUTES[1]
    while state.wp_idx <= #route do
        local wp = route[state.wp_idx]
        local d = dist2d(sx, sy, wp.x, wp.y)
        local dz = math.abs((wp.z or sz) - sz)
        local visited_rm = wp.room and state.visited_rooms[wp.room]
        local cf_block = (r_rem >= 32) and (is_near_crossfire_hotspot(wp.x, wp.y, 800) ~= nil)
        if (d <= 540 and dz <= 210) or visited_rm or cf_block or state.stuck_count >= 2 then
            state.wp_idx = state.wp_idx + 1
            state.stuck_count = 0
        else
            return wp.x, wp.y, wp.z, wp.zone
        end
    end

    -- 6) Complete Nearest-Neighbor Room Sweep (all 13 rooms -> 0 draws)
    local best_rm, best_d = nil, 1e9
    for i = 1, #SWEEP_ROOMS do
        local rm = SWEEP_ROOMS[i]
        if not state.visited_rooms[rm.id] then
            local d = dist3d(sx, sy, sz, rm.x, rm.y, rm.z)
            if is_near_crossfire_hotspot(rm.x, rm.y, 800) and (not has_util) and r_rem >= 28 then
                d = d + 3500
            end
            if d < best_d then
                best_d = d
                best_rm = rm
            end
        end
    end
    if best_rm then
        return best_rm.x, best_rm.y, best_rm.z, best_rm.zone
    end

    -- All 13 rooms checked -> sweep oldest room
    local oldest_rm, oldest_t = SWEEP_ROOMS[1], 1e9
    for i = 1, #SWEEP_ROOMS do
        local rm = SWEEP_ROOMS[i]
        local vt = state.visited_rooms[rm.id] or -999
        if dist2d(sx, sy, rm.x, rm.y) > 650 and vt < oldest_t then
            oldest_t = vt
            oldest_rm = rm
        end
    end
    state.visited_rooms[oldest_rm.id] = nil
    return oldest_rm.x, oldest_rm.y, oldest_rm.z, oldest_rm.zone
end

-- ---------------------------------------------------------------------------
-- Entrypoint 1: on_match_start(ctx)
-- ---------------------------------------------------------------------------

function on_match_start(ctx)
    reset_state(ctx)
    local sp = (ctx and ctx.self) or {}
    calibrate_raycast(sp)

    cmd.set_target_policy("king_first")
    cmd.set_fire_mode("auto")
    cmd.set_ads(false)
    cmd.set_strafe("none")

    local route = ROUTES[state.route_idx] or ROUTES[1]
    local wp1 = route[1]
    cmd.set_stance("sprint")
    cmd.move_to(wp1.x, wp1.y, wp1.z, "sprint")
    cmd.look_at(wp1.x, wp1.y, wp1.z + 95)
    safe_log(string.format("match_start r=%d route=%d util=fl%d/sm%d/fr%d/dc%d",
        state.round, state.route_idx,
        g_count(sp, "flash"), g_count(sp, "smoke"), g_count(sp, "frag"), g_count(sp, "decoy")))
end

-- ---------------------------------------------------------------------------
-- Entrypoint 2: on_event(ctx, ev)
-- ---------------------------------------------------------------------------

function on_event(ctx, ev)
    ensure_state(ctx)
    local sp = (ctx and ctx.self) or {}
    calibrate_raycast(sp)
    update_memory(ctx)

    local now = (ctx and ctx.time) or 0
    local etype = string.lower(tostring((ev and (ev.type or ev.event or ev.kind or ev.name)) or ""))

    if etype == "system_promotion_triggered" then
        state.promotion_chosen = true
        state.terminal_hack_active = false
        local pick = (ctx.king_alive ~= false and not sp.echolocation_active) and "sonar" or "assault"
        cmd.choose_promotion(pick)
        safe_log("promotion=" .. pick)
        return
    end

    if etype == "commander_down" or etype == "extraction_started" then
        state.king_dead = true
        state.king_pos = nil
        state.planting_id = nil
        state.watch_term_id = nil
        -- Immediately cancel any pre-extraction retreat/reposition loops!
        state.retreat_until = -99
        state.retreat_hard_end = -99
        state.reposition_until = -99
        state.mode = "EXTRACT"

        if ev then
            local eid = ev.active_exit_id or ev.exit_id
            local ez = ev.active_exit_zone
            local ex_x, ex_y, ex_z = ev.active_exit_x, ev.active_exit_y, ev.active_exit_z
            if eid or ex_x then
                local prev = state.active_exit or {}
                state.active_exit = {
                    id = eid or prev.id,
                    zone = ez or prev.zone,
                    x = ex_x or prev.x,
                    y = ex_y or prev.y,
                    z = ex_z or prev.z,
                }
            end
        end

        local ex = get_active_exit(ctx)
        cmd.set_ads(false)
        cmd.set_strafe("none")
        cmd.set_stance("sprint")
        if (ctx.enemies_alive or 1) == 0 then
            cmd.extract()
        else
            cmd.move_to(ex.x, ex.y, ex.z, "sprint")
        end
        update_look_sector(ctx, ex.x, ex.y, ex.z, nil)
        safe_log("extract_start id=" .. tostring(ex.id))
        return
    end

    if etype == "took_damage" then
        state.last_dmg_time = now
        state.planting_id = nil

        local tyaw = ev and ev.from_dir_yaw
        local src = string.lower(tostring((ev and ev.source) or "bullet"))
        local tx, ty, tz = nil, nil, sp.z

        if type(tyaw) == "number" then
            cmd.look_yaw(tyaw)
            local rad = math.rad(tyaw)
            tx = sp.x + math.cos(rad) * 900
            ty = sp.y + math.sin(rad) * 900
        else
            local vis = ctx.visible_enemies or {}
            if #vis > 0 then
                tx, ty, tz = vis[1].x, vis[1].y, vis[1].z
                tyaw = yaw_to(sp.x, sp.y, tx, ty)
                cmd.look_yaw(tyaw)
            else
                local intel = get_nearest_threat_intel(ctx, 2200, 2.0)
                if intel then
                    tx, ty, tz = intel.x, intel.y, intel.z
                    tyaw = yaw_to(sp.x, sp.y, tx, ty)
                    cmd.look_yaw(tyaw)
                else
                    tyaw = wrap_angle((sp.yaw or 0) + 180)
                    cmd.look_yaw(tyaw)
                    local rad = math.rad(tyaw)
                    tx, ty = sp.x + math.cos(rad) * 900, sp.y + math.sin(rad) * 900
                end
            end
        end

        state.last_dmg_yaw = tyaw
        state.last_dmg_pos = { x = tx, y = ty, z = tz }

        -- During active Extraction on pad: don't break channel unless pad blocked or critical
        if ctx.extraction_active then
            local ex = get_active_exit(ctx)
            if math.abs((sp.z or 0) - ex.z) <= 135 and dist2d(sp.x, sp.y, ex.x, ex.y) <= 255 and (sp.hp or 100) > 45 then
                cmd.set_ads(true)
                cmd.extract()
                return
            end
        end

        local vis = ctx.visible_enemies or {}
        local rel = math.abs(angle_diff(tyaw, sp.yaw or 0))
        local threats = { { x = tx, y = ty, z = tz } }
        local hidden_cf = false
        for i = 1, #vis do
            threats[#threats + 1] = { x = vis[i].x, y = vis[i].y, z = vis[i].z }
            if math.abs(angle_diff(tyaw, yaw_to(sp.x, sp.y, vis[i].x, vis[i].y))) > 38 then
                hidden_cf = true
            end
        end

        local flanked = (#vis == 0) or (rel > 52) or hidden_cf
        if src == "frag" or src == "breach" or #vis >= 2 or flanked or sp.reloading then
            if #vis >= 2 or hidden_cf then
                state.crossfire_hotspots[#state.crossfire_hotspots + 1] = { x = tx, y = ty, z = tz, t = now, count = 2 }
                trigger_lane_switch(ctx)
            end
            trigger_retreat(ctx, threats, 1.7, (#vis >= 2 or hidden_cf or flanked))
        else
            cmd.set_stance("walk")
            cmd.set_ads(true)
            cmd.set_strafe(choose_combat_strafe(ctx, tx, ty))
            cmd.set_fire_mode("auto")
        end
        return
    end

    if etype == "enemy_killed" then
        state.last_kill_time = now
        local kid = ev and (ev.bot_id or ev.victim_id or ev.id)
        if kid then state.known_enemies[kid] = nil end
        local role = string.lower(tostring((ev and ev.role) or ""))
        if role:find("king") or role:find("command") then
            state.king_dead = true
            state.king_pos = nil
        end

        -- Never stall in reposition during Extraction!
        local vis = ctx.visible_enemies or {}
        local near_other = get_nearest_threat_intel(ctx, 1650, 4.0)
        if #vis == 0 and (ctx.enemies_alive or 0) > 0 and (not ctx.extraction_active) and (not state.king_dead) then
            local recently_hit = (now - state.last_dmg_time) <= 2.5
            if (sp.ammo or 20) < 10 or sp.reloading or near_other or recently_hit then
                state.mode = "REPOSITION"
                state.reposition_until = now + 1.3
                state.hot_pos = { x = sp.x, y = sp.y, z = sp.z }
                local cov = find_best_cover(ctx, near_other, {
                    min_dist = 280, max_dist = 1100, hot_pos = state.hot_pos,
                })
                if cov then
                    state.reposition_cov_id = cov.id
                    cmd.set_ads(false)
                    cmd.set_strafe("none")
                    cmd.take_cover_node(cov.id, "walk")
                end
            end
        end
        return
    end

    if etype == "heard_intel" then
        local hx, hy, hz = ev and ev.x, ev and ev.y, ev and ev.z
        if type(hx) == "number" and type(hy) == "number" then
            state.heard_threats[#state.heard_threats + 1] = {
                x = hx, y = hy, z = hz or sp.z or 0,
                t = now, unc = (ev and ev.uncertainty_m) or 4.0, zone = ev and ev.zone,
            }
            local vis = ctx.visible_enemies or {}
            if #vis == 0 and state.mode ~= "RETREAT" and dist3d(sp.x, sp.y, sp.z, hx, hy, hz or sp.z) <= 1750 then
                cmd.look_at(hx, hy, (hz or sp.z) + 95)
            end
        end
        return
    end

    if etype == "door_hack_started" then
        local tid = (ev and (ev.terminal_id or ev.id)) or state.planting_id
        if tid then
            state.planted_terminals[tid] = true
            state.watch_term_id = tid
            state.watch_term_until = now + 3.5
        end
        state.planting_id = nil
        state.terminal_hack_active = true
        return
    end

    if etype == "door_hack_disarmed" then
        local tid = (ev and (ev.terminal_id or ev.id)) or state.watch_term_id
        if tid then state.secured_terminals[tid] = true end
        state.terminal_hack_active = false
        state.watch_term_id = nil
        return
    end

    if etype == "tactical_door_breached" then
        local bx, by, bz = ev and ev.x, ev and ev.y, ev and ev.z
        if type(bx) == "number" and type(by) == "number" and (now - state.last_breach_t) > 1.5 then
            state.heard_threats[#state.heard_threats + 1] = { x = bx, y = by, z = bz or sp.z or 0, t = now, unc = 1.5 }
            local vis = ctx.visible_enemies or {}
            if #vis == 0 and dist3d(sp.x, sp.y, sp.z, bx, by, bz or sp.z) <= 1800 then
                cmd.look_at(bx, by, (bz or sp.z) + 95)
            end
        end
        return
    end
end

-- ---------------------------------------------------------------------------
-- Entrypoint 3: on_tick(ctx)
-- ---------------------------------------------------------------------------

function on_tick(ctx)
    ensure_state(ctx)
    local sp = (ctx and ctx.self) or {}
    if not sp.x then return end
    calibrate_raycast(sp)
    update_memory(ctx)

    local now = ctx.time or 0
    local sx, sy, sz = sp.x, sp.y, sp.z

    -- 1) Active Combat Micro
    if handle_combat(ctx) then
        return
    end

    cmd.set_strafe("none")
    cmd.set_ads(false)
    cmd.set_fire_mode("auto")
    cmd.set_target_policy("king_first")

    -- 2) Emergency Retreat / Reloading / Blind Recovery (Hard Timeout + Fast Extract Exit!)
    local near_threat = get_nearest_threat_intel(ctx, 1850, 5.0)
    local need_reload_cover = (sp.reloading == true) and (near_threat ~= nil or (now - state.last_vis_time) <= 4.0)
    local extract_urgent = ctx.extraction_active and ((ctx.extraction_time_remaining_s or 60) <= 14 or (ctx.enemies_alive or 0) == 0)

    if (not extract_urgent) and (state.mode == "RETREAT" or sp.blind or sp.concussed or need_reload_cover) then
        local hot_d = state.hot_pos and dist2d(sx, sy, state.hot_pos.x, state.hot_pos.y) or 999
        local hard_expired = (now >= (state.retreat_hard_end or 0)) and (not sp.blind) and (not sp.concussed) and (not sp.reloading)
        local clean_done = (now >= (state.retreat_until or 0)) and (not sp.blind) and (not sp.concussed) and (not sp.reloading) and (hot_d >= 260)

        if not (clean_done or hard_expired) then
            local threats = state.retreat_threats or (near_threat and { near_threat }) or (state.last_dmg_pos and { state.last_dmg_pos })
            local cov = nil
            if state.retreat_cov_id and ctx.cover_nodes then
                for i = 1, #ctx.cover_nodes do
                    if ctx.cover_nodes[i].id == state.retreat_cov_id then
                        cov = ctx.cover_nodes[i]
                        break
                    end
                end
            end
            if not cov then
                cov = find_best_cover(ctx, threats, { min_dist = 240, max_dist = 1400, hot_pos = state.hot_pos })
                state.retreat_cov_id = cov and cov.id or nil
            end

            if cov then
                if dist2d(sx, sy, cov.x, cov.y) <= 145 then
                    cmd.set_stance("crouch")
                    cmd.stop(0.45)
                    -- Counter-punish crossfire stack from behind cover with frag or pop-flash!
                    if (not sp.reloading) and (not sp.blind) and now >= (state.retreat_until or 0) - 0.7 then
                        try_pre_utility(ctx, cov.x, cov.y, cov.z, ctx.extraction_active == true)
                    end
                else
                    handle_doors(ctx, cov.x, cov.y, cov.z, { seal_behind = true, urgent_breach = true })
                    cmd.take_cover_node(cov.id, "sprint")
                end
            else
                local away_yaw = state.last_dmg_yaw and wrap_angle(state.last_dmg_yaw + 135) or wrap_angle((sp.yaw or 0) + 120)
                local rad = math.rad(away_yaw)
                cmd.move_to(sx + math.cos(rad) * 400, sy + math.sin(rad) * 400, sz, "sprint")
            end
            update_look_sector(ctx, sx, sy, sz, near_threat or state.last_dmg_pos)
            return
        else
            state.mode = ctx.extraction_active and "EXTRACT" or "HUNT"
            state.retreat_cov_id = nil
            state.retreat_threats = nil
        end
    end

    -- 3) Extraction Mode: Fast Sprint, Early Pad Smoke, Contester Flash, Clean [E] Hold!
    if ctx.extraction_active or state.king_dead or (ctx.king_alive == false) then
        state.mode = "EXTRACT"
        local ex = get_active_exit(ctx)
        local dist_ex_3d = dist3d(sx, sy, sz, ex.x, ex.y, ex.z)
        local dist_ex_2d = dist2d(sx, sy, ex.x, ex.y)
        local same_floor = math.abs(sz - ex.z) <= 135
        local enemies_left = ctx.enemies_alive or 0

        -- Throw smoke ON THE PAD early (<= 1350 cm) so it blooms right as we step on the pad!
        if enemies_left > 0 and dist_ex_3d <= 1350 and g_count(sp, "smoke") > 0
           and (now - state.last_smoke_t) >= 8.0 and (not has_smoke_near(ctx, ex.x, ex.y, 430)) then
            local ok = cmd.throw_smoke(ex.x, ex.y, ex.z + 25)
            state.last_smoke_t = ok and now or (now - 7.0)
            if ok then
                safe_log("extract_smoke " .. tostring(ex.id))
            end
        end

        -- Flash or frag any defender detected near the exit pad
        if enemies_left > 0 and dist_ex_3d > 300 and dist_ex_3d <= 1850 then
            local pad_threat = get_threat_near_point(ctx, ex.x, ex.y, 750, 6.0)
            if pad_threat then
                local dt = dist2d(sx, sy, pad_threat.x, pad_threat.y)
                if g_count(sp, "flash") > 0 and (now - state.last_flash_t) >= 5.2 and dt >= 420 and dt <= 1750 then
                    local ok = cmd.throw_flash(pad_threat.x, pad_threat.y, (pad_threat.z or ex.z) + 85)
                    state.last_flash_t = ok and now or (now - 4.2)
                    if ok then safe_log("extract_flash") end
                elseif g_count(sp, "frag") > 0 and (now - state.last_frag_t) >= 5.5 and dt >= 560 and dt <= 1950 then
                    local ok = cmd.throw_frag(pad_threat.x, pad_threat.y, (pad_threat.z or ex.z) + 60)
                    state.last_frag_t = ok and now or (now - 4.5)
                    if ok then safe_log("extract_frag") end
                end
            else
                try_pre_utility(ctx, ex.x, ex.y, ex.z, true)
            end
        end

        -- Urgently open/breach every door on path (only wedge behind if already on same floor inside exit room)
        handle_doors(ctx, ex.x, ex.y, ex.z, {
            urgent_breach = true,
            force_nearby = true,
            seal_behind = (enemies_left > 0 and same_floor and dist_ex_2d <= 780),
            use_wedge = (enemies_left > 0 and same_floor and dist_ex_2d <= 750),
        })

        -- Clean cmd.extract() handoff on same floor (or anytime enemies_left == 0 or stuck!)
        if (same_floor and dist_ex_2d <= 480) or (enemies_left == 0 and dist_ex_3d <= 1200) or state.stuck_count >= 1 then
            local on_pad = same_floor and dist_ex_2d <= 265
            cmd.set_stance((on_pad and enemies_left > 0) and "crouch" or "sprint")
            cmd.extract()
            if state.stuck_count >= 1 then state.stuck_count = 0 end
            local watch_pt = near_threat and { x = near_threat.x, y = near_threat.y, z = near_threat.z }
                or { x = ex.watch_x, y = ex.watch_y, z = ex.watch_z }
            update_look_sector(ctx, ex.x, ex.y, ex.z, watch_pt)
            return
        end

        -- Sprint cleanly to active exit
        local stance = choose_travel_stance(ctx, ex.x, ex.y, ex.z, true)
        cmd.set_stance(stance)
        cmd.move_to(ex.x, ex.y, ex.z, stance)
        update_look_sector(ctx, ex.x, ex.y, ex.z, nil)
        return
    end

    -- 4) Post-Kill Exposure Debt Reposition
    if state.mode == "REPOSITION" then
        local hot_d = state.hot_pos and dist2d(sx, sy, state.hot_pos.x, state.hot_pos.y) or 999
        if now < (state.reposition_until or 0) and hot_d < 290 and state.reposition_cov_id then
            cmd.take_cover_node(state.reposition_cov_id, "walk")
            update_look_sector(ctx, sx, sy, sz, near_threat)
            return
        else
            state.mode = "HUNT"
            state.reposition_cov_id = nil
        end
    end

    -- 5) Opportunistic Fast Terminal Plant (1.5s plant -> immediate hunt unless disarmer nearby)
    if state.planting_id then
        local tm = STATIC_TERMINALS[state.planting_id]
        if (not tm) or state.secured_terminals[state.planting_id] or state.planted_terminals[state.planting_id]
           or (now - state.planting_start) > 3.5 then
            if state.planting_id then state.planted_terminals[state.planting_id] = true end
            state.planting_id = nil
        else
            local dt = dist3d(sx, sy, sz, tm.x, tm.y, tm.z)
            cmd.set_stance("crouch")
            if dt <= 280 then
                cmd.plant_terminal(tm.id)
                update_look_sector(ctx, tm.x, tm.y, tm.z, near_threat or { x = ZONE_CENTERS.Q1_CT.x, y = ZONE_CENTERS.Q1_CT.y, z = sz })
            else
                cmd.move_to(tm.x, tm.y, tm.z, "crouch")
                update_look_sector(ctx, tm.x, tm.y, tm.z, near_threat)
            end
            return
        end
    end

    local opp_term = find_opportunistic_terminal(ctx)
    if opp_term then
        state.planting_id = opp_term.id
        state.planting_start = now
        cmd.set_stance("crouch")
        if dist3d(sx, sy, sz, opp_term.x, opp_term.y, opp_term.z) <= 275 then
            cmd.plant_terminal(opp_term.id)
        else
            handle_doors(ctx, opp_term.x, opp_term.y, opp_term.z, {})
            cmd.move_to(opp_term.x, opp_term.y, opp_term.z, "crouch")
        end
        update_look_sector(ctx, opp_term.x, opp_term.y, opp_term.z, near_threat)
        return
    end

    if state.watch_term_id and state.terminal_hack_active and now < (state.watch_term_until or 0)
       and near_threat and near_threat.dist <= 1350 and (ctx.round_time_remaining_s or 90) > 50 then
        local tm = STATIC_TERMINALS[state.watch_term_id]
        if tm then
            cmd.set_stance("crouch")
            cmd.stop(0.45)
            cmd.set_ads(true)
            if dist2d(near_threat.x, near_threat.y, tm.x, tm.y) <= 420 then
                try_pre_utility(ctx, tm.x, tm.y, tm.z, false)
            end
            update_look_sector(ctx, tm.x, tm.y, tm.z, near_threat)
            return
        end
    else
        state.watch_term_id = nil
    end

    -- 6) Hunt the King & Complete Room Sweep
    state.mode = "HUNT"
    local gx, gy, gz, gzone = select_hunt_goal(ctx)

    -- Brief pause behind cover right after pop-flash (0.5s) so we don't blind ourselves
    if now < (state.pop_flash_ready_t or 0) then
        cmd.set_stance("crouch")
        cmd.stop(0.35)
        update_look_sector(ctx, gx, gy, gz, near_threat)
        return
    end

    try_pre_utility(ctx, gx, gy, gz, false)

    handle_doors(ctx, gx, gy, gz, {
        urgent_breach = ((ctx.round_time_remaining_s or 90) < 38),
        force_nearby = (state.stuck_count >= 1),
        seal_behind = false,
    })

    local stance = choose_travel_stance(ctx, gx, gy, gz, false)
    cmd.set_stance(stance)

    if state.stuck_count >= 2 and gzone then
        cmd.move_zone(gzone, stance)
        state.stuck_count = 0
    else
        cmd.move_to(gx, gy, gz, stance)
    end

    update_look_sector(ctx, gx, gy, gz, nil)
end

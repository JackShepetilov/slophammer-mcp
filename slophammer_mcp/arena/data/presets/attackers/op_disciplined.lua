-- Reference Strong Disciplined Attacker Operative:
-- Uses silent crouch approach (suppresses bot Hold 0.10s), pre-aiming, pop-flashes,
-- multi-bot / Exposure-Debt cover retreat (>240cm reset!), terminal Assault heal, and clean King hunt.
local routes = {
  { {4980, 6850, 345}, {5350, 5300, 420}, {5610, 4590, 475}, {5850, 2200, 555}, {6990, 800, 480}, {8620, 2250, 480}, {9400, 2900, 480}, {9740, 5030, 502}, {9650, 7620, 555} },
  { {5200, 7400, 345}, {6750, 8000, 420}, {7970, 9220, 480}, {9550, 8850, 555}, {9650, 7620, 555}, {9270, 5520, 555}, {9400, 2900, 480}, {5850, 2200, 555} },
  { {3290, 8350, 310}, {4330, 8890, 615}, {7080, 9580, 705}, {7920, 10110, 705}, {9820, 9780, 705}, {9650, 7620, 555}, {9740, 5030, 502}, {9400, 2900, 480} },
}
local route = routes[1]
local wp = 1
local retreat_until = -10
local retreat_pt = nil
local last_util_t = -10
local last_hp = 999

function on_match_start(ctx)
  local r = ((ctx.match_round or 1) - 1) % #routes + 1
  route = routes[r]
  wp = 1
  retreat_until = -10
  retreat_pt = nil
  last_util_t = -10
  last_hp = ctx.self.max_hp
  cmd.set_fire_mode("burst")
  cmd.set_target_policy("king_first", "")
  cmd.choose_promotion("assault")
end

local function nearest_back_cover(ctx, threat_x, threat_y)
  local me = ctx.self
  local best, best_score = nil, -1e18
  for _, cn in ipairs(ctx.cover_nodes or {}) do
    local dm = math.sqrt((cn.x - me.x)^2 + (cn.y - me.y)^2)
    local dz = math.abs((cn.z or me.z) - me.z)
    if dm >= 280 and dm <= 950 and dz <= 160 then
      local dt = math.sqrt((cn.x - threat_x)^2 + (cn.y - threat_y)^2)
      local score = dt - dm * 0.65
      if score > best_score then
        best_score = score
        best = cn
      end
    end
  end
  return best
end

local function handle_doors(ctx)
  for _, d in ipairs(ctx.nearby_doors or {}) do
    if d.dist_cm < 230 then
      if d.state == "closed" then
        cmd.door_interact(d.id, "open")
      elseif d.state == "locked" or d.state == "wedged" then
        if (ctx.self.gadgets.silent_breach or 0) > 0 then
          cmd.door_interact(d.id, "silent_breach")
        elseif (ctx.self.gadgets.c2 or 0) > 0 then
          cmd.door_interact(d.id, "c2")
        end
      end
    end
  end
end

function on_tick(ctx)
  local me = ctx.self
  handle_doors(ctx)

  -- Active cover retreat (>240cm reposition to flush Exposure Debt at 35 DPS!)
  if ctx.time < retreat_until and retreat_pt then
    cmd.set_ads(false)
    cmd.set_strafe("none")
    cmd.move_to(retreat_pt.x, retreat_pt.y, retreat_pt.z, "walk")
    return
  end

  local vis = ctx.visible_enemies or {}
  if #vis >= 2 then
    -- NEVER ego-fight 1v2 crossfires! Pop flash/smoke and reposition >240cm!
    if (me.grenades.flash or 0) > 0 and ctx.time - last_util_t > 2.5 then
      if cmd.throw_flash(vis[1].x, vis[1].y, vis[1].z) then last_util_t = ctx.time end
    elseif (me.grenades.smoke or 0) > 0 and ctx.time - last_util_t > 2.5 then
      if cmd.throw_smoke(0.5*(me.x+vis[1].x), 0.5*(me.y+vis[1].y), me.z) then last_util_t = ctx.time end
    end
    local cov = nearest_back_cover(ctx, vis[1].x, vis[1].y)
    if cov then
      retreat_pt = cov
      retreat_until = ctx.time + 1.4
      cmd.set_ads(false)
      cmd.move_to(cov.x, cov.y, cov.z, "walk")
      return
    end
  end

  if #vis == 1 then
    local e = vis[1]
    -- Crisp 1v1 ADS duel with controlled burst & lateral ADS strafe
    cmd.stop(0.55)
    cmd.set_ads(true)
    cmd.set_stance("walk")
    cmd.set_fire_mode(e.dist_cm < 900 and "auto" or "burst")
    cmd.set_strafe("adad")
    cmd.look_at(e.x, e.y, e.z)
    -- If low burst damage taken or reloading, dip behind cover
    if me.reloading then
      local cov = nearest_back_cover(ctx, e.x, e.y)
      if cov then
        retreat_pt = cov
        retreat_until = ctx.time + 1.6
        cmd.move_to(cov.x, cov.y, cov.z, "walk")
      end
    end
    return
  end

  cmd.set_strafe("none")

  -- Flash known recent enemy position before peeking
  local rec = ctx.recent_contacts or {}
  if #rec > 0 and rec[1].age_s < 2.5 and (me.grenades.flash or 0) > 0 and ctx.time - last_util_t > 3.5 then
    if cmd.throw_flash(rec[1].x, rec[1].y, rec[1].z) then last_util_t = ctx.time end
  end

  -- Opportunistic Terminal plant for Assault (+35 HP + full armor) if nearby and clear
  if not me.assault_active and not ctx.extraction_active and me.hp < me.max_hp * 0.72 then
    for _, t in ipairs(ctx.terminals or {}) do
      if t.status == "idle" and math.sqrt((me.x - t.x)^2 + (me.y - t.y)^2) < 420 then
        cmd.plant_terminal(t.id)
        return
      end
    end
  end

  -- Extraction logic: clear nearby threats first, extract when safe
  if ctx.extraction_active then
    if #rec > 0 and rec[1].age_s < 3.0 then
      cmd.set_ads(true)
      cmd.move_to(rec[1].x, rec[1].y, rec[1].z, "crouch")
      cmd.look_at(rec[1].x, rec[1].y, rec[1].z)
      return
    end
    cmd.set_ads(false)
    cmd.set_stance("walk")
    cmd.extract()
    return
  end

  -- Hunt recent contact or acoustic intel using SILENT CROUCH near enemy!
  local intel = ctx.heard_intel or {}
  local target_pt = nil
  if #rec > 0 and rec[1].age_s < 5.5 then
    target_pt = {rec[1].x, rec[1].y, rec[1].z}
  elseif #intel > 0 and intel[#intel].age_s < 4.5 then
    local h = intel[#intel]
    target_pt = {h.x, h.y, h.z}
  end

  if target_pt then
    local d = math.sqrt((me.x - target_pt[1])^2 + (me.y - target_pt[2])^2)
    local stance = (d < 1600) and "crouch" or "walk"
    cmd.set_ads(d < 1300)
    cmd.move_to(target_pt[1], target_pt[2], target_pt[3], stance)
    cmd.look_at(target_pt[1], target_pt[2], target_pt[3])
    return
  end

  -- Patrol route using silent crouch in contested mid/choke zones (switch to faster sweep if <55s left)
  local pt = route[wp]
  if math.sqrt((me.x - pt[1])^2 + (me.y - pt[2])^2) < 230 then
    wp = (wp % #route) + 1
    pt = route[wp]
  end
  local hurry = (ctx.round_time_remaining_s or 100) < 55
  local silent = (me.zone ~= "Q1_Start") and not hurry
  cmd.set_ads(silent)
  cmd.move_to(pt[1], pt[2], pt[3], silent and "crouch" or "walk")
  local nxt = route[(wp % #route) + 1]
  cmd.look_at(nxt[1], nxt[2], nxt[3])
end

function on_event(ctx, ev)
  if ev.type == "took_damage" then
    if ev.from_dir_yaw then
      cmd.look_yaw(ev.from_dir_yaw)
      cmd.set_ads(true)
      cmd.set_strafe("adad")
    end
    -- If hit hard (>32 HP) while not already retreating, break LOS & flush exposure debt
    if (last_hp - (ev.hp or last_hp)) > 32 and ctx.time >= retreat_until then
      local rad = math.rad((ev.from_dir_yaw or 0) + 180)
      local cov = nearest_back_cover(ctx, ctx.self.x - math.cos(rad)*500, ctx.self.y - math.sin(rad)*500)
      if cov then
        retreat_pt = cov
        retreat_until = ctx.time + 1.1
      end
    end
    last_hp = ev.hp or last_hp
  end
end

-- Reference Median Tactical Attacker Operative: lane sweep, ADS+ADAD in duels, flash on contact, reacts to damage & extraction
local routes = {
  { {4980, 6850, 345}, {5350, 5300, 420}, {5850, 2200, 555}, {7700, 1650, 480}, {9400, 2900, 480}, {9740, 5030, 502}, {9650, 7620, 555} },
  { {6750, 8000, 420}, {7970, 9220, 480}, {9650, 7620, 555}, {9740, 5030, 502}, {9400, 2900, 480}, {5850, 2200, 555} },
  { {3290, 8350, 310}, {4330, 8890, 615}, {7500, 9750, 705}, {9440, 10280, 705}, {9650, 7620, 555}, {9400, 2900, 480} },
}
local route = routes[1]
local wp = 1
local last_flash = -10
local last_turn_t = -10

function on_match_start(ctx)
  local r = ((ctx.match_round or 1) - 1) % #routes + 1
  route = routes[r]
  wp = 1
  last_flash = -10
  last_turn_t = -10
  cmd.set_fire_mode("auto")
  cmd.set_target_policy("nearest_angle", "")
  cmd.choose_promotion("assault")
end

local function handle_doors(ctx)
  for _, d in ipairs(ctx.nearby_doors or {}) do
    if d.dist_cm < 220 then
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

  local vis = ctx.visible_enemies or {}
  if #vis > 0 then
    -- ADS + ADAD strafe duel
    cmd.stop(0.6)
    cmd.set_ads(true)
    cmd.set_stance("walk")
    cmd.set_strafe("adad")
    cmd.look_at(vis[1].x, vis[1].y, vis[1].z)
    return
  end

  cmd.set_strafe("none")

  -- Flash recent unseen contact before pushing
  local rec = ctx.recent_contacts or {}
  if #rec > 0 and rec[1].age_s < 2.2 and (me.grenades.flash or 0) > 0 and ctx.time - last_flash > 4.0 then
    local ok = cmd.throw_flash(rec[1].x, rec[1].y, rec[1].z)
    if ok then last_flash = ctx.time end
  end

  -- Extraction priority once King is down
  if ctx.extraction_active then
    cmd.set_ads(false)
    cmd.extract()
    return
  end

  -- Chase recent contact or loud shot
  local intel = ctx.heard_intel or {}
  if #rec > 0 and rec[1].age_s < 4.5 then
    cmd.set_ads(true)
    cmd.move_to(rec[1].x, rec[1].y, rec[1].z, "walk")
    cmd.look_at(rec[1].x, rec[1].y, rec[1].z)
    return
  end
  if #intel > 0 and intel[#intel].age_s < 3.5 then
    local h = intel[#intel]
    cmd.set_ads(true)
    cmd.move_to(h.x, h.y, h.z, "walk")
    if ctx.time - last_turn_t > 0.8 then cmd.look_at(h.x, h.y, h.z) end
    return
  end

  local pt = route[wp]
  if math.sqrt((me.x - pt[1])^2 + (me.y - pt[2])^2) < 240 then
    wp = (wp % #route) + 1
    pt = route[wp]
  end
  cmd.set_ads(false)
  cmd.move_to(pt[1], pt[2], pt[3], "walk")
end

function on_event(ctx, ev)
  if ev.type == "took_damage" and ev.from_dir_yaw then
    cmd.look_yaw(ev.from_dir_yaw)
    cmd.set_ads(true)
    cmd.set_strafe("adad")
    last_turn_t = ctx.time
  end
end

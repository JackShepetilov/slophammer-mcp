-- Reference Weak/Naive Attacker Operative: linear sprint rush, hipfire, no stealth or retreat
local waypoints = {
  {5350, 5300, 420},  -- Banana
  {5500, 2200, 555},  -- Site B
  {9400, 2900, 480},  -- CT
  {9650, 7620, 555},  -- Site A
}
local wp_i = 1

function on_match_start(ctx)
  wp_i = ((ctx.match_round or 1) % #waypoints) + 1
  cmd.set_fire_mode("auto")
  cmd.set_target_policy("nearest_dist", "")
  cmd.set_ads(false)
  cmd.set_strafe("none")
end

function on_tick(ctx)
  local me = ctx.self
  if ctx.extraction_active then
    cmd.set_stance("sprint")
    cmd.extract()
    return
  end

  local vis = ctx.visible_enemies or {}
  if #vis > 0 then
    cmd.stop(0.6)
    cmd.set_ads(false)
    cmd.set_strafe("none")
    cmd.look_at(vis[1].x, vis[1].y, vis[1].z)
    return
  end

  -- Push toward heard sound or next waypoint blindly
  local target = waypoints[wp_i]
  local d = math.sqrt((me.x - target[1])^2 + (me.y - target[2])^2)
  if d < 260 then
    wp_i = (wp_i % #waypoints) + 1
    target = waypoints[wp_i]
  end
  cmd.move_to(target[1], target[2], target[3], "sprint")
end

function on_event(ctx, ev)
  if ev.type == "took_damage" and ev.from_dir_yaw then
    cmd.look_yaw(ev.from_dir_yaw)
  end
end

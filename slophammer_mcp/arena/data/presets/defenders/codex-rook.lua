local home={
 [0]={8596,6692,560,7500,7630},
 {5646,8092,360,4100,7880},
 {7146,8092,393,4840,7880},
 {6991,8732,380,5980,9520},
 {5262,6374,391,4970,7230},
 {6849,9792,382,5270,9510}
}
local last,round,locks
local alarm=-50
local function init(c)
 last={} round=c.match_round locks=-100
 cmd.set_aimed_slots(5)
 cmd.set_auto_defuse(true)
 cmd.set_bot_cover_policy("all","lua_only")
 for _,q in ipairs(c.squads) do cmd.set_posture(q.id,"hold") end
end
function on_match_start(c) init(c) end
function on_reload(c) init(c) end
local function dist(b,p)
 return ((b.x-p.x)^2+(b.y-p.y)^2)^.5
end
local function order(c,b,x,y,z,tx,ty,tz)
 local d=((b.x-x)^2+(b.y-y)^2)^.5
 if not last[b.id] or c.time-last[b.id]>1.45 or last[b.id]>c.time then
  if d>210 then cmd.bot_move(b.id,x,y,z,d>540,2.2)
  else cmd.bot_stop(b.id,1.95) end
  last[b.id]=c.time
 end
 if d<265 and (b.slot==2 or b.slot==3) then cmd.bot_crouch(b.id,true,1.75) end
 if d<460 or (tx-b.x)^2+(ty-b.y)^2<1300^2 then cmd.bot_look(b.id,tx,ty,tz,.64) end
end
function on_tick(c)
 if not last or c.match_round~=round then init(c) end
 local p,score,known=nil,9,false
 for _,a in ipairs(c.contacts or {}) do
  if a.age_s<score then p=a score=a.age_s known=true end
 end
 for _,a in ipairs(c.heard_intel or {}) do
  if a.source~="decoy" and a.age_s<4.5 and a.age_s+1.4<score and (a.uncertainty_m or 0)<10 then
   p=a score=a.age_s+1.4 known=false
  end
 end
 if p and (known or score<2.5) then alarm=c.time end
 local dest
 if c.extraction_active then
  if c.extraction_time_remaining_s<12.4 and c.active_extraction_id=="EXT_APTS" and c.time-locks>20 then cmd.lock_room("Room_LongHall2F",true) locks=c.time end
  for _,a in ipairs(c.extraction_zones) do if a.active or a.id==c.active_extraction_id then dest=a end end
 end
 for _,a in ipairs(c.doors or {}) do if a.hacking and not dest then dest=a end end
 for _,b in ipairs(c.bots) do
  if b.alive and b.id~=c.defuser_bot_id then
   local id=b.id
   local h=home[b.slot] or home[0]
   local d=p and dist(b,p) or 1e5
   cmd.set_bot_combat(id,d<400 and "assault" or "aimed",1.3)
   if p and d>510 and d<2260 and b.grenades>0 and (score<2.3) and not b.is_shooting then
    cmd.bot_throw_grenade(id,p.x,p.y,p.z)
   end
   if b.sees_enemy or b.is_shooting then
    if b.sees_enemy then cmd.bot_stop(id,.60) end
    if b.hp<82 and not b.is_crouching then cmd.bot_crouch(id,true,1.1) end
   elseif dest and (not b.is_king or c.extraction_active) then
    local a=b.slot*2.4
    order(c,b,dest.x+(b.slot%2==0 and 122 or 480)*math.cos(a),dest.y+134*math.sin(a),dest.z,p and p.x or h[4],p and p.y or h[5],p and p.z or h[3]+100)
   elseif p and not b.is_king and (d>1190 or b.slot==5 or b.slot==1) and (known or d<4700) and score<6.4 then
    local f=math.min(.84,(320+(b.slot%3)*145)/math.max(d,1))
    local side=(b.slot%2==1 and 1 or -1)*.32
    local dx,dy=b.x-p.x,b.y-p.y
    local x,y=p.x+f*(dx+dy*side),p.y+f*(dy-dx*side)
    if d<720 then x=b.x y=b.y end
    order(c,b,x,y,p.z,p.x,p.y,p.z+42)
   else
    local face=p and d<3400
    order(c,b,h[1],h[2],h[3],face and p.x or h[4],face and p.y or h[5],face and p.z+35 or h[3]+112)
   end
  end
 end
end
function on_event(c,e)
 if e.type=="extraction_started" or e.type=="commander_down" then
  last={} cmd.set_extraction_strategy("camp_exit")
 elseif e.type=="door_hack_started" then last={} end
end

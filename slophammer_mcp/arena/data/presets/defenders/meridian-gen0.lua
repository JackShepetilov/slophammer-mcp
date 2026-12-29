-- Meridian / Gen 0
local cfg={shape=0,memory=7,shift=28,join=2,hold=4,seal=true}
local s={}
local roles={quartz=1,opal=2,amber=3,onyx=4,lime=5,indigo=6}
local function king(b) return b.is_king or b.is_commander end
local function index(b) return king(b) and 0 or roles[b.role] or b.slot or 6 end
local function dist(b,p)
 return ((b.x or 0)-p.x)^2+((b.y or 0)-p.y)^2+((b.z or 0)-(p.z or 0))^2
end
local function pt(x,y,z) return {x=x,y=y,z=z} end
local A,B=pt(9650,7620,555),pt(4740,2300,555)
local sets={
 { "201_1","679_1","167_2","354_2","283_2","575_2","242_4" },
 { "196_1","675_1","164_1","612_1","167_2","342_3","271_1" },
 { "202_1","551_1","169_1","667_1","355_1","547_1","207_1" },
 { "197_2","676_2","167_2","547_1","164_1","283_3","206_1" },
 { "201_2","679_1","168_1","325_1","342_2","575_2","243_1" },
 { "199_1","676_1","164_1","354_1","358_1","667_1","238_1" },
 { "196_1","675_1","167_2","612_1","119_1","169_2","283_3" }
}
local function init(c)
 s={ord={},cd={},nodes={},blind={},last=-100,gate=0,utility=0,score=0,exp={},
 shape=cfg.shape>0 and cfg.shape or ((c.match_round or 1)-1)%7+1}
 for _,n in ipairs(c.cover_nodes or {}) do s.nodes[n.id]=n end
 cmd.set_aimed_slots(5)
 cmd.set_stimulus_override("decoy","alert_only","","",180,false,"Meridian")
end
local function order(b,p,key,period,force)
 if not p or not p.x or not p.y or not p.z then return end
 local id=b.id or b.bot_id
 if not force and (b.sees_enemy or b.is_shooting) then return end
 local old=s.ord[id]
 if old and old.key==key and s.t<old.t then return end
 s.ord[id]={key=key,t=s.t+period}
 if p.id and s.nodes[p.id] then
  cmd.bot_take_cover_node(id,p.id,period+1)
 elseif dist(b,p)<145^2 then cmd.bot_stop(id,period+0.4)
 else cmd.bot_move(id,p.x,p.y,p.z,true,period+1) end
end
local function node(k) return s.nodes["cov_"..k] end
local function closest(list,p)
 local best,d=nil,1e15
 for _,b in ipairs(list) do
  local v=dist(b,p)
  if v<d then d=v best=b end
 end
 return best
end
local function exit(c,list)
 local which=c.active_extraction_id
 if not which or which=="" then which=s.exit end
 local pad
 for _,e in ipairs(c.extraction_zones or {}) do if e.active or e.id==which then pad=e break end end
 if not pad then return end
 if not s.pad then
  s.pad=true
  cmd.set_extraction_strategy("hunt_deny")
  cmd.set_bot_cover_policy("all","off")
 end
 local a=pad.id=="EXT_APTS"
 local back=a and {pt(8880,10100,705),pt(9800,9710,705),pt(7970,10090,705)} or
                  {pt(6010,1090,555),pt(6740,810,555),pt(5620,1660,555)}
 local first=closest(list,pad)
 local j=0
 for _,b in ipairs(list) do
  if b==first then order(b,pad,"pad",1.6,true)
  else
   j=j+1
   local p=back[j] or pt(pad.x+(j==4 and -140 or 130),pad.y+100,pad.z)
   order(b,p,"exit"..j,2.5,j==1)
  end
 end
end
local function sense(c)
 local age=100
 for _,p in ipairs(c.contacts or {}) do
  local a=p.age_s or (p.seen_now and 0 or 100)
  if p.x and p.y and p.z and a<age and a<1.6 and (p.uncertainty_m or 0)<6 then
   age=a s.p=p s.last=s.t-a
  end
 end
 if s.t-s.last>cfg.memory then s.p=nil end
 if s.p and s.t-s.last<1 and s.t>=s.utility then
  for _,b in ipairs(s.list) do
   if (b.grenades or 0)>0 and b.grenade_type=="flash" and not b.sees_enemy and dist(b,s.p)<1900^2 then
    local ok,reason=cmd.bot_throw_flash(b.id or b.bot_id,s.p.x,s.p.y,s.p.z)
    s.utility=s.t+(ok and 7 or (reason=="team_cooldown" and 2 or 1))
    break
   end
  end
 end
end
local function seal(c,hunt)
 local l=c.lockdown_circuit or {}
 if not cfg.seal or s.t<s.gate or l.mode~="none" or (l.cooldown_remaining_s or 0)>0 then return end
 for _,r in ipairs(c.tactical_rooms or {}) do
  if (r.known_hostiles_inside or 0)>0 and (r.friendly_inside or 0)==0 and
     (r.nearby_breach_bots or 0)>=2 and (r.breached_doors or 0)==0 and
     (hunt or r.id=="Room_Banana" or r.id=="Room_Boiler" or r.id=="Room_DarkRoom2F") then
   s.gate=s.t+6
   cmd.lock_room(r.id,true)
   return
  end
 end
end
local route={"Room_Banana","Room_SiteB","Room_Church","Room_Ruins","Room_CT","Room_Library","Room_SiteA","Room_LongHall2F","Room_DarkRoom2F","Room_Boiler","Room_AptsEntry","Room_TApts2F","Room_TAptsStair"}
local function hunt(c)
 if (c.tactical_manhunt or {}).headstart_active then return end
 seal(c,true)
 local rooms=c.tactical_room_by_id or {}
 for i,b in ipairs(s.list) do
  for _,d in ipairs(b.visible_doors or {}) do
   if d.state=="closed" and (d.dist_cm or 999)<=220 then cmd.bot_door(b.id or b.bot_id,d.id,"open") break end
  end
  local j=(math.floor((i-1)/2)*4+math.floor(s.t/7)+s.shape)%#route+1
  local r=rooms[route[j]]
  if r and r.observed_now and (r.last_observed_s or 99)<1 then r=rooms[route[j%#route+1]] end
  if s.p then order(b,pt(s.p.x+180*(i%2*2-1),s.p.y,s.p.z),"track",1.5)
  elseif r then order(b,r,r.id,3) end
 end
end
local function defend(c)
 local hack
 for _,d in ipairs(c.doors or {}) do
  if (d.hacking or d.status=="hacking") and not d.secured then hack=d break end
 end
 if not hack then seal(c,false) end
 local goal=hack and (hack.id=="B" and B or A) or s.p
 local lineup=sets[s.shape]
 local home=sets[(s.shape+math.floor(s.t/cfg.shift))%7+1]
 local pool={}
 for _,b in ipairs(s.list) do
  local id=b.id or b.bot_id
  if not king(b) and not (hack and id==c.defuser_bot_id) then pool[#pool+1]=b end
 end
 local tasks={}
 if goal then
  local count=hack and 3 or cfg.join+(s.score>=3 and 1 or 0)
  for j=1,count do
   local b=closest(pool,goal)
   if not b then break end
   for k,v in ipairs(pool) do if b==v then table.remove(pool,k) break end end
   tasks[b]=j
  end
 end
 for _,b in ipairs(s.list) do
  local id=b.id or b.bot_id
  local i=index(b)
  local j=tasks[b]
  if hack and id==c.defuser_bot_id then
   s.ord[id]=nil
  elseif i==0 then
   local k=lineup[7]
   if s.t>=cfg.shift then k=home[7] end
   if s.p and dist(b,s.p)<2100^2 and #s.list>1 then
    s.retreat=s.t+10
    s.safe=s.p.y<4100 and "575_2" or "206_1"
   end
   if s.t<(s.retreat or 0) then k=s.safe end
   order(b,node(k),k,4)
  elseif j and hack then
   local near=hack.id=="B" and {"197_2","201_1","164_1"} or {"675_1","679_1","575_2"}
   if j==1 then order(b,goal,"help"..hack.id,2,true)
   else order(b,node(near[j]),near[j],3) end
  elseif j and goal then
   local p=goal
   if j==2 and dist(b,p)>1200^2 then
    local k=p.y<5100 and (p.x>8300 and "243_1" or "167_2") or (p.y>9000 and "612_1" or "354_2")
    if node(k) and dist(node(k),p)<2600^2 then p=node(k) end
   end
   order(b,p,"join"..j,1.8)
  else
   local k=lineup[i] or lineup[5]
   if i>=3 and s.t>cfg.shift then k=home[i] or k end
   order(b,node(k),k,cfg.hold)
  end
 end
end
function on_tick(c)
 if not s.ord then init(c) end
 s.t=c.time or 0
 s.list={}
 for _,b in ipairs(c.bots or {}) do
  if b.alive~=false and (b.hp or 1)>0 and (b.id or b.bot_id) then
   s.list[#s.list+1]=b
   local id=b.id or b.bot_id
   if s.t>=(s.cd[id] or 0) then
    cmd.set_bot_combat(id,"aimed",12)
    s.cd[id]=s.t+10
   end
  end
 end
 sense(c)
 if c.mode=="tactical_manhunt" then hunt(c)
 elseif c.extraction_active or c.phase=="extraction" or s.exit then exit(c,s.list)
 else defend(c) end
end
function on_match_start(c) init(c) on_tick(c) end
function on_reload(c) init(c) on_tick(c) end
function on_event(c,e)
 if not e or not s.ord then return end
 local t=e.type
 if t=="commander_down" or t=="extraction_started" then
  s.exit=e.active_exit_id or e.exit_id or c.active_extraction_id
  s.ord={}
 elseif t=="player_exposure" and e.bot_id then
  s.exp[e.bot_id]=e.exposure_profile
 elseif t=="bot_hit_player" then
  s.score=s.score+(s.exp[e.bot_id]=="head_only" and 1.2 or 1)
 elseif t=="system_promotion_triggered" then s.score=0
 elseif t=="cctv_jammed" or t=="cctv_destroyed" or t=="cctv_hacked" then
  if e.camera_id then s.blind[e.camera_id]=(c.time or 0)+(t=="cctv_jammed" and 14 or 999) end
 elseif t=="cctv_restored" and e.camera_id then
  s.blind[e.camera_id]=nil
  if e.zone_id then cmd.focus_cctv(e.camera_id,e.zone_id) end
 elseif t=="door_hack_started" or t=="door_hack_disarmed" then s.ord={} end
end

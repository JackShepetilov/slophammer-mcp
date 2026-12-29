# Map Brief: L_UrbanEscape_Quarter

Full upfront tactical atlas of `L_UrbanEscape_Quarter` (Inferno-style vertical urban quarter, `117.0 m x 111.5 m`).
All coordinates `(x, y, z)` are Unreal world units in centimeters (`100 cm = 1 m`).
Full cover-node geometry (`124` nodes, peek directions, sightlines `sees_doors` / `sees_zones`) is stored in `map_data.json` and exposed at runtime in Lua `ctx.cover_nodes[]`.
Read-only static world collision geometry (`944` world-space AABBs including seven solid street bins, `55` rotated OBBs, and `27` static `TacticalDoor` doorway frames in UE5 `cm`; zero dynamic or player state) is stored in `maps/L_UrbanEscape_Quarter_collision.json`.

## 1. Macro Topology & Spawns
- **Coordinate orientation**: West is smaller `X`, East is larger `X`; North (Site B / Church / CT) is smaller `Y`, South (Second Mid / T-Apts / Skybridge / Site A) is larger `Y`; `Z` is elevation.
- **Attacker Spawn**: `Q1_Start` (`T-Spawn & T-Ramp`, SW/West-South).
- **Defender Spawn**: `Q1_CT` (`CT Courtyard & Ruins`, NE). All `6` initial PMCs (`q1_b: 2`, `q1_ct: 1`, `q1_mid: 1`, `q1_a: 2`) spawn in `Q1_CT` and deploy at round start.
- **Roofs Sealed (`PawnClip`)**: Building roofs and arena perimeter boundaries are non-climbable (sealed from roofline to sky by `PawnClip`), while grenades, smokes, flashes, decoys, and sightlines/arcs fly freely above roofs.
- **Three Primary Lanes**:
  - **West-North (B Lane)**: `Q1_Start` -> `Q1_B_Tunnel` (Banana) -> `Q1_B_Depot` (Site B / Terminal B) -> `Room_Church` / `Room_Construction` / `Room_Ruins` -> `Q1_CT`.
  - **Center (Mid Lane)**: `Q1_Start` -> `Q1_Mid` (Mid Canyon & Underpass) -> `Room_Boiler` (connects 1F Mid/Second Mid to 2F Apartments) or `Room_Library` -> `Q1_CT` / `Q1_A_Metro`.
  - **South-East (A Lane / Vertical 2F)**: `Q1_Start` -> `Q1_A_Approach` (Second Mid & T-Apts Entry) -> `Q1_Skybridge` (`2F Apartments & Balcony`, `7.05 m` elevation) -> `Q1_A_Metro` (Site A / Terminal A / Pit / Graveyard / Library).

## 2. Zones (8 Total)
| Zone ID | Name | Center `(x, y, z)` cm | Radius cm | Elevation m | Cover Nodes | Notes |
|---|---|---:|---:|---:|---:|---|
| `Q1_Start` | T-Spawn & T-Ramp | `(2400, 8200, 100)` | `2200` | `0.80` | `23` | Attacker spawn |
| `Q1_B_Tunnel` | Banana Canyon & Substation | `(5350, 5300, 420)` | `1800` | `4.20` | `7` | Banana choke; CCTV `cam_q_banana` |
| `Q1_B_Depot` | Site B: Fountain & Coffins | `(5500, 2200, 570)` | `1700` | `5.55` | `20` | Terminal `B`; Extraction `EXT_CHURCH` |
| `Q1_CT` | CT Courtyard & Ruins | `(9400, 2900, 500)` | `2400` | `4.80` | `18` | Defender spawn |
| `Q1_Mid` | Mid Canyon & Underpass | `(6750, 8000, 420)` | `1800` | `4.10` | `12` | Mid Canyon & Underpass; CCTV `cam_q_mid` |
| `Q1_A_Approach` | Second Mid & Apts Entry | `(4600, 9650, 300)` | `2100` | `2.80` | `14` | Second Mid, T-Apts stairs & Alt Mid |
| `Q1_Skybridge` | 2F Apartments & Balcony | `(7600, 9850, 720)` | `2600` | `7.05` | `7` | Elevated 2F Apartments & Balcony (`7.05 m`); Extraction `EXT_APTS` |
| `Q1_A_Metro` | Site A, Pit, Graveyard & Lib | `(9900, 8300, 570)` | `2400` | `5.55` | `23` | Terminal `A`, Library, Pit; CCTV `cam_q_site_a` |

## 3. Objectives, CCTVs, and Extraction Zones

### Terminals (Unlock Objectives)
- Planting bug takes `1.5 s` (`interact_radius=300 cm`); hack countdown takes `18.0 s` (completely decoupled from `set_ai_fortress`: completing grants `[Z]` `Assault` / `[X]` `Echolocation` / `[C]` `Override` in `urban_escape` or `+1` Ult Charge in `roguelite`).
- Any AI bot within `320 cm` (or `180 cm` of the projected nav target) can disarm in `2.6 s`.
- A **completed** disarm permanently marks that terminal **`SECURED`** for the remainder of the round (rejecting repeat hack attempts until next round; the second terminal remains independent).

| Terminal ID | Zone | Coordinates `(x, y, z)` cm |
|---|---|---:|
| `Terminal A` | `Q1_A_Metro` | `(9650, 7620, 555)` |
| `Terminal B` | `Q1_B_Depot` | `(4740, 2300, 555)` |

### CCTV Cameras (3 Operational Cameras — Anti-Snipe Corners + Paid-Checkpoint Rules)
- Vision range: `2400 cm` (`24 m`), cone half-angle: `42 deg`, pan speed: `95 deg/s` via `focus_cctv(camera_id, zone_id)` (clamped per camera so wall mounts never turn into backing walls; wide idle sweep `±62–72 deg`).
- Acoustic hearing: operational unhacked cameras hear uncrouched movement, gunfire, and explosions up to `1400 cm` (wall-occluded) and pan toward the sound source for `3.5 s`. Crouched and prone movement emit zero noise to cameras.
- **1-Shot / Grenade Break vs Close Hack ("Paid Checkpoint" Model)**:
  - **Gunshot (`1` hit) or Grenade Splash** -> **Permanent Round Break (`cctv_destroyed`)**: camera permanently breaks for the remainder of the round (glass/sparks VFX + shatter SFX). All `3` CCTVs reset intact at the start of every round.
  - **Close Hack (`380 cm`, `2.5 s` `[Hold E]`, emits a start warning beep)** -> **Permanent Flip**: converts the camera into an attacker wallhack sensor for the rest of the round (`cctv_hacked`, recorded persistently in `observed_signals[]` as `observed_cctv_hack`).
- Tucked into lane corners/alcoves so a single safe Mid angle can never snipe two cameras cleanly:

| Camera ID | Default Zone | Coordinates `(x, y, z)` cm | Mount & Swept Arc |
|---|---|---:|---|
| `cam_q_banana` | `Q1_B_Tunnel` | `(6965, 2940, 815)` | Ruins NW corner wall (yaw `180 deg ±85 deg`): watches `S05` Site B East, Top Banana `L07`, and CT-B approach |
| `cam_q_mid` | `Q1_Mid` | `(7970, 9220, 810)` | Top Mid east wall near Boiler/Long A (yaw `0 deg ±86 deg`): watches Top Mid, Long A corner, Short A/`S16` approach, and South |
| `cam_q_site_a` | `Q1_A_Metro` | `(10815, 8290, 885)` | Graveyard SW parapet post (yaw `148 deg ±82 deg`): watches `Site A` via `S12`, `Pit`, and `S16`/Graveyard |

### Post-King Extraction Zones (Activate on King Death, `60 s` Timer)
- Two extraction doors exist on the map, but **only 1 activates** per round: the exit door **farthest from the attacker** at the moment the King dies.
- Extraction requires holding **`[E]` for `1.8 s`** within `250 cm` of the active exit door and is blocked/interrupted whenever any living defender stands inside that `250 cm` pad radius. Live coordinates follow the `AGuerrillaExtractionZoneActor` placements in `L_UrbanEscape_Quarter` (reference fallback coordinates below).
- Locking a room outside Fortress arms with a `1.2 s` audible/HUD windup telegraph (`lockdown_circuit.mode = "windup"`) before sealing. Locking the attacker inside a sealed room during Extraction pauses the `60 s` timer until overheat (`10.0 s` in Extraction, vs `16.0 s` pre-Extraction), a door opens/breaches, or the attacker exits/extracts; `set_ai_fortress` is disabled during Extraction.

| Extraction ID | Label | Zone | Approx Coordinates `(x, y, z)` cm |
|---|---|---|---:|
| `EXT_APTS` | 2F Apartments Balcony Exit | `Q1_Skybridge` | `(9440, 10280, 705)` |
| `EXT_CHURCH` | Church Exit | `Q1_B_Depot` | `(6220, 320, 555)` |

## 4. Sealable Tactical Rooms (15 Compartments)
Use these IDs with `lock_room(room_id, lock)`, `set_ai_fortress(true, room_id)` (strictly 1 room at a time, max `5` locked doors), or `room_breach(room_id, ...)`. Locking a room seals all intact doors listed in its row.

| Room ID | Center `(x, y, z)` cm | Door Count | Sealing Tactical Door IDs | Cover Nodes Inside |
|---|---:|---:|---|---:|
| `Room_Banana` | `(5225, 5560, 405)` | `2` | `TD_S11_Banana_Entry`, `TD_S07_Banana_Mid` | `4` |
| `Room_SiteB` | `(5465, 2200, 555)` | `2` | `TD_S02_SiteB_Church`, `TD_S05_SiteB_Construction` | `11` |
| `Room_Church` | `(6325, 845, 518)` | `2` | `TD_S01_Church_East`, `TD_S02_SiteB_Church` | `3` |
| `Room_Construction` | `(7480, 1115, 480)` | `2` | `TD_S01_Church_East`, `TD_S03_Construction_East` | `1` |
| `Room_Ruins` | `(6985, 3150, 488)` | `4` | `TD_S03_Construction_East`, `TD_S04_Ruins_CT_North`, `TD_S05_SiteB_Construction`, `TD_S07_Banana_Mid` | `10` |
| `Room_CT` | `(9900, 3270, 480)` | `3` | `TD_S04_Ruins_CT_North`, `TD_S06_Ruins_CT_South`, `TD_S08_CT_Arch` | `11` |
| `Room_CTWestAlley` | `(8765, 3625, 480)` | `2` | `TD_S06_Ruins_CT_South`, `TD_S27_Speedway_West` | `0` |
| `Room_Library` | `(9740, 5030, 502)` | `4` | `TD_S27_Speedway_West`, `TD_S08_CT_Arch`, `TD_S09_Library_South`, `TD_S10_Arch_Mid` | `5` |
| `Room_Boiler` | `(7075, 9840, 425)` | `5` | `TD_S14_Mid_Boiler`, `TD_S18_LongHall2F_West`, `TD_S19_AltMid_Boiler`, `TD_S23_SouthAlley_East`, `TD_S24_SouthAlley_West` | `5` |
| `Room_TAptsStair` | `(3310, 8865, 462)` | `2` | `TD_S13_TApts_North`, `TD_S25_TApts2F_West` | `0` |
| `Room_TApts2F` | `(4330, 8890, 615)` | `3` | `TD_S25_TApts2F_West`, `TD_S21_TApts2F_South`, `TD_S17_TApts2F_Bridge` | `5` |
| `Room_AptsEntry` | `(4895, 10265, 462)` | `3` | `TD_S21_TApts2F_South`, `TD_S22_AltMid_Midway`, `TD_S24_SouthAlley_West` | `5` |
| `Room_DarkRoom2F` | `(7500, 9750, 705)` | `4` | `TD_S15_Short_Porch`, `TD_S18_LongHall2F_West`, `TD_S23_SouthAlley_East`, `TD_S26_LongHall_West` | `1` |
| `Room_LongHall2F` | `(8870, 9940, 705)` | `2` | `TD_S26_LongHall_West`, `TD_S20_Balcony2F_East` | `0` |
| `Room_SiteA` | `(9610, 8190, 555)` | `2` | `TD_S12_SiteA_East`, `TD_S16_SiteA_South` | `5` |

## 5. Tactical Doors (27 Doors + Overwatch Cover Nodes)
Every door starts intact (`Open` in `urban_escape` / `roguelite`) and can be opened, closed, locked (`tactical_door` or player `[C]` `OVERRIDE` indefinite lock), wedged by attacker, or breached exclusively via `C2`, physical close-range bot `explosive_breach` (`<= 260 cm`), or `Silent Breach` (bullets deflect).

| Door ID | Room A | Room B | Zones (`zone_a <-> zone_b`) | Coordinates `(x, y, z)` cm | Width cm | Overwatch Cover IDs |
|---|---|---|---|---:|---:|---|
| `TD_S11_Banana_Entry` | `Room_Banana` | `-` | `Q1_Start` <-> `Q1_B_Tunnel` | `(4980, 6850, 345)` | `310` | `cov_119_1`, `cov_137_3` |
| `TD_S07_Banana_Mid` | `Room_Banana` | `Room_Ruins` | `Q1_B_Tunnel` <-> `Q1_B_Tunnel` | `(5610, 4590, 475)` | `320` | `cov_164_1`, `cov_167_2`, `cov_137_2` |
| `TD_S02_SiteB_Church` | `Room_SiteB` | `Room_Church` | `Q1_B_Depot` <-> `Q1_B_Depot` | `(5850, 1410, 555)` | `340` | `cov_179_2`, `cov_204_1`, `cov_202_1` |
| `TD_S01_Church_East` | `Room_Church` | `Room_Construction` | `Q1_B_Depot` <-> `Q1_CT` | `(6990, 800, 480)` | `300` | `cov_179_1`, `cov_204_1` |
| `TD_S05_SiteB_Construction` | `Room_SiteB` | `Room_Ruins` | `Q1_B_Depot` <-> `Q1_CT` | `(6250, 2660, 555)` | `350` | `cov_201_1`, `cov_202_1`, `cov_201_2`, `cov_199_1`, `cov_197_1`, `cov_176_1`, `cov_196_1` |
| `TD_S03_Construction_East` | `Room_Construction` | `Room_Ruins` | `Q1_CT` <-> `Q1_CT` | `(7700, 1650, 480)` | `320` | `cov_206_1` |
| `TD_S04_Ruins_CT_North` | `Room_Ruins` | `Room_CT` | `Q1_CT` <-> `Q1_CT` | `(8620, 2250, 480)` | `420` | `cov_256_1`, `cov_207_1`, `cov_162_1` |
| `TD_S06_Ruins_CT_South` | `Room_CT` | `Room_CTWestAlley` | `Q1_CT` <-> `Q1_CT` | `(9030, 2830, 480)` | `320` | `cov_238_1`, `cov_242_3` |
| `TD_S27_Speedway_West` | `Room_CTWestAlley` | `Room_Library` | `Q1_CT` <-> `Q1_A_Metro` | `(8774, 4580, 480)` | `360` | `-` |
| `TD_S08_CT_Arch` | `Room_CT` | `Room_Library` | `Q1_CT` <-> `Q1_A_Metro` | `(10610, 4540, 480)` | `440` | `cov_266_1`, `cov_243_1`, `cov_283_1`, `cov_237_1`, `cov_242_4` |
| `TD_S09_Library_South` | `Room_Library` | `-` | `Q1_A_Metro` <-> `Q1_A_Metro` | `(10570, 5430, 555)` | `420` | `cov_283_3`, `cov_271_1` |
| `TD_S10_Arch_Mid` | `Room_Library` | `-` | `Q1_CT` <-> `Q1_A_Metro` | `(9270, 5520, 555)` | `360` | `cov_283_2`, `cov_273_1` |
| `TD_S14_Mid_Boiler` | `Room_Boiler` | `-` | `Q1_Mid` <-> `Q1_Mid` | `(6770, 8530, 375)` | `360` | `cov_325_1`, `cov_342_2` |
| `TD_S19_AltMid_Boiler` | `Room_Boiler` | `-` | `Q1_A_Approach` <-> `Q1_Mid` | `(6250, 9620, 350)` | `360` | `cov_314_1`, `cov_390_1`, `cov_389_1`, `cov_448_1`, `cov_530_1`, `cov_446_1`, `cov_483_1` |
| `TD_S18_LongHall2F_West` | `Room_Boiler` | `Room_DarkRoom2F` | `Q1_Mid` <-> `Q1_Skybridge` | `(7080, 9580, 705)` | `260` | `cov_667_1` |
| `TD_S24_SouthAlley_West` | `Room_Boiler` | `Room_AptsEntry` | `Q1_A_Approach` <-> `Q1_Mid` | `(6290, 10990, 385)` | `290` | `cov_481_1`, `cov_540_1`, `cov_396_1`, `cov_390_1`, `cov_389_1` |
| `TD_S13_TApts_North` | `Room_TAptsStair` | `-` | `Q1_Start` <-> `Q1_A_Approach` | `(3290, 8350, 310)` | `260` | `cov_069_1`, `cov_016_1`, `cov_014_1` |
| `TD_S25_TApts2F_West` | `Room_TAptsStair` | `Room_TApts2F` | `Q1_A_Approach` <-> `Q1_A_Approach` | `(3520, 9200, 615)` | `280` | `cov_533_1` |
| `TD_S21_TApts2F_South` | `Room_TApts2F` | `Room_AptsEntry` | `Q1_A_Approach` <-> `Q1_Skybridge` | `(3740, 9380, 615)` | `340` | `cov_534_1`, `cov_533_1` |
| `TD_S17_TApts2F_Bridge` | `Room_TApts2F` | `-` | `Q1_A_Approach` <-> `Q1_Skybridge` | `(5140, 9170, 615)` | `340` | `cov_498_1`, `cov_536_1`, `cov_535_1`, `cov_534_1` |
| `TD_S22_AltMid_Midway` | `Room_AptsEntry` | `-` | `Q1_A_Approach` <-> `Q1_A_Approach` | `(5520, 10010, 380)` | `280` | `cov_312_1`, `cov_315_1` |
| `TD_S12_SiteA_East` | `Room_SiteA` | `-` | `Q1_A_Metro` <-> `Q1_A_Metro` | `(10090, 8040, 555)` | `360` | `cov_675_1`, `cov_575_2`, `cov_656_1` |
| `TD_S16_SiteA_South` | `Room_SiteA` | `-` | `Q1_A_Metro` <-> `Q1_A_Metro` | `(9550, 8850, 555)` | `400` | `cov_551_1`, `cov_679_1`, `cov_676_1` |
| `TD_S15_Short_Porch` | `Room_DarkRoom2F` | `-` | `Q1_Mid` <-> `Q1_Skybridge` | `(7760, 9200, 705)` | `240` | `-` |
| `TD_S26_LongHall_West` | `Room_DarkRoom2F` | `Room_LongHall2F` | `Q1_Skybridge` <-> `Q1_Skybridge` | `(7920, 10110, 705)` | `300` | `cov_667_1` |
| `TD_S23_SouthAlley_East` | `Room_Boiler` | `Room_DarkRoom2F` | `Q1_A_Approach` <-> `Q1_Skybridge` | `(7740, 10300, 705)` | `260` | `cov_667_1` |
| `TD_S20_Balcony2F_East` | `Room_LongHall2F` | `-` | `Q1_Skybridge` <-> `Q1_A_Metro` | `(9820, 9780, 705)` | `280` | `-` |

## 6. Tactical Manhunt Notes (`mode = "tactical_manhunt"`)
- **Fixed `7`-Round `90.0 s` Pure Sweep + `10.0 s` Head Start (`0..30 s`)**: Plays all `7` rounds unconditionally (not BO7 first-to-4) using the exact same `L_UrbanEscape_Quarter` layout, `15` tactical rooms, and `27` tactical doors, with **no** King (`is_king = false`), **no** Terminals `A`/`B`, **no** Extraction exits, **no** rotating room POIs, and **no** mid-round hunter respawns. Default `6` active hunters (`squad_cap`, live-tunable `1..12` via `guerrilla.bots <N>` or `polarity.guerrilla.bots <N>`) spawn in an adaptive opposite-half cluster picked uniformly at random across far regions (so hunter spawns never leak fugitive position); the fugitive starts R1/post-death at a random walkable map spot and carries over their previous surviving spot when advancing rounds alive. Killed hunters stay as ragdolls until round end; floor drops reset cleanly between the `7` rounds.
- **All `27` Doors Start `Closed` + Physical Door Rule (`<= 220 cm`)**: At the start of every Tactical Manhunt round (after R1 buy or R2..R7 Pre-Round Freeze), all `27` tactical doors are repaired intact (`220 HP`, wedges/immunity/cooldowns cleared) and reset to **`Closed`**. Remote single-door `lock`/`force_lock` and `set_ai_fortress` are disabled; opening or closing a door via `tactical_door` / `cmd.door_action` / `cmd.bot_door` requires a living active hunter within `<= 220 cm` 2D & `|dZ| <= 180 cm` of that door. `lock_room(room_id, true)` remains available (`1.2 s` windup, `5.0 s` overheat, `30.0 s` cooldown, `5.0 s` `1.38x` outer breach staging boost) and pauses the `90.0 s` survival timer if a living fugitive is sealed inside.
- **3 CCTVs (`1`-Shot Break + Round Reset)**: Shooting or grenade-splashing `cam_q_banana`, `cam_q_mid`, or `cam_q_site_a` destroys that camera (`cctv_destroyed`) for the rest of the round; all `3` cameras reset intact at the start of every round.

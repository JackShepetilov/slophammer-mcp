"""Full CS2 GOTV-Style 3D WebGL + 2.5D Radar Multi-Round Replay Viewer for Slophammer AI vs AI.

Generates a 100% self-contained HTML5 replay file (zero external CDNs, zero server needed)
embedding:
  - Exact 3D L_UrbanEscape_Quarter geometry (944 AABBs + 55 rotated OBBs + 27 doorway OBBs)
    rendered in real-time WebGL at 60 FPS with directional lighting, floor tactical grid, and CS2 X-Ray.
  - Exact quarter_map_base.svg vector floorplan for both full-screen Top-Down 2.5D mode and
    live clickable Picture-in-Picture Mini-Radar.
  - 4 Switchable Camera Modes (hotkeys 1/2/3/4 or buttons):
      [1] 1st Person POV (any entity: Operative or any of 6 bots, ADS zoom, crosshair, flash overlay)
      [2] 3rd Person Follow (any entity, mouse-drag 360 orbit + scroll zoom)
      [3] Free 3D Fly-Cam (WASD + Q/E + mouse drag across 1F/2F/Balcony)
      [4] Top-Down 2.5D Tactical Radar
  - Full Multi-Round CS2 Demo Controls:
      Round bar (R1..R7), playback speeds (0.1x..8x), Space Play/Pause, ,/. frame step,
      Left/Right +-5s, kill/objective timeline markers, X-Ray [X] toggle, Killfeed, Exposure Debt HUD,
      manual entity switcher (0..6 or click radar/scoreboard), and Lua tactical logs.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .geometry import DEFAULT_ARENA_DIR, MapGeometry, resolve_arena_dir
from .navgraph import NavGraph
from .world import UrbanEscapeSim

HTML_TEMPLATE = r"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Slophammer GOTV 3D Replay Viewer</title>
<style>
  :root {
    --bg: #080b10; --panel: #111621; --panel2: #171e2d; --border: #263147;
    --fg: #e6edf3; --muted: #8b98ab; --cyan: #5ce1e6; --red: #ff4769;
    --gold: #f5c542; --green: #3fb950; --amber: #f0883e;
  }
  * { box-sizing: border-box; user-select: none; }
  html, body { margin: 0; padding: 0; width: 100%; background: var(--bg); color: var(--fg); font-family: system-ui, -apple-system, sans-serif; font-size: 12.5px; overflow: hidden; }
  .app { display: grid; grid-template-rows: 42px 1fr 68px; grid-template-columns: 1fr 278px; width: 100%; height: 760px; }
  .topbar { grid-column: 1 / 3; background: var(--panel); border-bottom: 1px solid var(--border); display: flex; align-items: center; justify-content: space-between; padding: 0 12px; gap: 10px; }
  .brand { font-weight: 700; font-size: 13.5px; display: flex; align-items: center; gap: 8px; white-space: nowrap; }
  .score-pill { background: var(--panel2); border: 1px solid var(--border); border-radius: 6px; padding: 3px 10px; font-family: ui-monospace, Consolas, monospace; font-weight: 700; }
  .rounds-bar { display: flex; gap: 4px; align-items: center; overflow-x: auto; }
  .r-btn { background: var(--panel2); border: 1px solid var(--border); color: var(--fg); border-radius: 5px; padding: 4px 8px; cursor: pointer; font-size: 11.5px; font-family: ui-monospace, Consolas, monospace; }
  .r-btn.active { border-color: var(--cyan); background: #193040; color: #fff; font-weight: 700; }
  .r-btn.win-op { border-bottom: 2px solid var(--cyan); }
  .r-btn.win-def { border-bottom: 2px solid var(--red); }
  .r-btn.win-draw { border-bottom: 2px solid var(--muted); }
  .cam-tabs { display: flex; gap: 4px; }
  .cam-btn { background: var(--panel2); border: 1px solid var(--border); color: var(--muted); border-radius: 5px; padding: 4px 9px; cursor: pointer; font-size: 11.5px; font-weight: 600; }
  .cam-btn.active { background: #1f334a; border-color: var(--cyan); color: var(--fg); }
  .cam-btn.xray-on { background: #312512; border-color: var(--gold); color: var(--gold); }

  .viewport { position: relative; background: #0a0e16; overflow: hidden; }
  canvas#gl { width: 100%; height: 100%; display: block; cursor: grab; }
  canvas#gl:active { cursor: grabbing; }
  #topdown-wrap { position: absolute; inset: 0; display: none; align-items: center; justify-content: center; background: #070a0f; padding: 10px; }
  #topdown-wrap.visible { display: flex; }
  #topdown-svg { max-width: 100%; max-height: 100%; height: 100%; width: auto; }

  /* Live PiP Mini-Radar */
  .pip-radar { position: absolute; top: 10px; left: 10px; width: 214px; height: 210px; background: rgba(8,11,16,0.86); border: 1px solid var(--border); border-radius: 8px; overflow: hidden; box-shadow: 0 4px 16px rgba(0,0,0,0.55); z-index: 5; }
  .pip-radar.hidden { display: none; }
  .pip-radar svg { width: 100%; height: 100%; display: block; }
  .pip-lbl { position: absolute; bottom: 3px; right: 5px; font-size: 9.5px; color: var(--muted); pointer-events: none; }

  /* 1st-Person Overlay: Crosshair, Flashbang Whiteout, Weapon HUD, Killfeed */
  #crosshair { position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%); pointer-events: none; display: none; z-index: 4; }
  #crosshair.visible { display: block; }
  #flash-ov { position: absolute; inset: 0; background: #fff; opacity: 0; pointer-events: none; z-index: 6; }
  #pov-hud { position: absolute; bottom: 32px; left: 50%; transform: translateX(-50%); background: rgba(11,15,23,0.88); border: 1px solid var(--border); border-radius: 8px; padding: 6px 14px; display: flex; align-items: center; gap: 14px; pointer-events: none; z-index: 5; backdrop-filter: blur(4px); white-space: nowrap; }
  #killfeed { position: absolute; top: 10px; right: 10px; display: flex; flex-direction: column; gap: 4px; align-items: flex-end; pointer-events: none; z-index: 5; }
  .kf-item { background: rgba(12,16,24,0.86); border: 1px solid var(--border); border-radius: 5px; padding: 3px 8px; font-size: 11px; font-family: ui-monospace, Consolas, monospace; }
  #cam-hint { position: absolute; bottom: 5px; left: 50%; transform: translateX(-50%); font-size: 10px; color: var(--muted); background: rgba(8,11,16,0.75); padding: 2px 9px; border-radius: 4px; pointer-events: none; z-index: 5; white-space: nowrap; }
  #xray-tags { position: absolute; inset: 0; pointer-events: none; overflow: hidden; z-index: 3; }
  .xtag { position: absolute; transform: translate(-50%, -100%); font-size: 10px; font-family: ui-monospace, Consolas, monospace; font-weight: 700; padding: 1px 5px; border-radius: 3px; background: rgba(8,11,16,0.78); border: 1px solid rgba(255,255,255,0.22); white-space: nowrap; }
  #gun-sil { position: absolute; bottom: 0; right: 20%; width: 170px; height: 90px; pointer-events: none; display: none; z-index: 4; }
  #gun-sil.visible { display: block; }

  /* Right Sidebar: Scoreboard + Entity Switcher + Telemetry + Logs */
  .sidebar { background: var(--panel); border-left: 1px solid var(--border); padding: 10px; display: flex; flex-direction: column; gap: 8px; overflow-y: auto; }
  .sec-title { font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.04em; color: var(--muted); display: flex; justify-content: space-between; }
  .stat-pair { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }
  .box { background: var(--panel2); border: 1px solid var(--border); border-radius: 6px; padding: 6px 8px; }
  .box .k { font-size: 10px; color: var(--muted); }
  .box .v { font-size: 13.5px; font-weight: 700; font-family: ui-monospace, Consolas, monospace; }
  .ent-card { background: var(--panel2); border: 1px solid var(--border); border-radius: 6px; padding: 6px 8px; cursor: pointer; display: flex; flex-direction: column; gap: 3px; transition: border-color 0.1s; }
  .ent-card:hover { border-color: #4b6188; }
  .ent-card.selected { border-color: var(--cyan); background: #162636; }
  .ent-card.dead { opacity: 0.42; }
  .ent-top { display: flex; justify-content: space-between; align-items: center; font-size: 11.5px; }
  .hp-bar { width: 100%; height: 5px; background: #0a0f18; border-radius: 3px; overflow: hidden; }
  .hp-fill { height: 100%; }
  .log-box { flex: 1; min-height: 75px; max-height: 160px; overflow-y: auto; background: #090d14; border: 1px solid var(--border); border-radius: 6px; padding: 6px; font-size: 10.5px; font-family: ui-monospace, Consolas, monospace; color: var(--muted); white-space: pre-wrap; }

  /* Bottom CS2 Demo Transport Bar */
  .transport { grid-column: 1 / 3; background: var(--panel); border-top: 1px solid var(--border); padding: 6px 14px; display: flex; flex-direction: column; gap: 5px; }
  .timeline-wrap { position: relative; width: 100%; height: 22px; display: flex; align-items: center; }
  #scrubber { width: 100%; margin: 0; accent-color: var(--cyan); cursor: pointer; position: relative; z-index: 2; }
  #ev-markers { position: absolute; left: 6px; right: 6px; top: 0; bottom: 0; pointer-events: none; z-index: 1; }
  .ev-tick { position: absolute; top: 1px; width: 3px; height: 18px; border-radius: 2px; opacity: 0.85; }
  .t-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
  .t-group { display: flex; align-items: center; gap: 5px; }
  .t-btn { background: var(--panel2); border: 1px solid var(--border); color: var(--fg); border-radius: 5px; padding: 4px 9px; cursor: pointer; font-size: 11.5px; font-family: ui-monospace, Consolas, monospace; }
  .t-btn:hover { border-color: var(--cyan); }
  .t-btn.spd-active { border-color: var(--cyan); color: var(--cyan); font-weight: 700; }
  .mono { font-family: ui-monospace, Consolas, monospace; }
</style>
</head>
<body>
<div class="app">
  <!-- TOP BAR -->
  <div class="topbar">
    <div class="brand">
      <span style="color:var(--cyan)">SLOPHAMMER GOTV</span>
      <span id="match-title" style="color:var(--muted);font-weight:500;"></span>
      <span class="score-pill" id="score-pill">ATT 0 : 0 DEF</span>
    </div>
    <div class="rounds-bar" id="rounds-bar"></div>
    <div class="cam-tabs">
      <button class="cam-btn active" data-cam="fp" id="cam-fp">[F1] 1st Person</button>
      <button class="cam-btn" data-cam="tp" id="cam-tp">[F2] 3rd Person</button>
      <button class="cam-btn" data-cam="free" id="cam-free">[F3] Free 3D</button>
      <button class="cam-btn" data-cam="top" id="cam-top">[F4] Top-Down</button>
      <button class="cam-btn xray-on" id="btn-xray">[X] X-Ray</button>
    </div>
  </div>

  <!-- 3D / 2.5D VIEWPORT -->
  <div class="viewport">
    <canvas id="gl"></canvas>
    <div id="topdown-wrap">
      <svg id="topdown-svg" viewBox="0 0 884 868">
        __BASE_SVG__
        <g id="td-static"></g><g id="td-smokes"></g><g id="td-doors"></g><g id="td-cones"></g><g id="td-tracers"></g><g id="td-entities"></g>
      </svg>
    </div>

    <div class="pip-radar" id="pip-radar" title="Click any unit to switch POV">
      <svg id="pip-svg" viewBox="0 0 884 868">
        __BASE_SVG__
        <g id="pip-static"></g><g id="pip-smokes"></g><g id="pip-doors"></g><g id="pip-cones"></g><g id="pip-tracers"></g><g id="pip-entities"></g>
      </svg>
      <div class="pip-lbl">Click dot = POV</div>
    </div>

    <svg id="crosshair" width="28" height="28" viewBox="0 0 28 28">
      <line x1="14" y1="3" x2="14" y2="10" stroke="#5ce1e6" stroke-width="1.8"/>
      <line x1="14" y1="18" x2="14" y2="25" stroke="#5ce1e6" stroke-width="1.8"/>
      <line x1="3" y1="14" x2="10" y2="14" stroke="#5ce1e6" stroke-width="1.8"/>
      <line x1="18" y1="14" x2="25" y2="14" stroke="#5ce1e6" stroke-width="1.8"/>
      <circle cx="14" cy="14" r="1.4" fill="#fff"/>
    </svg>

    <svg id="gun-sil" viewBox="0 0 170 90">
      <polygon points="95,90 135,90 124,42 108,42" fill="#1e2736" stroke="#3c4c68" stroke-width="1.5"/>
      <rect x="111" y="20" width="10" height="24" rx="2" fill="#2c384e"/>
      <circle id="muzzle-flash" cx="116" cy="16" r="12" fill="#ffdf70" opacity="0"/>
    </svg>

    <div id="xray-tags"></div>
    <div id="flash-ov"></div>
    <div id="killfeed"></div>
    <div id="pov-hud">
      <span class="mono" style="font-weight:700" id="hud-name">OPERATIVE</span>
      <span class="mono" id="hud-hp" style="color:var(--cyan)">220 HP</span>
      <span class="mono" id="hud-arm" style="color:var(--muted)">ARM 100</span>
      <span class="mono" id="hud-weap" style="color:var(--gold)">AKSU</span>
      <span class="mono" id="hud-debt" style="color:var(--amber)">DEBT 0</span>
    </div>
    <div id="cam-hint">Keys: 0-6 Entity (Tab cycle) | F1-F4 / C Camera | Space Play | ,/. Step | -/= Speed | X X-Ray | Drag: Orbit | WASD+QE: FreeCam</div>
  </div>

  <!-- RIGHT SIDEBAR -->
  <div class="sidebar">
    <div class="stat-pair">
      <div class="box"><div class="k">Round Timer</div><div class="v" id="sb-timer">135.0s</div></div>
      <div class="box"><div class="k">Exposure Rate</div><div class="v" id="sb-rate" style="color:var(--amber)">0 DPS</div></div>
    </div>
    <div class="box">
      <div class="k" style="display:flex;justify-content:space-between;"><span>Exposure Debt</span><span class="mono" id="sb-debt-val">0 / 85</span></div>
      <div class="hp-bar" style="margin-top:4px;height:7px;"><div class="hp-fill" id="sb-debt-bar" style="background:var(--amber);width:0%"></div></div>
    </div>
    <div class="sec-title"><span>Entities (click or 0..6)</span><span class="mono" id="sb-alive">6/6 DEF</span></div>
    <div id="ent-list" style="display:flex;flex-direction:column;gap:4px;"></div>
    <div class="sec-title"><span>Lua Tactical Logs</span></div>
    <div class="log-box" id="sb-logs"></div>
  </div>

  <!-- BOTTOM DEMO TRANSPORT -->
  <div class="transport">
    <div class="timeline-wrap">
      <div id="ev-markers"></div>
      <input id="scrubber" type="range" min="0" max="100" step="0.05" value="0">
    </div>
    <div class="t-row">
      <div class="t-group">
        <button class="t-btn" id="btn-play">Pause</button>
        <button class="t-btn" id="btn-back5">-5s</button>
        <button class="t-btn" id="btn-step-b">&lt;</button>
        <button class="t-btn" id="btn-step-f">&gt;</button>
        <button class="t-btn" id="btn-fwd5">+5s</button>
        <span class="mono" id="time-lbl" style="margin-left:6px;min-width:98px;">0.0s / 0.0s</span>
      </div>
      <div class="t-group" id="spd-group">
        <span style="color:var(--muted);font-size:11px;">Speed:</span>
        <button class="t-btn" data-spd="0.1">0.1x</button>
        <button class="t-btn" data-spd="0.25">0.25x</button>
        <button class="t-btn" data-spd="0.5">0.5x</button>
        <button class="t-btn spd-active" data-spd="1">1x</button>
        <button class="t-btn" data-spd="2">2x</button>
        <button class="t-btn" data-spd="4">4x</button>
        <button class="t-btn" data-spd="8">8x</button>
      </div>
    </div>
  </div>
</div>

<script>
const DEMO = __DEMO_JSON__;
const GEOM = __GEOM_JSON__;

// =========================================================================
// 1. Minimal Linear Algebra & Right-Handed WebGL Mapping (UE5 (x,y,z) -> (x,-y,z))
// =========================================================================
const M4 = {
  ident: () => new Float32Array([1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1]),
  mul: (a, b) => {
    const o = new Float32Array(16);
    for (let c = 0; c < 4; c++) {
      for (let r = 0; r < 4; r++) {
        o[c*4+r] = a[r]*b[c*4] + a[4+r]*b[c*4+1] + a[8+r]*b[c*4+2] + a[12+r]*b[c*4+3];
      }
    }
    return o;
  },
  persp: (fovDeg, aspect, near, far) => {
    const f = 1.0 / Math.tan(fovDeg * Math.PI / 360.0);
    const nf = 1.0 / (near - far);
    return new Float32Array([
      f / aspect, 0, 0, 0,
      0, f, 0, 0,
      0, 0, (far + near) * nf, -1,
      0, 0, 2 * far * near * nf, 0,
    ]);
  },
  lookAt: (ex, ey, ez, tx, ty, tz) => {
    let fx = tx - ex, fy = ty - ey, fz = tz - ez;
    const fl = Math.hypot(fx, fy, fz) || 1;
    fx /= fl; fy /= fl; fz /= fl;
    // up = (0, 0, 1)
    let sx = fy * 1 - fz * 0, sy = fz * 0 - fx * 1, sz = 0;
    const sl = Math.hypot(sx, sy, sz) || 1;
    sx /= sl; sy /= sl; sz /= sl;
    const ux = sy * fz - sz * fy, uy = sz * fx - sx * fz, uz = sx * fy - sy * fx;
    return new Float32Array([
      sx, ux, -fx, 0,
      sy, uy, -fy, 0,
      sz, uz, -fz, 0,
      -(sx*ex + sy*ey + sz*ez), -(ux*ex + uy*ey + uz*ez), (fx*ex + fy*ey + fz*ez), 1,
    ]);
  }
};

function lerp(a, b, t) { return a + (b - a) * t; }
function lerpAngle(a, b, t) {
  let d = ((b - a + 540) % 360) - 180;
  return (a + d * t + 360) % 360;
}

// =========================================================================
// 2. WebGL 1 3D Renderer (Static Map Geometry + Dynamic Entities/Doors/Smokes/Tracers)
// =========================================================================
const canvas = document.getElementById("gl");
const gl = canvas.getContext("webgl", { antialias: true, alpha: false });

const VS_SRC = `
  attribute vec3 aPos;
  attribute vec3 aNorm;
  attribute vec3 aCol;
  uniform mat4 uVP;
  varying vec3 vNorm;
  varying vec3 vCol;
  varying vec3 vWorld;
  void main() {
    vWorld = aPos;
    vNorm = aNorm;
    vCol = aCol;
    gl_Position = uVP * vec4(aPos, 1.0);
  }
`;
const FS_SRC = `
  precision mediump float;
  uniform vec3 uCamPos;
  uniform float uAlpha;
  uniform float uFlat;
  varying vec3 vNorm;
  varying vec3 vCol;
  varying vec3 vWorld;
  void main() {
    if (uFlat > 0.5) {
      gl_FragColor = vec4(vCol, uAlpha);
      return;
    }
    vec3 n = normalize(vNorm);
    vec3 sun = normalize(vec3(0.45, -0.55, 0.72));
    float diff = max(dot(n, sun), 0.0) * 0.68 + 0.46;
    float hemi = (n.z * 0.5 + 0.5) * 0.24 + 0.86;
    vec3 col = vCol * diff * hemi;
    // Crisp tactical floor grid on walkable flat tops (gives instant speed & scale cues in 1P/3P!)
    if (n.z > 0.82) {
      vec2 g = abs(fract(vWorld.xy / 200.0 - 0.5) - 0.5) / 0.03;
      float line = 1.0 - min(min(g.x, g.y), 1.0);
      col = mix(col, col + vec3(0.08, 0.10, 0.14), line * 0.52);
    }
    // Atmospheric depth fog
    float dist = length(vWorld - uCamPos);
    float fog = clamp((dist - 1600.0) / 10000.0, 0.0, 0.58);
    col = mix(col, vec3(0.06, 0.082, 0.125), fog);
    gl_FragColor = vec4(col, uAlpha);
  }
`;

function compileShader(type, src) {
  const s = gl.createShader(type);
  gl.shaderSource(s, src);
  gl.compileShader(s);
  return s;
}
let prog = null, loc = {}, staticBuf = null, staticVertCount = 0, dynBuf = null;

function pushBox(arr, corners, col) {
  // corners[0..7]: 0:(---), 1:(+--), 2:(++-), 3:(-+-), 4:(--+), 5:(+-+), 6:(+++), 7:(-++)
  const faces = [
    [4,5,6,7], [3,2,1,0], [1,2,6,5], [3,0,4,7], [2,3,7,6], [0,1,5,4]
  ];
  for (const [i0,i1,i2,i3] of faces) {
    const p0=corners[i0], p1=corners[i1], p2=corners[i2], p3=corners[i3];
    const e1=[p1[0]-p0[0], p1[1]-p0[1], p1[2]-p0[2]];
    const e2=[p2[0]-p0[0], p2[1]-p0[1], p2[2]-p0[2]];
    let nx=e1[1]*e2[2]-e1[2]*e2[1], ny=e1[2]*e2[0]-e1[0]*e2[2], nz=e1[0]*e2[1]-e1[1]*e2[0];
    const nl=Math.hypot(nx,ny,nz)||1; nx/=nl; ny/=nl; nz/=nl;
    for (const p of [p0,p1,p2, p0,p2,p3]) {
      arr.push(p[0], p[1], p[2], nx, ny, nz, col[0], col[1], col[2]);
    }
  }
}

function pushAABB(arr, x0, y0, z0, x1, y1, z1, col) {
  // Map UE5 y -> -y (so y0..y1 becomes -y1..-y0)
  const gy0 = -y1, gy1 = -y0;
  pushBox(arr, [
    [x0,gy0,z0],[x1,gy0,z0],[x1,gy1,z0],[x0,gy1,z0],
    [x0,gy0,z1],[x1,gy0,z1],[x1,gy1,z1],[x0,gy1,z1]
  ], col);
}

function pushOBB(arr, c, h, axes, col) {
  const pts = [];
  const signs = [[-1,-1,-1],[1,-1,-1],[1,1,-1],[-1,1,-1],[-1,-1,1],[1,-1,1],[1,1,1],[-1,1,1]];
  for (const [sx,sy,sz] of signs) {
    const wx = c[0] + sx*h[0]*axes[0][0] + sy*h[1]*axes[1][0] + sz*h[2]*axes[2][0];
    const wy = c[1] + sx*h[0]*axes[0][1] + sy*h[1]*axes[1][1] + sz*h[2]*axes[2][1];
    const wz = c[2] + sx*h[0]*axes[0][2] + sy*h[1]*axes[1][2] + sz*h[2]*axes[2][2];
    pts.push([wx, -wy, wz]);
  }
  // Flip winding because y -> -y flips handedness on OBB corners
  const flipped = [pts[3],pts[2],pts[1],pts[0], pts[7],pts[6],pts[5],pts[4]];
  pushBox(arr, flipped, col);
}

function pushHumanoid(arr, x, y, z, yawDeg, crouch, alive, col, isKing) {
  const rad = yawDeg * Math.PI / 180;
  const fx = Math.cos(rad), fy = Math.sin(rad);
  const rx = -fy, ry = fx;
  const axes = [[fx, fy, 0], [rx, ry, 0], [0, 0, 1]];
  if (!alive) {
    // Fallen body slab on ground
    pushOBB(arr, [x, y, z + 14], [46, 20, 12], axes, [col[0]*0.38, col[1]*0.38, col[2]*0.38]);
    return;
  }
  const bodyH = crouch ? 42 : 66;
  const bodyZ = crouch ? z + 38 : z + 72;
  const headZ = crouch ? z + 90 : z + 154;
  // Torso
  pushOBB(arr, [x, y, bodyZ], [16, 22, bodyH * 0.5], axes, col);
  // Head
  pushOBB(arr, [x, y, headZ], [13, 13, 14], axes, isKing ? [1.0, 0.90, 0.35] : [Math.min(1, col[0]*1.15), Math.min(1, col[1]*1.15), Math.min(1, col[2]*1.15)]);
  // Weapon barrel pointing forward along yaw
  pushOBB(arr, [x + fx*34, y + fy*34, bodyZ + (crouch ? 12 : 24)], [28, 4.5, 5], axes, [0.15, 0.19, 0.25]);
}

function initWebGL() {
  if (!gl) return;
  prog = gl.createProgram();
  gl.attachShader(prog, compileShader(gl.VERTEX_SHADER, VS_SRC));
  gl.attachShader(prog, compileShader(gl.FRAGMENT_SHADER, FS_SRC));
  gl.linkProgram(prog);
  gl.useProgram(prog);
  loc.aPos = gl.getAttribLocation(prog, "aPos");
  loc.aNorm = gl.getAttribLocation(prog, "aNorm");
  loc.aCol = gl.getAttribLocation(prog, "aCol");
  loc.uVP = gl.getUniformLocation(prog, "uVP");
  loc.uCamPos = gl.getUniformLocation(prog, "uCamPos");
  loc.uAlpha = gl.getUniformLocation(prog, "uAlpha");
  loc.uFlat = gl.getUniformLocation(prog, "uFlat");

  const verts = [];
  for (const b of GEOM.aabbs) {
    const dx = b[3]-b[0], dy = b[4]-b[1], dz = b[5]-b[2];
    let col;
    if (b[5] >= 840) {
      col = [0.24, 0.29, 0.38]; // Tall architectural walls
    } else if (dz <= 240 && Math.max(dx, dy) <= 450) {
      col = [0.46, 0.41, 0.31]; // Tactical cover crates / boxes
    } else if (b[2] >= 560 && dz <= 60) {
      col = [0.33, 0.36, 0.43]; // 2F floor slabs
    } else {
      col = [0.17, 0.21, 0.27]; // Street / courtyard floor
    }
    pushAABB(verts, b[0], b[1], b[2], b[3], b[4], b[5], col);
  }
  for (const o of GEOM.obbs) {
    const isRamp = Math.abs(o.axes[2][2]) < 0.995;
    const col = isRamp ? [0.36, 0.37, 0.42] : [0.45, 0.40, 0.32];
    pushOBB(verts, o.c, o.h, o.axes, col);
  }
  staticBuf = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, staticBuf);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(verts), gl.STATIC_DRAW);
  staticVertCount = verts.length / 9;

  dynBuf = gl.createBuffer();
  gl.enable(gl.DEPTH_TEST);
  gl.enable(gl.BLEND);
  gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
}

function drawBuf(buf, count, mode, alpha, flat) {
  gl.bindBuffer(gl.ARRAY_BUFFER, buf);
  gl.vertexAttribPointer(loc.aPos, 3, gl.FLOAT, false, 36, 0);
  gl.enableVertexAttribArray(loc.aPos);
  gl.vertexAttribPointer(loc.aNorm, 3, gl.FLOAT, false, 36, 12);
  gl.enableVertexAttribArray(loc.aNorm);
  gl.vertexAttribPointer(loc.aCol, 3, gl.FLOAT, false, 36, 24);
  gl.enableVertexAttribArray(loc.aCol);
  gl.uniform1f(loc.uAlpha, alpha);
  gl.uniform1f(loc.uFlat, flat ? 1.0 : 0.0);
  gl.drawArrays(mode, 0, count);
}

// =========================================================================
// 3. State: Multi-Round, Playback, Camera, Entity Selection, Interactive Input
// =========================================================================
let roundIdx = 0;
let curTime = 0.0;
let playing = true;
let speed = 1.0;
let camMode = "fp";      // "fp" | "tp" | "free" | "top"
let xrayOn = true;
let selectedId = "op";   // "op" | "bot_0".."bot_5"
let tpYawOff = 0.0, tpPitch = 22.0, tpDist = 320.0;
let freePos = [6800, -7600, 1250], freeYaw = -35.0, freePitch = -24.0;
const keys = {};
let dragging = false, lastMX = 0, lastMY = 0;

const doorById = {};
for (const d of GEOM.doorways) doorById[d.door_id] = d;
const staticDoorsMap = {};
for (const d of DEMO.static.doors) staticDoorsMap[d.id] = d;

function curRound() { return DEMO.rounds[roundIdx]; }
function curDuration() {
  const fs = curRound().frames;
  return fs.length ? fs[fs.length - 1].t : 0;
}

// Interpolate frame at exact time t
function sampleState(t) {
  const fs = curRound().frames;
  if (!fs.length) return null;
  if (t <= fs[0].t) return { f: fs[0], tracers: fs[0].tracers || [] };
  if (t >= fs[fs.length - 1].t) return { f: fs[fs.length - 1], tracers: fs[fs.length - 1].tracers || [] };
  // Binary search frame
  let lo = 0, hi = fs.length - 1;
  while (lo + 1 < hi) {
    const mid = (lo + hi) >> 1;
    if (fs[mid].t <= t) lo = mid; else hi = mid;
  }
  const a = fs[lo], b = fs[hi];
  const u = (b.t > a.t) ? Math.max(0, Math.min(1, (t - a.t) / (b.t - a.t))) : 0;
  const op = {
    ...a.op,
    x: lerp(a.op.x, b.op.x, u), y: lerp(a.op.y, b.op.y, u), z: lerp(a.op.z, b.op.z, u),
    yaw: lerpAngle(a.op.yaw, b.op.yaw, u),
    hp: lerp(a.op.hp, b.op.hp, u),
  };
  const bots = a.bots.map((ba, i) => {
    const bb = b.bots[i] || ba;
    return {
      ...ba,
      x: lerp(ba.x, bb.x, u), y: lerp(ba.y, bb.y, u), z: lerp(ba.z, bb.z, u),
      yaw: lerpAngle(ba.yaw, bb.yaw, u),
      hp: lerp(ba.hp, bb.hp, u),
    };
  });
  // Gather recent tracers in [t - 0.32, t] for glowing persistence
  const tracers = [];
  for (let k = Math.max(0, lo - 3); k <= hi; k++) {
    if (fs[k].t <= t + 0.02 && fs[k].t >= t - 0.35 && fs[k].tracers) {
      for (const tr of fs[k].tracers) tracers.push(tr);
    }
  }
  return { f: { ...a, t, op, bots, rt: lerp(a.rt, b.rt, u), debt: lerp(a.debt, b.debt, u) }, tracers };
}

function getSelectedEntity(f) {
  if (selectedId === "op") return { id: "op", name: "AI OPERATIVE", isOp: true, isKing: false, ...f.op };
  const b = f.bots.find(x => x.id === selectedId) || f.bots[0];
  return { id: b.id, name: b.king ? "KING (" + b.role + ")" : b.id + " (" + b.role + ")", isOp: false, isKing: b.king, ...b };
}

// =========================================================================
// 4. 2.5D SVG Renderer (Shared by PiP Mini-Radar and Full Top-Down View)
// =========================================================================
const NS = "http://www.w3.org/2000/svg";
const sx = x => (x - 350) * 0.08;
const sy = y => (y - 300) * 0.08;
function svgEl(tag, attrs, txt) {
  const n = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) n.setAttribute(k, v);
  if (txt !== undefined) n.textContent = txt;
  return n;
}
function coneD(x, y, yawDeg, halfDeg, rPx) {
  const a1 = (yawDeg - halfDeg) * Math.PI / 180, a2 = (yawDeg + halfDeg) * Math.PI / 180;
  return `M${x.toFixed(1)},${y.toFixed(1)} L${(x+Math.cos(a1)*rPx).toFixed(1)},${(y+Math.sin(a1)*rPx).toFixed(1)} A${rPx},${rPx} 0 0,1 ${(x+Math.cos(a2)*rPx).toFixed(1)},${(y+Math.sin(a2)*rPx).toFixed(1)} Z`;
}
function initStaticSVG(prefix) {
  const g = document.getElementById(prefix + "-static"); g.innerHTML = "";
  for (const t of DEMO.static.terminals) {
    g.appendChild(svgEl("rect", { x: sx(t.x)-8, y: sy(t.y)-8, width: 16, height: 16, rx: 3, fill: "#1f6feb", stroke: "#fff", "stroke-width": 1.2, opacity: 0.9 }));
    g.appendChild(svgEl("text", { x: sx(t.x), y: sy(t.y)+4, "text-anchor": "middle", fill: "#fff", "font-size": 10, "font-weight": 700 }, t.id));
  }
  for (const e of DEMO.static.exits) {
    g.appendChild(svgEl("circle", { cx: sx(e.x), cy: sy(e.y), r: 19, fill: "none", stroke: "#3fb950", "stroke-width": 1.6, "stroke-dasharray": "4 3", opacity: 0.75 }));
    g.appendChild(svgEl("text", { x: sx(e.x), y: sy(e.y)-22, "text-anchor": "middle", fill: "#3fb950", "font-size": 10, "font-weight": 700 }, e.id));
  }
}

function renderSVG(prefix, f, tracers) {
  const lSm = document.getElementById(prefix + "-smokes"); lSm.innerHTML = "";
  for (const s of f.smokes || []) {
    const r = (s.length >= 4 ? s[3] : s[2]) * 0.08;
    lSm.appendChild(svgEl("circle", { cx: sx(s[0]), cy: sy(s[1]), r, fill: "#9ca3af", opacity: 0.38, stroke: "#cbd5e1", "stroke-width": 1 }));
  }
  const lDr = document.getElementById(prefix + "-doors"); lDr.innerHTML = "";
  for (const [did, st] of Object.entries(f.doors || {})) {
    const d = staticDoorsMap[did]; if (!d) continue;
    const col = st === "locked" ? "#f0883e" : (st === "breached" ? "#6e7681" : "#e3b341");
    lDr.appendChild(svgEl("circle", { cx: sx(d.x), cy: sy(d.y), r: 6, fill: col, stroke: "#000", "stroke-width": 1 }));
  }
  const lCn = document.getElementById(prefix + "-cones"); lCn.innerHTML = "";
  const lTr = document.getElementById(prefix + "-tracers"); lTr.innerHTML = "";
  for (const tr of tracers) {
    const col = tr.by === "op" ? (tr.hs ? "#f5c542" : "#5ce1e6") : "#ff4769";
    lTr.appendChild(svgEl("line", { x1: sx(tr.x1), y1: sy(tr.y1), x2: sx(tr.x2), y2: sy(tr.y2), stroke: col, "stroke-width": tr.hit ? 2.4 : 1.1, opacity: tr.hit ? 0.95 : 0.45 }));
  }
  const lEn = document.getElementById(prefix + "-entities"); lEn.innerHTML = "";
  // Operative
  const op = f.op;
  if (op.alive) {
    const ox = sx(op.x), oy = sy(op.y);
    lCn.appendChild(svgEl("path", { d: coneD(ox, oy, op.yaw, 45, 86), fill: "#5ce1e6", opacity: op.ads ? 0.22 : 0.12 }));
    const dot = svgEl("circle", { cx: ox, cy: oy, r: selectedId === "op" ? 10 : 8, fill: op.blind > 0.2 ? "#fff" : "#5ce1e6", stroke: selectedId === "op" ? "#fff" : "#000", "stroke-width": selectedId === "op" ? 2.5 : 1.5, style: "cursor:pointer" });
    dot.onclick = () => selectEntity("op");
    lEn.appendChild(dot);
    if (op.z >= 600) lEn.appendChild(svgEl("text", { x: ox+10, y: oy-6, fill: "#f0883e", "font-size": 10, "font-weight": 700 }, "2F"));
  }
  // Defenders
  for (const b of f.bots) {
    const bx = sx(b.x), by = sy(b.y);
    if (!b.alive) {
      lEn.appendChild(svgEl("text", { x: bx, y: by+4, "text-anchor": "middle", fill: "#6e7681", "font-size": 12, "font-weight": 700 }, "x"));
      continue;
    }
    lCn.appendChild(svgEl("path", { d: coneD(bx, by, b.yaw, 55, 65), fill: b.see ? "#ff4769" : "#f5c542", opacity: b.see ? 0.24 : 0.08 }));
    const sel = selectedId === b.id;
    const dot = svgEl("circle", { cx: bx, cy: by, r: sel ? 9.5 : (b.king ? 8 : 6.8), fill: b.blind > 0.2 ? "#fff" : (b.king ? "#f5c542" : "#ff4769"), stroke: sel ? "#fff" : "#000", "stroke-width": sel ? 2.5 : 1.4, style: "cursor:pointer" });
    dot.onclick = () => selectEntity(b.id);
    lEn.appendChild(dot);
    if (b.z >= 600) lEn.appendChild(svgEl("text", { x: bx+9, y: by-6, fill: "#f0883e", "font-size": 10, "font-weight": 700 }, "2F"));
  }
}

// =========================================================================
// 5. WebGL Frame Rendering (1st Person, 3rd Person, Free 3D + X-Ray)
// =========================================================================
function render3D(f, tracers) {
  if (!gl || camMode === "top") return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = Math.floor(canvas.clientWidth * dpr), h = Math.floor(canvas.clientHeight * dpr);
  if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
  gl.viewport(0, 0, w, h);
  gl.clearColor(0.045, 0.062, 0.095, 1.0);
  gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);

  const ent = getSelectedEntity(f);
  let camPos, target, fov = 86;

  if (camMode === "fp") {
    const eyeZ = ent.z + (ent.crouch ? 117 : 158);
    const rad = ent.yaw * Math.PI / 180;
    const fx = Math.cos(rad), fy = -Math.sin(rad);
    camPos = [ent.x + fx * 22, -ent.y + fy * 22, eyeZ];
    target = [camPos[0] + fx * 400, camPos[1] + fy * 400, eyeZ - 6];
    fov = ent.ads ? 62 : 88;
  } else if (camMode === "tp") {
    const yawDeg = ent.yaw + tpYawOff;
    const yr = yawDeg * Math.PI / 180;
    const pr = tpPitch * Math.PI / 180;
    const fx = Math.cos(yr) * Math.cos(pr), fy = -Math.sin(yr) * Math.cos(pr), fz = Math.sin(pr);
    const focusZ = ent.z + 118;
    camPos = [ent.x - fx * tpDist, -ent.y - fy * tpDist, focusZ + fz * tpDist];
    target = [ent.x + Math.cos(yr) * 80, -ent.y - Math.sin(yr) * 80, focusZ];
    fov = 76;
  } else {
    const yr = freeYaw * Math.PI / 180, pr = freePitch * Math.PI / 180;
    const fx = Math.cos(yr) * Math.cos(pr), fy = -Math.sin(yr) * Math.cos(pr), fz = Math.sin(pr);
    camPos = freePos;
    target = [freePos[0] + fx * 300, freePos[1] + fy * 300, freePos[2] + fz * 300];
    fov = 78;
  }

  const vp = M4.mul(M4.persp(fov, w / Math.max(1, h), 15, 22000), M4.lookAt(camPos[0], camPos[1], camPos[2], target[0], target[1], target[2]));
  gl.uniformMatrix4fv(loc.uVP, false, vp);
  gl.uniform3f(loc.uCamPos, camPos[0], camPos[1], camPos[2]);

  // 1) Static 3D Map Geometry
  gl.enable(gl.DEPTH_TEST);
  drawBuf(staticBuf, staticVertCount, gl.TRIANGLES, 1.0, false);

  // 2) Dynamic Opaque Objects: Doors, Terminals, Extraction Pad, Humanoids, Grenades
  const dyn = [];
  // Doors
  for (const [did, st] of Object.entries(f.doors || {})) {
    const obb = doorById[did]; if (!obb || st === "breached") continue;
    const col = st === "locked" ? [0.95, 0.48, 0.14] : (st === "breach_armed" ? [1.0, 0.18, 0.25] : [0.85, 0.72, 0.26]);
    pushOBB(dyn, obb.center, obb.half_extents, obb.axes, col);
  }
  // Terminals
  for (const t of DEMO.static.terminals) {
    const st = (f.terms && f.terms[t.id]) ? f.terms[t.id][0] : "idle";
    const col = st === "hacking" ? [1.0, 0.22, 0.30] : (st === "secured" ? [0.22, 0.78, 0.38] : [0.20, 0.52, 0.98]);
    pushAABB(dyn, t.x-28, t.y-28, t.z, t.x+28, t.y+28, t.z+130, col);
  }
  // Active Extraction Beacon
  if (f.ext_id) {
    const ez = DEMO.static.exits.find(e => e.id === f.ext_id);
    if (ez) pushAABB(dyn, ez.x-110, ez.y-110, ez.z, ez.x+110, ez.y+110, ez.z+14, [0.22, 0.85, 0.42]);
  }
  // Entities (skip drawing the entity we're inside during 1st-person POV)
  if (!(camMode === "fp" && selectedId === "op")) {
    pushHumanoid(dyn, f.op.x, f.op.y, f.op.z, f.op.yaw, f.op.crouch, f.op.alive, f.op.blind > 0.2 ? [1,1,1] : [0.28, 0.88, 0.92], false);
  }
  for (const b of f.bots) {
    if (camMode === "fp" && selectedId === b.id) continue;
    const col = b.blind > 0.2 ? [1,1,1] : (b.king ? [0.96, 0.77, 0.22] : [0.98, 0.24, 0.38]);
    pushHumanoid(dyn, b.x, b.y, b.z, b.yaw, b.crouch, b.alive, col, b.king);
  }
  // Flying grenades
  for (const g of f.grens || []) {
    const col = g[0] === "flash" ? [1,1,1] : (g[0] === "smoke" ? [0.7,0.75,0.8] : [1,0.4,0.15]);
    pushAABB(dyn, g[1]-10, g[2]-10, g[3]-10, g[1]+10, g[2]+10, g[3]+10, col);
  }
  if (dyn.length) {
    gl.bindBuffer(gl.ARRAY_BUFFER, dynBuf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(dyn), gl.DYNAMIC_DRAW);
    drawBuf(dynBuf, dyn.length / 9, gl.TRIANGLES, 1.0, false);
  }

  // 3) CS2 X-Ray Silhouettes through walls!
  if (xrayOn) {
    const xr = [];
    if (f.op.alive && !(camMode === "fp" && selectedId === "op")) {
      pushHumanoid(xr, f.op.x, f.op.y, f.op.z, f.op.yaw, f.op.crouch, true, [0.36, 0.92, 0.96], false);
    }
    for (const b of f.bots) {
      if (!b.alive || (camMode === "fp" && selectedId === b.id)) continue;
      pushHumanoid(xr, b.x, b.y, b.z, b.yaw, b.crouch, true, b.king ? [1.0, 0.84, 0.25] : [1.0, 0.28, 0.42], b.king);
    }
    if (xr.length) {
      gl.disable(gl.DEPTH_TEST);
      gl.bindBuffer(gl.ARRAY_BUFFER, dynBuf);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(xr), gl.DYNAMIC_DRAW);
      drawBuf(dynBuf, xr.length / 9, gl.TRIANGLES, 0.34, true);
      gl.enable(gl.DEPTH_TEST);
    }
  }

  // 4) Translucent 3D Smoke Volumes
  const smVerts = [];
  for (const s of f.smokes || []) {
    const r = (s.length >= 4 ? s[3] : s[2]) * 0.72;
    const z0 = (s.length >= 4 ? s[2] : 400);
    pushAABB(smVerts, s[0]-r, s[1]-r, z0, s[0]+r, s[1]+r, z0+340, [0.72, 0.77, 0.82]);
  }
  if (smVerts.length) {
    gl.depthMask(false);
    gl.bindBuffer(gl.ARRAY_BUFFER, dynBuf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(smVerts), gl.DYNAMIC_DRAW);
    drawBuf(dynBuf, smVerts.length / 9, gl.TRIANGLES, 0.42, true);
    gl.depthMask(true);
  }

  // 5) 3D Bullet Tracers
  if (tracers.length) {
    const trv = [];
    for (const tr of tracers) {
      const col = tr.by === "op" ? (tr.hs ? [1.0, 0.85, 0.2] : [0.36, 0.94, 0.98]) : [1.0, 0.25, 0.38];
      const z1 = tr.z1 !== undefined ? tr.z1 : 500;
      const z2 = tr.z2 !== undefined ? tr.z2 : 500;
      trv.push(tr.x1, -tr.y1, z1, 0,0,1, col[0],col[1],col[2]);
      trv.push(tr.x2, -tr.y2, z2, 0,0,1, col[0],col[1],col[2]);
    }
    gl.bindBuffer(gl.ARRAY_BUFFER, dynBuf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(trv), gl.DYNAMIC_DRAW);
    drawBuf(dynBuf, trv.length / 9, gl.LINES, 0.92, true);
  }

  // 6) Projected 3D X-Ray Floating Name + HP Tags (CS2 GOTV style!)
  const tagBox = document.getElementById("xray-tags");
  tagBox.innerHTML = "";
  if (xrayOn) {
    const cw = canvas.clientWidth, ch = canvas.clientHeight;
    const tagList = [];
    if (f.op.alive && !(camMode === "fp" && selectedId === "op")) {
      tagList.push({ x: f.op.x, y: -f.op.y, z: f.op.z + 205, lbl: `OP ${Math.round(f.op.hp)}`, col: "#5ce1e6" });
    }
    for (const b of f.bots) {
      if (!b.alive || (camMode === "fp" && selectedId === b.id)) continue;
      tagList.push({ x: b.x, y: -b.y, z: b.z + 205, lbl: `${b.king ? "KING" : b.id} ${Math.round(b.hp)}`, col: b.king ? "#f5c542" : "#ff4769" });
    }
    for (const tg of tagList) {
      const cx = vp[0]*tg.x + vp[4]*tg.y + vp[8]*tg.z + vp[12];
      const cy = vp[1]*tg.x + vp[5]*tg.y + vp[9]*tg.z + vp[13];
      const cz = vp[2]*tg.x + vp[6]*tg.y + vp[10]*tg.z + vp[14];
      const cw4 = vp[3]*tg.x + vp[7]*tg.y + vp[11]*tg.z + vp[15];
      if (cw4 <= 10.0) continue;
      const ndx = cx / cw4, ndy = cy / cw4, ndz = cz / cw4;
      if (ndx < -1.0 || ndx > 1.0 || ndy < -1.0 || ndy > 1.0 || ndz < -1.0 || ndz > 1.0) continue;
      const px = (ndx * 0.5 + 0.5) * cw, py = (0.5 - ndy * 0.5) * ch;
      if (px < 230 && py < 230) continue; // keep PiP mini-radar uncluttered
      const el = document.createElement("div");
      el.className = "xtag";
      el.style.left = px.toFixed(1) + "px";
      el.style.top = py.toFixed(1) + "px";
      el.style.color = tg.col;
      el.style.borderColor = tg.col;
      el.textContent = tg.lbl;
      tagBox.appendChild(el);
    }
  }
}

// =========================================================================
// 6. HUD, Scoreboard, Round Selector & Event Markers
// =========================================================================
function buildRoundBar() {
  const bar = document.getElementById("rounds-bar"); bar.innerHTML = "";
  DEMO.rounds.forEach((r, i) => {
    const b = document.createElement("button");
    const cls = r.meta.winner === "player" ? "win-op" : (r.meta.winner === "draw" ? "win-draw" : "win-def");
    b.className = "r-btn " + cls + (i === roundIdx ? " active" : "");
    b.textContent = "R" + r.meta.round;
    b.title = `Round ${r.meta.round}: ${r.meta.winner} (${r.meta.reason}, ${r.meta.elapsed_s}s)`;
    b.onclick = () => loadRound(i);
    bar.appendChild(b);
  });
}

function buildTimelineMarkers() {
  const box = document.getElementById("ev-markers"); box.innerHTML = "";
  const dur = Math.max(0.1, curDuration());
  for (const ev of curRound().events || []) {
    let col = null;
    if (ev.type === "enemy_killed") col = "#5ce1e6";
    else if (ev.type === "commander_down" || ev.type === "extraction_started") col = "#f5c542";
    else if (ev.type === "door_hack_started" || ev.type === "system_promotion_triggered") col = "#3b82f6";
    if (!col) continue;
    const m = document.createElement("div");
    m.className = "ev-tick";
    m.style.left = (100 * Math.min(1, ev.t / dur)).toFixed(2) + "%";
    m.style.background = col;
    box.appendChild(m);
  }
}

function loadRound(idx) {
  roundIdx = Math.max(0, Math.min(DEMO.rounds.length - 1, idx));
  curTime = 0.0;
  const r = curRound();
  document.getElementById("scrubber").max = curDuration();
  document.getElementById("score-pill").textContent = `ATT ${r.meta.score_att} : ${r.meta.score_def} DEF` + (r.meta.draws ? ` (${r.meta.draws}D)` : "");
  const logs = [...(r.logs_def || []).map(l => "[DEF] " + l), ...(r.logs_att || []).map(l => "[ATT] " + l)];
  document.getElementById("sb-logs").textContent = logs.length ? logs.join("\n") : "(no cmd.log entries)";
  buildRoundBar();
  buildTimelineMarkers();
}

function selectEntity(id) { selectedId = id; }
function setCamMode(mode) {
  camMode = mode;
  document.querySelectorAll(".cam-btn[data-cam]").forEach(b => b.classList.toggle("active", b.dataset.cam === mode));
  document.getElementById("topdown-wrap").classList.toggle("visible", mode === "top");
  document.getElementById("pip-radar").classList.toggle("hidden", mode === "top");
  document.getElementById("crosshair").classList.toggle("visible", mode === "fp");
  document.getElementById("gun-sil").classList.toggle("visible", mode === "fp");
  document.getElementById("xray-tags").style.display = mode === "top" ? "none" : "block";
}

function updateHUD(f) {
  const ent = getSelectedEntity(f);
  document.getElementById("time-lbl").textContent = `${curTime.toFixed(1)}s / ${curDuration().toFixed(1)}s`;
  document.getElementById("scrubber").value = curTime;
  document.getElementById("sb-timer").textContent = (f.phase === "extraction" ? "EXT " : "") + f.rt.toFixed(1) + "s";
  document.getElementById("sb-rate").textContent = f.rate.toFixed(0) + " DPS";
  document.getElementById("sb-debt-val").textContent = `${f.debt.toFixed(0)} / 85`;
  document.getElementById("sb-debt-bar").style.width = `${Math.min(100, 100 * f.debt / 85)}%`;

  // POV HUD bar
  document.getElementById("hud-name").textContent = ent.name;
  document.getElementById("hud-name").style.color = ent.isOp ? "var(--cyan)" : (ent.isKing ? "var(--gold)" : "var(--red)");
  document.getElementById("hud-hp").textContent = `${Math.max(0, ent.hp).toFixed(0)}/${ent.max_hp} HP`;
  document.getElementById("hud-arm").textContent = `ARM ${ent.arm || 0}`;
  document.getElementById("hud-weap").textContent = (ent.w || "").toUpperCase() + (ent.ammo !== undefined ? ` ${ent.ammo}/${ent.res}` : "") + (ent.ads ? " [ADS]" : "") + (ent.crouch ? " [CR]" : "");
  document.getElementById("hud-debt").textContent = ent.isOp ? `DEBT ${f.debt.toFixed(0)}` : (ent.act || "");

  // Flashbang whiteout & muzzle flash in 1st Person
  document.getElementById("flash-ov").style.opacity = (camMode === "fp" && ent.blind > 0.1) ? Math.min(0.92, ent.blind * 0.45) : 0;
  document.getElementById("muzzle-flash").setAttribute("opacity", (camMode === "fp" && ent.shoot) ? "0.9" : "0");

  // Killfeed (recent events in [t - 5s, t])
  const kf = document.getElementById("killfeed"); kf.innerHTML = "";
  const recentEvs = (curRound().events || []).filter(e => e.t <= curTime + 0.05 && e.t >= curTime - 5.5 && (e.type === "enemy_killed" || e.type === "commander_down" || e.type === "door_hack_started" || e.type === "tactical_door_breached")).slice(-4);
  for (const e of recentEvs) {
    const div = document.createElement("div"); div.className = "kf-item";
    if (e.type === "enemy_killed") div.innerHTML = `<span style="color:var(--cyan)">OPERATIVE</span> killed <span style="color:var(--red)">${e.bot_id}</span> (${e.zone_id})`;
    else if (e.type === "commander_down") div.innerHTML = `<span style="color:var(--gold)">KING DOWN!</span> Exit: ${e.active_exit_id}`;
    else if (e.type === "door_hack_started") div.innerHTML = `<span style="color:#60a5fa">TERMINAL ${e.door_id}</span> hacking...`;
    else if (e.type === "tactical_door_breached") div.innerHTML = `<span style="color:var(--amber)">BREACHED</span> ${e.door_id}`;
    kf.appendChild(div);
  }

  // Entity list (0..6)
  const aliveDef = f.bots.filter(b => b.alive).length;
  document.getElementById("sb-alive").textContent = `${aliveDef}/6 DEF`;
  const list = document.getElementById("ent-list"); list.innerHTML = "";
  const allEnts = [
    { id: "op", key: "0", label: "OPERATIVE", col: "var(--cyan)", hp: f.op.hp, max_hp: f.op.max_hp, w: f.op.w, alive: f.op.alive, sub: f.op.z >= 600 ? "2F" : "1F" },
    ...f.bots.map((b, i) => ({ id: b.id, key: String(i+1), label: b.king ? "KING" : b.id, col: b.king ? "var(--gold)" : "var(--red)", hp: b.hp, max_hp: b.max_hp, w: b.w, alive: b.alive, sub: (b.z >= 600 ? "2F " : "") + (b.act || "") })),
  ];
  for (const e of allEnts) {
    const card = document.createElement("div");
    card.className = "ent-card" + (selectedId === e.id ? " selected" : "") + (e.alive ? "" : " dead");
    card.innerHTML = `<div class="ent-top"><span><span class="mono" style="color:var(--muted)">[${e.key}]</span> <strong style="color:${e.col}">${e.label}</strong> <span class="mono" style="color:var(--muted)">${e.w}</span></span><span class="mono">${e.alive ? Math.round(e.hp)+' HP' : 'DEAD'}</span></div><div class="hp-bar"><div class="hp-fill" style="background:${e.col};width:${e.alive ? Math.max(0, 100*e.hp/e.max_hp) : 0}%"></div></div>`;
    card.onclick = () => selectEntity(e.id);
    list.appendChild(card);
  }
}

// =========================================================================
// 7. Interactive Controls (Mouse Orbit/FreeCam + Keyboard Hotkeys)
// =========================================================================
document.querySelectorAll(".cam-btn[data-cam]").forEach(b => b.onclick = () => setCamMode(b.dataset.cam));
document.getElementById("btn-xray").onclick = () => {
  xrayOn = !xrayOn;
  document.getElementById("btn-xray").classList.toggle("xray-on", xrayOn);
};
document.getElementById("btn-play").onclick = () => {
  playing = !playing;
  document.getElementById("btn-play").textContent = playing ? "Pause" : "Play";
};
document.getElementById("btn-back5").onclick = () => { curTime = Math.max(0, curTime - 5); };
document.getElementById("btn-fwd5").onclick = () => { curTime = Math.min(curDuration(), curTime + 5); };
document.getElementById("btn-step-b").onclick = () => { playing = false; document.getElementById("btn-play").textContent = "Play"; curTime = Math.max(0, curTime - 0.1); };
document.getElementById("btn-step-f").onclick = () => { playing = false; document.getElementById("btn-play").textContent = "Play"; curTime = Math.min(curDuration(), curTime + 0.1); };
document.getElementById("scrubber").oninput = e => { curTime = parseFloat(e.target.value); };
document.querySelectorAll("#spd-group [data-spd]").forEach(b => {
  b.onclick = () => {
    speed = parseFloat(b.dataset.spd);
    document.querySelectorAll("#spd-group [data-spd]").forEach(x => x.classList.toggle("spd-active", x === b));
  };
});

canvas.onmousedown = e => { dragging = true; lastMX = e.clientX; lastMY = e.clientY; };
window.onmouseup = () => { dragging = false; };
window.onmousemove = e => {
  if (!dragging) return;
  const dx = e.clientX - lastMX, dy = e.clientY - lastMY;
  lastMX = e.clientX; lastMY = e.clientY;
  if (camMode === "tp") {
    tpYawOff = (tpYawOff + dx * 0.45) % 360;
    tpPitch = Math.max(-10, Math.min(78, tpPitch + dy * 0.35));
  } else if (camMode === "free") {
    freeYaw = (freeYaw + dx * 0.32) % 360;
    freePitch = Math.max(-85, Math.min(85, freePitch - dy * 0.32));
  }
};
canvas.onwheel = e => {
  if (camMode === "tp") { tpDist = Math.max(110, Math.min(1100, tpDist + e.deltaY * 0.4)); e.preventDefault(); }
};
const CAM_ORDER = ["fp", "tp", "free", "top"];
const SPDS = [0.1, 0.25, 0.5, 1, 2, 4, 8];
function setSpeedVal(val) {
  speed = val;
  document.querySelectorAll("#spd-group [data-spd]").forEach(x => x.classList.toggle("spd-active", parseFloat(x.dataset.spd) === val));
}
function cycleEntity(dir) {
  const f = sampleFrame();
  const ids = ["op", ...f.bots.map(b => b.id)];
  const cur = Math.max(0, ids.indexOf(selectedId));
  for (let step = 1; step <= ids.length; step++) {
    const nxt = ids[(cur + dir * step + ids.length) % ids.length];
    if (nxt === "op" ? f.op.alive : (f.bots.find(b => b.id === nxt)?.alive)) { selectEntity(nxt); return; }
  }
  selectEntity(ids[(cur + dir + ids.length) % ids.length]);
}
window.onkeydown = e => {
  keys[e.code] = true;
  if (e.code === "Space") { e.preventDefault(); document.getElementById("btn-play").click(); }
  else if (e.code === "F1") { e.preventDefault(); setCamMode("fp"); }
  else if (e.code === "F2") { e.preventDefault(); setCamMode("tp"); }
  else if (e.code === "F3") { e.preventDefault(); setCamMode("free"); }
  else if (e.code === "F4") { e.preventDefault(); setCamMode("top"); }
  else if (e.key.toLowerCase() === "c") setCamMode(CAM_ORDER[(CAM_ORDER.indexOf(camMode) + 1) % CAM_ORDER.length]);
  else if (e.code === "Tab") { e.preventDefault(); cycleEntity(e.shiftKey ? -1 : 1); }
  else if (e.key === "[") cycleEntity(-1);
  else if (e.key === "]") cycleEntity(1);
  else if (e.key.toLowerCase() === "x") document.getElementById("btn-xray").click();
  else if (e.code === "Digit0") selectEntity("op");
  else if (e.code >= "Digit1" && e.code <= "Digit6") selectEntity("bot_" + (parseInt(e.code.slice(5), 10) - 1));
  else if (e.code === "ArrowLeft") document.getElementById("btn-back5").click();
  else if (e.code === "ArrowRight") document.getElementById("btn-fwd5").click();
  else if (e.key === ",") document.getElementById("btn-step-b").click();
  else if (e.key === ".") document.getElementById("btn-step-f").click();
  else if (e.key === "-" || e.key === "_") { const i = Math.max(0, SPDS.indexOf(speed) - 1); setSpeedVal(SPDS[i]); }
  else if (e.key === "=" || e.key === "+") { const i = Math.min(SPDS.length - 1, SPDS.indexOf(speed) + 1); setSpeedVal(SPDS[i]); }
};
window.onkeyup = e => { keys[e.code] = false; };
function fitAppHeight() {
  if (window.top === window && window.innerHeight > 780) {
    document.querySelector(".app").style.height = window.innerHeight + "px";
  }
}
fitAppHeight();
window.addEventListener("resize", fitAppHeight);

// Boot
document.getElementById("match-title").textContent = DEMO.title;
initWebGL();
initStaticSVG("pip");
initStaticSVG("td");
setCamMode(DEMO.initial_cam || "tp");
loadRound(0);

let lastTs = performance.now();
function loop(ts) {
  const realDt = Math.min(0.1, (ts - lastTs) / 1000);
  lastTs = ts;

  // FreeCam WASD+QE movement (works even when paused!)
  if (camMode === "free") {
    const moveSpd = (keys.ShiftLeft || keys.ShiftRight ? 2600 : 1200) * realDt;
    const yr = freeYaw * Math.PI / 180, pr = freePitch * Math.PI / 180;
    const fx = Math.cos(yr)*Math.cos(pr), fy = -Math.sin(yr)*Math.cos(pr), fz = Math.sin(pr);
    const rx = -Math.sin(yr), ry = -Math.cos(yr);
    if (keys.KeyW) { freePos[0]+=fx*moveSpd; freePos[1]+=fy*moveSpd; freePos[2]+=fz*moveSpd; }
    if (keys.KeyS) { freePos[0]-=fx*moveSpd; freePos[1]-=fy*moveSpd; freePos[2]-=fz*moveSpd; }
    if (keys.KeyD) { freePos[0]+=rx*moveSpd; freePos[1]+=ry*moveSpd; }
    if (keys.KeyA) { freePos[0]-=rx*moveSpd; freePos[1]-=ry*moveSpd; }
    if (keys.KeyE) freePos[2]+=moveSpd;
    if (keys.KeyQ) freePos[2]-=moveSpd;
  }

  if (playing) {
    curTime += realDt * speed;
    const dur = curDuration();
    if (curTime > dur) {
      if (roundIdx + 1 < DEMO.rounds.length) loadRound(roundIdx + 1);
      else curTime = 0.0;
    }
  }

  const s = sampleState(curTime);
  if (s) {
    render3D(s.f, s.tracers);
    if (camMode === "top") renderSVG("td", s.f, s.tracers);
    else renderSVG("pip", s.f, s.tracers);
    updateHUD(s.f);
  }
  requestAnimationFrame(loop);
}
requestAnimationFrame(loop);
</script>
</body>
</html>
"""


def _build_geom_payload(geom: MapGeometry) -> dict[str, Any]:
    return {
        "aabbs": [[round(v, 1) for v in b] for b in geom.col_raw["aabbs"]],
        "obbs": geom.col_raw["obbs"],
        "doorways": geom.col_raw["doorways"],
    }


def build_match_replay_html(
    geom: MapGeometry,
    round_reports: list[dict[str, Any]],
    title: str = "Slophammer AI vs AI Match Replay",
    initial_cam: str = "tp",
    arena_dir: Path | str | None = None,
) -> str:
    """Render one or more rounds into a self-contained CS2 GOTV-style 3D+2D HTML string."""
    adir = resolve_arena_dir(arena_dir) if arena_dir is not None else geom.arena_dir
    base_svg = (adir / "quarter_map_base.svg").read_text(encoding="utf-8-sig")
    rounds_payload = []
    for rep in round_reports:
        r = rep.get("replay")
        if not r:
            raise ValueError("Report was generated with record_replay=False")
        rounds_payload.append(r)

    demo_payload = {
        "title": title,
        "initial_cam": initial_cam,
        "rounds": rounds_payload,
        "static": {
            "terminals": [{"id": t["id"], "x": t["x"], "y": t["y"], "z": t["z"]} for t in geom.terminals],
            "exits": [{"id": e["id"], "x": e["x"], "y": e["y"], "z": e["z"]} for e in geom.extraction_zones],
            "doors": [{"id": d["id"], "x": d["x"], "y": d["y"], "z": d["z"]} for d in geom.doors],
        },
    }
    return (
        HTML_TEMPLATE.replace("__BASE_SVG__", base_svg)
        .replace("__DEMO_JSON__", json.dumps(demo_payload, separators=(",", ":")))
        .replace("__GEOM_JSON__", json.dumps(_build_geom_payload(geom), separators=(",", ":")))
    )


def export_match_replay_html(
    geom: MapGeometry,
    round_reports: list[dict[str, Any]],
    out_html: Path,
    title: str = "Slophammer AI vs AI Match Replay",
    initial_cam: str = "tp",
    arena_dir: Path | str | None = None,
) -> Path:
    """Export one or more rounds (e.g. a full 7-round match) into a CS2 GOTV-style 3D+2D HTML demo."""
    html = build_match_replay_html(geom, round_reports, title=title, initial_cam=initial_cam, arena_dir=arena_dir)
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(html, encoding="utf-8")
    return out_html


def export_replay_html(
    geom: MapGeometry,
    report: dict[str, Any],
    out_html: Path,
    title: str = "Slophammer AI vs AI Replay",
    arena_dir: Path | str | None = None,
) -> Path:
    """Backwards-compatible single-round export helper."""
    return export_match_replay_html(geom, [report], out_html, title=title, arena_dir=arena_dir)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a full multi-round 3D match and export CS2 GOTV-style 3D+2D HTML demo")
    parser.add_argument("--defender", default="Web/playbooks/apex-gen2.lua")
    parser.add_argument("--attacker", default="Scripts/ArenaSim/playbooks_attacker/op_tactical.lua")
    parser.add_argument("--hp", type=float, default=220.0)
    parser.add_argument("--rounds", type=int, default=7)
    parser.add_argument("--seed", type=int, default=10000)
    parser.add_argument("--cam", choices=("fp", "tp", "free", "top"), default="tp")
    parser.add_argument("--out", default="Scripts/ArenaSim/cache/full_match_gotv.html")
    parser.add_argument("--slopreplay", default="", help="Optional path to also write native UE5 .slopreplay archive")
    args = parser.parse_args()

    geom = MapGeometry()
    nav = NavGraph(geom)
    sim = UrbanEscapeSim(geom, nav, operative_max_hp=args.hp, seed=args.seed, record_replay=True)
    match = sim.run_match(
        Path(args.defender).read_text(encoding="utf-8-sig"),
        Path(args.attacker).read_text(encoding="utf-8-sig"),
        num_rounds=args.rounds,
        base_seed=args.seed,
    )
    title = f"{Path(args.attacker).stem} ({int(args.hp)} HP) vs {Path(args.defender).stem} ({args.rounds}R)"
    out = export_match_replay_html(geom, match["rounds"], Path(args.out), title=title, initial_cam=args.cam)
    tot_frames = sum(len(r["replay"]["frames"]) for r in match["rounds"])
    print(f"Exported {args.rounds}-round GOTV 3D replay ({tot_frames} frames) -> {out}")
    if args.slopreplay:
        from .slopreplay_export import export_slopreplay
        sp = export_slopreplay(match["rounds"], Path(args.slopreplay), agent_callsign=title)
        print(f"Exported native UE5 .slopreplay ({sp.stat().st_size // 1024} KB) -> {sp}")
    print(f"Match score: ATT {match['attacker_score']} : {match['defender_score']} DEF (draws={match['draws']})")


if __name__ == "__main__":
    main()

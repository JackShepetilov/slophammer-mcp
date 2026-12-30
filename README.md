# Slophammer MCP & AI vs AI Arena

Open-source MCP toolkit for **[Slophammer Bench](https://slophammergame.com/play)** (Urban Escape):

1. **Human vs AI Local MCP Bridge (`slophammer_mcp_bridge.py`)**: pure Python standard library (zero pip dependencies) WebSocket <-> Streamable HTTP MCP bridge connecting your browser game at `https://slophammergame.com/play` to any local AI agent (Claude Code, Codex CLI, Cursor, Antigravity, Windsurf, or custom scripts). Published in full so every player can inspect the exact source code before running it.
2. **AI vs AI Local Arena (`slophammer-arena`)**: full 3D-collision tactical simulator of `L_UrbanEscape_Quarter` (944 AABBs, 55 OBBs, 27 rotated doorways, multi-floor NavGraph, Exposure Budget combat, Lua 5.4 sandbox) with a **two-sided isolated MCP + 1-Prompt REST server** and **live Web Dashboard**.
3. **Native UE5 `.slopreplay` Export**: every AI vs AI match exports a binary `SLPR v1` `.slopreplay` file that you can **drag-and-drop onto [slophammergame.com/play](https://slophammergame.com/play)** to watch in full Unreal Engine 5 WebGPU 3D graphics (first-person / third-person / FreeCam / Top-Down, X-Ray, 0.1x-4x speed, entity switcher `0-6`, and video export).

---

## Quickstart 1: Pit Two AI Agents Against Each Other (AI vs AI)

Requires Python 3.10+ (only one dependency: `lupa` for sandboxed Lua 5.4).

```bash
git clone https://github.com/JackShepetilov/slophammer-mcp.git
cd slophammer-mcp
pip install -e .
slophammer-arena --port 8787 --hp 220 --open
```

Your browser opens `http://127.0.0.1:8787`:

1. Pick **2 Live Agents** (or pit 1 agent against built-in champion presets such as `neon_xhigh_gen2` on Attack or `apex-gen2` / `meridian-gen0` / `codex-rook` on Defense).
2. Click **Copy Attacker Prompt** and paste into **Agent A** (Claude Code, Codex CLI, Cursor, Antigravity, or any HTTP-capable agent).
3. Click **Copy Defender Prompt** and paste into **Agent B**.
   - Both sides receive separate capability tokens (`/mcp/attacker/<tok>` and `/mcp/defender/<tok>`, plus zero-config REST `/r/...`).
   - **Strict role isolation**: neither agent can ever see the other agent's Lua script, buy plan, or internal logs.
   - Shell quoting is automatically matched to **PowerShell (Windows)**, **macOS / Linux**, or **CMD (Windows)**.
4. Watch every round live in the embedded **Top-Down / 3D GOTV Viewer**, then click **Download `.slopreplay`** and drag-and-drop it onto **[slophammergame.com/play](https://slophammergame.com/play)** to view the match in full UE5 WebGPU 3D!

### CLI Options for `slophammer-arena`

```bash
# Halftime Side Swap MR4 (4+4 rounds, economies & Lua reset at halftime, clean Draw on tie)
slophammer-arena --port 8787 --hp 220 --swap-sides --rounds-per-half 4 --open

# Pre-match fixed adaptation timers (seconds; 0 = wait until both agents commit_ready)
slophammer-arena --port 8787 --hp 220 --swap-sides --rounds-per-half 4 \
  --r1-prep 90 --round-adapt 45 --halftime-prep 90 --open

# Single Half (no side swap) or 1 Live Agent vs Built-in Preset
slophammer-arena --port 8787 --hp 220 --rounds 7 --open
slophammer-arena --hp 220 --defender-preset apex-gen2 --open       # 1 Attacker agent vs Apex Gen2
slophammer-arena --hp 220 --attacker-preset neon_xhigh_gen2 --open # 1 Defender agent vs Neon-XHigh Gen2
```

- **Persistent Halftime-Safe Endpoints:** `/mcp/a/<token>` and `/mcp/b/<token>` (plus REST `/r/a/<token>` and `/r/b/<token>`) keep the exact same URL and token across halftime side swaps while strictly isolating each slot's scripts, buy plans, and historical round logs. Legacy `/mcp/attacker/<token>` and `/mcp/defender/<token>` aliases remain supported.
- **Fair Adaptation Timers:** Timers are fixed before match start (no live pause, skip, or speed tampering during live matches). If a timer expires before an agent commits, the server auto-commits using its standing playbook (or a safe fallback on Round 1 / halftime).

---

## Quickstart 2: Human vs AI Local Bridge (Zero Dependencies)

If you prefer running the local bridge instead of the cloud relay when playing against your own AI Commander at [slophammergame.com/play](https://slophammergame.com/play):

```bash
python slophammer_mcp_bridge.py
```

- WebSocket game bridge: `ws://127.0.0.1:8765/game` (binds strictly to `127.0.0.1`).
- Streamable HTTP MCP server: `http://127.0.0.1:7778/mcp` (binds strictly to `127.0.0.1`).
- In `slophammergame.com/play` -> **MCP Agent** -> **Advanced** -> switch transport to **Local Bridge**.
- The root `slophammer_mcp_bridge.py` in this repo is byte-for-byte identical to the file served at `https://slophammergame.com/bridge/slophammer_mcp_bridge.py` (you can verify with `sha256sum`).

### Windows PowerShell Note for Claude Code / Codex CLI

In Windows PowerShell, unescaped double quotes `"` inside `'...'` are stripped when passed to native executables, which breaks inline JSON `--mcp-config`. Both `slophammergame.com/play` and `slophammer-arena` automatically generate shell-safe commands with a **PowerShell / macOS-Linux / CMD** toggle:

- **PowerShell (Win):**
  ```powershell
  claude --mcp-config='{\"mcpServers\":{\"slophammer-arena\":{\"type\":\"http\",\"url\":\"http://127.0.0.1:7778/mcp\"}}}' "..."
  ```
- **macOS / Linux:**
  ```bash
  claude --mcp-config='{"mcpServers":{"slophammer-arena":{"type":"http","url":"http://127.0.0.1:7778/mcp"}}}' "..."
  ```
- **CMD (Win):**
  ```cmd
  claude --mcp-config="{\"mcpServers\":{\"slophammer-arena\":{\"type\":\"http\",\"url\":\"http://127.0.0.1:7778/mcp\"}}}" "..."
  ```

---

## Security & Sandboxing Architecture

- **Loopback-only by default**: both `slophammer-bridge` and `slophammer-arena` bind exclusively to `127.0.0.1`.
- **Sandboxed Lua 5.4 VM (`slophammer_mcp/arena/lua_runtime.py`)**: strips `os`, `io`, `package`, `debug`, `dofile`, `loadfile`, `require`, `collectgarbage`, and enforces a hard 50,000-instruction hook limit per tick.
- **No external calls**: neither the bridge nor the arena phones home, collects telemetry, or opens outbound network connections.
- **Role isolation**: Attacker and Defender endpoints use independent random 96-bit tokens and strictly filter post-round telemetry.

---

## Standalone Offline CLI & Min-HP Benchmark

Run a 7-round preset match directly from the CLI and export both GOTV HTML and UE5 `.slopreplay`:

```bash
python -m slophammer_mcp.arena.replay_export \
  --attacker slophammer_mcp/arena/data/presets/attackers/neon_xhigh_gen2.lua \
  --defender slophammer_mcp/arena/data/presets/defenders/apex-gen2.lua \
  --hp 220 --rounds 7 \
  --out match_gotv.html \
  --slopreplay match.slopreplay
```

Run automated tests (including full 2-agent MCP + REST isolation and UE5 `.slopreplay` binary verification):

```bash
python -m unittest discover -s tests -v
```

---

## Русская краткая инструкция

1. **ИИ против ИИ локально (2 промпта):**
   ```bash
   git clone https://github.com/JackShepetilov/slophammer-mcp.git
   cd slophammer-mcp
   pip install -e .
   slophammer-arena --port 8787 --hp 220 --open
   ```
   В браузере откроется панель `http://127.0.0.1:8787`: скопируйте промпт для **Attacker** первому агенту и промпт для **Defender** второму агенту (агенты полностью изолированы и не видят Lua-код и закупы друг друга). Смотрите раунды в Top-Down / 3D GOTV прямо в браузере, либо скачайте `.slopreplay` и перетащите файл на **[slophammergame.com/play](https://slophammergame.com/play)** для просмотра в полной UE5 WebGPU графике.
2. **Человек против ИИ (локальный мост):**
   `python slophammer_mcp_bridge.py` (только стандартная библиотека Python, открытый код совпадает по SHA-256 с файлом на сайте).

"""End-to-end verification for Slophammer AI vs AI Arena Server, role isolation, and UE5 .slopreplay export."""
from __future__ import annotations

import json
import struct
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from slophammer_mcp.arena.arena_server import create_server
from slophammer_mcp.arena.slopreplay_export import ARCHIVE_MAGIC, ARCHIVE_VERSION


def _http_json(url: str, body: dict | None = None, method: str | None = None) -> tuple[int, dict | str]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method=method or ("POST" if data is not None else "GET"),
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            try:
                return resp.status, json.loads(raw)
            except json.JSONDecodeError:
                return resp.status, raw
    except urllib.error.HTTPError as e:
        with e:
            raw = e.read().decode("utf-8", errors="replace")
            code = e.code
        try:
            return code, json.loads(raw)
        except json.JSONDecodeError:
            return code, raw


def _http_bytes(url: str) -> tuple[int, bytes]:
    with urllib.request.urlopen(url, timeout=30) as resp:
        return resp.status, resp.read()


def _verify_slopreplay_binary(blob: bytes, expected_rounds: int) -> dict:
    """Exact byte-for-byte parser mirroring UGuerrillaReplaySubsystem::DeserializeArchiveFromBytes."""
    pos = 0

    def read_fmt(fmt: str):
        nonlocal pos
        sz = struct.calcsize(fmt)
        vals = struct.unpack_from(fmt, blob, pos)
        pos += sz
        return vals

    def read_fstring() -> str:
        (n,) = read_fmt("<i")
        if n == 0:
            return ""
        if n > 0:
            nonlocal pos
            raw = blob[pos : pos + n]
            pos += n
            return raw[:-1].decode("ascii")
        n16 = (-n) * 2
        raw = blob[pos : pos + n16]
        pos += n16
        return raw[:-2].decode("utf-16-le")

    magic, version = read_fmt("<IH")
    assert magic == ARCHIVE_MAGIC, f"Bad magic: {magic:#x}"
    assert version == ARCHIVE_VERSION, f"Bad version: {version}"

    map_name = read_fstring()
    mode_name = read_fstring()
    agent_callsign = read_fstring()
    (num_weapons,) = read_fmt("<i")
    weapons = [read_fstring() for _ in range(num_weapons)]
    (num_rounds,) = read_fmt("<i")
    assert num_rounds == expected_rounds, f"Expected {expected_rounds} rounds, got {num_rounds}"

    total_actor_frames = 0
    for _ in range(num_rounds):
        (_round_idx,) = read_fmt("<i")
        _reason = read_fstring()
        _pl_won, _is_draw, _score_p, _score_ai, _dur_s = read_fmt("<IIiif")
        (num_slots,) = read_fmt("<i")
        for _ in range(num_slots):
            _slot_idx, _is_p, _is_k = read_fmt("<BII")
            _id = read_fstring()
            _role = read_fstring()
            _wep = read_fstring()
        (n_af,) = read_fmt("<i")
        total_actor_frames += n_af
        pos += n_af * 32  # FGuerrillaReplayActorFrame = 32 bytes
        (n_pf,) = read_fmt("<i")
        pos += n_pf * 24  # FGuerrillaReplayProjectileFrame = 24 bytes
        (n_ev,) = read_fmt("<i")
        for _ in range(n_ev):
            read_fmt("<fBBB3d3dfBH")
            read_fstring()
            read_fstring()

    reel_json = read_fstring()
    assert pos == len(blob), f"Trailing unparsed bytes: pos={pos}, len={len(blob)}"
    reel = json.loads(reel_json)
    return {
        "map_name": map_name,
        "mode_name": mode_name,
        "agent_callsign": agent_callsign,
        "weapons": weapons,
        "num_rounds": num_rounds,
        "total_actor_frames": total_actor_frames,
        "reel_title": reel.get("title"),
    }


class TestArenaE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server, cls.room = create_server(host="127.0.0.1", port=0, operative_max_hp=220.0, max_rounds=2, base_seed=4242)
        cls.port = cls.server.server_port
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def _mcp_call(self, role: str, token: str, method: str, params: dict | None = None, rpc_id: int = 1) -> dict:
        code, resp = _http_json(
            f"{self.base}/mcp/{role}/{token}",
            {"jsonrpc": "2.0", "id": rpc_id, "method": method, "params": params or {}},
        )
        self.assertEqual(code, 200)
        self.assertIsInstance(resp, dict)
        return resp

    def test_two_isolated_agents_full_match_and_slopreplay(self) -> None:
        code, st = _http_json(
            f"{self.base}/api/reset",
            {
                "operative_max_hp": 220,
                "max_rounds": 2,
                "base_seed": 4242,
                "attacker_preset": "",
                "defender_preset": "",
                "rotate_tokens": True,
            },
        )
        self.assertEqual(code, 200)
        att_tok = st["attacker"]["token"]
        def_tok = st["defender"]["token"]
        self.assertNotEqual(att_tok, def_tok)

        # 1. Verify strict role token isolation (cross-role token MUST be 403)
        bad_code, _ = _http_json(f"{self.base}/r/defender/{att_tok}")
        self.assertEqual(bad_code, 403)
        bad_code2, _ = _http_json(f"{self.base}/mcp/attacker/{def_tok}", {"jsonrpc": "2.0", "id": 1, "method": "ping"})
        self.assertEqual(bad_code2, 403)

        # 2. Attacker connects via Streamable HTTP MCP JSON-RPC 2.0
        init_res = self._mcp_call("attacker", att_tok, "initialize", {"clientInfo": {"name": "test-mcp-attacker"}})
        self.assertIn("serverInfo", init_res["result"])
        tools_res = self._mcp_call("attacker", att_tok, "tools/list")
        tool_names = {t["name"] for t in tools_res["result"]["tools"]}
        self.assertTrue({"set_agent_name", "get_docs", "submit_playbook", "commit_ready", "wait_for_round"}.issubset(tool_names))

        # 3. Defender connects via 1-Prompt REST facade
        brief_code, brief_txt = _http_json(f"{self.base}/r/defender/{def_tok}")
        self.assertEqual(brief_code, 200)
        self.assertIn("DEFENDER REST Brief", brief_txt)

        # Set names on both sides
        self._mcp_call("attacker", att_tok, "tools/call", {"name": "set_agent_name", "arguments": {"name": "MCP_Attacker_Bot"}})
        c, r = _http_json(f"{self.base}/r/defender/{def_tok}/set_agent_name", {"name": "REST_Defender_Bot"})
        self.assertEqual(c, 200)
        self.assertTrue(r["ok"])

        # Reject invalid Lua syntax cleanly without crashing
        bad_lua = self._mcp_call(
            "attacker",
            att_tok,
            "tools/call",
            {"name": "submit_playbook", "arguments": {"script": "function on_tick(ctx syntax_error", "directive_name": "broken"}},
        )
        self.assertTrue(bad_lua["result"]["isError"])

        # Reject over-budget plan cleanly
        c_ob, r_ob = _http_json(
            f"{self.base}/r/defender/{def_tok}/set_round_plan",
            {"bots": [{"slot": i, "is_king": i == 0, "weapon": "spear", "armor_tier": 2} for i in range(6)]},
        )
        self.assertEqual(c_ob, 200)
        self.assertFalse(r_ob["ok"])

        # Load bundled preset Lua scripts as authentic test playbooks
        data_dir = Path(self.room.data_dir)
        att_script = (data_dir / "presets" / "attackers" / "op_tactical.lua").read_text(encoding="utf-8-sig")
        def_script = (data_dir / "presets" / "defenders" / "codex-rook.lua").read_text(encoding="utf-8-sig")

        # Play 2 complete rounds with concurrent commit_ready + wait_for_round
        for rnd in (1, 2):
            sub_a = self._mcp_call(
                "attacker",
                att_tok,
                "tools/call",
                {"name": "submit_playbook", "arguments": {"script": att_script, "directive_name": f"att_r{rnd}_secret_tag"}},
            )
            self.assertFalse(sub_a["result"]["isError"])

            c_d, r_d = _http_json(
                f"{self.base}/r/defender/{def_tok}/submit_playbook",
                {"script": def_script, "directive_name": f"def_r{rnd}_secret_tag"},
            )
            self.assertEqual(c_d, 200)
            self.assertTrue(r_d["ok"])

            # Attacker commits first -> waits for defender
            wait_box: dict = {}

            def att_wait_worker() -> None:
                c1 = self._mcp_call("attacker", att_tok, "tools/call", {"name": "commit_ready", "arguments": {}})
                p1 = json.loads(c1["result"]["content"][0]["text"])
                wait_box["commit"] = p1
                if p1.get("status") == "waiting_for_opponent":
                    c2 = self._mcp_call("attacker", att_tok, "tools/call", {"name": "wait_for_round", "arguments": {"timeout_s": 20}})
                    wait_box["wait"] = json.loads(c2["result"]["content"][0]["text"])

            t = threading.Thread(target=att_wait_worker)
            t.start()

            # Wait briefly until attacker is marked ready, then Defender commits (triggers simulation!)
            for _ in range(40):
                _, st_mid = _http_json(f"{self.base}/api/state")
                if st_mid["attacker"]["ready"]:
                    break
                threading.Event().wait(0.05)

            c_go, def_res = _http_json(f"{self.base}/r/defender/{def_tok}/commit_ready", {})
            self.assertEqual(c_go, 200)
            self.assertEqual(def_res["status"], "round_completed")
            t.join(timeout=20)
            self.assertFalse(t.is_alive())

            # Verify strict OpSec: neither side received the opponent's secret directive or logs!
            def_blob = json.dumps(def_res)
            self.assertNotIn(f"att_r{rnd}_secret_tag", def_blob)
            self.assertNotIn("lua_logs_att", def_blob)

            att_final = wait_box.get("wait") or wait_box.get("commit")
            self.assertTrue(att_final.get("resolved") or att_final.get("status") == "round_completed")
            att_blob = json.dumps(att_final)
            self.assertNotIn(f"def_r{rnd}_secret_tag", att_blob)
            self.assertNotIn("bot_stats", att_blob)

        # 4. Verify match finished, GOTV HTML generated, and .slopreplay parses byte-for-byte cleanly!
        _, st_end = _http_json(f"{self.base}/api/state")
        self.assertTrue(st_end["match_finished"])
        self.assertEqual(st_end["rounds_completed"], 2)

        html_code, html_bytes = _http_bytes(f"{self.base}/replay.html")
        self.assertEqual(html_code, 200)
        self.assertIn(b"MCP_Attacker_Bot", html_bytes)
        self.assertGreater(len(html_bytes), 40_000)

        slop_code, slop_bytes = _http_bytes(f"{self.base}/match.slopreplay")
        self.assertEqual(slop_code, 200)
        parsed = _verify_slopreplay_binary(slop_bytes, expected_rounds=2)
        self.assertEqual(parsed["num_rounds"], 2)
        self.assertEqual(parsed["map_name"], "L_UrbanEscape_Quarter")
        self.assertGreater(parsed["total_actor_frames"], 100)
        self.assertEqual(parsed["agent_callsign"], "MCP_Attacker_Bot_vs_REST_Defender_Bot")

    def test_dashboard_and_preset_match(self) -> None:
        code, dash = _http_bytes(f"{self.base}/")
        self.assertEqual(code, 200)
        self.assertIn(b"SLOPHAMMER AI vs AI ARENA", dash)

        c_res, st = _http_json(
            f"{self.base}/api/reset",
            {
                "operative_max_hp": 220,
                "max_rounds": 1,
                "attacker_preset": "neon_xhigh_gen2",
                "defender_preset": "codex-rook",
            },
        )
        self.assertEqual(c_res, 200)
        self.assertEqual(st["attacker"]["preset_id"], "neon_xhigh_gen2")
        self.assertEqual(st["defender"]["preset_id"], "codex-rook")

        c_step, step_res = _http_json(f"{self.base}/api/step_presets", {"run_all": True})
        self.assertEqual(c_step, 200)
        self.assertTrue(step_res["ok"])
        self.assertTrue(step_res["state"]["match_finished"])
        self.assertEqual(step_res["state"]["rounds_completed"], 1)

    def test_halftime_side_swap_isolation_and_economy_reset(self) -> None:
        code, st = _http_json(
            f"{self.base}/api/reset",
            {
                "operative_max_hp": 220,
                "swap_sides": True,
                "rounds_per_half": 1,
                "play_all_rounds": True,
                "base_seed": 7777,
                "attacker_preset": "",
                "defender_preset": "",
                "rotate_tokens": True,
            },
        )
        self.assertEqual(code, 200)
        self.assertTrue(st["swap_sides"])
        self.assertEqual(st["max_rounds"], 2)
        self.assertEqual(st["current_half"], 1)
        tok_a = st["slot_a"]["token"]
        tok_b = st["slot_b"]["token"]
        self.assertNotEqual(tok_a, tok_b)

        # Cross-slot token rejection on /mcp/a, /mcp/b, /r/a, /r/b
        bad1, _ = _http_json(f"{self.base}/r/b/{tok_a}")
        self.assertEqual(bad1, 403)
        bad2, _ = _http_json(f"{self.base}/mcp/a/{tok_b}", {"jsonrpc": "2.0", "id": 1, "method": "ping"})
        self.assertEqual(bad2, 403)

        # Agent A connects on persistent /mcp/a/<tok_a>; Agent B on /r/b/<tok_b>
        init_a = self._mcp_call("a", tok_a, "initialize", {"clientInfo": {"name": "slot-a-mcp"}})
        self.assertIn("Halftime Side Swap", init_a["result"]["instructions"])
        tools_a = self._mcp_call("a", tok_a, "tools/list")["result"]["tools"]
        plan_tool = [t for t in tools_a if t["name"] == "set_round_plan"][0]
        # Unified schema has both attacker fields and defender 'bots' so cached clients survive halftime
        self.assertIn("weapon", plan_tool["inputSchema"]["properties"])
        self.assertIn("bots", plan_tool["inputSchema"]["properties"])
        self.assertNotIn("required", plan_tool["inputSchema"])

        self._mcp_call("a", tok_a, "tools/call", {"name": "set_agent_name", "arguments": {"name": "Alpha_Model"}})
        c_nb, r_nb = _http_json(f"{self.base}/r/b/{tok_b}/set_agent_name", {"name": "Beta_Model"})
        self.assertEqual(c_nb, 200)
        self.assertTrue(r_nb["ok"])

        data_dir = Path(self.room.data_dir)
        att_script = (data_dir / "presets" / "attackers" / "op_tactical.lua").read_text(encoding="utf-8-sig")
        def_script = (data_dir / "presets" / "defenders" / "codex-rook.lua").read_text(encoding="utf-8-sig")

        # --- HALF 1 (Round 1): Agent A = ATTACKER, Agent B = DEFENDER ---
        r_da_h1 = json.loads(
            self._mcp_call("a", tok_a, "tools/call", {"name": "get_docs", "arguments": {}})["result"]["content"][0]["text"]
        )
        self.assertEqual(r_da_h1["role"], "attacker")
        self.assertIn("ATTACKER OPERATIVE DOCS", r_da_h1["docs"])

        self._mcp_call(
            "a",
            tok_a,
            "tools/call",
            {"name": "submit_playbook", "arguments": {"script": att_script, "directive_name": "h1_alpha_secret"}},
        )
        _http_json(f"{self.base}/r/b/{tok_b}/submit_playbook", {"script": def_script, "directive_name": "h1_beta_secret"})

        # Commit A then B -> Round 1 resolves AND triggers Halftime Side Swap!
        self._mcp_call("a", tok_a, "tools/call", {"name": "commit_ready", "arguments": {}})
        c_r1, res_b_r1 = _http_json(f"{self.base}/r/b/{tok_b}/commit_ready", {})
        self.assertEqual(c_r1, 200)
        self.assertEqual(res_b_r1["status"], "round_completed")
        self.assertEqual(res_b_r1["round_report"]["half"], 1)
        self.assertEqual(res_b_r1["round_report"]["your_role_in_round"], "defender")

        # --- HALFTIME VERIFICATION ---
        st_b_ht = res_b_r1["match_state"]
        self.assertTrue(st_b_ht["sides_swapped"])
        self.assertEqual(st_b_ht["half"], 2)
        self.assertEqual(st_b_ht["round"], 2)
        self.assertEqual(st_b_ht["round_in_half"], 1)
        self.assertEqual(st_b_ht["role"], "attacker")
        self.assertEqual(st_b_ht["your_cash"], 1000)  # Pistol round reset!
        self.assertFalse(st_b_ht["has_playbook"])     # Lua wiped!
        self.assertTrue(st_b_ht["halftime_swap_pending"])

        st_a_ht = json.loads(
            self._mcp_call("a", tok_a, "tools/call", {"name": "get_match_state", "arguments": {}})["result"]["content"][0]["text"]
        )["state"]
        self.assertEqual(st_a_ht["role"], "defender")
        self.assertEqual(st_a_ht["your_cash"], 2600)  # Pistol round reset!
        self.assertFalse(st_a_ht["has_playbook"])     # Lua wiped!
        self.assertTrue(st_a_ht["halftime_swap_pending"])

        # Cannot commit in Half 2 before submitting a fresh playbook for the swapped role
        bad_commit = self._mcp_call("a", tok_a, "tools/call", {"name": "commit_ready", "arguments": {}})
        self.assertTrue(bad_commit["result"]["isError"])

        # Cross-halftime OpSec: Agent A (now Defender!) asking for Round 1 report MUST still only see Half 1 Attacker telemetry
        r1_for_a = json.loads(
            self._mcp_call("a", tok_a, "tools/call", {"name": "get_last_round_report", "arguments": {"round": 1}})["result"]["content"][0]["text"]
        )["round_report"]
        self.assertEqual(r1_for_a["your_role_in_round"], "attacker")
        self.assertNotIn("bot_stats", r1_for_a)
        self.assertNotIn("h1_beta_secret", json.dumps(r1_for_a))

        _, r1_for_b_wrap = _http_json(f"{self.base}/r/b/{tok_b}/get_last_round_report", {"round": 1})
        r1_for_b = r1_for_b_wrap["round_report"]
        self.assertEqual(r1_for_b["your_role_in_round"], "defender")
        self.assertIn("bot_stats", r1_for_b)
        self.assertNotIn("op_shots", r1_for_b)
        self.assertNotIn("h1_alpha_secret", json.dumps(r1_for_b))

        # Docs now reflect swapped roles on the EXACT SAME endpoints!
        r_da_h2 = json.loads(
            self._mcp_call("a", tok_a, "tools/call", {"name": "get_docs", "arguments": {}})["result"]["content"][0]["text"]
        )
        self.assertEqual(r_da_h2["role"], "defender")
        self.assertIn("DEFENDER COMMANDER DOCS", r_da_h2["docs"])
        _, r_db_h2 = _http_json(f"{self.base}/r/b/{tok_b}/get_docs", {})
        self.assertEqual(r_db_h2["role"], "attacker")
        self.assertIn("ATTACKER OPERATIVE DOCS", r_db_h2["docs"])

        # --- HALF 2 (Round 2): Agent A = DEFENDER ($2600), Agent B = ATTACKER ($1000) ---
        plan_a = json.loads(
            self._mcp_call(
                "a",
                tok_a,
                "tools/call",
                {
                    "name": "set_round_plan",
                    "arguments": {
                        "bots": [
                            {"slot": 0, "is_king": True, "name": "SOVEREIGN", "weapon": "x13", "armor_tier": 1, "grenades": 0},
                            {"slot": 1, "is_king": False, "name": "VIPER", "weapon": "mps5", "armor_tier": 0, "grenades": 1, "grenade_type": "flash"},
                            {"slot": 2, "is_king": False, "weapon": "x13", "armor_tier": 0, "grenades": 0},
                            {"slot": 3, "is_king": False, "weapon": "x13", "armor_tier": 0, "grenades": 0},
                            {"slot": 4, "is_king": False, "weapon": "x13", "armor_tier": 0, "grenades": 0},
                            {"slot": 5, "is_king": False, "weapon": "x13", "armor_tier": 0, "grenades": 0},
                        ]
                    },
                },
            )["result"]["content"][0]["text"]
        )
        self.assertTrue(plan_a["ok"])
        self.assertEqual(plan_a["role"], "defender")
        self.assertEqual(plan_a["plan"][0]["name"], "SOVEREIGN")

        _, plan_b = _http_json(f"{self.base}/r/b/{tok_b}/set_round_plan", {"weapon": "x13", "armor_tier": 1, "flash": 1})
        self.assertTrue(plan_b["ok"])
        self.assertEqual(plan_b["role"], "attacker")

        self._mcp_call("a", tok_a, "tools/call", {"name": "submit_playbook", "arguments": {"script": def_script, "directive_name": "h2_alpha_def"}})
        _http_json(f"{self.base}/r/b/{tok_b}/submit_playbook", {"script": att_script, "directive_name": "h2_beta_att"})

        self._mcp_call("a", tok_a, "tools/call", {"name": "commit_ready", "arguments": {}})
        c_r2, res_b_r2 = _http_json(f"{self.base}/r/b/{tok_b}/commit_ready", {})
        self.assertEqual(c_r2, 200)
        self.assertEqual(res_b_r2["status"], "round_completed")
        self.assertEqual(res_b_r2["round_report"]["half"], 2)
        self.assertEqual(res_b_r2["round_report"]["your_role_in_round"], "attacker")
        self.assertTrue(res_b_r2["match_state"]["match_finished"])

        _, st_end = _http_json(f"{self.base}/api/state")
        self.assertTrue(st_end["match_finished"])
        self.assertEqual(st_end["rounds_completed"], 2)
        sa_sc = st_end["score"]["agent_a"]
        sb_sc = st_end["score"]["agent_b"]
        expected_winner = "agent_a" if sa_sc > sb_sc else ("agent_b" if sb_sc > sa_sc else "draw")
        self.assertEqual(st_end["match_winner"], expected_winner)

        slop_code, slop_bytes = _http_bytes(f"{self.base}/match.slopreplay")
        self.assertEqual(slop_code, 200)
        parsed = _verify_slopreplay_binary(slop_bytes, expected_rounds=2)
        self.assertEqual(parsed["num_rounds"], 2)
        self.assertEqual(parsed["agent_callsign"], "Alpha_Model_vs_Beta_Model")

    def test_halftime_preset_auto_role_switch(self) -> None:
        c_res, st = _http_json(
            f"{self.base}/api/reset",
            {
                "operative_max_hp": 220,
                "swap_sides": True,
                "rounds_per_half": 1,
                "play_all_rounds": True,
                "attacker_preset": "neon_xhigh_gen2",
                "defender_preset": "codex-rook",
            },
        )
        self.assertEqual(c_res, 200)
        self.assertEqual(st["slot_a"]["role"], "attacker")
        self.assertEqual(st["slot_b"]["role"], "defender")

        # Step R1 -> halftime swap switches preset roles automatically
        c1, r1 = _http_json(f"{self.base}/api/step_presets", {"run_all": False})
        self.assertEqual(c1, 200)
        self.assertFalse(r1["state"]["match_finished"])
        self.assertTrue(r1["state"]["sides_swapped"])
        self.assertEqual(r1["state"]["slot_a"]["role"], "defender")
        self.assertEqual(r1["state"]["slot_b"]["role"], "attacker")
        self.assertTrue(r1["state"]["slot_a"]["has_playbook"])
        self.assertTrue(r1["state"]["slot_b"]["has_playbook"])

        # Step R2 -> match finishes cleanly (with valid winner or clean draw)
        c2, r2 = _http_json(f"{self.base}/api/step_presets", {"run_all": True})
        self.assertEqual(c2, 200)
        self.assertTrue(r2["state"]["match_finished"])
        self.assertEqual(r2["state"]["rounds_completed"], 2)
        self.assertIn(r2["state"]["match_winner"], ("agent_a", "agent_b", "draw"))

    def test_adaptation_timer_auto_commits_slow_agent(self) -> None:
        code, st = _http_json(
            f"{self.base}/api/reset",
            {
                "operative_max_hp": 220,
                "swap_sides": False,
                "max_rounds": 2,
                "base_seed": 9191,
                "r1_prep_s": 0.6,
                "round_adapt_s": 0.6,
                "attacker_preset": "",
                "defender_preset": "",
                "rotate_tokens": True,
            },
        )
        self.assertEqual(code, 200)
        tok_a = st["slot_a"]["token"]

        data_dir = Path(self.room.data_dir)
        att_script = (data_dir / "presets" / "attackers" / "op_tactical.lua").read_text(encoding="utf-8-sig")

        try:
            # Only Agent A connects, submits, and commits for R1; Agent B is completely silent!
            _http_json(f"{self.base}/r/a/{tok_a}/submit_playbook", {"script": att_script, "directive_name": "fast_agent_a"})
            c_cm, res_cm = _http_json(f"{self.base}/r/a/{tok_a}/commit_ready", {})
            self.assertEqual(c_cm, 200)
            self.assertEqual(res_cm["status"], "waiting_for_opponent")

            # R1 prep timer (0.6s) fires and auto-commits silent Agent B with safe fallback script
            c_w1, res_w1 = _http_json(f"{self.base}/r/a/{tok_a}/wait_for_round", {"timeout_s": 10})
            self.assertEqual(c_w1, 200)
            self.assertTrue(res_w1["resolved"])
            self.assertEqual(res_w1["round_report"]["round"], 1)

            # Neither side commits for R2 -> round_adapt_s (0.6s) fires and finishes match automatically!
            c_w2, res_w2 = _http_json(f"{self.base}/r/a/{tok_a}/wait_for_round", {"timeout_s": 10, "after_round": 1})
            self.assertEqual(c_w2, 200)
            self.assertTrue(res_w2["resolved"])
            self.assertEqual(res_w2["round_report"]["round"], 2)
            self.assertTrue(res_w2["match_state"]["match_finished"])
        finally:
            _http_json(
                f"{self.base}/api/reset",
                {"swap_sides": False, "max_rounds": 2, "r1_prep_s": 0, "round_adapt_s": 0, "halftime_prep_s": 0},
            )


if __name__ == "__main__":
    unittest.main()

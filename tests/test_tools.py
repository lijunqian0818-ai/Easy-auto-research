"""Tests for the scripts in tools/. They use only the standard library and never call a model.

Run from the project root:
    python -m unittest discover -s tests -v
"""
from __future__ import annotations

import io
import json
import shutil
import sys
import tempfile
import time
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import adapt  # noqa: E402
import ckpt  # noqa: E402
import dashboard  # noqa: E402
import dashboard_hook  # noqa: E402
import i18n  # noqa: E402
import inventory  # noqa: E402
import savepoint  # noqa: E402
import team_config  # noqa: E402


class Sandbox(unittest.TestCase):
    """Point every module at a throw-away copy of the project, so tests never touch real files."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ear-test-"))
        shutil.copy(ROOT / "CLAUDE.md", self.tmp / "CLAUDE.md")
        # the untouched progress file as shipped, not this folder's own (which changes once research starts)
        shutil.copy(ROOT / "tools" / "templates" / "STATUS.md", self.tmp / "STATUS.md")
        shutil.copytree(ROOT / ".claude", self.tmp / ".claude")
        (self.tmp / "tools").mkdir()
        self._saved = [(team_config, "PATH", team_config.PATH), (team_config, "ROOT", team_config.ROOT),
                       (adapt, "ROOT", adapt.ROOT), (dashboard, "ROOT", dashboard.ROOT),
                       (dashboard, "EVENTS", dashboard.EVENTS), (dashboard_hook, "LOG", dashboard_hook.LOG),
                       (dashboard_hook, "LOG_DIR", dashboard_hook.LOG_DIR), (dashboard_hook, "ROOT", dashboard_hook.ROOT)]
        self._saved += [(savepoint, "ROOT", savepoint.ROOT), (ckpt, "ROOT", ckpt.ROOT)]
        team_config.PATH, team_config.ROOT = self.tmp / "team.json", self.tmp
        savepoint.ROOT = ckpt.ROOT = self.tmp
        adapt.ROOT = dashboard.ROOT = dashboard_hook.ROOT = self.tmp
        dashboard_hook.LOG_DIR = self.tmp / ".dashboard"
        dashboard_hook.LOG = dashboard.EVENTS = self.tmp / ".dashboard" / "events.jsonl"
        self._argv, self._stdin = sys.argv, sys.stdin

    def tearDown(self):
        ckpt._release_all()
        for module, name, value in self._saved:
            setattr(module, name, value)
        sys.argv, sys.stdin = self._argv, self._stdin
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fire(self, payload: dict, host: str = "claude") -> None:
        """Deliver one hook event to dashboard_hook, as the agent would."""
        class Stdin:
            buffer = io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        sys.argv = ["dashboard_hook.py"] + (["--host", host] if host != "claude" else [])
        sys.stdin = Stdin
        dashboard_hook.main()

    def events(self) -> list[dict]:
        return [json.loads(l) for l in dashboard_hook.LOG.read_text(encoding="utf-8").splitlines()]


class TeamConfig(Sandbox):
    def test_defaults_when_missing_or_broken(self):
        self.assertEqual(team_config.load()["lead"], "claude")
        team_config.PATH.write_text("{not json", encoding="utf-8")
        self.assertEqual(team_config.load(), team_config.defaults())

    def test_ensure_creates_the_file(self):
        self.assertFalse(team_config.PATH.exists())
        team_config.ensure()
        self.assertEqual(json.loads(team_config.PATH.read_text(encoding="utf-8"))["lead"], "claude")

    def test_save_round_trip(self):
        cfg = team_config.defaults()
        cfg["reviewers"]["gpt"] = False
        cfg["devices"]["local-gpu-0"] = False
        cfg["skills"]["equipped"] = ["sympy", "plugin:skill"]
        team_config.save(cfg)
        self.assertEqual(team_config.load(), cfg)
        self.assertFalse(team_config.reviewer_enabled("gpt"))

    def test_bad_settings_are_rejected_and_nothing_is_written(self):
        for bad in ({"lead": "nobody"}, {"lead": 3}, {"reviewers": {"gpt": "yes"}}, {"devices": {"BAD ID": True}},
                    {"skills": {"equipped": ["../../etc/passwd"]}}, {"skills": {"equipped": "sympy"}}, [1, 2]):
            with self.assertRaises(ValueError, msg=repr(bad)):
                team_config.save(bad)
        self.assertFalse(team_config.PATH.exists())

    def test_save_waits_for_a_file_that_is_briefly_locked(self):
        real, calls = Path.replace, []

        def flaky(self, target):
            calls.append(target)
            if len(calls) < 3:
                raise PermissionError(5, "Access is denied")
            return real(self, target)

        Path.replace = flaky
        self.addCleanup(setattr, Path, "replace", real)
        team_config.save({**team_config.defaults(), "language": "en"})
        self.assertEqual(len(calls), 3)
        self.assertEqual(team_config.load()["language"], "en")

    def test_equipped_is_capped_and_deduplicated(self):
        cfg, problems = team_config.clean({"skills": {"equipped": [f"s{i}" for i in range(20)] + ["s1"]}})
        self.assertEqual(len(cfg["skills"]["equipped"]), team_config.SLOTS)
        self.assertTrue(problems)

    def test_reviewers_of_the_leads_family_are_not_independent(self):
        cfg = team_config.defaults()
        self.assertEqual(set(team_config.independent_reviewers(cfg)), {"gpt", "gemini"})
        cfg["lead"] = "codex"
        self.assertEqual(set(team_config.independent_reviewers(cfg)), {"gemini", "claude"})
        cfg["reviewers"]["gemini"] = False
        self.assertEqual(team_config.independent_reviewers(cfg), ["claude"])
        cfg = team_config.defaults()
        cfg["lead"] = "agy"
        self.assertEqual(set(team_config.independent_reviewers(cfg)), {"gpt", "claude"})
        for lead, meta in team_config.LEADS.items():  # the lead's working partner must be independent of it
            self.assertNotEqual(team_config.REVIEWERS[meta["partner"]]["family"], meta["family"], lead)

    def test_reviewer_options(self):
        cfg = team_config.defaults()
        self.assertEqual(cfg["reviewer_options"]["gpt"], {"model": "", "effort": "low"})
        cfg["reviewer_options"]["gpt"] = {"model": "gpt-6-astra", "effort": "high"}
        cfg["reviewer_options"]["gemini"] = {"model": "gemini-helium-high"}
        team_config.save(cfg)
        self.assertEqual(team_config.reviewer_options("gpt"), {"model": "gpt-6-astra", "effort": "high"})
        self.assertEqual(team_config.reviewer_options("gemini"), {"model": "gemini-helium-high"})
        for bad in ({"gpt": {"effort": "extreme"}}, {"gpt": {"model": "x; rm -rf /"}}, {"gpt": {"model": 5}}, {"nobody": {}}):
            with self.assertRaises(ValueError, msg=repr(bad)):
                team_config.save({"reviewer_options": bad})
        old = team_config.defaults(); del old["reviewer_options"]  # a settings file from before this option existed
        self.assertEqual(team_config.clean(old)[0]["reviewer_options"], team_config.defaults()["reviewer_options"])

    def test_device_enabled(self):
        cfg = team_config.defaults()
        gpu = {"id": "local-gpu-0", "available": True, "default_on": True}
        cloud = {"id": "hf-jobs", "available": False, "default_on": False}
        self.assertTrue(team_config.device_enabled(cfg, gpu))
        cfg["devices"] = {"local-gpu-0": False, "hf-jobs": True}
        self.assertFalse(team_config.device_enabled(cfg, gpu))
        self.assertFalse(team_config.device_enabled(cfg, cloud), "a device that cannot be used is never on")


class Adapt(Sandbox):
    def test_other_leads_get_the_rules_without_the_ars_section_and_within_the_limit(self):
        for lead in ("codex", "agy"):
            adapt.apply(lead)
            rules = (self.tmp / "AGENTS.md").read_text(encoding="utf-8")
            self.assertNotIn("## ARS 用法", rules)
            for kept in ("## 铁律", "## 搜索与下载资源", "python tools/check_refs.py", "python tools/savepoint.py save"):
                self.assertIn(kept, rules, f"{lead}: {kept}")
            self.assertLess(len(rules.encode("utf-8")), adapt.AGENTS_MD_BUDGET, "the rules must be embedded, not pointed at")

    def test_codex_files_are_valid(self):
        result = adapt.apply("codex")
        self.assertFalse(result["skipped"])
        rules = (self.tmp / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn(adapt.MARK, rules)
        self.assertLessEqual(len(rules.encode("utf-8")), 32 * 1024, "Codex silently cuts project rules off at 32 KiB")
        self.assertIn("--reviewer claude", rules)
        names = set()
        for path in (self.tmp / ".codex" / "agents").glob("*.toml"):
            agent = tomllib.loads(path.read_text(encoding="utf-8"))
            self.assertTrue(agent["name"] and agent["description"] and agent["developer_instructions"].strip())
            self.assertRegex(agent["name"], r"^[a-z0-9_]+$")
            names.add(agent["name"])
        # one Codex agent per team member in .claude/agents (the team grew a skill-scout), always the core three
        members = {p.stem.replace("-", "_") for p in (self.tmp / ".claude" / "agents").glob("*.md")}
        self.assertEqual(names, members)
        self.assertLessEqual({"literature_scout", "researcher", "writer"}, names)
        hooks = json.loads((self.tmp / ".codex" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        self.assertIn("SubagentStop", hooks)
        self.assertFalse(hooks["Stop"][0]["hooks"][0]["async"], "Stop must run in the foreground or Codex drops it")
        self.assertTrue(hooks["PreToolUse"][0]["hooks"][0]["async"])
        tomllib.loads((self.tmp / ".codex" / "config.toml").read_text(encoding="utf-8"))
        for cmd in ("kickoff", "next", "status", "cross-review"):
            text = (self.tmp / ".agents" / "skills" / cmd / "SKILL.md").read_text(encoding="utf-8")
            self.assertTrue(text.startswith(f"---\nname: {cmd}\n"))
            self.assertNotIn("$ARGUMENTS", text)

    def test_antigravity_files_are_valid(self):
        result = adapt.apply("agy")
        self.assertFalse(result["skipped"])
        self.assertIn("--reviewer claude", (self.tmp / "AGENTS.md").read_text(encoding="utf-8"))
        hooks = json.loads((self.tmp / ".agents" / "hooks.json").read_text(encoding="utf-8"))
        group = hooks["research-dashboard"]
        self.assertEqual(set(group), {"SessionStart", "PreInvocation", "Stop", "PreToolUse", "PostToolUse"})
        self.assertIn("--host agy", group["Stop"][0]["command"])
        self.assertEqual(group["PreToolUse"][0]["matcher"], "")
        for name in ("literature-scout", "researcher", "writer"):
            text = (self.tmp / ".agents" / "agents" / f"{name}.md").read_text(encoding="utf-8")
            meta, body = adapt.split_frontmatter(text)
            self.assertEqual(meta["name"], name)
            self.assertIn("  - run_command\n", text)
            self.assertTrue(body.strip())
        self.assertTrue((self.tmp / ".agents" / "skills" / "kickoff" / "SKILL.md").is_file())
        adapt.apply("codex")  # switching between two non-Claude leads leaves only the new one's files
        self.assertFalse((self.tmp / ".agents" / "hooks.json").exists())
        self.assertFalse((self.tmp / ".agents" / "agents").exists())
        self.assertTrue((self.tmp / ".codex" / "hooks.json").exists())

    def test_switching_back_removes_everything_generated(self):
        adapt.apply("codex")
        result = adapt.apply("claude")
        self.assertGreaterEqual(len(result["removed"]), 10)
        for leftover in ("AGENTS.md", ".codex", ".agents"):
            self.assertFalse((self.tmp / leftover).exists(), leftover)

    def test_hooks_call_the_projects_own_recorder(self):
        """Not the copy next to adapt.py: that may be a plugin's copy, which records into the wrong folder and goes away."""
        import re
        hook = (self.tmp / "tools" / "dashboard_hook.py").resolve()
        for lead, rel in (("codex", ".codex/hooks.json"), ("agy", ".agents/hooks.json")):
            adapt.apply(lead)
            paths = re.findall(r'python \\"([^"\\]+)\\"', (self.tmp / rel).read_text(encoding="utf-8"))
            self.assertTrue(paths, lead)
            self.assertEqual({Path(p).resolve() for p in paths}, {hook}, lead)

    def test_second_run_changes_nothing(self):
        adapt.apply("codex")
        again = adapt.apply("codex")
        self.assertEqual((again["written"], again["removed"]), ([], []))

    def test_files_the_user_wrote_are_left_alone(self):
        (self.tmp / "AGENTS.md").write_text("# my own rules\n", encoding="utf-8")
        result = adapt.apply("codex")
        self.assertIn("AGENTS.md", result["skipped"])
        adapt.apply("claude")
        self.assertEqual((self.tmp / "AGENTS.md").read_text(encoding="utf-8"), "# my own rules\n")

    def test_equipped_personal_skills_are_copied_for_codex(self):
        src = self.tmp / "installed" / "my-skill"
        (src / "refs").mkdir(parents=True)
        (src / "SKILL.md").write_text("---\nname: my-skill\ndescription: d\n---\nbody", encoding="utf-8")
        (src / "refs" / "a.md").write_text("ref", encoding="utf-8")
        fake = [{"id": "my-skill", "name": "my-skill", "source": "personal", "path": str(src)},
                {"id": "plug:deep", "name": "deep", "source": "plugin", "path": str(src)}]
        saved, adapt.inventory.skills = adapt.inventory.skills, lambda: fake
        self.addCleanup(setattr, adapt.inventory, "skills", saved)
        cfg = team_config.defaults()
        cfg["skills"]["equipped"] = ["my-skill", "plug:deep", "not-installed"]
        team_config.save(cfg)

        first = adapt.apply("codex")
        dest = self.tmp / ".agents" / "skills" / "my-skill"
        self.assertEqual((dest / "refs" / "a.md").read_text(encoding="utf-8"), "ref")
        self.assertFalse((self.tmp / ".agents" / "skills" / "deep").exists(), "plugin skills are not portable")
        self.assertTrue(any("plug:deep" in n and "not-installed" in n for n in first["notes"]))
        self.assertIn(".agents/skills/my-skill/", adapt.apply("codex")["unchanged"])

        cfg["skills"]["equipped"] = []
        team_config.save(cfg)
        self.assertIn(".agents/skills/my-skill/", adapt.apply("codex")["removed"])
        self.assertFalse(dest.exists())
        self.assertTrue((self.tmp / ".agents" / "skills" / "kickoff" / "SKILL.md").exists())

        cfg["skills"]["equipped"] = ["my-skill"]
        team_config.save(cfg)
        adapt.apply("codex")
        adapt.apply("claude")
        self.assertFalse((self.tmp / ".agents").exists())
        self.assertTrue((src / "SKILL.md").exists(), "the installed skill itself is never touched")

    def test_a_skill_folder_the_user_made_is_left_alone(self):
        mine = self.tmp / ".agents" / "skills" / "my-skill"
        mine.mkdir(parents=True)
        (mine / "SKILL.md").write_text("mine", encoding="utf-8")
        src = self.tmp / "installed" / "my-skill"
        src.mkdir(parents=True)
        (src / "SKILL.md").write_text("---\nname: my-skill\n---\n", encoding="utf-8")
        saved, adapt.inventory.skills = adapt.inventory.skills, lambda: [
            {"id": "my-skill", "name": "my-skill", "source": "personal", "path": str(src)}]
        self.addCleanup(setattr, adapt.inventory, "skills", saved)
        cfg = team_config.defaults()
        cfg["skills"]["equipped"] = ["my-skill"]
        team_config.save(cfg)
        self.assertIn(".agents/skills/my-skill/", adapt.apply("codex")["skipped"])
        adapt.apply("claude")
        self.assertEqual((mine / "SKILL.md").read_text(encoding="utf-8"), "mine")

    def test_dry_run_writes_nothing(self):
        result = adapt.apply("codex", dry_run=True)
        self.assertTrue(result["written"])
        self.assertFalse((self.tmp / "AGENTS.md").exists())

    def test_long_rules_fall_back_to_a_pointer(self):
        with (self.tmp / "CLAUDE.md").open("a", encoding="utf-8") as f:
            f.write("\n" + "填充文字。" * 4000)
        result = adapt.apply("codex")
        rules = (self.tmp / "AGENTS.md").read_text(encoding="utf-8")
        self.assertLess(len(rules.encode("utf-8")), 32 * 1024)
        self.assertIn("CLAUDE.md", rules)
        self.assertTrue(any("太长" in n for n in result["notes"]))


class Hook(Sandbox):
    def test_claude_subagent_task_shows_up_on_the_dashboard(self):
        s = {"session_id": "s1"}
        self.fire({**s, "hook_event_name": "UserPromptSubmit", "prompt": "secret words the user typed"})
        self.fire({**s, "hook_event_name": "PreToolUse", "tool_name": "Agent", "tool_use_id": "t1",
                   "tool_input": {"subagent_type": "researcher", "description": "证明定理 1", "prompt": "…"}})
        self.fire({**s, "hook_event_name": "SubagentStart", "agent_id": "a1", "agent_type": "researcher"})
        self.fire({**s, "hook_event_name": "PreToolUse", "agent_id": "a1", "tool_name": "Write", "tool_use_id": "t2",
                   "tool_input": {"file_path": str(self.tmp / "theory" / "proofs.md"), "content": "x"}})
        running = dashboard.build_activity(time.time())
        self.assertEqual([(t["member"], t["description"], t["status"]) for t in running["items"]],
                         [("researcher", "证明定理 1", "running")])
        self.assertEqual(running["items"][0]["last_action"]["target"], "theory/proofs.md")
        self.fire({**s, "hook_event_name": "SubagentStop", "agent_id": "a1", "last_assistant_message": "证完了"})
        self.fire({**s, "hook_event_name": "Stop"})
        done = dashboard.build_activity(time.time())
        self.assertEqual((done["items"][0]["status"], done["items"][0]["result"]), ("done", "证完了"))
        self.assertEqual(done["lead"]["state"], "waiting")
        self.assertNotIn("secret words", dashboard_hook.LOG.read_text(encoding="utf-8"), "typed text must not be stored")

    def test_codex_events_as_seen_from_codex_cli(self):
        """Shapes captured from a real Codex CLI 0.171 run."""
        s = {"session_id": "c1", "turn_id": "u1"}
        self.fire({**s, "hook_event_name": "SessionStart", "source": "startup"}, "codex")
        self.fire({**s, "hook_event_name": "UserPromptSubmit", "prompt": "$kickoff"}, "codex")
        spawn = {"task_name": "search_papers", "agent_type": "literature_scout", "fork_turns": "none", "message": "gAAAAAB-encrypted"}
        self.fire({**s, "hook_event_name": "PreToolUse", "tool_name": "collaborationspawn_agent", "tool_use_id": "k1", "tool_input": spawn}, "codex")
        self.fire({**s, "hook_event_name": "PostToolUse", "tool_name": "collaborationspawn_agent", "tool_use_id": "k1",
                   "tool_input": spawn, "tool_response": '{"task_name":"/root/search_papers"}'}, "codex")
        self.fire({**s, "hook_event_name": "SubagentStart", "agent_id": "g1", "agent_type": "literature_scout"}, "codex")
        self.fire({**s, "hook_event_name": "PreToolUse", "tool_name": "collaborationwait_agent", "tool_use_id": "k2",
                   "tool_input": {"timeout_ms": 10000}}, "codex")
        self.fire({**s, "hook_event_name": "PreToolUse", "agent_id": "g1", "agent_type": "literature_scout",
                   "tool_name": "Bash", "tool_use_id": "k3", "tool_input": {"command": "python tools/search_resources.py arxiv x"}}, "codex")
        mid = dashboard.build_activity(time.time())
        self.assertEqual([(t["member"], t["description"], t["status"]) for t in mid["items"]],
                         [("literature-scout", "search papers", "running")])
        self.fire({**s, "hook_event_name": "SubagentStop", "agent_id": "g1", "agent_type": "literature_scout",
                   "last_assistant_message": "找到 12 篇"}, "codex")
        self.fire({**s, "hook_event_name": "Stop"}, "codex")
        end = dashboard.build_activity(time.time())
        self.assertEqual((end["items"][0]["status"], end["items"][0]["result"]), ("done", "找到 12 篇"))
        self.assertEqual(end["lead"]["state"], "waiting")
        self.assertTrue(all(e.get("host") == "codex" for e in self.events()))
        self.assertNotIn("encrypted", dashboard_hook.LOG.read_text(encoding="utf-8"))

    def test_antigravity_events_as_seen_from_agy_cli(self):
        """Shapes captured from a real Antigravity CLI 1.6.1 run: no subagent start/stop events, camelCase."""
        root, sub = "root-1", "sub-1"
        lead = {"conversationId": root, "rootConversationId": root, "modelName": "m"}
        member = {"conversationId": sub, "rootConversationId": root, "modelName": "m"}
        spawn = {"id": "call_1", "name": "invoke_subagent",
                 "args": {"Prompt": "secret task text", "Role": "检索论文", "TypeName": "literature-scout"}}
        self.fire({**lead, "hookEventName": "SessionStart"}, "agy")
        self.fire({**lead, "hookEventName": "PreInvocation", "invocationNum": 0}, "agy")
        self.fire({**lead, "hookEventName": "PreToolUse", "toolCall": spawn, "stepIdx": 2}, "agy")
        self.fire({**lead, "hookEventName": "PostToolUse", "toolCall": spawn, "result": "Created…", "error": ""}, "agy")
        self.fire({**member, "hookEventName": "SessionStart"}, "agy")
        self.fire({**lead, "hookEventName": "Stop", "fullyIdle": False, "terminationReason": "NO_TOOL_CALL"}, "agy")
        self.fire({**member, "hookEventName": "PreToolUse", "stepIdx": 2,
                   "toolCall": {"id": "c2", "name": "run_command", "args": {"CommandLine": "python tools/search_resources.py arxiv x", "toolSummary": "搜索 arXiv"}}}, "agy")
        mid = dashboard.build_activity(time.time())
        self.assertEqual([(t["member"], t["description"], t["status"]) for t in mid["items"]], [("literature-scout", "检索论文", "running")])
        self.assertEqual(mid["items"][0]["last_action"], {"tool": "Bash", "target": "搜索 arXiv", "ts": mid["items"][0]["last_action"]["ts"]})
        self.assertNotEqual(mid["lead"]["state"], "waiting", "the lead is waiting for its subagent, not for the user")
        self.fire({**member, "hookEventName": "PreToolUse", "toolCall": {"id": "c3", "name": "send_message", "args": {"Recipient": root, "Message": "找到 12 篇"}}}, "agy")
        self.fire({**member, "hookEventName": "Stop", "fullyIdle": True}, "agy")
        self.fire({**lead, "hookEventName": "PreInvocation", "invocationNum": 1}, "agy")
        self.fire({**lead, "hookEventName": "Stop", "fullyIdle": True}, "agy")
        end = dashboard.build_activity(time.time())
        self.assertEqual((end["items"][0]["status"], end["items"][0]["result"]), ("done", "找到 12 篇"))
        self.assertEqual(end["lead"]["state"], "waiting")
        self.assertNotIn("secret task text", "".join(e.get("description", "") for e in self.events()))

    def test_antigravity_can_start_several_subagents_in_one_call(self):
        call = {"id": "c", "name": "invoke_subagent", "args": {"Subagents": [
            {"Prompt": "a", "Role": "证明定理 1", "TypeName": "researcher"}, {"Prompt": "b", "Role": "写引言", "TypeName": "writer"}]}}
        self.fire({"conversationId": "r", "rootConversationId": "r", "hookEventName": "PreToolUse", "toolCall": call}, "agy")
        items = dashboard.build_activity(time.time())["items"]
        self.assertEqual({(t["member"], t["description"]) for t in items}, {("researcher", "证明定理 1"), ("writer", "写引言")})

    def test_codex_patch_and_permission_request(self):
        patch = "*** Begin Patch\n*** Update File: STATUS.md\n@@\n-a\n+b\n*** Add File: x.md\n+hi\n*** End Patch"
        self.fire({"session_id": "c", "hook_event_name": "PreToolUse", "tool_name": "apply_patch", "tool_use_id": "p",
                   "tool_input": {"command": patch}}, "codex")
        self.fire({"session_id": "c", "hook_event_name": "PermissionRequest", "tool_name": "Bash",
                   "tool_input": {"command": "pip install x", "description": "needs network"}}, "codex")
        edit, ask = self.events()
        self.assertEqual((edit["tool"], edit["target"]), ("Edit", "STATUS.md 等 2 个文件"))
        self.assertEqual(ask["event"], "Notification")
        self.assertIn("needs network", ask["message"])
        self.assertIn("Codex", dashboard.build_activity(time.time())["lead"]["notice"]["text"])

    def test_odd_but_valid_input_is_recorded_without_error(self):
        for payload in ({"hook_event_name": 5, "tool_input": "x"}, {"tool_name": "Bash", "tool_input": None}, {}):
            self.fire(payload, "codex")
        self.assertEqual(len(self.events()), 3)

    def test_the_script_always_exits_zero(self):
        """Recording must never get in the agent's way, whatever arrives on stdin."""
        import subprocess
        # a copy in the sandbox: the script finds its project from where it lies, and must not write into this one's .dashboard/
        hook = self.tmp / "tools" / "dashboard_hook.py"
        shutil.copy(ROOT / "tools" / "dashboard_hook.py", hook)
        for raw in (b"", b"not json", b"[1,2,3]", b"\xff\xfe"):  # none of these is an event, so nothing is written
            p = subprocess.run([sys.executable, str(hook), "--host", "codex"],
                               input=raw, capture_output=True, timeout=30, cwd=self.tmp)
            self.assertEqual((p.returncode, p.stdout, p.stderr), (0, b"", b""), raw)


class Dashboard(Sandbox):
    def test_template_status_file_parses(self):
        status = dashboard.parse_status()
        self.assertEqual([s["n"] for s in status["stages"]], list(range(7)))
        self.assertTrue(all(s["state"] == "todo" for s in status["stages"]))
        self.assertIn("/kickoff", status["current"])

    def test_every_documented_stage_state_is_recognised(self):
        text = (self.tmp / "STATUS.md").read_text(encoding="utf-8")
        for mark, state in (("🔄 进行中", "active"), ("🚦 等待用户", "gate"), ("↺ 返工中", "rework"), ("✅ 完成", "done")):
            (self.tmp / "STATUS.md").write_text(text.replace("| 1 文献与新颖性 | ⬜ 未开始 |", f"| 1 文献与新颖性 | {mark} |"), encoding="utf-8")
            self.assertEqual(dashboard.parse_status()["stages"][1]["state"], state, mark)

    def test_readiness_for_a_newcomer_with_nothing_installed(self):
        bare = {"ts": time.time(), "providers": [
                    {"key": "claude", "found": False, "ready": False, "status": "x"},
                    {"key": "codex", "found": False, "ready": False, "status": "未安装"},
                    {"key": "agy", "found": False, "ready": False, "status": "未安装"}],
                "devices": inventory.devices()[:1], "skills": []}
        saved, dashboard.inventory.get = dashboard.inventory.get, lambda refresh=False: bare
        self.addCleanup(setattr, dashboard.inventory, "get", saved)
        r = dashboard.readiness()
        state = {i["key"]: i["state"] for i in r["items"]}
        self.assertFalse(r["ready"])
        self.assertEqual((state["python"], state["lead"], state["reviewers"], state["ars"]), ("ok", "todo", "todo", "optional"))
        self.assertTrue(all(i["fix"] for i in r["items"] if i["state"] != "ok"))
        bare["providers"][1].update(found=True, ready=True, status="已登录")
        self.fire({"session_id": "s", "hook_event_name": "UserPromptSubmit"})
        state = {i["key"]: i["state"] for i in dashboard.readiness()["items"]}
        self.assertEqual((state["lead"], state["reviewer-gpt"], state["reviewer-gemini"]), ("ok", "ok", "optional"))
        self.assertNotIn("reviewers", state)

    def test_state_for_an_untouched_project(self):
        (self.tmp / "00_idea").mkdir()
        (self.tmp / "00_idea" / "idea.md").write_text("# 我的研究想法\n\n## 1. 一句话描述想法\n\n\n## 2. 别的\n", encoding="utf-8")
        dashboard.IDEA, saved = self.tmp / "00_idea" / "idea.md", dashboard.IDEA
        try:
            state = dashboard.build_state()
        finally:
            dashboard.IDEA = saved
        self.assertTrue(any(t["kind"] == "start" for t in state["todo"]))
        keys = [m["key"] for m in state["members"]]
        self.assertIn("gpt", keys)
        self.assertNotIn("claude", keys, "a reviewer from the lead's own family is not shown")
        json.dumps(state)


class SavePoints(Sandbox):
    def test_page_data_shows_runs_and_save_points(self):
        with ckpt.Run("demo", "a", {"lr": 0.1}, total=10) as run:
            run.resume()
            run.save(5, {"x": 1.0})
            live = dashboard.saves_payload()
            self.assertEqual([(r["unit"], r["status"], r["step"], r["checkpoints"]) for r in live["runs"]], [("a", "running", 5, 1)])
        ckpt._release_all()  # the process "dies" without finishing: nobody holds the unit any more
        self.assertEqual(dashboard.saves_payload()["runs"][0]["status"], "interrupted")
        with ckpt.Run("demo", "a", {"lr": 0.1}, total=10) as run:
            self.assertEqual(run.resume()["step"], 5)
            run.finish({"loss": 0.0})
        self.assertEqual(dashboard.saves_payload()["runs"][0]["status"], "done")

        saved = savepoint.save("before gate 1", kind="gate")
        page = dashboard.saves_payload()
        self.assertEqual([(s["id"], s["kind"]) for s in page["savepoints"]], [(saved["id"], "gate")])
        self.assertNotIn("files", page["savepoints"][0], "file lists are too long to send every few seconds")
        json.dumps(page, allow_nan=False)

    def test_a_diverged_run_does_not_break_the_page(self):
        with ckpt.Run("demo", "nan", {"lr": 9.0}, total=3) as run:
            run.resume()
            run.log(step=1, loss=float("nan"))
            run.save(1, {"x": float("inf")})
        page = dashboard.saves_payload()
        json.dumps(page, allow_nan=False)
        self.assertNotIn("last_metrics", page["runs"][0])
        self.assertIn(page["python"], ("python", "python3"))

    def test_is_running_cannot_tell_without_a_lock_file(self):
        (self.tmp / "nothing").mkdir()
        self.assertIsNone(ckpt.is_running(self.tmp / "nothing"))

    def test_rules_and_ignore_file_mention_the_tools(self):
        rules = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("python tools/savepoint.py save", rules)
        self.assertIn(".savepoints/", (ROOT / ".gitignore").read_text(encoding="utf-8"))
        self.assertIn("tools/ckpt.py", (ROOT / ".claude" / "agents" / "researcher.md").read_text(encoding="utf-8"))


class English(Sandbox):
    def chinese(self, obj, key=""):
        """Every string in a translated payload that still has Chinese in it."""
        if isinstance(obj, str):
            return [obj] if i18n.CJK.search(obj) else []
        if isinstance(obj, list):
            return [s for v in obj for s in self.chinese(v, key)]
        if isinstance(obj, dict):
            return [s for k, v in obj.items() if k not in i18n.SKIP_KEYS for s in self.chinese(v, k)]
        return []

    def test_every_text_on_the_page_has_english(self):
        self.assertEqual(i18n.missing(), [])

    def test_placeholders_survive_translation(self):
        import re
        for zh, en in i18n.UI.items():
            self.assertEqual(sorted(re.findall(r"\{\w+\}", zh)), sorted(re.findall(r"\{\w+\}", en)), zh)

    def test_what_the_server_sends_is_fully_translated(self):
        full = {"ts": time.time(), "python": "3.13", "disk_free_gb": 10, "providers": [
                    {"key": "claude", "found": False, "ready": False, "status": "没有安装命令行版（当组长用桌面版就够；当审稿人需要命令行版）"},
                    {"key": "codex", "found": True, "ready": False, "status": "已安装，未登录（在终端运行 codex 登录）"},
                    {"key": "agy", "found": True, "ready": True, "status": "已登录，可用 8 个 Gemini 模型"}],
                "devices": inventory.devices() + [{"id": "local-gpu-0", "kind": "local", "label": "本机 GPU 0",
                            "detail": "Some GPU · 显存 16 GB", "available": True, "default_on": True,
                            "note": "这个 Python 环境里的 PyTorch（2.5+cpu）是 CPU 版，用不了 GPU；跑 GPU 实验前要换成 CUDA 版"}],
                "skills": [{"id": "academic-research-skills:deep-research", "name": "deep-research", "source": "plugin",
                            "source_label": "插件 academic-research-skills", "description": "x"}]}
        saved, dashboard.inventory.get = dashboard.inventory.get, lambda refresh=False: full
        self.addCleanup(setattr, dashboard.inventory, "get", saved)
        text = (self.tmp / "STATUS.md").read_text(encoding="utf-8")
        (self.tmp / "STATUS.md").write_text(text.replace("| 1 文献与新颖性 | ⬜ 未开始 |", "| 1 文献与新颖性 | 🚦 等待用户 |"), encoding="utf-8")
        self.fire({"session_id": "s", "hook_event_name": "Notification", "message": ""})
        for lead in ("claude", "codex", "agy"):
            team_config.save({**team_config.defaults(), "lead": lead, "reviewers": {"gpt": False, "gemini": False, "claude": False}})
            notes = adapt.apply(lead)["notes"]
            for name, payload in (("state", dashboard.build_state()), ("readiness", dashboard.readiness()),
                                  ("config", dashboard.config_payload()), ("inventory", full), ("notes", notes),
                                  ("saves", dashboard.saves_payload())):
                self.assertEqual(self.chinese(i18n.translate(payload)), [], f"{lead} {name}")

    def test_text_we_did_not_write_is_left_alone(self):
        mine = {"description": "检索论文", "task": "讨论：不要翻译", "members": [{"label": "我的队员"}]}
        self.assertEqual(i18n.translate(mine), mine)
        self.assertEqual(i18n.text("讨论：positioning"), "Discussion: positioning")
        self.assertEqual(i18n.text("关卡等你决定：阶段 2 理论建模 + 实验方案。在 Claude 里回复 /next 或写下返工意见。"),
                         "A gate is waiting for your decision: stage 2, Theory + experiment plan. Reply /next to the lead, or say what to redo.")

    def test_translated_documents_keep_the_same_sections(self):
        import re
        for zh, en in (("CLAUDE.md", "CLAUDE.en.md"), ("使用说明.md", "GUIDE.en.md")):
            a, b = ((ROOT / name).read_text(encoding="utf-8") for name in (zh, en))
            for what, pattern in (("headings", r"^#{1,4} "), ("table rows", r"^\|"), ("code fences", r"^\s*```")):
                self.assertEqual(len(re.findall(pattern, a, re.M)), len(re.findall(pattern, b, re.M)), f"{en}: {what}")
            paths = [sorted({re.sub(r"<[^>]*>", "<x>", p) for p in re.findall(
                r"`((?:tools|reviews|theory|literature|resources|experiments|paper)/[\w./*<>-]*)`", text)}) for text in (a, b)]
            self.assertEqual(paths[0], paths[1], f"{en}: file paths")

    def test_language_setting(self):
        self.assertEqual(team_config.defaults()["language"], "")
        self.assertEqual(team_config.clean({"language": "en"})[0]["language"], "en")
        with self.assertRaises(ValueError):
            team_config.save({"language": "fr"})


class NewProject(unittest.TestCase):
    def test_new_project_has_the_workflow_and_no_research(self):
        import new_project
        base = Path(tempfile.mkdtemp(prefix="ear-new-"))
        self.addCleanup(shutil.rmtree, base, True)
        dest = base / "idea-2"
        made = new_project.create(dest)
        self.assertTrue(made)
        for rel in ("CLAUDE.md", "STATUS.md", "00_idea/idea.md", ".claude/agents/researcher.md", ".claude/settings.json",
                    "tools/dashboard.py", "tools/templates/STATUS.md", "resources/approved.txt", "paper/references.bib",
                    "reviews/inbox/.gitkeep", "experiments/src/.gitkeep"):
            self.assertTrue((dest / rel).is_file(), rel)
        for rel in ("team.json", ".dashboard", ".git", "AGENTS.md", ".codex", ".claude/settings.local.json", "tests", ".github"):
            self.assertFalse((dest / rel).exists(), rel)
        self.assertFalse(list(dest.rglob("__pycache__")))
        self.assertEqual((dest / "STATUS.md").read_bytes(), (ROOT / "tools" / "templates" / "STATUS.md").read_bytes())
        with self.assertRaises(ValueError):
            new_project.create(dest)  # not empty any more
        with self.assertRaises(ValueError):
            new_project.create(ROOT / "experiments" / "nested")

    def test_templates_match_what_the_dashboard_expects(self):
        text = (ROOT / "tools" / "templates" / "STATUS.md").read_text(encoding="utf-8")
        self.assertIn("**当前阶段：**", text)
        self.assertEqual(text.count("⬜ 未开始"), 7)


class Inventory(unittest.TestCase):
    def write(self, text: str) -> Path:
        d = Path(tempfile.mkdtemp(prefix="ear-skill-"))
        self.addCleanup(shutil.rmtree, d, True)
        (d / "SKILL.md").write_text(text, encoding="utf-8")
        return d / "SKILL.md"

    def test_frontmatter_styles(self):
        plain = inventory._frontmatter(self.write("---\nname: a\ndescription: Does a thing.\nlicense: MIT\n---\nbody"))
        self.assertEqual(plain, {"name": "a", "description": "Does a thing."})
        folded = inventory._frontmatter(self.write("---\nname: b\ndescription: >-\n  first line\n  second line\nother: x\n---\n"))
        self.assertEqual(folded["description"], "first line second line")
        quoted = inventory._frontmatter(self.write('---\nname: c\ndescription: "Starts here\n  and ends here."\nmetadata:\n  v: 1\n---\n'))
        self.assertEqual(quoted["description"], "Starts here and ends here.")
        self.assertEqual(inventory._frontmatter(self.write("no front matter")), {})

    def test_devices_always_include_the_cpu(self):
        devices = inventory.devices()
        self.assertEqual(devices[0]["id"], "local-cpu")
        for d in devices:
            self.assertRegex(d["id"], r"^[a-z0-9][a-z0-9-]{0,39}$")
            self.assertEqual({"id", "kind", "label", "detail", "available", "default_on", "note"}, set(d))


if __name__ == "__main__":
    unittest.main()

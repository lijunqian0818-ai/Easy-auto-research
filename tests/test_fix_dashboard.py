"""Regression tests for fixes found by the end-to-end testers in the dashboard, board, ledger and notify tools:

  - one odd STATUS.md line (thousands of spaces in a table row) no longer freezes the dashboard, ledger or notify
  - "Recently changed files" does not walk into junctions or symbolic links
  - the complete example in board.py --help works when copied in order on a fresh project
  - the file viewer refuses .claude/settings.json and .mcp.json
  - --port outside 1..65535 is a usage error, not "all ports in use"
  - notify check does not claim a message went out when it was held or capped
  - gate messages name the lead's own program and command ($next for Codex)
  - at start, the dashboard rewrites a non-Claude lead's hook files when adapt says they point elsewhere

Standard library only, no network, nothing outside temp folders.

    python -m unittest tests.test_fix_dashboard -v
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import board  # noqa: E402
import dashboard  # noqa: E402
import ledger  # noqa: E402
import notify  # noqa: E402
import team_config  # noqa: E402

TEMPLATE = (ROOT / "tools" / "templates" / "STATUS.md").read_text(encoding="utf-8")
# a row that made the old pattern run for minutes: the work grew with the cube of the number of spaces
ODD_ROW = "\n| 1 " + " " * 100_000 + "x|\n"
ODD_DECISION = "\n| 2025-01-31 | " + " " * 100_000 + "x\n"
FAST_S = 2.0  # the old pattern needed about 13 s for 4000 spaces; the new reading needs milliseconds for 100000


class Temp(unittest.TestCase):
    """A throw-away project folder for dashboard, ledger, notify and team_config."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ear-fixdash-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        saved = [(dashboard, "ROOT"), (ledger, "ROOT"), (notify, "ROOT"), (board, "ROOT"),
                 (team_config, "ROOT"), (team_config, "PATH")]
        for module, name in saved:
            self.addCleanup(setattr, module, name, getattr(module, name))
        dashboard.ROOT = ledger.ROOT = notify.ROOT = board.ROOT = team_config.ROOT = self.tmp
        team_config.PATH = self.tmp / "team.json"
        (self.tmp / "STATUS.md").write_text(TEMPLATE, encoding="utf-8")

    def team(self, **changes) -> None:
        cfg = team_config.defaults()
        cfg.update(changes)
        team_config.save(cfg)


def load_without_board(name: str):
    """A fresh copy of tools/<name>.py imported while board.py cannot be imported, so its own fallback is used."""
    spec = importlib.util.spec_from_file_location(f"{name}_without_board", ROOT / "tools" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    with mock.patch.dict(sys.modules, {"board": None}):  # None in sys.modules makes "import board" fail
        spec.loader.exec_module(module)
    return module


class StatusRows(Temp):
    """dash-status-regex-freeze: the stage table is split by hand everywhere."""

    def timed(self, fn):
        start = time.perf_counter()
        result = fn()
        self.assertLess(time.perf_counter() - start, FAST_S, fn)
        return result

    def test_the_shared_reading_matches_the_template(self):
        rows = board.status_rows(TEMPLATE)
        self.assertEqual([r[0] for r in rows], list(range(7)))
        self.assertTrue(all(r[2] == "⬜ 未开始" for r in rows))
        self.assertEqual(rows[2][1], "理论建模 + 实验方案")
        self.assertEqual(board.status_rows("| 2 理论 | 🚦 等待用户 | 🚦 关卡 2 |\r\n|10 x | y | z |\n| 3 a | | c |\n"),
                         [(2, "理论", "🚦 等待用户", "🚦 关卡 2")])

    def test_one_odd_line_does_not_hang_any_reader(self):
        with open(self.tmp / "STATUS.md", "a", encoding="utf-8", newline="\n") as f:
            f.write(ODD_ROW + ODD_DECISION)
        self.timed(lambda: board.status_rows(ODD_ROW))
        status = self.timed(dashboard.parse_status)
        self.assertEqual([s["n"] for s in status["stages"]], list(range(7)))
        self.assertEqual(self.timed(ledger.current_stage), "")
        self.assertEqual(self.timed(notify._gates), {n: False for n in range(7)})
        self.timed(board._status)

    def test_the_readers_still_see_the_states(self):
        text = TEMPLATE.replace("| 1 文献与新颖性 | ⬜ 未开始 |", "| 1 文献与新颖性 | 🚦 等待用户 |")
        (self.tmp / "STATUS.md").write_text(text + "\n| 2025-01-31 | Chose the topic | 用户 |\n", encoding="utf-8")
        status = dashboard.parse_status()
        self.assertEqual(status["stages"][1]["state"], "gate")
        self.assertEqual(status["stages"][1]["name"], "文献与新颖性")
        self.assertEqual(status["last_decision"], {"date": "2025-01-31", "text": "Chose the topic"})
        self.assertEqual(ledger.current_stage(), "1 文献与新颖性")
        self.assertTrue(notify._gates()[1])
        self.assertEqual(board._status()["gate"], 1)

    def test_each_reader_has_a_fallback_without_board(self):
        text = TEMPLATE.replace("| 2 理论建模 + 实验方案 | ⬜ 未开始 |", "| 2 理论建模 + 实验方案 | 🔄 进行中 |") + ODD_ROW
        want = board.status_rows(text)
        for name in ("dashboard", "ledger"):
            module = load_without_board(name)
            self.assertEqual(self.timed(lambda: module.status_rows(text)), want, name)
        real = notify._tool
        with mock.patch.object(notify, "_tool", lambda n: (_ for _ in ()).throw(ImportError(n)) if n == "board" else real(n)):
            self.assertEqual(self.timed(lambda: notify._status_rows(text)), want)


class RecentFiles(Temp):
    """dash-recent-files-junction: junctions and symbolic links are not walked into."""

    def link(self, at: Path, target: Path) -> None:
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(target), str(at))
        else:
            os.symlink(target, at, target_is_directory=True)
        self.addCleanup(lambda: os.path.lexists(at) and (os.rmdir(at) if os.name == "nt" else os.unlink(at)))

    def test_links_are_skipped(self):
        outside = self.tmp.parent / (self.tmp.name + "-outside")
        outside.mkdir()
        self.addCleanup(shutil.rmtree, outside, True)
        (outside / "private_notes.txt").write_text("x", encoding="utf-8")
        (self.tmp / "theory").mkdir()
        (self.tmp / "theory" / "proofs.md").write_text("x", encoding="utf-8")
        self.link(self.tmp / "loop", self.tmp)
        self.link(self.tmp / "ext", outside)
        start = time.perf_counter()
        paths = [f["path"] for f in dashboard.recent_files(limit=50)]
        self.assertLess(time.perf_counter() - start, FAST_S)
        self.assertIn("theory/proofs.md", paths)
        self.assertFalse([p for p in paths if p.startswith(("loop/", "ext/")) or "private_notes" in p], paths)

    @unittest.skipUnless(os.name == "nt", "junctions exist only on Windows")
    def test_junctions_are_found_without_isjunction(self):
        """Before Python 3.12 os.path.isjunction does not exist; the reparse tag tells instead."""
        self.link(self.tmp / "loop", self.tmp)
        with mock.patch.object(os.path, "isjunction", None, create=True):
            self.assertTrue(dashboard._linked_dir(str(self.tmp / "loop")))
            self.assertFalse(dashboard._linked_dir(str(self.tmp)))


class Viewer(Temp):
    """dash-viewer-settings-mcp: settings and connector files are not shown."""

    def test_settings_and_mcp_are_refused(self):
        (self.tmp / ".claude").mkdir()
        (self.tmp / ".claude" / "settings.json").write_text("{}", encoding="utf-8")
        (self.tmp / ".mcp.json").write_text('{"mcpServers": {"gh": {"env": {"GITHUB_TOKEN": "ghp_FAKE"}}}}', encoding="utf-8")
        for rel in (".mcp.json", ".claude/settings.json", ".MCP.json"):
            with self.assertRaises(dashboard.Refused, msg=rel) as refused:
                dashboard.file_payload(rel)
            self.assertEqual((refused.exception.code, refused.exception.key), (403, "forbidden"), rel)
        (self.tmp / "notes.md").write_text("ok", encoding="utf-8")
        self.assertEqual(dashboard.file_payload("notes.md")["text"], "ok")


class Port(Temp):
    """dash-port-out-of-range-msg"""

    def run_main(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                code = dashboard.main(list(argv))
            except SystemExit as e:
                code = e.code
        return code, out.getvalue()

    def test_a_port_out_of_range_is_a_usage_error(self):
        for bad in ("70000", "0", "-1", "abc", "65536"):
            code, out = self.run_main("--port", bad)
            self.assertEqual(code, 2, bad)
            self.assertIn("65535", out, bad)
            self.assertNotIn("占用", out, bad)
        self.team(language="en")
        self.assertIn("Port 70000 is not valid", self.run_main("--port", "70000")[1])
        self.assertEqual((dashboard.port_number("1"), dashboard.port_number("65535")), (1, 65535))

    def test_the_busy_message_stays_in_range(self):
        with mock.patch.object(dashboard, "open_server", lambda port, tries=None: (None, port, "busy", None)):
            code, out = self.run_main("--port", "65530")
        self.assertEqual(code, 1)
        self.assertIn("65530 到 65535", out)


class BoardExample(unittest.TestCase):
    """board-help-example-order: the complete example works when copied in order on a fresh project."""

    def test_the_example_runs_in_order(self):
        tmp = Path(tempfile.mkdtemp(prefix="ear-fixboard-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "tools").mkdir()
        for name in ("board.py", "team_config.py"):
            shutil.copy(ROOT / "tools" / name, tmp / "tools" / name)
        (tmp / "STATUS.md").write_text(TEMPLATE, encoding="utf-8")
        block = board.__doc__.split("A complete example")[1].split("The same through")[0]
        lines = [line.strip() for line in block.splitlines()[1:] if line.strip()]
        self.assertGreater(len(lines), 5)
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        for line in lines:
            args = shlex.split(line)
            self.assertEqual(args[:2], ["python", "tools/board.py"], line)
            p = subprocess.run([sys.executable, *args[1:]], cwd=tmp, capture_output=True, env=env, timeout=60)
            self.assertEqual(p.returncode, 0, (line, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")))


class NotifyFixes(Temp):
    """notify F4 (count only what went out) and F5 (the lead's own program and command)."""

    STATUS = TEMPLATE.replace("| 1 文献与新颖性 | ⬜ 未开始 |", "| 1 文献与新颖性 | 🚦 等待用户 |")

    def setUp(self):
        super().setUp()
        for name in ("CONFIG", "_post", "_launch", "_beep", "_spawn", "_now", "_sleep", "_desktop_command"):
            self.addCleanup(setattr, notify, name, getattr(notify, name))
        notify.CONFIG = self.tmp.parent / (self.tmp.name + "-home") / "notify.json"
        self.addCleanup(shutil.rmtree, notify.CONFIG.parent, True)
        self.posts, self.toasts = [], []
        self.clock = [time.mktime((2026, 1, 5, 12, 0, 0, 0, 0, -1))]
        notify._post = lambda url, obj, timeout=8: (self.posts.append((url, obj)), b'{"id":"x","event":"message"}')[1]
        notify._launch = lambda argv, timeout=8: (self.toasts.append(argv), (0, "0"))[1]
        notify._desktop_command = lambda title, body, sound=True, platform=None: ["show", title, body]
        notify._beep = lambda: None
        notify._spawn = lambda args: None
        notify._now = lambda: self.clock[0]
        notify._sleep = lambda seconds: None
        notify.save_channels({"ntfy": {"enabled": True, "topic": "tp-test0123456789abcdef"}})
        (self.tmp / "STATUS.md").write_text(self.STATUS, encoding="utf-8")

    def cli(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = notify.main(list(argv))
        return code, out.getvalue()

    def test_a_held_message_is_not_counted_as_sent(self):
        self.team(language="en", notify={**team_config.defaults()["notify"], "desktop": False})
        self.clock[0] = time.mktime((2026, 1, 5, 2, 0, 0, 0, 0, -1))  # quiet hours
        code, out = self.cli("check")
        self.assertEqual((code, out), (0, "Nothing went out this time.\nIt is quiet hours: the phone message will arrive afterwards.\n"))
        self.assertEqual(self.posts, [])

    def test_zh_and_a_message_that_did_go_out(self):
        self.team(notify={**team_config.defaults()["notify"], "desktop": False})
        self.clock[0] = time.mktime((2026, 1, 5, 2, 0, 0, 0, 0, -1))
        self.assertEqual(self.cli("check")[1], "这次没有发出提醒。\n现在是免打扰时间，手机消息会在之后一起送达。\n")
        self.team()
        (self.tmp / "STATUS.md").write_text(self.STATUS.replace("| 2 理论建模 + 实验方案 | ⬜ 未开始 |",
                                                                "| 2 理论建模 + 实验方案 | 🚦 等待用户 |"), encoding="utf-8")
        self.assertTrue(self.cli("check")[1].startswith("发出了 1 条提醒。"))

    def test_gate_message_names_the_leads_program_and_command(self):
        for lead, via, cmd in (("codex", "Codex CLI", "$next"), ("agy", "Antigravity CLI", "/next"), ("claude", "Claude Code", "/next")):
            for language in ("", "en"):
                self.team(lead=lead, language=language)
                body = notify._gate_text(1, notify.TEXT["en" if language else "zh"], "x")[1]
                self.assertIn(via, body, (lead, language))
                self.assertIn(cmd, body, (lead, language))
                if lead == "codex":
                    self.assertNotIn("/next", body)
                    self.assertNotIn("Claude Code", body)

    def test_an_unreadable_team_file_falls_back_to_claude_code(self):
        (self.tmp / "team.json").write_text("{not json", encoding="utf-8")
        self.assertIn("Claude Code", notify._gate_text(1, notify.TEXT["zh"], "x")[1])


class RefreshHooks(Temp):
    """LC-3, dashboard side: a non-Claude lead's hook files are written again at start when adapt says so."""

    def run_refresh(self, adapt) -> str:
        out = io.StringIO()
        with mock.patch.object(dashboard, "adapt", adapt), contextlib.redirect_stdout(out):
            dashboard.refresh_hooks("zh")
        return out.getvalue()

    def fake(self, stale):
        calls = []
        adapt = types.SimpleNamespace(apply=lambda *a, **k: calls.append("apply"))
        if stale is not None:
            adapt.hooks_stale = stale
        return adapt, calls

    def test_claude_lead_is_left_alone(self):
        adapt, calls = self.fake(lambda: True)
        self.assertEqual(self.run_refresh(adapt), "")
        self.assertEqual(calls, [])

    def test_stale_hooks_are_written_again(self):
        self.team(lead="codex")
        adapt, calls = self.fake(lambda: True)
        out = self.run_refresh(adapt)
        self.assertEqual(calls, ["apply"])
        self.assertIn("重新生成", out)
        self.assertEqual(out.count("\n"), 1)

    def test_fresh_missing_or_failing_check_does_nothing(self):
        self.team(lead="agy")

        def boom():
            raise OSError("x")
        for stale in (lambda: False, None, boom):
            adapt, calls = self.fake(stale)
            self.assertEqual(self.run_refresh(adapt), "")
            self.assertEqual(calls, [])

    def test_a_failing_apply_does_not_stop_the_start(self):
        self.team(lead="codex")
        adapt = types.SimpleNamespace(hooks_stale=lambda: True, apply=lambda *a, **k: (_ for _ in ()).throw(ValueError("x")))
        self.assertEqual(self.run_refresh(adapt), "")


if __name__ == "__main__":
    unittest.main()

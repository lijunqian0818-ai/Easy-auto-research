"""Regression tests for defects found by end-to-end testing of tools/update.py and tools/adapt.py.

    LC-2  a hook whose matcher changed is a replacement of the old line, not a second hook
    LC-3  hooks generated for Codex / Antigravity that name another folder are found and written again
    LC-4  a file replaced because of --overwrite is never listed as one the user never changed
    LC-5  the undo hint says to run adapt.py again when a non-Claude lead's files were regenerated
    LC-6  adapt.py speaks English when team.json says so
    LC-8  update.py's help no longer says that tests are part of the workflow

No network, nothing outside a throw-away folder.

    python -m unittest tests.test_fix_update -v
"""
from __future__ import annotations

import contextlib
import io
import json
import re
import shlex
import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import adapt  # noqa: E402
import team_config  # noqa: E402
import update  # noqa: E402
from test_update import Sandbox, write  # noqa: E402

CJK = re.compile(r"[\u4e00-\u9fff]")


def dashboard_hooks(settings_matcher: str, command: str) -> str:
    return json.dumps({"hooks": {"PostToolUse": [{"matcher": settings_matcher,
                                                  "hooks": [{"type": "command", "command": command}]}]}})


def group_lines(text: str, heading: str) -> list[str]:
    """The file names listed under one heading of the report."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(heading))
    out = []
    for line in lines[start + 1:]:
        if not line.startswith("  "):
            break
        out.append(line.strip())
    return out


class SettingsMatcher(unittest.TestCase):  # LC-2
    HOOK = 'python "${CLAUDE_PROJECT_DIR}/tools/dashboard_hook.py" ; exit 0'

    def test_a_widened_matcher_replaces_the_old_line(self):
        old = dashboard_hooks("Agent|Task|Skill", self.HOOK)
        new = dashboard_hooks("Agent|Task|Skill|Bash", self.HOOK)
        news = update.settings_news(old, new)
        self.assertEqual(news["hooks"], [])  # adding it would record Agent/Task/Skill events twice
        self.assertEqual(news["replace_hooks"], [{"event": "PostToolUse", "matcher": "Agent|Task|Skill|Bash", "old": self.HOOK,
                                                  "old_matcher": "Agent|Task|Skill", "command": self.HOOK}])
        result = {"settings": news, "changes": 0, "up_to_date": False, "add": [], "replace": [], "overwritten": [], "keep": [],
                  "gone": [], "skipped": [], "same": [], "mine": [], "pending": [], "has_record": True}
        saved = update.LANG
        self.addCleanup(setattr, update, "LANG", saved)
        update.LANG = "en"
        self.assertIn("(which matched Agent|Task|Skill)", update.report(result))  # the lead can find the old group
        update.LANG = "zh"
        self.assertIn("原来匹配 Agent|Task|Skill", update.report(result))

    def test_a_line_the_new_version_still_has_is_not_replaced(self):
        both = json.dumps({"hooks": {"PostToolUse": [
            {"matcher": "Agent", "hooks": [{"type": "command", "command": self.HOOK}]},
            {"matcher": "Bash", "hooks": [{"type": "command", "command": self.HOOK}]}]}})
        news = update.settings_news(dashboard_hooks("Agent", self.HOOK), both)
        self.assertEqual(news["replace_hooks"], [])
        self.assertEqual(news["hooks"], [{"event": "PostToolUse", "matcher": "Bash", "command": self.HOOK}])

    def test_an_unchanged_matcher_is_not_mentioned(self):
        news = update.settings_news(dashboard_hooks("X", "python tools/dashboard_hook.py"), dashboard_hooks("X", self.HOOK))
        self.assertEqual(news["replace_hooks"][0]["old_matcher"], "X")
        result = {"settings": news, "changes": 0, "up_to_date": False, "add": [], "replace": [], "overwritten": [], "keep": [],
                  "gone": [], "skipped": [], "same": [], "mine": [], "pending": [], "has_record": True}
        self.assertNotIn("原来匹配", update.report(result))


class HooksStale(Sandbox):  # LC-3
    def setUp(self):
        super().setUp()
        saved = adapt.inventory.skills
        adapt.inventory.skills = lambda: []  # never look at the skills installed on this computer
        self.addCleanup(setattr, adapt.inventory, "skills", saved)

    def hook_file(self, root: Path, rel: str, path: str, marked: bool = True) -> None:
        command = f'python "{path}" --host codex' + (f' --note "{adapt.MARK}"' if marked else "")
        write(root, {rel: json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": command}]}]}})})

    def test_hooks_stale_reads_only_generated_files(self):
        adapt.ROOT = self.project
        self.assertFalse(adapt.hooks_stale())  # nothing generated
        here = (self.project / "tools" / "dashboard_hook.py").as_posix()
        elsewhere = (self.tmp / "old place" / "tools" / "dashboard_hook.py").as_posix()
        for rel in adapt.HOOK_FILES:
            self.hook_file(self.project, rel, here)
            self.assertFalse(adapt.hooks_stale(), rel)
            self.hook_file(self.project, rel, elsewhere)
            self.assertTrue(adapt.hooks_stale(), rel)
            self.hook_file(self.project, rel, elsewhere, marked=False)  # written by the user: never ours to judge
            self.assertFalse(adapt.hooks_stale(), rel)
            write(self.project, {rel: "{ broken " + adapt.MARK})  # ours but damaged: writing it again repairs it
            self.assertTrue(adapt.hooks_stale(), rel)
            (self.project / rel).unlink()

    def test_a_copied_project_gets_its_hooks_back(self):
        write(self.project, {"team.json": json.dumps({"lead": "codex", "language": "en"})})
        update.apply(self.v2)  # generates .codex/hooks.json for this folder
        copy = self.tmp / "copy of the project"
        shutil.copytree(self.project, copy)
        update.ROOT = copy
        plan = update.plan(self.v2)
        self.assertEqual((plan["changes"], plan["relink"], plan["up_to_date"]), (0, "codex", False))
        self.assertIn("still point at another folder", update.report(plan))
        result = update.apply(self.v2)  # nothing else changed, the hooks are written again all the same
        self.assertTrue(result["adapt"]["ok"], result["adapt"])
        self.assertIn(".codex/hooks.json", result["adapt"]["written"])
        commands = re.findall(r'python \\"([^"\\]+)\\"', (copy / ".codex" / "hooks.json").read_text(encoding="utf-8"))
        self.assertTrue(commands)
        for path in commands:
            self.assertEqual(Path(path).resolve(), (copy / "tools" / "dashboard_hook.py").resolve())
        again = update.plan(self.v2)
        self.assertEqual((again["relink"], again["up_to_date"]), ("", True))
        update.ROOT = self.project  # the original was left alone
        self.assertEqual(update.plan(self.v2)["relink"], "")

    def test_a_claude_lead_is_never_relinked(self):
        self.hook_file(self.project, ".codex/hooks.json", (self.tmp / "elsewhere" / "dashboard_hook.py").as_posix())
        self.assertEqual(update.plan(self.v2)["relink"], "")  # no team.json: the lead is Claude


class Report(Sandbox):  # LC-4, LC-5
    def setUp(self):
        super().setUp()
        saved = update.LANG
        self.addCleanup(setattr, update, "LANG", saved)

    def test_an_overwritten_file_is_not_under_never_changed(self):
        write(self.project, {"CLAUDE.md": "# rules v1\nmine\n"})
        for lang in ("en", "zh"):
            update.LANG = lang
            text = update.report(update.plan(self.v2, overwrite=True))
            never = group_lines(text, update.TEXT[lang]["replace"][0])
            self.assertNotIn("CLAUDE.md", never)
            self.assertIn("tools/helper.py", never)
            self.assertEqual(group_lines(text, update.TEXT[lang]["overwritten"][0]), ["CLAUDE.md"])
        result = update.apply(self.v2, overwrite=True)
        self.assertIn("CLAUDE.md", result["replace"])  # the result itself is unchanged
        self.assertNotIn("CLAUDE.md", group_lines(update.report(result), update.TEXT["zh"]["replace"][1]))

    def test_undo_hint_names_adapt_for_another_lead(self):
        saved = adapt.inventory.skills
        adapt.inventory.skills = lambda: []
        self.addCleanup(setattr, adapt.inventory, "skills", saved)
        write(self.project, {"team.json": json.dumps({"lead": "codex", "language": "en"})})
        result = update.apply(self.v2)
        lines = update.report(result).splitlines()
        i = next(i for i, line in enumerate(lines) if "savepoint.py restore" in line)
        self.assertEqual(shlex.split(lines[i][lines[i].index("savepoint.py"):])[-1], "--yes")  # still one command to paste
        self.assertIn("tools/adapt.py", lines[i + 1])
        self.assertIn("codex", lines[i + 1])

    def test_no_adapt_hint_for_claude(self):
        result = update.apply(self.v2)
        self.assertNotIn("adapt.py", update.report(result))


class AdaptLanguage(Sandbox):  # LC-6
    def run_adapt(self, language: str) -> str:
        saved = adapt.inventory.skills
        adapt.inventory.skills = lambda: []
        self.addCleanup(setattr, adapt.inventory, "skills", saved)
        write(self.project, {"team.json": json.dumps({"lead": "codex", "language": language,
                                                      "skills": {"equipped": ["someone:plugin-skill"]}})})
        adapt.ROOT = team_config.ROOT = self.project
        team_config.PATH = self.project / "team.json"
        before = sorted(p.relative_to(self.project).as_posix() for p in self.project.rglob("*"))
        out = io.StringIO()
        argv = sys.argv
        sys.argv = ["adapt.py", "--dry-run"]
        try:
            with contextlib.redirect_stdout(out):
                self.assertEqual(adapt.main(), 0)
        finally:
            sys.argv = argv
        self.assertEqual(sorted(p.relative_to(self.project).as_posix() for p in self.project.rglob("*")), before)
        return out.getvalue()

    def test_english(self):
        text = self.run_adapt("en")
        self.assertIn("Lead: codex", text)
        self.assertIn("will write  AGENTS.md", text)
        self.assertIn("Note: To start:", text)
        self.assertIn("someone:plugin-skill", text)
        self.assertIsNone(CJK.search(text), text)

    def test_chinese_stays_the_default(self):
        text = self.run_adapt("zh")
        self.assertIn("组长：codex", text)
        self.assertIn("会写入  AGENTS.md", text)
        self.assertIn("注意：启动方式", text)


class Help(unittest.TestCase):  # LC-8
    def test_help_does_not_promise_tests(self):
        line = next(line for line in update.__doc__.splitlines() if "What it does with each file" in line)
        self.assertNotIn("tests", line)
        self.assertIn("tools", line)


if __name__ == "__main__":
    unittest.main()

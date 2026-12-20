"""Regression tests for fixes found by end-to-end testing: making a project, the desktop shortcut,
team_config's command line, and the README's direct-download steps.

    python -m unittest tests.test_fix_create
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import make_shortcut  # noqa: E402
import new_project  # noqa: E402
import team_config  # noqa: E402


def run(func, *args):
    """Call func(*args) and return (exit code, stdout, stderr); argparse's exits count as codes."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = func(*args)
        except SystemExit as e:
            code = e.code
    return code, out.getvalue(), err.getvalue()


class Temp(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="ear-fix-create-"))
        self.addCleanup(shutil.rmtree, self.base, True)
        # every module that reads team.json looks at a throw-away one, never this repository's
        saved = (team_config.PATH, team_config.ROOT)
        self.addCleanup(lambda: (setattr(team_config, "PATH", saved[0]), setattr(team_config, "ROOT", saved[1])))
        team_config.PATH, team_config.ROOT = self.base / "team.json", self.base


class NestedProject(Temp):
    """LC-1: a project inside another project (or inside a copy of the workflow) is refused."""

    def test_a_project_inside_another_project_is_refused(self):
        outer = self.base / "outer"
        new_project.create(outer)
        self.assertTrue((outer / ".workflow.json").is_file())
        for inner in (outer / "inner", outer / "literature" / "deep" / "inner"):
            with self.assertRaises(ValueError) as caught:
                new_project.create(inner)
            self.assertIn(str(outer.resolve()), str(caught.exception))
            self.assertFalse(inner.exists())
        new_project.create(self.base / "beside")  # next to it is fine
        self.assertTrue((self.base / "beside" / ".workflow.json").is_file())

    def test_a_project_inside_a_copy_of_the_template_is_refused(self):
        template = self.base / "Easy-auto-research-main"
        (template / "tools").mkdir(parents=True)
        (template / "CLAUDE.md").write_text("rules\n", encoding="utf-8")
        (template / "tools" / "dashboard.py").write_text("\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            new_project.create(template / "my-research")
        self.assertFalse((template / "my-research").exists())

    def test_main_says_it_in_one_plain_sentence(self):
        outer = self.base / "outer"
        new_project.create(outer)
        code, _, err = run(new_project.main, [str(outer / "inner"), "--lang", "en"])
        self.assertEqual(code, 1)
        self.assertIn("is already a research project", err)
        self.assertNotIn("Traceback", err)


class WindowsNames(Temp):
    """LC-7: a folder name Windows cannot make gets one plain sentence, not a raw OS error."""

    def test_bad_names_are_found(self):
        for path in ("bad|name", "./x:y", "a/b?c", "x*", 'say"hi', "<a>", "trail ", "trail.", "C:/ok/trail ",
                     "../ok/bad|name", "tab\tname"):
            self.assertIsNotNone(new_project.bad_windows_name(path), path)
        for path in ("../my-research", "C:/Users/x/研究 my idea", "D:\\研究\\new idea", "C:foo", ".", "..",
                     "\\\\server\\share\\project", "a/./b", "v1.2-run"):
            self.assertIsNone(new_project.bad_windows_name(path), path)
        self.assertEqual(new_project.bad_windows_name("ok/bad|name/more"), "bad|name")

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_create_refuses_before_touching_the_disk(self):
        for name in ("bad|name", "x?y", "trail ", "dot."):
            dest = self.base / name
            code, out, err = run(new_project.main, [str(dest), "--lang", "en"])
            self.assertEqual(code, 1, name)
            self.assertIn("Folder names on Windows cannot contain", err)
            self.assertNotIn("WinError", err)
            self.assertNotIn("Errno", err)
            self.assertEqual(out, "")
        code, _, err = run(new_project.main, [str(self.base / "x?y"), "--lang", "zh"])
        self.assertIn("Windows 的文件夹名不能含有", err)
        self.assertEqual(sorted(p.name for p in self.base.iterdir()), [])  # nothing left behind


class LanguageIsRecorded(Temp):
    """F5: --lang is saved as the new project's language; without it no team.json is written."""

    def test_lang_writes_team_json(self):
        for lang in ("en", "zh"):
            dest = self.base / f"proj-{lang}"
            code, out, _ = run(new_project.main, [str(dest), "--lang", lang])
            self.assertEqual(code, 0)
            data = json.loads((dest / "team.json").read_text(encoding="utf-8"))
            self.assertEqual(data["language"], lang)
            cfg, problems = team_config.clean(data)
            self.assertEqual(problems, [])
            self.assertEqual({k: v for k, v in cfg.items() if k != "language"},
                             {k: v for k, v in team_config.defaults().items() if k != "language"})
            # team.json is the user's setting, not part of the workflow an update keeps in step
            record = json.loads((dest / ".workflow.json").read_text(encoding="utf-8"))
            self.assertNotIn("team.json", record["files"])
        self.assertFalse(team_config.PATH.exists())  # the throw-away project's own file was never touched

    def test_no_lang_no_team_json(self):
        dest = self.base / "plain"
        new_project.create(dest)
        self.assertFalse((dest / "team.json").exists())

    def test_save_to_another_path(self):
        target = self.base / "other" / "team.json"
        target.parent.mkdir()
        team_config.save({"language": "en"}, target)
        self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["language"], "en")
        self.assertFalse(team_config.PATH.exists())
        self.assertFalse(target.with_suffix(".json.tmp").exists())


class TeamConfigHelp(Temp):
    """F4 / team-config-help: --help prints usage and creates nothing; there is no setter by design."""

    def test_help_creates_nothing(self):
        code, out, _ = run(team_config.main, ["--help"])
        self.assertEqual(code, 0)
        self.assertIn("usage", out.lower())
        self.assertIn("dashboard", out)
        self.assertFalse(team_config.PATH.exists())

    def test_unknown_arguments_create_nothing(self):
        code, _, err = run(team_config.main, ["set", "language", "en"])
        self.assertEqual(code, 2)
        self.assertIn("unrecognized arguments", err)
        self.assertFalse(team_config.PATH.exists())

    def test_no_arguments_still_prints_and_creates(self):
        code, out, _ = run(team_config.main, [])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["lead"], "claude")
        self.assertTrue(team_config.PATH.is_file())

    def test_help_from_the_command_line_has_no_side_effects(self):
        # a copy of the tool in a fresh folder, so the real project's team.json is never in play
        tools = self.base / "proj" / "tools"
        tools.mkdir(parents=True)
        shutil.copy(ROOT / "tools" / "team_config.py", tools / "team_config.py")
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        p = subprocess.run([sys.executable, str(tools / "team_config.py"), "--help"], capture_output=True,
                           text=True, encoding="utf-8", env=env, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("usage", p.stdout.lower())
        self.assertFalse((self.base / "proj" / "team.json").exists())


class Shortcut(Temp):
    """F1: make_shortcut.py takes --help, rejects unknown arguments, and never silently replaces
    a desktop shortcut that opens another project."""

    def setUp(self):
        super().setUp()
        self.bat = self.base / "启动面板.bat"
        self.bat.write_text("@echo off\n", encoding="utf-8")
        self.calls: list = []
        self.existing: tuple[bool, str | None] = (False, "")
        saved = {name: getattr(make_shortcut, name) for name in ("TARGET", "ROOT", "existing_target", "write_shortcut", "subprocess")}
        self.addCleanup(lambda: [setattr(make_shortcut, k, v) for k, v in saved.items()])
        make_shortcut.TARGET, make_shortcut.ROOT = self.bat, self.base

        class NoSubprocess:  # nothing in these tests may reach PowerShell or the real desktop
            @staticmethod
            def run(*a, **k):
                raise AssertionError("tried to run a program")
        make_shortcut.subprocess = NoSubprocess
        make_shortcut.existing_target = lambda: self.existing

        def write():
            self.calls.append("write")
            return subprocess.CompletedProcess([], 0, "ok", "")
        make_shortcut.write_shortcut = write

    def test_help_and_wrong_arguments_change_nothing(self):
        code, out, _ = run(make_shortcut.main, ["--help"])
        self.assertEqual(code, 0)
        self.assertIn("--force", out)
        code, _, err = run(make_shortcut.main, ["--bogus"])
        self.assertEqual(code, 2)
        self.assertEqual(self.calls, [])

    @unittest.skipIf(os.name == "nt", "not Windows only")
    def test_other_systems_get_one_sentence(self):
        code, _, err = run(make_shortcut.main, [])
        self.assertEqual(code, 1)
        self.assertIn("start_dashboard.sh", err)
        self.assertEqual(self.calls, [])

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_a_shortcut_for_another_project_is_kept_unless_forced(self):
        team_config.save({"language": "en"})
        self.existing = (True, "C:\\Somewhere\\other project\\启动面板.bat")
        code, _, err = run(make_shortcut.main, [])
        self.assertEqual(code, 1)
        self.assertIn("other project", err)
        self.assertIn("--force", err)
        self.assertEqual(self.calls, [])
        code, out, _ = run(make_shortcut.main, ["--force"])
        self.assertEqual((code, self.calls), (0, ["write"]))
        self.assertIn("Made the desktop shortcut", out)

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_own_or_missing_shortcut_is_written(self):
        for existing in ((False, ""), (True, str(self.bat).upper()), (True, "")):
            self.calls.clear()
            self.existing = existing
            code, _, _ = run(make_shortcut.main, [])
            self.assertEqual((code, self.calls), (0, ["write"]), existing)

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_unreadable_shortcut_is_kept(self):
        self.existing = (True, None)
        code, _, err = run(make_shortcut.main, [])
        self.assertEqual((code, self.calls), (1, []))
        self.assertIn("--force", err)

    def test_existing_target_reads_powershell_output(self):
        make_shortcut.existing_target = type(self).real_existing_target
        for rc, stdout, want in ((0, "NONE\r\n", (False, "")),
                                 (0, "EXISTS:C:\\x\\启动面板.bat\r\n", (True, "C:\\x\\启动面板.bat")),
                                 (1, "", (True, None)), (0, "garbage", (True, None))):
            class Fake:
                @staticmethod
                def run(*a, **k):
                    return subprocess.CompletedProcess([], rc, stdout, "")
            make_shortcut.subprocess = Fake
            self.assertEqual(make_shortcut.existing_target(), want)

    real_existing_target = staticmethod(make_shortcut.existing_target)


class ReadmeDirectRoute(unittest.TestCase):
    """F6: the direct-download route makes the project first, explains the download and '../',
    and has the same steps in both languages."""

    def section(self, name: str, start: str) -> str:
        text = (ROOT / name).read_text(encoding="utf-8")
        part = text[text.index(start):]
        return part[:part.index("\n## ")]

    def test_new_project_comes_before_the_idea_in_both_languages(self):
        for name, start in (("README.md", "**也可以直接下载：**"), ("README.en.md", "**Or download it directly:**")):
            sec = self.section(name, start)
            self.assertIn("Download ZIP", sec, name)
            self.assertIn("../", sec, name)
            self.assertLess(sec.index("new_project.py"), sec.index("00_idea/idea.md"), name)
            self.assertLess(sec.index("new_project.py"), sec.index("/kickoff"), name)
            steps = [line for line in sec.splitlines() if line[:2] in {f"{i}." for i in range(1, 10)}]
            self.assertEqual(len(steps), 6, name)


if __name__ == "__main__":
    unittest.main()

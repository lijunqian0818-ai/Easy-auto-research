"""Tests for tools/update.py, the record that tools/new_project.py writes, and the plugin files.

No network (the download is replaced by a canned zip) and no model. Every test works in a
throw-away folder whose name has spaces and Chinese characters in it.

    python -m unittest tests.test_update -v
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import stat
import sys
import tempfile
import unittest
import urllib.error
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import adapt  # noqa: E402
import new_project  # noqa: E402
import savepoint  # noqa: E402
import team_config  # noqa: E402
import update  # noqa: E402

SETTINGS_V1 = {"permissions": {"allow": ["Bash(python tools/ask_reviewer.py *)"]},
               "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "python hook.py"}]}]}}
SETTINGS_V2 = {"permissions": {"allow": ["Bash(python tools/ask_reviewer.py *)", "Bash(python tools/board.py *)"]},
               "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "python hook.py"}]}],
                         "PostToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "python notify.py"}]}]},
               "env": {"A": "1"}}
# what the research and the settings of one computer look like in a project that is in use
RESEARCH = {"00_idea/idea.md": "MY IDEA 我的想法\n", "literature/notes.md": "notes\n", "theory/proofs.md": "proof\n",
            "experiments/PLAN.md": "plan\n", "experiments/src/myexp/run.py": "print('mine')\n",
            "experiments/results/e1/u1/result.json": "{\"loss\": 0.1}\n", "paper/main.tex": "\\section{Mine}\n",
            "reviews/raw/r1.md": "review\n", "resources/approved.txt": "github:me/mine\n", "STATUS.md": "# MY STATUS\n",
            "team.json": "{\"lead\": \"claude\", \"language\": \"zh\"}\n", "BOARD.json": "{\"mine\": true}\n",
            ".dashboard/events.jsonl": "{}\n", ".savepoints/old.txt": "kept\n",
            ".claude/settings.local.json": "{\"mine\": 1}\n", ".claude/skills/mine/SKILL.md": "my skill\n"}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(text.encode("utf-8"))


def snapshot(root: Path, skip: tuple[str, ...] = ()) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*"))
            if p.is_file() and not p.relative_to(root).as_posix().startswith(skip)}


def unlock(root: Path) -> None:
    for folder, _, names in os.walk(root):
        for name in names:
            try:
                os.chmod(os.path.join(folder, name), stat.S_IWRITE | stat.S_IREAD)
            except OSError:
                pass


class Sandbox(unittest.TestCase):
    """A made-up copy of the workflow (version 1), a newer one (version 2), and a project made from version 1."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ear-upd-")) / "研究 项目 with spaces"
        self.tmp.mkdir()
        self.addCleanup(shutil.rmtree, self.tmp.parent, True)
        self.addCleanup(unlock, self.tmp.parent)
        self._saved = [(new_project, "ROOT", new_project.ROOT), (new_project, "TEMPLATES", new_project.TEMPLATES),
                       (update, "ROOT", update.ROOT), (update, "fetch", update.fetch), (savepoint, "ROOT", savepoint.ROOT),
                       (savepoint, "save", savepoint.save), (adapt, "ROOT", adapt.ROOT), (adapt, "apply", adapt.apply),
                       (team_config, "ROOT", team_config.ROOT), (team_config, "PATH", team_config.PATH)]
        self._savepoint_module = sys.modules["savepoint"]
        self.v1 = self.tmp / "流程 v1"
        write(self.v1, {
            "CLAUDE.md": "# rules v1\n", "README.md": "readme v1\n", ".gitignore": "*.pyc\n",
            ".claude/settings.json": json.dumps(SETTINGS_V1, indent=2) + "\n",
            ".claude/agents/researcher.md": "researcher v1\n", ".claude/commands/kickoff.md": "kickoff v1\n",
            "tools/new_project.py": (ROOT / "tools" / "new_project.py").read_text(encoding="utf-8"),
            "tools/dashboard.py": "print('dashboard v1')\n", "tools/team_config.py": "# v1\n", "tools/helper.py": "A = 1\n",
            "tools/keep.py": "K = 1\n", "tools/old.py": "OLD = 1\n", "tools/templates/STATUS.md": "# status template\n",
            "tools/templates/00_idea/idea.md": "write your idea here\n", "tests/test_x.py": "# test v1\n",
            "experiments/src/_template/run.py": "print('template v1')\n",
            # a template repository also holds these; a project must never get them from an update
            "STATUS.md": "TEMPLATE STATUS\n", "team.json": "{}\n", "00_idea/idea.md": "TEMPLATE IDEA\n", "BOARD.json": "{}\n",
            "paper/main.tex": "TEMPLATE PAPER\n", ".claude/settings.local.json": "{}\n", ".claude/skills/mine/SKILL.md": "theirs\n",
            "experiments/src/myexp/run.py": "print('theirs')\n", ".claude-plugin/plugin.json": "{}\n", "skills/new/SKILL.md": "x\n",
            ".savepoints/x.zip": "not a zip\n", ".dashboard/events.jsonl": "theirs\n",
        })
        self.v2 = self.tmp / "流程 v2"
        shutil.copytree(self.v1, self.v2)
        write(self.v2, {"CLAUDE.md": "# rules v2\n", "tools/dashboard.py": "print('dashboard v2')\n", "tools/helper.py": "A = 2\n",
                        "tools/brand_new.py": "NEW = 1\n", "experiments/src/_template/run.py": "print('template v2')\n",
                        ".claude/settings.json": json.dumps(SETTINGS_V2, indent=2) + "\n"})
        (self.v2 / "tools" / "old.py").unlink()
        self.project = self.tmp / "我的 研究 project"
        self.make_project(self.project, self.v1)
        update.ROOT = self.project

    def tearDown(self):
        for module, name, value in self._saved:
            setattr(module, name, value)
        sys.modules["savepoint"] = self._savepoint_module
        update.cleanup()

    def make_project(self, dest: Path, source: Path) -> None:
        new_project.ROOT, new_project.TEMPLATES = source, source / "tools" / "templates"
        try:
            new_project.create(dest)
        finally:
            new_project.ROOT, new_project.TEMPLATES = self._saved[0][2], self._saved[1][2]

    def record(self) -> dict:
        return json.loads((self.project / ".workflow.json").read_text(encoding="utf-8"))

    def run_main(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = update.main(list(args))
        return code, out.getvalue(), err.getvalue()


class NewProjectRecord(Sandbox):
    def test_real_workflow_is_copied_with_a_record_and_without_what_is_not_part_of_it(self):
        dest = self.tmp / "从真的流程 建的 project"
        new_project.create(dest)
        record = json.loads((dest / ".workflow.json").read_text(encoding="utf-8"))
        self.assertEqual(record["source"], "easy-auto-research")
        self.assertIsInstance(record["installed"], float)
        self.assertEqual(record["commit"], new_project.git_commit(ROOT))
        self.assertTrue(re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}|", record["commit"]))
        files = record["files"]
        self.assertEqual(sorted(files), sorted(new_project.workflow_files(dest)))
        for rel, digest in files.items():
            self.assertEqual(digest, sha((dest / rel).read_bytes()), rel)
            self.assertEqual(digest, sha((ROOT / rel).read_bytes()), rel)
            self.assertNotIn("__pycache__", rel)
        for rel in ("CLAUDE.md", "tools/update.py", "tools/new_project.py", "tools/savepoint.py",
                    ".claude/agents/researcher.md", ".claude/commands/kickoff.md", ".claude/settings.json",
                    "experiments/src/_template/run.py"):
            self.assertIn(rel, files)
        # the template's own tests and CI are not part of a research project: they would fail once research starts
        for rel in (".claude-plugin", "skills", "BOARD.json", ".savepoints", ".dashboard", "team.json", ".git",
                    ".claude/settings.local.json", ".claude/skills", "tests", ".github"):
            self.assertFalse((dest / rel).exists(), rel)
        self.assertFalse([rel for rel in files if rel.startswith(("tests/", ".github/"))])
        for rel in files:  # only the workflow is recorded: no research, no state, not the record itself
            self.assertFalse(rel.startswith(("00_idea/", "literature/", "paper/", "reviews/", "resources/", "theory/", "skills/",
                                             ".claude-plugin/")) or rel in ("STATUS.md", ".workflow.json", "team.json"), rel)
        self.assertTrue((dest / "resources" / "skills_inbox" / ".gitkeep").is_file())
        self.assertTrue((dest / "STATUS.md").is_file())

    def test_read_only_source_without_git_gives_an_editable_project(self):
        for path in self.v1.rglob("*"):
            if path.is_file():
                os.chmod(path, stat.S_IREAD)
        dest = self.tmp / "只读 来源 project"
        self.make_project(dest, self.v1)
        record = json.loads((dest / ".workflow.json").read_text(encoding="utf-8"))
        self.assertEqual(record["commit"], "")  # no .git folder to read
        self.assertEqual(record["files"]["tools/helper.py"], sha(b"A = 1\n"))
        for rel in ("CLAUDE.md", "tools/helper.py", "00_idea/idea.md", ".claude/settings.json"):
            self.assertTrue(os.access(dest / rel, os.W_OK), rel)
            (dest / rel).write_text("edited\n", encoding="utf-8")  # must not raise
        for rel in ("team.json", "BOARD.json", ".claude-plugin", "skills", ".savepoints", ".dashboard", "paper/main.tex"):
            self.assertFalse((dest / rel).exists(), rel)
        self.assertEqual((dest / "00_idea" / "idea.md").read_text(encoding="utf-8"), "edited\n")

    def test_incomplete_source_makes_nothing(self):
        (self.v1 / ".claude" / "settings.json").unlink()
        dest = self.tmp / "half"
        with self.assertRaises(ValueError):
            self.make_project(dest, self.v1)
        self.assertFalse(dest.exists())

    def test_plugin_version_is_taken_from_the_cache_folder_name(self):
        for name, version in (("0123456789ab", "0123456789ab"), ("1.4.2", "1.4.2"), ("v3.0.1-beta", "v3.0.1-beta"),
                              ("a" * 40, "a" * 40), ("unknown", ""), ("流程 v1", ""), ("easy-research", ""), ("x1.2", "")):
            cache = self.tmp / "cache" / name
            shutil.copytree(self.v1, cache)
            self.assertEqual(new_project.plugin_version(cache), version, name)
            dest = self.tmp / f"from {name}"
            self.make_project(dest, cache)
            record = json.loads((dest / ".workflow.json").read_text(encoding="utf-8"))
            self.assertEqual((record["commit"], record["plugin_version"]), ("", version), name)
            shutil.rmtree(cache)
        with_git = self.tmp / "cache" / "0123456789ab"
        shutil.copytree(self.v1, with_git)
        write(with_git, {".git/HEAD": "ref: refs/heads/main\n", ".git/refs/heads/main": "1" * 40 + "\n"})
        self.assertEqual(new_project.plugin_version(with_git), "")  # a real commit says more than a folder name

    def test_commit_is_read_from_the_git_folder_as_text(self):
        git = self.v1 / ".git"
        one, two = "1" * 40, "2" * 40
        write(self.v1, {".git/HEAD": "ref: refs/heads/main\n", ".git/refs/heads/main": one + "\n"})
        self.assertEqual(new_project.git_commit(self.v1), one)
        (git / "refs" / "heads" / "main").unlink()
        write(self.v1, {".git/packed-refs": f"# pack-refs with: peeled\n{two} refs/heads/main\n{one} refs/heads/other\n"})
        self.assertEqual(new_project.git_commit(self.v1), two)
        write(self.v1, {".git/HEAD": one + "\n"})  # a checked-out commit
        self.assertEqual(new_project.git_commit(self.v1), one)
        for bad in ("ref: ../../outside\n", "ref: refs/heads/../../x\n", "rubbish\n", ""):
            write(self.v1, {".git/HEAD": bad})
            self.assertEqual(new_project.git_commit(self.v1), "")
        self.assertEqual(new_project.git_commit(self.v2 / "nowhere"), "")


class Update(Sandbox):
    def test_plan_changes_nothing_and_apply_adds_replaces_and_keeps(self):
        write(self.project, {"tools/dashboard.py": "print('my own dashboard')\n", "tools/keep.py": "K = 'mine'\n"})
        before = snapshot(self.project)
        plan = update.plan(self.v2)
        self.assertEqual(snapshot(self.project), before)  # a plan writes nothing, not even a save point
        self.assertEqual(plan["add"], ["tools/brand_new.py"])
        self.assertEqual(plan["replace"], [".claude/settings.json", "CLAUDE.md", "experiments/src/_template/run.py", "tools/helper.py"])
        self.assertEqual(plan["keep"], ["tools/dashboard.py"])
        self.assertEqual(plan["new_copies"], ["tools/dashboard.py.new"])
        self.assertEqual(plan["pending"], ["tools/dashboard.py.new"])
        self.assertEqual(plan["mine"], ["tools/keep.py"])  # changed by the user, nothing new in the source
        self.assertEqual(plan["gone"], ["tools/old.py"])
        self.assertIn("README.md", plan["same"])
        self.assertTrue(plan["has_record"])
        self.assertEqual(plan["changes"], 6)
        self.assertFalse(plan["up_to_date"])

        result = update.apply(self.v2)
        self.assertEqual(result["failed"], [])
        self.assertEqual((self.project / "tools" / "brand_new.py").read_bytes(), b"NEW = 1\n")
        self.assertEqual((self.project / "CLAUDE.md").read_bytes(), b"# rules v2\n")
        self.assertEqual((self.project / "tools" / "helper.py").read_bytes(), b"A = 2\n")
        self.assertEqual((self.project / "experiments" / "src" / "_template" / "run.py").read_bytes(), b"print('template v2')\n")
        self.assertEqual((self.project / "tools" / "dashboard.py").read_bytes(), b"print('my own dashboard')\n")
        self.assertEqual((self.project / "tools" / "dashboard.py.new").read_bytes(), b"print('dashboard v2')\n")
        self.assertEqual((self.project / "tools" / "keep.py").read_bytes(), b"K = 'mine'\n")
        self.assertFalse((self.project / "tools" / "keep.py.new").exists())
        self.assertEqual((self.project / "tools" / "old.py").read_bytes(), b"OLD = 1\n")  # reported, never deleted
        self.assertFalse(list(self.project.rglob("*.tmp")))
        record = self.record()
        self.assertEqual(record["files"]["tools/helper.py"], sha(b"A = 2\n"))
        self.assertEqual(record["files"]["tools/brand_new.py"], sha(b"NEW = 1\n"))
        self.assertEqual(record["files"]["tools/dashboard.py"], sha(b"print('dashboard v2')\n"))  # the version offered
        self.assertEqual(record["files"]["tools/keep.py"], sha(b"K = 1\n"))
        self.assertIn("tools/old.py", record["files"])
        self.assertIn("updated", record)
        self.assertLessEqual(record["installed"], record["updated"])

        # the save point was made, and holds the files as they were before
        self.assertTrue(result["savepoint"])
        with zipfile.ZipFile(result["savepoint_zip"]) as zf:
            self.assertEqual(zf.read("tools/helper.py"), b"A = 1\n")
            self.assertEqual(zf.read("CLAUDE.md"), b"# rules v1\n")
        self.assertEqual(Path(result["savepoint_zip"]).parent, self.project / ".savepoints")

        # a second run has nothing to do and makes no further save point
        again = update.apply(self.v2)
        self.assertEqual((again["changes"], again["savepoint"], again["keep"]), (0, None, []))
        self.assertEqual(again["pending"], ["tools/dashboard.py.new"])  # still waiting to be merged
        self.assertIn("tools/dashboard.py.new", update.report(again))
        self.assertTrue(again["up_to_date"])
        self.assertEqual(len(list((self.project / ".savepoints").glob("*.zip"))), 1)
        self.assertEqual((self.project / "tools" / "dashboard.py").read_bytes(), b"print('my own dashboard')\n")

        # the user takes the new version: the leftover .new copy is tidied away, the file is the workflow's again
        shutil.copyfile(self.project / "tools" / "dashboard.py.new", self.project / "tools" / "dashboard.py")
        merged = update.apply(self.v2)
        self.assertEqual(merged["stale"], ["tools/dashboard.py.new"])
        self.assertFalse((self.project / "tools" / "dashboard.py.new").exists())
        self.assertEqual(self.record()["files"]["tools/dashboard.py"], sha(b"print('dashboard v2')\n"))

    def test_research_and_settings_of_this_computer_are_never_touched(self):
        write(self.project, RESEARCH)
        # a source whose file lists were tampered with (or are simply wrong) still cannot reach the research
        text = (self.v2 / "tools" / "new_project.py").read_text(encoding="utf-8")
        text = text.replace('FILES = [', 'FILES = ["STATUS.md", "team.json", "BOARD.json", "../outside.txt", "paper/main.tex", '
                                        '".claude/settings.local.json", ".workflow.json", ', 1)
        text = text.replace('FOLDERS = [', 'FOLDERS = ["00_idea", "experiments", ".claude/skills", ".savepoints", ".dashboard", "..", ', 1)
        (self.v2 / "tools" / "new_project.py").write_text(text, encoding="utf-8")
        write(self.tmp, {"outside.txt": "must stay\n"})
        before = snapshot(self.project)
        result = update.apply(self.v2)
        after = snapshot(self.project)
        for rel, data in before.items():
            if rel in RESEARCH:
                self.assertEqual(after[rel], data, rel)  # byte for byte
        self.assertEqual((self.tmp / "outside.txt").read_bytes(), b"must stay\n")
        for rel in ("STATUS.md", "team.json", "BOARD.json", "paper/main.tex", "00_idea/idea.md", "experiments/src/myexp/run.py",
                    ".claude/skills/mine/SKILL.md", ".claude/settings.local.json", ".dashboard/events.jsonl"):
            self.assertIn(rel, result["skipped"])
        changed = {rel for rel in after if after[rel] != before.get(rel)}
        self.assertTrue(changed)
        for rel in changed:  # everything that was written is a workflow file, the record, or the save point
            self.assertTrue(rel.startswith(("tools/", ".claude/settings.json", "experiments/src/_template/", ".savepoints/2"))
                            or rel in ("CLAUDE.md", ".workflow.json"), rel)
        self.assertEqual((self.project / "experiments" / "src" / "_template" / "run.py").read_bytes(), b"print('template v2')\n")
        for rel in ("00_idea/x", "paper/main.tex", "STATUS.md", "status.md", "Team.json", "BOARD.json", "EXPERIMENTS/results/a",
                    ".claude/skills/a/SKILL.md", ".claude/settings.local.json", ".workflow.json", "reviews/raw/x.md",
                    "resources/approved.txt", "literature/a.md", "theory/a.md", ".savepoints/a.zip", ".dashboard/x", "experiments./x"):
            self.assertTrue(update.protected(rel), rel)
        for rel in ("experiments/src/_template/run.py", "tools/update.py", "CLAUDE.md", ".claude/settings.json", ".claude/agents/a.md"):
            self.assertFalse(update.protected(rel), rel)

    def test_save_point_comes_first_and_nothing_changes_when_it_fails(self):
        seen = {}
        real_save = savepoint.save

        def watching(label, kind="manual", copy_to=None):
            seen["root"], seen["kind"] = savepoint.ROOT, kind
            seen["helper"] = (self.project / "tools" / "helper.py").read_bytes()
            seen["new"] = (self.project / "tools" / "brand_new.py").exists()
            return real_save(label, kind, copy_to)

        def failing(label, kind="manual", copy_to=None):
            raise OSError("disk full")

        before = snapshot(self.project)
        savepoint.save = failing
        with self.assertRaises(ValueError) as caught:
            update.apply(self.v2)
        self.assertIn("disk full", str(caught.exception))
        self.assertEqual(snapshot(self.project), before)

        sys.modules["savepoint"] = None  # "import savepoint" now fails, as if the file were missing
        with self.assertRaises(ValueError):
            update.apply(self.v2)
        self.assertEqual(snapshot(self.project), before)
        code, out, err = self.run_main("--from", str(self.v2), "--project", str(self.project), "--yes")
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", err)
        self.assertEqual(snapshot(self.project), before)
        sys.modules["savepoint"] = self._savepoint_module

        savepoint.save = watching
        update.apply(self.v2)
        self.assertEqual(seen, {"root": self.project, "kind": "manual", "helper": b"A = 1\n", "new": False})
        self.assertEqual(savepoint.ROOT, self._saved[4][2])  # pointed back afterwards

    def test_project_made_before_the_record_existed(self):
        (self.project / ".workflow.json").unlink()
        plan = update.plan(self.v2)
        self.assertFalse(plan["has_record"])
        self.assertEqual(plan["replace"], [])  # no way to tell what the user changed: everything that differs is kept
        self.assertEqual(plan["keep"], [".claude/settings.json", "CLAUDE.md", "experiments/src/_template/run.py",
                                        "tools/dashboard.py", "tools/helper.py"])
        self.assertEqual(plan["add"], ["tools/brand_new.py"])
        self.assertIn("tools/keep.py", plan["same"])  # identical to the source: not "changed by the user"
        self.assertIn(".workflow.json", update.report(plan))
        result = update.apply(self.v2)
        self.assertEqual((self.project / "CLAUDE.md").read_bytes(), b"# rules v1\n")
        self.assertEqual((self.project / "CLAUDE.md.new").read_bytes(), b"# rules v2\n")
        self.assertEqual((self.project / "tools" / "helper.py.new").read_bytes(), b"A = 2\n")
        self.assertTrue(result["savepoint"])
        self.assertTrue(self.record()["files"])  # from now on the project has a record

    def test_overwrite_takes_the_new_versions_but_never_settings(self):
        (self.project / ".workflow.json").unlink()
        write(self.project, {".claude/settings.json": json.dumps({"permissions": {"allow": ["Bash(ls *)"]}}) + "\n"})
        mine = (self.project / ".claude" / "settings.json").read_bytes()
        result = update.apply(self.v2, overwrite=True)
        self.assertEqual(result["overwritten"], ["CLAUDE.md", "experiments/src/_template/run.py", "tools/dashboard.py", "tools/helper.py"])
        self.assertEqual(result["keep"], [".claude/settings.json"])
        self.assertEqual((self.project / "CLAUDE.md").read_bytes(), b"# rules v2\n")
        self.assertEqual((self.project / ".claude" / "settings.json").read_bytes(), mine)
        with zipfile.ZipFile(result["savepoint_zip"]) as zf:  # what was overwritten can be brought back
            self.assertEqual(zf.read("CLAUDE.md"), b"# rules v1\n")
        self.assertEqual(update.plan(self.v2)["changes"], 0)

    def test_a_project_without_a_record_can_take_the_new_versions_in_a_second_run(self):
        """The user was not sure, so the first update kept everything; then they decide to take the new versions."""
        (self.project / ".workflow.json").unlink()
        first = update.apply(self.v2)
        self.assertEqual(first["keep"], [".claude/settings.json", "CLAUDE.md", "experiments/src/_template/run.py",
                                         "tools/dashboard.py", "tools/helper.py"])
        record = self.record()
        self.assertEqual(record["kept"]["CLAUDE.md"], sha(b"# rules v1\n"))  # the user's file as it was kept
        self.assertEqual(record["kept"]["tools/helper.py"], sha(b"A = 1\n"))

        # a second run without --overwrite still keeps the user's files
        again = update.plan(self.v2)
        self.assertEqual((again["changes"], again["replace"]), (0, []))
        self.assertIn("CLAUDE.md", again["mine"])

        second = update.apply(self.v2, overwrite=True)
        self.assertEqual(second["failed"], [])
        self.assertEqual(second["overwritten"], ["CLAUDE.md", "experiments/src/_template/run.py", "tools/dashboard.py", "tools/helper.py"])
        self.assertEqual((self.project / "CLAUDE.md").read_bytes(), b"# rules v2\n")
        self.assertEqual((self.project / "tools" / "helper.py").read_bytes(), b"A = 2\n")
        for rel in ("CLAUDE.md.new", "tools/helper.py.new", "tools/dashboard.py.new"):
            self.assertFalse((self.project / rel).exists(), rel)  # the same as the file next to it now
        settings = self.project / ".claude" / "settings.json"
        self.assertEqual(json.loads(settings.read_text(encoding="utf-8")), SETTINGS_V1)  # never replaced
        self.assertTrue((self.project / ".claude" / "settings.json.new").is_file())
        with zipfile.ZipFile(second["savepoint_zip"]) as zf:
            self.assertEqual(zf.read("CLAUDE.md"), b"# rules v1\n")
        self.assertNotIn("CLAUDE.md", self.record().get("kept", {}))
        self.assertEqual(update.plan(self.v2)["changes"], 0)

    def test_a_kept_file_whose_new_copy_was_deleted_can_still_be_overwritten(self):
        (self.project / ".workflow.json").unlink()
        update.apply(self.v2)
        (self.project / "CLAUDE.md.new").unlink()  # the user tidied up without merging
        write(self.project, {"tools/helper.py": "A = 'merged by hand'\n"})  # and really changed this one since
        (self.project / "tools" / "helper.py.new").unlink()
        result = update.apply(self.v2, overwrite=True)
        self.assertIn("CLAUDE.md", result["overwritten"])  # still the file that was kept: the record can tell
        self.assertEqual((self.project / "CLAUDE.md").read_bytes(), b"# rules v2\n")
        self.assertNotIn("tools/helper.py", result["overwritten"])  # the user's own work since then stays
        self.assertEqual((self.project / "tools" / "helper.py").read_bytes(), b"A = 'merged by hand'\n")

    def test_hooks_of_another_lead_point_into_the_project_not_into_the_source(self):
        saved = adapt.inventory.skills
        adapt.inventory.skills = lambda: []  # never look at the skills installed on this computer
        self.addCleanup(setattr, adapt.inventory, "skills", saved)
        for lead, rel in (("codex", ".codex/hooks.json"), ("agy", ".agents/hooks.json")):
            project = self.tmp / f"项目 {lead}"
            self.make_project(project, self.v1)
            write(project, {"team.json": json.dumps({"lead": lead})})
            update.ROOT = project
            result = update.apply(self.v2)  # the update tool runs from a source outside the project (a plugin's copy)
            self.assertTrue(result["adapt"]["ok"], result["adapt"])
            commands = re.findall(r'python \\"([^"\\]+)\\"', (project / rel).read_text(encoding="utf-8"))
            self.assertTrue(commands, lead)
            for path in commands:
                self.assertEqual(Path(path).resolve(), (project / "tools" / "dashboard_hook.py").resolve(), lead)

    def test_report_names_the_plugin_version_when_there_is_no_commit(self):
        cache = self.tmp / "cache" / "abcdef012345"
        shutil.copytree(self.v2, cache)
        plan = update.plan(cache)
        self.assertEqual((plan["commit"], plan["plugin_version"]), ("", "abcdef012345"))
        self.assertIn("abcdef012345", update.report(plan))
        update.apply(cache)
        self.assertEqual(self.record()["plugin_version"], "abcdef012345")
        update.apply(self.v2)  # a source without either: the old name would be wrong after a real update
        self.assertEqual(update.plan(cache)["changes"], 0)
        self.assertEqual(self.record()["plugin_version"], "abcdef012345")  # nothing was written: still right

    def test_folders_no_longer_copied_into_projects_are_reported_never_deleted(self):
        text = (self.v1 / "tools" / "new_project.py").read_text(encoding="utf-8")
        old = self.tmp / "流程 old"
        shutil.copytree(self.v1, old)
        (old / "tools" / "new_project.py").write_text(text.replace('FOLDERS = [', 'FOLDERS = ["tests", ".github", ', 1), encoding="utf-8")
        write(old, {".github/workflows/tests.yml": "on: push\n"})
        project = self.tmp / "old project"
        self._saved.append((new_project, "FOLDERS", new_project.FOLDERS))
        new_project.FOLDERS = ["tests", ".github"] + new_project.FOLDERS  # as an older new_project.py had them
        self.make_project(project, old)
        new_project.FOLDERS = self._saved[-1][2]
        self.assertTrue((project / "tests" / "test_x.py").is_file())
        update.ROOT = project
        result = update.apply(self.v2)
        self.assertEqual(result["gone"], [".github/workflows/tests.yml", "tests/test_x.py", "tools/old.py"])
        self.assertEqual((project / "tests" / "test_x.py").read_bytes(), b"# test v1\n")
        self.assertTrue((project / ".github" / "workflows" / "tests.yml").is_file())
        self.assertIn("tests/test_x.py", update.report(result))

    def test_overwrite_leaves_a_file_that_is_not_in_the_save_point(self):
        (self.project / ".workflow.json").unlink()
        real_save = savepoint.save

        def forgetful(label, kind="manual", copy_to=None):
            saved = real_save(label, kind, copy_to)
            saved["files"] = [f for f in saved["files"] if f["path"] != "CLAUDE.md"]
            return saved

        savepoint.save = forgetful
        result = update.apply(self.v2, overwrite=True)
        self.assertEqual([f["path"] for f in result["failed"]], ["CLAUDE.md"])
        self.assertEqual((self.project / "CLAUDE.md").read_bytes(), b"# rules v1\n")
        self.assertNotIn("CLAUDE.md", result["replace"])
        self.assertEqual((self.project / "tools" / "helper.py").read_bytes(), b"A = 2\n")

    def test_same_folder_and_wrong_folders_are_refused(self):
        before = snapshot(self.tmp)
        for call in (update.plan, update.apply):
            with self.assertRaises(ValueError):
                call(self.project)  # the source is the project itself
            with self.assertRaises(ValueError):
                call(self.tmp / "不存在")
            empty = self.tmp / "empty source"
            empty.mkdir(exist_ok=True)
            with self.assertRaises(ValueError):
                call(empty)
        code, _, err = self.run_main("--from", str(self.project), "--project", str(self.project), "--yes")
        self.assertEqual(code, 1)
        self.assertIn(self.project.name, err)  # says which folder
        self.assertNotIn("Traceback", err)
        update.ROOT = self.tmp / "empty source"  # not a research project: nothing is poured into it
        with self.assertRaises(ValueError):
            update.apply(self.v2)
        self.assertEqual(list((self.tmp / "empty source").iterdir()), [])
        (self.tmp / "empty source").rmdir()
        self.assertEqual(snapshot(self.tmp), before)

    def test_settings_are_kept_when_changed_and_the_new_entries_are_listed(self):
        mine = dict(SETTINGS_V1, permissions={"allow": ["Bash(python tools/ask_reviewer.py *)", "Bash(ls *)"]})
        write(self.project, {".claude/settings.json": json.dumps(mine, indent=2) + "\n"})
        kept = (self.project / ".claude" / "settings.json").read_bytes()
        result = update.apply(self.v2)
        self.assertEqual((self.project / ".claude" / "settings.json").read_bytes(), kept)
        self.assertEqual(json.loads((self.project / ".claude" / "settings.json.new").read_text(encoding="utf-8")), SETTINGS_V2)
        self.assertIn(".claude/settings.json", result["keep"])
        self.assertEqual(result["settings"], {
            "permissions": [{"list": "allow", "rule": "Bash(python tools/board.py *)"}],
            "hooks": [{"event": "PostToolUse", "matcher": "Bash", "command": "python notify.py"}],
            "replace_hooks": [], "other": ["env"], "unreadable": False})
        text = update.report(result)
        for part in ("Bash(python tools/board.py *)", "python notify.py", "PostToolUse", "env"):
            self.assertIn(part, text)
        self.assertNotIn("Bash(ls *)", text)  # the user's own entry is not "new in the source"
        self.assertNotIn("ask_reviewer", text)

    def test_settings_news_on_odd_input(self):
        news = update.settings_news("{ not json", json.dumps(SETTINGS_V2))
        self.assertEqual(news, {"permissions": [], "hooks": [], "replace_hooks": [], "other": [], "unreadable": True})  # nothing to compare with
        same = update.settings_news(json.dumps(SETTINGS_V2), json.dumps(SETTINGS_V2, indent=4))
        self.assertEqual((same["permissions"], same["hooks"], same["other"]), ([], [], []))
        for odd in ("[]", "{\"hooks\": 3, \"permissions\": []}", "{\"hooks\": {\"Stop\": [1, {\"hooks\": [2]}]}}", "nonsense"):
            self.assertIsInstance(update.settings_news(odd, odd), dict)
            self.assertIsInstance(update.settings_news("{}", odd), dict)

    def test_a_new_command_line_for_the_same_hook_script_is_a_replacement(self):
        def settings(command: str) -> str:
            return json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": command}]}],
                                         "PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": "python other.py"}]}]}})
        old = settings('(python "$CLAUDE_PROJECT_DIR/tools/dashboard_hook.py" || python3 x) 2>/dev/null || true')
        new = settings('python "${CLAUDE_PROJECT_DIR}/tools/dashboard_hook.py" ; exit 0')
        news = update.settings_news(old, new)
        self.assertEqual(news["hooks"], [])  # adding it beside the old line would record every event twice
        self.assertEqual([(h["event"], h["command"]) for h in news["replace_hooks"]],
                         [("Stop", 'python "${CLAUDE_PROJECT_DIR}/tools/dashboard_hook.py" ; exit 0')])
        self.assertIn("2>/dev/null", news["replace_hooks"][0]["old"])
        brand_new = update.settings_news(json.dumps({}), new)  # nothing to replace: an ordinary new hook
        self.assertEqual((len(brand_new["hooks"]), brand_new["replace_hooks"]), (2, []))

    def test_untouched_settings_are_replaced(self):
        update.apply(self.v2)
        self.assertEqual(json.loads((self.project / ".claude" / "settings.json").read_text(encoding="utf-8")), SETTINGS_V2)
        self.assertFalse((self.project / ".claude" / "settings.json.new").exists())

    def test_read_only_files_and_other_line_endings(self):
        for path in self.v2.rglob("*"):
            if path.is_file():
                os.chmod(path, stat.S_IREAD)  # a plugin's copy may be read-only
        os.chmod(self.project / "tools" / "helper.py", stat.S_IREAD)
        (self.project / "README.md").write_bytes(b"readme v1\r\n")  # an editor changed the line endings, nothing else
        result = update.apply(self.v2)
        self.assertEqual(result["failed"], [])
        self.assertIn("README.md", result["same"])
        self.assertEqual((self.project / "tools" / "helper.py").read_bytes(), b"A = 2\n")
        for rel in ("tools/helper.py", "tools/brand_new.py", "CLAUDE.md"):
            self.assertTrue(os.access(self.project / rel, os.W_OK), rel)

    def test_a_file_that_cannot_be_written_is_reported_and_tried_again_next_time(self):
        real_write = new_project.write_atomic
        self._saved.append((new_project, "write_atomic", real_write))

        def picky(path, data, mode=None):
            if path.name == "helper.py":
                raise PermissionError("in use")
            real_write(path, data, mode)

        new_project.write_atomic = picky
        result = update.apply(self.v2)
        self.assertEqual([f["path"] for f in result["failed"]], ["tools/helper.py"])
        self.assertNotIn("tools/helper.py", result["replace"])
        self.assertEqual((self.project / "CLAUDE.md").read_bytes(), b"# rules v2\n")  # the others still went through
        new_project.write_atomic = real_write
        self.assertEqual(update.plan(self.v2)["replace"], ["tools/helper.py"])
        code, _, err = self.run_main("--from", str(self.v2), "--project", str(self.project), "--yes")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual((self.project / "tools" / "helper.py").read_bytes(), b"A = 2\n")

    def test_lead_other_than_claude_gets_its_files_generated_again(self):
        calls = []

        def fake_apply(lead=None, dry_run=False):
            calls.append((adapt.ROOT, team_config.ROOT, team_config.PATH))
            return {"lead": "codex", "written": ["AGENTS.md"], "notes": []}

        adapt.apply = fake_apply
        update.apply(self.v2)  # no team.json: the lead is Claude
        self.assertEqual(calls, [])
        self.make_project(self.tmp / "p2", self.v1)
        update.ROOT = self.tmp / "p2"
        write(update.ROOT, {"team.json": json.dumps({"lead": "codex", "language": "en"})})
        result = update.apply(self.v2)
        self.assertEqual(calls, [(update.ROOT, update.ROOT, update.ROOT / "team.json")])
        self.assertEqual(result["adapt"], {"ok": True, "lead": "codex", "written": ["AGENTS.md"], "notes": []})
        self.assertEqual((adapt.ROOT, team_config.ROOT, team_config.PATH), (self._saved[6][2], self._saved[8][2], self._saved[9][2]))
        self.assertEqual(json.loads((update.ROOT / "team.json").read_text(encoding="utf-8")), {"lead": "codex", "language": "en"})

        def broken(lead=None, dry_run=False):
            raise RuntimeError("boom")

        adapt.apply = broken
        self.make_project(self.tmp / "p3", self.v1)
        update.ROOT = self.tmp / "p3"
        write(update.ROOT, {"team.json": json.dumps({"lead": "agy"})})
        result = update.apply(self.v2)  # the update itself is done; the user is told how to finish by hand
        self.assertEqual((result["adapt"]["ok"], result["adapt"]["error"]), (False, "boom"))
        self.assertIn("tools/adapt.py", update.report(result))
        self.assertEqual((update.ROOT / "CLAUDE.md").read_bytes(), b"# rules v2\n")


class Hardening(Sandbox):
    """Weak spots found by trying to break the first version."""

    def undo_paths(self, text: str) -> tuple[str, list[str]]:
        line = next(line for line in text.splitlines() if "savepoint.py restore" in line)
        args = shlex.split(line[line.index("savepoint.py"):])
        only = args[args.index("--only") + 1:]
        self.assertEqual(only[-1], "--yes")
        return args[2], only[:-1]

    def test_undo_command_brings_back_only_what_the_update_changed(self):
        write(self.project, RESEARCH)
        result = update.apply(self.v2)
        snap, only = self.undo_paths(update.report(result))
        self.assertEqual(snap, result["savepoint"])
        for broad in ("experiments", ".claude", "experiments/src"):
            self.assertNotIn(broad, only)  # would roll back research or the user's own skills too
        # the research goes on after the update; the undo must not take it back
        write(self.project, {"experiments/PLAN.md": "plan, later\n", ".claude/skills/mine/SKILL.md": "my skill, later\n"})
        savepoint.ROOT = self.project
        dry = savepoint.restore(snap, only, dry_run=True)
        self.assertEqual(dry["only_unmatched"], [])
        self.assertIn("CLAUDE.md", dry["restored"])
        self.assertIn("experiments/src/_template/run.py", dry["restored"])
        self.assertIn(".claude/settings.json", dry["restored"])
        self.assertNotIn("experiments/PLAN.md", dry["restored"])
        self.assertNotIn(".claude/skills/mine/SKILL.md", dry["restored"])
        # after the undo, the next update sees the old files as untouched workflow files, not as the user's changes
        savepoint.restore(snap, only)
        self.assertEqual((self.project / "CLAUDE.md").read_bytes(), b"# rules v1\n")
        self.assertEqual((self.project / "experiments" / "PLAN.md").read_bytes(), b"plan, later\n")
        again = update.plan(self.v2)
        self.assertIn("CLAUDE.md", again["replace"])
        self.assertEqual(again["keep"], [])

    def test_undo_command_of_a_project_without_a_record_names_only_what_is_in_the_save_point(self):
        (self.project / ".workflow.json").unlink()
        result = update.apply(self.v2, overwrite=True)
        snap, only = self.undo_paths(update.report(result))
        savepoint.ROOT = self.project
        self.assertEqual(savepoint.restore(snap, only, dry_run=True)["only_unmatched"], [])

    def test_a_file_whose_line_endings_were_changed_is_not_treated_as_the_users(self):
        (self.project / "tools" / "helper.py").write_bytes(b"A = 1\r\n")  # an editor saved it with Windows line endings
        plan = update.plan(self.v2)
        self.assertIn("tools/helper.py", plan["replace"])
        self.assertNotIn("tools/helper.py", plan["keep"])
        # and the other way round: installed from a copy with Windows line endings, an editor made them Unix ones
        crlf = self.tmp / "流程 crlf"
        shutil.copytree(self.v1, crlf)
        (crlf / "tools" / "helper.py").write_bytes(b"A = 1\r\n")
        other = self.tmp / "crlf project"
        self.make_project(other, crlf)
        (other / "tools" / "helper.py").write_bytes(b"A = 1\n")
        update.ROOT = other
        self.assertIn("tools/helper.py", update.plan(self.v2)["replace"])

    def test_an_earlier_new_copy_is_not_overwritten_when_it_is_not_in_the_save_point(self):
        write(self.project, {"tools/dashboard.py": "print('my own dashboard')\n",
                             "tools/dashboard.py.new": "print('half merged by me')\n"})
        real_save = savepoint.save

        def forgetful(label, kind="manual", copy_to=None):
            saved = real_save(label, kind, copy_to)
            saved["files"] = [f for f in saved["files"] if f["path"] != "tools/dashboard.py.new"]
            return saved

        savepoint.save = forgetful
        result = update.apply(self.v2)
        self.assertEqual((self.project / "tools" / "dashboard.py.new").read_bytes(), b"print('half merged by me')\n")
        self.assertEqual([f["path"] for f in result["failed"]], ["tools/dashboard.py.new"])
        self.assertNotIn("tools/dashboard.py.new", result["new_copies"])
        savepoint.save = real_save
        again = update.apply(self.v2)  # with a save point that holds it, the new version is put there
        self.assertEqual(again["failed"], [])
        self.assertEqual((self.project / "tools" / "dashboard.py.new").read_bytes(), b"print('dashboard v2')\n")

    def test_a_source_file_that_cannot_be_read_is_one_plain_sentence(self):
        target = self.v2 / "tools" / "helper.py"
        if os.name == "nt":
            import msvcrt
            handle = open(target, "r+b")
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)

            def unlock_it():
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                handle.close()
            self.addCleanup(unlock_it)
        else:
            if hasattr(os, "geteuid") and os.geteuid() == 0:
                self.skipTest("root can read anything")
            os.chmod(target, 0)
        before = snapshot(self.project)
        for call in (update.plan, update.apply):
            with self.assertRaises(ValueError) as caught:
                call(self.v2)
            self.assertIn("helper.py", str(caught.exception))
        self.assertEqual(snapshot(self.project), before)

    def test_a_folder_that_is_not_a_project_is_refused_before_anything_is_downloaded(self):
        asked = []
        update.fetch = lambda url: asked.append(url) or b""
        empty = self.tmp / "not a project"
        empty.mkdir()
        code, out, err = self.run_main("--download", "--project", str(empty), "--yes")
        self.assertEqual((code, asked), (1, []))
        self.assertIn(empty.name, err)

    def test_json_is_printed_for_wrong_usage_too(self):
        code, out, err = self.run_main("--project", str(self.project), "--json")
        self.assertEqual(code, 2)
        self.assertIn("--download", json.loads(out)["error"])

    def test_a_link_inside_the_project_does_not_lead_the_update_into_the_research(self):
        write(self.v2, {"tools/sub/idea.md": "OVERWRITTEN\n"})
        write(self.project, {"00_idea/idea.md": "MY IDEA\n"})
        link = self.project / "tools" / "sub"
        try:
            if os.name == "nt":
                import _winapi
                _winapi.CreateJunction(str(self.project / "00_idea"), str(link))
            else:
                os.symlink(self.project / "00_idea", link)
        except (OSError, AttributeError) as e:
            self.skipTest(f"cannot make a link here: {e}")
        result = update.apply(self.v2)
        self.assertIn("tools/sub/idea.md", result["skipped"])
        self.assertEqual((self.project / "00_idea" / "idea.md").read_bytes(), b"MY IDEA\n")
        os.rmdir(link) if os.name == "nt" else os.unlink(link)


class NewProjectHardening(Sandbox):
    def test_a_file_in_the_way_is_one_plain_sentence(self):
        afile = self.tmp / "a file"
        afile.write_text("mine\n", encoding="utf-8")
        new_project.ROOT, new_project.TEMPLATES = self.v1, self.v1 / "tools" / "templates"
        with self.assertRaises(ValueError) as caught:
            new_project.create(afile)
        self.assertIn(afile.name, str(caught.exception))
        self.assertNotIn("WinError", str(caught.exception))
        self.assertEqual(afile.read_text(encoding="utf-8"), "mine\n")

    def test_a_failure_half_way_leaves_nothing_behind_so_the_same_command_works_again(self):
        new_project.ROOT, new_project.TEMPLATES = self.v1, self.v1 / "tools" / "templates"
        real_write = new_project.write_atomic
        self._saved.append((new_project, "write_atomic", real_write))
        calls = []

        def flaky(path, data, mode=None):
            calls.append(path)
            if len(calls) == 5:
                raise OSError("disk full")
            real_write(path, data, mode)

        for dest in (self.tmp / "新 project", self.tmp / "made empty"):
            if dest.name == "made empty":
                dest.mkdir()  # an empty folder the user made: it stays, empty
            calls.clear()
            new_project.write_atomic = flaky
            with self.assertRaises(OSError):
                new_project.create(dest)
            self.assertEqual(dest.exists(), dest.name == "made empty")
            if dest.exists():
                self.assertEqual(list(dest.iterdir()), [])
            new_project.write_atomic = real_write
            new_project.create(dest)  # the same command again simply works
            self.assertTrue((dest / ".workflow.json").is_file())

    def test_a_workflow_file_with_this_computers_home_folder_is_never_copied(self):
        homes = new_project.home_paths()
        if not homes:
            self.skipTest("this computer's home folder is too short to look for")
        home = homes[0]
        leaks = [home + "/AppData/x/dashboard.py"]
        if os.name == "nt":  # as Windows writes it, and as JSON writes that
            leaks += [home.replace("/", "\\") + "\\x", home.replace("/", "\\\\") + "\\\\x", home.upper() + "/X"]
        for leak in leaks:
            write(self.v1, {".claude/launch.json": json.dumps({"runtimeArgs": "tools/dashboard.py"}) + "\n" + leak + "\n"})
            dest = self.tmp / "leaky"
            with self.assertRaises(ValueError) as caught:
                self.make_project(dest, self.v1)
            self.assertIn(".claude/launch.json", str(caught.exception))
            self.assertFalse(dest.exists())
        (self.v1 / ".claude" / "launch.json").write_text(json.dumps({"x": home + "x/y"}), encoding="utf-8")  # another user's folder
        self.make_project(self.tmp / "fine", self.v1)
        # an update refuses as a whole, before anything is written
        write(self.v2, {"tools/helper.py": f"PATH = {home + '/secret'!r}\n"})
        before = snapshot(self.project)
        for call in (update.plan, update.apply):
            with self.assertRaises(ValueError) as caught:
                call(self.v2)
            self.assertIn("tools/helper.py", str(caught.exception))
        self.assertEqual(snapshot(self.project), before)
        code, out, err = self.run_main("--from", str(self.v2), "--project", str(self.project), "--yes")
        self.assertEqual(code, 1)
        self.assertIn("tools/helper.py", err)
        self.assertEqual(snapshot(self.project), before)

    def test_messages_follow_the_language_asked_for(self):
        new_project.ROOT, new_project.TEMPLATES = self.v1, self.v1 / "tools" / "templates"
        for lang, word in (("en", "Created"), ("zh", "已创建")):
            dest = self.tmp / f"lang-{lang}"
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(new_project.main([str(dest), "--lang", lang]), 0)
            self.assertIn(word, out.getvalue())
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(new_project.main([str(dest), "--lang", lang]), 1)  # not empty any more
            self.assertIn("not empty" if lang == "en" else "不是空的", err.getvalue())
        self.assertIsNone(new_project.LANG)  # the choice does not stick to later calls
        code, out, _ = self.run_main("--from", str(self.v2), "--project", str(self.project), "--lang", "en")
        self.assertEqual(code, 0)
        self.assertIn("nothing has been changed yet", out)
        self.assertNotRegex(out, r"[\u4e00-\u9fff]{4}")
        self.assertIsNone(update.LANG)

    def test_a_file_name_that_cannot_be_written_as_text_does_not_break_the_record(self):
        odd = self.v1 / "tools" / "odd\udc80.py"
        try:
            odd.write_bytes(b"X = 1\n")
        except (OSError, UnicodeError) as e:
            self.skipTest(f"this system does not allow such a name: {e}")
        self.assertNotIn("tools/odd\udc80.py", new_project.workflow_files(self.v1))
        dest = self.tmp / "odd names"
        self.make_project(dest, self.v1)
        self.assertIn("tools/helper.py", json.loads((dest / ".workflow.json").read_text(encoding="utf-8"))["files"])
        update.ROOT = self.project
        self.assertEqual(update.apply(self.v1)["failed"], [])


class CommandLine(Sandbox):
    def test_preview_then_yes_in_the_team_language(self):
        before = snapshot(self.project)
        code, out, err = self.run_main("--from", str(self.v2), "--project", str(self.project))
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(snapshot(self.project), before)
        self.assertIn("什么都还没有改", out)
        self.assertIn("tools/brand_new.py", out)
        self.assertIn("--yes", out)
        write(self.project, {"team.json": json.dumps({"language": "en"})})
        code, out, err = self.run_main("--from", str(self.v2), "--project", str(self.project), "--yes")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("The workflow has been updated", out)
        self.assertIn("savepoint.py restore", out)
        self.assertNotRegex(out, r"[\u4e00-\u9fff]{4}")  # English all through
        self.assertEqual((self.project / "CLAUDE.md").read_bytes(), b"# rules v2\n")
        self.assertEqual(json.loads((self.project / "team.json").read_text(encoding="utf-8")), {"language": "en"})
        self.assertEqual(update.ROOT, self.project)  # --project does not leak into later calls
        code, out, _ = self.run_main("--from", str(self.v2), "--project", str(self.project), "--yes")
        self.assertEqual(code, 0)
        self.assertIn("Already up to date", out)
        code, out, _ = self.run_main("--from", str(self.v2), "--project", str(self.project), "--json")
        self.assertEqual(json.loads(out)["changes"], 0)

    def test_source_must_be_named_once(self):
        for args in ((), ("--download", "--from", str(self.v2))):
            code, out, err = self.run_main("--project", str(self.project), *args)
            self.assertEqual((code, out), (2, ""))
            self.assertIn("--download", err)

    def archive(self, source: Path, extra: dict[str, bytes] | None = None, comment: bytes = b"") -> bytes:
        raw = io.BytesIO()
        with zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED) as zf:
            for rel, data in snapshot(source).items():
                zf.writestr(f"someone-Easy-auto-research-abc1234/{rel}", data)
            for name, data in (extra or {}).items():
                zf.writestr(name, data)
            zf.comment = comment
        return raw.getvalue()

    def test_download_updates_from_the_archive_and_cleans_up(self):
        asked, holders = [], []
        real_unpack = update.unpack
        self._saved.append((update, "unpack", real_unpack))

        def fake_fetch(url):
            asked.append(url)
            return self.archive(self.v2, comment=b"0123456789abcdef0123456789abcdef01234567")

        def watching(data, dest):
            holders.append(dest)
            return real_unpack(data, dest)

        update.fetch, update.unpack = fake_fetch, watching
        code, out, err = self.run_main("--download", "--project", str(self.project), "--yes")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(asked, ["https://api.github.com/repos/lijunqian0818-ai/Easy-auto-research/zipball"])  # one request
        self.assertEqual((self.project / "tools" / "brand_new.py").read_bytes(), b"NEW = 1\n")
        self.assertEqual(self.record()["commit"], "0123456789abcdef0123456789abcdef01234567")
        self.assertEqual(len(holders), 1)
        self.assertFalse(holders[0].exists())  # the temp folder is gone
        self.assertNotIn(str(self.tmp), asked[0])  # nothing about this computer goes into the request

    def test_archive_that_reaches_outside_is_refused(self):
        before = snapshot(self.project)
        for name in ("top/../../evil.txt", "../evil.txt", "/evil.txt", "C:/evil.txt", "top\\..\\..\\evil.txt", "top/./x", "a//b"):
            holder = self.tmp / "holder"
            holder.mkdir()
            with self.assertRaises(ValueError, msg=name):
                update.unpack(self.archive(self.v2, {name: b"evil"}), holder)
            self.assertEqual(list(holder.iterdir()), [], name)  # refused as a whole, before anything was written
            holder.rmdir()
            update.fetch = lambda url, name=name: self.archive(self.v2, {name: b"evil"})
            code, _, err = self.run_main("--download", "--project", str(self.project), "--yes")
            self.assertEqual(code, 1, name)
            self.assertNotIn("Traceback", err)
        self.assertFalse(list(self.tmp.parent.rglob("evil.txt")))
        self.assertEqual(snapshot(self.project), before)
        with self.assertRaises(ValueError):
            update.unpack(b"this is not a zip file", self.tmp / "nowhere")

    def test_links_in_an_archive_are_not_created(self):
        raw = io.BytesIO()
        with zipfile.ZipFile(raw, "w") as zf:
            zf.writestr("top/CLAUDE.md", "rules")
            link = zipfile.ZipInfo("top/tools/link.py")
            link.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(link, "/etc/passwd")
        holder = self.tmp / "holder"
        holder.mkdir()
        source = update.unpack(raw.getvalue(), holder)
        self.assertEqual(source, holder / "top")
        self.assertTrue((source / "CLAUDE.md").is_file())
        self.assertFalse(os.path.lexists(source / "tools" / "link.py"))

    def test_no_network_is_one_plain_sentence_and_changes_nothing(self):
        before = snapshot(self.project)

        def offline(url):
            raise urllib.error.URLError("no route to host")

        update.fetch = offline
        for extra in ((), ("--yes",)):
            code, out, err = self.run_main("--download", "--project", str(self.project), *extra)
            self.assertEqual((code, out), (1, ""))
            self.assertNotIn("Traceback", err)
            self.assertEqual(len(err.strip().splitlines()), 1)
            self.assertIn("--from", err)  # says what to do instead
        update.fetch = lambda url: b"x" * (update.MAX_DOWNLOAD_MB * 2**20 + 1)
        self.assertEqual(self.run_main("--download", "--project", str(self.project))[0], 1)
        self.assertEqual(snapshot(self.project), before)


@unittest.skipUnless((ROOT / ".claude-plugin").is_dir(), "the plugin files exist only in the template repository, not in a project made from it")
class Plugin(unittest.TestCase):
    PERSONAL = re.compile(r"[\w.+-]+@[\w-]+\.\w+|[A-Za-z]:[\\/]Users|/home/|/Users/")

    def frontmatter(self, path: Path) -> tuple[dict, str]:
        text = path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\n"), path)
        head, _, body = text[4:].partition("\n---\n")
        fields = {}
        for line in head.splitlines():
            key, sep, value = line.partition(":")
            self.assertTrue(sep and re.fullmatch(r"[a-z-]+", key), line)
            fields[key] = value.strip().strip('"')
        return fields, body

    def test_plugin_and_marketplace_files(self):
        plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(p.name for p in (ROOT / ".claude-plugin").iterdir()), ["marketplace.json", "plugin.json"])
        self.assertEqual(plugin["name"], "easy-research")
        self.assertEqual(plugin["author"], {"name": "Easy-auto-research contributors"})
        self.assertTrue(plugin["description"].strip() and "\n" not in plugin["description"])
        self.assertTrue(plugin["description"].isascii())
        self.assertNotIn("version", plugin)  # users follow commits
        self.assertEqual(market["name"], "easy-auto-research")
        self.assertEqual(market["owner"], {"name": "Easy-auto-research contributors"})
        # `claude plugin validate` warns about a marketplace without a top-level description
        self.assertTrue(market["description"].strip() and market["description"].isascii() and "\n" not in market["description"])
        self.assertEqual(len(market["plugins"]), 1)
        entry = market["plugins"][0]
        self.assertEqual((entry["name"], entry["source"]), ("easy-research", "./"))
        self.assertNotIn("version", entry)
        for name in ("plugin.json", "marketplace.json"):
            self.assertIsNone(self.PERSONAL.search((ROOT / ".claude-plugin" / name).read_text(encoding="utf-8")), name)

    def test_plugin_ships_two_skills_and_nothing_that_acts_everywhere(self):
        self.assertEqual(sorted(p.name for p in (ROOT / "skills").iterdir()), ["new", "update"])
        for rel in ("hooks", "agents", "commands", ".mcp.json", ".lsp.json"):
            self.assertFalse((ROOT / rel).exists(), rel)  # hooks and team members belong to each project
        for name, script in (("new", "new_project.py"), ("update", "update.py")):
            fields, body = self.frontmatter(ROOT / "skills" / name / "SKILL.md")
            self.assertEqual(fields["name"], name)
            self.assertTrue(0 < len(fields["description"]) < 300, len(fields["description"]))
            self.assertIn(f"/easy-research:{name}", fields["description"])
            self.assertEqual(fields["disable-model-invocation"], "true")  # only when the user types it
            self.assertIn('"${CLAUDE_PLUGIN_ROOT}/tools/' + script + '"', body)
            self.assertTrue((ROOT / "tools" / script).is_file())
            self.assertIsNone(self.PERSONAL.search(body), name)
            self.assertRegex(body, r"[\u4e00-\u9fff]")  # Chinese first, then English
            self.assertIn("python3", body)
        _, body = self.frontmatter(ROOT / "skills" / "new" / "SKILL.md")
        for part in ("$ARGUMENTS", "/kickoff", "00_idea/idea.md", "tools/dashboard.py"):
            self.assertIn(part, body)
        _, body = self.frontmatter(ROOT / "skills" / "update" / "SKILL.md")
        for part in ('--from "${CLAUDE_PLUGIN_ROOT}"', "--project", "--yes"):
            self.assertIn(part, body)
        self.assertLess(body.index("--project"), body.index("`--yes` added"))  # the plan first, --yes only after a yes

    def test_update_skill_compares_with_the_newest_published_version(self):
        _, body = self.frontmatter(ROOT / "skills" / "update" / "SKILL.md")
        zh, _, en = body.partition("\n---\n")
        for half in (zh, en):
            plan = re.search(r'python "\$\{CLAUDE_PLUGIN_ROOT\}/tools/update\.py" --download --project "<[^>]+>"', half)
            self.assertTrue(plan, "the plan compares with the newest version on GitHub")
            self.assertIn('--from "${CLAUDE_PLUGIN_ROOT}"', half)  # only when GitHub cannot be reached
            self.assertLess(plan.start(), half.index('--from "${CLAUDE_PLUGIN_ROOT}"'))
            # the plugin itself is updated the documented way; "/plugin update" has no in-session form
            self.assertNotIn("/plugin update", half)
            self.assertIn("claude plugin update easy-research@easy-auto-research", half)
            self.assertIn("/reload-plugins", half)
            self.assertIn("Update now", half)

    def test_python_advice_for_windows_newcomers(self):
        for name in ("new", "update"):
            _, body = self.frontmatter(ROOT / "skills" / name / "SKILL.md")
            zh, _, en = body.partition("\n---\n")
            for half in (zh, en):
                self.assertIn("Add python.exe to PATH", half, name)
                self.assertIn("Microsoft Store", half, name)  # the Windows stub that only offers to install Python
                self.assertNotRegex(half, r"`py( -3)?`", name)  # every hook and command of a project calls python
            self.assertIn("完全退出", zh, name)
            self.assertIn("quit Claude Code completely", en, name)
            self.assertRegex(body, r"--lang (zh|en|<)", name)  # the tool speaks the user's language

    def test_plugin_folders_are_not_copied_into_projects(self):
        listed = new_project.FILES + new_project.FOLDERS + new_project.EMPTY
        for rel in listed:
            self.assertFalse(rel.startswith((".claude-plugin", "skills")) or rel in ("BOARD.json", "team.json", ".workflow.json"), rel)
            self.assertFalse(update.protected(rel) and rel not in new_project.EMPTY and rel != "experiments/src/_template", rel)


if __name__ == "__main__":
    unittest.main()

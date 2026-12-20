"""Regression tests for fixes in tools/savepoint.py, tools/ckpt.py, tools/inventory.py and the
experiment template: messages in the project's language, the decision log surviving a restore,
and the command shown for continuing a unit. Standard library only; every test works in a
throw-away folder and never touches the network or the home folder.

Run from the project root:
    python -m unittest discover -s tests -v
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import ckpt  # noqa: E402
import inventory  # noqa: E402
import savepoint  # noqa: E402

TEMPLATE = ROOT / "experiments" / "src" / "_template" / "run.py"
CJK = re.compile(r"[\u4e00-\u9fff]")
STATUS = ("# 研究进度\n\n**当前阶段：** 阶段 2\n\n## 决策记录\n"
          "| 日期 | 决定 | 原因 |\n|---|---|---|\n| 2026-01-01 | 选了方向 A | 查新通过 |\n\n## 备注\n最后一段\n")


class Project(unittest.TestCase):
    """A small fake project in a temp folder; savepoint.ROOT and ckpt.ROOT point at it."""

    language = ""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ear-fix-save-")).resolve()
        self._saved = (savepoint.ROOT, ckpt.ROOT)
        savepoint.ROOT = ckpt.ROOT = self.tmp
        # a finished or failed unit tells tools/notify.py; a throw-away unit must not message anybody
        self._notify = sys.modules.get("notify", self)
        sys.modules["notify"] = None
        self.put("STATUS.md", STATUS)
        self.put("theory/proofs.md", "Proof v1\n")
        self.put("team.json", json.dumps({"lead": "claude", "language": self.language}))

    def tearDown(self):
        ckpt._release_all()
        savepoint.ROOT, ckpt.ROOT = self._saved
        if self._notify is self:
            sys.modules.pop("notify", None)
        else:
            sys.modules["notify"] = self._notify
        shutil.rmtree(self.tmp, ignore_errors=True)

    def put(self, rel: str, text: str) -> Path:
        path = self.tmp / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path

    def status(self) -> str:
        return (self.tmp / "STATUS.md").read_bytes().decode("utf-8")

    def cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = savepoint.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def unit(self, exp: str, name: str, **state) -> None:
        base = {"exp": exp, "unit": name, "config": {}, "config_hash": "abc", "status": "running", "step": 10,
                "total": 100, "started": time.time() - 5000, "updated": time.time() - 3600, "every_minutes": 10,
                "command": f"python experiments/src/{exp}/run.py --exp {exp}", "pid": 1, "resumed_at": []}
        self.put(f"experiments/results/{exp}/{name}/state.json", json.dumps({**base, **state}))


# ---------------------------------------------------------------- savepoint.py: language

class SavepointEnglish(Project):
    language = "en"

    def test_every_command_speaks_english(self):
        code, out, err = self.cli("list")
        self.assertEqual(code, 0, err)
        self.assertIn("No save points yet.", out)
        code, out, err = self.cli("save", "before gate 1", "--kind", "gate")
        self.assertEqual(code, 0, err)
        snap = re.search(r"Saved: (\S+) \(files: \d+, ", out).group(1)
        self.assertIn("Location: ", out)
        code, out, _ = self.cli("list")
        self.assertIn("Save points: 1 (newest first)", out)
        self.put("theory/proofs.md", "Proof v2\n")
        code, out, _ = self.cli("diff", snap)
        self.assertIn("Changed files (1):", out)
        code, out, _ = self.cli("restore", snap)
        self.assertIn("This was only a preview; nothing was changed. To really restore, add --yes:", out)
        self.assertIn("Would restore: 1 file(s)", out)
        code, out, _ = self.cli("restore", snap, "--yes")
        self.assertEqual(code, 0)
        self.assertIn("To undo this restore:", out)
        code, out, _ = self.cli("runs")
        self.assertIn("There are no experiment runs", out)
        code, out, _ = self.cli("prune", "--keep", "5")
        self.assertIn("No save points need removing.", out)
        # the label of the automatic save point and the decision row are English too
        pre = next(s for s in savepoint.list_savepoints() if s["kind"] == "pre-restore")
        self.assertEqual(pre["label"], f"Before restoring {snap}")
        self.assertIn(f"| Restored save point {snap} (before gate 1) | The state before the restore was saved as {pre['id']} |",
                      self.status())

    def test_errors_are_english(self):
        code, _, err = self.cli("restore", "no-such-save-point")
        self.assertEqual(code, 1)
        self.assertIn("There is no save point", err)
        self.assertNotRegex(err, CJK)
        with self.assertRaisesRegex(ValueError, "cannot be negative"):
            savepoint.prune(-1)
        with self.assertRaisesRegex(ValueError, "must be one of"):
            savepoint.save("x", kind="nonsense")

    def test_runs_in_english_tells_failed_from_interrupted(self):
        self.unit("e1", "dead", step=30)
        self.unit("e2", "boom", status="failed", error="RuntimeError: boom")
        _, out, _ = self.cli("runs")
        self.assertIn("[interrupted] e1/dead  30/100 (30%)  1 h ago  continue: python experiments/src/e1/run.py --exp e1", out)
        self.assertIn("[failed] e2/boom  10/100 (10%)  1 h ago  cause: RuntimeError: boom  "
                      "fix the cause, then run again: python experiments/src/e2/run.py --exp e2", out)

    def test_json_output_is_the_same_in_both_languages(self):
        savepoint.save("same")
        self.unit("e1", "dead", step=30, updated=1000.0)
        english = {cmd: self.cli(cmd, "--json")[1] for cmd in ("list", "runs")}
        self.put("team.json", json.dumps({"lead": "claude", "language": "zh"}))
        chinese = {cmd: self.cli(cmd, "--json")[1] for cmd in ("list", "runs")}
        for cmd in english:
            a, b = json.loads(english[cmd]), json.loads(chinese[cmd])
            for rows in (a, b):
                for row in rows:
                    row.pop("age_s", None)  # measured at the moment of the call
            self.assertEqual(a, b, cmd)


class SavepointChineseByDefault(Project):
    def test_no_language_or_a_broken_team_json_means_chinese(self):
        for text in ('{"lead": "claude"}', '{"language": "fr"}', "{broken", None):
            if text is None:
                (self.tmp / "team.json").unlink()
            else:
                self.put("team.json", text)
            self.assertEqual(savepoint.lang(), "zh", text)
            _, out, _ = self.cli("list")
            self.assertIn("还没有存档", out)

    def test_runs_tells_failed_from_interrupted(self):
        self.unit("e1", "dead", step=30)
        self.unit("e2", "boom", status="failed", error="RuntimeError: boom")
        _, out, _ = self.cli("runs")
        dead = next(line for line in out.splitlines() if "e1/dead" in line)
        boom = next(line for line in out.splitlines() if "e2/boom" in line)
        self.assertIn("继续：python experiments/src/e1/run.py --exp e1", dead)
        self.assertNotIn("继续：", boom)
        self.assertIn("修好原因后再运行：python experiments/src/e2/run.py --exp e2", boom)


# ---------------------------------------------------------------- savepoint.py: the decision log survives a restore

class DecisionLogKept(Project):
    def rows(self) -> list[str]:
        return [line for line in self.status().splitlines() if line.startswith("| 20")]

    def test_rows_written_after_the_save_point_are_kept(self):
        a = savepoint.save("A", kind="gate")
        text = self.status().replace("| 2026-01-01 | 选了方向 A | 查新通过 |\n",
                                     "| 2026-01-01 | 选了方向 A | 查新通过 |\n| 2026-02-02 | 改走方向 B | 关卡 1 返工 |\n")
        text = text.replace("阶段 2", "阶段 3")
        self.put("STATUS.md", text)
        self.put("theory/proofs.md", "edit 1\n")
        first = savepoint.restore(a["id"])
        self.assertIn("STATUS.md", first["restored"])
        self.assertTrue(first["logged"])
        self.assertIn("**当前阶段：** 阶段 2", self.status())  # the rest of STATUS.md did go back
        rows = self.rows()
        self.assertEqual(rows[:2], ["| 2026-01-01 | 选了方向 A | 查新通过 |", "| 2026-02-02 | 改走方向 B | 关卡 1 返工 |"])
        self.assertIn(f"恢复到存档 {a['id']}（A）", rows[2])
        self.assertEqual(len(rows), 3)

        self.put("theory/proofs.md", "edit 2\n")  # a second restore keeps the first restore's row
        second = savepoint.restore(a["id"])
        rows = self.rows()
        self.assertEqual(len(rows), 4)
        self.assertIn(first["pre_restore"], rows[2])
        self.assertIn(second["pre_restore"], rows[3])
        self.assertEqual(self.status().count("## 决策记录"), 1)
        self.assertIn("## 备注\n最后一段\n", self.status())  # what follows the table is untouched

    def test_crlf_file_and_no_duplicates(self):
        a = savepoint.save("A")
        self.put("STATUS.md", STATUS.replace("\n", "\r\n").replace(
            "| 查新通过 |\r\n", "| 查新通过 |\r\n| 2026-03-03 | 加一个实验 | 审稿意见 |\r\n"))
        savepoint.restore(a["id"])
        raw = (self.tmp / "STATUS.md").read_bytes()
        self.assertNotIn(b"\r", raw)  # the save point's LF version came back; the kept row has no stray CR
        self.assertEqual(len(self.rows()), 3)
        self.assertEqual(self.status().count("| 2026-01-01 | 选了方向 A | 查新通过 |"), 1)
        self.assertEqual(self.status().count("加一个实验"), 1)

    def test_preview_and_other_files_leave_status_alone(self):
        a = savepoint.save("A")
        self.put("STATUS.md", STATUS + "| 2026-04-04 | 不在表里 | — |\n")
        before = self.status()
        savepoint.restore(a["id"], dry_run=True)
        self.assertEqual(self.status(), before)
        self.put("theory/proofs.md", "edit\n")
        r = savepoint.restore(a["id"], only=["theory/"])
        self.assertEqual(r["restored"], ["theory/proofs.md"])
        after = self.status()  # only theory/ came back: STATUS.md just gained the row about this restore
        self.assertTrue(after.startswith(before.split("\n\n## 备注")[0]))
        self.assertEqual(after.count("不在表里"), 1)
        self.assertEqual(after.count("选了方向 A"), 1)
        self.assertEqual(after.count("恢复到存档"), 1)


# ---------------------------------------------------------------- ckpt.py: language and the recorded command

class CkptLanguage(Project):
    language = "en"

    def test_messages_follow_team_json(self):
        self.assertEqual(ckpt.lang(), "en")
        with self.assertRaisesRegex(ckpt.Refused, "cannot be a folder name"):
            ckpt.Run("exp", "a:b", {"lr": 1})
        run = ckpt.Run("exp", "u", {"lr": 1})
        run.resume()
        with self.assertRaisesRegex(ckpt.Refused, "already holds results made with another config"):
            ckpt.Run("exp", "u", {"lr": 2})
        with self.assertRaisesRegex(ValueError, "cannot be negative"):
            run.save(-1, {})
        with self.assertRaisesRegex(ckpt.Refused, "has no fixed written form"):  # a message with a {key} placeholder
            ckpt.config_hash({"opt": lambda: 0})
        with self.assertRaisesRegex(TypeError, "cannot be stored as JSON"):
            ckpt.atomic_json(self.tmp / "x.json", {"x": object()})
        self.put("team.json", json.dumps({"language": "zh"}))
        with self.assertRaisesRegex(ckpt.Refused, "不能当文件夹名用"):
            ckpt.Run("exp", "a:b", {"lr": 1})

    def test_busy_is_english(self):
        holder = ("import sys, time; sys.path.insert(0, sys.argv[1]); import ckpt; "
                  "run = ckpt.Run('exp', 'u', {'lr': 0.1}); run.resume(); print('ready', flush=True); time.sleep(60)")
        env = {**os.environ, "CKPT_ROOT": str(self.tmp), "PYTHONIOENCODING": "utf-8"}
        other = subprocess.Popen([sys.executable, "-c", holder, str(ROOT / "tools")], env=env,
                                 stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(other.stdout.readline().strip(), "ready")
            with self.assertRaisesRegex(ckpt.Busy, "is being run by another process that is still alive"):
                ckpt.Run("exp", "u", {"lr": 0.1}).resume()
        finally:
            other.kill()
            other.wait()
            other.stdout.close()

    def test_usage_is_english(self):
        env = {**os.environ, "CKPT_ROOT": str(self.tmp), "PYTHONIOENCODING": "utf-8"}
        shown = subprocess.run([sys.executable, str(ROOT / "tools" / "ckpt.py")], env=env, capture_output=True,
                               text=True, encoding="utf-8", errors="replace")
        self.assertEqual(shown.returncode, 0)
        self.assertIn("experiments that can always be continued", shown.stdout)
        self.assertNotRegex(shown.stdout, CJK)
        for text in ("float64", "np.asarray(", "np.save(", "torch.save(", "run.metrics()", "step=", "lambda:", "drop_flags"):
            self.assertIn(text, ckpt.USAGE_EN)
            self.assertIn(text, ckpt.USAGE)


class DropFlags(Project):
    def test_without(self):
        drop = {"--crash-at": 1, "--slow": 0}
        self.assertEqual(ckpt._without(["--exp", "a", "--crash-at", "170", "--slow", "--steps", "9"], drop),
                         ["--exp", "a", "--steps", "9"])
        self.assertEqual(ckpt._without(["--crash-at=170", "--exp", "a"], drop), ["--exp", "a"])
        self.assertEqual(ckpt._without(["--slower", "--exp", "--", "--slow"], drop), ["--slower", "--exp", "--", "--slow"])

    def test_run_and_sweep_record_the_command_without_them(self):
        script = self.put("experiments/src/e/run.py", "")
        argv = [str(script), "--exp", "e", "--crash-at", "170", "--slow"]
        with mock.patch.object(sys, "argv", argv):
            run = ckpt.Run("e", "u", {"lr": 1}, drop_flags={"--crash-at": 1, "--slow": 0})
            plain = ckpt.Run("e", "v", {"lr": 1})
            (swept,) = list(ckpt.sweep("e", {"lr": [1]}, seeds=[0], drop_flags={"--crash-at": 1}))
        self.assertEqual(run.state["argv"][1:], ["experiments/src/e/run.py", "--exp", "e"])
        self.assertNotIn("--crash-at", run.state["command"])
        self.assertIn("--crash-at 170 --slow", plain.state["command"])  # without drop_flags: as before
        self.assertEqual(swept.state["argv"][1:], ["experiments/src/e/run.py", "--exp", "e", "--slow"])
        self.assertNotIn("drop_flags", json.dumps(swept.state["config"]))  # not part of the config or its hash
        self.assertEqual(swept.hash, ckpt.config_hash({"lr": 1, "seed": 0}))


class TemplateRuns(Project):
    """The template as a real process; CKPT_ROOT keeps its results in the sandbox."""

    def template(self, *args: str, script: str = str(TEMPLATE)) -> subprocess.CompletedProcess:
        env = {**os.environ, "CKPT_ROOT": str(self.tmp), "PYTHONIOENCODING": "utf-8"}
        return subprocess.run([sys.executable, script, *args], env=env, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=300)


class TemplateResumeCommand(TemplateRuns):

    def test_recorded_command_continues_the_run(self):
        crashed = self.template("--exp", "demo", "--crash-at", "170", "--steps", "200")
        self.assertNotEqual(crashed.returncode, 0)
        (row,) = [r for r in savepoint.runs() if r["status"] == "failed"]
        self.assertNotIn("--crash-at", row["command"])
        self.assertEqual(row["argv"][-4:], ["--exp", "demo", "--steps", "200"])
        _, out, _ = self.cli("runs")
        self.assertIn("修好原因后再运行：", out)
        self.assertNotIn("--crash-at", out.split("修好原因后再运行：", 1)[1])
        # the command runs printed, run as it is, finishes everything (the template is outside the sandbox,
        # so the recorded script path is absolute)
        again = self.template(*row["argv"][2:], script=row["argv"][1])
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual({r["status"] for r in savepoint.runs()}, {"done"})


class TemplateEnglish(TemplateRuns):
    language = "en"

    def test_template_speaks_english(self):
        crashed = self.template("--exp", "demo", "--crash-at", "70", "--steps", "100")
        self.assertIn("Running demo/", crashed.stdout)
        self.assertIn("--crash-at 70: stopped at this step as asked", crashed.stderr)
        resumed = self.template("--exp", "demo", "--steps", "100")
        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        self.assertIn("going on from the checkpoint at step 50", resumed.stdout)
        self.assertIn("Finished 6 units.", resumed.stdout)
        nothing = self.template("--exp", "demo", "--steps", "100")
        self.assertIn("nothing left to run", nothing.stdout)
        self.assertNotRegex(resumed.stdout + nothing.stdout, CJK)
        _, out, _ = self.cli("runs")
        self.assertIn("[done] demo/", out)

    def test_english_readme_exists_and_matches(self):
        zh = (TEMPLATE.parent / "README.md").read_text(encoding="utf-8")
        en = (TEMPLATE.parent / "README.en.md").read_text(encoding="utf-8")
        self.assertIn("README.en.md", zh)
        for text in ("scheduler.state_dict()", "weights_only=True", "run.metrics()", "--crash-at 170", "drop_flags"):
            self.assertIn(text, en)
            self.assertIn(text, zh)
        self.assertNotRegex(en, CJK)


# ---------------------------------------------------------------- inventory.py: the summary

FAKE = {"ts": 0, "disk_free_gb": 1.0, "python": "3", "os": "x",
        "providers": [{"key": "claude", "label": "Claude Code", "model": "Claude", "found": False, "ready": False,
                       "status": "没有安装命令行版（当组长用桌面版就够；当审稿人需要命令行版）"}],
        "devices": [{"id": "local-cpu", "kind": "local", "label": "本机 CPU", "detail": "CPU · 8 线程 · 内存 16 GB",
                     "available": True, "default_on": True, "note": ""},
                    {"id": "colab", "kind": "cloud", "label": "Google Colab", "detail": "免费或订阅的云端 GPU",
                     "available": True, "default_on": False,
                     "note": "手动：团队把实验整理成 notebook，由你上传到 Colab 运行，再把结果放回项目。"}],
        "skills": []}


class InventorySummary(unittest.TestCase):
    def summary(self, language: str, *argv: str) -> str:
        import team_config
        cfg = {**team_config.defaults(), "language": language}
        out = io.StringIO()
        with mock.patch.object(inventory, "get", return_value=json.loads(json.dumps(FAKE))), \
                mock.patch.object(team_config, "load", return_value=cfg), \
                mock.patch.object(sys, "argv", ["inventory.py", *argv]), contextlib.redirect_stdout(out):
            self.assertEqual(inventory.main(), 0)
        return out.getvalue()

    def test_english_summary(self):
        out = self.summary("en")
        for text in ("Model providers", "Devices ([on] / [off] comes from team.json)", "[on] Local CPU:",
                     "8 threads", "16 GB RAM", "[off] Google Colab", "Note: By hand:", "Skills: 0 installed",
                     "Command-line version not installed"):
            self.assertIn(text, out)
        self.assertNotRegex(out, CJK)

    def test_chinese_summary_and_json_unchanged(self):
        out = self.summary("zh")
        self.assertIn("模型提供方", out)
        self.assertIn("[启用] 本机 CPU", out)
        self.assertEqual(json.loads(self.summary("en", "--json")), FAKE)  # the data is never translated


if __name__ == "__main__":
    unittest.main()

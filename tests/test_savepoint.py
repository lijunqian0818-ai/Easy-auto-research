"""Tests for tools/savepoint.py. Standard library only; every test works in a throw-away folder.

Run from the project root:
    python -m unittest discover -s tests -v
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import shlex
import tempfile
import threading
import time
import types
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import savepoint  # noqa: E402

STATUS = ("# 研究进度\n\n**当前阶段：** 阶段 2：证明定理 1\n\n## 决策记录\n"
          "| 日期 | 决定 | 原因 |\n|---|---|---|\n| 2026-01-01 | 选了方向 A | 查新通过 |\n\n## 备注\n最后一段\n")


class Sandbox(unittest.TestCase):
    """A small fake project in a temp folder, with savepoint.ROOT pointed at it."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ear-save-"))
        self._saved = (savepoint.ROOT, savepoint.MAX_FILE_MB, savepoint._read)
        self._weight_max = getattr(savepoint, "WEIGHT_MAX_MB", None)
        savepoint.ROOT = self.tmp
        self.put("STATUS.md", STATUS)
        self.put("theory/proofs.md", "Proof v1\n")
        self.put("theory/setup.md", "Setup\n")
        self.put("paper/main.tex", "\\section{Intro}\r\nCRLF kept\r\n")
        self.put("使用说明.md", "中文文件名\n")
        self.put("my notes/第 1 稿.md", "folder with a space\n")
        self.put("team.json", '{"lead": "claude"}')
        self.put(".claude/settings.json", '{"hooks": 1}')

    def tearDown(self):
        savepoint.ROOT, savepoint.MAX_FILE_MB, savepoint._read = self._saved
        savepoint.WEIGHT_MAX_MB = self._weight_max
        shutil.rmtree(self.tmp, ignore_errors=True)

    def put(self, rel: str, text: str | bytes) -> Path:
        path = self.tmp / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
        return path

    def get(self, rel: str) -> bytes:
        return (self.tmp / rel).read_bytes()

    def tree(self) -> dict[str, bytes]:
        """Every file outside .savepoints, so two states of the project can be compared."""
        return {p.relative_to(self.tmp).as_posix(): p.read_bytes() for p in self.tmp.rglob("*")
                if p.is_file() and ".savepoints" not in p.parts}

    def names(self, snap: dict) -> set[str]:
        with zipfile.ZipFile(snap["zip"]) as zf:
            return set(zf.namelist())

    def cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = savepoint.main(list(argv))
        return code, out.getvalue(), err.getvalue()


class Save(Sandbox):
    def test_zip_is_plain_and_described(self):
        snap = savepoint.save("关卡 2 汇报前", kind="gate")
        self.assertRegex(snap["id"], r"^\d{8}-\d{6}-gate$")  # too little ASCII in the label: named by its kind
        self.assertEqual(Path(snap["zip"]), self.tmp / ".savepoints" / f"{snap['id']}.zip")
        self.assertEqual(snap["bytes"], Path(snap["zip"]).stat().st_size)
        self.assertEqual((snap["label"], snap["kind"], snap["stage"]), ("关卡 2 汇报前", "gate", "阶段 2：证明定理 1"))
        with zipfile.ZipFile(snap["zip"]) as zf:
            self.assertIsNone(zf.testzip())
            meta = json.loads(zf.read("SAVEPOINT.json").decode("utf-8"))
            self.assertEqual(zf.read("paper/main.tex"), self.get("paper/main.tex"))
            self.assertEqual(zf.read("使用说明.md").decode("utf-8"), "中文文件名\n")
            self.assertEqual(zf.read("my notes/第 1 稿.md").decode("utf-8"), "folder with a space\n")
            self.assertTrue(zf.getinfo("使用说明.md").flag_bits & 0x800)
            self.assertTrue(zf.getinfo("my notes/第 1 稿.md").flag_bits & 0x800)
        self.assertEqual(meta["id"], snap["id"])
        entry = next(f for f in meta["files"] if f["path"] == "theory/proofs.md")
        self.assertEqual(entry["size"], 9)
        self.assertEqual(len(entry["sha256"]), 64)
        self.assertEqual({f["path"] for f in meta["files"]} | {"SAVEPOINT.json"}, self.names(snap))

    def test_slug_kind_fallback_and_same_second(self):
        a = savepoint.save("汇报前")
        b = savepoint.save("汇报前")
        c = savepoint.save("Before  the BIG rewrite!! " + "x" * 60, kind="rework")
        self.assertRegex(a["id"], r"-manual$")
        self.assertNotEqual(a["id"], b["id"])
        self.assertTrue(Path(a["zip"]).is_file() and Path(b["zip"]).is_file())
        slug = c["id"][16:]
        self.assertTrue(slug.startswith("before-the-big-rewrite-x"))
        self.assertLessEqual(len(slug), 30)
        with self.assertRaises(ValueError):
            savepoint.save("x", kind="nonsense")

    def test_exclusions(self):
        for folder in (".git", ".dashboard", "tools/__pycache__", "experiments/.venv", "web/node_modules",
                       "experiments/data", "resources/code", "resources/hf", "literature/pdfs",
                       "experiments/results/e1/u1/checkpoints", ".codex", ".agents"):
            self.put(f"{folder}/inside.txt", "no")
        for rel in ("AGENTS.md", ".claude/settings.local.json", ".env", "sub/.env.local", "a.pyc", "b.tmp"):
            self.put(rel, "no")
        for ext in (".pt", ".bin", ".safetensors", ".pkl", ".npz", ".npy", ".parquet", ".ckpt", ".h5"):
            self.put(f"experiments/results/e1/model{ext}", b"\0" * 10)
        savepoint.MAX_FILE_MB = 0.001  # about 1 KB
        savepoint.WEIGHT_MAX_MB = 0.000005  # about 5 bytes: the 10-byte "weights" above count as large
        self.put("experiments/results/e1/big.csv", b"1," * 2000)
        self.put("experiments/results/e1/small.csv", "1,2\n")
        self.put("resources/MANIFEST.md", "kept\n")
        savepoint.save("earlier")  # .savepoints itself must not be saved into the next one
        snap = savepoint.save("all kinds")
        self.assertEqual(self.names(snap), {
            "SAVEPOINT.json", "STATUS.md", "theory/proofs.md", "theory/setup.md", "paper/main.tex", "使用说明.md",
            "my notes/第 1 稿.md", "team.json", ".claude/settings.json", "experiments/results/e1/small.csv",
            "resources/MANIFEST.md"})
        skipped = {s["path"]: s for s in snap["skipped"]}
        self.assertEqual(skipped["experiments/results/e1/big.csv"]["why"], "too large")
        self.assertEqual(skipped["experiments/results/e1/big.csv"]["size"], 4000)
        self.assertEqual(skipped["experiments/results/e1/model.safetensors"], {
            "path": "experiments/results/e1/model.safetensors", "size": 10, "why": "weights/data"})
        self.assertIn("experiments/results/e1/model.h5", skipped)
        self.assertIn(".claude/settings.local.json", skipped)
        # one line per excluded folder, nothing about what is inside it
        self.assertEqual(skipped[".git/"]["why"], "excluded directory")
        self.assertIn("experiments/data/", skipped)
        self.assertFalse([p for p in skipped if p.endswith("inside.txt")])

    def test_locked_file_is_skipped_not_fatal(self):
        real = savepoint._read

        def read(path: Path) -> bytes:
            if path.name == "setup.md":
                raise PermissionError("locked")
            return real(path)
        savepoint._read = read
        snap = savepoint.save("with a locked file")
        self.assertNotIn("theory/setup.md", self.names(snap))
        self.assertIn("theory/proofs.md", self.names(snap))
        self.assertIn({"path": "theory/setup.md", "size": 6, "why": "locked"}, snap["skipped"])

    def test_copy_to(self):
        other = self.tmp.parent / (self.tmp.name + "-backup") / "deep"
        try:
            snap = savepoint.save("copy me", copy_to=other)
            self.assertEqual((other / f"{snap['id']}.zip").read_bytes(), Path(snap["zip"]).read_bytes())
        finally:
            shutil.rmtree(other.parent, ignore_errors=True)

    def test_list_newest_first_and_corrupt_zip(self):
        a = savepoint.save("first")
        b = savepoint.save("second", kind="gate")
        self.put(".savepoints/20200101-000000-broken.zip", "this is not a zip")
        with zipfile.ZipFile(self.tmp / ".savepoints" / "20200101-000001-nometa.zip", "w") as zf:
            zf.writestr("a.txt", "x")
        listed = savepoint.list_savepoints()
        self.assertEqual([s["id"] for s in listed], [b["id"], a["id"]])
        self.assertEqual(set(listed[0]), {"id", "label", "kind", "created", "stage", "n_files", "bytes"})
        self.assertEqual((listed[0]["kind"], listed[0]["n_files"]), ("gate", len(b["files"])))

    def test_prune(self):
        ids = [savepoint.save(f"s{i}", kind=kind)["id"]
               for i, kind in enumerate(["gate", "pre-restore", "manual", "pre-restore", "rework", "manual", "manual"])]
        would = savepoint.prune(keep=2, dry_run=True)
        self.assertEqual(len(savepoint.list_savepoints()), 7)
        # the two newest stay; of the rest the gate and the newest pre-restore are protected
        self.assertEqual(sorted(would), sorted([ids[1], ids[2], ids[4]]))
        self.assertEqual(savepoint.prune(keep=2), would)
        self.assertEqual(sorted(s["id"] for s in savepoint.list_savepoints()), sorted([ids[0], ids[3], ids[5], ids[6]]))
        self.assertEqual(savepoint.prune(keep=20), [])


class Restore(Sandbox):
    def change(self) -> None:
        self.put("theory/proofs.md", "Proof v2 (wrong)\n")
        (self.tmp / "paper" / "main.tex").unlink()
        (self.tmp / "使用说明.md").unlink()
        self.put("my notes/第 1 稿.md", "edited\n")
        self.put("theory/new lemma.md", "written after the save point\n")

    def test_diff(self):
        snap = savepoint.save("base")
        self.change()
        self.assertEqual(savepoint.diff(snap["id"]), {
            "changed": ["my notes/第 1 稿.md", "theory/proofs.md"], "missing_now": ["paper/main.tex", "使用说明.md"],
            "new_since": ["theory/new lemma.md"], "same": 4})

    def test_restore_brings_back_changed_and_deleted_keeps_new(self):
        before = self.tree()
        snap = savepoint.save("base")
        self.change()
        r = savepoint.restore(snap["id"])
        self.assertEqual(r["restored"], ["my notes/第 1 稿.md", "paper/main.tex", "theory/proofs.md", "使用说明.md"])
        self.assertEqual((r["id"], r["unchanged"], r["kept"], r["not_restored"], r["dry_run"]),
                         (snap["id"], 4, ["theory/new lemma.md"], [], False))
        after = self.tree()
        self.assertEqual(after.pop("theory/new lemma.md"), b"written after the save point\n")
        status_before, status_after = before.pop("STATUS.md"), after.pop("STATUS.md")
        self.assertEqual(after, before)  # byte for byte, CRLF and non-ASCII names included
        # exactly one new decision row, at the end of the table, everything else untouched
        old, new = status_before.decode("utf-8").split("\n"), status_after.decode("utf-8").split("\n")
        added = [line for line in new if line not in old]
        self.assertEqual(len(added), 1)
        self.assertEqual(len(new), len(old) + 1)
        today = time.strftime("%Y-%m-%d")
        self.assertEqual(added[0], f"| {today} | 恢复到存档 {snap['id']}（base） | 恢复前的状态存为 {r['pre_restore']} |")
        at = new.index(added[0])
        self.assertEqual(new[at - 1], "| 2026-01-01 | 选了方向 A | 查新通过 |")
        self.assertEqual(new[:at] + new[at + 1:], old)
        self.assertFalse(list(self.tmp.rglob("*.tmp")))

    def test_pre_restore_undoes_the_restore(self):
        snap = savepoint.save("base")
        self.change()
        just_before = self.tree()
        r = savepoint.restore(snap["id"])
        pre = next(s for s in savepoint.list_savepoints() if s["id"] == r["pre_restore"])
        self.assertEqual(pre["kind"], "pre-restore")
        back = savepoint.restore(r["pre_restore"])
        self.assertIn("theory/proofs.md", back["restored"])
        now = self.tree()
        self.assertEqual(now["theory/proofs.md"], b"Proof v2 (wrong)\n")
        self.assertEqual(now["my notes/第 1 稿.md"], b"edited\n")
        # nothing is ever deleted: the two files the first restore brought back are still there
        self.assertEqual(back["kept"], ["paper/main.tex", "使用说明.md"])
        for rel in back["kept"]:
            now.pop(rel)
        status = now.pop("STATUS.md").decode("utf-8")
        # the old STATUS.md came back, the first restore's decision row was kept, then this rewind was logged
        self.assertEqual(status.count("恢复到存档"), 2)
        self.assertIn(f"恢复到存档 {snap['id']}", status)
        self.assertLess(status.index(f"恢复到存档 {snap['id']}"), status.index(f"恢复到存档 {r['pre_restore']}"))
        just_before.pop("STATUS.md")
        self.assertEqual(now, just_before)

    def test_dry_run_writes_nothing(self):
        snap = savepoint.save("base")
        self.change()
        before, zips = self.tree(), sorted(p.name for p in (self.tmp / ".savepoints").iterdir())
        r = savepoint.restore(snap["id"], dry_run=True)
        self.assertEqual(len(r["restored"]), 4)
        self.assertEqual((r["dry_run"], r["pre_restore"]), (True, None))
        self.assertEqual(self.tree(), before)
        self.assertEqual(sorted(p.name for p in (self.tmp / ".savepoints").iterdir()), zips)

    def test_only_restricts(self):
        snap = savepoint.save("base")
        self.change()
        self.put("theory2/x.md", "new, and not under theory/\n")
        r = savepoint.restore(snap["id"], only=["theory/", "paper\\main.tex"])
        self.assertEqual(r["restored"], ["paper/main.tex", "theory/proofs.md"])
        self.assertEqual((r["unchanged"], r["kept"]), (1, ["theory/new lemma.md"]))
        self.assertEqual(self.get("theory/proofs.md"), b"Proof v1\n")
        self.assertEqual(self.get("my notes/第 1 稿.md"), b"edited\n")
        self.assertFalse((self.tmp / "使用说明.md").exists())

    def test_settings_held_back_unless_named(self):
        snap = savepoint.save("base")
        self.put("team.json", '{"lead": "codex"}')
        self.put(".claude/settings.json", '{"hooks": 2}')
        self.put("theory/setup.md", "Setup v2\n")
        r = savepoint.restore(snap["id"])
        self.assertEqual((r["restored"], r["not_restored"]), (["theory/setup.md"], [".claude/settings.json", "team.json"]))
        self.assertEqual(self.get("team.json"), b'{"lead": "codex"}')
        self.assertEqual(self.get(".claude/settings.json"), b'{"hooks": 2}')
        r = savepoint.restore(snap["id"], only=["team.json", ".claude/"])
        self.assertEqual((r["restored"], r["not_restored"]), ([".claude/settings.json", "team.json"], []))
        self.assertEqual(self.get("team.json"), b'{"lead": "claude"}')
        self.assertEqual(self.get(".claude/settings.json"), b'{"hooks": 1}')

    def test_nothing_to_restore_changes_nothing(self):
        snap = savepoint.save("base")
        before = self.tree()
        r = savepoint.restore(snap["id"])
        self.assertEqual((r["restored"], r["pre_restore"], r["unchanged"]), ([], None, 8))
        self.assertEqual(self.tree(), before)
        self.assertEqual(len(savepoint.list_savepoints()), 1)

    def test_id_fragments(self):
        a = savepoint.save("alpha one")
        b = savepoint.save("beta two")
        self.put("theory/setup.md", "changed\n")
        self.assertEqual(savepoint.restore("alpha-one", dry_run=True)["id"], a["id"])
        self.assertEqual(savepoint.restore(b["id"] + ".zip", dry_run=True)["id"], b["id"])
        with self.assertRaisesRegex(ValueError, "不止一个"):
            savepoint.restore(a["id"][:8], dry_run=True)
        with self.assertRaisesRegex(ValueError, "找不到"):
            savepoint.diff("no-such-save-point")

    def test_malicious_zip_refused(self):
        outside = self.tmp.parent / f"{self.tmp.name}-escaped.txt"
        absolute = (self.tmp.parent / f"{self.tmp.name}-absolute.txt").as_posix()
        folder = self.tmp / ".savepoints"
        folder.mkdir()
        for i, bad in enumerate([f"../{outside.name}", "theory/../../x.txt", absolute, "/abs.txt", "C:/Windows/x.txt",
                                 "C:x.txt", "theory\\..\\..\\x.txt"]):
            snap_id = f"20200101-00000{i}-evil"
            with zipfile.ZipFile(folder / f"{snap_id}.zip", "w") as zf:
                zf.writestr("theory/proofs.md", "overwritten by the attacker\n")
                info = zipfile.ZipInfo("placeholder")
                info.filename = bad  # set after construction, so zipfile does not clean the name up for us
                zf.writestr(info, "evil")
                zf.writestr("SAVEPOINT.json", json.dumps({"id": snap_id, "label": "evil", "kind": "manual",
                                                          "created": 1.0, "stage": "", "files": [], "skipped": []}))
            before = self.tree()
            for call in (lambda: savepoint.restore(snap_id), lambda: savepoint.restore(snap_id, dry_run=True),
                         lambda: savepoint.diff(snap_id)):
                with self.assertRaises(ValueError, msg=bad):
                    call()
            self.assertEqual(self.tree(), before, bad)
            self.assertFalse(outside.exists() or Path(absolute).exists(), bad)
            self.assertEqual(len(list(folder.glob("*.zip"))), i + 1, bad)  # no pre-restore was made either

    def test_restore_does_not_write_what_is_never_saved(self):
        folder = self.tmp / ".savepoints"
        folder.mkdir()
        with zipfile.ZipFile(folder / "20200101-000000-odd.zip", "w") as zf:
            zf.writestr(".git/hooks/pre-commit", "#!/bin/sh\n")
            zf.writestr(".env", "KEY=1\n")
            zf.writestr("theory/proofs.md", "Proof v0\n")
            zf.writestr("SAVEPOINT.json", json.dumps({"label": "packed by hand"}))
        r = savepoint.restore("odd", only=[".git/", ".env", "theory/"])
        self.assertEqual((r["restored"], r["not_restored"]), (["theory/proofs.md"], [".env", ".git/hooks/pre-commit"]))
        self.assertFalse((self.tmp / ".git").exists() or (self.tmp / ".env").exists())

    def test_status_edit_keeps_crlf_and_missing_table(self):
        self.put("STATUS.md", STATUS.replace("\n", "\r\n"))
        snap = savepoint.save("base | with a bar")
        self.put("theory/setup.md", "v2\n")
        r = savepoint.restore(snap["id"])
        text = self.get("STATUS.md").decode("utf-8")
        self.assertNotIn("\n", text.replace("\r\n", ""))
        row = f"| 恢复到存档 {snap['id']}（base with a bar） | 恢复前的状态存为 {r['pre_restore']} |\r\n\r\n## 备注"
        self.assertIn(row, text)
        # table at the very end without a final newline; then no table at all
        self.put("STATUS.md", "## 决策记录\n| 日期 | 决定 | 原因 |\n|---|---|---|")
        snap = savepoint.save("no newline")
        self.put("theory/setup.md", "v3\n")
        savepoint.restore(snap["id"])
        text = self.get("STATUS.md").decode("utf-8")
        self.assertTrue(text.startswith("## 决策记录\n| 日期 | 决定 | 原因 |\n|---|---|---|\n| "))
        self.assertFalse(text.endswith("\n"))
        self.put("STATUS.md", "# no decision table here\n")
        snap = savepoint.save("no table")
        self.put("theory/setup.md", "v4\n")
        savepoint.restore(snap["id"])
        self.assertEqual(self.get("STATUS.md"), b"# no decision table here\n")


class Runs(Sandbox):
    def unit(self, exp: str, name: str, result: bool = False, **state) -> Path:
        folder = self.tmp / "experiments" / "results" / exp / name
        base = {"exp": exp, "unit": name, "config": {}, "config_hash": "abc", "status": "running", "step": 10,
                "total": 100, "started": time.time() - 5000, "updated": time.time(), "every_minutes": 10,
                "command": f"python experiments/src/{exp}/run.py --unit {name}", "pid": 1, "resumed_at": []}
        self.put(f"experiments/results/{exp}/{name}/state.json", json.dumps({**base, **state}))
        if result:
            self.put(f"experiments/results/{exp}/{name}/result.json", "{}")
        return folder

    def test_classify_sort_and_details(self):
        now = time.time()
        self.unit("e1", "done", result=True, status="done", step=100, updated=now - 50)
        self.unit("e1", "alive", updated=now - 20 * 60)                  # 20 min < 3 x 10 min
        self.unit("e1", "dead", updated=now - 31 * 60, step=3200, total=10000)
        self.unit("e1", "short-beat", every_minutes=1, updated=now - 14 * 60)   # the floor is 15 minutes
        self.unit("e1", "short-dead", every_minutes=1, updated=now - 16 * 60)
        self.unit("e2", "boom", status="failed", error="CUDA out of memory", updated=now - 5, total=None)
        self.put("experiments/results/e2/corrupt/state.json", "{half a file")
        self.put("experiments/results/e2/a-list/state.json", "[1, 2]")
        (self.tmp / "experiments" / "results" / "e2" / "empty").mkdir()
        dead = self.tmp / "experiments" / "results" / "e1" / "dead"
        self.put("experiments/results/e1/dead/checkpoints/step_00001000/DONE", "")
        self.put("experiments/results/e1/dead/checkpoints/step_00002000/DONE", "")
        self.put("experiments/results/e1/dead/checkpoints/step_00003000/state.json", "{}")  # no DONE: half written
        (dead / "metrics.jsonl").write_bytes(b'{"step": 3100, "loss": 0.5}\n{"step": 3200, "loss": 0.4}\n{"step": 33')
        rows = savepoint.runs()
        self.assertEqual([(r["unit"], r["status"]) for r in rows], [
            ("boom", "failed"), ("short-dead", "interrupted"), ("dead", "interrupted"),
            ("short-beat", "running"), ("alive", "running"), ("done", "done")])
        by = {r["unit"]: r for r in rows}
        self.assertEqual((by["dead"]["step"], by["dead"]["total"], by["dead"]["percent"]), (3200, 10000, 32.0))
        self.assertEqual((by["dead"]["checkpoints"], by["dead"]["last_metrics"]), (2, {"step": 3200, "loss": 0.4}))
        self.assertAlmostEqual(by["dead"]["age_s"], 31 * 60, delta=30)
        self.assertEqual(by["dead"]["command"], "python experiments/src/e1/run.py --unit dead")
        self.assertEqual((by["boom"]["error"], by["boom"]["percent"], by["boom"]["total"]), ("CUDA out of memory", None, None))
        self.assertEqual((by["alive"]["last_metrics"], by["alive"]["checkpoints"], by["done"]["percent"]), (None, 0, 100.0))
        code, out, _ = self.cli("runs")
        self.assertEqual(code, 0)
        self.assertIn("[中断] e1/dead  3200/10000 (32%)  31 分钟前  继续：python experiments/src/e1/run.py --unit dead", out)
        self.assertIn("[失败] e2/boom", out)
        self.assertIn("[完成] e1/done  100/100 (100%)", out)

    def test_no_runs_and_done_without_result(self):
        self.assertEqual(savepoint.runs(), [])
        self.unit("e1", "half-finished", status="done")
        self.assertEqual(savepoint.runs()[0]["status"], "interrupted")


class CommandLine(Sandbox):
    def test_restore_without_yes_changes_nothing(self):
        code, out, _ = self.cli("save", "关卡 1", "--kind", "gate")
        self.assertEqual(code, 0)
        snap = savepoint.list_savepoints()[0]["id"]
        self.assertIn(snap, out)
        self.put("theory/proofs.md", "Proof v2\n")
        before = self.tree()
        code, out, _ = self.cli("restore", snap)
        self.assertEqual(code, 0)
        self.assertIn("theory/proofs.md", out)
        self.assertIn(f"restore {snap} --yes", out)
        self.assertEqual(self.tree(), before)
        self.assertEqual(len(savepoint.list_savepoints()), 1)
        code, out, _ = self.cli("restore", snap, "--only", "theory/", "--yes")
        self.assertEqual(code, 0)
        self.assertEqual(self.get("theory/proofs.md"), b"Proof v1\n")
        self.assertEqual(len(savepoint.list_savepoints()), 2)

    def test_json_output_parses(self):
        code, out, _ = self.cli("save", "第一个", "--json")
        saved = json.loads(out)
        self.assertEqual((code, saved["label"], saved["kind"]), (0, "第一个", "manual"))
        self.assertIn("第一个", out)  # ensure_ascii=False
        self.put("theory/proofs.md", "Proof v2\n")
        self.assertEqual(json.loads(self.cli("list", "--json")[1])[0]["id"], saved["id"])
        self.assertEqual(json.loads(self.cli("diff", saved["id"], "--json")[1])["changed"], ["theory/proofs.md"])
        dry = json.loads(self.cli("restore", saved["id"], "--json")[1])
        self.assertEqual((dry["dry_run"], dry["restored"]), (True, ["theory/proofs.md"]))
        self.assertEqual(self.get("theory/proofs.md"), b"Proof v2\n")
        self.assertEqual(json.loads(self.cli("runs", "--json")[1]), [])
        self.assertEqual(json.loads(self.cli("prune", "--keep", "0", "--json")[1]), [saved["id"]])
        self.assertEqual(len(savepoint.list_savepoints()), 1)  # no --yes: only listed

    def test_errors_are_plain_and_exit_1(self):
        code, out, err = self.cli("restore", "nothing-like-this", "--yes")
        self.assertEqual((code, out), (1, ""))
        self.assertTrue(err.startswith("错误：找不到存档"))
        self.assertNotIn("Traceback", err)

    def test_human_output_and_prune(self):
        self.put("weights/model.pt", b"\0" * (2**20 + 1))  # just above WEIGHT_MAX_MB
        code, out, _ = self.cli("save", "with weights")
        self.assertIn("weights/model.pt（1.0 MB，权重或数据文件）", out)
        self.assertRegex(out, r"8 个文件，\d+\.\d MB")
        self.cli("save", "second")
        code, out, _ = self.cli("list")
        self.assertIn("共 2 个存档", out)
        code, out, _ = self.cli("prune", "--keep", "1")
        self.assertIn("会删除的存档（1 个）", out)
        self.assertEqual(len(savepoint.list_savepoints()), 2)
        code, out, _ = self.cli("prune", "--keep", "1", "--yes")
        self.assertIn("已删除的存档（1 个）", out)
        self.assertEqual(len(savepoint.list_savepoints()), 1)


def strict_json(text: str):
    """Parse like a strict JSON reader would: NaN / Infinity are not JSON."""
    def refuse(token: str):
        raise ValueError(f"not valid JSON: {token}")
    return json.loads(text, parse_constant=refuse)


class Hardening(Sandbox):
    """Cases found by trying to break the tool: races, odd names, damaged input, Windows specifics."""

    def hand_zip(self, snap_id: str, members: dict[str, str], meta: dict | None = None) -> None:
        folder = self.tmp / ".savepoints"
        folder.mkdir(exist_ok=True)
        with zipfile.ZipFile(folder / f"{snap_id}.zip", "w") as zf:
            for name, text in members.items():
                info = zipfile.ZipInfo("placeholder")
                info.filename = name  # set afterwards, so zipfile does not clean the name up
                zf.writestr(info, text)
            zf.writestr("SAVEPOINT.json", json.dumps(meta if meta is not None else {"label": "by hand"}))

    # ---- two processes at once

    def test_two_saves_in_the_same_second_never_share_a_file(self):
        real_scan, inner = savepoint._scan, []

        def scan():
            if not inner:  # "another process" makes a save point with the same label while we are scanning
                inner.append(None)
                inner.append(savepoint.save("same label"))
            return real_scan()
        savepoint._scan = scan
        try:
            with mock.patch.object(savepoint.time, "time", return_value=float(int(time.time()))):  # one same second
                outer = savepoint.save("same label")
        finally:
            savepoint._scan = real_scan
        self.assertNotEqual(outer["id"], inner[1]["id"])
        zips = sorted(p.name for p in (self.tmp / ".savepoints").glob("*.zip"))
        self.assertEqual(zips, sorted([outer["id"] + ".zip", inner[1]["id"] + ".zip"]))
        for snap in (outer, inner[1]):
            with zipfile.ZipFile(snap["zip"]) as zf:
                self.assertEqual(json.loads(zf.read("SAVEPOINT.json").decode("utf-8"))["id"], snap["id"])
        # nothing but the zips is left behind
        self.assertEqual(sorted(p.name for p in (self.tmp / ".savepoints").iterdir()), zips)

    def test_stale_temp_files_are_swept_but_nothing_else(self):
        folder = self.tmp / ".savepoints"
        old = self.put(".savepoints/.20200101-000000-x.999.tmp", "left by a killed save")
        old_lock = self.put(".savepoints/.20200101-000000-x.lock", "")
        fresh = self.put(".savepoints/.20200101-000001-y.998.tmp", "another save is writing this right now")
        mine = self.put(".savepoints/my notes about backups.txt", "the user's own file")
        two_days_ago = time.time() - 2 * 86400
        for path in (old, old_lock, mine):
            os.utime(path, (two_days_ago, two_days_ago))
        snap = savepoint.save("sweep")
        self.assertEqual(sorted(p.name for p in folder.iterdir()),
                         sorted([fresh.name, mine.name, snap["id"] + ".zip"]))

    # ---- a restore must always be undoable

    def test_restore_holds_back_a_file_the_backup_could_not_take(self):
        savepoint.MAX_FILE_MB = 0.001  # about 1 KB
        self.put("experiments/results/e1/log.csv", "small\n")
        snap = savepoint.save("base")
        grown = b"new rows that exist nowhere else\n" * 200  # now above the limit: a save point leaves it out
        self.put("experiments/results/e1/log.csv", grown)
        self.put("theory/setup.md", "Setup v2\n")
        for dry in (True, False):
            r = savepoint.restore(snap["id"], dry_run=dry)
            self.assertEqual(r["restored"], ["theory/setup.md"], dry)
            self.assertEqual(r["not_restored"], ["experiments/results/e1/log.csv"], dry)
            self.assertEqual(r["reasons"], {"experiments/results/e1/log.csv": "no backup"}, dry)
            self.assertEqual(self.get("experiments/results/e1/log.csv"), grown, dry)
        self.assertEqual(self.get("theory/setup.md"), b"Setup\n")
        code, out, _ = self.cli("restore", snap["id"])
        self.assertEqual(code, 0)

    def test_restore_holds_back_a_file_the_backup_could_not_read(self):
        snap = savepoint.save("base")
        self.put("theory/setup.md", "Setup v2, open in another program\n")
        self.put("theory/proofs.md", "Proof v2\n")
        real = savepoint._read

        def read(path: Path) -> bytes:
            if path.name == "setup.md":
                raise PermissionError("locked")
            return real(path)
        savepoint._read = read
        r = savepoint.restore(snap["id"])
        self.assertEqual((r["restored"], r["not_restored"]), (["theory/proofs.md"], ["theory/setup.md"]))
        self.assertEqual(r["reasons"]["theory/setup.md"], "no backup")
        self.assertEqual(self.get("theory/setup.md"), b"Setup v2, open in another program\n")

    def test_restore_goes_on_when_one_file_is_held_open(self):
        snap = savepoint.save("base")
        self.put("theory/setup.md", "Setup v2\n")
        self.put("theory/proofs.md", "Proof v2\n")
        self.put("paper/main.tex", "v2\n")
        real = os.replace

        def replace(src, dst):
            if str(dst).endswith("setup.md") or str(dst).endswith("STATUS.md"):
                raise PermissionError(13, "The process cannot access the file because it is being used")
            return real(src, dst)
        with mock.patch.object(savepoint.os, "replace", replace), mock.patch.object(savepoint.time, "sleep"):
            r = savepoint.restore(snap["id"])
            self.assertEqual(r["restored"], ["paper/main.tex", "theory/proofs.md"])
            self.assertEqual([f["path"] for f in r["failed"]], ["theory/setup.md"])
            self.assertFalse(r["logged"])  # STATUS.md could not be written either: reported, not fatal
            self.assertEqual(self.get("theory/setup.md"), b"Setup v2\n")
            self.assertEqual(self.get("theory/proofs.md"), b"Proof v1\n")
            self.put("theory/proofs.md", "Proof v3\n")
            code, out, err = self.cli("restore", snap["id"], "--yes")
        self.assertEqual(code, 1)  # something could not be restored: the exit code says so
        self.assertIn("theory/setup.md", out + err)
        self.assertNotIn("Traceback", out + err)
        self.assertFalse(list(self.tmp.rglob("*.tmp")))

    def test_restore_never_replaces_a_folder_or_writes_through_a_file(self):
        self.put("notes", "a file called notes\n")
        self.put("drafts/a.md", "draft\n")
        snap = savepoint.save("base")
        (self.tmp / "notes").unlink()
        self.put("notes/inside.md", "now notes is a folder with the user's work in it\n")
        shutil.rmtree(self.tmp / "drafts")
        self.put("drafts", "now drafts is a file\n")
        self.put("theory/setup.md", "Setup v2\n")
        for dry in (True, False):
            r = savepoint.restore(snap["id"], dry_run=dry)
            self.assertEqual(r["restored"], ["theory/setup.md"])
            self.assertEqual(r["not_restored"], ["drafts/a.md", "notes"])
            self.assertEqual(set(r["reasons"].values()), {"blocked"})
        self.assertEqual(self.get("notes/inside.md"), b"now notes is a folder with the user's work in it\n")
        self.assertEqual(self.get("drafts"), b"now drafts is a file\n")
        self.assertEqual(self.get("theory/setup.md"), b"Setup\n")

    # ---- names

    def test_other_spellings_of_protected_names_are_not_written(self):
        self.hand_zip("20200101-000000-case", {
            ".GIT/hooks/pre-commit": "#!/bin/sh\n", ".Env": "KEY=1\n", "AGENTS.MD": "x", "Team.json": "{}",
            ".Claude/settings.json": "{}", ".claude/Settings.Local.json": "{}", "Resources/Code/x.py": "x",
            "tools/__PYCACHE__/a.py": "x", "theory/proofs.md": "Proof v0\n"})
        r = savepoint.restore("case")
        self.assertEqual(r["restored"], ["theory/proofs.md"])
        self.assertEqual(r["not_restored"], sorted([
            ".GIT/hooks/pre-commit", ".Env", "AGENTS.MD", "Team.json", ".Claude/settings.json",
            ".claude/Settings.Local.json", "Resources/Code/x.py", "tools/__PYCACHE__/a.py"]))
        self.assertEqual(r["reasons"]["Team.json"], "settings")
        self.assertEqual(r["reasons"][".GIT/hooks/pre-commit"], "never saved")
        self.assertEqual(self.get("team.json"), b'{"lead": "claude"}')
        names = {p.name.lower() for p in self.tmp.iterdir()}
        self.assertFalse(names & {".git", ".env", "agents.md", "resources"})
        self.assertFalse((self.tmp / "tools").exists())

    @unittest.skipUnless(os.name == "nt", "Windows naming rules")
    def test_names_windows_cannot_make_are_held_back(self):
        self.put(".git/config", "[core]\n")
        odd = ["NUL", "notes/con.txt", "what?.md", "theory/tail./x.md", ".git./hooks/evil"]
        if (self.tmp / "GIT~1").exists():  # this drive gives .git a short name too
            odd.append("GIT~1/hooks/evil2")
        self.hand_zip("20200101-000000-odd", {**{name: "x" for name in odd}, "theory/proofs.md": "Proof v0\n"})
        r = savepoint.restore("odd")
        self.assertEqual(r["restored"], ["theory/proofs.md"])
        self.assertEqual(r["not_restored"], sorted(odd))
        self.assertFalse((self.tmp / ".git" / "hooks").exists())
        self.assertFalse((self.tmp / "notes").exists())
        self.assertEqual(self.cli("restore", "odd", "--json")[0], 0)

    def test_name_that_is_not_valid_unicode_is_reported_not_fatal(self):
        try:
            self.put("theory/bad\udc80name.md", "x")
        except (OSError, ValueError):
            self.skipTest("this file system refuses such a name")
        snap = savepoint.save("odd name")
        self.assertIn("theory/proofs.md", self.names(snap))
        self.assertEqual(len(self.names(snap)), 9)
        bad = [s for s in snap["skipped"] if s["why"] == "bad name"]
        self.assertEqual(len(bad), 1)
        bad[0]["path"].encode("utf-8")  # printable
        code, out, _ = self.cli("save", "again", "--json")
        self.assertEqual(code, 0)
        strict_json(out)
        self.assertEqual(self.cli("diff", snap["id"])[0], 0)

    def test_very_long_path_round_trips(self):
        rel = "/".join(["deep folder " + "d" * 60] * 5) + "/结果.md"
        target = self.tmp / rel
        long_name = str(target)
        if os.name == "nt":
            long_name = "\\\\?\\" + os.path.abspath(long_name)
        self.assertGreater(len(long_name), 300)
        top = os.path.abspath(str(self.tmp / rel.split("/")[0]))
        # shutil.rmtree in tearDown cannot remove such a path on Windows without the prefix
        self.addCleanup(shutil.rmtree, self.tmp, True)  # cleanups run after tearDown, last one first
        self.addCleanup(shutil.rmtree, "\\\\?\\" + top if os.name == "nt" else top, True)
        os.makedirs(os.path.dirname(long_name))
        with open(long_name, "wb") as f:
            f.write(b"deep v1\n")
        snap = savepoint.save("deep")
        self.assertIn(rel, self.names(snap))
        with open(long_name, "wb") as f:
            f.write(b"deep v2\n")
        self.assertEqual(savepoint.diff(snap["id"])["changed"], [rel])
        r = savepoint.restore(snap["id"])
        self.assertEqual((r["restored"], r["failed"]), ([rel], []))
        with open(long_name, "rb") as f:
            self.assertEqual(f.read(), b"deep v1\n")
        os.remove(long_name)
        self.assertIn(rel, savepoint.restore(snap["id"])["restored"])  # STATUS.md comes back too: it got a row
        with open(long_name, "rb") as f:
            self.assertEqual(f.read(), b"deep v1\n")

    def test_links_are_not_followed(self):
        outside = Path(tempfile.mkdtemp(prefix="ear-outside-"))
        try:
            (outside / "secret.md").write_text("not part of the project\n", encoding="utf-8")
            link = self.tmp / "linked"
            if os.name == "nt":
                done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], capture_output=True)
                if done.returncode:
                    self.skipTest("cannot make a junction here")
            else:
                os.symlink(outside, link, target_is_directory=True)
            snap = savepoint.save("with a link")
            self.assertFalse([n for n in self.names(snap) if n.startswith("linked")])
            self.assertIn({"path": "linked", "size": None, "why": "symlink"}, snap["skipped"])
            # a save point that names a path behind the link is refused: it would write outside the project
            self.hand_zip("20200101-000000-through", {"linked/secret.md": "overwritten\n"})
            with self.assertRaises(ValueError):
                savepoint.restore("through")
            self.assertEqual((outside / "secret.md").read_text(encoding="utf-8"), "not part of the project\n")
        finally:
            if os.name == "nt":
                subprocess.run(["cmd", "/c", "rmdir", str(self.tmp / "linked")], capture_output=True)
            shutil.rmtree(outside, ignore_errors=True)

    @unittest.skipUnless(os.name == "posix", "permission bits")
    def test_executable_bit_survives(self):
        script = self.put("start.sh", "#!/bin/sh\necho v1\n")
        os.chmod(script, 0o755)
        snap = savepoint.save("base")
        self.put("start.sh", "#!/bin/sh\necho v2\n")
        os.chmod(script, 0o755)
        savepoint.restore(snap["id"])
        self.assertEqual(os.stat(script).st_mode & 0o777, 0o755)
        script.unlink()
        savepoint.restore(snap["id"])
        self.assertEqual(os.stat(script).st_mode & 0o777, 0o755)

    # ---- odd file times and sizes

    def test_file_dated_outside_what_zip_can_store(self):
        far = self.put("theory/from the future.md", "x\n")
        os.utime(far, (7_260_000_000, 7_260_000_000))  # year 2200; zip stops at 2107
        snap = savepoint.save("odd dates")
        self.assertIn("theory/from the future.md", self.names(snap))
        with zipfile.ZipFile(snap["zip"]) as zf:
            self.assertIsNone(zf.testzip())

    def test_file_that_grew_while_saving_is_left_out(self):
        savepoint.MAX_FILE_MB = 0.001
        real = savepoint._read

        def read(path: Path) -> bytes:
            return b"x" * 5000 if path.name == "setup.md" else real(path)
        savepoint._read = read
        snap = savepoint.save("growing")
        self.assertNotIn("theory/setup.md", self.names(snap))
        self.assertIn({"path": "theory/setup.md", "size": 5000, "why": "too large"}, snap["skipped"])

    def test_big_file_round_trips_and_copy(self):
        blob = bytes(range(256)) * 9000  # 2.3 MB: several read chunks
        self.put("experiments/results/e1/trace.dat", blob)
        other = self.tmp.parent / (self.tmp.name + " 备份")
        try:
            snap = savepoint.save("big", copy_to=other)
            self.assertEqual((other / f"{snap['id']}.zip").read_bytes(), Path(snap["zip"]).read_bytes())
            self.assertEqual([p.name for p in other.iterdir()], [f"{snap['id']}.zip"])
        finally:
            shutil.rmtree(other, ignore_errors=True)
        self.put("experiments/results/e1/trace.dat", blob[:-1] + b"!")  # same size, last byte differs
        self.assertEqual(savepoint.diff(snap["id"])["changed"], ["experiments/results/e1/trace.dat"])
        savepoint.restore(snap["id"])
        self.assertEqual(self.get("experiments/results/e1/trace.dat"), blob)
        self.assertEqual(savepoint.diff(snap["id"])["changed"], ["STATUS.md"])  # only the row the restore added

    # ---- damaged input

    def test_damaged_zip_is_refused_in_plain_words(self):
        snap = savepoint.save("base")
        self.put("theory/proofs.md", "Proof v2\n")
        good = Path(snap["zip"]).read_bytes()
        folder = self.tmp / ".savepoints"
        with zipfile.ZipFile(folder / "20200101-000002-stored.zip", "w", zipfile.ZIP_STORED) as zf:
            zf.writestr("theory/proofs.md", "Proof v0, stored without compression\n")
            zf.writestr("theory/setup.md", "Setup v0\n")
        raw = (folder / "20200101-000002-stored.zip").read_bytes()
        at = raw.index(b"Setup v0")
        (folder / "20200101-000002-stored.zip").write_bytes(raw[:at] + b"XXXXX" + raw[at + 5:])  # wrong CRC
        (folder / "20200101-000000-cut.zip").write_bytes(good[:len(good) // 2])
        at = good.index(b"theory/proofs.md") + len("theory/proofs.md")
        (folder / "20200101-000001-noise.zip").write_bytes(good[:at] + b"\xff" * 12 + good[at + 12:])
        (folder / "20200101-000003-empty.zip").write_bytes(b"")
        before = self.tree()
        for name in ("cut", "noise", "stored", "empty"):
            for call in (lambda: savepoint.restore(name), lambda: savepoint.diff(name)):
                with self.assertRaisesRegex(ValueError, "损坏", msg=name):
                    call()
            code, out, err = self.cli("restore", name, "--yes")
            self.assertEqual((code, out), (1, ""), name)
            self.assertIn("损坏", err)
            self.assertNotIn("Traceback", err)
        self.assertEqual(self.tree(), before)
        self.assertEqual(len(list(folder.glob("*.zip"))), 5)  # no pre-restore was made
        # list only reads the description, so it still shows the one whose description is intact
        self.assertEqual({s["id"] for s in savepoint.list_savepoints()}, {snap["id"], "20200101-000001-noise"})

    def test_list_survives_nonsense_dates(self):
        for i, created in enumerate([1e20, -1e12, float("nan"), float("inf"), "yesterday", None, True]):
            self.hand_zip(f"20200101-00000{i}-date", {"a.txt": "x"},
                          {"label": "odd", "kind": "manual", "created": created, "files": "not a list"})
        good = savepoint.save("good")
        code, out, err = self.cli("list")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("共 8 个存档", out)
        code, out, _ = self.cli("list", "--json")
        listed = strict_json(out)
        self.assertEqual(len(listed), 8)
        self.assertEqual(listed[0]["id"], good["id"])
        self.assertEqual(savepoint.prune(keep=20), [])

    def test_runs_with_nonsense_numbers_and_nan_metrics(self):
        base = {"exp": "e1", "status": "running", "step": 5, "total": 10, "updated": time.time(), "every_minutes": 10}
        odd = {"nan-loss": {}, "inf-step": {"step": float("inf")}, "inf-total": {"total": float("inf")},
               "nan-beat": {"updated": float("nan")}, "nan-every": {"every_minutes": float("nan"), "updated": 5.0},
               "strings": {"step": "7", "total": "x", "updated": "now", "every_minutes": None, "status": ["odd"]},
               "huge": {"step": 10**400, "total": 10**400}}
        for name, extra in odd.items():
            self.put(f"experiments/results/e1/{name}/state.json", json.dumps({**base, "unit": name, **extra}))
        self.put("experiments/results/e1/nan-loss/metrics.jsonl", '{"step": 5, "loss": NaN, "best": -Infinity}\n')
        rows = {r["unit"]: r for r in savepoint.runs()}
        self.assertEqual(len(rows), 7)
        self.assertEqual(rows["nan-beat"]["status"], "interrupted")   # no usable heartbeat: do not call it alive
        self.assertEqual(rows["nan-every"]["status"], "interrupted")  # falls back to the 15-minute floor
        self.assertEqual(rows["strings"]["status"], "failed")
        self.assertEqual((rows["inf-step"]["step"], rows["inf-total"]["total"]), (0, None))
        for argv in (["runs"], ["runs", "--json"]):
            code, out, err = self.cli(*argv)
            self.assertEqual((code, err), (0, ""), argv)
        parsed = {r["unit"]: r for r in strict_json(out)}
        self.assertEqual(parsed["nan-loss"]["last_metrics"], {"step": 5, "loss": None, "best": None})

    # ---- command line

    def test_only_accepts_the_spellings_people_type(self):
        snap = savepoint.save("base")
        self.put("theory/proofs.md", "Proof v2\n")
        self.put("paper/main.tex", "v2\n")
        r = savepoint.restore(snap["id"], only=[str(self.tmp / "theory"), "./paper/main.tex", "papper/"], dry_run=True)
        self.assertEqual(r["restored"], ["paper/main.tex", "theory/proofs.md"])
        self.assertEqual(r["only_unmatched"], ["papper"])
        code, out, _ = self.cli("restore", snap["id"], "--only", "papper/")
        self.assertEqual(code, 0)
        self.assertIn("papper", out)
        self.assertIn("存档里没有", out)
        self.assertEqual(savepoint.restore(snap["id"], only=["THEORY\\"], dry_run=True)["restored"], ["theory/proofs.md"])
        self.assertEqual(len(savepoint.restore(snap["id"], only=["."], dry_run=True)["restored"]), 2)
        with self.assertRaisesRegex(ValueError, "不在项目文件夹里"):
            savepoint.restore(snap["id"], only=[str(self.tmp.parent / "elsewhere")], dry_run=True)

    def test_json_error_is_json(self):
        code, out, err = self.cli("restore", "nothing-like-this", "--json")
        self.assertEqual(code, 1)
        self.assertIn("找不到存档", strict_json(out)["error"])
        self.assertTrue(err.startswith("错误："))

    def test_empty_project(self):
        empty = self.tmp / "empty"
        empty.mkdir()
        savepoint.ROOT = empty
        self.assertEqual((savepoint.list_savepoints(), savepoint.runs(), savepoint.prune()), ([], [], []))
        snap = savepoint.save("nothing yet")
        self.assertEqual((snap["files"], snap["stage"]), ([], ""))
        self.assertEqual(savepoint.diff(snap["id"]), {"changed": [], "missing_now": [], "new_since": [], "same": 0})
        self.assertEqual(savepoint.restore(snap["id"])["restored"], [])
        for argv in (["list"], ["runs"], ["prune"], ["diff", snap["id"]], ["restore", snap["id"], "--yes"]):
            self.assertEqual(self.cli(*argv)[0], 0, argv)

    def test_real_command_line_in_a_folder_with_spaces_and_no_utf8_terminal(self):
        project = self.tmp / "my 项目 folder"
        (project / "tools").mkdir(parents=True)
        shutil.copy(savepoint.__file__, project / "tools" / "savepoint.py")
        (project / "使用说明.md").write_bytes(b"v1\n")
        (project / "STATUS.md").write_bytes(STATUS.encode("utf-8"))
        env = {**os.environ, "PYTHONIOENCODING": "ascii", "PYTHONUTF8": "0"}

        def run(*argv: str) -> tuple[int, str, str]:
            done = subprocess.run([sys.executable, str(project / "tools" / "savepoint.py"), *argv],
                                  capture_output=True, env=env, cwd=str(self.tmp), timeout=120)
            return done.returncode, done.stdout.decode("utf-8"), done.stderr.decode("utf-8")
        code, out, err = run("save", "关卡 1 汇报前", "--kind", "gate", "--json")
        self.assertEqual((code, err), (0, ""))
        saved = strict_json(out)
        self.assertEqual(saved["label"], "关卡 1 汇报前")
        self.assertIn("使用说明.md", [f["path"] for f in saved["files"]])
        self.assertNotIn("tools/__pycache__/", [f["path"] for f in saved["files"]])
        (project / "使用说明.md").write_bytes(b"v2\n")
        code, out, err = run("restore", saved["id"], "--yes")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("使用说明.md", out)
        self.assertEqual((project / "使用说明.md").read_bytes(), b"v1\n")
        code, out, err = run("restore", "no-such-id", "--yes")
        self.assertEqual((code, out), (1, ""))
        self.assertTrue(err.startswith("错误：找不到存档"), err)
        self.assertEqual(run("prune", "--keep", "-1")[0], 1)
        self.assertEqual(run("nonsense")[0], 2)


class Review(Sandbox):
    """Defects found in review: experiment units, what restore may touch, hints, speed."""

    def unit(self, exp: str, name: str, **state) -> str:
        base = {"exp": exp, "unit": name, "status": "running", "step": 10, "total": 100,
                "updated": time.time(), "every_minutes": 10, "command": "python run.py"}
        rel = f"experiments/results/{exp}/{name}"
        self.put(f"{rel}/state.json", json.dumps({**base, **state}))
        return rel

    def fake_ckpt(self, answers: dict):
        """Stands in for tools/ckpt.py: answers by the unit folder's name; None for the others."""
        return mock.patch.object(savepoint, "ckpt", types.SimpleNamespace(
            is_running=lambda folder: answers.get(Path(folder).name)))

    # ---- 1. runs() asks the lock first

    def test_runs_ask_the_lock_before_the_heartbeat(self):
        now = time.time()
        self.unit("e1", "held-old", updated=now - 7200, argv=["python", "run.py", "--unit", "held-old"])
        self.unit("e1", "free-fresh", updated=now)
        self.unit("e1", "unknown-old", updated=now - 7200)
        self.unit("e1", "unknown-fresh", updated=now)
        with self.fake_ckpt({"held-old": True, "free-fresh": False}):
            rows = {r["unit"]: r for r in savepoint.runs()}
        self.assertEqual({u: r["status"] for u, r in rows.items()}, {
            "held-old": "running", "free-fresh": "interrupted", "unknown-old": "interrupted", "unknown-fresh": "running"})
        self.assertAlmostEqual(rows["held-old"]["age_s"], 7200, delta=30)
        self.assertEqual(rows["held-old"]["argv"], ["python", "run.py", "--unit", "held-old"])
        self.assertNotIn("argv", rows["free-fresh"])
        with mock.patch.object(savepoint, "ckpt", None):  # ckpt.py not there: the heartbeat alone decides
            rows = {r["unit"]: r["status"] for r in savepoint.runs()}
        self.assertEqual(rows, {"held-old": "interrupted", "free-fresh": "running",
                                "unknown-old": "interrupted", "unknown-fresh": "running"})

    # ---- 2. small files with a weight/data extension are ordinary results

    def test_small_weight_extension_files_are_saved_and_restored(self):
        self.assertEqual(savepoint.WEIGHT_MAX_MB, 1)
        savepoint.WEIGHT_MAX_MB = 0.001  # about 1 KB
        for ext in savepoint.WEIGHT_EXT:
            self.put(f"experiments/results/e1/curve{ext}", b"small" + ext.encode())
        self.put("experiments/results/e1/model.pt", b"\0" * 2000)
        snap = savepoint.save("arrays")
        for ext in savepoint.WEIGHT_EXT:
            self.assertIn(f"experiments/results/e1/curve{ext}", self.names(snap))
        self.assertNotIn("experiments/results/e1/model.pt", self.names(snap))
        self.assertIn({"path": "experiments/results/e1/model.pt", "size": 2000, "why": "weights/data"}, snap["skipped"])
        self.put("experiments/results/e1/curve.npy", b"overwritten")
        (self.tmp / "experiments/results/e1/curve.npz").unlink()
        for dry in (True, False):
            r = savepoint.restore(snap["id"], dry_run=dry)
            self.assertEqual(r["restored"], ["experiments/results/e1/curve.npy", "experiments/results/e1/curve.npz"])
            self.assertEqual(r["not_restored"], [])
        self.assertEqual(self.get("experiments/results/e1/curve.npy"), b"small.npy")
        self.assertEqual(self.get("experiments/results/e1/curve.npz"), b"small.npz")

    def test_restore_does_not_judge_by_extension_but_keeps_the_backup_rule(self):
        savepoint.WEIGHT_MAX_MB = 0.001
        self.put("out/table.parquet", b"v1")
        self.put("out/grown.npy", b"v1")
        snap = savepoint.save("base")
        self.put("out/table.parquet", b"v2")
        grown = b"x" * 3000  # now too large for a weight/data file: the pre-restore save would leave it out
        self.put("out/grown.npy", grown)
        folder = self.tmp / ".savepoints"
        with zipfile.ZipFile(folder / "20200101-000000-hand.zip", "w") as zf:
            zf.writestr("out/packed.pt", b"y" * 5000)  # packed by hand, larger than save() would take
            zf.writestr(".env", "KEY=1\n")
            zf.writestr("a.tmp", "x")
        r = savepoint.restore(snap["id"])
        self.assertEqual((r["restored"], r["reasons"]), (["out/table.parquet"], {"out/grown.npy": "no backup"}))
        self.assertEqual(self.get("out/grown.npy"), grown)
        r = savepoint.restore("hand", dry_run=True)
        self.assertEqual(r["restored"], ["out/packed.pt"])
        self.assertEqual(r["reasons"], {".env": "never saved", "a.tmp": "never saved"})

    # ---- 3. a unit's run records are not reverted on their own

    def test_run_records_are_held_back_unless_the_unit_is_named(self):
        u1 = self.unit("e1", "u1", step=10)
        self.put(f"{u1}/metrics.jsonl", '{"step": 10}\n')
        self.put(f"{u1}/result.json", '{"acc": 0.1}')
        self.put(f"{u1}/curve.csv", "1,2\n")
        self.put(f"{u1}/curve.npy", b"v1")
        self.put(f"{u1}/logs/state.json", "not directly inside the unit\n")
        self.put("experiments/results/e1/summary.csv", "v1\n")
        self.put("experiments/results/e1/notes/result.json", "a folder without state.json\n")
        self.unit("e1", "u10", step=1)
        snap = savepoint.save("base")
        records = [f"{u1}/metrics.jsonl", f"{u1}/result.json", f"{u1}/state.json"]
        others = ["experiments/results/e1/notes/result.json", "experiments/results/e1/summary.csv",
                  f"{u1}/curve.csv", f"{u1}/curve.npy", f"{u1}/logs/state.json"]
        for rel in records + others:
            self.put(rel, "later\n")
        (self.tmp / u1 / "state.json").unlink()  # even gone from disk: the save point says it is a unit
        self.put("experiments/results/e1/u10/state.json", "later\n")
        with mock.patch.object(savepoint, "ckpt", None):
            u10 = "experiments/results/e1/u10/state.json"
            for only in (None, ["experiments/"], ["experiments/results/"], ["experiments/results/e1"]):
                r = savepoint.restore(snap["id"], only=only, dry_run=True)
                self.assertEqual(r["restored"], sorted(others), only)
                self.assertEqual(r["reasons"], {rel: "run record" for rel in records + [u10]}, only)
            # naming u10 (or something that only looks like u1) does not name u1
            r = savepoint.restore(snap["id"], dry_run=True, only=[
                "experiments\\results\\e1\\u10", "experiments/results/e1/u1x", "experiments"])
            self.assertEqual(r["restored"], sorted(others + [u10]))
            self.assertEqual(r["not_restored"], sorted(records))
            code, out, _ = self.cli("restore", snap["id"])
            self.assertIn("实验运行记录（存档里没有模型检查点，改回旧记录会和现有检查点对不上；要重做这个实验请换一个实验名）（4 个）", out)
            for only in ([u1], [u1 + "/"], ["./" + u1.replace("/", "\\")], [str(self.tmp / u1)], [u1.upper()]):
                r = savepoint.restore(snap["id"], only=only, dry_run=True)
                self.assertEqual((r["restored"], r["not_restored"]),
                                 (sorted(records + [o for o in others if o.startswith(u1)]), []), only)
            r = savepoint.restore(snap["id"], only=[f"{u1}/state.json"], dry_run=True)
            self.assertEqual(r["restored"], [f"{u1}/state.json"])
            r = savepoint.restore(snap["id"])
            self.assertEqual(r["not_restored"], sorted(records + ["experiments/results/e1/u10/state.json"]))
            self.assertEqual(self.get(f"{u1}/metrics.jsonl"), b"later\n")
            self.assertEqual(self.get(f"{u1}/curve.csv"), b"1,2\n")
            self.assertFalse((self.tmp / u1 / "state.json").exists())
            r = savepoint.restore(snap["id"], only=[u1])
            self.assertEqual(r["restored"], sorted(records))
            self.assertEqual(self.get(f"{u1}/result.json"), b'{"acc": 0.1}')

    # ---- 4. a running unit is never touched

    def test_running_unit_is_never_touched(self):
        u1, u2 = self.unit("e1", "u1"), self.unit("e1", "u2")
        for u in (u1, u2):
            self.put(f"{u}/curve.csv", "v1\n")
            self.put(f"{u}/plots/loss.svg", "v1\n")
        snap = savepoint.save("base")
        for u in (u1, u2):
            self.put(f"{u}/curve.csv", "v2\n")
            self.put(f"{u}/plots/loss.svg", "v2\n")
            self.put(f"{u}/state.json", "{}")
        mine = sorted([f"{u1}/curve.csv", f"{u1}/plots/loss.svg", f"{u1}/state.json"])
        zips = len(list((self.tmp / ".savepoints").glob("*.zip")))
        with self.fake_ckpt({"u1": True, "u2": False}):
            for only in (None, [u1], [f"{u1}/curve.csv", f"{u1}/plots", f"{u1}/state.json"]):
                for dry in (True, False):
                    r = savepoint.restore(snap["id"], only=only, dry_run=dry)
                    self.assertEqual([p for p in r["not_restored"] if p.startswith(u1)], mine, (only, dry))
                    self.assertEqual({r["reasons"][p] for p in mine}, {"running"}, (only, dry))
                    self.assertFalse([p for p in r["restored"] if p.startswith(u1)], (only, dry))
                if only == [u1]:  # nothing else to do: not even a pre-restore save point was made
                    self.assertEqual(len(list((self.tmp / ".savepoints").glob("*.zip"))), zips + 1)
            self.assertEqual(self.get(f"{u1}/curve.csv"), b"v2\n")
            self.assertEqual(self.get(f"{u1}/state.json"), b"{}")
            self.assertEqual(self.get(f"{u2}/curve.csv"), b"v1\n")  # the stopped unit's results did come back
            code, out, _ = self.cli("restore", snap["id"], "--only", u1)
            self.assertEqual(code, 0)
            self.assertIn("没有恢复：这个实验单元正在运行，先停掉它再恢复（3 个）", out)
        # no lock to ask: a fresh heartbeat in state.json counts as running, a stale one does not
        for answers in ({}, None):
            with (self.fake_ckpt(answers) if answers is not None else mock.patch.object(savepoint, "ckpt", None)):
                self.unit("e1", "u1", updated=time.time())
                r = savepoint.restore(snap["id"], only=[u1], dry_run=True)
                self.assertEqual((r["restored"], set(r["reasons"].values())), ([], {"running"}))
                self.unit("e1", "u1", updated=time.time() - 7200)
                r = savepoint.restore(snap["id"], only=[u1], dry_run=True)
                self.assertEqual((r["restored"], r["not_restored"]), (mine, []))
                self.unit("e1", "u1", status="done", updated=time.time())
                self.assertEqual(savepoint.restore(snap["id"], only=[u1], dry_run=True)["restored"], mine)

    # ---- 5. the workflow's own files are not research state

    def test_workflow_files_are_held_back_unless_named(self):
        flow = [".github/workflows/ci.yml", "CLAUDE.en.md", "CLAUDE.md", "tests/test_x.py", "tools/sub/helper.py", "tools/x.py"]
        research = ["00_idea/idea.md", "docs/CLAUDE.md", "my tools/x.py"]
        for rel in flow + research:
            self.put(rel, "v1\n")
        snap = savepoint.save("base")
        for rel in flow + research:
            self.put(rel, "v2\n")
        (self.tmp / "tools" / "x.py").unlink()
        for dry in (True, False):
            r = savepoint.restore(snap["id"], dry_run=dry)
            self.assertEqual((r["restored"], r["not_restored"]), (sorted(research), sorted(flow)), dry)
            self.assertEqual(set(r["reasons"].values()), {"workflow"}, dry)
        self.assertEqual(self.get("CLAUDE.md"), b"v2\n")
        self.assertFalse((self.tmp / "tools" / "x.py").exists())
        self.assertEqual(self.get("00_idea/idea.md"), b"v1\n")
        code, out, _ = self.cli("restore", snap["id"])
        self.assertIn("没有恢复：流程本身的文件（规则、工具）；要一起恢复请用 --only 点名（6 个）", out)
        r = savepoint.restore(snap["id"], only=["tools/", "CLAUDE.md", ".github"])
        self.assertEqual(r["restored"], [".github/workflows/ci.yml", "CLAUDE.md", "tools/sub/helper.py", "tools/x.py"])
        self.assertEqual(self.get("tools/x.py"), b"v1\n")
        self.assertEqual(self.get("tests/test_x.py"), b"v2\n")

    # ---- 6. the printed undo command really undoes

    def test_undo_hint_repeats_only_and_really_undoes(self):
        u1 = self.unit("e1", "u1", status="done")
        self.put("odd dir/it's $HOME & co.md", "v1\n")
        self.put("odd dir/plain.md", "v1\n")
        snap = savepoint.save("base")
        self.put("team.json", '{"lead": "codex"}')
        self.put(f"{u1}/state.json", '{"status": "failed"}')
        self.put("my notes/第 1 稿.md", "edited\n")
        self.put("odd dir/it's $HOME & co.md", "v2\n")
        self.put("theory/proofs.md", "not named: stays\n")
        self.put("odd dir/plain.md", "not named either\n")
        before = self.tree()
        only = ["team.json", u1, "my notes/", "odd dir\\it's $HOME & co.md"]
        named = ["team.json", u1, "my notes", "odd dir/it's $HOME & co.md"]

        def words_of(out: str, mark: str) -> list[str]:
            """The command printed after `mark`, split the way the shell would split it."""
            hint = next(line for line in out.splitlines() if mark in line).split("：")[-1]
            if os.name != "nt":
                return shlex.split(hint)
            # double quotes, as cmd and PowerShell both take them
            self.assertIn('"my notes"', hint)
            self.assertIn('"odd dir/it\'s $HOME & co.md"', hint)
            return [w for i, part in enumerate(hint.split('"')) for w in ([part] if i % 2 else part.split())]
        with mock.patch.object(savepoint, "ckpt", None):
            code, out, _ = self.cli("restore", snap["id"], "--only", *only)
            self.assertEqual(words_of(out, "请加 --yes"), [  # the preview repeats --only too
                savepoint.python_name(), "tools/savepoint.py", "restore", snap["id"], "--only", *named, "--yes"])
            self.assertEqual(self.tree(), before)
            code, out, _ = self.cli("restore", snap["id"], "--only", *only, "--yes")
            self.assertEqual(code, 0)
            self.assertEqual(self.get("team.json"), b'{"lead": "claude"}')
            self.assertEqual(self.get("odd dir/it's $HOME & co.md"), b"v1\n")
            pre = savepoint.list_savepoints()[0]["id"]
            words = words_of(out, "想撤销")
            self.assertEqual(words, [savepoint.python_name(), "tools/savepoint.py", "restore", pre, "--only", *named, "--yes"])
            code, out, _ = self.cli(*words[2:])  # run exactly what was printed
            self.assertEqual(code, 0)
        after = self.tree()
        self.assertNotEqual(after.pop("STATUS.md"), before.pop("STATUS.md"))  # the decision rows stay
        self.assertEqual(after, before)
        # without --only nothing is added to the command
        self.put("theory/setup.md", "v2\n")
        code, out, _ = self.cli("restore", snap["id"], "--only", ".", "--yes")
        self.assertRegex(out, r"tools/savepoint\.py restore \S+-pre-restore(-\d+)? --yes\n")

    # ---- 7. the name of the Python command

    def test_python_name_is_used_in_every_hint(self):
        self.assertEqual(savepoint.python_name(), savepoint.PY)
        self.assertIn(savepoint.PY, ("python", "python3"))
        if os.name == "nt":
            self.assertEqual(savepoint.PY, "python")
        else:
            self.assertEqual(savepoint.PY, "python" if shutil.which("python") else "python3")
        with mock.patch.object(savepoint, "PY", "python3"):
            self.assertEqual(savepoint.python_name(), "python3")
            texts = [self.cli("list")[1], self.cli("restore", "no-such")[2]]
            snap = savepoint.save("base")
            for i in range(3):
                savepoint.save(f"more {i}")
            self.put("theory/proofs.md", "Proof v2\n")
            texts.append(self.cli("restore", snap["id"])[1])
            texts.append(self.cli("restore", snap["id"], "--yes")[1])
            texts.append(self.cli("prune", "--keep", "1")[1])
            (self.tmp / ".savepoints" / "20200101-000000-cut.zip").write_bytes(b"PK\x03\x04 not a zip")
            texts.append(self.cli("diff", "cut")[2])
            texts.append(self.cli("restore", snap["id"][:6])[2] + self.cli("restore", "zzz")[2])
        for text in texts:
            self.assertIn("python3 tools/savepoint.py", text)
            self.assertNotRegex(text, r"(?<![\w.])python tools/savepoint\.py")

    # ---- 8. the dashboard lists the save points every few seconds

    def test_list_does_not_reopen_an_unchanged_zip(self):
        a = savepoint.save("first")
        b = savepoint.save("second")
        self.put(".savepoints/20200101-000000-broken.zip", "this is not a zip")
        opened: list[str] = []
        real = zipfile.ZipFile

        def counting(file, *args, **kwargs):
            opened.append(Path(str(file)).name)
            return real(file, *args, **kwargs)
        with mock.patch.object(savepoint.zipfile, "ZipFile", counting):
            first = savepoint.list_savepoints()
            self.assertEqual(sorted(opened), sorted([a["id"] + ".zip", b["id"] + ".zip", "20200101-000000-broken.zip"]))
            del opened[:]
            second = savepoint.list_savepoints()
            self.assertEqual(opened, [])  # nothing changed: nothing reopened, not even the broken one
            self.assertEqual(second, first)
            self.assertEqual([(s["id"], s["n_files"]) for s in second],
                             [(b["id"], len(b["files"])), (a["id"], len(a["files"]))])
            second[0]["label"] = "changed by the caller"  # must not leak into the cache
            self.assertEqual(savepoint.list_savepoints(), first)
            # a zip that changed is read again; one that disappeared is gone from the list
            self.put("theory/extra.md", "x\n")
            os.unlink(a["zip"])
            with real(b["zip"], "a") as zf, warnings.catch_warnings():
                warnings.simplefilter("ignore")  # a second SAVEPOINT.json on purpose: the last one counts
                zf.writestr("SAVEPOINT.json", json.dumps({"label": "rewritten", "kind": "gate", "created": 5.0,
                                                          "files": [1, 2, 3]}))
            del opened[:]
            third = savepoint.list_savepoints()
            self.assertEqual(opened, [b["id"] + ".zip"])
            self.assertEqual([(s["id"], s["label"], s["n_files"], s["bytes"]) for s in third],
                             [(b["id"], "rewritten", 3, Path(b["zip"]).stat().st_size)])
            c = savepoint.save("third")
            del opened[:]
            self.assertEqual([s["id"] for s in savepoint.list_savepoints()], [c["id"], b["id"]])
            self.assertEqual(opened, [c["id"] + ".zip"])
        mine = [k for k in savepoint._SUMMARIES if Path(k).parent == self.tmp / ".savepoints"]
        self.assertEqual(len(mine), 3)  # b, c and the broken one: the removed zip's entry is not kept for ever

    def test_list_from_many_threads(self):
        ids = [savepoint.save(f"s{i}")["id"] for i in range(5)]
        results, errors = [], []

        def work():
            try:
                for _ in range(20):
                    results.append([s["id"] for s in savepoint.list_savepoints()])
            except Exception as e:  # noqa: BLE001 - whatever goes wrong in a thread must fail the test
                errors.append(e)
        threads = [threading.Thread(target=work) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 160)
        self.assertTrue(all(r == ids[::-1] for r in results))

    # ---- 9. what a save left out, for whoever shows it

    def test_save_reports_the_files_a_researcher_might_miss(self):
        savepoint.MAX_FILE_MB, savepoint.WEIGHT_MAX_MB = 0.002, 0.001
        self.put("experiments/results/e1/model.pt", b"\0" * 1500)
        self.put("experiments/results/e1/big.csv", b"1," * 2000)
        for rel in (".git/config", "experiments/data/x.csv", ".env", "AGENTS.md", "a.tmp", "b.pyc",
                    "experiments/results/e1/u1/.lock"):
            self.put(rel, "no")
        real = savepoint._read

        def read(path: Path) -> bytes:
            if path.name == "setup.md":
                raise PermissionError("locked")
            return real(path)
        savepoint._read = read
        snap = savepoint.save("partial")
        self.assertEqual(snap["skipped_files"], [
            {"path": "experiments/results/e1/big.csv", "size": 4000, "why": "too large"},
            {"path": "experiments/results/e1/model.pt", "size": 1500, "why": "weights/data"},
            {"path": "theory/setup.md", "size": 6, "why": "locked"}])
        self.assertTrue(all(s in snap["skipped"] for s in snap["skipped_files"]))
        with zipfile.ZipFile(snap["zip"]) as zf:  # the description inside the zip keeps its shape
            self.assertNotIn("skipped_files", json.loads(zf.read("SAVEPOINT.json").decode("utf-8")))
        savepoint._read = real
        self.assertEqual(json.loads(self.cli("save", "again", "--json")[1])["skipped_files"], snap["skipped_files"][:2])
        code, out, _ = self.cli("save", "human")
        self.assertIn("没有存进去的文件（2 个）", out)
        self.assertNotIn(".env", out)
        self.assertNotIn("AGENTS.md", out)
        for i in range(13):
            self.put(f"out/w{i:02d}.pt", b"\0" * 1500)
        code, out, _ = self.cli("save", "fifteen")
        self.assertIn("没有存进去的文件（15 个）", out)
        self.assertIn("out/w12.pt", out)
        self.assertNotIn("还有", out)
        self.put("out/w13.pt", b"\0" * 1500)
        code, out, _ = self.cli("save", "sixteen")
        self.assertIn("没有存进去的文件（16 个）", out)
        self.assertIn("… 还有 1 个", out)
        self.assertNotIn("out/w13.pt", out)

    # ---- 10. NaN never reaches a JSON reader

    def test_strict_and_runs_metrics(self):
        self.assertIs(savepoint._strict, savepoint.strict)
        nan, inf = float("nan"), float("inf")
        self.assertEqual(savepoint.strict({"a": nan, "b": [1.5, inf, (-inf, "x", None)], 3: {"c": nan}, "d": True}),
                         {"a": None, "b": [1.5, None, [None, "x", None]], "3": {"c": None}, "d": True})
        u = self.unit("e1", "diverged")
        self.put(f"{u}/metrics.jsonl", '{"step": 5, "loss": NaN, "hist": [Infinity, 1.0], "sub": {"g": -Infinity}}\n')
        rows = savepoint.runs()
        self.assertEqual(rows[0]["last_metrics"], {"step": 5, "loss": None, "hist": [None, 1.0], "sub": {"g": None}})
        strict_json(json.dumps(rows, allow_nan=False))

    # ---- 11. the clock was set back

    def test_clock_set_back_never_costs_the_save_point_just_made(self):
        now = time.time()
        with mock.patch.object(savepoint.time, "time", return_value=now + 3 * 86400):  # made while the clock ran ahead
            ahead = [savepoint.save(f"ahead {i}")["id"] for i in range(2)]
        latest = savepoint.save("made last, dated earlier")["id"]  # the clock is right again
        self.assertEqual([s["id"] for s in savepoint.list_savepoints()], [ahead[1], ahead[0], latest])
        self.assertEqual(savepoint.prune(keep=1, dry_run=True), [ahead[0]])
        self.assertEqual(savepoint.prune(keep=1), [ahead[0]])
        self.assertEqual([s["id"] for s in savepoint.list_savepoints()], [ahead[1], latest])
        self.assertEqual(savepoint.prune(keep=0), [ahead[1], latest])  # "keep none" is taken at its word
        self.assertEqual(savepoint.list_savepoints(), [])

    def test_same_recorded_time_orders_by_the_timestamp_in_the_id(self):
        folder = self.tmp / ".savepoints"
        folder.mkdir()
        for snap_id in ("20240101-000000-zzz", "20240301-000000-aaa", "20240201-000000-mmm", "handmade"):
            with zipfile.ZipFile(folder / f"{snap_id}.zip", "w") as zf:
                zf.writestr("SAVEPOINT.json", json.dumps({"label": snap_id, "created": 1700000000.0, "files": []}))
        self.assertEqual([s["id"] for s in savepoint.list_savepoints()],
                         ["20240301-000000-aaa", "20240201-000000-mmm", "20240101-000000-zzz", "handmade"])


if __name__ == "__main__":
    unittest.main()

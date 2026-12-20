"""Tests for tools/ckpt.py and the experiment template. Standard library only:

    python -m unittest discover -s tests -v
"""
from __future__ import annotations

import errno
import importlib.util
import io
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import ckpt  # noqa: E402

TEMPLATE = ROOT / "experiments" / "src" / "_template" / "run.py"


def tree(folder: Path) -> dict:
    """Every file under `folder` with its bytes, to check that nothing changed."""
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


class Sandbox(unittest.TestCase):
    """Point ckpt at a throw-away project folder, so tests never touch real files."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ckpt-test-")).resolve()
        self._root = ckpt.ROOT
        ckpt.ROOT = self.tmp
        # finish() and fail() tell tools/notify.py, when the project has it; a throw-away unit must not
        # send anybody a message. None makes "import notify" fail, as when the file is not there.
        self._notify = sys.modules.get("notify", self)
        sys.modules["notify"] = None

    def tearDown(self):
        getattr(ckpt, "_release_all", lambda: None)()  # open lock files would keep the folder on Windows
        ckpt.ROOT = self._root
        if self._notify is self:
            sys.modules.pop("notify", None)
        else:
            sys.modules["notify"] = self._notify
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_(self, unit: str = "u", config: dict | None = None, **kwargs) -> ckpt.Run:
        return ckpt.Run("exp", unit, config or {"lr": 0.1}, **kwargs)

    def steps(self, run: ckpt.Run) -> list[str]:
        return sorted(p.name for p in (run.dir / "checkpoints").iterdir())


class AtomicWrite(Sandbox):
    def test_writes_replaces_and_leaves_no_temp_files(self):
        target = self.tmp / "子目录" / "使用说明.md"
        ckpt.atomic_write(target, "第一版")
        ckpt.atomic_write(target, b"second")
        self.assertEqual(target.read_bytes(), b"second")
        ckpt.atomic_json(target.with_name("a.json"), {"名字": 1})
        self.assertEqual(json.loads(target.with_name("a.json").read_text(encoding="utf-8")), {"名字": 1})
        self.assertEqual(sorted(p.name for p in target.parent.iterdir()), ["a.json", "使用说明.md"])

    def test_config_hash_ignores_key_order(self):
        self.assertEqual(ckpt.config_hash({"a": 1, "b": [1, 2]}), ckpt.config_hash({"b": [1, 2], "a": 1}))
        self.assertNotEqual(ckpt.config_hash({"a": 1}), ckpt.config_hash({"a": 2}))


class Checkpoints(Sandbox):
    def test_fresh_run_save_resume(self):
        run = self.run_(total=10)
        self.assertEqual(run.dir, self.tmp / "experiments" / "results" / "exp" / "u")
        self.assertFalse(run.dir.exists(), "creating a Run must not write anything")
        self.assertIsNone(run.resume())
        run.save(3, {"x": [1.5, 2.5]}, write_files=lambda d: (d / "big.bin").write_bytes(b"abc"))
        self.assertTrue((run.checkpoint_dir(3) / "DONE").is_file())

        again = self.run_(total=10)
        self.assertEqual(again.resume(), {"x": [1.5, 2.5], "step": 3})
        self.assertEqual((again.checkpoint_dir(3) / "big.bin").read_bytes(), b"abc")
        state = json.loads((run.dir / "state.json").read_text(encoding="utf-8"))
        self.assertEqual((state["status"], state["step"], state["total"], state["resumed_at"]), ("running", 3, 10, [3]))
        self.assertEqual(state["config_hash"], ckpt.config_hash({"lr": 0.1}))
        for key in ("exp", "unit", "config", "started", "updated", "every_minutes", "command", "pid"):
            self.assertIn(key, state)

    def test_checkpoint_without_done_is_ignored_then_cleaned_up(self):
        run = self.run_()
        run.save(1, {"v": "one"})
        run.save(2, {"v": "two"})
        (run.checkpoint_dir(2) / "DONE").unlink()  # as if the process died while writing it
        again = self.run_()
        self.assertEqual(again.resume(), {"v": "one", "step": 1})
        self.assertTrue(again.checkpoint_dir(2).is_dir(), "resume() only reads")
        again.save(3, {"v": "three"})
        self.assertEqual(self.steps(again), ["step_00000001", "step_00000003"])

    def test_old_checkpoints_go_only_after_the_new_one_is_complete(self):
        run = self.run_(keep=2)
        run.save(1, {})
        run.save(2, {})
        seen = {}

        def look(folder: Path) -> None:  # runs while checkpoint 3 is still being written
            seen["during"] = self.steps(run)
        run.save(3, {}, write_files=look)
        self.assertEqual([n for n in seen["during"] if n.startswith("step_")], ["step_00000001", "step_00000002"])
        self.assertEqual(self.steps(run), ["step_00000002", "step_00000003"])

    def test_failed_save_keeps_the_previous_checkpoint_and_the_run_alive(self):
        run = self.run_()
        run.save(1, {"v": 1})

        def full(folder: Path) -> None:
            raise OSError(28, "No space left on device")
        with mock.patch("sys.stderr"):
            self.assertEqual(run.save(2, {"v": 2}, write_files=full), run.checkpoint_dir(1))
            self.assertFalse(run.maybe_save(2, {"v": 2}, write_files=full))
        self.assertEqual(self.steps(run), ["step_00000001"])
        self.assertIn("warning", json.loads((run.dir / "state.json").read_text(encoding="utf-8")))
        self.assertEqual(self.run_().resume(), {"v": 1, "step": 1})

    def test_low_disk_space_warns_but_still_saves(self):
        run = self.run_()
        with mock.patch.object(ckpt, "MIN_FREE_BYTES", 2**62), mock.patch("sys.stderr"):
            run.save(1, {})
        self.assertTrue((run.checkpoint_dir(1) / "DONE").is_file())
        self.assertIn("warning", json.loads((run.dir / "state.json").read_text(encoding="utf-8")))

    def test_due_by_steps_and_by_time(self):
        run = self.run_(every_steps=5)
        self.assertEqual([s for s in range(1, 12) if run.maybe_save(s, {})], [5, 10])
        timed = self.run_("timed", every_minutes=10)
        self.assertFalse(timed.due(1))
        timed._last_save -= 601
        self.assertTrue(timed.maybe_save(1, {}))
        self.assertFalse(timed.due(2))


class Lifecycle(Sandbox):
    def test_finished_unit_is_done_and_sweep_skips_it(self):
        grid = {"lr": [0.1, 0.01], "opt": ["adam"]}
        runs = list(ckpt.sweep("exp", grid, [0, 1], total=5))
        self.assertEqual(len(runs), 4)
        self.assertTrue(runs[0].unit.startswith("lr=0.1_opt=adam_seed=0_"))
        self.assertEqual(runs[0].config, {"lr": 0.1, "opt": "adam", "seed": 0})
        self.assertFalse(runs[0].is_done())
        runs[0].resume()
        runs[0].finish({"loss": 0.5})
        self.assertTrue(ckpt.Run("exp", runs[0].unit, runs[0].config).is_done())
        self.assertEqual(json.loads((runs[0].dir / "result.json").read_text(encoding="utf-8")), {"loss": 0.5})
        self.assertEqual([r.unit for r in ckpt.sweep("exp", grid, [0, 1])], [r.unit for r in runs[1:]])

    def test_sweep_unit_names_are_safe_and_shared_config_counts(self):
        (run,) = ckpt.sweep("exp", {"path": ["a/b:c*?" + "x" * 200]}, [0], config={"steps": 3})
        self.assertRegex(run.unit, r"^[\w.=+-]{1,95}$")
        self.assertEqual(run.config["steps"], 3)
        (other,) = ckpt.sweep("exp", {"path": ["a/b:c*?" + "x" * 200]}, [0], config={"steps": 4})
        self.assertNotEqual(run.unit, other.unit)

    def test_changed_config_raises_and_changes_nothing(self):
        run = self.run_()
        run.resume()
        run.log(step=1, loss=1.0)
        run.save(1, {"v": 1})
        before = tree(self.tmp)
        with self.assertRaises(ValueError) as caught:
            self.run_(config={"lr": 0.2})
        self.assertIn("配置变了", str(caught.exception))
        self.assertEqual(tree(self.tmp), before)
        self.run_(config={"lr": 0.1})  # the same config is still welcome

    def test_names_that_are_not_folder_names_are_refused(self):
        for bad in ("", "..", "a/b", "a\\b"):
            with self.assertRaises(ValueError):
                ckpt.Run("exp", bad, {})

    def test_context_manager_marks_failed_and_reraises(self):
        with self.assertRaises(ZeroDivisionError):
            with self.run_() as run:
                run.resume()
                1 / 0
        state = json.loads((run.dir / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["status"], "failed")
        self.assertIn("ZeroDivisionError", state["error"])
        again = self.run_()
        again.resume()  # starting again clears the failure
        state = json.loads((run.dir / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["status"], "running")
        self.assertNotIn("error", state)

    def test_keyboard_interrupt_leaves_the_run_resumable(self):
        with self.assertRaises(KeyboardInterrupt):
            with self.run_() as run:
                run.resume()
                raise KeyboardInterrupt
        self.assertEqual(json.loads((run.dir / "state.json").read_text(encoding="utf-8"))["status"], "running")


class Metrics(Sandbox):
    def test_truncated_last_line_is_dropped_and_not_glued_to_the_next(self):
        run = self.run_()
        run.log(step=1, loss=1.0)
        run.log(step=2, loss=0.5)
        with open(run.dir / "metrics.jsonl", "ab") as f:
            f.write(b'{"step": 3, "lo')  # the process died in the middle of a line
        self.assertEqual(run.metrics(), [{"step": 1, "loss": 1.0}, {"step": 2, "loss": 0.5}])
        again = self.run_()
        again.log(step=3, loss=0.25)
        self.assertEqual([r["step"] for r in again.metrics()], [1, 2, 3])
        self.assertEqual([r["step"] for r in again.metrics(upto=2)], [1, 2])

    def test_rows_after_the_resumed_checkpoint_are_not_counted_twice(self):
        run = self.run_()
        run.resume()
        for step in (1, 2, 3):
            run.log(step=step, attempt=1)
            if step == 2:
                run.save(2, {})
        again = self.run_()
        self.assertEqual(again.resume()["step"], 2)
        again.log(step=3, attempt=2)
        again.log(note="no step")
        self.assertEqual(again.metrics(), [{"step": 1, "attempt": 1}, {"step": 2, "attempt": 1},
                                           {"step": 3, "attempt": 2}, {"note": "no step"}])


class Randomness(Sandbox):
    def test_rng_state_reproduces_random(self):
        ckpt.seed_everything(7)
        random.gauss(0, 1)  # leaves a cached value inside the generator, which must survive too
        state = json.loads(json.dumps(ckpt.rng_state()))
        expected = [random.random(), random.gauss(0, 1)]
        ckpt.seed_everything(99)
        ckpt.set_rng_state(state)
        self.assertEqual([random.random(), random.gauss(0, 1)], expected)

    def test_works_with_numpy_and_torch_blocked(self):
        with mock.patch.dict(sys.modules, {"numpy": None, "torch": None}):
            spec = importlib.util.spec_from_file_location("ckpt_blocked", ROOT / "tools" / "ckpt.py")
            blocked = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(blocked)
            blocked.seed_everything(3)
            state = blocked.rng_state()
            self.assertEqual(list(state), ["random"])
            expected = random.random()
            blocked.set_rng_state(state)
            self.assertEqual(random.random(), expected)


class Template(Sandbox):
    """The template runs as a real process; CKPT_ROOT keeps its results inside the sandbox."""

    def template(self, *args: str) -> subprocess.CompletedProcess:
        env = {**os.environ, "CKPT_ROOT": str(self.tmp), "PYTHONIOENCODING": "utf-8"}
        return subprocess.run([sys.executable, str(TEMPLATE), *args], env=env, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=300)

    def units(self, exp: str) -> dict[str, Path]:
        return {p.name: p for p in sorted((self.tmp / "experiments" / "results" / exp).iterdir())}

    def test_crash_then_rerun_matches_an_uninterrupted_run_bit_for_bit(self):
        crashed = self.template("--exp", "a", "--crash-at", "170")
        self.assertNotEqual(crashed.returncode, 0)
        (first,) = self.units("a").values()
        state = json.loads((first / "state.json").read_text(encoding="utf-8"))
        self.assertEqual((state["status"], state["step"]), ("failed", 169))
        self.assertFalse((first / "result.json").exists())

        resumed = self.template("--exp", "a")
        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        straight = self.template("--exp", "b")
        self.assertEqual(straight.returncode, 0, straight.stderr)

        a, b = self.units("a"), self.units("b")
        self.assertEqual(list(a), list(b))
        self.assertEqual(len(a), 6)
        for unit in a:
            state = json.loads((a[unit] / "state.json").read_text(encoding="utf-8"))
            self.assertEqual(state["status"], "done")
            self.assertEqual(state["resumed_at"], [150] if a[unit] == first else [])
            self.assertEqual((a[unit] / "result.json").read_bytes(), (b[unit] / "result.json").read_bytes())
            rows = ckpt.Run("a", unit, state["config"]).metrics()
            self.assertEqual(rows, ckpt.Run("b", unit, state["config"]).metrics())
            self.assertEqual([r["step"] for r in rows], list(range(1, 301)))

        before = tree(self.tmp)
        nothing = self.template("--exp", "a")
        self.assertEqual(nothing.returncode, 0, nothing.stderr)
        self.assertIn("没有要跑的", nothing.stdout)
        self.assertEqual(tree(self.tmp), before)

    def test_usage_prints(self):
        shown = subprocess.run([sys.executable, str(ROOT / "tools" / "ckpt.py")], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        self.assertEqual(shown.returncode, 0)
        self.assertIn("run.resume()", shown.stdout)


class Scalar:
    """Stands in for numpy.float32 / numpy.int64 / a 0-d tensor, which json cannot write as they are."""

    def __init__(self, value):
        self.value = value

    def tolist(self):
        return self.value

    def __index__(self):
        return int(self.value)


HOLD = ("import sys, time; sys.path.insert(0, sys.argv[1]); import ckpt; "
        "run = ckpt.Run('exp', 'u', {'lr': 0.1}); run.resume(); run.save(1, {'v': 1}); "
        "print('ready', flush=True); time.sleep(120)")


class Hardening(Sandbox):
    """Defects found by trying to break the first version."""

    def test_user_folders_next_to_the_checkpoints_are_never_deleted(self):
        run = self.run_(keep=1)
        run.save(1, {})
        mine = run.dir / "checkpoints" / "step_1_backup"   # looks a bit like ours, has no DONE
        mine.mkdir()
        (mine / "notes.txt").write_text("keep me", encoding="utf-8")
        (run.dir / "checkpoints" / "step_00000009").write_text("a file, not a folder", encoding="utf-8")
        run.save(2, {})
        run.save(3, {})
        self.assertEqual((mine / "notes.txt").read_text(encoding="utf-8"), "keep me")
        self.assertTrue((run.dir / "checkpoints" / "step_00000009").is_file())
        self.assertTrue((run.checkpoint_dir(3) / "DONE").is_file())

    def test_unreadable_newer_checkpoint_does_not_push_out_the_good_ones(self):
        run = self.run_(keep=1)
        run.save(5, {"v": 5})
        run.save(10, {"v": 10})
        self.assertEqual(self.steps(run), ["step_00000010"])
        (run.checkpoint_dir(10) / "state.json").write_text('{"v": 1', encoding="utf-8")  # damaged, DONE still there
        again = self.run_(keep=1)
        self.assertIsNone(again.resume())
        again.save(7, {"v": 7})
        self.assertEqual(self.run_(keep=1).resume(), {"v": 7, "step": 7})
        self.assertEqual(self.steps(again), ["step_00000007"])

    def test_linked_checkpoint_folder_is_left_alone(self):
        run = self.run_(keep=1)
        run.save(5, {})
        outside = self.tmp / "mine"
        outside.mkdir()
        for name in ("DONE", "state.json", "keep.txt"):
            (outside / name).write_text("{}", encoding="utf-8")
        link = run.dir / "checkpoints" / "step_00000001"
        try:
            if os.name == "nt":
                import _winapi
                _winapi.CreateJunction(str(outside), str(link))
            else:
                os.symlink(outside, link, target_is_directory=True)
        except OSError as e:
            self.skipTest(f"cannot make a link here: {e}")
        run.save(6, {})
        run.save(7, {})
        self.assertEqual(sorted(p.name for p in outside.iterdir()), ["DONE", "keep.txt", "state.json"])
        self.assertTrue((run.checkpoint_dir(7) / "DONE").is_file())

    def test_windows_reserved_and_trimmed_names_are_refused(self):
        for bad in ("con", "NUL", "aux.txt", "com1", "name.", "name ", " name", "a\tb"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                ckpt.Run("exp", bad, {})
            with self.assertRaises(ValueError, msg=repr(bad)):
                ckpt.Run(bad, "u", {})
        ckpt.Run("实验 一", "console.v2", {})  # spaces inside and non-ASCII are fine

    def test_sweep_names_leave_room_for_windows_path_limit(self):
        grid = {"learning_rate": [0.001], "optimizer": ["adamw"], "weight_decay": [0.0001], "batch_size": [128],
                "warmup_steps": [1000]}
        (run,) = ckpt.sweep("exp", grid, [0])
        self.assertLessEqual(len(run.unit), 60)
        self.assertTrue(run.unit.startswith("learning_rate=0.001_"))

    def test_clock_set_back_does_not_stop_checkpoints_or_heartbeat(self):
        run = self.run_(every_minutes=10)
        run.resume()
        run._last_save -= 601
        run._written -= 60
        real = time.time
        with mock.patch.object(ckpt.time, "time", lambda: real() - 7200):  # the clock jumped two hours back
            self.assertTrue(run.due(1))
            run.log(step=1, loss=1.0)
            self.assertEqual(json.loads((run.dir / "state.json").read_text(encoding="utf-8"))["step"], 1)
            self.assertTrue(run.maybe_save(1, {}))

    def test_numpy_like_values_are_stored_as_plain_numbers(self):
        run = self.run_()
        run.resume()
        run.log(step=Scalar(1), loss=Scalar(0.5))
        self.assertEqual(run.metrics(), [{"step": 1, "loss": 0.5}])
        self.assertEqual(run.save(Scalar(1), {"x": Scalar(2.5), "where": Path("a")}), run.checkpoint_dir(1))
        self.assertEqual(json.loads((run.dir / "state.json").read_text(encoding="utf-8"))["step"], 1)
        run.finish({"loss": Scalar(0.5)})
        self.assertEqual(json.loads((run.dir / "result.json").read_text(encoding="utf-8")), {"loss": 0.5})
        self.assertEqual(self.run_().resume(), {"x": 2.5, "where": "a", "step": 1})

    def test_config_with_paths_and_numpy_like_values(self):
        config = {"data": Path("d"), "n": Scalar(3)}
        self.assertEqual(ckpt.config_hash(config), ckpt.config_hash({"data": "d", "n": 3}))
        run = ckpt.Run("exp", "p", config)
        run.resume()
        state = json.loads((run.dir / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["config"], {"data": "d", "n": 3})
        ckpt.Run("exp", "p", {"data": "d", "n": 3})  # same settings, so no "config changed"

    def test_state_that_cannot_be_stored_raises_and_leaves_nothing_behind(self):
        run = self.run_()
        run.save(1, {"v": 1})
        with self.assertRaises(TypeError):
            run.save(2, {"model": object()})

        def bug(folder: Path) -> None:
            raise KeyError("a bug in the caller's own code")
        with self.assertRaises(KeyError):
            run.save(2, {}, write_files=bug)
        self.assertEqual(self.steps(run), ["step_00000001"])
        with self.assertRaises((TypeError, ValueError)):
            run.save(2.5, {})
        with self.assertRaises(ValueError):
            run.save(-1, {})

    def test_disk_usage_that_cannot_be_read_does_not_fail_the_save(self):
        run = self.run_()
        with mock.patch.object(ckpt.shutil, "disk_usage", side_effect=OSError("not supported here")):
            self.assertEqual(run.save(1, {}), run.checkpoint_dir(1))
        self.assertTrue((run.checkpoint_dir(1) / "DONE").is_file())

    def test_metrics_keep_rows_with_unicode_line_separators_and_survive_junk(self):
        run = self.run_()
        run.log(step=1, note="a\u2028b\x85c\x0cd")
        with open(run.dir / "metrics.jsonl", "ab") as f:
            f.write(b'{"_resumed": "junk"}\n[1, 2]\n\xff\xfe\n')
        run.log(step=2)
        self.assertEqual(run.metrics(), [{"step": 1, "note": "a\u2028b\x85c\x0cd"}, {"step": 2}])

    def test_damaged_bookkeeping_in_state_json_does_not_break_resume(self):
        run = self.run_()
        run.resume()
        run.save(1, {})
        state = json.loads((run.dir / "state.json").read_text(encoding="utf-8"))
        state.update(resumed_at="oops", step="x")
        ckpt.atomic_json(run.dir / "state.json", state)
        again = self.run_()
        self.assertEqual(again.resume(), {"step": 1})
        self.assertEqual(json.loads((run.dir / "state.json").read_text(encoding="utf-8"))["resumed_at"], [1])

    def test_unit_run_by_another_live_process_is_refused_and_untouched(self):
        env = {**os.environ, "CKPT_ROOT": str(self.tmp), "PYTHONIOENCODING": "utf-8"}
        other = subprocess.Popen([sys.executable, "-c", HOLD, str(ROOT / "tools")], env=env, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True)
        try:
            self.assertEqual(other.stdout.readline().strip(), "ready", "the helper process did not start")
            unit = self.tmp / "experiments" / "results" / "exp" / "u"
            before = (unit / "state.json").read_bytes()
            self.assertEqual(json.loads(before)["pid"], other.pid)
            with self.assertRaises(ckpt.Busy) as caught:
                self.run_().resume()
            self.assertIn(str(other.pid), str(caught.exception))
            with self.assertRaises(ckpt.Busy):
                with self.run_() as run:  # leaving the block must not mark the other process's run as failed
                    run.save(2, {"v": 2})
            with self.assertRaises(ckpt.Busy):
                self.run_().log(step=5)
            with self.assertRaises(ZeroDivisionError):
                with self.run_():
                    1 / 0
            self.assertEqual((unit / "state.json").read_bytes(), before)
            self.assertFalse((unit / "metrics.jsonl").exists())
            self.assertEqual(sorted(p.name for p in (unit / "checkpoints").iterdir()), ["step_00000001"])
            tree(self.tmp)  # other tools can still read every file while the unit is locked
        finally:
            other.kill()  # like a power cut: no clean-up code runs
            other.communicate()
        self.assertEqual(self.run_().resume(), {"v": 1, "step": 1})

    @unittest.skipUnless(os.name == "nt", "the 260-character path limit is a Windows matter")
    def test_path_too_long_for_windows_is_explained_before_anything_runs(self):
        deep = self.tmp / ("d" * 40) / ("d" * (160 - len(str(self.tmp)) - 42))  # a project path of 160 characters
        try:
            (deep / ("x" * 100)).mkdir(parents=True)
            self.skipTest("long paths are enabled on this machine")
        except OSError:
            pass
        with mock.patch.object(ckpt, "ROOT", deep):
            with self.assertRaises(ckpt.Refused) as caught:
                with ckpt.Run("a_rather_long_experiment_name", "lr=0.1_seed=0_ff105111", {}) as run:
                    run.resume()
            self.assertIn("路径太长", str(caught.exception))
            ckpt.Run("e", "u", {}).resume()  # a short name still fits

    def test_logging_is_cheap_enough_for_a_tight_loop(self):
        run = self.run_()
        run.resume()
        started = time.perf_counter()
        for step in range(1, 5001):
            run.log(step=step, loss=0.5)
        self.assertLess(time.perf_counter() - started, 2.0, "5000 rows should take a small fraction of a second")
        self.assertEqual(len(self.run_().metrics()), 5000)  # readable by others while the run still holds the file

    def test_same_process_can_reopen_its_own_unit_and_finish_frees_it(self):
        run = self.run_()
        run.resume()
        run.log(step=1)
        self.run_().resume()  # a second object in the same process is not "another process"
        run.finish({})
        shutil.rmtree(run.dir)  # nothing of ours is still held open (this fails on Windows otherwise)
        self.assertFalse(run.dir.exists())


class TemplateKilled(Sandbox):
    template, units = Template.template, Template.units

    def test_killed_mid_run_then_rerun_matches_an_uninterrupted_run(self):
        env = {**os.environ, "CKPT_ROOT": str(self.tmp), "PYTHONIOENCODING": "utf-8"}
        steps = ("--steps", "1000")  # 20 s per unit when slow: the second copy below is long done by then
        victim = subprocess.Popen([sys.executable, str(TEMPLATE), "--exp", "k", "--slow", *steps], env=env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.time() + 120
            while not list((self.tmp / "experiments" / "results").glob("k/*/checkpoints/step_00000100/DONE")):
                self.assertIsNone(victim.poll(), "the template ended before it could be killed")
                self.assertLess(time.time(), deadline)
                time.sleep(0.05)
            second = self.template("--exp", "k", *steps)  # a second copy while the first is alive: skips its unit
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertIn("跳过", second.stdout)
        finally:
            victim.kill()
            victim.wait()
        (killed,) = [p for p in self.units("k").values() if not (p / "result.json").exists()]
        self.assertEqual(json.loads((killed / "state.json").read_text(encoding="utf-8"))["status"], "running")

        resumed = self.template("--exp", "k", *steps)
        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        self.assertIn("存档继续", resumed.stdout)
        self.assertEqual(self.template("--exp", "s", *steps).returncode, 0)
        k, s = self.units("k"), self.units("s")
        self.assertEqual(list(k), list(s))
        for unit in k:
            state = json.loads((k[unit] / "state.json").read_text(encoding="utf-8"))
            self.assertEqual(state["status"], "done")
            self.assertEqual((k[unit] / "result.json").read_bytes(), (s[unit] / "result.json").read_bytes())
            self.assertEqual(ckpt.Run("k", unit, state["config"]).metrics(), ckpt.Run("s", unit, state["config"]).metrics())
        self.assertGreaterEqual(json.loads((killed / "state.json").read_text(encoding="utf-8"))["resumed_at"][0], 100)

    def test_changed_config_is_explained_without_a_traceback(self):
        self.assertEqual(self.template("--exp", "c", "--steps", "5").returncode, 0)
        unit = list(self.units("c").values())[2]
        state = json.loads((unit / "state.json").read_text(encoding="utf-8"))
        ckpt.atomic_json(unit / "state.json", {**state, "config_hash": "0" * 12, "status": "running"})
        (unit / "result.json").unlink()
        shown = self.template("--exp", "c", "--steps", "5")
        self.assertEqual(shown.returncode, 2)
        self.assertIn("配置变了", shown.stderr)
        self.assertNotIn("Traceback", shown.stderr)


PROBE = ("import sys, time; sys.path.insert(0, sys.argv[1]); import ckpt; print('ready', flush=True)\n"
         "while True: ckpt.is_running(sys.argv[2])")

NAMES = ("import sys; sys.path.insert(0, sys.argv[1]); import ckpt; "
         "(run,) = ckpt.sweep('e', {'tags': [frozenset('abcdefgh')], 'pair': [{('x', 1), ('y', 2)}]}, [0]); "
         "print(run.unit, run.hash, ckpt.config_hash({'s': {'p', 'q', 'r', 's', 't'}}))")


def plain_function():
    return None


class NoText:
    def method(self):
        return None


class Review(Sandbox):
    """Defects a review found: one test (or a few) per item."""

    # ---- 1: the stored command
    def in_project(self, relative: str) -> Path:
        path = self.tmp / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
        return path

    def test_command_uses_forward_slashes_inside_the_project(self):
        python = self.in_project("experiments/.venv/Scripts/python.exe")
        script = self.in_project("experiments/src/e/run.py")
        with mock.patch.object(sys, "executable", str(python)), mock.patch.object(sys, "argv", [str(script), "--x", "1"]):
            self.assertEqual(ckpt._command(), "experiments/.venv/Scripts/python.exe experiments/src/e/run.py --x 1")
            run = self.run_()
            run.resume()
        state = json.loads((run.dir / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["argv"], ["experiments/.venv/Scripts/python.exe", "experiments/src/e/run.py", "--x", "1"])
        self.assertEqual(state["command"], "experiments/.venv/Scripts/python.exe experiments/src/e/run.py --x 1")

    def test_outside_interpreter_is_plain_python_only_when_that_is_the_same_file(self):
        script = self.in_project("run.py")
        other = self.in_project("elsewhere/python.exe")
        getattr(ckpt, "_INTERPRETERS", {}).clear()
        with mock.patch.object(sys, "argv", [str(script)]):
            with mock.patch.object(ckpt.shutil, "which", lambda name, *a, **k: sys.executable if name == "python" else None):
                self.assertEqual(ckpt._command(), "python run.py")
            getattr(ckpt, "_INTERPRETERS", {}).clear()
            with mock.patch.object(ckpt.shutil, "which", lambda name, *a, **k: sys.executable if name == "python3" else None):
                self.assertEqual(ckpt._command(), "python3 run.py")
            for found in (None, str(other), str(self.tmp / "missing.exe")):
                getattr(ckpt, "_INTERPRETERS", {}).clear()
                with mock.patch.object(ckpt.shutil, "which", lambda name, *a, **k: found):
                    self.assertEqual(ckpt._argv(), [sys.executable, "run.py"])
                    self.assertIn(sys.executable, ckpt._command().replace('"', "").replace("'", ""))
        getattr(ckpt, "_INTERPRETERS", {}).clear()

    # ---- 2: a liveness probe must not make a starting run see Busy
    def test_lock_is_tried_again_before_giving_up(self):
        busy = OSError(errno.EACCES, "locked")
        with mock.patch.object(ckpt, "_try_lock", side_effect=[busy, busy, None]) as attempt, \
                mock.patch.object(ckpt.time, "sleep") as nap:
            self.assertTrue(ckpt._lock(self.tmp / "one"))
        self.assertEqual((attempt.call_count, nap.call_count), (3, 2))
        with mock.patch.object(ckpt, "_try_lock", side_effect=busy) as attempt, \
                mock.patch.object(ckpt.time, "sleep") as nap:
            self.assertFalse(ckpt._lock(self.tmp / "two"))
        self.assertEqual(attempt.call_count, 5)
        self.assertEqual(nap.call_args_list, [mock.call(0.05)] * 4)
        with mock.patch.object(ckpt, "_try_lock", side_effect=OSError(errno.ENOSYS, "no locks here")) as attempt:
            self.assertTrue(ckpt._lock(self.tmp / "three"), "a file system without locks is used without one")
        self.assertEqual(attempt.call_count, 1)

    def test_run_can_start_while_another_process_keeps_probing(self):
        run = self.run_()
        run.resume()
        run._release()
        env = {**os.environ, "CKPT_ROOT": str(self.tmp), "PYTHONIOENCODING": "utf-8"}
        prober = subprocess.Popen([sys.executable, "-c", PROBE, str(ROOT / "tools"), str(run.dir)], env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        try:
            self.assertEqual(prober.stdout.readline().strip(), "ready")
            for _ in range(300):
                again = self.run_()
                again._claim()  # Busy here is the defect
                again._release()
        finally:
            prober.kill()
            prober.communicate()

    @unittest.skipIf(os.name == "nt", "Windows has no shared locks in msvcrt")
    def test_probe_takes_a_shared_lock_on_posix(self):
        import fcntl
        run = self.run_()
        run.resume()
        run._release()
        with mock.patch.object(fcntl, "flock") as flock:
            self.assertFalse(ckpt.is_running(run.dir))
        self.assertEqual(flock.call_args[0][1], fcntl.LOCK_SH | fcntl.LOCK_NB)

    # ---- 3: forked workers
    def test_child_after_fork_forgets_the_handles(self):
        run = self.run_()
        run.resume()
        run.log(step=1)
        (lock,), metrics = ckpt._LOCKS.values(), run._metrics
        ckpt._forget_in_child()
        self.assertEqual((dict(ckpt._LOCKS), len(ckpt._METRICS)), ({}, 0))
        self.assertTrue(lock.closed and metrics.closed)

    @unittest.skipUnless(hasattr(os, "fork"), "no fork on this platform")
    def test_forked_child_does_not_keep_a_finished_run_busy(self):
        run = self.run_()
        run.resume()
        pid = os.fork()
        if pid == 0:  # a worker that outlives the run
            try:
                time.sleep(60)
            finally:
                os._exit(0)
        try:
            run.finish({})
            self.assertIs(ckpt.is_running(run.dir), False)
        finally:
            os.kill(pid, 9)
            os.waitpid(pid, 0)

    # ---- 4: names and hashes that are the same in every process
    def test_sets_are_stored_and_hashed_in_a_fixed_order(self):
        self.assertEqual(ckpt.config_hash({"tags": {"b", "a", "c"}}), ckpt.config_hash({"tags": ["a", "b", "c"]}))
        self.assertEqual(ckpt.config_hash({"n": frozenset([3, 1, 2])}), ckpt.config_hash({"n": [1, 2, 3]}))
        run = self.run_(config={"tags": {"b", "a", "c"}})
        run.resume()
        self.assertEqual(json.loads((run.dir / "state.json").read_text(encoding="utf-8"))["config"], {"tags": ["a", "b", "c"]})
        seen = set()
        for seed in ("1", "2", "3"):
            env = {**os.environ, "CKPT_ROOT": str(self.tmp), "PYTHONIOENCODING": "utf-8", "PYTHONHASHSEED": seed}
            out = subprocess.run([sys.executable, "-c", NAMES, str(ROOT / "tools")], env=env, capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stderr)
            seen.add(out.stdout.strip())
        self.assertEqual(len(seen), 1, seen)

    def test_values_without_a_stable_text_form_are_refused_by_key(self):
        for value in (plain_function, lambda: 0, NoText().method, NoText(), object(), [1, {"deep": plain_function}]):
            for use in (lambda: ckpt.config_hash({"lr": 0.1, "opt": value}),
                        lambda: ckpt.Run("exp", "u", {"opt": value}),
                        lambda: list(ckpt.sweep("exp", {"opt": [value]}, [0])),
                        lambda: list(ckpt.sweep("exp", {"lr": [1]}, [0], config={"opt": value}))):
                with self.assertRaises(ckpt.Refused, msg=repr(value)) as caught:
                    use()
                self.assertIn("'opt'", str(caught.exception))
                self.assertIn("名字", str(caught.exception))
        self.assertFalse((self.tmp / "experiments").exists())
        ckpt.config_hash({"cls": NoText, "err": ValueError("x"), "p": Path("a")})  # these have a fixed text

    def test_sweep_names_stay_as_they_were_for_plain_values(self):
        grid = {"lr": [0.1], "betas": [[0.9, 0.999]], "name": ["adam w"], "flag": [True], "none": [None]}
        (run,) = ckpt.sweep("exp", grid, [0])
        self.assertTrue(run.unit.startswith("lr=0.1_betas=-0.9--0.999-_name=adam-w_flag=True_none=None_seed=0"[:ckpt.NAME_CHARS]))
        (numpy_like,) = ckpt.sweep("exp", {"n": [Scalar(3)]}, [0])
        (plain,) = ckpt.sweep("exp", {"n": [3]}, [0])
        self.assertEqual(numpy_like.unit, plain.unit)

    # ---- 5: a power cut must not leave DONE next to an empty file
    def test_files_written_by_the_caller_are_synced_before_done(self):
        run = self.run_()
        seen, synced, real = {}, [], os.fsync

        def write(folder: Path) -> None:
            seen["tmp"] = folder
            (folder / "sub").mkdir()
            for name in ("model.bin", "sub/opt.bin"):
                (folder / name).write_bytes(b"weights")

        def fsync(fd):
            info = os.fstat(fd)
            synced.append((info.st_ino, "tmp" in seen and (seen["tmp"] / "DONE").exists()))
            return real(fd)
        with mock.patch.object(ckpt.os, "fsync", fsync):
            final = run.save(1, {}, write_files=write)
        for name in ("model.bin", "sub/opt.bin"):
            self.assertIn((os.stat(final / name).st_ino, False), synced, name)

    def test_a_file_that_cannot_be_synced_does_not_fail_the_save(self):
        run = self.run_()
        real = open

        def no_rw(path, mode="r", *args, **kwargs):
            if mode == "rb+":
                raise PermissionError(13, "read-only")
            return real(path, mode, *args, **kwargs)
        with mock.patch("builtins.open", no_rw):
            final = run.save(1, {}, write_files=lambda d: (d / "m.bin").write_bytes(b"x"))
        self.assertEqual(final, run.checkpoint_dir(1))
        self.assertTrue((final / "DONE").is_file())

    # ---- 6: state as a function, and imports tried once
    def test_state_function_is_called_only_when_a_checkpoint_is_written(self):
        run = self.run_(every_steps=5)
        calls = []
        for step in range(1, 11):
            run.maybe_save(step, lambda: calls.append(step) or {"v": step})
        self.assertEqual(calls, [5, 10])
        run.save(11, lambda: {"v": "eleven"})
        self.assertEqual(self.run_().resume(), {"v": "eleven", "step": 11})
        self.assertGreaterEqual(json.loads((run.dir / "state.json").read_text(encoding="utf-8"))["step"], 10)

    def test_failed_import_is_not_tried_again(self):
        name = "ckpt_test_no_such_module"
        self.addCleanup(lambda: getattr(ckpt, "_OPTIONAL", {}).pop(name, None))
        with mock.patch.object(ckpt.importlib, "import_module", side_effect=ImportError(name)) as tried:
            self.assertIsNone(ckpt._optional(name))
            self.assertIsNone(ckpt._optional(name))
        self.assertEqual(tried.call_count, 1)

    # ---- 7, 8, 9: what the user is told
    def usage_code(self) -> str:
        lines = ckpt.USAGE.split("\n")
        first = next(i for i, line in enumerate(lines) if line.strip() == "import ckpt")
        last = next(i for i in range(first, len(lines)) if not lines[i].strip())
        return textwrap.dedent("\n".join(lines[first:last]))

    def test_usage_pattern_survives_a_death_between_the_last_checkpoint_and_finish(self):
        code = compile(self.usage_code(), "USAGE", "exec")

        def names() -> dict:
            return {"init": lambda: 1.0, "update": lambda x, lr: (x * (1 - lr) + random.gauss(0, 0.01), x * x)}
        with mock.patch.object(ckpt.Run, "due", lambda self, step: step in (500, 1000)):
            exec(code, names())
        results = sorted((self.tmp / "experiments" / "results").glob("*/*/result.json"))
        self.assertEqual(len(results), 6)
        before = [p.read_bytes() for p in results]
        self.assertEqual(len(set(before)), 6, "every unit has its own result")
        for path in results:
            path.unlink()  # as if the process had died right after the checkpoint of the last step
        ckpt._release_all()
        exec(code, names())
        self.assertEqual([p.read_bytes() for p in results], before)

    def test_usage_says_how_arrays_come_back_and_how_to_read_metrics(self):
        for text in ("float64", "np.asarray(", "np.save(", "torch.save(", "run.metrics()", "step=", "lambda:"):
            self.assertIn(text, ckpt.USAGE)

    def test_template_readme(self):
        readme = (TEMPLATE.parent / "README.md").read_text(encoding="utf-8")
        self.assertLess(len(readme.splitlines()), 70)
        for text in ("scheduler.state_dict()", "optimizer.load_state_dict(", "weights_only=True", "map_location=",
                     'run.checkpoint_dir(', '"ckpt.pt"', "run.metrics()", "metrics.jsonl", "lambda:"):
            self.assertIn(text, readme)
        self.assertNotIn('d / "model.pt"))` 写进存档文件夹', readme)

    # ---- 10: resuming from a checkpoint the metrics do not reach
    def test_resume_past_the_end_of_the_metrics_is_recorded_and_announced(self):
        run = self.run_()
        run.resume()
        for step in range(1, 7):
            run.log(step=step, loss=1.0)
            if step in (2, 6):
                run.save(step, {"v": step})
        ckpt._release_all()
        metrics = run.dir / "metrics.jsonl"
        kept = metrics.read_bytes().split(b"\n")[:3]  # a restore put back the file as it was after step 3
        metrics.write_bytes(b"\n".join(kept) + b"\n")
        again = self.run_()
        with mock.patch("sys.stderr", new=io.StringIO()) as shown:
            self.assertEqual(again.resume(), {"v": 6, "step": 6})
        state = json.loads((run.dir / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["metrics_gap"], [3, 6])
        self.assertEqual(state["resumed_at"], [6])
        self.assertIn("metrics.jsonl", shown.getvalue())
        self.assertIn("exp/u", shown.getvalue())
        self.assertEqual(len(shown.getvalue().strip().splitlines()), 1)

    def test_healthy_resume_reports_no_gap(self):
        run = self.run_()
        run.resume()
        for step in range(1, 5):
            run.log(step=step)
            if step == 2:
                run.save(step, {})
        ckpt._release_all()
        quiet = self.run_("quiet")  # a unit that never logs has nothing to compare with
        quiet.save(3, {})
        ckpt._release_all()
        with mock.patch("sys.stderr", new=io.StringIO()) as shown:
            self.assertEqual(self.run_().resume(), {"step": 2})
            self.assertEqual(self.run_("quiet").resume(), {"step": 3})
        self.assertEqual(shown.getvalue(), "")
        for unit in ("u", "quiet"):
            self.assertNotIn("metrics_gap", json.loads((run.dir.parent / unit / "state.json").read_text(encoding="utf-8")))


class TemplateAfterLastCheckpoint(Sandbox):
    template, units = Template.template, Template.units

    def test_death_after_the_last_checkpoint_still_finishes_with_the_same_result(self):
        self.assertEqual(self.template("--exp", "f", "--steps", "100").returncode, 0)
        unit = list(self.units("f").values())[1]
        before = (unit / "result.json").read_bytes()
        (unit / "result.json").unlink()
        again = self.template("--exp", "f", "--steps", "100")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual((unit / "result.json").read_bytes(), before)


class ActiveTimeDeviceNotifier(Sandbox):
    """state.json says how long a unit really ran and on what; finish() and fail() tell the notifier."""

    def state(self, unit: str = "u") -> dict:
        return json.loads((self.tmp / "experiments" / "results" / "exp" / unit / "state.json").read_text(encoding="utf-8"))

    def test_active_seconds_add_up_over_attempts_and_leave_out_the_time_in_between(self):
        clock = [100.0]
        with mock.patch.object(ckpt.time, "monotonic", lambda: clock[0]):
            run = self.run_()
            self.assertEqual(run.state["active_seconds"], 0.0)
            clock[0] = 150.0  # made, but not started yet: this wait is not running time
            run.resume()
            clock[0] = 180.0
            run.log(step=1)
            clock[0] = 210.0
            run.save(1, {})
            self.assertAlmostEqual(self.state()["active_seconds"], 60.0)
            ckpt._release_all()  # the process dies here; the unit lies interrupted for a long time

            clock[0] = 90000.0
            again = self.run_()
            self.assertAlmostEqual(again.state["active_seconds"], 60.0)
            again.resume()
            clock[0] = 90020.0
            again.maybe_save(2, {})  # only a heartbeat
            clock[0] = 90025.0
            again.finish({"ok": 1})
            self.assertAlmostEqual(self.state()["active_seconds"], 85.0)

            clock[0] = 99999.0
            self.assertAlmostEqual(self.run_().state["active_seconds"], 85.0)  # nothing is added after the end

    def test_active_seconds_survive_a_damaged_value_and_a_failure_is_counted_too(self):
        clock = [10.0]
        with mock.patch.object(ckpt.time, "monotonic", lambda: clock[0]):
            run = self.run_()
            run.resume()
            clock[0] = 17.0
            with mock.patch("sys.stderr", new=io.StringIO()):
                run.fail("boom")
            self.assertAlmostEqual(self.state()["active_seconds"], 7.0)
            state = self.state()
            state["active_seconds"] = "a lot"
            ckpt.atomic_json(run.dir / "state.json", state)
            again = self.run_()
            self.assertEqual(again.state["active_seconds"], 0.0)
            again.resume()
            clock[0] = 20.0
            again.finish({})
            self.assertAlmostEqual(self.state()["active_seconds"], 3.0)

    def test_device_is_recorded_kept_on_resume_and_not_part_of_the_config(self):
        self.assertEqual(self.run_("plain").state["device"], "")
        run = self.run_(device="local-gpu-0")
        run.resume()
        self.assertEqual(self.state()["device"], "local-gpu-0")
        ckpt._release_all()
        again = self.run_()  # same config, no device named: accepted, and the device stays
        self.assertEqual(again.hash, run.hash)
        self.assertEqual(again.state["device"], "local-gpu-0")
        moved = self.run_(device="colab")
        moved.resume()
        self.assertEqual(self.state()["device"], "colab")
        ckpt._release_all()
        first = next(ckpt.sweep("exp", {"lr": [0.1]}, seeds=[0], device="local-cpu"))
        self.assertEqual(first.state["device"], "local-cpu")
        self.assertNotIn("device", first.config)

    def test_finish_and_fail_tell_the_notifier(self):
        calls = []
        notify = types.ModuleType("notify")
        # a slow notifier must not keep the unit locked: by the time it is called, the lock is given back
        notify.run_event = lambda exp, unit, status: calls.append((exp, unit, status, len(ckpt._LOCKS)))
        sys.modules["notify"] = notify
        self.run_().finish({"loss": 1})
        with mock.patch("sys.stderr", new=io.StringIO()), self.assertRaises(ZeroDivisionError):
            with self.run_("bad") as run:
                run.resume()
                1 / 0
        self.assertEqual(calls, [("exp", "u", "done", 0), ("exp", "bad", "failed", 0)])

    def test_a_missing_or_broken_notifier_never_stops_a_run(self):
        def broken(*args):
            raise RuntimeError("no network")
        raising, empty = types.ModuleType("notify"), types.ModuleType("notify")
        raising.run_event = broken
        for i, module in enumerate((None, raising, empty)):  # no tools/notify.py; one that fails; one without run_event
            sys.modules["notify"] = module
            done = self.run_(f"done{i}")
            done.finish({"n": i})
            self.assertTrue(self.run_(f"done{i}").is_done())
            with mock.patch("sys.stderr", new=io.StringIO()):
                self.run_(f"failed{i}").fail("boom")
            self.assertEqual(self.state(f"failed{i}")["status"], "failed")


if __name__ == "__main__":
    unittest.main()

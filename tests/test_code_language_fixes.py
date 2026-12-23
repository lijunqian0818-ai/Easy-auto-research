"""Regression tests for problems found in the coding-language feature end to end:

- killing the `ckpt.py run` wrapper left its program running, and a continue then started a second writer;
- the documented --config JSON and the recorded continue line failed in Windows PowerShell 5.1;
- a relative program path with forward slashes could not be started on Windows;
- Rust's windows-gnu toolchain cannot link inside a project path with non-ASCII letters, and the checklist said "ok";
- the rules still made requirements.txt and .venv unconditional.

Standard library only; everything runs in throw-away folders.

    python -m unittest tests.test_code_language_fixes -v
"""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import ckpt  # noqa: E402
import dashboard  # noqa: E402
import inventory  # noqa: E402
import savepoint  # noqa: E402
import team_config  # noqa: E402


def quiet(fn, *args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            value = fn(*args)
        except SystemExit as e:
            value = e.code
    return value, out.getvalue(), err.getvalue()


class TempDir(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ear-codelang-fix-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)


class WrapperProcess(TempDir):
    """ckpt.py run as a real process, CKPT_ROOT pointing at a throw-away project."""

    def setUp(self):
        super().setUp()
        saved = (savepoint.ROOT, ckpt.ROOT)
        self.addCleanup(lambda: (setattr(savepoint, "ROOT", saved[0]), setattr(ckpt, "ROOT", saved[1])))
        savepoint.ROOT = ckpt.ROOT = self.tmp
        self.addCleanup(ckpt._release_all)
        self.env = {**os.environ, "CKPT_ROOT": str(self.tmp), "PYTHONIOENCODING": "utf-8"}

    def ckpt(self, *args: str, **kw) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(ROOT / "tools" / "ckpt.py"), "run", *args], env=self.env,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, **kw)

    def unit(self, exp: str, unit: str) -> Path:
        return self.tmp / "experiments" / "results" / exp / unit


# ---------------------------------------------------------------- the wrapper killed while its program runs

BEATING = textwrap.dedent('''
    import os, sys, time
    beat = os.path.join(os.environ["CKPT_UNIT_DIR"], "beat.txt")
    with open(os.path.join(os.environ["CKPT_UNIT_DIR"], "pid.txt"), "w") as f:
        f.write(str(os.getpid()))
    for _ in range(600):
        with open(beat, "a") as f:
            f.write("x")
        time.sleep(0.05)
''')


class KilledWrapper(WrapperProcess):
    def test_the_program_does_not_outlive_its_lock(self):
        child = self.tmp / "beating.py"
        child.write_text(BEATING, encoding="utf-8")
        wrapper = subprocess.Popen([sys.executable, str(ROOT / "tools" / "ckpt.py"), "run", "e", "k", "--total", "100",
                                    "--", sys.executable, str(child)], env=self.env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        unit = self.unit("e", "k")
        beat, pid_file = unit / "beat.txt", unit / "pid.txt"
        orphan_pid = None
        try:
            deadline = time.monotonic() + 60
            while not (beat.is_file() and pid_file.is_file() and pid_file.read_text().strip()):
                self.assertLess(time.monotonic(), deadline, "the program never started")
                time.sleep(0.05)
            orphan_pid = int(pid_file.read_text())
            wrapper.kill()  # TerminateProcess on Windows (End task, taskkill /F); SIGKILL elsewhere
            wrapper.wait(timeout=30)
            if os.name == "nt":
                time.sleep(1)  # the job closes with the wrapper's last handle
                size = beat.stat().st_size
                time.sleep(1.5)
                self.assertEqual(beat.stat().st_size, size, "the program kept running after its wrapper was killed")
                orphan_pid = None
            else:
                # the program still holds the lock: the unit is running, and a continue is refused instead of
                # starting a second writer
                self.assertIs(ckpt.is_running(unit), True)
                again = self.ckpt("e", "k", "--total", "100", "--", sys.executable, str(child))
                self.assertEqual(again.returncode, 3, again.stdout + again.stderr)
        finally:
            if wrapper.poll() is None:
                wrapper.kill()
                wrapper.wait()
            if orphan_pid is not None:
                try:
                    os.kill(orphan_pid, 9)
                except OSError:
                    pass
                time.sleep(0.3)

    def test_a_normal_end_still_counts_and_leaves_nothing_running(self):
        done = self.ckpt("e", "n", "--", sys.executable, "-c",
                         "import os; open(os.path.join(os.environ['CKPT_UNIT_DIR'], 'result.json'), 'w').write('{}')")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual({r["unit"]: r["status"] for r in savepoint.runs()}["n"], "done")
        self.assertIs(ckpt.is_running(self.unit("e", "n")), False)


# ---------------------------------------------------------------- --config that every shell passes on

class ConfigArguments(WrapperProcess):
    def test_key_value_items_read_as_json_where_they_can(self):
        self.assertEqual(ckpt._config_item("seed=0"), {"seed": 0})
        self.assertEqual(ckpt._config_item("lr=1e-3"), {"lr": 0.001})
        self.assertEqual(ckpt._config_item("opt=adam"), {"opt": "adam"})
        self.assertEqual(ckpt._config_item("flag=true"), {"flag": True})
        self.assertEqual(ckpt._config_item("name=a b"), {"name": "a b"})
        self.assertEqual(ckpt._config_item("x="), {"x": ""})
        self.assertEqual(ckpt._config_item("eq=a=b"), {"eq": "a=b"})
        self.assertEqual(ckpt._config_item('{"seed": 0, "opt": "adam"}'), {"seed": 0, "opt": "adam"})
        for bad in ("[1]", "{seed: 0}", "seed", "=1", "a b=1", '"text"'):
            with self.assertRaises(ValueError, msg=bad):
                ckpt._config_item(bad)

    def test_the_recorded_form_needs_no_quotes_and_reads_back_the_same(self):
        for config in ({"seed": 0, "opt": "adam", "lr": 0.001, "on": True, "none": None, "path": "data/x.csv"},
                       {"neg": -1.5, "big": 1e20}, {}):
            args = ckpt._config_args(config)
            self.assertIsNotNone(args, config)
            back = {}
            for item in args[1::2]:
                self.assertFalse(set(item) & set(" \"'`$;,&|<>(){}@#%"), item)
                back.update(ckpt._config_item(item))
            self.assertEqual(back, config)
        for config in ({"layers": [1, 2]}, {"opt": {"name": "adam"}}, {"name": "a b"}, {"n": "3"}, {"t": "true"},
                       {"bad key": 1}, {"q": 'say "hi"'}):
            self.assertIsNone(ckpt._config_args(config), config)

    def test_json_mixed_with_items_and_the_continue_line(self):
        code = "import os; open(os.path.join(os.environ['CKPT_UNIT_DIR'], 'result.json'), 'w').write(os.environ['CKPT_CONFIG'])"
        first = self.ckpt("e", "c", "--config", '{"seed": 0, "opt": "adam"}', "--config", "lr=0.1", "--",
                          sys.executable, "-c", "import sys; sys.exit(4)")
        self.assertEqual(first.returncode, 4, first.stderr)
        state = json.loads((self.unit("e", "c") / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["config"], {"seed": 0, "opt": "adam", "lr": 0.1})
        argv = state["argv"]
        split = argv.index("--")
        self.assertEqual(argv[split - 6:split], ["--config", "seed=0", "--config", "opt=adam", "--config", "lr=0.1"])
        self.assertNotIn('"', state["command"].split(" run ", 1)[1].split(" -- ")[0], "no quotes needed for the config")
        # the same unit with the settings written the other way is the same unit
        done = self.ckpt("e", "c", "--config", "seed=0", "--config", "opt=adam", "--config", "lr=0.1", "--",
                         sys.executable, "-c", code)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads((self.unit("e", "c") / "result.json").read_text(encoding="utf-8")),
                         {"seed": 0, "opt": "adam", "lr": 0.1})
        changed = self.ckpt("e", "c", "--config", "seed=1", "--", sys.executable, "-c", code)
        self.assertEqual(changed.returncode, 2)

    def test_a_nested_config_keeps_its_json(self):
        failed = self.ckpt("e", "j", "--config", '{"layers": [1, 2]}', "--", sys.executable, "-c", "raise SystemExit(4)")
        self.assertEqual(failed.returncode, 4, failed.stderr)
        state = json.loads((self.unit("e", "j") / "state.json").read_text(encoding="utf-8"))
        self.assertIn('{"layers": [1, 2]}', state["argv"])

    def test_the_mangled_json_of_powershell_says_what_to_write(self):
        for lang in ("zh", "en"):
            with mock.patch.object(ckpt, "lang", lambda: lang):
                code, _, err = quiet(ckpt.main, ["run", "e", "u", "--config", "{seed: 0}", "--", "x"])
            self.assertEqual(code, 2)
            self.assertIn("--config seed=0", err)

    @unittest.skipUnless(os.name == "nt" and shutil.which("powershell"), "Windows PowerShell 5.1 is not here")
    def test_the_recorded_line_runs_in_windows_powershell(self):
        child = self.tmp / "child.py"
        child.write_text(textwrap.dedent('''
            import json, os, sys
            unit = os.environ["CKPT_UNIT_DIR"]
            if not os.path.exists(os.path.join(unit, "crashed")):
                open(os.path.join(unit, "crashed"), "w").close()
                sys.exit(5)
            with open(os.path.join(unit, "result.json"), "w") as f:
                f.write(os.environ["CKPT_CONFIG"])
        '''), encoding="utf-8")
        first = self.ckpt("e", "ps", "--config", '{"seed": 0, "opt": "adam", "lr": 0.001}', "--", sys.executable, str(child))
        self.assertEqual(first.returncode, 5, first.stderr)
        line = json.loads((self.unit("e", "ps") / "state.json").read_text(encoding="utf-8"))["command"]
        if line.startswith('"'):
            line = "& " + line  # a quoted interpreter path needs the call operator in PowerShell
        ran = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", line + "; exit $LASTEXITCODE"],
                             env=self.env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        self.assertEqual(ran.returncode, 0, ran.stdout + ran.stderr)
        self.assertEqual(json.loads((self.unit("e", "ps") / "result.json").read_text(encoding="utf-8")),
                         {"seed": 0, "opt": "adam", "lr": 0.001})


# ---------------------------------------------------------------- a relative program path

class RelativeProgram(WrapperProcess):
    def test_forward_slashes_from_the_project_folder(self):
        try:
            rel = Path(os.path.relpath(sys.executable, self.tmp)).as_posix()
        except ValueError:
            self.skipTest("Python is on another drive than the temporary folder")
        self.assertIn("/", rel)
        ran = self.ckpt("e", "rel", "--", rel, "-c",
                        "import os; open(os.path.join(os.environ['CKPT_UNIT_DIR'], 'result.json'), 'w').write('{}')",
                        cwd=str(ROOT))  # not the project folder: the path is still taken from the project folder
        self.assertEqual(ran.returncode, 0, ran.stderr)
        state = json.loads((self.unit("e", "rel") / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["argv"][state["argv"].index("--") + 1], rel, "the recorded line keeps what was written")

    def test_only_relative_paths_with_a_folder_change(self):
        with mock.patch.object(ckpt, "ROOT", Path("/proj") if os.name != "nt" else Path("C:/proj")):
            self.assertEqual(ckpt._program(["cargo", "run"]), ["cargo", "run"])
            self.assertEqual(ckpt._program([sys.executable, "x"]), [sys.executable, "x"])
            out = ckpt._program(["target/release/toy", "--seed", "0"])
            self.assertEqual(out[1:], ["--seed", "0"])
            self.assertTrue(os.path.isabs(out[0]))
            self.assertEqual(Path(out[0]), ckpt.ROOT / "target" / "release" / "toy")


# ---------------------------------------------------------------- Rust's windows-gnu toolchain and non-ASCII paths

class RustPath(TempDir):
    def setUp(self):
        super().setUp()
        saved = [(dashboard, "ROOT", dashboard.ROOT), (inventory, "toolchain", inventory.toolchain)]
        for module, name, value in saved:
            self.addCleanup(setattr, module, name, value)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("CARGO_TARGET_DIR", None)

    def use(self, folder: str, host: str) -> None:
        dashboard.ROOT = self.tmp / folder
        (dashboard.ROOT / "experiments").mkdir(parents=True, exist_ok=True)
        inventory.toolchain = lambda key, refresh=False: {
            "lang": key, "found": True, "missing": [], "host": host,
            "tools": [{"name": "cargo", "path": "/x/cargo", "on_path": True, "version": "cargo 1.99.0"},
                      {"name": "rustc", "path": "/x/rustc", "on_path": True, "version": "rustc 1.99.0"}]}

    def item(self, lang: str = "zh") -> dict:
        return dashboard.code_toolchain_item({"code_language": "rust"}, lang)

    def test_gnu_in_a_chinese_path_is_flagged_with_the_way_out(self):
        self.use("研究 项目", "x86_64-pc-windows-gnu")
        for lang in ("zh", "en"):
            item = self.item(lang)
            self.assertEqual(item["state"], "optional", lang)
            self.assertIn("target-dir", item["fix"])
            self.assertIn("x86_64-pc-windows-gnu", item["detail"])
        self.assertTrue(self.item("en")["fix"].isascii())

    def test_no_warning_where_it_links(self):
        for folder, host in (("研究 项目", "x86_64-pc-windows-msvc"), ("plain project", "x86_64-pc-windows-gnu"),
                             ("研究", "x86_64-unknown-linux-gnu"), ("研究", "")):
            self.use(folder, host)
            self.assertEqual(self.item()["state"], "ok", (folder, host))

    def test_an_ascii_target_dir_settles_it(self):
        self.use("研究 项目", "x86_64-pc-windows-gnu")
        cargo = dashboard.ROOT / "experiments" / ".cargo"
        cargo.mkdir()
        (cargo / "config.toml").write_text('[build]\ntarget-dir = "target"\n', encoding="utf-8")
        self.assertEqual(self.item()["state"], "optional", "a relative folder is still inside the project")
        (cargo / "config.toml").write_text('[build]\ntarget-dir = "C:/cargo-target/p"\n', encoding="utf-8")
        self.assertEqual(self.item()["state"], "ok")
        (cargo / "config.toml").unlink()
        os.environ["CARGO_TARGET_DIR"] = "C:/cargo-target/p"
        self.assertEqual(self.item()["state"], "ok")
        os.environ["CARGO_TARGET_DIR"] = str(self.tmp / "研究")
        self.assertEqual(self.item()["state"], "optional")

    def test_inventory_says_which_target_rust_builds_for(self):
        rustc = shutil.which("rustc") or inventory.find_tool("rustc")[0]
        if not rustc:
            self.skipTest("Rust is not installed")
        info = inventory.toolchain("rust", refresh=True)
        self.assertRegex(info.get("host", ""), r"^[a-z0-9_]+-[a-z0-9_]+-[a-z0-9_]+")


# ---------------------------------------------------------------- the rules

class Rules(unittest.TestCase):
    def test_python_environment_lines_name_the_other_languages(self):
        zh = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
        en = (ROOT / "CLAUDE.en.md").read_text(encoding="utf-8")
        line = next(l for l in zh.splitlines() if "experiments/requirements.txt" in l)
        self.assertIn("Python", line)
        self.assertIn("researcher", line)
        line = next(l for l in en.splitlines() if "experiments/requirements.txt" in l)
        self.assertIn("Python experiments", line)
        self.assertIn("researcher", line)
        for text in (zh, en):
            rule = next(l for l in text.splitlines() if l.startswith("4. **") and ".venv" in l)
            self.assertIn("Python", rule)

    def test_the_researcher_writes_config_that_powershell_keeps(self):
        researcher = (ROOT / ".claude" / "agents" / "researcher.md").read_text(encoding="utf-8")
        self.assertNotIn("--config '<JSON>'", researcher)
        self.assertIn("--config seed=0", researcher)
        self.assertIn("target-dir", researcher)


if __name__ == "__main__":
    unittest.main()

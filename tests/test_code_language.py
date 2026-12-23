"""Tests for the per-project programming language of the experiment code (team.json's "code_language").

Standard library only. Every test works in throw-away folders; the live-dashboard tests serve one on a free
port of 127.0.0.1, and what the computer has (inventory.py) is replaced by fakes, so nothing real is scanned.

    python -m unittest tests.test_code_language -v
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
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import adapt  # noqa: E402
import ckpt  # noqa: E402
import dashboard  # noqa: E402
import i18n  # noqa: E402
import inventory  # noqa: E402
import new_project  # noqa: E402
import savepoint  # noqa: E402
import team_config  # noqa: E402

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
CHOICES = ["python", "rust", "cpp", "julia", "r"]


def quiet(fn, *args):
    """(return value or exit code, stdout, stderr) of fn(*args), with argparse's exits caught."""
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            value = fn(*args)
        except SystemExit as e:
            value = e.code
    return value, out.getvalue(), err.getvalue()


class TempDir(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ear-codelang-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)


# ---------------------------------------------------------------- team.json

class Settings(TempDir):
    def setUp(self):
        super().setUp()
        saved = (team_config.PATH, team_config.ROOT)
        self.addCleanup(lambda: (setattr(team_config, "PATH", saved[0]), setattr(team_config, "ROOT", saved[1])))
        team_config.PATH, team_config.ROOT = self.tmp / "team.json", self.tmp

    def test_the_choices_their_order_and_the_default(self):
        self.assertEqual(list(team_config.CODE_LANGUAGES), CHOICES)
        self.assertEqual([v["label"] for v in team_config.CODE_LANGUAGES.values()], ["Python", "Rust", "C++", "Julia", "R"])
        self.assertEqual(team_config.defaults()["code_language"], "python")
        self.assertEqual(team_config.load()["code_language"], "python", "no team.json at all")

    def test_every_choice_is_kept_and_anything_else_is_a_problem(self):
        for key in CHOICES:
            cfg, problems = team_config.clean({"code_language": key})
            self.assertEqual((cfg["code_language"], problems), (key, []))
        for bad in ("Rust", "fortran", "", None, 3, ["rust"], {"rust": True}):
            cfg, problems = team_config.clean({"code_language": bad})
            self.assertEqual(cfg["code_language"], "python", repr(bad))
            self.assertEqual(len(problems), 1, repr(bad))
            with self.assertRaises(ValueError):
                team_config.save({**team_config.defaults(), "code_language": bad})
        self.assertFalse(team_config.PATH.exists(), "a refused save writes nothing")

    def test_an_old_team_json_without_the_key_means_python(self):
        old = {k: v for k, v in team_config.defaults().items() if k != "code_language"}
        team_config.PATH.write_text(json.dumps(old), encoding="utf-8")
        self.assertEqual(team_config.load()["code_language"], "python")
        self.assertEqual(team_config.clean(old)[1], [])

    def test_save_and_load_keep_it(self):
        team_config.save({**team_config.defaults(), "code_language": "julia", "language": "en"})
        self.assertEqual(json.loads(team_config.PATH.read_text(encoding="utf-8"))["code_language"], "julia")
        self.assertEqual(team_config.load()["code_language"], "julia")
        self.assertEqual(team_config.load()["language"], "en", "the two languages are separate settings")


# ---------------------------------------------------------------- new_project.py

class NewProject(TempDir):
    def team(self, dest: Path) -> dict:
        return json.loads((dest / "team.json").read_text(encoding="utf-8"))

    def test_create_writes_the_code_language(self):
        dest = self.tmp / "rust project"
        self.assertIn("team.json", new_project.create(dest, code_language="rust"))
        self.assertEqual((self.team(dest)["code_language"], self.team(dest)["language"]), ("rust", ""))

    def test_the_flag_and_lang_stay_separate(self):
        dest = self.tmp / "julia-en"
        code, out, err = quiet(new_project.main, [str(dest), "--lang", "en", "--code-lang", "julia"])
        self.assertEqual(code, 0, err)
        self.assertEqual((self.team(dest)["language"], self.team(dest)["code_language"]), ("en", "julia"))
        self.assertIn("Created", out)
        dest = self.tmp / "zh-only"
        self.assertEqual(quiet(new_project.main, [str(dest), "--lang", "zh"])[0], 0)
        self.assertEqual(self.team(dest)["code_language"], "python", "--lang alone: the default language of the code")

    def test_without_either_flag_there_is_still_no_team_json(self):
        dest = self.tmp / "plain"
        new_project.create(dest)
        self.assertFalse((dest / "team.json").exists())

    def test_an_unknown_language_creates_nothing(self):
        dest = self.tmp / "fortran"
        code, _, err = quiet(new_project.main, [str(dest), "--code-lang", "fortran"])
        self.assertEqual(code, 2)
        self.assertIn("--code-lang", err)
        self.assertFalse(dest.exists())
        with self.assertRaises(ValueError) as caught:
            new_project.create(dest, code_language="fortran")
        self.assertIn("fortran", str(caught.exception))
        self.assertFalse(dest.exists())

    def test_an_update_keeps_the_choice(self):
        """A project made with --code-lang, updated from a newer copy of the workflow: team.json is the user's."""
        project = self.tmp / "my project"
        new_project.create(project, language="en", code_language="cpp")
        before = (project / "team.json").read_bytes()
        newer = self.tmp / "newer workflow"
        for rel in new_project.workflow_files():
            (newer / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / rel, newer / rel)
        shutil.copytree(ROOT / "tools" / "templates", newer / "tools" / "templates", dirs_exist_ok=True)
        with open(newer / "CLAUDE.md", "a", encoding="utf-8", newline="\n") as f:
            f.write("\n<!-- a newer version -->\n")
        (newer / "team.json").write_text(json.dumps({**team_config.defaults(), "code_language": "r"}), encoding="utf-8")
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        done = subprocess.run([sys.executable, "-B", str(project / "tools" / "update.py"), "--from", str(newer), "--yes"],
                              cwd=project, env=env, capture_output=True, text=True, encoding="utf-8", timeout=180)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue((project / "CLAUDE.md").read_text(encoding="utf-8").endswith("<!-- a newer version -->\n"))
        self.assertEqual((project / "team.json").read_bytes(), before)
        self.assertEqual(json.loads(before)["code_language"], "cpp")


# ---------------------------------------------------------------- ckpt.py run: units in any language

CHILD = textwrap.dedent('''
    """Stands in for a program in another language: it only uses what `ckpt.py run --help` documents."""
    import json, os, sys
    unit = os.environ["CKPT_UNIT_DIR"]
    crash_at = int(sys.argv[1]) if len(sys.argv) > 1 else -1
    step, x = 0, 1
    if os.environ["CKPT_RESUME_DIR"]:
        with open(os.path.join(os.environ["CKPT_RESUME_DIR"], "x.txt")) as f:
            x = int(f.read())
        step = int(os.environ["CKPT_RESUME_STEP"])
    config = json.loads(os.environ["CKPT_CONFIG"])
    folder = os.path.join(unit, "checkpoints")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(unit, "metrics.jsonl"), "a") as log:
        while step < 20:
            step += 1
            x = (x * 48271 + step * config["mult"]) % 2147483647
            log.write(json.dumps({"step": step, "x": x}) + "\\n")
            log.flush()
            if step % 5 == 0:
                tmp = os.path.join(folder, ".tmp_step_%08d_%d" % (step, os.getpid()))
                os.makedirs(tmp)
                with open(os.path.join(tmp, "x.txt"), "w") as f:
                    f.write(str(x))
                open(os.path.join(tmp, "DONE"), "w").close()
                os.rename(tmp, os.path.join(folder, "step_%08d" % step))
            if step == crash_at:
                sys.exit(9)
    with open(os.path.join(unit, "result.json"), "w") as f:
        json.dump({"x": x, "env": sorted(k for k in os.environ if k.startswith("CKPT_"))}, f)
''')


class RunAnyProgram(TempDir):
    """ckpt.py run as a real process, CKPT_ROOT pointing at a throw-away project."""

    def setUp(self):
        super().setUp()
        self.child = self.tmp / "child.py"
        self.child.write_text(CHILD, encoding="utf-8")
        saved = (savepoint.ROOT, ckpt.ROOT)
        self.addCleanup(lambda: (setattr(savepoint, "ROOT", saved[0]), setattr(ckpt, "ROOT", saved[1])))
        savepoint.ROOT = ckpt.ROOT = self.tmp
        self.addCleanup(ckpt._release_all)

    def ckpt_run(self, unit: str, *command: str, config: str = '{"mult": 3}') -> subprocess.CompletedProcess:
        env = {**os.environ, "CKPT_ROOT": str(self.tmp), "PYTHONIOENCODING": "utf-8"}
        return subprocess.run([sys.executable, str(ROOT / "tools" / "ckpt.py"), "run", "demo", unit, "--total", "20",
                               "--config", config, "--", *command], env=env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=120)

    def rows(self) -> dict:
        return {r["unit"]: r for r in savepoint.runs()}

    def test_an_interrupted_unit_goes_on_and_ends_as_if_it_never_stopped(self):
        crashed = self.ckpt_run("a", sys.executable, str(self.child), "12")
        self.assertEqual(crashed.returncode, 9, crashed.stderr)
        row = self.rows()["a"]
        self.assertEqual((row["status"], row["step"], row["total"], row["checkpoints"]), ("failed", 12, 20, 2))
        self.assertIn("9", row["error"])
        self.assertIn("ckpt.py", row["command"])
        self.assertEqual(row["argv"][-2:], [str(self.child), "12"], "the line to run again is recorded whole")

        again = self.ckpt_run("a", sys.executable, str(self.child))
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("10", again.stdout, "it says which checkpoint it goes on from")
        straight = self.ckpt_run("b", sys.executable, str(self.child))
        self.assertEqual(straight.returncode, 0, straight.stderr)

        unit_a, unit_b = (self.tmp / "experiments" / "results" / "demo" / u for u in "ab")
        result_a, result_b = (json.loads((u / "result.json").read_text(encoding="utf-8")) for u in (unit_a, unit_b))
        self.assertEqual(result_a, result_b)
        for name in ("CKPT_UNIT_DIR", "CKPT_RESUME_DIR", "CKPT_RESUME_STEP", "CKPT_CONFIG", "CKPT_EVERY_MINUTES", "CKPT_ROOT"):
            self.assertIn(name, result_a["env"])
        rows = self.rows()
        self.assertEqual([(rows[u]["status"], rows[u]["step"]) for u in "ab"], [("done", 20), ("done", 20)])
        self.assertEqual(sorted(p.name for p in (unit_a / "checkpoints").iterdir()), ["step_00000015", "step_00000020"])
        # read the way Python experiments read theirs: the rows of the attempt that crashed after step 10 count once
        metrics = ckpt.Run("demo", "a", {"mult": 3}).metrics()
        self.assertEqual([r["step"] for r in metrics], list(range(1, 21)))
        state = json.loads((unit_a / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["resumed_at"], [10])

        nothing = self.ckpt_run("a", sys.executable, str(self.child), "3")
        self.assertEqual(nothing.returncode, 0, nothing.stderr)
        self.assertEqual(json.loads((unit_a / "result.json").read_text(encoding="utf-8")), result_a, "a finished unit is skipped")

    def test_a_changed_config_is_refused_and_exit_zero_without_a_result_fails(self):
        self.assertEqual(self.ckpt_run("c", sys.executable, str(self.child), "4").returncode, 9)
        changed = self.ckpt_run("c", sys.executable, str(self.child), config='{"mult": 5}')
        self.assertEqual(changed.returncode, 2)
        self.assertTrue(changed.stderr.strip())
        silent = self.ckpt_run("d", sys.executable, "-c", "pass")
        self.assertEqual(silent.returncode, 1)
        self.assertEqual(self.rows()["d"]["status"], "failed")

    def test_wrong_usage_is_said_plainly(self):
        self.assertEqual(quiet(ckpt.main, ["run", "demo", "u"])[0], 2, "no command after --")
        self.assertEqual(quiet(ckpt.main, ["run", "demo", "u", "--config", "[1]", "--", "x"])[0], 2)
        self.assertEqual(quiet(ckpt.main, ["run", "bad/name", "u", "--", sys.executable, "-c", "pass"])[0], 2)
        code, out, _ = quiet(ckpt.main, ["run", "--help"])
        self.assertEqual(code, 0)
        for text in ("CKPT_RESUME_DIR", "DONE", "result.json", "metrics.jsonl"):
            self.assertIn(text, out)
        code, out, _ = quiet(ckpt.main, [])
        self.assertEqual(code, 0)
        self.assertIn("ckpt.py run --help", out)

    @unittest.skipUnless(shutil.which("cargo"), "cargo is not installed")
    def test_a_real_rust_program(self):
        crate = self.tmp / "rust-unit"
        (crate / "src").mkdir(parents=True)
        (crate / "Cargo.toml").write_text('[package]\nname = "unit"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\n',
                                          encoding="utf-8")
        (crate / "src" / "main.rs").write_text(textwrap.dedent('''
            use std::{env, fs, path::PathBuf};
            fn main() {
                let unit = PathBuf::from(env::var("CKPT_UNIT_DIR").unwrap());
                let resume = env::var("CKPT_RESUME_DIR").unwrap();
                let mut step: u64 = if resume.is_empty() { 0 } else { env::var("CKPT_RESUME_STEP").unwrap().parse().unwrap() };
                let folder = unit.join("checkpoints");
                fs::create_dir_all(&folder).unwrap();
                while step < 20 {
                    step += 1;
                    if step % 5 == 0 {
                        let tmp = folder.join(format!(".tmp_step_{:08}_{}", step, std::process::id()));
                        fs::create_dir_all(&tmp).unwrap();
                        fs::write(tmp.join("DONE"), b"").unwrap();
                        fs::rename(&tmp, folder.join(format!("step_{:08}", step))).unwrap();
                    }
                    if step == 7 && env::args().any(|a| a == "--crash") { std::process::exit(3); }
                }
                fs::write(unit.join("result.json"), format!("{{\\"steps\\": {}}}", step)).unwrap();
            }
        '''), encoding="utf-8")
        built = subprocess.run(["cargo", "build", "--release", "--quiet"], cwd=crate, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=600)
        if built.returncode != 0:
            self.skipTest("cargo could not build here: " + built.stderr[-300:])
        exe = str(crate / "target" / "release" / ("unit.exe" if os.name == "nt" else "unit"))
        crashed = self.ckpt_run("rust", exe, "--crash")
        if crashed.returncode == 127 and ("智能应用控制" in crashed.stderr or "Smart App Control" in crashed.stderr):
            self.skipTest("Windows Smart App Control blocked the freshly built program on this computer")
        self.assertEqual(crashed.returncode, 3, crashed.stderr)
        self.assertEqual(self.rows()["rust"]["step"], 5)
        self.assertEqual(self.ckpt_run("rust", exe).returncode, 0)
        self.assertEqual((self.rows()["rust"]["status"], self.rows()["rust"]["step"]), ("done", 20))


# ---------------------------------------------------------------- inventory.py and the dashboard's checklist

def fake_toolchain(found: bool, on_path: bool = True):
    def toolchain(lang: str, refresh: bool = False) -> dict:
        tools = [{"name": "cargo", "path": "/opt/rust/bin/cargo", "on_path": on_path, "version": "cargo 1.99.0"}] if found else []
        return {"lang": lang, "found": found, "tools": tools, "missing": [] if found else ["cargo"]}
    return toolchain


class Toolchains(unittest.TestCase):
    def test_python_is_always_there_and_an_unknown_language_is_not(self):
        python = inventory.toolchain("python", refresh=True)
        self.assertTrue(python["found"])
        self.assertIn("Python", python["tools"][0]["version"])
        self.assertFalse(inventory.toolchain("cobol", refresh=True)["found"])

    def test_a_missing_tool_is_named_and_the_answer_is_remembered(self):
        calls = []
        saved = (inventory.find_tool, inventory._version)
        self.addCleanup(lambda: (setattr(inventory, "find_tool", saved[0]), setattr(inventory, "_version", saved[1]),
                                 inventory._toolchains.clear()))
        inventory.find_tool = lambda cmd: (calls.append(cmd) or (None, False)) if cmd != "cmake" else ("/x/cmake", True)
        inventory._version = lambda path: "cmake version 3.30.0"
        cpp = inventory.toolchain("cpp", refresh=True)
        self.assertFalse(cpp["found"])
        self.assertEqual(cpp["missing"], ["g++ / clang++ / cl / c++"])
        self.assertEqual([t["version"] for t in cpp["tools"]], ["cmake version 3.30.0"])
        before = len(calls)
        self.assertIs(inventory.toolchain("cpp"), cpp)
        self.assertEqual(len(calls), before, "asked again within a minute: not looked for again")

    def test_every_choice_can_be_looked_for(self):
        with mock.patch.object(inventory, "toolchain", lambda key, refresh=False: {"lang": key}):
            self.assertEqual([t["lang"] for t in inventory.toolchains()], CHOICES)


class Checklist(TempDir):
    def setUp(self):
        super().setUp()
        saved = [(dashboard, "ROOT", dashboard.ROOT), (dashboard, "EVENTS", dashboard.EVENTS), (dashboard, "IDEA", dashboard.IDEA),
                 (team_config, "PATH", team_config.PATH), (team_config, "ROOT", team_config.ROOT),
                 (savepoint, "ROOT", savepoint.ROOT), (inventory, "get", inventory.get), (inventory, "toolchain", inventory.toolchain)]
        for module, name, value in saved:
            self.addCleanup(setattr, module, name, value)
        dashboard.ROOT, dashboard.EVENTS, dashboard.IDEA = self.tmp, None, None
        team_config.PATH, team_config.ROOT, savepoint.ROOT = self.tmp / "team.json", self.tmp, self.tmp
        shutil.copy(ROOT / "tools" / "templates" / "STATUS.md", self.tmp / "STATUS.md")
        bare = {"ts": 0, "providers": [], "devices": inventory.devices()[:1], "skills": []}
        inventory.get = lambda refresh=False: bare
        inventory.toolchain = fake_toolchain(False)
        self.server = None

    def choose(self, key: str) -> None:
        team_config.save({**team_config.defaults(), "code_language": key})

    def item(self, lang: str = "zh") -> dict | None:
        return next((i for i in dashboard.readiness(lang)["items"] if i["key"] == "code"), None)

    def test_python_adds_nothing(self):
        self.assertIsNone(self.item())

    def test_a_missing_toolchain_is_one_plain_item_with_the_official_installer(self):
        for key, where in (("rust", "https://rustup.rs"), ("cpp", "https://cmake.org"), ("julia", "https://julialang.org"),
                           ("r", "https://www.r-project.org")):
            self.choose(key)
            for lang in ("zh", "en"):
                item = self.item(lang)
                self.assertEqual(item["state"], "todo", key)
                self.assertIn(where, item["fix"])
                self.assertIn(team_config.CODE_LANGUAGES[key]["label"], item["label"])
            self.assertFalse(dashboard.readiness()["ready"])
            english = self.item("en")
            self.assertFalse([v for v in english.values() if i18n.CJK.search(v)], english)

    def test_found_is_ok_and_found_outside_path_says_so(self):
        self.choose("rust")
        inventory.toolchain = fake_toolchain(True)
        item = self.item()
        self.assertEqual((item["state"], item["detail"], item["fix"]), ("ok", "cargo 1.99.0", ""))
        inventory.toolchain = fake_toolchain(True, on_path=False)
        item = self.item("en")
        self.assertEqual(item["state"], "optional")
        self.assertIn("PATH", item["detail"])
        self.assertIn(str(Path("/opt/rust/bin/cargo").parent), item["fix"])

    def test_a_broken_inventory_does_not_break_the_list(self):
        self.choose("julia")
        inventory.toolchain = lambda *a, **k: 1 / 0
        self.assertEqual(self.item()["state"], "todo")

    # ---- through the live dashboard
    def serve(self) -> int:
        if self.server is None:
            self.server = dashboard.Server(("127.0.0.1", 0), dashboard.Handler)
            threading.Thread(target=self.server.serve_forever, daemon=True).start()
            self.addCleanup(self.server.server_close)
            self.addCleanup(self.server.shutdown)
        return self.server.server_address[1]

    def call(self, path: str, body: dict | None = None) -> tuple[int, dict]:
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"http://127.0.0.1:{self.serve()}{path}", data=data, method="GET" if data is None else "POST",
                                     headers={"X-Dashboard": "1", "Content-Type": "application/json"})
        try:
            with OPENER.open(req, timeout=20) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read().decode("utf-8"))

    def test_the_page_saves_it_through_api_config(self):
        code, page = self.call("/api/config")
        self.assertEqual(code, 200)
        self.assertEqual(page["config"]["code_language"], "python")
        self.assertEqual([c["key"] for c in page["code_languages"]], CHOICES)
        self.assertEqual(page["code_languages"][2]["label"], "C++")

        cfg = page["config"]
        code, answer = self.call("/api/config", {**cfg, "code_language": "rust"})
        self.assertEqual((code, answer["config"]["code_language"]), (200, "rust"))
        self.assertEqual(json.loads((self.tmp / "team.json").read_text(encoding="utf-8"))["code_language"], "rust")

        before = (self.tmp / "team.json").read_bytes()
        code, answer = self.call("/api/config", {**cfg, "code_language": "fortran"})
        self.assertEqual(code, 400)
        self.assertIn("fortran", answer["error"])
        self.assertEqual(answer["config"]["code_language"], "rust", "the answer shows what is still saved")
        self.assertEqual((self.tmp / "team.json").read_bytes(), before)

        # a page from before this setting existed sends no code_language: the choice stays
        older = {k: v for k, v in cfg.items() if k != "code_language"}
        code, answer = self.call("/api/config", {**older, "reviewers": {**cfg["reviewers"], "gemini": False}})
        self.assertEqual((code, answer["config"]["code_language"], answer["config"]["reviewers"]["gemini"]), (200, "rust", False))

        code, ready = self.call("/api/readiness?lang=en")
        self.assertEqual(code, 200)
        item = next(i for i in ready["items"] if i["key"] == "code")
        self.assertEqual(item["label"], "Experiment code language: Rust")
        self.assertIn("https://rustup.rs", item["fix"])
        code, ready = self.call("/api/readiness")
        self.assertIn("实验代码语言", next(i for i in ready["items"] if i["key"] == "code")["label"])


# ---------------------------------------------------------------- the rules

class Rules(TempDir):
    def test_the_rules_and_the_researcher_know_it(self):
        for name in ("CLAUDE.md", "CLAUDE.en.md"):
            self.assertIn("`code_language`", (ROOT / name).read_text(encoding="utf-8"), name)
        researcher = (ROOT / ".claude" / "agents" / "researcher.md").read_text(encoding="utf-8")
        for text in ("code_language", "Cargo.lock", "CMake", "Manifest.toml", "renv", "python tools/ckpt.py run"):
            self.assertIn(text, researcher)
        self.assertIn("code_language", (ROOT / ".claude" / "commands" / "next.md").read_text(encoding="utf-8"))

    def test_other_leads_still_get_the_rules_embedded(self):
        saved = [(adapt, "ROOT", adapt.ROOT), (team_config, "PATH", team_config.PATH), (team_config, "ROOT", team_config.ROOT)]
        for module, name, value in saved:
            self.addCleanup(setattr, module, name, value)
        shutil.copy(ROOT / "CLAUDE.md", self.tmp / "CLAUDE.md")
        shutil.copytree(ROOT / ".claude", self.tmp / ".claude")
        (self.tmp / "tools").mkdir()
        adapt.ROOT, team_config.PATH, team_config.ROOT = self.tmp, self.tmp / "team.json", self.tmp
        for lead in ("codex", "agy"):
            files, _, notes = (adapt.codex_files if lead == "codex" else adapt.agy_files)(team_config.load())
            rules = files["AGENTS.md"]
            self.assertIn("`code_language`", rules, lead)
            self.assertNotIn(adapt.CLAUDE_ONLY_LINE, rules, lead)
            self.assertNotIn("与你无关，忽略", rules, "the preamble does not mention a line that is not there")
            self.assertFalse(any("太长" in n for n in notes), lead)
            self.assertLess(len(rules.encode("utf-8")), adapt.AGENTS_MD_BUDGET, lead)
        self.assertIn(adapt.CLAUDE_ONLY_LINE, (ROOT / "CLAUDE.md").read_text(encoding="utf-8"), "CLAUDE.md itself keeps it")


if __name__ == "__main__":
    unittest.main()

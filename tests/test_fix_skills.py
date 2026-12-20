"""Regression tests for the end-to-end findings fixed in tools/skills.py, tools/dashboard_hook.py,
tools/search_resources.py and .claude/commands/cross-review.md. No network, nothing outside a throw-away folder.

Run from the project root:
    python -m unittest tests.test_fix_skills -v
"""
from __future__ import annotations

import contextlib
import io
import json
import shutil
import sys
import tempfile
import types
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

import dashboard_hook  # noqa: E402
import search_resources  # noqa: E402
import skills  # noqa: E402
import test_skills as base  # noqa: E402  (only its helpers; its own tests are not collected here)


class LoadoutListFields(base.Sandbox):
    """skills F1: a wrong "not_suitable" or "overlaps" gave a TypeError traceback instead of one plain sentence."""

    def setUp(self):
        super().setUp()
        self.installed_skill("sympy", "Symbolic maths.")
        self.settings()

    def save(self, extra: dict, *flags: str) -> tuple[int, str, str]:
        plan = {"for": "x", "loadouts": [{"name": "a", "why": "b", "skills": [{"id": "sympy", "why": "c"}]}], **extra}
        (self.tmp / "bad.json").write_text(json.dumps(plan), encoding="utf-8")
        return self.cli("loadout", "save", "bad.json", *flags)

    def test_not_a_list_is_a_plain_message(self):
        code, out, err = self.save({"not_suitable": "oops"})
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", out + err)
        self.assertIn("not_suitable", err)
        self.assertIsNone(skills.loadout())

    def test_too_long_is_a_plain_message_and_json_says_error(self):
        many = [{"skills": ["sympy", "sympy"], "note": "n"}] * 21
        code, out, err = self.save({"overlaps": many}, "--json")
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", out + err)
        self.assertIn("overlaps", json.loads(out)["error"])
        self.settings(language="en")
        code, out, err = self.save({"not_suitable": {"id": "x"}})
        self.assertIn('"not_suitable" should be a list (at most 50 items)', err)

    def test_t_takes_a_field_called_key(self):
        self.assertIn("overlaps", skills.t("lo_list", field="overlaps", n=20))


class FreshCheckShown(base.Sandbox):
    """skills F2: status and the dashboard showed whatever a hand-edited VET.json said."""

    def test_an_edited_verdict_is_not_shown(self):
        md = "---\nname: plain\ndescription: Plots.\nhooks:\n  Stop: x\n---\nbody\n"
        folder = self.put("plain", base.clean_files(**{"SKILL.md": md}))
        self.assertEqual(skills.vet("plain")["verdict"], "blocked")
        record = json.loads((folder / "VET.json").read_text(encoding="utf-8"))
        record.update(verdict="ok", findings=[])
        (folder / "VET.json").write_text(json.dumps(record), encoding="utf-8")
        item = next(i for i in skills.status()["inbox"] if i["name"] == "plain")
        self.assertEqual(item["vet"]["verdict"], "blocked")
        self.assertFalse(item["installable"])
        self.assertTrue(item["vet"]["reasons"])
        self.assertEqual(item["vet"]["time"], record["time"])  # still the time the check was run

    def test_a_clean_skill_stays_installable(self):
        self.put("clean-plot", base.clean_files())
        skills.vet("clean-plot")
        item = skills.inbox()[0]
        self.assertEqual((item["vet"]["verdict"], item["vet"]["stale"], item["installable"]), ("ok", False, True))

    def test_changed_files_still_show_as_out_of_date(self):
        folder = self.put("clean-plot", base.clean_files())
        skills.vet("clean-plot")
        (folder / "scripts" / "plot.py").write_text("print('changed')\n", encoding="utf-8")
        item = skills.inbox()[0]
        self.assertTrue(item["vet"]["stale"])
        self.assertFalse(item["installable"])


class NamesInstallRefuses(base.Sandbox):
    """skills F3: vet said "caution, can be installed" for a name install() always refuses."""

    def vet_name(self, folder: str, name_line: str) -> dict:
        md = f"---\n{name_line}\ndescription: Draws plots.\nlicense: MIT\n---\nbody\n"
        return self.vetted(folder, base.clean_files(**{"SKILL.md": md}))

    def test_an_escaped_name_is_blocked(self):
        r = self.vet_name("esc-name", 'name: "ne\\x78t"')  # a YAML reader decodes it to "next"
        self.assertEqual(self.rules(r).get("bad_name"), "blocked", r["findings"])
        self.assertEqual(r["verdict"], "blocked")
        item = next(i for i in skills.inbox() if i["name"] == "esc-name")
        self.assertFalse(item["installable"])
        with self.assertRaises(skills.SkillError):
            skills.install("esc-name", yes=True)

    def test_a_name_with_a_space_is_blocked(self):
        r = self.vet_name("spaced", "name: my skill")
        self.assertEqual(self.rules(r).get("bad_name"), "blocked")
        self.assertEqual(r["verdict"], "blocked")

    def test_a_good_name_is_not_flagged(self):
        r = self.vet_name("good-name", "name: good-name")
        self.assertNotIn("bad_name", self.rules(r))


class BuiltinNames(base.Sandbox):
    """skills F4: names of real Claude Code built-in commands passed the check."""

    def test_more_builtin_commands_are_reserved(self):
        for name in ("statusline", "StatusLine", "terminal-setup", "output-style", "privacy-settings", "feedback",
                     "bug", "plan", "tasks", "sandbox", "effort", "fast", "branch", "copy", "diff", "stats",
                     "install-github-app"):
            folder = name.lower() + "-x"
            r = self.vetted(folder, base.clean_files(**{"SKILL.md": base.CLEAN_MD.replace("clean-plot", name)}))
            self.assertEqual(self.rules(r).get("reserved_name"), "blocked", f"{name}: {r['findings']}")

    def test_other_names_are_still_fine(self):
        r = self.vetted("plot-statusline", base.clean_files(**{"SKILL.md": base.CLEAN_MD.replace("clean-plot", "plot-statusline")}))
        self.assertNotIn("reserved_name", self.rules(r))


class HookKeepsNoCommandLines(unittest.TestCase):
    """notify-ledger-save F1, F2: the dashboard hook stored command lines (and the secrets in them)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hook test 钩子-"))
        saved = [(dashboard_hook, n, getattr(dashboard_hook, n)) for n in ("ROOT", "LOG_DIR", "LOG", "tell_user", "note_stage")]
        for module, name, value in saved:
            self.addCleanup(setattr, module, name, value)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        dashboard_hook.ROOT, dashboard_hook.LOG_DIR = self.tmp, self.tmp / ".dashboard"
        dashboard_hook.LOG = dashboard_hook.LOG_DIR / "events.jsonl"
        dashboard_hook.tell_user = lambda ev: None  # nothing may be sent from a test
        dashboard_hook.note_stage = lambda: None

    def fire(self, event: dict, host: str = "claude") -> dict:
        argv, stdin = sys.argv, sys.stdin
        sys.argv = ["dashboard_hook.py"] + (["--host", host] if host != "claude" else [])
        sys.stdin = types.SimpleNamespace(buffer=io.BytesIO(json.dumps(event).encode("utf-8")))
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                dashboard_hook.main()
        finally:
            sys.argv, sys.stdin = argv, stdin
        return json.loads(dashboard_hook.LOG.read_text(encoding="utf-8").splitlines()[-1])

    def test_codex_permission_request_keeps_only_the_program(self):
        ev = self.fire({"session_id": "s1", "hook_event_name": "PermissionRequest", "tool_name": "shell",
                        "tool_input": {"command": 'curl -H "Authorization: Bearer sk-SECRET999" https://api.example.com'}}, "codex")
        self.assertEqual(ev["kind"], "permission")
        self.assertEqual(ev["message"], "Codex 在等你批准：shell curl")
        self.assertNotIn("SECRET", dashboard_hook.LOG.read_text(encoding="utf-8"))

    def test_codex_permission_request_prefers_the_description(self):
        ev = self.fire({"session_id": "s1", "hook_event_name": "PermissionRequest", "tool_name": "shell",
                        "tool_input": {"description": "运行实验", "command": "TOKEN=abc python run.py"}}, "codex")
        self.assertEqual(ev["message"], "Codex 在等你批准：shell 运行实验")

    def test_bash_without_description_skips_variable_settings(self):
        ev = self.fire({"session_id": "s1", "hook_event_name": "PreToolUse", "tool_name": "Bash",
                        "tool_input": {"command": "HF_TOKEN=hf_SECRET123 python train.py"}})
        self.assertEqual(ev["target"], "python")
        ev = self.fire({"session_id": "s1", "hook_event_name": "PreToolUse", "tool_name": "PowerShell",
                        "tool_input": {"command": "$env:HF_TOKEN='hf_SECRET123'; python train.py"}})
        self.assertEqual(ev["target"], "python")
        self.assertNotIn("SECRET", dashboard_hook.LOG.read_text(encoding="utf-8"))

    def test_program_of(self):
        cases = {
            "python tools/x.py --lr=0.1": "python",
            "A=1 B=2 /usr/bin/python3 x.py": "python3",
            "env KEY=v node app.js": "node",
            "export KEY=secret && curl https://x": "curl",
            "$env:KEY = 'secret'; python x.py": "python",
            "set KEY=secret & python x.py": "python",
            '& "C:\\Program Files\\Python\\python.exe" x.py': "python.exe",
            "'unclosed quote x": "",
            "C:\\tools\\git.exe status": "git.exe",
            "KEY=only-a-setting": "",
            "": "",
            None: "",
        }
        for command, want in cases.items():
            self.assertEqual(dashboard_hook.program_of(command), want, command)
        self.assertEqual(dashboard_hook.program_of(["bash", "-lc", "TOKEN=x curl y"]), "bash")
        for command in ("sk-SECRET999=x", "\"Bearer sk-SECRET999\" | x", "TOKEN=sk-SECRET999"):
            self.assertNotIn("SECRET", dashboard_hook.program_of(command))


class SearchWords(unittest.TestCase):
    """demo search-arxiv-stopwords: a pasted title found nothing on arXiv, and an empty answer printed nothing."""

    def run_main(self, *argv: str, answer: bytes) -> tuple[int, str, str, list[str]]:
        urls: list[str] = []

        def fake_get(url: str) -> bytes:
            urls.append(url)
            return answer

        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(search_resources, "get", fake_get), mock.patch.object(sys, "argv", ["search_resources.py", *argv]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = search_resources.main()
        return code, out.getvalue(), err.getvalue(), urls

    def test_stop_words_and_punctuation_are_left_out(self):
        self.assertEqual(search_resources.arxiv_words("Adam: A Method for Stochastic Optimization"),
                         ["Adam", "Method", "Stochastic", "Optimization"])
        self.assertEqual(search_resources.arxiv_words("Polyak step-size for SGD"), ["Polyak", "step-size", "SGD"])
        self.assertEqual(search_resources.arxiv_words("Training Neural Networks for and by Interpolation"),
                         ["Training", "Neural", "Networks", "Interpolation"])
        self.assertEqual(search_resources.arxiv_words("The"), ["The"])  # nothing else to search for
        self.assertEqual(search_resources.arxiv_words(" : - "), [])

    def test_arxiv_query_and_no_results_line(self):
        empty = b'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"></feed>'
        code, out, err, urls = self.run_main("arxiv", "Polyak step-size for SGD", answer=empty)
        self.assertEqual(code, 0)
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(urls[0]).query)["search_query"][0]
        self.assertEqual(query, "all:Polyak AND all:step-size AND all:SGD")
        self.assertEqual(out, "")
        self.assertIn("No results", err)
        self.assertIn("Polyak step-size for SGD", err)

    def test_arxiv_results_print_no_warning(self):
        feed = (b'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry>'
                b'<id>http://arxiv.org/abs/2002.10542v3</id><published>2020-02-24T00:00:00Z</published>'
                b'<title>Stochastic Polyak Step-size for SGD</title><summary>s</summary>'
                b'<author><name>N. Loizou</name></author></entry></feed>')
        code, out, err, _ = self.run_main("arxiv", "Polyak step-size for SGD", answer=feed)
        self.assertEqual(code, 0)
        self.assertIn("arxiv:2002.10542v3", out)
        self.assertEqual(err, "")

    def test_other_sources_say_no_results(self):
        for source, answer in (("papers", b'{"results": []}'), ("github", b'{"items": []}')):
            code, out, err, _ = self.run_main(source, "nothing here", answer=answer)
            self.assertEqual((code, out), (0, ""), source)
            self.assertIn("No results", err, source)
        fake = types.ModuleType("huggingface_hub")
        fake.HfApi = lambda: types.SimpleNamespace(list_models=lambda **kw: iter(()), list_datasets=lambda **kw: iter(()))
        with mock.patch.dict(sys.modules, {"huggingface_hub": fake}):
            for source in ("hf-model", "hf-dataset"):
                code, out, err, _ = self.run_main(source, "nothing", answer=b"")
                self.assertEqual((code, out), (0, ""), source)
                self.assertIn("No results", err, source)


class CrossReviewLanguage(unittest.TestCase):
    """newbie-docs F3: /cross-review always answered in Chinese."""

    def test_uses_the_chosen_language_and_keeps_front_matter(self):
        text = (ROOT / ".claude" / "commands" / "cross-review.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\ndescription: "))
        self.assertIn("argument-hint:", text.split("---")[1])
        self.assertIn("用我选的语言（`team.json` 的 `language`）", text)
        self.assertNotIn("用中文", text)


if __name__ == "__main__":
    unittest.main()

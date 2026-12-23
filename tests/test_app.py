"""Tests for the desktop app (app/launcher.py) and the version it records in new projects."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
spec = importlib.util.spec_from_file_location("launcher", ROOT / "app" / "launcher.py")
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)

import new_project  # noqa: E402

PY = {"ok": True, "path": sys.executable, "version": f"{sys.version_info[0]}.{sys.version_info[1]}"}


class Home(unittest.TestCase):
    """Every test gets its own app folder, so the user's real list of projects is never touched."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ear-app-"))
        self.env = mock.patch.dict(os.environ, {"EAR_APP_HOME": str(self.tmp / "home")})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)


class Quoting(unittest.TestCase):
    def test_powershell_single_quotes_are_doubled(self):
        self.assertEqual(launcher.ps_quote("it's $HOME"), "'it''s $HOME'")
        # PowerShell also ends a single-quoted string at typographic quotes, which Chinese input methods type
        self.assertEqual(launcher.ps_quote("李\u2019s"), "'李\u2019\u2019s'")

    def test_applescript_quotes_and_backslashes_are_escaped(self):
        self.assertEqual(launcher.applescript_quote('a "b" \\c'), '"a \\"b\\" \\\\c"')

    def test_only_known_https_pages_may_be_opened(self):
        self.assertTrue(launcher.safe_url("https://github.com/x/y/releases/latest"))
        self.assertTrue(launcher.safe_url("https://www.python.org/downloads/"))
        for bad in ("http://github.com/", "https://evil.example/", "file:///C:/x", "javascript:alert(1)",
                    "https://github.com.evil.example/", "", "https://evil.example\\@github.com/",
                    "https://user@github.com/", "https://github.com:8443/", "https://github.com/a b"):
            self.assertFalse(launcher.safe_url(bad), bad)


class InstallPlans(unittest.TestCase):
    """Each missing program is installed from its official source, in a window the user can watch."""

    def plan(self, item, win, have=(), python=None):
        which = lambda name, path=None: f"/bin/{name}" if name in have else None
        with mock.patch.object(launcher, "IS_WIN", win), mock.patch.object(launcher, "IS_MAC", not win), \
                mock.patch.object(launcher.shutil, "which", which):
            return launcher.install_plan(item, "zh", {"PATH": ""}, python)

    def test_windows_claude_uses_the_official_powershell_installer(self):
        p = self.plan("claude", True)
        self.assertIn("irm https://claude.ai/install.ps1 | iex", p["terminal"])

    def test_windows_python_and_git_use_winget_and_ask_the_user(self):
        p = self.plan("python", True, have=("winget",))
        self.assertIn("winget install -e --id Python.Python.3.12 --source winget", p["terminal"])
        self.assertNotIn("accept-package-agreements", p["terminal"])  # agreements stay the user's to accept
        self.assertIn("winget install -e --id Git.Git", self.plan("git", True, have=("winget",))["terminal"])

    def test_windows_without_winget_opens_the_download_page(self):
        self.assertEqual(self.plan("python", True), {"url": "https://www.python.org/downloads/windows/"})
        self.assertEqual(self.plan("git", True), {"url": "https://git-scm.com/downloads/win"})

    def test_windows_path_fix_keeps_the_user_path_expandable_and_takes_the_folder_from_the_environment(self):
        folder = "C:\\Users\\x\u2019y\\Python312"
        p = self.plan("python_path", True, python={"folder": folder})
        self.assertEqual(p["env"]["EAR_PY_DIR"], folder)
        self.assertNotIn(folder, p["terminal"])  # no path in the script text: a quote in it cannot break out
        self.assertIn("DoNotExpandEnvironmentNames", p["terminal"])
        self.assertIn("-Type ExpandString", p["terminal"])
        self.assertIn("HKCU:", p["terminal"])
        self.assertNotIn("HKLM", p["terminal"])
        self.assertEqual(self.plan("python_path", True, python={}), {})

    def test_mac_plans(self):
        self.assertIn("curl -fsSL https://claude.ai/install.sh | bash", self.plan("claude", False)["terminal"])
        self.assertIn("xcode-select --install", self.plan("git", False)["terminal"])
        brew = self.plan("python", False, have=("brew",))
        self.assertIn('"$EAR_BREW" install python', brew["terminal"])  # the formula that links python3
        self.assertNotIn("python@", brew["terminal"])
        self.assertEqual(brew["env"]["EAR_BREW"], "/bin/brew")
        certs = self.plan("python_certs", False, python={"certs": "/Applications/Python 3.13/Install Certificates.command"})
        self.assertEqual(certs["env"]["EAR_CERTS"], "/Applications/Python 3.13/Install Certificates.command")
        self.assertEqual(self.plan("python", False), {"url": "https://www.python.org/downloads/macos/"})

    def test_every_page_a_plan_opens_is_allowed(self):
        for item in ("python", "git", "claude", "python_path"):
            for win in (True, False):
                url = self.plan(item, win, python={"folder": "x"}).get("url")
                if url:
                    self.assertTrue(launcher.safe_url(url), url)

    def test_gnome_terminal_gets_its_command_after_a_double_dash(self):
        which = lambda name, path=None: "/usr/bin/gnome-terminal" if name == "gnome-terminal" else None
        with mock.patch.object(launcher.shutil, "which", which):
            argv = launcher.linux_terminal_argv("echo hi")
        self.assertEqual(argv[:4], ["gnome-terminal", "--", "sh", "-c"])

    def test_mac_command_file_quotes_every_value(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"EAR_APP_HOME": d}):
            f = launcher.mac_command_file('"$EAR_CLAUDE"', {"PATH": "/a b:/c"}, "/Users/x/it's a project",
                                          {"EAR_CLAUDE": "/Users/x/.local/bin/claude"})
            text = f.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("#!/bin/zsh -l\n"))
        self.assertIn("export PATH='/a b:/c'", text)
        self.assertIn("cd '/Users/x/it'\"'\"'s a project' || exit 1", text)
        self.assertIn("export EAR_CLAUDE=/Users/x/.local/bin/claude", text)


class Idea(Home):
    def test_the_idea_goes_under_the_first_question(self):
        f = self.tmp / "00_idea" / "idea.md"
        f.parent.mkdir(parents=True)
        f.write_text("# 我的研究想法\n\n## 1. 一句话描述想法\n\n\n## 2. 想解决什么问题？\n", encoding="utf-8")
        launcher.write_idea(self.tmp, "  用 Polyak 步长  ")
        text = f.read_text(encoding="utf-8")
        self.assertIn("## 1. 一句话描述想法\n\n用 Polyak 步长\n", text)
        self.assertIn("## 2. 想解决什么问题？", text)

    def test_without_the_heading_the_idea_is_added_at_the_end_and_empty_changes_nothing(self):
        f = self.tmp / "00_idea" / "idea.md"
        f.parent.mkdir(parents=True)
        f.write_text("# Idea\n", encoding="utf-8")
        launcher.write_idea(self.tmp, "")
        self.assertEqual(f.read_text(encoding="utf-8"), "# Idea\n")
        launcher.write_idea(self.tmp, "my idea")
        self.assertTrue(f.read_text(encoding="utf-8").endswith("my idea\n"))


class Names(unittest.TestCase):
    def test_a_project_name_is_one_plain_folder_name(self):
        for good in ("my study", "自适应步长", "v1.2-run", "李\u2019s idea"):
            self.assertFalse(launcher.bad_name(good), good)
        for bad in ("sub/inner", "x\\..\\escaped", "..", ".", "a:b", "C:\\x", "/abs", "a*b", 'a"b', "a|b"):
            self.assertTrue(launcher.bad_name(bad), bad)

    def test_pasted_paths_lose_their_quotes(self):
        self.assertEqual(launcher.clean_path(' "C:\\a b\\c" '), "C:\\a b\\c")
        self.assertEqual(launcher.clean_path("'x'"), "x")
        self.assertEqual(launcher.clean_path('"x'), '"x')


class Projects(Home):
    def test_create_records_language_idea_and_the_list(self):
        with mock.patch.object(launcher, "find_python", return_value=PY):
            r = launcher.create_project("my study", str(self.tmp / "work"), "zh", "Polyak steps", team_lang="en")
        self.assertTrue(r["ok"], r)
        dest = Path(r["path"])
        self.assertTrue(launcher.looks_like_project(dest))
        self.assertEqual(json.loads((dest / "team.json").read_text(encoding="utf-8"))["language"], "en")
        self.assertIn("Polyak steps", (dest / "00_idea" / "idea.md").read_text(encoding="utf-8"))
        s = launcher.load_settings()
        self.assertEqual(s["recent"][0]["path"], str(dest))
        self.assertEqual(s["parent"], str(self.tmp / "work"))
        # the preview of an update from the same version says there is nothing to do
        with mock.patch.object(launcher, "find_python", return_value=PY):
            u = launcher.update_project(dest, "en", yes=False)
        self.assertTrue(u["ok"], u)
        self.assertTrue(u["up_to_date"], u)
        self.assertNotIn("--yes", u["text"])  # the app's button replaces the command-line hint

    def test_create_refuses_plainly(self):
        with mock.patch.object(launcher, "find_python", return_value=PY):
            self.assertFalse(launcher.create_project("  ", str(self.tmp), "zh")["ok"])
            self.assertEqual(launcher.create_project("a/b", str(self.tmp), "en")["error"], launcher.say("en", "bad_name"))
            first = launcher.create_project("outer", str(self.tmp), "en")
            inner = launcher.create_project("inner", first["path"], "en")  # inside another project
        self.assertFalse(inner["ok"])
        self.assertNotIn("Traceback", inner["error"])
        with mock.patch.object(launcher, "find_python", return_value={"ok": False, "state": "missing"}):
            r = launcher.create_project("x", str(self.tmp), "en")
        self.assertEqual(r["error"], launcher.say("en", "need_python"))

    def test_the_coding_language_goes_into_team_json(self):
        team = lambda r: json.loads((Path(r["path"]) / "team.json").read_text(encoding="utf-8"))
        with mock.patch.object(launcher, "find_python", return_value=PY):
            rust = launcher.create_project("rusty", str(self.tmp / "work"), "en", code_lang="rust")
            plain = launcher.create_project("plain", str(self.tmp / "work"), "en")  # none given: python
        self.assertTrue(rust["ok"], rust)
        self.assertEqual(team(rust)["code_language"], "rust")
        self.assertTrue(plain["ok"], plain)
        self.assertEqual(team(plain)["code_language"], "python")
        # the app offers exactly the languages the workflow knows
        import team_config
        self.assertEqual(list(launcher.CODE_LANGS), list(team_config.CODE_LANGUAGES))

    def test_an_unknown_coding_language_is_refused_before_anything_is_made(self):
        with mock.patch.object(launcher, "find_python", return_value=PY):
            for bad in ("cobol", "Rust", " rust", "python --yes"):
                r = launcher.create_project("x", str(self.tmp / "work"), "zh", code_lang=bad)
                self.assertEqual(r, {"ok": False, "error": launcher.say("zh", "bad_code_lang")}, bad)
        self.assertFalse((self.tmp / "work").exists())
        self.assertEqual(launcher.say("en", "bad_code_lang"), "The main coding language must be Python, Rust, C++, Julia or R.")

    def test_remember_and_forget(self):
        a, b = self.tmp / "a", self.tmp / "b"
        launcher.remember(a)
        launcher.remember(b)
        launcher.remember(a)
        self.assertEqual([r["path"] for r in launcher.load_settings()["recent"]], [str(a), str(b)])
        launcher.forget(str(a))
        self.assertEqual([r["path"] for r in launcher.load_settings()["recent"]], [str(b)])

    def test_a_broken_settings_file_starts_empty(self):
        home = self.tmp / "home"
        home.mkdir()
        (home / "app.json").write_text("[not json", encoding="utf-8")
        s = launcher.load_settings()
        self.assertEqual(s["recent"], [])
        self.assertIn(s["lang"], ("zh", "en"))


class Server(Home):
    def setUp(self):
        super().setUp()
        self.server, url = launcher.make_server()
        self.port = self.server.server_port
        self.token = launcher.Handler.token
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def call(self, path, body=None, token=True, host=None, ctype="application/json"):
        headers = {"Host": host or f"127.0.0.1:{self.port}"}
        if token:
            headers["X-App-Token"] = self.token
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = ctype
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()

    def test_the_page_loads_but_the_api_needs_the_token(self):
        self.assertEqual(self.call("/", token=False)[0], 200)
        self.assertEqual(self.call("/api/state", token=False)[0], 403)
        code, body = self.call("/api/state")
        self.assertEqual(code, 200)
        self.assertIn("projects", json.loads(body))

    def test_another_host_name_is_refused(self):
        self.assertEqual(self.call("/", token=False, host="evil.example")[0], 403)
        self.assertEqual(self.call("/api/state", host=f"evil.example:{self.port}")[0], 403)

    def test_a_full_address_in_the_request_line_still_needs_the_token(self):
        import socket
        for line in (f"GET http://127.0.0.1:{self.port}/api/state", "GET http://x/api/state", "GET //x/api/state"):
            with socket.create_connection(("127.0.0.1", self.port), timeout=10) as sock:
                sock.sendall(f"{line} HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nConnection: close\r\n\r\n".encode())
                self.assertIn(" 403 ", sock.recv(64).decode("latin-1"), line)

    def test_a_post_must_be_json(self):
        self.assertEqual(self.call("/api/forget", {"path": "x"}, ctype="text/plain")[0], 403)
        self.assertEqual(self.call("/api/forget", {"path": "x"}, token=False)[0], 403)
        self.assertEqual(json.loads(self.call("/api/forget", {"path": "x"})[1]), {"ok": True})

    def test_unknown_pages_and_folders_are_refused(self):
        self.assertEqual(json.loads(self.call("/api/url", {"url": "https://evil.example/"})[1])["error"], "refused")
        code, body = self.call("/api/dashboard", {"path": str(self.tmp)})
        self.assertEqual(code, 200)  # a plain refusal is an answer, not a server error
        self.assertFalse(json.loads(body)["ok"])
        r = json.loads(self.call("/api/install", {"item": "rm -rf"})[1])
        self.assertFalse(r["ok"])

    def test_the_create_request_carries_the_coding_language(self):
        work = str(self.tmp / "work")
        new = lambda **kw: json.loads(self.call("/api/new", {"parent": work, "lang": "en", **kw})[1])
        with mock.patch.object(launcher, "find_python", return_value=PY):
            julia = new(name="jl", code_lang="julia")
            missing = new(name="none")
            odd = new(name="odd", code_lang=5)  # not text: treated as missing, as the Rust app does
            bad = new(name="bad", code_lang="cobol")
        for r in (julia, missing, odd):
            self.assertTrue(r["ok"], r)
        team = lambda r: json.loads((Path(r["path"]) / "team.json").read_text(encoding="utf-8"))["code_language"]
        self.assertEqual([team(julia), team(missing), team(odd)], ["julia", "python", "python"])
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["error"], launcher.say(launcher.load_settings()["lang"], "bad_code_lang"))
        self.assertFalse((self.tmp / "work" / "bad").exists())

    def test_selftest_passes_from_the_repository(self):
        out = self.tmp / "st.json"
        self.assertEqual(launcher.selftest(str(out)), 0)
        data = json.loads(out.read_text(encoding="utf-8"))
        self.assertTrue(data["token_enforced"])


class Page(unittest.TestCase):
    """app/launcher.html: the one page both apps serve (app-rs builds it in unchanged)."""

    @classmethod
    def setUpClass(cls):
        cls.html = (ROOT / "app" / "launcher.html").read_text(encoding="utf-8")

    def test_the_form_offers_the_coding_languages_and_sends_the_choice(self):
        import re
        select = re.search(r'<select id="clang"[^>]*>(.*?)</select>', self.html, re.S)
        self.assertIsNotNone(select)
        values = re.findall(r'<option value="([^"]+)"', select.group(1))
        self.assertEqual(values, list(launcher.CODE_LANGS))
        self.assertIn('<option value="python" selected>', select.group(1))  # python unless the user picks another
        self.assertRegex(self.html, r'api\("/api/new", \{[^}]*code_lang: \$\("clang"\)\.value')

    def test_one_dark_theme_and_nothing_from_outside(self):
        self.assertNotIn("prefers-color-scheme", self.html)
        self.assertIn("color-scheme: dark", self.html)
        self.assertNotRegex(self.html, r'(src|href)="(https?:)?//')  # the CSP allows only the app itself

    def test_every_text_has_both_languages(self):
        import re
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        script = self.html[self.html.index("const T = {"):self.html.index("const URLS")]
        import subprocess
        out = subprocess.run([node, "-e", script + "process.stdout.write(JSON.stringify(T))"],
                             capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        T = json.loads(out.stdout)
        self.assertEqual(sorted(T["zh"]), sorted(T["en"]))
        used = set(re.findall(r'data-tp?="([a-z_]+)"', self.html))
        self.assertFalse(used - set(T["zh"]), "data-t keys without text")


class ReleaseVersion(unittest.TestCase):
    def test_a_release_file_names_the_version(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "template"
            root.mkdir()
            self.assertEqual(new_project.plugin_version(root), "")
            (root / ".release").write_text("v0.4.0\n", encoding="utf-8")
            self.assertEqual(new_project.plugin_version(root), "v0.4.0")
            (root / ".release").write_text("not a version", encoding="utf-8")
            self.assertEqual(new_project.plugin_version(root), "")
            (root / ".git").mkdir()
            (root / ".release").write_text("v0.4.0", encoding="utf-8")
            self.assertEqual(new_project.plugin_version(root), "")  # a git copy: its commit says more


class BuildConfig(unittest.TestCase):
    def test_the_windows_app_may_load_its_own_assemblies_after_a_browser_download(self):
        import xml.etree.ElementTree as ET
        bspec = importlib.util.spec_from_file_location("app_build", ROOT / "app" / "build.py")
        build = importlib.util.module_from_spec(bspec)
        bspec.loader.exec_module(build)
        with tempfile.TemporaryDirectory() as d:
            cfg = build.netfx_config(Path(d))
            self.assertEqual(cfg.name, build.app_exe(Path(d)).name + ".config" if os.name == "nt"
                             else f"{build.NAME}.exe.config")
            node = ET.parse(cfg).getroot().find("runtime/loadFromRemoteSources")
            self.assertIsNotNone(node)
            self.assertEqual(node.get("enabled"), "true")


if __name__ == "__main__":
    unittest.main()

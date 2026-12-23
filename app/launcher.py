"""Easy Auto Research: the desktop app.

One window for someone who has never used a terminal:
  1. it checks what the workflow needs (Python 3.10+, Git, Claude Code) and, when one is missing,
     installs it from its official source when the user clicks "Install" (in a terminal window the
     user can watch, so every prompt and agreement is the user's own);
  2. it makes a new research project from the copy of the workflow it carries (tools/new_project.py),
     and can write the user's idea into 00_idea/idea.md;
  3. it lists the user's projects and opens each one's dashboard, Claude Code, or folder, and can
     update a project's workflow to the version this app carries (tools/update.py, preview first).

The page is served on 127.0.0.1 only, on a random port, and every request must carry a random token
that only the app's own window knows: another web page cannot make it run anything.

    python app/launcher.py                # from the repository: a window (pywebview), or the browser
    python app/launcher.py --no-window    # always the browser
    python app/launcher.py --selftest     # check the bundle and the server, print JSON, exit

The app keeps a short list of projects in its own folder (EAR_APP_HOME overrides it):
Windows %APPDATA%\\EasyAutoResearch, macOS ~/Library/Application Support/EasyAutoResearch,
elsewhere ~/.config/easy-auto-research. It never reads ~/.easy-auto-research (notification keys).
"""
from __future__ import annotations

import argparse
import atexit
import json
import os
import queue
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

APP_NAME = "Easy Auto Research"
REPO = "lijunqian0818-ai/Easy-auto-research"
MIN_PYTHON = (3, 10)
IS_WIN = os.name == "nt"
IS_MAC = sys.platform == "darwin"
NO_WINDOW = 0x08000000 if IS_WIN else 0          # CREATE_NO_WINDOW: a helper process shows no console
NEW_CONSOLE = 0x00000010 if IS_WIN else 0        # CREATE_NEW_CONSOLE: a terminal the user can watch

# Pages the app may open in the browser. Anything else asked for is refused.
SAFE_HOSTS = ("github.com", "www.python.org", "python.org", "git-scm.com", "code.claude.com", "claude.ai",
              "www.anthropic.com", "learn.microsoft.com", "apps.microsoft.com", "developer.apple.com", "brew.sh")


# ---------------------------------------------------------------- where things are

def bundle_root() -> Path:
    """The folder that holds launcher.html and template/ (PyInstaller unpacks to sys._MEIPASS)."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent


def template_root() -> Path:
    """The copy of the workflow new projects are made from: template/ in the app, the repository in development."""
    t = bundle_root() / "template"
    return t if (t / "tools" / "new_project.py").is_file() else Path(__file__).resolve().parent.parent


def app_version() -> str:
    """The version written at build time (template/.release), or "dev"."""
    try:
        v = (template_root() / ".release").read_text(encoding="utf-8").strip()
        return v if re.fullmatch(r"v?\d+(\.\d+){1,3}([-+][0-9A-Za-z.-]+)?", v) else "dev"
    except OSError:
        return "dev"


def app_home() -> Path:
    if os.environ.get("EAR_APP_HOME"):
        return Path(os.environ["EAR_APP_HOME"])
    if IS_WIN:
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "EasyAutoResearch"
    if IS_MAC:
        return Path.home() / "Library" / "Application Support" / "EasyAutoResearch"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "easy-auto-research"


# ---------------------------------------------------------------- the app's own settings

_LOCK = threading.Lock()


def default_lang() -> str:
    """Chinese when the computer's language is Chinese, else English."""
    try:
        if IS_WIN:
            import ctypes
            return "zh" if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x04 else "en"
        for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
            if os.environ.get(var):
                return "zh" if os.environ[var].lower().startswith("zh") else "en"
        if IS_MAC:
            out = subprocess.run(["defaults", "read", "-g", "AppleLanguages"], capture_output=True, text=True, timeout=5)
            first = re.search(r'"?([A-Za-z]{2,3})[-_"\s,]', out.stdout)  # the first language in the list decides
            return "zh" if first and first.group(1).lower() == "zh" else "en"
    except Exception:
        pass
    return "en"


def load_settings() -> dict:
    try:
        data = json.loads((app_home() / "app.json").read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError
    except (OSError, ValueError):
        data = {}
    recent = [r for r in data.get("recent", []) if isinstance(r, dict) and isinstance(r.get("path"), str)]
    lang = data.get("lang") if data.get("lang") in ("zh", "en") else default_lang()
    parent = data.get("parent") if isinstance(data.get("parent"), str) else ""
    return {"recent": recent[:30], "lang": lang, "parent": parent}


def save_settings(data: dict) -> None:
    home = app_home()
    home.mkdir(parents=True, exist_ok=True)
    tmp = home / f".app.json.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, home / "app.json")


def remember(path: Path) -> None:
    """Put a project at the top of the list."""
    with _LOCK:
        s = load_settings()
        key = os.path.normcase(str(path))
        s["recent"] = [{"path": str(path), "name": path.name, "opened": time.strftime("%Y-%m-%d %H:%M")}] + \
                      [r for r in s["recent"] if os.path.normcase(r["path"]) != key]
        s["recent"] = s["recent"][:30]
        save_settings(s)


def forget(path: str) -> None:
    with _LOCK:
        s = load_settings()
        key = os.path.normcase(path)
        s["recent"] = [r for r in s["recent"] if os.path.normcase(r["path"]) != key]
        save_settings(s)


def default_parent(lang: str) -> Path:
    docs = Path.home() / "Documents"
    base = docs if docs.is_dir() else Path.home()
    return base / ("研究项目" if lang == "zh" else "Research")


# ---------------------------------------------------------------- what the computer has

def _registry_path() -> str:
    """Windows: PATH as a new terminal would get it (the machine's, then the user's), so a program installed
    a minute ago is found without restarting the app."""
    import winreg
    parts = []
    for hive, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, "Environment")):
        try:
            with winreg.OpenKey(hive, key) as k:
                parts.append(os.path.expandvars(winreg.QueryValueEx(k, "Path")[0]))
        except OSError:
            pass
    return ";".join(p for p in parts if p)


def _login_shell_path() -> str:
    """macOS: an app started from the Dock gets a short PATH; ask the user's login shell for the real one."""
    shell = os.environ.get("SHELL") or "/bin/zsh"
    try:
        # markers: whatever the user's profile prints before the command must not become part of PATH
        out = subprocess.run([shell, "-lc", 'printf "__EAR__%s__EAR__" "$PATH"'], capture_output=True, text=True,
                             timeout=8, stdin=subprocess.DEVNULL)
        m = re.search(r"__EAR__(.*?)__EAR__", out.stdout, re.S)
        return m.group(1).strip() if out.returncode == 0 and m else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def fresh_env() -> dict:
    """The environment for the commands the app runs: a fresh PATH plus the places the official installers use."""
    env = dict(os.environ)
    home = Path.home()
    extra = [str(home / ".local" / "bin")]
    if IS_WIN:
        try:
            path = _registry_path() or env.get("PATH", "")
        except Exception:
            path = env.get("PATH", "")
    else:
        login = _login_shell_path() if IS_MAC else ""
        path = login or env.get("PATH", "")
        mac = ["/opt/homebrew/bin", "/usr/local/bin", "/Library/Frameworks/Python.framework/Versions/Current/bin"]
        if IS_MAC and not login:
            path = os.pathsep.join(mac + [path])  # the short GUI PATH starts with /usr/bin (Apple's old python3)
        extra += mac
    seen, parts = set(), []
    for p in path.split(os.pathsep) + extra:
        key = os.path.normcase(p.rstrip("\\/"))
        if p and key not in seen:
            seen.add(key)
            parts.append(p)
    env["PATH"] = os.pathsep.join(parts)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def _run(argv: list[str], env: dict, timeout: float = 20, cwd: str | None = None) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
                              timeout=timeout, cwd=cwd, creationflags=NO_WINDOW, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _mac_clt() -> bool:
    """Whether Apple's command line tools are installed. Without them /usr/bin/git and /usr/bin/python3 only
    pop up an install dialog, so they must not even be run."""
    r = _run(["xcode-select", "-p"], dict(os.environ), timeout=8)
    return bool(r and r.returncode == 0)


def python_version(exe: str, env: dict) -> tuple[int, int] | None:
    r = _run([exe, "-c", "import sys; print(sys.version_info[0], sys.version_info[1])"], env, timeout=20)
    if not r or r.returncode != 0:
        return None  # e.g. the Microsoft Store stand-in for python.exe, which only prints a hint
    m = re.fullmatch(r"(\d+) (\d+)", r.stdout.strip())
    return (int(m.group(1)), int(m.group(2))) if m else None


def windows_pythons() -> list[Path]:
    """Windows: python.exe in the places the official installer (and winget) put it, newest first."""
    out = []
    for base in (Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Python",
                 Path(os.environ.get("ProgramFiles", r"C:\Program Files"))):
        try:
            out += [d / "python.exe" for d in base.glob("Python3*") if (d / "python.exe").is_file()]
        except OSError:
            pass
    return sorted(out, key=lambda p: [int(x) for x in re.findall(r"\d+", p.parent.name)[:1] or [0]], reverse=True)


def mac_missing_certs(exe: str, ver: tuple[int, int], env: dict) -> str:
    """macOS: a python.org Python has no web certificates until its "Install Certificates.command" runs, and the
    workflow's tools that go online then fail. Returns that command's path when it still has to run, else ""."""
    if "/Library/Frameworks/Python.framework/" not in os.path.realpath(exe):
        return ""
    r = _run([exe, "-c", "import os, ssl; p = ssl.get_default_verify_paths(); "
                         "print(int(bool(p.cafile and os.path.isfile(p.cafile)) or "
                         "bool(p.capath and os.path.isdir(p.capath) and os.listdir(p.capath))))"], env, timeout=20)
    if not r or r.stdout.strip() != "0":
        return ""
    cmd = Path(f"/Applications/Python {ver[0]}.{ver[1]}/Install Certificates.command")
    return str(cmd) if cmd.is_file() else ""


def find_python(env: dict) -> dict:
    """The Python the workflow will use: the one its commands name ("python", else "python3"), as a new
    terminal finds it. On Windows, a Python that is installed but not on PATH is reported with its folder."""
    names = ["python", "python3"] if IS_WIN else ["python3", "python"]
    clt = _mac_clt() if IS_MAC else True
    too_old = None
    for name in names:
        exe = shutil.which(name, path=env["PATH"])
        if not exe or (IS_MAC and not clt and exe.startswith("/usr/bin/")):
            continue
        ver = python_version(exe, env)
        if ver and ver >= MIN_PYTHON:
            found = {"ok": True, "path": exe, "version": f"{ver[0]}.{ver[1]}"}
            certs = mac_missing_certs(exe, ver, env) if IS_MAC else ""
            if certs:
                return {**found, "ok": False, "state": "certs", "certs": certs}
            return found
        if ver:
            too_old = f"{ver[0]}.{ver[1]}"
    if IS_WIN:
        for exe in windows_pythons():
            ver = python_version(str(exe), env)
            if ver and ver >= MIN_PYTHON:
                return {"ok": False, "state": "not_on_path", "path": str(exe), "folder": str(exe.parent),
                        "version": f"{ver[0]}.{ver[1]}"}
    return {"ok": False, "state": "too_old" if too_old else "missing", "version": too_old or ""}


def usable_python(env: dict) -> str:
    """The Python to run the workflow's own tools with, or "": one that only lacks web certificates still works."""
    py = find_python(env)
    return py["path"] if py.get("ok") or py.get("state") == "certs" else ""


def find_git(env: dict) -> dict:
    if IS_MAC and not _mac_clt():
        exe = shutil.which("git", path=env["PATH"])
        if not exe or exe.startswith("/usr/bin/"):
            return {"ok": False, "state": "missing"}
    exe = shutil.which("git", path=env["PATH"])
    if not exe and IS_WIN:
        for c in (Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "cmd" / "git.exe",
                  Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Git" / "cmd" / "git.exe"):
            if c.is_file():
                exe = str(c)
                break
    r = _run([exe, "--version"], env, timeout=15) if exe else None
    if not r or r.returncode != 0:
        return {"ok": False, "state": "missing"}
    m = re.search(r"\d+(\.\d+)+", r.stdout)
    return {"ok": True, "path": exe, "version": m.group(0) if m else ""}


def claude_exe(env: dict) -> str:
    exe = shutil.which("claude", path=env["PATH"])
    if exe:
        return exe
    local = Path.home() / ".local" / "bin" / ("claude.exe" if IS_WIN else "claude")
    return str(local) if local.is_file() else ""


def find_claude(env: dict) -> dict:
    exe = claude_exe(env)
    r = _run([exe, "--version"], env, timeout=30) if exe else None
    if not r or r.returncode != 0:
        return {"ok": False, "state": "missing"}
    m = re.search(r"\d+(\.\d+)+", r.stdout)
    return {"ok": True, "path": exe, "version": m.group(0) if m else ""}


def check_env() -> dict:
    """Python, Git and Claude Code, each {"ok": bool, "state": ..., "version": ...}, checked side by side."""
    env = fresh_env()
    found: dict = {}
    jobs = {"python": find_python, "git": find_git, "claude": find_claude}

    def run(key):
        try:
            found[key] = jobs[key](env)
        except Exception as exc:  # a check that breaks must not take the page down
            found[key] = {"ok": False, "state": "error", "detail": str(exc)[:200]}

    threads = [threading.Thread(target=run, args=(k,)) for k in jobs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return found


# ---------------------------------------------------------------- terminals the user can watch
#
# Nothing taken from a path, a project name or the user goes into the text of a terminal script: such values
# reach the script through environment variables (EAR_*) and the working folder, so no quote in a folder
# name can end a string early.

_PS_QUOTES = "'\u2018\u2019\u201a\u201b"  # PowerShell ends a single-quoted string at any of these


def ps_quote(s: str) -> str:
    """A PowerShell single-quoted string: nothing inside is expanded (every kind of single quote is doubled)."""
    return "'" + re.sub(f"([{_PS_QUOTES}])", r"\1\1", s) + "'"


def applescript_quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def linux_terminal_argv(script: str) -> list[str]:
    for term in ("x-terminal-emulator", "gnome-terminal", "konsole", "xterm"):
        if shutil.which(term):
            run = ["sh", "-c", script + '; exec "${SHELL:-sh}"']
            return [term, "--"] + run if term == "gnome-terminal" else [term, "-e"] + run
    raise RuntimeError("no terminal")


def mac_command_file(script: str, env: dict, cwd: str | None, extra: dict) -> Path:
    """macOS: a .command file that Terminal opens (no Apple Events, so no Automation permission is needed).
    It sets the app's PATH and the EAR_* values, goes to `cwd`, and runs `script`."""
    run = app_home() / "run"
    run.mkdir(parents=True, exist_ok=True)
    for old in run.glob("*.command"):
        try:
            if time.time() - old.stat().st_mtime > 86400:
                old.unlink()
        except OSError:
            pass
    lines = ["#!/bin/zsh -l", f"export PATH={shlex.quote(env.get('PATH', ''))}"]
    lines += [f"export {k}={shlex.quote(v)}" for k, v in extra.items()]
    if cwd:
        lines.append(f"cd {shlex.quote(cwd)} || exit 1")
    lines.append(script)
    f = run / f"ear-{secrets.token_hex(6)}.command"
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")
    f.chmod(0o700)
    return f


def open_terminal(script: str, env: dict | None = None, cwd: str | None = None, extra: dict | None = None) -> None:
    """Open a new terminal window that runs `script` and stays open (PowerShell on Windows, Terminal on macOS).
    `extra` holds the EAR_* values the script reads. Raises RuntimeError when no window could be opened."""
    env = dict(env or fresh_env())
    extra = {k: str(v) for k, v in (extra or {}).items()}
    env.update(extra)
    if IS_MAC:
        f = mac_command_file(script, env, cwd, extra)
        r = _run(["/usr/bin/open", "-a", "Terminal", str(f)], env, timeout=30)
        if not r or r.returncode != 0:
            raise RuntimeError((r.stderr.strip() if r else "") or "Terminal did not open")
        return
    argv = ["powershell.exe", "-NoLogo", "-NoExit", "-Command", script] if IS_WIN else linux_terminal_argv(script)
    subprocess.Popen(argv, env=env, cwd=cwd, creationflags=NEW_CONSOLE,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


TEXT = {
    "zh": {
        "title": "Easy Auto Research：安装 {what}",
        "start": "正在从官方来源安装 {what}：{src}",
        "done": "结束后关掉这个窗口，回到 app 点“重新检查”。",
        "path_fix": "把 {folder} 加进你的 PATH（只改你自己的用户设置），新开的终端就能找到 python。",
        "certs": "给 Python 装上网站证书（python.org 版本需要这一步，否则联网的工具会报证书错误）。",
        "need_python": "先在“准备工作”里装好 Python。",
        "not_project": "这个文件夹不是用本工具建的研究项目（里面没有 CLAUDE.md 和 tools/dashboard.py）。",
        "no_folder": "找不到这个文件夹，可能已经被移动或删除了。",
        "no_name": "请给项目起个名字。",
        "bad_name": "项目名字只能是一个文件夹名，不能含有 / \\ : * ? \" < > | 这些字符，也不能是 . 或 ..。",
        "bad_code_lang": "主要编程语言只能是 Python、Rust、C++、Julia 或 R。",
        "bad_parent": "没法在这个位置建文件夹（{detail}）。请换一个位置，比如“文档”。",
        "busy": "这个项目正在创建，请稍等。",
        "failed": "没有建成：{detail}",
        "no_dashboard": "面板没有启动：{detail}",
        "timeout": "等了 25 秒还没启动",
        "no_claude": "还没装 Claude Code：先在“准备工作”里安装。",
        "claude_hint": "在这里和组长对话；新项目先写好 00_idea/idea.md，再输入 /kickoff。",
        "kickoff_hint": "已经替你输入了 /kickoff：按组长的提问回答即可。",
        "no_terminal": "没能打开终端窗口：{detail}",
        "update_slow": "更新没有在 5 分钟内完成。",
    },
    "en": {
        "title": "Easy Auto Research: installing {what}",
        "start": "Installing {what} from its official source: {src}",
        "done": "When it has finished, close this window and click \"Check again\" in the app.",
        "path_fix": "Adding {folder} to your PATH (your own user settings only), so a new terminal finds python.",
        "certs": "Installing web certificates for Python (the python.org version needs this, or the tools that go online fail with certificate errors).",
        "need_python": "Install Python first (see \"Before you start\").",
        "not_project": "This folder is not a research project made with this tool (it has no CLAUDE.md and tools/dashboard.py).",
        "no_folder": "This folder cannot be found; it may have been moved or deleted.",
        "no_name": "Give the project a name.",
        "bad_name": "The project name must be a single folder name, without / \\ : * ? \" < > |, and not . or ..",
        "bad_code_lang": "The main coding language must be Python, Rust, C++, Julia or R.",
        "bad_parent": "Cannot make a folder in this place ({detail}). Choose another place, such as Documents.",
        "busy": "This project is being created; please wait.",
        "failed": "Not created: {detail}",
        "no_dashboard": "The dashboard did not start: {detail}",
        "timeout": "it had not started after 25 seconds",
        "no_claude": "Claude Code is not installed yet: install it first (see \"Before you start\").",
        "claude_hint": "Talk to the lead here. In a new project, write 00_idea/idea.md first, then type /kickoff.",
        "kickoff_hint": "/kickoff has been typed for you: answer the lead's questions.",
        "no_terminal": "Could not open a terminal window: {detail}",
        "update_slow": "The update did not finish within 5 minutes.",
    },
}


def say(lang: str, key: str, **kw) -> str:
    return TEXT.get(lang, TEXT["en"])[key].format(**kw)


def install_plan(item: str, lang: str, env: dict, python: dict | None = None) -> dict:
    """How to install `item` ("python", "git", "claude"; "python_path" puts an installed Python on PATH,
    "python_certs" runs python.org's certificate step): {"terminal": script, "env": {EAR_*: value}} to run
    in a visible terminal, or {"url": page} to open when there is no safe way. {} when there is nothing to do."""
    has = lambda name: shutil.which(name, path=env["PATH"]) or ""
    what = {"python": "Python", "git": "Git", "claude": "Claude Code", "python_path": "Python", "python_certs": "Python"}[item]
    python = python or {}
    if IS_WIN:
        values = {"EAR_TITLE": say(lang, "title", what=what), "EAR_DONE": say(lang, "done")}
        head = ["$Host.UI.RawUI.WindowTitle = $env:EAR_TITLE"]
        tail = ["Write-Host ''", "Write-Host $env:EAR_DONE -ForegroundColor Green"]
        if item == "python_path":
            if not python.get("folder"):
                return {}
            values.update(EAR_MSG=say(lang, "path_fix", folder=python["folder"]), EAR_PY_DIR=python["folder"])
            body = ["Write-Host $env:EAR_MSG",
                    # keep the user's Path as REG_EXPAND_SZ with its %VARIABLES% unexpanded
                    "$k = Get-Item -LiteralPath 'HKCU:\\Environment'",
                    "$raw = [string]$k.GetValue('Path', '', [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)",
                    "$parts = @($raw -split ';' | Where-Object { $_ })",
                    "if ($parts -notcontains $env:EAR_PY_DIR) {"
                    " $new = (@($env:EAR_PY_DIR, (Join-Path $env:EAR_PY_DIR 'Scripts')) + $parts) -join ';';"
                    " Set-ItemProperty -LiteralPath 'HKCU:\\Environment' -Name Path -Value $new -Type ExpandString;"
                    " [Environment]::SetEnvironmentVariable('EAR_REFRESH', '1', 'User');"  # tells Windows the variables changed
                    " [Environment]::SetEnvironmentVariable('EAR_REFRESH', $null, 'User') }"]
        elif item == "python_certs":
            return {}
        elif item == "claude":
            src = "https://claude.ai/install.ps1"
            values["EAR_MSG"] = say(lang, "start", what=what, src=src)
            body = ["Write-Host $env:EAR_MSG", f"irm {src} | iex"]
        else:
            if not has("winget"):
                return {"url": {"python": "https://www.python.org/downloads/windows/",
                                "git": "https://git-scm.com/downloads/win"}[item]}
            src = "winget install -e --id {} --source winget".format({"python": "Python.Python.3.12", "git": "Git.Git"}[item])
            values["EAR_MSG"] = say(lang, "start", what=what, src=src)
            body = ["Write-Host $env:EAR_MSG", src]
        return {"terminal": "; ".join(head + body + tail), "env": values}
    if IS_MAC:
        values = {"EAR_TITLE": say(lang, "title", what=what), "EAR_DONE": say(lang, "done")}
        head = ['printf "%s\\n\\n" "$EAR_TITLE"']
        tail = ["echo", 'echo "$EAR_DONE"', "exec /bin/zsh -l"]  # leave a shell, so the window stays open
        if item == "claude":
            src = "https://claude.ai/install.sh"
            values["EAR_MSG"] = say(lang, "start", what=what, src=src)
            body = ['echo "$EAR_MSG"', f"curl -fsSL {src} | bash"]
        elif item == "git":
            values["EAR_MSG"] = say(lang, "start", what=what, src="xcode-select --install (Apple)")
            body = ['echo "$EAR_MSG"', "xcode-select --install"]
        elif item == "python" and has("brew"):
            # "python" (not python@3.12): only the default formula links the plain python3 command
            values.update(EAR_MSG=say(lang, "start", what=what, src="brew install python"), EAR_BREW=has("brew"))
            body = ['echo "$EAR_MSG"', '"$EAR_BREW" install python']
        elif item == "python_certs":
            if not python.get("certs"):
                return {}
            values.update(EAR_MSG=say(lang, "certs"), EAR_CERTS=python["certs"])
            body = ['echo "$EAR_MSG"', '"$EAR_CERTS"']
        elif item == "python":
            return {"url": "https://www.python.org/downloads/macos/"}
        else:
            return {}
        return {"terminal": "; ".join(head + body + tail), "env": values}
    return {"url": {"python": "https://www.python.org/downloads/", "git": "https://git-scm.com/downloads/linux",
                    "claude": "https://code.claude.com/docs/en/setup"}.get(item, "https://www.python.org/downloads/")}


# ---------------------------------------------------------------- projects

def looks_like_project(path: Path) -> bool:
    return (path / "CLAUDE.md").is_file() and (path / "tools" / "dashboard.py").is_file()


def clean_path(text: str) -> str:
    """A path as typed or pasted: spaces around it and the quotes Explorer's "Copy as path" adds are dropped."""
    s = str(text).strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        s = s[1:-1].strip()
    return s


def bad_name(name: str) -> bool:
    """Whether a project name is not one plain folder name (no separators, drive, . or .., or Windows-forbidden characters)."""
    if name in (".", "..") or re.search(r'[\\/:*?"<>|\x00-\x1f]', name):
        return True
    p = Path(name)
    return bool(p.drive or p.anchor) or len(p.parts) != 1


def write_idea(project: Path, idea: str) -> None:
    """Put the user's words under the first question of 00_idea/idea.md, keeping the rest of the template."""
    idea = idea.strip()
    if not idea:
        return
    f = project / "00_idea" / "idea.md"
    try:
        text = f.read_text(encoding="utf-8")
    except OSError:
        text = ""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if re.match(r"##\s*1[.．、]", line):
            lines[i + 1:i + 1] = ["", idea]
            break
    else:
        lines += ["", idea]
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("\n".join(lines).rstrip("\n") + "\n", encoding="utf-8")


_CREATING: set = set()

# The main languages a project's experiment code can be written in (team.json "code_language"; the same keys as
# tools/team_config.py, which the app's own copy of the workflow checks again).
CODE_LANGS = ("python", "rust", "cpp", "julia", "r")


def create_project(name: str, parent: str, lang: str, idea: str = "", team_lang: str = "", code_lang: str = "") -> dict:
    """Make a new project with the workflow's own tools/new_project.py (run by the user's Python, the one the
    project will use). `lang` is the app's language for messages; `team_lang` is the language the team will speak
    in the project (default: `lang`); `code_lang` the main language of its experiment code (one of CODE_LANGS;
    empty means python). {"ok": True, "path": ...} or {"ok": False, "error": plain sentence}."""
    name = name.strip()
    team_lang = team_lang if team_lang in ("zh", "en") else lang
    code_lang = code_lang or "python"
    if not name:
        return {"ok": False, "error": say(lang, "no_name")}
    if bad_name(name):
        return {"ok": False, "error": say(lang, "bad_name")}
    if code_lang not in CODE_LANGS:
        return {"ok": False, "error": say(lang, "bad_code_lang")}
    env = fresh_env()
    py = usable_python(env)
    if not py:
        return {"ok": False, "error": say(lang, "need_python")}
    base = Path(clean_path(parent) or default_parent(lang)).expanduser()
    dest = base / name
    key = os.path.normcase(str(dest))
    with _LOCK:
        if key in _CREATING:
            return {"ok": False, "error": say(lang, "busy")}
        _CREATING.add(key)
    try:
        try:
            base.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return {"ok": False, "error": say(lang, "bad_parent", detail=exc.strerror or str(exc))}
        # -B: the user's Python must not leave __pycache__ inside the installed app
        r = _run([py, "-B", str(template_root() / "tools" / "new_project.py"), str(dest), "--lang", team_lang,
                  "--code-lang", code_lang], env, timeout=120)
        if not r or r.returncode != 0:
            err = (r.stderr or r.stdout).strip().splitlines() if r else []
            return {"ok": False, "error": err[-1] if err else say(lang, "failed", detail="new_project.py")}
        write_idea(dest, idea)
    finally:
        with _LOCK:
            _CREATING.discard(key)
    remember(dest)
    with _LOCK:
        s = load_settings()
        s["parent"] = str(base)
        save_settings(s)
    return {"ok": True, "path": str(dest), "name": dest.name}


_DASHBOARDS: dict[str, tuple[subprocess.Popen, str]] = {}


def start_dashboard(project: Path, lang: str) -> dict:
    """Start the project's own dashboard with the user's Python, or reuse the one this app started.
    {"ok": True, "url": ...} or {"ok": False, "error": ...}."""
    key = os.path.normcase(str(project))
    old = _DASHBOARDS.get(key)
    if old and old[0].poll() is None:
        return {"ok": True, "url": old[1]}
    env = fresh_env()
    py = usable_python(env)
    if not py:
        return {"ok": False, "error": say(lang, "need_python")}
    proc = subprocess.Popen([py, "tools/dashboard.py"], cwd=str(project), env=env, creationflags=NO_WINDOW,
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace")
    lines: queue.Queue = queue.Queue()

    def pump():
        for line in proc.stdout:
            lines.put(line)
        lines.put(None)

    threading.Thread(target=pump, daemon=True).start()
    seen, deadline = [], time.time() + 25
    while time.time() < deadline:
        try:
            line = lines.get(timeout=0.5)
        except queue.Empty:
            continue
        if line is None:
            break
        seen.append(line.strip())
        m = re.search(r"http://127\.0\.0\.1:\d+", line)
        if m:
            if proc.poll() is None:
                _DASHBOARDS[key] = (proc, m.group(0))
            return {"ok": True, "url": m.group(0)}  # a dashboard that was already running says where it is, then exits
    proc.kill()
    return {"ok": False, "error": say(lang, "no_dashboard", detail=(" ".join(seen[-3:]) or say(lang, "timeout"))[:300])}


def stop_dashboard(project: Path) -> None:
    old = _DASHBOARDS.pop(os.path.normcase(str(project)), None)
    if old and old[0].poll() is None:
        old[0].terminate()
        try:
            old[0].wait(timeout=5)
        except subprocess.TimeoutExpired:
            old[0].kill()


def stop_dashboards() -> None:
    for proc, _ in list(_DASHBOARDS.values()):
        if proc.poll() is None:
            proc.terminate()


def dashboards_running() -> bool:
    return any(proc.poll() is None for proc, _ in list(_DASHBOARDS.values()))


def open_claude(project: Path, lang: str, kickoff: bool = False) -> dict:
    """Open Claude Code in the project folder, in a new terminal window (with /kickoff as its first message)."""
    env = fresh_env()
    exe = claude_exe(env)
    if not exe:
        return {"ok": False, "error": say(lang, "no_claude")}
    values = {"EAR_TITLE": f"{project.name} - Claude Code", "EAR_CLAUDE": exe,
              "EAR_HINT": say(lang, "kickoff_hint" if kickoff else "claude_hint")}
    if IS_WIN:
        script = "; ".join(["$Host.UI.RawUI.WindowTitle = $env:EAR_TITLE", "Write-Host $env:EAR_HINT -ForegroundColor Cyan",
                            "& $env:EAR_CLAUDE" + (" '/kickoff'" if kickoff else "")])
    else:
        script = 'echo "$EAR_HINT"; "$EAR_CLAUDE"' + (" /kickoff" if kickoff else "")
    try:
        open_terminal(script, env, cwd=str(project), extra=values)
    except (OSError, RuntimeError) as exc:
        return {"ok": False, "error": say(lang, "no_terminal", detail=str(exc)[:200])}
    return {"ok": True}


def open_folder(path: Path) -> None:
    if IS_WIN:
        os.startfile(str(path))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["open" if IS_MAC else "xdg-open", str(path)])


def update_project(project: Path, lang: str, yes: bool) -> dict:
    """Preview (or, with yes, apply) bringing the project's workflow to the version this app carries."""
    env = fresh_env()
    py = usable_python(env)
    if not py:
        return {"ok": False, "error": say(lang, "need_python")}
    tpl = template_root()
    script = project / "tools" / "update.py"
    if not script.is_file():
        script = tpl / "tools" / "update.py"  # a project older than update.py: use the app's copy
    argv = [py, "-B", str(script), "--from", str(tpl), "--project", str(project), "--lang", lang]
    if yes:
        stop_dashboard(project)  # its code is about to change; the next "Open dashboard" starts the new one
    r = _run(argv + (["--yes"] if yes else []), env, timeout=300, cwd=str(project))
    if not r:
        return {"ok": False, "error": say(lang, "update_slow")}
    text = r.stdout + ("\n" + r.stderr if r.stderr.strip() else "")
    # the preview ends by telling a terminal user to run it again with --yes: in the app, that is the button
    text = "\n".join(line for line in text.splitlines() if "--yes" not in line).strip()
    out = {"ok": r.returncode == 0, "text": text[-8000:]}
    if not yes and out["ok"]:
        j = _run(argv + ["--json"], env, timeout=300, cwd=str(project))
        try:
            out["up_to_date"] = bool(json.loads(j.stdout).get("up_to_date")) if j and j.returncode == 0 else False
        except ValueError:
            out["up_to_date"] = False
    return out


# ---------------------------------------------------------------- newer app on GitHub

_LATEST: dict = {}


def check_latest() -> None:
    """Read the newest release's tag (one GET to api.github.com, nothing about the user is sent)."""
    try:
        req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/releases/latest",
                                     headers={"Accept": "application/vnd.github+json", "User-Agent": "easy-auto-research-app"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        tag = str(data.get("tag_name", ""))
        if re.fullmatch(r"v?\d+(\.\d+){1,3}", tag):
            _LATEST.update({"tag": tag, "url": f"https://github.com/{REPO}/releases/latest"})
    except Exception:
        pass


def _parts(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v.split("-")[0].split("+")[0]))


def newer_app() -> dict:
    cur = app_version()
    tag = _LATEST.get("tag", "")
    if cur == "dev" or not tag or _parts(tag) <= _parts(cur):
        return {}
    return dict(_LATEST)


# ---------------------------------------------------------------- the page and its API

WINDOW = None  # the pywebview window, when there is one


def pick_folder() -> str:
    if WINDOW is None:
        return ""
    import webview
    kind = getattr(getattr(webview, "FileDialog", None), "FOLDER", None) or webview.FOLDER_DIALOG
    got = WINDOW.create_file_dialog(kind)
    return str(got[0]) if got else ""


NO_OPEN = False  # --no-open: print addresses instead of opening a browser (development and tests)


def open_page(url: str) -> None:
    if NO_OPEN:
        print(f"open: {url}", flush=True)
    else:
        webbrowser.open(url)


def show_url(url: str, title: str) -> None:
    if NO_OPEN:
        print(f"open: {url}", flush=True)
    elif WINDOW is not None:
        import webview
        webview.create_window(title, url, width=1240, height=860, min_size=(720, 520))
    else:
        webbrowser.open(url)


def safe_url(url: str) -> bool:
    """An https page on one of SAFE_HOSTS, written plainly: no backslash, space, user name or port, which
    browsers and Python can read differently."""
    if not url or re.search(r"[\\\s\x00-\x1f]", url):
        return False
    try:
        u = urllib.parse.urlsplit(url)
        port = u.port
    except ValueError:
        return False
    return u.scheme == "https" and u.hostname in SAFE_HOSTS and "@" not in u.netloc and port is None


def state() -> dict:
    s = load_settings()
    projects = []
    for r in s["recent"]:
        p = Path(r["path"])
        projects.append({**r, "exists": p.is_dir(), "project": looks_like_project(p),
                         "dashboard": os.path.normcase(r["path"]) in _DASHBOARDS
                         and _DASHBOARDS[os.path.normcase(r["path"])][0].poll() is None})
    return {"app": APP_NAME, "version": app_version(), "os": "windows" if IS_WIN else "mac" if IS_MAC else "linux",
            "lang": s["lang"], "parent": s["parent"] or str(default_parent(s["lang"])), "projects": projects,
            "window": WINDOW is not None, "newer": newer_app(), "repo": REPO}


class Handler(BaseHTTPRequestHandler):
    token = ""
    idle = [0]  # seconds of the app's own run time without a sign of the page (sleep does not count)

    def log_message(self, *args):
        pass

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' data:")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, code: int = 200) -> None:
        self._send(code, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _route(self) -> str:
        """The path asked for, or "" when the request is not for the app's own page: the right Host (no DNS
        rebinding), a plain "/..." target (not "http://host/..."), and the secret token for anything but "/"."""
        host = self.headers.get("Host", "")
        if host not in (f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"):
            return ""
        if not self.path.startswith("/") or self.path.startswith("//"):
            return ""
        path = urllib.parse.urlsplit(self.path).path
        if path == "/":
            return path
        return path if secrets.compare_digest(self.headers.get("X-App-Token", ""), self.token) else ""

    def do_GET(self):
        path = self._route()
        if not path:
            return self._send(403, b"forbidden", "text/plain")
        if path == "/":
            return self._send(200, (bundle_root() / "launcher.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/api/state":
            Handler.idle[0] = 0
            return self._json(state())
        if path == "/api/env":
            return self._json(check_env())
        if path == "/api/ping":
            Handler.idle[0] = 0
            return self._json({"ok": True})
        self._send(404, b"not found", "text/plain")

    def do_POST(self):
        path = self._route()
        if not path or path == "/" or self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            return self._send(403, b"forbidden", "text/plain")
        try:
            n = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(min(n, 200_000)).decode("utf-8") or "{}") if n else {}
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self._json({"ok": False, "error": "bad request"}, 400)
        lang = load_settings()["lang"]
        try:
            return self._json(self.action(path, body, lang))
        except RuntimeError as exc:  # a plain refusal (not a project, folder gone): an answer, not a failure
            return self._json({"ok": False, "error": str(exc)[:300]})
        except Exception as exc:  # one plain line for the page, never a traceback
            return self._json({"ok": False, "error": str(exc)[:300]}, 500)

    def action(self, path: str, body: dict, lang: str) -> dict:
        def project() -> Path:
            p = Path(clean_path(body.get("path", ""))).expanduser()
            if not p.is_dir():
                raise RuntimeError(say(lang, "no_folder"))
            if not looks_like_project(p):
                raise RuntimeError(say(lang, "not_project"))
            return p

        if path == "/api/lang":
            with _LOCK:
                s = load_settings()
                s["lang"] = "en" if body.get("lang") == "en" else "zh"
                save_settings(s)
            return {"ok": True}
        if path == "/api/install":
            item = body.get("item")
            if item not in ("python", "git", "claude", "python_path", "python_certs"):
                return {"ok": False, "error": "unknown item"}
            env = fresh_env()
            plan = install_plan(item, lang, env, find_python(env) if item.startswith("python_") else None)
            if plan.get("terminal"):
                try:
                    open_terminal(plan["terminal"], env, extra=plan.get("env"))
                except (OSError, RuntimeError) as exc:
                    return {"ok": False, "error": say(lang, "no_terminal", detail=str(exc)[:200])}
                return {"ok": True, "how": "terminal"}
            if plan.get("url"):
                open_page(plan["url"])
                return {"ok": True, "how": "url", "url": plan["url"]}
            return {"ok": False, "error": "nothing to do"}
        if path == "/api/new":
            code = body.get("code_lang")  # missing (or not text) means python; an unknown name is refused
            return create_project(str(body.get("name", "")), str(body.get("parent", "")), lang,
                                  str(body.get("idea", ""))[:20000], team_lang=str(body.get("lang", "")),
                                  code_lang=code if isinstance(code, str) else "")
        if path == "/api/add":
            p = project()
            remember(p)
            return {"ok": True, "path": str(p)}
        if path == "/api/forget":
            forget(str(body.get("path", "")))
            return {"ok": True}
        if path == "/api/pick":
            return {"ok": True, "path": pick_folder()}
        if path == "/api/dashboard":
            p = project()
            r = start_dashboard(p, lang)
            if r.get("ok"):
                remember(p)
                show_url(r["url"], p.name)
            return r
        if path == "/api/claude":
            p = project()
            remember(p)
            return open_claude(p, lang, kickoff=bool(body.get("kickoff")))
        if path == "/api/folder":
            p = Path(clean_path(body.get("path", ""))).expanduser()
            if not p.is_dir():
                raise RuntimeError(say(lang, "no_folder"))
            open_folder(p)
            return {"ok": True}
        if path == "/api/update":
            return update_project(project(), lang, bool(body.get("yes")))
        if path == "/api/url":
            url = str(body.get("url", ""))
            if not safe_url(url):
                return {"ok": False, "error": "refused"}
            u = urllib.parse.urlsplit(url)
            open_page(urllib.parse.urlunsplit(("https", u.hostname, u.path, u.query, u.fragment)))
            return {"ok": True}
        return {"ok": False, "error": "unknown action"}


def make_server(port: int = 0) -> tuple[ThreadingHTTPServer, str]:
    Handler.token = secrets.token_urlsafe(24)
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server, f"http://127.0.0.1:{server.server_port}/#t={Handler.token}"


def selftest(out_file: str = "") -> int:
    """Check that the bundle is complete and the server answers; print what was found."""
    out = {"version": app_version(), "template": str(template_root()),
           "new_project": (template_root() / "tools" / "new_project.py").is_file(),
           "claude_md": (template_root() / "CLAUDE.md").is_file(),
           "page": (bundle_root() / "launcher.html").is_file()}
    server, url = make_server()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = server.server_port
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/ping", headers={"X-App-Token": Handler.token})
        out["server"] = json.loads(urllib.request.urlopen(req, timeout=10).read().decode()).get("ok", False)
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=10)
            out["token_enforced"] = False
        except urllib.error.HTTPError as exc:
            out["token_enforced"] = exc.code == 403
        # a request line naming a full address ("GET http://...") must not get past the token either
        import socket
        with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
            sock.sendall(f"GET http://127.0.0.1:{port}/api/ping HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                         f"Connection: close\r\n\r\n".encode())
            first = sock.recv(64).decode("latin-1")
        out["token_enforced"] = out["token_enforced"] and " 403 " in first
        try:
            import webview  # noqa: F401
            out["webview"] = True
        except Exception:
            out["webview"] = False
    finally:
        server.shutdown()
        server.server_close()
    text = json.dumps(out, ensure_ascii=False)
    if out_file:  # a windowed app has no console to print to
        Path(out_file).write_text(text, encoding="utf-8")
    elif sys.stdout is not None:
        print(text)
    ok = all(out[k] for k in ("new_project", "claude_md", "page", "server", "token_enforced"))
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    global WINDOW, NO_OPEN
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-window", action="store_true", help="use the browser instead of the app's own window")
    ap.add_argument("--selftest", action="store_true", help="check the bundle and the server, print JSON, exit")
    ap.add_argument("--out", default="", help="with --selftest: write the JSON to this file")
    ap.add_argument("--no-open", action="store_true", help="(for development) print the address instead of opening anything")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest(args.out)
    server, url = make_server()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    threading.Thread(target=check_latest, daemon=True).start()
    atexit.register(stop_dashboards)  # also when macOS quits the app with Cmd+Q, past webview.start()
    try:
        if args.no_open:
            NO_OPEN = True
            print(url, flush=True)
        elif not args.no_window and webview2_ok():
            try:
                import webview
                WINDOW = webview.create_window(APP_NAME, url, width=1080, height=820, min_size=(720, 560))
                WINDOW.events.closed += stop_dashboards
                webview.start()
                return 0
            except Exception:
                WINDOW = None  # no WebView2 / WebKit: fall back to the browser
                webbrowser.open(url)
        else:
            webbrowser.open(url)
        # The browser page pings every few seconds. When it has been gone for 90 seconds of the app's own run time
        # (time asleep does not count) and no dashboard this app started is still open, the app ends.
        while Handler.idle[0] < 90 or dashboards_running():
            time.sleep(5)
            Handler.idle[0] += 5
        return 0
    finally:
        stop_dashboards()
        server.shutdown()


def webview2_ok() -> bool:
    """Windows: whether the Edge WebView2 runtime is there. Without it pywebview silently uses Internet Explorer's
    engine, which cannot run the page, so the app uses the browser instead. Elsewhere: True."""
    if not IS_WIN:
        return True
    import winreg
    guid = r"{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for hive, key in ((winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{guid}"),
                      (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{guid}"),
                      (winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\EdgeUpdate\Clients\{guid}")):
        try:
            with winreg.OpenKey(hive, key) as k:
                version = str(winreg.QueryValueEx(k, "pv")[0])
            if version and version != "0.0.0.0":
                return True
        except OSError:
            pass
    return False


if __name__ == "__main__":
    sys.exit(main())

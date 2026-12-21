#!/usr/bin/env python3
"""Local dashboard for the research team.

Start it from the project root (or double-click 启动面板.bat):
    python tools/dashboard.py            # then open http://127.0.0.1:8765
    python tools/dashboard.py --open     # also opens the browser

It shows which stage the project is in, what the lead and each subagent are doing,
calls to the outside reviewers, things waiting for you, and lets you edit 00_idea/idea.md.
Beside your own words it shows what the lead made of them (00_idea/research_question.md and
00_idea/target_paper.md, read only). More pages let you choose the line-up (lead and outside
reviewers), equip skills, switch compute devices on or off, and see the save points (experiment
runs that can be continued, and snapshots of the whole project made by tools/savepoint.py).
The Results page shows the lead's plain story of the research (BOARD.json) and what has been used so far;
the Notifications page holds this project's notification switches and the phone channels.

The page only talks to this computer (127.0.0.1). The only files it can change are
00_idea/idea.md and team.json (the team's settings, see tools/team_config.py); choosing
another lead also runs tools/adapt.py, which writes that lead's generated files. It can
also add a save point (one zip in .savepoints/); it never restores one. Phone-notification
settings are saved by tools/notify.py in a file outside the project.
It can show project files read only (text and pictures; never settings, keys or .git).
Activity comes from .dashboard/events.jsonl, written by tools/dashboard_hook.py and
tools/ask_reviewer.py. What the computer has comes from tools/inventory.py. The newer pages
use tools/board.py, ledger.py, skills.py and notify.py; when one of them is missing or
fails, only its part of the page stays empty.

One dashboard per port: if the port already serves this project, the command just says so
(and opens it with --open); if it serves another project, this one starts on the next free port.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import math
import os
import re
import socket
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import adapt
import i18n
import inventory
import savepoint
import team_config

try:
    from board import status_rows  # the stage table of STATUS.md, read without a pattern that can hang
except Exception:  # board.py missing or broken: the same reading, here
    def status_rows(text: str) -> list[tuple[int, str, str, str]]:
        rows = []
        for line in text.splitlines():
            line = line.strip()
            cells = [c.strip() for c in line[1:-1].split("|")] if len(line) > 1 and line[0] == line[-1] == "|" else []
            if len(cells) == 3 and cells[1] and re.match(r"\d\s+\S", cells[0]):
                rows.append((int(cells[0][0]), cells[0][1:].strip(), cells[1], cells[2]))
        return rows

ROOT = Path(__file__).resolve().parent.parent
EVENTS: Path | None = None  # None: ROOT/.dashboard/events.jsonl (tests may point it elsewhere)
IDEA: Path | None = None    # None: ROOT/00_idea/idea.md
PAGE = Path(__file__).resolve().parent / "dashboard.html"
PORT = 8765
PORT_TRIES = 20
# the refined idea lives in these files; the page shows them beside the user's own words
BRIEF = {"idea": "00_idea/idea.md", "question": "00_idea/research_question.md", "target": "00_idea/target_paper.md"}
# what the read-only file viewer may show
TEXT_TYPES = {".md", ".txt", ".tex", ".bib", ".json", ".jsonl", ".csv", ".tsv", ".py", ".log", ".yaml", ".yml"}
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif"}
TEXT_MAX = 400 * 1024
IMAGE_MAX = 5 * 1024 * 1024
HIDDEN_DIRS = {".git", ".dashboard", ".savepoints"}
# settings.json: Claude Code's permissions; .mcp.json: connector settings, which often hold tokens
SECRET_NAMES = {"team.json", "settings.json", "settings.local.json", ".mcp.json", "credentials.json", "kaggle.json"}
# file names (before the first dot) that usually hold keys or passwords, whatever their type
SECRET_STEMS = {"secret", "secrets", "credential", "credentials", "token", "tokens", "password", "passwords",
                "apikey", "apikeys", "api_key", "api_keys", "api-key", "api-keys", "netrc", "npmrc", "pypirc"}
SECRET_PREFIXES = ("client_secret", "service_account", "service-account")
# Answers are data, never pages: a browser must not run them, and no other site may show them in a frame.
DATA_CSP = "default-src 'none'; sandbox"
PAGE_CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self'; "
            "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
LEDGER_HUNG_S = 600  # a count still running after this long is given up (shown as such) and tried again later
DEVICE_NAMES = {"con", "prn", "aux", "nul", "conin$", "conout$", *(f"com{i}" for i in range(10)), *(f"lpt{i}" for i in range(10))}
LEDGER_EVERY_S = 60
NOTIFY_EVERY_S = 30

TEXT = {
    "zh": {
        "started": "研究团队面板已启动：{url}   （关闭这个窗口即可停止）",
        "running": "这个项目的面板已经在运行：{url}",
        "moved_other": "端口 {port} 已经在显示另一个项目（{other}）的面板，所以这个项目的面板改用：{url}",
        "moved": "端口 {port} 被别的程序占用了，所以这个项目的面板改用：{url}",
        "busy": "端口 {first} 到 {last} 都被占用了。请关掉不用的面板窗口，或者用 --port 指定别的端口。",
        "bad_port": "端口 {port} 不对：请写 1 到 65535 之间的整数。",
        "hooks_moved": "这个项目的文件夹被移动或复制过，已经重新生成组长的设置文件，让活动记录写进这个文件夹。",
        "bad_path": "这个文件路径不对：只能查看项目文件夹里的文件。",
        "forbidden": "这个文件不能在面板里查看（它是设置、密钥或内部记录）。",
        "not_found": "找不到这个文件。",
        "bad_type": "面板只能显示文字文件和 PNG、JPG、GIF 图片。",
        "too_big": "这张图片超过 5 MB，太大了，没法在面板里显示。",
        "unreadable": "这个文件暂时读不了（可能正被别的程序占用），稍后再试。",
        "idea_unreadable": "暂时读不到 idea.md（可能正被别的程序占用），面板会自动再试。",
        "server_error": "面板读取数据时出了错，几秒后会自动再试。",
        "bad_request": "请求的内容不对。",
        "no_tool": "这部分用到的 tools/{name}.py 没有找到或出了错；面板的其他部分不受影响。",
        "tool_error": "tools/{name}.py 出了错（{what}），这部分暂时是空的。",
        "scan_failed": "统计用量时出了错（{what}），一分钟后再试。",
        "scan_slow": "统计用量花的时间太长，已经放弃这一次，一分钟后再试；这里显示的是上一次的结果。",
        "notify_failed": "没有保存：通知设置写不进去。",
        "test_failed": "发送测试消息时出了错。",
        "code_label": "实验代码语言：{name}",
        "code_missing": "这台电脑上没有找到 {what}",
        "code_off_path": "{versions}；不在 PATH 上（{path}）",
        "code_path_fix": "找到了，但终端里直接输入命令还用不了：把 {folder} 加进 PATH，或者重新打开终端和 Claude Code 再试。",
        "code_fix_rust": "从官方安装程序 https://rustup.rs 安装 Rust（自带 cargo）。",
        "code_gnu_path": "{versions}；项目路径里有非英文字符，这个工具链（{host}）的链接器写不进去，cargo build 会失败",
        "code_gnu_fix": "在 experiments/.cargo/config.toml 里写 [build] target-dir = \"C:/cargo-target/{name}\"（任何只含英文字符的文件夹都行），或者把项目放到只含英文字符的路径下。",
        "code_fix_cpp": "安装一个 C++ 编译器（Windows：Visual Studio 生成工具或 MinGW-w64；macOS：xcode-select --install；Linux：g++）和 CMake（https://cmake.org/download/）。",
        "code_fix_julia": "从官方网站 https://julialang.org/downloads/ 安装 Julia。",
        "code_fix_r": "从官方网站 https://www.r-project.org/ 安装 R；Windows 上还要把 R 的 bin 文件夹加进 PATH。",
        "code_fix_tail": "团队不会自己安装系统软件。装好后重新打开 Claude Code，面板一分钟内会重新检测；也可以在面板里把实验代码语言换成已经装好的语言。",
    },
    "en": {
        "started": "Research team dashboard started: {url}   (close this window to stop it)",
        "running": "This project's dashboard is already running: {url}",
        "moved_other": "Port {port} already shows the dashboard of another project ({other}), so this project's dashboard uses: {url}",
        "moved": "Port {port} is used by another program, so this project's dashboard uses: {url}",
        "busy": "Ports {first} to {last} are all in use. Close dashboard windows you do not need, or choose another port with --port.",
        "bad_port": "Port {port} is not valid: write a whole number from 1 to 65535.",
        "hooks_moved": "This project's folder was moved or copied, so the lead's settings files were written again to record activity in this folder.",
        "bad_path": "This file path is not valid: only files inside the project folder can be viewed.",
        "forbidden": "This file cannot be viewed in the dashboard (it holds settings, keys or internal records).",
        "not_found": "This file does not exist.",
        "bad_type": "The dashboard can only show text files and PNG, JPG or GIF pictures.",
        "too_big": "This picture is larger than 5 MB, too large to show in the dashboard.",
        "unreadable": "This file cannot be read just now (another program may be using it). Try again later.",
        "idea_unreadable": "idea.md cannot be read just now (another program may be using it). The dashboard will try again.",
        "server_error": "The dashboard ran into an error while reading its data. It will try again in a few seconds.",
        "bad_request": "The request is not valid.",
        "no_tool": "tools/{name}.py, which this part uses, is missing or failed; the rest of the dashboard is not affected.",
        "tool_error": "tools/{name}.py ran into an error ({what}); this part is empty for now.",
        "scan_failed": "Counting the usage failed ({what}); it will try again in a minute.",
        "scan_slow": "Counting the usage took too long and was given up; it will try again in a minute. This shows the last count.",
        "notify_failed": "Not saved: the notification settings could not be written.",
        "test_failed": "Sending the test message failed.",
        "code_label": "Experiment code language: {name}",
        "code_missing": "Not found on this computer: {what}",
        "code_off_path": "{versions}; not on PATH ({path})",
        "code_path_fix": "Found, but a terminal cannot run it by name yet: add {folder} to PATH, or open the terminal and Claude Code again and retry.",
        "code_fix_rust": "Install Rust (it comes with cargo) with the official installer at https://rustup.rs.",
        "code_gnu_path": "{versions}; the project path has non-English letters, which the linker of this toolchain ({host}) cannot write to, so cargo build fails",
        "code_gnu_fix": "Put [build] target-dir = \"C:/cargo-target/{name}\" (any folder whose path has only English letters) in experiments/.cargo/config.toml, or move the project to a path with only English letters.",
        "code_fix_cpp": "Install a C++ compiler (Windows: Visual Studio Build Tools or MinGW-w64; macOS: xcode-select --install; Linux: g++) and CMake (https://cmake.org/download/).",
        "code_fix_julia": "Install Julia from the official site, https://julialang.org/downloads/.",
        "code_fix_r": "Install R from the official site, https://www.r-project.org/; on Windows also add R's bin folder to PATH.",
        "code_fix_tail": "The team does not install system software itself. Once it is installed, open Claude Code again; the dashboard looks again within a minute. Or switch the experiment code language on the dashboard to one that is installed.",
    },
}


def say(key: str, lang: str = "zh", **parts) -> str:
    return TEXT["en" if lang == "en" else "zh"][key].format(**parts)


def team_lang() -> str:
    try:
        return "en" if team_config.load().get("language") == "en" else "zh"
    except Exception:
        return "zh"


def events_file() -> Path:
    return EVENTS if EVENTS is not None else ROOT / ".dashboard" / "events.jsonl"


def idea_file() -> Path:
    return IDEA if IDEA is not None else ROOT / "00_idea" / "idea.md"


def root_id() -> str:
    """A short tag for this project folder, so two dashboards can tell whether they show the same
    project without either of them giving away the folder's path."""
    where = os.path.normcase(str(Path(ROOT).resolve()))
    return hashlib.sha256(where.encode("utf-8", "surrogatepass")).hexdigest()[:12]
STALE_TASK_S = 45 * 60
STALE_LEAD_S = 15 * 60
SKIP_DIRS = {".dashboard", ".git", ".venv", "__pycache__", "node_modules", "code", "hf", ".claude"}

ROSTER = [
    ("lead", "组长", "调度、整合、在关卡向你汇报"),
    ("literature-scout", "文献调研员", "查论文、代码、数据集，判断新颖性"),
    ("researcher", "研究员", "理论证明和实验"),
    ("writer", "写手", "写论文、改论文"),
    ("gpt", "GPT 审稿人", "外部独立审查（Codex）"),
    ("gemini", "Gemini 审稿人", "外部独立审查（Antigravity）"),
    ("claude", "Claude 审稿人", "外部独立审查（Claude Code）"),
    ("ars", "ARS 插件", "文献综述、筛选、核查、模拟审稿"),
]


def read_events(limit: int = 8000) -> list[dict]:
    path = events_file()
    if not path.is_file():
        return []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            ev = json.loads(line)
        except (ValueError, RecursionError):
            continue
        ev = clean_event(ev)
        if ev is not None:
            out.append(ev)
    return out


# fields of an activity record that are read as text; a damaged or foreign line may hold anything there
EVENT_TEXT = ("event", "tool", "agent_id", "tool_use_id", "session", "subagent_type", "agent_type", "description", "task",
              "skill", "skill_args", "run_id", "reviewer", "task_kind", "message", "error", "result", "handback", "target",
              "note", "host")


def clean_event(ev: object) -> dict | None:
    """One activity record as the overview can use it, or None. A time that is not a real number (NaN, text)
    drops the record; text fields that hold something else become text or go: one bad line must not stop
    the whole overview."""
    if not isinstance(ev, dict):
        return None
    ts = ev.get("ts")
    if isinstance(ts, bool) or not isinstance(ts, (int, float)) or not math.isfinite(ts):
        return None
    out = dict(ev)
    for key in EVENT_TEXT:
        value = out.get(key)
        if value is None or isinstance(value, str):
            continue
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
            out[key] = str(value)
        else:
            del out[key]
    if "files" in out:
        files = out["files"]
        out["files"] = [f for f in files if isinstance(f, str)] if isinstance(files, list) else [files] if isinstance(files, str) else []
    if not isinstance(out.get("exit_code"), (int, type(None))) or isinstance(out.get("exit_code"), bool):
        out["exit_code"] = None
    return out


def parse_status() -> dict:
    """Read the stage table and the current-stage line from STATUS.md."""
    path = ROOT / "STATUS.md"
    text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    m = re.search(r"\*\*当前阶段[:：]\*\*\s*(.+)", text)
    stages = []
    for n, name, raw, gate in status_rows(text):
        if "✅" in raw or "完成" in raw:
            state = "done"
        elif "🚦" in raw or "等待" in raw or "待你" in raw:
            state = "gate"
        elif "返工" in raw:
            state = "rework"
        elif "🔄" in raw or "进行" in raw:
            state = "active"
        else:
            state = "todo"
        stages.append({
            "n": n, "name": name, "state": state,
            "label": re.sub(r"[⬜✅🔄🚦]\s*", "", raw).strip(),
            "gate": re.sub(r"[🚦—\-]\s*", "", gate).strip(),
        })
    # decision rows "| 2025-01-31 | what was decided | ... |", split by hand like the stage rows
    decisions = []
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        cells = line[1:].split("|")
        if len(cells) >= 3 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", cells[0].strip()) and cells[1]:
            decisions.append((cells[0].strip(), cells[1]))
    return {
        "current": m.group(1).replace("`", "").strip() if m else "",
        "stages": stages,
        "last_decision": {"date": decisions[-1][0], "text": decisions[-1][1].strip()} if decisions else None,
    }


def build_activity(now: float) -> dict:
    events = read_events()
    tasks: dict[str, dict] = {}
    by_agent: dict[str, dict] = {}
    skills: dict[str, dict] = {}
    reviews: dict[str, dict] = {}
    lead = {"state": "unknown", "since": None, "last_action": None, "notice": None, "session": None}

    def lead_touch(ev: dict) -> None:
        lead["session"] = ev.get("session")
        lead["notice"] = None
        if lead["state"] != "working":
            lead["state"], lead["since"] = "working", ev["ts"]

    for i, ev in enumerate(events):
        try:
            name, ts, tool = ev.get("event"), ev["ts"], ev.get("tool")
            agent_id = ev.get("agent_id")

            if agent_id and agent_id not in by_agent and ev.get("host") == "agy":
                # Antigravity never announces a subagent: the first event from its conversation stands in
                # for the start. Which launched task it belongs to is a guess (the oldest one still waiting).
                waiting = [t for t in tasks.values() if not t["agent_id"] and t["session"] == ev.get("session")
                           and (t["status"] == "running" or t.get("soft"))]
                if waiting:
                    waiting[0].update(agent_id=agent_id, last_ts=ts, status="running", ended=None, soft=False)
                    by_agent[agent_id] = waiting[0]

            if name == "UserPromptSubmit":
                lead.update(state="working", since=ts, session=ev.get("session"), notice=None)
            elif name == "Stop":
                lead.update(state="waiting", since=ts, session=ev.get("session"), notice=None)
            elif name == "Notification":
                lead["notice"] = {"text": ev.get("message") or "需要你看一下 Claude 窗口", "ts": ts}
            elif name == "PreToolUse":
                action = {"tool": tool, "target": ev.get("target", ""), "ts": ts}
                if agent_id and agent_id in by_agent:
                    by_agent[agent_id]["last_action"] = action
                    by_agent[agent_id]["last_ts"] = ts
                    if ev.get("handback"):
                        by_agent[agent_id]["result"] = ev["handback"]
                elif not agent_id:
                    lead_touch(ev)
                    lead["last_action"] = action
                    if tool in ("Agent", "Task"):
                        key = ev.get("tool_use_id") or f"task-{i}"
                        tasks[key] = {
                            "id": key, "member": ev.get("subagent_type") or "general-purpose",
                            "description": ev.get("description") or "（没有任务说明）", "task": ev.get("task", ""),
                            "started": ts, "ended": None, "status": "running", "result": "",
                            "agent_id": None, "last_action": None, "last_ts": ts,
                            "session": ev.get("session"), "background": bool(ev.get("background")),
                        }
                    elif tool == "Skill":
                        key = ev.get("tool_use_id") or f"skill-{i}"
                        skills[key] = {
                            "id": key, "member": "ars" if "academic-research-skills" in (ev.get("skill") or "") else "skill",
                            "description": (ev.get("skill") or "skill").split(":")[-1],
                            "task": ev.get("skill_args", ""), "started": ts, "ended": None,
                            "status": "running", "result": "", "last_action": None, "last_ts": ts,
                        }
            elif name == "SubagentStart" and agent_id:
                kind = ev.get("agent_type") or ""
                # "soft" = closed only because the launch call returned; the events can arrive in either order
                open_tasks = [t for t in tasks.values()
                              if (t["status"] == "running" or t.get("soft")) and not t["agent_id"]
                              and t["session"] == ev.get("session")]
                match = next((t for t in open_tasks if t["member"] == kind), None) or (open_tasks[0] if open_tasks and not kind else None)
                if match is None:
                    key = f"agent-{agent_id}"
                    match = tasks[key] = {
                        "id": key, "member": kind or "subagent", "description": "（没有记录到任务说明）", "task": "",
                        "started": ts, "ended": None, "status": "running", "result": "", "agent_id": None,
                        "last_action": None, "last_ts": ts, "session": ev.get("session"), "background": False,
                    }
                match.update(agent_id=agent_id, last_ts=ts, status="running", ended=None, soft=False)
                by_agent[agent_id] = match
            elif name == "SubagentStop" and agent_id in by_agent:
                t = by_agent[agent_id]
                t.update(status="done", ended=ts, result=ev.get("result") or t.get("result", ""), last_ts=ts)
            elif name in ("PostToolUse", "PostToolUseFailure") and not agent_id:
                lead_touch(ev)
                key = ev.get("tool_use_id")
                failed = name == "PostToolUseFailure"
                if tool in ("Agent", "Task") and key in tasks:
                    t = tasks[key]
                    if failed:
                        t.update(status="failed", ended=ts, result=ev.get("error", ""))
                    elif not t["agent_id"] and t["status"] == "running" and not t["background"]:
                        t.update(status="done", ended=ts, soft=True)  # no start event seen (yet) for it
                elif tool == "Skill" and key in skills:
                    # the skill's instructions are loaded; the lead then carries them out itself
                    skills[key].update(status="failed" if failed else "done", ended=ts)
            elif name == "ReviewerStart":
                reviews[ev.get("run_id", f"rev-{i}")] = {
                    "id": ev.get("run_id", f"rev-{i}"), "member": ev.get("reviewer", "gpt"),
                    "description": (
                        f"讨论：{ev.get('run_id', '').split('_')[1] if ev.get('run_id', '').count('_') >= 3 else ''}"
                        if ev.get("task_kind") == "discuss"
                        else f"{'独立推导' if ev.get('task_kind') == 'derive' else ev.get('task_kind', '') + ' 审查'}："
                             f"{', '.join(ev.get('files', []))}"
                    ),
                    "task": "", "started": ts, "ended": None, "status": "running", "result": "",
                    "last_action": None, "last_ts": ts,
                }
            elif name == "ReviewerEnd" and ev.get("run_id") in reviews:
                code = ev.get("exit_code")
                status = "done" if code == 0 else "manual" if code == 2 else "failed"
                reviews[ev["run_id"]].update(status=status, ended=ts, result=ev.get("note", ""), last_ts=ts)
        except (TypeError, AttributeError, KeyError, ValueError, IndexError):
            continue  # one record that does not fit is skipped; the rest of the overview still shows

    items = list(tasks.values()) + list(skills.values()) + list(reviews.values())
    for t in items:
        if t["status"] == "running" and now - (t.get("last_ts") or t["started"]) > STALE_TASK_S:
            t["status"] = "stale"
        t["duration"] = round((t["ended"] or now) - t["started"])
    running = [t for t in items if t["status"] == "running"]

    if lead["state"] == "working" and not running and lead["last_action"] and now - lead["last_action"]["ts"] > STALE_LEAD_S:
        lead["state"] = "stale"
    if lead["state"] == "working" and running and lead["last_action"] and now - lead["last_action"]["ts"] > 60:
        lead["state"] = "delegating"

    items.sort(key=lambda t: t["started"], reverse=True)
    return {"lead": lead, "items": items[:60], "has_events": bool(events),
            "last_event": events[-1]["ts"] if events else None}


def pending_downloads() -> int:
    path = ROOT / "resources" / "DOWNLOAD_LIST.md"
    if not path.is_file():
        return 0
    return sum(1 for line in path.read_text(encoding="utf-8", errors="replace").splitlines()
               if line.startswith("|") and "待批准" in line and "已批准" not in line.split("|")[-2])


def unanswered_outbox() -> list[str]:
    outbox, inbox = ROOT / "reviews" / "outbox", ROOT / "reviews" / "inbox"
    if not outbox.is_dir():
        return []
    have = {p.stem for p in inbox.glob("*")} if inbox.is_dir() else set()
    return sorted(p.name for p in outbox.glob("*.md") if p.stem not in have)


def idea_is_blank() -> bool:
    path = idea_file()
    if not path.is_file():
        return True
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:  # locked for a moment: do not nag the user to write an idea they may have written
        return False
    m = re.search(r"##\s*1\.[^\n]*\n(.*?)(?=\n##\s|\Z)", text, re.S)
    body = m.group(1) if m else text
    body = "\n".join(l for l in body.splitlines() if not l.strip().startswith(("（", "(", ">")))
    return not body.strip()


def _linked_dir(path: str) -> bool:
    """A symbolic link or a Windows junction. Walking into one can loop forever or leave the project
    (a junction to a big dataset folder would be read every two seconds). Before Python 3.12 a junction
    looks like a plain folder, so its reparse tag is checked as savepoint.py does."""
    if os.path.islink(path):
        return True
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is not None:
        return isjunction(path)
    if os.name == "nt":
        try:
            return getattr(os.lstat(path), "st_reparse_tag", 0) == 0xA0000003  # IO_REPARSE_TAG_MOUNT_POINT
        except OSError:
            return True  # cannot tell: do not walk into it
    return False


def recent_files(limit: int = 10) -> list[dict]:
    found = []
    for base, dirs, files in os.walk(ROOT, followlinks=False):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not _linked_dir(os.path.join(base, d))]
        for f in files:
            p = Path(base) / f
            try:
                found.append((p.stat().st_mtime, p))
            except OSError:
                pass
    found.sort(reverse=True)
    return [{"path": p.relative_to(ROOT).as_posix(), "mtime": m} for m, p in found[:limit]]


def build_state() -> dict:
    now = time.time()
    status = parse_status()
    activity = build_activity(now)
    lead = activity["lead"]

    todo = []
    if lead.get("notice"):
        todo.append({"kind": "attention", "text": f"Claude 窗口需要你处理：{lead['notice']['text']}"})
    for s in status["stages"]:
        if s["state"] == "gate":
            todo.append({"kind": "gate", "text": f"关卡等你决定：阶段 {s['n']} {s['name']}。在 Claude 里回复 /next 或写下返工意见。"})
    n = pending_downloads()
    if n:
        todo.append({"kind": "download", "text": f"有 {n} 项下载等你批准（resources/DOWNLOAD_LIST.md）"})
    for name in unanswered_outbox():
        todo.append({"kind": "optional", "text": f"可选：把 reviews/outbox/{name} 粘贴到 Gemini 桌面版做加强审查"})
    if idea_is_blank():
        todo.append({"kind": "start", "text": "先到“我的想法”页写下你的想法并保存，然后在 Claude 里输入 /kickoff"})

    members = []
    for key, label, role in ROSTER:
        mine = [t for t in activity["items"] if t["member"] == key]
        members.append({"key": key, "label": label, "role": role,
                        "running": [t for t in mine if t["status"] == "running"],
                        "stale": [t for t in mine if t["status"] == "stale"],
                        "last": next((t for t in mine if t["status"] not in ("running", "stale")), None),
                        "count_done": sum(1 for t in mine if t["status"] == "done")})
    known = {k for k, _, _ in ROSTER}
    others = sorted({t["member"] for t in activity["items"] if t["member"] not in known})
    for key in others:
        mine = [t for t in activity["items"] if t["member"] == key]
        members.append({"key": key, "label": key, "role": "其他子 agent",
                        "running": [t for t in mine if t["status"] == "running"],
                        "stale": [t for t in mine if t["status"] == "stale"],
                        "last": next((t for t in mine if t["status"] not in ("running", "stale")), None),
                        "count_done": sum(1 for t in mine if t["status"] == "done")})

    cfg = team_config.load()
    lead_meta = team_config.LEADS[cfg["lead"]]
    for m in members:
        m["enabled"] = cfg["reviewers"].get(m["key"], True) if m["key"] in team_config.REVIEWERS else True
        if m["key"] == "lead":
            m["label"] = f"组长（{lead_meta['label']}）"
    # a reviewer from the lead's own family is not part of the team, unless it has history to show
    def absent(m: dict) -> bool:
        if m["running"] or m["stale"] or m["last"]:
            return False
        if m["key"] == "ars":  # a Claude Code plugin: only a Claude lead can use it
            return cfg["lead"] != "claude"
        return m["key"] in team_config.REVIEWERS and team_config.same_family_as_lead(m["key"], cfg)

    members = [m for m in members if not absent(m)]
    if len(team_config.independent_reviewers(cfg)) == 0:
        todo.append({"kind": "review", "text": "两位外部审稿人都已停用：之后的产出不会经过跨模型审查（可在“阵容”页重新启用）"})

    return {
        "now": now, "project": ROOT.name, "root_id": root_id(), "status": status, "lead": lead, "members": members,
        "items": activity["items"], "todo": todo, "files": recent_files(),
        "tracking": {"has_events": activity["has_events"], "last_event": activity["last_event"]},
    }


def code_toolchain_item(cfg: dict, lang: str = "zh") -> dict | None:
    """The readiness item for the experiments' programming language (team.json's code_language), written in
    `lang`; None for Python (the item "Python" covers it). Missing toolchain: todo, with where the official
    installer is. Found only outside PATH (a terminal opened before the install): optional."""
    key = cfg.get("code_language", team_config.DEFAULT_CODE_LANGUAGE)
    meta = team_config.CODE_LANGUAGES.get(key)
    if meta is None or key == "python":
        return None
    label = say("code_label", lang, name=meta["label"])
    try:
        tc = inventory.toolchain(key)
    except Exception:  # looking must never break the list; say it was not found
        tc = {"found": False, "tools": [], "missing": list(meta["tools"])}
    fix = say(f"code_fix_{key}", lang) + " " + say("code_fix_tail", lang)
    if not tc.get("found"):
        return {"key": "code", "label": label, "state": "todo",
                "detail": say("code_missing", lang, what=", ".join(tc.get("missing") or meta["tools"])), "fix": fix}
    versions = "; ".join(t.get("version") or t.get("name", "") for t in tc["tools"])
    away = [t for t in tc["tools"] if not t.get("on_path")]
    if away:
        return {"key": "code", "label": label, "state": "optional",
                "detail": say("code_off_path", lang, versions=versions, path=away[0]["path"]),
                "fix": say("code_path_fix", lang, folder=str(Path(away[0]["path"]).parent))}
    if _rust_cannot_link_here(tc):
        name = re.sub(r"[^A-Za-z0-9_.-]+", "-", ROOT.name).strip("-.") or "project"
        return {"key": "code", "label": label, "state": "optional",
                "detail": say("code_gnu_path", lang, versions=versions, host=tc.get("host", "")),
                "fix": say("code_gnu_fix", lang, name=name)}
    return {"key": "code", "label": label, "state": "ok", "detail": versions, "fix": ""}


def _rust_cannot_link_here(tc: dict) -> bool:
    """Rust's windows-gnu toolchain (MinGW ld) cannot write its output into a folder whose path has non-ASCII
    letters, and cargo builds under experiments/target. False when cargo's output already goes elsewhere."""
    if not str(tc.get("host", "")).endswith("-windows-gnu") or str(ROOT).isascii():
        return False
    import ntpath  # this toolchain runs only on Windows, so its paths are Windows paths wherever this is checked
    target = os.environ.get("CARGO_TARGET_DIR", "")
    if target:
        return not (ntpath.isabs(target) and target.isascii())  # a relative one is still inside the project
    try:
        config = (ROOT / "experiments" / ".cargo" / "config.toml").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return True
    found = re.search(r'^\s*target-dir\s*=\s*["\']([^"\']*)["\']', config, re.MULTILINE)
    return not (found and ntpath.isabs(found.group(1)) and found.group(1).isascii())


def readiness(lang: str = "zh") -> dict:
    """What a newcomer still has to set up. state: ok / todo (needed) / optional (works without it).
    `lang` is for the items written here in both languages; the others are translated by i18n.py."""
    inv, cfg = inventory.get(), team_config.load()
    providers = {p["key"]: p for p in inv["providers"]}
    lead = team_config.LEADS[cfg["lead"]]
    events = read_events(400)
    items = []

    def add(key, label, state, detail, fix=""):
        items.append({"key": key, "label": label, "state": state, "detail": detail, "fix": "" if state == "ok" else fix})

    add("python", "Python", "ok" if sys.version_info >= (3, 10) else "todo",
        f"{sys.version_info.major}.{sys.version_info.minor}", "需要 Python 3.10 或更新的版本。")

    host = "claude" if cfg["lead"] == "claude" else cfg["lead"]
    seen = any((e.get("host") or "claude") == host for e in events if e.get("event") in ("UserPromptSubmit", "PreToolUse", "Stop"))
    p = providers.get(cfg["lead"], {})
    if seen:
        add("lead", f"组长：{lead['label']}", "ok", "已经连上面板（收到过它的活动记录）")
    elif cfg["lead"] == "claude":
        add("lead", "组长：Claude", "todo", "还没有收到过 Claude 的活动记录",
            "安装 Claude Code（桌面版或命令行版），用它打开这个项目文件夹，然后说一句话试试。")
    else:
        add("lead", f"组长：{lead['label']}", "todo" if not p.get("ready") else "optional",
            p.get("status", "未检测到") + ("；还没有收到过它的活动记录" if p.get("ready") else ""), lead["howto"])

    usable = 0
    for key in team_config.independent_reviewers(cfg):
        r = team_config.REVIEWERS[key]
        p = providers.get(r["cli"], {})
        usable += bool(p.get("ready"))
        add(f"reviewer-{key}", r["label"], "ok" if p.get("ready") else "optional", p.get("status", "未检测到"),
            f"安装并登录 {r['via']} 后，它可以自动审稿。没有它时，审稿请求会写进 reviews/outbox/，由你手动粘贴到对应的应用。")
    if usable == 0:
        add("reviewers", "跨模型审查", "todo", "没有一位能自动调用的独立审稿人",
            "至少装好并登录一位审稿人的命令行工具，或者接受每次手动粘贴审稿请求。")

    if cfg["lead"] == "claude":
        ars = [s for s in inv["skills"] if s["id"].startswith("academic-research-skills:")]
        add("ars", "ARS 插件", "ok" if ars else "optional", f"已安装，{len(ars)} 个 skill" if ars else "没有安装",
            "可选：在 Claude Code 里安装 academic-research-skills 插件后，文献综述、筛选、核查、模拟审稿这些步骤才会用上它；没有时组长会跳过并注明。")

    gpus = [d for d in inv["devices"] if d["id"].startswith("local-gpu")]
    note = next((d["note"] for d in gpus if d["note"]), "")
    add("compute", "算力", "optional" if note or not gpus else "ok",
        (gpus[0]["detail"] if gpus else "没有检测到 NVIDIA GPU，实验只能用 CPU 或云端"),
        note or "可选：需要 GPU 的实验可以在“设备”页启用 Colab，由你上传 notebook 运行。")

    code = code_toolchain_item(cfg, lang)
    if code is not None:
        items.append(code)

    add("idea", "研究想法", "todo" if idea_is_blank() else "ok", "00_idea/idea.md 还是空的" if idea_is_blank() else "已填写",
        "到“我的想法”页写下想法并保存。")
    return {"items": items, "ready": all(i["state"] != "todo" for i in items)}


def config_payload() -> dict:
    cfg = team_config.load()
    return {"config": cfg, "mtime": team_config.mtime(), "slots": team_config.SLOTS,
            "leads": team_config.LEADS, "reviewers": team_config.REVIEWERS, "efforts": team_config.EFFORTS,
            "languages": [x for x in team_config.LANGUAGES if x],
            # the experiments' programming languages, in the order the page lists them (the first is the default)
            "code_languages": [{"key": k, "label": v["label"]} for k, v in team_config.CODE_LANGUAGES.items()],
            # the skills the stage workflow calls (CLAUDE.md, "ARS 用法"): equipped by default, kept by "use this loadout"
            "workflow": list(team_config.defaults()["skills"]["equipped"]),
            "independent": team_config.independent_reviewers(cfg)}


def first_language(body: bytes) -> dict:
    """Write the language the page shows into team.json, only while none was chosen there: the page follows the
    browser, but notifications and the tools read team.json. A choice already made is never changed. Raises
    ValueError for anything but {"language": "zh" | "en"}."""
    data = json.loads(body.decode("utf-8"))
    language = data.get("language") if isinstance(data, dict) else None
    if language not in [x for x in team_config.LANGUAGES if x]:
        raise ValueError("language")
    cfg = team_config.load()
    if cfg.get("language"):
        return {"saved": False}
    cfg["language"] = language
    team_config.save(cfg)
    return {"saved": True}


def saves_payload() -> dict:
    """Experiment runs that can be continued, and the save points of the whole project."""
    saves = [dict(s) for s in savepoint.list_savepoints()[:100]]  # copies: the list may come from savepoint's cache
    for s in saves:
        s["stage"] = str(s.get("stage") or "").replace("`", "")  # as parse_status() shows it
    runs = [{k: v for k, v in r.items() if k not in ("last_metrics", "argv")} for r in savepoint.runs()[:200]]
    # strict(): a diverged run records NaN, which a browser refuses to read as JSON
    return savepoint.strict({"now": time.time(), "python": savepoint.python_name(), "runs": runs, "savepoints": saves})


def text_payload(path: Path) -> dict:
    """A text file and a version made from the very bytes that were read, so the two can never
    disagree (a time stamp read after the text can belong to a later write, and two quick writes
    can share one). Line endings and a leading BOM are normalised the way a browser text box does.
    A missing file is the empty text with version "". Other read errors are raised (OSError)."""
    try:
        raw = path.read_bytes()
        mtime = path.stat().st_mtime
    except FileNotFoundError:
        return {"content": "", "mtime": 0, "version": ""}
    text = raw.decode("utf-8-sig", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    return {"content": text, "mtime": mtime, "version": hashlib.sha256(raw).hexdigest()[:16]}


def idea_payload() -> dict:
    return text_payload(idea_file())


def brief_payload() -> dict:
    """The user's own words and what the lead made of them. A file that cannot be read just now
    has version None, so the page keeps what it showed before."""
    out = {}
    for key, rel in BRIEF.items():
        path = idea_file() if key == "idea" else ROOT / rel
        try:
            out[key] = {**text_payload(path), "path": rel}
        except OSError:
            out[key] = {"content": "", "mtime": 0, "version": None, "path": rel}
    return out


_IDEA_LOCK = threading.Lock()  # two saves at once must not both pass the version check


def save_idea(data: dict) -> tuple[int, dict]:
    """Write idea.md unless it changed since the page read it. Returns (HTTP code, answer)."""
    content, force = data["content"], bool(data.get("force"))
    if not isinstance(content, str):
        raise ValueError("content")
    content = content.replace("\r\n", "\n").replace("\r", "\n")
    body = content.encode("utf-8")  # half an emoji (a lone surrogate) fails here, before anything is touched
    path = idea_file()
    with _IDEA_LOCK:
        current = idea_payload()
        if "base_version" in data:
            stale = current["version"] != (data.get("base_version") or "")
        else:  # a page opened before this version of the dashboard sends the time stamp it read
            try:
                base = float(data.get("base_mtime") or 0)
            except (TypeError, ValueError):
                base = -1.0
            stale = bool(current["mtime"]) and abs(current["mtime"] - base) > 0.001
        if stale and not force:
            return 409, {"error": "conflict", **current}
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            tmp.write_bytes(body)
            team_config.replace(tmp, path)
        finally:
            if tmp.exists():
                tmp.unlink()
        # the version of what we wrote, not of what is there now: a write by someone else a moment
        # later must still look like a change to the page
        return 200, {"ok": True, "content": content, "mtime": path.stat().st_mtime,
                     "version": hashlib.sha256(body).hexdigest()[:16]}


# ---------------------------------------------------------------- read-only file viewer

class Refused(Exception):
    """A file the viewer will not show: the HTTP code and the TEXT key of the plain reason."""

    def __init__(self, code: int, key: str):
        super().__init__(key)
        self.code, self.key = code, key


def _hidden(parts) -> bool:
    low = [str(p).lower() for p in parts]
    if not low:
        return False
    core = low[-1].lstrip(".").split(".")[0]  # ".netrc.txt" -> "netrc", "secrets.yaml" -> "secrets"
    return (any(p in HIDDEN_DIRS or p.startswith(".env") for p in low) or low[-1] in SECRET_NAMES
            or core in SECRET_STEMS or core.startswith(SECRET_PREFIXES))


def project_file(rel: object, kinds) -> tuple[Path, str]:
    """The file inside the project that a relative path names, or Refused. Absolute paths, drive
    letters, "..", names Windows treats specially, symbolic links that lead out of the project,
    settings and secrets, and types not in `kinds` are all refused."""
    if not isinstance(rel, str) or not rel.strip() or len(rel) > 400:
        raise Refused(400, "bad_path")
    if any(ord(c) < 32 or c in ':*?"<>|' for c in rel):  # ':' covers drive letters and Windows streams
        raise Refused(400, "bad_path")
    rel = rel.replace("\\", "/")
    if rel.startswith("/"):
        raise Refused(400, "bad_path")
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if not parts or ".." in parts:
        raise Refused(400, "bad_path")
    # Windows ignores trailing dots and spaces ("team.json." is team.json) and reserves device names
    if any(p != p.rstrip(" .") or p.split(".")[0].lower() in DEVICE_NAMES for p in parts):
        raise Refused(400, "bad_path")
    if _hidden(parts):
        raise Refused(403, "forbidden")
    if Path(parts[-1]).suffix.lower() not in kinds:
        raise Refused(415, "bad_type")
    root = Path(ROOT).resolve()
    try:
        target = root.joinpath(*parts).resolve(strict=True)
    except (OSError, RuntimeError):
        raise Refused(404, "not_found") from None
    try:
        inner = target.relative_to(root)
    except ValueError:
        raise Refused(403, "bad_path") from None  # a link that leads out of the project
    # checked again on the real name: a link inside the project may point into .git or at team.json
    if _hidden(inner.parts):
        raise Refused(403, "forbidden")
    if target.suffix.lower() not in kinds:
        raise Refused(415, "bad_type")
    if not target.is_file():
        raise Refused(404, "not_found")
    return target, inner.as_posix()


def file_payload(rel: object) -> dict:
    """{"path", "text", "truncated", "mtime"} for a text file of the project (the first 400 KB of a larger one)."""
    target, shown = project_file(rel, TEXT_TYPES)
    try:
        with open(target, "rb") as f:
            raw = f.read(TEXT_MAX + 1)
        mtime = target.stat().st_mtime
    except OSError:
        raise Refused(503, "unreadable") from None
    truncated = len(raw) > TEXT_MAX
    text = raw[:TEXT_MAX].decode("utf-8-sig", errors="replace")
    if truncated:
        text = text.rstrip("\ufffd")  # the cut may fall inside a character
    return {"path": shown, "text": text.replace("\r\n", "\n").replace("\r", "\n"), "truncated": truncated, "mtime": mtime}


def image_bytes(rel: object) -> tuple[bytes, str]:
    target, _ = project_file(rel, IMAGE_TYPES)
    try:
        if target.stat().st_size > IMAGE_MAX:
            raise Refused(413, "too_big")
        with open(target, "rb") as f:
            data = f.read(IMAGE_MAX + 1)
    except OSError:
        raise Refused(503, "unreadable") from None
    if len(data) > IMAGE_MAX:
        raise Refused(413, "too_big")
    return data, IMAGE_TYPES[target.suffix.lower()]


# ---------------------------------------------------------------- the newer tools, each optional

def tool(name: str):
    """tools/<name>.py, imported only when needed. None when it is missing, fails to import, or works
    on another folder than this dashboard (as in tests): one missing feature must not stop the page."""
    try:
        mod = importlib.import_module(name)
    except Exception:
        return None
    other = getattr(mod, "ROOT", None)
    try:
        if other is not None and os.path.normcase(str(Path(other).resolve())) != os.path.normcase(str(Path(ROOT).resolve())):
            return None
    except (OSError, TypeError, ValueError):
        return None
    return mod


def _call(mod, fn: str, fallback, notes: list, name: str, lang: str):
    """mod.fn(), or the fallback with a plain note when it raises."""
    try:
        return getattr(mod, fn)()
    except Exception as e:
        notes.append(say("tool_error", lang, name=name, what=type(e).__name__))
        return fallback


def _strict(obj):
    """NaN and infinity become null: a browser cannot read them as JSON."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _strict(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_strict(v) for v in obj]
    return obj


def _same_shape(value, default):
    """`value` when it has the type of `default`, else `default`: a dict is filled up with the default's keys,
    a list keeps only its records (dicts). What the page draws from the board then never trips over a
    missing part or a part of the wrong kind."""
    if isinstance(default, dict):
        return {**default, **value} if isinstance(value, dict) else dict(default)
    if isinstance(default, list):
        return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []
    if isinstance(default, bool):
        return value if isinstance(value, bool) else default
    if isinstance(default, (int, float)):
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
        return value if ok and math.isfinite(value) else default
    if isinstance(default, str):
        return value if isinstance(value, str) else default
    return value


def board_shape(data: dict) -> dict:
    out = {**data}
    for key, default in empty_board().items():
        out[key] = _same_shape(data.get(key, default), default)
    for key, files in (("approaches", "evidence"), ("outputs", "files")):
        for item in out[key]:
            item[files] = [str(f) for f in item.get(files)] if isinstance(item.get(files), list) else []
    return out


def empty_board() -> dict:
    return {"version": 1, "headline": "", "storyline": [],
            "verdict": {"advice": "unknown", "why": "", "feasibility": "unknown", "feasibility_why": "", "as_of_stage": 0, "updated": 0.0},
            "risks": [], "approaches": [], "outputs": [], "next": {"text": "", "needs_you": ""}, "history": [], "updated": 0.0,
            "damaged": False, "unreadable": False}


def board_payload(lang: str = "zh") -> dict:
    """board.load() plus "problems": board.check(). "available" is False when tools/board.py cannot be used."""
    mod, notes = tool("board"), []
    if mod is None:
        return {**empty_board(), "problems": [], "available": False, "note": say("no_tool", lang, name="board")}
    data = _call(mod, "load", None, notes, "board", lang)
    out = board_shape(data) if isinstance(data, dict) else empty_board()
    problems = _call(mod, "check", [], notes, "board", lang)
    out.update(problems=[str(p) for p in problems] if isinstance(problems, list) else [], available=True, note=" ".join(notes))
    return _strict(out)


def empty_ledger() -> dict:
    return {"updated": None, "since": None,
            "coverage": {"claude": "none", "codex": "none", "agy": "none", "note_codes": [], "notes": []},
            "stages": [], "total": {"models": [], "reviews": [], "experiments": [], "tokens": {}, "tasks": {}},
            "gemini_reviews": False, "plain": [], "caveats": []}


_LEDGER = {"started": 0.0, "running": False, "error": "", "hung": False, "gen": 0}
_LEDGER_LOCK = threading.Lock()


def _ledger_scan(mod, gen: int = 0) -> None:
    error = ""
    try:
        mod.mark_stage()
        mod.scan()
    except Exception as e:  # a scan that fails is reported on the page and tried again later
        error = type(e).__name__
    with _LEDGER_LOCK:
        if _LEDGER.get("gen", 0) == gen:  # a scan given up as hung must not speak for the one after it
            _LEDGER.update(running=False, error=error, hung=False)


def refresh_ledger(mod) -> bool:
    """Start one scan in the background unless one is running or one started less than a minute ago.
    Never waits for it: the answer the page gets is what the last finished scan saved. A scan still
    running after LEDGER_HUNG_S is given up (the page says so) and a new one may start a minute later."""
    with _LEDGER_LOCK:
        now = time.time()
        if _LEDGER["running"] and now - _LEDGER["started"] > LEDGER_HUNG_S:
            _LEDGER.update(running=False, hung=True, started=now, gen=_LEDGER.get("gen", 0) + 1)
        if _LEDGER["running"] or 0 <= now - _LEDGER["started"] < LEDGER_EVERY_S:
            return False
        gen = _LEDGER.get("gen", 0) + 1
        _LEDGER.update(started=now, running=True, gen=gen)
    try:
        threading.Thread(target=_ledger_scan, args=(mod, gen), name="ledger-scan", daemon=True).start()
    except Exception:
        with _LEDGER_LOCK:
            _LEDGER["running"] = False
        return False
    return True


def ledger_payload(lang: str = "zh") -> dict:
    mod, notes = tool("ledger"), []
    if mod is None:
        return {**empty_ledger(), "available": False, "scanning": False, "note": say("no_tool", lang, name="ledger")}
    refresh_ledger(mod)
    data = _call(mod, "load", None, notes, "ledger", lang)
    out = {**empty_ledger(), **data} if isinstance(data, dict) else empty_ledger()
    with _LEDGER_LOCK:
        scanning, error, hung = _LEDGER["running"], _LEDGER["error"], _LEDGER.get("hung")
    if hung:
        notes.append(say("scan_slow", lang))
    elif error:
        notes.append(say("scan_failed", lang, what=error))
    out.update(available=True, scanning=scanning, note=" ".join(notes))
    return _strict(out)


def skills_payload(lang: str = "zh") -> dict:
    mod, notes = tool("skills"), []
    if mod is None:
        return {"inbox": [], "overlaps": [], "loadout": None, "installed": [], "available": False,
                "note": say("no_tool", lang, name="skills")}
    out = {"inbox": _call(mod, "inbox", [], notes, "skills", lang), "overlaps": _call(mod, "overlaps", [], notes, "skills", lang),
           "loadout": _call(mod, "loadout", None, notes, "skills", lang), "installed": _call(mod, "installed", [], notes, "skills", lang)}
    for key in ("inbox", "overlaps", "installed"):
        if not isinstance(out[key], list):
            out[key] = []
    if not isinstance(out["loadout"], dict):
        out["loadout"] = None
    out.update(available=True, note=" ".join(dict.fromkeys(notes)))
    return _strict(out)


CHANNELS = ("ntfy", "bark", "wxpusher", "feishu", "webhook")


def empty_notify() -> dict:
    channels = {"desktop": {"enabled": False, "configured": False, "hint": ""}}
    channels.update({name: {"enabled": False, "configured": False, "hint": ""} for name in CHANNELS})
    return {"settings": {}, "channels": channels}


def notify_payload(lang: str = "zh") -> dict:
    """{"settings": notify.settings(), "channels": notify.masked()}. Secrets never leave notify.py:
    masked() gives only whether each one is set and its last four characters."""
    mod, notes = tool("notify"), []
    if mod is None:
        return {**empty_notify(), "available": False, "note": say("no_tool", lang, name="notify")}
    blank = empty_notify()
    cfg = _call(mod, "settings", {}, notes, "notify", lang)
    channels = _call(mod, "masked", blank["channels"], notes, "notify", lang)
    return _strict({"settings": cfg if isinstance(cfg, dict) else {}, "channels": channels if isinstance(channels, dict) else blank["channels"],
                    "available": True, "note": " ".join(dict.fromkeys(notes))})


def _strings(obj, found: set) -> set:
    if isinstance(obj, str):
        if len(obj.strip()) >= 4:
            found.add(obj.strip())
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _strings(v, found)
    elif isinstance(obj, list):
        for v in obj:
            _strings(v, found)
    return found


def scrub(message: str, sent) -> str:
    """The message with every value the user sent cut out: an error about a secret must not repeat it."""
    for value in sorted(_strings(sent, set()), key=len, reverse=True):
        message = message.replace(value, "…")
    return message


def check_notify() -> None:
    """One look for news to send (a gate reached, an experiment that stopped). Never raises."""
    try:
        mod = tool("notify")
        if mod is not None:
            mod.check()
    except Exception:
        pass


def notify_loop(stop: threading.Event, every: float | None = None) -> None:
    """While the dashboard runs, look every half minute, so news is noticed even when no hook fires."""
    while not stop.wait(NOTIFY_EVERY_S if every is None else every):
        check_notify()


# ---------------------------------------------------------------- the web server

class Handler(BaseHTTPRequestHandler):
    server_version = "ResearchDashboard/1.0"

    def log_message(self, fmt, *args):  # keep the console quiet; request bodies may hold secrets
        pass

    def local_only(self) -> bool:
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def from_elsewhere(self, path: str) -> bool:
        """True for a request another website made the browser send (a picture, a frame, a script). Such a
        page cannot read the answer, but it could still learn which pictures exist and how large they are,
        or start a scan. Browsers mark these requests; programs that are not browsers send no mark.
        A link from another site may still open the page itself: it holds no data."""
        site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if site in ("", "same-origin", "none"):
            return False
        return not (path == "/" and self.headers.get("Sec-Fetch-Mode") == "navigate"
                    and (self.headers.get("Sec-Fetch-Dest") or "document") == "document")

    def english(self) -> bool:
        return "lang=en" in self.path.partition("?")[2].split("&")

    def lang(self) -> str:
        return "en" if self.english() else "zh"

    def query(self, name: str) -> str | None:
        values = urllib.parse.parse_qs(self.path.partition("?")[2], keep_blank_values=True).get(name)
        return values[0] if values else None

    def send_json(self, obj, code: int = 200, translate: bool = True) -> None:
        """translate=False for what tools/board.py, ledger.py, skills.py and notify.py return: they already
        write in the team's language, and most of it is the lead's own wording, which must not be touched."""
        if translate and self.english():
            obj = i18n.translate(obj)
        try:
            text = json.dumps(obj, ensure_ascii=False, allow_nan=False)
        except ValueError:  # NaN or infinity somewhere: a browser cannot read them, so they become null
            text = json.dumps(_strict(obj), ensure_ascii=False, allow_nan=False)
        body = text.encode("utf-8", "replace")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", DATA_CSP)
        self.end_headers()
        self.wfile.write(body)

    def send_bytes(self, body: bytes, ctype: str, page: bool = False) -> None:
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")  # a picture is shown as a picture, never run as a page
        if page:  # no other website may show the dashboard in a frame and trick clicks on it
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", PAGE_CSP)
        else:
            self.send_header("Content-Security-Policy", DATA_CSP)
        self.end_headers()
        self.wfile.write(body)

    def refuse(self, e: Refused) -> None:
        self.send_json({"error": say(e.key, self.lang())}, e.code, translate=False)

    def do_GET(self):
        if not self.local_only() or self.from_elsewhere(self.path.split("?")[0]):
            return self.send_json({"error": "local only"}, 403)
        try:
            self.get(self.path.split("?")[0])
        except Refused as e:
            self.refuse(e)
        except Exception:  # one bad read must not leave the page waiting for an answer
            try:
                self.send_json({"error": say("server_error", self.lang())}, 503, translate=False)
            except Exception:
                pass

    def get(self, path: str) -> None:
        lang = self.lang()
        if path == "/":
            self.send_bytes(PAGE.read_bytes(), "text/html; charset=utf-8", page=True)
        elif path == "/api/state":
            self.send_json(build_state())
        elif path == "/api/idea":
            try:
                payload = idea_payload()
            except OSError:  # locked for a moment by an editor, a sync client or a virus scanner
                return self.send_json({"error": say("idea_unreadable", lang)}, 503, translate=False)
            self.send_json(payload)
        elif path == "/api/brief":
            self.send_json(brief_payload(), translate=False)
        elif path == "/api/file":
            self.send_json(file_payload(self.query("path")), translate=False)
        elif path == "/api/image":
            self.send_bytes(*image_bytes(self.query("path")))
        elif path == "/api/board":
            self.send_json(board_payload(lang), translate=False)
        elif path == "/api/ledger":
            self.send_json(ledger_payload(lang), translate=False)
        elif path == "/api/skills":
            self.send_json(skills_payload(lang), translate=False)
        elif path == "/api/notify":
            self.send_json(notify_payload(lang), translate=False)
        elif path == "/api/i18n":
            self.send_json({"en": i18n.UI}, translate=False)
        elif path == "/api/config":
            self.send_json(config_payload())
        elif path == "/api/savepoints":
            self.send_json(saves_payload())
        elif path == "/api/readiness":
            self.send_json(readiness(lang))
        elif path == "/api/inventory":
            self.send_json(inventory.get(refresh="refresh=1" in self.path))
        else:
            self.send_json({"error": "not found"}, 404)

    POSTS = ("/api/idea", "/api/config", "/api/language", "/api/savepoint", "/api/notify", "/api/notify/test", "/api/notify/topic")
    NO_BODY = ("/api/notify/test", "/api/notify/topic")

    def do_POST(self):
        # The custom header cannot be sent by another website without a permission check
        # that this server never grants, so only this page can save.
        if not self.local_only() or self.headers.get("X-Dashboard") != "1" or self.from_elsewhere(""):
            return self.send_json({"error": "forbidden"}, 403)
        path = self.path.split("?")[0]
        if path not in self.POSTS:
            return self.send_json({"error": "not found"}, 404)
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > 1_000_000 or (length == 0 and path not in self.NO_BODY):
            return self.send_json({"error": "内容为空或超过 1 MB"}, 400)
        body = self.rfile.read(length) if length else b""
        try:
            self.post(path, body)
        except Exception:
            try:
                self.send_json({"error": say("server_error", self.lang())}, 500, translate=False)
            except Exception:
                pass

    def post(self, path: str, body: bytes) -> None:
        lang = self.lang()
        if path == "/api/savepoint":  # the only thing it can do is add one zip to .savepoints/; restoring is not offered here
            try:
                label = json.loads(body.decode("utf-8")).get("label", "")
                assert isinstance(label, str)
                saved = savepoint.save(label.strip()[:60], kind="manual")
            except Exception as e:
                return self.send_json({"error": f"{type(e).__name__}: {e}"}, 400)
            return self.send_json({"ok": True, "saved": {"id": saved["id"], "n_files": len(saved["files"]),
                                                       "skipped": [x["path"] for x in saved.get("skipped_files", [])]}, **saves_payload()})
        if path == "/api/config":
            old = team_config.load()
            before = old["lead"]
            try:
                data = json.loads(body.decode("utf-8"))
                if isinstance(data, dict) and "code_language" not in data:
                    # a page from before this setting existed must not quietly turn the choice back to Python
                    data["code_language"] = old["code_language"]
                cfg, _ = team_config.save(data)
            except ValueError as e:  # bad JSON, or settings that are not allowed
                return self.send_json({"error": str(e) or "bad request", **config_payload()}, 400)
            except OSError as e:  # the file could not be written (locked, disk full): say so instead of dropping the request
                return self.send_json({"error": f"{type(e).__name__}: {e}", **config_payload()}, 500)
            switched = None
            try:
                if cfg["lead"] != before:  # write the new lead's files, remove the old lead's
                    switched = adapt.apply(cfg["lead"])
                elif cfg["lead"] != "claude" and cfg["skills"] != old["skills"]:
                    adapt.apply(cfg["lead"])  # hand the newly equipped skills to that lead
            except Exception as e:
                switched = {"error": f"{type(e).__name__}: {e}"}
            return self.send_json({"ok": True, "switched": switched, **config_payload()})
        if path == "/api/language":
            try:
                answer = first_language(body)
            except (ValueError, UnicodeError):  # includes bad JSON
                return self.send_json({"error": "bad request"}, 400)
            except OSError as e:  # team.json could not be written: the page tries again on its next load
                return self.send_json({"error": f"{type(e).__name__}", **config_payload()}, 500)
            return self.send_json({"ok": True, **answer, **config_payload()})
        if path.startswith("/api/notify"):
            return self.post_notify(path, body, lang)
        try:
            data = json.loads(body.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("shape")
            code, answer = save_idea(data)
        except (ValueError, KeyError, TypeError, UnicodeError):  # includes text that cannot be written as UTF-8
            return self.send_json({"error": "bad request"}, 400)
        except OSError as e:
            return self.send_json({"error": f"{type(e).__name__}"}, 500)
        self.send_json(answer, code)

    def post_notify(self, path: str, body: bytes, lang: str) -> None:
        """Never logs the body and never sends any part of it back: it may hold the keys of the user's
        phone channels. Errors are plain sentences with whatever the user sent cut out."""
        mod = tool("notify")
        if mod is None:
            return self.send_json({"error": say("no_tool", lang, name="notify"), "available": False}, 503, translate=False)
        if path == "/api/notify/topic":
            try:
                return self.send_json({"topic": str(mod.new_topic())}, translate=False)
            except Exception:
                return self.send_json({"error": say("tool_error", lang, name="notify", what="new_topic")}, 500, translate=False)
        if path == "/api/notify/test":
            try:
                result = mod.test()
            except Exception:
                return self.send_json({"error": say("test_failed", lang)}, 500, translate=False)
            return self.send_json({"ok": True, "channels": _strict(result) if isinstance(result, dict) else {}}, translate=False)
        try:
            data = json.loads(body.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("shape")
        except (ValueError, UnicodeError):
            return self.send_json({"error": say("bad_request", lang)}, 400, translate=False)
        try:
            channels = mod.save_channels(data)
        except ValueError as e:
            return self.send_json({"error": scrub(str(e), data) or say("notify_failed", lang)}, 400, translate=False)
        except Exception:
            return self.send_json({"error": say("notify_failed", lang)}, 500, translate=False)
        self.send_json({"ok": True, "channels": _strict(channels) if isinstance(channels, dict) else {}}, translate=False)


class Server(ThreadingHTTPServer):
    """Refuses a port that another program already has. The standard class sets SO_REUSEADDR, and on
    Windows that lets a second dashboard bind the same port while the first one keeps answering, so the
    user would see the other project's files."""
    allow_reuse_address = os.name != "nt"
    daemon_threads = True

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def handle_error(self, request, client_address):
        pass  # a browser that closes a tab mid-answer is normal; no traceback for the user to worry about


def ask_running(port: int, timeout: float = 3.0) -> dict | None:
    """What the program on this port answers at /api/state, or None when it is not a dashboard."""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a proxy: it is this computer
        with opener.open(f"http://127.0.0.1:{port}/api/state", timeout=timeout) as reply:
            data = json.loads(reply.read(20_000_000).decode("utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def open_server(port: int, tries: int | None = None) -> tuple[Server | None, int, str, dict | None]:
    """(server, port, what happened, what the first busy port answered). What happened is "new" (on the
    port asked for), "moved" (that port shows another project or program, so the next free one),
    "running" (this project's dashboard is already on that port) or "busy" (no free port found)."""
    mine, first_answer = root_id(), None
    for p in range(port, min(port + (PORT_TRIES if tries is None else tries), 65536)):
        try:
            return Server(("127.0.0.1", p), Handler), p, ("new" if p == port else "moved"), first_answer
        except OSError:
            answer = ask_running(p)
            if answer is not None and answer.get("root_id") == mine:
                return None, p, "running", first_answer
            if p == port:
                first_answer = answer
    return None, port, "busy", first_answer


def port_number(text: str) -> int:
    """--port: a whole number from 1 to 65535, or a plain message (argparse then stops with exit code 2)."""
    try:
        port = int(text)
    except ValueError:
        port = 0
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError(say("bad_port", team_lang(), port=text))
    return port


def refresh_hooks(lang: str) -> None:
    """For a Codex or Antigravity lead: the generated hook files name the project folder in full. After the
    project was moved or copied they point at the old place, so activity would be recorded there. Writes them
    again (tools/adapt.py) when adapt says they are out of date. Never stops the start."""
    try:
        if team_config.load().get("lead", "claude") == "claude":
            return
        stale = getattr(adapt, "hooks_stale", None)
        if stale is None or not stale():
            return
        adapt.apply()
        print(say("hooks_moved", lang), flush=True)
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=port_number, default=PORT, help="a number from 1 to 65535 (default 8765)")
    ap.add_argument("--open", action="store_true", help="open the dashboard in your browser")
    args = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(errors="replace")  # a console that cannot show Chinese must not stop the start
    except Exception:
        pass
    team_config.ensure()
    lang = team_lang()
    server, port, what, other = open_server(args.port)
    url = f"http://127.0.0.1:{port}"
    if what == "running":
        print(say("running", lang, url=url), flush=True)
        if args.open:
            webbrowser.open(url)
        return 0
    if what == "busy":
        print(say("busy", lang, first=args.port, last=min(args.port + PORT_TRIES - 1, 65535)), flush=True)
        return 1
    if what == "moved":
        name = str((other or {}).get("project") or "")[:80]
        print(say("moved_other" if other else "moved", lang, port=args.port, other=name, url=url), flush=True)
    refresh_hooks(lang)
    print(say("started", lang, url=url), flush=True)
    stop = threading.Event()
    threading.Thread(target=notify_loop, args=(stop,), name="notify", daemon=True).start()
    if args.open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

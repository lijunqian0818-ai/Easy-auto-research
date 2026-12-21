#!/usr/bin/env python3
"""The team's settings: who leads, which outside reviewers, devices and skills are switched on.

They live in team.json at the project root. The dashboard writes that file when the user
flips a switch; the lead reads it at the start of every piece of work; ask_reviewer.py
refuses to call a reviewer that is switched off.

    python tools/team_config.py          # print the settings in effect (creates team.json if missing)
    python tools/team_config.py --help   # this text; changes nothing

This command only shows the settings. To change them, use the dashboard (or edit team.json
by hand): by design only the user and the dashboard change this file.
"""
from __future__ import annotations

import argparse
import json
import re
import time
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PATH = ROOT / "team.json"

SLOTS = 12  # how many skills can be equipped at once; each one costs the lead some attention

# family: two members of the same family do not count as independent reviewers of each other.
# ready: whether this tool can already run the workflow as the lead.
# partner: the reviewer that also works with the lead as a co-investigator (discussions, independent derivations).
# howto: how the user starts a session with this lead.
LEADS = {
    "claude": {"label": "Claude", "via": "Claude Code", "family": "anthropic", "ready": True, "partner": "gpt",
               "howto": "在 Claude 桌面版或 Claude Code 里打开这个项目文件夹，输入 /kickoff。"},
    "codex": {"label": "GPT", "via": "Codex CLI", "family": "openai", "ready": True, "partner": "claude",
              "howto": "在项目文件夹里打开终端运行 codex。第一次要信任这个项目，并输入 /hooks 审核、信任面板的记录钩子；然后输入 $kickoff。"},
    "agy": {"label": "Gemini", "via": "Antigravity CLI", "family": "google", "ready": True, "partner": "gpt",
            "howto": "在项目文件夹里打开终端运行 agy。第一次要信任这个文件夹，面板的记录钩子和自定义队员才会加载；然后输入 /kickoff。"},
}
REVIEWERS = {
    "gpt": {"label": "GPT 审稿人", "model": "GPT", "via": "Codex CLI", "cli": "codex", "family": "openai"},
    "gemini": {"label": "Gemini 审稿人", "model": "Gemini", "via": "Antigravity CLI", "cli": "agy", "family": "google"},
    "claude": {"label": "Claude 审稿人", "model": "Claude", "via": "Claude Code 命令行", "cli": "claude", "family": "anthropic"},
}
DEFAULT_EQUIPPED = [
    "academic-research-skills:deep-research",
    "academic-research-skills:sr-screener",
    "academic-research-skills:academic-paper",
    "academic-research-skills:academic-paper-reviewer",
]
NOTE = "由面板（阵容 / 装备 / 设备三页）写入；组长每次开工时读取。手动修改也可以，格式不对的项会被忽略。"

LANGUAGES = ["", "zh", "en"]  # "" = not chosen: the panel follows the browser, the lead follows the user
# The main language of the research project's experiment code (experiments/src). The workflow's own
# tools stay Python whatever is chosen here. Ordered as the dashboard lists them; the first is the default.
# tools: what tools/inventory.py looks for; install: where the official installer is.
CODE_LANGUAGES = {
    "python": {"label": "Python", "tools": ["python"], "install": "https://www.python.org/downloads/"},
    "rust": {"label": "Rust", "tools": ["cargo"], "install": "https://rustup.rs"},
    "cpp": {"label": "C++", "tools": ["c++ compiler", "cmake"], "install": "https://cmake.org/download/"},
    "julia": {"label": "Julia", "tools": ["julia"], "install": "https://julialang.org/downloads/"},
    "r": {"label": "R", "tools": ["Rscript"], "install": "https://www.r-project.org/"},
}
DEFAULT_CODE_LANGUAGE = "python"
EFFORTS = ["low", "medium", "high", "xhigh", "max", "ultra"]  # reasoning effort, where the reviewer's CLI has one
NOTIFY_EVENTS = ["gate", "permission", "run", "lead_error"]  # what tools/notify.py may tell the user about
_MODEL = re.compile(r"^[\w.:/()\- ]{0,80}$")
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
_SKILL = re.compile(r"^[\w.-]{1,80}(:[\w.-]{1,80})?$")


def defaults() -> dict:
    return {
        "version": 1,
        "lead": "claude",
        "language": "",
        "code_language": DEFAULT_CODE_LANGUAGE,  # the experiments' main programming language (CODE_LANGUAGES)
        "reviewers": {key: True for key in REVIEWERS},
        # model "" = let the reviewer's own command-line tool decide; effort only applies to GPT
        "reviewer_options": {"gpt": {"model": "", "effort": "low"}, "gemini": {"model": ""}, "claude": {"model": ""}},
        "devices": {},  # id -> on/off; a device that is not listed uses its own default
        "skills": {"equipped": list(DEFAULT_EQUIPPED)},
        # switches for tools/notify.py; the channels' secrets are NOT here (they live in the user's home folder).
        # quiet = [from, to] in hours of the day: phone messages wait in between (the same hour twice = never);
        # nickname "" = a neutral name; detail = messages may name the experiment
        "notify": {"desktop": True, "phone": True, "sound": True, "quiet": [23, 8], "nickname": "",
                   "events": {name: True for name in NOTIFY_EVENTS}, "detail": False},
    }


def clean(data: object) -> tuple[dict, list[str]]:
    """Return a well-formed copy of `data` and a list of what was wrong with it."""
    out, problems = defaults(), []
    if not isinstance(data, dict):
        return out, ["设置不是一个对象"]

    lead = data.get("lead", out["lead"])
    if lead not in LEADS:
        problems.append(f"不认识的组长：{lead!r}")
    elif not LEADS[lead]["ready"]:
        problems.append(f"{LEADS[lead]['via']} 还不能当组长（适配层尚未完成）")
    else:
        out["lead"] = lead

    language = data.get("language", "")
    if language in LANGUAGES:
        out["language"] = language
    else:
        problems.append(f"语言只能是 zh 或 en：{language!r}")

    code_language = data.get("code_language", DEFAULT_CODE_LANGUAGE)  # a team.json from before this key: Python
    if isinstance(code_language, str) and code_language in CODE_LANGUAGES:
        out["code_language"] = code_language
    else:
        problems.append(f"编程语言只能是 {' / '.join(CODE_LANGUAGES)}：{code_language!r}")

    reviewers = data.get("reviewers", {})
    if isinstance(reviewers, dict):
        for key, on in reviewers.items():
            if key in REVIEWERS and isinstance(on, bool):
                out["reviewers"][key] = on
            else:
                problems.append(f"忽略了审稿人设置 {key!r}")
    else:
        problems.append("reviewers 应该是一个对象")

    options = data.get("reviewer_options", {})
    if isinstance(options, dict):
        for key, opt in options.items():
            if key not in REVIEWERS or not isinstance(opt, dict):
                problems.append(f"忽略了审稿人选项 {key!r}")
                continue
            model, effort = opt.get("model", ""), opt.get("effort", out["reviewer_options"][key].get("effort", ""))
            if isinstance(model, str) and _MODEL.match(model):
                out["reviewer_options"][key]["model"] = model.strip()
            else:
                problems.append(f"{key} 的模型名不合法")
            if "effort" in out["reviewer_options"][key]:
                if effort in EFFORTS:
                    out["reviewer_options"][key]["effort"] = effort
                else:
                    problems.append(f"{key} 的推理强度只能是 {' / '.join(EFFORTS)}")
    else:
        problems.append("reviewer_options 应该是一个对象")

    devices = data.get("devices", {})
    if isinstance(devices, dict) and len(devices) <= 64:
        for key, on in devices.items():
            if isinstance(key, str) and _ID.match(key) and isinstance(on, bool):
                out["devices"][key] = on
            else:
                problems.append(f"忽略了设备设置 {key!r}")
    else:
        problems.append("devices 应该是一个对象")

    skills = data.get("skills", {})
    equipped = skills.get("equipped") if isinstance(skills, dict) else None
    if isinstance(equipped, list):
        seen: list[str] = []
        for item in equipped:
            if isinstance(item, str) and _SKILL.match(item) and item not in seen:
                seen.append(item)
            else:
                problems.append(f"忽略了 skill {item!r}")
        if len(seen) > SLOTS:
            problems.append(f"装备栏只有 {SLOTS} 格，多出的没有装备")
            seen = seen[:SLOTS]
        out["skills"]["equipped"] = seen
    elif equipped is not None or "skills" in data:
        problems.append("skills.equipped 应该是一个列表")

    notify = data.get("notify", {})  # a team.json from before this key existed simply has the defaults
    if isinstance(notify, dict):
        mine = out["notify"]
        for key, value in notify.items():
            if key in ("desktop", "phone", "sound", "detail") and isinstance(value, bool):
                mine[key] = value
            elif key == "quiet" and isinstance(value, list) and len(value) == 2 and all(type(h) is int and 0 <= h <= 23 for h in value):
                mine[key] = list(value)
            elif key == "nickname" and isinstance(value, str) and len(value.strip()) <= 40 and not re.search(r"[\x00-\x1f\x7f]", value):
                mine[key] = value.strip()
            elif key == "events" and isinstance(value, dict):
                for name, on in value.items():
                    if name in NOTIFY_EVENTS and isinstance(on, bool):
                        mine[key][name] = on
                    else:
                        problems.append(f"忽略了提醒设置 events.{name!r}")
            else:
                problems.append(f"忽略了提醒设置 {key!r}")
    else:
        problems.append("notify 应该是一个对象")
    return out, problems


def load() -> dict:
    """The settings in effect. A missing or unreadable file means the defaults."""
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return defaults()
    return clean(data)[0]


def replace(tmp: Path, target: Path) -> None:
    """Move a finished temp file into place. On Windows this fails while another program (a reader, a virus
    scanner, a sync client) has the target open for a moment, so try a few times before giving up."""
    for attempt in range(8):
        try:
            tmp.replace(target)
            return
        except PermissionError:
            if attempt == 7:
                raise
            time.sleep(0.05 * (attempt + 1))


def save(data: object, path: Path | None = None) -> tuple[dict, list[str]]:
    """Write the settings (to `path`, default this project's team.json). Raises ValueError (and
    writes nothing) if anything in them is wrong."""
    cfg, problems = clean(data)
    if problems:
        raise ValueError("；".join(problems))
    target = Path(path) if path is not None else PATH
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"_说明": NOTE, **cfg}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    replace(tmp, target)
    return cfg, problems


def ensure() -> dict:
    """Create team.json with the defaults if the project does not have one yet."""
    if not PATH.is_file():
        save(defaults())
    return load()


def mtime() -> float:
    try:
        return PATH.stat().st_mtime
    except OSError:
        return 0.0


def reviewer_enabled(key: str) -> bool:
    return bool(load()["reviewers"].get(key, True))


def independent_reviewers(cfg: dict | None = None) -> list[str]:
    """Reviewers that are switched on and are not from the lead's own model family."""
    cfg = cfg or load()
    family = LEADS[cfg["lead"]]["family"]
    return [k for k, r in REVIEWERS.items() if cfg["reviewers"].get(k) and r["family"] != family]


def reviewer_options(key: str) -> dict:
    return dict(load()["reviewer_options"].get(key, {}))


def same_family_as_lead(key: str, cfg: dict | None = None) -> bool:
    cfg = cfg or load()
    return REVIEWERS[key]["family"] == LEADS[cfg["lead"]]["family"]


def device_enabled(cfg: dict, device: dict) -> bool:
    """`device` is an entry from inventory.py; a device that cannot be used is never on."""
    return bool(device.get("available")) and bool(cfg["devices"].get(device["id"], device.get("default_on", False)))


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    # first, so that --help (or a wrong argument) stops here and never creates team.json
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args(argv)
    print(json.dumps(ensure(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

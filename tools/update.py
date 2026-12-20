#!/usr/bin/env python3
"""Bring a research project up to the newest version of the workflow, without touching the research.

    python tools/update.py --download                  # get the newest version from GitHub; only SHOWS the plan
    python tools/update.py --download --yes            # really update
    python tools/update.py --from D:/Downloads/Easy-auto-research-main          # a folder you downloaded and unzipped
    python "<plugin folder>/tools/update.py" --from "<plugin folder>" --project "D:/研究/my idea" --yes
    python tools/update.py --download --lang en        # messages in English (default: the project's team.json)

(Where there is no "python" command, as on many macOS / Linux systems, write "python3".)

What it does with each file of the workflow (rules, team members, shortcuts, tools, guides):

    not in your project yet                          -> added
    you never changed it, and there is a new version -> replaced
    you changed it, and there is a new version       -> yours is KEPT; the new version is put next to
                                                        it as <name>.new, for you or the lead to merge
    you changed it, and nothing is new               -> left alone
    no longer part of the workflow                   -> reported, never deleted

It can tell your changes apart because .workflow.json (written by new_project.py and by this tool)
records what every workflow file looked like when it was installed. A project made before that
record existed has none: there, every file that differs from the new version is treated as changed
by you and kept. If you never changed the rules or the tools, add --overwrite to take the new
versions (settings.json is still never replaced, and nothing is replaced unless it is in the save
point). --overwrite also works in a later run: a file that an earlier update kept (its .new copy is
still there, or the file is still as it was kept; the record keeps a SHA-256 of it) is replaced then.

A workflow file in the new version that names this computer's home folder is never copied: the
update stops before anything is written, and says which file it was.

Before anything is written, a save point of the whole project is made (tools/savepoint.py). If that
fails, nothing is changed. Never touched, whatever the new version contains: 00_idea/, literature/,
theory/, experiments/ (except experiments/src/_template/), paper/, reviews/, resources/, STATUS.md,
team.json, BOARD.json, .dashboard/, .savepoints/, .claude/settings.local.json, .claude/skills/.
.claude/settings.json is kept whenever you changed it; the report then lists the permissions and
hooks that are new, so the lead can add them with your agreement.

--download makes one request to GitHub for the public template (no account, nothing about you or
your project is sent). Nothing in the downloaded folder is ever run.
Exit code: 0 = done (or nothing to do), 1 = something went wrong (one plain sentence on stderr), 2 = wrong usage.
"""
from __future__ import annotations

import argparse
import ast
import http.client
import io
import json
import os
import re
import shlex
import shutil
import stat
import sys
import tempfile
import types
import urllib.error
import urllib.request
import zipfile
import zlib
from pathlib import Path

import new_project

REPO = "lijunqian0818-ai/Easy-auto-research"  # the public template that --download fetches
ARCHIVE_URL = "https://api.github.com/repos/{repo}/zipball"  # the default branch, as one zip file
ROOT = Path(__file__).resolve().parent.parent  # the project to update (--project points it elsewhere)
MANIFEST = new_project.MANIFEST
SETTINGS = ".claude/settings.json"
NEW = ".new"
TIMEOUT_S = 30
MAX_DOWNLOAD_MB = 50    # the template is far smaller; anything bigger is not it
MAX_UNPACKED_MB = 200
MAX_MEMBERS = 5000
SHOWN = 40              # file names listed per group in the report

# Never written by an update, even if a (damaged or tampered) source lists files there. All lower case:
# compared the way a case-insensitive file system sees them.
PROTECTED_DIRS = ("00_idea", "literature", "theory", "experiments", "paper", "reviews", "resources", ".dashboard",
                  ".savepoints", ".claude/skills", ".git", ".codex", ".agents", ".venv")
PROTECTED_FILES = ("status.md", "team.json", "board.json", ".claude/settings.local.json", MANIFEST, "agents.md", ".env")
ALLOWED_DIRS = ("experiments/src/_template",)  # the one part of experiments/ that belongs to the workflow

TEXT = {
    "zh": {
        "plan": "流程更新预览（什么都还没有改）", "done": "流程已更新", "from": "新版本来自：{source}", "commit": "版本号：{commit}",
        "plugin_version": "插件版本：{version}",
        "leak": "新版本里的 {file} 写着这台电脑上你的个人文件夹路径（多半是只属于这台电脑的改动），为了不把它带进项目，没有更新，什么都没有改。"
                "请从别处取一份干净的新版本（比如 --download）再试。",
        "add": ("会新增", "已新增"), "replace": ("会替换（你没有改过的文件）", "已替换（你没有改过的文件）"),
        "keep": ("你改过的文件：保留你的版本，新版本会放在旁边的 <文件名>.new",
                 "你改过的文件：保留了你的版本，新版本放在旁边的 <文件名>.new"),
        "overwritten": ("和新版本不同、但按 --overwrite 会换成新版本的文件（旧版本会存进存档）",
                        "和新版本不同、按 --overwrite 换成了新版本的文件（旧版本在存档里）"),
        "gone": "新版本里已经没有这些文件（没有删除；确认不用了可以自己删）",
        "skipped": "新版本想写到不允许更新的位置，已跳过",
        "failed": "没能写入（多半正被别的程序打开；关掉它，再运行一次同样的命令）",
        "count": "{title}（{n} 个）：", "more": "  … 还有 {n} 个",
        "same": "{n} 个文件本来就是最新的。", "mine": "{n} 个文件你改过、新版本里没有变化，原样保留。",
        "legacy": "这个项目是在有安装记录（.workflow.json）之前建的，分不清哪些文件是你改过的。所以凡是和新版本不一样的文件，都当作你改过的来保留。\n"
                  "如果你没有改过规则和工具，可以在命令后面加 --overwrite，让它们直接换成新版本（换之前的版本都在存档里）。",
        "settings": ".claude/settings.json 保留的是你的版本。新版本里多出下面这些，要由组长在你同意之后加进去：",
        "perm": "  权限（{list}）：{rule}", "hook": "  钩子（{event}{matcher}）：{command}",
        "hook_replace": "  钩子（{event}{matcher}）：把原来的 {old}{old_matcher} 换成 {command}（不要两条都留，否则每件事会记两次）", "matcher": "，匹配 {m}",
        "old_matcher": "（原来匹配 {m}）", "old_no_matcher": "（原来没有匹配条件）",
        "other": "  其他设置项：{key}", "unreadable": "  （你的 settings.json 不是合法的 JSON，没法逐项比较；请对照 settings.json.new）",
        "none_new": "  （没有新的权限或钩子，只是写法不同）",
        "savepoint": "更新前的状态已存档：{id}", "where": "位置：{zip}", "undo": "想撤销这次更新：{cmd}",
        "undo_adapt": "撤销之后再运行 {py} tools/adapt.py，让给 {lead} 用的文件也回到旧的规则。",
        "relink": "给 {lead} 用的活动记录钩子还指向另一个文件夹（这个项目被复制或移动过）。把同样的命令加上 --yes 再运行一次，就会重新生成。",
        "adapt_ok": "组长不是 Claude：已重新生成给 {lead} 用的文件。",
        "adapt_failed": "组长不是 Claude，但给它用的文件没能重新生成（{error}）。请运行：{py} tools/adapt.py",
        "uptodate": "已经是最新的，什么都不用改。", "nothing": "这次没有要写入的文件。",
        "next_plan": "以上只是预览。确定要更新，请把同样的命令加上 --yes 再运行一次；更新之前会先做一个存档。",
        "next_done": "接下来通常什么都不用做。如果面板开着，把它关掉重新打开一次。",
        "pending": "以前的更新留下的新版本，还没有合并",
        "next_merge": "带 .new 的文件：请组长对照两个版本合并（或者直接用新版本替换），做完把 .new 删掉。",
        "label": "更新流程之前",
        "same_folder": "新版本的文件夹和要更新的项目是同一个文件夹（{path}），没有东西可更新。请用 --project 指明你的研究项目。",
        "no_source": "找不到新版本的文件夹：{path}",
        "unreadable": "新版本里的 {path} 读不出来（{error}），所以没有更新，什么都没有改。如果它正被别的程序打开，关掉再试一次。",
        "not_source": "{path} 不像是这个流程的一份完整拷贝（里面没有 CLAUDE.md 和 tools/new_project.py）。",
        "not_project": "{path} 不是用这个流程建的研究项目（里面没有 CLAUDE.md 和 tools/）。要新建项目请用 tools/new_project.py。",
        "no_savepoint": "存档工具（tools/savepoint.py）用不了，所以没有更新，什么都没有改。",
        "save_failed": "更新前的存档没有做成（{error}），所以没有更新，什么都没有改。",
        "download_failed": "没能从 GitHub 下载新版本（{error}）。什么都没有改，研究工作不受影响。可以稍后再试，或者在 "
                           "https://github.com/{repo} 点 Code → Download ZIP，解压后运行：{py} tools/update.py --from <解压出的文件夹>",
        "too_big": "下载到的文件太大（超过 {mb} MB），不像是这个流程，已放弃。",
        "bad_zip": "下载到的不是一个完好的 zip 文件，已放弃。什么都没有改。",
        "unsafe": "压缩包里有不安全的路径 {name!r}（会写到文件夹外面），已拒绝。什么都没有改。",
        "usage": "请说明新版本从哪里来：--download（从 GitHub 下载），或者 --from <文件夹>（已经下载好的一份）。两个只能选一个。",
        "error": "错误：{error}",
    },
    "en": {
        "plan": "Workflow update: preview (nothing has been changed yet)", "done": "The workflow has been updated",
        "from": "New version from: {source}", "commit": "Version: {commit}", "plugin_version": "Plugin version: {version}",
        "leak": "{file} in the new version contains the path of your home folder on this computer (most likely a change meant only "
                "for this computer); to keep it out of the project, nothing was updated and nothing was changed. "
                "Get a clean copy of the new version (for example with --download) and try again.",
        "add": ("Will be added", "Added"), "replace": ("Will be replaced (files you never changed)", "Replaced (files you never changed)"),
        "keep": ("Files you changed: yours stays, the new version will be put next to it as <name>.new",
                 "Files you changed: yours was kept, the new version is next to it as <name>.new"),
        "overwritten": ("Your version differs from the new one, but it will be replaced because of --overwrite (the old version goes into the save point)",
                        "Your version differed from the new one and was replaced because of --overwrite (the old version is in the save point)"),
        "gone": "No longer part of the workflow (not deleted; remove them yourself if you do not need them)",
        "skipped": "The new version wanted to write to a place that is never updated; skipped",
        "failed": "Could not be written (probably open in another program; close it and run the same command again)",
        "count": "{title} ({n}):", "more": "  … and {n} more",
        "same": "{n} files were already up to date.", "mine": "{n} files have your own changes and nothing new in this version; left alone.",
        "legacy": "This project was made before installations were recorded (.workflow.json), so there is no way to tell which files you changed. "
                  "Every file that differs from the new version is therefore treated as yours and kept.\n"
                  "If you never changed the rules or the tools, add --overwrite to the command to take the new versions (the old ones go into the save point).",
        "settings": ".claude/settings.json: your version was kept. The new version has these extra entries; the lead should add them once you agree:",
        "perm": "  permission ({list}): {rule}", "hook": "  hook ({event}{matcher}): {command}",
        "hook_replace": "  hook ({event}{matcher}): replace the old {old}{old_matcher} with {command} (do not keep both, or every event is recorded twice)", "matcher": ", matching {m}",
        "old_matcher": " (which matched {m})", "old_no_matcher": " (which had no matcher)",
        "other": "  other setting: {key}", "unreadable": "  (your settings.json is not valid JSON, so it cannot be compared entry by entry; compare it with settings.json.new)",
        "none_new": "  (no new permissions or hooks; only the wording differs)",
        "savepoint": "The state before the update was saved: {id}", "where": "Location: {zip}", "undo": "To undo this update: {cmd}",
        "undo_adapt": "After undoing, also run {py} tools/adapt.py so the files for {lead} follow the old rules again.",
        "relink": "The activity hooks for {lead} still point at another folder (this project was copied or moved). Run the same command again with --yes to generate them again.",
        "adapt_ok": "The lead is not Claude: the files for {lead} were generated again.",
        "adapt_failed": "The lead is not Claude, but its files could not be generated again ({error}). Run: {py} tools/adapt.py",
        "uptodate": "Already up to date; nothing to change.", "nothing": "There is nothing to write this time.",
        "next_plan": "This was only a preview. To update, run the same command again with --yes; a save point is made first.",
        "next_done": "Usually there is nothing more to do. If the dashboard is open, close it and open it again.",
        "pending": "New versions left by an earlier update, not merged yet",
        "next_merge": "Files with a .new copy: the lead should merge the two versions (or simply take the new one), then delete the .new file.",
        "label": "before updating the workflow",
        "same_folder": "The new version and the project to update are the same folder ({path}); there is nothing to update. Use --project to name your research project.",
        "no_source": "The folder with the new version was not found: {path}",
        "unreadable": "{path} in the new version cannot be read ({error}), so nothing was updated and nothing was changed. If another program has it open, close it and try again.",
        "not_source": "{path} does not look like a complete copy of this workflow (no CLAUDE.md and tools/new_project.py in it).",
        "not_project": "{path} is not a research project made with this workflow (no CLAUDE.md and tools/ in it). To make a new project use tools/new_project.py.",
        "no_savepoint": "The save point tool (tools/savepoint.py) cannot be used, so nothing was updated and nothing was changed.",
        "save_failed": "The save point before the update could not be made ({error}), so nothing was updated and nothing was changed.",
        "download_failed": "The new version could not be downloaded from GitHub ({error}). Nothing was changed and your research is not affected. Try again later, "
                           "or open https://github.com/{repo}, click Code → Download ZIP, unzip it and run: {py} tools/update.py --from <the unzipped folder>",
        "too_big": "The downloaded file is too large (over {mb} MB) to be this workflow; given up.",
        "bad_zip": "What was downloaded is not a sound zip file; given up. Nothing was changed.",
        "unsafe": "The archive contains an unsafe path {name!r} (it would be written outside the folder); refused. Nothing was changed.",
        "usage": "Say where the new version comes from: --download (from GitHub) or --from <folder> (a copy you already have). Only one of the two.",
        "error": "Error: {error}",
    },
}

LANG: str | None = None          # "zh" or "en" from --lang; None: the project's team.json decides
_DOWNLOADS: list[Path] = []      # temp folders made by download(); cleanup() removes them
_COMMITS: dict[str, str] = {}    # downloaded source folder -> the commit GitHub says it is


def lang() -> str:
    """--lang when it was given; else the language of the project being updated ("" or no team.json means Chinese)."""
    if LANG in TEXT:
        return LANG
    return "en" if _team().get("language") == "en" else "zh"


def say(key: str, **values: object) -> str:
    return TEXT[lang()][key].format(**values)


def _team() -> dict:
    try:
        data = json.loads((ROOT / "team.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _py() -> str:
    return "python" if os.name == "nt" or shutil.which("python") else "python3"


# ---------------------------------------------------------------- what may be touched

def protected(rel: str) -> bool:
    """True for a place an update never writes to: the research, the settings of this computer, the records."""
    rel = "/".join(part.rstrip(". ").casefold() for part in rel.replace("\\", "/").split("/"))
    if any(rel.startswith(d + "/") for d in ALLOWED_DIRS):
        return False
    return rel in PROTECTED_FILES or any(rel == d or rel.startswith(d + "/") for d in PROTECTED_DIRS)


def _writable(rel: str) -> bool:
    """Whether the update may write this file: not protected, and really inside the project (a link
    or a Windows short name on the way must not lead into the research or out of the folder)."""
    if protected(rel) or os.path.islink(ROOT / rel):
        return False
    root = os.path.realpath(ROOT)
    try:
        real = Path(os.path.realpath(ROOT / rel)).relative_to(root).as_posix()
    except ValueError:
        return False
    return not protected(real)


def _lists(source: Path) -> tuple[list[str], list[str]]:
    """FILES and FOLDERS as the SOURCE's new_project.py spells them. That file is read as text and
    never run: a newer workflow may consist of more files than this copy of update.py knows."""
    found: dict[str, list[str]] = {}
    try:
        text = (source / "tools" / "new_project.py").read_bytes()[:2**20].decode("utf-8")
        for node in ast.parse(text).body:
            if (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                    and node.targets[0].id in ("FILES", "FOLDERS")):
                value = ast.literal_eval(node.value)
                if isinstance(value, list) and all(isinstance(v, str) for v in value):
                    found[node.targets[0].id] = value
    except (OSError, ValueError, SyntaxError, RecursionError, MemoryError):
        pass  # unreadable: go by the lists this copy knows
    return found.get("FILES", new_project.FILES), found.get("FOLDERS", new_project.FOLDERS)


def _record() -> dict:
    """The project's .workflow.json, or {} when there is none (or it cannot be read)."""
    try:
        data = json.loads((ROOT / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) and isinstance(data.get("files"), dict) else {}


def _same(a: bytes, b: bytes) -> bool:
    """The same content; a file that only got other line endings (an editor, a zip tool) still counts."""
    return a == b or a.replace(b"\r\n", b"\n") == b.replace(b"\r\n", b"\n")


def _matches(data: bytes, digest: object) -> bool:
    """Whether `data` is the content recorded as `digest`, also when only its line endings changed
    since (an editor on Windows, or a copy with Windows line endings that an editor turned back)."""
    if not isinstance(digest, str):
        return False
    unix = data.replace(b"\r\n", b"\n")
    return digest in {new_project.sha256(data), new_project.sha256(unix), new_project.sha256(unix.replace(b"\n", b"\r\n"))}


def _read(path: Path) -> bytes:
    """A file of the new version; one that cannot be read stops the plan with a plain sentence."""
    try:
        return path.read_bytes()
    except OSError as e:
        raise ValueError(say("unreadable", path=path, error=e.strerror or type(e).__name__)) from e


# ---------------------------------------------------------------- settings.json

def settings_news(mine: str, theirs: str) -> dict:
    """What the new settings.json has that the project's does not: {"permissions": [{"list", "rule"}],
    "hooks": [{"event", "matcher", "command"}], "replace_hooks": [{"event", "matcher", "old", "old_matcher", "command"}] (the same
    hook script under a new command line or matcher: the old line must go, or the script runs twice), "other": [top-level keys], "unreadable": bool}. "unreadable": the project's file is not valid
    JSON, so nothing could be compared and the lists are empty."""
    out: dict = {"permissions": [], "hooks": [], "replace_hooks": [], "other": [], "unreadable": False}

    def load(text: str) -> dict | None:
        try:
            data = json.loads(text)
        except ValueError:
            return None
        return data if isinstance(data, dict) else None

    new, old = load(theirs), load(mine)
    if new is None:
        return out
    if old is None:  # nothing to compare with: listing everything as "new" would only mislead
        out["unreadable"] = True
        return out

    def section(data: dict, key: str) -> dict:
        return data[key] if isinstance(data.get(key), dict) else {}

    for name, rules in section(new, "permissions").items():
        have = section(old, "permissions").get(name)
        if isinstance(rules, list):
            out["permissions"] += [{"list": name, "rule": r} for r in rules
                                   if isinstance(r, str) and not (isinstance(have, list) and r in have)]
        elif rules != have:
            out["other"].append(f"permissions.{name}")

    def hooks(data: dict) -> list[tuple[str, str, str]]:
        found = []
        for event, groups in section(data, "hooks").items():
            for group in groups if isinstance(groups, list) else []:
                if not isinstance(group, dict):
                    continue
                for hook in group.get("hooks") if isinstance(group.get("hooks"), list) else []:
                    if isinstance(hook, dict):
                        found.append((str(event), str(group.get("matcher", "")), str(hook.get("command", hook.get("type", "")))))
        return found

    have_hooks = set(hooks(old))
    wanted = set(hooks(new))
    out["replace_hooks"] = []
    for e, m, c in dict.fromkeys(hooks(new)):
        if (e, m, c) in have_hooks:
            continue
        # The same hook script under a new command line (e.g. a shell-neutral form): adding it beside the old
        # one would run the script twice per event, so report it as a replacement of the old line.
        script = next((s for s in ("dashboard_hook.py",) if s in c), "")
        # The matcher may have changed too (e.g. widened): the old line is found by event and script alone,
        # unless the new version still has that very line.
        olds = sorted({(om, oc) for oe, om, oc in have_hooks
                       if script and oe == e and script in oc and (oe, om, oc) not in wanted})
        if olds:
            out["replace_hooks"] += [{"event": e, "matcher": m, "old": oc, "old_matcher": om, "command": c} for om, oc in olds]
        else:
            out["hooks"].append({"event": e, "matcher": m, "command": c})
    out["other"] += [key for key in new if key not in ("permissions", "hooks") and new[key] != old.get(key)]
    return out


# ---------------------------------------------------------------- the plan

def _check_project() -> None:
    """Refuse a folder that is not a research project made with this workflow (nothing is poured into it)."""
    if not ((ROOT / MANIFEST).is_file() or ((ROOT / "CLAUDE.md").is_file() and (ROOT / "tools").is_dir())):
        raise ValueError(say("not_project", path=ROOT))


def _source(source: Path) -> Path:
    source = Path(source).expanduser()
    if not source.is_dir():
        raise ValueError(say("no_source", path=source))
    source = source.resolve()
    if ROOT.is_dir() and os.path.samefile(source, ROOT):
        raise ValueError(say("same_folder", path=source))
    if not (source / "CLAUDE.md").is_file() or not (source / "tools" / "new_project.py").is_file():
        raise ValueError(say("not_source", path=source))
    _check_project()
    return source


def _plan(source: Path, overwrite: bool) -> tuple[dict, dict[str, bytes], dict[str, str], dict[str, str]]:
    """(the plan, the new content of every file the plan writes, the record to write when all goes well,
    and the files kept for the user: {path: SHA-256 of the user's file as it was kept})."""
    source = _source(source)
    record = _record()
    recorded: dict = record.get("files", {})
    were_kept = record.get("kept") if isinstance(record.get("kept"), dict) else {}
    files, folders = _lists(source)
    commit = _COMMITS.get(str(source)) or new_project.git_commit(source)
    out = {"source": str(source), "project": str(ROOT), "commit": commit,
           "plugin_version": "" if commit else new_project.plugin_version(source),
           "installed_commit": str(record.get("commit", "")), "has_record": bool(record), "overwrite": overwrite,
           "add": [], "replace": [], "overwritten": [], "keep": [], "new_copies": [], "pending": [], "mine": [], "same": [],
           "gone": [], "stale": [], "skipped": [], "settings": None}
    content: dict[str, bytes] = {}
    hashes: dict[str, str] = {}
    kept: dict[str, str] = {}
    listed = set()

    def leftover(rel: str, offered: bytes | None, new: bytes) -> None:
        """A .new copy from an earlier update, next to a file that is being replaced now."""
        if offered is None:
            return
        if offered and _same(offered, new):
            out["stale"].append(rel + NEW)  # holds nothing the replaced file will not: tidied away
        else:
            out["pending"].append(rel + NEW)  # different (perhaps half merged by the user): left, and said

    for rel in new_project.workflow_files(source, files, folders):
        listed.add(rel.casefold())
        if not _writable(rel):
            out["skipped"].append(rel)
            continue
        new = _read(source / rel)
        target, was = ROOT / rel, recorded.get(rel)
        try:
            old = target.read_bytes()
        except OSError:
            old = None
        try:
            offered = (ROOT / (rel + NEW)).read_bytes() if (ROOT / (rel + NEW)).is_file() else None
        except OSError:
            offered = b""  # there, but open in another program: not tidied away, not counted as merged
        if old is None and not os.path.lexists(target):
            out["add"].append(rel)
        elif old is None:  # a folder sits where the file should be, or it cannot be read: not ours to replace
            out["skipped"].append(rel)
            continue
        elif _same(old, new):
            out["same"].append(rel)
            hashes[rel] = new_project.sha256(old)
            if offered and _same(offered, new):
                out["stale"].append(rel + NEW)  # a .new copy from an earlier update that has been merged since
            continue
        elif _matches(old, was):
            out["replace"].append(rel)  # as installed (line endings aside): the user never changed it
        elif _matches(new, was):
            still_kept = _matches(old, were_kept.get(rel))  # as an earlier update kept it, untouched since
            if overwrite and rel != SETTINGS and (offered is not None or still_kept):
                # kept by an earlier update (a project made before the record, where the user was not sure):
                # --overwrite in a later run takes the new version after all
                out["replace"].append(rel)
                out["overwritten"].append(rel)
                leftover(rel, offered, new)
            else:
                out["mine"].append(rel)  # the user's own change, and this version brings nothing new for the file
                hashes[rel] = was
                if still_kept:
                    kept[rel] = were_kept[rel]
                if offered is not None:
                    out["pending"].append(rel + NEW)  # offered by an earlier update, not merged yet
                continue
        elif overwrite and rel != SETTINGS:
            out["replace"].append(rel)
            out["overwritten"].append(rel)
            leftover(rel, offered, new)
        else:
            out["keep"].append(rel)
            out["pending"].append(rel + NEW)
            hashes[rel] = new_project.sha256(new)  # the version that was offered: it is not offered again
            kept[rel] = new_project.sha256(old)  # and the user's file as it was kept: --overwrite can still tell it later
            if rel == SETTINGS:
                out["settings"] = settings_news(old.decode("utf-8", "replace"), new.decode("utf-8", "replace"))
            if offered and _same(offered, new):
                continue  # the .new copy is already there
            out["new_copies"].append(rel + NEW)
            content[rel + NEW] = new
            continue
        content[rel] = new
        hashes[rel] = new_project.sha256(new)
    for rel, was in recorded.items():  # once part of the workflow, not any more: say so, delete nothing
        if isinstance(rel, str) and rel.casefold() not in listed and new_project.clean_rel(rel) and (ROOT / rel).is_file():
            out["gone"].append(rel)
            hashes[rel] = was
    for rel, data in content.items():  # a change that belongs to this computer only never travels into a project
        if new_project.leaks_home(data):
            raise ValueError(say("leak", file=rel[:-len(NEW)] if rel.endswith(NEW) else rel))  # workflow files never end in .new
    for key in ("add", "replace", "keep", "mine", "same", "gone", "stale", "skipped", "new_copies", "overwritten", "pending"):
        out[key].sort()
    out["changes"] = len(out["add"]) + len(out["replace"]) + len(out["new_copies"])
    # a non-Claude lead's hooks that still name the folder the project was copied or moved from
    out["relink"] = (_lead() or "") if _lead_hooks_stale() else ""
    out["up_to_date"] = not out["changes"] and not out["keep"] and not out["relink"]
    return out, content, hashes, kept


def plan(source: Path, overwrite: bool = False) -> dict:
    """What an update from `source` would do to the project (ROOT). Changes nothing.

    Lists of project-relative paths: "add", "replace", "keep" (the user's version stays; "new_copies"
    are the <name>.new files to write, "pending" all .new files that wait to be merged, also those
    of earlier updates), "mine" (changed by the user, nothing new), "same", "gone" (no
    longer in the workflow; never deleted), "stale" (.new copies that were merged since: apply removes
    them, they hold nothing the file next to them does not), "skipped".
    "settings": what is new in settings.json when it is kept (see settings_news), else None.
    "has_record": False for a project made before .workflow.json existed. "changes": how many files
    would be written. "relink": the non-Claude lead whose generated hooks name another folder (the project
    was copied or moved), else ""; apply generates its files again even when no file changes. "commit" / "plugin_version": which version the source is ("" when unknown). Raises ValueError with a plain sentence when the update cannot be planned."""
    return _plan(source, overwrite)[0]


# ---------------------------------------------------------------- doing it

def _savepoint() -> types.ModuleType | None:
    try:
        import savepoint
    except Exception:  # missing, or broken: either way there is no backup, so there is no update
        return None
    return savepoint


def _lead() -> str | None:
    """The project's lead when it is not Claude (its files are generated by tools/adapt.py), else None."""
    lead = _team().get("lead")
    return None if not isinstance(lead, str) or lead in ("", "claude") else lead


def _in_project(task: str) -> object:
    """Run adapt.<task>() for the project being updated (ROOT), not for the folder this script lies in."""
    import adapt
    import team_config
    inventory = adapt.inventory  # finds the project's own skills (.claude/skills) from its ROOT
    saved = (adapt.ROOT, team_config.ROOT, team_config.PATH, inventory.ROOT)
    adapt.ROOT = team_config.ROOT = inventory.ROOT = ROOT
    team_config.PATH = ROOT / "team.json"
    try:
        return getattr(adapt, task)()
    finally:
        adapt.ROOT, team_config.ROOT, team_config.PATH, inventory.ROOT = saved


def _lead_hooks_stale() -> bool:
    """Whether a non-Claude lead's generated hooks name another folder (the project was copied or moved)."""
    if not _lead():
        return False
    try:
        return bool(_in_project("hooks_stale"))
    except Exception:  # an older adapt.py without the check, or a broken one: nothing to say
        return False


def _follow_lead() -> dict | None:
    """Generate the files of a lead other than Claude again (AGENTS.md and the like), so they follow the new rules."""
    lead = _lead()
    if not lead:
        return None
    try:
        result = _in_project("apply")
        return {"ok": True, "lead": lead, "written": list(result.get("written", [])), "notes": list(result.get("notes", []))}
    except Exception as e:  # the update itself is done; the user is told how to do this step by hand
        return {"ok": False, "lead": lead, "error": str(e) or type(e).__name__}


def apply(source: Path, overwrite: bool = False) -> dict:
    """Update the project (ROOT) from `source`: a save point first, then the plan, then .workflow.json.

    Returns the plan plus "applied", "savepoint" (id or None when there was nothing to write),
    "savepoint_zip", "failed" ([{"path", "error"}]) and "adapt" (None, or what happened when the
    files of a non-Claude lead were generated again). Raises ValueError, with nothing changed,
    when the update cannot be planned or the save point cannot be made."""
    out, content, hashes, kept = _plan(source, overwrite)
    out.update(applied=True, savepoint=None, savepoint_zip=None, failed=[], adapt=None)
    record = _record()
    source_dir = Path(out["source"])
    if out["changes"]:
        sp = _savepoint()
        if sp is None:
            raise ValueError(say("no_savepoint"))
        try:
            saved_root = sp.ROOT
            sp.ROOT = ROOT  # the save point tool next to this script, at work in the project being updated
            try:
                saved = sp.save(say("label"), kind="manual")
            finally:
                sp.ROOT = saved_root
            if not isinstance(saved, dict) or not saved.get("id"):
                raise ValueError("no save point was made")
        except Exception as e:  # whatever went wrong, there is no backup: stop before the first write
            raise ValueError(say("save_failed", error=str(e) or type(e).__name__)) from e
        out["savepoint"], out["savepoint_zip"] = saved.get("id"), saved.get("zip")
        backed_up = {os.path.normcase(f.get("path", "")) for f in saved.get("files", []) if isinstance(f, dict)}

        def failed(rel: str, error: object, was_kept: bool = False) -> None:
            out["failed"].append({"path": rel, "error": str(error)})
            origin = rel[:-len(NEW)] if was_kept else rel
            hashes.pop(origin, None)
            if origin in record.get("files", {}):
                hashes[origin] = record["files"][origin]  # as it was: the next update tries again
            kept.pop(origin, None)
            if isinstance(record.get("kept"), dict) and origin in record["kept"]:
                kept[origin] = record["kept"][origin]

        for rel in out["add"] + out["replace"]:
            if rel in out["overwritten"] and os.path.normcase(rel) not in backed_up:
                failed(rel, "not in the save point")  # the user's version could not be brought back: leave it
                continue
            try:
                new_project.write_atomic(ROOT / rel, content[rel], new_project.file_mode(source_dir / rel))
            except OSError as e:
                failed(rel, e)
        for rel in out["new_copies"]:
            if os.path.lexists(ROOT / rel) and os.path.normcase(rel) not in backed_up:
                failed(rel, "not in the save point", was_kept=True)  # an earlier .new, perhaps half merged: leave it
                continue
            try:
                new_project.write_atomic(ROOT / rel, content[rel])
            except OSError as e:
                failed(rel, e, was_kept=True)
    undone = {f["path"] for f in out["failed"]}
    for rel in out["stale"]:
        if rel[:-len(NEW)] in undone:
            continue  # the file next to it was not replaced after all: the copy still says what is new
        try:
            os.unlink(ROOT / rel)  # nothing is lost: it has the same content as the file next to it
        except OSError:
            pass
    plugin_version = out["plugin_version"]
    if (out["changes"] or hashes != record.get("files") or (out["commit"] and out["commit"] != record.get("commit"))
            or (plugin_version and plugin_version != record.get("plugin_version")) or kept != (record.get("kept") or {})):
        try:
            # a source without a .git folder (a plugin's copy) has no commit to name: after a real update the
            # old one would be wrong, so it is left empty; the same goes for a plugin version
            changed = bool(out["changes"])
            commit = out["commit"] or ("" if changed else str(record.get("commit", "")))
            if not plugin_version and not out["commit"] and not changed:
                plugin_version = str(record.get("plugin_version", ""))
            new_project.write_manifest(ROOT, hashes, commit, keep=record or {"installed": None},
                                       extra={"plugin_version": plugin_version, "kept": dict(sorted(kept.items()))})
        except OSError as e:
            out["failed"].append({"path": MANIFEST, "error": str(e)})
    if out["changes"] or out["relink"]:  # also when only the hooks name a folder the project was moved from
        out["adapt"] = _follow_lead()
    undone = {f["path"] for f in out["failed"]}
    for key in ("add", "replace", "overwritten", "new_copies"):  # what failed is reported as failed, not as done
        out[key] = [rel for rel in out[key] if rel not in undone]
    return out


# ---------------------------------------------------------------- getting the new version

def fetch(url: str) -> bytes:
    """One request, with a timeout. Tests replace this function; nothing about the user is sent."""
    request = urllib.request.Request(url, headers={"User-Agent": "easy-auto-research-update", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
        if not str(response.geturl()).startswith("https://"):
            raise ValueError("not https")
        return response.read(MAX_DOWNLOAD_MB * 2**20 + 1)


def unpack(data: bytes, dest: Path) -> Path:
    """Unpack a downloaded zip into the (new, empty) folder `dest` and return the folder that holds the
    workflow. Every name is checked before anything is written; links are never created; nothing is run."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_MEMBERS or sum(i.file_size for i in infos) > MAX_UNPACKED_MB * 2**20:
                raise ValueError(say("too_big", mb=MAX_UNPACKED_MB))
            names = {}
            for info in infos:
                name = info.filename.replace("\\", "/")
                rel = new_project.clean_rel(name.rstrip("/"))
                if rel is None or name.startswith("/") or re.match(r"[A-Za-z]:", name):
                    raise ValueError(say("unsafe", name=info.filename))
                names[info.filename] = rel
            for info in infos:
                if info.is_dir() or stat.S_ISLNK(info.external_attr >> 16):
                    continue
                target = dest / names[info.filename]
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as member, open(target, "wb") as f:
                    shutil.copyfileobj(member, f)
            comment = zf.comment.decode("ascii", "replace").strip()
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError, OSError) as e:
        raise ValueError(say("bad_zip")) from e
    tops = [p for p in dest.iterdir()]
    source = tops[0] if len(tops) == 1 and tops[0].is_dir() else dest  # GitHub puts everything in one folder
    if re.fullmatch(r"[0-9a-f]{40}", comment):
        _COMMITS[str(source.resolve())] = comment  # GitHub writes the commit into the zip's comment
    return source


def download() -> Path:
    """Fetch the newest version of the public template into a temp folder and return that folder.
    Call cleanup() when done with it. Raises ValueError with a plain sentence when it cannot be had."""
    try:
        data = fetch(ARCHIVE_URL.format(repo=REPO))
    except (OSError, ValueError, http.client.HTTPException) as e:  # no network, a refusal (HTTPError), a timeout
        why = f"HTTP {e.code}" if isinstance(e, urllib.error.HTTPError) else getattr(e, "reason", None) or e or type(e).__name__
        raise ValueError(say("download_failed", error=why, repo=REPO, py=_py())) from e
    if len(data) > MAX_DOWNLOAD_MB * 2**20:
        raise ValueError(say("too_big", mb=MAX_DOWNLOAD_MB))
    holder = Path(tempfile.mkdtemp(prefix="ear-update-"))
    _DOWNLOADS.append(holder)
    return unpack(data, holder)


def cleanup() -> None:
    """Remove the temp folders that download() made."""
    while _DOWNLOADS:
        holder = _DOWNLOADS.pop()
        for key in [k for k in _COMMITS if Path(k) == holder or holder in Path(k).parents]:
            del _COMMITS[key]
        shutil.rmtree(holder, ignore_errors=True)


# ---------------------------------------------------------------- the report

def _quote(arg: str) -> str:
    """One argument as it can be pasted into a shell (as tools/savepoint.py does it)."""
    if os.name != "nt":
        return shlex.quote(arg)
    return arg if re.fullmatch(r"[\w./\\:+-]+", arg) else '"' + arg.replace('"', '\\"') + '"'


def _undo_paths(changed: list[str]) -> list[str]:
    """What the undo command names with --only: the folders the update wrote into, but never one
    that also holds research or the user's own files (experiments/, .claude/): there the file itself.
    Restoring a whole top folder would also take back the work done since the update."""
    out = set()
    for rel in changed:
        folder = rel.rsplit("/", 1)[0] if "/" in rel else ""
        low = folder.casefold()
        if not folder or protected(folder + "/x") or any(d.startswith(low + "/") for d in PROTECTED_DIRS + ALLOWED_DIRS):
            out.add(rel)
        else:
            out.add(folder)
    # a folder already named covers what lies inside it
    return sorted(p for p in out if not any(p.startswith(q + "/") for q in out if q != p))


def report(result: dict) -> str:
    """The plan or the result of an update as a short plain text, in the team's language."""
    t = TEXT[lang()]
    applied = bool(result.get("applied"))
    if result["changes"]:
        lines = [t["done"] if applied else t["plan"]]
    else:
        lines = [t["uptodate"] if result["up_to_date"] else t["nothing"]]
    if result.get("commit"):
        lines.append(t["commit"].format(commit=result["commit"][:12]))
    elif result.get("plugin_version"):
        lines.append(t["plugin_version"].format(version=result["plugin_version"]))

    def group(title: str, paths: list[str]) -> None:
        if paths:
            lines.append(t["count"].format(title=title, n=len(paths)))
            lines.extend(f"  {rel}" for rel in paths[:SHOWN])
            if len(paths) > SHOWN:
                lines.append(t["more"].format(n=len(paths) - SHOWN))

    group(t["add"][applied], result["add"])
    # a file replaced because of --overwrite differs from the new version: never listed as one the user never changed
    group(t["replace"][applied], [rel for rel in result["replace"] if rel not in result["overwritten"]])
    group(t["overwritten"][applied], result["overwritten"])
    group(t["keep"][applied], result["keep"])
    if result.get("settings") is not None:
        news = result["settings"]
        lines.append(t["settings"])
        lines.extend(t["perm"].format(**p) for p in news["permissions"])
        lines.extend(t["hook"].format(event=h["event"], command=h["command"],
                                      matcher=t["matcher"].format(m=h["matcher"]) if h["matcher"] else "") for h in news["hooks"])
        def old_matcher(h: dict) -> str:  # said only when the matcher changed too: the lead must find the old group
            m = h.get("old_matcher", h["matcher"])
            return "" if m == h["matcher"] else t["old_matcher"].format(m=m) if m else t["old_no_matcher"]

        lines.extend(t["hook_replace"].format(event=h["event"], old=h["old"], command=h["command"], old_matcher=old_matcher(h),
                                              matcher=t["matcher"].format(m=h["matcher"]) if h["matcher"] else "")
                     for h in news.get("replace_hooks", []))
        lines.extend(t["other"].format(key=key) for key in news["other"])
        if news["unreadable"]:
            lines.append(t["unreadable"])
        elif not (news["permissions"] or news["hooks"] or news.get("replace_hooks") or news["other"]):
            lines.append(t["none_new"])
    group(t["gone"], result["gone"])
    group(t["skipped"], result["skipped"])
    group(t["failed"], [f["path"] for f in result.get("failed", [])])
    if result["same"]:
        lines.append(t["same"].format(n=len(result["same"])))
    if result["mine"]:
        lines.append(t["mine"].format(n=len(result["mine"])))
    if not result["has_record"] and result["keep"]:
        lines.append(t["legacy"])
    if result.get("savepoint"):
        lines.append(t["savepoint"].format(id=result["savepoint"]))
        lines.append(t["where"].format(zip=result["savepoint_zip"]))
        changed = result["add"] + result["replace"]
        if changed:  # restore leaves the workflow's files alone unless they are named
            # the record goes back too (when there was one): else the next update takes the old files for the user's own
            paths = _undo_paths(changed) + ([MANIFEST] if result["has_record"] else [])
            lines.append(t["undo"].format(cmd=f"{_py()} tools/savepoint.py restore {_quote(result['savepoint'])} --only "
                                              + " ".join(_quote(p) for p in paths) + " --yes"))
            adapted = result.get("adapt")
            if adapted and adapted.get("ok"):  # the save point never holds a lead's generated files: adapt.py rebuilds them
                lines.append(t["undo_adapt"].format(py=_py(), lead=adapted["lead"]))
    if result.get("relink") and not applied:
        lines.append(t["relink"].format(lead=result["relink"]))
    adapt = result.get("adapt")
    if adapt:
        lines.append(t["adapt_ok"].format(lead=adapt["lead"]) if adapt["ok"]
                     else t["adapt_failed"].format(error=adapt["error"], py=_py()))
    if not applied and result["changes"]:
        lines.append(t["next_plan"])
    elif applied and result["changes"]:
        lines.append(t["next_done"])
    if result["pending"] and (applied or not result["changes"]):
        if not result["keep"]:
            group(t["pending"], result["pending"])
        lines.append(t["next_merge"])
    return "\n".join(lines)


# ---------------------------------------------------------------- command line

def main(argv: list[str] | None = None) -> int:
    global ROOT, LANG
    for stream in (sys.stdout, sys.stderr):  # the messages may be Chinese; a Windows pipe is often not UTF-8
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="source", metavar="FOLDER", help="a folder that holds the new version (the plugin's copy, or an unzipped download)")
    ap.add_argument("--download", action="store_true", help="fetch the new version from GitHub")
    ap.add_argument("--project", metavar="FOLDER", help="the research project to update (default: the one this script is in)")
    ap.add_argument("--yes", action="store_true", help="really update; without it only the plan is shown")
    ap.add_argument("--overwrite", action="store_true", help="also replace files that differ from the new version (never settings.json)")
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    ap.add_argument("--lang", choices=sorted(TEXT), help="the language of the messages (default: the project's team.json, else zh)")
    args = ap.parse_args(argv)
    saved_root = ROOT
    LANG = args.lang
    try:
        if args.project:
            ROOT = Path(args.project).expanduser().resolve()
        if bool(args.source) == args.download:
            print(say("error", error=say("usage")), file=sys.stderr)
            if args.json:
                print(json.dumps({"error": say("usage")}, ensure_ascii=False, indent=2))
            return 2
        if args.download:
            _check_project()  # a wrong --project is said at once, without a trip to GitHub
        source = download() if args.download else Path(args.source)
        result = apply(source, args.overwrite) if args.yes else plan(source, args.overwrite)
        print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else report(result))
        return 1 if result.get("failed") else 0
    except (ValueError, OSError) as e:  # expected problems: one plain sentence, no traceback
        print(say("error", error=e), file=sys.stderr)
        if args.json:
            print(json.dumps({"error": str(e)}, ensure_ascii=False, indent=2))
        return 1
    finally:
        cleanup()
        ROOT, LANG = saved_root, None


if __name__ == "__main__":
    sys.exit(main())

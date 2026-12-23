#!/usr/bin/env python3
"""Start a new research project: copy the workflow, and nothing else, into a new folder.

    python tools/new_project.py ../my-new-idea
    python tools/new_project.py "D:/研究/my new idea"      # spaces and Chinese names are fine
    python tools/new_project.py ../my-new-idea --lang en   # an English project (default: team.json, else Chinese)
    python tools/new_project.py ../my-new-idea --code-lang rust   # experiment code in Rust (default: python)

--lang sets the language of these messages, and is also saved as the new project's language
(its team.json), so its tools and its lead use that language from the start.
--code-lang (python, rust, cpp, julia or r) is saved as the new project's code_language: the main
language of its experiment code. The workflow's own tools stay Python. It can be changed later on
the dashboard. Either flag makes the new project's team.json; without both there is none until
the dashboard first opens.

The new folder gets the rules, the team members, the tools and the dashboard, with an empty
idea file and an untouched progress file. It does NOT get this project's idea, literature,
theory, experiments, paper, reviews, downloads, activity log, save points or team settings, nor
the template's own tests and CI (tests/, .github/): those check the template, not a research project.
A workflow file that names this computer's home folder (a machine-local edit, such as a preview
tool's launch.json) is never copied: nothing is created, and the message names the file.

It also writes .workflow.json into the new folder: which workflow files were copied and what
was in them (a SHA-256 each), and the commit they come from (when the source has a .git folder)
or else the plugin version (the name of the plugin's cache folder). tools/update.py reads it
later to tell the files you changed from the ones you did not, so an update never overwrites
your own changes.

Exit code: 0 = created, 1 = not created (one plain sentence on stderr), 2 = wrong usage.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import time
from pathlib import Path, PureWindowsPath

import team_config

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = Path(__file__).resolve().parent / "templates"
MANIFEST = ".workflow.json"     # in every project made here: what was installed (read by tools/update.py)
SOURCE = "easy-auto-research"

# the workflow itself: copied as it is, and kept up to date later by tools/update.py
FILES = ["CLAUDE.md", "README.md", "README.en.md", "CLAUDE.en.md", "GUIDE.en.md", "使用说明.md", "CHANGELOG.md", "LICENSE", ".gitignore", ".gitattributes",
         "启动面板.bat", "start_dashboard.sh", ".claude/settings.json", ".claude/launch.json"]
# tests/ and .github/ are the template's own checks: in a project they would fail once the research starts
FOLDERS = [".claude/agents", ".claude/commands", "tools", "experiments/src/_template"]
# where the research goes: created empty
EMPTY = ["literature/pdfs", "literature/external", "theory/checks", "experiments/src", "experiments/results",
         "experiments/figures", "paper", "reviews/raw", "reviews/discussions", "reviews/outbox", "reviews/inbox",
         "resources/skills_inbox"]
# without these the new folder would not be a working project: better to stop than to make half of one
REQUIRED = ["CLAUDE.md", ".claude/settings.json", "tools/dashboard.py", "tools/team_config.py"]
SKIP_DIRS = {"__pycache__", ".venv", "node_modules", ".pytest_cache"}
SKIP_ENDINGS = (".pyc", ".new", ".tmp")  # .new: a newer version that update.py left next to a file the user changed
SKIP = shutil.ignore_patterns("__pycache__", "*.pyc")  # the older name; kept for whoever still uses it
_HEX = re.compile(r"[0-9a-f]{40}([0-9a-f]{24})?")
# the last part of a plugin cache folder (~/.claude/plugins/cache/<marketplace>/<plugin>/<version>): a (short) commit or a version
_VERSION = re.compile(r"[0-9a-f]{7,64}|v?\d+(\.\d+){1,3}([-+][0-9A-Za-z.-]+)?")
LANG: str | None = None  # "zh" or "en" from --lang; None: the language in team.json

TEXT = {
    "zh": {
        "inside": "新项目不能建在当前项目的文件夹里面",
        "inside_other": "{parent} 已经是一个研究项目，新项目不能建在它里面。请换一个在它外面的文件夹",
        "bad_name": "Windows 的文件夹名不能含有 < > : \" | ? *，也不能以空格或句点结尾：“{name}”",
        "not_empty": "{dest} 已经存在而且不是空的",
        "is_file": "{dest} 是一个文件，不是文件夹。请换一个新文件夹的名字",
        "incomplete": "流程文件不完整（{root} 里缺少 {missing}），没有创建。请重新安装或重新下载这个流程。",
        "failed": "没有创建：{error}",
        "leak": "流程文件 {file} 里写着这台电脑上你的个人文件夹路径（多半是只属于这台电脑的改动），为了不把它带进项目，没有创建。"
                "请把这个文件改回原样，或者重新下载这个流程，再试一次。",
        "bad_code_lang": "不认识的编程语言 “{value}”：只能是 {choices}",
        "made": "已创建 {dest}（{n} 项）。",
        "next": "下一步：用 Claude Code 打开这个文件夹，在 00_idea/idea.md 里写下想法，然后输入 /kickoff。",
    },
    "en": {
        "inside": "a new project cannot be made inside the current project's folder",
        "inside_other": "{parent} is already a research project, so a new project cannot be made inside it. Choose a folder outside it",
        "bad_name": "Folder names on Windows cannot contain < > : \" | ? * or end in a space or dot: \"{name}\"",
        "not_empty": "{dest} already exists and is not empty",
        "is_file": "{dest} is a file, not a folder. Choose a name for a new folder",
        "incomplete": "The workflow files are incomplete ({missing} missing in {root}); nothing was created. Install or download the workflow again.",
        "failed": "Not created: {error}",
        "leak": "The workflow file {file} contains the path of your home folder on this computer (most likely a change meant only "
                "for this computer); to keep it out of the project, nothing was created. Put the file back as it was, or download "
                "the workflow again, and try once more.",
        "bad_code_lang": "Unknown programming language \"{value}\": choose one of {choices}",
        "made": "Created {dest} ({n} items).",
        "next": "Next: open this folder in Claude Code, write your idea in 00_idea/idea.md, then type /kickoff.",
    },
}


def lang() -> str:
    """--lang when it was given; else the language of the project this script is in ("" or no team.json means Chinese)."""
    if LANG in TEXT:
        return LANG
    try:
        data = json.loads((ROOT / "team.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "zh"
    return "en" if isinstance(data, dict) and data.get("language") == "en" else "zh"


def say(key: str, **values: object) -> str:
    return TEXT[lang()][key].format(**values)


# ---------------------------------------------------------------- shared with tools/update.py

def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def clean_rel(rel: object) -> str | None:
    """A relative path that stays inside its folder, with forward slashes; None for anything else."""
    if not isinstance(rel, str):
        return None
    text = rel.replace("\\", "/").strip("/")
    parts = text.split("/")
    if not text or rel.startswith(("/", "\\")) or ":" in text or "\x00" in text or any(p in ("", ".", "..") for p in parts):
        return None
    return text


def _text_name(rel: str) -> bool:
    """A name that can be written into .workflow.json (UTF-8). A broken name (a lone surrogate, which
    Windows allows) would make the record impossible to write after every file was already copied."""
    try:
        rel.encode("utf-8")
    except UnicodeError:
        return False
    return True


def workflow_files(source: Path | None = None, files: list[str] | None = None, folders: list[str] | None = None) -> list[str]:
    """Every file the workflow consists of in `source` (default: this project), as relative paths
    with forward slashes: the FILES that exist, and everything inside FOLDERS. Links are never
    followed, and caches, temp files, .new copies and names that are not valid text are left out."""
    root = Path(source) if source is not None else ROOT
    out: list[str] = []
    for rel in (FILES if files is None else files):
        rel = clean_rel(rel)
        if rel and _text_name(rel) and (root / rel).is_file() and not (root / rel).is_symlink() and not rel.endswith(SKIP_ENDINGS):
            out.append(rel)
    for rel in (FOLDERS if folders is None else folders):
        rel = clean_rel(rel)
        if not rel or not _text_name(rel) or not (root / rel).is_dir() or (root / rel).is_symlink():
            continue
        for folder, dirs, names in os.walk(root / rel):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and _text_name(d) and not os.path.islink(os.path.join(folder, d)))
            for name in sorted(names):
                full = Path(folder) / name
                if not name.endswith(SKIP_ENDINGS) and _text_name(name) and full.is_file() and not full.is_symlink():
                    out.append(full.relative_to(root).as_posix())
    return list(dict.fromkeys(out))  # a file named twice counts once


def plugin_version(source: Path | None = None) -> str:
    """The version of a plugin's copy of the workflow, as Claude Code names its cache folder
    (.../cache/<marketplace>/<plugin>/<version>: a commit, shortened, or a version number), or the
    version in its .release file (the desktop app's copy). "" when `source` has a .git folder (its
    commit says more) or neither looks like a version."""
    root = Path(source) if source is not None else ROOT
    if os.path.lexists(root / ".git"):
        return ""
    try:  # the desktop app's copy says its version in .release (written when the app is built)
        release = (root / ".release").read_text(encoding="utf-8").strip()
        if _VERSION.fullmatch(release):
            return release
    except (OSError, UnicodeDecodeError):
        pass
    name = root.name
    return name if _VERSION.fullmatch(name) else ""


def home_paths() -> list[str]:
    """This computer's home folder, as it may be written in a file: with forward slashes first, then
    (on Windows) with backslashes and with the doubled backslashes of JSON. [] when it is too short
    to look for without false alarms (a home folder right under the root, such as /root)."""
    try:
        home = Path.home()
    except (RuntimeError, KeyError, OSError):
        return []
    if len(home.parts) < 3:
        return []
    out = [home.as_posix().rstrip("/")]
    if os.name == "nt":
        out += [out[0].replace("/", "\\"), out[0].replace("/", "\\\\")]
    return list(dict.fromkeys(out))


def leaks_home(data: bytes) -> bool:
    """Whether a file names this computer's home folder (or something inside it): such a file holds a
    change that belongs to this computer only, and must not travel into a project."""
    homes = home_paths()
    if not homes:
        return False
    text = data.decode("utf-8", "ignore")
    flags = re.IGNORECASE if os.name == "nt" else 0  # Windows paths ignore case
    return any(re.search(re.escape(home) + r"(?![\w.-])", text, flags) for home in homes)


def git_commit(source: Path | None = None) -> str:
    """The commit the workflow files in `source` come from, read from the .git folder as plain
    text (git itself is never run). "" when there is no .git folder or it cannot be told."""
    root = Path(source) if source is not None else ROOT
    try:
        git = root / ".git"
        if git.is_file():  # a worktree: the file says where the real folder is
            m = re.match(r"gitdir:\s*(.+)", git.read_text(encoding="utf-8").strip())
            if not m:
                return ""
            git = (root / m.group(1).strip()).resolve()
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        if not head.startswith("ref:"):
            return head if _HEX.fullmatch(head) else ""  # a checked-out commit
        ref = head[4:].strip()
        if not re.fullmatch(r"refs/[\w./-]+", ref) or ".." in ref:
            return ""
        places = [git]
        if (git / "commondir").is_file():  # a worktree keeps its branches in the main .git folder
            places.append((git / (git / "commondir").read_text(encoding="utf-8").strip()).resolve())
        for place in places:
            if (place / ref).is_file():
                text = (place / ref).read_text(encoding="utf-8").strip()
                return text if _HEX.fullmatch(text) else ""
        for place in places:  # git packs old branch files into one list
            if (place / "packed-refs").is_file():
                for line in (place / "packed-refs").read_text(encoding="utf-8", errors="replace").splitlines():
                    value, _, name = line.partition(" ")
                    if name.strip() == ref and _HEX.fullmatch(value):
                        return value
    except (OSError, ValueError):
        pass
    return ""


def write_atomic(path: Path, data: bytes, mode: int | None = None) -> None:
    """Write through a temp file in the same folder, so a crash never leaves half a file. Where
    there are permission bits, `mode` says which the file gets (always writable by its owner)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name[:80]}.{os.getpid()}.tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if os.name == "posix" and mode is not None:
            os.chmod(tmp, mode | stat.S_IWUSR)
        if os.name == "nt" and path.is_file() and not os.access(path, os.W_OK):
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)  # Windows will not replace a read-only file
        team_config.replace(tmp, path)
    finally:
        try:
            os.unlink(tmp)  # our own temp file; gone already when the replace worked
        except OSError:
            pass


def file_mode(path: Path) -> int | None:
    """The permission bits to give a copy of this file (a script stays executable), or None."""
    try:
        return stat.S_IMODE(os.stat(path).st_mode) if os.name == "posix" else None
    except OSError:
        return None


def write_manifest(dest: Path, files: dict[str, str], commit: str, keep: dict | None = None,
                   extra: dict | None = None) -> dict:
    """Write .workflow.json into the project `dest`. `keep` is the record that was there before:
    its "installed" time and any fields this version does not know stay as they were. `extra`:
    more fields to set (tools/update.py: "plugin_version", "kept")."""
    now = time.time()
    record = dict(keep or {})
    record.update({"source": SOURCE, "installed": record.get("installed") or now, "commit": commit,
                   "files": dict(sorted(files.items()))})
    record.update(extra or {})
    if keep:
        record["updated"] = now
    write_atomic(dest / MANIFEST, (json.dumps(record, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))
    return record


# ---------------------------------------------------------------- making a project

def _undo_create(dest: Path, existed: bool) -> None:
    """Take back a project that could not be finished, so the same command works again (otherwise
    the folder is "not empty" from then on). Everything in it was made here: it was empty before."""
    def unlock(func, path, _info) -> None:  # a read-only file on Windows: make it writable, try once more
        try:
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            func(path)
        except OSError:
            pass

    def remove(folder: Path) -> None:
        if sys.version_info >= (3, 12):
            shutil.rmtree(folder, onexc=unlock)
        else:
            shutil.rmtree(folder, onerror=unlock)

    if not existed:
        remove(dest)
        return
    try:
        children = list(dest.iterdir())
    except OSError:
        return
    for child in children:
        if child.is_dir() and not child.is_symlink():
            remove(child)
        else:
            unlock(os.unlink, child, None)


_WINDOWS_BAD = set('<>:"|?*') | {chr(c) for c in range(32)}


def bad_windows_name(dest: Path | str) -> str | None:
    """The first folder name in `dest`, as the user typed it, that Windows cannot make: one with
    < > : " | ? * or a control character in it, or one that ends in a space or a dot. None when
    every name is fine. The drive (C:) and the . and .. steps are not names and are skipped."""
    path = PureWindowsPath(dest)
    for part in path.parts[1:] if path.anchor else path.parts:
        if part in (".", ".."):
            continue
        if any(ch in _WINDOWS_BAD for ch in part) or part.endswith((" ", ".")):
            return part
    return None


def is_project(folder: Path) -> bool:
    """Whether `folder` holds a research project (it has .workflow.json) or a copy of the workflow
    itself (CLAUDE.md next to tools/dashboard.py)."""
    try:
        return (folder / MANIFEST).is_file() or ((folder / "CLAUDE.md").is_file() and (folder / "tools" / "dashboard.py").is_file())
    except OSError:
        return False


def create(dest: Path, language: str | None = None, code_language: str | None = None) -> list[str]:
    """Make a new project in `dest` (which must not exist yet, or be an empty folder). Returns what
    was made. Raises ValueError (plain sentence) or OSError; either way nothing is left behind.
    `language` ("zh" or "en") and `code_language` (a key of team_config.CODE_LANGUAGES): saved in the
    new project's team.json; with neither, no team.json is written."""
    if code_language is not None and code_language not in team_config.CODE_LANGUAGES:
        raise ValueError(say("bad_code_lang", value=code_language, choices=" / ".join(team_config.CODE_LANGUAGES)))
    if os.name == "nt":  # checked before resolve(), which quietly drops a trailing space
        bad = bad_windows_name(dest)
        if bad is not None:
            raise ValueError(say("bad_name", name=bad))
    dest = dest.resolve()
    if dest == ROOT or ROOT in dest.parents:
        raise ValueError(say("inside"))
    for parent in dest.parents:
        # inside another project, that project's save points would take in this one, and
        # restoring them would roll this one back; Claude Code would also load both rule files
        if is_project(parent):
            raise ValueError(say("inside_other", parent=parent))
    if dest.exists() and not dest.is_dir():
        raise ValueError(say("is_file", dest=dest))
    if dest.exists() and any(dest.iterdir()):
        raise ValueError(say("not_empty", dest=dest))
    missing = [rel for rel in REQUIRED if not (ROOT / rel).is_file()]
    if missing:
        raise ValueError(say("incomplete", root=ROOT, missing="、".join(missing)))
    for rel in workflow_files():  # before anything is made: nothing to take back
        if leaks_home((ROOT / rel).read_bytes()):
            raise ValueError(say("leak", file=rel))
    existed = dest.exists()
    try:
        return _fill(dest, language, code_language)
    except BaseException:  # also Ctrl+C: half a project would only confuse
        _undo_create(dest, existed)
        raise


def _fill(dest: Path, language: str | None = None, code_language: str | None = None) -> list[str]:
    made, hashes = [], {}
    for rel in workflow_files():
        # the content only: the source may be a read-only copy (a plugin's), and the project must stay editable
        data = (ROOT / rel).read_bytes()
        write_atomic(dest / rel, data, file_mode(ROOT / rel))
        hashes[rel] = sha256(data)
    made += [rel for rel in FILES if rel in hashes]
    made += [rel + "/" for rel in FOLDERS if (ROOT / rel).is_dir()]
    for rel in EMPTY:
        (dest / rel).mkdir(parents=True, exist_ok=True)
        (dest / rel / ".gitkeep").touch()
    for src in sorted(TEMPLATES.rglob("*")):  # the files that hold a project's state, in their untouched form
        if src.is_file():
            rel = src.relative_to(TEMPLATES)
            write_atomic(dest / rel, src.read_bytes())
            made.append(rel.as_posix())
    if language or code_language:  # --lang / --code-lang: the new project's tools and lead use them from the start
        settings = {**team_config.defaults(), "language": language or ""}
        if code_language:
            settings["code_language"] = code_language
        team_config.save(settings, dest / "team.json")
        made.append("team.json")
    write_manifest(dest, hashes, git_commit(), extra={"plugin_version": plugin_version()})
    return made


def main(argv: list[str] | None = None) -> int:
    global LANG
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dest", help="the folder to create")
    ap.add_argument("--lang", choices=sorted(TEXT), help="the language of the messages (default: team.json's, else zh)")
    ap.add_argument("--code-lang", choices=list(team_config.CODE_LANGUAGES), default=None,
                    help="the main language of the experiment code, saved in team.json (default: python)")
    args = ap.parse_args(argv)
    LANG = args.lang
    try:
        try:
            made = create(Path(args.dest).expanduser(), language=args.lang, code_language=args.code_lang)
        except (ValueError, OSError) as e:
            print(say("failed", error=e), file=sys.stderr)
            return 1
        print(say("made", dest=Path(args.dest).expanduser().resolve(), n=len(made)))
        print(say("next"))
        return 0
    finally:
        LANG = None


if __name__ == "__main__":
    sys.exit(main())

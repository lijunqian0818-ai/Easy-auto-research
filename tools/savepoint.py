#!/usr/bin/env python3
"""Save points of the whole project, so a stage that went wrong can be undone.

A save point is one plain zip file in .savepoints/ that you can open by hand. It holds the
project files at their usual paths plus SAVEPOINT.json (what was saved, what was left out).
Big or re-downloadable things are left out: data, model weights, downloaded code, PDFs,
virtual environments, experiment checkpoints, settings that belong to this computer.

    python tools/savepoint.py save "关卡 2 汇报前" --kind gate     # make a save point (--to D:/backup also copies it there)
    python tools/savepoint.py list                                # the save points, newest first
    python tools/savepoint.py diff <id>                           # what changed since a save point
    python tools/savepoint.py restore <id>                        # only SHOWS what would change
    python tools/savepoint.py restore <id> --only theory/ --yes   # really restore (here: only theory/)
    python tools/savepoint.py runs                                # experiment runs: done / running / interrupted / failed
    python tools/savepoint.py prune --keep 20 --yes               # remove old save points (gate ones are never removed)

(Where there is no "python" command, as on many macOS / Linux systems, write "python3"; the
hints this tool prints already use the right one.)

Restoring never deletes anything: files made after the save point stay, and the state just
before the restore is saved first (kind "pre-restore"), so a restore can itself be undone.
When STATUS.md comes back, the rows of its decision log ("## 决策记录") written after the save
point are kept: the log only ever grows.
A file whose present version could not go into that "pre-restore" save point is left alone.
Left alone unless named with --only: team.json and .claude/ (settings of this computer), the
workflow's own files (tools/, tests/, CLAUDE.md, CLAUDE.en.md, .github/) and an experiment
unit's run records (state.json, metrics.jsonl, result.json; --only must name that unit).
An experiment unit that is running is never touched, whatever --only says.
<id> may be shortened to its beginning or its end, as long as it stays unambiguous.
Save points are ordered by the time recorded in them. If the clock was set back, a new save
point can sort below older ones; prune still never removes the one whose file was written
last (except with --keep 0, which asks to keep none).
Messages are in the language set in team.json ("language": "en" or "zh"; Chinese when unset).
--json output is the same in both.
Exit code: 0 = done, 1 = something went wrong (one plain sentence on stderr), 2 = wrong usage.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shlex
import shutil
import stat
import sys
import threading
import time
import zipfile
import zlib
from pathlib import Path
from typing import BinaryIO

try:
    import ckpt  # tells whether a live process still holds an experiment unit
except ImportError:  # savepoint.py copied somewhere on its own still works
    ckpt = None
try:
    import team_config  # reads the message language out of team.json
except ImportError:
    team_config = None

ROOT = Path(__file__).resolve().parent.parent
DIR_NAME = ".savepoints"
META = "SAVEPOINT.json"
MAX_FILE_MB = 20  # a larger file is left out (and listed), so a save point stays small enough to make often
WEIGHT_MAX_MB = 1  # a weight/data file (WEIGHT_EXT) above this is left out; a smaller one is an ordinary result
# The command to print in copy-paste hints: many macOS / Linux systems only have "python3".
PY = "python" if os.name == "nt" or shutil.which("python") else "python3"
KINDS = ("manual", "gate", "rework", "pre-restore")

# Directories that are never saved: by name wherever they are, or by path from the project root.
# All lower case: names are compared the way a case-insensitive file system sees them.
SKIP_DIR_NAMES = {DIR_NAME, ".git", ".dashboard", "__pycache__", ".venv", "node_modules", "checkpoints", ".codex", ".agents"}
# experiments/target, build, renv/library: what Cargo, CMake and renv build or install there (team.json's code_language);
# thousands of files that the same command makes again
SKIP_DIR_PATHS = {"experiments/data", "resources/code", "resources/hf", "literature/pdfs",
                  "experiments/target", "experiments/build", "experiments/renv/library"}
SKIP_FILES = {"AGENTS.md", ".claude/settings.local.json"}  # generated, or private to this computer
WEIGHT_EXT = (".pt", ".bin", ".safetensors", ".pkl", ".npz", ".npy", ".parquet", ".ckpt", ".h5")
WHY = {"excluded directory": "不存档的文件夹", "private": "生成的文件或本机设置", "temporary": "临时文件",
       "weights/data": "权重或数据文件", "too large": "文件太大", "locked": "被占用，读不了",
       "symlink": "链接，不跟随", "reserved name": "和存档说明文件重名", "bad name": "文件名里有存不了的字符"}
WHY_EN = {"excluded directory": "a folder that is never saved", "private": "a generated file or a setting of this computer",
          "temporary": "a temporary file", "weights/data": "weights or a data file", "too large": "too large",
          "locked": "in use, could not be read", "symlink": "a link, not followed",
          "reserved name": "has the name of the save point's own description file",
          "bad name": "its name has characters that cannot be saved"}
# Why restore left a file alone (the values of "reasons" in its result).
HELD = {"settings": "本机设置（要恢复请用 --only 点名，如 --only team.json）",
        "never saved": "这个工具从不存档、也从不写入的位置",
        "bad name": "这台电脑的系统不允许这样的文件名",
        "blocked": "现在那里是一个文件夹，或者它的上级是一个文件；恢复不删除任何东西，所以没有动",
        "no backup": "现在的版本存不进“恢复前”的存档（太大、被占用或是链接），覆盖了就找不回来，所以没有动",
        "running": "这个实验单元正在运行，先停掉它再恢复",
        "workflow": "流程本身的文件（规则、工具）；要一起恢复请用 --only 点名",
        "run record": "实验运行记录（存档里没有模型检查点，改回旧记录会和现有检查点对不上；要重做这个实验请换一个实验名）"}
HELD_EN = {"settings": "settings of this computer (to restore them, name them with --only, e.g. --only team.json)",
           "never saved": "a place this tool never saves and never writes",
           "bad name": "this computer's system does not allow such a file name",
           "blocked": "a folder is there now, or a folder on the way is a file; restoring never removes anything, so it was left alone",
           "no backup": "the present version could not go into the \"pre-restore\" save point (too large, in use, or a link), "
                        "so overwriting it could not be undone; it was left alone",
           "running": "this experiment unit is running; stop it first, then restore",
           "workflow": "files of the workflow itself (rules, tools); to restore them too, name them with --only",
           "run record": "experiment run records (save points hold no model checkpoints, so old records would not match the "
                         "checkpoints there now; to redo the experiment, use a new experiment name)"}
# Not research state: restore leaves these alone unless --only names them (all lower case, see _fold).
WORKFLOW_DIRS = ("tools", "tests", ".github")
WORKFLOW_FILES = ("claude.md", "claude.en.md")
RUN_RECORDS = ("state.json", "metrics.jsonl", "result.json")  # a unit's progress; they belong with its checkpoints
SEEN_BY_USER = ("too large", "weights/data", "locked", "bad name", "symlink", "reserved name")  # save()'s "skipped_files"
LABELS = {"done": "完成", "running": "运行", "interrupted": "中断", "failed": "失败"}
LABELS_EN = {"done": "done", "running": "running", "interrupted": "interrupted", "failed": "failed"}

# Every message for the user, in the two languages team.json can choose (see lang()).
TEXT = {
    "zh": {
        "why": WHY, "held": HELD, "labels": LABELS, "sep": "、",
        "unsafe": "存档里有不安全的路径 {name!r}（会写到项目文件夹外面），已拒绝，什么都没有改。",
        "not_found": "找不到存档“{id}”。运行 {py} tools/savepoint.py list 可以看到有哪些存档。",
        "ambiguous": "“{id}”对应不止一个存档：{hits}。请把编号写得更完整。",
        "broken": "存档 {name} 已损坏，或者不是一个 zip 文件（{e}）。什么都没有改。可以换一个存档：{py} tools/savepoint.py list",
        "only_outside": "--only 的路径 {path} 不在项目文件夹里。请写项目里的路径，如 --only theory/",
        "no_id": "在 {folder} 里找不到可用的存档编号。",
        "bad_kind": "存档类型只能是 {kinds}，不能是 {kind!r}。",
        "negative_keep": "--keep 不能是负数。",
        "stuck": "这些存档正被别的程序占用，没有删掉：{ids}。其余的已经删除。",
        "pre_label": "恢复 {id} 之前",
        "log_row": "| {date} | 恢复到存档 {id}（{label}） | 恢复前的状态存为 {pre} |",
        "ago": ((86400, "{n} 天前"), (3600, "{n} 小时前"), (60, "{n} 分钟前")), "just_now": "刚刚",
        "no_date": "日期不明", "count": "{title}（{n} 个）：", "more": "  … 还有 {n} 个",
        "saved": "已存档：{id}（{n} 个文件，{size}）", "where": "位置：{zip}",
        "left_out": "没有存进去的文件（{n} 个）：", "left_item": "  {path}（{size}{why}）", "size_sep": "，",
        "left_more": "  … 还有 {n} 个（完整清单在存档里的 {meta}）",
        "copied": "另存了一份：{path}", "copy_failed": "错误：存档已经做好，但没能复制到 {to}：{e}",
        "none_yet": "还没有存档。用 {py} tools/savepoint.py save \"说明\" 做一个。",
        "n_snaps": "共 {n} 个存档（新的在前）：", "snap_row": "  {id}  [{kind}]  {when}  {n} 个文件  {size}  {label}",
        "diff_same": "和存档相比：{n} 个文件没有变化。", "changed": "改过的文件", "missing_now": "存档里有、现在没有的文件",
        "new_since": "存档之后新增的文件",
        "did": "已恢复", "would": "会恢复", "restore_head": "存档 {id}：{done} {n} 个文件，{same} 个本来就一样。",
        "restored_files": "{done}的文件", "held_title": "没有恢复：{why}",
        "failed_title": "没能写入的文件（多半正被别的程序打开；关掉它，再运行一次同样的命令）",
        "unmatched": "--only 里的这些路径，存档里没有（请检查拼写）", "kept": "存档之后新增的文件，原样保留",
        "undo": "恢复前的状态存为 {pre}；想撤销这次恢复：{cmd}",
        "not_logged": "提示：这次恢复没能记进 STATUS.md 的“决策记录”（文件被占用，或里面没有这张表），请手动补一行。",
        "preview": "以上只是预览，什么都没有改。确定要恢复，请加 --yes：{cmd}",
        "nothing": "没有需要恢复的文件，什么都没有改。",
        "failed_err": "错误：有 {n} 个文件没能恢复：{paths}",
        "no_runs": "experiments/results/ 里还没有实验运行记录。", "n_runs": "共 {n} 个实验单元：",
        "progress_step": "第 {step} 步", "reason": "  原因：{error}",
        "resume": "  继续：{cmd}", "rerun": "  修好原因后再运行：{cmd}",
        "nothing_to_prune": "没有需要清理的存档。", "pruned": "已删除的存档", "would_prune": "会删除的存档",
        "prune_preview": "以上只是预览。确定要删除，请加 --yes：{cmd}",
        "error": "错误：{e}",
    },
    "en": {
        "why": WHY_EN, "held": HELD_EN, "labels": LABELS_EN, "sep": ", ",
        "unsafe": "The save point holds an unsafe path {name!r} (it would be written outside the project folder). "
                  "It was refused and nothing was changed.",
        "not_found": "There is no save point \"{id}\". Run {py} tools/savepoint.py list to see the save points.",
        "ambiguous": "\"{id}\" fits more than one save point: {hits}. Please write more of the id.",
        "broken": "Save point {name} is damaged or is not a zip file ({e}). Nothing was changed. "
                  "You can use another save point: {py} tools/savepoint.py list",
        "only_outside": "The --only path {path} is not in the project folder. Please give a path inside the project, "
                        "such as --only theory/",
        "no_id": "No free save point id could be found in {folder}.",
        "bad_kind": "The kind of save point must be one of {kinds}, not {kind!r}.",
        "negative_keep": "--keep cannot be negative.",
        "stuck": "These save points are in use by another program and were not removed: {ids}. The others were removed.",
        "pre_label": "Before restoring {id}",
        "log_row": "| {date} | Restored save point {id} ({label}) | The state before the restore was saved as {pre} |",
        "ago": ((86400, "{n} d ago"), (3600, "{n} h ago"), (60, "{n} min ago")), "just_now": "just now",
        "no_date": "date unknown", "count": "{title} ({n}):", "more": "  … and {n} more",
        "saved": "Saved: {id} (files: {n}, size: {size})", "where": "Location: {zip}",
        "left_out": "Files not saved ({n}):", "left_item": "  {path} ({size}{why})", "size_sep": ", ",
        "left_more": "  … and {n} more (the full list is in {meta} inside the save point)",
        "copied": "Also copied to: {path}", "copy_failed": "Error: the save point was made, but it could not be copied to {to}: {e}",
        "none_yet": "No save points yet. Make one with {py} tools/savepoint.py save \"a few words\".",
        "n_snaps": "Save points: {n} (newest first)", "snap_row": "  {id}  [{kind}]  {when}  files: {n}  {size}  {label}",
        "diff_same": "Compared with the save point: {n} files have not changed.", "changed": "Changed files",
        "missing_now": "Files in the save point that are gone now", "new_since": "Files added since the save point",
        "did": "Restored", "would": "Would restore",
        "restore_head": "Save point {id}. {done}: {n} file(s); already the same: {same}.",
        "restored_files": "{done}", "held_title": "Not restored: {why}",
        "failed_title": "Files that could not be written (most likely open in another program; close it and run the same command again)",
        "unmatched": "These --only paths are not in the save point (check the spelling)",
        "kept": "Files added since the save point, left as they are",
        "undo": "The state before the restore was saved as {pre}. To undo this restore: {cmd}",
        "not_logged": "Note: this restore could not be written into the decision log (\"决策记录\") in STATUS.md "
                      "(the file is in use, or it has no such table). Please add a row by hand.",
        "preview": "This was only a preview; nothing was changed. To really restore, add --yes: {cmd}",
        "nothing": "No files need restoring; nothing was changed.",
        "failed_err": "Error: {n} files could not be restored: {paths}",
        "no_runs": "There are no experiment runs in experiments/results/ yet.", "n_runs": "Experiment units: {n}",
        "progress_step": "step {step}", "reason": "  cause: {error}",
        "resume": "  continue: {cmd}", "rerun": "  fix the cause, then run again: {cmd}",
        "nothing_to_prune": "No save points need removing.", "pruned": "Removed save points",
        "would_prune": "Save points that would be removed",
        "prune_preview": "This was only a preview. To really remove them, add --yes: {cmd}",
        "error": "Error: {e}",
    },
}


def lang() -> str:
    """The language of the messages: "language" in this project's team.json, Chinese unless it says "en"."""
    try:
        data = json.loads((ROOT / "team.json").read_text(encoding="utf-8"))
        if team_config is not None:
            data = team_config.clean(data)[0]
        return "en" if isinstance(data, dict) and data.get("language") == "en" else "zh"
    except Exception:  # no team.json, or one that cannot be read: the default, as in every other tool
        return "zh"


def _t() -> dict:
    return TEXT[lang()]
CHUNK = 1 << 20  # files are compared and copied a piece at a time, never held whole in memory
STALE_S = 86400  # our own temp files older than this were left behind by a save that was killed
BROKEN = (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError)  # what a damaged zip raises


# ---------------------------------------------------------------- small helpers

def _long(path: str | Path) -> str:
    r"""The path as the operating system wants it. Windows refuses paths beyond about 260
    characters unless they are absolute and carry the \\?\ prefix."""
    text = str(path)
    if os.name == "nt" and len(text) >= 200 and not text.startswith("\\\\?\\"):
        text = os.path.abspath(text)
        return "\\\\?\\UNC\\" + text[2:] if text.startswith("\\\\") else "\\\\?\\" + text
    return text


def _replace(src: str | Path, dst: str | Path) -> None:
    """os.replace, retried: on Windows an antivirus or OneDrive may hold the target for a moment."""
    for attempt in range(5):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.2)


def _write_atomic(path: Path, data: bytes | BinaryIO, mode: int | None = None) -> None:
    """Write through a temp file in the same folder, so a crash never leaves half a file.
    `data` may be an open file, copied a piece at a time. Where there are permission bits, the
    file keeps the ones it had (a script stays executable), or gets `mode` when it is new."""
    target = _long(path)
    folder, name = os.path.split(target)
    os.makedirs(folder, exist_ok=True)
    tmp = os.path.join(folder, f".{name[:80]}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with open(tmp, "wb") as f:
            if isinstance(data, bytes):
                f.write(data)
            else:
                shutil.copyfileobj(data, f, CHUNK)
            f.flush()
            os.fsync(f.fileno())
        if os.name == "posix":
            try:
                mode = stat.S_IMODE(os.stat(target).st_mode)
            except OSError:
                pass  # a new file
            if mode:
                os.chmod(tmp, mode)
        _replace(tmp, target)
    finally:
        try:
            os.unlink(tmp)  # our own temp file; gone already when the replace worked
        except OSError:
            pass


def _read(path: Path) -> bytes:
    with open(_long(path), "rb") as f:
        return f.read()


def _fold(rel: str) -> str:
    """A path as a case-insensitive file system sees it. Windows also drops dots and spaces at the
    end of a name, so ".GIT" and ".git." both mean the folder ".git" there."""
    return "/".join(part.rstrip(". ").casefold() for part in rel.split("/"))


def _dir_excluded(rel: str) -> bool:
    rel = _fold(rel)
    return rel.rsplit("/", 1)[-1] in SKIP_DIR_NAMES or rel in SKIP_DIR_PATHS


def python_name() -> str:
    """The Python command to show in hints ("python" or "python3"), for whoever prints its own."""
    return PY


def _quote(arg: str) -> str:
    """One argument as it can be pasted into a shell. On Windows: double quotes, which cmd and
    PowerShell both take (a name with $, ` or % in it may still be read differently there)."""
    if os.name != "nt":
        return shlex.quote(arg)
    return arg if re.fullmatch(r"[\w./\\:+-]+", arg) else '"' + arg.replace('"', '\\"') + '"'


def _name_why(rel: str) -> str:
    """Why a file is never saved, whatever its size: by its name alone ("" = no such reason)."""
    if rel == META:
        return "reserved name"
    rel = _fold(rel)
    name = rel.rsplit("/", 1)[-1]
    if rel in {_fold(f) for f in SKIP_FILES} or name == ".env" or name.startswith(".env."):
        return "private"
    if name.endswith((".pyc", ".tmp")) or name == ".lock":  # .lock: held open by a live experiment (tools/ckpt.py)
        return "temporary"
    return ""


def _size_why(rel: str, size: int) -> str:
    """Why a file of this size is left out ("" = it is saved). Weights and data sets are large;
    a small .npy or .pkl is a result like any other."""
    if _fold(rel).endswith(WEIGHT_EXT) and size > WEIGHT_MAX_MB * 2**20:
        return "weights/data"
    return "too large" if size > MAX_FILE_MB * 2**20 else ""


def _file_why(rel: str, size: int | None = None) -> str:
    """Why a file is left out ("" = it is saved). Without a size only the name is judged."""
    return _name_why(rel) or ("" if size is None else _size_why(rel, size))


def _excluded(rel: str) -> bool:
    """True for a place this tool never saves and never writes: judged by the name alone, so
    restore does not hold back a small result file because of its extension."""
    parts = rel.split("/")
    return any(_dir_excluded("/".join(parts[:i])) for i in range(1, len(parts))) or bool(_name_why(rel))


def _workflow(rel: str) -> bool:
    """A file of the workflow itself (rules, tools, their tests), not of the research."""
    rel = _fold(rel)
    return rel in WORKFLOW_FILES or rel.split("/", 1)[0] in WORKFLOW_DIRS and "/" in rel


def _unit_of(rel: str) -> str | None:
    """The experiment unit folder (experiments/results/<exp>/<unit>) a file is in, or None."""
    parts = rel.split("/")
    if len(parts) >= 5 and _fold("/".join(parts[:2])) == "experiments/results":
        return "/".join(parts[:4])
    return None


_DEVICE = re.compile(r"(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³]|conin\$|conout\$)(\..*)?$", re.IGNORECASE)


def _bad_name(rel: str) -> bool:
    """True when this system cannot make the path as written: Windows would put it somewhere
    else (a dot or space at the end of a name), on a device (NUL, CON, ...), or refuse it."""
    if os.name != "nt":
        return False
    return any(part != part.rstrip(". ") or _DEVICE.match(part) or re.search(r'[<>:"|?*\x00-\x1f]', part)
               for part in rel.split("/"))


def _blocked(rel: str) -> bool:
    """True when the file cannot be written without removing something: a folder sits in its
    place, or one of the folders on the way to it is a file."""
    if os.path.isdir(_long(ROOT / rel)):
        return True
    parts = rel.split("/")
    for i in range(1, len(parts)):
        parent = _long(ROOT.joinpath(*parts[:i]))
        if not os.path.lexists(parent):
            return False  # nothing below here exists either
        if not os.path.isdir(parent):
            return True
    return False


def _is_link(entry: os.DirEntry) -> bool:
    """Symbolic links and Windows junctions. Before Python 3.12 a junction looks like a plain folder."""
    if entry.is_symlink() or getattr(entry, "is_junction", lambda: False)():
        return True
    if os.name == "nt":
        tag = getattr(entry.stat(follow_symlinks=False), "st_reparse_tag", 0)
        return tag == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
    return False


def _is_number(value: object) -> bool:
    """A real, finite number: not text, not True/False, not NaN or infinity."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:  # an integer too large for a float
        return False


def _num(value: object, default: float = 0.0) -> float:
    return float(value) if _is_number(value) else default  # NaN, infinity, text: all count as missing


def _lock_says(unit: Path) -> bool | None:
    """Whether a live process holds the unit's lock (tools/ckpt.py). None: there is no way to tell."""
    if ckpt is None:
        return None
    try:
        alive = ckpt.is_running(unit)
    except Exception:  # whatever goes wrong while asking, the answer is "cannot tell"
        return None
    return alive if isinstance(alive, bool) else None


def _beat_stale(state: dict, now: float) -> bool:
    """No heartbeat for too long: the process that wrote this state.json is taken to be gone."""
    return now - _num(state.get("updated")) > max(3 * _num(state.get("every_minutes")) * 60, 900)


def _unit_running(unit: Path) -> bool:
    """Whether an experiment is at work in this unit folder right now. The lock decides; where
    it cannot tell, a state.json that says "running" with a recent heartbeat does."""
    alive = _lock_says(unit)
    if alive is not None:
        return alive
    try:
        state = json.loads((unit / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(state, dict) and state.get("status") == "running" and not _beat_stale(state, time.time())


def _scan() -> tuple[list[tuple[str, int]], list[dict]]:
    """(files to save as (relative POSIX path, size), what is left out). Links are never followed."""
    files: list[tuple[str, int]] = []
    skipped: list[dict] = []

    def walk(folder: str, prefix: str) -> None:
        try:
            with os.scandir(_long(folder)) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            skipped.append({"path": prefix, "size": None, "why": "locked"})
            return
        for e in entries:
            rel = prefix + e.name
            try:
                rel.encode("utf-8")
            except UnicodeEncodeError:  # a name that is not valid text cannot go into a zip or a report as it is
                skipped.append({"path": rel.encode("utf-8", "replace").decode("utf-8"), "size": None, "why": "bad name"})
                continue
            try:
                if _is_link(e):
                    skipped.append({"path": rel, "size": None, "why": "symlink"})
                elif e.is_dir(follow_symlinks=False):
                    if _dir_excluded(rel):  # one line for the whole folder; its size is not measured
                        skipped.append({"path": rel + "/", "size": None, "why": "excluded directory"})
                    else:
                        walk(os.path.join(folder, e.name), rel + "/")
                elif e.is_file(follow_symlinks=False):
                    size = e.stat(follow_symlinks=False).st_size
                    why = _file_why(rel, size)
                    if why:
                        skipped.append({"path": rel, "size": size, "why": why})
                    else:
                        files.append((rel, size))
            except OSError:
                skipped.append({"path": rel, "size": None, "why": "locked"})

    walk(str(ROOT), "")
    return files, skipped


def _check(name: str, root: Path, seen: dict[str, Path] | None = None) -> str:
    """A zip member name as a safe relative path, or ValueError. Nothing may land outside the project.
    `seen` remembers where each folder really is, so a folder of 1000 files is looked up once."""
    rel = name.replace("\\", "/")
    parts = rel.split("/")
    bad = (not rel or rel.startswith("/") or re.match(r"[A-Za-z]:", rel) or (os.name == "nt" and ":" in rel)
           or any(p in ("", ".", "..") for p in parts))
    if not bad:
        folder = "/".join(parts[:-1])
        seen = {} if seen is None else seen
        if folder not in seen:
            seen[folder] = Path(os.path.realpath(root / folder))  # follows links on the way
        # the last part is not followed: writing replaces a link, it never writes through one
        bad = root != seen[folder] and root not in seen[folder].parents
    if bad:
        raise ValueError(_t()["unsafe"].format(name=name))
    return rel


def _find(snap_id: str) -> Path:
    folder = ROOT / DIR_NAME
    ids = sorted(p.name[:-4] for p in folder.glob("*.zip"))
    want = snap_id.strip().removesuffix(".zip")
    hits = [want] if want in ids else [i for i in ids if want and (i.startswith(want) or i.endswith(want))]
    if not hits:
        raise ValueError(_t()["not_found"].format(id=snap_id, py=PY))
    if len(hits) > 1:
        t = _t()
        raise ValueError(t["ambiguous"].format(id=snap_id, hits=t["sep"].join(hits[:5])))
    return folder / f"{hits[0]}.zip"


def _meta(zf: zipfile.ZipFile) -> dict:
    meta = json.loads(zf.read(META).decode("utf-8"))
    if not isinstance(meta, dict):
        raise ValueError(f"{META} 不是一个对象")
    return meta


def _matches(zf: zipfile.ZipFile, info: zipfile.ZipInfo, target: str) -> bool:
    """Whether the file on disk has exactly the member's bytes. The member is always read to its
    end, which is also what makes zipfile verify its checksum."""
    disk = None
    try:
        if os.path.getsize(target) == info.file_size:
            disk = open(target, "rb")
    except OSError:
        pass  # not there, or cannot be read now: not the same
    equal = disk is not None
    try:
        with zf.open(info) as member:
            while chunk := member.read(CHUNK):
                if equal:
                    try:
                        equal = disk.read(len(chunk)) == chunk
                    except OSError:
                        equal = False
        if equal:
            equal = disk.read(1) == b""
    finally:
        if disk is not None:
            disk.close()
    return equal


def _compare(path: Path) -> tuple[dict, dict[str, zipfile.ZipInfo], dict[str, zipfile.ZipInfo], list[str], set[str]]:
    """A save point against the disk: (meta, changed, missing now, same, all member paths).
    Every member name is checked before anything is read, and every member is read to its end
    before anything is reported, so an unsafe or damaged zip is refused as a whole."""
    root = Path(os.path.realpath(ROOT))
    found: dict[str, tuple[str, zipfile.ZipInfo]] = {}  # a name that is there twice: the last one counts
    try:
        with zipfile.ZipFile(path) as zf:
            infos = zf.infolist()
            seen: dict[str, Path] = {}
            names = {i.filename: _check(i.filename.rstrip("/"), root, seen) for i in infos}
            try:
                meta = _meta(zf)
            except (KeyError, ValueError):
                meta = {}  # a zip packed by hand: still usable, it just has no label
            for info in infos:
                rel = names[info.filename]
                if info.is_dir() or rel == META:
                    continue
                target = _long(ROOT / rel)
                same = _matches(zf, info, target)
                found[rel] = ("same" if same else "changed" if os.path.isfile(target) else "missing", info)
    except BROKEN as e:
        raise ValueError(_t()["broken"].format(name=path.name, e=e, py=PY)) from e

    def pick(state: str) -> dict[str, zipfile.ZipInfo]:
        return {rel: info for rel, (s, info) in found.items() if s == state}
    return meta, pick("changed"), pick("missing"), list(pick("same")), set(names.values()) - {META}


def _under(rel: str, prefixes: list[str]) -> bool:
    return any(rel == p or rel.startswith(p + "/") for p in prefixes)


def _scope(only: list[str], members: set[str]) -> tuple[list[str] | None, list[str]]:
    """What --only means: (project-relative paths spelled as in the save point, or None for the
    whole project; the ones that match nothing in the save point). Accepts absolute paths, either
    kind of slash, a leading ./ and, when the exact spelling matches nothing, another letter case."""
    scope: list[str] = []
    unmatched: list[str] = []
    for given in only:
        text = str(given).strip()
        if Path(text).expanduser().is_absolute():
            try:
                text = Path(os.path.realpath(Path(text).expanduser())).relative_to(os.path.realpath(ROOT)).as_posix()
            except ValueError:
                raise ValueError(_t()["only_outside"].format(path=given)) from None
        text = text.replace("\\", "/")
        while text.startswith("./"):
            text = text[2:]
        text = text.strip("/")
        if text in ("", "."):
            return None, []  # the whole project
        if not any(_under(rel, [text]) for rel in members):
            low = text.lower()
            other = next((rel for rel in sorted(members)
                          if len(rel.lower()) == len(rel) and _under(rel.lower(), [low])), None)
            if other is None:
                unmatched.append(text)
            else:
                text = other[:len(text)]
        scope.append(text)
    return scope, unmatched


def _stage() -> str:
    try:
        text = (ROOT / "STATUS.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    m = re.search(r"\*\*当前阶段：\*\*[ \t]*(.*)", text)
    return m.group(1).strip() if m else ""


def _status_lines() -> list[str] | None:
    try:
        return (ROOT / "STATUS.md").read_bytes().decode("utf-8").splitlines(keepends=True)
    except (OSError, ValueError):
        return None


def _decision_table(lines: list[str]) -> tuple[int, int, int] | None:
    """Where the decision table of STATUS.md is: (heading line, first table line, line after the
    table), or None when there is no such heading or no table under it."""
    start = next((i for i, line in enumerate(lines) if line.strip().startswith("## 决策记录")), None)
    if start is None:
        return None
    first = start + 1
    while first < len(lines) and not lines[first].strip():
        first += 1
    end = first
    while end < len(lines) and lines[end].lstrip().startswith("|"):
        end += 1
    return None if end == first else (start, first, end)  # a heading without a table: do not invent one


def _decision_rows() -> list[str]:
    """The rows of the decision table in STATUS.md as it is now, without its header and separator line."""
    lines = _status_lines()
    found = _decision_table(lines) if lines is not None else None
    if found is None:
        return []
    _, first, end = found
    rows = [line.strip() for line in lines[first + 1:end]]
    return [row for row in rows if not re.fullmatch(r"\|[\s:|-]*", row)]


def _add_rows(rows: list[str], only_missing: bool = False) -> bool:
    """Append rows to the decision table in STATUS.md, leaving every other byte as it was.
    only_missing: leave out the rows the table already has."""
    path = ROOT / "STATUS.md"
    lines = _status_lines()
    found = _decision_table(lines) if lines is not None else None
    if found is None:
        return False
    start, first, end = found
    if only_missing:
        have = {line.strip() for line in lines[first:end]}
        rows = [row for row in rows if row not in have]
    if not rows:
        return True
    newline = "\r\n" if lines[end - 1].endswith("\r\n") or "\r\n" in lines[start] else "\n"
    block = newline.join(rows)
    if lines[end - 1].endswith("\n"):
        lines.insert(end, block + newline)
    else:  # the table is the very end of a file without a final newline: keep it that way
        lines[end - 1] += newline
        lines.insert(end, block)
    _write_atomic(path, "".join(lines).encode("utf-8"))
    return True


def _log_restore(snap_id: str, label: str, pre_id: str) -> bool:
    """Append one row about this restore to the decision table in STATUS.md."""
    clean = re.sub(r"\s*[|\r\n]+\s*", " ", label).strip()
    return _add_rows([_t()["log_row"].format(date=time.strftime("%Y-%m-%d"), id=snap_id, label=clean, pre=pre_id)])


# ---------------------------------------------------------------- save points

def _sweep(folder: Path) -> None:
    """Remove this tool's own temp and lock files that a killed save left behind long ago."""
    now = time.time()
    try:
        with os.scandir(folder) as it:
            for e in it:
                if (e.name.startswith(".") and e.name.endswith((".tmp", ".lock")) and e.is_file(follow_symlinks=False)
                        and now - e.stat(follow_symlinks=False).st_mtime > STALE_S):
                    os.unlink(e.path)
    except OSError:
        pass  # tidying up is never worth failing a save for


def _reserve(folder: Path, base: str) -> tuple[str, Path]:
    """An id that no other save has or is making right now, and the lock file that holds it.
    Creating the lock is the atomic step: of two processes that want the same id, one fails."""
    for n in range(1, 10000):
        snap_id = base if n == 1 else f"{base}-{n}"
        lock = folder / f".{snap_id}.lock"
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        except FileExistsError:
            continue
        except PermissionError:  # Windows says this while another process is just removing its lock
            if n > 50:
                raise
            continue
        if not (folder / f"{snap_id}.zip").exists():
            return snap_id, lock
        os.unlink(lock)
    raise OSError(_t()["no_id"].format(folder=folder))


def _zip_time(seconds: float) -> tuple[int, int, int, int, int, int]:
    """A file time as zip can store it: zip only knows the years 1980 to 2107."""
    try:
        when = tuple(time.localtime(seconds)[:6])
    except (OSError, OverflowError, ValueError):
        when = (1980, 1, 1, 0, 0, 0)
    return min(max(when, (1980, 1, 1, 0, 0, 0)), (2107, 12, 31, 23, 59, 58))


def save(label: str, kind: str = "manual", copy_to: str | Path | None = None) -> dict:
    """Make a save point. Returns SAVEPOINT.json plus "zip" (path), "bytes" (zip size) and
    "skipped_files": the entries of "skipped" that are single files a researcher might miss
    (too large, weights/data, locked, a name that cannot be stored, a link)."""
    if kind not in KINDS:
        raise ValueError(_t()["bad_kind"].format(kinds=" / ".join(KINDS), kind=kind))
    label = " ".join(str(label).encode("utf-8", "replace").decode("utf-8").split()) or kind
    folder = ROOT / DIR_NAME
    folder.mkdir(parents=True, exist_ok=True)
    _sweep(folder)
    created = time.time()
    slug = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")[:30].strip("-")
    if len(slug) < 3 or kind == "pre-restore":  # a label in Chinese leaves almost nothing: name the file by its kind
        slug = kind
    snap_id, lock = _reserve(folder, time.strftime("%Y%m%d-%H%M%S", time.localtime(created)) + "-" + slug)

    def member(rel: str, mtime: float, mode: int = 0o644) -> zipfile.ZipInfo:
        info = zipfile.ZipInfo(rel, date_time=_zip_time(mtime))
        info.compress_type = zipfile.ZIP_DEFLATED  # zipfile itself sets the UTF-8 flag on a non-ASCII name
        info.external_attr = (stat.S_IFREG | mode) << 16
        return info

    files: list[dict] = []
    target, tmp = folder / f"{snap_id}.zip", folder / f".{snap_id}.{os.getpid()}.tmp"
    try:
        paths, skipped = _scan()
        with open(tmp, "wb") as raw:
            with zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED) as zf:
                for rel, size in paths:
                    try:
                        data = _read(ROOT / rel)
                        st = os.stat(_long(ROOT / rel))
                    except OSError:  # open in another program: say so and carry on
                        skipped.append({"path": rel, "size": size, "why": "locked"})
                        continue
                    why = _size_why(rel, len(data))
                    if why:  # it grew after it was measured
                        skipped.append({"path": rel, "size": len(data), "why": why})
                        continue
                    mode = stat.S_IMODE(st.st_mode) if os.name == "posix" else 0o644
                    zf.writestr(member(rel, st.st_mtime, mode), data)
                    files.append({"path": rel, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
                meta = {"id": snap_id, "label": label, "kind": kind, "created": created, "stage": _stage(),
                        "files": files, "skipped": sorted(skipped, key=lambda s: s["path"])}
                zf.writestr(member(META, created), json.dumps(meta, ensure_ascii=False, indent=1))
            raw.flush()
            os.fsync(raw.fileno())
        _replace(tmp, target)
    finally:
        for leftover in (tmp, lock):
            try:
                os.unlink(leftover)
            except OSError:
                pass
    out = dict(meta, zip=str(target), bytes=target.stat().st_size,
               skipped_files=[x for x in meta["skipped"] if x["why"] in SEEN_BY_USER])
    if copy_to is not None:  # a second copy, e.g. on a synced or external drive
        try:
            with open(target, "rb") as f:
                _write_atomic(Path(copy_to).expanduser() / target.name, f)
            out["copy"] = str(Path(copy_to).expanduser() / target.name)
        except OSError as e:  # the save point itself exists; only the copy failed
            out["copy"], out["copy_error"] = None, str(e)
    return out


# What list_savepoints() last read from each zip: path -> ((st_mtime_ns, st_size), summary or None
# for a zip that cannot be read). The dashboard asks every few seconds; a zip that did not change
# is not opened again.
_SUMMARIES: dict[str, tuple[tuple[int, int], dict | None]] = {}
_SUMMARIES_LOCK = threading.Lock()  # the dashboard answers several requests at once


def _summarise(path: Path, st: os.stat_result) -> dict:
    with zipfile.ZipFile(path) as zf:
        meta = _meta(zf)
    created, files = meta.get("created"), meta.get("files")
    if not _is_number(created) or not 0 <= created < 32503680000:  # nonsense, or past the year 3000:
        created = st.st_mtime                                      # go by the date of the zip itself
    return {"id": path.name[:-4], "label": str(meta.get("label", "")), "kind": str(meta.get("kind", "manual")),
            "created": float(created), "stage": str(meta.get("stage", "")),
            "n_files": len(files) if isinstance(files, list) else 0, "bytes": st.st_size}


def _summaries() -> list[dict]:
    """One summary per readable save point, newest first, each with "mtime_ns" (when its zip was
    written). Ordered by the recorded creation time, then by the timestamp the id starts with."""
    folder = ROOT / DIR_NAME
    out, seen = [], set()
    for path in folder.glob("*.zip"):
        key = str(path)
        try:
            st = path.stat()
        except OSError:
            continue  # removed a moment ago
        seen.add(key)
        stamp = (st.st_mtime_ns, st.st_size)
        with _SUMMARIES_LOCK:
            hit = _SUMMARIES.get(key)
        if hit is not None and hit[0] == stamp:
            summary = hit[1]
        else:
            try:
                summary = _summarise(path, st)
            except OSError:
                continue  # held by another program just now: look again next time
            except (KeyError, ValueError, TypeError, *BROKEN):
                summary = None  # damaged: no need to try again until the file changes
            with _SUMMARIES_LOCK:
                _SUMMARIES[key] = (stamp, summary)
        if summary is not None:
            out.append(dict(summary, mtime_ns=st.st_mtime_ns))  # a copy: callers may change what they get
    with _SUMMARIES_LOCK:
        for key in [k for k in _SUMMARIES if k not in seen and os.path.dirname(k) == str(folder)]:
            del _SUMMARIES[key]  # the zip is gone

    def order(s: dict) -> tuple[float, str, str]:
        stamp = re.match(r"\d{8}-\d{6}", s["id"])
        return s["created"], stamp.group() if stamp else "", s["id"]
    return sorted(out, key=order, reverse=True)


def list_savepoints() -> list[dict]:
    """The save points, newest first, without their file lists. A zip that cannot be read is left out."""
    return [{k: v for k, v in s.items() if k != "mtime_ns"} for s in _summaries()]


def diff(snap_id: str) -> dict:
    """What differs between a save point and the project as it is now."""
    _, changed, missing, same, members = _compare(_find(snap_id))
    return {"changed": sorted(changed), "missing_now": sorted(missing),
            "new_since": sorted(rel for rel, _ in _scan()[0] if rel not in members), "same": len(same)}


def restore(snap_id: str, only: list[str] | None = None, dry_run: bool = False) -> dict:
    """Bring files back from a save point. Nothing is deleted; the current state is saved first.
    When STATUS.md comes back, the decision-log rows it has now and the save point lacks are kept.

    The result says what happened to every file: "restored", "not_restored" (with "reasons":
    path -> a key of HELD), "failed" (could not be written, e.g. open in another program),
    "kept" (made after the save point, left alone), "only_unmatched" (--only paths that are
    not in the save point) and "only" (the --only paths as understood, None = the whole project)."""
    path = _find(snap_id)
    snap = path.name[:-4]
    meta, changed, missing, same, members = _compare(path)  # refuses an unsafe or damaged zip before any write
    scope, unmatched = _scope(only, members) if only else (None, [])
    root = os.path.realpath(ROOT)
    todo: dict[str, zipfile.ZipInfo] = {}
    held: dict[str, str] = {}
    folded = {_fold(m) for m in members}
    busy: dict[str, bool] = {}  # unit folder -> an experiment is running there (asked once per unit)

    def running(unit: str) -> bool:
        if unit not in busy:
            busy[unit] = _unit_running(ROOT / unit)
        return busy[unit]

    def record(rel: str) -> bool:
        """A run record of a unit that --only does not name: restored alone it would no longer
        match the unit's checkpoints, which are never in a save point."""
        unit = _unit_of(rel)
        if unit is None or rel.count("/") != 4 or _fold(rel.rsplit("/", 1)[-1]) not in RUN_RECORDS:
            return False
        if _fold(unit) + "/state.json" not in folded and not os.path.isfile(_long(ROOT / unit / "state.json")):
            return False  # not an experiment unit, just a folder with such a file name in it
        return scope is None or not any(_under(_fold(entry), [_fold(unit)]) for entry in scope)

    for rel, info in {**changed, **missing}.items():
        if scope is not None and not _under(rel, scope):
            continue
        target = _long(ROOT / rel)
        try:  # where the file would really land: links followed, Windows short names (GIT~1) spelled out
            real = Path(os.path.realpath(ROOT / rel)).relative_to(root).as_posix()
        except ValueError:
            real = rel
        try:
            no_backup = os.path.lexists(target) and (os.path.islink(target)
                                                     or bool(_size_why(rel, os.path.getsize(target))))
        except OSError:
            no_backup = True
        if _excluded(rel) or _excluded(real):  # this tool never saves these: not ours to write
            held[rel] = "never saved"
        elif _bad_name(rel):
            held[rel] = "bad name"
        elif any(running(unit) for unit in {_unit_of(rel), _unit_of(real)} - {None}):
            held[rel] = "running"  # even when named with --only: the experiment is writing there
        elif scope is None and any(f == "team.json" or f.startswith(".claude/") for f in (_fold(rel), _fold(real))):
            held[rel] = "settings"
        elif scope is None and (_workflow(rel) or _workflow(real)):
            held[rel] = "workflow"
        elif record(rel) or record(real):
            held[rel] = "run record"
        elif _blocked(rel):
            held[rel] = "blocked"
        elif no_backup:
            held[rel] = "no backup"  # the save point made before restoring would leave the present version out
        else:
            todo[rel] = info
    in_scope = (lambda rel: _under(rel, scope)) if scope is not None else (lambda rel: True)
    out = {"id": snap, "restored": sorted(todo), "unchanged": sum(1 for rel in same if in_scope(rel)),
           "kept": sorted(rel for rel, _ in _scan()[0] if rel not in members and in_scope(rel)),
           "not_restored": sorted(held), "reasons": held, "failed": [], "only_unmatched": unmatched,
           "pre_restore": None, "logged": False, "dry_run": dry_run, "only": scope}
    if dry_run or not todo:
        return out
    pre = save(_t()["pre_label"].format(id=snap), kind="pre-restore")  # if this fails, nothing has been changed
    out["pre_restore"] = pre["id"]
    backed_up = {os.path.normcase(f["path"]) for f in pre["files"]}
    # The decision log only ever grows: rows written after the save point go back in after STATUS.md does.
    carried = _decision_rows() if "STATUS.md" in todo else []
    done: list[str] = []
    with zipfile.ZipFile(path) as zf:
        for rel in sorted(todo):
            if os.path.lexists(_long(ROOT / rel)) and os.path.normcase(rel) not in backed_up:
                held[rel] = "no backup"  # e.g. open in another program: overwriting it could not be undone
                continue
            mode = (todo[rel].external_attr >> 16) & 0o777
            try:
                with zf.open(todo[rel]) as member:
                    _write_atomic(ROOT / rel, member, mode or None)
                done.append(rel)
            except (OSError, *BROKEN) as e:  # this file stays as it was; the others still come back
                out["failed"].append({"path": rel, "error": str(e)})
    out["restored"], out["not_restored"] = done, sorted(held)
    if carried and "STATUS.md" in done:
        try:
            _add_rows(carried, only_missing=True)
        except OSError:
            pass  # STATUS.md is open somewhere: the rows are still in the pre-restore save point
    if done:
        try:
            out["logged"] = _log_restore(snap, str(meta.get("label", "")), pre["id"])
        except OSError:
            pass  # STATUS.md is open somewhere: the restore itself is done, only the note is missing
    return out


def prune(keep: int = 20, dry_run: bool = False) -> list[str]:
    """Remove the oldest save points beyond `keep`. Gate save points and the newest pre-restore always stay."""
    if keep < 0:
        raise ValueError(_t()["negative_keep"])
    snaps = _summaries()
    last_pre = next((s["id"] for s in snaps if s["kind"] == "pre-restore"), None)
    # If the clock was set back, the save point made last sorts below older ones: it stays all the
    # same, unless the user asked to keep none.
    last_made = max(snaps, key=lambda s: s["mtime_ns"])["id"] if snaps and keep else None
    gone = [s["id"] for s in snaps[keep:] if s["kind"] != "gate" and s["id"] not in (last_pre, last_made)]
    if not dry_run:
        stuck = []
        for snap in gone:
            try:
                (ROOT / DIR_NAME / f"{snap}.zip").unlink(missing_ok=True)
            except OSError:
                stuck.append(snap)
        if stuck:
            t = _t()
            raise OSError(t["stuck"].format(ids=t["sep"].join(stuck)))
    return gone


# ---------------------------------------------------------------- experiment runs

def _last_metrics(path: Path) -> dict | None:
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 65536))
            chunk = f.read()
    except OSError:
        return None
    for line in reversed(chunk.split(b"\n")[:-1]):  # what follows the last newline is still being written
        try:
            obj = json.loads(line.decode("utf-8"))
        except ValueError:
            continue
        if isinstance(obj, dict):
            return obj
    return None


def runs() -> list[dict]:
    """Every experiment unit under experiments/results/<exp>/<unit>/, the ones that need attention first."""
    num = _num
    out, now = [], time.time()
    for path in (ROOT / "experiments" / "results").glob("*/*/state.json"):
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(state, dict):
            continue
        unit = path.parent
        updated, status = num(state.get("updated")), state.get("status")
        if status == "running":
            alive = _lock_says(unit)  # the lock knows best: a long step between two heartbeats is still alive
            if alive is False:
                status = "interrupted"  # nobody holds the unit's lock: it was stopped, killed, or the computer restarted
            elif alive is None and _beat_stale(state, now):
                status = "interrupted"  # no lock to ask and no heartbeat for too long: the process is gone
        elif status == "done" and not (unit / "result.json").is_file():
            status = "interrupted"  # marked done but the result was never written
        elif status not in ("running", "done"):
            status = "failed"
        step, total = int(num(state.get("step"))), state.get("total")
        total = int(num(total)) if num(total) > 0 else None
        row = {"exp": str(state.get("exp") or unit.parent.name), "unit": str(state.get("unit") or unit.name),
                    "status": status, "step": step, "total": total,
                    "percent": round(100 * step / total, 1) if total else None,
                    "updated": updated, "age_s": max(0.0, now - updated), "command": str(state.get("command", "")),
                    "error": str(state.get("error", "")) if status == "failed" else "",
                    "checkpoints": sum(1 for d in unit.glob("checkpoints/step_*") if (d / "DONE").is_file()),
                    "last_metrics": strict(_last_metrics(unit / "metrics.jsonl"))}  # a diverged run logs NaN
        if isinstance(state.get("argv"), list):
            row["argv"] = [str(a) for a in state["argv"]]
        out.append(row)
    order = {"interrupted": 0, "failed": 0, "running": 1, "done": 2}
    return sorted(out, key=lambda r: (order[r["status"]], -r["updated"]))


# ---------------------------------------------------------------- command line

def _mb(n: float) -> str:
    return f"{n / 2**20:.1f} MB"


def _ago(seconds: float, t: dict | None = None) -> str:
    t = t or _t()
    for size, text in t["ago"]:
        if seconds >= size:
            return text.format(n=int(seconds // size))
    return t["just_now"]


def _when(seconds: float, t: dict | None = None) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(seconds))
    except (OSError, OverflowError, ValueError):
        return (t or _t())["no_date"]


def strict(value: object) -> object:
    """The same data with NaN and infinity turned into null: JSON has no way to write them."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {str(k): strict(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [strict(v) for v in value]
    return value


_strict = strict  # the older name


def _show(title: str, paths: list[str], limit: int = 30, t: dict | None = None) -> None:
    if paths:
        t = t or _t()
        print(t["count"].format(title=title, n=len(paths)))
        for rel in paths[:limit]:
            print(f"  {rel}")
        if len(paths) > limit:
            print(t["more"].format(n=len(paths) - limit))


def _run(args: argparse.Namespace) -> tuple[object, int]:
    """Do what was asked; print the plain-language report unless --json. Returns (result, exit code)."""
    say = (lambda *a: None) if args.json else print
    t = _t()

    def show(title: str, paths: list[str], limit: int = 30) -> None:
        _show(title, paths, limit, t)
    if args.cmd == "save":
        r = save(args.label, args.kind, args.to)
        say(t["saved"].format(id=r["id"], n=len(r["files"]), size=_mb(r["bytes"])))
        say(t["where"].format(zip=r["zip"]))
        left = r["skipped_files"]
        if left:
            say(t["left_out"].format(n=len(left)))
            for s in left[:15]:
                size = _mb(s["size"]) + t["size_sep"] if s["size"] is not None else ""
                say(t["left_item"].format(path=s["path"], size=size, why=t["why"].get(s["why"], s["why"])))
            if len(left) > 15:
                say(t["left_more"].format(n=len(left) - 15, meta=META))
        if r.get("copy"):
            say(t["copied"].format(path=r["copy"]))
        elif "copy_error" in r:
            print(t["copy_failed"].format(to=args.to, e=r["copy_error"]), file=sys.stderr)
            return r, 1
        return r, 0
    if args.cmd == "list":
        snaps = list_savepoints()
        say(t["none_yet"].format(py=PY) if not snaps else t["n_snaps"].format(n=len(snaps)))
        for s in snaps:
            say(t["snap_row"].format(id=s["id"], kind=s["kind"], when=_when(s["created"], t), n=s["n_files"],
                                     size=_mb(s["bytes"]), label=s["label"]))
        return snaps, 0
    if args.cmd == "diff":
        d = diff(args.id)
        if not args.json:
            print(t["diff_same"].format(n=d["same"]))
            show(t["changed"], d["changed"])
            show(t["missing_now"], d["missing_now"])
            show(t["new_since"], d["new_since"])
        return d, 0
    if args.cmd == "restore":
        r = restore(args.id, args.only, dry_run=not args.yes)
        if not args.json:
            # the same --only again: without it the command would do something else than it says
            again = "".join(f" {_quote(p)}" for p in ["--only", *r["only"]]) if r["only"] else ""
            done = t["did"] if r["pre_restore"] else t["would"]
            print(t["restore_head"].format(id=r["id"], done=done, n=len(r["restored"]), same=r["unchanged"]))
            show(t["restored_files"].format(done=done), r["restored"])
            for why, text in t["held"].items():
                show(t["held_title"].format(why=text), [rel for rel in r["not_restored"] if r["reasons"].get(rel) == why])
            show(t["failed_title"], [f["path"] for f in r["failed"]])
            show(t["unmatched"], r["only_unmatched"])
            show(t["kept"], r["kept"], limit=10)
            if r["pre_restore"]:
                cmd = f"{PY} tools/savepoint.py restore {r['pre_restore']}{again} --yes"
                print(t["undo"].format(pre=r["pre_restore"], cmd=cmd))
                if r["restored"] and not r["logged"]:
                    print(t["not_logged"])
            elif r["dry_run"] and r["restored"]:
                print(t["preview"].format(cmd=f"{PY} tools/savepoint.py restore {r['id']}{again} --yes"))
            else:
                print(t["nothing"])
        if r["failed"]:
            paths = t["sep"].join(f["path"] for f in r["failed"][:5])
            print(t["failed_err"].format(n=len(r["failed"]), paths=paths), file=sys.stderr)
            return r, 1
        return r, 0
    if args.cmd == "runs":
        rows = runs()
        say(t["no_runs"] if not rows else t["n_runs"].format(n=len(rows)))
        for r in rows:
            progress = (f"{r['step']}/{r['total']} ({r['percent']:.0f}%)" if r["total"]
                        else t["progress_step"].format(step=r["step"]))
            # An interrupted unit goes on from its checkpoint; a failed one fails again until its cause is fixed.
            hint = {"interrupted": "resume", "failed": "rerun"}.get(r["status"])
            tail = t[hint].format(cmd=r["command"]) if hint and r["command"] else ""
            error = t["reason"].format(error=r["error"]) if r["error"] else ""
            say(f"[{t['labels'][r['status']]}] {r['exp']}/{r['unit']}  {progress}  {_ago(r['age_s'], t)}{error}{tail}")
        return rows, 0
    gone = prune(args.keep, dry_run=not args.yes)
    if not gone:
        say(t["nothing_to_prune"])
    else:
        if not args.json:
            show(t["pruned"] if args.yes else t["would_prune"], gone)
        if not args.yes:
            say(t["prune_preview"].format(cmd=f"{PY} tools/savepoint.py prune --keep {args.keep} --yes"))
    return gone, 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # the messages may be Chinese; a Windows pipe is often not UTF-8
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="print the result as JSON")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("save", parents=[common], help="make a save point")
    p.add_argument("label", help="a few words saying what this state is")
    p.add_argument("--kind", choices=KINDS, default="manual")
    p.add_argument("--to", metavar="FOLDER", help="also copy the zip into this folder")
    sub.add_parser("list", parents=[common], help="the save points, newest first")
    p = sub.add_parser("diff", parents=[common], help="what changed since a save point")
    p.add_argument("id")
    p = sub.add_parser("restore", parents=[common], help="bring files back (a preview without --yes)")
    p.add_argument("id")
    p.add_argument("--only", nargs="+", metavar="PATH", help="restore only these files or folders")
    p.add_argument("--yes", action="store_true", help="really restore")
    sub.add_parser("runs", parents=[common], help="experiment runs and where they stopped")
    p = sub.add_parser("prune", parents=[common], help="remove old save points (a preview without --yes)")
    p.add_argument("--keep", type=int, default=20)
    p.add_argument("--yes", action="store_true", help="really remove")
    args = ap.parse_args(argv)
    try:
        result, code = _run(args)
    except (ValueError, OSError, OverflowError, *BROKEN) as e:  # expected problems: one plain sentence, no traceback
        print(_t()["error"].format(e=e), file=sys.stderr)
        if args.json:  # whoever reads the JSON gets an answer too
            print(json.dumps({"error": str(e)}, ensure_ascii=False, indent=2))
        return 1
    if args.json:
        print(json.dumps(strict(result), ensure_ascii=False, indent=2, allow_nan=False))
    return code


if __name__ == "__main__":
    sys.exit(main())

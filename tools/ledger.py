#!/usr/bin/env python3
"""What this project has used so far, stage by stage: model requests, tokens, tasks, reviews, experiment hours.

Claude Code, Codex CLI and Antigravity CLI each keep a record of every conversation on this
computer, and each record says how many tokens every request took. This tool adds those
numbers up for THIS project and splits them by research stage. No model is called and
nothing is sent anywhere.

    python tools/ledger.py scan          # read what is new, then print the summary
    python tools/ledger.py show          # print the summary (--json: all the numbers); counts first when the last count is old
    python tools/ledger.py mark-stage    # note which stage STATUS.md is in now (the dashboard and the Stop hook do this by themselves)

What it reads: token counts, model names, timestamps and ids. It never keeps message text,
prompts, titles, file paths or account details, and it writes only inside .dashboard/:

    .dashboard/ledger.json             the summary the dashboard shows
    .dashboard/ledger/requests.jsonl   one line per model request, so the totals stay when a tool deletes its old records
    .dashboard/ledger/stages.jsonl     when each stage began
    .dashboard/ledger/tasks.json       subagent tasks, skill uses, reviewer calls and experiment units seen so far
    .dashboard/ledger/cursor.json      how far each record has been read (the next scan reads only what is new)

What it cannot tell you: money. Subscriptions and prices differ, so these numbers are not a
bill and cannot be turned into one. It also sees this computer only, and experiment hours
are the time the program really ran, not billed compute.
"""
from __future__ import annotations

import argparse
import bisect
import errno
import hashlib
import json
import math
import os
import re
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

import team_config

try:
    from board import status_rows  # the stage table of STATUS.md, as tools/dashboard.py reads it
except Exception:  # board.py missing or broken: the same reading, here (no pattern that can hang on an odd line)
    def status_rows(text: str) -> list[tuple[int, str, str, str]]:
        rows = []
        for line in text.splitlines():
            line = line.strip()
            cells = [c.strip() for c in line[1:-1].split("|")] if len(line) > 1 and line[0] == line[-1] == "|" else []
            if len(cells) == 3 and cells[1] and re.match(r"\d\s+\S", cells[0]):
                rows.append((int(cells[0][0]), cells[0][1:].strip(), cells[1], cells[2]))
        return rows

ROOT = Path(__file__).resolve().parent.parent


def _home(env: str, *parts: str) -> Path:
    """Where a command-line tool keeps its records: its own environment variable, or the usual place."""
    if env and os.environ.get(env):
        return Path(os.environ[env]).expanduser()
    try:
        return Path.home().joinpath(*parts)
    except RuntimeError:  # no home folder can be worked out: a place that does not exist reads as "nothing found"
        return Path("~").joinpath(*parts)


CLAUDE_HOME = _home("CLAUDE_CONFIG_DIR", ".claude")
CODEX_HOME = _home("CODEX_HOME", ".codex")
AGY_HOME = _home("", ".gemini", "antigravity-cli")

BEFORE = "before tracking"  # the bucket for what was used before the first stage was noted
HOSTS = {"claude": "Claude Code", "codex": "Codex", "agy": "Antigravity"}
REVIEW_MAX_S = 1900  # a reviewer call ends within 30 minutes (ask_reviewer.py); one without an end is taken to last this long
SLACK_S = 5          # clocks of two programs on one computer agree to within this
CLAUDE_NAME_MAX = 200  # Claude Code cuts longer folder names here and adds a hash
LOCK_WAIT_S = 15.0     # how long a scan waits for one that another process is running before showing the last result
FRESH_S = 300          # `show` counts again first when the last count is older than this, or there is none
_LOCK_BYTE = 2**40     # the byte of requests.jsonl that a scan locks: far past the end, so reading and appending are never in its way
_ID = re.compile(r"[\w.-]{1,80}")
_ISO = re.compile(r"(\d{4}-\d\d-\d\d)[T ](\d\d:\d\d:\d\d)(\.\d+)?(Z|[+-]\d\d:?\d\d)?")
_LOCK = threading.RLock()  # the dashboard answers several requests at once
_SEEN: dict = {}           # what mark_stage() last looked at: an unchanged STATUS.md then costs two stat calls
_ZSTD: list = []           # [module or None] once the import was tried: a failed import is not free

TEXT = {
    "zh": {
        "never": "还没有统计过。面板开着时会自动统计；运行 python tools/ledger.py show 也会先统计一次。",
        "empty": "到目前为止，这台电脑上还没有找到这个项目的用量记录。",
        "requests": "到目前为止，这台电脑上为这个项目向模型发了 {n} 次请求。",
        "tokens": "token（模型读写文字的计量单位）：新读入 {new}，重复读取的上下文 {cached}，模型写出 {out}。",
        "cached": "重复读取的上下文走缓存，比新读入便宜得多，所以这个数字大不代表用得多。",
        "thinking": "模型写出的部分里，它的思考过程有 {n}。",
        "models": "按模型分：{list}。", "model": "{model}（{host}）{n} 次", "sep": "；",
        "tasks": "派给队员的子任务 {n} 个", "tasks_time": "，合计{t}", "skills": "调用 skill {n} 次", "tasks_failed": "{n} 次没有成功",
        "reviews": "外部审稿 {n} 次", "reviews_time": "，合计{t}", "reviews_failed": "，其中 {n} 次没有成功",
        "experiments": "实验 {u} 个单元，跑完 {d} 个，程序实际运行{t}。",
        "devices": "按设备分：{list}。", "device": "{device} {t}", "unknown_device": "没有写明设备",
        "comma": "，", "stop": "。",
        "s_requests": "{n} 次请求", "s_tokens": "{n} token", "s_tasks": "子任务 {n} 个", "s_skills": "skill {n} 次",
        "s_reviews": "审稿 {n} 次", "s_experiments": "实验运行 {t}", "s_none": "这个阶段还没有记录到用量",
        "before": "开始记录之前", "idle": "还没有进入任何阶段",
        "under_minute": "不到 1 分钟", "minutes": "{n} 分钟", "hours": "{n} 小时", "about": "约 {t}",
        "units": [(1e8, 1e8, "亿"), (1e4, 1e4, "万")],
        "h_stages": "按阶段：", "h_caveats": "要知道的限制：", "saved": "完整数字在 {path}",
        "c_local": "只统计这台电脑上的记录。在别的电脑、Gemini 网页版或 App、Colab、Hugging Face Jobs 上做的事不在里面。",
        "c_money": "这里没有金额：订阅方式和价格各不相同，这些数字不是账单，也换算不成账单。",
        "c_clock": "时长是程序实际运行的时间，按时钟算，不是云端计费的算力；同时进行的任务各算各的，加起来会比实际经过的时间长。",
        "c_deleted": "各个命令行工具会定期删除或压缩旧的对话记录，第一次统计之前就没有了的部分找不回来。",
        "c_stages": "阶段按时间划分：每个阶段何时开始，是组长每轮结束时、面板或这个工具运行时从 STATUS.md 记下的；第一次记录之前的用量都记在“开始记录之前”。",
        "c_gemini": "通过 Antigravity 调用的 Gemini 审稿只统计了次数和用时，没有统计 token。",
        "claude_none": "面板记录到了 Claude Code 的活动，但这台电脑上没有找到这个项目的 Claude Code 对话记录，所以它的 token 没有统计。",
        "unreadable": "有 {n} 个 {host} 记录文件读不了，这次没有统计。",
        "failed": "读 {host} 的记录时出错（{n}），这次没有统计它新增的部分。",
        "gone": "{host} 的旧记录已经不在这台电脑上了；以前统计到的数字保留着。",
        "codex_packed": "有 {n} 个较早的 Codex 对话是压缩保存的，这个版本的 Python 打不开（需要 3.14 以上）；其中如果有这个项目的，就没有统计进来。",
        "agy_missing": "有 {n} 个 Antigravity 对话在这台电脑上已经找不到记录（以前统计到的数字保留着）。",
        "units_estimated": "有 {n} 个实验单元是在开始记录实际运行时间之前跑的，它们的时长按“开始到最后一次更新”估算，中断过的会偏大。",
        "events_failed": "面板的活动记录读不了（{n}），子任务、skill 和审稿的次数可能不全。",
        "save_failed": "统计结果没能写进 .dashboard/（{n}），下次运行会重新统计。",
    },
    "en": {
        "never": "Nothing has been counted yet. The dashboard counts by itself while it is open; python tools/ledger.py show also counts once first.",
        "empty": "So far, no usage records for this project were found on this computer.",
        "requests": "So far, {n} requests were sent to models for this project from this computer.",
        "tokens": "Tokens (the unit in which models count text): {new} of new input, {cached} of context read again, {out} written by the models.",
        "cached": "Context read again comes from a cache and is far cheaper than new input, so a large number there does not mean heavy use.",
        "thinking": "Of what the models wrote, {n} tokens were their own thinking.",
        "models": "By model: {list}.", "model": "{model} ({host}) {n} requests", "sep": "; ",
        "tasks": "{n} subagent tasks", "tasks_time": ", {t} in all", "skills": "{n} skill uses", "tasks_failed": "{n} did not succeed",
        "reviews": "{n} outside reviewer calls", "reviews_time": ", {t} in all", "reviews_failed": ", of which {n} did not succeed",
        "experiments": "Experiments: {u} units, {d} finished, {t} of real running time.",
        "devices": "By device: {list}.", "device": "{device} {t}", "unknown_device": "device not stated",
        "comma": ", ", "stop": ".",
        "s_requests": "{n} requests", "s_tokens": "{n} tokens", "s_tasks": "{n} subagent tasks", "s_skills": "{n} skill uses",
        "s_reviews": "{n} reviewer calls", "s_experiments": "{t} of experiments", "s_none": "no usage recorded in this stage yet",
        "before": "Before tracking started", "idle": "Before the first stage",
        "under_minute": "under a minute", "minutes": "{n} minutes", "hours": "{n} hours", "about": "about {t}",
        "units": [(1e9, 1e9, "billion"), (1e6, 1e6, "million"), (1e4, 1e3, "thousand")],
        "h_stages": "By stage:", "h_caveats": "Limits to keep in mind:", "saved": "All the numbers are in {path}",
        "c_local": "Only records on this computer are counted. Work done on another computer, in the Gemini web page or app, on Colab or on Hugging Face Jobs is not included.",
        "c_money": "There are no money figures here: subscriptions and prices differ, so these numbers are not a bill and cannot be turned into one.",
        "c_clock": "Times are how long a program really ran by the clock, not billed compute; tasks that ran side by side are each counted, so the sum can be longer than the time that passed.",
        "c_deleted": "The command-line tools delete or compress old conversation records from time to time; what was gone before the first count cannot be recovered.",
        "c_stages": "Stages are split by time: when each stage began is noted from STATUS.md at the end of each of the lead's turns and whenever the dashboard or this tool runs; everything before the first note is under \"Before tracking started\".",
        "c_gemini": "Gemini reviews made through Antigravity are counted by number and time only; their tokens are not included.",
        "claude_none": "The dashboard recorded Claude Code activity, but no Claude Code conversation records for this project were found on this computer, so its tokens are not counted.",
        "unreadable": "{n} {host} record files could not be read and were left out this time.",
        "failed": "Reading the {host} records failed ({n}); what is new there was not counted this time.",
        "gone": "The older {host} records are no longer on this computer; the numbers counted earlier are kept.",
        "codex_packed": "{n} older Codex conversations are stored compressed and this version of Python cannot open them (3.14 or later is needed); any of them that belong to this project are not counted.",
        "agy_missing": "{n} Antigravity conversations no longer have records on this computer (the numbers counted earlier are kept).",
        "units_estimated": "{n} experiment units ran before real running time was recorded; their time is estimated from start to last update, which is too long for runs that were interrupted.",
        "events_failed": "The dashboard's activity log could not be read ({n}); the counts of subagent tasks, skills and reviews may be incomplete.",
        "save_failed": "The result could not be written into .dashboard/ ({n}); the next run counts again.",
    },
}


def lang() -> str:
    try:
        return "en" if team_config.load().get("language") == "en" else "zh"
    except Exception:  # an unreadable team.json must not stop the count
        return "zh"


# ---------------------------------------------------------------- small helpers

def _dir() -> Path:
    return ROOT / ".dashboard" / "ledger"


def _out() -> Path:
    return ROOT / ".dashboard" / "ledger.json"


def _write(path: Path, text: str) -> None:
    """Write through a temp file in the same folder, so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8", newline="\n")
        team_config.replace(tmp, path)
    finally:
        try:
            tmp.unlink(missing_ok=True)  # gone already when the replace worked
        except OSError:
            pass


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _json(line: bytes) -> dict | None:
    try:
        data = json.loads(line)
    except (ValueError, RecursionError):  # RecursionError: nested deeper than Python follows, as only a broken or hostile line is
        return None
    return data if isinstance(data, dict) else None


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _int(value: object) -> int:
    """A token count: a real, finite, non-negative number, otherwise 0."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    if isinstance(value, float) and not math.isfinite(value):
        return 0
    return max(0, int(value))


def _secs(value: object) -> float:
    """A length of time from a stored file: a real, finite, non-negative number, otherwise 0.
    (Python's json reads NaN and Infinity, which the dashboard's JSON.parse would refuse.)"""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return 0.0
    return max(0.0, float(value))


def _tag(value: object, limit: int = 80) -> str:
    """An id or a model name as it may be stored: letters, digits and a little punctuation.
    Nothing with spaces or slashes gets through, so a sentence or a path can never land in the ledger."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return ""
    return re.sub(r"[^\w.:()\[\]@+-]", "", str(value))[:limit]


def _epoch(value: object) -> float | None:
    """Seconds since 1970 from a number or from an ISO time such as 2026-12-19T23:08:01.123Z (no zone = UTC)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) and value > 0 else None
    m = _ISO.fullmatch(value.strip()) if isinstance(value, str) else None
    if not m:
        return None
    try:
        seconds = datetime.strptime(f"{m[1]} {m[2]}", "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
    except (ValueError, OverflowError, OSError):
        return None
    seconds += float(m[3] or 0)
    if m[4] and m[4] != "Z":
        shift = int(m[4][1:3]) * 3600 + int(m[4][-2:]) * 60
        seconds -= shift if m[4][0] == "+" else -shift
    return seconds if seconds > 0 else None  # as for numbers: no record of this project is older than 1970


def _norm(path: object) -> str:
    text = str(path).replace("\\", "/").rstrip("/")
    return text.casefold() if os.name == "nt" or re.match(r"[A-Za-z]:/", text) else text


def _inside(cwd: object) -> bool:
    """Whether a working folder written in a record is this project's folder or one inside it."""
    if not isinstance(cwd, str) or not cwd:
        return False
    root, here = _norm(ROOT), _norm(cwd)
    return here == root or here.startswith(root + "/")


def _reviewer_folder(cwd: object) -> bool:
    """ask_reviewer.py starts each reviewer in an empty temp folder named reviewer-XXXX."""
    return isinstance(cwd, str) and cwd.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].startswith("reviewer-")


def _zstd():
    if not _ZSTD:
        try:
            from compression import zstd  # Python 3.14+
            _ZSTD.append(zstd)
        except ImportError:
            _ZSTD.append(None)
    if _ZSTD[0] is None:
        raise ImportError("compression.zstd")
    return _ZSTD[0]


def _long(path: Path) -> Path:
    """On Windows, unless long paths were switched on for the whole computer, a path longer than 260
    characters cannot be opened, and glob() silently skips it. The \\\\?\\ form has no such limit.
    Subagent records lie deep under ~/.claude, so the record folders are read through it."""
    if os.name != "nt":
        return path
    text = os.path.abspath(path)  # the \\?\ form takes the path literally: no "..", no "/"
    if text.startswith("\\\\?\\"):
        return Path(text)
    return Path("\\\\?\\UNC\\" + text[2:] if text.startswith("\\\\") else "\\\\?\\" + text)


def _plain(path: Path) -> Path:
    """A path found through _long() in its usual form again, when it is short enough to need no prefix."""
    text = str(path)
    if not text.startswith("\\\\?\\"):
        return path
    usual = "\\\\" + text[8:] if text[4:8].upper() == "UNC\\" else text[4:]
    return Path(usual) if len(usual) < 260 else path


def _head(path: Path) -> str:
    """A fingerprint of a file's first line, to tell a file that was replaced from one that grew."""
    try:
        with open(path, "rb") as f:
            first = f.read(4096)
    except OSError:
        return ""
    end = first.find(b"\n")
    return hashlib.sha1(first[:end + 1]).hexdigest()[:16] if end >= 0 else ""


def _try_lock(handle) -> None:
    """One attempt to lock, without waiting. OSError: another process holds it. ImportError: no file locks here.
    The lock goes when the file is closed or the process ends, so a crashed scan never leaves one behind."""
    if os.name == "nt":
        import msvcrt
        handle.seek(_LOCK_BYTE)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _take():
    """Make this the only process scanning the project: two at once (the dashboard and a command, say)
    could each save the other's cursor with its own tasks and lose what lies between. Returns the open
    file that holds the lock; None when locking is not possible here (then the scan goes ahead without
    it); False when another process kept it for LOCK_WAIT_S."""
    try:
        _dir().mkdir(parents=True, exist_ok=True)
        handle = open(_dir() / "requests.jsonl", "a+b")
    except OSError:
        return None  # the writes at the end will say what is wrong with the folder
    deadline = time.monotonic() + LOCK_WAIT_S
    while True:
        try:
            _try_lock(handle)
            return handle
        except ImportError:
            return handle
        except OSError as e:
            if e.errno not in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK, errno.EDEADLK):
                return handle  # a file system without locks: go ahead without one
            if time.monotonic() >= deadline:
                handle.close()
                return False
            time.sleep(0.05)


def _lines(path: Path, offset: int = 0, packed: bool = False) -> Iterator[tuple[bytes, int]]:
    """The complete lines of a file from a byte offset on, each with the offset just after it.
    A last line without its newline is still being written: it is left for the next scan."""
    with (_zstd().open(path, "rb") if packed else open(path, "rb")) as f:
        if offset and not packed:
            f.seek(offset)
        for line in f:
            if not line.endswith(b"\n") and not packed:  # a compressed record is finished: its last line is whole
                return
            offset += len(line)
            yield line, offset


# ---------------------------------------------------------------- stages

def current_stage() -> str | None:
    """The stage of STATUS.md that work belongs to right now, as "<number> <name>": the row that is in
    progress, waiting at its gate or being reworked; when no row is, the last completed one; "" when
    nothing has started. None: the stage table cannot be read (the file may be half-written just now)."""
    try:
        text = (ROOT / "STATUS.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    rows = status_rows(text)
    if not rows:
        return None
    done = ""
    for n, stage, raw, _gate in rows:
        name = f"{n} {stage}"
        if "✅" in raw or "完成" in raw:
            done = name
        elif any(mark in raw for mark in ("🚦", "等待", "待你", "返工", "↺", "🔄", "进行")):
            return name
    return done


def _stages() -> list[dict]:
    """The recorded stage changes, oldest first: [{"ts", "stage"}]."""
    out = []
    try:
        lines = (_dir() / "stages.jsonl").read_bytes().split(b"\n")
    except OSError:
        return out
    for line in lines:
        row = _json(line) if line.strip() else None
        if row and _epoch(row.get("ts")) and isinstance(row.get("stage"), str):
            out.append({"ts": _epoch(row["ts"]), "stage": row["stage"]})
    return sorted(out, key=lambda r: r["ts"])


def mark_stage() -> None:
    """Note the time when STATUS.md moves to another stage. Cheap enough for every dashboard refresh;
    never raises, because the page must not fail over bookkeeping."""
    try:
        status, log = ROOT / "STATUS.md", _dir() / "stages.jsonl"
        st = status.stat()
        stamp = (str(ROOT), st.st_mtime_ns, st.st_size, _size(log))
        with _LOCK:
            if _SEEN.get("stamp") == stamp:
                return  # neither file changed since the last look
            stage = current_stage()
            if stage is None:
                return
            rows = _stages()
            if not rows or rows[-1]["stage"] != stage:
                now = round(time.time(), 2)
                # A start noted while the clock was ahead cannot lie after now. Left as it was, it would
                # stay the last row however often the new stage is added, and keep the work of now.
                rows = [{"ts": min(r["ts"], now), "stage": r["stage"]} for r in rows]
                rows.append({"ts": now, "stage": stage})
                # the file is tiny: rewriting it whole keeps the write atomic
                _write(log, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
            _SEEN["stamp"] = (str(ROOT), st.st_mtime_ns, st.st_size, _size(log))
    except Exception:  # OSError above all; whatever else, the page must not fail over bookkeeping
        pass


# ---------------------------------------------------------------- what is kept between scans

def _load_rows() -> dict[str, dict]:
    """The model requests counted so far, by key. A key that is there twice: the later line counts."""
    rows: dict[str, dict] = {}
    try:
        with open(_dir() / "requests.jsonl", "rb") as f:
            for line in f:
                row = _json(line)  # half a line left by a crash is skipped
                if row and isinstance(row.get("key"), str):
                    rows[row["key"]] = row
    except OSError:
        pass
    return rows


def _append_rows(new: list[dict]) -> None:
    """Add rows to requests.jsonl. This file only grows, so it is appended to, not rewritten: a crash
    can at worst leave half a line, which the reader skips, and the cursor is saved only afterwards,
    so the next scan reads those requests again and writes them whole."""
    if not new:
        return
    path = _dir() / "requests.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    data = "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in new).encode("utf-8")
    try:
        with open(path, "rb") as f:
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                data = b"\n" + data  # start on a fresh line after a half-written one
    except OSError:
        pass  # no file yet, or an empty one
    with open(path, "ab") as f:
        f.write(data)
        f.flush()


def _load_store() -> dict:
    """Tasks, reviews, experiment units and conversation ids seen in earlier scans. The dashboard's
    activity log starts afresh past 8 MB and experiment folders get deleted; what was counted stays."""
    data = _read_json(_dir() / "tasks.json")
    store: dict = {"version": 1, "claude_events": bool(data.get("claude_events"))}
    for name in ("agents", "launches", "skills", "reviews", "units"):
        value = data.get(name)
        store[name] = {k: v for k, v in value.items() if isinstance(v, dict)} if isinstance(value, dict) else {}
    ids = data.get("ids") if isinstance(data.get("ids"), dict) else {}
    store["ids"] = {host: {i for i in ids.get(host, []) if isinstance(i, str) and _ID.fullmatch(i)}
                    if isinstance(ids.get(host), list) else set() for host in ("codex", "agy")}  # sets while scanning, lists on disk
    return store


def _offset(value: object) -> bool:
    """Whether a stored read position can be used: a whole number of bytes, 0 or more. Anything else
    (a damaged or hand-edited cursor.json) means reading from the start; known requests are not counted twice."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _load_cursor() -> dict:
    data = _read_json(_dir() / "cursor.json")
    files = data.get("files")
    head = data.get("events_head")
    return {"version": 1, "events": data.get("events") if _offset(data.get("events")) else None,
            "events_head": head if isinstance(head, str) else "",
            "files": {k: v for k, v in files.items() if isinstance(v, dict) and _offset(v.get("o"))}
            if isinstance(files, dict) else {}}


def _put(rows: dict[str, dict], new: list[dict], row: dict) -> None:
    """Count a request once. One answer is written as several lines with the same numbers; should a
    tool ever write growing numbers instead, the line with the most output is the final one."""
    old = rows.get(row["key"])
    if old is None or row["out"] > _int(old.get("out")):
        rows[row["key"]] = row
        new.append(row)


# ---------------------------------------------------------------- the project's own records

def _event(line: bytes, store: dict) -> None:
    """Take from one line of .dashboard/events.jsonl what the ledger counts. Descriptions, task text
    and results in that line are not looked at."""
    if b'"host"' not in line:
        store["claude_events"] = True  # Claude Code is the only host that does not name itself
    if not any(mark in line for mark in (b'"agent_id"', b'"host"', b'"Agent"', b'"Task"', b'"Skill"', b'"Reviewer')):
        return
    ev = _json(line)
    ts = _epoch(ev.get("ts")) if ev else None
    if ts is None:
        return
    host = ev.get("host") if isinstance(ev.get("host"), str) and ev["host"] in HOSTS else "claude"
    name, tool = ev.get("event"), ev.get("tool")
    if host != "claude":
        for field in ("session", "agent_id"):  # these ids name the tool's own record of the conversation
            value = ev.get(field)
            if isinstance(value, str) and _ID.fullmatch(value):
                store["ids"][host].add(value)
    agent = _tag(ev.get("agent_id"))
    if agent:
        seen = store["agents"].setdefault(agent, {"ts": ts, "end": ts})
        seen["ts"], seen["end"] = min(_epoch(seen.get("ts")) or ts, ts), max(_epoch(seen.get("end")) or ts, ts)
    call = _tag(ev.get("tool_use_id")) or f"{name}:{ts}"
    kind = "launches" if tool in ("Agent", "Task") else "skills" if tool == "Skill" else ""
    if kind and name == "PreToolUse":
        store[kind].setdefault(call, {"ts": ts, "failed": False})
    elif kind and name == "PostToolUseFailure" and call in store[kind]:
        store[kind][call]["failed"] = True
    elif name in ("ReviewerStart", "ReviewerEnd"):
        # the run id holds the name of the reviewed file: only a fingerprint of it is kept
        key = hashlib.sha1(str(ev.get("run_id")).encode("utf-8", "replace")).hexdigest()[:12]
        review = store["reviews"].setdefault(key, {"ts": None, "end": None, "reviewer": "", "model": None, "code": None})
        if name == "ReviewerStart":
            review.update(ts=ts, reviewer=_tag(ev.get("reviewer"), 20))
        else:
            code, named = ev.get("exit_code"), str(ev.get("run_id")).rsplit("_", 2)
            review.update(end=ts, code=code if isinstance(code, int) and not isinstance(code, bool) else 1)
            if not review.get("reviewer") and len(named) == 3 and named[1] in ("gpt", "gemini", "claude"):
                review["reviewer"] = named[1]  # an end whose start was not recorded: the run id ends in _<reviewer>_<time>
            if isinstance(ev.get("model"), str):  # recorded by ask_reviewer.py; "" = the tool's own default model
                review.update(model=_tag(ev["model"]), effort=_tag(ev.get("effort"), 20))


def _one_event(line: bytes, store: dict) -> None:
    try:
        _event(line, store)
    except Exception:  # one odd line is skipped; it must not stop every later scan at the same place
        pass


def _scan_events(cursor: dict, store: dict) -> None:
    folder = ROOT / ".dashboard"
    log, old = folder / "events.jsonl", folder / "events.old.jsonl"
    offset, head, sources = cursor.get("events"), cursor.get("events_head"), []
    if offset is None:
        sources, offset = [(old, 0)], 0  # the first scan: the file kept from before the last fresh start, too
    # The hook started a fresh file: it is shorter than what was read, or (when no scan ran for a long
    # time) it has grown past that point but begins with another line.
    if _size(log) < offset or (offset and head and _head(log) != head):
        # what was not read yet is at the end of the file it put aside; if that one was put aside again
        # since, it is another file and is read whole (each event is counted once however often it is read)
        same = _size(old) >= offset and (not head or _head(old) == head)
        sources.append((old, offset if same else 0))
        offset = 0
    for path, start in sources:
        if path.is_file():
            for line, _ in _lines(path, start):
                _one_event(line, store)
    if log.is_file():
        for line, offset in _lines(log, offset):
            _one_event(line, store)
    cursor["events"] = offset
    cursor["events_head"] = _head(log) if offset else ""


def _scan_units(store: dict) -> None:
    """Experiment units under experiments/results/<exp>/<unit>/state.json (written by tools/ckpt.py)."""
    for path in map(_plain, _long(ROOT / "experiments" / "results").glob("*/*/state.json")):
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            continue
        if not isinstance(state, dict):
            continue
        exp, unit = str(state.get("exp") or path.parent.parent.name), str(state.get("unit") or path.parent.name)
        started, updated = _epoch(state.get("started")) or 0.0, _epoch(state.get("updated")) or 0.0
        active = state.get("active_seconds")
        counted = isinstance(active, (int, float)) and not isinstance(active, bool) and math.isfinite(active) and active >= 0
        # Estimated: from start to last update, but never past now (a clock that was ahead), and nothing
        # without a start time (0 there would make it the time since 1970).
        guess = max(0.0, min(updated, time.time()) - started) if started and updated else 0.0
        # A unit run again under the same name starts at another time: it is another entry, and the
        # hours of the first attempt stay counted. The unit name holds settings, so only its fingerprint is kept.
        key = hashlib.sha1(f"{exp}/{unit}".encode("utf-8", "replace")).hexdigest()[:12] + f"@{int(started)}"
        store["units"][key] = {
            "exp": exp[:80], "ts": started or updated, "status": str(state.get("status"))[:12],
            "secs": round(float(active), 1) if counted else round(guess, 1),
            "device": _tag(state.get("device"), 40), "estimated": not counted}


def _windows(store: dict) -> dict[str, list[tuple[float, float]]]:
    """When each reviewer was being called, to recognise the conversations those calls left behind."""
    out: dict[str, list[tuple[float, float]]] = {}
    for review in store["reviews"].values():
        start, end = _epoch(review.get("ts")), _epoch(review.get("end"))
        if start:
            out.setdefault(str(review.get("reviewer")), []).append((start - SLACK_S, (end or start + REVIEW_MAX_S) + SLACK_S))
    return out


def _in_window(windows: dict, reviewer: str, ts: object) -> bool:
    return isinstance(ts, (int, float)) and any(a <= ts <= b for a, b in windows.get(reviewer, []))


# ---------------------------------------------------------------- Claude Code

def _claude_ours(mode: str, cwd: object, ts: float | None, windows: dict) -> bool:
    if mode == "sure":  # the folder is named after this project: only a record that names another folder is not ours
        return not isinstance(cwd, str) or not cwd or _inside(cwd)
    if mode == "near":
        return _inside(cwd)
    return _reviewer_folder(cwd) and _in_window(windows, "claude", ts)


def _claude_file(path: Path, entry: dict, mode: str, windows: dict, rows: dict, new: list, now: float) -> None:
    lines = _lines(path, entry["o"])
    try:
        for line, entry["o"] in lines:
            if b'"usage"' not in line or b'"assistant"' not in line:
                continue  # most lines carry no usage: do not even parse them
            d = _json(line)
            msg = d.get("message") if d and d.get("type") == "assistant" else None
            usage = msg.get("usage") if isinstance(msg, dict) else None
            if not isinstance(usage, dict):
                continue
            ts = _epoch(d.get("timestamp"))
            if entry.get("ok") is None:
                entry["ok"] = _claude_ours(mode, d.get("cwd"), ts, windows)
            if not entry["ok"]:
                return
            ident = ":".join(_tag(v) for v in (msg.get("id"), d.get("requestId"))).strip(":") or _tag(d.get("uuid"))
            details = usage.get("output_tokens_details")
            row = {"ts": round(ts or now, 3), "host": "claude", "session": _tag(d.get("sessionId")),
                   "agent": _tag(d.get("agentId")), "model": _tag(msg.get("model")),
                   "in": _int(usage.get("input_tokens")), "cache_read": _int(usage.get("cache_read_input_tokens")),
                   "cache_write": _int(usage.get("cache_creation_input_tokens")), "out": _int(usage.get("output_tokens")),
                   "thinking": _int(details.get("thinking_tokens")) if isinstance(details, dict) else 0,
                   "key": "c:" + ident}
            if ident and msg.get("model") != "<synthetic>" and any(row[k] for k in ("in", "cache_read", "cache_write", "out")):
                _put(rows, new, row)
    finally:
        lines.close()


def _scan_claude(files: dict, store: dict, windows: dict, rows: dict, new: list, notes: list, now: float) -> str:
    """The project's folder under ~/.claude/projects/: main sessions, and subagents below them."""
    base = _long(CLAUDE_HOME / "projects")
    if not base.is_dir():
        return "none"
    # Claude Code (JavaScript) puts a "-" for every UTF-16 unit that is not a letter or digit: two for an emoji
    want = "".join(c if c.isascii() and c.isalnum() else "--" if ord(c) > 0xFFFF else "-" for c in str(ROOT)).casefold()
    folders = []
    with os.scandir(base) as it:
        for e in it:
            name = e.name.casefold()
            if not e.is_dir():
                continue
            if name == want:
                folders.append(("sure", "claude:", Path(e.path)))
                continue
            # a session started in a folder inside the project, or a very long path that was cut short:
            # the name only suggests it, the working folder written in the record decides
            near = name.startswith(want + "-") or (len(want) > CLAUDE_NAME_MAX and name.startswith(want[:CLAUDE_NAME_MAX] + "-"))
            # Claude called as a reviewer worked in a temp folder named reviewer-XXXX
            if near or (windows.get("claude") and re.search(r"-reviewer-[a-z0-9-]{4,20}$", name)):
                folders.append(("near" if near else "reviewer",
                                f"claude~{hashlib.sha1(e.name.encode('utf-8', 'replace')).hexdigest()[:10]}:", Path(e.path)))
    seen, bad, found = set(), 0, False
    for mode, prefix, folder in folders:
        found = found or mode == "sure"
        for path in [*folder.glob("*.jsonl"), *folder.glob("*/subagents/**/*.jsonl")]:
            key, path = prefix + path.relative_to(folder).as_posix(), _plain(path)
            seen.add(key)
            try:
                size = path.stat().st_size
                entry = files.get(key)
                if entry is None or size < entry["o"]:
                    entry = files[key] = {"o": 0}  # new, or it shrank: read it from the start (known requests are not counted twice)
                if entry.get("ok") is not False and entry["o"] < size:
                    _claude_file(path, entry, mode, windows, rows, new, now)
                found = found or entry.get("ok") is True
            except OSError:
                bad += 1
    for key in [k for k in files if k.startswith("claude") and k not in seen]:
        del files[key]  # the record is gone; its requests stay in requests.jsonl
    if bad:
        notes.append(["unreadable", bad, "claude"])
    return "none" if not found else "partial" if bad else "ok"


# ---------------------------------------------------------------- Codex CLI

def _codex_ours(entry: dict, ids: set[str], windows: dict) -> bool:
    return bool(entry.get("in") or (entry.get("sid") and entry["sid"] in ids) or (entry.get("par") and entry["par"] in ids)
                or (entry.get("rv") and _in_window(windows, "gpt", entry.get("t"))))


def _codex_file(path: Path, entry: dict, packed: bool, ids: set[str], windows: dict, rows: dict, new: list, now: float) -> None:
    lines, count = _lines(path, 0 if packed else entry["o"], packed), 0
    try:
        for line, end in lines:
            count += 1
            if not packed:
                entry["o"] = end
            if "sid" not in entry:
                d = _json(line) if b"session_meta" in line else None
                meta = d.get("payload") if d and d.get("type") == "session_meta" else None
                if isinstance(meta, dict):
                    # of the folder only two facts are kept: is it inside the project, is it a reviewer's temp folder
                    entry.update(sid=_tag(meta.get("id")), par=_tag(meta.get("parent_thread_id")), rv=_reviewer_folder(meta.get("cwd")),
                                 t=_epoch(d.get("timestamp")) or _epoch(meta.get("timestamp")) or 0, **{"in": _inside(meta.get("cwd"))})
                elif count >= 20:
                    entry["sid"] = ""  # no header where every session has one: not a record this tool understands
                if "sid" in entry and not _codex_ours(entry, ids, windows):
                    return  # another project's session: nothing more of it is read
                continue
            if b"turn_context" in line:
                d = _json(line)
                if d and d.get("type") == "turn_context" and isinstance(d.get("payload"), dict):
                    entry["m"] = _tag(d["payload"].get("model"))
            elif b"token_usage_record" in line:
                d = _json(line)
                payload = d.get("payload") if d and d.get("type") == "token_usage_record" else None
                usage = payload.get("usage") if isinstance(payload, dict) else None
                if not isinstance(usage, dict):
                    continue
                ts = _epoch(d.get("timestamp"))
                # Codex counts cached input inside input_tokens; here "in" is only what was read fresh.
                # (cache_write_input_tokens was 0 in every record seen; it is taken to be part of the input too.)
                total, cached, written = (_int(usage.get(k)) for k in ("input_tokens", "cached_input_tokens", "cache_write_input_tokens"))
                row = {"ts": round(ts or now, 3), "host": "codex", "session": entry.get("par") or entry["sid"],
                       "agent": entry["sid"] if entry.get("par") else "", "model": entry.get("m", ""),
                       "in": max(0, total - cached - written), "cache_read": cached, "cache_write": written,
                       "out": _int(usage.get("output_tokens")), "thinking": _int(usage.get("reasoning_output_tokens")),
                       "key": "x:" + (_tag(payload.get("response_id")) or f"{entry['sid']}:{ts}")}
                if total or row["out"]:
                    _put(rows, new, row)
    finally:
        lines.close()
    if packed:
        entry["o"] = entry["s"]  # a compressed record does not change any more: read once


def _scan_codex(files: dict, store: dict, windows: dict, rows: dict, new: list, notes: list, now: float) -> str:
    """~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl of every project on this computer: a session is ours
    when it worked inside the project folder, when the dashboard recorded its id, or when it is a reviewer
    call this project made."""
    base = _long(CODEX_HOME / "sessions")
    if not base.is_dir():
        return "none"
    ids, seen, bad, sealed = store["ids"]["codex"], set(), 0, 0
    for path in base.rglob("rollout-*.jsonl*"):
        packed = path.name.endswith(".jsonl.zst")
        if not packed and not path.name.endswith(".jsonl"):
            continue
        key, path = "codex:" + path.relative_to(base).as_posix(), _plain(path)
        seen.add(key)
        entry = files.get(key)
        if entry is not None and "sid" in entry and not _codex_ours(entry, ids, windows):
            continue  # known to be another project's: not even looked at
        try:
            size = path.stat().st_size
            if entry is None or (size != entry.get("s") if packed else size < entry["o"]):
                entry = {"o": 0}
            entry["s"] = size
            if "sid" not in entry or entry["o"] < size:
                _codex_file(path, entry, packed, ids, windows, rows, new, now)
            files[key] = entry
        except ImportError:
            sealed += 1  # compressed, and this Python has no zstd
        except OSError:
            bad += 1
        except Exception:
            if not packed:
                raise
            bad += 1  # a damaged compressed file
    for key in [k for k in files if k.startswith("codex:") and k not in seen]:
        del files[key]
    if sealed:
        notes.append(["codex_packed", sealed, "codex"])
    if bad:
        notes.append(["unreadable", bad, "codex"])
    return "partial" if sealed or bad else "ok"


# ---------------------------------------------------------------- Antigravity CLI

def _scan_agy(files: dict, store: dict, windows: dict, rows: dict, new: list, notes: list, now: float) -> str:
    """~/.gemini/antigravity-cli/brain/<conversation id>/.system_generated/logs/transcript.jsonl, for the
    conversations the dashboard recorded. (transcript_full.jsonl and chunks/ repeat the same steps.)"""
    ids = sorted(i for i in store["ids"]["agy"] if _ID.fullmatch(i) and i.strip("."))
    base = _long(AGY_HOME / "brain")
    if not ids:
        return "none"
    if not base.is_dir():
        notes.append(["agy_missing", len(ids), "agy"])
        return "none"
    missing = bad = 0
    for conv in ids:
        path, key = _plain(base / conv / ".system_generated" / "logs" / "transcript.jsonl"), "agy:" + conv
        try:
            size = path.stat().st_size
        except FileNotFoundError:
            missing += 1
            files.pop(key, None)
            continue
        except OSError:
            bad += 1
            continue
        entry = files.get(key)
        if entry is None or size < entry["o"]:
            entry = files[key] = {"o": 0}
        if entry["o"] >= size:
            continue
        lines = _lines(path, entry["o"])
        try:
            for line, entry["o"] in lines:
                if b"PLANNER_RESPONSE" not in line:
                    continue
                d = _json(line)
                if not d or d.get("type") != "PLANNER_RESPONSE" or d.get("source", "MODEL") != "MODEL":
                    continue
                # here cached context is counted beside input_tokens, not inside it (seen: cache_read > input)
                row = {"ts": round(_epoch(d.get("created_at")) or now, 3), "host": "agy", "session": conv, "agent": "",
                       "model": _tag(d.get("model")), "in": _int(d.get("input_tokens")), "cache_read": _int(d.get("cache_read_tokens")),
                       "cache_write": 0, "out": _int(d.get("output_tokens")), "thinking": _int(d.get("thinking_tokens")),
                       "key": f"g:{conv}:{_tag(d.get('step_index'))}"}
                if row["in"] or row["cache_read"] or row["out"]:
                    _put(rows, new, row)
        except OSError:
            bad += 1
        finally:
            lines.close()
    if missing:
        notes.append(["agy_missing", missing, "agy"])
    if bad:
        notes.append(["unreadable", bad, "agy"])
    return "none" if missing == len(ids) else "partial" if missing or bad else "ok"


# ---------------------------------------------------------------- adding up

def _blank() -> dict:
    return {"models": {}, "agents": 0, "agent_secs": 0.0, "launches": 0, "skills": 0, "failed": 0, "reviews": {}, "experiments": {}}


def _shape(acc: dict, by_agent: bool) -> dict:
    fields = ("requests", "input", "cache_read", "cache_write", "output", "thinking")
    models = [dict(zip(fields, v), host=host, model=model or "unknown")
              for (host, model), v in sorted(acc["models"].items(), key=lambda kv: (-kv[1][0], kv[0]))]
    return {
        "models": [{k: m[k] for k in ("host", "model", *fields)} for m in models],
        "tokens": {k: sum(m[k] for m in models) for k in fields},
        "tasks": {"subagents": acc["agents"] if by_agent else acc["launches"], "skills": acc["skills"],
                  "subagent_minutes": round(acc["agent_secs"] / 60, 1) if by_agent else 0.0, "failed": acc["failed"]},
        "reviews": [{"reviewer": reviewer, "model": model, "count": v[0], "minutes": round(v[1] / 60, 1), "failed": v[2]}
                    for (reviewer, model), v in sorted(acc["reviews"].items())],
        "experiments": [{"exp": exp, "units": v[0], "done": v[1], "failed": v[2], "hours": round(v[3] / 3600, 2),
                         "device": device or "unknown", "estimated": bool(v[4])}
                        for (exp, device), v in sorted(acc["experiments"].items())],
    }


def _build(rows: dict[str, dict], store: dict, stages: list[dict], coverage: dict, notes: list, now: float) -> dict:
    starts, names = [s["ts"] for s in stages], [s["stage"] for s in stages]
    buckets: dict[str, dict] = {}
    total, earliest = _blank(), []

    def at(ts: object) -> list[dict]:
        """The stage a moment belongs to, and the total. Anything before the first noted stage is "before tracking"."""
        ts = _epoch(ts) or now
        earliest.append(ts)
        i = bisect.bisect_right(starts, ts) - 1
        name = names[i] if i >= 0 else BEFORE
        if name not in buckets:
            buckets[name] = _blank()
        return [buckets[name], total]

    for row in rows.values():
        for acc in at(row.get("ts")):
            sums = acc["models"].setdefault((str(row.get("host")), str(row.get("model") or "")), [0] * 6)
            for i, field in enumerate(("in", "cache_read", "cache_write", "out", "thinking")):
                sums[i + 1] += _int(row.get(field))
            sums[0] += 1
    for agent in store["agents"].values():
        for acc in at(agent.get("ts")):
            acc["agents"] += 1
            acc["agent_secs"] += max(0.0, (_epoch(agent.get("end")) or 0) - (_epoch(agent.get("ts")) or 0))
    for kind in ("launches", "skills"):
        for call in store[kind].values():
            for acc in at(call.get("ts")):
                acc[kind] += 1
                acc["failed"] += bool(call.get("failed"))
    gemini = False
    for review in store["reviews"].values():
        start, end, model = _epoch(review.get("ts")), _epoch(review.get("end")), review.get("model")
        gemini = gemini or review.get("reviewer") == "gemini"
        for acc in at(start or end):
            sums = acc["reviews"].setdefault((str(review.get("reviewer") or "unknown"),
                                              "unknown" if model is None else str(model) or "default"), [0, 0.0, 0])
            sums[0] += 1
            sums[1] += max(0.0, end - start) if start and end else 0.0  # an end without its start: counted, no time known
            sums[2] += review.get("code") not in (0, None)
    estimated = 0
    for unit in store["units"].values():
        estimated += bool(unit.get("estimated"))
        for acc in at(unit.get("ts")):
            sums = acc["experiments"].setdefault((str(unit.get("exp")), str(unit.get("device") or "")), [0, 0, 0, 0.0, 0])
            sums[0] += 1
            sums[1] += unit.get("status") == "done"
            sums[2] += unit.get("status") == "failed"
            sums[3] += _secs(unit.get("secs"))
            sums[4] += bool(unit.get("estimated"))
    if estimated:
        notes.append(["units_estimated", estimated, ""])
    if store.get("claude_events") and coverage.get("claude") == "none":
        notes.append(["claude_none", 0, "claude"])

    # Subagents are counted by the agents that were seen at work. A lead whose hooks do not report its
    # subagents leaves only the launches: then those are counted, in every stage alike.
    by_agent = total["agents"] >= total["launches"]
    order = ([BEFORE] if BEFORE in buckets else []) + list(dict.fromkeys(names))
    out = []
    for name in order:
        spans = [(starts[i], starts[i + 1] if i + 1 < len(starts) else None) for i in range(len(names)) if names[i] == name]
        begin = spans[0][0] if spans else (min(earliest) if earliest else None)
        until = spans[-1][1] if spans else (starts[0] if starts else None)
        out.append({"stage": name, "kind": "before" if name == BEFORE else "stage" if name else "idle",
                    "from": begin, "to": until, **_shape(buckets.get(name) or _blank(), by_agent)})
    return {"updated": round(now, 2), "since": round(min(earliest), 2) if earliest else None,
            "coverage": {**coverage, "note_codes": notes}, "stages": out, "total": _shape(total, by_agent),
            "gemini_reviews": gemini}


# ---------------------------------------------------------------- plain sentences

def _n(value: float, language: str) -> str:
    """A count as people say it: 12,345,678 -> "12.3 million" / "1234.6 万"."""
    t = TEXT[language]
    bigger = None
    for least, size, word in t["units"]:
        if value >= least:
            if bigger and round(value / size, 1) * size >= bigger[1]:
                least, size, word = bigger  # 999,960 is "1 million", not "1000 thousand"
            return f"{value / size:.1f}".removesuffix(".0") + " " + word
        bigger = (least, size, word)
    return f"{int(value):,}" if language == "en" else str(int(value))


def _time(seconds: float, language: str) -> str:
    t = TEXT[language]
    if seconds < 60:
        return t["under_minute"]
    if seconds < 5400:
        return t["minutes"].format(n=round(seconds / 60))
    return t["hours"].format(n=f"{seconds / 3600:.1f}".removesuffix(".0"))


def _about(seconds: float, language: str) -> str:
    """A length of time inside a sentence: "about 5 minutes", but plainly "under a minute"."""
    return _time(seconds, language) if seconds < 60 else TEXT[language]["about"].format(t=_time(seconds, language))


def _label(stage: dict, language: str) -> str:
    t = TEXT[language]
    if stage.get("kind") == "before":
        return t["before"]
    if not stage.get("stage"):
        return t["idle"]
    name = str(stage["stage"])
    if language == "en":
        try:  # the stage names of STATUS.md are Chinese; the dashboard's word list has their English
            import i18n
            number, _, rest = name.partition(" ")
            return f"{number} {i18n.text(rest)}"
        except Exception:
            pass
    return name


def _sentences(part: dict, language: str) -> list[str]:
    """The totals as short sentences. No money, and no share of any quota: these are counts only."""
    t, tok, tasks = TEXT[language], part["tokens"], part["tasks"]
    reviews, units = part["reviews"], part["experiments"]
    if not (tok["requests"] or tasks["subagents"] or tasks["skills"] or reviews or units):
        return [t["empty"]]
    out = []
    if tok["requests"]:
        out.append(t["requests"].format(n=_n(tok["requests"], language)))
        out.append(t["tokens"].format(new=_n(tok["input"] + tok["cache_write"], language), cached=_n(tok["cache_read"], language),
                                      out=_n(tok["output"], language)))
        if tok["cache_read"]:
            out.append(t["cached"])
        if tok["thinking"]:
            out.append(t["thinking"].format(n=_n(tok["thinking"], language)))
        out.append(t["models"].format(list=t["sep"].join(
            t["model"].format(model=m["model"], host=HOSTS.get(m["host"], m["host"]), n=_n(m["requests"], language))
            for m in part["models"][:6])))
    if tasks["subagents"] or tasks["skills"]:
        bits = []
        if tasks["subagents"]:
            bits.append(t["tasks"].format(n=tasks["subagents"])
                        + (t["tasks_time"].format(t=_about(tasks["subagent_minutes"] * 60, language)) if tasks["subagent_minutes"] else ""))
        if tasks["skills"]:
            bits.append(t["skills"].format(n=tasks["skills"]))
        if tasks["failed"]:
            bits.append(t["tasks_failed"].format(n=tasks["failed"]))
        out.append(t["sep"].join(bits) + t["stop"])
    if reviews:
        count, minutes, failed = (sum(r[k] for r in reviews) for k in ("count", "minutes", "failed"))
        line = t["reviews"].format(n=count) + (t["reviews_time"].format(t=_about(minutes * 60, language)) if minutes else "")
        out.append(line + (t["reviews_failed"].format(n=failed) if failed else "") + t["stop"])
    if units:
        out.append(t["experiments"].format(u=sum(u["units"] for u in units), d=sum(u["done"] for u in units),
                                           t=_about(sum(u["hours"] for u in units) * 3600, language)))
        devices: dict[str, float] = {}
        for u in units:
            devices[u["device"]] = devices.get(u["device"], 0.0) + u["hours"]
        if set(devices) != {"unknown"}:
            out.append(t["devices"].format(list=t["sep"].join(
                t["device"].format(device=t["unknown_device"] if d == "unknown" else d, t=_time(h * 3600, language))
                for d, h in sorted(devices.items()))))
    return out


def _one_line(part: dict, language: str) -> str:
    t, tok, tasks = TEXT[language], part["tokens"], part["tasks"]
    bits = []
    if tok["requests"]:
        bits += [t["s_requests"].format(n=_n(tok["requests"], language)),
                 t["s_tokens"].format(n=_n(tok["input"] + tok["cache_write"] + tok["cache_read"] + tok["output"], language))]
    if tasks["subagents"]:
        bits.append(t["s_tasks"].format(n=tasks["subagents"]))
    if tasks["skills"]:
        bits.append(t["s_skills"].format(n=tasks["skills"]))
    if part["reviews"]:
        bits.append(t["s_reviews"].format(n=sum(r["count"] for r in part["reviews"])))
    if part["experiments"]:
        bits.append(t["s_experiments"].format(t=_time(sum(u["hours"] for u in part["experiments"]) * 3600, language)))
    return t["comma"].join(bits) if bits else t["s_none"]


_ONE = re.compile(r"(?<![\d.,])1 ((?:outside )?(?:requests|tokens|subagent tasks|skill uses|reviewer calls|units|minutes|hours))\b")


def _say(text: str, language: str) -> str:
    """English only: "1 requests" -> "1 request"."""
    return _ONE.sub(lambda m: "1 " + m[1][:-1], text) if language == "en" else text


def _render(data: dict, language: str) -> dict:
    """Add the sentences in the team's language. They are made again at every load(), so switching
    the language in the dashboard needs no new scan."""
    t = TEXT[language]
    coverage = data["coverage"]
    coverage["notes"] = []
    for note in coverage.get("note_codes", []):
        if isinstance(note, list) and len(note) == 3 and note[0] in t:
            coverage["notes"].append(_say(t[note[0]].format(n=note[1], host=HOSTS.get(note[2], note[2])), language))
    for stage in data["stages"]:
        stage["label"] = _label(stage, language)
        stage["plain"] = [_say(_one_line(stage, language), language)]
    data["plain"] = [_say(line, language) for line in _sentences(data["total"], language)] if data.get("updated") else [t["never"]]
    data["caveats"] = [t[key] for key in ("c_local", "c_money", "c_clock", "c_deleted", "c_stages")]
    if data.get("gemini_reviews"):
        data["caveats"].append(t["c_gemini"])
    return data


# ---------------------------------------------------------------- the three entry points

def _empty() -> dict:
    return {"updated": None, "since": None, "coverage": {"claude": "none", "codex": "none", "agy": "none", "note_codes": []},
            "stages": [], "total": _shape(_blank(), True), "gemini_reviews": False}


def _valid(data: dict) -> bool:
    """Whether a ledger.json has the parts the sentences are made from (it may be from an older version)."""
    def part(p: object) -> bool:
        return (isinstance(p, dict) and all(isinstance(p.get(k), list) for k in ("models", "reviews", "experiments"))
                and all(isinstance(p.get(k), dict) for k in ("tokens", "tasks")))
    return (isinstance(data.get("coverage"), dict) and isinstance(data.get("stages"), list)
            and part(data.get("total")) and all(part(s) for s in data["stages"]))


def load() -> dict:
    """The result of the last scan, with its sentences in the team's language; the empty shape when there is none."""
    data = _read_json(_out())
    try:
        return _render(data if _valid(data) else _empty(), lang())
    except (KeyError, TypeError, ValueError, AttributeError):  # a file edited by hand into something else
        return _render(_empty(), lang())


def scan() -> dict:
    """Read what is new in the records of the three tools and of the project, add it to what was
    counted before, and write .dashboard/ledger.json. Running it twice changes nothing. A record that
    cannot be read becomes a note in "coverage"; it does not stop the count."""
    with _LOCK:
        mark_stage()
        held = _take()
        if held is False:
            return load()  # another process is scanning: what it saved last is the answer for now
        try:
            return _scan()
        finally:
            if held:
                held.close()  # closing the file gives the lock back


def show() -> dict:
    """What `show` prints: the last summary, counted again first when there is none yet or it is more than
    FRESH_S old (or dated in the future: a clock that was ahead). The lead runs it at every gate, and without
    the dashboard open nothing else would ever count. A fresh summary is only read, so `show` stays fast."""
    data = load()
    updated = data.get("updated")
    # A little "ahead" is rounding ("updated" keeps two decimals, which can round up); far ahead is a wrong clock.
    if type(updated) in (int, float) and -60 <= time.time() - updated < FRESH_S:
        return data
    return scan()


def _scan() -> dict:
    """scan() once this process alone is scanning."""
    now = time.time()
    cursor, store, rows = _load_cursor(), _load_store(), _load_rows()
    new: list[dict] = []
    notes: list[list] = []
    try:
        _scan_events(cursor, store)
    except Exception as e:  # only the kind of error is noted: its message would hold a path
        notes.append(["events_failed", type(e).__name__, ""])
    try:
        _scan_units(store)
    except Exception:
        pass  # experiments already counted stay in the store
    windows, coverage = _windows(store), {}
    for host, reader in (("claude", _scan_claude), ("codex", _scan_codex), ("agy", _scan_agy)):
        try:
            coverage[host] = reader(cursor["files"], store, windows, rows, new, notes, now)
        except Exception as e:
            coverage[host] = "partial"
            notes.append(["failed", type(e).__name__, host])
        if coverage[host] == "none" and any(r.get("host") == host for r in rows.values()):
            coverage[host] = "partial"  # nothing to read now, but there was earlier
            notes.append(["gone", 0, host])
    store["ids"] = {host: sorted(found) for host, found in store["ids"].items()}
    result = _build(rows, store, _stages(), coverage, notes, now)
    try:
        _append_rows(new)  # first the requests, last the cursor: a crash in between only means reading again
        _write(_dir() / "tasks.json", json.dumps(store, ensure_ascii=False, separators=(",", ":")) + "\n")
        _write(_dir() / "cursor.json", json.dumps(cursor, ensure_ascii=False, separators=(",", ":")) + "\n")
        _write(_out(), json.dumps(_render(result, lang()), ensure_ascii=False, indent=1) + "\n")
    except OSError as e:
        notes.append(["save_failed", type(e).__name__, ""])
    return _render(result, lang())


def _print(data: dict) -> None:
    t = TEXT[lang()]
    print("\n".join(data["plain"]))
    if data["stages"]:
        print("\n" + t["h_stages"])
        for stage in data["stages"]:
            print(f"  {stage['label']}: {stage['plain'][0]}")
    print("\n" + t["h_caveats"])
    for line in data["caveats"] + data["coverage"]["notes"]:
        print(f"  - {line}")
    print("\n" + t["saved"].format(path=".dashboard/ledger.json"))


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # the sentences may be Chinese; a Windows pipe is often not UTF-8
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="print all the numbers as JSON")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("scan", parents=[common], help="read what is new and print the summary")
    sub.add_parser("show", parents=[common], help=f"print the summary; counts first when the last count is over {FRESH_S // 60} minutes old")
    sub.add_parser("mark-stage", help="note which stage STATUS.md is in now")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "mark-stage":
            mark_stage()
            return 0
        data = scan() if args.cmd == "scan" else show()
    except Exception as e:  # one plain sentence, never a traceback
        print(f"Could not count the usage ({type(e).__name__})." if lang() == "en" else f"没能统计用量（{type(e).__name__}）。", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=1))
    else:
        _print(data)
    return 0


if __name__ == "__main__":
    sys.exit(main())

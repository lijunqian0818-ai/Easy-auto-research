#!/usr/bin/env python3
"""Checkpoints for experiment code, so that a long run can always be continued.

An experiment is split into units (one setting x one seed). Each unit owns the folder
experiments/results/<exp>/<unit>/ and keeps there: state.json (progress and a heartbeat),
checkpoints/step_XXXXXXXX/ (complete only once the empty file DONE exists), metrics.jsonl
and, when finished, result.json. Running the same command again skips finished units and
continues an unfinished one from its newest complete checkpoint.

    python tools/ckpt.py                          # print the usage pattern
    python experiments/src/_template/run.py       # a complete example to copy

numpy and torch are optional: their random state is saved only when they can be imported.
Set the environment variable CKPT_ROOT to keep results under another project folder.

While a process works on a unit it holds a lock on the file .lock in the unit's folder. The
operating system drops the lock when the process ends, however it ends, so a second copy of
the same command gets ckpt.Busy for that unit instead of writing over a run that is alive.

Messages are in the language set in the project's team.json ("language": "en" or "zh"; Chinese
when unset). lang() tells which, for experiment code that prints its own.

Experiment code in another language (team.json's code_language: Rust, C++, Julia, R)
-------------------------------------------------------------------------------------
    python tools/ckpt.py run <exp> <unit> [--total N] [--every-minutes M] [--config KEY=VALUE ...] -- <command> [args...]

runs <command> as one unit, from the project folder. This Python process holds the unit's lock and keeps its
state.json up to date (status, step, heartbeat, and the line that continues it), so `savepoint.py runs` and the
dashboard show the unit like any other. Running the same line again skips a finished unit and continues an
unfinished one. The unit's settings (part of its identity): --config key=value, once per setting (a value that
reads as JSON, such as 0.1, 3 or true, is that; any other is text), or --config '<JSON object>'. Windows PowerShell
5.1 drops the quotes inside JSON, so use key=value there; the recorded line uses it whenever the values allow.
<command> gets these environment variables:
    CKPT_UNIT_DIR       experiments/results/<exp>/<unit>, absolute
    CKPT_RESUME_DIR     the newest complete checkpoint folder; empty on a fresh start
    CKPT_RESUME_STEP    the step of that checkpoint; empty on a fresh start
    CKPT_EVERY_MINUTES  how often to write a checkpoint (default 10)
    CKPT_CONFIG         the config as a JSON object ("{}" without it; a changed config is refused, as in Run)
    CKPT_EXP, CKPT_UNIT, CKPT_ROOT
and writes in CKPT_UNIT_DIR only:
    checkpoints/step_XXXXXXXX/  (the step, at least 8 digits): write the files into
        checkpoints/.tmp_step_XXXXXXXX_<pid>/ first, the empty file DONE last, then rename the folder.
        A folder without DONE never counts. Complete ones older than the newest --keep (2) are removed for it.
    metrics.jsonl       optional: append one JSON object per line, each with "step" (the progress shown)
    result.json         when finished: a JSON object. Exit code 0 with result.json marks the unit done;
                        any other exit marks it failed. Ctrl+C leaves it interrupted, to be continued.
It never writes state.json or .lock itself: they belong to this process. If this process is killed, on Windows
the program ends with it; elsewhere the unit counts as running until the program ends, so no second copy starts.
A relative <command> path is taken from the project folder.
"""
from __future__ import annotations

import base64
import errno
import hashlib
import importlib
import itertools
import json
import operator
import os
import random
import re
import shlex
import shutil
import stat
import subprocess
import sys
import time
import types
import weakref
from pathlib import Path
from typing import Callable, Iterator

ROOT = Path(os.environ["CKPT_ROOT"]).resolve() if os.environ.get("CKPT_ROOT") else Path(__file__).resolve().parent.parent

MIN_FREE_BYTES = 2**30    # below this much free disk space, save() warns before it tries
HEARTBEAT_SECONDS = 5     # state.json is rewritten at most this often between checkpoints
NAME_CHARS = 48           # sweep() cuts unit names here: Windows allows about 260 characters for a whole path
_BAD_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_RESERVED = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", re.IGNORECASE)  # device names on Windows
_JUNCTION = 0xA0000003    # reparse tag of a Windows directory junction
_LOCK_BYTE = 2**30
_LOCKS: dict[str, object] = {}  # unit folder -> open lock file, for the units this process is running
_METRICS: weakref.WeakSet = weakref.WeakSet()  # metrics.jsonl files held open for appending (weak: a forgotten Run lets go)
_LOCK_TRIES, _LOCK_WAIT = 5, 0.05  # a liveness probe holds the lock for microseconds: look again before saying Busy
_OPTIONAL: dict[str, object] = {}  # module name -> module, or None when it cannot be imported
_INTERPRETERS: dict[str, str] = {}  # sys.executable -> how to write it in a command
_ADDRESS = re.compile(r" at 0x[0-9A-Fa-f]+")  # text that holds a memory address differs in every process

USAGE = """ckpt.py：让实验随时能接着跑。同一条命令再运行一次，做完的单元会跳过，没做完的从最近的完整存档继续。

    import ckpt
    for run in ckpt.sweep("my_exp", {"lr": [0.1, 0.01]}, seeds=[0, 1, 2], total=1000):
        with run:                                   # 出错时自动记为 failed；Ctrl+C 之后可以继续
            ckpt.seed_everything(run.config["seed"])
            x, loss, start = init(), None, 0
            state = run.resume()                    # 没有存档时返回 None
            if state:                               # finish 要用到的量（这里是 loss）也从存档里取
                x, loss, start = state["x"], state["loss"], state["step"]
                ckpt.set_rng_state(state["rng"])
            for step in range(start + 1, 1001):
                x, loss = update(x, run.config["lr"])
                run.log(step=step, loss=loss)       # 追加到 metrics.jsonl，每行都带上 step=
                # 每一步都调用：传一个函数，只有真正存档时才会执行它（默认每 10 分钟存一次）
                run.maybe_save(step, lambda: {"x": x, "loss": loss, "rng": ckpt.rng_state()})
            run.finish({"loss": loss})              # 写 result.json，标记完成

存档里要放齐"接着跑"和 finish 需要的全部东西：进程可能正好停在最后一次存档之后、finish 之前，
那时循环一步都不会再跑，只在循环里赋值的变量就不存在。没存进去的东西恢复后从头开始，结果就会不一样。

数组：放进 state 的 numpy 数组 / torch 张量会存成普通数字和列表，读回来是 list（数值是 float64），要自己转回去：
    x = np.asarray(state["x"], dtype=np.float32)        # 或 torch.tensor(state["x"], dtype=torch.float32)
数组和模型权重更适合用 write_files 写成文件（保留 dtype，也快得多）：
    run.maybe_save(step, lambda: {"rng": ckpt.rng_state()}, write_files=lambda d: np.save(d / "x.npy", x))
    x = np.load(run.checkpoint_dir(state["step"]) / "x.npy")                   # 恢复时；torch 用 torch.save(...) / torch.load(...)

读结果用 run.metrics()，不要直接读 metrics.jsonl：中断的那一次在存档之后多记的行还留在文件里，接着跑时会再记一遍；
run.metrics() 会去掉重复的那部分。它靠 step 判断，所以 run.log 一定要带 step=（不带 step 的行会原样全部保留）。

同一个单元同时只能由一个进程跑：第二个进程会得到 ckpt.Busy（模板里的做法是跳过它，去跑下一个单元）。
配置里的值要能写成固定的文字（数字、字符串、列表等）；函数或对象请改传它的名字字符串。

只用于测试的参数（如 --crash-at）不该出现在“继续”的命令里：传 drop_flags={"--crash-at": 1, "--slow": 0}
（参数名 -> 它后面跟几个值），记下的命令就不带它们。

完整示例：experiments/src/_template/run.py    查看进度：python tools/savepoint.py runs
其他语言（Rust、C++、Julia、R）的实验：python tools/ckpt.py run --help"""

USAGE_EN = """ckpt.py: experiments that can always be continued. Run the same command again: finished units are
skipped, an unfinished one goes on from its newest complete checkpoint.

    import ckpt
    for run in ckpt.sweep("my_exp", {"lr": [0.1, 0.01]}, seeds=[0, 1, 2], total=1000):
        with run:                                   # an error marks the unit failed; after Ctrl+C it can go on
            ckpt.seed_everything(run.config["seed"])
            x, loss, start = init(), None, 0
            state = run.resume()                    # None when there is no checkpoint yet
            if state:                               # what finish needs (here: loss) also comes from the checkpoint
                x, loss, start = state["x"], state["loss"], state["step"]
                ckpt.set_rng_state(state["rng"])
            for step in range(start + 1, 1001):
                x, loss = update(x, run.config["lr"])
                run.log(step=step, loss=loss)       # appended to metrics.jsonl; give every row step=
                # call it at every step: the function runs only when a checkpoint is really written (by default every 10 minutes)
                run.maybe_save(step, lambda: {"x": x, "loss": loss, "rng": ckpt.rng_state()})
            run.finish({"loss": loss})              # writes result.json and marks the unit done

Put everything needed to go on, and everything finish needs, into the checkpoint: the process may stop
just after the last checkpoint and before finish. Then the loop does not run even once, and a variable
that is only set inside it does not exist. Whatever is not saved starts from scratch, and the result changes.

Arrays: numpy arrays and torch tensors in the state are stored as plain numbers and lists and come back as
lists (float64 values); turn them back yourself:
    x = np.asarray(state["x"], dtype=np.float32)        # or torch.tensor(state["x"], dtype=torch.float32)
Arrays and model weights are better written as files with write_files (keeps the dtype, and is much faster):
    run.maybe_save(step, lambda: {"rng": ckpt.rng_state()}, write_files=lambda d: np.save(d / "x.npy", x))
    x = np.load(run.checkpoint_dir(state["step"]) / "x.npy")                   # when resuming; with torch: torch.save(...) / torch.load(...)

Read results with run.metrics(), not metrics.jsonl itself: rows an interrupted attempt logged after its
checkpoint are still in the file and are logged again when the run goes on; run.metrics() drops them.
It goes by step, so always give run.log a step= (rows without one are all kept as they are).

Only one process at a time can run a unit: a second one gets ckpt.Busy (the template skips that unit
and takes the next). Config values must have a fixed written form (numbers, strings, lists, ...);
pass the name of a function or object as a string instead of the thing itself.

Arguments only for testing (such as --crash-at) should not be part of the command that continues a run:
pass drop_flags={"--crash-at": 1, "--slow": 0} (argument -> how many values follow it) and the recorded
command leaves them out.

Full example: experiments/src/_template/run.py    Progress: python tools/savepoint.py runs
Experiments in another language (Rust, C++, Julia, R): python tools/ckpt.py run --help"""

# Every other message for the user, in the two languages team.json can choose (see lang()).
TEXT = {
    "zh": {
        "not_json": "{kind} 类型的值不能存成 JSON（{obj}）；请先转成数字、字符串或列表，大的对象用 write_files 写成文件。",
        "unstable": "配置项 {key!r} 的值（{kind} 类型：{text}）没有固定的文字形式，每次运行写出来都不一样，"
                    "单元就对不上号、没法接着跑。请改成传一个名字字符串（比如 \"adam\"），在实验代码里再按名字取用对应的函数或对象。",
        "bad_name": "实验名或单元名不能当文件夹名用：{name!r}"
                    "（不能含 \\ / : * ? \" < > |，不能以空格或点开头结尾，也不能是 con、nul 这类 Windows 保留名）",
        "unreadable": "{dir} 里的 state.json 读不出来，无法确认配置是否一致；请换一个新的单元名或实验名，或者删除这个单元文件夹后重跑。",
        "config_changed": "{dir} 里已有用另一套配置跑出的结果，这次的配置变了；请换一个新的单元名或实验名，或者删除这个单元文件夹后重跑。",
        "too_long": "{dir} 里写不了存档（{e}）。多半是路径太长：Windows 默认整条路径最多约 260 个字符。"
                    "请把项目文件夹放到更短的路径下，或用更短的实验名。",
        "busy": "{name} 正由另一个还在运行的进程{pid}处理，这里不动它；等它结束或先停掉它，再运行同一条命令。",
        "pid": "（进程号 {pid}）",
        "warning": "[ckpt] 警告：{text}",
        "state_not_written": "进度文件 state.json 没有写成（{e}），实验继续运行。",
        "metrics_gap": "{name} 从第 {step} 步的存档继续，但 metrics.jsonl 只记到第 {last} 步，中间这些步的记录缺失"
                       "（被“还原”退回去了，或者当时没有记录）；需要完整曲线时，请换一个新的单元名或实验名重跑这个单元。",
        "negative_step": "步数不能是负数：{step}",
        "low_disk": "磁盘只剩 {mb:.0f} MB，存档可能写不下；请清理磁盘。",
        "save_failed": "第 {step} 步的存档没有写成（{e}）；上一个完整存档还在，实验继续运行。",
        "save_long_path": "路径太长可能是原因（Windows 默认最多约 260 个字符）：把项目放到更短的路径下，或用更短的实验名。",
        "cli_done": "{name} 已经跑完（有 result.json），没有要做的了。",
        "cli_resume": "{name} 从第 {step} 步的存档继续。",
        "cli_no_result": "命令正常结束，但没有写 result.json",
        "cli_exit": "命令以退出码 {code} 结束",
        "cli_not_started": "命令启动不了：{e}",
        "cli_blocked": "Windows 的“智能应用控制”拦下了这个程序：没有签名、刚编译出来的程序有时会被它拦住，"
                       "而且同一个文件会一直被拦。改动代码后重新编译，生成的是另一个文件，往往就能运行；仍被拦时请告诉用户，由用户决定怎么处理。",
        "cli_no_command": "请在 -- 后面写要运行的命令，例如：python tools/ckpt.py run my_exp seed=0 -- cargo run --release",
        "cli_bad_config": "--config 要是一个 JSON 对象，或者 键=值（可写多个 --config）：{e}。"
                          "Windows PowerShell 5.1 会去掉 JSON 里的引号，在那里请写成 --config seed=0 --config opt=adam。",
    },
    "en": {
        "not_json": "A value of type {kind} cannot be stored as JSON ({obj}); turn it into numbers, strings or lists first, "
                    "and write large objects as files with write_files.",
        "unstable": "The value of config item {key!r} ({kind}: {text}) has no fixed written form: it is written differently "
                    "in every run, so the unit cannot be matched and continued. Pass a name string instead (such as \"adam\") "
                    "and look up the function or object by that name in the experiment code.",
        "bad_name": "This experiment or unit name cannot be a folder name: {name!r} (no \\ / : * ? \" < > |, no space or dot "
                    "at the start or end, and not a reserved Windows name such as con or nul)",
        "unreadable": "state.json in {dir} cannot be read, so there is no telling whether the config is the same; use a new "
                      "unit or experiment name, or delete this unit's folder and run again.",
        "config_changed": "{dir} already holds results made with another config, and the config has changed; use a new "
                          "unit or experiment name, or delete this unit's folder and run again.",
        "too_long": "Checkpoints cannot be written in {dir} ({e}). Most likely the path is too long: Windows allows about "
                    "260 characters for a whole path by default. Move the project folder to a shorter path, or use a shorter experiment name.",
        "busy": "{name} is being run by another process that is still alive{pid}, so it is left alone here; wait for that "
                "process to end, or stop it, then run the same command again.",
        "pid": " (process {pid})",
        "warning": "[ckpt] Warning: {text}",
        "state_not_written": "the progress file state.json could not be written ({e}); the experiment goes on.",
        "metrics_gap": "{name} goes on from the checkpoint at step {step}, but metrics.jsonl only reaches step {last}; the "
                       "rows in between are missing (a restore took them back, or they were never logged). For a complete "
                       "curve, run this unit again under a new unit or experiment name.",
        "negative_step": "The step cannot be negative: {step}",
        "low_disk": "Only {mb:.0f} MB of disk space is left, so the checkpoint may not fit; please free some space.",
        "save_failed": "the checkpoint for step {step} was not written ({e}); the previous complete checkpoint is still "
                       "there and the experiment goes on.",
        "save_long_path": " The path may be too long (Windows allows about 260 characters by default): move the project to a "
                          "shorter path, or use a shorter experiment name.",
        "cli_done": "{name} is finished already (it has result.json): nothing to do.",
        "cli_resume": "{name} goes on from the checkpoint at step {step}.",
        "cli_no_result": "the command ended normally but wrote no result.json",
        "cli_exit": "the command ended with exit code {code}",
        "cli_not_started": "The command could not be started: {e}",
        "cli_blocked": "Windows Smart App Control blocked this program: it sometimes blocks unsigned programs that were just "
                       "compiled, and keeps blocking the same file. After a change to the code a new build is another file "
                       "and often runs; if it is still blocked, tell the user, who decides what to do about it.",
        "cli_no_command": "Write the command to run after --, for example: python tools/ckpt.py run my_exp seed=0 -- cargo run --release",
        "cli_bad_config": "--config must be a JSON object or key=value (--config may be given more than once): {e}. "
                          "Windows PowerShell 5.1 drops the quotes inside JSON: there, write --config seed=0 --config opt=adam.",
    },
}


def lang() -> str:
    """The language of the messages: "language" in the project's team.json, Chinese unless it says "en".
    Experiment code that prints its own messages can ask this too (the template does)."""
    try:
        data = json.loads((ROOT / "team.json").read_text(encoding="utf-8"))
        try:
            import team_config  # the same check as every other tool; ckpt.py copied somewhere alone still works
            data = team_config.clean(data)[0]
        except ImportError:
            pass
        return "en" if isinstance(data, dict) and data.get("language") == "en" else "zh"
    except Exception:  # no team.json, or one that cannot be read
        return "zh"


def _say(message: str, /, **kw) -> str:
    """One message in the project's language; positional-only, so a placeholder may be called "key"."""
    return TEXT[lang()][message].format(**kw)


def _warn(text: str) -> None:
    print(_say("warning", text=text), file=sys.stderr)


def _retry(fn: Callable, *args):
    """Windows and OneDrive can hold a file for a moment; try again a few times."""
    for attempt in range(6):
        try:
            return fn(*args)
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.05 * 2**attempt)


def atomic_write(path, data: bytes | str) -> None:
    """Write through a temp file in the same folder, so a crash never leaves half a file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(data.encode("utf-8") if isinstance(data, str) else data)
            f.flush()
            os.fsync(f.fileno())
        _retry(os.replace, tmp, path)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:  # must not hide the error that brought us here
            pass


def _plain(obj):
    """For json.dumps: numpy and torch numbers and arrays become plain numbers and lists, paths become text."""
    for method in ("tolist", "item"):
        if callable(getattr(obj, method, None)):
            return getattr(obj, method)()
    if isinstance(obj, os.PathLike):
        return os.fspath(obj)
    raise TypeError(_say("not_json", kind=type(obj).__name__, obj=f"{obj!r:.80}"))


def atomic_json(path, obj) -> None:
    atomic_write(path, json.dumps(obj, ensure_ascii=False, indent=1, default=_plain) + "\n")


def _canon(value, key):
    """A config value as plain JSON that reads the same in every process. `key` is only for the message."""
    if isinstance(value, (str, int, float, type(None))):
        return value
    if isinstance(value, dict):
        return {k: _canon(v, key) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_canon(v, key) for v in value]
    if isinstance(value, (set, frozenset)):
        # a set has no order of its own, and the order of iteration changes from one process to the next
        return sorted((_canon(v, key) for v in value), key=lambda v: json.dumps(v, sort_keys=True))
    if isinstance(value, os.PathLike):
        return os.fspath(value)
    if not isinstance(value, type):  # numpy.int64(3) and 3 are the same setting
        for method in ("tolist", "item"):
            if callable(getattr(value, method, None)):
                return _canon(getattr(value, method)(), key)
    kind, text = type(value), str(value)
    if (isinstance(value, (types.FunctionType, types.BuiltinFunctionType, types.MethodType))
            or (kind.__repr__ is object.__repr__ and kind.__str__ is object.__str__) or _ADDRESS.search(text)):
        raise Refused(_say("unstable", key=key, kind=kind.__name__, text=f"{text:.60}"))
    return text


def _stable(config):
    """The whole config in the form that is hashed and stored in state.json."""
    if isinstance(config, dict):
        return {k: _canon(v, k) for k, v in config.items()}
    return _canon(config, "config")


def config_hash(config: dict) -> str:
    text = json.dumps(_stable(config), sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("ascii")).hexdigest()[:12]


def _name_text(key, value) -> str:
    """A grid value for the readable part of a unit name: plain values as str() always wrote them."""
    value = _canon(value, key)
    return json.dumps(value, sort_keys=True, ensure_ascii=False) if isinstance(value, (list, dict)) else str(value)


def _optional(name: str):
    if name not in _OPTIONAL:  # also remembers a failure: a failed import of torch can take seconds each time
        try:
            _OPTIONAL[name] = importlib.import_module(name)
        except Exception:  # not installed, or installed but broken: the experiment simply does not use it
            _OPTIONAL[name] = None
    return _OPTIONAL[name]


def seed_everything(seed: int) -> None:
    random.seed(seed)
    np, torch = _optional("numpy"), _optional("torch")
    if np is not None:
        np.random.seed(seed % 2**32)
    if torch is not None:
        torch.manual_seed(seed)


def rng_state() -> dict:
    """The global random state of random, numpy and torch (CPU) as plain JSON.
    Generators you created yourself (np.random.default_rng, torch.Generator) are yours to save."""
    version, internal, gauss = random.getstate()
    state: dict = {"random": [version, list(internal), gauss]}
    np, torch = _optional("numpy"), _optional("torch")
    if np is not None:
        name, keys, pos, has_gauss, cached = np.random.get_state()
        state["numpy"] = [name, keys.tolist(), int(pos), int(has_gauss), float(cached)]
    if torch is not None:
        state["torch"] = base64.b64encode(bytes(torch.get_rng_state().tolist())).decode("ascii")
    return state


def set_rng_state(state: dict) -> None:
    version, internal, gauss = state["random"]
    random.setstate((version, tuple(internal), gauss))
    np, torch = _optional("numpy"), _optional("torch")
    if np is not None and "numpy" in state:
        name, keys, pos, has_gauss, cached = state["numpy"]
        np.random.set_state((name, np.array(keys, dtype=np.uint32), pos, has_gauss, cached))
    if torch is not None and "torch" in state:
        torch.set_rng_state(torch.tensor(list(base64.b64decode(state["torch"])), dtype=torch.uint8))


def _without(args: list[str], drop_flags: dict[str, int]) -> list[str]:
    """The arguments without the flags named in drop_flags (flag -> how many values follow it),
    written either as "--flag value" or as "--flag=value"."""
    out, i = [], 0
    while i < len(args):
        arg = args[i]
        if arg == "--":  # everything after it is a plain argument, never a flag
            out.extend(args[i:])
            break
        if arg in drop_flags:
            i += 1 + max(0, int(drop_flags[arg]))
            continue
        if arg.split("=", 1)[0] in drop_flags and "=" in arg:
            i += 1
            continue
        out.append(arg)
        i += 1
    return out


def _argv(drop_flags: dict[str, int] | None = None) -> list[str]:
    """How to start this process again from the project folder, interpreter first. Paths inside the
    project are relative with forward slashes: PowerShell, cmd and Git Bash all take those.
    drop_flags: arguments to leave out (flag -> how many values follow it), e.g. a test-only --crash-at."""
    def inside(arg: str) -> str | None:
        try:  # abspath, not resolve: a virtual environment's python is a link that must be kept
            return Path(os.path.abspath(arg)).relative_to(ROOT).as_posix() if os.path.exists(arg) else None
        except ValueError:
            return None
    exe = sys.executable or "python"
    interpreter = inside(exe)
    if interpreter is None:
        if exe not in _INTERPRETERS:
            _INTERPRETERS[exe] = exe
            for name in ("python", "python3"):  # only when typing that name really starts this interpreter
                try:
                    found = shutil.which(name)
                    if found and os.path.samefile(found, exe):
                        _INTERPRETERS[exe] = name
                        break
                except (OSError, ValueError):
                    pass
        interpreter = _INTERPRETERS[exe]
    script = [inside(sys.argv[0]) or sys.argv[0]] if sys.argv else []
    rest = sys.argv[1:]
    return [interpreter, *script, *(_without(rest, drop_flags) if drop_flags else rest)]


def _quote(args: list[str]) -> str:
    return subprocess.list2cmdline(args) if os.name == "nt" else shlex.join(args)


def _command() -> str:
    """The same as one line to paste into a terminal."""
    return _quote(_argv())


def _is_link(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) == _JUNCTION


def _drop(folder: Path) -> None:
    if _is_link(folder) or not folder.is_dir():
        return  # a link leads to somebody's own folder, and we only ever make folders: not ours to remove
    try:
        (folder / "DONE").unlink(missing_ok=True)  # first, so a half-removed folder never looks complete
    except OSError:
        return
    shutil.rmtree(folder, ignore_errors=True)


class Busy(RuntimeError):
    """Another process that is still alive is working on this unit."""


class Refused(ValueError):
    """The unit cannot be used as asked: its name is no folder name, or its folder holds other settings."""


def _try_lock(handle, shared: bool = False) -> None:
    """One attempt that does not wait. OSError: not taken. ImportError: no file locks on this platform."""
    if os.name == "nt":
        import msvcrt
        handle.seek(_LOCK_BYTE)  # Windows refuses reads of a locked byte: keep it far from the (empty) content
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)


def _lock(folder: Path) -> bool:
    """Take the unit's lock for this process. False: another live process holds it."""
    key = os.path.normcase(os.path.abspath(folder))
    if key in _LOCKS:
        return True
    try:
        folder.mkdir(parents=True, exist_ok=True)
        handle = open(folder / ".lock", "a+b")
    except OSError:
        return True  # the write that follows will report what is wrong with the folder
    for attempt in range(_LOCK_TRIES):
        try:
            _try_lock(handle)
            break
        except ImportError:
            break  # a platform without file locks: work without one
        except OSError as e:
            if e.errno not in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK, errno.EDEADLK):
                break  # any other error means this file system cannot lock: work without one
            if attempt == _LOCK_TRIES - 1:
                handle.close()
                return False
            time.sleep(_LOCK_WAIT)  # is_running() of the dashboard may be looking just now
    _LOCKS[key] = handle
    return True


def is_running(folder: Path) -> bool | None:
    """Whether a live process holds this unit right now. None: cannot tell (no lock file, or no file locks here)."""
    key = os.path.normcase(os.path.abspath(folder))
    if key in _LOCKS:
        return True  # this very process is running it
    try:
        handle = open(Path(folder) / ".lock", "r+b")
    except OSError:
        return None
    try:
        _try_lock(handle, shared=True)  # shared where the platform has it, so two probes never see each other
        if os.name == "nt":
            import msvcrt
            handle.seek(_LOCK_BYTE)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        return False  # we could take the lock, so nobody holds it
    except ImportError:
        return None
    except OSError as e:
        return True if e.errno in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK, errno.EDEADLK) else None
    finally:
        handle.close()


def _unlock(folder: Path) -> None:
    handle = _LOCKS.pop(os.path.normcase(os.path.abspath(folder)), None)
    if handle is not None:
        try:
            handle.close()  # closing the file gives the lock back
        except OSError:
            pass


def _close(handle) -> None:
    _METRICS.discard(handle)
    try:
        handle.close()
    except OSError:
        pass


def _release_all() -> None:
    """Close every file this module holds open (tests call it before they remove their folder)."""
    for handle in list(_METRICS):
        _close(handle)
    for key in list(_LOCKS):
        _unlock(Path(key))


def _forget_in_child() -> None:
    """After fork: the child (a DataLoader or multiprocessing worker) got copies of our open files. Close the
    copies without unlocking: the lock stays with the parent, and ends with the parent even if a worker lives on."""
    handles = list(_LOCKS.values()) + list(_METRICS)
    _LOCKS.clear()
    _METRICS.clear()
    for handle in handles:
        try:
            handle.close()
        except OSError:
            pass


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_forget_in_child)


def _sync_dir(folder: Path) -> None:
    """Make the names in a folder last through a power cut (Windows cannot open a folder for this, and need not)."""
    if os.name == "nt":
        return
    try:
        fd = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _sync_tree(folder: Path) -> None:
    """Push every file the caller wrote into a checkpoint out to the disk. Without this a power cut
    shortly after save() can leave DONE next to a model file that is empty."""
    for path in folder.rglob("*"):
        if path.is_file() and not _is_link(path):
            try:
                with open(path, "rb+") as f:
                    os.fsync(f.fileno())
            except OSError:  # read-only, or held by a virus scanner: the checkpoint is still worth having
                pass
        elif path.is_dir() and not _is_link(path):
            _sync_dir(path)
    _sync_dir(folder)


def _is_step(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _has_step(row: dict, limit: float) -> bool:
    return isinstance(row.get("step"), (int, float)) and row["step"] > limit


def _notify(exp: str, unit: str, status: str) -> None:
    """Tell tools/notify.py, when the project has it, that a unit finished or failed. Whatever goes
    wrong there (no such file, no network, a bug) is not the experiment's problem."""
    try:
        import notify
        notify.run_event(exp, unit, status)
    except Exception:
        pass


class Run:
    """One unit of an experiment: its folder, its checkpoints, its metrics and its result."""

    def __init__(self, exp: str, unit: str, config: dict, total: int | None = None, every_minutes: float = 10,
                 every_steps: int | None = None, keep: int = 2, device: str = "",
                 drop_flags: dict[str, int] | None = None):
        """drop_flags: command-line arguments that must not be part of the recorded command that
        continues the unit (flag -> how many values follow it), e.g. {"--crash-at": 1, "--slow": 0}."""
        for name in (exp, unit):
            # Windows drops a final dot or space and keeps names like "con" for devices
            if (not isinstance(name, str) or not name or name in (".", "..") or _BAD_NAME.search(name)
                    or name != name.strip() or name.endswith(".") or _RESERVED.fullmatch(name)):
                raise Refused(_say("bad_name", name=name))
        self.exp, self.unit, self.config, self.total = exp, unit, config, total
        self.every_minutes, self.every_steps, self.keep = every_minutes, every_steps, max(1, keep)
        self.dir: Path = ROOT / "experiments" / "results" / exp / unit
        self.hash = config_hash(config)
        now = time.time()
        # what goes into state.json is the config as plain JSON; run.config stays what the caller passed
        stored = json.loads(json.dumps(_stable(config)))
        self.state: dict = {"exp": exp, "unit": unit, "config": stored, "config_hash": self.hash, "status": "running",
                            "step": 0, "started": now, "updated": now, "resumed_at": [],
                            # active_seconds: how long the unit has really been running, added up over every
                            # attempt (updated - started would also count the time it lay interrupted).
                            # device: where it runs, e.g. an id from tools/inventory.py such as "local-gpu-0".
                            "active_seconds": 0.0, "device": ""}
        if (self.dir / "state.json").is_file():
            try:
                old = json.loads((self.dir / "state.json").read_text(encoding="utf-8"))
                old_hash = old["config_hash"]
            except (OSError, ValueError, KeyError, TypeError):
                raise Refused(_say("unreadable", dir=self.dir)) from None
            if old_hash != self.hash:
                raise Refused(_say("config_changed", dir=self.dir))
            self.state.update(old)
            if not isinstance(self.state["resumed_at"], list):
                self.state["resumed_at"] = []
            active = self.state["active_seconds"]
            if isinstance(active, bool) or not isinstance(active, (int, float)) or not 0 <= active < float("inf"):
                self.state["active_seconds"] = 0.0
        if device or not isinstance(self.state["device"], str):
            self.state["device"] = str(device)  # not named this time: the device recorded earlier stays
        # Nothing is written here: looking at a unit (as sweep() does) must not change it.
        argv = _argv(drop_flags)
        self.state.update(total=total, every_minutes=every_minutes, command=_quote(argv), argv=argv, pid=os.getpid())
        # Intervals are measured on the monotonic clock: the wall clock can be set back.
        self._written = float("-inf")
        self._last_save, self._last_step = time.monotonic(), None
        self._tail_checked = self._claimed = False
        self._ticked: float | None = None  # monotonic time up to which active_seconds is counted; None: not running
        self._metrics = None  # metrics.jsonl, kept open: opening it for every row costs most of a millisecond on Windows

    def _claim(self) -> None:
        """Before the first write: make sure no other live process is running this unit."""
        if self._claimed:
            return
        if os.name == "nt" and len(str(self.dir)) > 150:
            # A whole path may be about 260 characters long on Windows. Try the longest one a checkpoint
            # needs now, and say so before the run starts instead of failing to save in the middle of it.
            probe = self.dir / "checkpoints" / f".tmp_step_00000000_{os.getpid()}"
            try:
                probe.mkdir(parents=True, exist_ok=True)
                atomic_write(probe / "state.json", b"")
            except OSError as e:
                raise Refused(_say("too_long", dir=self.dir, e=e)) from None
            finally:
                shutil.rmtree(probe, ignore_errors=True)
        if not _lock(self.dir):
            try:
                pid = json.loads((self.dir / "state.json").read_text(encoding="utf-8")).get("pid")
            except (OSError, ValueError, AttributeError):
                pid = None
            raise Busy(_say("busy", name=f"{self.exp}/{self.unit}", pid=_say("pid", pid=pid) if pid else ""))
        self._claimed = True
        if self._ticked is None:
            self._ticked = time.monotonic()  # from here on this process is running the unit

    def __del__(self) -> None:
        try:  # a Run that was dropped without finish() lets go of its file
            _close(self._metrics)
        except Exception:  # half-built object, or the interpreter is shutting down
            pass

    def _release(self) -> None:
        if self._metrics is not None:
            _close(self._metrics)
            self._metrics = None
        if self._claimed:
            self._claimed = False
            _unlock(self.dir)
        self._ticked = None  # not running any more: time after this is not the unit's

    # ------------------------------------------------------------ state.json

    def _beat(self, force: bool = False, **changes) -> None:
        """Refresh the heartbeat. A failed write must not stop the experiment."""
        tick = time.monotonic()
        # Add the time since the last beat of this process. A run that is killed loses at most the
        # seconds since its last written beat, and the time it then lies interrupted is never counted.
        active = self.state["active_seconds"] + (tick - self._ticked if self._ticked is not None else 0.0)
        self._ticked = tick
        self.state.update(changes, updated=time.time(), pid=os.getpid(), active_seconds=active)
        if force or tick - self._written >= HEARTBEAT_SECONDS:
            try:
                atomic_json(self.dir / "state.json", self.state)
                self._written = time.monotonic()
            except OSError as e:
                _warn(_say("state_not_written", e=e))

    def is_done(self) -> bool:
        return self.state["status"] == "done" and (self.dir / "result.json").is_file()

    def finish(self, result: dict) -> None:
        self._claim()
        atomic_json(self.dir / "result.json", result)
        self._beat(True, status="done")
        self._release()
        _notify(self.exp, self.unit, "done")

    def fail(self, error: str) -> None:
        try:
            self._claim()
        except (Busy, Refused):
            return  # the unit belongs to a live process, or cannot be written at all: nothing to record
        self._beat(True, status="failed", error=str(error))
        self._release()
        _notify(self.exp, self.unit, "failed")

    def __enter__(self) -> "Run":
        return self

    def __exit__(self, kind, error, tb) -> bool:
        # KeyboardInterrupt is not an Exception: the status stays "running" and reads as interrupted.
        if kind is not None and issubclass(kind, Exception) and not issubclass(kind, (Busy, Refused)):
            self.fail(f"{kind.__name__}: {error}")
        self._release()
        return False

    # ------------------------------------------------------------ checkpoints

    def checkpoint_dir(self, step: int) -> Path:
        return self.dir / "checkpoints" / f"step_{step:08d}"

    def _complete(self) -> list[tuple[int, Path]]:
        """Checkpoints that have DONE, newest first."""
        found = []
        for folder in (self.dir / "checkpoints").glob("step_*"):
            m = re.fullmatch(r"step_(\d+)", folder.name)
            if m and (folder / "DONE").is_file():
                found.append((int(m.group(1)), folder))
        return sorted(found, reverse=True)

    def resume(self) -> dict | None:
        self._claim()
        state, step = None, -1
        for step, folder in self._complete():
            try:
                state = {**json.loads((folder / "state.json").read_text(encoding="utf-8")), "step": step}
                break
            except (OSError, ValueError, TypeError):
                state, step = None, -1  # unreadable: fall back to the one before
        metrics = self.dir / "metrics.jsonl"
        if metrics.is_file() and metrics.stat().st_size:
            # A healthy run logs a step before it saves it, so the file reaches at least as far as the
            # checkpoint. When it stops short, rows are missing (savepoint.py restore puts back an older
            # metrics.jsonl but never touches checkpoints/). The checkpoint is good, so go on, but say so.
            logged = [row["step"] for row in self._rows() if _is_step(row.get("step"))]
            if state is not None and logged and max(logged) < step:
                gap, old = [max(logged), step], self.state.get("metrics_gap")
                if isinstance(old, list) and len(old) == 2 and all(_is_step(v) for v in old):
                    gap = [min(old[0], gap[0]), max(old[1], gap[1])]  # an earlier gap is still in the file
                self.state["metrics_gap"] = gap
                _warn(_say("metrics_gap", name=f"{self.exp}/{self.unit}", step=step, last=max(logged)))
            self._append({"_resumed": step})  # rows logged after this step by the earlier attempt no longer count
        self.state.pop("error", None)
        self._beat(True, status="running", step=max(step, 0),
                   resumed_at=self.state["resumed_at"] + ([step] if state else []))
        self._last_save, self._last_step = time.monotonic(), step
        return state

    def due(self, step: int) -> bool:
        if step == self._last_step:
            return False
        if self.every_steps and step % self.every_steps == 0:
            return True
        return time.monotonic() - self._last_save >= self.every_minutes * 60

    def save(self, step: int, state: dict | Callable[[], dict],
             write_files: Callable[[Path], None] | None = None) -> Path:
        """Write a checkpoint and return the folder of the newest complete one
        (the previous one if this save failed, for example because the disk is full).
        `state` may be a function without arguments that returns the dict."""
        self._claim()
        step = operator.index(step)  # numpy integers become int; 2.5 is refused
        if step < 0:
            raise ValueError(_say("negative_step", step=step))
        if callable(state):
            state = state()  # only now: collecting the state (the random state above all) is not free
        folder, final = self.dir / "checkpoints", self.checkpoint_dir(step)
        tmp, old = folder / f".tmp_{final.name}_{os.getpid()}", folder / f".old_{final.name}_{os.getpid()}"
        warning = None
        try:
            folder.mkdir(parents=True, exist_ok=True)
            try:
                free = shutil.disk_usage(folder).free
            except OSError:  # some network drives cannot tell; that is no reason not to save
                free = MIN_FREE_BYTES
            if free < MIN_FREE_BYTES:
                warning = _say("low_disk", mb=free / 2**20)
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir()
            atomic_json(tmp / "state.json", {**state, "step": step})
            if write_files:
                write_files(tmp)
                _sync_tree(tmp)  # before DONE: what DONE vouches for must be on the disk first
            atomic_write(tmp / "DONE", b"")  # last: without it the folder does not count
            _sync_dir(tmp)
            if final.exists():
                _retry(os.replace, final, old)
            _retry(os.replace, tmp, final)
            _sync_dir(folder)
        except OSError as e:
            shutil.rmtree(tmp, ignore_errors=True)
            self._put_back(old, final)
            warning = _say("save_failed", step=step, e=e)
            if os.name == "nt" and len(str(tmp)) > 200:
                warning += _say("save_long_path")
            _warn(f"{self.exp}/{self.unit} {warning}")
            self._beat(True, step=step, warning=warning)
            self._last_save = time.monotonic()  # try again after the usual interval, not at every step
            return self._complete()[0][1] if self._complete() else final
        except BaseException:  # a bug in the caller's state or write_files, or Ctrl+C: tidy up, then let it show
            shutil.rmtree(tmp, ignore_errors=True)
            self._put_back(old, final)
            raise
        if warning and warning != self.state.get("warning"):
            _warn(warning)
        self.state.pop("warning", None)
        self._beat(True, step=step, **({"warning": warning} if warning else {}))
        self._last_save, self._last_step = time.monotonic(), step
        # Only now, with the new checkpoint complete, remove the old and the half-written ones.
        # A checkpoint from a later step belongs to an attempt this run has replaced (it could not be
        # read, or the run was started afresh); left in place it would push out the good ones.
        complete = self._complete()
        current = [path for number, path in complete if number <= step]
        for extra in [path for number, path in complete if number > step] + current[self.keep:]:
            _drop(extra)
        for other in folder.iterdir():  # exactly the names this module makes; anything else is the user's
            if re.fullmatch(r"\.(tmp|old)_step_\d+_\d+", other.name) or (
                    re.fullmatch(r"step_\d{8,}", other.name) and not (other / "DONE").is_file()):
                _drop(other)
        return final

    @staticmethod
    def _put_back(old: Path, final: Path) -> None:
        try:
            if old.exists() and not final.exists():
                os.replace(old, final)
        except OSError:
            pass

    def maybe_save(self, step: int, state: dict | Callable[[], dict],
                   write_files: Callable[[Path], None] | None = None) -> bool:
        """Cheap enough to call at every step: saves when one is due, otherwise only refreshes the heartbeat.
        Pass `state` as a function (lambda: {...}) and it is called only when a checkpoint is written."""
        if self.due(step):
            return self.save(step, state, write_files) == self.checkpoint_dir(step) and self._last_step == step
        self._beat(step=step)
        return False

    # ------------------------------------------------------------ metrics

    def _append(self, row: dict) -> None:
        path = self.dir / "metrics.jsonl"
        self._claim()
        line = json.dumps(row, ensure_ascii=False, default=_plain).encode("utf-8") + b"\n"
        if self._metrics is None or self._metrics.closed:
            if not self._tail_checked:  # a crash can leave half a line; start ours on a new one
                self._tail_checked = True
                if path.is_file() and path.stat().st_size:
                    with open(path, "rb") as f:
                        f.seek(-1, os.SEEK_END)
                        line = (b"" if f.read(1) == b"\n" else b"\n") + line
            path.parent.mkdir(parents=True, exist_ok=True)
            self._metrics = open(path, "ab")
            _METRICS.add(self._metrics)
        self._metrics.write(line)
        self._metrics.flush()  # handed to the operating system at once: a killed process loses no finished row

    def log(self, **row) -> None:
        self._append(row)
        try:
            self._beat(step=operator.index(row["step"]))  # also numpy integers
        except (KeyError, TypeError):
            self._beat()

    def metrics(self, upto: int | None = None) -> list[dict]:
        """The rows logged so far. Rows an interrupted attempt logged after the checkpoint it was
        resumed from are left out, and so is a half-written line; `upto` drops rows with a larger step.
        Only a numeric "step" says when a row was logged: rows without one are all kept, also those
        of an interrupted attempt, so log with step=... whatever must not be counted twice."""
        rows: list[dict] = []
        for row in self._rows():
            if "_resumed" in row:
                if isinstance(row["_resumed"], (int, float)):
                    rows = [r for r in rows if not _has_step(r, row["_resumed"])]
            else:
                rows.append(row)
        return rows if upto is None else [r for r in rows if not _has_step(r, upto)]

    def _rows(self) -> list[dict]:
        """Every readable line of metrics.jsonl as it is in the file, the "_resumed" markers included."""
        try:
            # split on "\n" only: splitlines() would also cut inside a logged string that holds U+2028 and the like
            lines = (self.dir / "metrics.jsonl").read_bytes().decode("utf-8", errors="replace").split("\n")
        except OSError:
            return []
        rows = []
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
        return rows


def sweep(exp: str, grid: dict[str, list], seeds: list[int], **run_kwargs) -> Iterator[Run]:
    """One Run per (grid point x seed) that is not finished yet, always in the same order.
    Pass config={...} for settings shared by every unit; they are part of each unit's config.
    Pass device="local-gpu-0" (or any name) to record where the units run; it is not part of the config.
    Pass drop_flags={"--crash-at": 1} to keep test-only arguments out of the recorded command (see Run)."""
    shared = run_kwargs.pop("config", None) or {}
    for values in itertools.product(*grid.values()):
        for seed in seeds:
            point = {**dict(zip(grid, values)), "seed": seed}
            config = {**shared, **point}
            name = re.sub(r"[^\w.=+-]", "-", "_".join(f"{k}={_name_text(k, v)}" for k, v in point.items()))[:NAME_CHARS]
            run = Run(exp, f"{name}_{config_hash(config)[:8]}", config, **run_kwargs)
            if not run.is_done():
                yield run


# ---------------------------------------------------------------- other languages: ckpt.py run

def _logged_step(folder: Path) -> int | None:
    """The largest step logged in metrics.jsonl since the last "_resumed" marker (read from the end of the file)."""
    try:
        with open(folder / "metrics.jsonl", "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 65536))
            lines = f.read().split(b"\n")
    except OSError:
        return None
    best = None
    for line in reversed(lines):
        try:
            row = json.loads(line.decode("utf-8"))
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        if "_resumed" in row:
            break
        if _is_step(row.get("step")) and (best is None or row["step"] > best):
            best = int(row["step"])
    return best


def _progress(run: Run) -> int:
    """How far a unit run by another program has got: its newest complete checkpoint or its newest logged step."""
    complete = run._complete()
    steps = [run.state.get("step") if _is_step(run.state.get("step")) else 0,
             complete[0][0] if complete else 0, _logged_step(run.dir) or 0]
    return int(max(steps))


def _tidy(run: Run) -> None:
    """Keep the newest `keep` complete checkpoints; once the program has ended, also its half-written ones."""
    for _, path in run._complete()[run.keep:]:
        _drop(path)


def _tidy_after(run: Run) -> None:
    _tidy(run)
    folder = run.dir / "checkpoints"
    if folder.is_dir() and not _is_link(folder):
        for other in folder.iterdir():  # the program is gone: nothing is being written any more
            if re.fullmatch(r"\.(tmp|old)_step_\d+_\d+", other.name) or (
                    re.fullmatch(r"step_\d{8,}", other.name) and not (other / "DONE").is_file()):
                _drop(other)


def _program(command: list[str]) -> list[str]:
    """`command` with a relative program path (one with a folder in it, such as target/release/x.exe) made
    absolute from the project folder: Windows does not look up a relative path written with forward slashes."""
    first = command[0]
    if ("/" in first or os.sep in first) and not os.path.isabs(first):
        return [os.path.normpath(ROOT / first), *command[1:]]
    return command


def _job_for(child: subprocess.Popen):
    """Windows: put the program in a job object that ends it when this process ends, however this process ends
    (End task, taskkill /F). Without it the program lives on after its lock is gone, and a continue starts a
    second copy that writes the same checkpoints. Returns the job's handle (keep it open while the program
    runs, close it with _close_job), or None where that is not possible."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", ctypes.c_uint64 * 6),
                        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
        kernel32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
        kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        job = kernel32.CreateJobObjectW(None, None)  # not inheritable, so only this process holds it
        if not job:
            return None
        info = Extended()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if (kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))  # extended limits
                and kernel32.AssignProcessToJobObject(job, int(child._handle))):
            return job
        kernel32.CloseHandle(job)
    except Exception:
        pass
    return None


def _close_job(job) -> None:
    """Close the job: whatever the program left running ends with it."""
    if job is not None:
        try:
            import ctypes
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(job))
        except Exception:
            pass


def run_command(exp: str, unit: str, command: list[str], config: dict | None = None, total: int | None = None,
                every_minutes: float = 10, keep: int = 2, device: str = "", recorded: list[str] | None = None) -> int:
    """Run `command` (any program, any language) as the unit `exp`/`unit` and keep its state.json for it; see
    the module's documentation for what the program gets and writes. Returns the exit code to pass on: 0 when
    the unit is done (or was already). Raises Busy (another live process runs the unit) and Refused (a bad
    name, or results made with another config). `recorded`: the command line that continues the unit."""
    config = {} if config is None else config
    run = Run(exp, unit, config, total=total, every_minutes=every_minutes, keep=keep, device=device)
    if recorded:
        run.state.update(command=_quote(recorded), argv=list(recorded))
    name = f"{exp}/{unit}"
    if run.is_done():
        print(_say("cli_done", name=name))
        return 0
    run._claim()
    try:
        complete = run._complete()
        step, folder = complete[0] if complete else (0, None)
        metrics = run.dir / "metrics.jsonl"
        if folder is not None and metrics.is_file() and metrics.stat().st_size:
            run._append({"_resumed": step})  # rows logged after this step by the earlier attempt no longer count
        if run._metrics is not None:  # the program appends to the file itself: let go of it
            _close(run._metrics)
            run._metrics = None
        if folder is not None:
            print(_say("cli_resume", name=name, step=step))
        run.state.pop("error", None)
        run._beat(True, status="running", step=step, resumed_at=run.state["resumed_at"] + ([step] if folder else []))
        env = {**os.environ, "CKPT_ROOT": str(ROOT), "CKPT_EXP": exp, "CKPT_UNIT": unit, "CKPT_UNIT_DIR": str(run.dir),
               "CKPT_RESUME_DIR": str(folder) if folder is not None else "",
               "CKPT_RESUME_STEP": str(step) if folder is not None else "",
               "CKPT_EVERY_MINUTES": f"{every_minutes:g}", "CKPT_CONFIG": json.dumps(run.state["config"], ensure_ascii=False)}
        # Elsewhere the program gets a copy of the lock: the unit counts as running (and a second copy is refused)
        # for as long as the program lives, even if this process is killed first. Windows uses a job instead.
        lock = _LOCKS.get(os.path.normcase(os.path.abspath(run.dir)))
        keep = (lock.fileno(),) if lock is not None and os.name != "nt" else ()
        try:
            child = subprocess.Popen(_program(command), cwd=ROOT, env=env, pass_fds=keep)
        except OSError as e:
            why = _say("cli_not_started", e=e)
            if getattr(e, "winerror", None) == 4551:  # "An Application Control policy has blocked this file"
                why += " " + _say("cli_blocked")
            print(why, file=sys.stderr)
            run.fail(why)
            return 127
        job = _job_for(child)
        try:
            while True:
                try:
                    code = child.wait(timeout=HEARTBEAT_SECONDS)
                    break
                except subprocess.TimeoutExpired:
                    run._beat(True, step=_progress(run))
                    _tidy(run)
        except BaseException:  # Ctrl+C reaches the program too (same console); give it a moment to stop
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
            run._beat(True, step=_progress(run))  # status stays "running": without the lock it reads as interrupted
            raise
        finally:
            _close_job(job)
        step = _progress(run)
        _tidy_after(run)
        if code == 0 and (run.dir / "result.json").is_file():
            run._beat(True, status="done", step=step)
            run._release()
            _notify(exp, unit, "done")
            return 0
        run.state["step"] = step
        run.fail(_say("cli_no_result") if code == 0 else _say("cli_exit", code=code))
        return code or 1
    finally:
        run._release()


_CONFIG_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]*")
_CONFIG_TEXT = re.compile(r"[A-Za-z0-9_.+/:-]+")  # text that every shell passes on unchanged, without quotes


def _config_item(text: str) -> dict:
    """One --config: a JSON object, or key=value (the value as JSON when it reads as JSON, else as text)."""
    stripped = text.strip()
    if stripped.startswith("{") or "=" not in stripped:
        config = json.loads(stripped)
        if not isinstance(config, dict):
            raise ValueError(type(config).__name__)
        return config
    key, _, value = stripped.partition("=")
    if not _CONFIG_KEY.fullmatch(key):
        raise ValueError(f"not a key: {key!r}")
    try:
        return {key: json.loads(value)}
    except ValueError:
        return {key: value}


def _config_args(config: dict) -> list[str] | None:
    """`config` as --config key=value arguments that need no quotes in PowerShell, cmd or a Unix shell and read
    back as the same config. None when a value cannot be written so (a list, a dict, text with spaces...)."""
    out = []
    for key, value in config.items():
        if not isinstance(key, str) or not _CONFIG_KEY.fullmatch(key):
            return None
        if isinstance(value, str):
            try:
                json.loads(value)
                return None  # "3" or "true" as text would come back as a number or a truth value
            except ValueError:
                pass
            if not _CONFIG_TEXT.fullmatch(value):
                return None
            text = value
        elif value is None or isinstance(value, (bool, int, float)):
            text = json.dumps(value)
        else:
            return None
        if _config_item(f"{key}={text}") != {key: value}:
            return None
        out += ["--config", f"{key}={text}"]
    return out


def _recorded(args: list[str], config: dict | None = None) -> list[str]:
    """The line that runs ckpt.py again with `args`, from the project folder, as _argv() writes it. With `config`,
    its --config arguments are written as key=value where they can be, so the line also works in PowerShell 5.1."""
    plain = _config_args(config) if config is not None else None
    if plain is not None:
        split = args.index("--") if "--" in args else len(args)
        args = [*_without(args[:split], {"--config": 1}), *plain, *args[split:]]
    saved = sys.argv
    try:
        sys.argv = [str(Path(__file__).resolve()), *args]
        return _argv()
    finally:
        sys.argv = saved


def main(argv: list[str] | None = None) -> int:
    import argparse
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    argv = sys.argv[1:] if argv is None else list(argv)
    if not argv:
        print(USAGE_EN if lang() == "en" else USAGE)
        return 0
    ap = argparse.ArgumentParser(prog="ckpt.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run a program in any language as one resumable unit",
                       usage="ckpt.py run [options] exp unit -- command [args ...]",
                       description=__doc__.partition("-------------------------------------------------------------------------------------\n")[2],
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    r.add_argument("exp", help="the experiment's name (a folder under experiments/results/)")
    r.add_argument("unit", help="the unit's name, e.g. lr=0.1_seed=0")
    r.add_argument("--total", type=int, default=None, help="the last step, for the progress shown")
    r.add_argument("--every-minutes", type=float, default=10, help="how often the program should save (default 10)")
    r.add_argument("--keep", type=int, default=2, help="complete checkpoints to keep (default 2)")
    r.add_argument("--config", action="append", default=[], metavar="KEY=VALUE|JSON",
                   help="one of the unit's settings as key=value (give it once per setting), or all of them as a JSON "
                        "object; part of the unit's identity")
    r.add_argument("--device", default="", help="where it runs, e.g. local-cpu (recorded only)")
    # everything after the first -- is the program's own: split it off before argparse sees it
    split = argv.index("--") if "--" in argv else len(argv)
    args, command = ap.parse_args(argv[:split]), argv[split + 1:]
    if not command:
        print(_say("cli_no_command"), file=sys.stderr)
        return 2
    config: dict = {}
    try:
        for item in args.config:
            config.update(_config_item(item))
    except ValueError as e:
        print(_say("cli_bad_config", e=e), file=sys.stderr)
        return 2
    try:
        return run_command(args.exp, args.unit, command, config, total=args.total, every_minutes=args.every_minutes,
                           keep=args.keep, device=args.device, recorded=_recorded(argv, config))
    except Busy as e:
        print(e, file=sys.stderr)
        return 3
    except Refused as e:
        print(e, file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())

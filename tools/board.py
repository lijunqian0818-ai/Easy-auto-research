#!/usr/bin/env python3
"""The board: one plain, linear picture of where the research stands.

Someone new to research wants four answers: where are we, what is the line of thinking,
should we keep going, and what do we have to show for the compute and tokens spent. The lead
writes those answers here, in the user's language and in plain words, every time something
changes. They live in BOARD.json at the project root. The dashboard shows that file and never
changes it. Do NOT edit BOARD.json by hand: these commands check what you give them, keep a
history, and lose no change when two agents write at the same moment.

    python tools/board.py show                                   # the whole board
    python tools/board.py headline "One sentence: where the project stands right now."
    python tools/board.py story "step 1" "step 2" "step 3" --now 2      # 3 to 7 steps from idea to result (replaces the old ones)
    python tools/board.py story --now 3                          # same steps, move the "we are here" mark (--done: all finished)
    python tools/board.py verdict go|careful|stop --why "…" --feasibility high|medium|low --feasibility-why "…" [--stage N]
    python tools/board.py approach <id> "title" --idea "…" [--status trying|works|paused] [--result "…"] [--evidence path …]
    python tools/board.py drop <approach id> --why "…"
    python tools/board.py output <id> --stage N "title" --summary "…" [--file path …] [--approach id]
    python tools/board.py withdraw <output id> --why "…"
    python tools/board.py replace <output id> --by <new id> --why "…"
    python tools/board.py risk <id> "text" --level high|medium|low [--plan "…"]
    python tools/board.py risk-done <id>
    python tools/board.py next "…" [--needs-you "…"]
    python tools/board.py apply changes.json                     # several changes at once: all of them or none
    python tools/board.py check                                  # what on the board is out of date

Every command prints the part it changed; add --json to get it as JSON. (Where there is no
"python" command, as on many macOS / Linux systems, write "python3".)

What the words mean
  headline   where the project stands right now, in one sentence.
  story      the line of thinking from the idea to the result. --now N marks step N as "we are
             here": earlier steps are done, later ones are still to do. --approach N=ID ties
             step N to an approach, so that dropping the approach marks the step as dropped.
  verdict    the advice to the user: go (keep going), careful (keep going, but there is a real
             risk), stop (not recommended), and how feasible the plan is. Say why in one or
             two plain sentences. Write it again at every gate.
  approach   one thing we try. status: trying, works, paused. To give one up, use "drop".
  drop       the approach did not work out. --why is required. Every result that came from it
             is marked withdrawn, and its story steps are marked dropped. Nothing is erased:
             the dashboard keeps them under "paths that did not work", because results that
             went against us must stay on record.
  output     a result we have: what it says in plain words, and the files that hold it. Give
             the same id again to update it. --approach says which approach it came from.
  withdraw   a result no longer stands.     replace: a newer output takes its place.
  risk       something that can go wrong, how bad, and what we do about it. risk-done removes
             it from the list once it is dealt with (the history remembers it).
  next       what happens next, and what the user has to decide or provide (--needs-you).

Rules
  - An id is short: lower-case letters, digits and hyphens, e.g. penalty-method.
  - Giving an id that exists updates that entry; you only pass what changes.
  - Texts are short on purpose (a headline has 200 characters, a summary 400). The board is
    not the place for a paper: put the detail in a file and name the file.
  - A file path is written from the project folder (experiments/RESULTS.md) and must exist.
    --allow-missing accepts a file that will only be made later.
  - If anything in a command is wrong, nothing is written and the answer names every problem.
  - Exit code: 0 = done; 1 = something was wrong, or "check" found something; 2 = wrong usage.

A complete example, from the first idea to a dropped approach
    python tools/board.py headline "We test whether a penalty term makes training stable."
    python tools/board.py approach penalty "Quadratic penalty" --idea "Add a squared penalty for breaking the constraint."
    python tools/board.py story "Read what exists" "Write the method down" "Prove it converges" "Try it on real data" "Write the paper" --now 2 --approach 3=penalty
    python tools/board.py output rate-bound --stage 2 "Convergence bound" --summary "The error halves every 10 steps if the step size is small." --file theory/theorems.md --allow-missing --approach penalty
    python tools/board.py risk tuning "The penalty weight may need tuning for every dataset." --level medium --plan "Try three weights in the first experiment."
    python tools/board.py verdict careful --why "The proof holds, but only for small step sizes." --feasibility medium --feasibility-why "One 8 GB GPU is enough for the small datasets, not for the large one." --stage 2
    python tools/board.py next "Run the first experiment." --needs-you "Approve the download list."
    python tools/board.py drop penalty --why "It diverged on 3 of 5 datasets (experiments/RESULTS.md)."
    python tools/board.py check

The same through "apply": a JSON file with any of these keys, checked as a whole.
    {"headline": "…",
     "storyline": ["step 1", {"text": "step 2", "approach": "penalty"}, "step 3"], "now": 2,
     "verdict": {"advice": "careful", "why": "…", "feasibility": "medium", "feasibility_why": "…", "as_of_stage": 2},
     "approaches": [{"id": "penalty", "title": "…", "idea": "…", "status": "trying", "result": "", "evidence": ["theory/proofs.md"]}],
     "outputs": [{"id": "rate-bound", "stage": 2, "title": "…", "summary": "…", "files": ["theory/theorems.md"], "approach": "penalty"}],
     "risks": [{"id": "tuning", "text": "…", "level": "medium", "plan": "…"}], "risks_done": ["an-old-risk"],
     "next": {"text": "…", "needs_you": ""}}
  To drop: {"approaches": [{"id": "penalty", "status": "dropped", "why_dropped": "…"}]}
  To withdraw or replace: {"outputs": [{"id": "a", "status": "replaced", "replaced_by": "b", "why": "…"}]}
  "now" may be a step number, 0 (nothing started) or "done". "apply -" reads the JSON from standard input.
"""
from __future__ import annotations

import argparse
import contextlib
import errno
import json
import math
import os
import re
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Iterator

import team_config

ROOT = Path(__file__).resolve().parent.parent
NAME = "BOARD.json"
LOCK = ".dashboard/board.lock"  # in the dashboard's own folder: never committed, never in a save point
LOCK_WAIT_S = 15  # a write takes milliseconds; waiting longer than this means something is stuck
STALE_S = 86400  # our own temp files older than this were left behind by a write that was killed
MAX_BYTES = 4_000_000  # a real board is a few kilobytes; a bigger file is not read into memory but treated as damaged
LATEST = 253402300799.0  # 9999-12-31: a time beyond this in the file is nonsense and is not taken in
PY = "python" if os.name == "nt" or shutil.which("python") else "python3"  # the command to print in hints

ADVICE = ("go", "careful", "stop", "unknown")
FEASIBILITY = ("high", "medium", "low", "unknown")
LEVELS = ("high", "medium", "low")
STEP_STATES = ("done", "now", "todo", "dropped")
APPROACH_STATES = ("trying", "works", "dropped", "paused")
OUTPUT_STATES = ("current", "replaced", "withdrawn")
SECTIONS = ("headline", "storyline", "verdict", "risks", "approaches", "outputs", "next", "history", "updated")
PATCH_KEYS = ("headline", "storyline", "now", "verdict", "risks", "risks_done", "approaches", "outputs", "next")
VERDICT_KEYS = ("advice", "why", "feasibility", "feasibility_why", "as_of_stage")
RISK_KEYS = ("id", "text", "level", "plan")
APPROACH_KEYS = ("id", "title", "idea", "status", "result", "why_dropped", "evidence")
OUTPUT_KEYS = ("id", "stage", "title", "summary", "files", "approach", "status", "why", "replaced_by")

# The longest each text may be, in characters. Short on purpose: the board is read at a glance.
CAP = {"headline": 200, "step": 120, "why": 400, "feasibility_why": 400, "title": 80, "idea": 300, "result": 400,
       "why_dropped": 400, "summary": 400, "risk": 200, "plan": 300, "next": 300, "needs_you": 300, "note": 200, "path": 200}
STEPS = (3, 7)  # a line of thinking with fewer steps says nothing, with more nobody reads it
MOST = {"risks": 12, "approaches": 20, "outputs": 60, "paths": 8, "history": 300}
_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,39}\Z")  # \Z, not $: "$" also accepts a line break at the end
# Characters that must not reach a terminal or the file: control characters (an escape can clear or
# retitle the screen), text-direction overrides (they make a line read differently from what it holds)
# and lone surrogates (left over from broken text; they cannot be written as UTF-8 at all).
_CONTROL = re.compile("[\x00-\x08\x0e-\x1f\x7f-\x84\x86-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_SURROGATE = re.compile("[\ud800-\udfff]")

TEXT = {
    "zh": {
        "note": "由 tools/board.py 写入，请不要手动修改；用法见 python tools/board.py --help",
        "sep": "；", "colon": "：", "error": "错误：", "none": "（还没写）", "empty": "（暂无）",
        "l_headline": "现在到哪了", "l_advice": "建议", "l_feas": "可行性", "l_asof": "写于阶段 {n}，{when}",
        "l_story": "思路主线", "l_appr": "做法", "l_out": "成果", "l_risks": "风险", "l_next": "下一步",
        "l_needs": "需要你", "l_dead": "没走通的路（保留记录）", "l_result": "结果", "l_why": "原因",
        "l_evidence": "依据", "l_files": "文件", "l_plan": "对策", "l_stage": "阶段 {n}", "l_from": "来自做法 {id}",
        "l_by": "由 {id} 取代",
        "v_go": "建议继续", "v_careful": "可以继续，但要小心", "v_stop": "不建议继续", "v_unknown": "还没有判断",
        "f_high": "高", "f_medium": "中", "f_low": "低", "f_unknown": "还没评估",
        "s_done": "已完成", "s_now": "正在做", "s_todo": "还没做", "s_dropped": "已放弃",
        "a_trying": "在试", "a_works": "走通了", "a_dropped": "已放弃", "a_paused": "暂停",
        "o_current": "有效", "o_replaced": "已被取代", "o_withdrawn": "已撤回",
        "k_risks": "风险", "k_approaches": "做法", "k_outputs": "成果",
        "e_patch": "要应用的修改应该是一个 JSON 对象，例如 {\"headline\": \"……\"}",
        "e_nothing": "没有给出任何修改",
        "e_keys": "{name} 里有不认识的键：{keys}（可以用的是：{allowed}）",
        "e_type": "{name} 应该是{want}",
        "e_empty": "{name} 不能为空",
        "e_long": "{name} 太长了：{n} 个字符，最多 {cap} 个。成果板只放一两句话，细节请写进文件再列出文件路径",
        "e_choice": "{name} 只能是 {choices}，不能是 {value}",
        "e_id": "{name} 应该是简短的编号：小写字母、数字和连字符，最多 40 个字符（如 penalty-method），不能是 {value}",
        "e_steps": "思路主线要写 {lo} 到 {hi} 步，现在是 {n} 步",
        "e_many": "{name} 最多 {cap} 条，放不下了；先清理不再需要的",
        "e_why_dropped": "放弃做法 {id} 必须说明原因（why_dropped / --why）",
        "e_why_output": "撤回或取代成果 {id} 必须说明原因（why / --why）",
        "e_why_verdict": "给出建议时必须说明原因（why / --why）",
        "e_why_feas": "给出可行性时必须说明原因（feasibility_why / --feasibility-why）",
        "e_no_such": "没有编号为 {id} 的{kind}",
        "e_replaced_by": "成果 {id} 被取代时，要用 replaced_by / --by 指出取代它的另一条成果",
        "e_abs": "文件路径要从项目文件夹写起（如 experiments/RESULTS.md），不能是 {path}",
        "e_outside": "文件路径必须在项目文件夹里面：{path}",
        "e_badpath": "文件路径里有不能用的字符（控制字符、换行等）：{path}",
        "e_missing": "找不到文件 {path}（文件稍后才会生成的话，加 --allow-missing）",
        "e_now": "--now 要在 0 到 {n} 之间（思路主线现在有 {n} 步），不能是 {value}",
        "e_now_dropped": "第 {n} 步已经放弃了，不能标成“正在做”",
        "e_no_story": "请给出思路主线的各个步骤，或者用 --now N / --done 移动进度",
        "e_tag": "--approach 要写成 步骤号=做法编号（如 3=penalty-method），并且要和步骤一起给出：{value}",
        "e_stage": "{name} 应该是 0 到 6 之间的阶段号，不能是 {value}",
        "e_busy": "另一个程序正在更新成果板，请稍后再运行一次",
        "e_unreadable": "现在读不了 {name}（可能正被别的程序打开），什么都没有改；请稍后再运行一次",
        "e_file": "读不了 {path}：{why}",
        "e_deep": "里面的括号嵌套得太深，不像是成果板的修改",
        "h_cascade": "所属做法“{title}”已放弃：{why}",
        "h_kept": "原来的 {name} 里有读不了的内容，已另存为 {bad}",
        "c_unreadable": "现在读不了 {name}（可能正被别的程序打开），这次没法检查；请稍后再运行一次",
        "c_damaged": "{name} 已损坏，读不了。下次更新成果板时会把它另存为 {name}.bad，再从空白成果板开始",
        "c_ignored": "{name} 里有 {n} 处内容格式不对或这个工具不认识，成果板上没有显示（下次更新成果板前会先另存一份 {name}.bad）：{what}",
        "c_gone": "{kind} {id} 列出的文件找不到了：{paths}",
        "c_verdict": "项目已经到了阶段 {g} 的关卡，但“建议”还是阶段 {a} 时写的。请更新：{py} tools/board.py verdict …",
        "c_no_verdict": "项目已经到了阶段 {g} 的关卡，但还没有写“建议”。请写：{py} tools/board.py verdict …",
        "c_current": "成果 {id} 来自已放弃的做法 {approach}，却仍标为有效。请撤回它，或者说明它为什么仍然成立",
        "c_headline": "项目已经开始，但还没有写“现在到哪了”这一句。请写：{py} tools/board.py headline \"……\"",
        "c_old_headline": "项目已经到了阶段 {g} 的关卡，但“现在到哪了”这一句还是阶段 {g} 开始之前写的。请更新：{py} tools/board.py headline \"……\"",
        "c_old_story": "项目已经到了阶段 {g} 的关卡，但思路主线上“正在做”的一步还是阶段 {g} 开始之前标的。请更新：{py} tools/board.py story --now N（或 --done）",
        "c_ok": "成果板没有需要处理的地方。",
        "w_list": "列表", "w_text": "一段文字", "w_object": "一个对象",
    },
    "en": {
        "note": "Written by tools/board.py. Please do not edit by hand; see python tools/board.py --help",
        "sep": "; ", "colon": ": ", "error": "Error: ", "none": "(not written yet)", "empty": "(none)",
        "l_headline": "Where we stand", "l_advice": "Advice", "l_feas": "Feasibility", "l_asof": "written at stage {n}, {when}",
        "l_story": "Line of thinking", "l_appr": "Approaches", "l_out": "Results", "l_risks": "Risks", "l_next": "Next",
        "l_needs": "Needs you", "l_dead": "Paths that did not work (kept on record)", "l_result": "result", "l_why": "why",
        "l_evidence": "evidence", "l_files": "files", "l_plan": "plan", "l_stage": "stage {n}", "l_from": "from approach {id}",
        "l_by": "replaced by {id}",
        "v_go": "keep going", "v_careful": "keep going, with care", "v_stop": "not recommended to continue", "v_unknown": "not judged yet",
        "f_high": "high", "f_medium": "medium", "f_low": "low", "f_unknown": "not assessed yet",
        "s_done": "done", "s_now": "now", "s_todo": "to do", "s_dropped": "dropped",
        "a_trying": "trying", "a_works": "works", "a_dropped": "dropped", "a_paused": "paused",
        "o_current": "current", "o_replaced": "replaced", "o_withdrawn": "withdrawn",
        "k_risks": "risk", "k_approaches": "approach", "k_outputs": "output",
        "e_patch": "The changes must be a JSON object, for example {\"headline\": \"...\"}",
        "e_nothing": "No change was given",
        "e_keys": "{name} has unknown keys: {keys} (allowed: {allowed})",
        "e_type": "{name} must be {want}",
        "e_empty": "{name} must not be empty",
        "e_long": "{name} is too long: {n} characters, at most {cap}. The board holds a sentence or two; put the detail in a file and list the file",
        "e_choice": "{name} must be one of {choices}, not {value}",
        "e_id": "{name} must be a short id: lower-case letters, digits and hyphens, at most 40 characters (like penalty-method), not {value}",
        "e_steps": "The line of thinking needs {lo} to {hi} steps; {n} were given",
        "e_many": "{name} holds at most {cap} entries and is full; clear out what is no longer needed first",
        "e_why_dropped": "Dropping approach {id} needs a reason (why_dropped / --why)",
        "e_why_output": "Withdrawing or replacing output {id} needs a reason (why / --why)",
        "e_why_verdict": "The advice needs a reason (why / --why)",
        "e_why_feas": "The feasibility needs a reason (feasibility_why / --feasibility-why)",
        "e_no_such": "There is no {kind} with the id {id}",
        "e_replaced_by": "A replaced output must name the other output that takes its place (replaced_by / --by): {id}",
        "e_abs": "A file path is written from the project folder (like experiments/RESULTS.md), not {path}",
        "e_outside": "A file path must be inside the project folder: {path}",
        "e_badpath": "A file path holds characters that cannot be used (control characters, line breaks and the like): {path}",
        "e_missing": "File not found: {path} (add --allow-missing if it will only be made later)",
        "e_now": "--now must be between 0 and {n} (the line of thinking has {n} steps), not {value}",
        "e_now_dropped": "Step {n} was dropped, so it cannot be the current step",
        "e_no_story": "Give the steps of the line of thinking, or move the mark with --now N / --done",
        "e_tag": "--approach is written step=approach-id (like 3=penalty-method) and goes together with the steps: {value}",
        "e_stage": "{name} must be a stage number from 0 to 6, not {value}",
        "e_busy": "Another program is updating the board right now; please run this again in a moment",
        "e_unreadable": "{name} cannot be read right now (another program may have it open). Nothing was changed; please run this again in a moment",
        "e_file": "Cannot read {path}: {why}",
        "e_deep": "its brackets are nested far too deep to be changes to the board",
        "h_cascade": "its approach \"{title}\" was dropped: {why}",
        "h_kept": "the old {name} had content that could not be read; it was kept as {bad}",
        "c_unreadable": "{name} cannot be read right now (another program may have it open), so nothing was checked; please run this again in a moment",
        "c_damaged": "{name} is damaged and cannot be read. The next update will keep it as {name}.bad and start from an empty board",
        "c_ignored": "{name} has {n} part(s) that are badly formed or unknown to this tool and are not shown (the next update keeps a copy as {name}.bad first): {what}",
        "c_gone": "The {kind} {id} lists files that are no longer there: {paths}",
        "c_verdict": "The project has reached the gate of stage {g}, but the advice was written at stage {a}. Update it: {py} tools/board.py verdict ...",
        "c_no_verdict": "The project has reached the gate of stage {g}, but no advice has been written. Write it: {py} tools/board.py verdict ...",
        "c_current": "Output {id} came from the dropped approach {approach} but is still marked current. Withdraw it, or say why it still stands",
        "c_headline": "The project has started, but the one-sentence \"where we stand\" is empty. Write it: {py} tools/board.py headline \"...\"",
        "c_old_headline": "The project has reached the gate of stage {g}, but the one-sentence \"where we stand\" was written before stage {g} began. Update it: {py} tools/board.py headline \"...\"",
        "c_old_story": "The project has reached the gate of stage {g}, but the current step of the line of thinking was set before stage {g} began. Update it: {py} tools/board.py story --now N (or --done)",
        "c_ok": "Nothing on the board needs attention.",
        "w_list": "a list", "w_text": "a text", "w_object": "an object",
    },
}


class BoardError(ValueError):
    """What was asked cannot be done; the message is one plain sentence for the user. Nothing was written."""


def lang() -> str:
    try:
        return "en" if team_config.load().get("language") == "en" else "zh"
    except Exception:  # noqa: BLE001 - a team.json that breaks its reader (e.g. nested without end) must not break the board
        return "zh"


# ---------------------------------------------------------------- the shape of the board

def empty() -> dict:
    return {
        "version": 1, "headline": "", "storyline": [],
        "verdict": {"advice": "unknown", "why": "", "feasibility": "unknown", "feasibility_why": "", "as_of_stage": 0, "updated": 0.0},
        "risks": [], "approaches": [], "outputs": [], "next": {"text": "", "needs_you": ""}, "history": [], "updated": 0.0,
    }


def _plain(value: str) -> str:
    """The text without characters that could fool a terminal or break the file (see _CONTROL)."""
    return _CONTROL.sub("", _SURROGATE.sub("\ufffd", value))


def _s(value: object) -> str:
    """One line of plain text: line breaks and runs of spaces become single spaces."""
    return " ".join(_plain(value).split()) if isinstance(value, str) else ""


def _show(value: object, most: int = 60) -> str:
    """A value someone gave, for an error message: quoted, plain and short, whatever it was."""
    try:
        text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else json.dumps(value[:most + 1], ensure_ascii=False)
    except (TypeError, ValueError, RecursionError):
        text = type(value).__name__
    text = _plain(text)
    return text if len(text) <= most else text[:most] + "…"


def _f(value: object) -> float:
    """A time as stored: seconds since 1970; 0 means "not yet"."""
    try:
        ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and 0 <= value <= LATEST
        return float(value) if ok else 0.0
    except OverflowError:  # a whole number too large to be a time
        return 0.0


def _n(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 6 else 0


def _i(value: object) -> str:
    return value if isinstance(value, str) and _ID.match(value) else ""  # match + \Z: the whole text


def _pick(value: object, choices: tuple[str, ...], default: str) -> str:
    return value if isinstance(value, str) and value in choices else default


def _rel(value: object) -> str:
    """A file path as the board keeps it: written from the project folder with forward slashes. "" for
    anything else: a path that leads outside (.., a drive, a network share such as //server/x, which
    Windows would quietly connect to when the path is only looked at) or holds characters no file has."""
    if not isinstance(value, str):
        return ""
    rel = value.strip().replace("\\", "/")
    if (not rel or len(rel) > CAP["path"] or rel != _plain(rel) or any(ch in rel for ch in "\t\n\r\x0b\x0c")
            or rel.startswith(("/", "~")) or re.match(r"[A-Za-z]:", rel) or ".." in rel.split("/")):
        return ""
    return rel


def _p(value: object) -> list[str]:
    return [rel for rel in map(_rel, value) if rel] if isinstance(value, list) else []


def _risk(e: dict) -> dict:
    return {"id": e["id"], "text": _s(e.get("text")), "level": _pick(e.get("level"), LEVELS, "medium"), "plan": _s(e.get("plan"))}


def _approach(e: dict) -> dict:
    return {"id": e["id"], "title": _s(e.get("title")), "idea": _s(e.get("idea")),
            "status": _pick(e.get("status"), APPROACH_STATES, "trying"), "result": _s(e.get("result")),
            "why_dropped": _s(e.get("why_dropped")), "evidence": _p(e.get("evidence")),
            "started": _f(e.get("started")), "ended": _f(e.get("ended"))}


def _output(e: dict) -> dict:
    return {"id": e["id"], "stage": _n(e.get("stage")), "title": _s(e.get("title")), "summary": _s(e.get("summary")),
            "files": _p(e.get("files")), "approach": _i(e.get("approach")),
            "status": _pick(e.get("status"), OUTPUT_STATES, "current"), "why": _s(e.get("why")),
            "replaced_by": _i(e.get("replaced_by")), "added": _f(e.get("added")), "updated": _f(e.get("updated"))}


_ENTRY = {"risks": _risk, "approaches": _approach, "outputs": _output}

# What each part of the file may hold, so that clean() can name what it cannot keep: a key it does not
# know (from a newer version of this tool, or added by hand) or a value it would have to change.
_FIELDS: dict[str, dict[str, object]] = {
    "storyline": {"text": "text", "state": STEP_STATES, "approach": "id"},
    "verdict": {"advice": ADVICE, "why": "text", "feasibility": FEASIBILITY, "feasibility_why": "text", "as_of_stage": "stage",
                "updated": "time"},
    "risks": {"id": "id", "text": "text", "level": LEVELS, "plan": "text"},
    "approaches": {"id": "id", "title": "text", "idea": "text", "status": APPROACH_STATES, "result": "text", "why_dropped": "text",
                   "evidence": "paths", "started": "time", "ended": "time"},
    "outputs": {"id": "id", "stage": "stage", "title": "text", "summary": "text", "files": "paths", "approach": "id",
                "status": OUTPUT_STATES, "why": "text", "replaced_by": "id", "added": "time", "updated": "time"},
    "next": {"text": "text", "needs_you": "text"},
    "history": {"ts": "time", "what": "text", "text": "text"},
    "top": {"headline": "text", "updated": "time"},  # the two plain values at the top of the file
}
_TOP = ("_note", "version", *SECTIONS)


def _lost(entry: dict, part: str, where: str) -> list[str]:
    """The names of what clean() cannot keep from one entry of the file."""
    fields, out = _FIELDS[part], []
    for key, value in entry.items():
        kind = fields.get(key)
        if kind is None:
            out.append(f"{where}.{_plain(str(key))[:30]}")
            continue
        if value is None or (isinstance(value, str) and not value):
            continue
        if kind == "text":
            ok = isinstance(value, str)
        elif kind == "id":
            ok = bool(_i(value))
        elif kind == "stage":
            ok = not isinstance(value, bool) and _n(value) == value
        elif kind == "time":
            ok = not isinstance(value, bool) and _f(value) == value
        elif kind == "paths":
            ok = isinstance(value, list) and len(_p(value)) == len(value)
        else:
            ok = isinstance(value, str) and value in kind  # type: ignore[operator]
        if not ok:
            out.append(f"{where}.{key}")
    return out


def clean(data: object) -> tuple[dict, list[str]]:
    """A well-formed board made from whatever the file held, and the names of the parts that had to be left out.
    Lenient on purpose: the dashboard must be able to show a board that somebody edited by hand."""
    out, left = empty(), []
    if not isinstance(data, dict):
        return out, ["board"]
    left += [_plain(str(key))[:30] for key in data if key not in _TOP]
    if data.get("version", 1) != 1:  # written by a newer version of this tool: it may mean things this one does not know
        left.append("version")

    def items(key: str) -> list:
        value = data.get(key, [])
        if not isinstance(value, list):
            left.append(key)
            return []
        return value

    out["headline"], out["updated"] = _s(data.get("headline")), _f(data.get("updated"))
    left += [name.lstrip(".") for name in _lost({k: data[k] for k in ("headline", "updated") if k in data}, "top", "")]
    for n, step in enumerate(items("storyline"), 1):
        if isinstance(step, dict) and _s(step.get("text")):
            left += _lost(step, "storyline", f"storyline[{n}]")
            out["storyline"].append({"text": _s(step["text"]), "state": _pick(step.get("state"), STEP_STATES, "todo"),
                                     "approach": _i(step.get("approach"))})
        else:
            left.append(f"storyline[{n}]")
    v = data.get("verdict", {})
    if isinstance(v, dict):
        left += _lost(v, "verdict", "verdict")
        out["verdict"] = {"advice": _pick(v.get("advice"), ADVICE, "unknown"), "why": _s(v.get("why")),
                          "feasibility": _pick(v.get("feasibility"), FEASIBILITY, "unknown"),
                          "feasibility_why": _s(v.get("feasibility_why")), "as_of_stage": _n(v.get("as_of_stage")),
                          "updated": _f(v.get("updated"))}
    else:
        left.append("verdict")
    for kind, shape in _ENTRY.items():
        seen: set[str] = set()
        for n, e in enumerate(items(kind), 1):
            if isinstance(e, dict) and _i(e.get("id")) and e["id"] not in seen:
                seen.add(e["id"])
                left += _lost(e, kind, f"{kind}[{n}]")
                out[kind].append(shape(e))
            else:
                left.append(f"{kind}[{n}]")
    nxt = data.get("next", {})
    if isinstance(nxt, dict):
        left += _lost(nxt, "next", "next")
        out["next"] = {"text": _s(nxt.get("text")), "needs_you": _s(nxt.get("needs_you"))}
    else:
        left.append("next")
    for n, h in enumerate(items("history"), 1):
        if isinstance(h, dict) and _s(h.get("what")):
            left += _lost(h, "history", f"history[{n}]")
            out["history"].append({"ts": _f(h.get("ts")), "what": _s(h["what"]), "text": _s(h.get("text"))})
        else:
            left.append(f"history[{n}]")
    out["history"] = out["history"][-MOST["history"]:]
    return out, left


# ---------------------------------------------------------------- reading, locking, writing

def _read() -> tuple[object, str]:
    """(what the file holds, state). state: "ok", "missing", "damaged" (not JSON at all, or far too
    big to be a board), or "locked" (it is there but could not be opened, so nobody may conclude
    that it is empty)."""
    path = ROOT / NAME
    for attempt in range(6):
        try:
            with open(path, "rb") as f:
                raw = f.read(MAX_BYTES + 1)  # never more than this into memory, whatever lies there
            if len(raw) > MAX_BYTES:
                return None, "damaged"
            return json.loads(raw.decode("utf-8-sig")), "ok"
        except FileNotFoundError:
            return None, "missing"
        except (ValueError, RecursionError):  # bad JSON, bytes that are not UTF-8, or brackets nested without end
            return None, "damaged"
        except OSError:  # on Windows: a writer is just moving the new file into place
            time.sleep(0.05 * (attempt + 1))
    return None, "locked"


def _open(data: object, state: str) -> tuple[dict, list[str], bool]:
    """(the board, the parts left out, whether the file as a whole is damaged)."""
    damaged = state == "damaged" or (state == "ok" and not isinstance(data, dict))
    board, left = clean(data) if state == "ok" and not damaged else (empty(), [])
    return board, left, damaged


def load() -> dict:
    """The board, always in its full shape, also when BOARD.json is missing or damaged. Reading
    changes nothing on disk. Two extra keys: "damaged" is True when the file is there but is not a
    board at all (the next write keeps that file as BOARD.json.bad before it starts a new one);
    "unreadable" is True when the file is there but could not be opened just now (another program
    holds it): the empty board returned then is NOT what the file holds, so show a notice instead."""
    data, state = _read()
    board, _, damaged = _open(data, state)
    board["damaged"], board["unreadable"] = damaged, state == "locked"
    return board


_THREADS = threading.Lock()  # threads of one process take turns here, processes on the lock file


def _try_lock(handle, unlock: bool = False) -> None:
    """One attempt that does not wait. OSError: somebody else holds it. ImportError: no file locks here."""
    if os.name == "nt":
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK if unlock else msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN if unlock else fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextlib.contextmanager
def _locked() -> Iterator[None]:
    """Hold the board for one read-change-write. The lock is an operating-system lock on a small
    file, so it is given back by itself when a process dies: there are no stale locks to clear."""
    with _THREADS:
        handle, held = None, False
        try:
            lock = ROOT / LOCK
            lock.parent.mkdir(parents=True, exist_ok=True)
            handle = open(lock, "a+b")
        except OSError:
            handle = None  # a folder we cannot write to: the write that follows says what is wrong
        deadline = time.monotonic() + LOCK_WAIT_S
        while handle is not None and not held:
            try:
                _try_lock(handle)
                held = True
            except ImportError:
                break  # a platform without file locks: work without one
            except OSError as e:
                if e.errno not in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK, errno.EDEADLK):
                    break  # this file system cannot lock: work without one
                if time.monotonic() > deadline:
                    handle.close()
                    raise BoardError(TEXT[lang()]["e_busy"]) from None
                time.sleep(0.02)
        try:
            yield
        finally:
            if handle is not None:
                try:
                    if held:
                        _try_lock(handle, unlock=True)
                    handle.close()
                except (OSError, ImportError):
                    pass


def _keep_aside() -> str:
    """Copy the present BOARD.json to BOARD.json.bad (or .bad.2, .bad.3 … so that an earlier copy stays)."""
    source, n = ROOT / NAME, 0
    while True:
        n += 1
        target = ROOT / (f"{NAME}.bad" if n == 1 else f"{NAME}.bad.{n}")
        if os.path.lexists(target):  # lexists: a link planted at that name is taken, not followed
            continue
        try:
            # "x": create, never open what is there; so a link that appeared meanwhile is not written through
            with open(source, "rb") as src, open(target, "xb") as dst:
                shutil.copyfileobj(src, dst)
        except FileExistsError:
            continue
        return target.name


def _write(board: dict) -> None:
    """Through a temp file in the same folder, so a crash never leaves half a board."""
    target = ROOT / NAME
    data = {"_note": TEXT[lang()]["note"], "version": 1, **{key: board[key] for key in SECTIONS}}
    for old in ROOT.glob(f".{NAME}.*.tmp"):  # left behind by a writer that was killed long ago
        try:
            if time.time() - old.stat().st_mtime > STALE_S:
                old.unlink()
        except OSError:
            pass  # tidying up is never worth failing a write for
    # mkstemp: a name nobody can guess and a file that did not exist before, so nothing planted there is written through
    fd, name = tempfile.mkstemp(dir=ROOT, prefix=f".{NAME}.", suffix=".tmp")
    tmp = Path(name)
    try:
        if os.name != "nt":
            with contextlib.suppress(OSError):
                os.chmod(fd, 0o644)  # mkstemp makes it private; the board is an ordinary project file
        with open(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
            f.flush()
            os.fsync(f.fileno())
        team_config.replace(tmp, target)
    finally:
        try:
            tmp.unlink()  # only still there when the move failed
        except OSError:
            pass


def _now() -> float:
    return round(time.time(), 3)


def status_rows(text: str) -> list[tuple[int, str, str, str]]:
    """The rows "| 2 name | state | gate |" of the stage table in STATUS.md, as (number, name, state, gate) with
    the cells stripped. Taken apart by hand: a pattern with nested spaces and lazy parts needed minutes for one
    long odd line, and the dashboard would hang on it. dashboard.py, ledger.py and notify.py read the table here too."""
    rows = []
    for line in text.splitlines():
        line = line.strip()
        if len(line) < 2 or line[0] != "|" or line[-1] != "|":
            continue
        cells = [cell.strip() for cell in line[1:-1].split("|")]
        if len(cells) != 3 or not cells[1] or not re.match(r"\d\s+\S", cells[0]):
            continue
        rows.append((int(cells[0][0]), cells[0][1:].strip(), cells[1], cells[2]))
    return rows


def _status() -> dict:
    """What STATUS.md says: {"stage": the furthest stage that was started, "gate": the furthest
    stage whose gate was reached (None: no gate yet), "started": whether the project left stage 0}."""
    try:
        with open(ROOT / "STATUS.md", "rb") as f:
            text = f.read(MAX_BYTES).decode("utf-8", errors="replace")
    except OSError:
        text = ""
    stage, gate, started = 0, None, False
    for n, _name, state, gate_cell in status_rows(text):
        has_gate = bool(re.search(r"🚦|\d", gate_cell))
        done = "✅" in state or "完成" in state
        waiting = "🚦" in state or "等待" in state
        if not (done or waiting or "返工" in state or "↺" in state or "🔄" in state or "进行" in state):
            continue  # not started
        stage = max(stage, n)
        started = started or n >= 1 or done
        if has_gate and (done or waiting):
            gate = n if gate is None else max(gate, n)
    return {"stage": stage, "gate": gate, "started": started}


# ---------------------------------------------------------------- applying changes

class _Checker:
    """Checks the values of one set of changes and collects everything that is wrong, so that
    the answer names all of it at once and the lead does not have to try again five times."""

    def __init__(self, allow_missing: bool):
        self.t, self.problems, self.allow_missing = TEXT[lang()], [], allow_missing
        self.log: list[tuple[str, str]] = []  # (what happened, a short note) for the history

    def bad(self, key: str, **values: object) -> None:
        self.problems.append(self.t[key].format(**values))

    def keys(self, entry: dict, name: str, allowed: tuple[str, ...]) -> None:
        unknown = sorted(_show(k, 30) for k in entry if k not in allowed)
        if unknown:  # name a few: a list of a thousand made-up keys helps nobody
            shown = ", ".join(unknown[:8]) + (", …" if len(unknown) > 8 else "")
            self.bad("e_keys", name=name, keys=shown, allowed=", ".join(allowed))

    def text(self, value: object, name: str, cap: int, required: bool = False) -> str:
        if value is None:
            value = ""
        if not isinstance(value, str):
            self.bad("e_type", name=name, want=self.t["w_text"])
            return ""
        value = _s(value)
        if required and not value:
            self.bad("e_empty", name=name)
        elif len(value) > cap:
            self.bad("e_long", name=name, n=len(value), cap=cap)
        return value

    def choice(self, value: object, name: str, choices: tuple[str, ...]) -> str:
        if not isinstance(value, str) or value not in choices:
            self.bad("e_choice", name=name, choices=" / ".join(choices), value=_show(value))
            return choices[0]
        return value

    def ident(self, value: object, name: str, may_be_empty: bool = False) -> str:
        if may_be_empty and value in (None, ""):
            return ""
        if not isinstance(value, str) or not _ID.match(value):
            self.bad("e_id", name=name, value=_show(value))
            return ""
        return value

    def stage(self, value: object, name: str) -> int:
        if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 6:
            self.bad("e_stage", name=name, value=_show(value))
            return 0
        return value

    def paths(self, value: object, name: str) -> list[str]:
        """Project files as given by the lead, as tidy relative paths with forward slashes."""
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            self.bad("e_type", name=name, want=self.t["w_list"])
            return []
        out: list[str] = []
        root = ROOT.resolve()
        for item in value:
            raw = item.strip().replace("\\", "/") if isinstance(item, str) else ""
            if not raw or len(raw) > CAP["path"] or raw.startswith(("/", "~")) or re.match(r"[A-Za-z]:", raw):
                self.bad("e_abs", path=_show(item))
                continue
            try:
                full = (root / raw).resolve()
                rel = full.relative_to(root).as_posix()
            except (ValueError, OSError):
                self.bad("e_outside", path=_show(raw))
                continue
            if rel == ".":
                self.bad("e_outside", path=_show(raw))
            elif _rel(rel) != rel:  # control characters, line breaks and the like: no real file is named so
                self.bad("e_badpath", path=_show(item))
            elif not self.allow_missing and not full.exists():
                self.bad("e_missing", path=rel)
            elif rel not in out:
                out.append(rel)
        if len(out) > MOST["paths"]:
            self.bad("e_many", name=name, cap=MOST["paths"])
        return out

    def entries(self, patch: dict, key: str) -> list[dict]:
        """The entries of a list in the patch that have a usable id."""
        value = patch.get(key, [])
        if isinstance(value, dict):
            value = [value]
        if not isinstance(value, list):
            self.bad("e_type", name=key, want=self.t["w_list"])
            return []
        out = []
        for n, e in enumerate(value, 1):
            if not isinstance(e, dict):
                self.bad("e_type", name=f"{key}[{n}]", want=self.t["w_object"])
            elif self.ident(e.get("id"), f"{key}[{n}].id"):
                out.append(e)
        return out


def _find(entries: list[dict], ident: str) -> dict | None:
    return next((e for e in entries if e["id"] == ident), None)


def _put(c: _Checker, board: dict, kind: str, old: dict | None, new: dict) -> None:
    if old is not None:
        board[kind][board[kind].index(old)] = new
    elif len(board[kind]) >= MOST[kind]:
        c.bad("e_many", name=kind, cap=MOST[kind])
    else:
        board[kind].append(new)


def _unknown(c: _Checker, kind: str, old: dict | None, e: dict, needs: tuple[str, ...]) -> bool:
    """True when the entry is unknown and the patch does not describe a new one: a mistyped id."""
    if old is None and not any(key in e for key in needs):
        c.bad("e_no_such", kind=c.t["k_" + kind], id=e["id"])
        return True
    return False


def _approaches(c: _Checker, board: dict, patch: dict, now: float) -> list[dict]:
    """Add or update approaches; returns the ones that were dropped by this patch."""
    dropped = []
    for e in c.entries(patch, "approaches"):
        name, old = f"approaches[{e['id']}]", _find(board["approaches"], e["id"])
        c.keys(e, name, APPROACH_KEYS)
        if _unknown(c, "approaches", old, e, ("title", "idea")):
            continue
        a = dict(old) if old else {**_approach({"id": e["id"]}), "started": now}
        for key in ("title", "idea"):
            if key in e or not old:
                a[key] = c.text(e.get(key), f"{name}.{key}", CAP[key], required=True)
        for key in ("result", "why_dropped"):
            if key in e:
                a[key] = c.text(e[key], f"{name}.{key}", CAP[key])
        if "status" in e:
            a["status"] = c.choice(e["status"], f"{name}.status", APPROACH_STATES)
        if "evidence" in e:
            a["evidence"] = c.paths(e["evidence"], f"{name}.evidence")
        was = old["status"] if old else ""
        what = "approach-update" if old else "approach-add"
        if a["status"] != "dropped":
            a["why_dropped"] = ""  # the reason belongs to the drop; the history keeps it if the approach is taken up again
        elif not a["why_dropped"]:
            c.bad("e_why_dropped", id=e["id"])
        elif was != "dropped":
            dropped.append(a)
            what = "approach-drop"
        if a["status"] != was:
            a["ended"] = now if a["status"] in ("works", "dropped") else 0.0
        _put(c, board, "approaches", old, a)
        c.log.append((f"{what}:{a['id']}", a["why_dropped"] if what == "approach-drop" else a["title"]))
    return dropped


def _outputs(c: _Checker, board: dict, patch: dict, now: float) -> None:
    touched = []
    for e in c.entries(patch, "outputs"):
        name, old = f"outputs[{e['id']}]", _find(board["outputs"], e["id"])
        c.keys(e, name, OUTPUT_KEYS)
        if _unknown(c, "outputs", old, e, ("title", "summary")):
            continue
        o = dict(old) if old else {**_output({"id": e["id"]}), "added": now}
        for key in ("title", "summary"):
            if key in e or not old:
                o[key] = c.text(e.get(key), f"{name}.{key}", CAP[key], required=True)
        if "stage" in e:
            o["stage"] = c.stage(e["stage"], f"{name}.stage")
        elif not old:
            o["stage"] = _status()["stage"]
        if "files" in e:
            o["files"] = c.paths(e["files"], f"{name}.files")
        if "approach" in e:
            o["approach"] = c.ident(e["approach"], f"{name}.approach", may_be_empty=True)
        if "status" in e:
            o["status"] = c.choice(e["status"], f"{name}.status", OUTPUT_STATES)
        if "why" in e:
            o["why"] = c.text(e["why"], f"{name}.why", CAP["why"])
        if "replaced_by" in e:
            o["replaced_by"] = c.ident(e["replaced_by"], f"{name}.replaced_by", may_be_empty=True)
        what = "output-update" if old else "output-add"
        if o["status"] == "current":
            o["why"] = o["replaced_by"] = ""
        else:
            what = "output-replace" if o["status"] == "replaced" else "output-withdraw"
            if not o["why"]:
                c.bad("e_why_output", id=o["id"])
            if o["status"] == "withdrawn":
                o["replaced_by"] = ""
        o["updated"] = now
        _put(c, board, "outputs", old, o)
        touched.append(o)
        c.log.append((f"{what}:{o['id']}", o["why"] or o["title"]))
    for o in touched:  # after all of them are in, so that the order inside one patch does not matter
        if o["approach"] and not _find(board["approaches"], o["approach"]):
            c.bad("e_no_such", kind=c.t["k_approaches"], id=o["approach"])
        if o["status"] == "replaced" and (o["replaced_by"] == o["id"] or not _find(board["outputs"], o["replaced_by"])):
            c.bad("e_replaced_by", id=o["id"])


def _story(c: _Checker, board: dict, patch: dict, dropped: list[dict]) -> None:
    gone = {a["id"] for a in dropped}
    if "storyline" in patch:
        steps = patch["storyline"]
        if not isinstance(steps, list):
            c.bad("e_type", name="storyline", want=c.t["w_list"])
            steps = []
        elif not STEPS[0] <= len(steps) <= STEPS[1]:
            c.bad("e_steps", lo=STEPS[0], hi=STEPS[1], n=len(steps))
        new = []
        for n, step in enumerate(steps, 1):
            step = {"text": step} if isinstance(step, str) else step
            if not isinstance(step, dict):
                c.bad("e_type", name=f"storyline[{n}]", want=c.t["w_text"])
                continue
            c.keys(step, f"storyline[{n}]", ("text", "state", "approach"))
            tag = c.ident(step.get("approach"), f"storyline[{n}].approach", may_be_empty=True)
            if tag and not _find(board["approaches"], tag):
                c.bad("e_no_such", kind=c.t["k_approaches"], id=tag)
            new.append({"text": c.text(step.get("text"), f"storyline[{n}]", CAP["step"], required=True),
                        "state": c.choice(step.get("state", "todo"), f"storyline[{n}].state", STEP_STATES), "approach": tag})
        board["storyline"] = new
        gone = {a["id"] for a in board["approaches"] if a["status"] == "dropped"}  # a new story may name old dead ends
        c.log.append(("story", " → ".join(s["text"] for s in new)))
    for step in board["storyline"]:
        if step["approach"] in gone:
            step["state"] = "dropped"
    if "now" in patch:
        steps, done = board["storyline"], patch["now"] == "done"
        now = len(steps) + 1 if done else patch["now"]
        if not done and (not isinstance(now, int) or isinstance(now, bool) or not 0 <= now <= len(steps)):
            c.bad("e_now", n=len(steps), value=_show(now))
            return
        for n, step in enumerate(steps, 1):
            if step["state"] != "dropped":
                step["state"] = "done" if n < now else "now" if n == now else "todo"
            elif n == now:
                c.bad("e_now_dropped", n=n)
        if "storyline" not in patch:
            c.log.append((f"story-now:{patch['now']}", steps[now - 1]["text"] if 1 <= now <= len(steps) else ""))


def _verdict(c: _Checker, board: dict, patch: dict, now: float) -> None:
    given = patch["verdict"]
    if not isinstance(given, dict):
        c.bad("e_type", name="verdict", want=c.t["w_object"])
        return
    c.keys(given, "verdict", VERDICT_KEYS)
    v = dict(board["verdict"])
    if "advice" in given:
        v["advice"] = c.choice(given["advice"], "verdict.advice", ADVICE)
    if "feasibility" in given:
        v["feasibility"] = c.choice(given["feasibility"], "verdict.feasibility", FEASIBILITY)
    for key in ("why", "feasibility_why"):
        if key in given:
            v[key] = c.text(given[key], f"verdict.{key}", CAP[key])
    # a verdict that is written now speaks about the stage we are in now, unless the lead says otherwise
    v["as_of_stage"] = c.stage(given["as_of_stage"], "verdict.as_of_stage") if "as_of_stage" in given else _status()["stage"]
    if v["advice"] != "unknown" and not v["why"]:
        c.bad("e_why_verdict")
    if v["feasibility"] != "unknown" and not v["feasibility_why"]:
        c.bad("e_why_feas")
    v["updated"] = now
    board["verdict"] = v
    c.log.append((f"verdict:{v['advice']}", v["why"]))


def _risks(c: _Checker, board: dict, patch: dict) -> None:
    done = patch.get("risks_done", [])
    done = [done] if isinstance(done, str) else done
    if not isinstance(done, list):
        c.bad("e_type", name="risks_done", want=c.t["w_list"])
        done = []
    for ident in done:  # first, so that one patch can clear an old risk and put a new one in its place
        old = _find(board["risks"], ident) if isinstance(ident, str) else None
        if old is None:
            c.bad("e_no_such", kind=c.t["k_risks"], id=_show(ident))
            continue
        board["risks"].remove(old)
        c.log.append((f"risk-done:{ident}", old["text"]))
    for e in c.entries(patch, "risks"):
        name, old = f"risks[{e['id']}]", _find(board["risks"], e["id"])
        c.keys(e, name, RISK_KEYS)
        if _unknown(c, "risks", old, e, ("text", "level")):
            continue
        r = dict(old) if old else _risk({"id": e["id"]})
        if "text" in e or not old:
            r["text"] = c.text(e.get("text"), f"{name}.text", CAP["risk"], required=True)
        if "level" in e or not old:
            r["level"] = c.choice(e.get("level"), f"{name}.level", LEVELS)
        if "plan" in e:
            r["plan"] = c.text(e["plan"], f"{name}.plan", CAP["plan"])
        _put(c, board, "risks", old, r)
        c.log.append((f"{'risk-update' if old else 'risk-add'}:{r['id']}", r["text"]))


def _merge(board: dict, patch: object, allow_missing: bool, now: float) -> list[tuple[str, str]]:
    """Make the changes of `patch` in `board`. Raises BoardError naming everything that is wrong."""
    c = _Checker(allow_missing)
    if not isinstance(patch, dict):
        raise BoardError(c.t["e_patch"])
    if not patch:
        raise BoardError(c.t["e_nothing"])
    c.keys(patch, "apply", PATCH_KEYS)
    if "headline" in patch:
        board["headline"] = c.text(patch["headline"], "headline", CAP["headline"], required=True)
        c.log.append(("headline", board["headline"]))
    dropped = _approaches(c, board, patch, now)
    _outputs(c, board, patch, now)
    for a in dropped:  # what came out of a dropped approach no longer stands; it stays on the board, marked
        for o in board["outputs"]:
            if o["approach"] == a["id"] and o["status"] == "current":
                why = c.t["h_cascade"].format(title=a["title"], why=a["why_dropped"])[:CAP["why"]]
                o.update(status="withdrawn", why=why, replaced_by="", updated=now)
                c.log.append((f"output-withdraw:{o['id']}", why))
    _story(c, board, patch, dropped)
    if "verdict" in patch:
        _verdict(c, board, patch, now)
    _risks(c, board, patch)
    if "next" in patch:
        nxt = {"text": patch["next"]} if isinstance(patch["next"], str) else patch["next"]
        if isinstance(nxt, dict):
            c.keys(nxt, "next", ("text", "needs_you"))
            board["next"] = {"text": c.text(nxt.get("text"), "next.text", CAP["next"], required=True),
                             "needs_you": c.text(nxt.get("needs_you"), "next.needs_you", CAP["needs_you"])}
            c.log.append(("next", board["next"]["text"]))
        else:
            c.bad("e_type", name="next", want=c.t["w_object"])
    if c.problems:
        raise BoardError(c.t["sep"].join(c.problems))
    return c.log


def apply(patch: dict, allow_missing: bool = False) -> dict:
    """Make several changes at once and return the new board. `patch` has any of the keys headline,
    storyline, now, verdict, risks, risks_done, approaches, outputs, next (see the module text).
    It is checked as a whole: if any part is wrong, BoardError is raised and nothing is written."""
    with _locked():
        data, state = _read()  # read again under the lock: another writer may just have finished
        t = TEXT[lang()]
        if state == "locked":
            raise BoardError(t["e_unreadable"].format(name=NAME))
        board, left, damaged = _open(data, state)
        now = round(max(_now(), board["updated"] + 0.001), 3)  # strictly later, even on a coarse or reset clock
        log = _merge(board, patch, allow_missing, now)
        if damaged or left:  # the new file will not hold everything the old one did: keep the old one
            log.insert(0, ("kept-aside", t["h_kept"].format(name=NAME, bad=_keep_aside())))
        board["history"] += [{"ts": now, "what": what, "text": text[:CAP["note"]]} for what, text in log]
        board["history"], board["updated"] = board["history"][-MOST["history"]:], now
        _write(board)
    board["damaged"] = board["unreadable"] = False
    return board


def _gone(rel: str) -> bool:
    """Whether a listed file is no longer there. A file that cannot be looked at (no permission) is not
    reported as gone: we cannot tell."""
    try:
        return not (ROOT / rel).exists()
    except (OSError, ValueError):
        return False


def check() -> list[str]:
    """What on the board no longer matches the project, one plain sentence each. Empty: all is well."""
    t = TEXT[lang()]
    data, state = _read()
    if state == "locked":  # an empty board here would only bring findings that are not true
        return [t["c_unreadable"].format(name=NAME)]
    board, left, damaged = _open(data, state)
    status, found = _status(), []
    if damaged:
        found.append(t["c_damaged"].format(name=NAME))
    elif left:
        found.append(t["c_ignored"].format(name=NAME, n=len(left), what=", ".join(left[:10]) + (", …" if len(left) > 10 else "")))
    listed = [("approaches", a, a["evidence"]) for a in board["approaches"]]
    listed += [("outputs", o, o["files"]) for o in board["outputs"] if o["status"] == "current"]
    for kind, entry, paths in listed:
        gone = [p for p in paths if _gone(p)]
        if gone:
            found.append(t["c_gone"].format(kind=t["k_" + kind], id=entry["id"], paths=", ".join(gone)))
    verdict, gate = board["verdict"], status["gate"]
    if gate is not None and verdict["advice"] == "unknown":
        found.append(t["c_no_verdict"].format(g=gate, py=PY))
    elif gate is not None and verdict["as_of_stage"] < gate:
        found.append(t["c_verdict"].format(g=gate, a=verdict["as_of_stage"], py=PY))
    dead = {a["id"] for a in board["approaches"] if a["status"] == "dropped"}
    for o in board["outputs"]:
        if o["status"] == "current" and o["approach"] in dead:
            found.append(t["c_current"].format(id=o["id"], approach=o["approach"]))
    if status["started"] and not board["headline"]:
        found.append(t["c_headline"].format(py=PY))
    began = _stage_began(gate) if gate is not None and gate == status["stage"] else None
    if began is not None:  # at the gate of the stage we are in: what was last written before it began is out of date
        headline, story = _last_written(board, ("headline",)), _last_written(board, ("story", "story-now:"))
        if board["headline"] and headline is not None and headline < began:
            found.append(t["c_old_headline"].format(g=gate, py=PY))
        if board["storyline"] and story is not None and story < began:
            found.append(t["c_old_story"].format(g=gate, py=PY))
    return found


def _stage_began(n: int) -> float | None:
    """When stage n began, as tools/ledger.py noted it from STATUS.md (.dashboard/ledger/stages.jsonl, written by the
    dashboard, `ledger.py` and the hook at the end of each of the lead's turns). None: not known, because nothing was
    noted, or the newest note is about another stage."""
    try:
        with open(ROOT / ".dashboard" / "ledger" / "stages.jsonl", "rb") as f:
            lines = f.read(MAX_BYTES).decode("utf-8", errors="replace").splitlines()
    except OSError:
        return None
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and type(row.get("ts")) in (int, float) and math.isfinite(row["ts"]) and isinstance(row.get("stage"), str):
            rows.append(row)
    if not rows:
        return None
    last = max(rows, key=lambda r: r["ts"])  # a new note is written only when the stage changes: the newest one began it
    return float(last["ts"]) if re.match(rf"{n}\s", last["stage"]) else None


def _last_written(board: dict, kinds: tuple[str, ...]) -> float | None:
    """When the board history last shows one of these changes (exact names, or prefixes ending in ":").
    None: not in the history (it keeps the newest entries only), so nothing can be told."""
    times = [h["ts"] for h in board["history"]
             if any(h["what"].startswith(k) if k.endswith(":") else h["what"] == k for k in kinds)]
    return max(times) if times else None


# ---------------------------------------------------------------- showing the board

def _when(ts: float) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else ""
    except (OSError, OverflowError, ValueError):
        return ""


def _approach_lines(a: dict, t: dict) -> list[str]:
    lines = [f"  [{t['a_' + a['status']]}] {a['id']} — {a['title']}{t['colon']}{a['idea']}"]
    for label, value in (("l_result", a["result"]), ("l_why", a["why_dropped"]), ("l_evidence", ", ".join(a["evidence"]))):
        if value:
            lines.append(f"      {t[label]}{t['colon']}{value}")
    return lines


def _output_lines(o: dict, t: dict) -> list[str]:
    state = "" if o["status"] == "current" else f"[{t['o_' + o['status']]}] "
    lines = [f"  {state}[{t['l_stage'].format(n=o['stage'])}] {o['id']} — {o['title']}{t['colon']}{o['summary']}"]
    notes = [t["l_from"].format(id=o["approach"]) if o["approach"] else "",
             t["l_by"].format(id=o["replaced_by"]) if o["replaced_by"] else "",
             f"{t['l_why']}{t['colon']}{o['why']}" if o["why"] else "",
             f"{t['l_files']}{t['colon']}{', '.join(o['files'])}" if o["files"] else ""]
    return lines + [f"      {note}" for note in notes if note]


def render(board: dict, section: str = "") -> str:
    """The board, or one of its sections, as plain text in the user's language. The whole board
    is laid out the way the dashboard shows it: what stands first, the dead ends folded at the end."""
    t = TEXT[lang()]
    whole, lines = not section, []

    def block(title: str, body: list[str]) -> None:
        lines.extend([title + t["colon"].strip()] + (body or [f"  {t['empty']}"]) + [""])

    if section in ("", "headline"):
        lines += [f"{t['l_headline']}{t['colon']}{board['headline'] or t['none']}", ""]
    if section in ("", "verdict"):
        v = board["verdict"]
        lines.append(f"{t['l_advice']}{t['colon']}{t['v_' + v['advice']]}" + (f" — {v['why']}" if v["why"] else ""))
        lines.append(f"{t['l_feas']}{t['colon']}{t['f_' + v['feasibility']]}" + (f" — {v['feasibility_why']}" if v["feasibility_why"] else ""))
        if v["updated"]:
            lines.append(f"  ({t['l_asof'].format(n=v['as_of_stage'], when=_when(v['updated']))})")
        lines.append("")
    if section in ("", "storyline"):
        block(t["l_story"], [f"  {n}. [{t['s_' + s['state']]}] {s['text']}" for n, s in enumerate(board["storyline"], 1)])
    if section in ("", "approaches"):
        block(t["l_appr"], [line for a in board["approaches"] if not (whole and a["status"] == "dropped")
                            for line in _approach_lines(a, t)])
    if section in ("", "outputs"):
        block(t["l_out"], [line for o in board["outputs"] if not (whole and o["status"] != "current")
                           for line in _output_lines(o, t)])
    if section in ("", "risks"):
        block(t["l_risks"], [f"  [{t['f_' + r['level']]}] {r['id']} — {r['text']}"
                             + (f" | {t['l_plan']}{t['colon']}{r['plan']}" if r["plan"] else "") for r in board["risks"]])
    if section in ("", "next"):
        lines.append(f"{t['l_next']}{t['colon']}{board['next']['text'] or t['none']}")
        if board["next"]["needs_you"]:
            lines.append(f"{t['l_needs']}{t['colon']}{board['next']['needs_you']}")
        lines.append("")
    if whole:
        dead = [line for a in board["approaches"] if a["status"] == "dropped" for line in _approach_lines(a, t)]
        dead += [line for o in board["outputs"] if o["status"] != "current" for line in _output_lines(o, t)]
        if dead:
            block(t["l_dead"], dead)
    return "\n".join(lines).rstrip("\n")


# ---------------------------------------------------------------- command line

# The optional text of a command, which may come after an option: output o1 --stage 2 "title".
_LATE = {"story": "steps", "approach": "title", "output": "title", "risk": "text"}


def _late(args: argparse.Namespace, extra: list[str]) -> list[str]:
    """Older argparse (before Python 3.12) decides that an optional text is absent as soon as it
    meets an option, and then reports the text as unrecognised. Put it where it belongs; what is
    returned is really unrecognised."""
    name = _LATE.get(args.cmd)
    if extra and name and not getattr(args, name) and not any(x.startswith("-") for x in extra) and (name == "steps" or len(extra) == 1):
        setattr(args, name, extra if name == "steps" else extra[0])
        return []
    return extra


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="print the result as JSON")
    files = argparse.ArgumentParser(add_help=False)
    files.add_argument("--allow-missing", action="store_true", help="accept a file path that does not exist yet")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name: str, text: str, *parents: argparse.ArgumentParser) -> argparse.ArgumentParser:
        return sub.add_parser(name, parents=[common, *parents], help=text, description=text)

    add("show", "the whole board")
    add("check", "what on the board is out of date (exit code 1 if anything)")
    add("headline", "one sentence: where the project stands right now").add_argument("text")
    p = add("story", f"the line of thinking, {STEPS[0]} to {STEPS[1]} short steps from the idea to the result")
    p.add_argument("steps", nargs="*", help="the steps in order; they replace the old ones. None: keep the steps, move the mark")
    mark = p.add_mutually_exclusive_group()
    mark.add_argument("--now", type=int, metavar="N", help="step N is where we are: earlier steps are done, later ones to do (0: nothing started)")
    mark.add_argument("--done", action="store_true", help="every step is done")
    p.add_argument("--approach", action="append", metavar="N=ID", help="step N belongs to approach ID: dropping the approach marks the step dropped (repeatable)")
    p = add("verdict", "the advice to the user and how feasible the plan is; write it again at every gate")
    p.add_argument("advice", choices=ADVICE[:3], help="go: keep going; careful: keep going, but there is a real risk; stop: not recommended")
    p.add_argument("--why", required=True, help="one or two plain sentences")
    p.add_argument("--feasibility", required=True, choices=FEASIBILITY[:3])
    p.add_argument("--feasibility-why", required=True, help="what makes it easy or hard: compute, data, time, open questions")
    p.add_argument("--stage", type=int, metavar="N", help="the stage (0-6) this is judged at; default: the stage STATUS.md is in")
    p = add("approach", "add or update one thing we try (to give one up, use: drop)", files)
    p.add_argument("id")
    p.add_argument("title", nargs="?", help="a few words; needed for a new approach")
    p.add_argument("--idea", help="what we try, in plain words; needed for a new approach")
    p.add_argument("--status", choices=("trying", "works", "paused"), help="default for a new approach: trying")
    p.add_argument("--result", help="what came out, in plain words")
    p.add_argument("--evidence", nargs="+", metavar="PATH", help="project files that show it")
    p = add("drop", "an approach did not work out: its results are withdrawn, nothing is erased")
    p.add_argument("id")
    p.add_argument("--why", required=True, help="what went wrong, in plain words")
    p = add("output", "add or update a result we have (an id that was withdrawn becomes current again)", files)
    p.add_argument("id")
    p.add_argument("title", nargs="?", help="a few words; needed for a new output")
    p.add_argument("--stage", type=int, metavar="N", help="the stage (0-6) it came from; default: the stage STATUS.md is in")
    p.add_argument("--summary", help="what it says, in plain words; needed for a new output")
    p.add_argument("--file", nargs="+", action="extend", metavar="PATH", help="project files that hold it")
    p.add_argument("--approach", metavar="ID", help="the approach it came from")
    p = add("withdraw", "a result no longer stands")
    p.add_argument("id")
    p.add_argument("--why", required=True)
    p = add("replace", "a newer output takes the place of this one")
    p.add_argument("id")
    p.add_argument("--by", required=True, metavar="NEW_ID", help="the output that takes its place (add it first)")
    p.add_argument("--why", required=True)
    p = add("risk", "add or update something that can go wrong")
    p.add_argument("id")
    p.add_argument("text", nargs="?", help="the risk in plain words; needed for a new risk")
    p.add_argument("--level", choices=LEVELS, help="how bad it would be; needed for a new risk")
    p.add_argument("--plan", help="what we do about it")
    add("risk-done", "a risk is dealt with: take it off the list").add_argument("id")
    p = add("next", "what happens next")
    p.add_argument("text")
    p.add_argument("--needs-you", default="", help="what the user has to decide or provide")
    p = add("apply", "several changes at once from a JSON file: all of them or none (see the examples in --help of the tool)", files)
    p.add_argument("file", help="a JSON file, or - for standard input")
    return ap


def _given(args: argparse.Namespace, names: dict[str, str]) -> dict:
    """The entry for a patch: only what was really given on the command line."""
    return {"id": args.id, **{key: getattr(args, attr) for key, attr in names.items() if getattr(args, attr) is not None}}


def _stdin() -> str:
    """Standard input as text. A Windows pipe is decoded with the old code page (GBK, cp1252) by default,
    which garbles the UTF-8 that other programs send; so take the bytes and read them as UTF-8, and
    fall back to the code page only for bytes that are not UTF-8 at all."""
    buffer = getattr(sys.stdin, "buffer", None)
    if buffer is None:  # already text (a test, or an embedding program)
        return sys.stdin.read()
    data = buffer.read()
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode(sys.stdin.encoding or "utf-8")


def _patch(args: argparse.Namespace) -> tuple[dict, tuple[str, ...]]:
    """(the changes a command stands for, the sections to print back)."""
    cmd, t = args.cmd, TEXT[lang()]
    if cmd == "headline":
        return {"headline": args.text}, ("headline",)
    if cmd == "story":
        patch: dict = {}
        tags: dict[int, str] = {}
        for item in args.approach or []:
            n, _, ident = item.partition("=")
            # isdecimal, not isdigit: isdigit says yes to "³", which int() then refuses with a traceback
            if not n.strip().isdecimal() or not 1 <= int(n) <= len(args.steps) or not ident.strip():
                raise BoardError(t["e_tag"].format(value=_show(item)))
            tags[int(n)] = ident.strip()
        if args.steps:
            patch["storyline"] = [{"text": text, "approach": tags.get(n, "")} for n, text in enumerate(args.steps, 1)]
        if args.done or args.now is not None:
            patch["now"] = "done" if args.done else args.now
        if not patch:
            raise BoardError(t["e_no_story"])
        return patch, ("storyline",)
    if cmd == "verdict":
        verdict = {"advice": args.advice, "why": args.why, "feasibility": args.feasibility, "feasibility_why": args.feasibility_why}
        if args.stage is not None:
            verdict["as_of_stage"] = args.stage
        return {"verdict": verdict}, ("verdict",)
    if cmd == "approach":
        names = {"title": "title", "idea": "idea", "status": "status", "result": "result", "evidence": "evidence"}
        return {"approaches": [_given(args, names)]}, ("approaches",)
    if cmd == "drop":
        return {"approaches": [{"id": args.id, "status": "dropped", "why_dropped": args.why}]}, ("approaches", "outputs", "storyline")
    if cmd == "output":
        names = {"title": "title", "stage": "stage", "summary": "summary", "files": "file", "approach": "approach"}
        return {"outputs": [{**_given(args, names), "status": "current"}]}, ("outputs",)
    if cmd == "withdraw":
        return {"outputs": [{"id": args.id, "status": "withdrawn", "why": args.why}]}, ("outputs",)
    if cmd == "replace":
        return {"outputs": [{"id": args.id, "status": "replaced", "why": args.why, "replaced_by": args.by}]}, ("outputs",)
    if cmd == "risk":
        return {"risks": [_given(args, {"text": "text", "level": "level", "plan": "plan"})]}, ("risks",)
    if cmd == "risk-done":
        return {"risks_done": [args.id]}, ("risks",)
    if cmd == "next":
        return {"next": {"text": args.text, "needs_you": args.needs_you}}, ("next",)
    try:  # apply
        raw = _stdin() if args.file == "-" else Path(args.file).read_text(encoding="utf-8-sig")
        return json.loads(raw), ()
    except RecursionError:  # brackets nested without end
        raise BoardError(t["e_file"].format(path=args.file, why=t["e_deep"])) from None
    except (OSError, ValueError) as e:
        raise BoardError(t["e_file"].format(path=args.file, why=e)) from None


def _run(args: argparse.Namespace) -> tuple[object, int]:
    """Do what was asked and print it in plain words unless --json. Returns (result, exit code)."""
    t = TEXT[lang()]
    if args.cmd == "check":
        found = check()
        if not args.json:
            print("\n".join(f"- {line}" for line in found) if found else t["c_ok"])
        return {"findings": found}, 1 if found else 0
    if args.cmd == "show":
        board = load()
        if board["damaged"]:
            print(t["c_damaged"].format(name=NAME), file=sys.stderr)
        elif board["unreadable"]:  # the empty board we hold now is not what the file says: show nothing
            print(t["e_unreadable"].format(name=NAME), file=sys.stderr)
            return board, 1
        if not args.json:
            print(render(board))
        return board, 0
    patch, sections = _patch(args)
    board = apply(patch, allow_missing=getattr(args, "allow_missing", False))
    for h in board["history"]:
        if h["what"] == "kept-aside" and h["ts"] == board["updated"]:
            print(h["text"], file=sys.stderr)
    if not args.json:
        print("\n\n".join(render(board, s) for s in sections) if sections else render(board))
    return {s: board[s] for s in sections} if sections else board, 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # the texts are often Chinese; a Windows pipe is often not UTF-8
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = _parser()
    args, extra = ap.parse_known_args(argv)
    extra = _late(args, extra)
    if extra:
        ap.error("unrecognized arguments: " + " ".join(extra))
    try:
        result, code = _run(args)
    except (BoardError, OSError) as e:  # expected problems: one plain sentence, no traceback
        print(f"{TEXT[lang()]['error']}{e}", file=sys.stderr)
        if args.json:  # whoever reads the JSON gets an answer too
            print(json.dumps({"error": str(e)}, ensure_ascii=False, indent=2))
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())

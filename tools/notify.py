#!/usr/bin/env python3
"""Tell you, on the computer and on the phone, when the research needs you.

The team works for hours on its own. This tool sends a short message when
  1. a research gate is waiting for your decision,
  2. the lead is waiting for a permission, or has been idle waiting for your reply,
  3. experiment units finished, failed or were interrupted,
  4. the lead stopped on an error (usage limit, billing, sign-in).

    python tools/notify.py status               # what is switched on, which channels are set up
    python tools/notify.py test                 # send a test message to every channel that is on
    python tools/notify.py topic                # print a fresh random ntfy topic to subscribe to
    python tools/notify.py send "title" "body"  # send one message of your own
    python tools/notify.py check                # look now and send whatever is due

A notification on this computer needs no setup. For the phone, switch on one of: ntfy, Bark (iPhone),
WxPusher (WeChat), a Feishu group bot, or a webhook (WeCom, DingTalk, Slack, Discord).

Two places hold the settings:
  team.json, key "notify"            this project's switches (no secrets): desktop, phone, sound, quiet hours,
                                     nickname, which events, detail. The dashboard writes them.
  ~/.easy-auto-research/notify.json  the channels and their secrets, for this user on this computer:
      {"channels": {"ntfy":     {"enabled": true, "topic": "...", "server": "https://ntfy.sh"},
                    "bark":     {"enabled": true, "key": "...", "server": "https://api.day.app"},
                    "wxpusher": {"enabled": true, "spt": "SPT_..."},
                    "feishu":   {"enabled": true, "url": "https://open.feishu.cn/open-apis/bot/v2/hook/...", "secret": ""},
                    "webhook":  {"enabled": true, "url": "https://...", "preset": "text"}}}
      (webhook presets: "text" for Slack, "content" for Discord, "msgtype-text" for WeCom and DingTalk)
  The secrets never go into the project folder, a log, an error message or the model's context.
  The project's .claude/settings.json denies the lead reading that folder; to find out why a message does
  not arrive, run `status` and `test`, which never print a secret.

A message says only: the nickname you chose (default "研究项目" / "Research project", never the folder
name), the stage number and its standard name, what happened, counts and durations. With "detail": true
it may also name the experiment and unit. Nothing else from the research is ever sent.

Phone messages wait during quiet hours (default 23:00-08:00) and arrive as one message afterwards; at most
20 a day. Sending never blocks the work: it happens in a background process with an 8 second limit per
channel, and a failure is one plain sentence, never an error that stops anything.
Exit code: 0 = done, 1 = a channel could not be reached, 2 = wrong usage.
"""
from __future__ import annotations

import itertools
import json
import math
import os
import re
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _home_config() -> Path:
    if os.environ.get("EAR_NOTIFY_CONFIG"):  # tests and the dashboard point this somewhere else
        return Path(os.environ["EAR_NOTIFY_CONFIG"]).expanduser()
    return Path(os.path.expanduser("~")) / ".easy-auto-research" / "notify.json"


CONFIG = _home_config()  # secrets: in the user's home, never inside the project

PERM_DELAY_S = 90       # a permission or an idle lead reaches the phone only if still waiting this long
PERM_COOLDOWN_S = 300   # at most one "waiting for you" notice per session in this time
WAIT_FORGET_S = 3600    # a wait nobody answered (the window was closed) is forgotten after this; it was told twice
LIMITS = {"ntfy": 4000, "msgtype-text": 2000}  # bytes of text these services accept (ntfy 4096, WeCom 2048)
DISCORD_CHARS = 1990    # Discord: 2000 characters
ERROR_COOLDOWN_S = 600
RUN_MERGE_S = 60        # experiment units that finish within this time go into one message
RUN_GAP_S = 600         # and two such messages are at least this far apart
RUN_SETTLE_S = 2        # a burst of finishing units starts one background process, not one each
PHONE_CAP = 20          # phone messages a day
TIMEOUT_S = 8           # per channel
LOCK_WAIT_S, LOCK_STALE_S = 2.0, 30.0
WAIT_STEP_S, WAIT_MAX_S = 20, 12 * 3600  # the background process that waits for a due time
HELD_MAX, HELD_LINES = 50, 10
STATE, LOCK, PENDING, QUEUE = "notify_state.json", "notify_state.lock", "notify_pending", "notify_queue.jsonl"

NTFY, BARK = "https://ntfy.sh", "https://api.day.app"
WXPUSHER = "https://wxpusher.zjiecode.com/api/send/message/simple-push"
PRESETS = ("text", "content", "msgtype-text")
MAIN = {"ntfy": "topic", "bark": "key", "wxpusher": "spt", "feishu": "url", "webhook": "url"}  # the secret that makes a channel usable
EVENTS = ("gate", "permission", "run", "lead_error")
CLEARS = ("PreToolUse", "UserPromptSubmit", "Stop", "SessionEnd")  # after these the lead is no longer waiting for a click
# Notification types (Claude Code hooks reference, "Notification" matcher values) that mean someone must come back
WAITING_KINDS = {"permission_prompt": "permission", "elicitation_dialog": "permission", "elicitation_url_dialog": "permission",
                 "idle_prompt": "idle", "agent_needs_input": "idle", "permission": "permission", "idle": "idle"}
GATES = {1: 1, 2: 2, 3: 3, 5: 4, 6: 5}  # stage -> the number of its gate (stages 0 and 4 have none)
# Patterns are kept as text and compiled when first used: this module is imported by every hook event, and
# almost none of them needs a pattern.
_TOKEN = r"[A-Za-z0-9_-]{1,128}"
_NAME = r'[^\\/:*?"<>|\x00-\x1f]{1,120}'

TEXT = {
    "zh": {
        "project": "研究项目", "sep": "：", "comma": "，",
        "stages": ["澄清想法", "文献与新颖性", "理论建模 + 实验方案", "实验", "写作", "审稿与修改", "定稿"],
        "gate_t": "关卡 {g} 在等你决定", "gate_t0": "在等你决定",
        "gate_b": "阶段 {n}（{name}）做到了关卡 {g}。", "gate_b0": "阶段 {n}（{name}）停下来等你决定。",
        "gate_how": "请回到 {via} 看组长的汇报：同意就输入 {cmd}，要返工就输入“{cmd} 不通过：”再写上要改什么。",
        "perm_t": "等你批准", "perm_b": "组长要做一步需要你同意的操作，请回到窗口点一下。",
        "perm_late": "组长等你批准已经 {dur}，工作停在这里。",
        "idle_t": "等你回复", "idle_b": "组长这一轮做完了，在等你说下一步。", "idle_late": "组长已经等了你 {dur}。",
        "run_t": "实验有进展", "run_bad_t": "实验需要你看一下", "run_b": "实验单元：{parts}。",
        "done": "{n} 个完成", "failed": "{n} 个失败", "interrupted": "{n} 个中断",
        "done_l": "完成", "failed_l": "失败", "interrupted_l": "中断",
        "run_dur": "用时 {dur}。", "run_fix": "失败或中断的单元，用同一条命令可以接着跑。",
        "err_t": "组长停下了", "err_b": "组长因为{why}停下了，工作没有继续。",
        "rate_limit": "用量到了上限", "billing": "账单问题", "auth": "登录失效", "server": "服务出错", "other": "出错",
        "digest_t": "免打扰期间有 {n} 条提醒", "more": "…还有 {n} 条",
        "cap": "（今天的手机提醒已到 {n} 条上限，之后只在电脑上提醒。）",
        "test_t": "测试消息", "test_b": "收到这条，说明这个提醒渠道可以用。",
        "sec": "{n} 秒", "min": "{n} 分钟", "hm": "{h} 小时 {m} 分钟",
        "sent": "已发送", "off": "没有打开", "unset": "还没有填写",
        "http": "服务返回了错误（HTTP {code}），请检查填写的内容", "net": "连不上（网络不通或超时）",
        "refused": "服务拒绝了这条消息（代码 {code}）", "sign": "服务拒绝了这条消息：签名不对，或这台电脑的时间不准",
        "keyword": "服务拒绝了这条消息：消息里没有机器人要求的关键词（可以把关键词写进项目名）",
        "badurl": "填写的网址不对，请检查后重新填写", "fail": "没有发出去（{kind}）",
        "nodesk": "这台电脑上找不到显示通知的办法", "deskoff": "系统设置里的通知被关掉了", "deskfail": "系统通知没有弹出来",
        "inside": "提醒渠道的设置文件不能放在项目文件夹里（会被存档、上传）；请放在自己的用户文件夹下。",
        "unreadable": "提醒渠道的设置文件读不出来，手机提醒暂时不可用；在面板里重新填写一次即可。",
        "bad_channel": "不认识的渠道 {name}", "bad_field": "{name} 的 {key} 填得不对",
        "bad_shape": "渠道设置应该是一个对象",
        "nosave": "提醒渠道的设置没能保存：用户文件夹里的这个位置写不进去。请检查后再试一次。",
        "nobackup": "原来的设置文件读不出来，也没能先给它留一份备份，所以没有改动它。请检查后再试一次。",
        "s_project": "本项目的提醒开关（team.json）", "s_desktop": "电脑通知", "s_phone": "手机提醒", "s_sound": "声音",
        "s_quiet": "免打扰", "s_none": "不设", "s_events": "提醒的事", "s_name": "消息里的项目名", "s_detail": "带上实验名",
        "s_channels": "手机渠道（存在本机用户文件夹，不在项目里）", "on": "开", "is_off": "关", "yes": "是", "no": "否",
        "set": "已填写", "not_set": "未填写", "e_gate": "关卡", "e_permission": "等你批准或回复", "e_run": "实验", "e_lead_error": "组长出错",
        "desktop": "电脑通知", "phone_off": "提示：这个项目的手机提醒开关是关的，平时不会发到手机。",
        "nothing": "现在没有要发的提醒。", "n_sent": "发出了 {n} 条提醒。", "none_sent": "这次没有发出提醒。",
        "held": "现在是免打扰时间，手机消息会在之后一起送达。", "capped": "今天的手机提醒已到上限，没有发到手机。",
        "topic": "这是一个新的 ntfy 主题（别人猜不到）。在手机的 ntfy 应用里订阅它，再把它填进面板：",
    },
    "en": {
        "project": "Research project", "sep": ": ", "comma": ", ",
        "stages": ["Clarify the idea", "Literature and novelty", "Theory + experiment plan", "Experiments", "Writing",
                   "Review and revision", "Final version"],
        "gate_t": "gate {g} is waiting for your decision", "gate_t0": "waiting for your decision",
        "gate_b": "Stage {n} ({name}) has reached gate {g}. ", "gate_b0": "Stage {n} ({name}) has stopped for your decision. ",
        "gate_how": "Go back to {via} and read the lead's report: type {cmd} to approve, or type \"{cmd} not approved:\" followed by what to change.",
        "perm_t": "waiting for your approval", "perm_b": "The lead wants to do something that needs your consent. Please go back to the window.",
        "perm_late": "The lead has been waiting {dur} for your approval. Work has stopped there.",
        "idle_t": "waiting for your reply", "idle_b": "The lead finished this round and is waiting for your next word.",
        "idle_late": "The lead has been waiting {dur} for you.",
        "run_t": "experiment progress", "run_bad_t": "an experiment needs a look", "run_b": "Experiment units: {parts}.",
        "done": "{n} finished", "failed": "{n} failed", "interrupted": "{n} interrupted",
        "done_l": "Finished", "failed_l": "Failed", "interrupted_l": "Interrupted",
        "run_dur": " Took {dur}.", "run_fix": " A failed or interrupted unit continues when the same command is run again.",
        "err_t": "the lead has stopped", "err_b": "The lead stopped because of {why}. Work is not continuing.",
        "rate_limit": "a usage limit", "billing": "a billing problem", "auth": "an expired sign-in", "server": "a service error", "other": "an error",
        "digest_t": "{n} notices during quiet hours", "more": "... and {n} more",
        "cap": "(Today's limit of {n} phone messages is reached. Further notices appear on the computer only.)",
        "test_t": "test message", "test_b": "If you can read this, the channel works.",
        "sec": "{n} s", "min": "{n} min", "hm": "{h} h {m} min",
        "sent": "sent", "off": "switched off", "unset": "not filled in yet",
        "http": "the service answered with an error (HTTP {code}); please check what was filled in", "net": "could not connect (no network, or it took too long)",
        "refused": "the service refused the message (code {code})", "sign": "the service refused the message: wrong signature, or this computer's clock is off",
        "keyword": "the service refused the message: it lacks the keyword the bot requires (put the keyword into the nickname)",
        "badurl": "the web address is not valid; please check it and fill it in again", "fail": "not sent ({kind})",
        "nodesk": "no way to show a notification on this computer", "deskoff": "notifications are switched off in the system settings",
        "deskfail": "the system notification did not show",
        "inside": "The file with the channel settings must not be inside the project folder (it would be saved and uploaded); keep it in your user folder.",
        "unreadable": "The file with the channel settings cannot be read, so phone messages are off for now; fill it in again in the dashboard.",
        "bad_channel": "unknown channel {name}", "bad_field": "{key} of {name} is not valid",
        "bad_shape": "the channel settings should be an object",
        "nosave": "The channel settings could not be saved: that place in your user folder cannot be written to. Please check, then try again.",
        "nobackup": "The old settings file cannot be read, and a copy of it could not be kept, so it was left as it is. Please check, then try again.",
        "s_project": "This project's switches (team.json)", "s_desktop": "Computer", "s_phone": "Phone", "s_sound": "Sound",
        "s_quiet": "Quiet hours", "s_none": "none", "s_events": "Events", "s_name": "Name used in messages", "s_detail": "Name the experiment",
        "s_channels": "Phone channels (kept in your user folder, not in the project)", "on": "on", "is_off": "off", "yes": "yes", "no": "no",
        "set": "filled in", "not_set": "not filled in", "e_gate": "gate", "e_permission": "approval or reply wanted", "e_run": "experiments",
        "e_lead_error": "lead stopped on an error",
        "desktop": "computer", "phone_off": "Note: phone messages are switched off for this project, so normally nothing goes to the phone.",
        "nothing": "Nothing to send right now.", "n_sent": "{n} notice(s) went out.", "none_sent": "Nothing went out this time.",
        "held": "It is quiet hours: the phone message will arrive afterwards.", "capped": "Today's phone limit is reached; nothing went to the phone.",
        "topic": "A new ntfy topic that nobody can guess. Subscribe to it in the ntfy app on your phone, then paste it into the dashboard:",
    },
}


# ---------------------------------------------------------------- small helpers

def _now() -> float:
    return time.time()


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _tool(name: str):
    """Another script of tools/, wherever this module was imported from."""
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    return __import__(name)


def _clean(text: object, limit: int) -> str:
    """Text as it may go into a message: no control characters, not too long."""
    text = re.sub(r"[\x00-\x09\x0b-\x1f\x7f]", " ", str(text or "")).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _dur(seconds: float, t: dict) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return t["sec"].format(n=seconds)
    if seconds < 3600:
        return t["min"].format(n=round(seconds / 60))
    return t["hm"].format(h=seconds // 3600, m=seconds % 3600 // 60)


def _num(value: object, default: float) -> float:
    """A finite number read from a file, or `default` (the file was hand-edited, truncated or is from another version)."""
    if type(value) in (int, float) and math.isfinite(value):
        return float(value)
    return default


def _fit(text: str, limit: int) -> str:
    """Cut text to `limit` bytes of UTF-8, ending in "…", for a service that refuses longer messages."""
    raw = text.encode("utf-8")
    return text if len(raw) <= limit else raw[: limit - 3].decode("utf-8", "ignore") + "…"


def _inside(path: Path, folder: Path) -> bool:
    a, b = os.path.normcase(os.path.realpath(path)), os.path.normcase(os.path.realpath(folder))
    try:
        return os.path.commonpath([a, b]) == b
    except ValueError:  # another drive
        return False


def _scrub(text: str, secrets: list[str]) -> str:
    """Take web addresses and secrets out of a sentence before anyone sees it."""
    for secret in sorted((s for s in secrets if s), key=len, reverse=True):
        text = text.replace(secret, "…")
    return re.sub(r"https?://\S+", "…", text)


# ---------------------------------------------------------------- settings

def _switches() -> dict:
    return {"desktop": True, "phone": True, "sound": True, "quiet": [23, 8], "nickname": "",
            "events": {name: True for name in EVENTS}, "detail": False}


def settings() -> dict:
    """The values in effect for this project: the "notify" switches of team.json, plus "language" ("zh" / "en"),
    with "nickname" already replaced by the neutral default when the user chose none."""
    out, language = _switches(), "zh"
    try:
        cfg = _tool("team_config").load()
        language = "en" if cfg.get("language") == "en" else "zh"
        mine = cfg.get("notify")
        if isinstance(mine, dict):
            for key in ("desktop", "phone", "sound", "detail"):
                if isinstance(mine.get(key), bool):
                    out[key] = mine[key]
            quiet = mine.get("quiet")
            if isinstance(quiet, list) and len(quiet) == 2 and all(type(h) is int and 0 <= h <= 23 for h in quiet):
                out["quiet"] = list(quiet)
            if isinstance(mine.get("nickname"), str):
                out["nickname"] = mine["nickname"]
            if isinstance(mine.get("events"), dict):
                out["events"].update({k: v for k, v in mine["events"].items() if k in EVENTS and isinstance(v, bool)})
    except Exception:  # an unreadable team.json means the defaults, as everywhere else
        pass
    out["language"] = language
    out["nickname"] = _clean(out["nickname"], 40).replace("\n", " ") or TEXT[language]["project"]
    return out


def _t() -> dict:
    return TEXT[settings()["language"]]


def _config_file() -> Path:
    """Where the channel secrets are kept. A place inside the project is refused: the project is saved,
    zipped and uploaded, and a secret must never travel with it."""
    path = Path(CONFIG)
    if _inside(path, ROOT):
        raise ValueError(_t()["inside"])
    return path


def _blank() -> dict:
    return {"ntfy": {"enabled": False, "topic": "", "server": NTFY}, "bark": {"enabled": False, "key": "", "server": BARK},
            "wxpusher": {"enabled": False, "spt": ""}, "feishu": {"enabled": False, "url": "", "secret": ""},
            "webhook": {"enabled": False, "url": "", "preset": "text"}}


def _web(value: str) -> bool:
    """A web address we are willing to post to: https, or plain http to this computer or the local network."""
    m = re.fullmatch(r"(https?)://([^/\s:@]+)(:\d{1,5})?(/\S*)?", value)
    if not m or len(value) > 500:
        return False
    local = re.fullmatch(r"localhost|127(\.\d+){3}|10(\.\d+){3}|192\.168(\.\d+){2}|172\.(1[6-9]|2\d|3[01])(\.\d+){2}|[\w-]+\.local", m.group(2))
    return m.group(1) == "https" or bool(local)


def _valid(key: str, value: object) -> bool:
    if key == "enabled":
        return isinstance(value, bool)
    if not isinstance(value, str):
        return False
    if value == "":
        return key != "preset"  # an empty value means "not filled in"
    if key in ("topic", "key", "spt"):
        return bool(re.fullmatch(_TOKEN, value)) and (key != "topic" or len(value) <= 64)
    if key in ("url", "server"):
        return _web(value)
    if key == "secret":
        return len(value) <= 200 and not re.search(r"\s", value)
    return value in PRESETS


def _read_config() -> tuple[dict, str]:
    """(channels as saved and still valid, what is wrong: "" / "inside" / "unreadable")."""
    out = _blank()
    try:
        path = _config_file()
    except ValueError:
        return out, "inside"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        saved = raw["channels"]
        if not isinstance(saved, dict):
            raise ValueError
    except FileNotFoundError:
        return out, ""
    except Exception:
        return out, "unreadable"
    for name, fields in out.items():
        one = saved.get(name)
        for key in fields if isinstance(one, dict) else ():
            value = one.get(key).strip() if isinstance(one.get(key), str) else one.get(key)
            if _valid(key, value) and (value != "" or key != "server"):
                fields[key] = value
    return out, ""


def _channels() -> dict:
    return _read_config()[0]


def _ready(chans: dict | None = None) -> list[str]:
    """The phone channels that are switched on and filled in."""
    chans = _channels() if chans is None else chans
    return [name for name, ch in chans.items() if ch["enabled"] and ch[MAIN[name]]]


def masked() -> dict:
    """For the dashboard: per channel {"enabled", "configured", "hint"}. The hint is "…" plus the last four
    characters of the secret, so the user can tell which one is saved without it being shown."""
    out = {"desktop": {"enabled": settings()["desktop"], "configured": True, "hint": ""}}
    chans = _channels()
    for name, ch in chans.items():
        secret = ch[MAIN[name]]
        out[name] = {"enabled": ch["enabled"], "configured": bool(secret),
                     "hint": ("…" + secret[-4:] if len(secret) >= 12 else "…") if secret else ""}  # a short secret shows nothing
    out["feishu"]["signed"] = bool(chans["feishu"]["secret"])
    out["webhook"]["preset"] = chans["webhook"]["preset"]
    return out


def save_channels(data: dict) -> dict:
    """Change the channels. `data` is {"ntfy": {"enabled": true, "topic": "..."}, ...}: a channel or a field
    that is left out stays as it is, "" empties a field. Returns masked(). Raises ValueError with a plain
    sentence (that never repeats a secret or a path) and writes nothing when something in `data` is not valid
    or the file cannot be written."""
    t = _t()
    path = _config_file()
    if not isinstance(data, dict):
        raise ValueError(t["bad_shape"])
    with _SAVE_LOCK:  # the dashboard answers in threads: two saves at once must not lose one or trip over each other
        _save_channels(path, data, t)
    return masked()


_SAVE_LOCK = threading.Lock()


def _keep_copy(path: Path) -> None:
    """Copy a settings file we cannot read beside it, under a name not yet taken, before it is replaced."""
    raw = path.read_bytes()
    for n in range(1, 1000):
        spare = path.with_name(path.name + (".bak" if n == 1 else f".bak{n}"))
        try:
            fd = os.open(spare, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)  # never over an older copy
        except FileExistsError:
            continue
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        return
    raise OSError("no free name")


def _save_channels(path: Path, data: dict, t: dict) -> None:
    chans, state = _read_config()
    problems = []
    for name, one in data.items():
        if name not in chans or not isinstance(one, dict):
            problems.append(t["bad_channel"].format(name=_clean(name, 30)))
            continue
        one = {k: v.strip() if isinstance(v, str) else v for k, v in one.items() if v is not None}
        # a whole address pasted where only the topic or key belongs: take it apart
        pasted = one.get(MAIN[name], "") if name in ("ntfy", "bark") else ""
        m = re.fullmatch(r"(https?://[^/\s]+)/([A-Za-z0-9_-]+)(/.*)?", pasted) if isinstance(pasted, str) else None
        if m:
            one[MAIN[name]] = m.group(2)
            one.setdefault("server", m.group(1))
        for key, value in one.items():
            if key not in chans[name] or not _valid(key, value):
                problems.append(t["bad_field"].format(name=name, key=_clean(key, 30)))
            else:
                chans[name][key] = value or _blank()[name][key]  # an emptied server goes back to the usual one
    if problems:
        raise ValueError(t["comma"].join(problems))
    if state == "unreadable" and path.is_file():  # hand-edited into something we cannot read: keep the user's version
        try:
            _keep_copy(path)
        except OSError:
            raise ValueError(t["nobackup"]) from None
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # readable by this user only, where the system can do that
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({"version": 1, "channels": chans}, ensure_ascii=False, indent=2) + "\n")
        _tool("team_config").replace(tmp, path)
    except OSError:  # the raw error names the path, which is the user's name on most computers
        raise ValueError(t["nosave"]) from None
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def new_topic() -> str:
    """A random ntfy topic. The topic name is the only password ntfy has, so it must not be guessable."""
    import secrets
    return "ear-" + secrets.token_urlsafe(24)


# ---------------------------------------------------------------- sending

def _post(url: str, obj: dict, timeout: float = TIMEOUT_S) -> bytes:
    """POST JSON and return the answer. The one place that touches the network (tests replace it)."""
    import urllib.request
    if not _web(url):
        raise ValueError("not a web address")
    request = urllib.request.Request(url, json.dumps(obj).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json", "User-Agent": "research-notify/1"})
    with urllib.request.urlopen(request, timeout=timeout) as reply:
        return reply.read(65536)


def _request(name: str, ch: dict, title: str, body: str) -> tuple[str, dict]:
    """The address and the JSON one channel wants (formats as published by each service)."""
    text = f"{title}\n{body}"
    if name == "ntfy":
        return ch["server"].rstrip("/") + "/", {"topic": ch["topic"], "title": title, "message": _fit(body, LIMITS["ntfy"]), "priority": 4}
    if name == "bark":
        return ch["server"].rstrip("/") + "/push", {"device_key": ch["key"], "title": title, "body": body, "group": "research"}
    if name == "wxpusher":  # WeChat shows 20 characters of the summary: a longer title goes into the content as well
        return WXPUSHER, {"spt": ch["spt"], "summary": title[:20], "content": body if len(title) <= 20 else text}
    if name == "feishu":
        obj: dict = {"msg_type": "text", "content": {"text": text}}
        if ch["secret"]:  # the bot's optional "signature" check; the timestamp must be within an hour
            import base64, hashlib, hmac
            stamp = str(int(_now()))
            sign = base64.b64encode(hmac.new(f"{stamp}\n{ch['secret']}".encode("utf-8"), b"", hashlib.sha256).digest()).decode()
            obj = {"timestamp": stamp, "sign": sign, **obj}
        return ch["url"], obj
    if ch["preset"] == "content":  # Discord counts characters
        return ch["url"], {"content": text if len(text) <= DISCORD_CHARS else text[: DISCORD_CHARS - 1] + "…"}
    if ch["preset"] == "msgtype-text":  # WeCom and DingTalk refuse a longer text instead of cutting it
        return ch["url"], {"msgtype": "text", "text": {"content": _fit(text, LIMITS["msgtype-text"])}}
    return ch["url"], {"text": text}


def _refusal(name: str, reply: bytes, t: dict) -> str:
    """Some services answer HTTP 200 and say no in the JSON. "" = the message was taken."""
    try:
        obj = json.loads(reply.decode("utf-8", "replace"))
    except ValueError:
        return ""  # Slack answers "ok", Discord answers nothing
    if not isinstance(obj, dict):
        return ""
    fields, good = {"feishu": (("code", "StatusCode"), 0), "wxpusher": (("code",), 1000), "bark": (("code",), 200),
                    "webhook": (("errcode",), 0)}.get(name, ((), 0))  # webhook: WeCom and DingTalk answer with "errcode"
    code = next((obj[k] for k in fields if type(obj.get(k)) is int), None)
    if code is None or code == good:
        return ""
    if name == "feishu" and code in (19021, 19024):
        return t["sign"] if code == 19021 else t["keyword"]
    return t["refused"].format(code=code)


def _send_one(name: str, ch: dict, title: str, body: str) -> dict:
    """Send through one phone channel. Never raises; the reason for a failure never holds an address or a secret."""
    t = _t()
    try:
        url, obj = _request(name, ch, title, body)
        why = _refusal(name, _post(url, obj, TIMEOUT_S), t)
    except Exception as e:
        code = getattr(e, "code", None)
        try:
            e.close()  # an HTTP error holds the connection open
        except Exception:
            pass
        if isinstance(code, int):
            why = t["http"].format(code=code)
        elif isinstance(e, ValueError):
            why = t["badurl"]
        elif isinstance(e, OSError):  # no network, name not found, timed out
            why = t["net"]
        else:
            why = t["fail"].format(kind=type(e).__name__)
    return {"ok": not why, "why": _scrub(why, [v for v in ch.values() if isinstance(v, str)]) or t["sent"]}


def _desktop_command(title: str, body: str, sound: bool = True, platform: str | None = None) -> list[str]:
    """The command that shows a notification on this system; [] when there is none."""
    platform = platform or sys.platform
    title, body = _clean(title, 80).replace("\n", " "), _clean(body, 400)
    if platform == "win32":
        def xml(text: str) -> str:  # after this no quote of any kind is left, so it is safe inside '...' as well
            text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;").replace("'", "&apos;")
            # PowerShell also ends a '...' string at ‘ ’ ‚ ‛: "Bob’s" would cut the script there and run the rest
            return text.translate({c: f"&#{c};" for c in (0x2018, 0x2019, 0x201A, 0x201B)})
        audio = "" if sound else '<audio silent="true"/>'
        script = (
            "$null=[Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime];"
            "$null=[Windows.Data.Xml.Dom.XmlDocument,Windows.Data.Xml.Dom.XmlDocument,ContentType=WindowsRuntime];"
            "$x=New-Object Windows.Data.Xml.Dom.XmlDocument;"
            f"$x.LoadXml('<toast><visual><binding template=\"ToastGeneric\"><text>{xml(title)}</text><text>{xml(body)}</text>"
            f"</binding></visual>{audio}</toast>');"
            "$n=[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
            "'{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe');"
            "if([int]$n.Setting -eq 0){$n.Show((New-Object Windows.UI.Notifications.ToastNotification $x))};"
            "[Console]::Out.Write([int]$n.Setting)")
        import base64
        exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
        # Windows PowerShell 5.1 on purpose (version 7 cannot load these classes); encoded so that Chinese text survives
        return [exe if os.path.isfile(exe) else "powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
                "-EncodedCommand", base64.b64encode(script.encode("utf-16-le")).decode("ascii")]
    if platform == "darwin":
        def quote(text: str) -> str:
            return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'
        return ["osascript", "-e", f"display notification {quote(body)} with title {quote(title)}" + (' sound name "Glass"' if sound else "")]
    import shutil
    return ["notify-send", "--", title, body] if shutil.which("notify-send") else []


def _launch(argv: list[str], timeout: float = TIMEOUT_S) -> tuple[int, str]:
    """Run the notification command without a console window. (Tests replace this, so no real notification shows.)"""
    import subprocess
    done = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return done.returncode, done.stdout.decode("utf-8", "replace")


def _beep() -> None:
    """A sound, for when no notification can be shown."""
    try:
        if sys.platform == "win32":
            import winsound
            winsound.MessageBeep()
        elif sys.platform == "darwin":
            _launch(["afplay", "/System/Library/Sounds/Glass.aiff"], 5)
        else:
            with open("/dev/tty", "w") as tty:
                tty.write("\a")
    except Exception:
        pass


def _desktop(title: str, body: str, sound: bool = True) -> dict:
    """Show a notification on this computer; fall back to a sound. Never raises."""
    t = _t()
    why = ""
    try:
        argv = _desktop_command(title, body, sound)
        if not argv:
            why = t["nodesk"]
        else:
            code, out = _launch(argv)
            if code != 0:
                why = t["deskfail"]
            elif argv[0].lower().endswith("powershell.exe") and out.strip() not in ("", "0"):
                why = t["deskoff"]  # Windows shows nothing and reports no error when notifications are off
    except Exception:
        why = t["deskfail"]
    if why and sound:
        _beep()
    return {"ok": not why, "why": why or t["sent"]}


def _push(title: str, body: str, names: list[str], desktop: bool, sound: bool, chans: dict | None = None) -> dict:
    """Send to the computer and to the named phone channels at the same time: {channel: {"ok", "why"}}."""
    chans = _channels() if chans is None else chans
    title, body = _clean(title, 120).replace("\n", " "), _clean(body, 1500)
    jobs = [("desktop", lambda: _desktop(title, body, sound))] if desktop else []
    jobs += [(name, lambda name=name: _send_one(name, chans[name], title, body)) for name in names]
    out: dict = {}
    if len(jobs) == 1:
        out[jobs[0][0]] = jobs[0][1]()
    elif jobs:
        import threading

        def work(name: str, job) -> None:
            out[name] = job()
        threads = [threading.Thread(target=work, args=job, daemon=True) for job in jobs]
        for thread in threads:
            thread.start()
        deadline = time.monotonic() + TIMEOUT_S + 6
        for thread in threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        for name, _ in jobs:
            out.setdefault(name, {"ok": False, "why": _t()["net"]})
    return {name: out[name] for name, _ in jobs}


# ---------------------------------------------------------------- what was already said (.dashboard/notify_state.json)

class _Busy(Exception):
    """Another process holds the state for longer than we are willing to wait."""


class _State:
    """The state file, read and written under a lock: hooks run at the same time.
    Creating the lock file is the atomic step, as in savepoint.py."""

    def __enter__(self) -> dict:
        self.folder = ROOT / ".dashboard"
        self.folder.mkdir(exist_ok=True)
        lock, deadline = self.folder / LOCK, time.monotonic() + LOCK_WAIT_S
        while True:
            try:
                os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                break
            except FileExistsError:
                try:
                    if time.time() - os.stat(lock).st_mtime > LOCK_STALE_S:
                        os.unlink(lock)  # left behind by a process that was killed
                        continue
                except OSError:
                    pass
            except PermissionError:  # Windows says this while another process is just removing its lock
                pass
            if time.monotonic() > deadline:
                raise _Busy()
            time.sleep(0.02)
        try:
            data = json.loads((self.folder / STATE).read_text(encoding="utf-8"))
        except Exception:  # missing, truncated, or nested too deep to read: start afresh rather than stop for good
            data = {}
        try:
            self.data = _heal(data, _now())
        except BaseException:
            self._unlock()
            raise
        return self.data

    def _unlock(self) -> None:
        try:
            os.unlink(self.folder / LOCK)
        except OSError:
            pass

    def __exit__(self, kind, error, tb) -> bool:
        tmp = self.folder / f".{STATE}.{os.getpid()}.{threading.get_ident()}.tmp"
        try:
            if kind is None:
                tmp.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")
                _tool("team_config").replace(tmp, self.folder / STATE)
                marker = self.folder / PENDING  # lets on_hook see, without reading anything, that a click is awaited
                if self.data["waiting"]:
                    marker.touch()
                else:
                    marker.unlink(missing_ok=True)
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            self._unlock()
        return False


def _heal(data: object, now: float) -> dict:
    """The state as this version expects it. A damaged entry is dropped instead of breaking every later look.
    A time in the future means the clock was set back: a start time then counts as now, and a "last sent" time
    that would hold messages back (cooldowns, the gap between run summaries) is forgotten."""
    data = data if isinstance(data, dict) else {}

    def past(value: object) -> float:
        return min(_num(value, now), now)

    def text(row: dict, *keys: str) -> bool:
        return all(isinstance(row.get(k), str) for k in keys)

    def pairs(key: str):
        return data[key].items() if isinstance(data.get(key), dict) else ()

    def rows(key: str):
        return [row for row in data[key] if isinstance(row, dict)] if isinstance(data.get(key), list) else []
    out: dict = {"gates": {}, "waiting": {}, "cool": {}, "runs": [], "held": []}
    for n, gate in pairs("gates"):
        if isinstance(gate, dict) and str(n).isdigit():
            out["gates"][str(n)] = {"n": max(0, int(_num(gate.get("n"), 0))), "on": gate.get("on") is True}
    for sid, wait in pairs("waiting"):
        if isinstance(wait, dict) and wait.get("what") in ("permission", "idle"):
            out["waiting"][str(sid)] = {"since": past(wait.get("since")), "what": wait["what"], "phone": wait.get("phone") is True}
    for key, at in pairs("cool"):
        if 0 <= _num(at, -1) <= now:
            out["cool"][str(key)] = float(at)
    for row in rows("runs"):
        if text(row, "exp", "unit") and row.get("status") in ("done", "failed", "interrupted"):
            out["runs"].append({"exp": row["exp"], "unit": row["unit"], "status": row["status"], "ts": past(row.get("ts"))})
    for row in rows("held"):
        if text(row, "kind", "key", "title", "body"):
            stamp = past(row.get("ts"))
            out["held"].append({**{k: row[k] for k in ("kind", "key", "title", "body")}, "ts": stamp if stamp > 0 else now})
    if isinstance(data.get("cut"), dict):
        out["cut"] = {str(k): _num(v, 0.0) for k, v in data["cut"].items()}
    if isinstance(data.get("day"), str):
        out["day"] = data["day"]
    out["phone_n"] = max(0, int(_num(data.get("phone_n"), 0)))
    if 0 <= _num(data.get("run_sent"), -1) <= now:
        out["run_sent"] = float(data["run_sent"])
    waiter = data.get("waiter")
    if isinstance(waiter, dict) and type(waiter.get("pid")) is int and now < _num(waiter.get("until"), 0) <= now + 3 * WAIT_STEP_S:
        out["waiter"] = {"pid": waiter["pid"], "until": float(waiter["until"])}
    return out


def _quiet(cfg: dict, now: float) -> bool:
    start, end = cfg["quiet"]
    hour = time.localtime(now).tm_hour
    return start != end and (start <= hour < end if start < end else hour >= start or hour < end)


def _quiet_end(cfg: dict, now: float) -> float:
    lt, end = time.localtime(now), cfg["quiet"][1]
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + (1 if lt.tm_hour >= end else 0), end, 0, 0, 0, 0, -1))


def _new_day(st: dict, now: float) -> None:
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    if st.get("day") != day:
        st["day"], st["phone_n"] = day, 0
    st["cool"] = {k: v for k, v in st["cool"].items() if isinstance(v, (int, float)) and now - v < 86400}


def _note(kind: str, key: str, title: str, body: str, phone: bool = True, desktop: bool = True) -> dict:
    return {"kind": kind, "key": key, "title": title, "body": body, "phone": phone, "desktop": desktop}


def _route(st: dict, cfg: dict, note: dict, now: float, ready: bool, t: dict) -> dict:
    """Decide where a message goes. "phone" becomes: send / held (quiet hours) / capped (daily limit) /
    off (switched off, or no channel) / no (not meant for the phone)."""
    note["desktop"] = bool(note["desktop"] and cfg["desktop"])
    if not note["phone"]:
        note["phone"] = "no"
    elif not ready:
        note["phone"] = "off"
    elif _quiet(cfg, now) and not note.get("late"):
        note["phone"] = "held"
        st["held"] = (st["held"] + [{"kind": note["kind"], "key": note["key"], "title": note["title"],
                                     "body": note["body"], "ts": round(now)}])[-HELD_MAX:]
    elif st.get("phone_n", 0) >= PHONE_CAP:
        note["phone"] = "capped"
    else:
        st["phone_n"] = st.get("phone_n", 0) + 1
        note["phone"] = "send"
        if st["phone_n"] == PHONE_CAP:
            note["body"] += "\n" + t["cap"].format(n=PHONE_CAP)
    return note


def _deliver(notes: list[dict], cfg: dict) -> list[dict]:
    out = []
    chans = _channels()
    for note in notes:
        note.pop("late", None)
        names = _ready(chans) if note["phone"] == "send" else []
        if not note["desktop"] and note["phone"] in ("off", "no"):
            continue  # nowhere to send it
        note["channels"] = _push(note["title"], note["body"], names, note["desktop"], cfg["sound"], chans) if names or note["desktop"] else {}
        out.append(note)
    return out


# ---------------------------------------------------------------- what happened

def _gates() -> dict[int, bool]:
    """Stage number -> whether its row in STATUS.md is at the gate (🚦 / 等待用户). Read as the dashboard reads it."""
    try:
        text = (ROOT / "STATUS.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    out = {}
    for n, _name, raw, _gate in _status_rows(text):
        done = "✅" in raw or "完成" in raw
        out[n] = not done and ("🚦" in raw or "等待" in raw or "待你" in raw)
    return out


def _status_rows(text: str) -> list[tuple[int, str, str, str]]:
    """The stage rows of STATUS.md as (number, name, state, gate), read by tools/board.py. Taken apart by hand, never
    by a pattern: one long odd line made a pattern run for minutes. Kept here too for when board.py is missing."""
    try:
        return _tool("board").status_rows(text)
    except Exception:
        pass
    rows = []
    for line in text.splitlines():
        line = line.strip()
        cells = [c.strip() for c in line[1:-1].split("|")] if len(line) > 1 and line[0] == line[-1] == "|" else []
        if len(cells) == 3 and cells[1] and re.match(r"\d\s+\S", cells[0]):
            rows.append((int(cells[0][0]), cells[0][1:].strip(), cells[1], cells[2]))
    return rows


def _waiting_kind(kind: str, message: str = "") -> str:
    """What a Notification event means: "permission", "idle" or "" (nothing for us). Types are matched exactly:
    a dialog that is already answered (elicitation_complete, elicitation_response) or a sign-in or quota note
    must not call the user back. "permission" and "idle" themselves are what on_hook passes on, and what
    dashboard_hook.py makes of a Codex approval request."""
    kind = kind.strip().lower()
    if kind:
        return WAITING_KINDS.get(kind, "")
    low = message.lower()  # an older Claude Code sends only the sentence
    if "permission" in low or "approve" in low or "批准" in message:
        return "permission"
    return "idle" if "waiting for your input" in low else ""


def _error_kind(raw: object) -> str:
    """The lead's error as one of a few fixed words. The error text itself is never passed on."""
    low = str(raw or "").lower()
    for word, kind in (("rate", "rate_limit"), ("billing", "billing"), ("credit", "billing"), ("payment", "billing"),
                       ("auth", "auth"), ("server", "server"), ("overload", "server")):
        if word in low:
            return kind
    return "other"


def _take_queue() -> list[dict]:
    """What run_event() left for us. The file is renamed first, so a unit that finishes meanwhile starts a new one."""
    folder = ROOT / ".dashboard"
    mine = folder / f"notify_queue.{os.getpid()}.jsonl"
    for _ in range(4):
        try:
            os.replace(folder / QUEUE, mine)
            break
        except FileNotFoundError:
            break
        except OSError:  # an experiment is writing to it at this moment
            time.sleep(0.05)
    out, now = [], _now()
    for path in folder.glob("notify_queue.*.jsonl"):  # also one left behind by a process that was killed
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            path.unlink()
        except OSError:
            continue
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if (isinstance(row, dict) and row.get("status") in ("done", "failed", "interrupted")  # "." and ".." are not names
                    and all(isinstance(row.get(k), str) and re.fullmatch(_NAME, row[k]) and row[k].strip(".") for k in ("exp", "unit"))):
                out.append({"exp": row["exp"], "unit": row["unit"], "status": row["status"], "ts": min(_num(row.get("ts"), now), now)})
    return out


def _interrupted() -> dict[str, float] | None:
    """Units that stopped without finishing, "exp/unit" -> their last heartbeat. None: cannot tell here."""
    try:
        savepoint = _tool("savepoint")
        if Path(savepoint.ROOT) != Path(ROOT):
            return None  # it looks at another project
        return {f"{r['exp']}/{r['unit']}": float(r.get("updated") or 0) for r in savepoint.runs() if r.get("status") == "interrupted"}
    except Exception:
        return None


def _unit_seconds(exp: str, unit: str) -> float:
    """How long a unit ran, from its state.json; 0 when unknown."""
    try:
        state = json.loads((ROOT / "experiments" / "results" / exp / unit / "state.json").read_text(encoding="utf-8"))
        active = state.get("active_seconds")  # the time really spent running, where ckpt.py records it
        if type(active) in (int, float) and 0 < active < 366 * 86400:
            return float(active)
        started, updated = float(state["started"]), float(state["updated"])
        if started < 1e9:  # missing or nonsense (before 2001): better no duration than a wrong one
            return 0.0
        seconds = updated - started
        return seconds if 0 < seconds < 366 * 86400 else 0.0
    except Exception:
        return 0.0


def _run_note(items: list[dict], cfg: dict, t: dict, name: str) -> dict:
    kinds = ("done", "failed", "interrupted")
    count = {k: sum(1 for i in items if i["status"] == k) for k in kinds}
    body = t["run_b"].format(parts=t["comma"].join(t[k].format(n=count[k]) for k in kinds if count[k]))
    took = _unit_seconds(items[0]["exp"], items[0]["unit"]) if len(items) == 1 else 0.0
    if took >= 1:
        body += t["run_dur"].format(dur=_dur(took, t))
    bad = count["failed"] + count["interrupted"]
    if bad:
        body += t["run_fix"]
    if cfg["detail"]:  # only when the user asked for it: names of experiments say something about the research
        for k in kinds:
            names = [f"{i['exp']}/{i['unit']}" for i in items if i["status"] == k]
            if names:
                body += "\n" + t[k + "_l"] + t["sep"] + ", ".join(names[:5]) + (" …" if len(names) > 5 else "")
    return _note("run", f"run:{len(items)}", name + t["sep"] + t["run_bad_t" if bad else "run_t"], body)


def _gate_text(n: int, t: dict, name: str) -> tuple[str, str]:
    """Title and body for stage n at its gate. They name the gate, as the guides and /next do (stage 4 has no gate,
    so stages 5 and 6 stop at gates 4 and 5), and say how to answer: in the lead's program, not in the message."""
    stage, g = t["stages"][n] if 0 <= n < len(t["stages"]) else "", GATES.get(n)
    how = t["gate_how"].format(**_lead_how())
    if g is None:  # a stage without a gate that was marked 🚦 all the same
        return name + t["sep"] + t["gate_t0"], t["gate_b0"].format(n=n, name=stage) + how
    return name + t["sep"] + t["gate_t"].format(g=g), t["gate_b"].format(n=n, name=stage, g=g) + how


def _lead_how() -> dict:
    """Where the user answers a gate and how /next is typed there: the lead in team.json runs in Claude Code,
    Codex CLI or Antigravity CLI, and Codex calls the command as a skill, $next."""
    lead, via = "claude", "Claude Code"
    try:
        tc = _tool("team_config")
        lead = tc.load().get("lead") or "claude"
        via = tc.LEADS[lead]["via"]
    except Exception:  # an unreadable team.json or an unknown lead: the default, as everywhere else
        lead, via = "claude", "Claude Code"
    return {"via": via, "cmd": ("$" if lead == "codex" else "/") + "next"}


def _plan(st: dict, cfg: dict, now: float, ready: bool, event: str, session: str, kind: str, error: str,
          gates: dict[int, bool], cut: dict[str, float] | None) -> list[dict]:
    """Bring the state up to date with what happened and return the messages that are due now. `gates` and `cut`
    are what _gates() and _interrupted() saw: they are read before the lock is taken, as they can be slow."""
    t, on = TEXT[cfg["language"]], cfg["events"]
    name, notes = cfg["nickname"], []

    def title(key: str) -> str:
        return name + t["sep"] + t[key]

    # the lead moved on, so it is no longer waiting for a click ("-": a wait without a session, any activity answers it)
    if event in CLEARS or not on["permission"]:
        gone = [s for s in st["waiting"] if not session or s in (session, "-") or event not in CLEARS]
        for s in gone:
            del st["waiting"][s]
        st["held"] = [h for h in st["held"] if h.get("key") not in {f"wait:{s}" for s in gone}]
    # a wait that nobody answered for an hour (the window was closed): forget it, or every tool use starts a process
    for s in [s for s, w in st["waiting"].items() if now - w["since"] >= WAIT_FORGET_S]:
        del st["waiting"][s]

    # gates: one message each time a stage row turns to 🚦; armed again once the row has left it
    for n, waiting in sorted(gates.items()):
        gate = st["gates"].setdefault(str(n), {"n": 0, "on": False})
        if waiting and not gate.get("on"):
            gate.update(n=int(gate.get("n", 0)) + 1, on=True)
            if on["gate"]:
                notes.append(_note("gate", f"gate:{n}:{gate['n']}", *_gate_text(n, t, name)))
        elif not waiting and gate.get("on"):
            gate["on"] = False
            st["held"] = [h for h in st["held"] if not str(h.get("key", "")).startswith(f"gate:{n}:")]

    # a permission is wanted, or the lead sits idle: the computer now, the phone only if nobody comes
    what = _waiting_kind(kind) if event == "Notification" and on["permission"] else ""
    at_gate = any(g.get("on") for g in st["gates"].values())
    sid = session or "-"
    if what and sid not in st["waiting"] and not (what == "idle" and at_gate) \
            and now - st["cool"].get(f"{what}:{sid}", 0) >= PERM_COOLDOWN_S:
        st["waiting"][sid] = {"since": now, "what": what, "phone": False}
        st["cool"][f"{what}:{sid}"] = now
        notes.append(_note("permission", f"wait:{sid}", title("perm_t" if what == "permission" else "idle_t"),
                           t["perm_b" if what == "permission" else "idle_b"], phone=False))
    for s, w in st["waiting"].items():
        if not w.get("phone") and now - w.get("since", now) >= PERM_DELAY_S:
            w["phone"] = True
            late = w.get("what") == "permission"
            notes.append(_note("permission", f"wait:{s}", title("perm_t" if late else "idle_t"),
                               t["perm_late" if late else "idle_late"].format(dur=_dur(now - w["since"], t)), desktop=False))

    # the lead stopped on an error
    if event == "StopFailure" and on["lead_error"]:
        why = _error_kind(error)
        if now - st["cool"].get(f"err:{why}", 0) >= ERROR_COOLDOWN_S:
            st["cool"][f"err:{why}"] = now
            notes.append(_note("lead_error", f"lead_error:{why}", title("err_t"), t["err_b"].format(why=t[why])))

    # experiments: finished and failed units come from run_event(), interrupted ones from the run records
    fresh = _take_queue()
    if cut is not None:
        if isinstance(st.get("cut"), dict):  # the first look only takes note: old interruptions are not news
            fresh += [{"exp": k.split("/", 1)[0], "unit": k.split("/", 1)[-1], "status": "interrupted", "ts": now}
                      for k, beat in cut.items() if st["cut"].get(k) != beat]
        st["cut"] = cut
    have = {(i.get("exp"), i.get("unit"), i.get("status")) for i in st["runs"]}
    for item in fresh:
        if (item["exp"], item["unit"], item["status"]) not in have:
            have.add((item["exp"], item["unit"], item["status"]))
            st["runs"].append(item)
    if not on["run"]:
        st["runs"] = []
    st["runs"] = st["runs"][-500:]
    if st["runs"] and now >= _runs_due(st):
        notes.append(_run_note(st["runs"], cfg, t, name))
        st["runs"], st["run_sent"] = [], now

    # quiet hours are over: what was held goes out as one message
    if st["held"] and not _quiet(cfg, now):
        held, st["held"] = st["held"], []
        if len(held) == 1:
            notes.append({**_note(held[0]["kind"], held[0]["key"], held[0]["title"], held[0]["body"], desktop=False), "late": True})
        else:
            lines = [time.strftime("%H:%M ", time.localtime(h["ts"])) + str(h["body"]).replace("\n", " ") for h in held[:HELD_LINES]]
            if len(held) > HELD_LINES:
                lines.append(t["more"].format(n=len(held) - HELD_LINES))
            notes.append({**_note("digest", "digest", name + t["sep"] + t["digest_t"].format(n=len(held)), "\n".join(lines),
                                  desktop=False), "late": True})
    return [_route(st, cfg, note, now, ready, t) for note in notes]


def _runs_due(st: dict) -> float:
    first = min(float(i.get("ts", 0)) for i in st["runs"])
    return max(first + RUN_MERGE_S, float(st.get("run_sent", 0)) + RUN_GAP_S)


def _next_due(st: dict, cfg: dict, now: float, ready: bool) -> float | None:
    """When the next message becomes due without anything new happening; None when nothing is waiting."""
    due = []
    if ready:
        due += [w.get("since", now) + PERM_DELAY_S for w in st["waiting"].values() if not w.get("phone")]
        if st["held"]:
            due.append(_quiet_end(cfg, now) if _quiet(cfg, now) else now)
    if st["runs"] and (ready or cfg["desktop"]):
        due.append(_runs_due(st))
    return min(due) if due else None


def check(event: str = "", session: str = "", kind: str = "", error: str = "") -> list[dict]:
    """Look at the project now and send what is due. `event` is the hook event that prompted the look ("" for a
    plain look, as the dashboard does). Returns one dict per message: kind, key, title, body, desktop (bool),
    phone ("send" / "held" / "capped" / "off" / "no") and channels ({channel: {"ok", "why"}}).
    Never raises: when anything is wrong it sends nothing and returns []."""
    try:
        cfg, now = settings(), _now()
        ready = cfg["phone"] and bool(_ready())
        gates = _gates()  # read before taking the lock: other hooks wait for it only briefly
        cut = _interrupted() if str(event) not in ("PreToolUse", "UserPromptSubmit") else None
        with _State() as st:
            _new_day(st, now)
            notes = _plan(st, cfg, now, ready, str(event), str(session)[:80], str(kind), str(error), gates, cut)
        return _deliver(notes, cfg)
    except Exception:
        return []


def send(kind: str, title: str, body: str, phone: bool = True, desktop: bool = True) -> dict:
    """Send one message under the usual rules (the project's switches, quiet hours, the daily limit).
    Returns the same kind of dict as check() gives per message. Never raises."""
    note = _note(str(kind), f"{kind}:direct", _clean(title, 120), _clean(body, 1000), phone, desktop)
    try:
        cfg, now = settings(), _now()
        ready = cfg["phone"] and bool(_ready())
        if cfg["events"].get(note["kind"]) is False:  # the user switched this kind of news off
            return {**note, "phone": "off", "desktop": False, "channels": {}}
        try:
            with _State() as st:
                _new_day(st, now)
                _route(st, cfg, note, now, ready, TEXT[cfg["language"]])
        except (_Busy, OSError):  # no state to count in: send all the same, but never wake anybody
            note["desktop"] = bool(desktop and cfg["desktop"])
            note["phone"] = "send" if phone and ready and not _quiet(cfg, now) else "off" if phone else "no"
        return _deliver([note], cfg)[0]
    except Exception:
        return {**note, "phone": "off", "desktop": False, "channels": {}}


def test() -> dict:
    """Send a test message to the computer (if switched on) and to every phone channel that is switched on,
    whatever the hour. Returns {channel: {"ok": bool, "why": plain sentence}}."""
    cfg = settings()
    t, chans = TEXT[cfg["language"]], _channels()
    out = _push(cfg["nickname"] + t["sep"] + t["test_t"], t["test_b"], _ready(chans), cfg["desktop"], cfg["sound"], chans)
    for name, ch in chans.items():
        if ch["enabled"] and name not in out:
            out[name] = {"ok": False, "why": t["unset"]}
    return out


# ---------------------------------------------------------------- called by the hook and by experiments

def _spawn(args: list[str]) -> None:
    """Start `python tools/notify.py ...` as a process of its own: no window, nothing to wait for."""
    import subprocess
    cmd = [sys.executable or "python", str(Path(__file__).resolve()), *args]
    quiet = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
             "cwd": str(ROOT), "close_fds": True}
    if os.name == "nt":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        try:  # leave the job of the program that started the hook, so we outlive it
            subprocess.Popen(cmd, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **quiet)
        except OSError:
            subprocess.Popen(cmd, creationflags=flags, **quiet)
    else:
        subprocess.Popen(cmd, start_new_session=True, **quiet)


def _ours(module: str) -> bool:
    """Whether the calling script works on the same project as we do. It does not when a test has pointed it at a
    throw-away folder, or when CKPT_ROOT sends the results elsewhere: then nothing here is ours to report."""
    other = getattr(sys.modules.get(module), "ROOT", None)
    return other is None or Path(other) == Path(ROOT)


def on_hook(ev: dict) -> None:
    """Called by dashboard_hook.py with every event it recorded. Only decides whether the event could matter and,
    if so, starts the background check. Returns at once and never raises."""
    try:
        if not _ours("dashboard_hook"):
            return
        name = str(ev.get("event") or ev.get("hook_event_name") or "")
        session = "".join(c for c in str(ev.get("session") or ev.get("session_id") or "")[:80] if c.isprintable())
        args = ["check", "--wait", f"--event={name}", f"--session={session}"]
        if name == "Notification":
            kind = _waiting_kind(str(ev.get("kind") or ev.get("notification_type") or ""), str(ev.get("message") or ""))
            if not kind:
                return
            args.append(f"--kind={kind}")
        elif name in ("PreToolUse", "UserPromptSubmit"):  # the common case: nothing to do unless a click was awaited
            if not os.path.exists(ROOT / ".dashboard" / PENDING):
                return
        elif name == "StopFailure":
            args.append(f"--error={_error_kind(ev.get('error'))}")
        elif name not in ("Stop", "SessionEnd"):
            return
        _spawn(args)
    except Exception:
        pass  # telling the user must never get in the way of the work


_EVENT_SEQ = itertools.count()


def run_event(exp: str, unit: str, status: str) -> None:
    """Called by experiment code when a unit is "done" or "failed". Writes one small file and returns; never raises.
    One file per event, because units that run in parallel finish together, and lines that several processes
    append to one file at the same moment get lost on Windows."""
    try:
        if status not in ("done", "failed", "interrupted") or not _ours("ckpt"):
            return
        folder = ROOT / ".dashboard"
        folder.mkdir(exist_ok=True)
        stamp = time.time_ns()
        # the sequence number keeps two events of one thread apart when the clock has not moved between them
        # (Windows' clock can stand still for milliseconds): the second would otherwise replace the first
        name = f"notify_queue.ev-{stamp:020d}-{os.getpid()}-{threading.get_ident()}-{next(_EVENT_SEQ):08d}.jsonl"
        tmp = folder / f".{name}.tmp"
        try:
            tmp.write_text(json.dumps({"ts": round(_now(), 2), "exp": str(exp)[:120], "unit": str(unit)[:120],
                                       "status": status}, ensure_ascii=False) + "\n", encoding="utf-8")
            _tool("team_config").replace(tmp, folder / name)  # appears whole, never half written
        finally:
            tmp.unlink(missing_ok=True)
        # the oldest event still waiting started a check, unless that was long ago (its process must have died)
        waiting = sorted(p.name for p in folder.glob("notify_queue.ev-*.jsonl"))
        first = re.match(r"notify_queue\.ev-(\d{20})-", waiting[0]) if waiting else None
        if not first or waiting[0] == name or stamp - int(first.group(1)) > 10 * 10**9:
            _spawn(["check", "--wait", "--event=run"])
    except Exception:
        pass


def _wait(limit: float = WAIT_MAX_S) -> None:
    """Stay around until what is waiting has gone out: the phone message for a permission nobody answered,
    the summary of finished experiment units, the messages held during quiet hours. One process at a time."""
    me, start, late = os.getpid(), _now(), 0
    try:
        while _now() - start < limit and late < 5:
            cfg, now = settings(), _now()
            ready = cfg["phone"] and bool(_ready())
            try:
                with _State() as st:
                    other = st.get("waiter") if isinstance(st.get("waiter"), dict) else {}
                    if other.get("pid") != me and other.get("until", 0) > now:
                        return  # another process is already waiting
                    due = _next_due(st, cfg, now, ready)
                    if due is None:
                        st.pop("waiter", None)
                        return
                    st["waiter"] = {"pid": me, "until": now + 3 * WAIT_STEP_S}
            except _Busy:
                due = now  # somebody else is writing just now: look again in a moment
            late = late + 1 if due <= now else 0
            _sleep(min(max(due - now, 1.0), WAIT_STEP_S))
            if _now() >= due:
                check()
    except Exception:
        pass


# ---------------------------------------------------------------- command line

def _status_text() -> str:
    cfg = settings()
    t, m = TEXT[cfg["language"]], masked()

    def sw(value: bool) -> str:
        return t["on"] if value else t["is_off"]
    quiet = t["s_none"] if cfg["quiet"][0] == cfg["quiet"][1] else f"{cfg['quiet'][0]:02d}:00-{cfg['quiet'][1]:02d}:00"
    lines = [t["s_project"],
             f"  {t['s_desktop']}{t['sep']}{sw(cfg['desktop'])}   {t['s_phone']}{t['sep']}{sw(cfg['phone'])}   "
             f"{t['s_sound']}{t['sep']}{sw(cfg['sound'])}   {t['s_quiet']}{t['sep']}{quiet}",
             f"  {t['s_events']}{t['sep']}" + " / ".join(f"{t['e_' + e]} {sw(cfg['events'][e])}" for e in EVENTS),
             f"  {t['s_name']}{t['sep']}{cfg['nickname']}   {t['s_detail']}{t['sep']}{t['yes'] if cfg['detail'] else t['no']}",
             t["s_channels"]]
    for name in MAIN:
        filled = f"{t['set']} ({m[name]['hint']})" if m[name]["configured"] else t["not_set"]
        lines.append(f"  {name:<9}{sw(m[name]['enabled'])}{t['comma']}{filled}")
    problem = _read_config()[1]
    if problem:
        lines.append(t[problem])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    import argparse
    for stream in (sys.stdout, sys.stderr):  # the messages may be Chinese; a Windows pipe is often not UTF-8
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="print the result as JSON")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", parents=[common], help="what is switched on, which channels are set up")
    sub.add_parser("test", parents=[common], help="send a test message to every channel that is on")
    sub.add_parser("topic", parents=[common], help="print a fresh random ntfy topic")
    p = sub.add_parser("check", parents=[common], help="look now and send whatever is due")
    p.add_argument("--event", default="")
    p.add_argument("--session", default="")
    p.add_argument("--kind", default="")
    p.add_argument("--error", default="")
    p.add_argument("--wait", action="store_true", help="stay in the background until what is waiting has gone out")
    p = sub.add_parser("send", parents=[common], help="send one message of your own")
    p.add_argument("title")
    p.add_argument("body")
    p.add_argument("--kind", default="other")
    p.add_argument("--no-phone", action="store_true")
    p.add_argument("--no-desktop", action="store_true")
    args = ap.parse_args(argv)
    t = _t()

    def show(result: object, text: str) -> None:
        print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else text)

    if args.cmd == "status":
        show({"settings": settings(), "channels": masked()}, _status_text())
        return 0
    if args.cmd == "topic":
        topic = new_topic()
        show({"topic": topic}, f"{t['topic']}\n{topic}")
        return 0
    if args.cmd == "test":
        result = test()
        lines = [f"{t['desktop'] if name == 'desktop' else name}{t['sep']}{r['why']}" for name, r in result.items()]
        if not settings()["phone"]:
            lines.append(t["phone_off"])
        show(result, "\n".join(lines) or t["nothing"])
        return 0 if all(r["ok"] for r in result.values()) else 1
    if args.cmd == "send":
        results = [send(args.kind, args.title, args.body, phone=not args.no_phone, desktop=not args.no_desktop)]
    else:
        if args.event == "run":
            _sleep(RUN_SETTLE_S)  # units that finish together are picked up together
        results = check(args.event, args.session, args.kind, args.error)
    lines = []
    for r in results:
        lines += [f"{t['desktop'] if name == 'desktop' else name}{t['sep']}{c['why']}" for name, c in r["channels"].items()]
        if r["phone"] in ("held", "capped"):
            lines.append(t[r["phone"]])
    # only what reached the computer or a phone counts: a message held for quiet hours or over the daily limit did not go out
    went = sum(1 for r in results if any(c.get("ok") for c in r["channels"].values()))
    head = t["n_sent"].format(n=went) if went else t["none_sent"]
    show(results, "\n".join([head] + lines) if results else t["nothing"])
    if args.cmd == "check" and args.wait:  # in the background: say what went out first, then stay for what is due
        try:
            sys.stdout.flush()
        except Exception:
            pass
        _wait()
        return 0
    return 0 if all(c["ok"] for r in results for c in r["channels"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())

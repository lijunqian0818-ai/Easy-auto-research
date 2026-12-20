#!/usr/bin/env python3
"""Record what the team is doing, for the dashboard.

Claude Code runs this script on its own events (a tool is about to run, a subagent
started or stopped, the lead finished a turn, ...) and passes the event as JSON on stdin.
The script appends one compact line per event to .dashboard/events.jsonl.

The same script serves other leads: `--host codex` says the event comes from Codex CLI,
whose events have the same shape with a few different tool names (see `from_codex`).

It only records (and, when the lead finishes a turn, lets tools/ledger.py note a stage change and
tools/notify.py tell you about a gate). It never blocks or changes anything, and it always exits 0.
An empty stdin is no event and records nothing (see the hook command in .claude/settings.json).
What it does NOT store: the text you type, file contents, or full command lines.
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = ROOT / ".dashboard"
LOG = LOG_DIR / "events.jsonl"
MAX_BYTES = 8 * 1024 * 1024  # start a fresh file past 8 MB (the old one is kept as events.old.jsonl)


def clip(value, n: int) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def target_of(tool: str, inp: dict) -> str:
    """A short, human-readable hint of what a tool call is working on."""
    if not isinstance(inp, dict):
        return ""
    for key in ("file_path", "path", "notebook_path"):
        if inp.get(key):
            p = str(inp[key]).replace("\\", "/")
            root = str(ROOT).replace("\\", "/")
            return clip(p[len(root) + 1:] if p.lower().startswith(root.lower() + "/") else p, 120)
    if tool in ("Bash", "PowerShell"):
        # the human-readable description if there is one, otherwise only the program name
        return clip(first(inp, "description") or program_of(inp.get("command")), 100)
    if tool in ("WebSearch",):
        return clip(inp.get("query"), 100)
    if tool in ("WebFetch",):
        return clip(inp.get("url"), 100)
    if tool in ("Grep", "Glob"):
        return clip(inp.get("pattern"), 80)
    if tool == "Skill":
        return clip(inp.get("skill"), 80)
    return ""


PROGRAM = re.compile(r"[A-Za-z0-9_.+-]{1,60}")
SETTERS = {"env", "export", "set", "setx"}


def program_of(command) -> str:
    """Only the name of the program a command line runs, never its arguments.

    A line can start by setting a variable (`HF_TOKEN=hf_x python train.py`, `$env:KEY='x'; python ...`,
    `export KEY=x && ...`), so variable settings are skipped, whole parts of the line that only set one are
    skipped, and the name is kept only when it looks like a program name. Anything else gives "".
    """
    if isinstance(command, (list, tuple)):  # some leads send the command as a list of words
        command = " ".join(str(w) for w in command)
    for part in re.split(r"&&|\|\||[;|\n]", str(command or "")):
        words = part.split()
        if words and words[0].lower().startswith("$env:"):
            continue  # PowerShell: `$env:KEY = 'value'` sets a variable, with or without spaces around "="
        while words and ("=" in words[0] or words[0].lower() in SETTERS or words[0] == "&"):
            words.pop(0)
        if not words:
            continue
        rest = " ".join(words)
        end = rest.find(rest[0], 1) if rest[0] in "\"'" else -1  # a quoted program path may hold spaces
        name = (rest[1:end] if end > 0 else words[0]).replace("\\", "/").rsplit("/", 1)[-1]
        return name if PROGRAM.fullmatch(name) else ""
    return ""


def first(inp: dict, *keys: str) -> str:
    for key in keys:
        if isinstance(inp.get(key), str) and inp[key].strip():
            return inp[key]
    return ""


def from_codex(data: dict) -> None:
    """Rewrite a Codex CLI event in place so the rest of this script can treat it like a Claude Code one."""
    inp = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    tool = data.get("tool_name") or ""
    if data.get("agent_type"):  # Codex agent names use "_" where the team's names use "-"
        data["agent_type"] = str(data["agent_type"]).replace("_", "-")
    if data.get("hook_event_name") == "PermissionRequest":
        data["hook_event_name"] = "Notification"
        # the description if there is one, otherwise only the program's name: never the command line itself
        data["message"] = f"Codex 在等你批准：{tool} {first(inp, 'description') or program_of(inp.get('command'))}".rstrip()
        data["notification_type"] = "permission"
        data.pop("tool_name", None)
    elif tool.endswith("spawn_agent"):  # seen as "collaborationspawn_agent" (Codex CLI 0.171)
        # The message to the agent arrives encrypted, so the only readable label is task_name.
        data["tool_name"] = "Agent"
        data["tool_input"] = {"subagent_type": first(inp, "agent_type").replace("_", "-") or "default",
                              "description": first(inp, "task_name").replace("_", " "), "prompt": "", "run_in_background": True}
    elif tool.endswith("wait_agent"):
        data["tool_name"] = "WaitAgent"
    elif tool == "apply_patch":
        files = [l.split(":", 1)[1].strip() for l in str(inp.get("command", "")).splitlines()
                 if l.startswith(("*** Update File:", "*** Add File:", "*** Delete File:"))]
        data["tool_name"] = "Edit"
        data["tool_input"] = {"file_path": files[0] + (f" 等 {len(files)} 个文件" if len(files) > 1 else "")} if files else {}


AGY_TOOLS = {"run_command": "Bash", "read_file": "Read", "write_file": "Write", "edit_file": "Edit",
             "search_web": "WebSearch", "send_message": "SubagentHandback"}


def from_agy(data: dict) -> list[dict]:
    """Turn one Antigravity event (camelCase, see antigravity.google/docs/hooks) into Claude-Code-shaped ones.

    Shapes checked against Antigravity CLI 1.6.1. It has no events for a subagent starting or
    stopping. A subagent is recognised by its conversationId differing from rootConversationId;
    the dashboard treats the first event it sees from such a conversation as that subagent's start.
    """
    name = data.get("hookEventName") or ""
    conv = str(data.get("conversationId") or "")
    root = str(data.get("rootConversationId") or conv)
    base = {"session_id": root}
    if conv and conv != root:
        base["agent_id"] = conv
    call = data.get("toolCall") if isinstance(data.get("toolCall"), dict) else {}
    args = call.get("args") if isinstance(call.get("args"), dict) else {}
    tool = str(call.get("name") or "")

    if name == "PreInvocation":  # the model is about to be called: the lead (or a subagent) is working
        return [] if "agent_id" in base else [{**base, "hook_event_name": "UserPromptSubmit"}]
    if name == "Stop":
        if "agent_id" in base:
            return [{**base, "hook_event_name": "SubagentStop"}]
        # the lead also "stops" while its subagents are still working; only the last stop means it is your turn
        return [{**base, "hook_event_name": "Stop"}] if data.get("fullyIdle", True) else []
    if name not in ("PreToolUse", "PostToolUse"):
        return [{**base, "hook_event_name": name}]

    out = {**base, "hook_event_name": name, "tool_use_id": call.get("id"), "tool_name": AGY_TOOLS.get(tool, tool)}
    if name == "PostToolUse" and data.get("error"):
        out["hook_event_name"], out["error"] = "PostToolUseFailure", data["error"]
    if tool == "invoke_subagent":  # one call can start several subagents: one dashboard task each
        several = args.get("Subagents")  # seen flat (Prompt, Role, TypeName) for one; documented as a list
        specs = [s for s in several if isinstance(s, dict)] if isinstance(several, list) and several else [args]
        return [{**out, "tool_use_id": f"{call.get('id')}#{i}", "tool_name": "Agent",
                 "tool_input": {"subagent_type": first(s, "TypeName") or "subagent", "description": first(s, "Role"),
                                "prompt": first(s, "Prompt"), "run_in_background": True}}
                for i, s in enumerate(specs)]
    if tool == "run_command":
        out["tool_input"] = {"description": first(args, "toolSummary"), "command": first(args, "CommandLine")}
    elif tool in ("read_file", "write_file", "edit_file"):
        out["tool_input"] = {"file_path": first(args, "Path")}
    elif tool == "search_web":
        out["tool_input"] = {"query": first(args, "query")}
    elif tool == "send_message":
        out["tool_input"] = {"message": first(args, "Message")}
    return [out]


def main() -> None:
    # read bytes and decode as UTF-8 ourselves: on Chinese Windows the default would be GBK
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    if not raw.strip():
        # No event. The hook command in .claude/settings.json runs `python ...; python3 ...` so that it works in
        # Git Bash, PowerShell and sh alike; when both exist, the first one has already read (and answered) the event.
        return
    host = sys.argv[sys.argv.index("--host") + 1] if "--host" in sys.argv[:-1] else "claude"
    if host == "agy":
        print("{}")  # Antigravity reads a JSON decision from stdout; an empty one means "carry on"
    data = json.loads(raw)
    if not isinstance(data, dict):
        return
    if (LOG_DIR / "raw_capture").exists():
        # Debugging aid for adapting a new lead: while a file named .dashboard/raw_capture exists, the
        # events are also kept exactly as received, INCLUDING prompt text. Delete both files afterwards.
        with (LOG_DIR / "raw_events.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"host": host, "data": data}, ensure_ascii=False) + "\n")
    if host == "codex":
        from_codex(data)
    for one in (from_agy(data) if host == "agy" else [data]):
        record(one, host)


def record(data: dict, host: str) -> None:
    name = data.get("hook_event_name") or ""
    tool = data.get("tool_name") or ""
    inp = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}

    ev = {"ts": round(time.time(), 2), "event": name, "session": clip(data.get("session_id"), 40)}
    if host != "claude":
        ev["host"] = host
    for key in ("agent_id", "agent_type", "tool_use_id"):
        if data.get(key):
            ev[key] = clip(data[key], 80)
    if tool:
        ev["tool"] = tool
        ev["target"] = target_of(tool, inp)
    if tool in ("Agent", "Task"):
        ev["subagent_type"] = clip(inp.get("subagent_type") or "general-purpose", 60)
        ev["description"] = clip(inp.get("description"), 120)
        ev["task"] = clip(inp.get("prompt"), 600)
        ev["background"] = bool(inp.get("run_in_background"))
    if tool == "SubagentHandback":
        # a subagent handing its final report back to the lead: keep a short excerpt as its result
        texts = [v for v in inp.values() if isinstance(v, str)]
        ev["handback"] = clip(max(texts, key=len) if texts else "", 600)
    if tool == "Skill":
        ev["skill"] = clip(inp.get("skill"), 80)
        ev["skill_args"] = clip(inp.get("args"), 200)
    if name == "SubagentStop":
        ev["result"] = clip(data.get("last_assistant_message"), 600)
    if name == "Notification":
        ev["message"] = clip(data.get("message"), 200)
        ev["kind"] = clip(data.get("notification_type"), 60)
    if name in ("PostToolUseFailure", "StopFailure"):  # StopFailure: the lead stopped on an error such as rate_limit
        ev["error"] = clip(data.get("error"), 300)
    if name == "SessionEnd":
        ev["reason"] = clip(data.get("reason"), 60)

    LOG_DIR.mkdir(exist_ok=True)
    try:
        if LOG.exists() and LOG.stat().st_size > MAX_BYTES:
            LOG.replace(LOG_DIR / "events.old.jsonl")
    except OSError:
        pass
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    tell_user(ev)
    if name == "Stop":
        note_stage()


def note_stage() -> None:
    """At the end of each of the lead's turns, let tools/ledger.py note when STATUS.md moved to another stage, so
    usage is split by stage even when the dashboard is never opened. It only compares STATUS.md with the last
    line of a tiny file (a few milliseconds), and whatever goes wrong there is not this script's problem."""
    try:
        import ledger  # only here: a project without it, or one that fails to import, must still record
        if Path(ledger.ROOT).resolve() == Path(ROOT).resolve():  # not when a test points this script elsewhere
            ledger.mark_stage()
    except Exception:
        pass


def tell_user(ev: dict) -> None:
    """Let tools/notify.py see the event: it tells the user when a gate, a permission or an error is waiting.
    It returns at once (anything it sends goes out from a background process), and whatever goes wrong
    there, or a project without that file, is not this script's problem."""
    try:
        import notify  # only here: a hook that fails to import it must still record
        notify.on_hook(ev)
    except Exception:
        pass


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass  # recording must never get in the way of the work
    sys.exit(0)

"""Tests for tools/ledger.py. Standard library only, no network, nothing outside a temp folder:
the three tools' record folders are built by hand with the structures they really have.

    python -m unittest tests.test_ledger -v
"""
from __future__ import annotations

import contextlib
import io
import json
import re
import shutil
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import ask_reviewer  # noqa: E402
import ledger  # noqa: E402
import team_config  # noqa: E402

SECRET = "PLANTED-TEXT-that-must-never-be-kept"
NAMES = ["澄清想法", "文献与新颖性", "理论建模 + 实验方案", "实验", "写作", "审稿与修改", "定稿"]
T0 = round(time.time()) - 500000  # every made-up record lies in the past


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def dump(obj: dict) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))  # the tools write compact lines


class Sandbox(unittest.TestCase):
    """A throw-away project (its path has a space and Chinese in it) and a throw-away home folder."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ledger-test-")).resolve()
        self.root, self.home = self.tmp / "my project 稀有夹", self.tmp / "home"
        self.saved = (ledger.ROOT, ledger.CLAUDE_HOME, ledger.CODEX_HOME, ledger.AGY_HOME, team_config.PATH, ask_reviewer.ROOT)
        ledger.ROOT, ask_reviewer.ROOT = self.root, self.root
        ledger.CLAUDE_HOME, ledger.CODEX_HOME = self.home / ".claude", self.home / ".codex"
        ledger.AGY_HOME = self.home / ".gemini" / "antigravity-cli"
        team_config.PATH = self.root / "team.json"
        (self.root / ".dashboard").mkdir(parents=True)
        self.status()
        self.claude_dir = ledger.CLAUDE_HOME / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(self.root))
        self.main = self.claude_dir / "sess-1.jsonl"

    def tearDown(self):
        (ledger.ROOT, ledger.CLAUDE_HOME, ledger.CODEX_HOME, ledger.AGY_HOME, team_config.PATH, ask_reviewer.ROOT) = self.saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---- the project

    def status(self, *states: str) -> None:
        rows = [f"| {i} {name} | {states[i] if i < len(states) else '⬜ 未开始'} | — |" for i, name in enumerate(NAMES)]
        (self.root / "STATUS.md").write_text("# 研究进度\n\n**当前阶段：** 测试\n\n| 阶段 | 状态 | 关卡 |\n|---|---|---|\n"
                                             + "\n".join(rows) + "\n\n## 决策记录\n| 日期 | 决定 | 原因 |\n|---|---|---|\n", encoding="utf-8")

    def stages(self, *rows: tuple[float, str]) -> None:
        path = self.root / ".dashboard" / "ledger" / "stages.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps({"ts": ts, "stage": stage}, ensure_ascii=False) + "\n" for ts, stage in rows), encoding="utf-8")

    def events(self, *events: dict, name: str = "events.jsonl") -> None:
        with open(self.root / ".dashboard" / name, "a", encoding="utf-8") as f:
            for ev in events:
                f.write(json.dumps(ev, ensure_ascii=False) + "\n")  # as dashboard_hook.py writes them

    def unit(self, exp: str, unit: str, **state) -> None:
        path = self.root / "experiments" / "results" / exp / unit / "state.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"exp": exp, "unit": unit, "config": {"note": SECRET}, "command": SECRET, **state}), encoding="utf-8")

    def language(self, language: str) -> None:
        team_config.PATH.write_text(json.dumps({"language": language}), encoding="utf-8")

    # ---- the three tools' records

    def claude(self, mid: str, rid: str, ts: float, inp: int = 10, out: int = 5, read: int = 100, made: int = 20, think: int = 2,
               cwd: str | None = None, agent: str = "", model: str = "claude-test-1", sid: str = "sess-1") -> str:
        line = {"type": "assistant", "timestamp": iso(ts), "sessionId": sid, "requestId": rid, "isSidechain": bool(agent),
                "cwd": str(self.root) if cwd is None else cwd, "uuid": f"u-{mid}-{rid}", "slug": SECRET,
                "message": {"id": mid, "model": model, "role": "assistant",
                            "content": [{"type": "thinking", "thinking": SECRET}, {"type": "text", "text": SECRET}],
                            "usage": {"input_tokens": inp, "output_tokens": out, "cache_creation_input_tokens": made,
                                      "cache_read_input_tokens": read, "output_tokens_details": {"thinking_tokens": think},
                                      "server_tool_use": {"web_search_requests": 0, "web_fetch_requests": 0}}}}
        if agent:
            line["agentId"] = agent
        return dump(line)

    def other_lines(self) -> list[str]:
        """What else a Claude Code record holds: none of it is usage."""
        return [dump({"type": "user", "timestamp": iso(T0), "cwd": str(self.root), "message": {"role": "user", "content": SECRET}}),
                dump({"type": "summary", "title": SECRET, "lastPrompt": SECRET, "preview": SECRET}),
                "this line is not JSON at all: " + SECRET]

    def write(self, path: Path, lines: list[str], mode: str = "w", end: str = "\n") -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, mode, encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines) + end)

    def codex(self, sid: str, cwd: str, records: list[tuple], ts: float = T0, model: str = "gpt-test-5", parent: str | None = None) -> list[str]:
        """The lines of one Codex rollout; each record is (response_id, time, input, cached, output, reasoning)."""
        lines = [dump({"timestamp": iso(ts), "type": "session_meta",
                       "payload": {"id": sid, "cwd": cwd, "originator": "codex_exec", "source": "exec", "parent_thread_id": parent,
                                   "creator_account_id": SECRET, "base_instructions": {"text": SECRET}}}),
                 dump({"timestamp": iso(ts), "type": "turn_context", "payload": {"model": model, "effort": "low", "cwd": cwd}}),
                 dump({"timestamp": iso(ts), "type": "response_item", "payload": {"type": "message", "content": [{"text": SECRET}]}})]
        for rid, when, inp, cached, out, reasoning in records:
            usage = {"input_tokens": inp, "cached_input_tokens": cached, "cache_write_input_tokens": 0, "output_tokens": out,
                     "reasoning_output_tokens": reasoning, "total_tokens": inp + out}
            lines.append(dump({"type": "event_msg", "timestamp": iso(when),
                               "payload": {"type": "token_count", "info": {"last_token_usage": usage},
                                           "rate_limits": {"plan_type": SECRET, "credits": {"balance": SECRET}}}}))
            lines.append(dump({"type": "token_usage_record", "timestamp": iso(when),
                               "payload": {"response_id": rid, "usage": usage, "thread_token_usage": usage}}))
        return lines

    def rollout(self, sid: str, day: str = "2026/12/19") -> Path:
        return ledger.CODEX_HOME / "sessions" / day / f"rollout-2026-12-19T10-00-00-{sid}.jsonl"

    def agy(self, conv: str, steps: list[tuple], model: str = "gemini-test-pro") -> Path:
        """One Antigravity conversation; each step is (step_index, time, input, cache_read, output)."""
        lines = [dump({"step_index": 0, "source": "USER", "type": "USER_INPUT", "created_at": iso(T0), "content": SECRET})]
        for index, when, inp, read, out in steps:
            lines.append(dump({"step_index": index, "source": "MODEL", "type": "PLANNER_RESPONSE", "created_at": iso(when)[:19] + "Z",
                               "model": model, "input_tokens": inp, "cache_read_tokens": read, "output_tokens": out,
                               "content": SECRET, "thinking": SECRET, "tool_calls": [{"args": SECRET}]}))
        logs = ledger.AGY_HOME / "brain" / conv / ".system_generated" / "logs"
        self.write(logs / "transcript.jsonl", lines)
        self.write(logs / "transcript_full.jsonl", lines)  # the same steps again: must not be read
        return logs / "transcript.jsonl"

    # ---- reading the result

    def kept(self) -> list[dict]:
        path = self.root / ".dashboard" / "ledger" / "requests.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []

    def ledger_bytes(self) -> bytes:
        files = [self.root / ".dashboard" / "ledger.json", *sorted((self.root / ".dashboard" / "ledger").rglob("*"))]
        return b"\n".join(p.read_bytes() for p in files if p.is_file())

    def models(self, part: dict) -> dict:
        return {(m["host"], m["model"]): m for m in part["models"]}


class Empty(Sandbox):
    def test_empty_project_gives_the_empty_shape(self):
        never = ledger.load()
        self.assertEqual((never["updated"], never["since"], never["stages"]), (None, None, []))
        self.assertEqual(never["coverage"], {"claude": "none", "codex": "none", "agy": "none", "note_codes": [], "notes": []})
        self.assertEqual(never["total"]["tokens"], {k: 0 for k in ("requests", "input", "cache_read", "cache_write", "output", "thinking")})
        self.assertEqual(never["total"]["tasks"], {"subagents": 0, "skills": 0, "subagent_minutes": 0.0, "failed": 0})
        self.assertEqual((never["total"]["models"], never["total"]["reviews"], never["total"]["experiments"]), ([], [], []))
        self.assertEqual(len(never["plain"]), 1)
        self.assertTrue(never["caveats"])
        self.assertFalse((self.root / ".dashboard" / "ledger.json").exists(), "load() only reads")

        first = ledger.scan()
        self.assertEqual(first["total"], never["total"])
        self.assertEqual({k: first["coverage"][k] for k in ("claude", "codex", "agy")}, {"claude": "none", "codex": "none", "agy": "none"})
        self.assertEqual(first["coverage"]["notes"], [])
        self.assertEqual([(s["stage"], s["kind"]) for s in first["stages"]], [("", "idle")])  # nothing has started yet
        self.assertIsNone(first["since"])
        self.assertEqual(ledger.load()["total"], first["total"])

    def test_show_counts_first_when_nothing_was_counted_or_the_count_is_old(self):
        """The lead runs `show` at every gate; without the dashboard open nothing else ever counted."""
        self.status("✅ 完成", "🚦 等待用户")
        self.write(self.main, [self.claude("msg_1", "req_1", T0 + 10)])
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(ledger.main(["show"]), 0)
        self.assertNotIn(ledger.TEXT["zh"]["never"], out.getvalue())
        self.assertIn("1 次请求", out.getvalue())
        self.assertTrue((self.root / ".dashboard" / "ledger.json").is_file())
        self.assertEqual([r["stage"] for r in ledger._stages()], ["1 文献与新颖性"], "the stage is noted too")

        self.write(self.main, [self.claude("msg_2", "req_2", T0 + 20)], mode="a")
        with mock.patch.object(ledger, "scan", side_effect=AssertionError("a fresh count is shown as it is")):
            self.assertEqual(ledger.show()["total"]["tokens"]["requests"], 1)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(ledger.main(["show", "--json"]), 0)
        saved = json.loads((self.root / ".dashboard" / "ledger.json").read_text(encoding="utf-8"))
        for old in (time.time() - ledger.FRESH_S - 5, time.time() + 3600):  # long ago, or written by a clock that was ahead
            saved["updated"] = round(old, 2)
            (self.root / ".dashboard" / "ledger.json").write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(ledger.show()["total"]["tokens"]["requests"], 2)
        start = time.perf_counter()
        for _ in range(20):
            ledger.show()
        self.assertLess(time.perf_counter() - start, 2.0, "a fresh show only reads the summary")

    def test_a_ledger_json_that_is_not_ours_reads_as_empty(self):
        for text in ("", "[1, 2]", '{"stages": 3}', '{"coverage": {}, "stages": [{}], "total": {}}'):
            (self.root / ".dashboard" / "ledger.json").write_text(text, encoding="utf-8")
            self.assertEqual(ledger.load()["stages"], [])


class Claude(Sandbox):
    def test_lines_of_one_response_count_once_and_subagents_are_added(self):
        # one answer is written as one line per content block, each with the same ids and the same usage
        self.write(self.main, [*self.other_lines(), *[self.claude("msg_1", "req_1", T0 + 1)] * 3, self.claude("msg_2", "req_2", T0 + 2, out=7)])
        self.write(self.claude_dir / "sess-1" / "subagents" / "agent-a1.jsonl",
                   [self.claude("msg_3", "req_3", T0 + 3, agent="a1", model="claude-test-small")] * 2)
        self.write(self.claude_dir / "sess-1" / "subagents" / "workflows" / "wf_1" / "agent-b2.jsonl",
                   [self.claude("msg_4", "req_4", T0 + 4, agent="b2")])
        self.write(self.claude_dir / "sess-1" / "subagents" / "agent-a1.meta.json", [dump({"description": SECRET})])
        total = ledger.scan()["total"]
        self.assertEqual(total["tokens"], {"requests": 4, "input": 40, "cache_read": 400, "cache_write": 80, "output": 22, "thinking": 8})
        models = self.models(total)
        self.assertEqual(models[("claude", "claude-test-1")]["requests"], 3)
        self.assertEqual(models[("claude", "claude-test-small")]["output"], 5)
        self.assertEqual(sorted(r["agent"] for r in self.kept()), ["", "", "a1", "b2"])
        self.assertEqual({r["session"] for r in self.kept()}, {"sess-1"})

    def test_same_message_id_under_another_request_is_another_request(self):
        self.write(self.main, [self.claude("msg_1", "req_1", T0), self.claude("msg_1", "req_2", T0), self.claude("msg_2", "req_2", T0)])
        self.assertEqual(ledger.scan()["total"]["tokens"]["requests"], 3)

    def test_growing_usage_keeps_the_last_numbers(self):
        self.write(self.main, [self.claude("msg_1", "req_1", T0, out=1), self.claude("msg_1", "req_1", T0, out=9),
                               self.claude("msg_1", "req_1", T0, out=9)])
        self.assertEqual(ledger.scan()["total"]["tokens"], {"requests": 1, "input": 10, "cache_read": 100, "cache_write": 20,
                                                            "output": 9, "thinking": 2})
        self.assertEqual(ledger.scan()["total"]["tokens"]["output"], 9)  # read back from requests.jsonl: the later line counts

    def test_scan_is_incremental_and_idempotent(self):
        self.write(self.main, [self.claude("msg_1", "req_1", T0), self.claude("msg_2", "req_2", T0)])
        first = ledger.scan()
        requests = self.root / ".dashboard" / "ledger" / "requests.jsonl"
        before = requests.read_bytes()
        again = ledger.scan()
        self.assertEqual(requests.read_bytes(), before, "a second scan adds nothing")
        self.assertEqual(again["total"], first["total"])
        self.assertEqual(again["stages"], first["stages"])

        self.write(self.main, [self.claude("msg_2", "req_2", T0), self.claude("msg_3", "req_3", T0 + 9, out=50)], mode="a")
        with mock.patch.object(ledger, "_lines", wraps=ledger._lines) as reads:
            third = ledger.scan()
        offsets = [call.args[1] for call in reads.call_args_list if call.args[0] == self.main]
        self.assertEqual(len(offsets), 1)
        self.assertGreater(offsets[0], 0, "only the new part of the record is read")
        self.assertEqual(requests.read_bytes()[:len(before)], before)
        self.assertEqual([r["key"] for r in self.kept()], ["c:msg_1:req_1", "c:msg_2:req_2", "c:msg_3:req_3"])
        self.assertEqual(third["total"]["tokens"]["requests"], 3)
        self.assertEqual(third["total"]["tokens"]["output"], 60)

    def test_a_cut_off_last_line_waits_until_it_is_whole(self):
        line = self.claude("msg_2", "req_2", T0 + 1, out=40)
        self.write(self.main, [self.claude("msg_1", "req_1", T0), line[:len(line) // 2]], end="")
        self.assertEqual(ledger.scan()["total"]["tokens"]["requests"], 1)
        self.assertEqual(ledger.scan()["total"]["tokens"]["requests"], 1)
        self.write(self.main, [line[len(line) // 2:]], mode="a")
        self.assertEqual(ledger.scan()["total"]["tokens"], {"requests": 2, "input": 20, "cache_read": 200, "cache_write": 40,
                                                            "output": 45, "thinking": 4})

    def test_a_file_that_shrank_is_read_again_from_the_start(self):
        self.write(self.main, [self.claude(f"msg_{i}", f"req_{i}", T0 + i) for i in range(6)])
        self.assertEqual(ledger.scan()["total"]["tokens"]["requests"], 6)
        self.write(self.main, [self.claude("msg_0", "req_0", T0), self.claude("msg_new", "req_new", T0 + 50)])  # shorter than before
        total = ledger.scan()["total"]["tokens"]
        self.assertEqual(total["requests"], 7, "the new request is found, the known ones are not counted twice")
        self.assertEqual(len(self.kept()), 7)

    def test_rows_stay_when_the_tool_deletes_its_records(self):
        self.write(self.main, [self.claude("msg_1", "req_1", T0), self.claude("msg_2", "req_2", T0)])
        first = ledger.scan()
        shutil.rmtree(self.claude_dir)
        after = ledger.scan()
        self.assertEqual(after["total"], first["total"])
        self.assertEqual(after["coverage"]["claude"], "partial")
        self.assertIn(["gone", 0, "claude"], after["coverage"]["note_codes"])
        self.assertEqual(len(after["coverage"]["notes"]), 1)
        self.write(self.main, [self.claude("msg_1", "req_1", T0)])  # the same record comes back (a restored backup)
        self.assertEqual(ledger.scan()["total"]["tokens"]["requests"], 2)

    def test_a_lost_cursor_does_not_count_anything_twice(self):
        self.write(self.main, [self.claude("msg_1", "req_1", T0), self.claude("msg_2", "req_2", T0)])
        first = ledger.scan()
        (self.root / ".dashboard" / "ledger" / "cursor.json").unlink()
        self.assertEqual(ledger.scan()["total"], first["total"])
        self.assertEqual(len(self.kept()), 2)

    def test_half_a_line_left_in_requests_jsonl_is_skipped_and_written_over(self):
        self.write(self.main, [self.claude("msg_1", "req_1", T0)])
        ledger.scan()
        with open(self.root / ".dashboard" / "ledger" / "requests.jsonl", "ab") as f:
            f.write(b'{"ts": 1, "host": "cla')  # a crash in the middle of a write
        self.write(self.main, [self.claude("msg_2", "req_2", T0)], mode="a")
        self.assertEqual(ledger.scan()["total"]["tokens"]["requests"], 2)
        self.assertEqual(ledger.scan()["total"]["tokens"]["requests"], 2)

    def test_the_working_folder_in_the_record_decides_whose_session_it_is(self):
        # "my project" and "my-project" get the same folder name: a session that names another folder is not ours
        self.write(self.claude_dir / "sess-other.jsonl", [self.claude("msg_x", "req_x", T0, cwd=str(self.tmp / "my-project---"), sid="sess-other")])
        self.write(self.main, [self.claude("msg_1", "req_1", T0, cwd=str(self.root / "experiments"))])
        # a session started in a folder inside the project has its own folder there
        self.write(self.claude_dir.with_name(self.claude_dir.name + "-paper") / "sess-in.jsonl",
                   [self.claude("msg_in", "req_in", T0, cwd=str(self.root / "paper"), sid="sess-in")])
        # ... and so has a neighbour project whose name merely starts the same way
        self.write(self.claude_dir.with_name(self.claude_dir.name + "-2") / "sess-next.jsonl",
                   [self.claude("msg_n", "req_n", T0, cwd=str(self.root) + " 2", sid="sess-next")])
        self.write(ledger.CLAUDE_HOME / "projects" / "some-other-project" / "sess-far.jsonl",
                   [self.claude("msg_f", "req_f", T0, sid="sess-far")])
        result = ledger.scan()
        self.assertEqual(sorted(r["key"] for r in self.kept()), ["c:msg_1:req_1", "c:msg_in:req_in"])
        self.assertEqual(result["coverage"]["claude"], "ok")
        self.assertEqual(ledger.scan()["total"]["tokens"]["requests"], 2)

    def test_claude_called_as_a_reviewer_is_found_by_its_temp_folder_and_the_time_of_the_call(self):
        # with another lead, Claude reviews from an empty temp folder named reviewer-XXXX, which gets its own records folder
        def folder(temp: Path) -> Path:
            return ledger.CLAUDE_HOME / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(temp))
        ours, theirs = self.tmp / "Temp" / "reviewer-ab12_cd3", self.tmp / "Temp" / "reviewer-zz99yy88"
        self.write(folder(ours) / "sess-r1.jsonl", [self.claude("msg_r", "req_r", T0 + 120, cwd=str(ours), sid="sess-r1")])
        self.write(folder(theirs) / "sess-r2.jsonl", [self.claude("msg_t", "req_t", T0 + 5000, cwd=str(theirs), sid="sess-r2")])
        self.assertEqual(ledger.scan()["total"]["tokens"]["requests"], 0)  # no reviewer call recorded: such folders are not even opened
        self.events({"ts": T0 + 100, "event": "ReviewerStart", "run_id": "paper_main_claude_1", "reviewer": "claude", "host": "codex"},
                    {"ts": T0 + 300, "event": "ReviewerEnd", "run_id": "paper_main_claude_1", "exit_code": 0, "model": "", "effort": ""})
        result = ledger.scan()
        self.assertEqual([r["key"] for r in self.kept()], ["c:msg_r:req_r"])
        self.assertEqual(result["total"]["reviews"], [{"reviewer": "claude", "model": "default", "count": 1, "minutes": 3.3, "failed": 0}])
        self.assertEqual(ledger.scan()["total"], result["total"])

    def test_synthetic_and_empty_usage_lines_are_not_requests(self):
        self.write(self.main, [self.claude("msg_s", "req_s", T0, model="<synthetic>"),
                               self.claude("msg_z", "req_z", T0, inp=0, out=0, read=0, made=0),
                               dump({"type": "assistant", "message": {"usage": "none"}}), dump({"type": "assistant", "message": 5, "usage": 1}),
                               self.claude("msg_1", "req_1", T0, inp=-5, out=True, think="many")])
        self.assertEqual(ledger.scan()["total"]["tokens"], {"requests": 1, "input": 0, "cache_read": 100, "cache_write": 20,
                                                            "output": 0, "thinking": 0})


class Stages(Sandbox):
    def test_requests_go_to_the_stage_their_time_falls_in(self):
        self.status("✅ 完成", "🔄 进行中")
        self.stages((T0 + 1000, "0 澄清想法"), (T0 + 2000, "1 文献与新颖性"))
        self.write(self.main, [self.claude("msg_a", "req_a", T0 + 500), self.claude("msg_b", "req_b", T0 + 999.5, out=1),
                               self.claude("msg_c", "req_c", T0 + 1500, out=70), self.claude("msg_d", "req_d", T0 + 2000, out=300),
                               self.claude("msg_e", "req_e", T0 + 9000, out=300)])
        result = ledger.scan()
        stages = {s["stage"]: s for s in result["stages"]}
        self.assertEqual(list(stages), [ledger.BEFORE, "0 澄清想法", "1 文献与新颖性"])
        self.assertEqual([s["kind"] for s in result["stages"]], ["before", "stage", "stage"])
        self.assertEqual([s["tokens"]["requests"] for s in result["stages"]], [2, 1, 2])
        self.assertEqual([s["tokens"]["output"] for s in result["stages"]], [6, 70, 600])
        self.assertEqual((stages[ledger.BEFORE]["from"], stages[ledger.BEFORE]["to"]), (T0 + 500, T0 + 1000))
        self.assertEqual((stages["0 澄清想法"]["from"], stages["0 澄清想法"]["to"]), (T0 + 1000, T0 + 2000))
        self.assertEqual((stages["1 文献与新颖性"]["from"], stages["1 文献与新颖性"]["to"]), (T0 + 2000, None))
        self.assertEqual(result["total"]["tokens"]["requests"], 5)
        self.assertEqual(result["since"], T0 + 500)
        self.assertEqual(len(ledger._stages()), 2, "STATUS.md is still in the last noted stage: nothing was added")

    def test_a_stage_that_comes_back_is_one_entry(self):
        self.status("✅ 完成", "↺ 返工中")
        self.stages((T0 + 1000, "1 文献与新颖性"), (T0 + 2000, "2 理论建模 + 实验方案"), (T0 + 3000, "1 文献与新颖性"))
        self.write(self.main, [self.claude("msg_a", "req_a", T0 + 1500), self.claude("msg_b", "req_b", T0 + 2500),
                               self.claude("msg_c", "req_c", T0 + 3500)])
        result = ledger.scan()
        self.assertEqual([(s["stage"], s["tokens"]["requests"], s["from"], s["to"]) for s in result["stages"]],
                         [("1 文献与新颖性", 2, T0 + 1000, None), ("2 理论建模 + 实验方案", 1, T0 + 2000, T0 + 3000)])

    def test_everything_is_before_tracking_until_a_stage_is_noted(self):
        self.write(self.main, [self.claude("msg_a", "req_a", T0)])
        result = ledger.scan()  # scan notes the stage itself, now: the old request lies before that
        self.assertEqual([(s["kind"], s["tokens"]["requests"]) for s in result["stages"]], [("before", 1), ("idle", 0)])

    def test_mark_stage_notes_a_change_once(self):
        log = self.root / ".dashboard" / "ledger" / "stages.jsonl"
        ledger.mark_stage()
        ledger.mark_stage()
        self.assertEqual([r["stage"] for r in ledger._stages()], [""])
        for states, expected in ((("🔄 进行中",), "0 澄清想法"), (("🚦 等待用户",), "0 澄清想法"), (("↺ 返工中",), "0 澄清想法"),
                                 (("✅ 完成",), "0 澄清想法"),  # nothing active: the last completed stage
                                 (("✅ 完成", "🔄 进行中"), "1 文献与新颖性"), (("✅ 完成", "✅ 完成"), "1 文献与新颖性"),
                                 (("✅ 完成", "✅ 完成", "⬜ 未开始", "🚦 等待用户"), "3 实验")):
            self.status(*states)
            self.assertEqual(ledger.current_stage(), expected)
            ledger.mark_stage()
            ledger.mark_stage()
        self.assertEqual([r["stage"] for r in ledger._stages()], ["", "0 澄清想法", "1 文献与新颖性", "3 实验"])
        times = [r["ts"] for r in ledger._stages()]
        self.assertEqual(times, sorted(times))
        self.assertLessEqual(times[-1], time.time() + 1)
        before = log.read_bytes()
        with mock.patch.object(ledger, "current_stage", side_effect=AssertionError("STATUS.md did not change: not read again")):
            ledger.mark_stage()
        self.assertEqual(log.read_bytes(), before)

    def test_mark_stage_leaves_things_alone_when_status_md_cannot_be_read(self):
        self.status("🔄 进行中")
        ledger.mark_stage()
        (self.root / "STATUS.md").write_text("# 研究进度\n(half written)", encoding="utf-8")
        self.assertIsNone(ledger.current_stage())
        ledger.mark_stage()
        (self.root / "STATUS.md").unlink()
        ledger.mark_stage()
        self.assertEqual([r["stage"] for r in ledger._stages()], ["0 澄清想法"])
        with mock.patch.object(ledger, "_write", side_effect=PermissionError("locked")):
            self.status("✅ 完成", "🔄 进行中")
            ledger.mark_stage()  # must not raise: the dashboard calls it on every refresh
        ledger.mark_stage()
        self.assertEqual([r["stage"] for r in ledger._stages()], ["0 澄清想法", "1 文献与新颖性"])


class Codex(Sandbox):
    def test_sessions_of_this_project_are_found_by_folder_by_id_and_by_reviewer_call(self):
        elsewhere = str(self.tmp / "elsewhere")
        self.write(self.rollout("in-project"), self.codex("in-project", str(self.root / "theory"), [
            ("resp_1", T0 + 1, 1000, 800, 50, 30), ("resp_1", T0 + 1, 1000, 800, 50, 30), ("resp_2", T0 + 2, 2000, 0, 10, 0)]))
        self.write(self.rollout("lead-1"), self.codex("lead-1", elsewhere, [("resp_3", T0 + 3, 100, 0, 1, 0)], model="gpt-test-lead"))
        self.write(self.rollout("child-1"), self.codex("child-1", elsewhere, [("resp_4", T0 + 4, 100, 100, 2, 1)], parent="lead-1"))
        self.write(self.rollout("stranger"), self.codex("stranger", elsewhere, [("resp_x", T0 + 5, 9999, 0, 9999, 0)]))
        # reviewer calls run in an empty temp folder named reviewer-XXXX
        review = str(self.tmp / "Temp" / "reviewer-ab12cd34")
        self.write(self.rollout("review-ours"), self.codex("review-ours", review, [("resp_5", T0 + 110, 500, 0, 40, 20)], ts=T0 + 101))
        self.write(self.rollout("review-theirs"), self.codex("review-theirs", review, [("resp_y", T0 + 700, 7777, 0, 7777, 0)], ts=T0 + 700))
        self.events({"ts": T0 + 3, "event": "PreToolUse", "session": "lead-1", "host": "codex", "tool": "Read", "target": SECRET},
                    {"ts": T0 + 100, "event": "ReviewerStart", "run_id": "proof_proofs_gpt_1", "reviewer": "gpt", "task_kind": "proof", "files": [SECRET]},
                    {"ts": T0 + 160, "event": "ReviewerEnd", "run_id": "proof_proofs_gpt_1", "exit_code": 0, "note": SECRET})
        result = ledger.scan()
        self.assertEqual(sorted(r["key"] for r in self.kept()), ["x:resp_1", "x:resp_2", "x:resp_3", "x:resp_4", "x:resp_5"])
        models = self.models(result["total"])
        # cached input is part of Codex's input_tokens: "input" is only what was read fresh
        self.assertEqual(models[("codex", "gpt-test-5")], {"host": "codex", "model": "gpt-test-5", "requests": 4, "input": 200 + 2000 + 0 + 500,
                                                           "cache_read": 900, "cache_write": 0, "output": 102, "thinking": 51})
        self.assertEqual(models[("codex", "gpt-test-lead")]["requests"], 1)
        child = next(r for r in self.kept() if r["key"] == "x:resp_4")
        self.assertEqual((child["session"], child["agent"]), ("lead-1", "child-1"))
        self.assertEqual(result["coverage"]["codex"], "ok")
        self.assertEqual(ledger.scan()["total"], result["total"])

    def test_a_session_becomes_ours_when_its_id_shows_up_later_and_grows_incrementally(self):
        path = self.rollout("late")
        lines = self.codex("late", str(self.tmp / "elsewhere"), [("resp_1", T0 + 1, 10, 0, 1, 0)])
        self.write(path, lines)
        self.assertEqual(ledger.scan()["total"]["tokens"]["requests"], 0)
        with mock.patch.object(ledger, "_lines", side_effect=AssertionError("another project's session is not opened again")):
            self.assertEqual(ledger.scan()["total"]["tokens"]["requests"], 0)
        self.events({"ts": T0 + 2, "event": "SubagentStart", "session": "s", "agent_id": "late", "host": "codex"})
        self.assertEqual(ledger.scan()["total"]["tokens"]["requests"], 1)
        more = self.codex("late", "x", [("resp_2", T0 + 3, 10, 0, 1, 0)], model="gpt-test-next")[1:]
        self.write(path, [more[0], more[-1][:30]], mode="a", end="")
        self.assertEqual(ledger.scan()["total"]["tokens"]["requests"], 1)  # the last line is not whole yet
        self.write(path, [more[-1][30:]], mode="a")
        result = ledger.scan()
        self.assertEqual(result["total"]["tokens"]["requests"], 2)
        self.assertEqual(self.models(result["total"])[("codex", "gpt-test-next")]["requests"], 1)  # the model named last applies

    def test_compressed_sessions_this_python_cannot_open_become_a_note(self):
        packed = self.rollout("old").with_name("rollout-2026-11-01T10-00-00-old.jsonl.zst")
        self.write(packed, ["not really compressed"])
        with mock.patch.object(ledger, "_ZSTD", [None]):  # as on Python 3.13 and older
            result = ledger.scan()
            self.assertEqual(result["coverage"]["codex"], "partial")
            self.assertEqual(result["coverage"]["note_codes"], [["codex_packed", 1, "codex"]])
            self.assertIn("1", result["coverage"]["notes"][0])
            self.assertEqual(ledger.scan()["coverage"]["note_codes"], [["codex_packed", 1, "codex"]])
        # where it can be opened, a damaged one is "could not be read", not a crash
        with mock.patch.object(ledger, "_zstd", return_value=mock.Mock(open=mock.Mock(side_effect=ValueError("bad frame")))):
            self.assertEqual(ledger.scan()["coverage"]["note_codes"], [["unreadable", 1, "codex"]])

    def test_compressed_sessions_are_read_where_python_can(self):
        try:
            from compression import zstd
        except ImportError:
            self.skipTest("this Python has no compression.zstd (3.14+)")
        lines = self.codex("packed", str(self.root), [("resp_1", T0 + 1, 100, 60, 5, 2), ("resp_2", T0 + 2, 100, 60, 5, 2)])
        packed = self.rollout("packed").with_name("rollout-2026-11-01T10-00-00-packed.jsonl.zst")
        packed.parent.mkdir(parents=True)
        packed.write_bytes(zstd.compress("\n".join(lines).encode("utf-8")))  # no newline at the very end
        result = ledger.scan()
        self.assertEqual(result["total"]["tokens"], {"requests": 2, "input": 80, "cache_read": 120, "cache_write": 0, "output": 10, "thinking": 4})
        self.assertEqual(result["coverage"]["codex"], "ok")
        with mock.patch.object(ledger, "_lines", side_effect=AssertionError("a compressed record is read once")):
            self.assertEqual(ledger.scan()["total"], result["total"])


class Antigravity(Sandbox):
    def test_conversations_the_dashboard_recorded_are_counted_step_by_step(self):
        self.agy("conv-root", [(1, T0 + 1, 1000, 0, 50), (3, T0 + 2, 200, 5000, 20), (3, T0 + 2, 200, 5000, 20)])
        self.agy("conv-child", [(1, T0 + 3, 10, 0, 1)], model="gemini-test-flash")
        self.agy("conv-unrelated", [(1, T0 + 4, 99999, 0, 99999)])
        self.events({"ts": T0 + 1, "event": "UserPromptSubmit", "session": "conv-root", "host": "agy"},
                    {"ts": T0 + 3, "event": "PreToolUse", "session": "conv-root", "agent_id": "conv-child", "host": "agy", "tool": "Read"},
                    {"ts": T0 + 5, "event": "Stop", "session": "conv-gone", "host": "agy"},
                    {"ts": T0 + 5, "event": "Stop", "session": "../../outside", "host": "agy"})  # not an id: never used as a path
        result = ledger.scan()
        self.assertEqual(sorted(r["key"] for r in self.kept()), ["g:conv-child:1", "g:conv-root:1", "g:conv-root:3"])
        self.assertEqual(self.models(result["total"])[("agy", "gemini-test-pro")],
                         {"host": "agy", "model": "gemini-test-pro", "requests": 2, "input": 1200, "cache_read": 5000,
                          "cache_write": 0, "output": 70, "thinking": 0})
        self.assertEqual(result["coverage"]["agy"], "partial")
        self.assertEqual(result["coverage"]["note_codes"], [["agy_missing", 1, "agy"]])
        self.assertEqual(json.loads((self.root / ".dashboard" / "ledger" / "tasks.json").read_text(encoding="utf-8"))["ids"]["agy"],
                         ["conv-child", "conv-gone", "conv-root"])

        path = self.agy("conv-root", [(1, T0 + 1, 1000, 0, 50), (3, T0 + 2, 200, 5000, 20), (5, T0 + 9, 7, 7, 7)])
        self.assertEqual(ledger.scan()["total"]["tokens"]["requests"], 4)
        shutil.rmtree(path.parents[2])
        self.assertEqual(ledger.scan()["total"]["tokens"]["requests"], 4)  # what was counted stays


class Project(Sandbox):
    def test_tasks_skills_and_reviews_are_counted_from_the_dashboard_log(self):
        self.status("🔄 进行中")
        self.stages((T0, "0 澄清想法"))
        self.events(
            {"ts": T0 + 10, "event": "PreToolUse", "session": "s", "tool": "Agent", "tool_use_id": "toolu_1", "subagent_type": "researcher",
             "description": SECRET, "task": SECRET, "target": ""},
            {"ts": T0 + 11, "event": "SubagentStart", "session": "s", "agent_id": "agent-1", "agent_type": "researcher"},
            {"ts": T0 + 50, "event": "PreToolUse", "session": "s", "agent_id": "agent-1", "tool": "Read", "target": SECRET},
            {"ts": T0 + 131, "event": "SubagentStop", "session": "s", "agent_id": "agent-1", "result": SECRET},
            {"ts": T0 + 20, "event": "PreToolUse", "session": "s", "tool": "Agent", "tool_use_id": "toolu_2", "subagent_type": "writer"},
            {"ts": T0 + 21, "event": "PostToolUseFailure", "session": "s", "tool": "Agent", "tool_use_id": "toolu_2", "error": SECRET},
            {"ts": T0 + 30, "event": "SubagentStart", "session": "s", "agent_id": "agent-2", "agent_type": "workflow-subagent"},
            {"ts": T0 + 90, "event": "SubagentStop", "session": "s", "agent_id": "agent-2"},
            {"ts": T0 + 40, "event": "PreToolUse", "session": "s", "tool": "Skill", "tool_use_id": "toolu_3",
             "skill": "academic-research-skills:deep-research", "skill_args": SECRET},
            {"ts": T0 + 41, "event": "PostToolUse", "session": "s", "tool": "Skill", "tool_use_id": "toolu_3"},
            {"ts": T0 + 42, "event": "PreToolUse", "session": "s", "tool": "Bash", "tool_use_id": "toolu_4", "target": SECRET},
            {"ts": T0 + 200, "event": "ReviewerStart", "run_id": f"proof_{SECRET}_gpt_20261219-100000", "reviewer": "gpt", "task_kind": "proof", "files": [SECRET]},
            {"ts": T0 + 500, "event": "ReviewerEnd", "run_id": f"proof_{SECRET}_gpt_20261219-100000", "exit_code": 0, "note": SECRET,
             "model": "gpt-test-5", "effort": "high"},
            {"ts": T0 + 600, "event": "ReviewerStart", "run_id": "paper_main_gpt_2", "reviewer": "gpt", "task_kind": "paper", "files": []},
            {"ts": T0 + 660, "event": "ReviewerEnd", "run_id": "paper_main_gpt_2", "exit_code": 2, "note": SECRET, "model": "gpt-test-5", "effort": "high"},
            {"ts": T0 + 700, "event": "ReviewerStart", "run_id": "paper_main_gemini_3", "reviewer": "gemini", "task_kind": "paper", "files": []},
            {"ts": T0 + 820, "event": "ReviewerEnd", "run_id": "paper_main_gemini_3", "exit_code": 0, "note": "", "model": "", "effort": ""},
            {"ts": T0 + 900, "event": "ReviewerEnd", "run_id": "plan_PLAN_gemini_4", "exit_code": 0, "note": ""},  # its start was never written
            {"ts": "yesterday", "event": "PreToolUse", "tool": "Skill"}, {"event": "PreToolUse", "tool": "Agent"})
        with open(self.root / ".dashboard" / "events.jsonl", "a", encoding="utf-8") as f:
            f.write('{"ts": 1, "event": "PreToolUse", "tool": "Skill", "tool_use_')  # the hook is in the middle of writing a line
        result = ledger.scan()
        total = result["total"]
        self.assertEqual(total["tasks"], {"subagents": 2, "skills": 1, "subagent_minutes": 3.0, "failed": 1})
        self.assertEqual(total["reviews"], [
            {"reviewer": "gemini", "model": "default", "count": 1, "minutes": 2.0, "failed": 0},
            {"reviewer": "gemini", "model": "unknown", "count": 1, "minutes": 0.0, "failed": 0},
            {"reviewer": "gpt", "model": "gpt-test-5", "count": 2, "minutes": 6.0, "failed": 1}])
        self.assertEqual(result["stages"][0]["tasks"], total["tasks"])
        self.assertEqual(ledger.scan()["total"], total, "events are read once")
        self.assertIn(ledger.TEXT["zh"]["c_gemini"], result["caveats"])

        with open(self.root / ".dashboard" / "events.jsonl", "a", encoding="utf-8") as f:
            f.write('id": "toolu_9"}\n')
        self.assertEqual(ledger.scan()["total"]["tasks"]["skills"], 2)

    def test_launches_are_counted_when_the_lead_does_not_report_its_subagents(self):
        self.events(*[{"ts": T0 + i, "event": "PreToolUse", "session": "s", "host": "codex", "tool": "Agent", "tool_use_id": f"call_{i}"}
                      for i in range(3)])
        self.assertEqual(ledger.scan()["total"]["tasks"], {"subagents": 3, "skills": 0, "subagent_minutes": 0.0, "failed": 0})

    def test_events_survive_the_log_starting_afresh(self):
        def skill(i: int) -> dict:
            return {"ts": T0 + i, "event": "PreToolUse", "session": "s", "tool": "Skill", "tool_use_id": f"toolu_{i}", "skill": "sympy"}
        self.events(skill(0), name="events.old.jsonl")
        self.events(skill(1), skill(2))
        self.assertEqual(ledger.scan()["total"]["tasks"]["skills"], 3)  # the first scan also reads the file put aside earlier
        # past 8 MB the hook renames events.jsonl to events.old.jsonl and starts an empty one
        self.events(skill(3))
        log = self.root / ".dashboard" / "events.jsonl"
        log.replace(log.with_name("events.old.jsonl"))
        self.events(skill(4))
        self.assertEqual(ledger.scan()["total"]["tasks"]["skills"], 5)
        self.assertEqual(ledger.scan()["total"]["tasks"]["skills"], 5)

    def test_experiment_units_hours_and_devices(self):
        self.status("✅ 完成", "✅ 完成", "✅ 完成", "🔄 进行中")
        self.stages((T0, "2 理论建模 + 实验方案"), (T0 + 1000, "3 实验"))
        self.unit("sgd", "lr=0.1_seed=0_aaaa", status="done", started=T0 + 1100, updated=T0 + 90000, active_seconds=3600, device="local-gpu-0")
        self.unit("sgd", "lr=0.1_seed=1_bbbb", status="running", started=T0 + 1200, updated=T0 + 90000, active_seconds=1800.0, device="local-gpu-0")
        self.unit("sgd", "lr=0.1_seed=2_cccc", status="failed", started=T0 + 1300, updated=T0 + 1400, active_seconds=90, device="")
        self.unit("old", "u", status="done", started=T0 + 100, updated=T0 + 7300)  # written before active time was recorded
        (self.root / "experiments" / "results" / "sgd" / "broken").mkdir()
        (self.root / "experiments" / "results" / "sgd" / "broken" / "state.json").write_text("{not json", encoding="utf-8")
        result = ledger.scan()
        self.assertEqual(result["total"]["experiments"], [
            {"exp": "old", "units": 1, "done": 1, "failed": 0, "hours": 2.0, "device": "unknown", "estimated": True},
            {"exp": "sgd", "units": 1, "done": 0, "failed": 1, "hours": 0.03, "device": "unknown", "estimated": False},
            {"exp": "sgd", "units": 2, "done": 1, "failed": 0, "hours": 1.5, "device": "local-gpu-0", "estimated": False}])
        self.assertEqual([[e["exp"] for e in s["experiments"]] for s in result["stages"]], [["old"], ["sgd", "sgd"]])
        self.assertIn(["units_estimated", 1, ""], result["coverage"]["note_codes"])
        # the unit folder is deleted to run it again under the same name: the hours already spent stay counted
        shutil.rmtree(self.root / "experiments" / "results" / "sgd" / "lr=0.1_seed=0_aaaa")
        self.unit("sgd", "lr=0.1_seed=0_aaaa", status="running", started=T0 + 95000, updated=T0 + 95100, active_seconds=100, device="local-gpu-0")
        again = {(e["exp"], e["device"]): e for e in ledger.scan()["total"]["experiments"]}
        self.assertEqual((again[("sgd", "local-gpu-0")]["units"], again[("sgd", "local-gpu-0")]["hours"]), (3, 1.53))

    def test_reviewer_model_and_effort_reach_the_ledger_through_ask_reviewer(self):
        (self.root / "theory").mkdir()
        for name in ("proofs.md", "setup.md"):
            (self.root / "theory" / name).write_text("Lemma 1.", encoding="utf-8")

        def fake_run(cmd, prompt):
            Path(cmd[cmd.index("-o") + 1]).write_text("looks fine", encoding="utf-8")
            return 0, "", ""
        argv = ["ask_reviewer.py", "--reviewer", "gpt", "--task", "proof", "--file", "theory/proofs.md", "--model", "gpt-test-5", "--effort", "high"]
        with mock.patch.object(ask_reviewer, "find", return_value="codex"), mock.patch.object(ask_reviewer, "run", fake_run), \
                mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(ask_reviewer.main(), 0)
            sys.argv = [*argv[:6], "theory/setup.md"]  # nothing chosen: the CLI's own model, and the effort this tool always passes
            self.assertEqual(ask_reviewer.main(), 0)
        ends = [json.loads(line) for line in (self.root / ".dashboard" / "events.jsonl").read_text(encoding="utf-8").splitlines()
                if '"ReviewerEnd"' in line]
        self.assertEqual([(e["model"], e["effort"], e["exit_code"]) for e in ends], [("gpt-test-5", "high", 0), ("", "low", 0)])
        self.assertEqual({(r["reviewer"], r["model"]): r["count"] for r in ledger.scan()["total"]["reviews"]},
                         {("gpt", "gpt-test-5"): 1, ("gpt", "default"): 1})


class Safety(Sandbox):
    def fill(self) -> None:
        self.status("🔄 进行中")
        self.stages((T0 + 50, "0 澄清想法"))
        self.write(self.main, [*self.other_lines(), *[self.claude("msg_1", "req_1", T0 + 1)] * 2, self.claude("msg_2", "req_2", T0 + 60)])
        self.write(self.claude_dir / "sess-1" / "subagents" / "agent-a1.jsonl", [self.claude("msg_3", "req_3", T0 + 70, agent="a1")])
        self.write(self.rollout("in-project"), self.codex("in-project", str(self.root), [("resp_1", T0 + 80, 1234567, 234567, 50, 30)]))
        self.agy("conv-root", [(1, T0 + 90, 1000, 25000000, 50)])
        self.events({"ts": T0 + 90, "event": "UserPromptSubmit", "session": "conv-root", "host": "agy"},
                    {"ts": T0 + 91, "event": "SubagentStart", "session": "s", "agent_id": "agent-1", "agent_type": "researcher"},
                    {"ts": T0 + 400, "event": "SubagentStop", "session": "s", "agent_id": "agent-1", "result": SECRET},
                    {"ts": T0 + 92, "event": "PreToolUse", "session": "s", "tool": "Skill", "tool_use_id": "toolu_3", "skill_args": SECRET},
                    {"ts": T0 + 93, "event": "PreToolUse", "session": "s", "tool": "Agent", "tool_use_id": "toolu_1", "description": SECRET, "task": SECRET},
                    {"ts": T0 + 100, "event": "ReviewerStart", "run_id": f"proof_{SECRET}_gemini_1", "reviewer": "gemini", "files": [SECRET]},
                    {"ts": T0 + 9000, "event": "ReviewerEnd", "run_id": f"proof_{SECRET}_gemini_1", "exit_code": 1, "note": SECRET, "model": "", "effort": ""})
        self.unit("sgd", f"unit-{SECRET}", status="done", started=T0 + 100, updated=T0 + 200, active_seconds=20000, device="local-cpu")

    def test_no_text_no_path_and_no_account_detail_is_kept(self):
        self.fill()
        result = ledger.scan()
        self.assertEqual(result["total"]["tokens"]["requests"], 5)  # everything was read ...
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            self.assertEqual(ledger.main(["show"]), 0)
            self.assertEqual(ledger.main(["show", "--json"]), 0)
        kept = self.ledger_bytes().decode("utf-8") + json.dumps(result, ensure_ascii=False) + shown.getvalue()
        self.assertGreater(len(kept), 2000)
        for planted in (SECRET, self.tmp.name, "my project", "稀有夹", "elsewhere", str(Path.home().name), "lr=0.1"):
            self.assertNotIn(planted.lower(), kept.lower(), f"{planted!r} must not be in the ledger")  # ... and only numbers and ids kept
        for name in ("cursor.json", "tasks.json", "requests.jsonl", "stages.jsonl"):
            self.assertTrue((self.root / ".dashboard" / "ledger" / name).is_file(), name)
        self.assertEqual(sorted(p.name for p in (self.root / ".dashboard" / "ledger").iterdir()),
                         ["cursor.json", "requests.jsonl", "stages.jsonl", "tasks.json"], "no temp files are left behind")
        self.assertEqual(set(self.kept()[0]), {"ts", "host", "session", "agent", "model", "in", "cache_read", "cache_write", "out", "thinking", "key"})

    def test_only_the_ledger_folder_is_written(self):
        self.fill()
        def tree() -> dict:
            return {str(p.relative_to(self.tmp)): p.read_bytes() for p in sorted(self.tmp.rglob("*"))
                    if p.is_file() and ".dashboard/ledger" not in p.as_posix()}
        before = tree()
        ledger.scan()
        ledger.scan()
        self.assertEqual(tree(), before, "the tools' records and the project's own files are only read")

    def test_sentences_in_both_languages_hold_no_money_and_no_share_of_a_quota(self):
        self.fill()
        ledger.scan()
        texts = {}
        for language in ("zh", "en", ""):
            self.language(language)
            data = ledger.load()  # the same scan, told in the language chosen now
            lines = data["plain"] + data["caveats"] + data["coverage"]["notes"] + [s["label"] for s in data["stages"]] \
                + [line for s in data["stages"] for line in s["plain"]]
            texts[language] = "\n".join(lines)
            self.assertGreaterEqual(len(data["plain"]), 6)
            for mark in ("$", "¥", "￥", "€", "£", "%", "USD", "usd", "RMB", "美元", "人民币", "dollar", "配额", "quota of"):
                self.assertNotIn(mark, texts[language], f"{mark!r} in the {language or 'default'} sentences")
            self.assertNotIn("{", texts[language])
        self.assertEqual(texts[""], texts["zh"], "no language chosen means Chinese")
        self.assertNotRegex(texts["en"], r"[\u4e00-\u9fff]")
        self.assertRegex(texts["zh"], r"[\u4e00-\u9fff]")
        for needle in ("5 requests", "1 million of new input", "25.2 million of context read again", "115 written", "1 subagent task,", "about 5 minutes",
                       "1 skill use.", "1 outside reviewer call,", "of which 1 did not succeed", "1 unit, 1 finished", "5.6 hours",
                       "local-cpu", "claude-test-1 (Claude Code) 3 requests", "gpt-test-5 (Codex) 1 request.", "1 request, 135 tokens", "0 Clarify the idea",
                       "Before tracking started", "not a bill"):
            self.assertIn(needle, texts["en"])
        for needle in ("5 次请求", "新读入 100.1 万", "重复读取的上下文 2523.5 万", "子任务 1 个", "外部审稿 1 次", "5.6 小时", "0 澄清想法",
                       "开始记录之前", "不是账单"):
            self.assertIn(needle, texts["zh"])

    def test_sources_that_cannot_be_read_become_notes_not_errors(self):
        self.fill()
        ledger.scan()
        self.write(self.main, [self.claude("msg_9", "req_9", T0 + 99)], mode="a")
        self.write(self.claude_dir / "sess-2.jsonl", ["\x00\x01 binary rubbish", '{"type":"assistant","usage"', "[]", "null"])
        real = ledger._lines

        def locked(path, offset=0, packed=False):
            if path == self.main:
                raise PermissionError(f"[WinError 32] {path}")
            return real(path, offset, packed)
        with mock.patch.object(ledger, "_lines", locked), \
                mock.patch.object(ledger, "_scan_codex", side_effect=RuntimeError(f"bug near {self.root}")), \
                mock.patch.object(ledger, "_scan_units", side_effect=RuntimeError("boom")):
            shutil.rmtree(ledger.AGY_HOME)
            result = ledger.scan()
        self.assertEqual({k: result["coverage"][k] for k in ("claude", "codex", "agy")}, {"claude": "partial", "codex": "partial", "agy": "partial"})
        self.assertEqual(sorted(result["coverage"]["note_codes"]),
                         [["agy_missing", 1, "agy"], ["failed", "RuntimeError", "codex"], ["gone", 0, "agy"], ["unreadable", 1, "claude"]])
        self.assertEqual(len(result["coverage"]["notes"]), 4)
        self.assertNotIn(self.tmp.name, json.dumps(result, ensure_ascii=False))
        self.assertEqual(result["total"]["tokens"]["requests"], 5, "what was counted before stays")
        self.assertEqual(ledger.scan()["total"]["tokens"]["requests"], 6, "and the locked record is read the next time")

    def test_a_result_that_cannot_be_saved_is_still_returned(self):
        self.fill()
        with mock.patch.object(ledger, "_write", side_effect=PermissionError("read-only")):
            result = ledger.scan()
        self.assertEqual(result["total"]["tokens"]["requests"], 5)
        self.assertIn(["save_failed", "PermissionError", ""], result["coverage"]["note_codes"])
        self.assertEqual(ledger.scan()["total"]["tokens"]["requests"], 5)
        self.assertEqual(ledger.load()["total"]["tokens"]["requests"], 5)

    def test_command_line(self):
        self.fill()
        self.language("en")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(ledger.main(["mark-stage"]), 0)
            self.assertEqual(out.getvalue(), "")
            self.assertEqual(ledger.main(["scan"]), 0)
        self.assertIn(" 5 requests", out.getvalue())
        self.assertIn("By stage:", out.getvalue())
        self.assertIn(".dashboard/ledger.json", out.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(ledger.main(["show", "--json"]), 0)
        self.assertEqual(json.loads(out.getvalue())["total"]["tokens"]["requests"], 5)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err, \
                mock.patch.object(ledger, "load", side_effect=RuntimeError(SECRET)):
            self.assertEqual(ledger.main(["show"]), 1)
        self.assertEqual(err.getvalue().strip(), "Could not count the usage (RuntimeError).")


class Damaged(Sandbox):
    """Records and ledger files that are damaged, hostile, very long, or written by a clock that was wrong."""

    def skill(self, i: int, **extra) -> dict:
        return {"ts": T0 + i, "event": "PreToolUse", "session": "s", "tool": "Skill", "tool_use_id": f"toolu_{i}", **extra}

    def test_offsets_in_a_damaged_cursor_are_not_trusted(self):
        self.write(self.main, [self.claude("msg_1", "req_1", T0), self.claude("msg_2", "req_2", T0)])
        self.events(self.skill(1))
        ledger.scan()
        path = self.root / ".dashboard" / "ledger" / "cursor.json"
        for bad in (-3, True):
            data = json.loads(path.read_text(encoding="utf-8"))
            data["events"] = bad
            for entry in data["files"].values():
                entry["o"] = bad
            path.write_text(json.dumps(data), encoding="utf-8")
            result = ledger.scan()
            self.assertEqual(result["coverage"]["note_codes"], [], f"offset {bad!r}")
            self.assertEqual((result["total"]["tokens"]["requests"], result["total"]["tasks"]["skills"]), (2, 1))
        self.write(self.main, [self.claude("msg_3", "req_3", T0)], mode="a")
        self.events(self.skill(2))
        result = ledger.scan()
        self.assertEqual((result["total"]["tokens"]["requests"], result["total"]["tasks"]["skills"]), (3, 2))

    def test_one_hostile_line_in_the_activity_log_does_not_stop_the_count_for_good(self):
        self.events(self.skill(0, host=["codex"]), self.skill(1), self.skill(2, host={"a": 1}, agent_id=["x"], tool_use_id={"y": 1}))
        with open(self.root / ".dashboard" / "events.jsonl", "ab") as f:
            f.write(b'{"ts": 5, "event": "PreToolUse", "tool": "Skill", "x": ' + b"[" * 100000 + b"\n")
        self.events(self.skill(3))
        result = ledger.scan()
        self.assertNotIn("events_failed", [code for code, *_ in result["coverage"]["note_codes"]])
        self.assertEqual(result["total"]["tasks"]["skills"], 4)
        self.events(self.skill(4))
        self.assertEqual(ledger.scan()["total"]["tasks"]["skills"], 5, "the lines after it are read, once")

    def test_deeply_nested_json_is_skipped_like_any_unreadable_line(self):
        nested = '{"type":"assistant","message":{"usage":' + "[" * 100000
        self.write(self.main, [nested, self.claude("msg_1", "req_1", T0)])
        result = ledger.scan()
        self.assertEqual((result["total"]["tokens"]["requests"], result["coverage"]["claude"]), (1, "ok"))
        self.assertEqual(result["coverage"]["note_codes"], [])
        # stages.jsonl too: mark_stage() is called on every dashboard refresh and must never raise
        self.status("🔄 进行中")
        log = self.root / ".dashboard" / "ledger" / "stages.jsonl"
        log.write_text('{"ts": 1, "stage": ' + "[" * 100000 + "\n", encoding="utf-8")
        ledger.mark_stage()
        self.assertEqual([r["stage"] for r in ledger._stages()], ["0 澄清想法"])

    def test_units_without_a_real_start_time_do_not_count_years(self):
        self.unit("a", "no-start", status="done", updated=T0 + 100)
        self.unit("a", "zero-start", status="done", started=0, updated=T0 + 100)
        # a clock set years ahead while it ran: no more time than has really passed since it started
        self.unit("b", "ahead", status="done", started=T0, updated=time.time() + 10 * 365 * 86400)
        hostile = self.root / "experiments" / "results" / "0" / "0" / "state.json"  # listed first
        hostile.parent.mkdir(parents=True)
        hostile.write_text("[" * 100000, encoding="utf-8")
        hours = {e["exp"]: e["hours"] for e in ledger.scan()["total"]["experiments"]}
        self.assertEqual(hours["a"], 0)
        self.assertLessEqual(hours["b"], (time.time() - T0) / 3600 + 0.01)

    def test_numbers_that_are_not_numbers_never_reach_ledger_json(self):
        self.unit("sgd", "u", status="done", started=T0, updated=T0 + 100, active_seconds=100)
        self.events({"ts": T0, "event": "SubagentStart", "session": "s", "agent_id": "agent-1"},
                    {"ts": T0 + 60, "event": "SubagentStop", "session": "s", "agent_id": "agent-1"})
        ledger.scan()
        shutil.rmtree(self.root / "experiments")
        path = self.root / ".dashboard" / "ledger" / "tasks.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        for unit in data["units"].values():
            unit["secs"] = float("nan")
        for agent in data["agents"].values():
            agent["end"] = float("inf")
        path.write_text(json.dumps(data), encoding="utf-8")  # as a damaged or hand-edited file may hold them
        result = ledger.scan()

        def refuse(word: str):
            raise AssertionError(f"{word} in ledger.json: the dashboard cannot read it")
        json.loads((self.root / ".dashboard" / "ledger.json").read_text(encoding="utf-8"), parse_constant=refuse)
        self.assertEqual(result["total"]["experiments"][0]["hours"], 0)
        self.assertEqual(result["total"]["tasks"]["subagent_minutes"], 0)

    def test_a_clock_that_was_set_back_neither_repeats_nor_misplaces_stages(self):
        self.status("✅ 完成", "🔄 进行中")
        self.stages((time.time() + 3600, "0 澄清想法"))  # noted while the clock was an hour fast
        for _ in range(3):  # the dashboard restarts in between: its memory of the last look is gone
            ledger.mark_stage()
            ledger._SEEN.clear()
        self.assertEqual([r["stage"] for r in ledger._stages()], ["0 澄清想法", "1 文献与新颖性"])
        self.write(self.main, [self.claude("msg_1", "req_1", time.time() + 1)])
        result = ledger.scan()
        self.assertEqual((result["stages"][-1]["stage"], result["stages"][-1]["tokens"]["requests"]), ("1 文献与新颖性", 1))
        self.assertEqual(len(ledger._stages()), 2)

    def test_an_activity_log_that_started_afresh_and_grew_past_the_old_offset(self):
        self.events(self.skill(0), self.skill(1))
        ledger.scan()
        self.events(self.skill(2))
        log = self.root / ".dashboard" / "events.jsonl"
        log.replace(log.with_name("events.old.jsonl"))
        self.events(self.skill(3), self.skill(4), self.skill(5))  # longer than what was read before, by the next scan
        self.assertEqual(ledger.scan()["total"]["tasks"]["skills"], 6)
        self.assertEqual(ledger.scan()["total"]["tasks"]["skills"], 6)
        # put aside twice before a scan: the old file is another one, and it is read from its start
        self.events(self.skill(6))
        log.replace(log.with_name("events.old.jsonl"))
        self.events(*[self.skill(i) for i in range(7, 12)])
        log.replace(log.with_name("events.old.jsonl"))
        self.events(*[self.skill(i) for i in range(12, 19)])
        self.assertEqual(ledger.scan()["total"]["tasks"]["skills"], 18)  # 6 is lost with the file that was replaced

    @unittest.skipUnless(sys.platform == "win32", "the 260-character limit is Windows'")
    def test_records_deeper_than_260_characters_are_read_on_windows(self):
        self.addCleanup(shutil.rmtree, "\\\\?\\" + str(self.tmp), True)
        deep = self.claude_dir / "sess-1" / "subagents" / "workflows" / ("wf_" + "w" * 150) / "agent-b2.jsonl"
        self.assertGreater(len(str(deep)), 260)
        self.write(Path("\\\\?\\" + str(deep)), [self.claude("msg_2", "req_2", T0, agent="b2")])
        self.write(self.main, [self.claude("msg_1", "req_1", T0)])
        result = ledger.scan()
        self.assertEqual(sorted(r["key"] for r in self.kept()), ["c:msg_1:req_1", "c:msg_2:req_2"])
        self.assertEqual(result["coverage"]["claude"], "ok")
        self.assertEqual(ledger.scan()["total"], result["total"])

    def test_a_project_path_with_characters_beyond_the_basic_plane(self):
        root = self.tmp / "实验 🧪 lab"
        ledger.ROOT = root
        (root / ".dashboard").mkdir(parents=True)
        # Claude Code (JavaScript) replaces each UTF-16 unit: an emoji becomes two dashes
        name = "".join("--" if ord(c) > 0xFFFF else c if c.isascii() and c.isalnum() else "-" for c in str(root))
        self.write(ledger.CLAUDE_HOME / "projects" / name / "sess-1.jsonl", [self.claude("msg_1", "req_1", T0, cwd=str(root))])
        result = ledger.scan()
        self.assertEqual((result["total"]["tokens"]["requests"], result["coverage"]["claude"]), (1, "ok"))

    def test_a_second_scan_at_the_same_time_waits_and_writes_nothing(self):
        self.write(self.main, [self.claude("msg_1", "req_1", T0)])
        ledger.scan()
        self.write(self.main, [self.claude("msg_2", "req_2", T0)], mode="a")
        folder = self.root / ".dashboard" / "ledger"
        before = {p.name: p.read_bytes() for p in folder.iterdir()}
        with open(folder / "requests.jsonl", "a+b") as other:  # another process is scanning just now
            ledger._try_lock(other)
            with mock.patch.object(ledger, "LOCK_WAIT_S", 0.3):
                started = time.monotonic()
                result = ledger.scan()
                self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(result["total"]["tokens"]["requests"], 1, "the last saved result")
        self.assertEqual({p.name: p.read_bytes() for p in folder.iterdir()}, before)
        self.assertEqual(ledger.scan()["total"]["tokens"]["requests"], 2)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["cursor.json", "requests.jsonl", "stages.jsonl", "tasks.json"])


class Helpers(unittest.TestCase):
    def test_round_numbers_move_up_to_the_next_word(self):
        self.assertEqual([ledger._n(v, "en") for v in (999_960, 999_960_000)], ["1 million", "1 billion"])
        self.assertEqual(ledger._n(99_999_999, "zh"), "1 亿")
        self.assertIsNone(ledger._epoch("0001-01-01T00:00:00Z"))

    def test_times_are_read_as_utc(self):
        self.assertEqual(ledger._epoch("2026-12-19T23:08:01.250Z"), ledger._epoch("2026-12-19T23:08:01Z") + 0.25)
        self.assertEqual(ledger._epoch("1970-01-02T00:00:00Z"), 86400.0)
        self.assertEqual(ledger._epoch("1970-01-02T00:00:00"), 86400.0)
        self.assertEqual(ledger._epoch("1970-01-02T08:00:00.123456789+08:00"), 86400.123456789)
        self.assertEqual(ledger._epoch(12.5), 12.5)
        for bad in (None, True, "", "soon", "2026-13-40T00:00:00Z", float("nan"), -1, [1]):
            self.assertIsNone(ledger._epoch(bad))

    def test_only_ids_and_model_names_get_through(self):
        self.assertEqual(ledger._tag("claude-fable-5-2[1m]"), "claude-fable-5-2[1m]")
        self.assertEqual(ledger._tag("C:\\Users\\Some One/secret file.txt"), "C:UsersSomeOnesecretfile.txt")
        self.assertEqual(ledger._tag({"a": 1}), "")
        self.assertEqual(len(ledger._tag("x" * 500)), 80)

    def test_numbers_as_people_say_them(self):
        self.assertEqual([ledger._n(v, "en") for v in (0, 9999, 12345, 1500000, 2000000000)],
                         ["0", "9,999", "12.3 thousand", "1.5 million", "2 billion"])
        self.assertEqual([ledger._n(v, "zh") for v in (0, 9999, 12345, 1500000, 250000000)], ["0", "9999", "1.2 万", "150 万", "2.5 亿"])
        self.assertEqual([ledger._time(v, "en") for v in (5, 60, 5399, 5400, 36000)],
                         ["under a minute", "1 minutes", "90 minutes", "1.5 hours", "10 hours"])


if __name__ == "__main__":
    unittest.main()

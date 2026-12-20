"""Tests for tools/board.py. Every test works in a throw-away folder; the real project is never touched."""
from __future__ import annotations

import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import board  # noqa: E402
import team_config  # noqa: E402

STAGES = [("澄清想法", "—"), ("文献与新颖性", "🚦 关卡 1"), ("理论建模 + 实验方案", "🚦 关卡 2"), ("实验", "🚦 关卡 3"),
          ("写作", "—"), ("审稿与修改", "🚦 关卡 4"), ("定稿", "🚦 关卡 5")]
MARK = {"todo": "⬜ 未开始", "active": "🔄 进行中", "gate": "🚦 等待用户", "rework": "↺ 返工中", "done": "✅ 完成"}


class Sandbox(unittest.TestCase):
    """Point board.py at an empty project in a temp folder whose name has a space and Chinese in it."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ear board 看板-"))
        self._saved = [(board, "ROOT", board.ROOT), (team_config, "PATH", team_config.PATH), (team_config, "ROOT", team_config.ROOT),
                       (board, "LOCK_WAIT_S", board.LOCK_WAIT_S), (board, "MOST", dict(board.MOST)), (board, "_now", board._now)]
        board.ROOT = team_config.ROOT = self.tmp
        team_config.PATH = self.tmp / "team.json"
        self.file = self.tmp / "BOARD.json"
        for rel in ("theory/theorems.md", "experiments/RESULTS.md", "experiments/结果 图.png"):
            (self.tmp / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.tmp / rel).write_text("x", encoding="utf-8")

    def tearDown(self):
        for module, name, value in self._saved:
            setattr(module, name, value)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def language(self, code: str) -> None:
        team_config.PATH.write_text(json.dumps({"language": code}), encoding="utf-8")

    def status(self, *states: str) -> None:
        """Write a STATUS.md whose stages 0, 1, 2 … are in the given states (the rest: not started)."""
        states = list(states) + ["todo"] * (7 - len(states))
        rows = [f"| {n} {name} | {MARK[states[n]]} | {gate} |" for n, (name, gate) in enumerate(STAGES)]
        text = "# 研究进度\n\n**当前阶段：** 测试\n\n| 阶段 | 状态 | 关卡 |\n|---|---|---|\n" + "\n".join(rows) + "\n"
        (self.tmp / "STATUS.md").write_text(text, encoding="utf-8")

    def run_cli(self, *args: str, stdin: str = "") -> tuple[int, str, str]:
        out, err, old = io.StringIO(), io.StringIO(), sys.stdin
        sys.stdin = io.StringIO(stdin)
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                try:
                    code = board.main(list(args))
                except SystemExit as e:  # argparse leaves this way on wrong usage and on --help
                    code = e.code
        finally:
            sys.stdin = old
        return code, out.getvalue(), err.getvalue()

    def ok(self, *args: str) -> str:
        code, out, err = self.run_cli(*args)
        self.assertEqual(code, 0, err)
        return out

    def seed(self) -> None:
        """A small board with one approach, two outputs of it, one unrelated output and a story."""
        board.apply({
            "headline": "We test a penalty term.",
            "approaches": [{"id": "penalty", "title": "Quadratic penalty", "idea": "Add a squared penalty."},
                           {"id": "barrier", "title": "Log barrier", "idea": "Keep iterates inside."}],
            "outputs": [{"id": "bound", "stage": 2, "title": "Bound", "summary": "Error halves.", "files": ["theory/theorems.md"], "approach": "penalty"},
                        {"id": "old-bound", "stage": 2, "title": "Old bound", "summary": "Weaker.", "approach": "penalty"},
                        {"id": "survey", "stage": 1, "title": "Survey", "summary": "Nobody did this."},
                        {"id": "barrier-run", "stage": 3, "title": "Barrier run", "summary": "Stable.", "approach": "barrier"}],
            "storyline": ["Read", {"text": "Prove with penalty", "approach": "penalty"}, {"text": "Try barrier", "approach": "barrier"}, "Write"],
            "now": 2,
        })
        board.apply({"outputs": [{"id": "old-bound", "status": "replaced", "replaced_by": "bound", "why": "A tighter one exists."}]})


class Shape(Sandbox):
    def test_missing_file_gives_the_full_empty_board_and_writes_nothing(self):
        got = board.load()
        self.assertEqual(got, {**board.empty(), "damaged": False, "unreadable": False})
        for key in ("headline", "storyline", "verdict", "risks", "approaches", "outputs", "next", "history"):
            self.assertIn(key, got)
        self.assertEqual(got["verdict"]["advice"], "unknown")
        self.assertFalse(self.file.exists())
        self.assertEqual(self.run_cli("show")[0], 0)
        self.assertFalse(self.file.exists())

    def test_the_file_is_utf8_json_with_a_note_and_no_leftovers(self):
        board.apply({"headline": "罚项能让训练更稳吗？先证明，再做实验 🙂"})
        raw = self.file.read_bytes()
        self.assertIn("罚项能让训练更稳吗？先证明，再做实验 🙂".encode("utf-8"), raw)  # readable in an editor, not \\u escapes
        self.assertTrue(raw.endswith(b"\n") and b"\r" not in raw)
        data = json.loads(raw.decode("utf-8"))
        self.assertIn("board.py", data["_note"])
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir() if p.is_file()), ["BOARD.json"])  # no temp, no lock next to it
        self.assertTrue((self.tmp / ".dashboard" / "board.lock").is_file())
        self.assertEqual(board.load()["headline"], "罚项能让训练更稳吗？先证明，再做实验 🙂")

    def test_a_temp_file_left_by_a_killed_writer_is_cleared_once_it_is_old(self):
        import os
        old, fresh = self.tmp / ".BOARD.json.1.1.tmp", self.tmp / ".BOARD.json.2.2.tmp"
        for path in (old, fresh):
            path.write_text("half", encoding="utf-8")
        os.utime(old, (1, 1))
        board.apply({"headline": "x"})
        self.assertEqual((old.exists(), fresh.exists()), (False, True))  # the fresh one may belong to a live writer

    def test_non_ascii_text_and_paths_round_trip(self):
        board.apply({"approaches": [{"id": "fa-1", "title": "罚函数法", "idea": "加一个二次罚项：‖g(x)‖²", "evidence": ["experiments\\结果 图.png"]}],
                     "risks": [{"id": "diao-can", "text": "罚项权重 ρ 可能要逐个数据集调", "level": "medium", "plan": "先试三个值"}],
                     "next": {"text": "跑第一个实验", "needs_you": "批准下载清单"}})
        got = board.load()
        self.assertEqual(got["approaches"][0]["idea"], "加一个二次罚项：‖g(x)‖²")
        self.assertEqual(got["approaches"][0]["evidence"], ["experiments/结果 图.png"])  # forward slashes, whatever was typed
        self.assertEqual(got["risks"][0]["text"], "罚项权重 ρ 可能要逐个数据集调")
        self.assertEqual(got["next"], {"text": "跑第一个实验", "needs_you": "批准下载清单"})
        self.assertIn("罚函数法", self.ok("show"))

    def test_text_is_kept_on_one_line(self):
        board.apply({"headline": "  two\n lines\t here  "})
        self.assertEqual(board.load()["headline"], "two lines here")


class Commands(Sandbox):
    def test_headline_and_next(self):
        self.assertIn("We test a penalty term.", self.ok("headline", "We test a penalty term."))
        out = self.ok("next", "Run the first experiment.", "--needs-you", "Approve the download list.")
        self.assertIn("Run the first experiment.", out)
        self.assertIn("Approve the download list.", out)
        self.ok("next", "Write the paper.")
        self.assertEqual(board.load()["next"], {"text": "Write the paper.", "needs_you": ""})  # an old request does not linger

    def test_story_sets_steps_and_moves_the_mark(self):
        self.ok("story", "Read", "Formalise", "Prove", "Experiment", "--now", "2")
        self.assertEqual([s["state"] for s in board.load()["storyline"]], ["done", "now", "todo", "todo"])
        self.ok("story", "--now", "4")  # same steps, only the mark moves
        got = board.load()["storyline"]
        self.assertEqual([s["text"] for s in got], ["Read", "Formalise", "Prove", "Experiment"])
        self.assertEqual([s["state"] for s in got], ["done", "done", "done", "now"])
        self.ok("story", "--done")
        self.assertEqual({s["state"] for s in board.load()["storyline"]}, {"done"})
        self.ok("story", "--now", "0")
        self.assertEqual({s["state"] for s in board.load()["storyline"]}, {"todo"})
        self.ok("story", "--now", "1", "A", "B", "C")  # the steps may also come after the option
        self.assertEqual([(s["text"], s["state"]) for s in board.load()["storyline"]], [("A", "now"), ("B", "todo"), ("C", "todo")])

    def test_story_refuses_too_few_too_many_and_a_mark_outside(self):
        self.ok("story", "A", "B", "C")
        before = self.file.read_bytes()
        for args in (("story", "A", "B"), ("story", *"ABCDEFGH"), ("story", "--now", "4"), ("story",), ("story", "--approach", "2=x"),
                     ("story", "A", "B", "C", "--approach", "9=x"), ("story", "A", "B", "C", "--approach", "2=nobody")):
            code, _, err = self.run_cli(*args)
            self.assertEqual(code, 1, args)
            self.assertTrue(err.strip(), args)
            self.assertEqual(self.file.read_bytes(), before, args)

    def test_verdict_takes_its_stage_from_status_md(self):
        self.status("done", "done", "active")
        out = self.ok("verdict", "careful", "--why", "Only for small steps.", "--feasibility", "medium", "--feasibility-why", "One GPU is enough.")
        self.assertIn("Only for small steps.", out)
        v = board.load()["verdict"]
        self.assertEqual((v["advice"], v["feasibility"], v["as_of_stage"]), ("careful", "medium", 2))
        self.assertGreater(v["updated"], 0)
        self.ok("verdict", "stop", "--why", "It diverges.", "--feasibility", "low", "--feasibility-why", "No data.", "--stage", "3")
        self.assertEqual((board.load()["verdict"]["advice"], board.load()["verdict"]["as_of_stage"]), ("stop", 3))

    def test_verdict_needs_its_reasons(self):
        for patch in ({"verdict": {"advice": "go"}}, {"verdict": {"advice": "go", "why": "x", "feasibility": "high"}},
                      {"verdict": {"advice": "maybe", "why": "x"}}, {"verdict": {"advice": "go", "why": "x", "as_of_stage": 7}},
                      {"verdict": "go"}):
            with self.assertRaises(board.BoardError, msg=patch):
                board.apply(patch)
        self.assertFalse(self.file.exists())
        self.assertEqual(self.run_cli("verdict", "go", "--feasibility", "high", "--feasibility-why", "x")[0], 2)  # --why is not optional

    def test_approach_add_then_update_only_what_is_given(self):
        self.ok("approach", "penalty", "Quadratic penalty", "--idea", "Add a squared penalty.")
        first = board.load()["approaches"][0]
        self.assertEqual((first["status"], first["ended"]), ("trying", 0.0))
        self.assertGreater(first["started"], 0)
        out = self.ok("approach", "penalty", "--status", "works", "--result", "Converges on all five.", "--evidence", "experiments/RESULTS.md")
        self.assertIn("Converges on all five.", out)
        got = board.load()["approaches"]
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0]["title"], got[0]["idea"], got[0]["status"]), ("Quadratic penalty", "Add a squared penalty.", "works"))
        self.assertEqual(got[0]["evidence"], ["experiments/RESULTS.md"])
        self.assertEqual(got[0]["started"], first["started"])
        self.assertGreater(got[0]["ended"], 0)
        self.ok("approach", "penalty", "--status", "trying")
        self.assertEqual(board.load()["approaches"][0]["ended"], 0.0)

    def test_output_withdraw_and_replace(self):
        self.ok("output", "bound", "--stage", "2", "Convergence bound", "--summary", "Error halves.", "--file", "theory/theorems.md")
        self.ok("output", "bound-2", "Tighter bound", "--summary", "Error quarters.", "--stage", "3")
        got = {o["id"]: o for o in board.load()["outputs"]}
        self.assertEqual((got["bound"]["title"], got["bound"]["stage"], got["bound"]["files"]), ("Convergence bound", 2, ["theory/theorems.md"]))
        out = self.ok("replace", "bound", "--by", "bound-2", "--why", "A tighter one exists.")
        self.assertIn("bound-2", out)
        got = {o["id"]: o for o in board.load()["outputs"]}
        self.assertEqual((got["bound"]["status"], got["bound"]["replaced_by"], got["bound"]["why"]), ("replaced", "bound-2", "A tighter one exists."))
        self.ok("withdraw", "bound-2", "--why", "The proof had a gap.")
        self.assertEqual({o["id"]: o["status"] for o in board.load()["outputs"]}, {"bound": "replaced", "bound-2": "withdrawn"})
        self.ok("output", "bound-2", "--summary", "Error quarters, gap closed.")  # giving it again makes it stand again
        again = {o["id"]: o for o in board.load()["outputs"]}["bound-2"]
        self.assertEqual((again["status"], again["why"], again["title"]), ("current", "", "Tighter bound"))

    def test_output_takes_its_stage_from_status_md(self):
        self.status("done", "gate")
        self.ok("output", "survey", "Survey", "--summary", "Nobody did this.")
        self.assertEqual(board.load()["outputs"][0]["stage"], 1)

    def test_re_adding_an_id_updates_it(self):
        self.ok("output", "survey", "Survey", "--summary", "First.")
        first = board.load()["outputs"][0]
        self.ok("output", "survey", "--summary", "Second.")
        got = board.load()["outputs"]
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0]["summary"], got[0]["added"]), ("Second.", first["added"]))
        self.assertGreater(got[0]["updated"], first["updated"])

    def test_risk_and_risk_done(self):
        out = self.ok("risk", "tuning", "The weight may need tuning.", "--level", "medium", "--plan", "Try three weights.")
        self.assertIn("Try three weights.", out)
        self.ok("risk", "tuning", "--level", "high")
        self.assertEqual(board.load()["risks"], [{"id": "tuning", "text": "The weight may need tuning.", "level": "high", "plan": "Try three weights."}])
        self.ok("risk-done", "tuning")
        got = board.load()
        self.assertEqual(got["risks"], [])
        self.assertEqual(got["history"][-1], {"ts": got["updated"], "what": "risk-done:tuning", "text": "The weight may need tuning."})
        self.assertEqual(self.run_cli("risk-done", "tuning")[0], 1)

    def test_an_unknown_id_is_named_instead_of_made(self):
        self.language("en")
        for args in (("drop", "nobody", "--why", "x"), ("withdraw", "nothing", "--why", "x"), ("risk", "ghost", "--plan", "x"),
                     ("approach", "ghost", "--result", "x"), ("replace", "nothing", "--by", "other", "--why", "x")):
            code, _, err = self.run_cli(*args)
            self.assertEqual(code, 1, args)
            self.assertIn(args[1], err)
            self.assertIn("There is no", err)
        self.assertFalse(self.file.exists())

    def test_show_puts_dead_ends_in_their_own_section(self):
        self.language("en")
        self.seed()
        self.ok("drop", "penalty", "--why", "It diverged on 3 of 5 datasets.")
        text = self.ok("show")
        alive, dead = text.split("Paths that did not work")
        self.assertIn("Log barrier", alive)
        self.assertIn("barrier-run", alive)
        self.assertNotIn("Quadratic penalty:", alive)
        self.assertIn("Quadratic penalty", dead)
        self.assertIn("It diverged on 3 of 5 datasets.", dead)
        self.assertIn("old-bound", dead)

    def test_help_explains_everything_with_a_worked_example(self):
        code, out, _ = self.run_cli("--help")
        self.assertEqual(code, 0)
        for word in ("show", "headline", "story", "verdict", "approach", "drop", "output", "withdraw", "replace", "risk-done", "next",
                     "apply", "check", "--allow-missing", "--json", "drop penalty --why", '"risks_done"'):
            self.assertIn(word, out)
        self.assertEqual(self.run_cli("output", "--help")[0], 0)

    def test_a_text_after_an_option_is_put_back_where_older_pythons_lose_it(self):
        import argparse  # what argparse before 3.12 hands back for: output o1 --stage 2 "Title" / story --now 1 A B C
        args = argparse.Namespace(cmd="output", id="o1", title=None, stage=2)
        self.assertEqual((board._late(args, ["Title"]), args.title), ([], "Title"))
        args = argparse.Namespace(cmd="story", steps=[], now=1)
        self.assertEqual((board._late(args, ["A", "B", "C"]), args.steps), ([], ["A", "B", "C"]))
        args = argparse.Namespace(cmd="risk", id="r", text="given")
        self.assertEqual((board._late(args, ["stray"]), args.text), (["stray"], "given"))  # really one word too many
        args = argparse.Namespace(cmd="output", id="o1", title=None)
        self.assertEqual(board._late(args, ["Title", "stray"]), ["Title", "stray"])
        self.assertEqual(board._late(argparse.Namespace(cmd="approach", title=None), ["--oops"]), ["--oops"])
        self.assertEqual(board._late(argparse.Namespace(cmd="headline", text="t"), ["stray"]), ["stray"])

    def test_wrong_usage_is_exit_code_2(self):
        for args in ((), ("nonsense",), ("risk", "a", "text", "--level", "huge"), ("headline",), ("headline", "a", "stray"),
                     ("story", "A", "B", "C", "--now", "1", "--done")):
            self.assertEqual(self.run_cli(*args)[0], 2, args)
        self.assertFalse(self.file.exists())


class Validation(Sandbox):
    def setUp(self):
        super().setUp()
        self.seed()
        self.before = self.file.read_bytes()

    def refused(self, patch: object, *words: str, allow_missing: bool = False) -> str:
        with self.assertRaises(board.BoardError) as caught:
            board.apply(patch, allow_missing=allow_missing)
        self.assertEqual(self.file.read_bytes(), self.before)
        for word in words:
            self.assertIn(word, str(caught.exception))
        return str(caught.exception)

    def test_bad_ids(self):
        for bad in ("Penalty", "has space", "-lead", "under_score", "x" * 41, "", "中文", 7, None):
            self.refused({"approaches": [{"id": bad, "title": "t", "idea": "i"}]})
            self.refused({"outputs": [{"id": bad, "title": "t", "summary": "s"}]})
            self.refused({"risks": [{"id": bad, "text": "t", "level": "low"}]})
        self.assertEqual(self.run_cli("approach", "Bad_Id", "t", "--idea", "i")[0], 1)
        self.assertEqual(self.file.read_bytes(), self.before)

    def test_bad_levels_and_states(self):
        self.refused({"risks": [{"id": "r", "text": "t", "level": "huge"}]}, "huge")
        self.refused({"risks": [{"id": "r", "text": "t"}]})
        self.refused({"approaches": [{"id": "penalty", "status": "abandoned"}]}, "abandoned")
        self.refused({"outputs": [{"id": "bound", "status": "gone"}]}, "gone")
        self.refused({"outputs": [{"id": "bound", "stage": 9}]})
        self.refused({"outputs": [{"id": "bound", "stage": "2"}]})
        self.refused({"storyline": ["a", "b", {"text": "c", "state": "later"}]}, "later")

    def test_missing_reasons(self):
        self.refused({"approaches": [{"id": "penalty", "status": "dropped"}]}, "penalty")
        self.refused({"approaches": [{"id": "penalty", "status": "dropped", "why_dropped": "   "}]})
        self.refused({"outputs": [{"id": "bound", "status": "withdrawn"}]}, "bound")
        self.refused({"outputs": [{"id": "survey", "status": "replaced", "why": "x"}]})  # replaced by what?
        self.refused({"outputs": [{"id": "survey", "status": "replaced", "why": "x", "replaced_by": "survey"}]})
        self.refused({"outputs": [{"id": "survey", "status": "replaced", "why": "x", "replaced_by": "nothing"}]})
        code, _, err = self.run_cli("drop", "penalty", "--why", "")
        self.assertEqual((code, self.file.read_bytes()), (1, self.before))
        self.assertTrue(err.strip())

    def test_paths_must_be_relative_inside_and_there(self):
        outside = self.tmp.parent / "ear-board-outside.txt"
        for bad in ("../" + outside.name, "theory/../../x.md", str(self.tmp / "theory" / "theorems.md"), "/etc/passwd", "~/notes.md",
                    "C:/Windows/win.ini", "C:\\Windows\\win.ini", ".", "", "theory/nothing-here.md", 5):
            self.refused({"outputs": [{"id": "bound", "files": [bad]}]})
            self.refused({"approaches": [{"id": "penalty", "evidence": [bad]}]})
        self.refused({"outputs": [{"id": "bound", "files": ["../x.md"]}]}, allow_missing=True)  # outside stays outside
        self.refused({"outputs": [{"id": "bound", "files": "theory"}], "approaches": [{"id": "penalty", "evidence": {"a": 1}}]})
        self.refused({"outputs": [{"id": "bound", "files": [f"theory/{n}.md" for n in range(9)]}]}, allow_missing=True)
        self.assertEqual(self.run_cli("output", "bound", "--file", "theory/nothing-here.md")[0], 1)
        self.assertEqual(self.file.read_bytes(), self.before)

    def test_paths_are_tidied_and_allow_missing_lets_a_future_file_in(self):
        board.apply({"outputs": [{"id": "bound", "files": ["theory\\theorems.md", "./theory/../theory/theorems.md", " experiments/RESULTS.md ", "theory"]}]})
        self.assertEqual(board.load()["outputs"][0]["files"], ["theory/theorems.md", "experiments/RESULTS.md", "theory"])
        self.assertEqual(self.run_cli("output", "bound", "--file", "paper/main.tex", "--allow-missing")[0], 0)
        self.assertEqual(board.load()["outputs"][0]["files"], ["paper/main.tex"])
        self.assertEqual(self.run_cli("drop", "penalty", "--why", "x")[0], 0)  # old paths are not checked again by other changes

    def test_too_long_texts(self):
        self.language("en")
        self.refused({"headline": "x" * 201}, "201", "200")
        self.refused({"headline": ""})
        self.refused({"headline": 5})
        self.refused({"approaches": [{"id": "a", "title": "t" * 81, "idea": "i"}]}, "81")
        self.refused({"outputs": [{"id": "bound", "summary": "多" * 401}]}, "401")
        self.refused({"risks": [{"id": "r", "text": "t" * 201, "level": "low"}]})
        self.refused({"next": {"text": "t", "needs_you": "y" * 301}})
        self.refused({"storyline": ["a", "b", "c" * 121]})
        self.refused({"verdict": {"advice": "go", "why": "w" * 401}})
        board.apply({"headline": "多" * 200})  # the limit counts characters, not bytes

    def test_unknown_keys_and_wrong_shapes(self):
        self.refused({"headlin": "typo"}, "headlin")
        self.refused({"history": []}, "history")
        self.refused({"approaches": [{"id": "penalty", "titel": "typo"}]}, "titel")
        self.refused({"outputs": [{"id": "bound", "file": ["theory/theorems.md"]}]}, "file")
        self.refused({"next": {"text": "t", "need_you": "typo"}}, "need_you")
        self.refused({})
        for patch in ([], "headline", None, {"risks": "r"}, {"risks": ["r"]}, {"risks_done": 3}, {"storyline": "a"}, {"next": 3}, {"now": "soon"},
                      {"now": 2.5}, {"now": True}, {"now": 5}):
            self.refused(patch)

    def test_lists_do_not_grow_without_end(self):
        board.MOST["risks"] = 2
        board.apply({"risks": [{"id": "a", "text": "t", "level": "low"}, {"id": "b", "text": "t", "level": "low"}]})
        self.before = self.file.read_bytes()
        self.refused({"risks": [{"id": "c", "text": "t", "level": "low"}]})
        board.apply({"risks": [{"id": "a", "level": "high"}]})  # updating a full list still works
        board.apply({"risks_done": ["b"], "risks": [{"id": "c", "text": "t", "level": "low"}]})
        self.assertEqual([r["id"] for r in board.load()["risks"]], ["a", "c"])

    def test_every_problem_is_named_at_once(self):
        self.language("en")
        text = self.refused({"headline": "", "risks": [{"id": "r", "text": "t", "level": "huge"}], "outputs": [{"id": "bound", "files": ["nope.md"]}]})
        for word in ("headline", "huge", "nope.md"):
            self.assertIn(word, text)

    def test_a_refusal_on_an_empty_project_creates_no_file(self):
        self.file.unlink()
        with self.assertRaises(board.BoardError):
            board.apply({"headline": ""})
        self.assertFalse(self.file.exists())


class Drop(Sandbox):
    def test_drop_cascades_and_erases_nothing(self):
        self.seed()
        out = self.ok("drop", "penalty", "--why", "It diverged on 3 of 5 datasets.")
        self.assertIn("It diverged on 3 of 5 datasets.", out)
        got = board.load()
        approach = {a["id"]: a for a in got["approaches"]}
        self.assertEqual((approach["penalty"]["status"], approach["penalty"]["why_dropped"]), ("dropped", "It diverged on 3 of 5 datasets."))
        self.assertGreater(approach["penalty"]["ended"], 0)
        self.assertEqual(approach["barrier"]["status"], "trying")
        outputs = {o["id"]: o for o in got["outputs"]}
        self.assertEqual(len(outputs), 4)  # still all there
        self.assertEqual(outputs["bound"]["status"], "withdrawn")
        self.assertIn("It diverged on 3 of 5 datasets.", outputs["bound"]["why"])
        self.assertIn("Quadratic penalty", outputs["bound"]["why"])
        self.assertEqual(outputs["bound"]["files"], ["theory/theorems.md"])
        self.assertEqual((outputs["old-bound"]["status"], outputs["old-bound"]["why"]), ("replaced", "A tighter one exists."))  # as it was
        self.assertEqual((outputs["survey"]["status"], outputs["barrier-run"]["status"]), ("current", "current"))
        self.assertEqual([s["state"] for s in got["storyline"]], ["done", "dropped", "todo", "todo"])
        whats = [h["what"] for h in got["history"]]
        self.assertIn("approach-drop:penalty", whats)
        self.assertIn("output-withdraw:bound", whats)
        self.assertEqual(board.check(), [])

    def test_a_dropped_step_stays_dropped_when_the_mark_moves(self):
        self.seed()
        self.ok("drop", "penalty", "--why", "Diverged.")
        self.ok("story", "--now", "3")
        self.assertEqual([s["state"] for s in board.load()["storyline"]], ["done", "dropped", "now", "todo"])
        self.assertEqual(self.run_cli("story", "--now", "2")[0], 1)  # a dropped step cannot be where we are
        self.ok("story", "Read", "Prove with penalty", "Try barrier", "--approach", "2=penalty", "--now", "3")  # a new story naming the dead end
        self.assertEqual([s["state"] for s in board.load()["storyline"]], ["done", "dropped", "now"])

    def test_drop_through_apply_also_withdraws_an_output_added_in_the_same_patch(self):
        self.seed()
        board.apply({"approaches": [{"id": "penalty", "status": "dropped", "why_dropped": "Diverged."}],
                     "outputs": [{"id": "last-run", "stage": 3, "title": "Last run", "summary": "Diverged.", "approach": "penalty"}]})
        self.assertEqual({o["id"]: o["status"] for o in board.load()["outputs"]}["last-run"], "withdrawn")

    def test_a_dropped_approach_can_be_taken_up_again(self):
        self.seed()
        self.ok("drop", "penalty", "--why", "Diverged.")
        self.ok("approach", "penalty", "--result", "noted")  # no --status: it stays dropped
        self.assertEqual(board.load()["approaches"][0]["status"], "dropped")
        self.ok("approach", "penalty", "--status", "trying")
        got = board.load()
        self.assertEqual((got["approaches"][0]["status"], got["approaches"][0]["why_dropped"], got["approaches"][0]["ended"]), ("trying", "", 0.0))
        self.assertEqual({o["id"]: o["status"] for o in got["outputs"]}["bound"], "withdrawn")  # results come back only when re-added
        self.assertIn("approach-drop:penalty", [h["what"] for h in got["history"]])  # the drop stays on record


class History(Sandbox):
    def test_history_grows_in_order_with_times_that_never_go_back(self):
        board._now = lambda: 1000.0  # a clock that stands still
        for n in range(5):
            board.apply({"headline": f"Step {n}"})
        got = board.load()
        self.assertEqual([h["text"] for h in got["history"]], [f"Step {n}" for n in range(5)])
        self.assertEqual({h["what"] for h in got["history"]}, {"headline"})
        times = [h["ts"] for h in got["history"]]
        self.assertEqual(times, sorted(set(times)))
        self.assertEqual(got["updated"], times[-1])

    def test_history_keeps_only_the_latest(self):
        board.MOST["history"] = 6
        for n in range(10):
            board.apply({"headline": f"Step {n}", "next": {"text": f"Then {n}"}})
        got = board.load()["history"]
        self.assertEqual(len(got), 6)
        self.assertEqual([h["text"] for h in got], ["Step 7", "Then 7", "Step 8", "Then 8", "Step 9", "Then 9"])
        self.assertEqual(len(json.loads(self.file.read_text(encoding="utf-8"))["history"]), 6)

    def test_the_default_cap_is_300_and_notes_are_short(self):
        self.assertEqual(board.MOST["history"], 300)
        board.apply({"storyline": ["s" * 120] * 7})
        self.assertLessEqual(len(board.load()["history"][0]["text"]), board.CAP["note"])


class Damaged(Sandbox):
    def test_a_damaged_file_is_kept_aside_never_silently_replaced(self):
        self.language("en")
        junk = "{\"headline\": \"half a fi".encode("utf-8")
        self.file.write_bytes(junk)
        got = board.load()
        self.assertEqual(got, {**board.empty(), "damaged": True, "unreadable": False})
        self.assertEqual(self.file.read_bytes(), junk)  # reading changes nothing
        self.assertEqual(len(board.check()), 1)
        code, out, err = self.run_cli("show")
        self.assertEqual(code, 0)
        self.assertIn("damaged", err)
        with self.assertRaises(board.BoardError):
            board.apply({"headline": ""})
        self.assertFalse((self.tmp / "BOARD.json.bad").exists())  # a refused change keeps nothing aside either
        code, out, err = self.run_cli("headline", "A fresh start.")
        self.assertEqual(code, 0)
        self.assertIn("BOARD.json.bad", err)
        self.assertEqual((self.tmp / "BOARD.json.bad").read_bytes(), junk)
        got = board.load()
        self.assertEqual((got["headline"], got["damaged"]), ("A fresh start.", False))
        self.assertEqual(got["history"][0]["what"], "kept-aside")
        self.assertEqual(board.check(), [])

    def test_an_earlier_kept_copy_is_not_overwritten(self):
        self.file.write_text(json.dumps({"headline": "h", "updated": 10 ** 400, "verdict": {"updated": 1e999}}), encoding="utf-8")
        self.assertEqual((board.load()["headline"], board.load()["updated"], board.load()["damaged"]), ("h", 0.0, False))  # odd numbers do not break it
        self.file.write_bytes(b"[" * 200000)
        self.assertTrue(board.load()["damaged"])
        self.file.unlink()
        for junk in (b"not json", b"[1, 2, 3]", b"\xff\xfe\x00garbage"):
            self.file.write_bytes(junk)
            self.assertTrue(board.load()["damaged"], junk)
            board.apply({"headline": "Again."})
        self.assertEqual((self.tmp / "BOARD.json.bad").read_bytes(), b"not json")
        self.assertEqual((self.tmp / "BOARD.json.bad.2").read_bytes(), b"[1, 2, 3]")
        self.assertEqual((self.tmp / "BOARD.json.bad.3").read_bytes(), b"\xff\xfe\x00garbage")

    def test_a_hand_edited_file_with_bad_parts_still_loads_and_is_backed_up_before_the_next_write(self):
        self.language("en")
        edited = {"headline": "By hand", "storyline": ["just a string", {"text": "ok", "state": "weird"}], "verdict": {"advice": "maybe", "as_of_stage": 99},
                  "risks": [{"id": "r1", "text": "t", "level": "low"}, {"id": "BAD ID"}, {"id": "r1", "text": "twice"}], "approaches": "none",
                  "outputs": [{"id": "o1", "title": "T", "files": ["a.md", 5], "status": "current", "added": "yesterday"}], "next": ["x"],
                  "history": [{"ts": 1, "what": "headline", "text": "By hand"}, "junk"], "extra": 1}
        raw = json.dumps(edited).encode("utf-8")
        self.file.write_bytes(raw)
        got = board.load()
        self.assertFalse(got["damaged"])
        self.assertEqual(got["headline"], "By hand")
        self.assertEqual(got["storyline"], [{"text": "ok", "state": "todo", "approach": ""}])
        self.assertEqual((got["verdict"]["advice"], got["verdict"]["as_of_stage"]), ("unknown", 0))
        self.assertEqual([r["id"] for r in got["risks"]], ["r1"])
        self.assertEqual((got["approaches"], got["next"]), ([], {"text": "", "needs_you": ""}))
        self.assertEqual((got["outputs"][0]["files"], got["outputs"][0]["added"], got["outputs"][0]["replaced_by"]), (["a.md"], 0.0, ""))
        self.assertEqual(len(got["history"]), 1)
        self.assertEqual(self.file.read_bytes(), raw)
        findings = board.check()
        self.assertTrue(any("risks[2]" in f and "approaches" in f for f in findings), findings)
        board.apply({"headline": "By tool"})
        self.assertEqual((self.tmp / "BOARD.json.bad").read_bytes(), raw)
        self.assertEqual(board.load()["risks"], [{"id": "r1", "text": "t", "level": "low", "plan": ""}])

    def test_a_well_formed_file_is_never_copied_aside(self):
        board.apply({"headline": "One."})
        board.apply({"headline": "Two."})
        self.assertEqual([p.name for p in self.tmp.glob("BOARD.json*")], ["BOARD.json"])

    def test_a_file_that_cannot_be_opened_is_not_taken_for_an_empty_board(self):
        self.file.mkdir()  # stands in for a file that another program holds
        with self.assertRaises(board.BoardError):
            board.apply({"headline": "x"})
        self.assertTrue(self.file.is_dir())
        self.assertEqual(self.run_cli("headline", "x")[0], 1)


class Concurrency(Sandbox):
    def test_threads_lose_no_update(self):
        errors: list[BaseException] = []

        def work(k: int) -> None:
            try:
                for n in range(5):
                    board.apply({"outputs": [{"id": f"t{k}-{n}", "stage": 3, "title": f"Run {k}.{n}", "summary": "ok"}]})
            except BaseException as e:  # noqa: BLE001 - reported below
                errors.append(e)

        threads = [threading.Thread(target=work, args=(k,)) for k in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        got = board.load()
        self.assertEqual(sorted(o["id"] for o in got["outputs"]), sorted(f"t{k}-{n}" for k in range(8) for n in range(5)))
        self.assertEqual(len(got["history"]), 40)
        self.assertEqual(len({h["ts"] for h in got["history"]}), 40)  # one write after the other, each with its own time

    def test_processes_lose_no_update(self):
        code = ("import sys\nfrom pathlib import Path\nsys.path.insert(0, sys.argv[1])\nimport board, team_config\n"
                "board.ROOT = team_config.ROOT = Path(sys.argv[2])\nteam_config.PATH = board.ROOT / 'team.json'\n"
                "for n in range(4):\n    board.apply({'outputs': [{'id': f'p{sys.argv[3]}-{n}', 'stage': 3, 'title': 'Run', 'summary': 'ok'}]})\n")
        procs = [subprocess.Popen([sys.executable, "-c", code, str(ROOT / "tools"), str(self.tmp), str(k)],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) for k in range(4)]
        for p in procs:
            _, err = p.communicate(timeout=120)
            self.assertEqual(p.returncode, 0, err.decode("utf-8", "replace"))
        got = board.load()
        self.assertEqual(sorted(o["id"] for o in got["outputs"]), sorted(f"p{k}-{n}" for k in range(4) for n in range(4)))
        self.assertEqual(len(got["history"]), 16)

    def test_a_held_lock_makes_a_writer_wait_and_then_say_so_plainly(self):
        self.language("en")
        board.apply({"headline": "Before."})
        board.LOCK_WAIT_S = 0.2
        handle = open(self.tmp / ".dashboard" / "board.lock", "a+b")
        try:
            try:
                board._try_lock(handle)
            except ImportError:
                self.skipTest("no file locks on this platform")
            code, _, err = self.run_cli("headline", "During.")
            self.assertEqual(code, 1)
            self.assertIn("Another program", err)
            self.assertEqual(board.load()["headline"], "Before.")
            board._try_lock(handle, unlock=True)
        finally:
            handle.close()
        self.ok("headline", "After.")
        self.assertEqual(board.load()["headline"], "After.")


class Check(Sandbox):
    def test_a_fresh_project_and_a_tidy_board_have_no_findings(self):
        shutil.copy(ROOT / "STATUS.md", self.tmp / "STATUS.md")  # the template as shipped: nothing started
        self.assertEqual(board._status(), {"stage": 0, "gate": None, "started": False})
        self.assertEqual(board.check(), [])
        self.assertEqual(self.run_cli("check")[0], 0)
        self.status("active")
        self.assertEqual(board.check(), [])  # still in stage 0: an empty headline is fine

    def test_status_md_is_read_stage_by_stage(self):
        self.status("done", "done", "gate")
        self.assertEqual(board._status(), {"stage": 2, "gate": 2, "started": True})
        self.status("done", "done", "rework")
        self.assertEqual(board._status(), {"stage": 2, "gate": 1, "started": True})
        self.status("done")
        self.assertEqual(board._status(), {"stage": 0, "gate": None, "started": True})  # stage 0 has no gate
        self.status("done", "done", "done", "done", "active")
        self.assertEqual(board._status(), {"stage": 4, "gate": 3, "started": True})
        (self.tmp / "STATUS.md").unlink()
        self.assertEqual(board._status(), {"stage": 0, "gate": None, "started": False})

    def test_empty_headline_once_the_project_left_stage_0(self):
        self.language("en")
        self.status("done", "active")
        found = board.check()
        self.assertEqual(len(found), 1)
        self.assertIn("where we stand", found[0])
        board.apply({"headline": "We read the literature."})
        self.assertEqual(board.check(), [])

    def test_verdict_older_than_the_newest_gate(self):
        self.language("en")
        board.apply({"headline": "h"})
        self.status("done", "gate")
        found = board.check()
        self.assertEqual(len(found), 1)
        self.assertIn("no advice", found[0])
        self.ok("verdict", "go", "--why", "Nobody did this.", "--feasibility", "high", "--feasibility-why", "Small data.")
        self.assertEqual(board.check(), [])
        self.status("done", "done", "active")
        self.assertEqual(board.check(), [])  # working towards gate 2: the stage-1 advice is still the newest
        self.status("done", "done", "gate")
        found = board.check()
        self.assertEqual(len(found), 1)
        self.assertIn("stage 2", found[0])
        self.assertIn("stage 1", found[0])
        self.ok("verdict", "careful", "--why", "Proof holds for small steps.", "--feasibility", "medium", "--feasibility-why", "One GPU.")
        self.assertEqual(board.check(), [])

    def stage_began(self, *rows: tuple[float, str]) -> None:
        """What tools/ledger.py notes in .dashboard/ledger/stages.jsonl each time STATUS.md moves to another stage."""
        path = self.tmp / ".dashboard" / "ledger" / "stages.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps({"ts": ts, "stage": s}, ensure_ascii=False) + "\n" for ts, s in rows), encoding="utf-8")

    def test_headline_and_current_step_older_than_the_stage_at_its_gate(self):
        self.language("en")
        clock = [1000.0]
        board._now = lambda: clock[0]
        verdict = ("verdict", "go", "--why", "Fine.", "--feasibility", "high", "--feasibility-why", "Small.")
        self.status("done", "active")
        self.stage_began((900.0, "1 文献与新颖性"))
        board.apply({"headline": "We read.", "storyline": ["Read", "Prove", "Test"], "now": 1})
        clock[0] = 2000.0
        self.status("done", "gate")
        self.ok(*verdict)
        self.assertEqual(board.check(), [], "both were written during stage 1")
        clock[0] = 3000.0
        self.status("done", "done", "active")
        self.stage_began((900.0, "1 文献与新颖性"), (2500.0, "2 理论建模 + 实验方案"))
        self.assertEqual(board.check(), [], "working towards gate 2: not at a gate yet")
        self.status("done", "done", "gate")
        clock[0] = 3500.0
        self.ok(*verdict)
        found = board.check()
        self.assertEqual(len(found), 2, found)
        self.assertTrue(any("where we stand" in f and "stage 2" in f and "headline" in f for f in found), found)
        self.assertTrue(any("line of thinking" in f and "stage 2" in f and "--now" in f for f in found), found)
        self.ok("headline", "We proved it.")
        self.assertEqual(len(board.check()), 1)
        self.ok("story", "--now", "2")
        self.assertEqual(board.check(), [])
        self.language("zh")
        board.apply({"headline": "旧的一句。"})
        clock[0] = 9000.0
        self.stage_began((900.0, "1 文献与新颖性"), (5000.0, "2 理论建模 + 实验方案"))
        found = board.check()
        self.assertEqual(len(found), 2)
        self.assertTrue(all("阶段 2" in f for f in found), found)

    def test_no_stage_record_means_no_finding_about_old_text(self):
        """Without the noted start of the stage (an older project, or the record was deleted) nothing can be told."""
        board._now = lambda: 1000.0
        board.apply({"headline": "h", "storyline": ["a", "b", "c"], "now": 1})
        self.ok("verdict", "go", "--why", "w", "--feasibility", "high", "--feasibility-why", "f", "--stage", "2")
        self.status("done", "done", "gate")
        self.assertEqual(board.check(), [])
        self.stage_began((5000.0, "1 文献与新颖性"))  # the newest note is about another stage: it says nothing about stage 2
        self.assertEqual(board.check(), [])
        for text in ("", "not json\n", '{"ts": "x", "stage": 2}\n'):
            (self.tmp / ".dashboard" / "ledger" / "stages.jsonl").write_text(text, encoding="utf-8")
            self.assertEqual(board.check(), [])

    def test_files_that_disappeared(self):
        self.language("en")
        self.seed()
        board.apply({"approaches": [{"id": "barrier", "evidence": ["experiments/RESULTS.md"]}]})
        self.assertEqual(board.check(), [])
        (self.tmp / "theory" / "theorems.md").unlink()
        (self.tmp / "experiments" / "RESULTS.md").unlink()
        found = board.check()
        self.assertEqual(len(found), 2)
        self.assertTrue(any("barrier" in f and "experiments/RESULTS.md" in f for f in found))
        self.assertTrue(any("bound" in f and "theory/theorems.md" in f for f in found))
        board.apply({"outputs": [{"id": "bound", "status": "withdrawn", "why": "The file is gone."}]})
        self.assertEqual(len(board.check()), 1)  # a withdrawn result no longer has to have its files

    def test_current_output_of_a_dropped_approach(self):
        self.language("en")
        self.seed()
        self.ok("drop", "penalty", "--why", "Diverged.")
        self.assertEqual(board.check(), [])
        self.ok("output", "post-mortem", "Why the penalty fails", "--summary", "The weight explodes.", "--approach", "penalty")
        found = board.check()
        self.assertEqual(len(found), 1)
        self.assertIn("post-mortem", found[0])
        code, out, _ = self.run_cli("check")
        self.assertEqual(code, 1)
        self.assertIn("post-mortem", out)
        self.ok("output", "post-mortem", "--approach", "")  # it stands on its own
        self.assertEqual(board.check(), [])


class Apply(Sandbox):
    PATCH = {"headline": "We test a penalty term.",
             "storyline": ["Read", {"text": "Prove", "approach": "penalty"}, "Experiment"], "now": 2,
             "verdict": {"advice": "careful", "why": "Small steps only.", "feasibility": "medium", "feasibility_why": "One GPU.", "as_of_stage": 2},
             "approaches": [{"id": "penalty", "title": "Quadratic penalty", "idea": "Add a squared penalty.", "status": "trying", "result": "",
                             "evidence": ["theory/theorems.md"]}],
             "outputs": [{"id": "bound", "stage": 2, "title": "Bound", "summary": "Error halves.", "files": ["theory/theorems.md"], "approach": "penalty"}],
             "risks": [{"id": "tuning", "text": "Needs tuning.", "level": "medium", "plan": "Try three."}],
             "next": {"text": "Run it.", "needs_you": ""}}

    def test_the_documented_example_goes_in_as_a_whole(self):
        got = board.apply(self.PATCH)
        self.assertEqual(got, board.load())
        self.assertEqual((got["headline"], got["verdict"]["as_of_stage"], got["next"]["text"]), ("We test a penalty term.", 2, "Run it."))
        self.assertEqual([s["state"] for s in got["storyline"]], ["done", "now", "todo"])
        self.assertEqual((len(got["approaches"]), len(got["outputs"]), len(got["risks"])), (1, 1, 1))
        self.assertEqual([h["what"] for h in got["history"]],
                         ["headline", "approach-add:penalty", "output-add:bound", "story", "verdict:careful", "risk-add:tuning", "next"])
        self.assertEqual(len({h["ts"] for h in got["history"]}), 1)  # one change, one moment

    def test_one_wrong_part_and_nothing_is_written(self):
        board.apply({"headline": "Before."})
        before = self.file.read_bytes()
        for key, wrong in (("risks", [{"id": "tuning", "text": "t", "level": "huge"}]), ("outputs", [{"id": "bound", "title": "t", "summary": "s", "files": ["../x"]}]),
                           ("next", {"text": ""}), ("now", 9), ("verdict", {"advice": "go"}), ("oops", 1)):
            with self.assertRaises(board.BoardError, msg=key):
                board.apply({**self.PATCH, key: wrong})
            self.assertEqual(self.file.read_bytes(), before, key)
        self.assertEqual(board.load()["approaches"], [])

    def test_apply_from_a_file_and_from_standard_input(self):
        path = self.tmp / "改动 changes.json"
        path.write_text("\ufeff" + json.dumps(self.PATCH, ensure_ascii=False), encoding="utf-8")  # a BOM, as Windows editors write
        out = self.ok("apply", str(path))
        self.assertIn("We test a penalty term.", out)
        self.assertEqual(board.load()["outputs"][0]["id"], "bound")
        code, out, _ = self.run_cli("apply", "-", "--json", stdin=json.dumps({"risks_done": ["tuning"], "next": "Write it up."}))
        self.assertEqual(code, 0)
        self.assertEqual((json.loads(out)["risks"], json.loads(out)["next"]["text"]), ([], "Write it up."))

    def test_apply_with_a_bad_file_says_so_and_changes_nothing(self):
        (self.tmp / "bad.json").write_text("{not json", encoding="utf-8")
        for name in ("bad.json", "missing.json"):
            code, _, err = self.run_cli("apply", str(self.tmp / name))
            self.assertEqual(code, 1)
            self.assertIn(name, err)
            self.assertNotIn("Traceback", err)
        self.assertFalse(self.file.exists())

    def test_allow_missing_reaches_apply(self):
        patch = {"outputs": [{"id": "draft", "stage": 4, "title": "Draft", "summary": "Soon.", "files": ["paper/main.tex"]}]}
        with self.assertRaises(board.BoardError):
            board.apply(patch)
        self.assertEqual(board.apply(patch, allow_missing=True)["outputs"][0]["files"], ["paper/main.tex"])


class Languages(Sandbox):
    def test_chinese_is_the_default_and_english_on_request(self):
        for code, word, refusal in (("", "现在到哪了", "错误："), ("zh", "现在到哪了", "错误："), ("en", "Where we stand", "Error: ")):
            self.language(code)
            self.assertIn(word, self.ok("show"))
            _, _, err = self.run_cli("headline", "")
            self.assertTrue(err.startswith(refusal), err)
            self.assertEqual(board.lang(), "en" if code == "en" else "zh")

    def test_both_languages_have_the_same_texts(self):
        self.assertEqual(set(board.TEXT["zh"]), set(board.TEXT["en"]))
        for key in board.TEXT["zh"]:
            fields = [sorted(set(__import__("re").findall(r"\{(\w+)\}", board.TEXT[code][key]))) for code in ("zh", "en")]
            self.assertEqual(fields[0], fields[1], key)

    def test_every_finding_and_section_reads_in_both_languages(self):
        self.seed()
        self.status("done", "done", "gate")
        board.apply({"outputs": [{"id": "post", "stage": 3, "title": "T", "summary": "S", "approach": "penalty"}], "risks": [{"id": "r", "text": "t", "level": "high"}]})
        self.ok("drop", "penalty", "--why", "Diverged.")
        self.ok("output", "post", "--file", "theory/theorems.md")
        (self.tmp / "theory" / "theorems.md").unlink()
        seen = {}
        for code in ("zh", "en"):
            self.language(code)
            seen[code] = (board.check(), self.ok("show"))
            self.assertEqual(len(seen[code][0]), 3, seen[code][0])
        self.assertNotEqual(seen["zh"][0], seen["en"][0])
        self.assertIn("没走通的路", seen["zh"][1])
        self.assertIn("Paths that did not work", seen["en"][1])
        self.assertFalse(any("\u4e00" <= ch <= "\u9fff" for ch in "".join(seen["en"][0])))


class Json(Sandbox):
    def test_every_command_prints_valid_json(self):
        calls = [
            (("headline", "We test a penalty term."), "headline"),
            (("story", "Read", "Prove", "Experiment", "--now", "1"), "storyline"),
            (("verdict", "go", "--why", "w", "--feasibility", "high", "--feasibility-why", "f"), "verdict"),
            (("approach", "penalty", "Quadratic penalty", "--idea", "Squared."), "approaches"),
            (("output", "bound", "--stage", "2", "Bound", "--summary", "Halves.", "--file", "theory/theorems.md", "--approach", "penalty"), "outputs"),
            (("output", "bound-2", "Bound 2", "--summary", "Quarters."), "outputs"),
            (("replace", "bound", "--by", "bound-2", "--why", "Tighter."), "outputs"),
            (("withdraw", "bound-2", "--why", "Gap."), "outputs"),
            (("risk", "tuning", "Needs tuning.", "--level", "low"), "risks"),
            (("risk-done", "tuning"), "risks"),
            (("next", "Run it.", "--needs-you", "Approve."), "next"),
            (("drop", "penalty", "--why", "Diverged."), "approaches"),
            (("show",), "history"),
            (("check",), "findings"),
        ]
        for args, key in calls:
            code, out, err = self.run_cli(*args, "--json")
            self.assertEqual(code, 0, (args, err))
            self.assertIn(key, json.loads(out), args)
        self.assertEqual(json.loads(self.run_cli("drop", "penalty", "--json", "--why", "Again.")[1]).keys(), {"approaches", "outputs", "storyline"})
        shown = json.loads(self.run_cli("show", "--json")[1])
        self.assertEqual(shown, board.load())

    def test_an_error_is_json_too(self):
        code, out, err = self.run_cli("risk", "Bad Id", "t", "--level", "low", "--json")
        self.assertEqual(code, 1)
        self.assertIn("Bad Id", json.loads(out)["error"])
        self.assertTrue(err.strip())
        self.status("done", "active")
        code, out, _ = self.run_cli("check", "--json")
        self.assertEqual(code, 1)
        self.assertEqual(len(json.loads(out)["findings"]), 1)

    def test_the_tool_runs_as_a_script_on_a_pipe_that_is_not_utf8(self):
        script = ("import sys\nfrom pathlib import Path\nsys.path.insert(0, sys.argv[1])\nimport board, team_config\n"
                  "board.ROOT = team_config.ROOT = Path(sys.argv[2])\nteam_config.PATH = board.ROOT / 'team.json'\n"
                  "sys.exit(board.main(sys.argv[3:]))\n")
        done = subprocess.run([sys.executable, "-c", script, str(ROOT / "tools"), str(self.tmp), "headline", "罚项能让训练更稳吗？", "--json"],
                              capture_output=True, timeout=120, env={**__import__("os").environ, "PYTHONIOENCODING": "ascii"})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout.decode("utf-8")), {"headline": "罚项能让训练更稳吗？"})


class Hostile(Sandbox):
    """Input that is broken, odd or made to do harm: a plain refusal, never a traceback, never lost data."""

    def symlink(self, link: Path, target: Path) -> None:
        import os
        try:
            os.symlink(target, link)
        except (OSError, NotImplementedError):
            self.skipTest("this system does not let us make symbolic links")

    def test_an_id_with_a_trailing_line_break_is_refused(self):
        for bad in ("penalty\n", "a\n"):
            with self.assertRaises(board.BoardError):
                board.apply({"approaches": [{"id": bad, "title": "T", "idea": "I"}]})
            with self.assertRaises(board.BoardError):
                board.apply({"risks": [{"id": "r", "text": "t", "level": "low"}], "risks_done": [bad]})
        self.assertFalse(self.file.exists())
        self.file.write_text(json.dumps({"approaches": [{"id": "a\n", "title": "T", "idea": "I"}]}), encoding="utf-8")
        self.assertEqual(board.load()["approaches"], [])  # a hand-edited one is left out, not taken in

    def test_broken_unicode_and_control_characters_never_crash_or_reach_the_screen(self):
        got = board.apply({"headline": "a\ud800b\x1b[2Jc\u202ed\x00e",
                           "next": {"text": "run\x07 it", "needs_you": "x\udcff"}})
        self.assertEqual(got["headline"], "a\ufffdb[2Jcde")
        self.assertEqual(got["next"], {"text": "run it", "needs_you": "x\ufffd"})
        self.file.read_bytes().decode("utf-8")  # the file is valid UTF-8
        code, out, err = self.run_cli("headline", "x\udcffy\x1b]0;pwned\x07")
        self.assertEqual(code, 0, err)
        self.assertNotIn("\x1b", out)
        self.file.write_text('{"headline": "hand \\u001b[31m \\ud800 edit", "outputs": [{"id": "o", "title": "t\\u0007", "summary": "s"}]}',
                             encoding="utf-8")
        got = board.load()
        self.assertEqual((got["headline"], got["outputs"][0]["title"]), ("hand [31m \ufffd edit", "t"))
        self.assertNotIn("\x1b", self.ok("show"))
        with self.assertRaises(board.BoardError):
            board.apply({"approaches": [{"id": "a", "title": "T", "idea": "I", "evidence": ["theory/theorems.md\x00x"]}]}, allow_missing=True)
        with self.assertRaises(board.BoardError):
            board.apply({"approaches": [{"id": "a", "title": "T", "idea": "I", "evidence": ["x\ud800.md"]}]}, allow_missing=True)

    def test_a_patch_nested_without_end_is_refused_plainly(self):
        self.language("en")
        code, out, err = self.run_cli("apply", "-", "--json", stdin="[" * 100000)
        self.assertEqual(code, 1)
        self.assertIn("error", json.loads(out))
        self.assertNotIn("Traceback", err)
        self.assertFalse(self.file.exists())

    def test_a_step_number_in_another_script_is_wrong_usage_not_a_crash(self):
        self.ok("approach", "penalty", "P", "--idea", "I")
        code, _, err = self.run_cli("story", "a", "b", "c", "--approach", "\u00b3=penalty")  # a superscript three
        self.assertEqual(code, 1, err)
        self.assertNotIn("Traceback", err)
        self.ok("story", "a", "b", "c", "--approach", "\u0663=penalty")  # an Arabic-Indic three is a real digit
        self.assertEqual(board.load()["storyline"][2]["approach"], "penalty")

    def test_what_the_tool_does_not_know_is_backed_up_before_it_is_dropped(self):
        self.language("en")
        raw = json.dumps({"version": 1, "headline": "h", "milestones": ["from a newer version"],
                          "risks": [{"id": "r", "text": "t", "level": "critical", "owner": "Ana"}],
                          "outputs": [{"id": "o", "title": "t", "summary": "s", "status": "current", "notes": "keep me"}]}).encode("utf-8")
        self.file.write_bytes(raw)
        findings = board.check()
        self.assertEqual(len(findings), 1, findings)
        for part in ("milestones", "owner", "notes", "level"):
            self.assertIn(part, findings[0])
        board.apply({"headline": "h2"})
        self.assertEqual((self.tmp / "BOARD.json.bad").read_bytes(), raw)
        self.file.write_text(json.dumps({"headline": ["a", "list"], "updated": "monday"}), encoding="utf-8")
        self.assertIn("headline, updated", board.check()[0])
        self.file.write_text(json.dumps({"version": 2, "headline": "newer"}), encoding="utf-8")
        self.assertTrue(board.check())  # a board written by a newer tool is not quietly rewritten
        board.apply({"headline": "h3"})
        self.assertTrue((self.tmp / "BOARD.json.bad.2").exists())

    def test_paths_in_a_hand_edited_file_never_reach_outside_the_project(self):
        self.language("en")
        unsafe = ["//127.0.0.1/share/x.md", "\\\\server\\share\\x.md", "../outside.md", "C:/Windows/win.ini", "/etc/passwd", "a\x00b"]
        self.file.write_text(json.dumps({"approaches": [{"id": "a", "title": "T", "idea": "I", "evidence": unsafe + ["theory/theorems.md"]}]}),
                             encoding="utf-8")
        seen: list[str] = []
        real = Path.exists

        def spy(path: Path, *args, **kwargs) -> bool:
            seen.append(str(path))
            return real(path, *args, **kwargs)

        with mock.patch.object(Path, "exists", spy):
            findings = board.check()
        self.assertEqual(board.load()["approaches"][0]["evidence"], ["theory/theorems.md"])
        self.assertEqual(len(findings), 1, findings)  # only "badly formed parts", no lookup of the odd paths
        self.assertFalse(any("127.0.0.1" in s or "server" in s or "passwd" in s or "win.ini" in s or "outside" in s for s in seen), seen)

    def test_a_file_that_cannot_be_looked_at_does_not_break_check(self):
        board.apply({"approaches": [{"id": "a", "title": "T", "idea": "I", "evidence": ["theory/theorems.md"]}]})

        def refuse(path: Path, *args, **kwargs) -> bool:
            raise PermissionError(13, "Access is denied")

        with mock.patch.object(Path, "exists", refuse):
            self.assertEqual(board.check(), [])  # cannot tell is not the same as gone

    def test_a_board_that_cannot_be_read_right_now_is_not_reported_as_empty(self):
        self.language("en")
        self.status("done", "active")
        self.file.mkdir()  # stands in for a file that another program holds
        got = board.load()
        self.assertEqual((got["unreadable"], got["damaged"]), (True, False))
        findings = board.check()
        self.assertEqual(len(findings), 1, findings)
        self.assertIn("cannot be read right now", findings[0])
        self.assertNotIn("headline", findings[0])

    def test_a_huge_file_is_treated_as_damaged_not_read_into_memory(self):
        self.addCleanup(setattr, board, "MAX_BYTES", board.MAX_BYTES)
        board.apply({"headline": "x" * 150})
        board.MAX_BYTES = 100
        self.assertTrue(board.load()["damaged"])
        board.apply({"headline": "small"})
        self.assertTrue((self.tmp / "BOARD.json.bad").exists())

    def test_error_messages_stay_short_whatever_was_given(self):
        for patch in ({"approaches": [{"id": "x" * 100000}]}, {"verdict": {"advice": "y" * 100000}},
                      {("k" * 100000): 1}, {"risks_done": ["z" * 100000]}):
            with self.assertRaises(board.BoardError) as caught:
                board.apply(patch)
            self.assertLess(len(str(caught.exception)), 2000, list(patch)[0][:20])

    def test_times_far_in_the_future_are_not_taken_in(self):
        self.file.write_text(json.dumps({"headline": "h", "updated": 1e300}), encoding="utf-8")
        self.assertEqual(board.load()["updated"], 0.0)
        first = board.apply({"headline": "a"})["updated"]
        self.assertLess(first, 1e11)
        self.assertGreater(board.apply({"headline": "b"})["updated"], first)

    def test_a_team_json_that_breaks_the_reader_falls_back_to_chinese(self):
        team_config.PATH.write_text("[" * 100000, encoding="utf-8")
        self.assertEqual(board.lang(), "zh")
        self.assertEqual(self.run_cli("headline", "x")[0], 0)

    def test_an_odd_line_in_status_md_does_not_hang_the_board(self):
        import time
        self.status("done", "gate")
        with open(self.tmp / "STATUS.md", "a", encoding="utf-8") as f:
            f.write("| 1 a | x | " + " " * 1500 + "y |z\n")  # the old pattern took seconds here, minutes for a longer line
        started = time.monotonic()
        got = board._status()
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertEqual(got, {"stage": 1, "gate": 1, "started": True})
        (self.tmp / "STATUS.md").write_text("| 1 x |\r\n| 2 理论 | ✅ 完成 | 🚦 关卡 2 |\r\n|3|🔄|—|\n", encoding="utf-8")
        self.assertEqual(board._status(), {"stage": 2, "gate": 2, "started": True})  # CRLF lines are read too

    def test_apply_from_a_pipe_reads_utf8_whatever_the_console_encoding(self):
        script = ("import sys\nfrom pathlib import Path\nsys.path.insert(0, sys.argv[1])\nimport board, team_config\n"
                  "board.ROOT = team_config.ROOT = Path(sys.argv[2])\nteam_config.PATH = board.ROOT / 'team.json'\n"
                  "sys.exit(board.main(sys.argv[3:]))\n")
        patch = json.dumps({"headline": "罚项能让训练更稳吗？"}, ensure_ascii=False).encode("utf-8")
        for encoding in ("cp1252", "gbk"):  # what a Windows pipe often is
            done = subprocess.run([sys.executable, "-c", script, str(ROOT / "tools"), str(self.tmp), "apply", "-", "--json"], input=patch,
                                  capture_output=True, timeout=120, env={**__import__("os").environ, "PYTHONIOENCODING": encoding})
            self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
            self.assertEqual(board.load()["headline"], "罚项能让训练更稳吗？", encoding)
            self.file.unlink()

    def test_show_says_so_when_the_board_cannot_be_read_right_now(self):
        self.file.mkdir()
        code, out, err = self.run_cli("show")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")  # an empty board would look like the truth
        self.assertTrue(err.strip())

    def test_a_planted_link_at_the_backup_name_is_not_written_through(self):
        victim = self.tmp / "outside" / "victim.txt"
        victim.parent.mkdir()
        victim.write_text("precious", encoding="utf-8")
        self.symlink(self.tmp / "BOARD.json.bad", victim)
        self.symlink(self.tmp / "BOARD.json.bad.2", self.tmp / "outside" / "new.txt")  # dangling
        self.file.write_bytes(b"not json")
        board.apply({"headline": "fresh"})
        self.assertEqual(victim.read_text(encoding="utf-8"), "precious")
        self.assertFalse((self.tmp / "outside" / "new.txt").exists())
        self.assertEqual((self.tmp / "BOARD.json.bad.3").read_bytes(), b"not json")


if __name__ == "__main__":
    unittest.main()

"""Tests for tools/check_refs.py and tools/check_claims.py. No network: the lookups are replaced by canned answers."""
from __future__ import annotations

import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import check_claims  # noqa: E402
import check_refs  # noqa: E402
import team_config  # noqa: E402

ADAM = {"title": "Adam: A Method for Stochastic Optimization", "source": "arXiv", "doi": "", "authors": ["kingma", "ba"], "year": 2014}
NESTEROV = {"title": "Gradient methods for minimizing composite functions", "source": "Crossref",
            "doi": "10.1007/s10107-012-0629-5", "authors": ["nesterov"], "year": 2012}
RESNET = {"title": "Deep Residual Learning for Image Recognition", "source": "OpenAlex", "doi": "10.1109/cvpr.2016.90",
          "authors": ["he", "zhang", "ren", "sun"], "year": 2016}

BIB = r"""
@comment{Verified references only.}
@string{jmlr = "JMLR"}
@inproceedings{adam, title={{A}dam: A Method for Stochastic Optimization}, author={Kingma, Diederik P. and Ba, Jimmy},
  year={2015}, eprint={1412.6980}, archivePrefix={arXiv}}
@article{nesterov, title = "Gradient methods for minimizing composite functions", author = "Yurii Nesterov",
  year = 2013, doi = {https://doi.org/10.1007/s10107-012-0629-5}}
@article{wrongdoi, title={Stochastic Gradient Descent Escapes Every Saddle}, author={Zhang, Wei}, year={2021},
  doi={10.1007/s10107-012-0629-5}}
@article{fakeid, title={A Unified Theory of Adaptive Meta-Optimizers}, author={Lee, Jordan}, year={2024}, url={https://arxiv.org/abs/2401.99999}}
@article{noid, title={Deep Residual Learning for Image Recognition}, author={He, Kaiming and Zhang, Xiangyu}, year={2016}}
@article{sametitle, title={Deep Residual Learning for Image Recognition}, author={Doe, Jane}, year={2016}}
@article{invented, title={Provable Hyperlinear Convergence of Quasi-Adaptive Bilevel Momentum}, author={Doe, Jane}, year={2023}}
@misc{pytorch, title={PyTorch}, url={https://pytorch.org}, year={2024}}
@article{old, title={Gradient methods for minimising composite function}, author={Nesterov, Y.}, year={2007},
  doi={10.1007/s10107-012-0629-5}}
"""


class Refs(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ear-refs-"))
        self.saved = (check_refs.by_doi, check_refs.by_arxiv, check_refs.by_title, check_refs.ROOT, check_refs.CACHE,
                      team_config.PATH)
        check_refs.ROOT, check_refs.CACHE = self.tmp, self.tmp / "cache.json"
        team_config.PATH = self.tmp / "team.json"
        check_refs.by_doi = lambda doi, use_cache=True: NESTEROV if doi == NESTEROV["doi"] else None
        check_refs.by_arxiv = lambda ids, use_cache=True: {"1412.6980": ADAM} if "1412.6980" in ids else {}
        check_refs.by_title = lambda title, use_cache=True: RESNET if "residual" in title.lower() else None
        (self.tmp / "paper").mkdir()
        (self.tmp / "paper" / "references.bib").write_text(BIB, encoding="utf-8")

    def tearDown(self):
        (check_refs.by_doi, check_refs.by_arxiv, check_refs.by_title, check_refs.ROOT, check_refs.CACHE,
         team_config.PATH) = self.saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def flags(self, tex: str = "") -> dict:
        (self.tmp / "paper" / "main.tex").write_text(tex, encoding="utf-8")
        self.result = check_refs.run(self.tmp / "paper" / "references.bib", self.tmp / "paper")
        return {r["key"]: (r["status"], r["flags"]) for r in self.result["results"]}

    def test_bib_parser_reads_braces_quotes_and_bare_values(self):
        entries = {e["key"]: e for e in check_refs.parse_bib(BIB)}
        self.assertEqual(len(entries), 9)
        self.assertEqual(entries["adam"]["title"], "{A}dam: A Method for Stochastic Optimization")
        self.assertEqual((entries["nesterov"]["year"], entries["nesterov"]["author"]), ("2013", "Yurii Nesterov"))
        self.assertEqual(check_refs.doi_of(entries["nesterov"]), "10.1007/s10107-012-0629-5")
        self.assertEqual(check_refs.arxiv_id(entries["fakeid"]), "2401.99999")
        self.assertEqual(check_refs.arxiv_id({"doi": "10.48550/arXiv.1706.03762"}), "1706.03762")
        self.assertEqual(check_refs.doi_of({"doi": "10.48550/arXiv.1706.03762"}), "")
        self.assertEqual(check_refs.surnames("Kingma, Diederik P. and Jimmy Ba and others"), ["kingma", "ba"])

    def test_each_kind_of_entry_gets_the_right_verdict(self):
        got = self.flags()
        self.assertEqual(got["adam"], ("ok", []))                       # preprint 2014, published 2015: one year apart is fine
        self.assertEqual(got["nesterov"], ("ok", []))
        self.assertEqual(got["wrongdoi"], ("problem", ["mismatch"]))    # a real DOI on another paper
        self.assertEqual(got["fakeid"], ("problem", ["not_found"]))
        self.assertEqual(got["noid"], ("warning", ["no_id"]))
        self.assertEqual(got["sametitle"], ("problem", ["unverified"]))  # same title, other authors: not a confirmation
        self.assertEqual(got["invented"], ("problem", ["unverified"]))
        self.assertEqual(got["pytorch"], ("warning", ["manual"]))
        self.assertEqual(got["old"][0], "warning")
        self.assertIn("year_differs", got["old"][1])
        self.assertEqual(self.result["exit"], 1)

    def test_keys_cited_in_the_paper_are_compared_with_the_bib(self):
        got = self.flags(r"Text \cite{adam}, \citep[see][]{nesterov, ghost} % \cite{commented}" "\n")
        self.assertEqual(got["ghost"], ("problem", ["uncited_key"]))
        self.assertNotIn("commented", got)
        self.assertIn("noid", self.result["unused"])
        self.assertNotIn("adam", self.result["unused"])

    def test_a_service_that_fails_is_an_error_not_a_verdict(self):
        def down(doi, use_cache=True):
            raise OSError("no network")
        check_refs.by_doi = down
        got = self.flags()
        self.assertEqual(got["nesterov"][0], "error")
        self.assertEqual(got["adam"][0], "ok")
        (self.tmp / "paper" / "references.bib").write_text(
            "@article{nesterov, title={Gradient methods}, author={Nesterov, Y.}, doi={10.1/x}}", encoding="utf-8")
        self.assertEqual(check_refs.run(self.tmp / "paper" / "references.bib")["exit"], 2)

    def test_report_in_both_languages_names_every_problem(self):
        self.flags()
        for language, word in (("zh", "编号指向另一篇论文"), ("en", "belongs to a different paper")):
            text = check_refs.report(self.result["results"], self.result["unused"], language)
            self.assertIn(word, text)
            self.assertIn("`wrongdoi`", text)
            self.assertIn("10.1109/cvpr.2016.90", text)  # the DOI to add to the entry found by title

    def test_fetch_caches_answers_and_not_found(self):
        calls = []

        def get(url):
            calls.append(url)
            if "missing" in url:
                import urllib.error
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO())
            return b'{"ok": 1}'

        saved, check_refs.search_resources.get, check_refs._cache = check_refs.search_resources.get, get, None
        self.addCleanup(setattr, check_refs.search_resources, "get", saved)
        self.addCleanup(setattr, check_refs, "_cache", None)
        self.assertEqual(check_refs.fetch("https://x/a"), b'{"ok": 1}')
        self.assertIsNone(check_refs.fetch("https://x/missing"))
        check_refs.fetch("https://x/a"), check_refs.fetch("https://x/missing")
        self.assertEqual(len(calls), 2)
        check_refs.fetch("https://x/a", use_cache=False)
        self.assertEqual(len(calls), 3)
        check_refs.save_cache()
        self.assertIn("https://x/a", json.loads(check_refs.CACHE.read_text(encoding="utf-8")))


PAPER = r"""\documentclass[11pt]{article}
\usepackage[margin=1.25in]{geometry}
\begin{document}
Our method reaches 87.3\% accuracy (baseline: 85.12\%), a loss of $0.0421 \pm 0.0030$. % old value 0.9999
The step size is $1.5 \times 10^{-3}$.
We need at most 0.5 of the budget, with Python 3.11.2. % not-a-result
We ran 3 seeds for 100 epochs on 1,000 samples, see Section~\ref{sec:4.2} and \cite{a2020.1}.
\includegraphics[width=0.48\textwidth]{figures/loss_0.5.pdf} \vspace{0.3cm}
\begin{tabular}{lcc} Ours & \textbf{0.913} & 12.75 \\ Theirs & 0.777 & 2.50 \end{tabular}
The constant in Theorem 1 is 0.25.
\end{document}
"""


class Claims(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ear-claims-"))
        self.saved = (check_claims.ROOT, team_config.PATH)
        check_claims.ROOT, team_config.PATH = self.tmp, self.tmp / "team.json"
        for folder in ("paper", "experiments/results/main/checkpoints"):
            (self.tmp / folder).mkdir(parents=True)
        (self.tmp / "paper" / "main.tex").write_text(PAPER, encoding="utf-8")
        (self.tmp / "experiments" / "results" / "main" / "summary.json").write_text(json.dumps(
            {"acc": 0.87312, "base_acc": 85.1249, "loss_mean": 0.04208, "loss_std": 0.00296, "lr": 0.0015,
             "table": {"ours": [0.9134, 12.751], "theirs": [0.7801, 2.5]}}), encoding="utf-8")
        (self.tmp / "experiments" / "results" / "main" / "checkpoints" / "state.json").write_text("0.777 0.25", encoding="utf-8")
        (self.tmp / "experiments" / "RESULTS.md").write_text("| Theirs | 0.777 |\n", encoding="utf-8")

    def tearDown(self):
        check_claims.ROOT, team_config.PATH = self.saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def status(self) -> dict:
        self.result = check_claims.run()
        return {n["text"].replace(" ", ""): n["status"] for n in self.result["numbers"]}

    def test_numbers_are_matched_by_rounding(self):
        got = self.status()
        self.assertEqual(got["87.3\\%"], "ok")       # stored as the fraction 0.87312
        self.assertEqual(got["85.12\\%"], "ok")      # stored as a percentage
        self.assertEqual((got["0.0421"], got["0.0030"]), ("ok", "ok"))
        self.assertEqual(got["1.5\\times10^{-3}"], "ok")
        self.assertEqual((got["0.913"], got["12.75"], got["2.50"]), ("ok", "ok", "ok"))

    def test_what_is_only_typed_or_nowhere_is_reported(self):
        got = self.status()
        self.assertEqual(got["0.777"], "weak", "0.7801 does not round to 0.777; only RESULTS.md and a checkpoint hold 0.777")
        self.assertEqual(got["0.25"], "missing")
        self.assertEqual(self.result["exit"], 1)
        (self.tmp / "paper" / "numbers_allowed.txt").write_text("# constants\n0.25 | constant in Theorem 1\n", encoding="utf-8")
        self.assertEqual(self.status()["0.25"], "allowed")
        self.assertEqual(self.result["exit"], 0)

    def test_layout_references_comments_and_integers_are_not_results(self):
        texts = set(self.status())
        for not_a_result in ("0.9999", "0.5", "0.48", "0.3", "4.2", "2020.1", "1.25", "3", "100", "1,000", "11"):
            self.assertNotIn(not_a_result, texts)
        self.assertEqual(len(texts), 10)

    def test_versions_and_names_are_skipped_but_a_sentence_end_is_not(self):
        found = [n["text"] for n in check_claims.paper_numbers("Python 3.11.2, file 0.5_final, 1{,}234.5 steps, loss 0.25.")]
        self.assertEqual(found, ["1{,}234.5", "0.25"])

    def test_claims_file_must_name_files_that_exist(self):
        (self.tmp / "paper" / "claims.md").write_text(
            "| C1 | Theorem 1 | `theory/theorems.md` |\n| C2 | Table 1 | `experiments/results/main/summary.json` |\n", encoding="utf-8")
        self.status()
        self.assertEqual(self.result["missing_paths"], ["theory/theorems.md"])
        self.assertEqual(self.result["exit"], 1)

    def test_reports_and_an_empty_project(self):
        self.status()
        for language, word in (("zh", "找不到来源"), ("en", "No source")):
            text = check_claims.report(self.result, language)
            self.assertIn(word, text)
            self.assertIn("paper/main.tex:10", text)
        (self.tmp / "paper" / "main.tex").unlink()
        empty = check_claims.run()
        self.assertEqual((empty["exit"], empty["numbers"]), (0, []))
        self.assertIn("nothing to check", check_claims.report(empty, "en"))


if __name__ == "__main__":
    unittest.main()

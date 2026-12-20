#!/usr/bin/env python3
"""Check that every number reported in the paper comes from a results file.

A model writing a paper can copy a number wrongly, or write one that no experiment produced.
This tool does the mechanical part of catching that, with no model involved:

    python tools/check_claims.py                 # paper/*.tex against experiments/
    python tools/check_claims.py --json

It reads the paper's .tex files, takes every number that looks like a reported result
(has a decimal point, a percent sign or a power of ten), and looks for a number in the
results that rounds to it: 0.873 in the paper is matched by 0.87312 in a file, and 87.3\\%
by 0.8731 as well. The report goes to reviews/number_check.md.

  ok        some file under experiments/results/ holds this number
  weak      only experiments/RESULTS.md holds it: a summary somebody typed, not raw output.
            Have the analysis script write its tables to experiments/results/ instead.
  MISSING   no results file holds it

Plain integers (3 seeds, 100 epochs) are not checked: they match by accident too easily.
A number that is not a result (a constant in a theorem, a version) is declared in
paper/numbers_allowed.txt, one per line as  "0.5 | step-size bound in Theorem 2",
or the line of the .tex file ends with the comment  % not-a-result
The tool also checks that every file path named in paper/claims.md exists.

Exit code 0: every number has a source. 1: something is MISSING, or claims.md names a file
that does not exist. A pass means the numbers exist in the results. It does not mean the
right number is quoted for the right claim: that still needs a reader.
"""
from __future__ import annotations

import argparse
import bisect
import json
import re
import sys
from pathlib import Path

import team_config

ROOT = Path(__file__).resolve().parent.parent
MAX_BYTES = 20 * 2**20       # a larger results file is not read
SOURCE_EXT = {".json", ".jsonl", ".csv", ".tsv", ".txt", ".md", ".log", ".yaml", ".yml", ".tex"}
SKIP_DIRS = {"checkpoints", "__pycache__", ".venv"}
NUMBER = re.compile(r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?")
# a number in the paper: digits (thousands may be grouped as 1{,}000 or 1,000), then an optional power of ten and percent sign
PAPER_NUMBER = re.compile(
    r"(?<![\w.\\])(?P<int>\d{1,3}(?:(?:\{,\}|,)\d{3})+|\d+)(?P<frac>\.\d+)?"
    r"(?P<pow>\s*(?:\\times|\\cdot|x)\s*10\s*\^\s*\{?\s*(?P<exp>[-+]?\d+)\s*\}?|[eE](?P<exp2>[-+]?\d+))?"
    r"(?P<pct>\s*\\?%)?")
# parts of LaTeX whose numbers are layout or references, not results
IGNORED = [
    r"\\(?:label|ref|eqref|autoref|cref|Cref|pageref|input|include|includegraphics|bibliography|bibliographystyle|usepackage|"
    r"documentclass|url|vspace|hspace|setlength|setcounter|addtolength|rule|resizebox|scalebox|definecolor|color|textcolor|"
    r"[a-zA-Z]*cite[a-zA-Z]*)\*?(?:\[[^\]]*\])*(?:\{[^{}]*\})+",
    r"\\href\{[^{}]*\}", r"\\begin\{(?:tabular|tabularx|array|minipage|figure|table|subfigure)\*?\}(?:\[[^\]]*\])?(?:\{[^{}]*\})*",
    r"\[[^\]]*(?:width|height|scale|trim)\s*=[^\]]*\]",
    r"\d+(?:\.\d+)?\s*(?:pt|cm|mm|em|ex|in|bp)\b", r"\d*\.?\d*\s*\\(?:textwidth|linewidth|columnwidth|textheight|baselineskip)",
]

TEXT = {
    "zh": {
        "title": "# 数字溯源核查", "made": "由 `python tools/check_claims.py` 生成，没有调用任何模型。",
        "sum": "论文里有 {n} 个像结果的数字：{ok} 个在结果文件里找到了，{weak} 个只在 RESULTS.md 里，{miss} 个找不到来源，{allowed} 个已声明不是结果。",
        "pass": "找到只说明这个数在结果里出现过，不说明它用在了对的地方；整数（种子数、轮数）不检查。",
        "h_missing": "## 找不到来源（投稿前必须处理）",
        "fix_missing": "逐个处理：改成结果文件里的数；或让分析脚本把这个统计量写进 `experiments/results/`；它不是实验结果时，写进 `paper/numbers_allowed.txt`（格式 `数字 | 原因`）。",
        "h_weak": "## 只在 RESULTS.md 里（手写的汇总，不是原始输出）",
        "fix_weak": "让分析脚本把均值、标准差等汇总表写成 `experiments/results/` 下的文件，这样每个数字都能追到代码。",
        "h_paths": "## claims.md 里写了但不存在的文件", "h_ok": "## 找到来源的数字", "from": "来自",
        "no_tex": "paper/ 里没有 .tex 文件，没有可检查的内容。", "done": "报告写在 {path}",
    },
    "en": {
        "title": "# Number provenance check", "made": "Made by `python tools/check_claims.py`; no model was involved.",
        "sum": "The paper has {n} numbers that look like results: {ok} found in results files, {weak} only in RESULTS.md, {miss} with no source, {allowed} declared as not results.",
        "pass": "Found means the number occurs in the results, not that it is used in the right place. Plain integers (seeds, epochs) are not checked.",
        "h_missing": "## No source (must be dealt with before submission)",
        "fix_missing": "For each: change it to the number in the results; or have the analysis script write this statistic into `experiments/results/`; if it is not an experimental result, add it to `paper/numbers_allowed.txt` as `number | reason`.",
        "h_weak": "## Only in RESULTS.md (a typed summary, not raw output)",
        "fix_weak": "Have the analysis script write means, standard deviations and other summary tables to files under `experiments/results/`, so every number can be traced to code.",
        "h_paths": "## Files named in claims.md that do not exist", "h_ok": "## Numbers with a source", "from": "from",
        "no_tex": "There is no .tex file in paper/, so there is nothing to check.", "done": "Report written to {path}",
    },
}


def lang() -> str:
    return "en" if team_config.load().get("language") == "en" else "zh"


def paper_numbers(text: str) -> list[dict]:
    """Numbers in LaTeX source that look like reported results, with the line they are on."""
    start = text.find("\\begin{document}")
    head = text[:start].count("\n") if start >= 0 else 0
    out = []
    for offset, raw in enumerate(text[max(start, 0):].split("\n")):
        if re.search(r"%\s*not-a-result\s*$", raw):
            continue
        line = re.sub(r"(?<!\\)%.*", "", raw)  # a comment is not part of the paper
        for pattern in IGNORED:
            line = re.sub(pattern, " ", line)
        for m in PAPER_NUMBER.finditer(line):
            frac, exp = m.group("frac") or "", m.group("exp") or m.group("exp2")
            if not (frac or exp or m.group("pct")):
                continue  # a plain integer
            if re.match(r"\.\d|_", line[m.end():]) and not m.group("pct"):
                continue  # 1.2.3 (a version or section number), or a name such as 0.5_final
            digits = int(m.group("int").replace("{,}", "").replace(",", ""))
            value = float(f"{digits}{frac}") * 10 ** int(exp or 0)
            tol = 0.5 * 10 ** (int(exp or 0) - len(frac[1:]))  # half a unit in the last digit shown
            out.append({"text": " ".join(m.group(0).split()), "value": value, "tol": tol, "percent": bool(m.group("pct")),
                        "line": head + offset + 1, "context": " ".join(raw.split())[:160]})
    return out


def read_sources(folder: Path) -> tuple[list[float], list[str]]:
    """Every number in the text files under a folder, sorted, with the file each came from."""
    pairs = []
    for path in sorted(folder.rglob("*")) if folder.is_dir() else []:
        rel = path.relative_to(ROOT).as_posix()
        if not path.is_file() or path.suffix.lower() not in SOURCE_EXT or SKIP_DIRS & set(path.parts):
            continue
        try:
            if path.stat().st_size > MAX_BYTES:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for m in NUMBER.finditer(text):
            try:
                pairs.append((float(m.group(0)), rel))
            except ValueError:
                pass
    pairs.sort()
    return [p[0] for p in pairs], [p[1] for p in pairs]


def find(values: list[float], files: list[str], number: dict) -> str:
    """The file holding a number that rounds to the one in the paper, or ""."""
    targets = [number["value"], -number["value"]]  # "a drop of 3.2%" may be stored as -3.2
    if number["percent"]:
        targets += [number["value"] / 100, -number["value"] / 100]  # 87.3% may be stored as 0.873
    for target in targets:
        tol = number["tol"] / (100 if abs(target) != abs(number["value"]) else 1)
        tol *= 1 + 1e-9
        i = bisect.bisect_left(values, target - tol)
        if i < len(values) and values[i] <= target + tol:
            return files[i]
    return ""


def allowed_numbers(path: Path) -> list[float]:
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if path.is_file() else []:
        m = NUMBER.match(line.strip().replace("{,}", "").rstrip("%"))
        if m and not line.lstrip().startswith("#"):
            out.append(float(m.group(0)))
    return out


def missing_paths(claims: Path) -> list[str]:
    """Project paths named in claims.md (in backticks) that are not there."""
    text = claims.read_text(encoding="utf-8", errors="replace") if claims.is_file() else ""
    named = set(re.findall(r"`((?:experiments|theory|paper|literature|reviews|resources)/[^`\s*<>]+)`", text))
    return sorted(p for p in named if not (ROOT / p.split("#")[0].split(":")[0]).exists())


def run() -> dict:
    tex = sorted((ROOT / "paper").rglob("*.tex")) if (ROOT / "paper").is_dir() else []
    raw = read_sources(ROOT / "experiments" / "results")
    summary = ROOT / "experiments" / "RESULTS.md"
    typed = sorted((float(m.group(0)), "experiments/RESULTS.md") for m in NUMBER.finditer(
        summary.read_text(encoding="utf-8", errors="replace"))) if summary.is_file() else []
    typed = ([p[0] for p in typed], [p[1] for p in typed])
    allowed = allowed_numbers(ROOT / "paper" / "numbers_allowed.txt")
    numbers = []
    for path in tex:
        for n in paper_numbers(path.read_text(encoding="utf-8", errors="replace")):
            n["file"] = path.relative_to(ROOT).as_posix()
            if any(abs(n["value"] - a) <= 1e-12 + 1e-9 * abs(a) for a in allowed):
                n["status"], n["source"] = "allowed", "paper/numbers_allowed.txt"
            else:
                n["source"] = find(*raw, n)
                n["status"] = "ok" if n["source"] else "weak" if find(*typed, n) else "missing"
                n["source"] = n["source"] or ("experiments/RESULTS.md" if n["status"] == "weak" else "")
            numbers.append(n)
    count = {s: sum(n["status"] == s for n in numbers) for s in ("ok", "weak", "missing", "allowed")}
    paths = missing_paths(ROOT / "paper" / "claims.md")
    return {"numbers": numbers, "count": count, "missing_paths": paths, "tex_files": len(tex),
            "exit": 1 if count["missing"] or paths else 0}


def report(result: dict, language: str) -> str:
    t, c = TEXT[language], result["count"]
    if not result["tex_files"]:
        return "\n".join([t["title"], "", t["no_tex"]])
    lines = [t["title"], "", t["made"], "", t["sum"].format(n=len(result["numbers"]), ok=c["ok"], weak=c["weak"], miss=c["missing"],
                                                             allowed=c["allowed"]), "", t["pass"], ""]
    for status, head, fix in (("missing", "h_missing", "fix_missing"), ("weak", "h_weak", "fix_weak")):
        rows = [n for n in result["numbers"] if n["status"] == status]
        if rows:
            lines += [t[head], "", t[fix], ""] + [f"- `{n['text']}` — {n['file']}:{n['line']} — {n['context']}" for n in rows] + [""]
    if result["missing_paths"]:
        lines += [t["h_paths"], ""] + [f"- `{p}`" for p in result["missing_paths"]] + [""]
    found = [n for n in result["numbers"] if n["status"] == "ok"]
    if found:
        lines += [t["h_ok"], ""] + [f"- `{n['text']}` ({n['file']}:{n['line']}) {t['from']} `{n['source']}`" for n in found] + [""]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="reviews/number_check.md")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    language, result = lang(), run()
    text = report(result, language)
    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(result, ensure_ascii=False, indent=1) if args.json else text)
    if not args.json:
        print(TEXT[language]["done"].format(path=args.out))
    return result["exit"]


if __name__ == "__main__":
    sys.exit(main())

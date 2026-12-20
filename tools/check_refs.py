#!/usr/bin/env python3
"""Check that every reference in a .bib file really exists and is the paper it claims to be.

Language models invent references, and attach real DOIs to the wrong papers. Venues now
desk-reject for this, and arXiv bans authors for a year. This tool does the mechanical part
of the check, with no model involved:

    python tools/check_refs.py                          # checks paper/references.bib
    python tools/check_refs.py literature/draft.bib --tex paper
    python tools/check_refs.py --json                   # machine-readable result on stdout

For each entry it looks the DOI up in Crossref (then OpenAlex), the arXiv ID in arXiv, and,
when the entry has neither, searches for the title. It then compares title, first author
and year with what the entry says. The report goes to literature/reference_check.md.

  ok          the identifier resolves to this paper
  PROBLEM     mismatch     the identifier belongs to a different paper
              not_found    the DOI or arXiv ID does not exist
              unverified   no identifier, and no paper with this title was found
              uncited_key  the paper cites a key that is not in the .bib file
  warning     title / authors / year differ slightly; or the paper was found by title but
              the entry has no identifier (add the DOI); or the entry is a web page or
              software that a person has to check

Exit code 0: nothing wrong. 1: at least one PROBLEM. 2: some entries could not be checked
(no network, or a service refused), and none of the others had a problem.
A pass means the references exist. It does not mean they say what the paper claims they say.
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

import search_resources
import team_config

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / ".dashboard" / "refcheck_cache.json"
CACHE_DAYS = 30
SAME, SIMILAR = 0.90, 0.75  # title similarity: at least SAME = the same paper, below SIMILAR = another paper
PROBLEMS = ("mismatch", "not_found", "unverified", "uncited_key")
WARNINGS = ("title_differs", "authors_differ", "year_differs", "no_id", "manual")
BY_HAND = {"misc", "online", "software", "manual", "unpublished", "booklet", "electronic", "www"}

TEXT = {
    "zh": {
        "title": "# 引用核查", "made": "由 `python tools/check_refs.py` 生成，没有调用任何模型。",
        "sum": "共 {n} 条：{ok} 条通过，{p} 条有问题，{w} 条要留意，{e} 条没查成。",
        "pass": "通过只说明这些文献存在、编号对得上，不说明它们支持论文里引用它们的那句话。",
        "h_problem": "## 有问题（投稿前必须处理）", "h_warn": "## 要留意", "h_error": "## 没查成（网络或服务问题，稍后重跑）",
        "h_ok": "## 通过", "h_unused": "## 在 .bib 里但论文没有引用",
        "mismatch": "编号指向另一篇论文", "not_found": "这个 DOI 或 arXiv 编号不存在", "unverified": "没有编号，按标题也找不到这篇论文",
        "uncited_key": "论文引用了这个 key，但 .bib 里没有", "title_differs": "标题和查到的不完全一样",
        "authors_differ": "第一作者和查到的不一样", "year_differs": "年份和查到的差一年以上",
        "no_id": "按标题找到了，但条目里没有 DOI 或 arXiv 编号，请补上", "manual": "网页、软件之类的条目，需要人打开核对",
        "error": "没查成", "found": "查到的是", "bib": "条目写的是", "suggest": "建议补上",
        "done": "报告写在 {path}", "none": "没有可检查的条目。",
    },
    "en": {
        "title": "# Reference check", "made": "Made by `python tools/check_refs.py`; no model was involved.",
        "sum": "{n} entries: {ok} passed, {p} with a problem, {w} to look at, {e} could not be checked.",
        "pass": "A pass means the reference exists and its identifier matches. It does not mean the reference supports the sentence that cites it.",
        "h_problem": "## Problems (must be dealt with before submission)", "h_warn": "## To look at",
        "h_error": "## Could not be checked (network or service trouble; run again later)",
        "h_ok": "## Passed", "h_unused": "## In the .bib file but not cited in the paper",
        "mismatch": "the identifier belongs to a different paper", "not_found": "this DOI or arXiv ID does not exist",
        "unverified": "no identifier, and no paper with this title was found",
        "uncited_key": "the paper cites this key, but it is not in the .bib file",
        "title_differs": "the title is not quite the one found", "authors_differ": "the first author is not the one found",
        "year_differs": "the year is more than one year from the one found",
        "no_id": "found by title, but the entry has no DOI or arXiv ID: add it",
        "manual": "a web page, software or similar: a person has to open and check it",
        "error": "could not be checked", "found": "found", "bib": "the entry says", "suggest": "suggested",
        "done": "Report written to {path}", "none": "No entries to check.",
    },
}


def lang() -> str:
    return "en" if team_config.load().get("language") == "en" else "zh"


# ---------------------------------------------------------------- reading .bib and .tex

def parse_bib(text: str) -> list[dict]:
    """Entries of a .bib file as {"type", "key", fields...}; field values keep their inner braces."""
    entries, i, n = [], 0, len(text)
    while True:
        i = text.find("@", i)
        if i < 0:
            return entries
        m = re.match(r"@\s*(\w+)\s*([{(])", text[i:])
        if not m:
            i += 1
            continue
        kind, i = m.group(1).lower(), i + m.end()
        if kind in ("comment", "string", "preamble"):
            continue
        end = text.find(",", i)
        if end < 0:
            return entries
        entry, i = {"type": kind, "key": text[i:end].strip()}, end + 1
        while i < n:
            m = re.match(r"\s*([\w-]+)\s*=\s*", text[i:])
            if not m:
                break
            name, i = m.group(1).lower(), i + m.end()
            if i < n and text[i] in '{"':
                opener, depth, j = text[i], 0, i
                while j < n:  # find the end of the value: the matching brace, or the closing quote outside braces
                    c = text[j]
                    if c == "{":
                        depth += 1
                    elif c == "}":
                        depth -= 1
                        if depth == 0 and opener == "{":
                            break
                    elif c == '"' and opener == '"' and depth == 0 and j > i:
                        break
                    j += 1
                value, i = text[i + 1:j], j + 1
            else:
                m = re.match(r"[^,}\n]*", text[i:])
                value, i = m.group(0), i + m.end()
            entry[name] = " ".join(value.split())
            m = re.match(r"\s*,", text[i:])
            if m:
                i += m.end()
        entries.append(entry)


def plain(text: str) -> str:
    """Lower-case letters and digits only, so that LaTeX markup, accents and punctuation do not count."""
    text = re.sub(r"\\[a-zA-Z]+\s*", "", text or "")  # \emph, \'  and the like
    text = unicodedata.normalize("NFKD", text)
    return " ".join(re.findall(r"[a-z0-9]+", "".join(c for c in text if not unicodedata.combining(c)).lower()))


def similarity(a: str, b: str) -> float:
    a, b = plain(a), plain(b)
    if not a or not b:
        return 0.0
    if a == b or (min(len(a), len(b)) > 25 and (a.startswith(b) or b.startswith(a))):  # a subtitle left out
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def surnames(authors: str) -> list[str]:
    """Family names from a BibTeX author field ("Last, First and First Last")."""
    out = []
    for person in re.split(r"\s+and\s+", authors or ""):
        person = person.strip()
        if person and person.lower() != "others":
            out.append(plain(person.split(",")[0] if "," in person else person.split()[-1]))
    return out


def arxiv_id(entry: dict) -> str:
    """The arXiv ID an entry gives, wherever it put it."""
    pattern = r"(\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?"
    for name in ("eprint", "arxivid", "arxiv"):
        m = re.fullmatch(pattern, entry.get(name, "").replace("arXiv:", "").strip())
        if m:
            return m.group(1)
    for name in ("doi", "url", "journal", "note", "howpublished"):
        m = re.search(r"arxiv(?:\.org/(?:abs|pdf)/|[.:]\s*)" + pattern, entry.get(name, ""), re.I)
        if m:
            return m.group(1)
    return ""


def doi_of(entry: dict) -> str:
    doi = entry.get("doi", "") or (re.search(r"doi\.org/(10\.\S+)", entry.get("url", "")) or [None, ""])[1]
    doi = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:)", "", doi.strip(), flags=re.I).rstrip(".")
    return "" if re.match(r"10\.48550/arxiv\.", doi, re.I) else doi  # arXiv's own DOIs are checked as arXiv IDs


def cited_keys(tex_dir: Path) -> set[str]:
    keys = set()
    for path in tex_dir.rglob("*.tex") if tex_dir.is_dir() else []:
        text = re.sub(r"(?<!\\)%.*", "", path.read_text(encoding="utf-8", errors="replace"))
        for group in re.findall(r"\\[a-zA-Z]*cite[a-zA-Z]*\*?(?:\[[^\]]*\])*\{([^}]*)\}", text):
            keys.update(k.strip() for k in group.split(",") if k.strip() and k.strip() != "*")
    return keys


# ---------------------------------------------------------------- looking papers up

_cache: dict | None = None


def fetch(url: str, use_cache: bool = True) -> bytes | None:
    """The body at a URL; None when the service says there is no such thing (404). Other failures raise."""
    global _cache
    if _cache is None:
        try:
            _cache = json.loads(CACHE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _cache = {}
    hit = _cache.get(url)
    if use_cache and hit and time.time() - hit["ts"] < CACHE_DAYS * 86400:
        return None if hit["body"] is None else hit["body"].encode("utf-8")
    try:
        body = search_resources.get(url)
    except urllib.error.HTTPError as e:
        e.close()
        if e.code not in (404, 410):
            raise
        body = None
    _cache[url] = {"ts": time.time(), "body": None if body is None else body.decode("utf-8", "replace")}
    return body


def save_cache() -> None:
    if _cache:
        try:
            CACHE.parent.mkdir(exist_ok=True)
            tmp = CACHE.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(_cache, ensure_ascii=False), encoding="utf-8")
            team_config.replace(tmp, CACHE)
        except OSError:
            pass  # the cache only saves time


def _year(parts) -> int | None:
    try:
        return int(parts["date-parts"][0][0])
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def _last(name: str) -> str:
    """The family name of "First Middle Last", in the plain form used for comparing."""
    words = name.split()
    return plain(words[-1]) if words else ""


def _crossref(item: dict) -> dict:
    return {"title": " ".join(item.get("title") or [""]), "source": "Crossref", "doi": item.get("DOI", ""),
            "authors": [plain(a.get("family") or a.get("name", "")) for a in item.get("author", [])],
            "year": _year(item.get("issued")) or _year(item.get("published")) or _year(item.get("created"))}


def _openalex(item: dict) -> dict:
    return {"title": item.get("title") or item.get("display_name") or "", "source": "OpenAlex",
            "doi": (item.get("doi") or "").replace("https://doi.org/", ""),
            "authors": [_last((a.get("author") or {}).get("display_name", "")) for a in item.get("authorships", [])],
            "year": item.get("publication_year")}


def by_doi(doi: str, use_cache: bool = True) -> dict | None:
    body = fetch("https://api.crossref.org/works/" + urllib.parse.quote(doi, safe="/"), use_cache)
    if body:
        return _crossref(json.loads(body)["message"])
    body = fetch("https://api.openalex.org/works/https://doi.org/" + urllib.parse.quote(doi, safe="/"), use_cache)
    return _openalex(json.loads(body)) if body else None  # e.g. a DataCite DOI, which Crossref does not hold


def by_arxiv(ids: list[str], use_cache: bool = True) -> dict[str, dict]:
    """Records for arXiv IDs, asked for in batches (arXiv wants few, slow requests)."""
    out, atom = {}, "{http://www.w3.org/2005/Atom}"
    for start in range(0, len(ids), 40):
        batch = ids[start:start + 40]
        body = fetch("https://export.arxiv.org/api/query?" + urllib.parse.urlencode(
            {"id_list": ",".join(batch), "max_results": len(batch)}), use_cache)
        for e in ET.fromstring(body).findall(atom + "entry") if body else []:
            found = re.search(r"abs/(.+?)(?:v\d+)?$", e.findtext(atom + "id") or "")
            title = " ".join((e.findtext(atom + "title") or "").split())
            if found and title and title.lower() != "error":
                out[found.group(1)] = {
                    "title": title, "source": "arXiv", "doi": "",
                    "authors": [_last(a.findtext(atom + "name") or "") for a in e.findall(atom + "author")],
                    "year": int((e.findtext(atom + "published") or "0000")[:4]) or None}
        if start + 40 < len(ids):
            time.sleep(3)
    return out


def by_title(title: str, use_cache: bool = True) -> dict | None:
    """The best match for a title, if any source has a paper with (nearly) this title."""
    best, score = None, 0.0
    q = urllib.parse.quote(" ".join(plain(title).split()[:24]))
    for url, items, convert in (
        (f"https://api.openalex.org/works?search={q}&per-page=5", lambda d: d.get("results", []), _openalex),
        (f"https://api.crossref.org/works?query.bibliographic={q}&rows=5", lambda d: d["message"].get("items", []), _crossref),
    ):
        body = fetch(url, use_cache)
        for item in items(json.loads(body)) if body else []:
            rec = convert(item)
            s = similarity(title, rec["title"])
            if s > score:
                best, score = rec, s
        if score >= SAME:
            break
    return best if score >= SAME else None


# ---------------------------------------------------------------- judging

def compare(entry: dict, rec: dict) -> list[str]:
    """What differs between an entry and the record its identifier resolves to."""
    s = similarity(entry.get("title", ""), rec["title"])
    if s < SIMILAR:
        return ["mismatch"]
    flags = [] if s >= SAME else ["title_differs"]
    mine = surnames(entry.get("author", ""))
    if mine and rec["authors"] and not any(mine[0] == a or mine[0] in a or (a and a in mine[0]) for a in rec["authors"]):
        flags.append("authors_differ")
    year = re.search(r"\d{4}", entry.get("year", "") or entry.get("date", ""))
    if year and rec["year"] and abs(int(year.group()) - int(rec["year"])) > 1:  # preprint and published year often differ by one
        flags.append("year_differs")
    return flags


def check(entries: list[dict], use_cache: bool = True) -> list[dict]:
    """One result per entry: {"key", "status", "flags", "found", "id", "detail"}."""
    try:
        arxiv = by_arxiv(sorted({arxiv_id(e) for e in entries if arxiv_id(e)}), use_cache)
        arxiv_error = ""
    except Exception as e:  # network down, service refusing: those entries are "could not be checked"
        arxiv, arxiv_error = {}, f"{type(e).__name__}: {e}"
    results = []
    for entry in entries:
        doi, ax = doi_of(entry), arxiv_id(entry)
        r = {"key": entry["key"], "title": entry.get("title", ""), "id": doi or (f"arXiv:{ax}" if ax else ""),
             "flags": [], "found": None, "detail": ""}
        try:
            if doi:
                rec = by_doi(doi, use_cache)
                r["found"], r["flags"] = rec, compare(entry, rec) if rec else ["not_found"]
            if ax and (not doi or r["flags"] == ["not_found"]):
                if arxiv_error:
                    raise RuntimeError(arxiv_error)
                rec = arxiv.get(ax)
                r["found"], r["flags"] = rec, compare(entry, rec) if rec else ["not_found"]
            if not doi and not ax:
                by_hand = entry["type"] in BY_HAND and bool(entry.get("url"))  # a web page or software: no paper to find
                rec = by_title(entry["title"], use_cache) if entry.get("title") and not by_hand else None
                # the same title by other authors is another paper (short titles collide), not a confirmation
                if rec and "authors_differ" not in compare(entry, rec):
                    r["found"], r["flags"] = rec, ["no_id"] + compare(entry, rec)
                else:
                    r["flags"] = ["manual"] if by_hand else ["unverified"]
        except Exception as e:
            r["status"], r["detail"] = "error", f"{type(e).__name__}: {e}"
            results.append(r)
            continue
        r["status"] = "problem" if any(f in PROBLEMS for f in r["flags"]) else "warning" if r["flags"] else "ok"
        results.append(r)
    return results


def report(results: list[dict], unused: list[str], language: str) -> str:
    t, groups = TEXT[language], {"problem": [], "warning": [], "error": [], "ok": []}
    for r in results:
        groups[r["status"]].append(r)
    lines = [t["title"], "", t["made"], "", t["sum"].format(n=len(results), ok=len(groups["ok"]), p=len(groups["problem"]),
                                                             w=len(groups["warning"]), e=len(groups["error"])), "", t["pass"], ""]
    for status, head in (("problem", "h_problem"), ("warning", "h_warn"), ("error", "h_error")):
        if groups[status]:
            lines += [t[head], ""]
        for r in groups[status]:
            why = "; ".join(t[f] for f in r["flags"]) or f"{t['error']}: {r['detail']}"
            lines.append(f"- `{r['key']}` {('(' + r['id'] + ') ') if r['id'] else ''}— {why}")
            if r["title"]:
                lines.append(f"  - {t['bib']}: {r['title']}")
            if r["found"]:
                f = r["found"]
                lines.append(f"  - {t['found']} ({f['source']}): {f['title']} ({f['year'] or '?'})")
                if "no_id" in r["flags"] and f["doi"]:
                    lines.append(f"  - {t['suggest']}: `doi = {{{f['doi']}}}`")
        if groups[status]:
            lines.append("")
    if groups["ok"]:
        lines += [t["h_ok"], "", ", ".join(f"`{r['key']}`" for r in groups["ok"]), ""]
    if unused:
        lines += [t["h_unused"], "", ", ".join(f"`{k}`" for k in unused), ""]
    return "\n".join(lines)


def run(bib: Path, tex: Path | None = None, use_cache: bool = True) -> dict:
    entries = parse_bib(bib.read_text(encoding="utf-8", errors="replace"))
    results = check(entries, use_cache)
    save_cache()
    keys, cited = {e["key"] for e in entries}, cited_keys(tex) if tex else set()
    for key in sorted(cited - keys):
        results.append({"key": key, "title": "", "id": "", "flags": ["uncited_key"], "found": None, "detail": "", "status": "problem"})
    count = {s: sum(r["status"] == s for r in results) for s in ("ok", "warning", "problem", "error")}
    return {"results": results, "unused": sorted(keys - cited) if cited else [], "count": count,
            "exit": 1 if count["problem"] else 2 if count["error"] else 0}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("bib", nargs="?", default="paper/references.bib")
    ap.add_argument("--tex", default="paper", help="folder with the paper's .tex files, to compare cited keys (default: paper)")
    ap.add_argument("--out", default="literature/reference_check.md")
    ap.add_argument("--no-cache", action="store_true", help="ask the services again instead of using answers from the last 30 days")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    bib = (ROOT / args.bib) if not Path(args.bib).is_absolute() else Path(args.bib)
    if not bib.is_file():
        print(f"找不到 {args.bib}", file=sys.stderr)
        return 1
    language = lang()
    result = run(bib, ROOT / args.tex, not args.no_cache)
    text = report(result["results"], result["unused"], language)
    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text + "\n", encoding="utf-8", newline="\n")
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    else:
        print(text if result["results"] else TEXT[language]["none"])
        print(TEXT[language]["done"].format(path=args.out))
    return result["exit"]


if __name__ == "__main__":
    sys.exit(main())

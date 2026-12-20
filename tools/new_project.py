#!/usr/bin/env python3
"""Start a new research project: copy the workflow, and nothing else, into a new folder.

    python tools/new_project.py ../my-new-idea

The new folder gets the rules, the team members, the tools and the dashboard, with an empty
idea file and an untouched progress file. It does NOT get this project's idea, literature,
theory, experiments, paper, reviews, downloads, activity log or team settings.
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = Path(__file__).resolve().parent / "templates"

# the workflow itself: copied as it is
FILES = ["CLAUDE.md", "README.md", "README.en.md", "CLAUDE.en.md", "GUIDE.en.md", "使用说明.md", "CHANGELOG.md", "LICENSE", ".gitignore", ".gitattributes",
         "启动面板.bat", "start_dashboard.sh", ".claude/settings.json", ".claude/launch.json"]
FOLDERS = [".claude/agents", ".claude/commands", "tools", "tests", ".github", "experiments/src/_template"]
# where the research goes: created empty
EMPTY = ["literature/pdfs", "literature/external", "theory/checks", "experiments/src", "experiments/results",
         "experiments/figures", "paper", "reviews/raw", "reviews/discussions", "reviews/outbox", "reviews/inbox"]
SKIP = shutil.ignore_patterns("__pycache__", "*.pyc")


def create(dest: Path) -> list[str]:
    dest = dest.resolve()
    if dest == ROOT or ROOT in dest.parents:
        raise ValueError("新项目不能建在当前项目的文件夹里面")
    if dest.exists() and any(dest.iterdir()):
        raise ValueError(f"{dest} 已经存在而且不是空的")
    made = []
    for rel in FILES:
        if (ROOT / rel).is_file():
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / rel, dest / rel)
            made.append(rel)
    for rel in FOLDERS:
        if (ROOT / rel).is_dir():
            shutil.copytree(ROOT / rel, dest / rel, ignore=SKIP)
            made.append(rel + "/")
    for rel in EMPTY:
        (dest / rel).mkdir(parents=True, exist_ok=True)
        (dest / rel / ".gitkeep").touch()
    for src in sorted(TEMPLATES.rglob("*")):  # the files that hold a project's state, in their untouched form
        if src.is_file():
            rel = src.relative_to(TEMPLATES)
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / rel)
            made.append(rel.as_posix())
    return made


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dest", help="the folder to create")
    args = ap.parse_args()
    try:
        made = create(Path(args.dest))
    except (ValueError, OSError) as e:
        print(f"没有创建：{e}", file=sys.stderr)
        return 1
    dest = Path(args.dest).resolve()
    print(f"已创建 {dest}（{len(made)} 项）。")
    print(f"下一步：用 Claude Code 打开这个文件夹，在 00_idea/idea.md 里写下想法，然后输入 /kickoff。")
    return 0


if __name__ == "__main__":
    sys.exit(main())

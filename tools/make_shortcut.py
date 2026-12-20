#!/usr/bin/env python3
"""Create the desktop shortcut for the dashboard (Windows; run once on each computer).

    python tools/make_shortcut.py           # make the shortcut, or refresh this project's own
    python tools/make_shortcut.py --force   # also replace a shortcut that opens another project

The shortcut points at 启动面板.bat in this project folder, wherever the folder is. There is one
shortcut of this name on the desktop; when it already opens another project's dashboard it is
left alone, unless --force is given.

Exit code: 0 = created, 1 = not created (one plain sentence), 2 = wrong usage.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

import team_config

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "启动面板.bat"
NAME = "研究团队面板.lnk"

TEXT = {
    "zh": {
        "windows": "桌面快捷方式只能在 Windows 上创建。macOS / Linux 请运行 ./start_dashboard.sh 打开面板。",
        "missing": "找不到 {target}，没有创建快捷方式。",
        "other": "桌面上的“{name}”打开的是另一个项目（{old}），没有改动它。要改成打开这个项目，请加上 --force 再运行一次。",
        "unreadable": "桌面上已经有“{name}”，但读不出它打开的是哪个项目，所以没有改动它。要替换它，请加上 --force 再运行一次。",
        "failed": "没有创建快捷方式：{error}",
        "made": "已在桌面创建快捷方式“{name}”，双击它就能打开这个项目的面板。",
    },
    "en": {
        "windows": "The desktop shortcut can only be made on Windows. On macOS / Linux, run ./start_dashboard.sh to open the dashboard.",
        "missing": "{target} was not found, so no shortcut was made.",
        "other": "The desktop shortcut \"{name}\" opens another project ({old}), so it was left alone. To make it open this project, run this again with --force.",
        "unreadable": "There is already a \"{name}\" on the desktop, but it cannot be told which project it opens, so it was left alone. To replace it, run this again with --force.",
        "failed": "The shortcut was not made: {error}",
        "made": "Made the desktop shortcut \"{name}\"; double-click it to open this project's dashboard.",
    },
}


def say(key: str, **values: object) -> str:
    lang = "en" if team_config.load().get("language") == "en" else "zh"
    return TEXT[lang][key].format(**values)


def _ps(text: str) -> str:
    """A value inside single quotes in PowerShell."""
    return text.replace("'", "''")


def existing_target() -> tuple[bool, str | None]:
    """Whether the desktop already has a shortcut of this name, and what it opens (None: unreadable)."""
    script = (
        "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
        "$p = Join-Path ([Environment]::GetFolderPath('Desktop')) '%s'; "
        "if (Test-Path -LiteralPath $p) { 'EXISTS:' + (New-Object -ComObject WScript.Shell).CreateShortcut($p).TargetPath } "
        "else { 'NONE' }"
    ) % _ps(NAME)
    p = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, encoding="utf-8", errors="replace")
    out = (p.stdout or "").strip()
    if p.returncode == 0 and out == "NONE":
        return False, ""
    if p.returncode == 0 and out.startswith("EXISTS:"):
        return True, out[len("EXISTS:"):].strip()
    return True, None  # could not look: treat it as there, and do not touch it


def same_file(a: str, b: Path) -> bool:
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(str(b)))


def write_shortcut() -> subprocess.CompletedProcess:
    script = (
        "$d = [Environment]::GetFolderPath('Desktop'); "
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d '%s')); "
        "$s.TargetPath = '%s'; $s.WorkingDirectory = '%s'; $s.WindowStyle = 7; "
        "$s.IconLocation = \"$env:SystemRoot\\System32\\imageres.dll,109\"; $s.Save(); "
        "Write-Output (Join-Path $d '%s')"
    ) % (_ps(NAME), _ps(str(TARGET)), _ps(str(ROOT)), _ps(NAME))
    return subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true", help="replace the shortcut even when it opens another project")
    args = ap.parse_args(argv)  # --help and wrong arguments stop here, before anything is made
    if os.name != "nt":
        print(say("windows"), file=sys.stderr)
        return 1
    if not TARGET.is_file():
        print(say("missing", target=TARGET), file=sys.stderr)
        return 1
    if not args.force:
        exists, old = existing_target()
        if exists and old is None:
            print(say("unreadable", name=NAME), file=sys.stderr)
            return 1
        if exists and old and not same_file(old, TARGET):
            print(say("other", name=NAME, old=old), file=sys.stderr)
            return 1
    p = write_shortcut()
    if p.returncode != 0:
        print(say("failed", error=(p.stderr or p.stdout).strip()), file=sys.stderr)
        return 1
    print(say("made", name=NAME))
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Build the desktop app and its installer.

    python -m pip install -r app/requirements-build.txt
    python app/build.py --version v0.4.0                 # from the last commit (what CI does)
    python app/build.py --version v0.4.0-dev --worktree  # from the files as they are now, for trying out changes

Steps:
  1. template/: the workflow the app carries, from `git archive HEAD` (or, with --worktree, the tracked and
     untracked-but-not-ignored files as they are). The template's own tests, CI and this app/ folder are left
     out. template/.release holds the version (tools/new_project.py records it in each new project).
  2. PyInstaller makes app/build/dist/Easy Auto Research(.app) with launcher.html and template/ inside.
     On Windows, "Easy Auto Research.exe.config" goes next to it (see NETFX_CONFIG).
  3. The built app runs its own --selftest; the build stops if it fails.
  4. The installer, in app/build/out/:
       Windows: EasyAutoResearch-Setup-<version>.exe (Inno Setup 6, per-user, no administrator rights),
                plus EasyAutoResearch-<version>-windows-portable.zip;
       macOS:   EasyAutoResearch-<version>-macos-arm64.dmg or -macos-intel.dmg, for the Mac it is built on
                (hdiutil; drag the app into Applications).
     Without Inno Setup on Windows, only the portable zip is made (and the build says so).

Exit code 0 = built; 1 = a step failed (the step is named).
"""
from __future__ import annotations

import argparse
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
BUILD = HERE / "build"
NAME = "Easy Auto Research"
FILE_NAME = "EasyAutoResearch"
LEAVE_OUT = ("tests", ".github", "app", "app-rs", "docs")
VERSION = re.compile(r"v?\d+(\.\d+){1,3}([-+][0-9A-Za-z.-]+)?")


def step(text: str) -> None:
    print(f"== {text}", flush=True)


def fail(text: str) -> int:
    print(f"BUILD FAILED: {text}", file=sys.stderr, flush=True)
    return 1


def make_template(version: str, worktree: bool) -> Path:
    tpl = BUILD / "template"
    if tpl.exists():
        shutil.rmtree(tpl)
    tpl.mkdir(parents=True)
    if worktree:
        names = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=REPO,
                               capture_output=True, check=True).stdout.decode("utf-8").split("\0")
        for name in filter(None, names):
            src = REPO / name
            if src.is_file() and name.split("/")[0] not in LEAVE_OUT:
                (tpl / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, tpl / name)
    else:
        data = subprocess.run(["git", "archive", "--format=tar", "HEAD"], cwd=REPO, capture_output=True, check=True).stdout
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            members = [m for m in tar.getmembers() if m.name.split("/")[0] not in LEAVE_OUT]
            tar.extractall(tpl, members=members, filter="data")
    for name in LEAVE_OUT:
        shutil.rmtree(tpl / name, ignore_errors=True)
    (tpl / ".release").write_text(version + "\n", encoding="utf-8")
    return tpl


def pyinstaller(tpl: Path) -> Path:
    sep = os.pathsep
    icon = HERE / ("icon.icns" if sys.platform == "darwin" else "icon.ico")
    argv = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--name", NAME,
            "--icon", str(icon), "--add-data", f"{HERE / 'launcher.html'}{sep}.", "--add-data", f"{tpl}{sep}template",
            "--distpath", str(BUILD / "dist"), "--workpath", str(BUILD / "work"), "--specpath", str(BUILD)]
    if sys.platform == "darwin":
        argv += ["--osx-bundle-identifier", "io.github.easy-auto-research"]
    subprocess.run(argv + [str(HERE / "launcher.py")], cwd=REPO, check=True)
    return BUILD / "dist" / (f"{NAME}.app" if sys.platform == "darwin" else NAME)


# A zip downloaded with a browser and unpacked with File Explorer marks every file as coming from the internet.
# .NET Framework then refuses to load the window's assemblies (pythonnet, WebView2), and the app silently falls
# back to the browser. This setting, read from "<exe>.config" next to the program, lets it load them.
NETFX_CONFIG = """<?xml version="1.0" encoding="utf-8"?>
<configuration>
  <runtime>
    <loadFromRemoteSources enabled="true"/>
  </runtime>
</configuration>
"""


def netfx_config(dist: Path) -> Path:
    cfg = dist / f"{NAME}.exe.config"
    cfg.write_text(NETFX_CONFIG, encoding="utf-8")
    return cfg


def app_exe(dist: Path) -> Path:
    if sys.platform == "darwin":
        return dist / "Contents" / "MacOS" / NAME
    return dist / (f"{NAME}.exe" if os.name == "nt" else NAME)


def selftest(dist: Path) -> dict:
    out = BUILD / "selftest.json"
    out.unlink(missing_ok=True)
    subprocess.run([str(app_exe(dist)), "--selftest", "--out", str(out)], timeout=120)
    return json.loads(out.read_text(encoding="utf-8")) if out.is_file() else {}


def iscc() -> str:
    for c in (shutil.which("iscc"), shutil.which("ISCC"),
              os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Inno Setup 6", "ISCC.exe"),
              os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Inno Setup 6", "ISCC.exe")):
        if c and os.path.isfile(c):
            return c
    return ""


def windows_installer(dist: Path, version: str, out: Path) -> list[Path]:
    made = []
    portable = out / f"{FILE_NAME}-{version}-windows-portable.zip"
    with zipfile.ZipFile(portable, "w", zipfile.ZIP_DEFLATED) as z:
        for f in dist.rglob("*"):
            if f.is_file():
                z.write(f, Path(NAME) / f.relative_to(dist))
    made.append(portable)
    compiler = iscc()
    if not compiler:
        print("Inno Setup 6 was not found: only the portable zip was made. Install it from https://jrsoftware.org/isdl.php", flush=True)
        return made
    subprocess.run([compiler, f"/DAppVersion={version}", f"/DSourceDir={dist}", f"/DOutputDir={out}",
                    f"/DIconFile={HERE / 'icon.ico'}", str(HERE / "installer.iss")], check=True)
    made.append(out / f"{FILE_NAME}-Setup-{version}.exe")
    return made


def mac_dmg(dist: Path, version: str, out: Path) -> list[Path]:
    stage = BUILD / "dmg"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir()
    subprocess.run(["ditto", str(dist), str(stage / dist.name)], check=True)  # keeps the bundle's links and attributes
    os.symlink("/Applications", stage / "Applications")
    arch = "arm64" if platform.machine() == "arm64" else "intel"
    dmg = out / f"{FILE_NAME}-{version}-macos-{arch}.dmg"
    subprocess.run(["hdiutil", "create", "-volname", NAME, "-srcfolder", str(stage), "-ov", "-format", "UDZO", str(dmg)],
                   check=True)
    return [dmg]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", required=True, help="e.g. v0.4.0 (a tag) or 0.0.0-dev")
    ap.add_argument("--worktree", action="store_true", help="carry the files as they are now, not the last commit")
    args = ap.parse_args(argv)
    if not VERSION.fullmatch(args.version):
        return fail(f"--version {args.version!r} is not a version such as v0.4.0")
    BUILD.mkdir(exist_ok=True)
    out = BUILD / "out"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir()
    try:
        step("template")
        tpl = make_template(args.version, args.worktree)
        step("PyInstaller")
        dist = pyinstaller(tpl)
        if os.name == "nt":
            netfx_config(dist)
        step("selftest")
        result = selftest(dist)
        print(json.dumps(result, ensure_ascii=False), flush=True)
        if not result or not all(result.get(k) for k in ("new_project", "claude_md", "page", "server", "token_enforced")):
            return fail("the built app's selftest did not pass")
        if result.get("version") != args.version:
            return fail(f"the built app says version {result.get('version')!r}")
        step("installer")
        if os.name == "nt":
            made = windows_installer(dist, args.version, out)
        elif sys.platform == "darwin":
            made = mac_dmg(dist, args.version, out)
        else:
            shutil.make_archive(str(out / f"{FILE_NAME}-{args.version}-linux"), "gztar", dist.parent, dist.name)
            made = list(out.glob("*.tar.gz"))
    except (subprocess.CalledProcessError, OSError) as exc:
        return fail(str(exc))
    for f in made:
        print(f"made: {f} ({f.stat().st_size / 1e6:.1f} MB)", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

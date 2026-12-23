"""Run cargo for app-rs with rustup's x86_64-pc-windows-gnu toolchain when GNU binutils is not installed.

    python tools/gnu.py build --release     # any cargo command: build, test, check, clippy, ...

Two things differ from a plain `cargo build` there:
  1. rustc makes import libraries (for the `windows` crates' raw-dylib imports) with GNU dlltool, which needs
     binutils' assembler; rustup does not ship it. tools/dlltool.py (through dlltool.cmd) does the same job, and
     this script points rustc at it (CARGO_ENCODED_RUSTFLAGS=-Cdlltool=...).
     It passes --target x86_64-pc-windows-gnu, so the flag reaches only the app's own code and its libraries,
     not the build scripts and macros cargo runs on this computer: the program lands in
     target/x86_64-pc-windows-gnu/<debug|release>/.
  2. With the GNU toolchain the WebView2 loader is a DLL (with MSVC it is linked in). After a build, this script
     copies WebView2Loader.dll from the webview2-com-sys crate next to the program.

With the MSVC toolchain (the usual one on Windows, and CI), or with a full MinGW install, run cargo directly.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CRATE = HERE.parent
TARGET = "x86_64-pc-windows-gnu"


def loader_dll() -> Path | None:
    out = subprocess.run(["cargo", "metadata", "--format-version", "1", "--manifest-path", str(CRATE / "Cargo.toml")],
                         capture_output=True, text=True, encoding="utf-8")
    if out.returncode != 0:
        return None
    for p in json.loads(out.stdout)["packages"]:
        if p["name"] == "webview2-com-sys":
            dll = Path(p["manifest_path"]).parent / "x64" / "WebView2Loader.dll"
            return dll if dll.is_file() else None
    return None


def main(argv: list[str]) -> int:
    env = dict(os.environ, CARGO_ENCODED_RUSTFLAGS=f"-Cdlltool={HERE / 'dlltool.cmd'}")
    if argv and not argv[0].startswith("-") and "--target" not in argv:
        argv = [argv[0], "--target", TARGET, *argv[1:]]
    code = subprocess.run(["cargo", *argv], cwd=CRATE, env=env).returncode
    if code == 0 and argv and argv[0] in ("build", "b", "test", "t"):
        dll = loader_dll()
        for profile in ("debug", "release"):
            folder = CRATE / "target" / TARGET / profile
            if dll and (folder / "easy-auto-research.exe").is_file():
                shutil.copy2(dll, folder / dll.name)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

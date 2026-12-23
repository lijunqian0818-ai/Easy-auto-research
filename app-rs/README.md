# app-rs: the desktop app in Rust

A Rust version of `app/launcher.py`, meant to replace the PyInstaller build. It is the same app:

- **The same page.** `app/launcher.html` stays the single UI. It is built into the program
  (`include_str!`) and served exactly as `launcher.py` serves it, so a change to the page needs no change here.
- **The same API.** Every endpoint and action of `launcher.py`, with the same JSON: `GET /`, `/api/state`,
  `/api/env`, `/api/ping`; `POST /api/lang`, `/api/install`, `/api/new`, `/api/add`, `/api/forget`, `/api/pick`,
  `/api/dashboard`, `/api/claude`, `/api/folder`, `/api/update`, `/api/url`. `/api/new` also takes an optional
  `code_lang` (`python`, `rust`, `cpp`, `julia`, `r`; missing means `python`), passed to `tools/new_project.py` as
  `--code-lang`; any other value is refused with a plain message, as `launcher.py` does.
- **The same security model.** 127.0.0.1 only, a random port, a random token (24 bytes, base64url) in the
  address's `#t=` part that the page sends as `X-App-Token`. The Host must be `127.0.0.1:<port>` or
  `localhost:<port>`; a request line with a full address (`GET http://...`) or `//...` is refused; a POST must be
  `application/json`. The same refusals (403 `forbidden`, 400 `bad request`, `{"ok": false, "error": "refused"}`,
  plain refusals as 200 answers, other failures as 500 with one line), and the same response headers (CSP,
  `nosniff`, `X-Frame-Options: DENY`, `no-store`, `no-referrer`).
- **The same files.** The settings file and its place are shared with `launcher.py`: `app.json` in `EAR_APP_HOME`,
  else `%APPDATA%\EasyAutoResearch`, `~/Library/Application Support/EasyAutoResearch`, or
  `~/.config/easy-auto-research`; the same keys and values, in the layout of
  `json.dumps(..., ensure_ascii=False, indent=1)`. Only the key order differs: this app writes keys sorted
  (`lang`, `parent`, `recent`; `name`, `opened`, `path`), `launcher.py` in insertion order (`recent`, `lang`,
  `parent`; `path`, `name`, `opened`). Neither app depends on the order, so both can be used on the same computer.
  `~/.easy-auto-research` is never read.
- **The same behaviour.** Environment checks (Python 3.10+, Git, Claude Code; on Windows PATH is read fresh from
  the registry, on macOS from the login shell), the same install plans and terminals (a PowerShell window on
  Windows with every value passed in `EAR_*` variables, a `.command` file opened with `/usr/bin/open -a Terminal`
  on macOS, `x-terminal-emulator`/`gnome-terminal`/`konsole`/`xterm` on Linux), project creation with
  `tools/new_project.py`, dashboards with `tools/dashboard.py` (the address is read from its
  `http://127.0.0.1:PORT` line), Claude Code in a terminal (optionally with `/kickoff`), folders, workflow updates
  with `tools/update.py` (preview first), the newest GitHub release, `--selftest`, `--no-window`, `--no-open`, the
  90-second idle exit when the page is in the browser, and stopping the dashboards it started when the window
  closes or the app exits. Helper programs get no console window (`CREATE_NO_WINDOW`).

## Layout

| File | What it is |
|---|---|
| `src/server.rs` | the HTTP server (std only), routing, the security checks, every action, `--selftest` |
| `src/projects.rs` | create / dashboards / Claude Code / update |
| `src/checks.rs` | Python, Git, Claude Code; the template folder; the app's version; the newest release |
| `src/plans.rs` | install plans, terminals, the app's messages (zh/en, the same text as `launcher.py`) |
| `src/settings.rs` | `app.json` |
| `src/sys.rs` | random bytes, local time, PATH, `which`, running programs with a time limit, opening pages |
| `src/util.rs` | quoting (PowerShell incl. typographic quotes, AppleScript, shell), `safe_url`, `clean_path`, `bad_name`, versions, pathlib-style paths |
| `src/winres.rs`, `build.rs` | the Windows icon (`app/icon.ico`) and manifest, written as a COFF resource object |
| `src/main.rs` | the command line and the window (tao + wry; the folder dialog with rfd) |
| `tests/api.rs` | the server driven over HTTP, in process |
| `tools/gnu.py`, `tools/dlltool.py`, `tools/dlltool.cmd` | building with rustup's `x86_64-pc-windows-gnu` toolchain without binutils (below) |

Dependencies: `serde_json`; `libc` on macOS/Linux; and, for the window (feature `window`, on by default, Windows
and macOS only), `tao`, `wry` and `rfd`. No async runtime, no TLS library (the release check uses the system's
`curl`), no regex crate. Linux builds have no window: the page opens in the browser.

## Building

    cargo build --release                  # Windows (MSVC toolchain) or macOS
    target/release/easy-auto-research --selftest --template .. --out selftest.json
    cargo test --release                   # needs Python 3.10+ on PATH (the tests make a real project)
    cargo build --release --no-default-features   # browser-only, without tao/wry/rfd

On Windows the program is a GUI program (`windows_subsystem = "windows"`): it has no console; `--selftest`
writes its JSON to `--out`. The icon and a manifest (per-monitor DPI, common controls 6, `asInvoker`) are put in
by `build.rs`, which writes the resource object itself, so no `rc.exe` or `windres` is needed.

**Windows with rustup's GNU toolchain (`x86_64-pc-windows-gnu`) and no MinGW install.** Two things need help:
the `windows` crates' `raw-dylib` imports make rustc run GNU `dlltool`, and rustup's `dlltool` cannot work without
binutils' assembler (it fails with `dlltool.exe: CreateProcess`); and with GNU, the WebView2 loader is a DLL
(`WebView2Loader.dll`, 157 KB) that must sit next to the program (MSVC builds link it in). Use

    python tools/gnu.py build --release    # any cargo command; output in target/x86_64-pc-windows-gnu/release/

which points rustc at `tools/dlltool.py` (a stand-in that writes GNU-style import libraries, standard library
only) and copies `WebView2Loader.dll` next to the program.

**Release profile.** `opt-level = "z"`, `lto = true`, `codegen-units = 1`, `strip = true`, `panic = "unwind"`.
Measured on the browser-only program (this crate rebuilt each way; its dependencies as built by the release
profile): `z`+unwind 698,368 bytes, `s`+unwind 743,424, `z`+abort 642,560, `s`+abort 673,280. `z` is the smaller;
`abort` would save another 8 % (55 KB) but would end the whole app on any bug in a request, where `launcher.py`
answers that one request with an error, so it is not used.

## Where the workflow comes from

New projects are made from a copy of the workflow (the template). The program looks, in order, at
`--template DIR`, the `EAR_TEMPLATE` environment variable, `template/` next to the program, `../Resources/template`
(inside a macOS `.app`), and, in debug builds only, the repository it was built from. A relative `--template` or
`EAR_TEMPLATE` is made absolute against the folder the app was started in (update.py runs in the project folder). `template/.release` holds
the version (`v?\d+(\.\d+){1,3}([-+][0-9A-Za-z.-]+)?`, else `dev`).

## Where it differs from launcher.py, on purpose

- Answers are `HTTP/1.0` with `Connection: close` (as `http.server`); a target starting with `//` is refused
  (Python first collapses it to `/`).
- Opening the same project's dashboard again brings its window to the front instead of opening another one.
  Closing the main window stops the dashboards and closes their windows (the app ends).
- `which` does not look in the current folder first (Python's `shutil.which` does on Windows).
- The release check runs the system `curl` (`%SystemRoot%\System32\curl.exe` on Windows 10+, `/usr/bin/curl` on
  macOS), so the program carries no TLS code. Without curl there is simply no "newer version" banner.
- An unexpected failure inside a request answers 500 `internal error` (the release profile keeps
  `panic = "unwind"` for this; see "Release profile").

## Tests

**The current sources have not been run.** The results marked "passed" below are from an earlier build of these
sources (Windows 11, 2026-12-20, before the last changes). Every later change, including the refusal of an
unknown `code_lang`, the absolute template path and the reaping of openers and terminals, has only been
**type-checked** (`rustc --emit=metadata -D warnings`: the library, its tests, `tests/api.rs` and the browser-only
`main.rs`, for `x86_64-pc-windows-gnu` and `x86_64-apple-darwin`). Smart App Control on the development computer
blocks every newly built program (`os error 4551`, also for a one-line hello world), so nothing newer could be
run there. Treat these tests as not run until the CI job (`.github/workflows/tests.yml`, `app-rs`) passes; the
browser-only program from that earlier build still accepts any `code_lang`.

- 30 unit tests (`src/*`; one, the zombie check, only on macOS/Linux): PowerShell/AppleScript/shell quoting,
  `safe_url` (incl. `\`, spaces, user names, ports, look-alike hosts), `clean_path`, `bad_name`, pathlib-style
  paths, versions and `.release` parsing, install plans for Windows/macOS/Linux (winget, the official Claude
  installers, the PATH fix that keeps `REG_EXPAND_SZ`, no path in a script's text), Linux terminal arguments, the
  macOS `.command` file, settings JSON, running programs with a time limit, the resource tree (walked like Windows
  does), a relative template made absolute, openers and terminals waited for. The 28 that existed then
  **passed** on the earlier build; the last two were never run.
- 7 API tests (`tests/api.rs`): token, Host, absolute-form and `//` request lines, wrong tokens, 404/501/400,
  POST content type, bad JSON, negative Content-Length, every plain refusal, `/api/lang`, `/api/state` keys; a
  real project made with this repository's `tools/new_project.py` (team language, `code_lang` → `code_language`,
  an unknown `code_lang` refused, a missing one `python`, the idea in `idea.md`, refusals for a repeated name and a
  project inside a project), the update preview (`up_to_date`, no `--yes` hint), add / forget; dashboards (a
  stand-in `tools/dashboard.py` on ports 8790-8799): started once and reused, a failing one reported with its own
  output, stopped one by one and all at once; settings written by `launcher.py` read back (unknown keys kept,
  broken file → empty list, 30 entries at most); the self-test. An earlier version of these tests **passed** on
  the earlier build; the current version (with the `code_lang` checks) was **not run**.
- The browser-only release program from the earlier build: `--selftest` with `--template` → all keys true except
  `webview` (false: built without the window); without a template → `new_project`/`claude_md` false and exit
  code 1; an unknown argument → exit code 2; started with `--no-open` and never visited, it **exited after 90 s**
  (exit 0).
- macOS: nothing was run on a Mac; see the type check above.

## Size, start and memory

| | PyInstaller app (`app/build/dist`) | Rust, browser-only release build |
|---|---|---|
| program file | 5.47 MB | **0.70 MB** |
| whole app folder without the template | 28.3 MB (89 files) | **0.70 MB** (1 file) |
| start → the server answers `GET /` (median of 7) | 0.167 s | **0.032 s** |
| working set 2 s after that (median) | 45.5 MB | **7.6 MB** |
| private memory (median) | 27.9 MB | **1.5 MB** |

How it was measured: both started with `--no-open` (no window, the same server code path in both apps) and
`EAR_APP_HOME` in a scratch folder; the listening port was read from the Windows TCP table by process id (a
windowed PyInstaller app has no stdout); time from `CreateProcess` to the first `200` for `GET /`; memory with
`GetProcessMemoryInfo` 2 s later; each process killed after. The PyInstaller folder is 29.5 MB with its
1.2 MB `template/`; the Rust app needs the same `template/` next to it. The Rust build was optimized as the
release profile says (`opt-level = "z"`, fat LTO, one codegen unit, stripped) but linked without `tao`/`wry`/`rfd`
(see below). Both runs were on the same machine, one after the other.

**Not measured: the window build.** With the window code the program will be larger (tao, wry and the WebView2
COM bindings; and `WebView2Loader.dll`, 157 KB, next to it with the GNU toolchain), and the window's memory is
mostly the WebView2 processes (`msedgewebview2.exe`), which are the same for both apps.

## What is not done yet

- **The window build was not run or measured on this computer.** Windows 11 Smart App Control is on here and
  blocks newly built unsigned programs: during this work it blocked most cargo build scripts
  (`os error 4551`, "An Application Control policy has blocked this file") and the debug window build of this
  program itself. The library and the tests were therefore compiled with `rustc` directly against libraries cargo
  had already built, and the browser-only program the same way. The window code (`src/main.rs`) compiled and
  linked on Windows (a debug build with tao/wry and the icon resource; for it, the blocked build script of
  `webview2-com-sys`, which only copies the loader DLL and names two libraries, was replaced by a local copy of the
  crate, never committed), but Smart App Control blocked that program too, so the WebView2 window, the second
  window for dashboards, the folder dialog and closing the window were not exercised. The CI job
  (`.github/workflows/tests.yml`, `app-rs`) builds, tests and self-tests on Windows (MSVC), macOS and Linux.
- **macOS** is untested beyond the type check above (the window module was not type-checked for macOS).
- **Packaging is not switched.** `app/build.py` and `app/installer.iss` still build the PyInstaller app
  (`Easy Auto Research.exe` + `_internal/`). To switch: build this program (`cargo build --release`), rename it to
  `Easy Auto Research.exe`, put `template/` next to it (macOS: `Contents/Resources/template`, and a bundle with
  `Info.plist` and `icon.icns`), drop `_internal` and the `.exe.config` file, and run its `--selftest`. Also add
  `app-rs` to `LEAVE_OUT` in `app/build.py`, so the template the app carries does not include this folder.
- **Code signing**: none, as for the PyInstaller app. Signing matters more now: Smart App Control blocks
  unsigned programs outright.

## Recommendation

Switch, after the CI job has built and self-tested the window version on Windows and macOS and someone has
clicked through the window once on each (open a dashboard, choose a folder, close the window and check its
dashboards stop). The server and all actions are the same code paths as `launcher.py` and are covered by `tests/api.rs` (whose current version still has to pass in
CI, see "Tests"); the
app becomes one small file that starts about five times faster and uses a sixth of the memory (before WebView2),
and it no longer depends on pythonnet/.NET Framework (the cause of the `.exe.config` workaround). Keep
`launcher.py` until then; both apps share the settings file, so users can move between them.

//! What the computer has: Python 3.10+, Git and Claude Code (launcher.py `find_python`, `find_git`,
//! `find_claude`, `check_env`), and which version of the workflow the app carries.

use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock};

use serde_json::{json, Value};

use crate::sys::{self, Env};
use crate::util::{first_version, home_dir, is_tag, is_version, version_parts};

pub const MIN_PYTHON: (u32, u32) = (3, 10);

// ---------------------------------------------------------------- the workflow the app carries

static TEMPLATE: OnceLock<PathBuf> = OnceLock::new();

/// `--template <folder>`: use this copy of the workflow (for development).
pub fn set_template(path: PathBuf) {
    let _ = TEMPLATE.set(absolute(path));
}

/// `path` made absolute against the current folder (lexically, like `os.path.abspath`), so that it still names the
/// same folder when a helper program runs in a project folder (update.py gets `--from <template>`).
pub fn absolute(path: PathBuf) -> PathBuf {
    if path.is_absolute() {
        return path;
    }
    std::path::absolute(&path).unwrap_or(path)
}

fn has_new_project(p: &Path) -> bool {
    p.join("tools").join("new_project.py").is_file()
}

/// The copy of the workflow new projects are made from: --template, else EAR_TEMPLATE, else template/ next to
/// the program (or in the macOS bundle's Resources), else (debug builds only) the repository this was built from.
pub fn template_root() -> PathBuf {
    if let Some(p) = TEMPLATE.get() {
        return p.clone();
    }
    if let Some(p) = std::env::var_os("EAR_TEMPLATE").filter(|p| !p.is_empty()) {
        return absolute(PathBuf::from(p));
    }
    let dir = sys::exe_dir();
    let bundled = dir.join("template");
    for c in [bundled.clone(), dir.join("..").join("Resources").join("template")] {
        if has_new_project(&c) {
            return c;
        }
    }
    #[cfg(debug_assertions)]
    {
        if let Some(repo) = Path::new(env!("CARGO_MANIFEST_DIR")).parent() {
            if has_new_project(repo) {
                return repo.to_path_buf();
            }
        }
    }
    bundled
}

/// The version written at build time (template/.release), or "dev".
pub fn app_version() -> String {
    match std::fs::read_to_string(template_root().join(".release")) {
        Ok(v) if is_version(v.trim()) => v.trim().to_string(),
        _ => "dev".to_string(),
    }
}

// ---------------------------------------------------------------- a newer app on GitHub

static LATEST: Mutex<Option<(String, String)>> = Mutex::new(None);

/// The `tag_name` of a GitHub "latest release" answer, when it is a plain version tag.
pub fn release_tag(body: &str) -> Option<String> {
    let v: Value = serde_json::from_str(body).ok()?;
    let tag = match v.get("tag_name")? {
        Value::String(s) => s.clone(),
        other => other.to_string(),
    };
    is_tag(&tag).then_some(tag)
}

/// Read the newest release's tag: one GET to api.github.com (nothing about the user is sent). It uses the
/// system's curl (Windows 10 and later, macOS and Linux have one), so the app carries no TLS code of its own.
pub fn check_latest() {
    let url = format!("https://api.github.com/repos/{}/releases/latest", crate::REPO);
    let curl = if cfg!(windows) {
        let root = std::env::var("SystemRoot").unwrap_or_else(|_| r"C:\Windows".into());
        format!(r"{root}\System32\curl.exe")
    } else if cfg!(target_os = "macos") {
        "/usr/bin/curl".to_string()
    } else {
        "curl".to_string()
    };
    let env = Env { path: std::env::var("PATH").unwrap_or_default() };
    let args = [curl.as_str(), "-fsSL", "--max-time", "8", "-H", "Accept: application/vnd.github+json", "-H",
                "User-Agent: easy-auto-research-app", url.as_str()];
    if let Some(out) = sys::run(&args, &env, 12.0, None) {
        if out.code == Some(0) {
            if let Some(tag) = release_tag(&out.stdout) {
                *LATEST.lock().unwrap_or_else(|e| e.into_inner()) =
                    Some((tag, format!("https://github.com/{}/releases/latest", crate::REPO)));
            }
        }
    }
}

/// {"tag", "url"} when GitHub has a newer release than this app, else {}.
pub fn newer_app() -> Value {
    let latest = LATEST.lock().unwrap_or_else(|e| e.into_inner()).clone();
    newer_than(&app_version(), latest)
}

pub fn newer_than(current: &str, latest: Option<(String, String)>) -> Value {
    match latest {
        Some((tag, url)) if current != "dev" && !tag.is_empty() && version_parts(&tag) > version_parts(current) => {
            json!({"tag": tag, "url": url})
        }
        _ => json!({}),
    }
}

// ---------------------------------------------------------------- Python, Git, Claude Code

/// Whether Apple's command line tools are installed. Without them /usr/bin/git and /usr/bin/python3 only pop
/// up an install dialog, so they must not even be run.
fn mac_clt() -> bool {
    let env = Env { path: std::env::var("PATH").unwrap_or_default() };
    matches!(sys::run(&["xcode-select", "-p"], &env, 8.0, None), Some(o) if o.code == Some(0))
}

pub fn python_version(exe: &str, env: &Env) -> Option<(u32, u32)> {
    let out = sys::run(&[exe, "-c", "import sys; print(sys.version_info[0], sys.version_info[1])"], env, 20.0, None)?;
    if out.code != Some(0) {
        return None; // e.g. the Microsoft Store stand-in for python.exe, which only prints a hint
    }
    let (a, b) = out.stdout.trim().split_once(' ')?;
    if a.is_empty() || b.is_empty() || !a.bytes().chain(b.bytes()).all(|c| c.is_ascii_digit()) {
        return None;
    }
    Some((a.parse().ok()?, b.parse().ok()?))
}

/// Windows: python.exe in the places the official installer (and winget) put it, newest first.
pub fn windows_pythons() -> Vec<PathBuf> {
    let local = std::env::var("LOCALAPPDATA").unwrap_or_default();
    let pf = std::env::var("ProgramFiles").unwrap_or_else(|_| r"C:\Program Files".into());
    let mut out: Vec<(u64, PathBuf)> = Vec::new();
    for base in [Path::new(&local).join("Programs").join("Python"), PathBuf::from(pf)] {
        let Ok(entries) = std::fs::read_dir(&base) else { continue };
        for e in entries.flatten() {
            let name = e.file_name().to_string_lossy().to_string();
            if name.to_lowercase().starts_with("python3") && e.path().join("python.exe").is_file() {
                let num = name.split(|c: char| !c.is_ascii_digit()).find(|p| !p.is_empty())
                    .and_then(|p| p.parse().ok()).unwrap_or(0);
                out.push((num, e.path().join("python.exe")));
            }
        }
    }
    out.sort_by(|a, b| b.0.cmp(&a.0)); // stable: equal numbers keep their order
    out.into_iter().map(|(_, p)| p).collect()
}

/// macOS: a python.org Python has no web certificates until its "Install Certificates.command" runs. Returns that
/// command's path when it still has to run, else "".
fn mac_missing_certs(exe: &str, ver: (u32, u32), env: &Env) -> String {
    let real = std::fs::canonicalize(exe).map(|p| p.display().to_string()).unwrap_or_else(|_| exe.to_string());
    if !real.contains("/Library/Frameworks/Python.framework/") {
        return String::new();
    }
    let check = "import os, ssl; p = ssl.get_default_verify_paths(); print(int(bool(p.cafile and os.path.isfile(p.cafile)) or bool(p.capath and os.path.isdir(p.capath) and os.listdir(p.capath))))";
    match sys::run(&[exe, "-c", check], env, 20.0, None) {
        Some(o) if o.stdout.trim() == "0" => {
            let cmd = format!("/Applications/Python {}.{}/Install Certificates.command", ver.0, ver.1);
            if Path::new(&cmd).is_file() { cmd } else { String::new() }
        }
        _ => String::new(),
    }
}

/// The Python the workflow will use: the one its commands name ("python", else "python3"), as a new terminal
/// finds it. On Windows, a Python that is installed but not on PATH is reported with its folder.
pub fn find_python(env: &Env) -> Value {
    let mac = cfg!(target_os = "macos");
    let names = if cfg!(windows) { ["python", "python3"] } else { ["python3", "python"] };
    let clt = if mac { mac_clt() } else { true };
    let mut too_old: Option<String> = None;
    for name in names {
        let Some(exe) = sys::which(name, &env.path) else { continue };
        if mac && !clt && exe.starts_with("/usr/bin/") {
            continue;
        }
        let ver = python_version(&exe, env);
        if let Some(v) = ver {
            if v >= MIN_PYTHON {
                let version = format!("{}.{}", v.0, v.1);
                let certs = if mac { mac_missing_certs(&exe, v, env) } else { String::new() };
                if !certs.is_empty() {
                    return json!({"ok": false, "path": exe, "version": version, "state": "certs", "certs": certs});
                }
                return json!({"ok": true, "path": exe, "version": version});
            }
            too_old = Some(format!("{}.{}", v.0, v.1));
        }
    }
    if cfg!(windows) {
        for exe in windows_pythons() {
            let s = exe.display().to_string();
            if let Some(v) = python_version(&s, env) {
                if v >= MIN_PYTHON {
                    let folder = exe.parent().map(|p| p.display().to_string()).unwrap_or_default();
                    return json!({"ok": false, "state": "not_on_path", "path": s, "folder": folder,
                                  "version": format!("{}.{}", v.0, v.1)});
                }
            }
        }
    }
    let state = if too_old.is_some() { "too_old" } else { "missing" };
    json!({"ok": false, "state": state, "version": too_old.unwrap_or_default()})
}

/// The Python to run the workflow's own tools with, or "": one that only lacks web certificates still works.
pub fn usable_python(env: &Env) -> String {
    let py = find_python(env);
    if py["ok"] == true || py["state"] == "certs" {
        py["path"].as_str().unwrap_or("").to_string()
    } else {
        String::new()
    }
}

pub fn find_git(env: &Env) -> Value {
    if cfg!(target_os = "macos") && !mac_clt() {
        match sys::which("git", &env.path) {
            Some(exe) if !exe.starts_with("/usr/bin/") => {}
            _ => return json!({"ok": false, "state": "missing"}),
        }
    }
    let mut exe = sys::which("git", &env.path);
    if exe.is_none() && cfg!(windows) {
        let pf = std::env::var("ProgramFiles").unwrap_or_else(|_| r"C:\Program Files".into());
        let local = std::env::var("LOCALAPPDATA").unwrap_or_default();
        for c in [Path::new(&pf).join("Git").join("cmd").join("git.exe"),
                  Path::new(&local).join("Programs").join("Git").join("cmd").join("git.exe")] {
            if c.is_file() {
                exe = Some(c.display().to_string());
                break;
            }
        }
    }
    let Some(exe) = exe else { return json!({"ok": false, "state": "missing"}) };
    match sys::run(&[&exe, "--version"], env, 15.0, None) {
        Some(o) if o.code == Some(0) => json!({"ok": true, "path": exe, "version": first_version(&o.stdout)}),
        _ => json!({"ok": false, "state": "missing"}),
    }
}

pub fn claude_exe(env: &Env) -> String {
    if let Some(exe) = sys::which("claude", &env.path) {
        return exe;
    }
    let local = home_dir().join(".local").join("bin").join(if cfg!(windows) { "claude.exe" } else { "claude" });
    if local.is_file() { local.display().to_string() } else { String::new() }
}

pub fn find_claude(env: &Env) -> Value {
    let exe = claude_exe(env);
    if exe.is_empty() {
        return json!({"ok": false, "state": "missing"});
    }
    match sys::run(&[&exe, "--version"], env, 30.0, None) {
        Some(o) if o.code == Some(0) => json!({"ok": true, "path": exe, "version": first_version(&o.stdout)}),
        _ => json!({"ok": false, "state": "missing"}),
    }
}

/// Python, Git and Claude Code, each {"ok": bool, "state": ..., "version": ...}, checked side by side.
pub fn check_env() -> Value {
    let env = sys::fresh_env();
    let jobs: [(&str, fn(&Env) -> Value); 3] = [("python", find_python), ("git", find_git), ("claude", find_claude)];
    let mut found = serde_json::Map::new();
    std::thread::scope(|s| {
        let handles: Vec<_> = jobs.iter().map(|(k, f)| (*k, s.spawn(|| f(&env)))).collect();
        for (k, h) in handles {
            // a check that breaks must not take the page down
            let v = h.join().unwrap_or_else(|_| json!({"ok": false, "state": "error", "detail": "the check failed"}));
            found.insert(k.to_string(), v);
        }
    });
    Value::Object(found)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_newer_release_is_offered_only_when_newer() {
        let l = |t: &str| Some((t.to_string(), "https://github.com/x/releases/latest".to_string()));
        assert_eq!(newer_than("v0.4.0", l("v0.5.0"))["tag"], "v0.5.0");
        assert_eq!(newer_than("v0.4.0", l("v0.4.0")), json!({}));
        assert_eq!(newer_than("v0.5.0-dev", l("v0.5.0")), json!({})); // same numbers: not newer
        assert_eq!(newer_than("dev", l("v9.0.0")), json!({}));
        assert_eq!(newer_than("v0.4.0", None), json!({}));
        assert_eq!(release_tag(r#"{"tag_name": "v0.5.0", "x": 1}"#).as_deref(), Some("v0.5.0"));
        assert_eq!(release_tag(r#"{"tag_name": "nightly"}"#), None);
        assert_eq!(release_tag("not json"), None);
    }

    #[test]
    fn a_relative_template_is_made_absolute() {
        // `--template ..` (or EAR_TEMPLATE=..) must not be read against the project folder update.py runs in
        let cwd = std::env::current_dir().unwrap();
        let t = absolute(PathBuf::from("..").join("tpl"));
        assert!(t.is_absolute(), "{}", t.display());
        assert!(t.ends_with("tpl"), "{}", t.display());
        assert!(t.starts_with(cwd.parent().unwrap()), "{} {}", t.display(), cwd.display());
        let abs = cwd.join("x");
        assert_eq!(absolute(abs.clone()), abs);
    }

    #[test]
    fn this_computer_has_python() {
        let env = sys::fresh_env();
        let py = find_python(&env);
        assert_eq!(py["ok"], true, "{py}");
        assert!(!usable_python(&env).is_empty());
        let all = check_env();
        for k in ["python", "git", "claude"] {
            assert!(all[k].get("ok").is_some(), "{all}");
        }
    }
}

//! Research projects: make one (tools/new_project.py), open its dashboard (tools/dashboard.py), Claude Code or
//! folder, and update its workflow (tools/update.py), as launcher.py does.

use std::collections::{HashMap, HashSet};
use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::mpsc;
use std::sync::Mutex;
use std::time::{Duration, Instant};

use serde_json::{json, Value};

use crate::checks::{claude_exe, template_root, usable_python};
use crate::plans::{open_terminal, say};
use crate::settings;
use crate::sys;
use crate::util::{bad_name, clean_path, expanduser, normcase, pure_path, tail_chars, truthy};

/// The main languages a project's experiment code can be written in (team.json "code_language").
pub const CODE_LANGS: [&str; 5] = ["python", "rust", "cpp", "julia", "r"];

pub fn looks_like_project(path: &Path) -> bool {
    path.join("CLAUDE.md").is_file() && path.join("tools").join("dashboard.py").is_file()
}

/// Put the user's words under the first question of 00_idea/idea.md, keeping the rest of the template.
pub fn write_idea(project: &Path, idea: &str) -> std::io::Result<()> {
    let idea = idea.trim();
    if idea.is_empty() {
        return Ok(());
    }
    let f = project.join("00_idea").join("idea.md");
    let text = std::fs::read_to_string(&f).unwrap_or_default().replace("\r\n", "\n").replace('\r', "\n");
    let mut lines: Vec<String> = text.split_terminator('\n').map(str::to_string).collect();
    let heading = |line: &str| {
        let rest = match line.strip_prefix("##") {
            Some(r) => r.trim_start(),
            None => return false,
        };
        rest.strip_prefix('1').is_some_and(|r| r.starts_with(['.', '．', '、']))
    };
    match lines.iter().position(|l| heading(l)) {
        Some(i) => {
            lines.splice(i + 1..i + 1, [String::new(), idea.to_string()]);
        }
        None => lines.extend([String::new(), idea.to_string()]),
    }
    if let Some(dir) = f.parent() {
        std::fs::create_dir_all(dir)?;
    }
    std::fs::write(&f, lines.join("\n").trim_end_matches('\n').to_string() + "\n")
}

static CREATING: Mutex<Option<HashSet<String>>> = Mutex::new(None);

fn io_detail(e: &std::io::Error) -> String {
    // Python's exc.strerror: the message without " (os error N)"
    let s = e.to_string();
    match s.rfind(" (os error ") {
        Some(i) => s[..i].to_string(),
        None => s,
    }
}

/// An error that is a plain answer for the page (launcher.py's RuntimeError) or a failure (any other exception).
#[derive(Debug)]
pub enum Fail {
    Refusal(String),
    Error(String),
}

impl From<std::io::Error> for Fail {
    fn from(e: std::io::Error) -> Self {
        Fail::Error(e.to_string())
    }
}

/// Make a new project with the workflow's own tools/new_project.py (run by the user's Python, the one the project
/// will use). `lang` is the app's language for messages; `team_lang` the language the team will speak in the
/// project (default: `lang`); `code_lang` the main language of its experiment code (one of CODE_LANGS; empty means
/// python, anything else is refused).
pub fn create_project(name: &str, parent: &str, lang: &str, idea: &str, team_lang: &str, code_lang: &str) -> Result<Value, Fail> {
    let name = name.trim();
    let team_lang = if team_lang == "zh" || team_lang == "en" { team_lang } else { lang };
    let code_lang = if code_lang.is_empty() { "python" } else { code_lang };
    if name.is_empty() {
        return Ok(json!({"ok": false, "error": say(lang, "no_name", &[])}));
    }
    if bad_name(name) {
        return Ok(json!({"ok": false, "error": say(lang, "bad_name", &[])}));
    }
    if !CODE_LANGS.contains(&code_lang) {
        return Ok(json!({"ok": false, "error": say(lang, "bad_code_lang", &[])}));
    }
    let env = sys::fresh_env();
    let py = usable_python(&env);
    if py.is_empty() {
        return Ok(json!({"ok": false, "error": say(lang, "need_python", &[])}));
    }
    let parent = clean_path(parent);
    let base_text = if parent.is_empty() { settings::default_parent(lang).display().to_string() } else { parent };
    let base = pure_path(&expanduser(&base_text));
    let dest = pure_path(&Path::new(&base).join(name).display().to_string());
    let key = normcase(&dest);
    {
        let _g = settings::lock();
        let mut set = CREATING.lock().unwrap_or_else(|e| e.into_inner());
        let set = set.get_or_insert_with(HashSet::new);
        if !set.insert(key.clone()) {
            return Ok(json!({"ok": false, "error": say(lang, "busy", &[])}));
        }
    }
    let made = (|| -> Result<Option<Value>, Fail> {
        if let Err(e) = std::fs::create_dir_all(&base) {
            return Ok(Some(json!({"ok": false, "error": say(lang, "bad_parent", &[("detail", &io_detail(&e))])})));
        }
        let script = template_root().join("tools").join("new_project.py").display().to_string();
        // -B: the user's Python must not leave __pycache__ inside the installed app
        let argv = [py.as_str(), "-B", script.as_str(), dest.as_str(), "--lang", team_lang, "--code-lang", code_lang];
        let r = sys::run(&argv, &env, 120.0, None);
        match r {
            Some(out) if out.code == Some(0) => {}
            other => {
                // (r.stderr or r.stdout).strip().splitlines()[-1]
                let text = other.map(|o| if o.stderr.is_empty() { o.stdout } else { o.stderr }).unwrap_or_default();
                let last = text.trim().lines().last().map(str::to_string);
                let err = last.unwrap_or_else(|| say(lang, "failed", &[("detail", "new_project.py")]));
                return Ok(Some(json!({"ok": false, "error": err})));
            }
        }
        write_idea(Path::new(&dest), idea)?;
        Ok(None)
    })();
    {
        let _g = settings::lock();
        if let Some(set) = CREATING.lock().unwrap_or_else(|e| e.into_inner()).as_mut() {
            set.remove(&key);
        }
    }
    if let Some(answer) = made? {
        return Ok(answer);
    }
    settings::remember(&dest)?;
    settings::set_parent(&base)?;
    Ok(json!({"ok": true, "path": dest, "name": crate::util::path_name(&dest)}))
}

// ---------------------------------------------------------------- dashboards

struct Dashboard {
    child: Child,
    url: String,
}

static DASHBOARDS: Mutex<Option<HashMap<String, Dashboard>>> = Mutex::new(None);

fn with_dashboards<R>(f: impl FnOnce(&mut HashMap<String, Dashboard>) -> R) -> R {
    let mut g = DASHBOARDS.lock().unwrap_or_else(|e| e.into_inner());
    f(g.get_or_insert_with(HashMap::new))
}

/// The address a dashboard prints when it is ready (`http://127.0.0.1:PORT`), if this line has one.
pub fn dashboard_url(line: &str) -> Option<String> {
    let at = line.find("http://127.0.0.1:")?;
    let rest = &line[at + 17..];
    let n = rest.bytes().take_while(u8::is_ascii_digit).count();
    (n > 0).then(|| line[at..at + 17 + n].to_string())
}

/// Start the project's own dashboard with the user's Python, or reuse the one this app started.
/// {"ok": true, "url": ...} or {"ok": false, "error": ...}.
pub fn start_dashboard(project: &str, lang: &str) -> Value {
    let key = normcase(project);
    let running = with_dashboards(|d| {
        let dash = d.get_mut(&key)?;
        sys::alive(&mut dash.child).then(|| dash.url.clone())
    });
    if let Some(url) = running {
        return json!({"ok": true, "url": url});
    }
    let env = sys::fresh_env();
    let py = usable_python(&env);
    if py.is_empty() {
        return json!({"ok": false, "error": say(lang, "need_python", &[])});
    }
    // stdout and stderr into one pipe, read line by line (Python: stderr=subprocess.STDOUT)
    let spawned = std::io::pipe().and_then(|(reader, writer)| {
        let mut cmd = Command::new(&py);
        cmd.arg("tools/dashboard.py").current_dir(project).stdin(Stdio::null())
            .stdout(writer.try_clone()?).stderr(writer);
        env.apply(&mut cmd);
        sys::hide_window(&mut cmd);
        let child = cmd.spawn()?;
        drop(cmd); // closes the app's copies of the pipe's writing end
        Ok((child, reader))
    });
    let (mut child, reader) = match spawned {
        Ok(x) => x,
        Err(e) => return json!({"ok": false, "error": say(lang, "no_dashboard", &[("detail", &tail_chars(&e.to_string(), 300))])}),
    };
    let (tx, rx) = mpsc::channel::<Option<String>>();
    std::thread::spawn(move || {
        // keeps reading for as long as the dashboard runs, so its output never fills the pipe
        for line in BufReader::new(reader).lines() {
            match line {
                Ok(l) => {
                    let _ = tx.send(Some(l));
                }
                Err(_) => break,
            }
        }
        let _ = tx.send(None);
    });
    let deadline = Instant::now() + Duration::from_secs(25);
    let mut seen: Vec<String> = Vec::new();
    while Instant::now() < deadline {
        match rx.recv_timeout(Duration::from_millis(500)) {
            Ok(Some(line)) => {
                if let Some(url) = dashboard_url(&line) {
                    if sys::alive(&mut child) {
                        with_dashboards(|d| d.insert(key, Dashboard { child, url: url.clone() }));
                    }
                    // a dashboard that was already running says where it is, then exits
                    return json!({"ok": true, "url": url});
                }
                seen.push(line.trim().to_string());
            }
            Ok(None) => break,
            Err(mpsc::RecvTimeoutError::Timeout) => continue,
            Err(_) => break,
        }
    }
    let _ = child.kill();
    let _ = child.wait();
    let last: Vec<&str> = seen.iter().rev().take(3).rev().map(String::as_str).collect();
    let detail = if last.join(" ").is_empty() { say(lang, "timeout", &[]) } else { last.join(" ") };
    json!({"ok": false, "error": say(lang, "no_dashboard", &[("detail", &crate::util::head_chars(&detail, 300))])})
}

pub fn stop_dashboard(project: &str) {
    let old = with_dashboards(|d| d.remove(&normcase(project)));
    if let Some(mut dash) = old {
        if sys::alive(&mut dash.child) {
            sys::terminate(&mut dash.child);
            let deadline = Instant::now() + Duration::from_secs(5);
            while sys::alive(&mut dash.child) && Instant::now() < deadline {
                std::thread::sleep(Duration::from_millis(50));
            }
            let _ = dash.child.kill();
            let _ = dash.child.wait();
        }
    }
}

/// Ask every dashboard this app started to end (when the app's window closes, and when the app exits).
pub fn stop_dashboards() {
    with_dashboards(|d| {
        for dash in d.values_mut() {
            if sys::alive(&mut dash.child) {
                sys::terminate(&mut dash.child);
            }
        }
    });
}

pub fn dashboards_running() -> bool {
    with_dashboards(|d| d.values_mut().any(|dash| sys::alive(&mut dash.child)))
}

pub fn dashboard_running(project: &str) -> bool {
    with_dashboards(|d| d.get_mut(&normcase(project)).is_some_and(|dash| sys::alive(&mut dash.child)))
}

/// The process ids of the dashboards this app started (for tests and diagnostics).
pub fn dashboard_pids() -> Vec<u32> {
    with_dashboards(|d| d.values().map(|dash| dash.child.id()).collect())
}

// ---------------------------------------------------------------- Claude Code, folders, updates

/// Open Claude Code in the project folder, in a new terminal window (with /kickoff as its first message).
pub fn open_claude(project: &Path, lang: &str, kickoff: bool) -> Value {
    let env = sys::fresh_env();
    let exe = claude_exe(&env);
    if exe.is_empty() {
        return json!({"ok": false, "error": say(lang, "no_claude", &[])});
    }
    let name = project.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_default();
    let values = vec![
        ("EAR_TITLE".to_string(), format!("{name} - Claude Code")),
        ("EAR_CLAUDE".to_string(), exe),
        ("EAR_HINT".to_string(), say(lang, if kickoff { "kickoff_hint" } else { "claude_hint" }, &[])),
    ];
    let script = if cfg!(windows) {
        format!("$Host.UI.RawUI.WindowTitle = $env:EAR_TITLE; Write-Host $env:EAR_HINT -ForegroundColor Cyan; & $env:EAR_CLAUDE{}",
                if kickoff { " '/kickoff'" } else { "" })
    } else {
        format!("echo \"$EAR_HINT\"; \"$EAR_CLAUDE\"{}", if kickoff { " /kickoff" } else { "" })
    };
    match open_terminal(&script, &env, Some(project), &values) {
        Ok(()) => json!({"ok": true}),
        Err(e) => json!({"ok": false, "error": say(lang, "no_terminal", &[("detail", &crate::util::head_chars(&e, 200))])}),
    }
}

/// Preview (or, with yes, apply) bringing the project's workflow to the version this app carries.
pub fn update_project(project: &Path, lang: &str, yes: bool) -> Value {
    let env = sys::fresh_env();
    let py = usable_python(&env);
    if py.is_empty() {
        return json!({"ok": false, "error": say(lang, "need_python", &[])});
    }
    let tpl = template_root();
    let mut script: PathBuf = project.join("tools").join("update.py");
    if !script.is_file() {
        script = tpl.join("tools").join("update.py"); // a project older than update.py: use the app's copy
    }
    let (script, tpl_s, proj_s) = (script.display().to_string(), tpl.display().to_string(), project.display().to_string());
    let mut argv = vec![py.as_str(), "-B", script.as_str(), "--from", tpl_s.as_str(), "--project", proj_s.as_str(), "--lang", lang];
    if yes {
        stop_dashboard(&proj_s); // its code is about to change; the next "Open dashboard" starts the new one
        argv.push("--yes");
    }
    let Some(r) = sys::run(&argv, &env, 300.0, Some(project)) else {
        return json!({"ok": false, "error": say(lang, "update_slow", &[])});
    };
    let mut text = r.stdout.clone();
    if !r.stderr.trim().is_empty() {
        text += &format!("\n{}", r.stderr);
    }
    // the preview ends by telling a terminal user to run it again with --yes: in the app, that is the button
    let text = text.lines().filter(|l| !l.contains("--yes")).collect::<Vec<_>>().join("\n").trim().to_string();
    let ok = r.code == Some(0);
    let mut out = json!({"ok": ok, "text": tail_chars(&text, 8000)});
    if !yes && ok {
        argv.push("--json");
        let up = sys::run(&argv, &env, 300.0, Some(project))
            .filter(|j| j.code == Some(0))
            .and_then(|j| serde_json::from_str::<Value>(&j.stdout).ok())
            .is_some_and(|v| truthy(v.get("up_to_date")));
        out["up_to_date"] = json!(up);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_dashboard_address_is_found_in_its_output() {
        assert_eq!(dashboard_url("Dashboard: http://127.0.0.1:8765 (Ctrl+C)").as_deref(), Some("http://127.0.0.1:8765"));
        assert_eq!(dashboard_url("面板已启动：http://127.0.0.1:8791/").as_deref(), Some("http://127.0.0.1:8791"));
        assert_eq!(dashboard_url("http://127.0.0.1:"), None);
        assert_eq!(dashboard_url("http://localhost:8765"), None);
    }

    #[test]
    fn os_errors_read_like_python_strerror() {
        let e = std::io::Error::from_raw_os_error(5);
        assert!(!io_detail(&e).contains("os error"));
    }
}

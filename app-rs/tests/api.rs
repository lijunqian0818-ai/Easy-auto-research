//! The server driven over HTTP, in the same process: the security rules, every refusal, and a real project
//! made from this repository's workflow with the real Python (tools/new_project.py, tools/update.py).
//! Each test has its own app folder (EAR_APP_HOME), so the user's own list of projects is never touched.

use std::io::{Read, Write};
use std::net::TcpStream;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Duration;

use ear_app::server::{self, BrowserUi, Server};
use ear_app::test_support::with_app_home;
use ear_app::{projects, settings, util};
use serde_json::{json, Value};

fn scratch(tag: &str) -> PathBuf {
    let d = std::env::temp_dir().join(format!("ear-rs-{tag}-{}", util::random_hex(4)));
    std::fs::create_dir_all(&d).unwrap();
    d
}

fn repo() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).parent().unwrap().to_path_buf()
}

struct Http {
    server: Arc<Server>,
}

impl Http {
    fn start() -> Http {
        ear_app::checks::set_template(repo()); // release test builds have no fallback to the repository
        let (server, url) = server::start(0, Arc::new(BrowserUi { no_open: true })).unwrap();
        assert!(url.starts_with(&format!("http://127.0.0.1:{}/#t=", server.port)));
        Http { server }
    }

    fn raw(&self, text: &str) -> (u16, String) {
        let mut sock = TcpStream::connect(("127.0.0.1", self.server.port)).unwrap();
        sock.set_read_timeout(Some(Duration::from_secs(200))).unwrap();
        sock.write_all(text.as_bytes()).unwrap();
        let mut out = Vec::new();
        let _ = sock.read_to_end(&mut out);
        let out = String::from_utf8_lossy(&out).to_string();
        let code = out.split(' ').nth(1).and_then(|c| c.parse().ok()).unwrap_or(0);
        let body = out.split_once("\r\n\r\n").map(|x| x.1.to_string()).unwrap_or_default();
        (code, body)
    }

    fn call(&self, method: &str, path: &str, body: Option<&str>, token: bool, host: Option<&str>, ctype: &str) -> (u16, String) {
        let port = self.server.port;
        let mut req = format!("{method} {path} HTTP/1.1\r\nHost: {}\r\nConnection: close\r\n",
                              host.map(str::to_string).unwrap_or(format!("127.0.0.1:{port}")));
        if token {
            req += &format!("X-App-Token: {}\r\n", self.server.token);
        }
        if let Some(b) = body {
            req += &format!("Content-Type: {ctype}\r\nContent-Length: {}\r\n", b.len());
        }
        req += "\r\n";
        req += body.unwrap_or("");
        self.raw(&req)
    }

    fn get(&self, path: &str) -> Value {
        let (code, body) = self.call("GET", path, None, true, None, "");
        assert_eq!(code, 200, "{path}: {body}");
        serde_json::from_str(&body).unwrap()
    }

    fn post(&self, path: &str, body: Value) -> Value {
        let (code, text) = self.call("POST", path, Some(&body.to_string()), true, None, "application/json");
        assert_eq!(code, 200, "{path}: {text}");
        serde_json::from_str(&text).unwrap()
    }
}

#[test]
fn the_page_loads_but_the_api_needs_the_token_the_host_and_a_plain_target() {
    let home = scratch("sec");
    with_app_home(&home, || {
        let h = Http::start();
        let port = h.server.port;
        let (code, page) = h.call("GET", "/", None, false, None, "");
        assert_eq!(code, 200);
        assert!(page.contains("<html") && page.contains("X-App-Token"));
        assert_eq!(h.call("GET", "/?x=1", None, false, None, "").0, 200);
        assert_eq!(h.call("GET", "/api/state", None, false, None, "").0, 403);
        assert_eq!(h.call("GET", "/api/state", None, false, Some(&format!("localhost:{port}")), "").0, 403);
        assert!(h.get("/api/state").get("projects").is_some());
        assert_eq!(h.call("GET", "/api/state", None, true, Some(&format!("localhost:{port}")), "").0, 200);
        // another host name (DNS rebinding), with or without the token
        assert_eq!(h.call("GET", "/", None, false, Some("evil.example"), "").0, 403);
        assert_eq!(h.call("GET", "/api/state", None, true, Some(&format!("evil.example:{port}")), "").0, 403);
        assert_eq!(h.call("GET", "/api/state", None, true, Some("127.0.0.1:1"), "").0, 403);
        // a full address in the request line still needs the token (and is refused even with it)
        for line in [format!("GET http://127.0.0.1:{port}/api/state"), "GET http://x/api/state".into(), "GET //x/api/state".into()] {
            let (code, _) = h.raw(&format!("{line} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n"));
            assert_eq!(code, 403, "{line}");
        }
        let (code, _) = h.raw(&format!("GET http://127.0.0.1:{port}/api/state HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nX-App-Token: {}\r\n\r\n", h.server.token));
        assert_eq!(code, 403);
        // a wrong token of the right length
        let wrong = "A".repeat(h.server.token.len());
        let (code, _) = h.raw(&format!("GET /api/state HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nX-App-Token: {wrong}\r\n\r\n"));
        assert_eq!(code, 403);
        assert_eq!(h.call("GET", "/api/nothing", None, true, None, "").0, 404);
        assert_eq!(h.call("PUT", "/api/state", None, true, None, "").0, 501);
        assert_eq!(h.raw("GARBAGE\r\n\r\n").0, 400);
        let hello = h.get("/api/ping");
        assert_eq!(hello, json!({"ok": true}));
    });
    let _ = std::fs::remove_dir_all(home);
}

#[test]
fn a_post_must_be_json_and_plain_refusals_are_answers() {
    let home = scratch("post");
    with_app_home(&home, || {
        let h = Http::start();
        let body = r#"{"path": "x"}"#;
        assert_eq!(h.call("POST", "/api/forget", Some(body), true, None, "text/plain").0, 403);
        assert_eq!(h.call("POST", "/api/forget", Some(body), false, None, "application/json").0, 403);
        assert_eq!(h.call("POST", "/", Some(body), true, None, "application/json").0, 403);
        assert_eq!(h.call("POST", "/api/forget", Some(body), true, None, "application/json; charset=utf-8").0, 200);
        assert_eq!(h.post("/api/forget", json!({"path": "x"})), json!({"ok": true}));
        for bad in ["[1, 2]", "{not json", "\"text\""] {
            let (code, text) = h.call("POST", "/api/forget", Some(bad), true, None, "application/json");
            assert_eq!((code, text.as_str()), (400, r#"{"error":"bad request","ok":false}"#), "{bad}");
        }
        let (code, _) = h.raw(&format!("POST /api/forget HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nX-App-Token: {}\r\nContent-Type: application/json\r\nContent-Length: -5\r\n\r\n",
                                       h.server.port, h.server.token));
        assert_eq!(code, 400);
        assert_eq!(h.post("/api/url", json!({"url": "https://evil.example/"}))["error"], "refused");
        assert_eq!(h.post("/api/url", json!({"url": "https://github.com/x"})), json!({"ok": true}));
        let r = h.post("/api/dashboard", json!({"path": home.display().to_string()}));
        assert_eq!(r["ok"], false); // a plain refusal: 200, not a server error
        assert_eq!(r["error"], ear_app::plans::say(&settings::load().lang, "not_project", &[]));
        let r = h.post("/api/folder", json!({"path": home.join("gone").display().to_string()}));
        assert_eq!(r["ok"], false);
        assert_eq!(h.post("/api/install", json!({"item": "rm -rf"})), json!({"ok": false, "error": "unknown item"}));
        assert_eq!(h.post("/api/install", json!({"item": ["python"]}))["ok"], false);
        assert_eq!(h.post("/api/nothing", json!({})), json!({"ok": false, "error": "unknown action"}));
        assert_eq!(h.post("/api/pick", json!({})), json!({"ok": true, "path": ""}));
        assert_eq!(h.post("/api/lang", json!({"lang": "en"})), json!({"ok": true}));
        assert_eq!(h.get("/api/state")["lang"], "en");
        assert_eq!(h.post("/api/lang", json!({"lang": "fr"})), json!({"ok": true}));
        assert_eq!(h.get("/api/state")["lang"], "zh");
        let state = h.get("/api/state");
        for key in ["app", "version", "os", "lang", "parent", "projects", "window", "newer", "repo"] {
            assert!(state.get(key).is_some(), "{key}");
        }
        assert_eq!(state["window"], false);
        assert_eq!(state["repo"], ear_app::REPO);
        assert_eq!(state["newer"], json!({}));
        let r = h.post("/api/new", json!({"name": "a/b", "parent": home.display().to_string(), "lang": "en"}));
        assert_eq!(r["error"], ear_app::plans::say("zh", "bad_name", &[]));
        assert_eq!(h.post("/api/new", json!({"name": "  "}))["error"], ear_app::plans::say("zh", "no_name", &[]));
    });
    let _ = std::fs::remove_dir_all(home);
}

fn team(dest: &Path) -> Value {
    serde_json::from_str(&std::fs::read_to_string(dest.join("team.json")).unwrap()).unwrap()
}

#[test]
fn a_project_is_made_listed_updated_and_forgotten() {
    let home = scratch("proj");
    let work = home.join("work");
    with_app_home(&home.join("home"), || {
        let h = Http::start();
        assert_eq!(h.post("/api/lang", json!({"lang": "zh"})), json!({"ok": true}));
        let r = h.post("/api/new", json!({"name": "my study", "parent": format!(" \"{}\" ", work.display()), "lang": "en",
                                          "idea": "Polyak steps", "code_lang": "rust"}));
        assert_eq!(r["ok"], true, "{r}");
        let dest = PathBuf::from(r["path"].as_str().unwrap());
        assert_eq!(r["name"], "my study");
        assert_eq!(dest, PathBuf::from(util::pure_path(&work.join("my study").display().to_string())));
        assert!(projects::looks_like_project(&dest));
        assert_eq!(team(&dest)["language"], "en");
        assert_eq!(team(&dest)["code_language"], "rust");
        assert!(std::fs::read_to_string(dest.join("00_idea").join("idea.md")).unwrap().contains("Polyak steps"));
        let s = settings::load();
        assert_eq!(s.recent[0]["path"], dest.display().to_string());
        assert_eq!(s.parent, util::pure_path(&work.display().to_string()));
        // an unknown coding language is refused plainly, and nothing is made (as launcher.py does)
        let bad = h.post("/api/new", json!({"name": "second", "parent": work.display().to_string(), "code_lang": "cobol"}));
        assert_eq!(bad, json!({"ok": false, "error": ear_app::plans::say("zh", "bad_code_lang", &[])}));
        assert!(!work.join("second").exists());
        // without one, the project's experiment code is in Python
        let r = h.post("/api/new", json!({"name": "second", "parent": work.display().to_string()}));
        assert_eq!(r["ok"], true, "{r}");
        let second = PathBuf::from(r["path"].as_str().unwrap());
        assert_eq!(team(&second)["language"], "zh"); // the app's language when none is given
        assert_eq!(team(&second)["code_language"], "python");
        // the same name again: new_project.py refuses, with one plain line
        let again = h.post("/api/new", json!({"name": "second", "parent": work.display().to_string()}));
        assert_eq!(again["ok"], false);
        assert!(!again["error"].as_str().unwrap().contains("Traceback"), "{again}");
        // inside another project
        let inner = h.post("/api/new", json!({"name": "inner", "parent": dest.display().to_string()}));
        assert_eq!(inner["ok"], false, "{inner}");
        let state = h.get("/api/state");
        let listed = &state["projects"][0];
        assert_eq!(listed["path"], second.display().to_string());
        assert_eq!((listed["exists"].clone(), listed["project"].clone(), listed["dashboard"].clone()), (json!(true), json!(true), json!(false)));
        // the preview of an update from the same version says there is nothing to do
        let u = h.post("/api/update", json!({"path": dest.display().to_string(), "yes": false}));
        assert_eq!(u["ok"], true, "{u}");
        assert_eq!(u["up_to_date"], true, "{u}");
        assert!(!u["text"].as_str().unwrap().contains("--yes"));
        // add (as pasted from Explorer, with quotes) and forget
        let added = h.post("/api/add", json!({"path": format!("\"{}\"", dest.display())}));
        assert_eq!(added, json!({"ok": true, "path": dest.display().to_string()}));
        assert_eq!(settings::load().recent[0]["path"], dest.display().to_string());
        assert_eq!(h.post("/api/forget", json!({"path": dest.display().to_string()})), json!({"ok": true}));
        let paths: Vec<Value> = settings::load().recent.iter().map(|r| r["path"].clone()).collect();
        assert_eq!(paths, vec![json!(second.display().to_string())]);
        let gone = h.post("/api/add", json!({"path": work.join("nothing").display().to_string()}));
        assert_eq!(gone["error"], ear_app::plans::say("zh", "no_folder", &[]));
    });
    let _ = std::fs::remove_dir_all(home);
}

/// A stand-in project whose tools/dashboard.py serves on a port from 8790 to 8799 and says where, as the real
/// dashboard does (the real one would take port 8765).
fn fake_project(dir: &Path, script: &str) {
    std::fs::create_dir_all(dir.join("tools")).unwrap();
    std::fs::write(dir.join("CLAUDE.md"), "# test\n").unwrap();
    std::fs::write(dir.join("tools").join("dashboard.py"), script).unwrap();
}

const FAKE_DASHBOARD: &str = r#"
import http.server, socketserver, sys
for port in range(8790, 8800):
    try:
        srv = socketserver.TCPServer(("127.0.0.1", port), http.server.SimpleHTTPRequestHandler)
        break
    except OSError:
        continue
else:
    sys.exit("no free port")
print(f"Dashboard: http://127.0.0.1:{port}", flush=True)
srv.serve_forever()
"#;

#[test]
fn dashboards_start_once_report_failures_and_stop() {
    let home = scratch("dash");
    with_app_home(&home.join("home"), || {
        let h = Http::start();
        let good = home.join("good");
        fake_project(&good, FAKE_DASHBOARD);
        let r = h.post("/api/dashboard", json!({"path": good.display().to_string()}));
        assert_eq!(r["ok"], true, "{r}");
        let url = r["url"].as_str().unwrap().to_string();
        assert!(url.starts_with("http://127.0.0.1:879"), "{url}");
        assert_eq!(h.post("/api/dashboard", json!({"path": good.display().to_string()}))["url"], url.as_str()); // reused
        assert_eq!(h.get("/api/state")["projects"][0]["dashboard"], true);
        assert!(projects::dashboards_running());
        let bad = home.join("bad");
        fake_project(&bad, "import sys\nprint('port 8765 is busy')\nsys.exit(1)\n");
        let r = h.post("/api/dashboard", json!({"path": bad.display().to_string()}));
        assert_eq!(r["ok"], false);
        assert!(r["error"].as_str().unwrap().contains("port 8765 is busy"), "{r}");
        projects::stop_dashboard(&good.display().to_string());
        assert!(!projects::dashboards_running());
        assert_eq!(h.get("/api/state")["projects"][0]["dashboard"], false);
        // started again, then stopped the way the app stops them when its window closes
        assert_eq!(h.post("/api/dashboard", json!({"path": good.display().to_string()}))["ok"], true);
        assert!(projects::dashboards_running());
        projects::stop_dashboards();
        std::thread::sleep(Duration::from_millis(500));
        assert!(!projects::dashboards_running());
        projects::stop_dashboard(&good.display().to_string());
    });
    let _ = std::fs::remove_dir_all(home);
}

#[test]
fn settings_are_shared_with_launcher_py() {
    let home = scratch("set");
    with_app_home(&home, || {
        std::fs::write(home.join("app.json"), "[not json").unwrap();
        let s = settings::load();
        assert!(s.recent.is_empty());
        assert!(s.lang == "zh" || s.lang == "en");
        // what launcher.py writes, with an entry it would skip and a key it keeps
        std::fs::write(home.join("app.json"), r#"{"recent": [{"path": "C:\\a", "name": "a", "opened": "2026-01-01 10:00", "extra": 1}, {"name": "no path"}, 5], "lang": "en", "parent": "D:\\work"}"#).unwrap();
        let s = settings::load();
        assert_eq!(s.recent.len(), 1);
        assert_eq!(s.recent[0]["extra"], 1);
        assert_eq!((s.lang.as_str(), s.parent.as_str()), ("en", "D:\\work"));
        let a = home.join("a").display().to_string();
        let b = home.join("b").display().to_string();
        settings::remember(&a).unwrap();
        settings::remember(&b).unwrap();
        settings::remember(&a).unwrap();
        let paths: Vec<String> = settings::load().recent.iter().map(|r| r["path"].as_str().unwrap().to_string()).collect();
        assert_eq!(paths, vec![a.clone(), b.clone(), "C:\\a".to_string()]);
        let first = &settings::load().recent[0];
        assert_eq!(first["name"], "a");
        assert_eq!(first["opened"].as_str().unwrap().len(), 16);
        settings::forget(&a).unwrap();
        assert_eq!(settings::load().recent[0]["path"], b.as_str());
        // the file is JSON that Python reads back the same
        let text = std::fs::read_to_string(home.join("app.json")).unwrap();
        assert!(text.starts_with("{\n \""), "{text}");
        let v: Value = serde_json::from_str(&text).unwrap();
        assert_eq!(v["parent"], "D:\\work");
        for _ in 0..40 {
            settings::remember(&home.join(util::random_hex(3)).display().to_string()).unwrap();
        }
        assert_eq!(settings::load().recent.len(), 30);
    });
    let _ = std::fs::remove_dir_all(home);
}

#[test]
fn the_idea_goes_under_the_first_question() {
    let d = scratch("idea");
    let f = d.join("00_idea").join("idea.md");
    std::fs::create_dir_all(f.parent().unwrap()).unwrap();
    std::fs::write(&f, "# 我的研究想法\r\n\r\n## 1. 一句话描述想法\r\n\r\n\r\n## 2. 想解决什么问题？\r\n").unwrap();
    projects::write_idea(&d, "  用 Polyak 步长  ").unwrap();
    let text = std::fs::read_to_string(&f).unwrap();
    assert!(text.contains("## 1. 一句话描述想法\n\n用 Polyak 步长\n"), "{text}");
    assert!(text.contains("## 2. 想解决什么问题？"));
    std::fs::write(&f, "# Idea\n").unwrap();
    projects::write_idea(&d, "").unwrap();
    assert_eq!(std::fs::read_to_string(&f).unwrap(), "# Idea\n");
    projects::write_idea(&d, "my idea").unwrap();
    assert_eq!(std::fs::read_to_string(&f).unwrap(), "# Idea\n\nmy idea\n");
    std::fs::write(&f, "## 1、想法\n").unwrap();
    projects::write_idea(&d, "x").unwrap();
    assert_eq!(std::fs::read_to_string(&f).unwrap(), "## 1、想法\n\nx\n");
    let _ = std::fs::remove_dir_all(d);
}

#[test]
fn the_selftest_passes_from_the_repository() {
    ear_app::checks::set_template(repo());
    let (out, ok) = server::selftest(true);
    assert!(ok, "{out}");
    assert_eq!(out["token_enforced"], true);
    assert_eq!(PathBuf::from(out["template"].as_str().unwrap()), repo());
    for key in ["version", "template", "new_project", "claude_md", "page", "server", "token_enforced", "webview"] {
        assert!(out.get(key).is_some(), "{key}");
    }
}

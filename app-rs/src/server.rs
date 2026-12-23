//! The page and its API, served on 127.0.0.1 only, on a random port. Every request but the page itself must
//! carry a random token that only the app's own window knows (X-App-Token), the Host must be the app's own
//! address (no DNS rebinding), the request line must name a plain "/..." target, and a POST must be JSON:
//! another web page cannot make the app run anything. The same rules and answers as launcher.py's Handler.

use std::io::{BufRead, BufReader, Read, Write};
use std::net::{Shutdown, TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;
use std::time::Duration;

use serde_json::{json, Value};

use crate::checks::{self, app_version, find_python, newer_app};
use crate::plans::{env_pairs, install_plan, open_terminal, say, INSTALL_ITEMS};
use crate::projects::{self, looks_like_project, Fail};
use crate::settings;
use crate::sys;
use crate::util::{clean_path, constant_time_eq, expanduser, head_chars, pure_path, py_str, random_token, safe_url, truthy, OS};

/// The one page, built into the program.
pub const PAGE: &str = include_str!("../../app/launcher.html");

const CSP: &str = "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' data:";

/// What the app's window can do for the server. The browser version has no window.
pub trait Ui: Send + Sync {
    /// Whether the page is shown in the app's own window (the page then offers "Choose…").
    fn window(&self) -> bool;
    /// A folder chosen in the system's folder dialog, or "".
    fn pick_folder(&self) -> String;
    /// Show a project's dashboard (a second window of the app, or the browser).
    fn show_url(&self, url: &str, title: &str);
    /// Open a web page in the browser.
    fn open_page(&self, url: &str);
}

/// No window: pages open in the browser, or (with --no-open, for development and tests) are printed.
pub struct BrowserUi {
    pub no_open: bool,
}

impl Ui for BrowserUi {
    fn window(&self) -> bool {
        false
    }
    fn pick_folder(&self) -> String {
        String::new()
    }
    fn show_url(&self, url: &str, _title: &str) {
        self.open_page(url)
    }
    fn open_page(&self, url: &str) {
        if self.no_open {
            println!("open: {url}");
            let _ = std::io::stdout().flush();
        } else {
            let _ = sys::shell_open(url);
        }
    }
}

pub struct Server {
    pub port: u16,
    pub token: String,
    /// Seconds of the app's own run time without a sign of the page (sleep does not count).
    pub idle: AtomicU64,
    pub ui: Arc<dyn Ui>,
}

/// Start serving on 127.0.0.1 (port 0: a free one). Returns the server and the page's address with the token.
pub fn start(port: u16, ui: Arc<dyn Ui>) -> std::io::Result<(Arc<Server>, String)> {
    let listener = TcpListener::bind(("127.0.0.1", port))?;
    let port = listener.local_addr()?.port();
    let server = Arc::new(Server { port, token: random_token(), idle: AtomicU64::new(0), ui });
    let url = format!("http://127.0.0.1:{port}/#t={}", server.token);
    let s = server.clone();
    std::thread::spawn(move || {
        for conn in listener.incoming() {
            let Ok(stream) = conn else { continue };
            let s = s.clone();
            std::thread::spawn(move || handle(&s, stream));
        }
    });
    Ok((server, url))
}

// ---------------------------------------------------------------- HTTP

struct Request {
    method: String,
    target: String,
    headers: Vec<(String, String)>,
}

impl Request {
    /// The first header of that name (names are not case-sensitive), as Python's `headers.get`.
    fn header(&self, name: &str) -> &str {
        self.headers.iter().find(|(k, _)| k.eq_ignore_ascii_case(name)).map(|(_, v)| v.as_str()).unwrap_or("")
    }
}

fn reason(code: u16) -> &'static str {
    match code {
        200 => "OK",
        400 => "Bad Request",
        403 => "Forbidden",
        404 => "Not Found",
        414 => "Request-URI Too Long",
        431 => "Request Header Fields Too Large",
        500 => "Internal Server Error",
        501 => "Not Implemented",
        _ => "",
    }
}

fn send(stream: &mut TcpStream, code: u16, body: &[u8], ctype: &str) {
    let head = format!(
        "HTTP/1.0 {code} {}\r\nContent-Type: {ctype}\r\nContent-Length: {}\r\nCache-Control: no-store\r\n\
         X-Content-Type-Options: nosniff\r\nX-Frame-Options: DENY\r\nReferrer-Policy: no-referrer\r\n\
         Content-Security-Policy: {CSP}\r\nConnection: close\r\n\r\n",
        reason(code),
        body.len()
    );
    let _ = stream.write_all(head.as_bytes());
    let _ = stream.write_all(body);
    let _ = stream.flush();
}

fn send_json(stream: &mut TcpStream, data: &Value, code: u16) {
    send(stream, code, data.to_string().as_bytes(), "application/json; charset=utf-8");
}

/// One line, at most `limit` bytes; Err(true) when longer, Err(false) when the connection ended or broke.
fn read_line(r: &mut impl BufRead, limit: usize) -> Result<Vec<u8>, bool> {
    let mut line = Vec::new();
    match r.take(limit as u64 + 1).read_until(b'\n', &mut line) {
        Ok(0) => Err(false),
        Ok(_) if line.len() > limit => Err(true),
        Ok(_) => {
            while line.last().is_some_and(|c| *c == b'\n' || *c == b'\r') {
                line.pop();
            }
            Ok(line)
        }
        Err(_) => Err(false),
    }
}

fn handle(server: &Server, mut stream: TcpStream) {
    let _ = stream.set_read_timeout(Some(Duration::from_secs(60)));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(60)));
    let Ok(read_half) = stream.try_clone() else { return };
    let mut reader = BufReader::new(read_half);
    let line = match read_line(&mut reader, 65536) {
        Ok(l) => l,
        Err(true) => return send(&mut stream, 414, b"request line too long", "text/plain"),
        Err(false) => return,
    };
    let line: String = line.iter().map(|&b| b as char).collect(); // iso-8859-1, as http.server reads it
    let words: Vec<&str> = line.split_ascii_whitespace().collect();
    if words.len() != 3 || !words[2].starts_with("HTTP/") {
        return send(&mut stream, 400, b"bad request", "text/plain");
    }
    let mut headers = Vec::new();
    loop {
        match read_line(&mut reader, 65536) {
            Ok(h) if h.is_empty() => break,
            Ok(h) => {
                if headers.len() >= 100 {
                    return send(&mut stream, 431, b"too many headers", "text/plain");
                }
                let h: String = h.iter().map(|&b| b as char).collect();
                if let Some((k, v)) = h.split_once(':') {
                    headers.push((k.trim().to_string(), v.trim().to_string()));
                }
            }
            Err(true) => return send(&mut stream, 431, b"header line too long", "text/plain"),
            Err(false) => return,
        }
    }
    let req = Request { method: words[0].to_string(), target: words[1].to_string(), headers };
    match req.method.as_str() {
        "GET" => get(server, &req, &mut stream),
        "POST" => post(server, &req, &mut reader, &mut stream),
        _ => send(&mut stream, 501, b"unsupported method", "text/plain"),
    }
    // the answer first, then the end of the connection; whatever the client still sends is read and dropped
    let _ = stream.shutdown(Shutdown::Write);
    let _ = stream.set_read_timeout(Some(Duration::from_millis(200)));
    let mut sink = [0u8; 4096];
    let mut left = 256 * 1024;
    while left > 0 {
        match reader.read(&mut sink) {
            Ok(0) | Err(_) => break,
            Ok(n) => left -= n.min(left),
        }
    }
}

/// The path asked for, or "" when the request is not for the app's own page: the right Host, a plain "/..."
/// target (not "http://host/..."), and the secret token for anything but "/".
fn route(server: &Server, req: &Request) -> String {
    let host = req.header("Host");
    if host != format!("127.0.0.1:{}", server.port) && host != format!("localhost:{}", server.port) {
        return String::new();
    }
    if !req.target.starts_with('/') || req.target.starts_with("//") {
        return String::new();
    }
    let end = req.target.find(['?', '#']).unwrap_or(req.target.len());
    let path = &req.target[..end];
    if path == "/" {
        return path.to_string();
    }
    if constant_time_eq(req.header("X-App-Token").as_bytes(), server.token.as_bytes()) {
        path.to_string()
    } else {
        String::new()
    }
}

fn get(server: &Server, req: &Request, stream: &mut TcpStream) {
    let path = route(server, req);
    match path.as_str() {
        "" => send(stream, 403, b"forbidden", "text/plain"),
        "/" => send(stream, 200, PAGE.as_bytes(), "text/html; charset=utf-8"),
        "/api/state" => {
            server.idle.store(0, Ordering::SeqCst);
            send_json(stream, &state(server), 200)
        }
        "/api/env" => send_json(stream, &checks::check_env(), 200),
        "/api/ping" => {
            server.idle.store(0, Ordering::SeqCst);
            send_json(stream, &json!({"ok": true}), 200)
        }
        _ => send(stream, 404, b"not found", "text/plain"),
    }
}

fn post(server: &Server, req: &Request, reader: &mut impl Read, stream: &mut TcpStream) {
    let path = route(server, req);
    let ctype = req.header("Content-Type").split(';').next().unwrap_or("").trim().to_string();
    if path.is_empty() || path == "/" || ctype != "application/json" {
        return send(stream, 403, b"forbidden", "text/plain");
    }
    let bad = |stream: &mut TcpStream| send_json(stream, &json!({"ok": false, "error": "bad request"}), 400);
    let length = req.header("Content-Length");
    let n: i64 = if length.is_empty() {
        0
    } else {
        match length.trim().parse() {
            Ok(n) if n >= 0 => n,
            _ => return bad(stream),
        }
    };
    let mut raw = Vec::new();
    if n > 0 && reader.take(n.min(200_000) as u64).read_to_end(&mut raw).is_err() {
        return bad(stream);
    }
    let body: Value = if raw.is_empty() {
        json!({})
    } else {
        match std::str::from_utf8(&raw).ok().and_then(|t| serde_json::from_str(t).ok()) {
            Some(v @ Value::Object(_)) => v,
            _ => return bad(stream),
        }
    };
    let lang = settings::load().lang;
    let result = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| action(server, &path, &body, &lang)));
    match result {
        Ok(Ok(v)) => send_json(stream, &v, 200),
        // a plain refusal (not a project, folder gone): an answer, not a failure
        Ok(Err(Fail::Refusal(e))) => send_json(stream, &json!({"ok": false, "error": head_chars(&e, 300)}), 200),
        // one plain line for the page, never a trace
        Ok(Err(Fail::Error(e))) => send_json(stream, &json!({"ok": false, "error": head_chars(&e, 300)}), 500),
        Err(_) => send_json(stream, &json!({"ok": false, "error": "internal error"}), 500),
    }
}

// ---------------------------------------------------------------- what the page asks for

pub fn state(server: &Server) -> Value {
    let s = settings::load();
    let projects: Vec<Value> = s
        .recent
        .iter()
        .map(|r| {
            let path = r.get("path").and_then(Value::as_str).unwrap_or("").to_string();
            let p = Path::new(&path);
            let mut entry = r.clone();
            entry.insert("exists".into(), json!(p.is_dir()));
            entry.insert("project".into(), json!(looks_like_project(p)));
            entry.insert("dashboard".into(), json!(projects::dashboard_running(&path)));
            Value::Object(entry)
        })
        .collect();
    let parent = if s.parent.is_empty() { settings::default_parent(&s.lang).display().to_string() } else { s.parent.clone() };
    json!({"app": crate::APP_NAME, "version": app_version(), "os": OS.name(), "lang": s.lang, "parent": parent,
           "projects": projects, "window": server.ui.window(), "newer": newer_app(), "repo": crate::REPO})
}

/// The folder a request names, as pathlib would write it after expanding "~".
fn folder_of(body: &Value) -> String {
    pure_path(&expanduser(&clean_path(&py_str(body.get("path"), ""))))
}

fn project(body: &Value, lang: &str) -> Result<String, Fail> {
    let p = folder_of(body);
    if !Path::new(&p).is_dir() {
        return Err(Fail::Refusal(say(lang, "no_folder", &[])));
    }
    if !looks_like_project(Path::new(&p)) {
        return Err(Fail::Refusal(say(lang, "not_project", &[])));
    }
    Ok(p)
}

pub fn action(server: &Server, path: &str, body: &Value, lang: &str) -> Result<Value, Fail> {
    match path {
        "/api/lang" => {
            settings::set_lang(if body.get("lang").and_then(Value::as_str) == Some("en") { "en" } else { "zh" })?;
            Ok(json!({"ok": true}))
        }
        "/api/install" => {
            let item = body.get("item").and_then(Value::as_str).unwrap_or("");
            if !INSTALL_ITEMS.contains(&item) {
                return Ok(json!({"ok": false, "error": "unknown item"}));
            }
            let env = sys::fresh_env();
            let python = if item.starts_with("python_") { find_python(&env) } else { json!({}) };
            let has = |name: &str| sys::which(name, &env.path);
            let plan = install_plan(item, lang, OS, &has, &python);
            if let Some(script) = plan.get("terminal").and_then(Value::as_str).filter(|s| !s.is_empty()) {
                return Ok(match open_terminal(script, &env, None, &env_pairs(plan.get("env"))) {
                    Ok(()) => json!({"ok": true, "how": "terminal"}),
                    Err(e) => json!({"ok": false, "error": say(lang, "no_terminal", &[("detail", &head_chars(&e, 200))])}),
                });
            }
            if let Some(url) = plan.get("url").and_then(Value::as_str).filter(|s| !s.is_empty()) {
                server.ui.open_page(url);
                return Ok(json!({"ok": true, "how": "url", "url": url}));
            }
            Ok(json!({"ok": false, "error": "nothing to do"}))
        }
        "/api/new" => projects::create_project(
            &py_str(body.get("name"), ""),
            &py_str(body.get("parent"), ""),
            lang,
            &head_chars(&py_str(body.get("idea"), ""), 20000),
            &py_str(body.get("lang"), ""),
            body.get("code_lang").and_then(Value::as_str).unwrap_or(""),
        ),
        "/api/add" => {
            let p = project(body, lang)?;
            settings::remember(&p)?;
            Ok(json!({"ok": true, "path": p}))
        }
        "/api/forget" => {
            settings::forget(&py_str(body.get("path"), ""))?;
            Ok(json!({"ok": true}))
        }
        "/api/pick" => Ok(json!({"ok": true, "path": server.ui.pick_folder()})),
        "/api/dashboard" => {
            let p = project(body, lang)?;
            let r = projects::start_dashboard(&p, lang);
            if r["ok"] == true {
                settings::remember(&p)?;
                let name = crate::util::path_name(&p);
                server.ui.show_url(r["url"].as_str().unwrap_or(""), &name);
            }
            Ok(r)
        }
        "/api/claude" => {
            let p = project(body, lang)?;
            settings::remember(&p)?;
            Ok(projects::open_claude(Path::new(&p), lang, truthy(body.get("kickoff"))))
        }
        "/api/folder" => {
            let p = folder_of(body);
            if !Path::new(&p).is_dir() {
                return Err(Fail::Refusal(say(lang, "no_folder", &[])));
            }
            sys::shell_open(&p)?;
            Ok(json!({"ok": true}))
        }
        "/api/update" => {
            let p = project(body, lang)?;
            Ok(projects::update_project(&PathBuf::from(p), lang, truthy(body.get("yes"))))
        }
        "/api/url" => match safe_url(&py_str(body.get("url"), "")) {
            Some(url) => {
                server.ui.open_page(&url);
                Ok(json!({"ok": true}))
            }
            None => Ok(json!({"ok": false, "error": "refused"})),
        },
        _ => Ok(json!({"ok": false, "error": "unknown action"})),
    }
}

// ---------------------------------------------------------------- the self-test

/// What a raw request to the server answers (the status line and headers' first bytes), for the self-test and tests.
pub fn raw_request(port: u16, text: &str) -> String {
    let Ok(mut sock) = TcpStream::connect(("127.0.0.1", port)) else { return String::new() };
    let _ = sock.set_read_timeout(Some(Duration::from_secs(10)));
    let _ = sock.write_all(text.as_bytes());
    let mut out = Vec::new();
    let _ = sock.read_to_end(&mut out);
    String::from_utf8_lossy(&out).to_string()
}

/// Check that the bundle is complete and the server answers. The keys launcher.py's --selftest writes.
pub fn selftest(webview: bool) -> (Value, bool) {
    let tpl = checks::template_root();
    let mut out = serde_json::Map::new();
    out.insert("version".into(), json!(app_version()));
    out.insert("template".into(), json!(tpl.display().to_string()));
    out.insert("new_project".into(), json!(tpl.join("tools").join("new_project.py").is_file()));
    out.insert("claude_md".into(), json!(tpl.join("CLAUDE.md").is_file()));
    out.insert("page".into(), json!(PAGE.contains("<html") && PAGE.contains("/api/state")));
    match start(0, Arc::new(BrowserUi { no_open: true })) {
        Ok((server, _)) => {
            let port = server.port;
            let with_token = raw_request(port, &format!(
                "GET /api/ping HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nX-App-Token: {}\r\nConnection: close\r\n\r\n", server.token));
            let ok = with_token.split("\r\n\r\n").nth(1)
                .and_then(|b| serde_json::from_str::<Value>(b).ok())
                .is_some_and(|v| v["ok"] == true);
            out.insert("server".into(), json!(ok && with_token.starts_with("HTTP/1.0 200 ")));
            let without = raw_request(port, &format!("GET /api/ping HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n"));
            // a request line naming a full address ("GET http://...") must not get past the token either
            let absolute = raw_request(port, &format!(
                "GET http://127.0.0.1:{port}/api/ping HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n"));
            out.insert("token_enforced".into(), json!(head_chars(&without, 64).contains(" 403 ") && head_chars(&absolute, 64).contains(" 403 ")));
        }
        Err(_) => {
            out.insert("server".into(), json!(false));
            out.insert("token_enforced".into(), json!(false));
        }
    }
    out.insert("webview".into(), json!(webview));
    let ok = ["new_project", "claude_md", "page", "server", "token_enforced"].iter().all(|k| out[*k] == true);
    (Value::Object(out), ok)
}

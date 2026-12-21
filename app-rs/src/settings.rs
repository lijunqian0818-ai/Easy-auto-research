//! The app's own settings: its short list of projects, its language and the last parent folder, in
//! `<app home>/app.json`, the same file (and format) launcher.py reads and writes, so both apps share it.

use std::path::PathBuf;
use std::sync::Mutex;

use serde_json::{json, Map, Value};

use crate::sys;
use crate::util::{home_dir, normcase, path_name};

/// Held around every read-change-write of app.json (launcher.py `_LOCK`).
pub static LOCK: Mutex<()> = Mutex::new(());

pub fn lock() -> std::sync::MutexGuard<'static, ()> {
    LOCK.lock().unwrap_or_else(|e| e.into_inner())
}

/// EAR_APP_HOME, else %APPDATA%\EasyAutoResearch, ~/Library/Application Support/EasyAutoResearch,
/// or ~/.config/easy-auto-research. (Never ~/.easy-auto-research: that holds notification keys.)
pub fn app_home() -> PathBuf {
    if let Some(h) = std::env::var_os("EAR_APP_HOME").filter(|h| !h.is_empty()) {
        return PathBuf::from(h);
    }
    if cfg!(windows) {
        let appdata = std::env::var_os("APPDATA")
            .filter(|a| !a.is_empty())
            .map(PathBuf::from)
            .unwrap_or_else(|| home_dir().join("AppData").join("Roaming"));
        return appdata.join("EasyAutoResearch");
    }
    if cfg!(target_os = "macos") {
        return home_dir().join("Library").join("Application Support").join("EasyAutoResearch");
    }
    std::env::var_os("XDG_CONFIG_HOME")
        .filter(|x| !x.is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| home_dir().join(".config"))
        .join("easy-auto-research")
}

/// Chinese when the computer's language is Chinese, else English.
pub fn default_lang() -> String {
    #[cfg(windows)]
    {
        if sys::windows_ui_is_chinese() { "zh" } else { "en" }.to_string()
    }
    #[cfg(not(windows))]
    {
        for var in ["LC_ALL", "LC_MESSAGES", "LANG"] {
            if let Ok(v) = std::env::var(var) {
                if !v.is_empty() {
                    return if v.to_lowercase().starts_with("zh") { "zh" } else { "en" }.to_string();
                }
            }
        }
        if cfg!(target_os = "macos") {
            let env = sys::Env { path: std::env::var("PATH").unwrap_or_default() };
            if let Some(out) = sys::run(&["defaults", "read", "-g", "AppleLanguages"], &env, 5.0, None) {
                return if first_apple_language(&out.stdout) == "zh" { "zh" } else { "en" }.to_string();
            }
        }
        "en".to_string()
    }
}

/// The first language code in `defaults read -g AppleLanguages` output (launcher.py's `"?([A-Za-z]{2,3})[-_"\s,]`).
pub fn first_apple_language(text: &str) -> String {
    let b = text.as_bytes();
    let delim = |c: u8| matches!(c, b'-' | b'_' | b'"' | b',' | b' ' | b'\t' | b'\n' | b'\r' | 0x0b | 0x0c);
    for start in 0..b.len() {
        let letters = b[start..].iter().take(3).take_while(|c| c.is_ascii_alphabetic()).count();
        for n in [3, 2] {
            if n <= letters && start + n < b.len() && delim(b[start + n]) {
                return text[start..start + n].to_lowercase();
            }
        }
    }
    String::new()
}

/// `json.dumps(value, ensure_ascii=False, indent=1)`, as launcher.py writes app.json.
pub fn dumps_indent1(v: &Value) -> String {
    fn go(v: &Value, depth: usize, out: &mut String) {
        let pad = |d: usize| " ".repeat(d);
        match v {
            Value::Array(a) if !a.is_empty() => {
                out.push_str("[\n");
                for (i, x) in a.iter().enumerate() {
                    out.push_str(&pad(depth + 1));
                    go(x, depth + 1, out);
                    out.push_str(if i + 1 < a.len() { ",\n" } else { "\n" });
                }
                out.push_str(&pad(depth));
                out.push(']');
            }
            Value::Object(o) if !o.is_empty() => {
                out.push_str("{\n");
                for (i, (k, x)) in o.iter().enumerate() {
                    out.push_str(&pad(depth + 1));
                    out.push_str(&Value::String(k.clone()).to_string());
                    out.push_str(": ");
                    go(x, depth + 1, out);
                    out.push_str(if i + 1 < o.len() { ",\n" } else { "\n" });
                }
                out.push_str(&pad(depth));
                out.push('}');
            }
            other => out.push_str(&other.to_string()),
        }
    }
    let mut out = String::new();
    go(v, 0, &mut out);
    out
}

#[derive(Clone, Debug)]
pub struct Settings {
    pub recent: Vec<Map<String, Value>>,
    pub lang: String,
    pub parent: String,
}

pub fn load() -> Settings {
    let data: Map<String, Value> = std::fs::read(app_home().join("app.json"))
        .ok()
        .and_then(|b| serde_json::from_slice::<Value>(&b).ok())
        .and_then(|v| match v {
            Value::Object(m) => Some(m),
            _ => None,
        })
        .unwrap_or_default();
    let recent = match data.get("recent") {
        Some(Value::Array(items)) => items
            .iter()
            .filter_map(|r| r.as_object().filter(|o| o.get("path").is_some_and(Value::is_string)).cloned())
            .take(30)
            .collect(),
        _ => Vec::new(),
    };
    let lang = match data.get("lang").and_then(Value::as_str) {
        Some(l @ ("zh" | "en")) => l.to_string(),
        _ => default_lang(),
    };
    let parent = data.get("parent").and_then(Value::as_str).unwrap_or("").to_string();
    Settings { recent, lang, parent }
}

pub fn save(s: &Settings) -> std::io::Result<()> {
    let home = app_home();
    std::fs::create_dir_all(&home)?;
    let data = json!({"recent": s.recent, "lang": s.lang, "parent": s.parent});
    let buf = dumps_indent1(&data);
    let tmp = home.join(format!(".app.json.{}.tmp", std::process::id()));
    std::fs::write(&tmp, &buf)?;
    std::fs::rename(&tmp, home.join("app.json"))
}

fn path_of(r: &Map<String, Value>) -> &str {
    r.get("path").and_then(Value::as_str).unwrap_or("")
}

/// Put a project at the top of the list. `path` is written as pathlib writes it.
pub fn remember(path: &str) -> std::io::Result<()> {
    let _g = lock();
    let mut s = load();
    let key = normcase(path);
    let mut entry = Map::new();
    entry.insert("path".into(), path.into());
    entry.insert("name".into(), path_name(path).into());
    entry.insert("opened".into(), sys::local_time().into());
    let mut recent = vec![entry];
    recent.extend(s.recent.into_iter().filter(|r| normcase(path_of(r)) != key));
    recent.truncate(30);
    s.recent = recent;
    save(&s)
}

pub fn forget(path: &str) -> std::io::Result<()> {
    let _g = lock();
    let mut s = load();
    let key = normcase(path);
    s.recent.retain(|r| normcase(path_of(r)) != key);
    save(&s)
}

pub fn set_lang(lang: &str) -> std::io::Result<()> {
    let _g = lock();
    let mut s = load();
    s.lang = lang.to_string();
    save(&s)
}

pub fn set_parent(parent: &str) -> std::io::Result<()> {
    let _g = lock();
    let mut s = load();
    s.parent = parent.to_string();
    save(&s)
}

/// Documents/研究项目 (or Documents/Research), or the home folder when there is no Documents folder.
pub fn default_parent(lang: &str) -> PathBuf {
    let docs = home_dir().join("Documents");
    let base = if docs.is_dir() { docs } else { home_dir() };
    base.join(if lang == "zh" { "研究项目" } else { "Research" })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn apple_language_lists() {
        assert_eq!(first_apple_language("(\n    \"zh-Hans-CN\",\n    \"en-CN\"\n)"), "zh");
        assert_eq!(first_apple_language("(\n    \"en-US\",\n    \"zh-Hans\"\n)"), "en");
        assert_eq!(first_apple_language("(\n    yue-Hant\n)"), "yue");
        assert_eq!(first_apple_language("abcd-"), "bcd");
    }

    #[test]
    fn settings_are_written_as_python_writes_them() {
        let v = json!({"recent": [{"path": "C:\\a", "name": "a"}], "lang": "zh", "parent": "研究", "e": []});
        assert_eq!(dumps_indent1(&v),
                   "{\n \"e\": [],\n \"lang\": \"zh\",\n \"parent\": \"研究\",\n \"recent\": [\n  {\n   \"name\": \"a\",\n   \"path\": \"C:\\\\a\"\n  }\n ]\n}");
    }
}

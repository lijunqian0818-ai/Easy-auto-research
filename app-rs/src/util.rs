//! Small pure helpers: values from the page, versions, quoting, paths and URLs.
//! Each mirrors a piece of app/launcher.py, named after it where there is one.

use serde_json::Value;

/// Which kind of computer: the install plans and terminals differ.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Os {
    Windows,
    Mac,
    Linux,
}

pub const OS: Os = if cfg!(windows) {
    Os::Windows
} else if cfg!(target_os = "macos") {
    Os::Mac
} else {
    Os::Linux
};

impl Os {
    pub fn name(self) -> &'static str {
        match self {
            Os::Windows => "windows",
            Os::Mac => "mac",
            Os::Linux => "linux",
        }
    }
}

// ---------------------------------------------------------------- values from the page

/// Python's `str(body.get(key, default))` for a JSON value.
pub fn py_str(v: Option<&Value>, default: &str) -> String {
    match v {
        None => default.to_string(),
        Some(Value::String(s)) => s.clone(),
        Some(Value::Null) => "None".to_string(),
        Some(Value::Bool(b)) => if *b { "True" } else { "False" }.to_string(),
        Some(other) => other.to_string(),
    }
}

/// Python's `bool(value)` for a JSON value.
pub fn truthy(v: Option<&Value>) -> bool {
    match v {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        Some(Value::Number(n)) => n.as_f64().map_or(true, |x| x != 0.0),
        Some(Value::String(s)) => !s.is_empty(),
        Some(Value::Array(a)) => !a.is_empty(),
        Some(Value::Object(o)) => !o.is_empty(),
    }
}

/// The first `n` characters (Python `s[:n]`).
pub fn head_chars(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

/// The last `n` characters (Python `s[-n:]`).
pub fn tail_chars(s: &str, n: usize) -> String {
    let count = s.chars().count();
    s.chars().skip(count.saturating_sub(n)).collect()
}

// ---------------------------------------------------------------- versions

fn digits(s: &str) -> usize {
    s.bytes().take_while(u8::is_ascii_digit).count()
}

/// `v?\d+(\.\d+){min,max}`: how many bytes of `s` it covers from the start, or None.
fn dotted(s: &str, min: usize, max: usize) -> Option<usize> {
    let mut i = if s.starts_with('v') { 1 } else { 0 };
    let n = digits(&s[i..]);
    if n == 0 {
        return None;
    }
    i += n;
    let mut groups = 0;
    while groups < max && s[i..].starts_with('.') {
        let n = digits(&s[i + 1..]);
        if n == 0 {
            break;
        }
        i += 1 + n;
        groups += 1;
    }
    (groups >= min).then_some(i)
}

/// A release version as launcher.py accepts it: `v?\d+(\.\d+){1,3}([-+][0-9A-Za-z.-]+)?`.
pub fn is_version(s: &str) -> bool {
    match dotted(s, 1, 3) {
        Some(n) if n == s.len() => true,
        Some(n) => {
            let rest = &s[n..];
            (rest.starts_with('-') || rest.starts_with('+'))
                && rest.len() > 1
                && rest[1..].bytes().all(|b| b.is_ascii_alphanumeric() || b == b'.' || b == b'-')
        }
        None => false,
    }
}

/// A release tag: `v?\d+(\.\d+){1,3}`.
pub fn is_tag(s: &str) -> bool {
    dotted(s, 1, 3) == Some(s.len())
}

/// launcher.py `_parts`: the numbers of a version, without its "-..." or "+..." suffix.
pub fn version_parts(v: &str) -> Vec<u64> {
    let core = v.split('-').next().unwrap_or("").split('+').next().unwrap_or("");
    core.split(|c: char| !c.is_ascii_digit())
        .filter(|p| !p.is_empty())
        .map(|p| p.parse().unwrap_or(u64::MAX))
        .collect()
}

/// The first `\d+(\.\d+)+` in a program's output ("git version 2.47.1" -> "2.47.1"), or "".
pub fn first_version(text: &str) -> String {
    let b = text.as_bytes();
    let mut i = 0;
    while i < b.len() {
        if b[i].is_ascii_digit() && (i == 0 || !b[i - 1].is_ascii_digit()) {
            if let Some(n) = dotted(&text[i..], 1, usize::MAX) {
                return text[i..i + n].to_string();
            }
        }
        i += 1;
    }
    String::new()
}

// ---------------------------------------------------------------- quoting

/// A PowerShell single-quoted string: nothing inside is expanded. PowerShell also ends such a string at the
/// typographic single quotes, so every kind is doubled.
pub fn ps_quote(s: &str) -> String {
    let mut out = String::from("'");
    for c in s.chars() {
        out.push(c);
        if matches!(c, '\'' | '\u{2018}' | '\u{2019}' | '\u{201a}' | '\u{201b}') {
            out.push(c);
        }
    }
    out.push('\'');
    out
}

pub fn applescript_quote(s: &str) -> String {
    format!("\"{}\"", s.replace('\\', "\\\\").replace('"', "\\\""))
}

/// Python's `shlex.quote`.
pub fn sh_quote(s: &str) -> String {
    if s.is_empty() {
        return "''".to_string();
    }
    if s.chars().all(|c| c.is_ascii_alphanumeric() || "_@%+=:,./-".contains(c)) {
        return s.to_string();
    }
    format!("'{}'", s.replace('\'', "'\"'\"'"))
}

// ---------------------------------------------------------------- names and paths

/// A path as typed or pasted: spaces around it and the quotes Explorer's "Copy as path" adds are dropped.
pub fn clean_path(text: &str) -> String {
    let s = text.trim();
    let b = s.as_bytes();
    if b.len() >= 2 && b[0] == b[b.len() - 1] && (b[0] == b'"' || b[0] == b'\'') {
        return s[1..s.len() - 1].trim().to_string();
    }
    s.to_string()
}

/// Whether a project name is not one plain folder name (no separators, drive, . or .., or characters
/// Windows forbids).
pub fn bad_name(name: &str) -> bool {
    name.is_empty()
        || name == "."
        || name == ".."
        || name.chars().any(|c| "\\/:*?\"<>|".contains(c) || (c as u32) < 0x20)
}

/// Python's `os.path.normcase`: on Windows, lower case with backslashes.
pub fn normcase(s: &str) -> String {
    if cfg!(windows) {
        s.replace('/', "\\").to_lowercase()
    } else {
        s.to_string()
    }
}

/// The text of a path as Python's pathlib writes it (`str(Path(s))`): one kind of separator, no empty or "."
/// parts, no separator at the end.
pub fn pure_path(s: &str) -> String {
    if cfg!(windows) {
        pure_windows_path(s)
    } else {
        pure_posix_path(s)
    }
}

pub fn pure_windows_path(s: &str) -> String {
    let s = s.replace('/', "\\");
    let (drive, rest) = if let Some(unc) = s.strip_prefix("\\\\") {
        // \\server\share is the drive
        let mut it = unc.splitn(3, '\\');
        let server = it.next().unwrap_or("");
        let share = it.next().unwrap_or("");
        if !server.is_empty() && !share.is_empty() {
            let drive = format!("\\\\{server}\\{share}");
            let rest = s[drive.len()..].to_string();
            (drive, if rest.is_empty() { "\\".to_string() } else { rest })
        } else {
            (String::new(), s.clone())
        }
    } else if s.len() >= 2 && s.as_bytes()[1] == b':' && s.as_bytes()[0].is_ascii_alphabetic() {
        (s[..2].to_string(), s[2..].to_string())
    } else {
        (String::new(), s.clone())
    };
    let root = if rest.starts_with('\\') { "\\" } else { "" };
    let parts: Vec<&str> = rest.split('\\').filter(|p| !p.is_empty() && *p != ".").collect();
    let out = format!("{drive}{root}{}", parts.join("\\"));
    if out.is_empty() {
        ".".to_string()
    } else {
        out
    }
}

pub fn pure_posix_path(s: &str) -> String {
    let root = if s.starts_with("//") && !s.starts_with("///") {
        "//"
    } else if s.starts_with('/') {
        "/"
    } else {
        ""
    };
    let parts: Vec<&str> = s.split('/').filter(|p| !p.is_empty() && *p != ".").collect();
    let out = format!("{root}{}", parts.join("/"));
    if out.is_empty() {
        ".".to_string()
    } else {
        out
    }
}

/// The last part of a path (pathlib's `.name`).
pub fn path_name(s: &str) -> String {
    let p = pure_path(s);
    let sep = if cfg!(windows) { '\\' } else { '/' };
    let last = p.rsplit(sep).next().unwrap_or("");
    if cfg!(windows) && last.len() == 2 && last.ends_with(':') {
        return String::new();
    }
    if last == "." {
        String::new()
    } else {
        last.to_string()
    }
}

pub fn home_dir() -> std::path::PathBuf {
    #[allow(deprecated)]
    std::env::home_dir().unwrap_or_else(|| std::path::PathBuf::from("."))
}

/// pathlib's `expanduser` for "~" and "~/..." (and, on Windows, "~user/..." next to the user's own folder).
pub fn expanduser(s: &str) -> String {
    if !s.starts_with('~') {
        return s.to_string();
    }
    let is_sep = |c: char| c == '/' || (cfg!(windows) && c == '\\');
    let end = s.find(is_sep).unwrap_or(s.len());
    let (first, rest) = s.split_at(end);
    let home = home_dir();
    if first == "~" {
        return format!("{}{rest}", home.display());
    }
    if cfg!(windows) {
        let user = &first[1..];
        let own = home.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_default();
        if user != own {
            if let Some(parent) = home.parent() {
                return format!("{}{rest}", parent.join(user).display());
            }
        }
        return format!("{}{rest}", home.display());
    }
    s.to_string()
}

pub fn constant_time_eq(a: &[u8], b: &[u8]) -> bool {
    if a.len() != b.len() {
        return false;
    }
    a.iter().zip(b).fold(0u8, |acc, (x, y)| acc | (x ^ y)) == 0
}

/// Python's `secrets.token_urlsafe(24)`: 24 random bytes, base64url without padding (32 characters).
pub fn random_token() -> String {
    const ALPHABET: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    let bytes = crate::sys::random_bytes::<24>();
    let mut out = String::with_capacity(32);
    for chunk in bytes.chunks(3) {
        let n = (chunk[0] as u32) << 16 | (chunk[1] as u32) << 8 | chunk[2] as u32;
        for shift in [18, 12, 6, 0] {
            out.push(ALPHABET[(n >> shift & 63) as usize] as char);
        }
    }
    out
}

pub fn random_hex(n: usize) -> String {
    let bytes = crate::sys::random_bytes::<32>();
    bytes.iter().take(n).map(|b| format!("{b:02x}")).collect()
}

// ---------------------------------------------------------------- web pages the app may open

/// Pages the app may open in the browser. Anything else asked for is refused.
pub const SAFE_HOSTS: [&str; 11] = [
    "github.com", "www.python.org", "python.org", "git-scm.com", "code.claude.com", "claude.ai",
    "www.anthropic.com", "learn.microsoft.com", "apps.microsoft.com", "developer.apple.com", "brew.sh",
];

/// An https page on one of SAFE_HOSTS, written plainly: no backslash, space, user name or port, which browsers
/// and Python can read differently. Returns the address rebuilt from its parts (as launcher.py opens it).
pub fn safe_url(url: &str) -> Option<String> {
    if url.is_empty() || url.chars().any(|c| c == '\\' || c.is_whitespace() || (c as u32) < 0x20) {
        return None;
    }
    let colon = url.find(':')?;
    let scheme = &url[..colon];
    if !scheme.starts_with(|c: char| c.is_ascii_alphabetic())
        || !scheme.chars().all(|c| c.is_ascii_alphanumeric() || "+-.".contains(c))
        || !scheme.eq_ignore_ascii_case("https")
    {
        return None;
    }
    let rest = url[colon + 1..].strip_prefix("//")?;
    let end = rest.find(['/', '?', '#']).unwrap_or(rest.len());
    let (netloc, tail) = rest.split_at(end);
    if netloc.contains('@') || netloc.contains('[') || netloc.contains(']') {
        return None;
    }
    let (host, port) = match netloc.split_once(':') {
        Some((h, p)) => (h, p),
        None => (netloc, ""),
    };
    if !port.is_empty() {
        return None; // a port (or something that is not one) is refused
    }
    let host = host.to_ascii_lowercase();
    if !SAFE_HOSTS.contains(&host.as_str()) {
        return None;
    }
    // rebuild as urlunsplit(("https", hostname, path, query, fragment)) does: empty "?" and "#" are dropped
    let (before_frag, fragment) = match tail.split_once('#') {
        Some((a, f)) => (a, f),
        None => (tail, ""),
    };
    let (path, query) = match before_frag.split_once('?') {
        Some((p, q)) => (p, q),
        None => (before_frag, ""),
    };
    let mut out = format!("https://{host}{path}");
    if !query.is_empty() {
        out += &format!("?{query}");
    }
    if !fragment.is_empty() {
        out += &format!("#{fragment}");
    }
    Some(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn powershell_quotes_double_every_kind_of_single_quote() {
        assert_eq!(ps_quote("it's $HOME"), "'it''s $HOME'");
        assert_eq!(ps_quote("李\u{2019}s"), "'李\u{2019}\u{2019}s'");
        assert_eq!(ps_quote("\u{2018}\u{201a}\u{201b}"), "'\u{2018}\u{2018}\u{201a}\u{201a}\u{201b}\u{201b}'");
    }

    #[test]
    fn applescript_and_shell_quoting() {
        assert_eq!(applescript_quote("a \"b\" \\c"), "\"a \\\"b\\\" \\\\c\"");
        assert_eq!(sh_quote("/Users/x/it's a project"), "'/Users/x/it'\"'\"'s a project'");
        assert_eq!(sh_quote("/Users/x/.local/bin/claude"), "/Users/x/.local/bin/claude");
        assert_eq!(sh_quote(""), "''");
        assert_eq!(sh_quote("/a b:/c"), "'/a b:/c'");
    }

    #[test]
    fn only_known_https_pages_may_be_opened() {
        assert_eq!(safe_url("https://github.com/x/y/releases/latest").as_deref(), Some("https://github.com/x/y/releases/latest"));
        assert!(safe_url("https://www.python.org/downloads/").is_some());
        assert_eq!(safe_url("HTTPS://GitHub.com/a?b=1#c").as_deref(), Some("https://github.com/a?b=1#c"));
        assert_eq!(safe_url("https://github.com/a?#").as_deref(), Some("https://github.com/a"));
        for bad in ["http://github.com/", "https://evil.example/", "file:///C:/x", "javascript:alert(1)",
                    "https://github.com.evil.example/", "", "https://evil.example\\@github.com/",
                    "https://user@github.com/", "https://github.com:8443/", "https://github.com/a b",
                    "https://github.com:x/", "https:github.com", "https://[::1]/", "https://github.com\u{3000}/",
                    "https://github.com/\u{1}"] {
            assert!(safe_url(bad).is_none(), "{bad}");
        }
    }

    #[test]
    fn names_and_pasted_paths() {
        for good in ["my study", "自适应步长", "v1.2-run", "李\u{2019}s idea"] {
            assert!(!bad_name(good), "{good}");
        }
        for bad in ["sub/inner", "x\\..\\escaped", "..", ".", "a:b", "C:\\x", "/abs", "a*b", "a\"b", "a|b", "", "a\tb"] {
            assert!(bad_name(bad), "{bad}");
        }
        assert_eq!(clean_path(" \"C:\\a b\\c\" "), "C:\\a b\\c");
        assert_eq!(clean_path("'x'"), "x");
        assert_eq!(clean_path("\"x"), "\"x");
        assert_eq!(clean_path("\""), "\"");
    }

    #[test]
    fn paths_are_written_as_pathlib_writes_them() {
        assert_eq!(pure_windows_path("C:/a//b/./c/"), "C:\\a\\b\\c");
        assert_eq!(pure_windows_path("C:\\"), "C:\\");
        assert_eq!(pure_windows_path("C:"), "C:");
        assert_eq!(pure_windows_path("\\\\srv\\share\\x\\"), "\\\\srv\\share\\x");
        assert_eq!(pure_windows_path(""), ".");
        assert_eq!(pure_windows_path("a\\..\\b"), "a\\..\\b");
        assert_eq!(pure_posix_path("/a//b/./c/"), "/a/b/c");
        assert_eq!(pure_posix_path("//x"), "//x");
        assert_eq!(pure_posix_path("///x"), "/x");
        assert_eq!(pure_posix_path(""), ".");
    }

    #[test]
    fn versions() {
        for good in ["v0.4.0", "0.4.0", "1.2", "v1.2.3.4", "v0.4.0-dev", "0.0.0-dev", "1.2+build.5"] {
            assert!(is_version(good), "{good}");
        }
        for bad in ["dev", "v1", "1.2.3.4.5", "v0.4.0-", "not a version", "v0.4.0 x", "1..2", "v0.4.0-a_b"] {
            assert!(!is_version(bad), "{bad}");
        }
        assert!(is_tag("v0.5.0") && !is_tag("v0.5.0-rc1"));
        assert_eq!(version_parts("v0.4.10-dev"), vec![0, 4, 10]);
        assert!(version_parts("v0.5.0") > version_parts("v0.4.9"));
        assert!(version_parts("v1.0") < version_parts("v1.0.1"));
        assert_eq!(first_version("git version 2.47.1.windows.2"), "2.47.1");
        assert_eq!(first_version("2.1.30 (Claude Code)"), "2.1.30");
        assert_eq!(first_version("version 7"), "");
    }

    #[test]
    fn values_from_the_page_read_as_python_reads_them() {
        let v = json!({"s": "x", "n": 0, "t": true, "z": null, "a": [1]});
        assert_eq!(py_str(v.get("s"), ""), "x");
        assert_eq!(py_str(v.get("missing"), "d"), "d");
        assert_eq!(py_str(v.get("z"), ""), "None");
        assert_eq!(py_str(v.get("t"), ""), "True");
        assert!(!truthy(v.get("n")) && truthy(v.get("t")) && !truthy(v.get("z")) && truthy(v.get("a")));
        assert_eq!(tail_chars("abcdef", 3), "def");
        assert_eq!(head_chars("李李李", 2), "李李");
    }

    #[test]
    fn tokens() {
        let t = random_token();
        assert_eq!(t.len(), 32);
        assert_ne!(t, random_token());
        assert!(constant_time_eq(b"abc", b"abc") && !constant_time_eq(b"abc", b"abd") && !constant_time_eq(b"a", b"ab"));
        assert_eq!(random_hex(6).len(), 12);
    }
}

//! What the operating system provides: random bytes, the local time, PATH as a new terminal gets it,
//! finding and running programs (with no console window on Windows), and opening pages and folders.

use std::collections::HashSet;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::mpsc;
use std::time::{Duration, Instant};

use crate::util::{home_dir, normcase};

#[cfg(windows)]
pub const CREATE_NO_WINDOW: u32 = 0x0800_0000; // a helper process shows no console
#[cfg(windows)]
pub const CREATE_NEW_CONSOLE: u32 = 0x0000_0010; // a terminal the user can watch

#[cfg(windows)]
#[allow(non_snake_case)]
mod win {
    #[repr(C)]
    #[derive(Default)]
    pub struct SystemTime {
        pub year: u16,
        pub month: u16,
        pub day_of_week: u16,
        pub day: u16,
        pub hour: u16,
        pub minute: u16,
        pub second: u16,
        pub milliseconds: u16,
    }
    pub type Hkey = isize;
    pub const HKEY_CURRENT_USER: Hkey = 0x8000_0001u32 as i32 as isize;
    pub const HKEY_LOCAL_MACHINE: Hkey = 0x8000_0002u32 as i32 as isize;
    pub const KEY_READ: u32 = 0x20019;
    pub const KEY_WOW64_64KEY: u32 = 0x0100;

    #[link(name = "kernel32")]
    extern "system" {
        pub fn GetLocalTime(t: *mut SystemTime);
        pub fn GetUserDefaultUILanguage() -> u16;
        pub fn ExpandEnvironmentStringsW(src: *const u16, dst: *mut u16, size: u32) -> u32;
    }
    #[link(name = "advapi32")]
    extern "system" {
        pub fn RegOpenKeyExW(key: Hkey, sub: *const u16, options: u32, sam: u32, out: *mut Hkey) -> i32;
        pub fn RegQueryValueExW(key: Hkey, name: *const u16, reserved: *mut u32, kind: *mut u32, data: *mut u8,
                                size: *mut u32) -> i32;
        pub fn RegCloseKey(key: Hkey) -> i32;
    }
    #[link(name = "bcrypt")]
    extern "system" {
        pub fn BCryptGenRandom(alg: isize, buf: *mut u8, len: u32, flags: u32) -> i32;
    }
    #[link(name = "shell32")]
    extern "system" {
        pub fn ShellExecuteW(hwnd: isize, op: *const u16, file: *const u16, params: *const u16, dir: *const u16,
                             show: i32) -> isize;
    }
}

#[cfg(windows)]
fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

// ---------------------------------------------------------------- random bytes and the time

pub fn random_bytes<const N: usize>() -> [u8; N] {
    let mut buf = [0u8; N];
    #[cfg(windows)]
    {
        const BCRYPT_USE_SYSTEM_PREFERRED_RNG: u32 = 2;
        let status = unsafe { win::BCryptGenRandom(0, buf.as_mut_ptr(), N as u32, BCRYPT_USE_SYSTEM_PREFERRED_RNG) };
        assert_eq!(status, 0, "no random numbers from the system");
    }
    #[cfg(not(windows))]
    {
        std::fs::File::open("/dev/urandom")
            .and_then(|mut f| f.read_exact(&mut buf))
            .expect("no random numbers from the system");
    }
    buf
}

/// The local time as `time.strftime("%Y-%m-%d %H:%M")` writes it.
pub fn local_time() -> String {
    #[cfg(windows)]
    {
        let mut t = win::SystemTime::default();
        unsafe { win::GetLocalTime(&mut t) };
        format!("{:04}-{:02}-{:02} {:02}:{:02}", t.year, t.month, t.day, t.hour, t.minute)
    }
    #[cfg(unix)]
    {
        unsafe {
            let now = libc::time(std::ptr::null_mut());
            let mut tm: libc::tm = std::mem::zeroed();
            libc::localtime_r(&now, &mut tm);
            format!("{:04}-{:02}-{:02} {:02}:{:02}", tm.tm_year + 1900, tm.tm_mon + 1, tm.tm_mday, tm.tm_hour, tm.tm_min)
        }
    }
}

/// Windows: the user's interface language is Chinese.
#[cfg(windows)]
pub fn windows_ui_is_chinese() -> bool {
    unsafe { win::GetUserDefaultUILanguage() & 0x3FF == 0x04 }
}

// ---------------------------------------------------------------- PATH as a new terminal gets it

#[cfg(windows)]
fn registry_string(hive: win::Hkey, key: &str, name: &str) -> Option<String> {
    unsafe {
        let mut h: win::Hkey = 0;
        if win::RegOpenKeyExW(hive, wide(key).as_ptr(), 0, win::KEY_READ | win::KEY_WOW64_64KEY, &mut h) != 0 {
            return None;
        }
        let name = wide(name);
        let mut size = 0u32;
        let mut kind = 0u32;
        let mut out = None;
        if win::RegQueryValueExW(h, name.as_ptr(), std::ptr::null_mut(), &mut kind, std::ptr::null_mut(), &mut size) == 0
            && size > 0
        {
            let mut buf = vec![0u16; (size as usize).div_ceil(2) + 1];
            let mut bytes = (buf.len() * 2) as u32;
            if win::RegQueryValueExW(h, name.as_ptr(), std::ptr::null_mut(), &mut kind, buf.as_mut_ptr() as *mut u8,
                                     &mut bytes) == 0
            {
                let n = buf.iter().position(|&c| c == 0).unwrap_or(buf.len());
                out = Some(String::from_utf16_lossy(&buf[..n]));
            }
        }
        win::RegCloseKey(h);
        out
    }
}

#[cfg(windows)]
fn expand_env(s: &str) -> String {
    unsafe {
        let src = wide(s);
        let need = win::ExpandEnvironmentStringsW(src.as_ptr(), std::ptr::null_mut(), 0);
        if need == 0 {
            return s.to_string();
        }
        let mut buf = vec![0u16; need as usize];
        let got = win::ExpandEnvironmentStringsW(src.as_ptr(), buf.as_mut_ptr(), need);
        if got == 0 || got > need {
            return s.to_string();
        }
        let n = buf.iter().position(|&c| c == 0).unwrap_or(buf.len());
        String::from_utf16_lossy(&buf[..n])
    }
}

/// Windows: PATH as a new terminal would get it (the machine's, then the user's), so a program installed a
/// minute ago is found without restarting the app.
#[cfg(windows)]
pub fn registry_path() -> String {
    let parts = [
        registry_string(win::HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment", "Path"),
        registry_string(win::HKEY_CURRENT_USER, "Environment", "Path"),
    ];
    parts.iter().flatten().map(|p| expand_env(p)).filter(|p| !p.is_empty()).collect::<Vec<_>>().join(";")
}

/// Windows: whether the Edge WebView2 runtime is there (the same registry keys launcher.py reads).
#[cfg(windows)]
pub fn webview2_installed() -> bool {
    let guid = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}";
    let keys = [
        (win::HKEY_LOCAL_MACHINE, format!(r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{guid}")),
        (win::HKEY_LOCAL_MACHINE, format!(r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{guid}")),
        (win::HKEY_CURRENT_USER, format!(r"Software\Microsoft\EdgeUpdate\Clients\{guid}")),
    ];
    keys.iter().any(|(hive, key)| {
        // KEY_WOW64_64KEY reads the 64-bit view; the WOW6432Node path names the 32-bit one explicitly
        matches!(registry_string(*hive, key, "pv"), Some(v) if !v.is_empty() && v != "0.0.0.0")
    })
}

/// macOS: an app started from the Dock gets a short PATH; ask the user's login shell for the real one.
pub fn login_shell_path() -> String {
    let shell = std::env::var("SHELL").ok().filter(|s| !s.is_empty()).unwrap_or_else(|| "/bin/zsh".into());
    let env = Env { path: std::env::var("PATH").unwrap_or_default() };
    // markers: whatever the user's profile prints before the command must not become part of PATH
    let r = run(&[&shell, "-lc", "printf \"__EAR__%s__EAR__\" \"$PATH\""], &env, 8.0, None);
    match r {
        Some(out) if out.code == Some(0) => {
            let s = &out.stdout;
            match s.find("__EAR__") {
                Some(a) => match s[a + 7..].find("__EAR__") {
                    Some(b) => s[a + 7..a + 7 + b].trim().to_string(),
                    None => String::new(),
                },
                None => String::new(),
            }
        }
        _ => String::new(),
    }
}

/// The environment for the commands the app runs: the app's own, with a fresh PATH (plus the places the
/// official installers use) and Python told to speak UTF-8.
#[derive(Clone, Debug)]
pub struct Env {
    pub path: String,
}

impl Env {
    pub fn apply(&self, cmd: &mut Command) {
        cmd.env("PATH", &self.path).env("PYTHONIOENCODING", "utf-8").env("PYTHONUTF8", "1");
    }
}

pub const PATH_SEP: char = if cfg!(windows) { ';' } else { ':' };

pub fn fresh_env() -> Env {
    let current = std::env::var("PATH").unwrap_or_default();
    #[cfg_attr(windows, allow(unused_mut))]
    let mut extra = vec![home_dir().join(".local").join("bin").display().to_string()];
    #[cfg(windows)]
    let path = {
        let p = registry_path();
        if p.is_empty() { current } else { p }
    };
    #[cfg(not(windows))]
    let path = {
        let mac = ["/opt/homebrew/bin", "/usr/local/bin", "/Library/Frameworks/Python.framework/Versions/Current/bin"];
        let login = if cfg!(target_os = "macos") { login_shell_path() } else { String::new() };
        let mut path = if login.is_empty() { current } else { login.clone() };
        if cfg!(target_os = "macos") && login.is_empty() {
            // the short GUI PATH starts with /usr/bin (Apple's old python3)
            path = mac.iter().map(|s| s.to_string()).chain(std::iter::once(path)).collect::<Vec<_>>().join(":");
        }
        extra.extend(mac.iter().map(|s| s.to_string()));
        path
    };
    let mut seen = HashSet::new();
    let mut parts = Vec::new();
    for p in path.split(PATH_SEP).map(str::to_string).chain(extra) {
        let key = normcase(p.trim_end_matches(['\\', '/']));
        if !p.is_empty() && seen.insert(key) {
            parts.push(p);
        }
    }
    Env { path: parts.join(&PATH_SEP.to_string()) }
}

// ---------------------------------------------------------------- finding and running programs

fn is_runnable(p: &Path) -> bool {
    // an App Execution Alias (WindowsApps\python.exe) is a reparse point that metadata() may not follow
    let meta = std::fs::metadata(p).or_else(|_| std::fs::symlink_metadata(p));
    match meta {
        Ok(m) if !m.is_dir() => {
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                m.permissions().mode() & 0o111 != 0
            }
            #[cfg(not(unix))]
            {
                true
            }
        }
        _ => false,
    }
}

/// Python's `shutil.which(name, path=path)` (without looking in the current folder first).
pub fn which(name: &str, path: &str) -> Option<String> {
    let mut candidates = vec![name.to_string()];
    if cfg!(windows) {
        let pathext = std::env::var("PATHEXT").unwrap_or_else(|_| ".COM;.EXE;.BAT;.CMD".into());
        let exts: Vec<&str> = pathext.split(';').filter(|e| !e.is_empty()).collect();
        let has_ext = exts.iter().any(|e| name.to_lowercase().ends_with(&e.to_lowercase()));
        candidates = exts.iter().map(|e| format!("{name}{e}")).collect();
        if has_ext {
            candidates.insert(0, name.to_string());
        }
    }
    if name.contains('/') || (cfg!(windows) && name.contains('\\')) {
        return candidates.into_iter().find(|c| is_runnable(Path::new(c)));
    }
    let mut seen = HashSet::new();
    for dir in path.split(PATH_SEP).filter(|d| !d.is_empty()) {
        if !seen.insert(normcase(dir)) {
            continue;
        }
        for c in &candidates {
            let full = Path::new(dir).join(c);
            if is_runnable(&full) {
                return Some(full.display().to_string());
            }
        }
    }
    None
}

#[derive(Debug)]
pub struct Output {
    pub code: Option<i32>,
    pub stdout: String,
    pub stderr: String,
}

fn text(bytes: Vec<u8>) -> String {
    // like Python's text mode: UTF-8 with replacement, universal newlines
    String::from_utf8_lossy(&bytes).replace("\r\n", "\n").replace('\r', "\n")
}

pub fn hide_window(cmd: &mut Command) -> &mut Command {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    cmd
}

/// Run a program and collect what it prints; None when it cannot start or runs past `timeout` seconds
/// (launcher.py `_run`).
pub fn run(argv: &[&str], env: &Env, timeout: f64, cwd: Option<&Path>) -> Option<Output> {
    let (exe, args) = argv.split_first()?;
    let mut cmd = Command::new(exe);
    cmd.args(args).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped());
    env.apply(&mut cmd);
    if let Some(dir) = cwd {
        cmd.current_dir(dir);
    }
    hide_window(&mut cmd);
    let mut child = cmd.spawn().ok()?;
    let deadline = Instant::now() + Duration::from_secs_f64(timeout);
    let (tx, rx) = mpsc::channel();
    for (which, pipe) in [(0, child.stdout.take().map(|p| Box::new(p) as Box<dyn Read + Send>)),
                          (1, child.stderr.take().map(|p| Box::new(p) as Box<dyn Read + Send>))] {
        let tx = tx.clone();
        std::thread::spawn(move || {
            let mut buf = Vec::new();
            if let Some(mut p) = pipe {
                let _ = p.read_to_end(&mut buf);
            }
            let _ = tx.send((which, buf));
        });
    }
    drop(tx);
    let code = loop {
        match child.try_wait() {
            Ok(Some(status)) => break status.code(),
            Ok(None) if Instant::now() < deadline => std::thread::sleep(Duration::from_millis(15)),
            _ => {
                let _ = child.kill();
                let _ = child.wait();
                return None;
            }
        }
    };
    let (mut stdout, mut stderr) = (Vec::new(), Vec::new());
    for _ in 0..2 {
        let left = deadline.saturating_duration_since(Instant::now());
        match rx.recv_timeout(left) {
            Ok((0, b)) => stdout = b,
            Ok((_, b)) => stderr = b,
            Err(_) => return None, // something it started still holds its output open
        }
    }
    Some(Output { code, stdout: text(stdout), stderr: text(stderr) })
}

/// Ask a process to end (SIGTERM; on Windows TerminateProcess, as Python's `terminate`).
pub fn terminate(child: &mut Child) {
    #[cfg(unix)]
    unsafe {
        libc::kill(child.id() as libc::pid_t, libc::SIGTERM);
    }
    #[cfg(not(unix))]
    {
        let _ = child.kill();
    }
}

pub fn alive(child: &mut Child) -> bool {
    matches!(child.try_wait(), Ok(None))
}

// ---------------------------------------------------------------- pages and folders

/// Open a web page in the default browser, or a folder in Explorer / Finder (`os.startfile`, `open`, `xdg-open`).
pub fn shell_open(target: &str) -> std::io::Result<()> {
    #[cfg(windows)]
    {
        let r = unsafe {
            win::ShellExecuteW(0, std::ptr::null(), wide(target).as_ptr(), std::ptr::null(), std::ptr::null(), 1)
        };
        if r <= 32 {
            return Err(std::io::Error::other(format!("could not open {target}")));
        }
        Ok(())
    }
    #[cfg(not(windows))]
    {
        let opener = if cfg!(target_os = "macos") { "open" } else { "xdg-open" };
        let child =
            Command::new(opener).arg(target).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).spawn()?;
        reap(child);
        Ok(())
    }
}

/// Wait for a program the app started and does not watch (an opener, a terminal) on a thread of its own, so that
/// on macOS and Linux it does not stay a zombie until the app exits (Python's subprocess reaps such children on a
/// later Popen). On Windows dropping the handle is enough; waiting does no harm.
pub fn reap(mut child: Child) {
    let _ = std::thread::Builder::new().name("reap".into()).spawn(move || {
        let _ = child.wait();
    });
}

pub fn exe_dir() -> PathBuf {
    std::env::current_exe().ok().and_then(|p| p.parent().map(Path::to_path_buf)).unwrap_or_else(|| PathBuf::from("."))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn local_time_has_the_python_format() {
        let t = local_time();
        assert_eq!(t.len(), 16, "{t}");
        assert_eq!(&t[4..5], "-");
        assert_eq!(&t[10..11], " ");
    }

    #[cfg(unix)]
    #[test]
    fn a_reaped_child_does_not_stay_a_zombie() {
        let child = Command::new("true").stdin(Stdio::null()).spawn().expect("true");
        let pid = child.id() as libc::pid_t;
        reap(child);
        // kill(pid, 0) succeeds while the child exists, also as a zombie, and fails once it has been waited for
        let deadline = Instant::now() + Duration::from_secs(10);
        while unsafe { libc::kill(pid, 0) } == 0 {
            assert!(Instant::now() < deadline, "child {pid} was never waited for");
            std::thread::sleep(Duration::from_millis(20));
        }
    }

    #[test]
    fn programs_run_and_time_out() {
        let env = fresh_env();
        let py = which("python", &env.path).or_else(|| which("python3", &env.path)).expect("python on PATH");
        let r = run(&[&py, "-c", "import sys; print('a'); sys.stderr.write('e'); sys.exit(3)"], &env, 30.0, None).unwrap();
        assert_eq!(r.code, Some(3));
        assert_eq!(r.stdout, "a\n"); // "\r\n" on Windows reads as "\n", as in Python's text mode
        assert_eq!(r.stderr, "e");
        assert!(run(&[&py, "-c", "import time; time.sleep(5)"], &env, 0.5, None).is_none());
        assert!(run(&["no-such-program-ear"], &env, 5.0, None).is_none());
    }

    #[test]
    fn fresh_path_has_no_duplicates() {
        let env = fresh_env();
        let parts: Vec<String> = env.path.split(PATH_SEP).map(|p| normcase(p.trim_end_matches(['\\', '/']))).collect();
        let unique: HashSet<&String> = parts.iter().collect();
        assert_eq!(parts.len(), unique.len());
        assert!(env.path.contains(".local"));
    }
}

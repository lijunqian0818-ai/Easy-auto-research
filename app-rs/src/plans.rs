//! Installing what is missing, in a terminal window the user can watch, and the app's plain messages.
//!
//! Nothing taken from a path, a project name or the user goes into the text of a terminal script: such values
//! reach the script through environment variables (EAR_*) and the working folder, so no quote in a folder name
//! can end a string early.

use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

use serde_json::{json, Map, Value};

use crate::settings::app_home;
use crate::sys::{self, Env};
use crate::util::{random_hex, sh_quote, Os};

// ---------------------------------------------------------------- messages

const ZH: &[(&str, &str)] = &[
    ("title", "Easy Auto Research：安装 {what}"),
    ("start", "正在从官方来源安装 {what}：{src}"),
    ("done", "结束后关掉这个窗口，回到 app 点“重新检查”。"),
    ("path_fix", "把 {folder} 加进你的 PATH（只改你自己的用户设置），新开的终端就能找到 python。"),
    ("certs", "给 Python 装上网站证书（python.org 版本需要这一步，否则联网的工具会报证书错误）。"),
    ("need_python", "先在“准备工作”里装好 Python。"),
    ("not_project", "这个文件夹不是用本工具建的研究项目（里面没有 CLAUDE.md 和 tools/dashboard.py）。"),
    ("no_folder", "找不到这个文件夹，可能已经被移动或删除了。"),
    ("no_name", "请给项目起个名字。"),
    ("bad_name", "项目名字只能是一个文件夹名，不能含有 / \\ : * ? \" < > | 这些字符，也不能是 . 或 ..。"),
    ("bad_code_lang", "主要编程语言只能是 Python、Rust、C++、Julia 或 R。"),
    ("bad_parent", "没法在这个位置建文件夹（{detail}）。请换一个位置，比如“文档”。"),
    ("busy", "这个项目正在创建，请稍等。"),
    ("failed", "没有建成：{detail}"),
    ("no_dashboard", "面板没有启动：{detail}"),
    ("timeout", "等了 25 秒还没启动"),
    ("no_claude", "还没装 Claude Code：先在“准备工作”里安装。"),
    ("claude_hint", "在这里和组长对话；新项目先写好 00_idea/idea.md，再输入 /kickoff。"),
    ("kickoff_hint", "已经替你输入了 /kickoff：按组长的提问回答即可。"),
    ("no_terminal", "没能打开终端窗口：{detail}"),
    ("update_slow", "更新没有在 5 分钟内完成。"),
];

const EN: &[(&str, &str)] = &[
    ("title", "Easy Auto Research: installing {what}"),
    ("start", "Installing {what} from its official source: {src}"),
    ("done", "When it has finished, close this window and click \"Check again\" in the app."),
    ("path_fix", "Adding {folder} to your PATH (your own user settings only), so a new terminal finds python."),
    ("certs", "Installing web certificates for Python (the python.org version needs this, or the tools that go online fail with certificate errors)."),
    ("need_python", "Install Python first (see \"Before you start\")."),
    ("not_project", "This folder is not a research project made with this tool (it has no CLAUDE.md and tools/dashboard.py)."),
    ("no_folder", "This folder cannot be found; it may have been moved or deleted."),
    ("no_name", "Give the project a name."),
    ("bad_name", "The project name must be a single folder name, without / \\ : * ? \" < > |, and not . or .."),
    ("bad_code_lang", "The main coding language must be Python, Rust, C++, Julia or R."),
    ("bad_parent", "Cannot make a folder in this place ({detail}). Choose another place, such as Documents."),
    ("busy", "This project is being created; please wait."),
    ("failed", "Not created: {detail}"),
    ("no_dashboard", "The dashboard did not start: {detail}"),
    ("timeout", "it had not started after 25 seconds"),
    ("no_claude", "Claude Code is not installed yet: install it first (see \"Before you start\")."),
    ("claude_hint", "Talk to the lead here. In a new project, write 00_idea/idea.md first, then type /kickoff."),
    ("kickoff_hint", "/kickoff has been typed for you: answer the lead's questions."),
    ("no_terminal", "Could not open a terminal window: {detail}"),
    ("update_slow", "The update did not finish within 5 minutes."),
];

/// A message in the app's language, with {name} filled in (launcher.py `say`).
pub fn say(lang: &str, key: &str, kw: &[(&str, &str)]) -> String {
    let table = if lang == "zh" { ZH } else { EN };
    let mut text = table.iter().find(|(k, _)| *k == key).map(|(_, v)| v.to_string()).unwrap_or_else(|| key.to_string());
    for (k, v) in kw {
        text = text.replace(&format!("{{{k}}}"), v);
    }
    text
}

// ---------------------------------------------------------------- install plans

pub const INSTALL_ITEMS: [&str; 5] = ["python", "git", "claude", "python_path", "python_certs"];

fn obj(pairs: Vec<(&str, String)>) -> Map<String, Value> {
    pairs.into_iter().map(|(k, v)| (k.to_string(), Value::String(v))).collect()
}

/// How to install `item` ("python", "git", "claude"; "python_path" puts an installed Python on PATH,
/// "python_certs" runs python.org's certificate step): {"terminal": script, "env": {EAR_*: value}} to run in a
/// visible terminal, or {"url": page} to open when there is no safe way. {} when there is nothing to do.
/// `has(name)` finds a program on the fresh PATH; `python` is what `find_python` reported.
pub fn install_plan(item: &str, lang: &str, os: Os, has: &dyn Fn(&str) -> Option<String>, python: &Value) -> Value {
    let what = match item {
        "git" => "Git",
        "claude" => "Claude Code",
        _ => "Python",
    };
    let python_str = |k: &str| python.get(k).and_then(Value::as_str).unwrap_or("").to_string();
    let mut values = obj(vec![("EAR_TITLE", say(lang, "title", &[("what", what)])), ("EAR_DONE", say(lang, "done", &[]))]);
    let mut set = |k: &str, v: String| {
        values.insert(k.to_string(), Value::String(v));
    };
    match os {
        Os::Windows => {
            let head = vec!["$Host.UI.RawUI.WindowTitle = $env:EAR_TITLE".to_string()];
            let tail = vec!["Write-Host ''".to_string(), "Write-Host $env:EAR_DONE -ForegroundColor Green".to_string()];
            let body: Vec<String> = match item {
                "python_path" => {
                    let folder = python_str("folder");
                    if folder.is_empty() {
                        return json!({});
                    }
                    set("EAR_MSG", say(lang, "path_fix", &[("folder", &folder)]));
                    set("EAR_PY_DIR", folder);
                    vec![
                        "Write-Host $env:EAR_MSG".into(),
                        // keep the user's Path as REG_EXPAND_SZ with its %VARIABLES% unexpanded
                        "$k = Get-Item -LiteralPath 'HKCU:\\Environment'".into(),
                        "$raw = [string]$k.GetValue('Path', '', [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)".into(),
                        "$parts = @($raw -split ';' | Where-Object { $_ })".into(),
                        concat!(
                            "if ($parts -notcontains $env:EAR_PY_DIR) {",
                            " $new = (@($env:EAR_PY_DIR, (Join-Path $env:EAR_PY_DIR 'Scripts')) + $parts) -join ';';",
                            " Set-ItemProperty -LiteralPath 'HKCU:\\Environment' -Name Path -Value $new -Type ExpandString;",
                            " [Environment]::SetEnvironmentVariable('EAR_REFRESH', '1', 'User');", // tells Windows the variables changed
                            " [Environment]::SetEnvironmentVariable('EAR_REFRESH', $null, 'User') }"
                        ).into(),
                    ]
                }
                "python_certs" => return json!({}),
                "claude" => {
                    let src = "https://claude.ai/install.ps1";
                    set("EAR_MSG", say(lang, "start", &[("what", what), ("src", src)]));
                    vec!["Write-Host $env:EAR_MSG".into(), format!("irm {src} | iex")]
                }
                _ => {
                    if has("winget").is_none() {
                        let url = if item == "python" { "https://www.python.org/downloads/windows/" } else { "https://git-scm.com/downloads/win" };
                        return json!({"url": url});
                    }
                    let id = if item == "python" { "Python.Python.3.12" } else { "Git.Git" };
                    let src = format!("winget install -e --id {id} --source winget");
                    set("EAR_MSG", say(lang, "start", &[("what", what), ("src", &src)]));
                    vec!["Write-Host $env:EAR_MSG".into(), src]
                }
            };
            let script = [head, body, tail].concat().join("; ");
            json!({"terminal": script, "env": values})
        }
        Os::Mac => {
            let head = vec!["printf \"%s\\n\\n\" \"$EAR_TITLE\"".to_string()];
            // leave a shell, so the window stays open
            let tail = vec!["echo".to_string(), "echo \"$EAR_DONE\"".to_string(), "exec /bin/zsh -l".to_string()];
            let body: Vec<String> = if item == "claude" {
                let src = "https://claude.ai/install.sh";
                set("EAR_MSG", say(lang, "start", &[("what", what), ("src", src)]));
                vec!["echo \"$EAR_MSG\"".into(), format!("curl -fsSL {src} | bash")]
            } else if item == "git" {
                set("EAR_MSG", say(lang, "start", &[("what", what), ("src", "xcode-select --install (Apple)")]));
                vec!["echo \"$EAR_MSG\"".into(), "xcode-select --install".into()]
            } else if item == "python" && has("brew").is_some() {
                // "python" (not python@3.12): only the default formula links the plain python3 command
                set("EAR_MSG", say(lang, "start", &[("what", what), ("src", "brew install python")]));
                set("EAR_BREW", has("brew").unwrap_or_default());
                vec!["echo \"$EAR_MSG\"".into(), "\"$EAR_BREW\" install python".into()]
            } else if item == "python_certs" {
                let certs = python_str("certs");
                if certs.is_empty() {
                    return json!({});
                }
                set("EAR_MSG", say(lang, "certs", &[]));
                set("EAR_CERTS", certs);
                vec!["echo \"$EAR_MSG\"".into(), "\"$EAR_CERTS\"".into()]
            } else if item == "python" {
                return json!({"url": "https://www.python.org/downloads/macos/"});
            } else {
                return json!({});
            };
            let script = [head, body, tail].concat().join("; ");
            json!({"terminal": script, "env": values})
        }
        Os::Linux => {
            let url = match item {
                "python" => "https://www.python.org/downloads/",
                "git" => "https://git-scm.com/downloads/linux",
                "claude" => "https://code.claude.com/docs/en/setup",
                _ => "https://www.python.org/downloads/",
            };
            json!({"url": url})
        }
    }
}

// ---------------------------------------------------------------- terminals the user can watch

pub fn linux_terminal_argv(script: &str, which: &dyn Fn(&str) -> Option<String>) -> Result<Vec<String>, String> {
    for term in ["x-terminal-emulator", "gnome-terminal", "konsole", "xterm"] {
        if which(term).is_some() {
            let run = vec!["sh".to_string(), "-c".to_string(), format!("{script}; exec \"${{SHELL:-sh}}\"")];
            let flag = if term == "gnome-terminal" { "--" } else { "-e" };
            return Ok([vec![term.to_string(), flag.to_string()], run].concat());
        }
    }
    Err("no terminal".to_string())
}

/// macOS: a .command file that Terminal opens (no Apple Events, so no Automation permission is needed). It sets
/// the app's PATH and the EAR_* values, goes to `cwd`, and runs `script`. Files older than a day are removed.
pub fn mac_command_file(script: &str, path_env: &str, cwd: Option<&str>, extra: &[(String, String)]) -> std::io::Result<PathBuf> {
    let run = app_home().join("run");
    std::fs::create_dir_all(&run)?;
    if let Ok(entries) = std::fs::read_dir(&run) {
        for e in entries.flatten() {
            let p = e.path();
            if p.extension().is_some_and(|x| x == "command") {
                let old = e.metadata().and_then(|m| m.modified()).ok()
                    .and_then(|m| m.elapsed().ok()).is_some_and(|age| age.as_secs() > 86400);
                if old {
                    let _ = std::fs::remove_file(p);
                }
            }
        }
    }
    let mut lines = vec!["#!/bin/zsh -l".to_string(), format!("export PATH={}", sh_quote(path_env))];
    lines.extend(extra.iter().map(|(k, v)| format!("export {k}={}", sh_quote(v))));
    if let Some(dir) = cwd {
        lines.push(format!("cd {} || exit 1", sh_quote(dir)));
    }
    lines.push(script.to_string());
    let f = run.join(format!("ear-{}.command", random_hex(6)));
    std::fs::write(&f, lines.join("\n") + "\n")?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&f, std::fs::Permissions::from_mode(0o700))?;
    }
    Ok(f)
}

/// The EAR_* values of a plan, as (name, value) pairs.
pub fn env_pairs(v: Option<&Value>) -> Vec<(String, String)> {
    v.and_then(Value::as_object)
        .map(|m| m.iter().map(|(k, v)| (k.clone(), v.as_str().map(str::to_string).unwrap_or_else(|| v.to_string()))).collect())
        .unwrap_or_default()
}

/// Open a new terminal window that runs `script` and stays open (PowerShell on Windows, Terminal on macOS).
/// `extra` holds the EAR_* values the script reads. Err(detail) when no window could be opened.
pub fn open_terminal(script: &str, env: &Env, cwd: Option<&Path>, extra: &[(String, String)]) -> Result<(), String> {
    if cfg!(target_os = "macos") {
        let f = mac_command_file(script, &env.path, cwd.map(|p| p.to_str().unwrap_or_default()), extra)
            .map_err(|e| e.to_string())?;
        let mut run_env = env.clone();
        run_env.path = env.path.clone();
        let f = f.display().to_string();
        return match sys::run(&["/usr/bin/open", "-a", "Terminal", &f], &run_env, 30.0, None) {
            Some(o) if o.code == Some(0) => Ok(()),
            Some(o) if !o.stderr.trim().is_empty() => Err(o.stderr.trim().to_string()),
            _ => Err("Terminal did not open".to_string()),
        };
    }
    let argv: Vec<String> = if cfg!(windows) {
        vec!["powershell.exe".into(), "-NoLogo".into(), "-NoExit".into(), "-Command".into(), script.into()]
    } else {
        linux_terminal_argv(script, &|name| sys::which(name, &std::env::var("PATH").unwrap_or_default()))?
    };
    let mut cmd = Command::new(&argv[0]);
    cmd.args(&argv[1..]).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
    env.apply(&mut cmd);
    cmd.envs(extra.iter().map(|(k, v)| (k, v)));
    if let Some(dir) = cwd {
        cmd.current_dir(dir);
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(sys::CREATE_NEW_CONSOLE);
    }
    cmd.spawn().map(sys::reap).map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::util::safe_url;

    fn plan(item: &str, os: Os, have: &[&str], python: Value) -> Value {
        let has = |name: &str| have.contains(&name).then(|| format!("/bin/{name}"));
        install_plan(item, "zh", os, &has, &python)
    }

    #[test]
    fn windows_claude_uses_the_official_powershell_installer() {
        let p = plan("claude", Os::Windows, &[], json!({}));
        assert!(p["terminal"].as_str().unwrap().contains("irm https://claude.ai/install.ps1 | iex"));
        assert!(p["env"]["EAR_TITLE"].as_str().unwrap().contains("Claude Code"));
    }

    #[test]
    fn windows_python_and_git_use_winget_and_ask_the_user() {
        let p = plan("python", Os::Windows, &["winget"], json!({}));
        let t = p["terminal"].as_str().unwrap();
        assert!(t.contains("winget install -e --id Python.Python.3.12 --source winget"));
        assert!(!t.contains("accept-package-agreements")); // agreements stay the user's to accept
        assert!(plan("git", Os::Windows, &["winget"], json!({}))["terminal"].as_str().unwrap()
            .contains("winget install -e --id Git.Git"));
    }

    #[test]
    fn windows_without_winget_opens_the_download_page() {
        assert_eq!(plan("python", Os::Windows, &[], json!({})), json!({"url": "https://www.python.org/downloads/windows/"}));
        assert_eq!(plan("git", Os::Windows, &[], json!({})), json!({"url": "https://git-scm.com/downloads/win"}));
    }

    #[test]
    fn windows_path_fix_keeps_the_user_path_expandable_and_takes_the_folder_from_the_environment() {
        let folder = "C:\\Users\\x\u{2019}y\\Python312";
        let p = plan("python_path", Os::Windows, &[], json!({"folder": folder}));
        let t = p["terminal"].as_str().unwrap();
        assert_eq!(p["env"]["EAR_PY_DIR"], folder);
        assert!(!t.contains(folder)); // no path in the script text: a quote in it cannot break out
        for needle in ["DoNotExpandEnvironmentNames", "-Type ExpandString", "HKCU:"] {
            assert!(t.contains(needle), "{needle}");
        }
        assert!(!t.contains("HKLM"));
        assert_eq!(plan("python_path", Os::Windows, &[], json!({})), json!({}));
        assert_eq!(plan("python_certs", Os::Windows, &[], json!({"certs": "x"})), json!({}));
    }

    #[test]
    fn mac_plans() {
        assert!(plan("claude", Os::Mac, &[], json!({}))["terminal"].as_str().unwrap()
            .contains("curl -fsSL https://claude.ai/install.sh | bash"));
        assert!(plan("git", Os::Mac, &[], json!({}))["terminal"].as_str().unwrap().contains("xcode-select --install"));
        let brew = plan("python", Os::Mac, &["brew"], json!({}));
        assert!(brew["terminal"].as_str().unwrap().contains("\"$EAR_BREW\" install python")); // the formula that links python3
        assert!(!brew["terminal"].as_str().unwrap().contains("python@"));
        assert_eq!(brew["env"]["EAR_BREW"], "/bin/brew");
        let certs = plan("python_certs", Os::Mac, &[], json!({"certs": "/Applications/Python 3.13/Install Certificates.command"}));
        assert_eq!(certs["env"]["EAR_CERTS"], "/Applications/Python 3.13/Install Certificates.command");
        assert_eq!(plan("python_certs", Os::Mac, &[], json!({})), json!({}));
        assert_eq!(plan("python", Os::Mac, &[], json!({})), json!({"url": "https://www.python.org/downloads/macos/"}));
        assert_eq!(plan("python_path", Os::Mac, &[], json!({"folder": "x"})), json!({}));
        assert!(plan("claude", Os::Mac, &[], json!({}))["terminal"].as_str().unwrap().ends_with("exec /bin/zsh -l"));
    }

    #[test]
    fn linux_opens_pages() {
        assert_eq!(plan("claude", Os::Linux, &[], json!({})), json!({"url": "https://code.claude.com/docs/en/setup"}));
        assert_eq!(plan("python_path", Os::Linux, &[], json!({})), json!({"url": "https://www.python.org/downloads/"}));
    }

    #[test]
    fn every_page_a_plan_opens_is_allowed() {
        for item in INSTALL_ITEMS {
            for os in [Os::Windows, Os::Mac, Os::Linux] {
                if let Some(url) = plan(item, os, &[], json!({"folder": "x"})).get("url").and_then(Value::as_str) {
                    assert!(safe_url(url).is_some(), "{url}");
                }
            }
        }
    }

    #[test]
    fn gnome_terminal_gets_its_command_after_a_double_dash() {
        let which = |name: &str| (name == "gnome-terminal").then(|| "/usr/bin/gnome-terminal".to_string());
        let argv = linux_terminal_argv("echo hi", &which).unwrap();
        assert_eq!(argv[..4], ["gnome-terminal", "--", "sh", "-c"]);
        assert_eq!(argv[4], "echo hi; exec \"${SHELL:-sh}\"");
        let xterm = |name: &str| (name == "xterm").then(|| "/usr/bin/xterm".to_string());
        assert_eq!(linux_terminal_argv("x", &xterm).unwrap()[..2], ["xterm", "-e"]);
        assert!(linux_terminal_argv("x", &|_| None).is_err());
    }

    #[test]
    fn mac_command_file_quotes_every_value() {
        let dir = std::env::temp_dir().join(format!("ear-rs-cmd-{}", random_hex(4)));
        let f = crate::test_support::with_app_home(&dir, || {
            mac_command_file("\"$EAR_CLAUDE\"", "/a b:/c", Some("/Users/x/it's a project"),
                             &[("EAR_CLAUDE".into(), "/Users/x/.local/bin/claude".into())]).unwrap()
        });
        let text = std::fs::read_to_string(&f).unwrap();
        let _ = std::fs::remove_dir_all(&dir);
        assert!(text.starts_with("#!/bin/zsh -l\n"));
        assert!(text.contains("export PATH='/a b:/c'"));
        assert!(text.contains("cd '/Users/x/it'\"'\"'s a project' || exit 1"));
        assert!(text.contains("export EAR_CLAUDE=/Users/x/.local/bin/claude"));
        assert!(text.ends_with("\"$EAR_CLAUDE\"\n"));
    }

    #[test]
    fn messages_fill_in_their_values() {
        assert_eq!(say("en", "failed", &[("detail", "x")]), "Not created: x");
        assert_eq!(say("zh", "title", &[("what", "Git")]), "Easy Auto Research：安装 Git");
        assert_eq!(say("fr", "no_name", &[]), "Give the project a name.");
    }
}

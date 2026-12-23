//! Easy Auto Research, the desktop app: everything but the window (that is in main.rs), so the tests can run
//! all of it without a web view. A Rust version of app/launcher.py with the same page, API and files.

pub mod checks;
pub mod plans;
pub mod projects;
pub mod server;
pub mod settings;
pub mod sys;
pub mod util;
pub mod winres;

pub const APP_NAME: &str = "Easy Auto Research";
pub const REPO: &str = "lijunqian0818-ai/Easy-auto-research";

/// For tests: run `f` with EAR_APP_HOME set to `dir` (one test at a time, as the variable is the process's).
#[doc(hidden)]
pub mod test_support {
    use std::path::Path;
    use std::sync::Mutex;

    static ENV_LOCK: Mutex<()> = Mutex::new(());

    pub fn with_app_home<R>(dir: &Path, f: impl FnOnce() -> R) -> R {
        let _g = ENV_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        let old = std::env::var_os("EAR_APP_HOME");
        std::env::set_var("EAR_APP_HOME", dir);
        let r = std::panic::catch_unwind(std::panic::AssertUnwindSafe(f));
        match old {
            Some(v) => std::env::set_var("EAR_APP_HOME", v),
            None => std::env::remove_var("EAR_APP_HOME"),
        }
        match r {
            Ok(r) => r,
            Err(e) => std::panic::resume_unwind(e),
        }
    }
}

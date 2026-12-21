//! Easy Auto Research: the desktop app (the Rust version of app/launcher.py).
//!
//!     easy-auto-research                       a window (WebView2 / WKWebView), or the browser without one
//!     easy-auto-research --no-window           always the browser
//!     easy-auto-research --selftest [--out F]  check the bundle and the server, write JSON, exit
//!     easy-auto-research --no-open             (development) print addresses instead of opening anything
//!     easy-auto-research --template DIR        (development) make projects from this copy of the workflow
//!
//! Linux builds, and builds without the "window" feature, always use the browser.

#![cfg_attr(windows, windows_subsystem = "windows")]

use std::io::Write;
use std::sync::atomic::Ordering;
use std::sync::Arc;
use std::time::Duration;

use ear_app::server::{self, BrowserUi, Server};
use ear_app::{checks, projects, sys};

const USAGE: &str = "usage: easy-auto-research [--no-window] [--selftest [--out FILE]] [--no-open] [--template DIR]";

#[derive(Default)]
struct Args {
    no_window: bool,
    selftest: bool,
    out: String,
    no_open: bool,
    template: Option<std::path::PathBuf>,
}

fn parse_args() -> Result<Args, String> {
    let mut a = Args::default();
    let mut it = std::env::args().skip(1);
    while let Some(arg) = it.next() {
        let (name, inline) = match arg.split_once('=') {
            Some((n, v)) if n.starts_with("--") => (n.to_string(), Some(v.to_string())),
            _ => (arg.clone(), None),
        };
        let mut value = |n: &str| inline.clone().or_else(|| it.next()).ok_or(format!("{n} needs a value"));
        match name.as_str() {
            "--no-window" => a.no_window = true,
            "--selftest" => a.selftest = true,
            "--no-open" => a.no_open = true,
            "--out" => a.out = value("--out")?,
            "--template" => a.template = Some(value("--template")?.into()),
            "-h" | "--help" => return Err(String::new()),
            other => return Err(format!("unrecognized argument: {other}")),
        }
    }
    Ok(a)
}

/// Whether a web view can show the page: Windows needs the Edge WebView2 runtime (without it the app uses the
/// browser, as launcher.py does); macOS always has WebKit.
fn webview_available() -> bool {
    #[cfg(all(windows, feature = "window"))]
    {
        sys::webview2_installed() || wry::webview_version().is_ok()
    }
    #[cfg(all(target_os = "macos", feature = "window"))]
    {
        true
    }
    #[cfg(not(all(any(windows, target_os = "macos"), feature = "window")))]
    {
        false
    }
}

/// The browser keeps pinging the app. When it has been gone for 90 seconds of the app's own run time (time
/// asleep does not count) and no dashboard this app started is still open, the app ends.
fn wait_while_used(server: &Server) {
    while server.idle.load(Ordering::SeqCst) < 90 || projects::dashboards_running() {
        std::thread::sleep(Duration::from_secs(5));
        server.idle.fetch_add(5, Ordering::SeqCst);
    }
}

fn run_in_browser(no_open: bool) -> i32 {
    let (server, url) = match server::start(0, Arc::new(BrowserUi { no_open })) {
        Ok(x) => x,
        Err(e) => {
            eprintln!("cannot start the server: {e}");
            return 1;
        }
    };
    std::thread::spawn(checks::check_latest);
    if no_open {
        println!("{url}");
        let _ = std::io::stdout().flush();
    } else {
        let _ = sys::shell_open(&url);
    }
    wait_while_used(&server);
    projects::stop_dashboards();
    0
}

fn main() {
    let args = match parse_args() {
        Ok(a) => a,
        Err(e) => {
            if !e.is_empty() {
                eprintln!("{e}");
            }
            eprintln!("{USAGE}");
            std::process::exit(if e.is_empty() { 0 } else { 2 });
        }
    };
    if let Some(t) = args.template.clone() {
        checks::set_template(t);
    }
    if args.selftest {
        let (out, ok) = server::selftest(webview_available());
        let text = out.to_string();
        if args.out.is_empty() {
            println!("{text}");
        } else if std::fs::write(&args.out, &text).is_err() {
            std::process::exit(1); // a windowed app has no console to say more on
        }
        std::process::exit(if ok { 0 } else { 1 });
    }
    if args.no_open || args.no_window || !webview_available() {
        std::process::exit(run_in_browser(args.no_open));
    }
    #[cfg(all(any(windows, target_os = "macos"), feature = "window"))]
    window::run();
}

#[cfg(all(any(windows, target_os = "macos"), feature = "window"))]
mod window {
    //! The app's own window: tao (the window) and wry (WebView2 on Windows, WKWebView on macOS). Each project's
    //! dashboard opens in a second window of the app. Closing the main window stops the dashboards the app
    //! started and ends the app.

    use std::collections::HashMap;
    use std::sync::{mpsc, Arc, Mutex};

    use tao::dpi::LogicalSize;
    use tao::event::{Event, WindowEvent};
    use tao::event_loop::{ControlFlow, EventLoopBuilder, EventLoopProxy, EventLoopWindowTarget};
    use tao::window::{Window, WindowBuilder, WindowId};
    use wry::{NewWindowResponse, WebContext, WebView, WebViewBuilder};

    use ear_app::server::{self, Ui};
    use ear_app::{checks, projects, settings, sys, APP_NAME};

    enum UserEvent {
        Pick(mpsc::Sender<String>),
        Show(String, String),
        Quit,
    }

    struct WindowUi {
        proxy: Mutex<EventLoopProxy<UserEvent>>,
    }

    impl WindowUi {
        fn send(&self, e: UserEvent) -> bool {
            self.proxy.lock().map(|p| p.send_event(e).is_ok()).unwrap_or(false)
        }
    }

    impl Ui for WindowUi {
        fn window(&self) -> bool {
            true
        }
        fn pick_folder(&self) -> String {
            let (tx, rx) = mpsc::channel();
            if !self.send(UserEvent::Pick(tx)) {
                return String::new();
            }
            rx.recv().unwrap_or_default()
        }
        fn show_url(&self, url: &str, title: &str) {
            if !self.send(UserEvent::Show(url.to_string(), title.to_string())) {
                let _ = sys::shell_open(url);
            }
        }
        fn open_page(&self, url: &str) {
            let _ = sys::shell_open(url);
        }
    }

    fn icon() -> Option<tao::window::Icon> {
        #[cfg(windows)]
        {
            use tao::platform::windows::IconExtWindows;
            tao::window::Icon::from_resource(1, None).ok() // the icon build.rs puts into the program
        }
        #[cfg(not(windows))]
        {
            None // macOS shows the bundle's icon
        }
    }

    fn open_window(target: &EventLoopWindowTarget<UserEvent>, ctx: &mut WebContext, url: &str, title: &str,
                   size: (f64, f64), min: (f64, f64)) -> Result<(Window, WebView), String> {
        let window = WindowBuilder::new()
            .with_title(title)
            .with_inner_size(LogicalSize::new(size.0, size.1))
            .with_min_inner_size(LogicalSize::new(min.0, min.1))
            .with_window_icon(icon())
            .build(target)
            .map_err(|e| e.to_string())?;
        let view = WebViewBuilder::new_with_web_context(ctx)
            .with_url(url)
            // a link that asks for a new window (target=_blank, window.open) opens in the browser
            .with_new_window_req_handler(|url: String, _| {
                if url.starts_with("https://") || url.starts_with("http://") {
                    let _ = sys::shell_open(&url);
                }
                NewWindowResponse::Deny
            })
            .build(&window)
            .map_err(|e| e.to_string())?;
        Ok((window, view))
    }

    pub fn run() {
        let event_loop = EventLoopBuilder::<UserEvent>::with_user_event().build();
        let proxy = event_loop.create_proxy();
        let ui = Arc::new(WindowUi { proxy: Mutex::new(proxy.clone()) });
        let (server, url) = match server::start(0, ui) {
            Ok(x) => x,
            Err(_) => std::process::exit(1),
        };
        std::thread::spawn(checks::check_latest);
        let mut ctx = WebContext::new(Some(settings::app_home().join("WebView2")));
        let mut main: Option<(Window, WebView)> =
            open_window(&event_loop, &mut ctx, &url, APP_NAME, (1080.0, 820.0), (720.0, 560.0)).ok();
        if main.is_none() {
            // no web view after all: the browser, and the app ends when the page has been gone a while
            let _ = sys::shell_open(&url);
            let (server, proxy) = (server.clone(), proxy.clone());
            std::thread::spawn(move || {
                super::wait_while_used(&server);
                let _ = proxy.send_event(UserEvent::Quit);
            });
        }
        let main_id: Option<WindowId> = main.as_ref().map(|(w, _)| w.id());
        let mut dashboards: HashMap<WindowId, (Window, WebView, String)> = HashMap::new();
        event_loop.run(move |event, target, control_flow| {
            *control_flow = ControlFlow::Wait;
            match event {
                Event::WindowEvent { window_id, event: WindowEvent::CloseRequested, .. } => {
                    if Some(window_id) == main_id {
                        projects::stop_dashboards();
                        dashboards.clear();
                        main = None;
                        *control_flow = ControlFlow::Exit;
                    } else {
                        dashboards.remove(&window_id);
                    }
                }
                Event::UserEvent(UserEvent::Pick(reply)) => {
                    let mut dialog = rfd::FileDialog::new();
                    if let Some((w, _)) = main.as_ref() {
                        dialog = dialog.set_parent(w);
                    }
                    let got = dialog.pick_folder().map(|p| p.display().to_string()).unwrap_or_default();
                    let _ = reply.send(got);
                }
                Event::UserEvent(UserEvent::Show(url, title)) => {
                    // the same dashboard again: bring its window to the front instead of opening another
                    if let Some((w, _, _)) = dashboards.values().find(|(_, _, u)| *u == url) {
                        w.set_minimized(false);
                        w.set_focus();
                        return;
                    }
                    match open_window(target, &mut ctx, &url, &title, (1240.0, 860.0), (720.0, 520.0)) {
                        Ok((w, v)) => {
                            dashboards.insert(w.id(), (w, v, url));
                        }
                        Err(_) => {
                            let _ = sys::shell_open(&url);
                        }
                    }
                }
                Event::UserEvent(UserEvent::Quit) => {
                    projects::stop_dashboards();
                    *control_flow = ControlFlow::Exit;
                }
                Event::LoopDestroyed => projects::stop_dashboards(),
                _ => {}
            }
        });
    }
}

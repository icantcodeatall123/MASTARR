//! Mastarr for Windows: a tray icon, a window (WebView2) and the server they belong to.
//!
//! The window is only there while it's open: closing it leaves the tray icon and the server, and half a minute later
//! the browser engine behind it is let go. `--tray` starts without a window (at sign-in), `--quit` stops the copy that
//! is running (the installer uses it).

#![windows_subsystem = "windows"]

mod server;
mod system;

use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::Arc;
use std::time::{Duration, Instant};

use tao::dpi::{LogicalSize, PhysicalPosition, PhysicalSize};
use tao::event::{Event, StartCause, WindowEvent};
use tao::event_loop::{ControlFlow, EventLoopBuilder, EventLoopProxy, EventLoopWindowTarget};
use tao::platform::windows::{IconExtWindows, WindowBuilderExtWindows};
use tao::window::{Icon, Theme, Window, WindowBuilder};
use tray_icon::menu::{CheckMenuItem, Menu, MenuEvent, MenuItem, PredefinedMenuItem};
use tray_icon::{MouseButton, MouseButtonState, TrayIcon, TrayIconBuilder, TrayIconEvent};
use wry::{NewWindowResponse, WebContext, WebView, WebViewBuilder};

use server::Server;
use system::Signal;

/// How long the browser engine stays after its window is closed, so opening it again soon is instant.
const KEEP_WINDOW: Duration = Duration::from_secs(30);
const DARK: (u8, u8, u8, u8) = (0x16, 0x16, 0x17, 255);
const LIGHT: (u8, u8, u8, u8) = (0xf5, 0xf5, 0xf7, 255);

#[derive(Debug)]
enum Message {
    Server(server::Event),
    Signal(Signal),
    Menu(String),
    TrayClick,
    /// The notification's button: restart into the update.
    InstallUpdate,
}

enum Page {
    Starting,
    App(u16),
    Trouble(String),
}

struct Folders {
    app: PathBuf,
    base: PathBuf,
    data: PathBuf,
}

fn folders() -> Option<Folders> {
    let app = std::env::current_exe().ok()?.parent()?.to_path_buf();
    let base = PathBuf::from(std::env::var_os("LOCALAPPDATA")?).join("Mastarr");
    // MASTARR_CONFIG_DIR: another data folder, for trying things out
    let data = std::env::var_os("MASTARR_CONFIG_DIR").map(PathBuf::from).unwrap_or_else(|| base.join("data"));
    Some(Folders { app, base, data })
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let has = |name: &str| args.iter().any(|a| a == name);
    if has("--quit") {
        std::process::exit(if system::quit_running() { 0 } else { 1 });
    }
    if !system::first_copy() {
        if !has("--tray") {
            system::signal(Signal::Show);
        }
        return;
    }
    system::set_app_id();
    let Some(folders) = folders() else {
        return system::error_box("Windows didn't say where Mastarr can keep its data.");
    };
    let exe = folders.app.join("server").join("mastarr-server.exe");
    if !exe.is_file() || std::fs::create_dir_all(&folders.data).is_err() {
        return system::error_box("Mastarr is missing some of its files. Install it again: your library and settings stay as they are.");
    }

    let event_loop = EventLoopBuilder::<Message>::with_user_event().build();
    let proxy = event_loop.create_proxy();
    let forward = |proxy: &EventLoopProxy<Message>| proxy.clone();
    let p = forward(&proxy);
    system::listen(move |s| drop(p.send_event(Message::Signal(s))));
    let p = forward(&proxy);
    MenuEvent::set_event_handler(Some(Arc::new(move |e: MenuEvent| drop(p.send_event(Message::Menu(e.id.0))))));
    let p = forward(&proxy);
    TrayIconEvent::set_event_handler(Some(move |e: TrayIconEvent| {
        if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = e {
            let _ = p.send_event(Message::TrayClick);
        }
    }));
    let p = forward(&proxy);
    let server = Server::start(exe, folders.data.clone(), move |e| drop(p.send_event(Message::Server(e))));

    let hidden = has("--tray");
    let mut app = App { folders, proxy, server, page: Page::Starting, tray: None, window: None, close_at: None, update: None };
    event_loop.run(move |event, target, flow| {
        *flow = app.close_at.map_or(ControlFlow::Wait, ControlFlow::WaitUntil);
        match event {
            Event::NewEvents(StartCause::Init) => {
                app.tray = Tray::new();
                if !hidden {
                    app.show(target);
                }
            }
            Event::NewEvents(StartCause::ResumeTimeReached { .. }) => app.let_go(),
            Event::UserEvent(message) => {
                if app.handle(message, target) {
                    app.tray = None; // or its icon stays until the mouse passes over it
                    *flow = ControlFlow::Exit;
                    return;
                }
            }
            Event::WindowEvent { event: WindowEvent::CloseRequested, .. } => app.hide(),
            Event::WindowEvent { event: WindowEvent::ThemeChanged(theme), .. } => {
                if let Some(view) = &app.window {
                    let _ = view.web.set_background_color(background(theme));
                }
            }
            _ => {}
        }
        *flow = app.close_at.map_or(ControlFlow::Wait, ControlFlow::WaitUntil);
    });
}

struct Tray {
    icon: TrayIcon,
    menu: Menu,
    update: MenuItem,
    autostart: CheckMenuItem,
}

impl Tray {
    fn new() -> Option<Tray> {
        let menu = Menu::new();
        let update = MenuItem::with_id("update", "Restart to update", true, None);
        let autostart = CheckMenuItem::with_id("autostart", "Start with Windows", true, system::starts_with_windows(), None);
        menu.append_items(&[
            &MenuItem::with_id("open", "Open Mastarr", true, None),
            &MenuItem::with_id("browser", "Open in the browser", true, None),
            &PredefinedMenuItem::separator(),
            &autostart,
            &PredefinedMenuItem::separator(),
            &MenuItem::with_id("quit", "Quit", true, None),
        ])
        .ok()?;
        let icon = TrayIconBuilder::new()
            .with_icon(tray_icon::Icon::from_resource(1, None).ok()?)
            .with_tooltip("Mastarr is starting")
            .with_menu(Box::new(menu.clone()))
            .with_menu_on_left_click(false)
            .build()
            .ok()?;
        Some(Tray { icon, menu, update, autostart })
    }
}

struct View {
    // dropped in this order: the page before the window it's in
    web: WebView,
    window: Window,
    _context: WebContext,
}

struct App {
    folders: Folders,
    proxy: EventLoopProxy<Message>,
    server: Server,
    page: Page,
    tray: Option<Tray>,
    window: Option<View>,
    close_at: Option<Instant>,
    update: Option<String>,
}

impl App {
    /// Returns true when the app should exit.
    fn handle(&mut self, message: Message, target: &EventLoopWindowTarget<Message>) -> bool {
        match message {
            Message::Server(server::Event::Answering(port)) => {
                self.set_page(Page::App(port));
                self.tooltip("Mastarr");
            }
            Message::Server(server::Event::PortInUse(port)) => {
                self.set_page(Page::Trouble(format!(
                    "Another program is using port {port}. If that is Mastarr in Docker, stop its container. Mastarr tries again every few seconds."
                )));
                self.tooltip("Mastarr can't start: its port is in use");
            }
            Message::Server(server::Event::Broken) => {
                self.set_page(Page::Trouble(format!("Mastarr keeps stopping. Its log is in {}. Quit and open it again to retry.", self.folders.data.join("logs").display())));
                self.tooltip("Mastarr has stopped");
                let proxy = self.proxy.clone();
                system::notify("Mastarr has stopped", "It stopped three times in a few minutes. Open it to see more.", None, move |_| {
                    let _ = proxy.send_event(Message::TrayClick);
                });
            }
            Message::Server(server::Event::Update(version)) => self.update_ready(version),
            Message::Server(server::Event::Install(path)) => return self.install(&path),
            Message::InstallUpdate => self.server.install(),
            Message::Signal(Signal::Show) | Message::TrayClick => self.show(target),
            Message::Signal(Signal::Quit) => return self.quit(),
            Message::Menu(id) => match id.as_str() {
                "open" => self.show(target),
                "browser" => {
                    if let Page::App(port) = self.page {
                        system::open_in_browser(&format!("http://localhost:{port}/"));
                    }
                }
                "update" => self.server.install(),
                "autostart" => {
                    if let Some(tray) = &self.tray {
                        system::start_with_windows(tray.autostart.is_checked());
                        tray.autostart.set_checked(system::starts_with_windows());
                    }
                }
                "quit" => return self.quit(),
                _ => {}
            },
        }
        false
    }

    fn quit(&mut self) -> bool {
        self.save_placement();
        self.window = None;
        self.server.stop();
        true
    }

    fn tooltip(&self, text: &str) {
        if let Some(tray) = &self.tray {
            let _ = tray.icon.set_tooltip(Some(text));
        }
    }

    fn update_ready(&mut self, version: String) {
        if let Some(tray) = &self.tray {
            tray.update.set_text(format!("Restart to update to {version}"));
            if self.update.is_none() {
                let _ = tray.menu.insert_items(&[&tray.update, &PredefinedMenuItem::separator()], 0);
            }
        }
        let proxy = self.proxy.clone();
        system::notify(&format!("Mastarr {version} is ready"), "Restart Mastarr to update.", Some("Restart to update"), move |button| {
            let _ = proxy.send_event(if button { Message::InstallUpdate } else { Message::TrayClick });
        });
        self.update = Some(version);
    }

    /// The server has stopped: run the installer without its pages and get out of its way. It opens Mastarr again.
    fn install(&mut self, installer: &Path) -> bool {
        self.save_placement();
        let open = self.window.as_ref().is_some_and(|v| v.window.is_visible());
        self.window = None;
        let mut command = Command::new(installer);
        command.args(["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/UPDATE=1"]).arg(if open { "/TRAY=0" } else { "/TRAY=1" });
        if command.spawn().is_err() {
            system::error_box("The update couldn't be started. Open Mastarr again to keep using this version.");
        }
        self.server.stop();
        true
    }

    fn set_page(&mut self, page: Page) {
        self.page = page;
        if let Some(view) = &self.window {
            let _ = match &self.page {
                Page::App(port) => {
                    let home = format!("http://localhost:{port}/");
                    // a restart: the page is there already and comes back by itself
                    if view.web.url().is_ok_and(|u| u.starts_with(&home)) { Ok(()) } else { view.web.load_url(&home) }
                }
                other => view.web.load_html(&notice(other)),
            };
        }
    }

    fn show(&mut self, target: &EventLoopWindowTarget<Message>) {
        self.close_at = None;
        if self.window.is_none() {
            self.window = self.open_window(target);
            if self.window.is_none() {
                return system::error_box("Mastarr's window needs Microsoft Edge WebView2. Install it from Microsoft, or open Mastarr in your browser from its tray icon.");
            }
        }
        if let Some(view) = &self.window {
            view.window.set_visible(true);
            view.window.set_minimized(false);
            view.window.set_focus();
            let _ = view.web.set_visible(true);
            let _ = view.web.focus();
        }
    }

    fn hide(&mut self) {
        self.save_placement();
        if let Some(view) = &self.window {
            view.window.set_visible(false);
            let _ = view.web.set_visible(false);
            self.close_at = Some(Instant::now() + KEEP_WINDOW);
        }
    }

    fn let_go(&mut self) {
        if self.close_at.is_some_and(|t| t <= Instant::now()) {
            self.close_at = None;
            self.window = None;
            system::release_memory();
        }
    }

    fn open_window(&self, target: &EventLoopWindowTarget<Message>) -> Option<View> {
        let mut builder = WindowBuilder::new()
            .with_title("Mastarr")
            .with_visible(false)
            .with_min_inner_size(LogicalSize::new(420.0, 480.0))
            .with_inner_size(LogicalSize::new(1440.0, 900.0));
        if let Ok(icon) = Icon::from_resource(1, Some(PhysicalSize::new(32, 32))) {
            builder = builder.with_window_icon(Some(icon));
        }
        if let Ok(icon) = Icon::from_resource(1, Some(PhysicalSize::new(256, 256))) {
            builder = builder.with_taskbar_icon(Some(icon));
        }
        let place = Placement::load(&self.placement_file()).filter(|p| p.on_a_screen(target));
        if let Some(p) = &place {
            builder = builder.with_position(PhysicalPosition::new(p.x, p.y)).with_inner_size(PhysicalSize::new(p.width, p.height)).with_maximized(p.maximized);
        }
        let window = builder.build(target).ok()?;
        let mut context = WebContext::new(Some(self.folders.base.join("window")));
        let web = WebViewBuilder::new_with_web_context(&mut context)
            .with_background_color(background(window.theme()))
            .with_hotkeys_zoom(true)
            .with_devtools(false)
            .with_navigation_handler(|url| {
                let ours = is_ours(&url);
                if !ours {
                    system::open_in_browser(&url);
                }
                ours
            })
            .with_new_window_req_handler(|url, features| {
                // a pop-up with a size is a sign-in window (Plex): it has to stay with the page that opened it
                if features.size.is_some() {
                    return NewWindowResponse::Allow;
                }
                system::open_in_browser(&url);
                NewWindowResponse::Deny
            });
        let web = match &self.page {
            Page::App(port) => web.with_url(format!("http://localhost:{port}/")),
            other => web.with_html(notice(other)),
        };
        let web = web.build(&window).ok()?;
        Some(View { web, window, _context: context })
    }

    fn placement_file(&self) -> PathBuf {
        self.folders.base.join("window.json")
    }

    fn save_placement(&self) {
        let Some(view) = &self.window else { return };
        if view.window.is_minimized() || !view.window.is_visible() {
            return;
        }
        let maximized = view.window.is_maximized();
        let old = Placement::load(&self.placement_file());
        let place = match (maximized, old) {
            // the size to go back to is the one it had before
            (true, Some(old)) => Placement { maximized, ..old },
            _ => {
                let (at, size) = (view.window.outer_position().unwrap_or_default(), view.window.inner_size());
                Placement { x: at.x, y: at.y, width: size.width, height: size.height, maximized }
            }
        };
        place.save(&self.placement_file());
    }
}

struct Placement {
    x: i32,
    y: i32,
    width: u32,
    height: u32,
    maximized: bool,
}

impl Placement {
    fn load(file: &Path) -> Option<Placement> {
        let v: serde_json::Value = serde_json::from_slice(&std::fs::read(file).ok()?).ok()?;
        Some(Placement {
            x: v["x"].as_i64()? as i32,
            y: v["y"].as_i64()? as i32,
            width: (v["width"].as_u64()? as u32).max(420),
            height: (v["height"].as_u64()? as u32).max(480),
            maximized: v["maximized"].as_bool()?,
        })
    }

    fn save(&self, file: &Path) {
        let v = serde_json::json!({"x": self.x, "y": self.y, "width": self.width, "height": self.height, "maximized": self.maximized});
        let _ = std::fs::write(file, v.to_string());
    }

    /// Its title bar can be reached: the screen it was on may be gone.
    fn on_a_screen(&self, target: &EventLoopWindowTarget<Message>) -> bool {
        let (x, y) = (self.x + self.width as i32 / 2, self.y + 15);
        target.available_monitors().any(|m| {
            let (at, size) = (m.position(), m.size());
            x >= at.x && x < at.x + size.width as i32 && y >= at.y && y < at.y + size.height as i32
        })
    }
}

fn background(theme: Theme) -> (u8, u8, u8, u8) {
    if theme == Theme::Dark { DARK } else { LIGHT }
}

/// Pages that open in the window; everything else goes to the browser.
fn is_ours(url: &str) -> bool {
    let rest = url.strip_prefix("http://localhost").or_else(|| url.strip_prefix("http://127.0.0.1"));
    rest.is_some_and(|r| r.is_empty() || r.starts_with([':', '/'])) || url.starts_with("about:") || url.starts_with("data:")
}

/// The page shown while there's no server to load one from.
fn notice(page: &Page) -> String {
    let (spin, title, text) = match page {
        Page::Trouble(text) => ("", "Mastarr Can't Start", text.as_str()),
        _ => (r#"<div class="spin"></div>"#, "Starting Mastarr", "The first start after an update can take a little longer."),
    };
    let text = text.replace('&', "&amp;").replace('<', "&lt;");
    format!(
        r#"<!doctype html><meta charset="utf-8"><title>Mastarr</title><style>
:root{{color-scheme:light dark}}
body{{margin:0;height:100vh;display:grid;place-items:center;font:15px/1.5 "Segoe UI Variable Text","Segoe UI",sans-serif;background:light-dark(#f5f5f7,#161617);color:light-dark(#1d1d1f,#f5f5f7)}}
main{{max-width:26rem;padding:2rem;text-align:center}}
h1{{margin:0 0 .4rem;font-size:1.25rem;font-weight:600}}
p{{margin:0;color:light-dark(#5f5f64,#a1a1a6)}}
.spin{{width:28px;height:28px;margin:0 auto 1.1rem;border-radius:50%;border:3px solid light-dark(#d2d2d7,#3a3a3c);border-top-color:light-dark(#1d1d1f,#f5f5f7);animation:s .9s linear infinite}}
@keyframes s{{to{{transform:rotate(1turn)}}}}
@media (prefers-reduced-motion:reduce){{.spin{{animation-duration:4s}}}}
</style><main>{spin}<h1>{title}</h1><p>{text}</p></main>"#
    )
}

#[cfg(test)]
mod tests {
    use super::is_ours;

    #[test]
    fn only_mastarrs_own_pages_open_in_the_window() {
        for url in ["http://localhost:5656/movies", "http://127.0.0.1:5656", "about:blank", "http://localhost/"] {
            assert!(is_ours(url), "{url}");
        }
        for url in ["https://www.themoviedb.org/", "http://localhost.example.com/", "http://127.0.0.1.example.com:5656/", "file:///C:/x"] {
            assert!(!is_ours(url), "{url}");
        }
    }
}

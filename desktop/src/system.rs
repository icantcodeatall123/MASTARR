//! What the app needs from Windows: one running copy, starting with Windows, notifications.

use std::ffi::OsStr;
use std::os::windows::ffi::OsStrExt;
use std::ptr::{null, null_mut};
use std::time::Duration;

use tauri_winrt_notification::{IconCrop, Toast};
use windows_sys::Win32::Foundation::{CloseHandle, GetLastError, ERROR_ALREADY_EXISTS, HANDLE, WAIT_OBJECT_0};
use windows_sys::Win32::System::Registry::{
    RegCloseKey, RegDeleteValueW, RegOpenKeyExW, RegQueryValueExW, RegSetValueExW, HKEY, HKEY_CURRENT_USER, KEY_READ, KEY_SET_VALUE, REG_SZ,
};
use windows_sys::Win32::System::Threading::{
    CreateEventW, CreateMutexW, GetCurrentProcess, OpenMutexW, SetEvent, SetProcessWorkingSetSize, WaitForMultipleObjects, INFINITE, SYNCHRONIZATION_SYNCHRONIZE,
};
use windows_sys::Win32::UI::Shell::{SetCurrentProcessExplicitAppUserModelID, ShellExecuteW};
use windows_sys::Win32::UI::WindowsAndMessaging::{AllowSetForegroundWindow, MessageBoxW, ASFW_ANY, MB_ICONERROR, SW_SHOWNORMAL};

/// The Start menu shortcut carries the same id (packaging/windows/mastarr.iss): notifications need it.
const APP_ID: &str = "Mastarr.Desktop";
/// Held while the app runs. The installer waits for it to go before it replaces files.
const RUNNING: &str = r"Local\MastarrDesktop";
const SHOW: &str = r"Local\MastarrDesktop.Show";
const QUIT: &str = r"Local\MastarrDesktop.Quit";
const RUN_KEY: &str = r"Software\Microsoft\Windows\CurrentVersion\Run";
const RUN_VALUE: &str = "Mastarr";

fn wide(text: impl AsRef<OsStr>) -> Vec<u16> {
    text.as_ref().encode_wide().chain([0]).collect()
}

#[derive(Debug, Clone, Copy)]
pub enum Signal {
    Show,
    Quit,
}

pub fn set_app_id() {
    unsafe { SetCurrentProcessExplicitAppUserModelID(wide(APP_ID).as_ptr()) };
}

/// Whether this is the only copy running. The handle is kept for as long as the app runs.
pub fn first_copy() -> bool {
    unsafe { !CreateMutexW(null(), 0, wide(RUNNING).as_ptr()).is_null() && GetLastError() != ERROR_ALREADY_EXISTS }
}

fn is_running() -> bool {
    let handle = unsafe { OpenMutexW(SYNCHRONIZATION_SYNCHRONIZE, 0, wide(RUNNING).as_ptr()) };
    if !handle.is_null() {
        unsafe { CloseHandle(handle) };
    }
    !handle.is_null()
}

fn event(name: &str) -> HANDLE {
    unsafe { CreateEventW(null(), 0, 0, wide(name).as_ptr()) }
}

/// Tell the copy that's running to show itself or quit.
pub fn signal(what: Signal) {
    let handle = event(match what {
        Signal::Show => SHOW,
        Signal::Quit => QUIT,
    });
    unsafe {
        AllowSetForegroundWindow(ASFW_ANY); // or the window opens behind the others
        SetEvent(handle);
        CloseHandle(handle);
    }
}

/// `--quit`: ask the running copy to quit and wait until it has.
pub fn quit_running() -> bool {
    if is_running() {
        signal(Signal::Quit);
    }
    for _ in 0..400 {
        if !is_running() {
            return true;
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    false
}

/// Passes on what other copies signal.
pub fn listen(tell: impl Fn(Signal) + Send + 'static) {
    let events = [event(SHOW) as usize, event(QUIT) as usize];
    std::thread::spawn(move || loop {
        let handles = events.map(|h| h as HANDLE);
        match unsafe { WaitForMultipleObjects(2, handles.as_ptr(), 0, INFINITE) } {
            WAIT_OBJECT_0 => tell(Signal::Show),
            n if n == WAIT_OBJECT_0 + 1 => tell(Signal::Quit),
            _ => return,
        }
    });
}

struct RunKey(HKEY);

impl RunKey {
    fn open(access: u32) -> Option<RunKey> {
        let mut key: HKEY = null_mut();
        (unsafe { RegOpenKeyExW(HKEY_CURRENT_USER, wide(RUN_KEY).as_ptr(), 0, access, &mut key) } == 0).then_some(RunKey(key))
    }
}

impl Drop for RunKey {
    fn drop(&mut self) {
        unsafe { RegCloseKey(self.0) };
    }
}

pub fn starts_with_windows() -> bool {
    RunKey::open(KEY_READ).is_some_and(|key| unsafe { RegQueryValueExW(key.0, wide(RUN_VALUE).as_ptr(), null(), null_mut(), null_mut(), null_mut()) } == 0)
}

pub fn start_with_windows(on: bool) {
    let Some(key) = RunKey::open(KEY_SET_VALUE) else { return };
    unsafe {
        if on {
            let Ok(exe) = std::env::current_exe() else { return };
            let command = wide(format!("\"{}\" --tray", exe.display()));
            RegSetValueExW(key.0, wide(RUN_VALUE).as_ptr(), 0, REG_SZ, command.as_ptr().cast(), (command.len() * 2) as u32);
        } else {
            RegDeleteValueW(key.0, wide(RUN_VALUE).as_ptr());
        }
    }
}

/// Opens a web page in the browser. Anything that isn't one is left alone.
pub fn open_in_browser(url: &str) {
    if url.starts_with("https://") || url.starts_with("http://") {
        unsafe { ShellExecuteW(null_mut(), wide("open").as_ptr(), wide(url).as_ptr(), null(), null(), SW_SHOWNORMAL) };
    }
}

/// A Windows notification; `button` and a click on it both call `clicked`.
pub fn notify(title: &str, text: &str, button: Option<&str>, clicked: impl Fn(bool) + Send + 'static) {
    let icon = std::env::current_exe().ok().and_then(|e| Some(e.parent()?.join("mastarr.png"))).filter(|p| p.exists());
    let mut toast = Toast::new(APP_ID).title(title).text1(text);
    if let Some(icon) = &icon {
        toast = toast.icon(icon, IconCrop::Square, "Mastarr");
    }
    if let Some(button) = button {
        toast = toast.add_button(button, "button");
    }
    let _ = toast
        .on_activated(move |action| {
            clicked(action.as_deref() == Some("button"));
            Ok(())
        })
        .show();
}

pub fn error_box(text: &str) {
    unsafe { MessageBoxW(null_mut(), wide(text).as_ptr(), wide("Mastarr").as_ptr(), MB_ICONERROR) };
}

/// Hands the app's unused memory back to Windows once its window is closed.
pub fn release_memory() {
    unsafe { SetProcessWorkingSetSize(GetCurrentProcess(), usize::MAX, usize::MAX) };
}

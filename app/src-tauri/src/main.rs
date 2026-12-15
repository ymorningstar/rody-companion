//! Rody's native shell.
//!
//! Owns everything Windows treats as latency: the transparent no-activate
//! overlay, per-pixel click-through, global hotkeys, low-level human-presence
//! hooks, tagged `SendInput` typing and a GDI pHash of the desktop. The daemon
//! (Engine B) owns models and state; the two meet over the authenticated bus.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod supervisor;

use std::sync::atomic::{AtomicBool, AtomicIsize, AtomicU64, Ordering};
use std::sync::Mutex;

use rody_engine::geometry::{HitRegions, Point, Rect};
use serde::{Deserialize, Serialize};
use tauri::{Emitter, Manager};

pub struct RuntimeState {
    pub supervisor: supervisor::DaemonSupervisor,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RegionDto {
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
}

static HIT_REGIONS: Mutex<Option<HitRegions>> = Mutex::new(None);
static YIELD_REQUESTED: AtomicBool = AtomicBool::new(false);
static LAST_YIELD_MS: AtomicU64 = AtomicU64::new(0);

#[tauri::command]
fn bus_credentials(state: tauri::State<'_, RuntimeState>) -> serde_json::Value {
    serde_json::json!({
        "url": state.supervisor.url,
        "token": state.supervisor.token,
    })
}

#[tauri::command]
async fn bootstrap_runtime(app: tauri::AppHandle) -> Result<serde_json::Value, String> {
    use std::process::Command;
    let local = std::env::var("LOCALAPPDATA").map_err(|_| "LOCALAPPDATA is missing")?;
    let base = std::path::PathBuf::from(local).join("Rody");
    let venv = base.join("venv");
    let (_, daemon_dir) = app.state::<RuntimeState>().supervisor.paths();
    let daemon = daemon_dir.clone();
    let _ = app.emit("rody://bootstrap", serde_json::json!({ "stage": "preparing", "percent": 5 }));
    tauri::async_runtime::spawn_blocking(move || -> Result<serde_json::Value, String> {
        let python = if venv.join("Scripts").join("python.exe").is_file() {
            venv.join("Scripts").join("python.exe")
        } else {
            std::path::PathBuf::from("python")
        };
        if !venv.join("Scripts").join("python.exe").is_file() {
            let status = Command::new(&python)
                .args(["-m", "venv"])
                .arg(&venv)
                .status()
                .map_err(|e| format!("could not create the local environment: {e}"))?;
            if !status.success() {
                return Err("creating the local environment failed".into());
            }
        }
        if daemon.join("rody").is_dir() {
            let pip = venv.join("Scripts").join("python.exe");
            let status = Command::new(&pip)
                .args(["-m", "pip", "install", "-q", "-e"])
                .arg(&daemon)
                .status()
                .map_err(|e| format!("could not install the local engine: {e}"))?;
            if !status.success() {
                return Err("installing the local engine failed".into());
            }
        }
        Ok(serde_json::json!({ "ready": true, "venv": venv.to_string_lossy() }))
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
fn quit_app(app: tauri::AppHandle, state: tauri::State<'_, RuntimeState>) {
    state.supervisor.stop();
    app.exit(0);
}

#[tauri::command]
fn set_hit_regions(regions: Vec<RegionDto>) {
    let mut guard = HIT_REGIONS.lock().unwrap();
    let hit = guard.get_or_insert_with(HitRegions::new);
    hit.set(regions.into_iter().map(|r| Rect::new(r.x, r.y, r.w, r.h)));
}

#[tauri::command]
fn take_yield() -> bool {
    YIELD_REQUESTED.swap(false, Ordering::SeqCst)
}

#[tauri::command]
fn last_yield_ms() -> u64 {
    LAST_YIELD_MS.load(Ordering::SeqCst)
}

#[tauri::command]
fn presence_enabled(enabled: bool) {
    #[cfg(windows)]
    platform::set_presence_enabled(enabled);
    #[cfg(not(windows))]
    let _ = enabled;
}

#[tauri::command]
async fn type_text(text: String, cps: u32) -> Result<u32, String> {
    #[cfg(windows)]
    {
        let units = platform::type_text_blocking(&text, cps.max(1));
        return units.map_err(|e| e.to_string());
    }
    #[cfg(not(windows))]
    {
        let _ = (text, cps);
        Err("typing is only implemented on Windows".into())
    }
}

#[tauri::command]
async fn capture_phash() -> Result<u64, String> {
    #[cfg(windows)]
    {
        return platform::capture_phash_blocking().map_err(|e| e.to_string());
    }
    #[cfg(not(windows))]
    {
        Err("capture is only implemented on Windows".into())
    }
}

#[tauri::command]
fn show_command_center(app: tauri::AppHandle) {
    if let Some(window) = app.get_webview_window("command") {
        let _ = window.show();
        let _ = window.set_focus();
    }
}

#[tauri::command]
fn hide_overlay(app: tauri::AppHandle) {
    if let Some(window) = app.get_webview_window("overlay") {
        let _ = window.hide();
    }
}

fn main() {
    let port: u16 = std::env::var("RODY_WS_PORT").ok().and_then(|p| p.parse().ok()).unwrap_or(7431);
    let builder = tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![
            bus_credentials,
            bootstrap_runtime,
            quit_app,
            set_hit_regions,
            take_yield,
            last_yield_ms,
            presence_enabled,
            type_text,
            capture_phash,
            show_command_center,
            hide_overlay
        ])
        .setup(move |app| {
            let supervisor = supervisor::DaemonSupervisor::new(port);
            let _ = supervisor.spawn();
            app.manage(RuntimeState { supervisor });
            let handle = app.handle().clone();
            std::thread::spawn(move || {
                loop {
                    std::thread::sleep(std::time::Duration::from_secs(4));
                    let state = handle.state::<RuntimeState>();
                    state.supervisor.ensure_running();
                }
            });
            #[cfg(windows)]
            {
                if let Some(window) = app.get_webview_window("overlay") {
                    platform::configure_overlay(&window)?;
                }
                platform::install_presence_hooks(app.handle().clone());
                platform::spawn_hotkey_thread(app.handle().clone());
            }
            build_tray(app)?;
            Ok(())
        });
    let app = builder
        .build(tauri::generate_context!())
        .expect("error while building Rody");
    app.run(|handle, event| {
        if let tauri::RunEvent::Exit = event {
            handle.state::<RuntimeState>().supervisor.stop();
        }
    });
}

fn build_tray(app: &tauri::App) -> tauri::Result<()> {
    use tauri::menu::{Menu, MenuItem};
    use tauri::tray::TrayIconBuilder;

    let open = MenuItem::with_id(app, "open", "افتح رودي", true, None::<&str>)?;
    let pause = MenuItem::with_id(app, "sleep", "وضع السبات", true, None::<&str>)?;
    let settings = MenuItem::with_id(app, "settings", "الإعدادات", true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", "قفل رودي", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&open, &pause, &settings, &quit])?;
    let mut builder = TrayIconBuilder::with_id("rody-tray")
        .tooltip("Rody — رودي")
        .menu(&menu)
        .show_menu_on_left_click(true)
        .on_menu_event(|app, event| match event.id.as_ref() {
            "quit" => {
                app.state::<RuntimeState>().supervisor.stop();
                app.exit(0);
            }
            other => {
                let _ = app.emit("rody://tray", serde_json::json!({ "action": other }));
            }
        });
    if let Some(icon) = app.default_window_icon().cloned() {
        builder = builder.icon(icon);
    }
    builder.build(app)?;
    Ok(())
}

#[cfg(windows)]
mod platform {
    use super::*;
    use raw_window_handle::{HasWindowHandle, RawWindowHandle};
    use windows_sys::Win32::Foundation::{HWND, LPARAM, LRESULT, WPARAM};
    use windows_sys::Win32::Graphics::Gdi::{
        CreateCompatibleBitmap, CreateCompatibleDC, DeleteDC, DeleteObject, GetDC, GetDIBits, ReleaseDC,
        SelectObject, SetStretchBltMode, StretchBlt, BITMAPINFO, BITMAPINFOHEADER, BI_RGB,
        DIB_RGB_COLORS, HALFTONE, HDC, SRCCOPY,
    };
    use windows_sys::Win32::UI::Input::KeyboardAndMouse::{
        RegisterHotKey, SendInput, INPUT, INPUT_0, INPUT_KEYBOARD, KEYBDINPUT, KEYEVENTF_KEYUP,
    };
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        CallNextHookEx, CallWindowProcW, DispatchMessageW, GetMessageW, GetSystemMetrics,
        GetWindowLongPtrW, KBDLLHOOKSTRUCT, MSG, MSLLHOOKSTRUCT, SetWindowLongPtrW,
        SetWindowsHookExW, TranslateMessage, UnhookWindowsHookEx, GWLP_WNDPROC, GWL_EXSTYLE,
        HTTRANSPARENT, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN, SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN,
        WH_KEYBOARD_LL, WH_MOUSE_LL, WM_HOTKEY, WM_KEYDOWN, WM_NCHITTEST, WM_SYSKEYDOWN,
        WS_EX_LAYERED, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TRANSPARENT,
    };
    use windows_sys::Win32::UI::WindowsAndMessaging::HTCLIENT;

    const RODY_TAG: u64 = 0x524F44_595F5359;
    static OLD_WNDPROC: AtomicIsize = AtomicIsize::new(0);
    static APP: Mutex<Option<tauri::AppHandle>> = Mutex::new(None);
    static DETECTOR: Mutex<Option<rody_engine::synthetic::HumanPresenceDetector>> = Mutex::new(None);

    fn hwnd_of(window: &tauri::WebviewWindow) -> Result<HWND, Box<dyn std::error::Error>> {
        let handle = window.window_handle()?;
        match handle.as_raw() {
            RawWindowHandle::Win32(win) => Ok(win.hwnd.get() as HWND),
            _ => Err("not a Win32 window".into()),
        }
    }

    pub fn configure_overlay(window: &tauri::WebviewWindow) -> Result<(), Box<dyn std::error::Error>> {
        let hwnd = hwnd_of(window)?;
        unsafe {
            let style = GetWindowLongPtrW(hwnd, GWL_EXSTYLE);
            let style = style
                | WS_EX_NOACTIVATE as isize
                | WS_EX_TOOLWINDOW as isize
                | WS_EX_LAYERED as isize
                | WS_EX_TRANSPARENT as isize;
            SetWindowLongPtrW(hwnd, GWL_EXSTYLE, style);
            let old = GetWindowLongPtrW(hwnd, GWLP_WNDPROC);
            OLD_WNDPROC.store(old, Ordering::SeqCst);
            SetWindowLongPtrW(hwnd, GWLP_WNDPROC, overlay_wndproc as isize);
        }
        // Default hit region: the orb at the dock (bottom-right), 96 px box.
        let mut guard = HIT_REGIONS.lock().unwrap();
        let regions = guard.get_or_insert_with(HitRegions::new);
        let scale = window.scale_factor().unwrap_or(1.0);
        let width = window.outer_size().map(|s| s.width as f64).unwrap_or(1920.0);
        let height = window.outer_size().map(|s| s.height as f64).unwrap_or(1080.0);
        let size = 96.0 * scale;
        regions.set([Rect::new(width - size - 16.0, height - size - 16.0, size, size)]);
        Ok(())
    }

    unsafe extern "system" fn overlay_wndproc(hwnd: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
        if msg == WM_NCHITTEST {
            let x = (lp as u32 & 0xFFFF) as u16 as i16 as f64;
            let y = ((lp as u32 >> 16) & 0xFFFF) as u16 as i16 as f64;
            let guard = HIT_REGIONS.lock().unwrap();
            if let Some(regions) = guard.as_ref() {
                return match regions.hit_test(Point::new(x, y)) {
                    rody_engine::geometry::HitResult::Capture => HTCLIENT as LRESULT,
                    rody_engine::geometry::HitResult::PassThrough => HTTRANSPARENT as LRESULT,
                };
            }
        }
        let old = OLD_WNDPROC.load(Ordering::SeqCst);
        if old == 0 {
            return 0;
        }
        let proc: unsafe extern "system" fn(HWND, u32, WPARAM, LPARAM) -> LRESULT = std::mem::transmute(old);
        CallWindowProcW(Some(proc), hwnd, msg, wp, lp)
    }

    // ── presence hooks ───────────────────────────────────────────────────
    pub fn install_presence_hooks(app: tauri::AppHandle) {
        *APP.lock().unwrap() = Some(app);
        *DETECTOR.lock().unwrap() = Some(rody_engine::synthetic::HumanPresenceDetector::new());
        std::thread::spawn(|| unsafe {
            let mouse = SetWindowsHookExW(WH_MOUSE_LL, Some(mouse_hook), std::ptr::null_mut(), 0);
            let keys = SetWindowsHookExW(WH_KEYBOARD_LL, Some(key_hook), std::ptr::null_mut(), 0);
            let mut msg: MSG = std::mem::zeroed();
            while GetMessageW(&mut msg, std::ptr::null_mut(), 0, 0) > 0 {
                TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
            if !mouse.is_null() {
                UnhookWindowsHookEx(mouse);
            }
            if !keys.is_null() {
                UnhookWindowsHookEx(keys);
            }
        });
    }

    pub fn set_presence_enabled(enabled: bool) {
        if let Some(detector) = DETECTOR.lock().unwrap().as_mut() {
            detector.set_enabled(enabled);
        }
        if !enabled {
            YIELD_REQUESTED.store(false, Ordering::SeqCst);
        }
    }

    fn tick(ev: rody_engine::synthetic::RawInputEvent) {
        let trigger = {
            let mut guard = DETECTOR.lock().unwrap();
            guard.as_mut().and_then(|detector| detector.observe(ev))
        };
        if let Some(trigger) = trigger {
            YIELD_REQUESTED.store(true, Ordering::SeqCst);
            LAST_YIELD_MS.store(trigger.at_ms, Ordering::SeqCst);
            if let Some(app) = APP.lock().unwrap().as_ref() {
                let reason = match trigger.reason {
                    rody_engine::synthetic::YieldReason::MouseMovement => "mouse_movement",
                    rody_engine::synthetic::YieldReason::KeyStroke => "key_stroke",
                };
                let _ = app.emit(
                    "rody://yield",
                    serde_json::json!({
                        "reason": reason,
                        "displacement_px": trigger.displacement_px,
                        "at_ms": trigger.at_ms,
                    }),
                );
            }
        }
    }

    unsafe extern "system" fn mouse_hook(code: i32, wp: WPARAM, lp: LPARAM) -> LRESULT {
        if code >= 0 {
            let info = &*(lp as *const MSLLHOOKSTRUCT);
            let ev = rody_engine::synthetic::RawInputEvent {
                kind: rody_engine::synthetic::RawEventKind::MouseMove {
                    x: info.pt.x as f64,
                    y: info.pt.y as f64,
                },
                extra_info: info.dwExtraInfo as u64,
                at_ms: now_ms(),
            };
            tick(ev);
        }
        CallNextHookEx(std::ptr::null_mut(), code, wp, lp)
    }

    unsafe extern "system" fn key_hook(code: i32, wp: WPARAM, lp: LPARAM) -> LRESULT {
        let message = wp as u32;
        if code >= 0 && (message == WM_KEYDOWN || message == WM_SYSKEYDOWN) {
            let info = &*(lp as *const KBDLLHOOKSTRUCT);
            let ev = rody_engine::synthetic::RawInputEvent {
                kind: rody_engine::synthetic::RawEventKind::KeyDown {
                    vk: info.vkCode as u16,
                },
                extra_info: info.dwExtraInfo as u64,
                at_ms: now_ms(),
            };
            tick(ev);
        }
        CallNextHookEx(std::ptr::null_mut(), code, wp, lp)
    }

    // ── hotkeys ──────────────────────────────────────────────────────────
    pub fn spawn_hotkey_thread(app: tauri::AppHandle) {
        std::thread::spawn(move || unsafe {
            let bindings = rody_engine::hotkeys::DefaultBindings::default();
            for (id, hotkey, _name) in bindings.as_list() {
                RegisterHotKey(std::ptr::null_mut(), id, hotkey.mods as u32, hotkey.vk as u32);
            }
            let mut msg: MSG = std::mem::zeroed();
            while GetMessageW(&mut msg, std::ptr::null_mut(), 0, 0) > 0 {
                if msg.message == WM_HOTKEY {
                    let id = msg.wParam as i32;
                    let name = bindings
                        .as_list()
                        .iter()
                        .find(|(binding_id, _, _)| *binding_id == id)
                        .map(|(_, _, name)| *name)
                        .unwrap_or("unknown");
                    let _ = app.emit("rody://hotkey", serde_json::json!({ "id": id, "name": name }));
                }
            }
        });
    }

    // ── typing ───────────────────────────────────────────────────────────
    pub fn type_text_blocking(text: &str, cps: u32) -> Result<u32, String> {
        let plan = rody_engine::typing::plan_typing(text, cps);
        let mut sent = 0u32;
        for batch in &plan.batches {
            for event in batch {
                let mut input: INPUT = unsafe { std::mem::zeroed() };
                input.r#type = INPUT_KEYBOARD;
                input.Anonymous = INPUT_0 {
                    ki: KEYBDINPUT {
                        wVk: event.vk,
                        wScan: event.scan,
                        dwFlags: event.flags,
                        time: 0,
                        dwExtraInfo: RODY_TAG as usize,
                    },
                };
                let mut keyup = input;
                unsafe {
                    keyup.Anonymous.ki.dwFlags |= KEYEVENTF_KEYUP;
                }
                let pair = [input, keyup];
                let result = unsafe {
                    SendInput(pair.len() as u32, pair.as_ptr(), std::mem::size_of::<INPUT>() as i32)
                };
                if result == 0 {
                    return Err("SendInput was blocked".into());
                }
                sent += 1;
            }
            std::thread::sleep(std::time::Duration::from_millis(4));
        }
        Ok(sent)
    }

    // ── capture ──────────────────────────────────────────────────────────
    pub fn capture_phash_blocking() -> Result<u64, String> {
        unsafe {
            let vx = GetSystemMetrics(SM_XVIRTUALSCREEN);
            let vy = GetSystemMetrics(SM_YVIRTUALSCREEN);
            let vw = GetSystemMetrics(SM_CXVIRTUALSCREEN).max(1);
            let vh = GetSystemMetrics(SM_CYVIRTUALSCREEN).max(1);
            let screen = GetDC(std::ptr::null_mut());
            if screen.is_null() {
                return Err("GetDC failed".into());
            }
            let mem = CreateCompatibleDC(screen);
            let small: HDC = CreateCompatibleDC(screen);
            let bitmap = CreateCompatibleBitmap(screen, 90, 80);
            let previous = SelectObject(small, bitmap);
            SetStretchBltMode(small, HALFTONE);
            let ok = StretchBlt(small, 0, 0, 90, 80, screen, vx, vy, vw, vh, SRCCOPY);
            let mut info: BITMAPINFO = std::mem::zeroed();
            info.bmiHeader.biSize = std::mem::size_of::<BITMAPINFOHEADER>() as u32;
            info.bmiHeader.biWidth = 90;
            info.bmiHeader.biHeight = -80;
            info.bmiHeader.biPlanes = 1;
            info.bmiHeader.biBitCount = 32;
            info.bmiHeader.biCompression = BI_RGB;
            let mut pixels = vec![0u8; 90 * 80 * 4];
            let lines = GetDIBits(
                small,
                bitmap,
                0,
                80,
                pixels.as_mut_ptr() as *mut _,
                &mut info,
                DIB_RGB_COLORS,
            );
            SelectObject(small, previous);
            DeleteObject(bitmap);
            DeleteDC(small);
            DeleteDC(mem);
            ReleaseDC(std::ptr::null_mut(), screen);
            if ok == 0 || lines == 0 {
                return Err("capture failed".into());
            }
            let gray: Vec<u8> = pixels
                .chunks_exact(4)
                .map(|px| ((px[0] as u32 + px[1] as u32 + px[2] as u32) / 3) as u8)
                .collect();
            Ok(rody_engine::capture::dhash64(&gray, 90, 80))
        }
    }

    fn now_ms() -> u64 {
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_millis() as u64)
            .unwrap_or(0)
    }
}

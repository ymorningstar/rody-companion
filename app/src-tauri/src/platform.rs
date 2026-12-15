//! Tagged Win32 computer-use actions.
//!
//! Every synthetic event carries `RODY_TAG` in `dwExtraInfo`, so the presence
//! hooks can tell Rody's own input from the human's and automatically yield.
//! Coordinates are physical pixels in the virtual desktop and are mapped with
//! the engine's tested geometry (`to_sendinput_absolute`).
//!
//! Screenshots are captured with GDI, encoded as PNG and returned as base64.
//! Blindfold classification stays in the daemon: the shell captures, the
//! daemon decides whether a capture was allowed.

use serde_json::{json, Value};

/// `dwExtraInfo` marker for every synthetic event Rody sends.
pub const RODY_TAG: usize = 0x524F44_595F5359;

#[cfg(target_os = "windows")]
pub use imp::{
    capture_full_screen, capture_phash_blocking, capture_region, configure_overlay,
    configure_process, focus_window, get_active_window, install_presence_hooks, last_yield_ms,
    mouse_click, mouse_drag, mouse_move, mouse_scroll, open_app, press_hotkey,
    set_hit_regions, set_presence_enabled, spawn_hotkey_thread, take_yield, type_text_blocking,
};

#[cfg(not(target_os = "windows"))]
mod stub {
    use super::Value;
    fn unsupported() -> Result<Value, String> {
        Err("native actions are only implemented on Windows".into())
    }
    pub fn configure_process() {}
    pub fn configure_overlay(_: &tauri::WebviewWindow) -> Result<(), Box<dyn std::error::Error>> {
        Ok(())
    }
    pub fn install_presence_hooks(_: tauri::AppHandle) {}
    pub fn set_presence_enabled(_: bool) {}
    pub fn set_hit_regions(_: Vec<rody_engine::geometry::Rect>) {}
    pub fn take_yield() -> bool {
        false
    }
    pub fn last_yield_ms() -> u64 {
        0
    }
    pub fn spawn_hotkey_thread(_: tauri::AppHandle) {}
    pub fn type_text_blocking(_: &str, _: u32) -> Result<u32, String> {
        Err("typing is only implemented on Windows".into())
    }
    pub fn capture_phash_blocking() -> Result<u64, String> {
        Err("capture is only implemented on Windows".into())
    }
    pub fn mouse_move(_: f64, _: f64) -> Result<Value, String> {
        unsupported()
    }
    pub fn mouse_click(_: f64, _: f64, _: &str, _: bool) -> Result<Value, String> {
        unsupported()
    }
    pub fn mouse_drag(_: f64, _: f64, _: f64, _: f64) -> Result<Value, String> {
        unsupported()
    }
    pub fn mouse_scroll(_: Option<f64>, _: Option<f64>, _: i32) -> Result<Value, String> {
        unsupported()
    }
    pub fn press_hotkey(_: &str) -> Result<Value, String> {
        unsupported()
    }
    pub fn focus_window(_: &str) -> Result<Value, String> {
        unsupported()
    }
    pub fn open_app(_: &str) -> Result<Value, String> {
        unsupported()
    }
    pub fn get_active_window() -> Result<Value, String> {
        unsupported()
    }
    pub fn capture_region(_: f64, _: f64, _: f64, _: f64, _: bool) -> Result<Value, String> {
        unsupported()
    }
    pub fn capture_full_screen() -> Result<Value, String> {
        unsupported()
    }
}
#[cfg(not(target_os = "windows"))]
pub use stub::*;

#[cfg(target_os = "windows")]
mod imp {
    use super::{json, Value, RODY_TAG};
    use tauri::Emitter;
    use base64::Engine;
    use rody_engine::geometry::{to_sendinput_absolute, VirtualPoint};
    use std::sync::atomic::{AtomicBool, AtomicIsize, AtomicU64, Ordering};
    use std::sync::Mutex;
    use windows_sys::Win32::Foundation::{HWND, LPARAM, LRESULT, WPARAM};
    use windows_sys::Win32::Graphics::Gdi::{
        BitBlt, CreateCompatibleBitmap, CreateCompatibleDC, DeleteDC, DeleteObject, GetDC,
        GetDIBits, ReleaseDC, SelectObject, BITMAPINFO, BITMAPINFOHEADER, BI_RGB, DIB_RGB_COLORS,
        HDC, SRCCOPY,
    };
    use windows_sys::Win32::System::Threading::{
        GetCurrentThreadId, OpenProcess, QueryFullProcessImageNameW, PROCESS_QUERY_LIMITED_INFORMATION,
    };
    use windows_sys::Win32::UI::HiDpi::{
        SetProcessDpiAwarenessContext, DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2,
    };
    use windows_sys::Win32::UI::Input::KeyboardAndMouse::{
        RegisterHotKey, SendInput, UnregisterHotKey, INPUT, INPUT_0, INPUT_KEYBOARD, INPUT_MOUSE,
        KEYBDINPUT, KEYEVENTF_KEYUP, MOUSEEVENTF_ABSOLUTE, MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, MOUSEEVENTF_RIGHTDOWN,
        MOUSEEVENTF_RIGHTUP, MOUSEEVENTF_VIRTUALDESK, MOUSEEVENTF_WHEEL, MOUSEINPUT, VK_BACK,
        VK_CONTROL, VK_DELETE, VK_DOWN, VK_END, VK_ESCAPE, VK_F1, VK_HOME, VK_INSERT, VK_LEFT,
        VK_LWIN, VK_MENU, VK_NEXT, VK_PRIOR, VK_RETURN, VK_RIGHT, VK_SHIFT, VK_SNAPSHOT, VK_SPACE,
        VK_TAB, VK_UP,
    };
    use windows_sys::Win32::UI::Shell::ShellExecuteW;
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        CallNextHookEx, CallWindowProcW, DispatchMessageW, EnumWindows, GetForegroundWindow,
        GetMessageW, GetSystemMetrics, GetWindowLongPtrW, GetWindowTextLengthW, GetWindowTextW,
        GetWindowThreadProcessId, IsWindowVisible, PostThreadMessageW,
        SetForegroundWindow, SetWindowLongPtrW, SetWindowsHookExW, ShowWindow, TranslateMessage,
        UnhookWindowsHookEx, GWLP_WNDPROC, GWL_EXSTYLE, HTCLIENT, HTTRANSPARENT,
        KBDLLHOOKSTRUCT, MSG, MSLLHOOKSTRUCT, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN,
        SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SW_RESTORE, SW_SHOWNORMAL, WH_KEYBOARD_LL,
        WH_MOUSE_LL, WM_APP, WM_HOTKEY, WM_KEYDOWN, WM_NCHITTEST, WM_SYSKEYDOWN, WS_EX_LAYERED,
        WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TRANSPARENT,
    };

    static OLD_WNDPROC: AtomicIsize = AtomicIsize::new(0);
    static APP: Mutex<Option<tauri::AppHandle>> = Mutex::new(None);
    static DETECTOR: Mutex<Option<rody_engine::synthetic::HumanPresenceDetector>> = Mutex::new(None);
    static HIT_REGIONS: Mutex<Option<rody_engine::geometry::HitRegions>> = Mutex::new(None);
    static YIELD_REQUESTED: AtomicBool = AtomicBool::new(false);
    static LAST_YIELD_MS: AtomicU64 = AtomicU64::new(0);
    static HOTKEY_THREAD: Mutex<u32> = Mutex::new(0);
    static HOTKEY_SPECS: Mutex<Vec<(i32, String)>> = Mutex::new(Vec::new());

    pub const REBIND_MESSAGE: u32 = WM_APP + 10;

    pub fn configure_process() {
        // Per-Monitor DPI v2: UIA rects, capture and SendInput all share
        // physical pixels; without this the cursor lands on the wrong control.
        unsafe {
            SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
        }
    }

    fn now_ms() -> u64 {
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_millis() as u64)
            .unwrap_or(0)
    }

    fn virtual_bounds() -> rody_engine::geometry::Rect {
        unsafe {
            rody_engine::geometry::Rect::new(
                GetSystemMetrics(SM_XVIRTUALSCREEN) as f64,
                GetSystemMetrics(SM_YVIRTUALSCREEN) as f64,
                GetSystemMetrics(SM_CXVIRTUALSCREEN).max(1) as f64,
                GetSystemMetrics(SM_CYVIRTUALSCREEN).max(1) as f64,
            )
        }
    }

    fn move_to(x: f64, y: f64) -> Result<(), String> {
        let bounds = virtual_bounds();
        let (ax, ay) = to_sendinput_absolute(VirtualPoint { x, y }, bounds);
        let mut input: INPUT = unsafe { std::mem::zeroed() };
        input.r#type = INPUT_MOUSE;
        input.Anonymous = INPUT_0 {
            mi: MOUSEINPUT {
                dx: ax as i32,
                dy: ay as i32,
                mouseData: 0,
                dwFlags: MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                time: 0,
                dwExtraInfo: RODY_TAG,
            },
        };
        let sent = unsafe { SendInput(1, &input, std::mem::size_of::<INPUT>() as i32) };
        if sent == 0 {
            return Err("SendInput(mouse move) was blocked".into());
        }
        Ok(())
    }

    fn mouse_flags(flags: u32) -> Result<(), String> {
        let mut input: INPUT = unsafe { std::mem::zeroed() };
        input.r#type = INPUT_MOUSE;
        input.Anonymous = INPUT_0 {
            mi: MOUSEINPUT {
                dx: 0,
                dy: 0,
                mouseData: 0,
                dwFlags: flags,
                time: 0,
                dwExtraInfo: RODY_TAG,
            },
        };
        let sent = unsafe { SendInput(1, &input, std::mem::size_of::<INPUT>() as i32) };
        if sent == 0 {
            return Err("SendInput(mouse button) was blocked".into());
        }
        Ok(())
    }

    pub fn mouse_move(x: f64, y: f64) -> Result<Value, String> {
        move_to(x, y)?;
        Ok(json!({"moved": [x, y]}))
    }

    pub fn mouse_click(x: f64, y: f64, button: &str, double: bool) -> Result<Value, String> {
        move_to(x, y)?;
        std::thread::sleep(std::time::Duration::from_millis(25));
        let (down, up) = if button.eq_ignore_ascii_case("right") {
            (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP)
        } else {
            (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP)
        };
        let clicks = if double { 2 } else { 1 };
        for index in 0..clicks {
            mouse_flags(down)?;
            std::thread::sleep(std::time::Duration::from_millis(18));
            mouse_flags(up)?;
            if index + 1 < clicks {
                std::thread::sleep(std::time::Duration::from_millis(80));
            }
        }
        Ok(json!({"clicked": [x, y], "button": button, "double": double}))
    }

    pub fn mouse_drag(x1: f64, y1: f64, x2: f64, y2: f64) -> Result<Value, String> {
        move_to(x1, y1)?;
        std::thread::sleep(std::time::Duration::from_millis(30));
        mouse_flags(MOUSEEVENTF_LEFTDOWN)?;
        for step in 1..=16 {
            let t = step as f64 / 16.0;
            move_to(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t)?;
            std::thread::sleep(std::time::Duration::from_millis(12));
        }
        mouse_flags(MOUSEEVENTF_LEFTUP)?;
        Ok(json!({"dragged": [[x1, y1], [x2, y2]]}))
    }

    pub fn mouse_scroll(x: Option<f64>, y: Option<f64>, delta_y: i32) -> Result<Value, String> {
        match (x, y) {
            (Some(x), Some(y)) => move_to(x, y)?,
            _ => {}
        }
        let mut input: INPUT = unsafe { std::mem::zeroed() };
        input.r#type = INPUT_MOUSE;
        input.Anonymous = INPUT_0 {
            mi: MOUSEINPUT {
                dx: 0,
                dy: 0,
                mouseData: delta_y as u32,
                dwFlags: MOUSEEVENTF_WHEEL,
                time: 0,
                dwExtraInfo: RODY_TAG,
            },
        };
        let sent = unsafe { SendInput(1, &input, std::mem::size_of::<INPUT>() as i32) };
        if sent == 0 {
            return Err("SendInput(wheel) was blocked".into());
        }
        Ok(json!({"scrolled": delta_y}))
    }

    fn key_code(name: &str) -> Option<u16> {
        let lower = name.trim().to_ascii_lowercase();
        if lower.len() == 1 {
            let ch = lower.chars().next()?;
            if ch.is_ascii_alphabetic() {
                return Some(ch.to_ascii_uppercase() as u16);
            }
            if ch.is_ascii_digit() {
                return Some(ch as u16);
            }
        }
        Some(match lower.as_str() {
            "enter" | "return" => VK_RETURN,
            "tab" => VK_TAB,
            "esc" | "escape" => VK_ESCAPE,
            "space" => VK_SPACE,
            "backspace" => VK_BACK,
            "delete" | "del" => VK_DELETE,
            "insert" | "ins" => VK_INSERT,
            "home" => VK_HOME,
            "end" => VK_END,
            "pageup" | "pgup" => VK_PRIOR,
            "pagedown" | "pgdn" => VK_NEXT,
            "up" => VK_UP,
            "down" => VK_DOWN,
            "left" => VK_LEFT,
            "right" => VK_RIGHT,
            "printscreen" | "prtsc" => VK_SNAPSHOT,
            "win" | "meta" | "super" => VK_LWIN,
            name if name.starts_with('f') => {
                let number: u16 = name[1..].parse().ok()?;
                if !(1..=24).contains(&number) {
                    return None;
                }
                VK_F1 + (number - 1)
            }
            _ => return None,
        })
    }

    fn key_input(vk: u16, up: bool) -> INPUT {
        let mut input: INPUT = unsafe { std::mem::zeroed() };
        input.r#type = INPUT_KEYBOARD;
        input.Anonymous = INPUT_0 {
            ki: KEYBDINPUT {
                wVk: vk,
                wScan: 0,
                dwFlags: if up { KEYEVENTF_KEYUP } else { 0 },
                time: 0,
                dwExtraInfo: RODY_TAG,
            },
        };
        input
    }

    pub fn press_hotkey(keys: &str) -> Result<Value, String> {
        let chord = keys.trim();
        if chord.is_empty() {
            return Err("press_hotkey needs keys".into());
        }
        let mut modifiers: Vec<u16> = Vec::new();
        let mut key: Option<u16> = None;
        if chord.eq_ignore_ascii_case("win") || chord.eq_ignore_ascii_case("meta") {
            key = Some(VK_LWIN);
        }
        for token in chord.split('+') {
            let lower = token.trim().to_ascii_lowercase();
            match lower.as_str() {
                _ if key.is_some() && matches!(lower.as_str(), "win" | "meta" | "super") => {}
                "ctrl" | "control" => modifiers.push(VK_CONTROL),
                "shift" => modifiers.push(VK_SHIFT),
                "alt" => modifiers.push(VK_MENU),
                "win" | "meta" | "super" => modifiers.push(VK_LWIN),
                other => {
                    if key.is_some() {
                        return Err(format!("too many keys in chord {chord:?}"));
                    }
                    key = Some(key_code(other).ok_or_else(|| format!("unknown key {other:?}"))?);
                }
            }
        }
        let key = key.ok_or_else(|| "chord has no key".to_string())?;
        let mut events: Vec<INPUT> = modifiers.iter().map(|vk| key_input(*vk, false)).collect();
        events.push(key_input(key, false));
        events.push(key_input(key, true));
        events.extend(modifiers.iter().rev().map(|vk| key_input(*vk, true)));
        let sent = unsafe { SendInput(events.len() as u32, events.as_ptr(), std::mem::size_of::<INPUT>() as i32) };
        if sent == 0 {
            return Err("SendInput(hotkey) was blocked".into());
        }
        Ok(json!({"keys": chord}))
    }

    // ── windows ──────────────────────────────────────────────────────────
    fn window_title(hwnd: HWND) -> String {
        unsafe {
            let length = GetWindowTextLengthW(hwnd);
            if length <= 0 {
                return String::new();
            }
            let mut buffer = vec![0u16; length as usize + 1];
            let written = GetWindowTextW(hwnd, buffer.as_mut_ptr(), buffer.len() as i32);
            String::from_utf16_lossy(&buffer[..written.max(0) as usize])
        }
    }

    fn window_process(hwnd: HWND) -> String {
        unsafe {
            let mut pid: u32 = 0;
            GetWindowThreadProcessId(hwnd, &mut pid);
            if pid == 0 {
                return String::new();
            }
            let process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
            if process.is_null() {
                return String::new();
            }
            let mut buffer = vec![0u16; 1024];
            let mut size = buffer.len() as u32;
            let ok = QueryFullProcessImageNameW(process, 0, buffer.as_mut_ptr(), &mut size);
            windows_sys::Win32::Foundation::CloseHandle(process);
            if ok == 0 {
                return String::new();
            }
            let path = String::from_utf16_lossy(&buffer[..size as usize]);
            path.rsplit(['\\', '/']).next().unwrap_or(&path).to_string()
        }
    }

    pub fn get_active_window() -> Result<Value, String> {
        unsafe {
            let hwnd = GetForegroundWindow();
            if hwnd.is_null() {
                return Ok(json!({"title": "", "process": "", "hwnd": 0}));
            }
            Ok(json!({
                "title": window_title(hwnd),
                "process": window_process(hwnd),
                "hwnd": hwnd as usize,
                "at_ms": now_ms(),
            }))
        }
    }

    struct FindContext<'a> {
        needle: &'a str,
        found: Option<HWND>,
    }

    unsafe extern "system" fn enum_cb(hwnd: HWND, lparam: LPARAM) -> i32 {
        let context = &mut *(lparam as *mut FindContext);
        if IsWindowVisible(hwnd) == 0 {
            return 1;
        }
        let title = window_title(hwnd).to_ascii_lowercase();
        let process = window_process(hwnd).to_ascii_lowercase();
        let needle = context.needle.to_ascii_lowercase();
        if (!title.is_empty() && title.contains(&needle)) || (!process.is_empty() && process.contains(&needle)) {
            context.found = Some(hwnd);
            return 0; // stop enumeration
        }
        1
    }

    pub fn focus_window(needle: &str) -> Result<Value, String> {
        if needle.trim().is_empty() {
            return Err("focus_window needs a title or process".into());
        }
        let mut context = FindContext { needle, found: None };
        unsafe {
            EnumWindows(Some(enum_cb), &mut context as *mut FindContext as LPARAM);
            match context.found {
                Some(hwnd) => {
                    ShowWindow(hwnd, SW_RESTORE);
                    SetForegroundWindow(hwnd);
                    Ok(json!({"focused": window_title(hwnd), "hwnd": hwnd as usize}))
                }
                None => Err(format!("no visible window matches {needle:?}")),
            }
        }
    }

    pub fn open_app(target: &str) -> Result<Value, String> {
        let value: Vec<u16> = target.encode_utf16().chain(std::iter::once(0)).collect();
        let verb: Vec<u16> = "open".encode_utf16().chain(std::iter::once(0)).collect();
        unsafe {
            let result = ShellExecuteW(
                std::ptr::null_mut(),
                verb.as_ptr(),
                value.as_ptr(),
                std::ptr::null(),
                std::ptr::null(),
                SW_SHOWNORMAL,
            );
            if result as isize <= 32 {
                std::process::Command::new("cmd")
                    .args(["/C", "start", "", target])
                    .spawn()
                    .map_err(|e| format!("could not open {target:?}: {e}"))?;
            }
        }
        Ok(json!({"opened": target}))
    }

    // ── capture ──────────────────────────────────────────────────────────
    fn capture_rgba(x: i32, y: i32, width: i32, height: i32) -> Result<(Vec<u8>, u32, u32), String> {
        if width <= 0 || height <= 0 {
            return Err("capture region is empty".into());
        }
        unsafe {
            let screen: HDC = GetDC(std::ptr::null_mut());
            if screen.is_null() {
                return Err("GetDC failed".into());
            }
            let mem = CreateCompatibleDC(screen);
            let bitmap = CreateCompatibleBitmap(screen, width, height);
            let previous = SelectObject(mem, bitmap);
            let copied = BitBlt(mem, 0, 0, width, height, screen, x, y, SRCCOPY);
            let mut info: BITMAPINFO = std::mem::zeroed();
            info.bmiHeader.biSize = std::mem::size_of::<BITMAPINFOHEADER>() as u32;
            info.bmiHeader.biWidth = width;
            info.bmiHeader.biHeight = -height; // top-down
            info.bmiHeader.biPlanes = 1;
            info.bmiHeader.biBitCount = 32;
            info.bmiHeader.biCompression = BI_RGB;
            let mut pixels = vec![0u8; (width * height * 4) as usize];
            let lines = GetDIBits(
                mem,
                bitmap,
                0,
                height as u32,
                pixels.as_mut_ptr() as *mut _,
                &mut info,
                DIB_RGB_COLORS,
            );
            SelectObject(mem, previous);
            DeleteObject(bitmap);
            DeleteDC(mem);
            ReleaseDC(std::ptr::null_mut(), screen);
            if copied == 0 || lines == 0 {
                return Err("screen capture failed".into());
            }
            // BGRA -> RGBA, forcing opaque alpha (some DWM paths emit 0).
            for chunk in pixels.chunks_exact_mut(4) {
                chunk.swap(0, 2);
                chunk[3] = 255;
            }
            Ok((pixels, width as u32, height as u32))
        }
    }

    fn encode_png(rgba: &[u8], width: u32, height: u32) -> Result<Vec<u8>, String> {
        let mut output = Vec::new();
        {
            let mut encoder = png::Encoder::new(&mut output, width, height);
            encoder.set_color(png::ColorType::Rgba);
            encoder.set_depth(png::BitDepth::Eight);
            let mut writer = encoder.write_header().map_err(|e| e.to_string())?;
            writer.write_image_data(rgba).map_err(|e| e.to_string())?;
        }
        Ok(output)
    }

    fn capture_payload(rgba: Vec<u8>, width: u32, height: u32) -> Result<Value, String> {
        let png_bytes = encode_png(&rgba, width, height)?;
        let encoded = base64::engine::general_purpose::STANDARD.encode(png_bytes);
        Ok(json!({"image": encoded, "width": width, "height": height, "mime": "image/png"}))
    }

    pub fn capture_region(x: f64, y: f64, w: f64, h: f64, normalized: bool) -> Result<Value, String> {
        let bounds = virtual_bounds();
        let (x, y, w, h) = if normalized {
            (
                bounds.x + x * bounds.w,
                bounds.y + y * bounds.h,
                (w * bounds.w).max(1.0),
                (h * bounds.h).max(1.0),
            )
        } else {
            (x, y, w.max(1.0), h.max(1.0))
        };
        let (rgba, width, height) = capture_rgba(x as i32, y as i32, w as i32, h as i32)?;
        capture_payload(rgba, width, height)
    }

    pub fn capture_full_screen() -> Result<Value, String> {
        let bounds = virtual_bounds();
        let (rgba, width, height) = capture_rgba(bounds.x as i32, bounds.y as i32, bounds.w as i32, bounds.h as i32)?;
        capture_payload(rgba, width, height)
    }

    pub fn capture_phash_blocking() -> Result<u64, String> {
        let bounds = virtual_bounds();
        unsafe {
            let screen = GetDC(std::ptr::null_mut());
            if screen.is_null() {
                return Err("GetDC failed".into());
            }
            let mem = CreateCompatibleDC(screen);
            let small = CreateCompatibleDC(screen);
            let bitmap = CreateCompatibleBitmap(screen, 90, 80);
            let previous = SelectObject(small, bitmap);
            let ok = BitBlt(small, 0, 0, 90, 80, screen, bounds.x as i32, bounds.y as i32, SRCCOPY);
            let mut info: BITMAPINFO = std::mem::zeroed();
            info.bmiHeader.biSize = std::mem::size_of::<BITMAPINFOHEADER>() as u32;
            info.bmiHeader.biWidth = 90;
            info.bmiHeader.biHeight = -80;
            info.bmiHeader.biPlanes = 1;
            info.bmiHeader.biBitCount = 32;
            info.bmiHeader.biCompression = BI_RGB;
            let mut pixels = vec![0u8; 90 * 80 * 4];
            let lines = GetDIBits(small, bitmap, 0, 80, pixels.as_mut_ptr() as *mut _, &mut info, DIB_RGB_COLORS);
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
                        dwExtraInfo: RODY_TAG,
                    },
                };
                let mut keyup = input;
                // SAFETY: `keyup` was initialised as a keyboard INPUT above, so the
                // union's `ki` field is valid; we only flip the key-up flag.
                unsafe {
                    keyup.Anonymous.ki.dwFlags |= KEYEVENTF_KEYUP;
                }
                let pair = [input, keyup];
                let result = unsafe { SendInput(pair.len() as u32, pair.as_ptr(), std::mem::size_of::<INPUT>() as i32) };
                if result == 0 {
                    return Err("SendInput was blocked".into());
                }
                sent += 1;
            }
            std::thread::sleep(std::time::Duration::from_millis(4));
        }
        Ok(sent)
    }

    // ── overlay & presence ───────────────────────────────────────────────
    fn hwnd_of(window: &tauri::WebviewWindow) -> Result<HWND, Box<dyn std::error::Error>> {
        use raw_window_handle::{HasWindowHandle, RawWindowHandle};
        let handle = window.window_handle()?;
        match handle.as_raw() {
            RawWindowHandle::Win32(win) => Ok(win.hwnd.get() as HWND),
            _ => Err("not a Win32 window".into()),
        }
    }

    pub fn configure_overlay(window: &tauri::WebviewWindow) -> Result<(), Box<dyn std::error::Error>> {
        let hwnd = hwnd_of(window)?;
        unsafe {
            let style = GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
                | WS_EX_NOACTIVATE as isize
                | WS_EX_TOOLWINDOW as isize
                | WS_EX_LAYERED as isize
                | WS_EX_TRANSPARENT as isize;
            SetWindowLongPtrW(hwnd, GWL_EXSTYLE, style);
            let old = GetWindowLongPtrW(hwnd, GWLP_WNDPROC);
            OLD_WNDPROC.store(old, Ordering::SeqCst);
            SetWindowLongPtrW(hwnd, GWLP_WNDPROC, overlay_wndproc as *const () as isize);
        }
        let mut guard = HIT_REGIONS.lock().unwrap();
        let regions = guard.get_or_insert_with(rody_engine::geometry::HitRegions::new);
        let scale = window.scale_factor().unwrap_or(1.0);
        let width = window.outer_size().map(|s| s.width as f64).unwrap_or(1920.0);
        let height = window.outer_size().map(|s| s.height as f64).unwrap_or(1080.0);
        let size = 96.0 * scale;
        regions.set([rody_engine::geometry::Rect::new(width - size - 16.0, height - size - 16.0, size, size)]);
        Ok(())
    }

    unsafe extern "system" fn overlay_wndproc(hwnd: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
        if msg == WM_NCHITTEST {
            let x = (lp as u32 & 0xFFFF) as u16 as i16 as f64;
            let y = ((lp as u32 >> 16) & 0xFFFF) as u16 as i16 as f64;
            let guard = HIT_REGIONS.lock().unwrap();
            if let Some(regions) = guard.as_ref() {
                return match regions.hit_test(rody_engine::geometry::Point::new(x, y)) {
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

    pub fn set_hit_regions(regions: Vec<rody_engine::geometry::Rect>) {
        let mut guard = HIT_REGIONS.lock().unwrap();
        guard.get_or_insert_with(rody_engine::geometry::HitRegions::new).set(regions);
    }

    pub fn take_yield() -> bool {
        YIELD_REQUESTED.swap(false, Ordering::SeqCst)
    }

    pub fn last_yield_ms() -> u64 {
        LAST_YIELD_MS.load(Ordering::SeqCst)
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
                    json!({"reason": reason, "displacement_px": trigger.displacement_px, "at_ms": trigger.at_ms}),
                );
            }
        }
    }

    unsafe extern "system" fn mouse_hook(code: i32, wp: WPARAM, lp: LPARAM) -> LRESULT {
        if code >= 0 {
            let info = &*(lp as *const MSLLHOOKSTRUCT);
            tick(rody_engine::synthetic::RawInputEvent {
                kind: rody_engine::synthetic::RawEventKind::MouseMove { x: info.pt.x as f64, y: info.pt.y as f64 },
                extra_info: info.dwExtraInfo as u64,
                at_ms: now_ms(),
            });
        }
        CallNextHookEx(std::ptr::null_mut(), code, wp, lp)
    }

    unsafe extern "system" fn key_hook(code: i32, wp: WPARAM, lp: LPARAM) -> LRESULT {
        let message = wp as u32;
        if code >= 0 && (message == WM_KEYDOWN || message == WM_SYSKEYDOWN) {
            let info = &*(lp as *const KBDLLHOOKSTRUCT);
            tick(rody_engine::synthetic::RawInputEvent {
                kind: rody_engine::synthetic::RawEventKind::KeyDown { vk: info.vkCode as u16 },
                extra_info: info.dwExtraInfo as u64,
                at_ms: now_ms(),
            });
        }
        CallNextHookEx(std::ptr::null_mut(), code, wp, lp)
    }

    // ── dynamic hotkeys ──────────────────────────────────────────────────
    fn apply_hotkeys() {
        let specs = HOTKEY_SPECS.lock().unwrap().clone();
        for (id, _) in specs.iter() {
            unsafe { UnregisterHotKey(std::ptr::null_mut(), *id) };
        }
        for (id, spec) in specs.iter() {
            if let Ok(hotkey) = rody_engine::hotkeys::Hotkey::parse(spec) {
                unsafe {
                    RegisterHotKey(std::ptr::null_mut(), *id, hotkey.mods as u32, hotkey.vk as u32);
                }
            }
        }
    }

    pub fn spawn_hotkey_thread(app: tauri::AppHandle) {
        std::thread::spawn(move || unsafe {
            *HOTKEY_THREAD.lock().unwrap() = GetCurrentThreadId();
            let bindings = rody_engine::hotkeys::DefaultBindings::default();
            let specs: Vec<(i32, String)> = bindings
                .as_list()
                .iter()
                .map(|(id, hotkey, _)| (*id, hotkey.canonical()))
                .collect();
            *HOTKEY_SPECS.lock().unwrap() = specs;
            apply_hotkeys();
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
                    let _ = app.emit("rody://hotkey", json!({"id": id, "name": name}));
                } else if msg.message == REBIND_MESSAGE {
                    apply_hotkeys();
                }
            }
        });
    }

    pub fn request_hotkey_rebind() {
        let thread_id = *HOTKEY_THREAD.lock().unwrap();
        if thread_id != 0 {
            unsafe {
                PostThreadMessageW(thread_id, REBIND_MESSAGE, 0, 0);
            }
        }
    }

    pub fn set_hotkey_specs(specs: Vec<(i32, String)>) {
        *HOTKEY_SPECS.lock().unwrap() = specs;
        request_hotkey_rebind();
    }

}

#[cfg(not(target_os = "windows"))]
pub fn set_hotkey_specs(_: Vec<(i32, String)>) {}

#[cfg(target_os = "windows")]
pub use imp::set_hotkey_specs;

//! Rody's native shell.
//!
//! Owns everything Windows treats as latency: the transparent no-activate
//! overlay, per-pixel click-through, global hotkeys, low-level human-presence
//! hooks, tagged `SendInput` actions and GDI captures. The daemon (Engine B)
//! owns models and state; the two meet over the authenticated bus.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod platform;
mod supervisor;

use rody_engine::geometry::Rect;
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

#[tauri::command]
fn bus_credentials(state: tauri::State<'_, RuntimeState>) -> serde_json::Value {
    serde_json::json!({
        "url": state.supervisor.url,
        "token": state.supervisor.token,
    })
}

#[tauri::command]
async fn bootstrap_runtime(app: tauri::AppHandle) -> Result<serde_json::Value, String> {
    use std::process::{Command, Stdio};
    let local = std::env::var("LOCALAPPDATA").map_err(|_| "LOCALAPPDATA is missing")?;
    let base = std::path::PathBuf::from(local).join("Rody");
    let venv = base.join("venv");
    let (_, daemon_dir) = app.state::<RuntimeState>().supervisor.paths();
    let daemon = daemon_dir.clone();
    let emit = |stage: &str, percent: u32| {
        let _ = app.emit("rody://bootstrap", serde_json::json!({ "stage": stage, "percent": percent }));
    };
    let app_bg = app.clone();
    emit("Preparing components", 5);
    tauri::async_runtime::spawn_blocking(move || -> Result<serde_json::Value, String> {
        #[cfg(windows)]
        use std::os::windows::process::CommandExt;
        #[cfg(windows)]
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;

        let configure_cmd = |cmd: &mut Command| {
            #[cfg(windows)]
            cmd.creation_flags(CREATE_NO_WINDOW);
        };

        let venv_python = venv.join("Scripts").join("python.exe");
        let mut probe = Command::new("python");
        probe.arg("--version").stdout(Stdio::null()).stderr(Stdio::null());
        configure_cmd(&mut probe);
        let python = if venv_python.is_file() {
            venv_python.clone()
        } else if probe.status().map(|s| s.success()).unwrap_or(false) {
            std::path::PathBuf::from("python")
        } else {
            std::path::PathBuf::from("py")
        };
        if !venv_python.is_file() {
            let _ = app_bg.emit("rody://bootstrap", serde_json::json!({ "stage": "Creating Python environment…", "percent": 18 }));
            let mut cmd = Command::new(&python);
            if python.file_name().and_then(|n| n.to_str()) == Some("py") {
                cmd.arg("-3");
            }
            cmd.args(["-m", "venv"]).arg(&venv);
            configure_cmd(&mut cmd);
            let status = cmd
                .status()
                .map_err(|e| format!("could not create the local environment (is Python 3.12+ installed?): {e}"))?;
            if !status.success() {
                return Err("creating the local environment failed".into());
            }
        }
        if daemon.join("rody").is_dir() {
            let _ = app_bg.emit("rody://bootstrap", serde_json::json!({ "stage": "Updating installer tools…", "percent": 40 }));
            let mut pip_up = Command::new(&venv_python);
            pip_up.args(["-m", "pip", "install", "-q", "--upgrade", "pip"]);
            configure_cmd(&mut pip_up);
            let status = pip_up
                .status()
                .map_err(|e| format!("could not prepare pip: {e}"))?;
            if !status.success() {
                return Err("preparing pip failed".into());
            }
            let _ = app_bg.emit("rody://bootstrap", serde_json::json!({ "stage": "Installing voice & vision engine (1–2 min first time)…", "percent": 70 }));
            // Voice and vision extras by default; optional extras can be added
            // later from `rody doctor` without opening a terminal. An editable
            // install is preferred, but Program Files is read-only for the
            // user, so fall back to a normal copy into the venv.
            let mut edit_cmd = Command::new(&venv_python);
            edit_cmd.args(["-m", "pip", "install", "-q", "-e", ".[voice,vision]"]).current_dir(&daemon);
            configure_cmd(&mut edit_cmd);
            let editable = edit_cmd
                .status()
                .map_err(|e| format!("could not install the local engine: {e}"))?;
            let installed = editable.success() || {
                let mut copy_cmd = Command::new(&venv_python);
                copy_cmd.args(["-m", "pip", "install", "-q", ".[voice,vision]"]).current_dir(&daemon);
                configure_cmd(&mut copy_cmd);
                copy_cmd.status().map(|status| status.success()).unwrap_or(false)
            };
            if !installed {
                return Err("installing the local engine failed".into());
            }
        }
        Ok(serde_json::json!({ "ready": true, "venv": venv.to_string_lossy() }))
    })
    .await
    .map_err(|e| e.to_string())?
    .map(|value| {
        let state = app.state::<RuntimeState>();
        let _ = state.supervisor.mark_ready();
        let _ = state.supervisor.spawn();
        let _ = app.emit("rody://bootstrap", serde_json::json!({ "stage": "Ready", "percent": 100 }));
        value
    })
}

#[tauri::command]
fn quit_app(app: tauri::AppHandle, state: tauri::State<'_, RuntimeState>) {
    state.supervisor.stop();
    app.exit(0);
}

#[tauri::command]
fn set_hit_regions(regions: Vec<RegionDto>) {
    platform::set_hit_regions(regions.into_iter().map(|r| Rect::new(r.x, r.y, r.w, r.h)).collect());
}

#[tauri::command]
fn take_yield() -> bool {
    platform::take_yield()
}

#[tauri::command]
fn last_yield_ms() -> u64 {
    platform::last_yield_ms()
}

#[tauri::command]
fn presence_enabled(enabled: bool) {
    platform::set_presence_enabled(enabled);
}

#[tauri::command]
async fn type_text(text: String, cps: u32) -> Result<u32, String> {
    platform::type_text_blocking(&text, cps.max(1))
}

#[tauri::command]
async fn capture_phash() -> Result<u64, String> {
    platform::capture_phash_blocking()
}

#[tauri::command]
async fn native_action(command: String, args: serde_json::Value) -> Result<serde_json::Value, String> {
    let args = args.as_object().cloned().unwrap_or_default();
    let number = |key: &str, default: f64| {
        args.get(key).and_then(|value| value.as_f64()).unwrap_or(default)
    };
    let text = |key: &str| args.get(key).and_then(|value| value.as_str()).unwrap_or("").to_string();
    match command.as_str() {
        "mouse_move" => platform::mouse_move(number("x", 0.0), number("y", 0.0)),
        "mouse_click" => platform::mouse_click(
            number("x", 0.0),
            number("y", 0.0),
            &text("button"),
            args.get("double").and_then(|value| value.as_bool()).unwrap_or(false),
        ),
        "mouse_drag" => platform::mouse_drag(number("x1", 0.0), number("y1", 0.0), number("x2", 0.0), number("y2", 0.0)),
        "mouse_scroll" => platform::mouse_scroll(
            args.get("x").and_then(|value| value.as_f64()),
            args.get("y").and_then(|value| value.as_f64()),
            args.get("delta_y").and_then(|value| value.as_i64()).unwrap_or(-600) as i32,
        ),
        "press_hotkey" => platform::press_hotkey(&text("keys")),
        "focus_window" => platform::focus_window(&text("title")),
        "open_app" => platform::open_app(&text("target")),
        "get_active_window" => platform::get_active_window(),
        "capture_screen_region" => {
            let bbox: Vec<f64> = args
                .get("bbox")
                .and_then(|value| value.as_array())
                .map(|items| items.iter().filter_map(|item| item.as_f64()).collect())
                .unwrap_or_default();
            if bbox.len() != 4 {
                return Err("capture_screen_region needs a 4-value bbox".into());
            }
            platform::capture_region(bbox[0], bbox[1], bbox[2], bbox[3], true)
        }
        "capture_full_screen" => platform::capture_full_screen(),
        other => Err(format!("unsupported native action: {other}")),
    }
}

#[tauri::command]
fn rebind_hotkeys(hotkeys: serde_json::Value) -> Result<(), String> {
    let value = |key: &str, fallback: &str| {
        hotkeys
            .get(key)
            .and_then(|item| item.as_str())
            .filter(|item| !item.trim().is_empty())
            .unwrap_or(fallback)
            .to_string()
    };
    let specs = vec![
        (rody_engine::hotkeys::HK_PUSH_TO_TALK, value("ptt", "Ctrl+Shift+Space")),
        (rody_engine::hotkeys::HK_ABORT, value("abort", "Ctrl+Shift+X")),
        (rody_engine::hotkeys::HK_WAKE, value("wake", "Ctrl+Alt+R")),
        (rody_engine::hotkeys::HK_MUTE, "Ctrl+Shift+M".into()),
        (rody_engine::hotkeys::HK_COMMAND_BAR, "Ctrl+Shift+K".into()),
        (rody_engine::hotkeys::HK_DRAW_BOARD, "Ctrl+Shift+D".into()),
        (rody_engine::hotkeys::HK_DICTATION, "Ctrl+Alt+Space".into()),
    ];
    platform::set_hotkey_specs(specs);
    Ok(())
}

#[tauri::command]
fn set_tray_language(app: tauri::AppHandle, lang: String) -> Result<(), String> {
    refresh_tray(&app, &lang)
}

fn startup_language() -> String {
    let Ok(local) = std::env::var("LOCALAPPDATA") else {
        return "en".into();
    };
    let path = std::path::PathBuf::from(local).join("Rody").join("RODY_CONFIG.json");
    match std::fs::read_to_string(path) {
        Ok(raw) if raw.contains("\"ui_language\": \"ar\"") => "ar".into(),
        _ => "en".into(),
    }
}

#[tauri::command]
fn show_command_center(app: tauri::AppHandle) {
    if let Some(window) = app.get_webview_window("command") {
        // A fullscreen video is topmost; a normal window would open behind it
        // and read as "nothing happened". Raise Mission Control above it.
        let _ = window.set_always_on_top(true);
        let _ = window.unminimize();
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
    // Respect an explicit RODY_WS_PORT, but when none is forced and 7431 is
    // occupied, claim a free ephemeral port instead of failing to start.
    let forced: Option<u16> = std::env::var("RODY_WS_PORT")
        .ok()
        .and_then(|value| value.parse::<u16>().ok())
        .filter(|value| *value > 0);
    let port = forced.unwrap_or_else(|| supervisor::choose_port(7431));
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
            native_action,
            rebind_hotkeys,
            set_tray_language,
            show_command_center,
            hide_overlay
        ])
        .setup(move |app| {
            platform::configure_process();
            let resource_dir = app.path().resource_dir().ok();
            let supervisor = supervisor::DaemonSupervisor::new(port, resource_dir);
            if supervisor.is_ready() {
                let _ = supervisor.spawn();
            }
            app.manage(RuntimeState { supervisor });
            let handle = app.handle().clone();
            std::thread::spawn(move || {
                loop {
                    std::thread::sleep(std::time::Duration::from_secs(4));
                    let state = handle.state::<RuntimeState>();
                    state.supervisor.ensure_running();
                }
            });
            if let Some(window) = app.get_webview_window("overlay") {
                let _ = platform::configure_overlay(&window);
            }
            // Always surface Mission Control: a lone transparent orb reads as
            // "nothing happened" on a fresh launch (and is invisible over a
            // fullscreen video). The user can close it back to the tray.
            show_command_center(app.handle().clone());
            platform::install_presence_hooks(app.handle().clone());
            platform::spawn_hotkey_thread(app.handle().clone());
            build_tray(app, &startup_language())?;
            Ok(())
        })
        .on_window_event(|window, event| {
            if window.label() == "command" {
                match event {
                    tauri::WindowEvent::CloseRequested { api, .. } => {
                        let _ = window.hide();
                        api.prevent_close();
                    }
                    // Raised above a fullscreen video at launch; once the user
                    // returns to their work, Mission Control behaves normally.
                    tauri::WindowEvent::Focused(false) => {
                        let _ = window.set_always_on_top(false);
                    }
                    _ => {}
                }
            }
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

fn tray_labels(lang: &str) -> [&'static str; 5] {
    if lang.starts_with("ar") {
        ["RODY — رودي", "افتح رودي", "وضع السبات", "الإعدادات", "قفل رودي"]
    } else {
        ["Rody — your local companion", "Open Rody", "Sleep Mode", "Settings", "Quit Rody"]
    }
}

fn build_menu(app: &tauri::AppHandle, lang: &str) -> tauri::Result<tauri::menu::Menu<tauri::Wry>> {
    use tauri::menu::{Menu, MenuItem};
    let [tooltip, open, pause, settings, quit] = tray_labels(lang);
    let _ = tooltip;
    let open_item = MenuItem::with_id(app, "open", open, true, None::<&str>)?;
    let pause_item = MenuItem::with_id(app, "sleep", pause, true, None::<&str>)?;
    let settings_item = MenuItem::with_id(app, "settings", settings, true, None::<&str>)?;
    let quit_item = MenuItem::with_id(app, "quit", quit, true, None::<&str>)?;
    Menu::with_items(app, &[&open_item, &pause_item, &settings_item, &quit_item])
}

fn refresh_tray(app: &tauri::AppHandle, lang: &str) -> Result<(), String> {
    if let Some(tray) = app.tray_by_id("rody-tray") {
        let menu = build_menu(app, lang).map_err(|e| e.to_string())?;
        tray.set_menu(Some(menu)).map_err(|e| e.to_string())?;
        let [tooltip, _, _, _, _] = tray_labels(lang);
        let _ = tray.set_tooltip(Some(tooltip));
    }
    Ok(())
}

fn build_tray(app: &tauri::App, lang: &str) -> tauri::Result<()> {
    use tauri::tray::TrayIconBuilder;
    let menu = build_menu(app.handle(), lang)?;
    let [tooltip, _, _, _, _] = tray_labels(lang);
    let mut builder = TrayIconBuilder::with_id("rody-tray")
        .tooltip(tooltip)
        .menu(&menu)
        .show_menu_on_left_click(true)
        .on_menu_event(|app, event| match event.id.as_ref() {
            "quit" => {
                app.state::<RuntimeState>().supervisor.stop();
                app.exit(0);
            }
            "open" | "settings" => {
                show_command_center(app.clone());
                let _ = app.emit("rody://tray", serde_json::json!({ "action": event.id.as_ref() }));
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

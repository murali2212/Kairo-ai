//! Kairo window shell: the orb (always there), the dashboard (`main`, hidden
//! until asked for) and the click-through drawing overlay.
//!
//! The geometry decisions live in `shell_logic` (pure, unit-tested); this
//! module only talks to Tauri.

use std::sync::{Arc, Mutex};
use std::time::Duration;

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Emitter, Manager, PhysicalPosition, PhysicalSize, WebviewWindow, Window, WindowEvent};

use crate::shell_logic::{self, HitRect, PRect, Side};

pub const ORB: &str = "orb";
pub const DASHBOARD: &str = "main";
pub const OVERLAY: &str = "overlay";
const ORB_SIZE: f64 = 180.0;

#[derive(Default)]
pub struct ShellState {
    side: Mutex<Option<Side>>,
    hits: Arc<Mutex<HitState>>,
}

#[derive(Default)]
struct HitState {
    regions: Vec<HitRect>,
    ignoring: Option<bool>,
}

#[derive(Serialize)]
pub struct UiEndpoint {
    url: String,
    token: String,
}

#[derive(Serialize)]
pub struct OverlayGeometry {
    x: i32,
    y: i32,
    width: u32,
    height: u32,
    scale: f64,
}

#[derive(Deserialize)]
pub struct HitRectArg {
    x: f64,
    y: f64,
    width: f64,
    height: f64,
}

fn err<E: std::fmt::Display>(e: E) -> String {
    e.to_string()
}

fn window(app: &AppHandle, label: &str) -> Result<WebviewWindow, String> {
    app.get_webview_window(label).ok_or_else(|| format!("window '{label}' is missing"))
}

/// URL and token for the core's UI WebSocket. Read on every call so a
/// restarted core (new token) is picked up by the client's reconnect.
#[tauri::command]
pub fn kairo_ui_endpoint() -> Result<UiEndpoint, String> {
    let home = std::env::var("USERPROFILE")
        .or_else(|_| std::env::var("HOME"))
        .unwrap_or_default();
    let dir = shell_logic::config_dir(
        std::env::var("KAIRO_HOME").ok().as_deref(),
        std::env::var("XDG_DATA_HOME").ok().as_deref(),
        &home,
    );
    let token = std::fs::read_to_string(dir.join("ui_token"))
        .map(|t| t.trim().to_string())
        .map_err(|_| "Kairo core is not running (no UI token yet)".to_string())?;
    let port = std::env::var("KAIRO_UI_PORT")
        .ok()
        .and_then(|p| p.parse::<u16>().ok())
        .or_else(|| {
            std::fs::read_to_string(dir.join("config.toml"))
                .ok()
                .and_then(|t| shell_logic::parse_ui_port(&t))
        })
        .unwrap_or(shell_logic::DEFAULT_UI_PORT);
    Ok(UiEndpoint { url: shell_logic::ui_url(port), token })
}

pub fn show_dashboard(app: &AppHandle) -> Result<(), String> {
    let w = window(app, DASHBOARD)?;
    w.unminimize().map_err(err)?;
    w.show().map_err(err)?;
    w.set_focus().map_err(err)
}

#[tauri::command]
pub fn kairo_show_dashboard(app: AppHandle) -> Result<(), String> {
    show_dashboard(&app)
}

pub fn show_orb(app: &AppHandle) -> Result<(), String> {
    let w = window(app, ORB)?;
    w.show().map_err(err)?;
    w.set_always_on_top(true).map_err(err)
}

#[tauri::command]
pub fn kairo_show_orb(app: AppHandle) -> Result<(), String> {
    show_orb(&app)
}

/// Resize the orb window (CSS px) without moving the orb itself. Returns the
/// side the card goes on: "right", or "left" near the right screen edge.
#[tauri::command]
pub fn kairo_orb_layout(
    window: WebviewWindow,
    state: tauri::State<'_, ShellState>,
    width: f64,
    height: f64,
) -> Result<String, String> {
    let scale = window.scale_factor().map_err(err)?;
    let pos = window.outer_position().map_err(err)?;
    let size = window.outer_size().map_err(err)?;
    let orb_w = (ORB_SIZE * scale).round() as i32;
    let new_w = (width.max(ORB_SIZE) * scale).round() as i32;
    let new_h = (height.max(ORB_SIZE) * scale).round() as i32;
    let mut side = state.side.lock().map_err(err)?;
    let orb_left = shell_logic::orb_x(pos.x, size.width as i32, orb_w, side.unwrap_or(Side::Right));
    let (mon_left, mon_right) = match window.current_monitor().map_err(err)? {
        Some(m) => (m.position().x, m.position().x + m.size().width as i32),
        None => (i32::MIN / 2, i32::MAX / 2),
    };
    let (x, new_side) = shell_logic::orb_place(orb_left, orb_w, new_w, mon_left, mon_right);
    window.set_size(PhysicalSize::new(new_w as u32, new_h as u32)).map_err(err)?;
    window.set_position(PhysicalPosition::new(x, pos.y)).map_err(err)?;
    *side = Some(new_side);
    Ok(new_side.as_str().to_string())
}

/// Cover the whole virtual desktop, click-through, and show without focus.
#[tauri::command]
pub fn kairo_overlay_show(app: AppHandle, state: tauri::State<'_, ShellState>) -> Result<OverlayGeometry, String> {
    let w = window(&app, OVERLAY)?;
    let monitors: Vec<PRect> = app
        .available_monitors()
        .map_err(err)?
        .iter()
        .map(|m| PRect { x: m.position().x, y: m.position().y, w: m.size().width, h: m.size().height })
        .collect();
    let b = shell_logic::virtual_bounds(&monitors).ok_or("no monitors")?;
    w.set_position(PhysicalPosition::new(b.x, b.y)).map_err(err)?;
    w.set_size(PhysicalSize::new(b.w, b.h)).map_err(err)?;
    w.set_ignore_cursor_events(true).map_err(err)?;
    if let Ok(mut hits) = state.hits.lock() {
        hits.ignoring = Some(true);
    }
    w.show().map_err(err)?;
    let scale = w.scale_factor().map_err(err)?;
    Ok(OverlayGeometry { x: b.x, y: b.y, width: b.w, height: b.h, scale })
}

#[tauri::command]
pub fn kairo_overlay_hide(app: AppHandle, state: tauri::State<'_, ShellState>) -> Result<(), String> {
    if let Ok(mut hits) = state.hits.lock() {
        hits.regions.clear();
    }
    window(&app, OVERLAY)?.hide().map_err(err)
}

/// Regions (CSS px in the overlay) that take clicks: the teach-me buttons.
#[tauri::command]
pub fn kairo_overlay_hit_regions(state: tauri::State<'_, ShellState>, regions: Vec<HitRectArg>) -> Result<(), String> {
    let mut hits = state.hits.lock().map_err(err)?;
    hits.regions = regions
        .into_iter()
        .filter(|r| r.width > 0.0 && r.height > 0.0 && r.x.is_finite() && r.y.is_finite())
        .take(32)
        .map(|r| HitRect { x: r.x, y: r.y, width: r.width, height: r.height })
        .collect();
    Ok(())
}

/// Poll the cursor (~30 Hz) and make the overlay clickable only while the
/// cursor is over a hit region. Idle (no regions) costs one lock per tick.
fn spawn_hit_poller(app: AppHandle, hits: Arc<Mutex<HitState>>) {
    std::thread::spawn(move || loop {
        std::thread::sleep(Duration::from_millis(33));
        let Ok(mut st) = hits.lock() else { return };
        let Some(w) = app.get_webview_window(OVERLAY) else { continue };
        let want_ignore = if st.regions.is_empty() {
            true
        } else {
            match (w.cursor_position(), w.outer_position(), w.scale_factor()) {
                (Ok(c), Ok(p), Ok(s)) => !shell_logic::cursor_in_regions(&st.regions, (p.x, p.y), s, (c.x, c.y)),
                _ => true,
            }
        };
        if st.ignoring != Some(want_ignore) && w.set_ignore_cursor_events(want_ignore).is_ok() {
            st.ignoring = Some(want_ignore);
        }
    });
}

/// Place the orb at the bottom-right of the primary monitor.
fn place_orb(app: &AppHandle) {
    let (Ok(w), Ok(Some(m))) = (window(app, ORB), app.primary_monitor()) else { return };
    let s = m.scale_factor();
    let size = (ORB_SIZE * s) as i32;
    let x = m.position().x + m.size().width as i32 - size - (24.0 * s) as i32;
    let y = m.position().y + m.size().height as i32 - size - (72.0 * s) as i32;
    let _ = w.set_position(PhysicalPosition::new(x, y));
}

/// Hold-to-talk: Ctrl+Alt+Space press/release -> "kairo://ptt" to the orb.
fn register_push_to_talk(app: &AppHandle) {
    use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};
    let sc = Shortcut::new(Some(Modifiers::CONTROL | Modifiers::ALT), Code::Space);
    let res = app.global_shortcut().on_shortcut(sc, |app, _sc, ev| {
        let pressed = ev.state == ShortcutState::Pressed;
        let _ = app.emit_to(ORB, "kairo://ptt", serde_json::json!({ "pressed": pressed }));
    });
    if let Err(e) = res {
        eprintln!("Warning: could not register Ctrl+Alt+Space: {e}");
    }
}

/// Call from `Builder::setup`.
pub fn setup(app: &AppHandle) {
    place_orb(app);
    let _ = show_orb(app);
    if let Ok(w) = window(app, OVERLAY) {
        let _ = w.set_ignore_cursor_events(true);
    }
    register_push_to_talk(app);
    let hits = app.state::<ShellState>().hits.clone();
    spawn_hit_poller(app.clone(), hits);
}

/// Closing the dashboard hides it; Kairo keeps running behind the orb.
pub fn on_window_event(window: &Window, event: &WindowEvent) {
    if let WindowEvent::CloseRequested { api, .. } = event {
        if window.label() == DASHBOARD {
            api.prevent_close();
            let _ = window.hide();
        }
    }
}

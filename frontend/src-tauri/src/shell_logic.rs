//! Pure helpers for the Kairo window shell (no Tauri types), so they can be
//! unit-tested anywhere: `rustc --edition 2021 --test src/shell_logic.rs`.

use std::path::PathBuf;

pub const DEFAULT_UI_PORT: u16 = 47821;

/// Kairo's config dir: `$KAIRO_HOME` > `$XDG_DATA_HOME/kairo` > `~/.kairo`
/// (mirrors `kairo.core.paths.get_config_dir`).
pub fn config_dir(kairo_home: Option<&str>, xdg_data_home: Option<&str>, home: &str) -> PathBuf {
    if let Some(h) = kairo_home.filter(|s| !s.is_empty()) {
        return PathBuf::from(h);
    }
    if let Some(x) = xdg_data_home.filter(|s| !s.is_empty()) {
        return PathBuf::from(x).join("kairo");
    }
    PathBuf::from(home).join(".kairo")
}

/// `[ui] port = N` from a TOML document (tiny parser: section + key only).
pub fn parse_ui_port(toml: &str) -> Option<u16> {
    let mut in_ui = false;
    for raw in toml.lines() {
        let line = raw.split('#').next().unwrap_or("").trim();
        if line.starts_with('[') {
            in_ui = line == "[ui]";
            continue;
        }
        if !in_ui {
            continue;
        }
        if let Some((k, v)) = line.split_once('=') {
            if k.trim() == "port" {
                return v.trim().parse::<u16>().ok().filter(|p| *p > 0);
            }
        }
    }
    None
}

pub fn ui_url(port: u16) -> String {
    format!("ws://127.0.0.1:{port}/ws")
}

/// Physical rect: x, y, width, height.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct PRect {
    pub x: i32,
    pub y: i32,
    pub w: u32,
    pub h: u32,
}

/// Union of monitor rects = the virtual desktop.
pub fn virtual_bounds(monitors: &[PRect]) -> Option<PRect> {
    let first = monitors.first()?;
    let (mut x1, mut y1) = (first.x, first.y);
    let (mut x2, mut y2) = (first.x + first.w as i32, first.y + first.h as i32);
    for m in &monitors[1..] {
        x1 = x1.min(m.x);
        y1 = y1.min(m.y);
        x2 = x2.max(m.x + m.w as i32);
        y2 = y2.max(m.y + m.h as i32);
    }
    Some(PRect { x: x1, y: y1, w: (x2 - x1) as u32, h: (y2 - y1) as u32 })
}

/// Interactive region in CSS px relative to the overlay window.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct HitRect {
    pub x: f64,
    pub y: f64,
    pub width: f64,
    pub height: f64,
}

/// Is the (physical, screen) cursor inside any region of a window at
/// `window_pos` (physical) with DPI `scale`?
pub fn cursor_in_regions(regions: &[HitRect], window_pos: (i32, i32), scale: f64, cursor: (f64, f64)) -> bool {
    let lx = (cursor.0 - window_pos.0 as f64) / scale;
    let ly = (cursor.1 - window_pos.1 as f64) / scale;
    regions
        .iter()
        .any(|r| lx >= r.x && lx <= r.x + r.width && ly >= r.y && ly <= r.y + r.height)
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Side {
    Right,
    Left,
}

impl Side {
    pub fn as_str(self) -> &'static str {
        match self {
            Side::Right => "right",
            Side::Left => "left",
        }
    }
}

/// Where the orb itself is (physical x of its left edge) given the window x
/// and the current layout side.
pub fn orb_x(window_x: i32, window_w: i32, orb_w: i32, side: Side) -> i32 {
    match side {
        Side::Right => window_x,
        Side::Left => window_x + window_w - orb_w,
    }
}

/// New window x and side so the orb does not move: cards go to the right
/// unless that would leave the monitor, then to the left.
pub fn orb_place(orb_left: i32, orb_w: i32, new_w: i32, mon_left: i32, mon_right: i32) -> (i32, Side) {
    if new_w <= orb_w || orb_left + new_w <= mon_right {
        return (orb_left, Side::Right);
    }
    ((orb_left + orb_w - new_w).max(mon_left), Side::Left)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn config_dir_precedence() {
        assert_eq!(config_dir(Some("/k"), Some("/x"), "/h"), PathBuf::from("/k"));
        assert_eq!(config_dir(None, Some("/x"), "/h"), PathBuf::from("/x/kairo"));
        assert_eq!(config_dir(Some(""), None, "/h"), PathBuf::from("/h/.kairo"));
    }

    #[test]
    fn ui_port_parsing() {
        let doc = "[general]\nport = 1\n\n[ui]\n# comment\nport = 50000 # inline\n[voice]\nport = 3\n";
        assert_eq!(parse_ui_port(doc), Some(50000));
        assert_eq!(parse_ui_port("[ui]\nport = 0\n"), None);
        assert_eq!(parse_ui_port("[ui]\nport = abc\n"), None);
        assert_eq!(parse_ui_port("port = 5\n"), None);
        assert_eq!(ui_url(47821), "ws://127.0.0.1:47821/ws");
    }

    #[test]
    fn bounds_cover_all_monitors() {
        let m = [
            PRect { x: 0, y: 0, w: 1920, h: 1080 },
            PRect { x: -1280, y: -200, w: 1280, h: 1024 },
        ];
        assert_eq!(virtual_bounds(&m), Some(PRect { x: -1280, y: -200, w: 3200, h: 1280 }));
        assert_eq!(virtual_bounds(&[]), None);
    }

    #[test]
    fn hit_testing_uses_scale_and_window_origin() {
        let r = [HitRect { x: 100.0, y: 50.0, width: 40.0, height: 20.0 }];
        // window at (-1280, -200), scale 1.5: css (100,50) = physical (-1130, -125)
        assert!(cursor_in_regions(&r, (-1280, -200), 1.5, (-1130.0, -125.0)));
        assert!(cursor_in_regions(&r, (-1280, -200), 1.5, (-1070.0, -95.0)));
        assert!(!cursor_in_regions(&r, (-1280, -200), 1.5, (-1131.0, -125.0)));
        assert!(!cursor_in_regions(&[], (0, 0), 1.0, (0.0, 0.0)));
    }

    #[test]
    fn orb_stays_put_when_expanding() {
        assert_eq!(orb_place(100, 180, 500, 0, 1920), (100, Side::Right));
        assert_eq!(orb_place(1700, 180, 500, 0, 1920), (1380, Side::Left));
        assert_eq!(orb_place(10, 180, 500, 0, 300), (0, Side::Left));
        assert_eq!(orb_place(1700, 180, 180, 0, 1920), (1700, Side::Right));
        assert_eq!(orb_x(1380, 500, 180, Side::Left), 1700);
        assert_eq!(orb_x(100, 500, 180, Side::Right), 100);
        assert_eq!(Side::Left.as_str(), "left");
    }
}

// SPDX-License-Identifier: AGPL-3.0-only
//! Parts of the native look that are not window building (SPEC §763): page zoom from the View menu and the Help menu's links.

use tauri::{AppHandle, Manager};
use tauri_plugin_opener::OpenerExt;

pub const HELP_SITE: &str = "https://github.com/enricof64/eri";
pub const HELP_ISSUE: &str = "https://github.com/enricof64/eri/issues/new";
const STEP: f64 = 0.1;
const MIN: f64 = 0.5;
const MAX: f64 = 3.0;

/// The zoom after one step: `dir` > 0 in, < 0 out, 0 back to 100%. Rounded to a tenth so repeated steps do not drift; clamped.
pub fn next_zoom(cur: f64, dir: i32) -> f64 {
    if dir == 0 || !cur.is_finite() {
        return 1.0;
    }
    let next = cur + STEP * f64::from(dir.signum());
    ((next * 10.0).round() / 10.0).clamp(MIN, MAX)
}

/// A stored zoom that is not a sane number is the default.
pub fn sane_zoom(z: f64) -> f64 {
    if z.is_finite() && (MIN..=MAX).contains(&z) {
        z
    } else {
        1.0
    }
}

/// Zooms every server window (the quick chat has its own size) and remembers it in `config.json`.
pub fn zoom(app: &AppHandle, dir: i32) {
    let st = app.state::<crate::State>();
    let z = {
        let mut c = st.cfg.lock().unwrap();
        c.zoom = next_zoom(sane_zoom(c.zoom), dir);
        let _ = crate::config::save(&st.path, &c);
        c.zoom
    };
    for label in ["chat", "dashboard"] {
        if let Some(w) = app.get_webview_window(label) {
            let _ = w.set_zoom(z);
        }
    }
}

/// Help menu: two fixed addresses, in the system browser.
pub fn open_help(app: &AppHandle, id: &str) {
    let url = if id == "help_issue" { HELP_ISSUE } else { HELP_SITE };
    let _ = app.opener().open_url(url, None::<&str>);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn zoom_steps_clamp_and_do_not_drift() {
        assert_eq!(next_zoom(1.0, 1), 1.1);
        let mut z = 1.0;
        for _ in 0..30 {
            z = next_zoom(z, 1);
        }
        assert_eq!(z, 3.0);
        for _ in 0..40 {
            z = next_zoom(z, -1);
        }
        assert_eq!(z, 0.5);
        assert_eq!(next_zoom(2.3, 0), 1.0);
        assert_eq!(next_zoom(f64::NAN, 1), 1.0);
        // ten steps up and ten down return to exactly 100%
        let mut z = 1.0;
        for _ in 0..10 {
            z = next_zoom(z, 1);
        }
        for _ in 0..10 {
            z = next_zoom(z, -1);
        }
        assert_eq!(z, 1.0);
    }

    #[test]
    fn a_stored_zoom_is_sane_or_the_default() {
        assert_eq!(sane_zoom(1.4), 1.4);
        for bad in [0.0, -1.0, 9.0, f64::NAN, f64::INFINITY] {
            assert_eq!(sane_zoom(bad), 1.0);
        }
    }

    #[test]
    fn the_menu_accelerators_parse() {
        // a string the menu library cannot parse makes the whole menu bar fail to build (the app then has none)
        for a in ["CmdOrCtrl+=", "CmdOrCtrl+-", "CmdOrCtrl+0", "CmdOrCtrl+R", "CmdOrCtrl+,", "CmdOrCtrl+L", "CmdOrCtrl+1"] {
            assert!(a.parse::<tauri_plugin_global_shortcut::Shortcut>().is_ok(), "{a}");
        }
    }

    #[test]
    fn help_links_are_fixed_https() {
        for u in [HELP_SITE, HELP_ISSUE] {
            assert!(u.starts_with("https://github.com/enricof64/eri"));
        }
    }
}

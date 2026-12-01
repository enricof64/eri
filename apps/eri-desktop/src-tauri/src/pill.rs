// SPDX-License-Identifier: AGPL-3.0-only
//! The quick chat (the «pill»), SPEC §518: the parts that need no window system, so they are unit-tested on Linux.
//!
//! What the pill needs and a remote page cannot do (it has NO IPC, by design): decide when it may hide, where it opens,
//! what context it may be given. The page is never trusted with a command; it can only *say* things through its
//! document title, which this app reads (`parse_report`) and treats as a hint (the worst a hostile page can do with it
//! is keep the pill open or hide it, never run anything).

#![cfg_attr(not(target_os = "macos"), allow(dead_code))] // the context half is only called on macOS (tested everywhere)

use std::time::Duration;

/// A rectangle in physical pixels (a monitor, or a window).
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Rect {
    pub x: i32,
    pub y: i32,
    pub w: i32,
    pub h: i32,
}

impl Rect {
    fn contains(&self, px: i32, py: i32) -> bool {
        px >= self.x && px < self.x + self.w && py >= self.y && py < self.y + self.h
    }
}

/// Focus churn right after the window appears (activation, the OS moving focus around) must not hide it.
pub const SHOW_GRACE: Duration = Duration::from_millis(500);
/// Wait this long after a blur and look again: a dialog of the OS (microphone prompt, file picker) takes focus for a moment.
pub const BLUR_SETTLE: Duration = Duration::from_millis(250);

/// Hide on blur? Only when the person has not asked to keep it open, nothing is going on in it (a typed draft, a running
/// answer, an open file picker, the microphone) and it has been on screen for a moment.
pub fn should_hide_on_blur(keep_open: bool, busy: bool, since_shown: Duration) -> bool {
    !keep_open && !busy && since_shown >= SHOW_GRACE
}

/// What the page said about itself through its title.
#[derive(Debug, PartialEq)]
pub enum Report {
    Busy(bool),
    Hide,
    /// SPEC §560: the bar page wants this inner height (logical pixels, already clamped to `BAR_MIN_H..=BAR_MAX_H`).
    Height(u32),
    /// SPEC §560: the person pressed on the bar's own surface: start moving the window.
    Drag,
    /// SPEC §560: «open in the big chat», with the id of the conversation when the page knows it.
    OpenBig(Option<String>),
    /// SPEC §560: the server's page does not know the bar yet (older server): fall back to the classic window.
    Legacy,
}

const PREFIX: &str = "eri-pill:";

/// `eri-pill:busy:1`, `eri-pill:busy:0`, `eri-pill:hide`, and (SPEC §560) `eri-pill:h:<px>`, `eri-pill:drag`,
/// `eri-pill:open[:<conversation id>]`, `eri-pill:legacy`; any other title is the page's own and is ignored.
/// Numbers and ids are validated here: the page is not trusted with anything but a hint.
pub fn parse_report(title: &str) -> Option<Report> {
    let rest = title.strip_prefix(PREFIX)?;
    match rest {
        "busy:1" => return Some(Report::Busy(true)),
        "busy:0" => return Some(Report::Busy(false)),
        "hide" => return Some(Report::Hide),
        "drag" => return Some(Report::Drag),
        "open" => return Some(Report::OpenBig(None)),
        "legacy" => return Some(Report::Legacy),
        _ => {}
    }
    if let Some(n) = rest.strip_prefix("h:") {
        if !n.is_empty() && n.len() <= 5 && n.bytes().all(|b| b.is_ascii_digit()) {
            return n.parse::<u32>().ok().map(|h| Report::Height(clamp_bar_height(h)));
        }
        return None;
    }
    if let Some(id) = rest.strip_prefix("open:") {
        if (1..=64).contains(&id.len()) && id.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-') {
            return Some(Report::OpenBig(Some(id.to_string())));
        }
    }
    None
}

// ── the bar (SPEC §560) ─────────────────────────────────────────────────────

/// Width of the bar, logical pixels.
pub const BAR_W: f64 = 640.0;
/// Height with only the text field, and the most it grows to when ERI answers (long answers scroll inside).
pub const BAR_MIN_H: u32 = 60;
pub const BAR_MAX_H: u32 = 480;
/// Corner radius of the bar (the page draws the same one in CSS; macOS uses it for the blurred layer).
pub const BAR_RADIUS: f64 = 18.0;

pub fn clamp_bar_height(h: u32) -> u32 {
    h.clamp(BAR_MIN_H, BAR_MAX_H)
}

/// Where the bar opens: the place the person dragged it to (when remembering is on and it is still on a monitor), otherwise
/// centred horizontally, its top at 20% of the height of the monitor under the cursor (like Spotlight).
pub fn bar_position(
    mons: &[Rect],
    dragged_to: Option<(i32, i32)>,
    remember: bool,
    cursor: Option<(i32, i32)>,
    size: (i32, i32),
) -> Option<(i32, i32)> {
    if remember {
        if let Some(p) = dragged_to {
            if position_usable(mons, p, size) {
                return Some(p);
            }
        }
    }
    let mon = cursor.and_then(|(cx, cy)| monitor_at(mons, cx, cy)).or_else(|| mons.first().copied())?;
    Some((mon.x + (mon.w - size.0).max(0) / 2, mon.y + mon.h / 5))
}

/// The monitor under the point, if any.
pub fn monitor_at(mons: &[Rect], px: i32, py: i32) -> Option<Rect> {
    mons.iter().copied().find(|m| m.contains(px, py))
}

/// Is a window at `pos` (top-left) reachable? Its title-bar strip (the first 120 x 30 pixels) must lie inside a monitor,
/// so a remembered position on a monitor that was unplugged, or a resolution that shrank, never leaves it off screen.
pub fn position_usable(mons: &[Rect], pos: (i32, i32), size: (i32, i32)) -> bool {
    let (x, y) = pos;
    let (w, _h) = size;
    let probe_w = 120.min(w.max(1));
    [(x + 4, y + 4), (x + probe_w - 4, y + 4), (x + 4, y + 26)]
        .iter()
        .all(|&(px, py)| monitor_at(mons, px, py).is_some())
}

/// Where a new pill goes: horizontally centred on the monitor, a third of the way down (where a launcher sits).
pub fn centered_on(mon: &Rect, size: (i32, i32)) -> (i32, i32) {
    let (w, h) = size;
    (mon.x + (mon.w - w).max(0) / 2, mon.y + (mon.h - h).max(0) / 3)
}

/// Remembered position when allowed and still on a monitor; otherwise centred on the monitor under the cursor
/// (or the first one).
pub fn choose_position(
    mons: &[Rect],
    remembered: Option<(i32, i32)>,
    remember: bool,
    cursor: Option<(i32, i32)>,
    size: (i32, i32),
) -> Option<(i32, i32)> {
    if remember {
        if let Some(p) = remembered {
            if position_usable(mons, p, size) {
                return Some(p);
            }
        }
    }
    let mon = cursor.and_then(|(cx, cy)| monitor_at(mons, cx, cy)).or_else(|| mons.first().copied())?;
    Some(centered_on(&mon, size))
}

// ── context (front app + selection), consent-gated ─────────────────────────

/// Applications whose context is never read (password managers, the keychain): matched on the lower-cased name or
/// bundle identifier. Default-on and not configurable in this release.
const DENIED: &[&str] = &["1password", "keychain", "bitwarden", "lastpass", "dashlane", "keepass", "enpass", "nordpass", "proton pass", "passwords"];

pub fn app_denied(name: &str, bundle: &str) -> bool {
    let (n, b) = (name.to_lowercase(), bundle.to_lowercase());
    DENIED.iter().any(|d| n.contains(d) || b.contains(d))
}

/// Longest selection handed to the page (characters).
pub const SELECTION_MAX: usize = 4000;

pub fn clip_selection(s: &str) -> String {
    s.chars().take(SELECTION_MAX).collect()
}

/// The JSON the page's chip bar gets. `seq` lets the page ignore a repeated delivery.
pub fn context_json(seq: u64, front_app: Option<&str>, selection: Option<&str>) -> String {
    serde_json::json!({
        "seq": seq,
        "front_app": front_app,
        "selection": selection.map(clip_selection).filter(|s| !s.trim().is_empty()),
    })
    .to_string()
}

/// Script that hands the context to the page (`eri-desktop-context` event). Only data, no command exists to call.
pub fn context_script(json: &str) -> String {
    format!("window.__eriPillCtx={json};window.dispatchEvent(new CustomEvent('eri-desktop-context',{{detail:window.__eriPillCtx}}));")
}

/// Injected into the quick window ONLY (an initialization script of this app, not a page of the server). It reports
/// busy/idle and Esc through the document title (`eri-pill:` prefix, restored at once), and draws the chip bar for the
/// context: nothing is added to the message unless the person clicks a chip's «Add».
pub const PILL_SCRIPT: &str = r#"
(function () {
  if (window.__eriPill) return;
  window.__eriPill = true;
  var last = null;
  // Reports go out one at a time (the title is the only channel, and two sets within 60 ms would swallow one).
  // A queued height is replaced by a newer one; a drag jumps the queue (the mouse button is down right now).
  var queue = [], pumping = false;
  function report(msg, urgent) {
    if (msg.indexOf('h:') === 0) queue = queue.filter(function (m) { return m.indexOf('h:') !== 0; });
    if (urgent) queue.unshift(msg); else queue.push(msg);
    if (!pumping) pump();
  }
  function pump() {
    var msg = queue.shift();
    if (msg === undefined) { pumping = false; return; }
    pumping = true;
    try {
      var real = document.title.indexOf('eri-pill:') === 0 ? (window.__eriRealTitle || '') : document.title;
      window.__eriRealTitle = real;
      document.title = 'eri-pill:' + msg;
      setTimeout(function () { document.title = window.__eriRealTitle || ''; setTimeout(pump, 25); }, 60);
    } catch (e) { pumping = false; /* never break the page */ }
  }
  var picking = false, mic = 0;
  document.addEventListener('click', function (e) {
    var t = e.target && e.target.closest && e.target.closest('[data-act="attach"], input[type=file]');
    if (t) { picking = true; setTimeout(function () { picking = false; }, 120000); }
  }, true);
  document.addEventListener('change', function (e) { if (e.target && e.target.type === 'file') picking = false; }, true);
  document.addEventListener('cancel', function () { picking = false; }, true);
  window.addEventListener('focus', function () { setTimeout(function () { picking = false; }, 1500); });
  try {
    var md = navigator.mediaDevices;
    if (md && md.getUserMedia) {
      var orig = md.getUserMedia.bind(md);
      md.getUserMedia = function () {
        mic++;
        return orig.apply(null, arguments).then(function (s) {
          s.getTracks().forEach(function (tr) { tr.addEventListener('ended', function () { mic = Math.max(0, mic - 1); }); });
          return s;
        }, function (err) { mic = Math.max(0, mic - 1); throw err; });
      };
    }
  } catch (e) { /* no media devices here */ }
  function busy() {
    var ta = document.querySelector('textarea.chat-input');
    return !!(ta && ta.value && ta.value.trim()) || !!document.querySelector('.chat-stop') || picking || mic > 0 ||
      !!document.querySelector('[data-act="dictate"][aria-pressed="true"]');
  }
  setInterval(function () {
    var b = busy();
    if (b !== last) { last = b; report('busy:' + (b ? 1 : 0)); }
  }, 400);
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && !e.defaultPrevented && !document.querySelector('dialog[open], [role=dialog]:not([hidden])')) report('hide');
  });

  // ── the bar (SPEC §560): the page draws it (html[data-quick="bar"]); this script only carries its hints to the shell ──
  var wantsBar = /[?&]quick=bar(&|$)/.test(location.search), barSeen = false, lastH = '';
  function barOn() { return document.documentElement && document.documentElement.getAttribute('data-quick') === 'bar'; }
  function pushHeight() {
    var h = document.documentElement.getAttribute('data-quick-h') || '';
    if (h && h !== lastH && /^[0-9]{1,5}$/.test(h)) { lastH = h; report('h:' + h); }
  }
  if (wantsBar) {
    var started = Date.now();
    setInterval(function () {
      if (barSeen) return;
      if (barOn()) {
        barSeen = true;
        try { new MutationObserver(pushHeight).observe(document.documentElement, { attributes: true, attributeFilter: ['data-quick-h'] }); } catch (e) { setInterval(pushHeight, 200); }
        pushHeight();
      } else if (Date.now() - started > 8000) { barSeen = true; report('legacy'); } // an older server page: the shell goes back to the classic window
    }, 150);
    document.addEventListener('mousedown', function (e) {
      if (!barOn() || e.button !== 0 || !e.target || !e.target.closest) return;
      if (e.target.closest('button, a, textarea, input, select, [contenteditable], [role=menu], [role=dialog], .chat-log')) return;
      report('drag', true);
    }, true);
    document.addEventListener('click', function (e) {
      var b = e.target && e.target.closest && e.target.closest('[data-pill="open"]');
      if (!b) return;
      var id = document.documentElement.getAttribute('data-quick-conv') || '';
      report(/^[A-Za-z0-9_-]{1,64}$/.test(id) ? 'open:' + id : 'open', true);
    }, true);
    window.addEventListener('focus', function () {
      var ta = document.querySelector('textarea.chat-input');
      if (barOn() && ta && !ta.disabled) setTimeout(function () { ta.focus(); }, 30);
    });
  }

  // ── the chip bar (context offered by the app, only when the person turned it on in the settings) ──
  var it = /^it/i.test(navigator.language || '');
  var L = it ? { app: 'App in primo piano', sel: 'Selezione', add: 'Aggiungi', rm: 'Togli', chars: 'caratteri' }
             : { app: 'Front app', sel: 'Selection', add: 'Add', rm: 'Remove', chars: 'characters' };
  var seen = 0;
  function bar() {
    var b = document.getElementById('eri-pill-ctx');
    if (!b) {
      b = document.createElement('div');
      b.id = 'eri-pill-ctx';
      b.setAttribute('style', 'position:fixed;left:8px;right:8px;' + (wantsBar ? 'bottom:8px;' : 'top:8px;') + 'z-index:2147483000;display:flex;flex-wrap:wrap;gap:6px;font:12px -apple-system,system-ui,sans-serif');
      (document.body || document.documentElement).appendChild(b);
    }
    return b;
  }
  function insert(text) {
    var ta = document.querySelector('textarea.chat-input');
    if (!ta) return;
    var setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;
    setter.call(ta, (ta.value ? ta.value + '\n\n' : '') + text);
    ta.dispatchEvent(new Event('input', { bubbles: true }));
    ta.focus();
  }
  function chip(label, text, onAdd) {
    var c = document.createElement('span');
    c.setAttribute('style', 'display:inline-flex;align-items:center;gap:6px;padding:3px 8px;border-radius:999px;background:rgba(127,127,127,.22);color:inherit;backdrop-filter:blur(6px)');
    var s = document.createElement('span'); s.textContent = label; c.appendChild(s);
    [[L.add, onAdd], [L.rm, function () { c.remove(); }]].forEach(function (p) {
      var bt = document.createElement('button'); bt.type = 'button'; bt.textContent = p[0];
      bt.setAttribute('style', 'border:0;background:none;color:inherit;text-decoration:underline;cursor:pointer;font:inherit;padding:0');
      bt.addEventListener('click', function () { p[1](); if (p[0] === L.add) c.remove(); });
      c.appendChild(bt);
    });
    return c;
  }
  function show(d) {
    if (!d || d.seq === seen) return;
    seen = d.seq;
    var b = bar(); b.textContent = '';
    if (d.front_app) b.appendChild(chip(L.app + ': ' + d.front_app, '', function () { insert('(' + L.app.toLowerCase() + ': ' + d.front_app + ')'); }));
    if (d.selection) b.appendChild(chip(L.sel + ' (' + d.selection.length + ' ' + L.chars + ')', '', function () { insert('> ' + d.selection.replace(/\n/g, '\n> ')); }));
  }
  window.addEventListener('eri-desktop-context', function (e) { show(e.detail); });
  if (window.__eriPillCtx) show(window.__eriPillCtx);
})();
"#;

#[cfg(test)]
mod tests {
    use super::*;

    const A: Rect = Rect { x: 0, y: 0, w: 1920, h: 1080 };
    const B: Rect = Rect { x: 1920, y: 0, w: 2560, h: 1440 };
    const NEG: Rect = Rect { x: -1280, y: 100, w: 1280, h: 800 };

    #[test]
    fn blur_hides_only_when_idle_settled_and_not_pinned() {
        let late = Duration::from_secs(2);
        assert!(should_hide_on_blur(false, false, late));
        assert!(!should_hide_on_blur(true, false, late), "keep-open flag");
        assert!(!should_hide_on_blur(false, true, late), "busy: draft, answer, picker, microphone");
        assert!(!should_hide_on_blur(false, false, Duration::from_millis(100)), "focus churn right after show");
        assert!(should_hide_on_blur(false, false, SHOW_GRACE));
    }

    #[test]
    fn reports_come_from_the_title_prefix_only() {
        assert_eq!(parse_report("eri-pill:busy:1"), Some(Report::Busy(true)));
        assert_eq!(parse_report("eri-pill:busy:0"), Some(Report::Busy(false)));
        assert_eq!(parse_report("eri-pill:hide"), Some(Report::Hide));
        for other in ["ERI", "", "eri-pill:", "eri-pill:run", "eri-pill:busy:2", " eri-pill:hide", "x eri-pill:hide"] {
            assert_eq!(parse_report(other), None, "{other:?}");
        }
    }

    #[test]
    fn bar_reports_are_validated() {
        assert_eq!(parse_report("eri-pill:h:200"), Some(Report::Height(200)));
        assert_eq!(parse_report("eri-pill:h:5"), Some(Report::Height(BAR_MIN_H)), "clamped up");
        assert_eq!(parse_report("eri-pill:h:99999"), Some(Report::Height(BAR_MAX_H)), "clamped down");
        assert_eq!(parse_report("eri-pill:drag"), Some(Report::Drag));
        assert_eq!(parse_report("eri-pill:legacy"), Some(Report::Legacy));
        assert_eq!(parse_report("eri-pill:open"), Some(Report::OpenBig(None)));
        assert_eq!(parse_report("eri-pill:open:abc_12-X"), Some(Report::OpenBig(Some("abc_12-X".into()))));
        for bad in ["eri-pill:h:", "eri-pill:h:-3", "eri-pill:h:1e3", "eri-pill:h:123456", "eri-pill:h: 9", "eri-pill:open:", "eri-pill:open:a/b",
                    "eri-pill:open:a b", "eri-pill:open:../x", "eri-pill:drag:1", "eri-pill:legacy2"] {
            assert_eq!(parse_report(bad), None, "{bad:?}");
        }
        let long = format!("eri-pill:open:{}", "a".repeat(65));
        assert_eq!(parse_report(&long), None);
    }

    #[test]
    fn the_bar_opens_a_fifth_down_unless_it_was_dragged() {
        let mons = [A, B];
        let size = (640, 64);
        // centred horizontally, top at 20% of the monitor under the cursor
        assert_eq!(bar_position(&mons, None, true, Some((10, 10)), size), Some(((1920 - 640) / 2, 1080 / 5)));
        assert_eq!(bar_position(&mons, None, true, Some((3000, 10)), size), Some((1920 + (2560 - 640) / 2, 1440 / 5)));
        assert_eq!(bar_position(&mons, None, true, None, size), Some(((1920 - 640) / 2, 1080 / 5)), "no cursor: first monitor");
        // only a place the person chose is remembered, and only while it is reachable and remembering is on
        assert_eq!(bar_position(&mons, Some((100, 300)), true, Some((3000, 10)), size), Some((100, 300)));
        assert_eq!(bar_position(&mons, Some((100, 300)), false, Some((10, 10)), size), Some(((1920 - 640) / 2, 1080 / 5)));
        assert_eq!(bar_position(&[A], Some((2500, 300)), true, Some((10, 10)), size), Some(((1920 - 640) / 2, 1080 / 5)), "monitor unplugged");
        assert_eq!(bar_position(&[], None, true, None, size), None);
    }

    #[test]
    fn remembered_position_survives_only_while_reachable() {
        let mons = [A, B];
        let size = (440, 640);
        assert!(position_usable(&mons, (100, 100), size));
        assert!(position_usable(&mons, (2500, 300), size)); // second monitor
        assert!(!position_usable(&mons, (5000, 100), size)); // monitor unplugged
        assert!(!position_usable(&mons, (100, -200), size)); // title bar above the screen
        assert!(!position_usable(&[A], (2500, 300), size));
        assert!(position_usable(&[NEG, A], (-1000, 200), size)); // monitor to the left (negative x)
    }

    #[test]
    fn spans_two_monitors_is_unusable_when_the_gap_is_a_hole() {
        // title strip crossing from a monitor into nothing (A is 1920 wide, nothing to its right)
        assert!(!position_usable(&[A], (1850, 50), (440, 640)));
    }

    #[test]
    fn placement_prefers_remembered_then_the_cursor_monitor() {
        let mons = [A, B];
        let size = (440, 640);
        assert_eq!(choose_position(&mons, Some((100, 100)), true, None, size), Some((100, 100)));
        // remembering switched off: centred on the cursor's monitor, a third down
        assert_eq!(choose_position(&mons, Some((100, 100)), false, Some((3000, 500)), size), Some((1920 + (2560 - 440) / 2, (1440 - 640) / 3)));
        // stale position: falls back to the cursor monitor, or the first
        assert_eq!(choose_position(&mons, Some((9000, 9000)), true, Some((10, 10)), size), Some(((1920 - 440) / 2, (1080 - 640) / 3)));
        assert_eq!(choose_position(&mons, None, true, Some((-5, -5)), size), Some(((1920 - 440) / 2, (1080 - 640) / 3)));
        assert_eq!(choose_position(&[], None, true, None, size), None);
    }

    #[test]
    fn password_managers_are_never_read() {
        assert!(app_denied("1Password 7", "com.agilebits.onepassword7"));
        assert!(app_denied("Keychain Access", "com.apple.keychainaccess"));
        assert!(app_denied("Bitwarden", ""));
        assert!(!app_denied("Safari", "com.apple.Safari"));
        assert!(!app_denied("Pages", "com.apple.iWork.Pages"));
    }

    #[test]
    fn context_is_clipped_and_empty_selection_is_dropped() {
        let long = "è".repeat(SELECTION_MAX + 50);
        let v: serde_json::Value = serde_json::from_str(&context_json(3, Some("Safari"), Some(&long))).unwrap();
        assert_eq!(v["seq"], 3);
        assert_eq!(v["front_app"], "Safari");
        assert_eq!(v["selection"].as_str().unwrap().chars().count(), SELECTION_MAX);
        let v: serde_json::Value = serde_json::from_str(&context_json(4, None, Some("   \n"))).unwrap();
        assert!(v["selection"].is_null() && v["front_app"].is_null());
    }

    #[test]
    fn the_context_script_carries_data_only() {
        let s = context_script(&context_json(1, Some("a\"b</script>"), Some("x")));
        assert!(s.starts_with("window.__eriPillCtx={"));
        assert!(s.contains("eri-desktop-context"));
        // serde escapes the quote; the JSON stays one valid object literal
        let obj = &s["window.__eriPillCtx=".len()..s.find(";window.dispatchEvent").unwrap()];
        assert!(serde_json::from_str::<serde_json::Value>(obj).is_ok());
    }

    #[test]
    fn the_injected_script_is_wellformed_enough() {
        // balanced braces/parens (a cheap guard: the real check is a browser, see the SPEC)
        let count = |c: char| PILL_SCRIPT.chars().filter(|&x| x == c).count();
        assert_eq!(count('{'), count('}'));
        assert_eq!(count('('), count(')'));
        assert!(PILL_SCRIPT.contains("eri-pill:"));
        for hint in ["data-quick", "data-quick-h", "data-pill=\"open\"", "'legacy'", "'drag'"] {
            assert!(PILL_SCRIPT.contains(hint), "{hint}");
        }
    }
}

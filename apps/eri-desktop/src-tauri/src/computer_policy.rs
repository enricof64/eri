// SPDX-License-Identifier: AGPL-3.0-only
//! Computer use, phase 3: the policy that decides what the app may do on the person's computer. PURE: no window, no file, no clock of its
//! own, so every rule here is covered by `cargo test` on any OS. The channel (`device_channel.rs`, PR "phase 2") and the tools (phase 4)
//! call `decide` for every action; until they do, nothing here changes behaviour (hence `allow(dead_code)`).
//!
//! The rules come from the design (sections 4.3-5.4) and are, in order:
//!  1. the kill switch is engaged -> refuse everything (only the person re-arms it, from the native settings);
//!  2. level L0 (off) -> refuse;
//!  3. HARD REFUSALS no level and no approval can lift: the never-list of commands, blocked paths, apps on the privacy denylist
//!     (password managers, keychain, banking) for screen/keyboard/clipboard, typing into a secure field;
//!  4. metadata reads (`Meta`) run;
//!  5. L1 asks for everything else; L2/L3 run what the table below allows, and ask for the rest;
//!  6. automatic runs are rate capped (30 an hour), a turn with more than 10 actions asks once more.
//! An approval that expired is a refusal, never a yes. What a person approved is remembered per (tool, scope) for 24 h at L2/L3,
//! except for kinds that are never rememberable (deleting, sending data out, mouse/keyboard, screen, scripts).
#![allow(dead_code)]

use std::collections::{HashMap, VecDeque};
use std::sync::atomic::{AtomicBool, Ordering};

pub const AUTO_PER_HOUR: usize = 30;
pub const MAX_ACTIONS_PER_TURN: u32 = 10;
pub const REMEMBER_S: u64 = 24 * 3600;
pub const APPROVAL_TIMEOUT_S: u64 = 120;

#[derive(Clone, Copy, PartialEq, Eq, Debug, PartialOrd, Ord)]
pub enum Level {
    /// L0: the channel registers no tools. The default.
    Off = 0,
    /// L1: every action except metadata asks.
    AskAlways = 1,
    /// L2: reads inside granted folders and read-only commands run; the first use of anything else asks and is remembered 24 h.
    AskNew = 2,
    /// L3: L2 plus writes inside read/write grants, clipboard write and notifications; never the dangerous kinds.
    AutoLog = 3,
}

impl Level {
    pub fn from_u8(n: u8) -> Level {
        match n {
            1 => Level::AskAlways,
            2 => Level::AskNew,
            3 => Level::AutoLog,
            _ => Level::Off, // anything unknown is OFF, never a higher level
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Kind {
    /// names only: device info, front app, window list
    Meta,
    /// read a file/folder, search
    Read,
    /// write, append, move, copy, mkdir (before-image kept)
    Write,
    ClipboardRead,
    ClipboardWrite,
    Notify,
    /// open an app or a path
    Open,
    Command,
    /// move to the Trash (never a hard delete)
    Trash,
    Screenshot,
    /// mouse, keyboard, typing, scrolling
    Input,
    /// AppleScript / Shortcuts
    Script,
}

impl Kind {
    pub fn name(self) -> &'static str {
        match self {
            Kind::Meta => "meta",
            Kind::Read => "read",
            Kind::Write => "write",
            Kind::ClipboardRead => "clipboard_read",
            Kind::ClipboardWrite => "clipboard_write",
            Kind::Notify => "notify",
            Kind::Open => "open",
            Kind::Command => "command",
            Kind::Trash => "trash",
            Kind::Screenshot => "screenshot",
            Kind::Input => "input",
            Kind::Script => "script",
        }
    }
}

/// What the app knows about one requested action, computed natively from the REAL arguments (never from the model's `confirm_text`).
#[derive(Clone, Debug, Default)]
pub struct Facts<'a> {
    pub tool: &'a str,
    pub kind: Option<Kind>,
    /// the canonical path is inside a granted folder (read grant for reads, read/write grant for writes)
    pub in_read_grant: bool,
    pub in_write_grant: bool,
    /// the argv is on the read-only allowlist (`readonly_command`)
    pub readonly_command: bool,
    /// the action sends data off the computer (a URL with a query, `curl`, a remote target)
    pub egress: bool,
    /// a path or argument touches `blocked_path`
    pub blocked_path: bool,
    /// the front app (name, bundle id) for screen/keyboard/clipboard targets
    pub app: Option<(&'a str, &'a str)>,
    /// the focused element is a secure text field, or secure keyboard input is active
    pub secure_field: bool,
    /// what the approval and the remembered key are scoped to (a folder, an app name, a host)
    pub scope: &'a str,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Decision {
    Run { log: bool },
    /// ask on the computer; `remember` = a yes may be kept for 24 h
    Ask { remember: bool, why: &'static str },
    Refuse(&'static str),
}

/// Re-armable stop. Engaged by the shortcut, the tray item or "Deny and stop"; only the settings window re-arms it.
#[derive(Default)]
pub struct KillSwitch(AtomicBool);

impl KillSwitch {
    /// true if it was not engaged before
    pub fn engage(&self) -> bool {
        !self.0.swap(true, Ordering::SeqCst)
    }
    pub fn rearm(&self) {
        self.0.store(false, Ordering::SeqCst)
    }
    pub fn engaged(&self) -> bool {
        self.0.load(Ordering::SeqCst)
    }
}

/// At most `AUTO_PER_HOUR` automatic runs in any sliding hour.
#[derive(Default)]
pub struct RateCap {
    runs: VecDeque<u64>,
}

impl RateCap {
    /// Counts one run at `now` (seconds) if allowed.
    pub fn allow(&mut self, now: u64) -> bool {
        while self.runs.front().is_some_and(|t| now.saturating_sub(*t) >= 3600) {
            self.runs.pop_front();
        }
        if self.runs.len() >= AUTO_PER_HOUR {
            return false;
        }
        self.runs.push_back(now);
        true
    }
}

/// "I already said yes to this" for 24 hours, per (tool, scope).
#[derive(Default)]
pub struct Remembered(HashMap<String, u64>);

impl Remembered {
    pub fn key(tool: &str, scope: &str) -> String {
        format!("{tool}\u{1f}{scope}")
    }
    pub fn remember(&mut self, tool: &str, scope: &str, now: u64) {
        self.0.insert(Self::key(tool, scope), now);
    }
    pub fn has(&self, tool: &str, scope: &str, now: u64) -> bool {
        self.0.get(&Self::key(tool, scope)).is_some_and(|t| now.saturating_sub(*t) < REMEMBER_S)
    }
    /// The switch went off, a lock, a sleep or the kill switch: every yes is forgotten.
    pub fn clear(&mut self) {
        self.0.clear();
    }
}

/// Kinds a yes is never kept for: each use asks again.
fn never_rememberable(k: Kind, f: &Facts) -> bool {
    f.egress || matches!(k, Kind::Trash | Kind::Screenshot | Kind::Input | Kind::Script | Kind::ClipboardRead)
        || (k == Kind::Command && !f.readonly_command)
}

pub struct Ctx<'a> {
    pub level: Level,
    pub kill: &'a KillSwitch,
    pub remembered: &'a Remembered,
    pub cap: &'a mut RateCap,
    /// actions already executed in this turn
    pub turn_count: u32,
    /// seconds, any monotonic-enough clock
    pub now: u64,
}

pub fn decide(f: &Facts, c: &mut Ctx) -> Decision {
    let Some(kind) = f.kind else { return Decision::Refuse("unknown_tool") };
    if c.kill.engaged() {
        return Decision::Refuse("stopped");
    }
    if c.level == Level::Off {
        return Decision::Refuse("off");
    }
    // hard refusals: nothing lifts them
    if f.blocked_path {
        return Decision::Refuse("blocked_path");
    }
    if let Some((name, bundle)) = f.app {
        if matches!(kind, Kind::Screenshot | Kind::Input | Kind::ClipboardRead | Kind::Script) && crate::pill::app_denied(name, bundle) {
            return Decision::Refuse("denied_app");
        }
    }
    if kind == Kind::Input && f.secure_field {
        return Decision::Refuse("secure_field");
    }
    if kind == Kind::Meta {
        return Decision::Run { log: true };
    }
    let never_keep = never_rememberable(kind, f);
    let ask = |remember: bool, why: &'static str| Decision::Ask { remember: remember && !never_keep, why };
    if c.level == Level::AskAlways {
        return ask(false, "level");
    }
    // what may run without asking at L2/L3
    let auto = match kind {
        Kind::Read => f.in_read_grant && !f.egress,
        Kind::Command => f.readonly_command && !f.egress,
        Kind::Write => c.level == Level::AutoLog && f.in_write_grant && !f.egress,
        Kind::ClipboardWrite | Kind::Notify => c.level == Level::AutoLog,
        _ => false, // Open, ClipboardRead, Trash, Screenshot, Input, Script: never automatic
    };
    let remembered = !never_keep && c.remembered.has(f.tool, f.scope, c.now);
    if !(auto || remembered) {
        return ask(true, "first_use");
    }
    if c.turn_count >= MAX_ACTIONS_PER_TURN {
        return ask(false, "batch");
    }
    if !c.cap.allow(c.now) {
        return ask(false, "rate_cap");
    }
    Decision::Run { log: true }
}

// ── commands ────────────────────────────────────────────────────────────────

fn base(arg: &str) -> String {
    arg.rsplit('/').next().unwrap_or(arg).to_lowercase()
}

/// Commands refused even if the person says yes (design 4.4). Looks at the whole argv, so `env sudo` or `xargs rm -rf` do not slip by.
pub fn never_command(argv: &[String]) -> Option<&'static str> {
    const ALWAYS: [&str; 9] = ["sudo", "su", "doas", "security", "osascript", "dd", "mkfs", "chroot", "pkexec"];
    for (i, a) in argv.iter().enumerate() {
        let b = base(a);
        if ALWAYS.contains(&b.as_str()) || b.starts_with("mkfs.") {
            return Some("never_command");
        }
        if b == "launchctl" && argv.get(i + 1).map(|s| s.as_str()) != Some("list") {
            return Some("never_command");
        }
        if b == "diskutil" && argv[i + 1..].iter().any(|s| s.to_lowercase().starts_with("erase") || s.to_lowercase().starts_with("secureerase")) {
            return Some("never_command");
        }
        if b == "rm" {
            let rest = &argv[i + 1..];
            if rest.iter().any(|s| s == "--recursive" || s == "--force" || (s.starts_with('-') && !s.starts_with("--") && s.chars().any(|c| matches!(c, 'r' | 'R' | 'f')))) {
                return Some("use_trash");
            }
        }
        if b == "chmod" || b == "chown" {
            if argv[i + 1..].iter().any(|s| s == "-R" || s == "--recursive") {
                return Some("never_command");
            }
        }
    }
    if argv.iter().skip(1).any(|a| blocked_path(a)) {
        return Some("blocked_path");
    }
    None
}

/// Commands that send data off the computer: allowed only with an explicit approval that cannot be remembered.
pub fn command_egress(argv: &[String]) -> bool {
    argv.iter().any(|a| matches!(base(a).as_str(), "curl" | "wget" | "nc" | "ncat" | "ssh" | "scp" | "sftp" | "rsync" | "ftp" | "telnet"))
}

/// A shell is an escape hatch: `sh -c "..."` is asked every time and shown verbatim.
pub fn needs_shell(argv: &[String]) -> bool {
    matches!(argv.first().map(|a| base(a)).as_deref(), Some("sh" | "bash" | "zsh" | "fish" | "dash" | "ksh" | "env" | "xargs" | "eval" | "exec" | "nohup" | "time" | "watch"))
}

/// The read-only allowlist. Fail-closed: anything not understood is not read-only.
pub fn readonly_command(argv: &[String]) -> bool {
    let Some(first) = argv.first() else { return false };
    if never_command(argv).is_some() || command_egress(argv) || needs_shell(argv) {
        return false;
    }
    let rest = &argv[1..];
    let has = |p: &dyn Fn(&str) -> bool| rest.iter().any(|a| p(a));
    match base(first).as_str() {
        "ls" | "cat" | "head" | "tail" | "wc" | "stat" | "which" | "pwd" | "uname" | "sw_vers" => true,
        "date" => !has(&|a| a == "-s" || a == "--set" || a.starts_with("--set=") || a == "-f"),
        "file" => !has(&|a| a == "-C" || a == "--compile" || a.starts_with("-m")),
        "grep" => !has(&|a| a.starts_with("--include-from")),
        "rg" => !has(&|a| a.starts_with("--pre") || a == "--hostname-bin"),
        "find" => !has(&|a| matches!(a, "-exec" | "-execdir" | "-ok" | "-okdir" | "-delete" | "-fprint" | "-fprint0" | "-fprintf" | "-fls")),
        "git" => {
            matches!(rest.first().map(|s| s.as_str()), Some("status" | "log" | "diff" | "show"))
                && !has(&|a| a.starts_with("--output") || a == "-O" || a.starts_with("--ext-diff") || a.starts_with("--textconv") || a == "-c" || a.starts_with("--exec-path") || a.starts_with("--git-dir") || a.starts_with("--work-tree"))
        }
        _ => false,
    }
}

// ── paths ───────────────────────────────────────────────────────────────────

/// Paths that stay blocked even inside a grant (design 4.5). Works on the text of a (canonical) path or an argument; case-folded.
pub fn blocked_path(p: &str) -> bool {
    let l = p.replace('\\', "/").to_lowercase();
    const DIRS: [&str; 12] = ["/.ssh", "/.gnupg", "/.aws", "/.kube", "/.config/gcloud", "/library/keychains", "/launchagents", "/launchdaemons",
        "/.password-store", "/.docker/config", "/.config/gh", "/.netrc"];
    if DIRS.iter().any(|d| l.contains(d) && (l.contains(&format!("{d}/")) || l.ends_with(d))) {
        return true;
    }
    const PROFILES: [&str; 8] = ["/library/application support/google/chrome", "/library/application support/firefox", "/library/application support/microsoft edge",
        "/library/application support/brave", "/library/safari", "/library/cookies", "/library/application support/1password", "/library/application support/eri"];
    if PROFILES.iter().any(|d| l.contains(d)) {
        return true;
    }
    let name = l.rsplit('/').next().unwrap_or("");
    name == ".env" || name.starts_with(".env.") || name.starts_with("id_rsa") || name.starts_with("id_ed25519") || name.starts_with("id_ecdsa") || name.starts_with("id_dsa")
        || name.ends_with(".pem") || name.ends_with(".key") || name.ends_with(".kdbx") || name.ends_with(".keychain") || name.ends_with(".keychain-db") || name.ends_with(".p12") || name.ends_with(".pfx")
        || name == "login data" || name == "cookies" || name == "cookies.sqlite" || name == "logins.json" || name == "key4.db"
        || [".zshrc", ".bashrc", ".bash_profile", ".zprofile", ".profile", ".zshenv", ".zlogin"].contains(&name)
        || name == "device.json" || name == "config.json" && l.contains("/eri")
        || (l.ends_with("/.git/config"))
}

// ── redaction ───────────────────────────────────────────────────────────────

fn secret_like(tok: &str) -> bool {
    let t = tok.trim_matches(|c: char| !c.is_ascii_alphanumeric() && c != '_' && c != '-' && c != '.');
    const PREFIXES: [&str; 12] = ["sk-", "sbmcp_", "sbdesk_", "ghp_", "gho_", "github_pat_", "xoxb-", "xoxp-", "xoxa-", "eyj", "akia", "glpat-"];
    let low = t.to_lowercase();
    (PREFIXES.iter().any(|p| low.starts_with(p)) && t.len() >= 16) || (low.starts_with("akia") && t.len() == 20)
}

/// Text that goes back to the server or into a log: tokens, `Authorization:` values, PEM blocks and `password=…` values are replaced.
/// Returns the clean text and whether anything was found. Best effort by shape, not a promise of completeness.
pub fn redact(text: &str) -> (String, bool) {
    let mut hit = false;
    let mut out = String::with_capacity(text.len());
    let mut in_pem = false;
    for line in text.lines() {
        let l = line.to_lowercase();
        if l.contains("-----begin") && l.contains("key-----") {
            in_pem = true;
            hit = true;
            out.push_str("[redacted key]\n");
            continue;
        }
        if in_pem {
            if l.contains("-----end") {
                in_pem = false;
            }
            continue;
        }
        if l.trim_start().starts_with("authorization:") || l.trim_start().starts_with("proxy-authorization:") || l.trim_start().starts_with("cookie:") || l.trim_start().starts_with("set-cookie:") {
            hit = true;
            out.push_str("[redacted header]\n");
            continue;
        }
        let mut words: Vec<String> = Vec::new();
        let mut next_is_value = false;
        for w in line.split(' ') {
            let lw = w.to_lowercase();
            let key_assign = ["password", "passwd", "secret", "token", "api_key", "apikey", "api-key", "private_key"].iter().find(|k| lw.contains(*k));
            if next_is_value && w.len() >= 6 {
                hit = true;
                words.push("[redacted]".into());
                next_is_value = false;
                continue;
            }
            next_is_value = false;
            if secret_like(w) {
                hit = true;
                words.push("[redacted]".into());
            } else if let (Some(_), Some(eq)) = (key_assign, w.find(['=', ':'])) {
                let (k, v) = w.split_at(eq + 1);
                if v.trim_matches(['"', '\'']).len() >= 6 {
                    hit = true;
                    words.push(format!("{k}[redacted]"));
                } else if v.is_empty() {
                    next_is_value = true;
                    words.push(w.to_string());
                } else {
                    words.push(w.to_string());
                }
            } else {
                words.push(w.to_string());
            }
        }
        out.push_str(&words.join(" "));
        out.push('\n');
    }
    if !text.ends_with('\n') {
        out.pop();
    }
    (out, hit)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn v(a: &[&str]) -> Vec<String> {
        a.iter().map(|s| s.to_string()).collect()
    }

    struct Env {
        kill: KillSwitch,
        rem: Remembered,
        cap: RateCap,
    }
    fn env() -> Env {
        Env { kill: KillSwitch::default(), rem: Remembered::default(), cap: RateCap::default() }
    }
    fn run(e: &mut Env, level: Level, f: &Facts, turn: u32, now: u64) -> Decision {
        decide(f, &mut Ctx { level, kill: &e.kill, remembered: &e.rem, cap: &mut e.cap, turn_count: turn, now })
    }
    fn f(tool: &'static str, kind: Kind) -> Facts<'static> {
        Facts { tool, kind: Some(kind), scope: "~/Documents/ERI", ..Facts::default() }
    }

    #[test]
    fn off_is_the_default_and_unknown_levels_are_off() {
        assert_eq!(Level::from_u8(0), Level::Off);
        assert_eq!(Level::from_u8(200), Level::Off);
        let mut e = env();
        assert_eq!(run(&mut e, Level::Off, &f("computer.device_info", Kind::Meta), 0, 0), Decision::Refuse("off"));
        assert_eq!(run(&mut e, Level::AutoLog, &Facts { tool: "x", kind: None, ..Facts::default() }, 0, 0), Decision::Refuse("unknown_tool"));
    }

    #[test]
    fn the_kill_switch_beats_everything_until_rearmed() {
        let mut e = env();
        assert!(e.kill.engage() && !e.kill.engage());
        assert_eq!(run(&mut e, Level::AutoLog, &f("computer.device_info", Kind::Meta), 0, 0), Decision::Refuse("stopped"));
        e.kill.rearm();
        assert_eq!(run(&mut e, Level::AskAlways, &f("computer.device_info", Kind::Meta), 0, 0), Decision::Run { log: true });
    }

    #[test]
    fn l1_asks_for_everything_but_metadata() {
        let mut e = env();
        let mut r = f("computer.read_file", Kind::Read);
        r.in_read_grant = true;
        assert_eq!(run(&mut e, Level::AskAlways, &r, 0, 0), Decision::Ask { remember: false, why: "level" });
    }

    #[test]
    fn l2_reads_in_grants_and_readonly_commands_run_the_rest_asks_and_is_remembered() {
        let mut e = env();
        let mut r = f("computer.read_file", Kind::Read);
        assert!(matches!(run(&mut e, Level::AskNew, &r, 0, 0), Decision::Ask { .. }), "outside a grant");
        r.in_read_grant = true;
        assert_eq!(run(&mut e, Level::AskNew, &r, 0, 1), Decision::Run { log: true });
        let mut w = f("computer.write_file", Kind::Write);
        w.in_write_grant = true;
        assert_eq!(run(&mut e, Level::AskNew, &w, 0, 2), Decision::Ask { remember: true, why: "first_use" });
        e.rem.remember(w.tool, w.scope, 2);
        assert_eq!(run(&mut e, Level::AskNew, &w, 0, 3), Decision::Run { log: true });
        assert!(matches!(run(&mut e, Level::AskNew, &w, 0, 2 + REMEMBER_S + 1), Decision::Ask { .. }), "24 h later it asks again");
        let mut c = f("computer.run_command", Kind::Command);
        c.readonly_command = true;
        assert_eq!(run(&mut e, Level::AskNew, &c, 0, 4), Decision::Run { log: true });
        c.readonly_command = false;
        assert_eq!(run(&mut e, Level::AskNew, &c, 0, 5), Decision::Ask { remember: false, why: "first_use" });
    }

    #[test]
    fn l3_adds_writes_in_grants_clipboard_and_notify_but_never_the_dangerous_kinds() {
        let mut e = env();
        let mut w = f("computer.write_file", Kind::Write);
        w.in_write_grant = true;
        assert_eq!(run(&mut e, Level::AutoLog, &w, 0, 0), Decision::Run { log: true });
        w.egress = true;
        assert!(matches!(run(&mut e, Level::AutoLog, &w, 0, 0), Decision::Ask { remember: false, .. }));
        assert_eq!(run(&mut e, Level::AutoLog, &f("computer.notify", Kind::Notify), 0, 0), Decision::Run { log: true });
        for (t, k) in [("computer.trash", Kind::Trash), ("computer.screenshot", Kind::Screenshot), ("computer.mouse", Kind::Input), ("computer.applescript", Kind::Script),
                       ("computer.clipboard_read", Kind::ClipboardRead), ("computer.open_app", Kind::Open)] {
            let mut x = f(t, k);
            x.in_read_grant = true;
            x.in_write_grant = true;
            let d = run(&mut e, Level::AutoLog, &x, 0, 0);
            assert!(matches!(d, Decision::Ask { .. }), "{t}: {d:?}");
            // a remembered yes does not turn the never-automatic kinds into automatic ones either
            e.rem.remember(t, x.scope, 0);
            assert!(matches!(run(&mut e, Level::AutoLog, &x, 0, 1), Decision::Ask { .. }) || k == Kind::Open, "{t}");
        }
    }

    #[test]
    fn some_yes_answers_are_never_kept() {
        let mut e = env();
        for (t, k) in [("computer.trash", Kind::Trash), ("computer.mouse", Kind::Input), ("computer.screenshot", Kind::Screenshot)] {
            assert_eq!(run(&mut e, Level::AskNew, &f(t, k), 0, 0), Decision::Ask { remember: false, why: "first_use" }, "{t}");
        }
        let mut o = f("computer.open_url", Kind::Open);
        o.egress = true;
        assert_eq!(run(&mut e, Level::AskNew, &o, 0, 0), Decision::Ask { remember: false, why: "first_use" });
        assert_eq!(run(&mut e, Level::AskNew, &f("computer.open_app", Kind::Open), 0, 0), Decision::Ask { remember: true, why: "first_use" });
    }

    #[test]
    fn hard_refusals_beat_every_level() {
        let mut e = env();
        let mut b = f("computer.read_file", Kind::Read);
        b.in_read_grant = true;
        b.blocked_path = true;
        assert_eq!(run(&mut e, Level::AutoLog, &b, 0, 0), Decision::Refuse("blocked_path"));
        let mut s = f("computer.screenshot", Kind::Screenshot);
        s.app = Some(("1Password 7", "com.agilebits.onepassword7"));
        assert_eq!(run(&mut e, Level::AutoLog, &s, 0, 0), Decision::Refuse("denied_app"));
        s.kind = Some(Kind::Input);
        s.app = Some(("Safari", "com.apple.Safari"));
        s.secure_field = true;
        assert_eq!(run(&mut e, Level::AskAlways, &s, 0, 0), Decision::Refuse("secure_field"));
        s.secure_field = false;
        assert!(matches!(run(&mut e, Level::AskAlways, &s, 0, 0), Decision::Ask { .. }), "a normal app is asked, not refused");
    }

    #[test]
    fn rate_cap_and_batch_limit() {
        let mut e = env();
        let mut r = f("computer.read_file", Kind::Read);
        r.in_read_grant = true;
        for i in 0..AUTO_PER_HOUR as u64 {
            assert_eq!(run(&mut e, Level::AskNew, &r, 0, i), Decision::Run { log: true }, "{i}");
        }
        assert_eq!(run(&mut e, Level::AskNew, &r, 0, 100), Decision::Ask { remember: false, why: "rate_cap" });
        assert_eq!(run(&mut e, Level::AskNew, &r, 0, 3700), Decision::Run { log: true }, "a sliding hour: the old runs expired");
        let mut e = env();
        assert_eq!(run(&mut e, Level::AskNew, &r, MAX_ACTIONS_PER_TURN, 0), Decision::Ask { remember: false, why: "batch" });
        assert_eq!(run(&mut e, Level::AskNew, &r, MAX_ACTIONS_PER_TURN - 1, 0), Decision::Run { log: true });
    }

    #[test]
    fn never_list_of_commands() {
        for bad in [&["sudo", "ls"][..], &["env", "sudo", "ls"], &["/usr/bin/su"], &["osascript", "-e", "x"], &["security", "find-generic-password"],
                    &["launchctl", "unload", "x"], &["diskutil", "eraseDisk", "x"], &["dd", "if=/dev/zero"], &["mkfs.ext4", "/dev/x"], &["chmod", "-R", "777", "/"],
                    &["rm", "-rf", "x"], &["rm", "-r", "x"], &["rm", "-fr", "x"], &["rm", "--recursive", "x"], &["cat", "/Users/a/.ssh/id_rsa"], &["ls", "~/.aws/credentials"],
                    &["xargs", "sudo"], &["SUDO"]] {
            assert!(never_command(&v(bad)).is_some(), "{bad:?}");
        }
        for ok in [&["ls", "-la"][..], &["launchctl", "list"], &["rm", "file.txt"], &["git", "status"], &["curl", "https://example.org"]] {
            assert!(never_command(&v(ok)).is_none(), "{ok:?}");
        }
        assert!(command_egress(&v(&["curl", "x"])) && command_egress(&v(&["/usr/bin/ssh", "h"])) && !command_egress(&v(&["ls"])));
        assert!(needs_shell(&v(&["bash", "-c", "x"])) && needs_shell(&v(&["env", "A=1", "ls"])) && !needs_shell(&v(&["ls"])));
    }

    #[test]
    fn readonly_allowlist_is_strict() {
        for ok in [&["ls", "-la", "x"][..], &["cat", "a.txt"], &["head", "-n", "5", "a"], &["wc", "-l", "a"], &["file", "a"], &["stat", "a"], &["grep", "-n", "x", "a"],
                   &["rg", "foo"], &["find", ".", "-name", "x"], &["git", "status"], &["git", "log", "--oneline"], &["git", "diff"], &["git", "show", "HEAD"], &["which", "ls"],
                   &["pwd"], &["date"], &["uname", "-a"], &["sw_vers"]] {
            assert!(readonly_command(&v(ok)), "{ok:?}");
        }
        for bad in [&[][..], &["find", ".", "-exec", "rm", "{}", ";"], &["find", ".", "-delete"], &["find", ".", "-fprint", "x"], &["rg", "--pre", "sh", "x"], &["git", "diff", "--output=x"],
                    &["git", "commit"], &["git", "-c", "core.pager=sh", "log"], &["git", "push"], &["date", "-s", "x"], &["file", "-C"], &["python3", "x.py"], &["rm", "x"], &["touch", "x"],
                    &["curl", "x"], &["sh", "-c", "ls"], &["cat", "/home/a/.env"], &["sudo", "ls"], &["tee", "x"], &["sed", "-i", "x"]] {
            assert!(!readonly_command(&v(bad)), "{bad:?}");
        }
    }

    #[test]
    fn blocked_paths() {
        for p in ["/Users/a/.ssh/id_rsa", "/Users/a/.ssh", "/Users/a/.aws/credentials", "/Users/a/Library/Keychains/login.keychain-db", "/x/.env", "/x/.env.production",
                  "/x/server.PEM", "/x/a.kdbx", "/Users/a/Library/Application Support/Google/Chrome/Default/Login Data", "/Users/a/Library/LaunchAgents/a.plist", "/Users/a/.zshrc",
                  "/Users/a/Library/Application Support/ERI/config.json", "/repo/.git/config", "C:\\Users\\a\\.ssh\\id_ed25519", "/Users/a/.config/gcloud/x.json"] {
            assert!(blocked_path(p), "{p}");
        }
        for p in ["/Users/a/Documents/ERI/notes.txt", "/Users/a/Downloads/photo.png", "/Users/a/Documents/.sshnotes.txt", "/Users/a/Documents/key-notes.md", "/Users/a/.environment-notes"] {
            assert!(!blocked_path(p), "{p}");
        }
    }

    #[test]
    fn redaction() {
        // fixtures are assembled at run time: a literal that LOOKS like a secret would (rightly) trip the repo's secret scanners
        let pem = |w: &str| format!("-----{w} {} KEY-----", "PRIVATE");
        let (t, hit) = redact(&format!("Authorization: Bearer abc\nhello\n{}\nMIIE\n{}\nnext line", pem("BEGIN"), pem("END")));
        assert!(hit && !t.contains("abc") && !t.contains("MIIE") && t.contains("hello") && t.contains("next line"), "{t}");
        let (dev, gh) = (["sbdesk", "_", &"A".repeat(43)].concat(), ["gh", "p_", &"b".repeat(36)].concat());
        let (t, hit) = redact(&format!("token {dev} and {gh}"));
        assert!(hit && !t.contains(&dev[..12]) && !t.contains(&gh[..8]), "{t}");
        let (t, hit) = redact(&format!("db password={} ok", "x".repeat(10)));
        assert!(hit && !t.contains(&"x".repeat(10)) && t.contains("ok"), "{t}");
        let (t, hit) = redact(&format!("API_KEY: '{}{}'", "sk", format!("-live-{}", "9".repeat(12))));
        assert!(hit && !t.contains(&"9".repeat(12)), "{t}");
        let (t, hit) = redact("nothing secret here, a token is a thing\n");
        assert!(!hit && t == "nothing secret here, a token is a thing\n", "{t:?}");
        let (aws, jwt) = (["AK", "IA", &"B".repeat(16)].concat(), ["ey", "J", "hbGciOiJIUzI1NiJ9.e30.abcdefghij"].concat());
        let (t, hit) = redact(&format!("{aws} and {jwt}"));
        assert!(hit && !t.contains(&aws[..8]) && !t.contains("eyJhbG"), "{t}");
    }
}

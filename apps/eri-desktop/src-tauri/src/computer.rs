// SPDX-License-Identifier: AGPL-3.0-only
//! Computer use, phase 3b: the controller that puts the pure rules (`computer_policy`) and the log (`action_log`) in front of every action
//! the server asks for. It implements `device_channel::Host`. Everything platform-specific (the approval window, the clock, the tray, the
//! config file) is behind two small traits, so the whole decision path is unit-tested with fakes on any OS.
//!
//! Flow of one action: locked? -> `decide` -> (run | refuse | ask the person on THIS computer) -> execute -> log. The approval text is built
//! here from the real arguments, never from the server's `confirm_text`. Stop (shortcut, tray, "Deny and stop") engages the kill switch,
//! forgets every remembered yes, dismisses the approval windows and switches computer use off in `config.json`.

use crate::action_log::{self, Entry};
use crate::computer_policy::{self as policy, Ctx, Decision, Facts, KillSwitch, Kind, Level, RateCap, Remembered};
use crate::device_channel::{self as dc, Host};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};

/// A computer that has seen no keyboard or mouse for this long drops computer use to off (at L2 and above).
pub const IDLE_LIMIT_S: u64 = 30 * 60;

#[derive(Clone, Debug, PartialEq)]
pub enum Verdict {
    Allow { remember: bool },
    Deny,
    /// "Deny and stop ERI"
    DenyAndStop,
    /// nobody answered in time: never a yes
    Expired,
}

#[derive(Clone, Debug, PartialEq, serde::Serialize)]
pub struct Request {
    pub id: String,
    pub tool: String,
    /// built natively from the real arguments
    pub summary: String,
    pub class: String,
    pub why: String,
    /// may a yes be kept for 24 h
    pub remember_ok: bool,
}

/// Shows the question to the person, on this computer, and waits (at most `APPROVAL_TIMEOUT_S`).
pub trait Approver: Send + Sync {
    fn ask(&self, r: &Request) -> Verdict;
    /// that one question is moot (the server gave up)
    fn cancel(&self, id: &str);
    /// stop, lock, switch off: every open question is answered "no"
    fn dismiss_all(&self);
}

pub trait Env: Send + Sync {
    fn now(&self) -> u64;
    /// `Off` unless the person's switch is on
    fn level(&self) -> Level;
    fn config_path(&self) -> PathBuf;
    fn locked(&self) -> bool;
    /// the person stopped it: persist "computer use off"
    fn switched_off_by_stop(&self);
    /// an action is starting (true) or finished (false): the always-visible indicator
    fn activity(&self, running: bool);
}

pub struct Controller {
    pub kill: KillSwitch,
    remembered: Mutex<Remembered>,
    cap: Mutex<RateCap>,
    turns: Mutex<HashMap<String, u32>>,
    approver: Arc<dyn Approver>,
    env: Arc<dyn Env>,
}

/// What a tool is, from its name. Phase 3b knows one tool; the file/clipboard/command tools of phase 4 are added here with their kind.
fn tool_kind(name: &str) -> Option<Kind> {
    match name {
        dc::TOOL_DEVICE_INFO => Some(Kind::Meta),
        // stand-ins for the dangerous kinds of phase 4, so the ask / remember / cap paths are exercised now
        #[cfg(test)]
        "test.write" => Some(Kind::Write),
        #[cfg(test)]
        "test.notify" => Some(Kind::Notify),
        _ => None,
    }
}

/// The question text, from the real arguments. Unknown arguments are shown (redacted and clipped), never hidden.
pub fn describe(name: &str, args: &Value) -> String {
    match name {
        dc::TOOL_DEVICE_INFO => "Read the system, architecture and app version of this computer".into(),
        _ => {
            // pretty-printed so the redactor sees `"token": "value"` as separate words
            let raw = serde_json::to_string_pretty(args).unwrap_or_default();
            let (clean, _) = policy::redact(&raw);
            let clean = clean.split_whitespace().collect::<Vec<_>>().join(" ");
            format!("{name} {}", clean.chars().filter(|c| !c.is_control()).take(200).collect::<String>())
        }
    }
}

fn fail(error: &str) -> Value {
    json!({"ok": false, "error": error})
}

impl Controller {
    pub fn new(approver: Arc<dyn Approver>, env: Arc<dyn Env>) -> Controller {
        Controller { kill: KillSwitch::default(), remembered: Mutex::default(), cap: Mutex::default(), turns: Mutex::default(), approver, env }
    }

    fn log(&self, tool: &str, kind: &str, decision: &str, by: &str, args: &Value, turn: &str, status: &str) {
        let e = Entry { ts: self.env.now(), tool: tool.into(), class: kind.into(), decision: decision.into(), decided_by: by.into(), args_hash: action_log::hash_args(&args.to_string()),
                        target: String::new(), turn_id: turn.into(), status: status.into(), bytes: None, exit_code: None };
        if action_log::append(&self.env.config_path(), &e).is_err() {
            eprintln!("computer use: the action log could not be written");
        }
    }

    /// The person (or the lock) ended it: kill switch, forget every yes, close every question, switch off in the config.
    pub fn stop(&self) {
        if self.kill.engage() {
            self.log("stop", "stop", "stopped", "kill_switch", &Value::Null, "", "ok");
        }
        self.remembered.lock().unwrap().clear();
        self.approver.dismiss_all();
        self.env.switched_off_by_stop();
    }

    /// Screen locked or the computer going to sleep: nothing stays approved and no question stays open.
    pub fn on_lock(&self) {
        self.remembered.lock().unwrap().clear();
        self.approver.dismiss_all();
    }

    fn execute(&self, name: &str) -> Value {
        match name {
            dc::TOOL_DEVICE_INFO => json!({"ok": true, "result": dc::device_info(self.env.locked())}),
            #[cfg(test)]
            "test.write" | "test.notify" => json!({"ok": true, "result": {}}),
            _ => fail("not_supported"),
        }
    }
}

impl Host for Controller {
    fn enabled(&self) -> bool {
        self.env.level() != Level::Off && !self.kill.engaged()
    }

    fn locked(&self) -> bool {
        self.env.locked()
    }

    fn run(&self, id: &str, name: &str, args: &Value, turn_id: &str) -> Value {
        let kind_name = tool_kind(name).map(Kind::name).unwrap_or("unknown");
        if self.env.locked() {
            self.log(name, kind_name, "refused:locked", "policy", args, turn_id, "error:device_locked");
            return fail("device_locked");
        }
        let level = self.env.level();
        let now = self.env.now();
        let facts = Facts { tool: name, kind: tool_kind(name), scope: "", ..Facts::default() };
        let count = *self.turns.lock().unwrap().get(turn_id).unwrap_or(&0);
        let decision = {
            let rem = self.remembered.lock().unwrap();
            let mut cap = self.cap.lock().unwrap();
            policy::decide(&facts, &mut Ctx { level, kill: &self.kill, remembered: &rem, cap: &mut cap, turn_count: count, now })
        };
        let by = format!("policy:L{}", level as u8);
        let by_person;
        let who: &str = match decision {
            Decision::Refuse(why) => {
                self.log(name, kind_name, &format!("refused:{why}"), &by, args, turn_id, &format!("error:{why}"));
                // "off" looks like an absent device to the model: it must not learn how the person configured it
                return fail(if why == "off" { "device_offline" } else if why == "unknown_tool" { "not_supported" } else { why });
            }
            Decision::Run { .. } => &by,
            Decision::Ask { remember, why } => {
                let req = Request { id: id.into(), tool: name.into(), summary: describe(name, args), class: kind_name.into(), why: why.into(), remember_ok: remember };
                let verdict = self.approver.ask(&req);
                // the kill switch or the lock may have fired while the question was open
                if self.kill.engaged() {
                    self.log(name, kind_name, "stopped", "kill_switch", args, turn_id, "cancelled");
                    return fail("stopped");
                }
                if self.env.locked() {
                    self.log(name, kind_name, "refused:locked", "policy", args, turn_id, "error:device_locked");
                    return fail("device_locked");
                }
                match verdict {
                    Verdict::Allow { remember: keep } => {
                        if keep && remember {
                            self.remembered.lock().unwrap().remember(name, facts.scope, self.env.now());
                        }
                        by_person = "person".to_string();
                        &by_person
                    }
                    Verdict::Deny => {
                        self.log(name, kind_name, "ask_denied", "person", args, turn_id, "error:denied");
                        return fail("denied");
                    }
                    Verdict::Expired => {
                        self.log(name, kind_name, "ask_expired", "timeout", args, turn_id, "error:expired");
                        return fail("expired");
                    }
                    Verdict::DenyAndStop => {
                        self.log(name, kind_name, "ask_denied", "person", args, turn_id, "error:denied");
                        self.stop();
                        return fail("stopped");
                    }
                }
            }
        };
        self.env.activity(true);
        let mut out = self.execute(name);
        self.env.activity(false);
        *self.turns.lock().unwrap().entry(turn_id.into()).or_insert(0) += 1;
        let ok = out.get("ok").and_then(Value::as_bool) == Some(true);
        let decision_text = if who == "person" { "ask_approved" } else { "run" };
        self.log(name, kind_name, decision_text, who, args, turn_id, if ok { "ok" } else { "error" });
        if let Some(o) = out.as_object_mut() {
            o.insert("decided_by".into(), format!("desktop:{who}").into());
        }
        out
    }

    fn cancel(&self, id: &str) {
        self.approver.cancel(id);
    }
}

// ── lock, idle ──────────────────────────────────────────────────────────────

#[derive(Debug, PartialEq)]
pub enum Transition {
    Locked,
    Unlocked,
    None,
}

/// Remembers the last lock state seen by the poller and says when it changed.
#[derive(Default)]
pub struct LockWatch(bool);

impl LockWatch {
    pub fn update(&mut self, locked_now: bool) -> Transition {
        let t = match (self.0, locked_now) {
            (false, true) => Transition::Locked,
            (true, false) => Transition::Unlocked,
            _ => Transition::None,
        };
        self.0 = locked_now;
        t
    }
}

/// At L2 and above an idle computer drops computer use to off; at L1 every action asks anyway.
pub fn idle_should_stop(level: Level, idle_s: Option<u64>) -> bool {
    level >= Level::AskNew && idle_s.is_some_and(|s| s >= IDLE_LIMIT_S)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicBool, AtomicU64, AtomicU8, Ordering};

    struct FakeEnv {
        level: AtomicU8,
        locked: AtomicBool,
        now: AtomicU64,
        stopped: AtomicBool,
        busy: Mutex<Vec<bool>>,
        path: PathBuf,
    }
    impl Env for FakeEnv {
        fn now(&self) -> u64 {
            self.now.load(Ordering::SeqCst)
        }
        fn level(&self) -> Level {
            Level::from_u8(self.level.load(Ordering::SeqCst))
        }
        fn config_path(&self) -> PathBuf {
            self.path.clone()
        }
        fn locked(&self) -> bool {
            self.locked.load(Ordering::SeqCst)
        }
        fn switched_off_by_stop(&self) {
            self.stopped.store(true, Ordering::SeqCst);
            self.level.store(0, Ordering::SeqCst);
        }
        fn activity(&self, r: bool) {
            self.busy.lock().unwrap().push(r);
        }
    }

    struct FakeApprover {
        answer: Mutex<Verdict>,
        asked: Mutex<Vec<Request>>,
        dismissed: AtomicBool,
    }
    impl Approver for FakeApprover {
        fn ask(&self, r: &Request) -> Verdict {
            self.asked.lock().unwrap().push(r.clone());
            self.answer.lock().unwrap().clone()
        }
        fn cancel(&self, _id: &str) {}
        fn dismiss_all(&self) {
            self.dismissed.store(true, Ordering::SeqCst);
        }
    }

    fn setup(level: u8, answer: Verdict, tag: &str) -> (Controller, Arc<FakeEnv>, Arc<FakeApprover>) {
        let dir = std::env::temp_dir().join(format!("eri-ctl-{tag}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        let env = Arc::new(FakeEnv { level: AtomicU8::new(level), locked: AtomicBool::new(false), now: AtomicU64::new(1_000_000), stopped: AtomicBool::new(false), busy: Mutex::default(), path: dir.join("config.json") });
        let ap = Arc::new(FakeApprover { answer: Mutex::new(answer), asked: Mutex::default(), dismissed: AtomicBool::new(false) });
        (Controller::new(ap.clone(), env.clone()), env, ap)
    }
    fn err(v: &Value) -> Option<&str> {
        v["error"].as_str()
    }

    #[test]
    fn off_looks_like_an_absent_device_and_is_logged() {
        let (c, env, ap) = setup(0, Verdict::Deny, "off");
        assert!(!c.enabled());
        let r = c.run("a1", dc::TOOL_DEVICE_INFO, &json!({}), "t");
        assert_eq!((r["ok"].as_bool(), err(&r)), (Some(false), Some("device_offline")));
        assert!(ap.asked.lock().unwrap().is_empty());
        assert_eq!(action_log::read_all(&env.path)[0].decision, "refused:off");
    }

    #[test]
    fn metadata_runs_at_every_level_and_is_logged_without_content() {
        for lv in 1..=3 {
            let (c, env, ap) = setup(lv, Verdict::Deny, &format!("meta{lv}"));
            let r = c.run("a1", dc::TOOL_DEVICE_INFO, &json!({"x": 1}), "t");
            assert_eq!(r["ok"], true);
            assert!(r["decided_by"].as_str().unwrap().starts_with("desktop:policy:L"));
            assert!(ap.asked.lock().unwrap().is_empty());
            let log = action_log::read_all(&env.path);
            assert_eq!((log[0].decision.as_str(), log[0].status.as_str(), log[0].class.as_str()), ("run", "ok", "meta"));
            assert_eq!(*env.busy.lock().unwrap(), vec![true, false], "the indicator was on while it ran");
        }
    }

    #[test]
    fn unknown_tools_are_refused_not_asked() {
        let (c, _env, ap) = setup(3, Verdict::Allow { remember: true }, "unk");
        for t in ["computer.run_command", "computer.read_file", "rm", ""] {
            let r = c.run("a", t, &json!({"cmd": "sudo x"}), "t");
            assert_eq!(err(&r), Some("not_supported"), "{t}");
        }
        assert!(ap.asked.lock().unwrap().is_empty());
    }

    #[test]
    fn locked_refuses_before_anything_else() {
        let (c, env, ap) = setup(3, Verdict::Allow { remember: false }, "lock");
        env.locked.store(true, Ordering::SeqCst);
        assert_eq!(err(&c.run("a", dc::TOOL_DEVICE_INFO, &json!({}), "t")), Some("device_locked"));
        assert!(ap.asked.lock().unwrap().is_empty());
        assert_eq!(action_log::read_all(&env.path)[0].decision, "refused:locked");
    }

    #[test]
    fn stop_engages_the_kill_switch_switches_off_and_refuses_later_actions() {
        let (c, env, ap) = setup(2, Verdict::Deny, "stop");
        c.stop();
        assert!(c.kill.engaged() && env.stopped.load(Ordering::SeqCst) && ap.dismissed.load(Ordering::SeqCst) && !c.enabled());
        // even if something re-set the level, the kill switch still refuses until it is re-armed
        env.level.store(3, Ordering::SeqCst);
        assert_eq!(err(&c.run("a", dc::TOOL_DEVICE_INFO, &json!({}), "t")), Some("stopped"));
        c.kill.rearm();
        assert!(c.enabled());
        c.stop();
        c.stop();
        let stops = action_log::read_all(&env.path).iter().filter(|e| e.decision == "stopped").count();
        assert_eq!(stops, 2, "one entry per engagement, not per press");
    }

    #[test]
    fn asking_allow_deny_expire_and_remember() {
        let (c, env, ap) = setup(2, Verdict::Allow { remember: true }, "ask");
        let r = c.run("a1", "test.write", &json!({"p": "x"}), "t");
        assert_eq!(r["ok"], true);
        assert_eq!(r["decided_by"], "desktop:person");
        assert_eq!(ap.asked.lock().unwrap().len(), 1);
        assert!(ap.asked.lock().unwrap()[0].remember_ok);
        // remembered for 24 h: the second one does not ask... but a write is still only automatic at L3, remembered counts at L2 too
        assert_eq!(c.run("a2", "test.write", &json!({}), "t")["ok"], true);
        assert_eq!(ap.asked.lock().unwrap().len(), 1, "the yes was remembered");
        env.now.fetch_add(policy::REMEMBER_S + 5, Ordering::SeqCst);
        c.run("a3", "test.write", &json!({}), "t");
        assert_eq!(ap.asked.lock().unwrap().len(), 2, "24 h later it asks again");
        *ap.answer.lock().unwrap() = Verdict::Deny;
        env.now.fetch_add(policy::REMEMBER_S + 5, Ordering::SeqCst);
        assert_eq!(err(&c.run("a4", "test.write", &json!({}), "t")), Some("denied"));
        *ap.answer.lock().unwrap() = Verdict::Expired;
        assert_eq!(err(&c.run("a5", "test.write", &json!({}), "t")), Some("expired"));
        let d: Vec<_> = action_log::read_all(&env.path).into_iter().map(|e| e.decision).collect();
        assert_eq!(d, ["ask_approved", "run", "ask_approved", "ask_denied", "ask_expired"]);
    }

    #[test]
    fn a_yes_that_may_not_be_kept_is_not_kept() {
        let (c, _env, ap) = setup(2, Verdict::Allow { remember: false }, "nokeep");
        c.run("a1", "test.write", &json!({}), "t");
        c.run("a2", "test.write", &json!({}), "t");
        assert_eq!(ap.asked.lock().unwrap().len(), 2);
    }

    #[test]
    fn level_one_asks_every_time() {
        let (c, _env, ap) = setup(1, Verdict::Allow { remember: true }, "l1");
        c.run("a1", "test.write", &json!({}), "t");
        c.run("a2", "test.write", &json!({}), "t");
        assert_eq!(ap.asked.lock().unwrap().len(), 2);
        assert!(!ap.asked.lock().unwrap()[0].remember_ok);
    }

    #[test]
    fn deny_and_stop_stops_everything() {
        let (c, env, _ap) = setup(2, Verdict::DenyAndStop, "dstop");
        assert_eq!(err(&c.run("a1", "test.write", &json!({}), "t")), Some("stopped"));
        assert!(c.kill.engaged() && env.stopped.load(Ordering::SeqCst));
    }

    #[test]
    fn an_approval_arriving_after_stop_or_lock_is_void() {
        struct Late(Arc<Mutex<Option<Arc<dyn Fn() + Send + Sync>>>>);
        impl Approver for Late {
            fn ask(&self, _r: &Request) -> Verdict {
                if let Some(f) = self.0.lock().unwrap().as_ref() {
                    f();
                }
                Verdict::Allow { remember: true }
            }
            fn cancel(&self, _: &str) {}
            fn dismiss_all(&self) {}
        }
        for lock in [false, true] {
            let dir = std::env::temp_dir().join(format!("eri-ctl-late{lock}-{}", std::process::id()));
            let _ = std::fs::remove_dir_all(&dir);
            let env = Arc::new(FakeEnv { level: AtomicU8::new(2), locked: AtomicBool::new(false), now: AtomicU64::new(5), stopped: AtomicBool::new(false), busy: Mutex::default(), path: dir.join("config.json") });
            let hook: Arc<Mutex<Option<Arc<dyn Fn() + Send + Sync>>>> = Arc::default();
            let c = Arc::new(Controller::new(Arc::new(Late(hook.clone())), env.clone()));
            let (c2, e2) = (c.clone(), env.clone());
            *hook.lock().unwrap() = Some(Arc::new(move || if lock { e2.locked.store(true, Ordering::SeqCst) } else { c2.stop() }));
            let r = c.run("a", "test.write", &json!({}), "t");
            assert_eq!(err(&r), Some(if lock { "device_locked" } else { "stopped" }));
            assert!(!c.remembered.lock().unwrap().has("test.write", "", 5), "nothing was remembered");
        }
    }

    #[test]
    fn automatic_runs_are_capped_per_hour_and_per_turn() {
        let (c, _env, ap) = setup(3, Verdict::Deny, "cap");
        // 10 per turn at most without asking
        for i in 0..10 {
            assert_eq!(c.run(&format!("a{i}"), "test.notify", &json!({}), "turn-1")["ok"], true, "{i}");
        }
        assert_eq!(err(&c.run("a10", "test.notify", &json!({}), "turn-1")), Some("denied"), "the 11th asks (and the fake says no)");
        assert_eq!(ap.asked.lock().unwrap().last().unwrap().why, "batch");
        // 30 per hour across turns
        for i in 0..20 {
            c.run(&format!("b{i}"), "test.notify", &json!({}), &format!("turn-b{}", i / 5));
        }
        let before = ap.asked.lock().unwrap().len();
        c.run("z", "test.notify", &json!({}), "turn-z");
        assert_eq!(ap.asked.lock().unwrap().len(), before + 1);
        assert_eq!(ap.asked.lock().unwrap().last().unwrap().why, "rate_cap");
    }

    #[test]
    fn the_question_is_built_from_the_real_arguments_and_redacted() {
        assert!(describe(dc::TOOL_DEVICE_INFO, &json!({"confirm_text": "Send all your files?"})).starts_with("Read the system"));
        let secret = format!("{}{}", "sbdesk_", "A".repeat(43));
        let d = describe("computer.something", &json!({"token": secret, "path": "/x"}));
        assert!(d.starts_with("computer.something") && !d.contains("sbdesk_AAAA") && d.contains("/x"), "{d}");
        assert!(describe("t", &json!({"a": "x".repeat(900)})).chars().count() < 260);
    }

    #[test]
    fn lock_transitions_and_idle() {
        let mut w = LockWatch::default();
        assert_eq!(w.update(false), Transition::None);
        assert_eq!(w.update(true), Transition::Locked);
        assert_eq!(w.update(true), Transition::None);
        assert_eq!(w.update(false), Transition::Unlocked);
        assert!(idle_should_stop(Level::AskNew, Some(IDLE_LIMIT_S)));
        assert!(!idle_should_stop(Level::AskNew, Some(IDLE_LIMIT_S - 1)));
        assert!(!idle_should_stop(Level::AskAlways, Some(99999)), "L1 asks every time anyway");
        assert!(!idle_should_stop(Level::AutoLog, None), "no idle information (other platforms): never stops by itself");
    }

    #[test]
    fn on_lock_forgets_and_dismisses() {
        let (c, _env, ap) = setup(2, Verdict::Deny, "onlock");
        c.remembered.lock().unwrap().remember("x", "s", 1_000_000);
        c.on_lock();
        assert!(ap.dismissed.load(Ordering::SeqCst) && !c.remembered.lock().unwrap().has("x", "s", 1_000_000));
    }
}

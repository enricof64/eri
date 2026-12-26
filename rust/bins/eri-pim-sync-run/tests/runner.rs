// SPDX-License-Identifier: MPL-2.0
//! The runner against an in-memory native calendar and an in-memory remote (invented data): schedule and backoff, the kill switch,
//! the global write flag, `read|write|both` per link, dry runs, per-link isolation and the audit.
use chrono::{DateTime, Duration, TimeZone, Utc};
use eri_pim_sync::Report;
use eri_pim_sync::adapter::{
    AdapterError, Capabilities, ChangesRequest, DeleteRequest, PutRequest, RemoteCalendar, WriteAck,
};
use eri_pim_sync::grant::WriteGrant;
use eri_pim_sync::local::{LocalChange, LocalChangeKind, LocalSeq, Origin};
use eri_pim_sync::types::{
    GlobalFlags, RemoteCursor, RemoteDelta, RemoteId, RemoteObject, RemoteVersion,
};
use eri_pim_sync_run::api::{Link, Pim};
use eri_pim_sync_run::caldav_creds::{CaldavCreds, CaldavSecret};
use eri_pim_sync_run::remotes::{Verified, run_caldav};
use eri_pim_sync_run::runner::{Outcome, Remotes, Runner};
#[path = "../../../crates/eri-pim-sync/tests/support/mod.rs"]
mod support;
use serde_json::Value;
use std::cell::RefCell;
use std::collections::{BTreeMap, BTreeSet};

fn t0() -> DateTime<Utc> {
    Utc.with_ymd_and_hms(2026, 12, 24, 10, 0, 0).unwrap()
}

fn ics(uid: &str, summary: &str) -> String {
    let d = (t0() + Duration::days(3)).format("%Y%m%dT100000Z");
    format!(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//example.test//EN\r\nBEGIN:VEVENT\r\nUID:{uid}\r\nDTSTAMP:20261201T000000Z\r\nDTSTART:{d}\r\nDTEND:{d}\r\nSUMMARY:{summary}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    )
}

// ---------------------------------------------------------------------------------------------------------- the native side

#[derive(Default)]
struct Native {
    links: Vec<Link>,
    objects: BTreeMap<(String, String), Vec<u8>>,
    journal: BTreeMap<String, Vec<LocalChange>>,
    states: BTreeMap<String, Value>,
    runs: Vec<(String, String, Value, Option<String>)>,
    seq: u64,
    calls: u32,
}

struct FakePim(RefCell<Native>);

impl FakePim {
    fn log(
        &self,
        link: &str,
        uid: &str,
        kind: LocalChangeKind,
        origin: Origin,
        ics: Option<Vec<u8>>,
    ) -> u64 {
        let mut n = self.0.borrow_mut();
        n.seq += 1;
        let seq = n.seq;
        n.journal.entry(link.into()).or_default().push(LocalChange {
            seq,
            uid: uid.into(),
            kind,
            origin,
            at: t0(),
            ics,
        });
        seq
    }

    fn person_put(&self, link: &str, uid: &str, text: &str) {
        self.0
            .borrow_mut()
            .objects
            .insert((link.into(), uid.into()), text.as_bytes().to_vec());
        self.log(
            link,
            uid,
            LocalChangeKind::Upsert,
            Origin::Person,
            Some(text.as_bytes().to_vec()),
        );
    }

    fn text(&self, link: &str, uid: &str) -> Option<String> {
        self.0
            .borrow()
            .objects
            .get(&(link.into(), uid.into()))
            .map(|b| String::from_utf8_lossy(b).into_owned())
    }

    fn runs(&self, link: &str) -> Vec<(String, Value)> {
        self.0
            .borrow()
            .runs
            .iter()
            .filter(|r| r.0 == link)
            .map(|r| (r.1.clone(), r.2.clone()))
            .collect()
    }
}

impl Pim for FakePim {
    fn links(&self) -> Result<Vec<Link>, String> {
        self.0.borrow_mut().calls += 1;
        Ok(self.0.borrow().links.clone())
    }
    fn journal(&self, link: &str, after: LocalSeq) -> Result<Vec<LocalChange>, String> {
        Ok(self
            .0
            .borrow()
            .journal
            .get(link)
            .map(|j| j.iter().filter(|c| c.seq > after).cloned().collect())
            .unwrap_or_default())
    }
    fn get(&self, link: &str, uid: &str) -> Result<Option<Vec<u8>>, String> {
        Ok(self
            .0
            .borrow()
            .objects
            .get(&(link.into(), uid.into()))
            .cloned())
    }
    fn put(&self, link: &str, uid: &str, ics: &[u8]) -> Result<LocalSeq, String> {
        self.0
            .borrow_mut()
            .objects
            .insert((link.into(), uid.into()), ics.to_vec());
        Ok(self.log(
            link,
            uid,
            LocalChangeKind::Upsert,
            Origin::Sync,
            Some(ics.to_vec()),
        ))
    }
    fn delete(&self, link: &str, uid: &str) -> Result<LocalSeq, String> {
        self.0
            .borrow_mut()
            .objects
            .remove(&(link.into(), uid.into()));
        Ok(self.log(link, uid, LocalChangeKind::Delete, Origin::Sync, None))
    }
    fn conflict_copy(&self, link: &str, uid: &str, ics: &[u8]) -> Result<LocalSeq, String> {
        self.0
            .borrow_mut()
            .objects
            .insert((link.into(), uid.into()), ics.to_vec());
        Ok(self.log(
            link,
            uid,
            LocalChangeKind::Upsert,
            Origin::Conflict,
            Some(ics.to_vec()),
        ))
    }
    fn state(&self, link: &str) -> Result<Option<Value>, String> {
        Ok(self.0.borrow().states.get(link).cloned())
    }
    fn save_state(&self, link: &str, state: &Value) -> Result<(), String> {
        self.0
            .borrow_mut()
            .states
            .insert(link.into(), state.clone());
        Ok(())
    }
    fn add_run(
        &self,
        link: &str,
        mode: &str,
        report: &Value,
        error: Option<&str>,
    ) -> Result<(), String> {
        self.0.borrow_mut().runs.push((
            link.into(),
            mode.into(),
            report.clone(),
            error.map(Into::into),
        ));
        Ok(())
    }
    fn confirmed(&self, _link: &str) -> Result<BTreeSet<(String, String)>, String> {
        Ok(BTreeSet::new())
    }
}

// ---------------------------------------------------------------------------------------------------------- the remote

#[derive(Default)]
struct Cal {
    objects: BTreeMap<String, (u64, String)>,
    n: u64,
    puts: u32,
    deletes: u32,
    fail: Option<AdapterError>,
}

struct FakeRemote<'a>(&'a RefCell<Cal>);

impl RemoteCalendar for FakeRemote<'_> {
    fn capabilities(&self) -> Capabilities {
        Capabilities {
            incremental: false,
            conditional_writes: true,
            can_suppress_notifications: true,
            version_in_write_answer: true,
        }
    }
    fn changes(&self, req: &ChangesRequest<'_>) -> Result<RemoteDelta, AdapterError> {
        let c = self.0.borrow();
        if let Some(e) = &c.fail {
            return Err(e.clone());
        }
        let changed = c
            .objects
            .iter()
            .filter(|(id, (v, _))| {
                req.known.get(&RemoteId((*id).clone())) != Some(&RemoteVersion(v.to_string()))
            })
            .map(|(id, (v, t))| RemoteObject {
                id: RemoteId(id.clone()),
                version: RemoteVersion(v.to_string()),
                ics: t.clone().into_bytes(),
            })
            .collect();
        let removed = req
            .known
            .keys()
            .filter(|k| !c.objects.contains_key(&k.0))
            .cloned()
            .collect();
        Ok(RemoteDelta {
            cursor: RemoteCursor("c".into()),
            full: true,
            changed,
            removed,
        })
    }
    fn put(&self, _g: &WriteGrant, r: &PutRequest<'_>) -> Result<WriteAck, AdapterError> {
        let mut c = self.0.borrow_mut();
        c.n += 1;
        c.puts += 1;
        let n = c.n;
        c.objects.insert(
            r.id.0.clone(),
            (n, String::from_utf8_lossy(r.ics).into_owned()),
        );
        Ok(WriteAck {
            id: r.id.clone(),
            version: Some(RemoteVersion(n.to_string())),
        })
    }
    fn delete(&self, _g: &WriteGrant, r: &DeleteRequest<'_>) -> Result<(), AdapterError> {
        let mut c = self.0.borrow_mut();
        c.deletes += 1;
        c.objects.remove(&r.id.0);
        Ok(())
    }
}

struct Remotes1 {
    cals: BTreeMap<String, RefCell<Cal>>,
    failing: BTreeSet<String>,
}

impl Remotes for Remotes1 {
    fn with_remote(
        &self,
        link: &Link,
        f: &mut dyn FnMut(&dyn RemoteCalendar) -> Report,
    ) -> Result<Report, String> {
        if self.failing.contains(&link.id) {
            return Err("remote_unreachable".into());
        }
        Ok(f(&FakeRemote(&self.cals[&link.id])))
    }
}

fn link(id: &str, direction: &str, dry_run: bool) -> Link {
    Link {
        id: id.into(),
        kind: "google".into(),
        owner: "alice".into(),
        remote_ref: "cal".into(),
        account_ref: "acc".into(),
        base_url: String::new(),
        direction: direction.into(),
        notify: "suppress".into(),
        invited: "hold".into(),
        window_back_days: 30,
        max_writes_per_run: 200,
        interval_secs: 900,
        dry_run,
    }
}

struct Rig {
    pim: FakePim,
    remotes: Remotes1,
    flags: GlobalFlags,
}

impl Rig {
    fn new(links: Vec<Link>) -> Rig {
        let mut cals = BTreeMap::new();
        for l in &links {
            cals.insert(l.id.clone(), RefCell::new(Cal::default()));
        }
        let pim = FakePim(RefCell::new(Native::default()));
        pim.0.borrow_mut().links = links;
        Rig {
            pim,
            remotes: Remotes1 {
                cals,
                failing: BTreeSet::new(),
            },
            flags: GlobalFlags {
                write_enabled: true,
                kill_switch: false,
            },
        }
    }

    fn tick(&self, at: DateTime<Utc>) -> Vec<(String, Outcome)> {
        Runner {
            pim: &self.pim,
            remotes: &self.remotes,
            flags: self.flags,
        }
        .tick(at)
    }

    fn cal(&self, id: &str) -> std::cell::RefMut<'_, Cal> {
        self.remotes.cals[id].borrow_mut()
    }
}

fn ran(o: &[(String, Outcome)], id: &str) -> bool {
    o.iter()
        .any(|(i, x)| i == id && matches!(x, Outcome::Ran { .. }))
}

fn skipped(o: &[(String, Outcome)], id: &str) -> Option<&'static str> {
    o.iter().find_map(|(i, x)| match x {
        Outcome::Skipped(w) if i == id => Some(*w),
        _ => None,
    })
}

#[test]
fn the_kill_switch_stops_every_link_before_anything_is_read() {
    let mut r = Rig::new(vec![link("a", "both", false)]);
    r.flags.kill_switch = true;
    assert!(r.tick(t0()).is_empty());
    assert_eq!(
        r.pim.0.borrow().calls,
        0,
        "not even the list of links is asked for"
    );
    assert!(r.pim.0.borrow().runs.is_empty());
}

#[test]
fn a_link_runs_when_due_and_not_before() {
    let r = Rig::new(vec![link("a", "read", false)]);
    r.cal("a")
        .objects
        .insert("e1".into(), (1, ics("u1@example.test", "One")));
    assert!(ran(&r.tick(t0()), "a"));
    assert!(
        r.pim.text("a", "u1@example.test").is_some(),
        "a read link pulls"
    );
    assert_eq!(
        skipped(&r.tick(t0() + Duration::seconds(60)), "a"),
        Some("not_due")
    );
    assert!(ran(&r.tick(t0() + Duration::seconds(901)), "a"));
}

#[test]
fn a_failing_remote_backs_off_and_one_link_never_stops_another() {
    let mut r = Rig::new(vec![link("a", "read", false), link("b", "read", false)]);
    r.cal("a").fail = Some(AdapterError::Transient("server_error".into()));
    r.cal("b")
        .objects
        .insert("e".into(), (1, ics("b1@example.test", "B")));
    let o = r.tick(t0());
    assert!(ran(&o, "a") && ran(&o, "b"), "{o:?}");
    assert!(r.pim.text("b", "b1@example.test").is_some());
    // a: the error is recorded and the link waits
    let runs = r.pim.runs("a");
    assert_eq!(runs[0].1["error"], "server_error");
    assert_eq!(
        skipped(&r.tick(t0() + Duration::seconds(10)), "a"),
        Some("backoff")
    );
    // a link whose remote cannot even be opened is that link's failure only
    r.remotes.failing.insert("a".into());
    r.cal("a").fail = None;
    let o = r.tick(t0() + Duration::hours(3));
    assert!(
        matches!(
            o.iter().find(|(i, _)| i == "a").unwrap().1,
            Outcome::Failed(_)
        ),
        "{o:?}"
    );
    assert!(ran(&o, "b"));
}

#[test]
fn nothing_is_written_to_a_remote_without_the_global_flag_and_a_read_link_never_writes() {
    let mut r = Rig::new(vec![link("w", "both", false), link("r", "read", false)]);
    r.flags.write_enabled = false;
    for id in ["w", "r"] {
        r.cal(id)
            .objects
            .insert("e".into(), (1, ics("x@example.test", "X")));
    }
    r.tick(t0());
    // a person edits in both native calendars
    for id in ["w", "r"] {
        r.pim
            .person_put(id, "x@example.test", &ics("x@example.test", "X edited"));
    }
    r.tick(t0() + Duration::hours(1));
    assert_eq!(
        r.cal("w").puts + r.cal("r").puts,
        0,
        "the global flag is off"
    );
    // flag on: the both link writes, the read link still does not
    r.flags.write_enabled = true;
    let o = r.tick(t0() + Duration::hours(2));
    assert!(ran(&o, "w") && ran(&o, "r"));
    assert_eq!(r.cal("w").puts, 1, "{o:?}");
    assert_eq!(r.cal("r").puts, 0);
    assert!(r.cal("w").objects["e"].1.contains("X edited"));
}

#[test]
fn a_link_in_preview_computes_the_plan_and_touches_nothing_and_a_read_link_previews_what_both_would_do()
 {
    let r = Rig::new(vec![link("p", "both", true), link("q", "read", true)]);
    for id in ["p", "q"] {
        r.cal(id)
            .objects
            .insert("e".into(), (1, ics("x@example.test", "X")));
    }
    r.tick(t0());
    for id in ["p", "q"] {
        r.pim
            .person_put(id, "x@example.test", &ics("x@example.test", "X edited"));
    }
    r.tick(t0() + Duration::hours(1));
    assert_eq!(
        r.cal("p").puts + r.cal("q").puts,
        0,
        "a preview writes nothing"
    );
    let p = r.pim.runs("p");
    assert_eq!(p.last().unwrap().0, "dry_run");
    assert_eq!(
        p.last().unwrap().1["updated"],
        1,
        "it says what it WOULD do: {p:?}"
    );
    let q: Vec<_> = r
        .pim
        .runs("q")
        .into_iter()
        .filter(|x| x.0 == "dry_run")
        .collect();
    assert!(
        !q.is_empty(),
        "a read link in preview also shows what turning write on would do"
    );
    assert_eq!(q.last().unwrap().1["updated"], 1);
    // the audit holds counts and opaque ids, no text
    let all = serde_json::to_string(&r.pim.0.borrow().runs).unwrap();
    assert!(
        !all.contains("edited") && !all.contains("example.test"),
        "{all}"
    );
}

#[test]
fn the_state_survives_between_passes_and_holds_no_event_text() {
    let r = Rig::new(vec![link("a", "both", false)]);
    r.cal("a")
        .objects
        .insert("e".into(), (1, ics("x@example.test", "Secret title")));
    r.tick(t0());
    let st = r.pim.0.borrow().states["a"].to_string();
    assert!(
        st.contains("first_sync_done") && !st.contains("Secret title"),
        "{st}"
    );
    // a second pass reads the state back: no second first sync, no re-pull
    let o = r.tick(t0() + Duration::hours(1));
    assert!(ran(&o, "a"));
    assert_eq!(r.pim.runs("a").last().unwrap().1["pulled_new"], 0);
}

// ------------------------------------------------------------------------------------------------- CalDAV: credentials and guards
//
// The real fake server of the engine's tests (in memory, invented data) behind the same `run_caldav` the binary uses, with credentials
// from a fake connector. Nothing here touches a network.

const PW: &str = "invented-pw-77c1";

struct FakeCreds {
    answer: RefCell<Result<CaldavSecret, AdapterError>>,
    asked: RefCell<u32>,
}

impl FakeCreds {
    fn ok() -> FakeCreds {
        FakeCreds {
            answer: RefCell::new(Ok(CaldavSecret {
                url: format!("{}/dav", support::BASE),
                user: "bob@example.test".into(),
                password: PW.into(),
            })),
            asked: RefCell::new(0),
        }
    }
}

impl CaldavCreds for FakeCreds {
    fn credentials(&self, _: &Link) -> Result<CaldavSecret, AdapterError> {
        *self.asked.borrow_mut() += 1;
        self.answer.borrow().clone()
    }
}

struct DavRemotes {
    dav: support::FakeDav,
    creds: FakeCreds,
    verified: Verified,
}

impl Remotes for DavRemotes {
    fn with_remote(
        &self,
        link: &Link,
        f: &mut dyn FnMut(&dyn RemoteCalendar) -> Report,
    ) -> Result<Report, String> {
        Ok(run_caldav(&self.dav, &self.creds, &self.verified, link, f))
    }
}

fn dav_link(id: &str, direction: &str) -> Link {
    Link {
        kind: "caldav".into(),
        remote_ref: support::COLL.into(),
        account_ref: "caldav".into(),
        base_url: support::BASE.into(),
        interval_secs: 60,
        ..link(id, direction, false)
    }
}

struct DavRig {
    pim: FakePim,
    remotes: DavRemotes,
    flags: GlobalFlags,
}

impl DavRig {
    fn new(l: Link) -> DavRig {
        let pim = FakePim(RefCell::new(Native::default()));
        pim.0.borrow_mut().links = vec![l];
        DavRig {
            pim,
            remotes: DavRemotes {
                dav: support::FakeDav::new(),
                creds: FakeCreds::ok(),
                verified: Verified::default(),
            },
            flags: GlobalFlags {
                write_enabled: true,
                kill_switch: false,
            },
        }
    }

    fn tick(&self, at: DateTime<Utc>) -> Vec<(String, Outcome)> {
        Runner {
            pim: &self.pim,
            remotes: &self.remotes,
            flags: self.flags,
        }
        .tick(at)
    }

    fn error_of(&self, link: &str) -> Option<String> {
        self.pim
            .runs(link)
            .last()
            .and_then(|(_, r)| r["error"].as_str().map(String::from))
    }
}

#[test]
fn a_caldav_link_discovers_once_then_reads_and_writes_with_the_connector_credentials() {
    let r = DavRig::new(dav_link("c", "both"));
    r.remotes.dav.remote_put(
        "a.ics",
        &support::ev("a@example.test", "Standup", 2, "20261201T080000Z", ""),
    );
    let mut log = String::new();
    let mut step = |title: &str, at: DateTime<Utc>| {
        r.remotes.dav.clear_lines();
        let o = r.tick(at);
        assert!(ran(&o, "c"), "{o:?}");
        assert_eq!(r.error_of("c"), None, "{title}");
        log.push_str(&format!("## {title}\n"));
        for l in r.remotes.dav.lines() {
            log.push_str(&format!("{l}\n"));
        }
    };
    step("first run: finds the calendar home, then reads", t0());
    assert!(
        r.pim.text("c", "a@example.test").is_some(),
        "the remote event was pulled"
    );
    r.pim.person_put(
        "c",
        "b@example.test",
        &support::ev("b@example.test", "Dentist", 3, "20261224T090000Z", ""),
    );
    step(
        "a local create: written under a grant, no new discovery",
        t0() + Duration::seconds(61),
    );
    step("quiet", t0() + Duration::seconds(122));
    assert_eq!(r.remotes.dav.puts(), 1);
    assert_eq!(
        *r.remotes.creds.asked.borrow(),
        3,
        "asked for on every run, never kept"
    );
    let discoveries = log
        .lines()
        .filter(|l| {
            l.starts_with("PROPFIND /dav depth=0") || l.starts_with("PROPFIND /cal/ depth=1")
        })
        .count();
    assert_eq!(discoveries, 2, "once, on the first run only:\n{log}");
    let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("tests/golden/caldav_runner_session.txt");
    if std::env::var("UPDATE_GOLDEN").is_ok() {
        std::fs::write(&path, &log).unwrap();
        return;
    }
    assert_eq!(
        log,
        std::fs::read_to_string(&path).expect("missing golden"),
        "UPDATE_GOLDEN=1 to accept"
    );
}

#[test]
fn a_link_naming_another_host_never_gets_the_connector_password() {
    let mut l = dav_link("c", "both");
    l.base_url = "http://evil.example.test".into();
    let r = DavRig::new(l);
    let o = r.tick(t0());
    assert!(ran(&o, "c"), "{o:?}");
    assert_eq!(r.error_of("c").as_deref(), Some("origin_mismatch"));
    assert!(
        r.remotes.dav.lines().is_empty(),
        "not one request was sent: {:?}",
        r.remotes.dav.lines()
    );
    assert_eq!(
        skipped(&r.tick(t0() + Duration::seconds(20)), "c"),
        Some("backoff")
    );
}

#[test]
fn only_a_calendar_of_the_persons_home_can_be_linked() {
    for bad in [
        "/cal/tasks/",
        "/cal/feed/",
        "/etc/",
        "/cal/",
        "http://evil.example.test/cal/work/",
    ] {
        let mut l = dav_link("c", "both");
        l.remote_ref = bad.into();
        let r = DavRig::new(l);
        r.tick(t0());
        assert_eq!(
            r.error_of("c").as_deref(),
            Some(if bad.starts_with("http://") {
                "off_origin"
            } else {
                "calendar_not_found"
            }),
            "{bad}"
        );
        assert_eq!(r.remotes.dav.writes(), 0);
        assert!(
            r.remotes
                .dav
                .lines()
                .iter()
                .all(|l| l.starts_with("PROPFIND")),
            "discovery only: {:?}",
            r.remotes.dav.lines()
        );
    }
}

#[test]
fn a_refused_connector_pauses_the_link_for_hours_and_is_audited() {
    let r = DavRig::new(dav_link("c", "both"));
    *r.remotes.creds.answer.borrow_mut() = Err(AdapterError::Auth);
    r.tick(t0());
    assert_eq!(r.error_of("c").as_deref(), Some("auth"));
    assert_eq!(r.pim.runs("c").len(), 1, "the failed run is in the audit");
    assert!(r.remotes.dav.lines().is_empty());
    // not asked again before the pause is over
    assert_eq!(
        skipped(&r.tick(t0() + Duration::hours(5)), "c"),
        Some("backoff")
    );
    assert_eq!(*r.remotes.creds.asked.borrow(), 1);
    // reconnected: the link resumes by itself
    *r.remotes.creds.answer.borrow_mut() = FakeCreds::ok().answer.into_inner();
    let o = r.tick(t0() + Duration::hours(7));
    assert!(ran(&o, "c") && r.error_of("c").is_none(), "{o:?}");
}

#[test]
fn the_password_and_the_user_are_in_no_request_report_or_debug_text() {
    let r = DavRig::new(dav_link("c", "both"));
    r.remotes.dav.remote_put(
        "a.ics",
        &support::ev("a@example.test", "Standup", 2, "20261201T080000Z", ""),
    );
    let o = r.tick(t0());
    r.pim.person_put(
        "c",
        "b@example.test",
        &support::ev("b@example.test", "Dentist", 3, "20261224T090000Z", ""),
    );
    let o2 = r.tick(t0() + Duration::seconds(61));
    let mut seen = format!("{o:?} {o2:?} {:?}", r.remotes.dav.lines());
    for (_, run) in r.pim.runs("c") {
        seen.push_str(&run.to_string());
    }
    seen.push_str(&format!(
        "{:?}",
        FakeCreds::ok().credentials(&dav_link("c", "both")).unwrap()
    ));
    for needle in [PW, "bob@example.test", "Basic "] {
        assert!(!seen.contains(needle), "{needle} leaked");
    }
}

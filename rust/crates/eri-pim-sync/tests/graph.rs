// SPDX-License-Identifier: MPL-2.0
//! The engine against a fake Microsoft Graph calendar server (in memory, invented data): the guarantees of
//! docs/dev/eri-pim-twoway-sync.md as they hold for the Graph adapter. Names and addresses are invented (`example.test`).
mod support;

use chrono::{Duration, TimeZone, Utc};
use eri_pim_sync::graph::GraphAdapter;
use eri_pim_sync::local::Origin;
use eri_pim_sync::*;
use serde_json::json;
use std::collections::BTreeSet;
use support::graph::*;
use support::*;

struct Rig {
    g: FakeGraph,
    tokens: Tokens,
    local: FakeLocal,
    link: LinkConfig,
    flags: GlobalFlags,
    state: LinkState,
    confirmed: BTreeSet<(String, String)>,
    at: chrono::DateTime<Utc>,
}

impl Rig {
    fn new(dir: Direction) -> Rig {
        let mut link = LinkConfig::new("lnk-1", "work", CAL);
        link.enabled = true;
        link.direction = dir;
        Rig {
            g: FakeGraph::new(),
            tokens: Tokens::new(),
            local: FakeLocal::new(),
            link,
            flags: GlobalFlags {
                write_enabled: true,
                kill_switch: false,
            },
            state: LinkState::default(),
            confirmed: BTreeSet::new(),
            at: now(),
        }
    }

    fn run_mode(&mut self, mode: RunMode) -> Report {
        let adapter = GraphAdapter::with_base(&self.g, &self.tokens, CAL, self.at, GRAPH);
        let env = Env {
            local: &self.local,
            remote: &adapter,
            now: self.at,
            confirmed: &self.confirmed,
        };
        run_link(&self.link, &self.flags, &mut self.state, mode, &env)
    }

    fn run(&mut self) -> Report {
        self.run_mode(RunMode::Apply)
    }

    fn synced(dir: Direction) -> Rig {
        let mut r = Rig::new(dir);
        let rep = r.run();
        assert!(rep.error.is_none(), "{rep:?}");
        assert!(r.state.first_sync_done);
        r
    }

    /// A rig past its first sync with the events already linked; the ids are those the fake hands out (`rid(1)`, ...).
    fn with(dir: Direction, evs: Vec<serde_json::Value>) -> Rig {
        let mut r = Rig::new(dir);
        for e in evs {
            r.g.remote_create(e);
        }
        let rep = r.run();
        assert!(rep.error.is_none(), "{rep:?}");
        r
    }

    fn edit_local(&self, uid: &str, from: &str, to: &str, modified: &str) {
        let t = self.local.text(uid).expect("local object");
        let t = t.replace(from, to);
        let t = if t.contains("LAST-MODIFIED") {
            t.lines()
                .map(|l| {
                    if l.starts_with("LAST-MODIFIED") {
                        format!("LAST-MODIFIED:{modified}")
                    } else {
                        l.to_string()
                    }
                })
                .collect::<Vec<_>>()
                .join("\r\n")
                + "\r\n"
        } else {
            t.replace("DTSTAMP:", &format!("LAST-MODIFIED:{modified}\r\nDTSTAMP:"))
        };
        self.local.person_put(uid, &t);
    }
}

fn rid(n: u64) -> String {
    format!("AAMkev{n:04}")
}

fn uid(n: u64) -> String {
    format!("040000008200E000{}", rid(n))
}

fn t(h: u32) -> chrono::DateTime<Utc> {
    Utc.with_ymd_and_hms(2026, 12, 24, h, 0, 0).unwrap()
}

fn etag_of(r: &Rig, id: &str) -> String {
    r.g.event(id).unwrap()["@odata.etag"]
        .as_str()
        .unwrap()
        .to_string()
}

fn guests() -> serde_json::Value {
    json!([{"emailAddress": {"name": "Guest", "address": "guest@example.test"}, "type": "required", "status": {"response": "none"}}])
}

// ------------------------------------------------------------------------------------------------------ reading

#[test]
fn the_first_sync_reads_timed_zoned_and_all_day_events_and_never_writes() {
    let mut r = Rig::new(Direction::Both);
    r.g.remote_create(single("Standup", 2, 9));
    let mut paris = single("Lunch in Paris", 3, 11);
    paris["originalStartTimeZone"] = json!("Romance Standard Time");
    r.g.remote_create(paris);
    let mut allday = single("Holiday", 4, 0);
    allday["isAllDay"] = json!(true);
    allday["end"]["dateTime"] = json!("2026-12-29T00:00:00.0000000");
    r.g.remote_create(allday);
    r.local.preexisting(
        "old@example.test",
        &ev("old@example.test", "Local only", 5, "20261201T080000Z", ""),
    );
    let rep = r.run();
    assert!(rep.error.is_none(), "{rep:?}");
    assert_eq!((rep.read, rep.pulled_new), (3, 3), "{rep:?}");
    assert!(r.g.writes().is_empty(), "{:?}", r.g.lines());
    assert_eq!(rep.write_denied, Some("first_sync"));
    let a = r.local.text(&uid(1)).unwrap();
    assert!(a.contains("DTSTART:") && a.contains("Z\r\n"), "{a}");
    let p = r.local.text(&uid(2)).unwrap();
    assert!(p.contains("DTSTART;TZID=Europe/Paris:"), "{p}");
    assert!(
        p.contains("BEGIN:VTIMEZONE"),
        "a zoned event carries its VTIMEZONE: {p}"
    );
    let d = r.local.text(&uid(3)).unwrap();
    assert!(
        d.contains("DTSTART;VALUE=DATE:") && d.contains("DTEND;VALUE=DATE:"),
        "{d}"
    );
    assert!(r.state.cursor.as_ref().unwrap().0.starts_with("delta:"));
    // the window is asked of the server: 30 days back, two years ahead, times in UTC
    assert!(
        r.g.lines()
            .iter()
            .any(|l| l.contains("startDateTime=2026-11-24T10:00:00Z")
                && l.contains("endDateTime=2028-12-23T10:00:00Z")),
        "{:?}",
        r.g.lines()
    );
}

#[test]
fn a_series_with_a_moved_occurrence_and_a_cancelled_one_is_one_object() {
    let mut r = Rig::new(Direction::Read);
    let s = r.g.remote_create(weekly("Weekly review", 3, 9));
    // the nominal starts of the series: 2026-12-27 (a Sunday) + weeks
    let first = chrono::NaiveDate::from_ymd_opt(2026, 12, 27).unwrap();
    let at = |k: i64| format!("{}T09:00:00", first + Duration::days(7 * k));
    r.g.remote_exception(&s, &at(1), json!({"subject": "Review (moved)", "start": {"dateTime": "2027-01-05T09:00:00.0000000", "timeZone": "UTC"}, "end": {"dateTime": "2027-01-05T10:00:00.0000000", "timeZone": "UTC"}}));
    r.g.remote_cancel_occurrence(&s, &at(3));
    let rep = r.run();
    assert_eq!((rep.read, rep.pulled_new), (1, 1), "{rep:?}");
    let t = r.local.text(&uid(1)).unwrap();
    assert_eq!(t.matches("BEGIN:VEVENT").count(), 2, "{t}");
    assert!(
        t.contains("RRULE:FREQ=WEEKLY;INTERVAL=1;BYDAY=SU;COUNT=5"),
        "{t}"
    );
    assert!(t.contains("RECURRENCE-ID:20270103T090000Z"), "{t}");
    assert!(t.contains("Review (moved)"), "{t}");
    assert!(
        t.contains("EXDATE:20270117T090000Z"),
        "the cancelled occurrence is an EXDATE: {t}"
    );
}

#[test]
fn the_online_meeting_is_shown_and_never_sent_back() {
    let mut e = single("Call", 2, 9);
    e["isOnlineMeeting"] = json!(true);
    e["onlineMeeting"] = json!({"joinUrl": "https://meet.example.test/abc"});
    e["isReminderOn"] = json!(true);
    e["reminderMinutesBeforeStart"] = json!(15);
    let mut r = Rig::with(Direction::Both, vec![e]);
    let t0 = r.local.text(&uid(1)).unwrap();
    assert!(
        t0.contains("X-GRAPH-CONFERENCE:https://meet.example.test/abc"),
        "{t0}"
    );
    r.edit_local(
        &uid(1),
        "SUMMARY:Call",
        "SUMMARY:Call (long)",
        "20261224T093000Z",
    );
    r.at = t(11);
    let rep = r.run();
    assert_eq!(rep.updated, 1, "{rep:?}");
    let g = r.g.event(&rid(1)).unwrap();
    assert_eq!(g["subject"], "Call (long)");
    assert_eq!(
        g["onlineMeeting"]["joinUrl"], "https://meet.example.test/abc",
        "kept"
    );
    assert_eq!(g["reminderMinutesBeforeStart"], 15, "kept");
    for (_, b) in &r.g.0.borrow().bodies {
        for k in [
            "isOnlineMeeting",
            "onlineMeeting",
            "isReminderOn",
            "reminderMinutesBeforeStart",
            "organizer",
        ] {
            assert!(b.get(k).is_none(), "{k} is not ours to write: {b}");
        }
    }
}

// ------------------------------------------------------------------------------------------------------ writing

#[test]
fn a_local_edit_is_patched_with_only_the_changed_fields_and_if_match_and_the_echo_is_ignored() {
    let mut r = Rig::with(Direction::Both, vec![single("Standup", 2, 9)]);
    let et = etag_of(&r, &rid(1));
    r.edit_local(
        &uid(1),
        "SUMMARY:Standup",
        "SUMMARY:Standup (moved)",
        "20261224T093000Z",
    );
    r.g.clear_lines();
    let rep = r.run();
    assert_eq!(
        (rep.updated, rep.created, rep.deleted),
        (1, 0, 0),
        "{rep:?}"
    );
    assert!(
        r.g.writes()
            .iter()
            .any(|l| l == &format!("PATCH /me/events/{} if-match={et} grant=lnk-1", rid(1))),
        "{:?}",
        r.g.lines()
    );
    let (_, body) = r.g.0.borrow().bodies.last().cloned().unwrap();
    let keys: BTreeSet<&str> = body
        .as_object()
        .unwrap()
        .keys()
        .map(String::as_str)
        .collect();
    assert_eq!(
        keys,
        BTreeSet::from(["subject", "singleValueExtendedProperties"]),
        "only what changed: {body}"
    );
    assert_eq!(r.g.event(&rid(1)).unwrap()["subject"], "Standup (moved)");
    // our own write comes back with the very version the write answered with: nothing applied, nothing pushed
    r.g.clear_lines();
    r.at = t(12);
    let rep = r.run();
    assert_eq!(
        (rep.pulled_updated, rep.updated, rep.created),
        (0, 0, 0),
        "{rep:?}"
    );
    assert!(r.g.writes().is_empty(), "{:?}", r.g.lines());
    assert!(r.local.text(&uid(1)).unwrap().contains("Standup (moved)"));
}

#[test]
fn a_local_create_is_a_post_with_a_transaction_id_and_the_eri_uid_and_does_not_come_back_as_a_second_event()
 {
    let mut r = Rig::synced(Direction::Both);
    r.local.person_put(
        "n@example.test",
        &ev("n@example.test", "New", 3, "20261224T101000Z", ""),
    );
    r.g.clear_lines();
    r.at = t(11);
    let rep = r.run();
    assert_eq!(rep.created, 1, "{rep:?}");
    assert!(
        r.g.writes()
            .iter()
            .any(|l| l == &format!("POST /me/calendars/{CAL}/events grant=lnk-1")),
        "{:?}",
        r.g.lines()
    );
    let (_, body) = r.g.0.borrow().bodies.last().cloned().unwrap();
    assert!(
        body["transactionId"]
            .as_str()
            .is_some_and(|t| t.len() == 32),
        "{body}"
    );
    assert!(
        body.get("id").is_none() && body.get("iCalUId").is_none(),
        "Graph chooses ids"
    );
    let ids = r.g.ids();
    assert_eq!(ids.len(), 1);
    // the event carries the ERI uid, so the next read links it to the local object instead of pulling a duplicate
    r.at = t(12);
    let rep = r.run();
    assert_eq!(
        (rep.pulled_new, rep.created, rep.conflicts),
        (0, 0, 0),
        "{rep:?}"
    );
    assert_eq!(r.local.uids().len(), 1, "{:?}", r.local.uids());
    assert_eq!(r.g.ids().len(), 1);
    assert_eq!(r.state.objects["n@example.test"].remote_id.0, ids[0]);
}

#[test]
fn graph_cannot_be_told_to_stay_quiet_so_an_event_with_guests_is_held_until_confirmed() {
    let mut r = Rig::synced(Direction::Both);
    r.local.person_put(
        "i@example.test",
        &ev("i@example.test", "Planning", 3, "20261224T101000Z", INVITE),
    );
    r.at = t(11);
    let rep = r.run();
    assert_eq!((rep.created, rep.held_invited), (0, 1), "{rep:?}");
    assert!(r.g.writes().is_empty());
    assert_eq!(r.g.0.borrow().would_notify, 0);
    // the person confirms that very change: now it is written, and Graph will send the invitation: the person chose it
    let key = eri_pim_sync::merge::hash(r.local.text("i@example.test").unwrap().as_bytes());
    r.confirmed.insert(("i@example.test".into(), key));
    r.at = t(12);
    let rep = r.run();
    assert_eq!((rep.created, rep.held_invited), (1, 0), "{rep:?}");
    assert_eq!(r.g.0.borrow().would_notify, 1);
}

#[test]
fn a_link_that_lets_the_remote_notify_writes_guests_without_holding() {
    let mut r = Rig::synced(Direction::Both);
    r.link.notify = NotifyPolicy::RemoteSchedules;
    r.local.person_put(
        "i@example.test",
        &ev("i@example.test", "Offsite", 3, "20261224T101000Z", INVITE),
    );
    r.at = t(11);
    let rep = r.run();
    assert_eq!((rep.created, rep.held_invited), (1, 0), "{rep:?}");
    let (_, body) = r.g.0.borrow().bodies.last().cloned().unwrap();
    // guests go as addresses and a role only: their answers (`status`) are Graph's
    assert_eq!(
        body["attendees"][0]["emailAddress"]["address"],
        "guest@example.test"
    );
    assert!(body["attendees"][0].get("status").is_none(), "{body}");
}

#[test]
fn a_remote_edit_keeps_what_graph_has_no_field_for() {
    let mut r = Rig::synced(Direction::Both);
    let with_alarm = ev(
        "a@example.test",
        "Alarmed",
        3,
        "20261224T101000Z",
        "CATEGORIES:work\r\nX-ERI-LINKED-PERSON:p-42\r\n",
    )
    .replace(
        "END:VEVENT",
        "BEGIN:VALARM\r\nACTION:DISPLAY\r\nTRIGGER:-PT10M\r\nDESCRIPTION:x\r\nEND:VALARM\r\nEND:VEVENT",
    );
    r.local.person_put("a@example.test", &with_alarm);
    r.at = t(11);
    assert_eq!(r.run().created, 1);
    let id = r.g.ids()[0].clone();
    r.g.remote_patch(&id, json!({"subject": "Alarmed (renamed)"}));
    r.at = t(12);
    let rep = r.run();
    assert_eq!(rep.pulled_updated, 1, "{rep:?}");
    let t = r.local.text("a@example.test").unwrap();
    assert!(t.contains("Alarmed (renamed)"), "{t}");
    assert!(
        t.contains("BEGIN:VALARM")
            && t.contains("X-ERI-LINKED-PERSON:p-42")
            && t.contains("CATEGORIES:work"),
        "the extras survive a remote edit: {t}"
    );
}

#[test]
fn both_sides_edit_the_same_event_the_later_writer_wins_and_the_other_is_kept() {
    let mut r = Rig::with(Direction::Both, vec![single("Base", 2, 9)]);
    r.edit_local(
        &uid(1),
        "SUMMARY:Base",
        "SUMMARY:Local edit",
        "20261224T100500Z",
    );
    r.g.remote_patch(&rid(1), json!({"subject": "Remote edit"}));
    r.at = t(11);
    let rep = r.run();
    assert_eq!(rep.conflicts, 1, "{rep:?}");
    assert_eq!(r.g.event(&rid(1)).unwrap()["subject"], "Remote edit");
    let copies: Vec<String> = r
        .local
        .uids()
        .into_iter()
        .filter(|u| u != &uid(1))
        .collect();
    assert_eq!(copies.len(), 1, "{:?}", r.local.uids());
    let c = r.local.text(&copies[0]).unwrap();
    assert!(
        c.contains("Conflict copy: ")
            && c.contains("Local edit")
            && c.contains("X-ERI-NO-SYNC:TRUE"),
        "{c}"
    );
    r.run();
    assert_eq!(
        r.g.ids(),
        vec![rid(1)],
        "the conflict copy never goes to Graph"
    );
}

#[test]
fn a_free_busy_flip_reaches_graph_as_show_as() {
    let mut r = Rig::with(Direction::Both, vec![weekly("Weekly", 3, 9)]);
    let local = r.local.text(&uid(1)).unwrap();
    assert!(local.contains("SUMMARY:Weekly"), "{local}");
    r.edit_local(
        &uid(1),
        "SUMMARY:Weekly",
        "SUMMARY:Weekly\r\nTRANSP:TRANSPARENT",
        "20261224T101000Z",
    );
    r.g.clear_lines();
    r.at = t(11);
    let rep = r.run();
    assert_eq!(rep.updated, 1, "{rep:?}");
    assert_eq!(r.g.event(&rid(1)).unwrap()["showAs"], "free");
}

#[test]
fn a_local_edit_of_one_occurrence_makes_that_occurrence_an_exception_and_nothing_else() {
    let mut r = Rig::with(Direction::Both, vec![weekly("Weekly", 3, 9)]);
    let before = r.g.ids();
    let local = r.local.text(&uid(1)).unwrap();
    // an override of the occurrence of 2027-01-03, moved by an hour
    let over = local.replace("END:VCALENDAR", "BEGIN:VEVENT\r\nUID:UIDX\r\nDTSTAMP:20261224T100000Z\r\nLAST-MODIFIED:20261224T100500Z\r\nRECURRENCE-ID:20270103T090000Z\r\nDTSTART:20270103T100000Z\r\nDTEND:20270103T110000Z\r\nSUMMARY:Weekly (late)\r\nEND:VEVENT\r\nEND:VCALENDAR").replace("UIDX", &uid(1));
    r.local.person_put(&uid(1), &over);
    r.g.clear_lines();
    r.at = t(11);
    let rep = r.run();
    assert_eq!(rep.updated, 1, "{rep:?}");
    let w = r.g.writes();
    assert_eq!(w.len(), 1, "{w:?}");
    assert!(
        w[0].starts_with("PATCH /me/events/occ.") && w[0].contains("if-match="),
        "{w:?}"
    );
    let after = r.g.ids();
    assert_eq!(
        after.len(),
        before.len() + 1,
        "one exception event was made"
    );
    let m = r.g.event(&rid(1)).unwrap();
    assert_eq!(m["subject"], "Weekly", "the series itself is untouched");
}

#[test]
fn a_local_delete_is_a_conditional_delete_and_a_gone_event_counts_as_done() {
    let mut r = Rig::with(Direction::Both, vec![single("A", 2, 9), single("B", 3, 9)]);
    let et = etag_of(&r, &rid(1));
    r.local.person_delete(&uid(1));
    r.g.clear_lines();
    r.at = t(11);
    let rep = r.run();
    assert_eq!(rep.deleted, 1, "{rep:?}");
    assert!(
        r.g.writes()
            .iter()
            .any(|l| l == &format!("DELETE /me/events/{} if-match={et} grant=lnk-1", rid(1))),
        "{:?}",
        r.g.lines()
    );
    // the remote already lost it: not an error
    r.local.person_delete(&uid(2));
    r.g.remote_delete(&rid(2));
    r.at = t(12);
    let rep = r.run();
    assert!(rep.error.is_none(), "{rep:?}");
    assert!(r.g.ids().is_empty());
}

#[test]
fn a_remote_delete_comes_through_the_delta_as_a_removed_item() {
    let mut r = Rig::with(Direction::Both, vec![single("A", 2, 9), single("B", 3, 9)]);
    r.g.remote_delete(&rid(1));
    r.g.clear_lines();
    r.at = t(11);
    let rep = r.run();
    assert_eq!(
        (rep.pulled_deleted, rep.error.clone()),
        (1, None),
        "{rep:?}"
    );
    assert!(r.local.text(&uid(1)).is_none());
    assert!(r.local.text(&uid(2)).is_some());
    assert!(
        r.g.lines().iter().any(|l| l.contains("$deltatoken=D")),
        "{:?}",
        r.g.lines()
    );
}

#[test]
fn an_occurrence_cancelled_on_either_side_is_an_exdate_on_the_other() {
    let mut r = Rig::with(Direction::Both, vec![weekly("Weekly", 3, 9)]);
    // remote side: one occurrence deleted
    r.g.remote_cancel_occurrence(&rid(1), "2027-01-10T09:00:00");
    r.at = t(11);
    let rep = r.run();
    assert_eq!(rep.pulled_updated, 1, "{rep:?}");
    assert!(
        r.local
            .text(&uid(1))
            .unwrap()
            .contains("EXDATE:20270110T090000Z")
    );
    // local side: another one
    let local = r.local.text(&uid(1)).unwrap().replace(
        "EXDATE:20270110T090000Z",
        "EXDATE:20270110T090000Z\r\nEXDATE:20270117T090000Z",
    );
    r.local.person_put(&uid(1), &local);
    r.g.clear_lines();
    r.at = t(12);
    let rep = r.run();
    assert_eq!(rep.updated, 1, "{rep:?}");
    let w = r.g.writes();
    assert!(
        w.len() == 1 && w[0].starts_with("DELETE /me/events/occ."),
        "{w:?}"
    );
    assert!(r.g.0.borrow().cancelled[&rid(1)].contains("2027-01-17T09:00:00"));
}

#[test]
fn a_gone_delta_state_means_a_full_read() {
    let mut r = Rig::with(Direction::Both, vec![single("A", 2, 9)]);
    r.g.0.borrow_mut().expire_before = 1_000_000;
    r.g.remote_create(single("B", 3, 9));
    r.at = t(11);
    r.g.clear_lines();
    let rep = r.run();
    assert!(rep.error.is_none(), "{rep:?}");
    assert_eq!(rep.pulled_new, 1, "{rep:?}");
    assert!(r.local.text(&uid(2)).is_some());
    assert!(r.state.cursor.as_ref().unwrap().0.starts_with("delta:"));
}

#[test]
fn a_deleted_occurrence_of_unknown_series_triggers_a_full_read_that_finds_it() {
    let mut r = Rig::with(Direction::Read, vec![single("A", 2, 9)]);
    // an occurrence id that was never ours: Graph does not say which series it belonged to
    r.g.0
        .borrow_mut()
        .removed
        .push((999, "occ.somewhere.20270101T090000".into()));
    r.g.0.borrow_mut().seq = 999;
    r.at = t(11);
    let rep = r.run();
    assert!(rep.error.is_none(), "{rep:?}");
    assert!(r.local.text(&uid(1)).is_some(), "nothing was lost");
}

#[test]
fn paged_listings_are_followed_to_the_end() {
    let mut r = Rig::new(Direction::Read);
    r.g.0.borrow_mut().page_size = 2;
    for i in 0..5 {
        r.g.remote_create(single(&format!("E{i}"), 2 + i, 9));
    }
    let rep = r.run();
    assert_eq!((rep.read, rep.pulled_new), (5, 5), "{rep:?}");
    assert!(
        r.g.lines()
            .iter()
            .filter(|l| l.contains("$skiptoken="))
            .count()
            >= 2
    );
}

#[test]
fn rate_limits_pause_the_link_with_the_retry_after_the_server_gave() {
    let mut r = Rig::with(Direction::Both, vec![single("A", 2, 9)]);
    r.g.fail_next(429, "TooManyRequests", Some(120));
    r.at = t(11);
    let rep = r.run();
    assert_eq!(rep.error.as_deref(), Some("rate_limited"), "{rep:?}");
    assert_eq!(r.state.not_before, Some(t(11) + Duration::seconds(120)));
    r.at = t(13);
    r.g.fail_next(503, "ServiceUnavailable", Some(30));
    let rep = r.run();
    assert_eq!(rep.error.as_deref(), Some("rate_limited"), "{rep:?}");
    r.at = t(15);
    r.g.fail_next(403, "ErrorAccessDenied", None);
    let rep = r.run();
    assert_eq!(rep.error.as_deref(), Some("forbidden"), "{rep:?}");
}

#[test]
fn a_refused_token_is_renewed_once_and_then_the_link_stops() {
    let mut r = Rig::with(Direction::Both, vec![single("A", 2, 9)]);
    r.g.0.borrow_mut().token_ok = "tok-1".into();
    r.at = t(11);
    let rep = r.run();
    assert_eq!(rep.error, None, "{rep:?}");
    assert_eq!(r.tokens.renewed.get(), 1);
    r.g.0.borrow_mut().token_ok = "tok-99".into();
    r.at = t(13);
    let rep = r.run();
    assert_eq!(rep.error.as_deref(), Some("auth"), "{rep:?}");
}

#[test]
fn a_read_only_calendar_or_an_event_somebody_else_organises_is_never_written() {
    let mut other = single("Theirs", 3, 9);
    other["attendees"] = guests();
    let mut r = Rig::with(Direction::Both, vec![single("A", 2, 9), other]);
    r.g.remote_patch(&rid(2), json!({"isOrganizer": false}));
    r.at = t(11);
    r.run();
    r.edit_local(
        &uid(2),
        "SUMMARY:Theirs",
        "SUMMARY:Theirs (mine)",
        "20261224T093000Z",
    );
    r.link.invited = InvitedPolicy::PassThrough;
    r.at = t(12);
    let rep = r.run();
    assert!(r.g.writes().is_empty(), "{:?}", r.g.writes());
    assert!(
        rep.error.is_some() || rep.skipped.is_some() || rep.updated == 0,
        "{rep:?}"
    );
    r.g.0.borrow_mut().can_edit = false;
    r.edit_local(&uid(1), "SUMMARY:A", "SUMMARY:A2", "20261224T123000Z");
    r.at = t(20) + Duration::days(1);
    let rep = r.run();
    assert_eq!(rep.error.as_deref(), Some("read_only_calendar"), "{rep:?}");
    assert!(r.g.writes().is_empty(), "{:?}", r.g.writes());
}

#[test]
fn nothing_is_written_when_the_global_flag_is_off() {
    let mut r = Rig::with(Direction::Both, vec![single("A", 2, 9)]);
    r.flags.write_enabled = false;
    r.edit_local(&uid(1), "SUMMARY:A", "SUMMARY:A2", "20261224T123000Z");
    r.at = t(13);
    let rep = r.run();
    assert_eq!(rep.write_denied, Some("global_flag_off"));
    assert!(r.g.writes().is_empty());
}

#[test]
fn an_unmappable_recurrence_writes_nothing() {
    let mut r = Rig::synced(Direction::Both);
    let rdate = ev(
        "r@example.test",
        "Odd",
        3,
        "20261224T101000Z",
        "RDATE:20270105T090000Z\r\n",
    );
    r.local.person_put("r@example.test", &rdate);
    r.at = t(11);
    let rep = r.run();
    assert_eq!(
        rep.error.as_deref(),
        Some("recurrence_unmappable"),
        "{rep:?}"
    );
    assert!(r.g.writes().is_empty());
    assert!(
        r.local.text("r@example.test").is_some(),
        "the local object stays as it is"
    );
}

#[test]
fn a_dry_run_changes_nothing_anywhere() {
    let mut r = Rig::with(Direction::Both, vec![single("A", 2, 9)]);
    r.edit_local(&uid(1), "SUMMARY:A", "SUMMARY:A2", "20261224T123000Z");
    r.local.person_put(
        "n@example.test",
        &ev("n@example.test", "New", 3, "20261224T101000Z", ""),
    );
    r.at = t(13);
    let rep = r.run_mode(RunMode::DryRun);
    assert!(
        rep.dry_run && (rep.updated, rep.created) == (1, 1),
        "{rep:?}"
    );
    assert!(r.g.writes().is_empty());
    assert_eq!(r.g.event(&rid(1)).unwrap()["subject"], "A");
}

// ------------------------------------------------------------------------------------------------------ golden transcripts

fn golden(name: &str, got: &str) {
    let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("tests/golden")
        .join(name);
    if std::env::var("UPDATE_GOLDEN").is_ok() {
        std::fs::write(&path, got).unwrap();
        return;
    }
    let want = std::fs::read_to_string(&path).unwrap_or_else(|_| panic!("missing golden {name}"));
    assert_eq!(
        got, want,
        "the wire transcript changed: {name} (UPDATE_GOLDEN=1 to accept)"
    );
}

fn section(log: &mut String, title: &str, r: &Rig) {
    log.push_str(&format!("## {title}\n"));
    for l in r.g.lines() {
        log.push_str(&format!("{l}\n"));
    }
    r.g.clear_lines();
}

#[test]
fn golden_a_full_two_way_session() {
    let mut log = String::new();
    let mut r = Rig::new(Direction::Both);
    r.g.remote_create(single("Standup", 2, 9));
    let s = r.g.remote_create(weekly("Weekly", 3, 9));
    r.g.remote_exception(&s, "2027-01-03T09:00:00", json!({"subject": "Moved"}));
    r.run();
    section(&mut log, "first sync: reads only", &r);
    r.edit_local(
        &uid(1),
        "SUMMARY:Standup",
        "SUMMARY:Standup 2",
        "20261224T093000Z",
    );
    r.local.person_put(
        "n@example.test",
        &ev("n@example.test", "New", 5, "20261224T093000Z", ""),
    );
    r.at = t(11);
    r.run();
    section(&mut log, "a local edit and a local create", &r);
    r.at = t(12);
    r.run();
    section(&mut log, "quiet: our own writes come back as echoes", &r);
    r.g.remote_delete(&rid(1));
    r.at = t(13);
    r.run();
    section(&mut log, "a remote delete", &r);
    r.local.person_delete(&uid(2));
    r.at = t(14);
    r.run();
    section(&mut log, "a local delete of a series", &r);
    r.g.0.borrow_mut().expire_before = 1_000_000;
    r.at = t(15);
    r.run();
    section(&mut log, "the delta state is gone: a full read", &r);
    golden("graph_two_way_session.txt", &log);
}

#[test]
fn golden_a_conflict_and_a_guest_event_written_by_the_links_choice() {
    let mut r = Rig::with(Direction::Both, vec![single("Base", 2, 9)]);
    r.link.notify = NotifyPolicy::RemoteSchedules;
    r.local.put_as(
        &uid(1),
        &ev(&uid(1), "Local edit", 2, "20261224T100500Z", ""),
        Origin::Person,
        t(10),
    );
    r.g.remote_patch(&rid(1), json!({"subject": "Remote edit"}));
    r.local.person_put(
        "i@example.test",
        &ev("i@example.test", "Planning", 3, "20261224T101000Z", INVITE),
    );
    r.at = t(11);
    r.g.clear_lines();
    let rep = r.run();
    assert_eq!((rep.conflicts, rep.created), (1, 1), "{rep:?}");
    let mut log = String::new();
    section(
        &mut log,
        "a conflict (remote is later) and a guest event written because the link lets the remote notify",
        &r,
    );
    golden("graph_conflict_and_guests.txt", &log);
}

#[test]
fn a_retried_create_lands_on_the_same_event() {
    use eri_pim_sync::grant::WriteGrant;
    use eri_pim_sync::{Notify, Precondition, PutRequest, RemoteCalendar, RemoteId};
    let r = Rig::synced(Direction::Both);
    let st = LinkState {
        first_sync_done: true,
        ..LinkState::default()
    };
    let grant = WriteGrant::issue(&r.link, &r.flags, &st, RunMode::Apply).unwrap();
    let adapter = GraphAdapter::with_base(&r.g, &r.tokens, CAL, r.at, GRAPH);
    let ics = ev("n@example.test", "New", 3, "20261224T101000Z", "");
    let req = PutRequest {
        id: &RemoteId("n@example.test".into()),
        uid: "n@example.test",
        ics: ics.as_bytes(),
        precondition: Precondition::IfNoneMatch,
        notify: Notify::Suppress,
    };
    let a = adapter.put(&grant, &req).unwrap();
    let b = adapter.put(&grant, &req).unwrap();
    assert_eq!(a.id, b.id, "the same transaction id: the same event");
    assert_eq!(r.g.ids().len(), 1);
}

/// A weekly series written in Paris, starting the Sunday before the clocks change: the occurrences keep 09:00 on the wall, so their UTC
/// time moves by an hour. `labels` is what Graph says about the zone; `truth` is the zone the rule really lives in.
fn paris_series(label: &str, recurrence_zone: Option<&str>, truth: &str) -> serde_json::Value {
    let mut e = weekly("Weekly in Paris", 80, 8);
    e["originalStartTimeZone"] = json!(label);
    e["_zone"] = json!(truth);
    if let Some(z) = recurrence_zone {
        e["recurrence"]["range"]["recurrenceTimeZone"] = json!(z);
    }
    e["recurrence"]["range"]["numberOfOccurrences"] = json!(8);
    e
}

#[test]
fn a_series_that_crosses_a_clock_change_has_no_invented_cancelled_occurrences() {
    // the zone is known: the rule is expanded where it lives
    let mut r = Rig::new(Direction::Read);
    r.g.remote_create(paris_series("Europe/Paris", None, "Europe/Paris"));
    let rep = r.run();
    assert!(rep.error.is_none(), "{rep:?}");
    let t = r.local.text(&uid(1)).unwrap();
    assert!(
        t.contains("DTSTART;TZID=Europe/Paris:20270314T090000"),
        "{t}"
    );
    assert!(!t.contains("EXDATE"), "nothing was cancelled: {t}");
    // the name of the zone does not resolve (Graph says so for a custom zone) but the rule carries its own: used
    let mut r = Rig::new(Direction::Read);
    r.g.remote_create(paris_series(
        "Customized Time Zone",
        Some("Europe/Paris"),
        "Europe/Paris",
    ));
    assert!(r.run().error.is_none());
    assert!(!r.local.text(&uid(1)).unwrap().contains("EXDATE"));
    // the zone is not known at all: nothing is called cancelled, rather than every occurrence after the change
    let mut r = Rig::new(Direction::Read);
    r.g.remote_create(paris_series("Customized Time Zone", None, "Europe/Paris"));
    assert!(r.run().error.is_none());
    let t = r.local.text(&uid(1)).unwrap();
    assert!(!t.contains("EXDATE"), "{t}");
    assert!(t.contains("RRULE:FREQ=WEEKLY"), "{t}");
}

#[test]
fn an_occurrence_really_cancelled_in_a_zoned_series_is_still_found() {
    let mut r = Rig::new(Direction::Read);
    let s =
        r.g.remote_create(paris_series("Europe/Paris", None, "Europe/Paris"));
    // the 4th of April 2027 09:00 Paris is 07:00 UTC (summer time)
    r.g.remote_cancel_occurrence(&s, "2027-04-04T07:00:00");
    assert!(r.run().error.is_none());
    let t = r.local.text(&uid(1)).unwrap();
    assert_eq!(t.matches("EXDATE").count(), 1, "{t}");
    assert!(
        t.contains("EXDATE;TZID=Europe/Paris:20270404T090000"),
        "{t}"
    );
}

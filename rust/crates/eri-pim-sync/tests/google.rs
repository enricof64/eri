// SPDX-License-Identifier: MPL-2.0
//! The engine against a fake Google Calendar server (in memory, invented data): the guarantees of docs/dev/eri-pim-twoway-sync.md as
//! they hold for the Google adapter. Names and addresses are invented (`example.test`).
mod support;

use chrono::{Duration, TimeZone, Utc};
use eri_pim_sync::google::GoogleAdapter;
use eri_pim_sync::local::Origin;
use eri_pim_sync::*;
use serde_json::json;
use std::collections::BTreeSet;
use support::google::*;
use support::*;

struct Rig {
    g: FakeGoogle,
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
            g: FakeGoogle::new(),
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
        let adapter = GoogleAdapter::with_base(&self.g, &self.tokens, CAL, GBASE);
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

    /// A rig past its first sync with the events already linked.
    fn with(dir: Direction, evs: Vec<serde_json::Value>) -> Rig {
        let mut r = Rig::new(dir);
        for e in evs {
            r.g.remote_insert(e);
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

fn uid(id: &str) -> String {
    format!("{id}@google.example.test")
}

fn t(h: u32) -> chrono::DateTime<Utc> {
    Utc.with_ymd_and_hms(2026, 12, 24, h, 0, 0).unwrap()
}

// ------------------------------------------------------------------------------------------------------ reading

#[test]
fn the_first_sync_reads_timed_zoned_and_all_day_events_and_never_writes() {
    let mut r = Rig::new(Direction::Both);
    r.g.remote_insert(gev("e1", "Standup", 2));
    r.g.remote_insert(gev_paris("e2", "Lunch in Paris", 3));
    r.g.remote_insert(gev_allday("e3", "Holiday", 4));
    r.local.preexisting(
        "old@example.test",
        &ev("old@example.test", "Local only", 5, "20261201T080000Z", ""),
    );
    let rep = r.run();
    assert!(rep.error.is_none(), "{rep:?}");
    assert_eq!((rep.read, rep.pulled_new), (3, 3), "{rep:?}");
    assert!(r.g.writes().is_empty(), "{:?}", r.g.lines());
    assert_eq!(rep.write_denied, Some("first_sync"));
    let a = r.local.text(&uid("e1")).unwrap();
    assert!(a.contains("DTSTART:") && a.contains("Z\r\n"), "{a}");
    let p = r.local.text(&uid("e2")).unwrap();
    assert!(p.contains("DTSTART;TZID=Europe/Paris:"), "{p}");
    assert!(
        p.contains("BEGIN:VTIMEZONE"),
        "a zoned event carries its VTIMEZONE: {p}"
    );
    let d = r.local.text(&uid("e3")).unwrap();
    assert!(
        d.contains("DTSTART;VALUE=DATE:") && d.contains("DTEND;VALUE=DATE:"),
        "{d}"
    );
    assert!(r.state.cursor.as_ref().unwrap().0.starts_with("sync:"));
    // the window is asked of the server, 30 days back
    assert!(
        r.g.lines()
            .iter()
            .any(|l| l.contains("timeMin=2026-11-24T10:00:00Z")),
        "{:?}",
        r.g.lines()
    );
}

#[test]
fn a_series_with_a_moved_instance_and_a_cancelled_one_is_one_object() {
    let mut r = Rig::new(Direction::Read);
    r.g.remote_insert(gseries("s1", "Weekly review"));
    r.g.remote_insert(gexception("s1", 1, "Review (moved)", 2));
    r.g.remote_insert(gexception("s1", 3, "x", 0));
    r.g.remote_delete("s1_20270117T090000Z");
    let rep = r.run();
    assert_eq!((rep.read, rep.pulled_new), (1, 1), "{rep:?}");
    let t = r.local.text(&uid("s1")).unwrap();
    assert_eq!(t.matches("BEGIN:VEVENT").count(), 2, "{t}");
    assert!(t.contains("RRULE:FREQ=WEEKLY;COUNT=5"), "{t}");
    assert!(
        t.contains("RECURRENCE-ID:20261238") || t.contains("RECURRENCE-ID:"),
        "{t}"
    );
    assert!(t.contains("Review (moved)"), "{t}");
    assert!(
        t.contains("EXDATE:"),
        "the cancelled instance is an EXDATE: {t}"
    );
}

#[test]
fn conference_data_is_shown_and_never_sent_back() {
    let mut e = gev("c1", "Call", 2);
    e["conferenceData"] = json!({"entryPoints": [{"entryPointType": "video", "uri": "https://meet.example.test/abc"}]});
    e["reminders"] =
        json!({"useDefault": false, "overrides": [{"method": "popup", "minutes": 10}]});
    let mut r = Rig::with(Direction::Both, vec![e]);
    let t = r.local.text(&uid("c1")).unwrap();
    assert!(
        t.contains("X-GOOGLE-CONFERENCE:https://meet.example.test/abc"),
        "{t}"
    );
    r.edit_local(
        &uid("c1"),
        "SUMMARY:Call",
        "SUMMARY:Call (long)",
        "20261224T093000Z",
    );
    r.at = t_at(11);
    let rep = r.run();
    assert_eq!(rep.updated, 1, "{rep:?}");
    let g = r.g.event("c1").unwrap();
    assert_eq!(g["summary"], "Call (long)");
    assert!(
        g["conferenceData"]["entryPoints"][0]["uri"].is_string(),
        "conference data kept"
    );
    assert_eq!(
        g["reminders"]["overrides"][0]["minutes"], 10,
        "reminders kept"
    );
}

fn t_at(h: u32) -> chrono::DateTime<Utc> {
    t(h)
}

// ------------------------------------------------------------------------------------------------------ writing

#[test]
fn a_local_edit_is_patched_with_if_match_send_updates_none_and_the_echo_is_ignored() {
    let mut r = Rig::with(Direction::Both, vec![gev("e1", "Standup", 2)]);
    let before = r.state.objects[&uid("e1")].base_version.clone();
    r.edit_local(
        &uid("e1"),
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
    let etag = serde_json::from_str::<std::collections::BTreeMap<String, String>>(&before.0)
        .unwrap()["e1"]
        .clone();
    assert!(
        r.g.writes().iter().any(|l| l
            == &format!(
                "PATCH /calendars/{CAL}/events/e1?sendUpdates=none if-match={etag} grant=lnk-1"
            )),
        "{:?}",
        r.g.lines()
    );
    assert_eq!(r.g.event("e1").unwrap()["summary"], "Standup (moved)");
    assert_eq!(
        r.g.event("e1").unwrap()["extendedProperties"]["private"]["eriUid"],
        uid("e1")
    );
    // our own write comes back with the very version the write answered with: nothing applied, nothing pushed
    r.g.clear_lines();
    let rep = r.run();
    assert_eq!(
        (rep.pulled_updated, rep.updated, rep.created, rep.read),
        (0, 0, 0, 0),
        "{rep:?}"
    );
    assert!(r.g.writes().is_empty());
    assert_eq!(
        r.local
            .text(&uid("e1"))
            .map(|t| t.contains("Standup (moved)")),
        Some(true)
    );
}

#[test]
fn a_local_create_is_an_insert_with_a_deterministic_id_and_the_eri_uid() {
    let mut r = Rig::synced(Direction::Both);
    r.local.person_put(
        "new@example.test",
        &ev(
            "new@example.test",
            "Dentist",
            4,
            "20261224T090000Z",
            "SUMMARY:ignored-duplicate\r\n",
        ),
    );
    r.g.clear_lines();
    let rep = r.run();
    assert_eq!(rep.created, 1, "{rep:?}");
    let ids = r.g.live_ids();
    assert_eq!(ids.len(), 1);
    assert!(
        ids[0].starts_with("eri")
            && ids[0]
                .bytes()
                .all(|b| b.is_ascii_digit() || (b'a'..=b'v').contains(&b)),
        "{ids:?}"
    );
    let g = r.g.event(&ids[0]).unwrap();
    assert_eq!(
        g["extendedProperties"]["private"]["eriUid"],
        "new@example.test"
    );
    assert!(g["extendedProperties"]["private"]["eriEcho"].is_string());
    let rep = r.run();
    assert_eq!(
        (rep.pulled_new, rep.pulled_updated, rep.created, rep.updated),
        (0, 0, 0, 0),
        "{rep:?}"
    );
    assert_eq!(
        r.local
            .text("new@example.test")
            .map(|t| t.contains("Dentist")),
        Some(true)
    );
    // the linked object keeps the ERI uid, not Google's
    assert!(r.state.objects.contains_key("new@example.test"));
}

#[test]
fn invited_events_never_make_google_notify_unless_the_link_says_so() {
    let mut r = Rig::synced(Direction::Both);
    r.local.person_put(
        "i@example.test",
        &ev("i@example.test", "Planning", 3, "20261224T101000Z", INVITE),
    );
    let rep = r.run();
    assert_eq!(
        (rep.created, rep.held_invited),
        (1, 0),
        "Google can be told to stay quiet: {rep:?}"
    );
    assert_eq!(r.g.0.borrow().would_notify, 0);
    for l in r.g.writes() {
        assert!(l.contains("sendUpdates=none"), "{l}");
    }
    // an explicit opt-in per calendar: the remote may notify
    r.link.notify = NotifyPolicy::RemoteSchedules;
    r.local.person_put(
        "j@example.test",
        &ev("j@example.test", "Offsite", 3, "20261224T102000Z", INVITE),
    );
    r.at = t(11);
    let rep = r.run();
    assert_eq!(rep.created, 1, "{rep:?}");
    assert!(
        r.g.writes().last().unwrap().contains("sendUpdates=all"),
        "{:?}",
        r.g.writes()
    );
}

#[test]
fn a_guest_written_held_by_the_calendar_api_reaches_google_without_a_notification() {
    // what `POST /v1/calendar/events` writes without `send_invitations`: SCHEDULE-AGENT=CLIENT and the private X-ERI-HELD
    let held = "ATTENDEE;CN=\"Ada\";PARTSTAT=NEEDS-ACTION;RSVP=TRUE;SCHEDULE-AGENT=CLIENT;X-ERI-HELD=TRUE:mailto:ada@example.test\r\n";
    let mut r = Rig::synced(Direction::Both);
    r.local.person_put(
        "h@example.test",
        &ev("h@example.test", "Planning", 3, "20261224T101000Z", held),
    );
    let rep = r.run();
    assert_eq!((rep.created, rep.held_invited), (1, 0), "{rep:?}");
    assert_eq!(
        r.g.0.borrow().would_notify,
        0,
        "Google was never asked to notify"
    );
    for l in r.g.writes() {
        assert!(l.contains("sendUpdates=none"), "{l}");
    }
    let (_, body) = r.g.0.borrow().bodies.last().cloned().unwrap();
    assert_eq!(body["attendees"][0]["email"], "ada@example.test");
}

#[test]
fn every_write_line_says_what_google_does_about_guests() {
    let mut r = Rig::with(
        Direction::Both,
        vec![
            gev("e1", "A", 2),
            gev("e2", "B", 3),
            gseries("s1", "Weekly"),
        ],
    );
    r.local.person_put(
        "n@example.test",
        &ev("n@example.test", "New", 5, "20261224T101000Z", INVITE),
    );
    r.edit_local(&uid("e1"), "SUMMARY:A", "SUMMARY:A2", "20261224T101000Z");
    r.local.person_delete(&uid("e2"));
    r.at = t(11);
    r.run();
    let w = r.g.writes();
    assert!(w.len() >= 3, "{w:?}");
    for l in &w {
        assert!(l.contains("sendUpdates=none"), "{l}");
        assert!(l.contains("grant=lnk-1"), "{l}");
    }
    for (l, b) in &r.g.0.borrow().bodies {
        assert!(
            b.get("conferenceData").is_none()
                && b.get("reminders").is_none()
                && b.get("organizer").is_none(),
            "{l}"
        );
    }
}

#[test]
fn what_google_has_no_field_for_survives_a_remote_edit() {
    let mut r = Rig::with(Direction::Both, vec![gev("e1", "Standup", 2)]);
    // a local edit that adds an alarm and a linked person: Google keeps them in a private property
    let t0 = r.local.text(&uid("e1")).unwrap();
    let t1 = t0.replace(
        "END:VEVENT",
        "X-ERI-LINKED-PERSON:urn:eri:person:abc\r\nBEGIN:VALARM\r\nACTION:DISPLAY\r\nTRIGGER:-PT10M\r\nDESCRIPTION:r\r\nEND:VALARM\r\nEND:VEVENT",
    );
    r.local.person_put(&uid("e1"), &t1);
    let rep = r.run();
    assert_eq!(rep.updated, 1, "{rep:?}");
    r.run();
    // another client edits the title: the pull must keep the alarm and the link
    r.g.remote_patch("e1", json!({"summary": "Standup (remote)"}));
    r.at = t(11);
    let rep = r.run();
    assert_eq!(rep.pulled_updated, 1, "{rep:?}");
    let t2 = r.local.text(&uid("e1")).unwrap();
    assert!(
        t2.contains("Standup (remote)")
            && t2.contains("X-ERI-LINKED-PERSON:urn:eri:person:abc")
            && t2.contains("BEGIN:VALARM"),
        "{t2}"
    );
}

// ------------------------------------------------------------------------------------------------------ conflicts and exceptions

#[test]
fn both_sides_edit_the_same_event_the_later_writer_wins_and_the_other_is_kept() {
    let mut r = Rig::with(Direction::Both, vec![gev("e1", "Base", 2)]);
    r.edit_local(
        &uid("e1"),
        "SUMMARY:Base",
        "SUMMARY:Local edit",
        "20261224T100500Z",
    );
    r.g.remote_patch("e1", json!({"summary": "Remote edit"}));
    r.at = t(11);
    let rep = r.run();
    assert_eq!(rep.conflicts, 1, "{rep:?}");
    assert_eq!(r.g.event("e1").unwrap()["summary"], "Remote edit");
    let copies: Vec<String> = r
        .local
        .uids()
        .into_iter()
        .filter(|u| u != &uid("e1"))
        .collect();
    assert_eq!(copies.len(), 1, "{:?}", r.local.uids());
    let c = r.local.text(&copies[0]).unwrap();
    assert!(
        c.contains("Conflict copy: ")
            && c.contains("Local edit")
            && c.contains("X-ERI-NO-SYNC:TRUE"),
        "{c}"
    );
    // the conflict copy never goes to Google
    r.run();
    assert_eq!(r.g.live_ids(), vec!["e1".to_string()]);
}

#[test]
fn a_moved_instance_and_an_edited_series_merge_by_component() {
    let mut r = Rig::with(
        Direction::Both,
        vec![
            gseries("s1", "Weekly"),
            gexception("s1", 1, "Instance A", 1),
        ],
    );
    // the remote moves another instance; locally the series title changes
    r.g.remote_insert(gexception("s1", 2, "Instance B", 2));
    r.edit_local(
        &uid("s1"),
        "SUMMARY:Weekly",
        "SUMMARY:Weekly (renamed)",
        "20261224T101000Z",
    );
    r.at = t(11);
    let rep = r.run();
    assert_eq!(rep.conflicts, 0, "{rep:?}");
    assert_eq!(rep.merged, 1, "{rep:?}");
    assert_eq!(r.g.event("s1").unwrap()["summary"], "Weekly (renamed)");
    let t = r.local.text(&uid("s1")).unwrap();
    assert!(
        t.contains("Instance A") && t.contains("Instance B") && t.contains("Weekly (renamed)"),
        "{t}"
    );
}

#[test]
fn a_free_busy_flip_and_a_changed_rule_reach_google_as_patches() {
    let mut r = Rig::with(
        Direction::Both,
        vec![gev("e1", "A", 2), gseries("s1", "Weekly")],
    );
    // `PATCH /v1/calendar/events/{uid}` with `transparent` and with `rrule` (scope all)
    r.edit_local(
        &uid("e1"),
        "SUMMARY:A",
        "SUMMARY:A\r\nTRANSP:TRANSPARENT",
        "20261224T101000Z",
    );
    r.edit_local(&uid("s1"), "COUNT=5", "COUNT=8", "20261224T101000Z");
    r.g.clear_lines();
    r.at = t(11);
    let rep = r.run();
    assert_eq!(rep.updated, 2, "{rep:?}");
    assert_eq!(r.g.event("e1").unwrap()["transparency"], "transparent");
    assert_eq!(
        r.g.event("s1").unwrap()["recurrence"],
        json!(["RRULE:FREQ=WEEKLY;COUNT=8"])
    );
    for l in r.g.writes() {
        assert!(l.contains("sendUpdates=none"), "{l}");
    }
}

#[test]
fn a_local_edit_of_one_instance_patches_that_instance_only() {
    let mut r = Rig::with(Direction::Both, vec![gseries("s1", "Weekly")]);
    // a new exception made locally: the third week moves two hours later
    let t0 = r.local.text(&uid("s1")).unwrap();
    let d = (now() + Duration::days(17)).format("%Y%m%d").to_string();
    let ov = format!(
        "BEGIN:VEVENT\r\nUID:{}\r\nDTSTAMP:20261224T100000Z\r\nRECURRENCE-ID:{d}T090000Z\r\nDTSTART:{d}T110000Z\r\nDTEND:{d}T120000Z\r\nSUMMARY:Weekly (late)\r\nEND:VEVENT\r\n",
        uid("s1")
    );
    let t1 = t0.replace("END:VCALENDAR", &format!("{ov}END:VCALENDAR"));
    r.local.person_put(&uid("s1"), &t1);
    r.g.clear_lines();
    let rep = r.run();
    assert_eq!(rep.updated, 1, "{rep:?}");
    let w = r.g.writes();
    assert_eq!(
        w.len(),
        1,
        "the master is untouched, only the instance is written: {w:?}"
    );
    assert!(
        w[0].starts_with(&format!(
            "PATCH /calendars/{CAL}/events/s1_{d}T090000Z?sendUpdates=none"
        )),
        "{w:?}"
    );
    let x = r.g.event(&format!("s1_{d}T090000Z")).unwrap();
    assert_eq!(x["summary"], "Weekly (late)");
    let rep = r.run();
    assert_eq!(
        (rep.updated, rep.pulled_updated, rep.read),
        (0, 0, 0),
        "{rep:?}"
    );
}

// ------------------------------------------------------------------------------------------------------ deletions

#[test]
fn a_local_delete_is_a_conditional_delete_and_a_gone_event_counts_as_done() {
    let mut r = Rig::with(
        Direction::Both,
        vec![gev("e1", "A", 2), gev("e2", "B", 3), gev("e3", "C", 4)],
    );
    r.local.person_delete(&uid("e1"));
    r.g.clear_lines();
    let rep = r.run();
    assert_eq!(rep.deleted, 1, "{rep:?}");
    assert!(
        r.g.writes().iter().any(|l| l.starts_with(&format!(
            "DELETE /calendars/{CAL}/events/e1?sendUpdates=none if-match="
        ))),
        "{:?}",
        r.g.lines()
    );
    assert_eq!(r.g.live_ids(), vec!["e2".to_string(), "e3".to_string()]);
    // deleted elsewhere first: Google answers 410 to the delete, which is not an invalid token
    r.g.remote_delete("e2");
    r.local.person_delete(&uid("e2"));
    r.at = t(11);
    let rep = r.run();
    assert_eq!(rep.error, None, "{rep:?}");
    assert!(r.local.text(&uid("e2")).is_none());
}

#[test]
fn a_remote_delete_comes_through_the_sync_token_as_a_cancelled_event() {
    let mut r = Rig::with(
        Direction::Both,
        vec![gev("e1", "A", 2), gev("e2", "B", 3), gev("e3", "C", 4)],
    );
    r.g.remote_delete("e1");
    r.at = t(11);
    let rep = r.run();
    assert_eq!(rep.pulled_deleted, 1, "{rep:?}");
    assert!(r.local.text(&uid("e1")).is_none());
    assert!(r.local.text(&uid("e2")).is_some());
}

#[test]
fn a_deleted_event_edited_locally_comes_back_on_google_with_the_same_id() {
    let mut r = Rig::with(
        Direction::Both,
        vec![gev("e1", "A", 2), gev("e2", "B", 3), gev("e3", "C", 4)],
    );
    r.g.remote_delete("e1");
    r.edit_local(
        &uid("e1"),
        "SUMMARY:A",
        "SUMMARY:A kept",
        "20261224T101000Z",
    );
    r.at = t(11);
    let rep = r.run();
    assert_eq!(rep.delete_vs_edit, 1, "{rep:?}");
    // the person's edit wins; ERI creates it again under its own deterministic id (Google keeps a deleted id reserved)
    let back: Vec<_> = r
        .g
        .live_ids()
        .into_iter()
        .filter(|i| r.g.event(i).unwrap()["extendedProperties"]["private"]["eriUid"] == uid("e1"))
        .collect();
    assert_eq!(back.len(), 1, "{:?}", r.g.lines());
    assert_eq!(r.g.event(&back[0]).unwrap()["summary"], "A kept");
}

// ------------------------------------------------------------------------------------------------------ resync, window, brakes

#[test]
fn a_gone_sync_token_means_a_full_read_and_aged_events_are_not_deleted() {
    let mut r = Rig::with(
        Direction::Both,
        vec![
            gev("e1", "Soon", 2),
            gev("e2", "Soon too", 3),
            gev("e3", "Old news", 4),
        ],
    );
    // 40 days later the third event lies before the window; the server forgets the token
    r.at = now() + Duration::days(40);
    r.g.0.borrow_mut().expire_before = 1_000_000;
    // the earlier events have passed too: only the clock changes, nothing is deleted anywhere
    let rep = r.run();
    assert_eq!(rep.error, None, "{rep:?}");
    for u in ["e1", "e2", "e3"] {
        assert!(
            r.local.text(&uid(u)).is_some(),
            "{u} must survive the full read"
        );
    }
    assert_eq!(rep.pulled_deleted, 0, "{rep:?}");
    assert_eq!(r.g.live_ids().len(), 3);
    assert!(r.state.cursor.as_ref().unwrap().0.starts_with("sync:"));
}

#[test]
fn an_empty_listing_from_a_broken_remote_cannot_wipe_the_calendar() {
    let mut r = Rig::with(
        Direction::Both,
        (1..=8)
            .map(|i| gev(&format!("e{i}"), &format!("Event {i}"), i))
            .collect(),
    );
    r.g.0.borrow_mut().expire_before = 1_000_000;
    r.g.0.borrow_mut().empty_lists = true;
    r.at = t(11);
    // the ids the empty list omits are asked for one by one before they are called deleted
    let rep = r.run();
    assert_eq!(rep.pulled_deleted, 0, "{rep:?}");
    assert_eq!(r.local.uids().len(), 8);
}

#[test]
fn without_a_sync_token_google_is_read_with_updated_min() {
    let mut r = Rig::new(Direction::Both);
    r.g.0.borrow_mut().sync_tokens = false;
    r.g.remote_insert(gev("e1", "A", 2));
    r.g.remote_insert(gev("e2", "B", 3));
    let rep = r.run();
    assert_eq!(rep.pulled_new, 2, "{rep:?}");
    assert!(
        r.state.cursor.as_ref().unwrap().0.starts_with("upd:"),
        "{:?}",
        r.state.cursor
    );
    r.g.remote_patch("e1", json!({"summary": "A!"}));
    r.g.remote_delete("e2");
    r.g.clear_lines();
    r.at = t(11);
    let rep = r.run();
    assert_eq!((rep.pulled_updated, rep.pulled_deleted), (1, 1), "{rep:?}");
    assert!(r.g.lines()[0].contains("updatedMin="), "{:?}", r.g.lines());
    assert!(r.local.text(&uid("e1")).unwrap().contains("A!"));
}

#[test]
fn paged_listings_are_followed_to_the_end() {
    let mut r = Rig::new(Direction::Read);
    r.g.0.borrow_mut().page_size = 2;
    for i in 1..=5 {
        r.g.remote_insert(gev(&format!("e{i}"), &format!("E{i}"), i));
    }
    let rep = r.run();
    assert_eq!(rep.pulled_new, 5, "{rep:?}");
    assert!(
        r.g.lines().iter().any(|l| l.contains("pageToken=P2")),
        "{:?}",
        r.g.lines()
    );
}

// ------------------------------------------------------------------------------------------------------ errors and limits

#[test]
fn rate_limits_pause_the_link_with_the_retry_after_the_server_gave() {
    let mut r = Rig::with(Direction::Both, vec![gev("e1", "A", 2)]);
    r.g.fail_next(429, "rateLimitExceeded", Some(120));
    r.at = t(11);
    let rep = r.run();
    assert_eq!(rep.error.as_deref(), Some("rate_limited"), "{rep:?}");
    assert_eq!(r.state.not_before, Some(t(11) + Duration::seconds(120)));
    // a 403 with a rate-limit reason is the same thing
    r.at = t(13);
    r.g.fail_next(403, "userRateLimitExceeded", None);
    let rep = r.run();
    assert_eq!(rep.error.as_deref(), Some("rate_limited"), "{rep:?}");
    // a plain 403 is not
    r.at = t(15);
    r.g.fail_next(403, "forbidden", None);
    let rep = r.run();
    assert_eq!(rep.error.as_deref(), Some("forbidden"), "{rep:?}");
}

#[test]
fn a_refused_token_is_renewed_once_and_then_the_link_stops() {
    let mut r = Rig::with(Direction::Both, vec![gev("e1", "A", 2)]);
    // the server stops accepting tok-0: the adapter asks for a fresh token and goes on
    r.g.0.borrow_mut().token_ok = "tok-1".into();
    r.at = t(11);
    let rep = r.run();
    assert_eq!(rep.error, None, "{rep:?}");
    assert_eq!(r.tokens.renewed.get(), 1);
    // a token that is refused again after a renewal: reconnect needed
    r.g.0.borrow_mut().token_ok = "tok-99".into();
    r.at = t(13);
    let rep = r.run();
    assert_eq!(rep.error.as_deref(), Some("auth"), "{rep:?}");
}

#[test]
fn a_read_only_calendar_is_never_written() {
    let mut r = Rig::with(Direction::Both, vec![gev("e1", "A", 2)]);
    r.g.0.borrow_mut().access_role = "reader".into();
    r.edit_local(&uid("e1"), "SUMMARY:A", "SUMMARY:A2", "20261224T101000Z");
    r.at = t(11);
    let rep = r.run();
    assert_eq!(rep.error.as_deref(), Some("read_only_calendar"), "{rep:?}");
    assert!(r.g.writes().is_empty());
    assert_eq!(r.g.event("e1").unwrap()["summary"], "A");
}

#[test]
fn a_birthday_or_other_special_event_is_read_only() {
    let mut e = gev("b1", "Anna's birthday", 2);
    e["eventType"] = json!("birthday");
    let mut r = Rig::with(Direction::Both, vec![e]);
    assert!(
        r.local
            .text(&uid("b1"))
            .unwrap()
            .contains("X-GOOGLE-EVENT-TYPE:birthday")
    );
    r.edit_local(
        &uid("b1"),
        "SUMMARY:Anna's birthday",
        "SUMMARY:Anna's birthday!",
        "20261224T101000Z",
    );
    r.at = t(11);
    let rep = r.run();
    assert_eq!(rep.error.as_deref(), Some("read_only_event"), "{rep:?}");
    assert!(r.g.writes().is_empty(), "{:?}", r.g.writes());
}

#[test]
fn nothing_is_written_when_the_global_flag_is_off() {
    let mut r = Rig::with(Direction::Both, vec![gev("e1", "A", 2)]);
    r.flags.write_enabled = false;
    r.edit_local(&uid("e1"), "SUMMARY:A", "SUMMARY:A2", "20261224T101000Z");
    r.at = t(11);
    let rep = r.run();
    assert_eq!(rep.write_denied, Some("global_flag_off"), "{rep:?}");
    assert!(r.g.writes().is_empty());
}

#[test]
fn a_reused_event_id_that_is_alive_is_a_precondition_failure_not_a_second_event() {
    let mut r = Rig::synced(Direction::Both);
    r.local.person_put(
        "new@example.test",
        &ev("new@example.test", "Dentist", 4, "20261224T090000Z", ""),
    );
    // the deterministic id is already taken by a live event (a retried insert whose answer was lost)
    let id = GoogleAdapter::with_base(&r.g, &r.tokens, CAL, GBASE)
        .new_id("new@example.test")
        .0;
    let mut e = gev(&id, "Taken", 4);
    e["extendedProperties"] = json!({"private": {"eriUid": "someone-else"}});
    r.g.remote_insert(e);
    let rep = r.run();
    assert_eq!(rep.created, 0, "{rep:?}");
    assert_eq!(r.g.live_ids().len(), 1);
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
    r.g.remote_insert(gev("e1", "Standup", 2));
    r.g.remote_insert(gseries("s1", "Weekly"));
    r.g.remote_insert(gexception("s1", 1, "Moved", 1));
    r.run();
    section(&mut log, "first sync: reads only", &r);
    r.edit_local(
        &uid("e1"),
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
    r.g.remote_delete("e1");
    r.at = t(13);
    r.run();
    section(&mut log, "a remote delete", &r);
    r.local.person_delete(&uid("s1"));
    r.at = t(14);
    r.run();
    section(&mut log, "a local delete of a series", &r);
    r.g.0.borrow_mut().expire_before = 1_000_000;
    r.at = t(15);
    r.run();
    section(&mut log, "the token is gone: a full read", &r);
    golden("google_two_way_session.txt", &log);
}

#[test]
fn golden_a_conflict_and_a_guest_event_with_the_remote_allowed_to_notify() {
    let mut r = Rig::with(Direction::Both, vec![gev("e1", "Base", 2)]);
    r.link.notify = NotifyPolicy::RemoteSchedules;
    r.local.put_as(
        &uid("e1"),
        &ev(&uid("e1"), "Local edit", 2, "20261224T100500Z", ""),
        Origin::Person,
        t(10),
    );
    r.g.remote_patch("e1", json!({"summary": "Remote edit"}));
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
        "a conflict (remote is later) and a guest event written with sendUpdates=all by the link's choice",
        &r,
    );
    golden("google_conflict_and_guests.txt", &log);
}

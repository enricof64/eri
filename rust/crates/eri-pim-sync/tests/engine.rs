// SPDX-License-Identifier: MPL-2.0
//! The engine against a fake CalDAV server (in memory, invented data): the guarantees of docs/dev/eri-pim-twoway-sync.md.
mod support;

use chrono::{Duration, TimeZone, Utc};
use eri_pim_sync::caldav::CalDavAdapter;
use eri_pim_sync::local::Origin;
use eri_pim_sync::transport::Credentials;
use eri_pim_sync::*;
use std::collections::BTreeSet;
use support::*;

struct Rig {
    dav: FakeDav,
    local: FakeLocal,
    link: LinkConfig,
    flags: GlobalFlags,
    state: LinkState,
    confirmed: BTreeSet<(String, String)>,
    at: chrono::DateTime<Utc>,
}

impl Rig {
    fn new(dir: Direction) -> Rig {
        let mut link = LinkConfig::new("lnk-1", "work", COLL);
        link.enabled = true;
        link.direction = dir;
        Rig {
            dav: FakeDav::new(),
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
        let adapter = CalDavAdapter::new(
            &self.dav,
            BASE,
            COLL,
            Credentials::Basic {
                user: "u".into(),
                pass: "p".into(),
            },
        );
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

    /// The first run, which never writes; leaves the rig past its first sync.
    fn synced(dir: Direction) -> Rig {
        let mut r = Rig::new(dir);
        let rep = r.run();
        assert!(rep.error.is_none(), "{rep:?}");
        assert!(r.state.first_sync_done);
        r
    }
}

fn t(h: u32) -> chrono::DateTime<Utc> {
    Utc.with_ymd_and_hms(2026, 12, 24, h, 0, 0).unwrap()
}

#[test]
fn the_first_sync_reads_and_never_writes() {
    let mut r = Rig::new(Direction::Both);
    r.dav.remote_put(
        "a.ics",
        &ev("a@example.test", "Remote A", 2, "20261201T080000Z", ""),
    );
    // the person already has events and has edited since linking: none of it may be uploaded by the first run
    r.local.preexisting(
        "old@example.test",
        &ev("old@example.test", "Local only", 5, "20261201T080000Z", ""),
    );
    r.local.person_put(
        "new@example.test",
        &ev("new@example.test", "Local new", 6, "20261224T090000Z", ""),
    );
    let rep = r.run();
    assert_eq!(r.dav.writes(), 0, "{:?}", r.dav.lines());
    assert_eq!(rep.write_denied, Some("first_sync"));
    assert_eq!(rep.pulled_new, 1);
    assert!(r.local.text("a@example.test").is_some());
    assert_eq!(r.dav.names(), vec!["a.ics"]);
    assert!(r.state.first_sync_done);
    // the journal was not a to-do list: the second run does not upload what existed before linking
    let rep2 = r.run();
    assert_eq!(rep2.created, 0, "{rep2:?}");
    assert_eq!(r.dav.writes(), 0);
}

#[test]
fn a_local_edit_is_written_with_if_match_and_the_echo_is_ignored() {
    let mut r = Rig::synced(Direction::Both);
    r.dav.remote_put(
        "a.ics",
        &ev("a@example.test", "Standup", 2, "20261201T080000Z", ""),
    );
    let rep = r.run();
    assert_eq!(rep.pulled_new, 1);
    let e1 = r.state.objects["a@example.test"].base_version.clone();
    r.local.person_put(
        "a@example.test",
        &ev(
            "a@example.test",
            "Standup (moved)",
            2,
            "20261224T090000Z",
            "",
        ),
    );
    r.dav.clear_lines();
    let rep = r.run();
    assert_eq!(
        (rep.updated, rep.created, rep.deleted),
        (1, 0, 0),
        "{rep:?}"
    );
    let lines = r.dav.lines();
    assert!(
        lines
            .iter()
            .any(|l| l == &format!("PUT {COLL}a.ics if-match={} grant=lnk-1", e1.0)),
        "{lines:?}"
    );
    assert!(r.dav.get("a.ics").unwrap().contains("Standup (moved)"));
    // the next run sees our own write come back and neither applies nor pushes it
    r.dav.clear_lines();
    let rep = r.run();
    assert_eq!(
        (rep.pulled_updated, rep.updated, rep.read),
        (0, 0, 0),
        "{rep:?}"
    );
    assert_eq!(r.dav.writes(), 0);
    // and a third run is silent too
    let rep = r.run();
    assert_eq!((rep.echoes, rep.read, rep.updated), (0, 0, 0));
}

#[test]
fn echo_is_recognised_by_content_when_the_server_gives_no_etag() {
    let mut r = Rig::synced(Direction::Both);
    r.dav.0.borrow_mut().etag_in_put = false;
    r.local.person_put(
        "n@example.test",
        &ev("n@example.test", "Created here", 3, "20261224T090000Z", ""),
    );
    let rep = r.run();
    assert_eq!(rep.created, 1);
    let rep = r.run();
    assert_eq!(rep.echoes, 1, "{rep:?}");
    assert_eq!(r.dav.writes(), 1, "{:?}", r.dav.lines());
    // the base version was filled in from the echo, so a later edit is conditional on a real version
    assert!(!r.state.objects["n@example.test"].base_version.0.is_empty());
    r.local.person_put(
        "n@example.test",
        &ev(
            "n@example.test",
            "Created here v2",
            3,
            "20261224T091000Z",
            "",
        ),
    );
    let rep = r.run();
    assert_eq!(rep.updated, 1, "{rep:?}");
    assert!(r.dav.get("n.ics").is_none());
    assert!(
        r.dav
            .names()
            .iter()
            .any(|n| n.starts_with("n@example.test"))
    );
}

#[test]
fn a_local_create_uses_if_none_match_and_a_local_delete_is_a_conditional_delete() {
    let mut r = Rig::synced(Direction::Both);
    r.local.person_put(
        "c@example.test",
        &ev("c@example.test", "Dentist", 4, "20261224T090000Z", ""),
    );
    r.dav.clear_lines();
    let rep = r.run();
    assert_eq!(rep.created, 1);
    assert!(
        r.dav
            .lines()
            .iter()
            .any(|l| l == &format!("PUT {COLL}c@example.test.ics if-none-match=* grant=lnk-1")),
        "{:?}",
        r.dav.lines()
    );
    r.run(); // echo
    r.local.person_delete("c@example.test");
    r.dav.clear_lines();
    let rep = r.run();
    assert_eq!(rep.deleted, 1, "{rep:?}");
    assert!(r.dav.names().is_empty());
    assert!(
        r.dav
            .lines()
            .iter()
            .any(|l| l.starts_with(&format!("DELETE {COLL}c@example.test.ics if-match=")))
    );
    // a remote delete removes the local object when the person has not touched it
    r.dav.remote_put(
        "d.ics",
        &ev("d@example.test", "Gone soon", 4, "20261201T080000Z", ""),
    );
    r.run();
    assert!(r.local.text("d@example.test").is_some());
    r.dav.remote_delete("d.ics");
    let rep = r.run();
    assert_eq!(rep.pulled_deleted, 1);
    assert!(r.local.text("d@example.test").is_none());
}

#[test]
fn a_conflict_keeps_the_latest_writer_and_a_visible_copy_of_the_other() {
    // remote is later
    let mut r = Rig::synced(Direction::Both);
    r.dav.remote_put(
        "a.ics",
        &ev("a@example.test", "Base", 2, "20261201T080000Z", ""),
    );
    r.run();
    r.at = t(11);
    r.local.put_as(
        "a@example.test",
        &ev("a@example.test", "Local edit", 2, "20261224T100500Z", ""),
        Origin::Person,
        t(10),
    );
    r.dav.remote_put(
        "a.ics",
        &ev("a@example.test", "Remote edit", 2, "20261224T104500Z", ""),
    );
    let rep = r.run();
    assert_eq!(rep.conflicts, 1, "{rep:?}");
    assert!(
        r.local
            .text("a@example.test")
            .unwrap()
            .contains("Remote edit")
    );
    let copies: Vec<String> = r
        .local
        .uids()
        .into_iter()
        .filter(|u| u.contains("-conflict-"))
        .collect();
    assert_eq!(copies.len(), 1);
    let copy = r.local.text(&copies[0]).unwrap();
    assert!(
        copy.contains("Conflict copy: Local edit")
            && copy.contains("X-ERI-NO-SYNC:TRUE")
            && copy.contains("X-ERI-CONFLICT-OF:a@example.test")
    );
    assert!(r.dav.get("a.ics").unwrap().contains("Remote edit"));
    // the copy is never pushed
    let before = r.dav.writes();
    r.run();
    r.run();
    assert_eq!(r.dav.writes(), before);
    assert!(!r.dav.names().iter().any(|n| n.contains("conflict")));

    // local is later
    let mut r = Rig::synced(Direction::Both);
    r.dav.remote_put(
        "b.ics",
        &ev("b@example.test", "Base", 2, "20261201T080000Z", ""),
    );
    r.run();
    r.local.put_as(
        "b@example.test",
        &ev("b@example.test", "Local wins", 2, "20261224T120000Z", ""),
        Origin::Person,
        t(12),
    );
    r.dav.remote_put(
        "b.ics",
        &ev("b@example.test", "Remote loses", 2, "20261224T110000Z", ""),
    );
    let rep = r.run();
    assert_eq!((rep.conflicts, rep.updated), (1, 1), "{rep:?}");
    assert!(r.dav.get("b.ics").unwrap().contains("Local wins"));
    let copies: Vec<String> = r
        .local
        .uids()
        .into_iter()
        .filter(|u| u.contains("-conflict-"))
        .collect();
    assert!(
        r.local
            .text(&copies[0])
            .unwrap()
            .contains("Conflict copy: Remote loses")
    );
}

#[test]
fn a_conflict_copy_never_carries_attendees() {
    let mut r = Rig::synced(Direction::Both);
    r.dav.remote_put(
        "a.ics",
        &ev("a@example.test", "Base", 2, "20261201T080000Z", ""),
    );
    r.run();
    r.local.put_as(
        "a@example.test",
        &ev("a@example.test", "Local", 2, "20261224T100000Z", INVITE),
        Origin::Person,
        t(10),
    );
    r.dav.remote_put(
        "a.ics",
        &ev("a@example.test", "Remote", 2, "20261224T110000Z", ""),
    );
    r.at = t(12);
    r.run();
    let copy = r
        .local
        .uids()
        .into_iter()
        .find(|u| u.contains("-conflict-"))
        .unwrap();
    let text = r.local.text(&copy).unwrap();
    assert!(
        !text.contains("ATTENDEE") && !text.contains("ORGANIZER"),
        "{text}"
    );
    assert_eq!(r.dav.0.borrow().would_notify, 0);
}

#[test]
fn recurrence_exceptions_merge_by_component() {
    let mut r = Rig::synced(Direction::Both);
    let start = (now() + Duration::days(3)).format("%Y%m%d").to_string();
    let second = (now() + Duration::days(10)).format("%Y%m%d").to_string();
    let moved = format!("{second}T150000Z");
    let rid = format!("{second}T090000Z");
    r.dav.remote_put(
        "s.ics",
        &series("s@example.test", "Weekly", "20261201T080000Z", &[]),
    );
    r.run();
    // the person moves one occurrence; the remote renames the whole series
    r.local.put_as(
        "s@example.test",
        &series(
            "s@example.test",
            "Weekly",
            "20261201T080000Z",
            &[(&rid, "Weekly (late)", &moved)],
        ),
        Origin::Person,
        t(10),
    );
    r.dav.remote_put(
        "s.ics",
        &series("s@example.test", "Weekly review", "20261224T100000Z", &[]),
    );
    r.at = t(11);
    let rep = r.run();
    assert_eq!((rep.merged, rep.conflicts), (1, 0), "{rep:?}");
    for text in [
        r.dav.get("s.ics").unwrap(),
        r.local.text("s@example.test").unwrap(),
    ] {
        assert!(text.contains("SUMMARY:Weekly review"), "{text}");
        assert!(
            text.contains(&format!("RECURRENCE-ID:{rid}")) && text.contains(&moved),
            "{text}"
        );
    }
    assert!(start.len() == 8);
}

#[test]
fn the_same_exception_edited_on_both_sides_is_a_conflict_not_a_merge() {
    let mut r = Rig::synced(Direction::Both);
    let second = (now() + Duration::days(10)).format("%Y%m%d").to_string();
    let rid = format!("{second}T090000Z");
    let (m1, m2) = (format!("{second}T150000Z"), format!("{second}T170000Z"));
    r.dav.remote_put(
        "s.ics",
        &series(
            "s@example.test",
            "Weekly",
            "20261201T080000Z",
            &[(&rid, "Occurrence", &format!("{second}T100000Z"))],
        ),
    );
    r.run();
    r.local.put_as(
        "s@example.test",
        &series(
            "s@example.test",
            "Weekly",
            "20261201T080000Z",
            &[(&rid, "Occurrence", &m1)],
        ),
        Origin::Person,
        t(10),
    );
    r.dav.remote_put(
        "s.ics",
        &series(
            "s@example.test",
            "Weekly",
            "20261224T110000Z",
            &[(&rid, "Occurrence", &m2)],
        ),
    );
    r.at = t(12);
    let rep = r.run();
    assert_eq!((rep.merged, rep.conflicts), (0, 1), "{rep:?}");
    assert!(r.local.uids().iter().any(|u| u.contains("-conflict-")));
}

#[test]
fn deletion_against_an_edit_never_loses_the_edit() {
    let mut r = Rig::synced(Direction::Both);
    r.dav.remote_put(
        "a.ics",
        &ev("a@example.test", "Base", 2, "20261201T080000Z", ""),
    );
    r.dav.remote_put(
        "b.ics",
        &ev("b@example.test", "Base B", 2, "20261201T080000Z", ""),
    );
    r.run();
    // local delete vs remote edit: the edit comes back locally
    r.local.person_delete("a@example.test");
    r.dav.remote_put(
        "a.ics",
        &ev(
            "a@example.test",
            "Edited remotely",
            2,
            "20261224T100000Z",
            "",
        ),
    );
    // remote delete vs local edit: the object is created again remotely
    r.dav.remote_delete("b.ics");
    r.local.person_put(
        "b@example.test",
        &ev(
            "b@example.test",
            "Edited locally",
            2,
            "20261224T100000Z",
            "",
        ),
    );
    let rep = r.run();
    assert_eq!(rep.delete_vs_edit, 2, "{rep:?}");
    assert!(
        r.local
            .text("a@example.test")
            .unwrap()
            .contains("Edited remotely")
    );
    assert!(
        r.dav
            .get("b@example.test.ics")
            .unwrap()
            .contains("Edited locally")
    );
}

#[test]
fn nothing_is_written_when_any_guard_is_up() {
    for case in [
        "direction_read",
        "flag_off",
        "first_sync",
        "dry_run",
        "kill",
        "disabled",
    ] {
        let dir = if case == "direction_read" {
            Direction::Read
        } else {
            Direction::Both
        };
        let mut r = if case == "first_sync" {
            Rig::new(dir)
        } else {
            Rig::synced(dir)
        };
        r.dav.remote_put(
            "a.ics",
            &ev("a@example.test", "Remote", 2, "20261201T080000Z", ""),
        );
        r.local.person_put(
            "n@example.test",
            &ev("n@example.test", "New local", 3, "20261224T090000Z", ""),
        );
        r.local.person_put(
            "a@example.test",
            &ev(
                "a@example.test",
                "Local edit of a",
                2,
                "20261224T090000Z",
                "",
            ),
        );
        let mut mode = RunMode::Apply;
        match case {
            "flag_off" => r.flags.write_enabled = false,
            "dry_run" => mode = RunMode::DryRun,
            "kill" => r.flags.kill_switch = true,
            "disabled" => r.link.enabled = false,
            _ => {}
        }
        r.dav.clear_lines();
        let rep = r.run_mode(mode);
        assert_eq!(r.dav.writes(), 0, "{case}: {:?}", r.dav.lines());
        if case == "kill" {
            assert_eq!(rep.skipped, Some("kill_switch"));
            assert!(r.dav.lines().is_empty(), "the kill switch stops reads too");
        }
        if case == "disabled" {
            assert_eq!(rep.skipped, Some("link_disabled"));
        }
    }
}

#[test]
fn a_dry_run_says_what_it_would_do_and_changes_nothing() {
    let mut r = Rig::synced(Direction::Both);
    r.dav.remote_put(
        "a.ics",
        &ev("a@example.test", "Base", 2, "20261201T080000Z", ""),
    );
    r.run();
    r.local.person_put(
        "n@example.test",
        &ev("n@example.test", "New", 3, "20261224T090000Z", ""),
    );
    r.local.person_put(
        "a@example.test",
        &ev("a@example.test", "Edited", 2, "20261224T090000Z", ""),
    );
    r.dav.remote_put(
        "z.ics",
        &ev("z@example.test", "Remote new", 5, "20261201T080000Z", ""),
    );
    let before_state = r.state.clone();
    let before_local = r.local.uids();
    let rep = r.run_mode(RunMode::DryRun);
    assert!(rep.dry_run);
    assert_eq!(
        (rep.created, rep.updated, rep.pulled_new),
        (1, 1, 1),
        "{rep:?}"
    );
    assert_eq!(r.state, before_state);
    assert_eq!(r.local.uids(), before_local);
    assert_eq!(r.dav.writes(), 0);
    // the real run then does exactly that
    let rep = r.run();
    assert_eq!(
        (rep.created, rep.updated, rep.pulled_new),
        (1, 1, 1),
        "{rep:?}"
    );
}

#[test]
fn a_read_link_applies_remote_changes_and_a_write_link_ignores_them() {
    let mut r = Rig::synced(Direction::Read);
    r.dav.remote_put(
        "a.ics",
        &ev("a@example.test", "Remote", 2, "20261201T080000Z", ""),
    );
    r.local.person_put(
        "l@example.test",
        &ev("l@example.test", "Local", 2, "20261224T090000Z", ""),
    );
    let rep = r.run();
    assert_eq!(rep.pulled_new, 1);
    assert_eq!(r.dav.writes(), 0);

    let mut w = Rig::synced(Direction::Write);
    w.dav.remote_put(
        "a.ics",
        &ev("a@example.test", "Remote", 2, "20261201T080000Z", ""),
    );
    w.local.person_put(
        "l@example.test",
        &ev("l@example.test", "Local", 2, "20261224T090000Z", ""),
    );
    let rep = w.run();
    assert_eq!((rep.pulled_new, rep.created), (0, 1), "{rep:?}");
    assert!(w.local.text("a@example.test").is_none());
}

#[test]
fn objects_that_carry_attendees_follow_the_invitation_rules() {
    let invited = ev("i@example.test", "Planning", 3, "20261224T090000Z", INVITE);
    // plain CalDAV cannot suppress notifications: held until the person confirms that change
    let mut r = Rig::synced(Direction::Both);
    r.local.person_put("i@example.test", &invited);
    let rep = r.run();
    assert_eq!((rep.created, rep.held_invited), (0, 1), "{rep:?}");
    assert_eq!(r.dav.writes(), 0);
    assert_eq!(r.dav.0.borrow().would_notify, 0);
    // still held on the next run (nothing is lost, nothing is sent)
    let rep = r.run();
    assert_eq!((rep.created, rep.held_invited), (0, 1), "{rep:?}");
    // the person confirms that very change
    r.confirmed.insert((
        "i@example.test".into(),
        eri_pim_sync::merge::hash(invited.as_bytes()),
    ));
    let rep = r.run();
    assert_eq!(rep.created, 1, "{rep:?}");

    // an agent's proposal, an import, or a rebuild never writes an object with attendees (and imports never write at all)
    for origin in [Origin::Agent, Origin::Import, Origin::Rebuild] {
        let mut r = Rig::synced(Direction::Both);
        r.local.put_as("i@example.test", &invited, origin, t(10));
        r.confirmed.insert((
            "i@example.test".into(),
            eri_pim_sync::merge::hash(invited.as_bytes()),
        ));
        r.run();
        assert_eq!(r.dav.writes(), 0, "{origin:?}");
        assert_eq!(r.dav.0.borrow().would_notify, 0);
    }
    // an import without attendees does not leave either: data movement never writes
    let mut r = Rig::synced(Direction::Both);
    r.local.put_as(
        "p@example.test",
        &ev("p@example.test", "Imported", 3, "20261201T080000Z", ""),
        Origin::Import,
        t(10),
    );
    r.run();
    assert_eq!(r.dav.writes(), 0);

    // opt-ins are per calendar
    let mut r = Rig::synced(Direction::Both);
    r.link.invited = InvitedPolicy::PassThrough;
    r.local.person_put("i@example.test", &invited);
    assert_eq!(r.run().created, 1);
    let mut r = Rig::synced(Direction::Both);
    r.link.notify = NotifyPolicy::RemoteSchedules;
    r.local.person_put("i@example.test", &invited);
    assert_eq!(r.run().created, 1);
}

#[test]
fn deleting_an_invited_event_is_held_like_writing_one() {
    let mut r = Rig::synced(Direction::Both);
    r.dav.remote_put(
        "i.ics",
        &ev("i@example.test", "Planning", 3, "20261201T080000Z", INVITE),
    );
    r.run();
    r.local.person_delete("i@example.test");
    let rep = r.run();
    assert_eq!((rep.deleted, rep.held_invited), (0, 1), "{rep:?}");
    assert_eq!(r.dav.0.borrow().deletes, 0);
    r.confirmed
        .insert(("i@example.test".into(), "delete".into()));
    assert_eq!(r.run().deleted, 1);
}

#[test]
fn a_rate_limit_and_a_server_error_back_off_and_recover() {
    let mut r = Rig::synced(Direction::Both);
    r.dav.0.borrow_mut().fail.push_back((429, Some(120)));
    let rep = r.run();
    assert_eq!(rep.error.as_deref(), Some("rate_limited"));
    assert_eq!(r.state.not_before, Some(now() + Duration::seconds(120)));
    r.dav.clear_lines();
    r.at = now() + Duration::seconds(60);
    assert_eq!(r.run().skipped, Some("backoff"));
    assert!(r.dav.lines().is_empty(), "no request while backing off");
    r.at = now() + Duration::seconds(121);
    let rep = r.run();
    assert!(rep.error.is_none() && rep.skipped.is_none(), "{rep:?}");
    assert_eq!(r.state.failures, 0);
    // repeated server errors double the wait, up to an hour
    for (i, want) in [30i64, 60, 120].into_iter().enumerate() {
        r.dav.0.borrow_mut().fail.push_back((503, None));
        r.at += Duration::hours(1);
        let rep = r.run();
        assert_eq!(rep.error.as_deref(), Some("rate_limited"), "{i}");
        assert_eq!(
            r.state.not_before.unwrap() - r.at,
            Duration::seconds(want),
            "step {i}"
        );
        r.at = r.state.not_before.unwrap();
    }
    r.dav.0.borrow_mut().fail.push_back((500, None));
    let rep = r.run();
    assert_eq!(rep.error.as_deref(), Some("server_error"));
    assert!(r.state.failures >= 1);
    // credentials refused: a long pause, no retry loop
    r.at = r.state.not_before.unwrap();
    r.dav.0.borrow_mut().fail.push_back((401, None));
    let rep = r.run();
    assert_eq!(rep.error.as_deref(), Some("auth"));
    assert_eq!(r.state.not_before, Some(r.at + Duration::hours(6)));
}

#[test]
fn a_write_that_loses_a_race_is_resolved_on_the_next_run() {
    let mut r = Rig::synced(Direction::Both);
    r.dav.remote_put(
        "a.ics",
        &ev("a@example.test", "Base", 2, "20261201T080000Z", ""),
    );
    r.run();
    r.local.person_put(
        "a@example.test",
        &ev("a@example.test", "Local edit", 2, "20261224T120000Z", ""),
    );
    r.dav.0.borrow_mut().race_next_put = true;
    let rep = r.run();
    // the write did not happen: the audit must not count it
    assert_eq!((rep.precondition_failed, rep.updated), (1, 0), "{rep:?}");
    // nothing lost: the next run finds the remote moved (same content, new version) and sends the person's bytes untouched
    let rep = r.run();
    assert_eq!((rep.merged, rep.conflicts), (1, 0), "{rep:?}");
    assert_eq!(r.dav.puts(), 1, "only the retry succeeded: {rep:?}");
    assert_eq!(
        r.dav.get("a.ics").unwrap(),
        r.local.text("a@example.test").unwrap(),
        "exact bytes, no re-serialisation"
    );
}

#[test]
fn an_empty_listing_from_a_broken_remote_cannot_wipe_the_calendar() {
    let mut r = Rig::synced(Direction::Both);
    for i in 0..12 {
        r.dav.remote_put(
            &format!("e{i}.ics"),
            &ev(
                &format!("e{i}@example.test"),
                "Event",
                2 + i,
                "20261201T080000Z",
                "",
            ),
        );
    }
    r.run();
    assert_eq!(r.local.uids().len(), 12);
    for i in 0..12 {
        r.dav.remote_delete(&format!("e{i}.ics"));
    }
    let rep = r.run();
    assert_eq!((rep.pulled_deleted, rep.held_brake), (0, 12), "{rep:?}");
    assert_eq!(r.local.uids().len(), 12);
    // the held deletions are not forgotten: the next run reads them again and holds them again
    let rep = r.run();
    assert_eq!((rep.pulled_deleted, rep.held_brake), (0, 12), "{rep:?}");
    assert_eq!(r.local.uids().len(), 12);
    // and a person who reviewed them can let them through, one by one
    for i in 0..12 {
        r.confirmed
            .insert((format!("e{i}@example.test"), "delete".into()));
    }
    let rep = r.run();
    assert_eq!((rep.pulled_deleted, rep.held_brake), (12, 0), "{rep:?}");
    assert!(r.local.uids().is_empty());
    // the same on the other side: a person deleting everything is held too
    let mut r = Rig::synced(Direction::Both);
    for i in 0..5 {
        r.dav.remote_put(
            &format!("e{i}.ics"),
            &ev(
                &format!("e{i}@example.test"),
                "Event",
                2 + i,
                "20261201T080000Z",
                "",
            ),
        );
    }
    r.run();
    for i in 0..5 {
        r.local.person_delete(&format!("e{i}@example.test"));
    }
    let rep = r.run();
    assert_eq!((rep.deleted, rep.held_brake), (0, 5), "{rep:?}");
    assert_eq!(r.dav.names().len(), 5);
}

#[test]
fn events_wholly_before_the_window_are_not_synced_and_their_absence_is_not_a_deletion() {
    let mut r = Rig::synced(Direction::Both);
    r.dav.remote_put(
        "old.ics",
        &ev(
            "old@example.test",
            "Last month",
            -40,
            "20261001T080000Z",
            "",
        ),
    );
    r.dav.remote_put(
        "ok.ics",
        &ev("ok@example.test", "Recent", -10, "20261201T080000Z", ""),
    );
    let rep = r.run();
    assert_eq!((rep.outside_window, rep.pulled_new), (1, 1), "{rep:?}");
    assert!(
        r.local.text("old@example.test").is_none() && r.local.text("ok@example.test").is_some()
    );
    r.dav.remote_delete("old.ics");
    let rep = r.run();
    assert_eq!(rep.pulled_deleted, 0);
    assert!(!r.state.objects.contains_key("old@example.test"));
}

#[test]
fn an_expired_sync_token_falls_back_to_a_full_read() {
    let mut r = Rig::synced(Direction::Both);
    r.dav.remote_put(
        "a.ics",
        &ev("a@example.test", "A", 2, "20261201T080000Z", ""),
    );
    r.run();
    r.state.cursor = Some(RemoteCursor("sync:tok-9999".into()));
    r.dav.remote_put(
        "b.ics",
        &ev("b@example.test", "B", 3, "20261201T080000Z", ""),
    );
    let rep = r.run();
    assert!(rep.error.is_none(), "{rep:?}");
    assert!(r.local.text("b@example.test").is_some());
}

#[test]
fn a_server_without_sync_collection_uses_the_ctag_shortcut() {
    let mut r = Rig::new(Direction::Both);
    r.dav.0.borrow_mut().sync_supported = false;
    r.dav.remote_put(
        "a.ics",
        &ev("a@example.test", "A", 2, "20261201T080000Z", ""),
    );
    r.run();
    assert!(r.state.cursor.as_ref().unwrap().0.starts_with("ctag:"));
    r.dav.clear_lines();
    let rep = r.run();
    assert_eq!(rep.read, 0);
    assert_eq!(
        r.dav.lines().len(),
        1,
        "an unchanged calendar costs one request: {:?}",
        r.dav.lines()
    );
    r.dav.remote_put(
        "b.ics",
        &ev("b@example.test", "B", 3, "20261201T080000Z", ""),
    );
    r.run();
    assert!(r.local.text("b@example.test").is_some());
    r.dav.remote_delete("a.ics");
    r.run();
    assert!(r.local.text("a@example.test").is_none());
}

#[test]
fn a_report_carries_counts_and_opaque_ids_never_content() {
    let mut r = Rig::synced(Direction::Both);
    r.dav.remote_put(
        "a.ics",
        &ev(
            "secret-uid@example.test",
            "Private meeting about X",
            2,
            "20261201T080000Z",
            INVITE,
        ),
    );
    r.local.person_put(
        "n@example.test",
        &ev(
            "n@example.test",
            "Another private title",
            3,
            "20261224T090000Z",
            INVITE,
        ),
    );
    let rep = r.run();
    let text = format!("{rep:?}");
    for needle in [
        "secret-uid",
        "Private meeting",
        "private title",
        "guest@example.test",
        "me@example.test",
        "example.test",
    ] {
        assert!(!text.contains(needle), "{needle} in {text}");
    }
    assert!(!rep.items.is_empty());
}

#[test]
fn every_write_request_carries_the_grant_of_its_link_and_reads_carry_none() {
    let mut r = Rig::synced(Direction::Both);
    r.local.person_put(
        "c@example.test",
        &ev("c@example.test", "X", 4, "20261224T090000Z", ""),
    );
    r.run();
    for l in r.dav.lines() {
        let write = l.starts_with("PUT ") || l.starts_with("DELETE ");
        assert_eq!(l.contains("grant=lnk-1"), write, "{l}");
    }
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

#[test]
fn golden_a_full_two_way_session() {
    let mut r = Rig::new(Direction::Both);
    r.dav.remote_put(
        "a.ics",
        &ev("a@example.test", "Standup", 2, "20261201T080000Z", ""),
    );
    r.dav.remote_put(
        "b.ics",
        &ev("b@example.test", "Review", 3, "20261201T080000Z", ""),
    );
    let mut log = String::new();
    let mut step = |r: &mut Rig, title: &str| {
        r.dav.clear_lines();
        let rep = r.run();
        assert!(rep.error.is_none(), "{rep:?}");
        log.push_str(&format!("## {title}\n"));
        for l in r.dav.lines() {
            log.push_str(&format!("{l}\n"));
        }
    };
    step(&mut r, "first sync: reads only");
    r.local.person_put(
        "a@example.test",
        &ev(
            "a@example.test",
            "Standup (moved)",
            2,
            "20261224T090000Z",
            "",
        ),
    );
    r.local.person_put(
        "c@example.test",
        &ev("c@example.test", "Dentist", 4, "20261224T090500Z", ""),
    );
    step(&mut r, "a local edit and a local create");
    step(&mut r, "quiet: our own writes come back as no change");
    r.local.person_delete("b@example.test");
    step(&mut r, "a local delete");
    r.dav.remote_delete("c@example.test.ics");
    step(&mut r, "a remote delete");
    golden("two_way_session.txt", &log);
}

#[test]
fn golden_a_conflict_and_a_held_invitation() {
    let mut r = Rig::synced(Direction::Both);
    r.dav.remote_put(
        "a.ics",
        &ev("a@example.test", "Base", 2, "20261201T080000Z", ""),
    );
    r.run();
    r.local.put_as(
        "a@example.test",
        &ev("a@example.test", "Local edit", 2, "20261224T100500Z", ""),
        Origin::Person,
        t(10),
    );
    r.dav.remote_put(
        "a.ics",
        &ev("a@example.test", "Remote edit", 2, "20261224T104500Z", ""),
    );
    r.local.person_put(
        "i@example.test",
        &ev("i@example.test", "Planning", 3, "20261224T101000Z", INVITE),
    );
    r.at = t(11);
    r.dav.clear_lines();
    let rep = r.run();
    assert_eq!((rep.conflicts, rep.held_invited), (1, 1), "{rep:?}");
    let mut log = String::from("## a conflict (remote is later) and an invited event held\n");
    for l in r.dav.lines() {
        log.push_str(&format!("{l}\n"));
    }
    golden("conflict_and_held.txt", &log);
}

#[test]
fn an_old_local_event_is_not_written_even_when_edited() {
    let mut r = Rig::synced(Direction::Both);
    r.local.person_put(
        "old@example.test",
        &ev(
            "old@example.test",
            "Two months ago",
            -60,
            "20261001T080000Z",
            "",
        ),
    );
    let rep = r.run();
    assert_eq!((rep.created, rep.outside_window), (0, 1), "{rep:?}");
    assert_eq!(r.dav.writes(), 0);
}

#[test]
fn a_failed_write_is_not_counted_as_done() {
    let mut r = Rig::synced(Direction::Both);
    r.local.person_put(
        "c@example.test",
        &ev("c@example.test", "Dentist", 4, "20261224T090000Z", ""),
    );
    r.dav.0.borrow_mut().fail.push_back((500, None));
    // the first request of the run (the read) fails: nothing is written or counted
    let rep = r.run();
    assert_eq!(
        (rep.created, rep.error.as_deref()),
        (0, Some("server_error"))
    );
    r.at = r.state.not_before.unwrap();
    let rep = r.run();
    assert_eq!(rep.created, 1, "{rep:?}");
}

#[test]
fn a_request_never_prints_its_credentials() {
    use eri_pim_sync::transport::{ReadVerb, SyncRequest};
    let creds = Credentials::Bearer("tok-SECRET-123".into());
    let req = SyncRequest::read(
        ReadVerb::Get,
        format!("{BASE}/cal/a.ics?access_token=SECRET-IN-URL"),
        vec![("Authorization".into(), creds.header())],
        b"BEGIN:VCALENDAR SECRET-BODY".to_vec(),
    );
    let shown = format!("{req:?} {creds:?}");
    for needle in ["SECRET", "tok-"] {
        assert!(!shown.contains(needle), "{shown}");
    }
    assert!(
        shown.contains("Authorization"),
        "header names stay visible: {shown}"
    );
}

// ---------------------------------------------------------------------------------------------------- deletion grace period

fn grace_rig(secs: u32) -> Rig {
    let mut r = Rig::synced(Direction::Both);
    r.link.delete_grace_secs = secs;
    r
}

#[test]
fn a_local_delete_waits_as_a_tombstone_for_its_grace_period() {
    let mut r = grace_rig(3600);
    r.dav.remote_put(
        "c.ics",
        &ev("c@example.test", "Dentist", 4, "20261201T080000Z", ""),
    );
    r.run();
    r.local.person_delete("c@example.test"); // journaled at now()
    for minutes in [1, 30, 59] {
        r.at = now() + Duration::minutes(minutes);
        r.dav.clear_lines();
        let rep = r.run();
        assert_eq!((rep.deleted, rep.held_grace), (0, 1), "{rep:?}");
        assert_eq!(r.dav.writes(), 0);
        assert_eq!(r.dav.names(), vec!["c.ics"], "still on the remote");
    }
    r.at = now() + Duration::minutes(61);
    let rep = r.run();
    assert_eq!((rep.deleted, rep.held_grace), (1, 0), "{rep:?}");
    assert!(r.dav.names().is_empty());
    // and the position moved on: nothing is pending any more
    let rep = r.run();
    assert_eq!((rep.deleted, rep.held_grace), (0, 0));
}

#[test]
fn a_delete_that_is_undone_inside_the_grace_period_costs_nothing() {
    let mut r = grace_rig(3600);
    let bytes = ev("c@example.test", "Dentist", 4, "20261201T080000Z", "");
    r.dav.remote_put("c.ics", &bytes);
    r.run();
    r.local.person_delete("c@example.test");
    r.at = now() + Duration::minutes(10);
    let rep = r.run();
    assert_eq!(rep.held_grace, 1);
    // the person puts the very same event back
    r.local
        .put_as("c@example.test", &bytes, Origin::Person, r.at);
    r.at = now() + Duration::hours(3);
    r.dav.clear_lines();
    let rep = r.run();
    assert_eq!((rep.deleted, rep.held_grace), (0, 0), "{rep:?}");
    assert_eq!(r.dav.writes(), 0, "{:?}", r.dav.lines());
    assert_eq!(r.dav.names(), vec!["c.ics"]);
}

#[test]
fn a_remote_delete_has_to_be_seen_missing_for_the_whole_period() {
    let mut r = grace_rig(3600);
    let bytes = ev("d@example.test", "Gone soon", 4, "20261201T080000Z", "");
    r.dav.remote_put("d.ics", &bytes);
    r.run();
    r.dav.remote_delete("d.ics");
    r.at = now() + Duration::minutes(1);
    let rep = r.run();
    assert_eq!((rep.pulled_deleted, rep.held_grace), (0, 1), "{rep:?}");
    assert!(r.local.text("d@example.test").is_some());
    assert!(r.state.gone_since.contains_key("d@example.test"));
    // the wait survives a run in which nothing is reported
    r.at = now() + Duration::minutes(30);
    let rep = r.run();
    assert_eq!((rep.pulled_deleted, rep.held_grace), (0, 1), "{rep:?}");
    // it comes back: the wait is cancelled and nothing is lost
    r.dav.remote_put("d.ics", &bytes);
    r.at = now() + Duration::minutes(40);
    let rep = r.run();
    assert_eq!(rep.pulled_deleted, 0);
    assert!(r.local.text("d@example.test").is_some());
    assert!(r.state.gone_since.is_empty(), "{:?}", r.state.gone_since);
    // gone again, and this time for longer than the period
    r.dav.remote_delete("d.ics");
    r.at = now() + Duration::minutes(50);
    r.run();
    r.at = now() + Duration::minutes(50 + 61);
    let rep = r.run();
    assert_eq!((rep.pulled_deleted, rep.held_grace), (1, 0), "{rep:?}");
    assert!(r.local.text("d@example.test").is_none());
    assert!(r.state.gone_since.is_empty());
}

#[test]
fn an_edit_during_the_wait_cancels_a_remote_deletion() {
    let mut r = grace_rig(3600);
    let bytes = ev("d@example.test", "Gone soon", 4, "20261201T080000Z", "");
    r.dav.remote_put("d.ics", &bytes);
    r.run();
    r.dav.remote_delete("d.ics");
    r.at = now() + Duration::minutes(1);
    r.run();
    assert!(r.state.gone_since.contains_key("d@example.test"));
    r.local.put_as(
        "d@example.test",
        &ev("d@example.test", "Edited here", 4, "20261224T110000Z", ""),
        Origin::Person,
        r.at,
    );
    r.at = now() + Duration::minutes(5);
    let rep = r.run();
    assert_eq!(rep.delete_vs_edit, 1, "{rep:?}");
    assert!(r.state.gone_since.is_empty());
    assert!(
        r.dav
            .get("d@example.test.ics")
            .is_some_and(|t| t.contains("Edited here"))
    );
}

#[test]
fn without_a_grace_period_nothing_changes() {
    // the engine's own default is "at once": the earlier tests rely on it
    let mut r = grace_rig(0);
    r.dav.remote_put(
        "c.ics",
        &ev("c@example.test", "x", 4, "20261201T080000Z", ""),
    );
    r.run();
    r.local.person_delete("c@example.test");
    let rep = r.run();
    assert_eq!((rep.deleted, rep.held_grace), (1, 0), "{rep:?}");
}

#[test]
fn a_held_deletion_still_counts_for_the_mass_deletion_brake_when_it_is_due() {
    let mut r = grace_rig(600);
    for i in 0..12 {
        r.dav.remote_put(
            &format!("e{i}.ics"),
            &ev(
                &format!("e{i}@example.test"),
                "x",
                4 + i,
                "20261201T080000Z",
                "",
            ),
        );
    }
    r.run();
    for i in 0..12 {
        r.local.person_delete(&format!("e{i}@example.test"));
    }
    r.at = now() + Duration::minutes(5);
    let rep = r.run();
    assert_eq!(
        (rep.held_grace, rep.held_brake, rep.deleted),
        (12, 0, 0),
        "{rep:?}"
    );
    r.at = now() + Duration::minutes(11);
    let rep = r.run();
    assert_eq!(
        (rep.held_brake, rep.deleted),
        (12, 0),
        "the brake holds them once they are due: {rep:?}"
    );
    assert_eq!(r.dav.names().len(), 12);
}

#[test]
fn a_work_calendar_is_read_only_whatever_the_link_says() {
    let mut r = Rig::new(Direction::Both);
    r.link.read_only_lock = true;
    r.dav.remote_put(
        "w.ics",
        &ev("w@example.test", "Meeting", 2, "20261201T080000Z", ""),
    );
    let rep = r.run();
    assert_eq!(rep.pulled_new, 1);
    assert!(r.state.first_sync_done);
    // later: a local edit, a local create and a local delete, with the global flag on and the link set to two-way
    r.local.person_put(
        "w@example.test",
        &ev(
            "w@example.test",
            "Meeting (mine)",
            2,
            "20261224T090000Z",
            "",
        ),
    );
    r.local.person_put(
        "n@example.test",
        &ev("n@example.test", "Mine", 3, "20261224T090000Z", ""),
    );
    r.dav.remote_put(
        "x.ics",
        &ev("x@example.test", "Added there", 5, "20261224T090000Z", ""),
    );
    r.dav.clear_lines();
    let rep = r.run();
    assert_eq!(r.dav.writes(), 0, "{:?}", r.dav.lines());
    assert_eq!((rep.created, rep.updated, rep.deleted), (0, 0, 0));
    assert_eq!(rep.write_denied, Some("read_only_lock"));
    assert!(r.local.text("x@example.test").is_some(), "it still reads");
    assert_eq!(r.dav.names(), vec!["w.ics", "x.ics"]);
}

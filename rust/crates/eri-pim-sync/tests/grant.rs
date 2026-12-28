// SPDX-License-Identifier: MPL-2.0
//! The write grant is issued only when every condition holds, and the reason of a refusal is a stable code.
use eri_pim_sync::*;

fn link(dir: Direction) -> LinkConfig {
    let mut l = LinkConfig::new("lnk-1", "work", "/cal/work/");
    l.enabled = true;
    l.direction = dir;
    l
}

fn on() -> GlobalFlags {
    GlobalFlags {
        write_enabled: true,
        kill_switch: false,
    }
}

fn synced() -> LinkState {
    LinkState {
        first_sync_done: true,
        ..LinkState::default()
    }
}

#[test]
fn defaults_write_nothing() {
    let l = LinkConfig::new("x", "c", "r");
    assert!(!l.enabled);
    assert_eq!(l.direction, Direction::Read);
    assert_eq!(l.notify, NotifyPolicy::Suppress);
    assert_eq!(l.invited, InvitedPolicy::Hold);
    let f = GlobalFlags::default();
    assert!(!f.write_enabled && !f.kill_switch);
    assert_eq!(l.window_back_days, 30);
}

#[test]
fn a_grant_needs_every_condition() {
    let st = synced();
    for d in [Direction::Write, Direction::Both] {
        let g = WriteGrant::issue(&link(d), &on(), &st, RunMode::Apply).expect("granted");
        assert_eq!(g.link_id(), "lnk-1");
    }
    let code = |r: Result<WriteGrant, Denied>| r.unwrap_err().code();
    // direction read
    assert_eq!(
        code(WriteGrant::issue(
            &link(Direction::Read),
            &on(),
            &st,
            RunMode::Apply
        )),
        "direction_read"
    );
    // global flag off
    let off = GlobalFlags::default();
    assert_eq!(
        code(WriteGrant::issue(
            &link(Direction::Both),
            &off,
            &st,
            RunMode::Apply
        )),
        "global_flag_off"
    );
    // kill switch beats the flag
    let kill = GlobalFlags {
        write_enabled: true,
        kill_switch: true,
    };
    assert_eq!(
        code(WriteGrant::issue(
            &link(Direction::Both),
            &kill,
            &st,
            RunMode::Apply
        )),
        "kill_switch"
    );
    // link disabled
    let mut l = link(Direction::Both);
    l.enabled = false;
    assert_eq!(
        code(WriteGrant::issue(&l, &on(), &st, RunMode::Apply)),
        "link_disabled"
    );
    // a hard lock (a work calendar) beats the direction
    let mut l = link(Direction::Both);
    l.read_only_lock = true;
    assert_eq!(
        code(WriteGrant::issue(&l, &on(), &st, RunMode::Apply)),
        "read_only_lock"
    );
    // first sync
    assert_eq!(
        code(WriteGrant::issue(
            &link(Direction::Both),
            &on(),
            &LinkState::default(),
            RunMode::Apply
        )),
        "first_sync"
    );
    // dry run
    assert_eq!(
        code(WriteGrant::issue(
            &link(Direction::Both),
            &on(),
            &st,
            RunMode::DryRun
        )),
        "dry_run"
    );
}

#[test]
fn only_a_person_origin_is_a_person() {
    assert!(Origin::Person.is_person());
    for o in [
        Origin::Agent,
        Origin::Import,
        Origin::Rebuild,
        Origin::Sync,
        Origin::Conflict,
    ] {
        assert!(!o.is_person(), "{o:?}");
    }
}

#[test]
fn direction_parses_and_roundtrips() {
    for d in [Direction::Read, Direction::Write, Direction::Both] {
        assert_eq!(Direction::parse(d.as_str()), Some(d));
    }
    assert_eq!(Direction::parse("rw"), None);
    assert!(Direction::Both.reads() && Direction::Both.writes());
    assert!(Direction::Read.reads() && !Direction::Read.writes());
    assert!(!Direction::Write.reads() && Direction::Write.writes());
}

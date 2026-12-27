// SPDX-License-Identifier: MPL-2.0
//! The operator's policy of the runner (deletion grace, read-only calendars) and the state it keeps (invented data).

use chrono::{TimeZone, Utc};
use eri_pim_sync::types::{Direction, LinkState};
use eri_pim_sync_run::api::Link;
use eri_pim_sync_run::runner::{Policy, config_with};
use eri_pim_sync_run::state;

fn link(remote_ref: &str, direction: &str) -> Link {
    Link {
        id: "lnk-1".into(),
        kind: "google".into(),
        owner: "alice".into(),
        remote_ref: remote_ref.into(),
        account_ref: "acct".into(),
        base_url: String::new(),
        direction: direction.into(),
        notify: "suppress".into(),
        invited: "hold".into(),
        window_back_days: 30,
        max_writes_per_run: 200,
        interval_secs: 900,
        dry_run: true,
    }
}

#[test]
fn the_default_policy_waits_an_hour_and_locks_nothing() {
    let p = Policy::default();
    assert_eq!((p.delete_grace_secs, p.read_only_refs.len()), (3600, 0));
    let c = config_with(&link("cal-a", "both"), &p);
    assert_eq!(c.delete_grace_secs, 3600);
    assert!(!c.read_only_lock);
    assert_eq!(c.direction, Direction::Both);
}

#[test]
fn a_work_calendar_is_locked_by_the_operator_not_by_the_link() {
    let p = Policy {
        delete_grace_secs: 0,
        read_only_refs: vec!["work-cal".into()],
    };
    for dir in ["read", "write", "both"] {
        assert!(
            config_with(&link("work-cal", dir), &p).read_only_lock,
            "{dir}"
        );
        assert!(
            !config_with(&link("other-cal", dir), &p).read_only_lock,
            "{dir}"
        );
    }
    assert_eq!(
        config_with(&link("work-cal", "both"), &p).delete_grace_secs,
        0
    );
}

#[test]
fn the_pending_remote_deletions_survive_the_state_round_trip() {
    let mut st = LinkState::default();
    let t = Utc.with_ymd_and_hms(2026, 12, 27, 9, 30, 0).unwrap();
    st.gone_since.insert("a@example.test".into(), t);
    let j = state::to_json(&st, None);
    let (back, _) = state::from_json(&j);
    assert_eq!(back.gone_since.get("a@example.test"), Some(&t));
    // a state written before the field existed has none
    let (old, _) = state::from_json(&serde_json::json!({"first_sync_done": true}));
    assert!(old.gone_since.is_empty());
    // and the JSON holds ids and times only
    assert!(!j.to_string().contains("SUMMARY"));
}

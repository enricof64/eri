// SPDX-License-Identifier: MPL-2.0
//! The pure rules, one reason at a time.
mod common;
use common::*;
use eri_wa_outbound::policy::{Mode, Policy, QuietHours};
use eri_wa_outbound::recipient::{RecipientError, resolve};
use eri_wa_outbound::rules::*;

#[test]
fn everything_is_off_by_default() {
    let p = Policy::default();
    assert_eq!(p.effective(), Mode::Off);
    assert_eq!(check_propose(&p, "pers-a", "hi"), Err(Refusal::Off));
    assert_eq!(Policy::from_env(|_| None).effective(), Mode::Off);
    // the setting alone, or the mode alone, is not enough
    assert_eq!(
        Policy {
            mode: Mode::Live,
            ..Policy::default()
        }
        .effective(),
        Mode::Off
    );
    assert_eq!(
        Policy {
            setting_on: true,
            ..Policy::default()
        }
        .effective(),
        Mode::Off
    );
}

#[test]
fn the_kill_switch_always_wins_and_fails_closed() {
    let on = |v: &'static str| {
        Policy::from_env(move |k| (k == "ERI_WA_SEND_KILL").then(|| v.to_string()))
    };
    for v in ["1", "true", "yes", "on", "whatever"] {
        assert!(on(v).kill, "{v}");
    }
    for v in ["", "0", "false", "no", "off"] {
        assert!(!on(v).kill, "{v}");
    }
    let mut p = policy(Mode::Live);
    p.kill = true;
    assert_eq!(p.effective(), Mode::Off);
    assert_eq!(Mode::parse("yes please"), Mode::Off);
    assert_eq!(Mode::parse(" LIVE "), Mode::Live);
    assert_eq!(Mode::parse("dry-run"), Mode::DryRun);
}

#[test]
fn only_a_person_is_a_person() {
    assert_eq!(who("oidc", "", false), Who::Person);
    assert_eq!(who("device", "", false), Who::Person);
    assert_eq!(who("oidc", "agent-x", false), Who::Other);
    assert_eq!(who("oidc", "", true), Who::Other);
    assert_eq!(who("token", "", false), Who::Other);
    assert_eq!(who("", "", false), Who::Other);
}

#[test]
fn propose_needs_the_switches_the_opt_in_and_a_sane_text() {
    let p = policy(Mode::Live);
    assert_eq!(check_propose(&p, "pers-a", "ciao"), Ok(()));
    assert_eq!(
        check_propose(&p, "pers-b", "ciao"),
        Err(Refusal::NotOptedIn)
    );
    assert_eq!(check_propose(&p, "pers-a", "  \n"), Err(Refusal::TextEmpty));
    let long = "x".repeat(p.max_text_chars + 1);
    assert_eq!(
        check_propose(&p, "pers-a", &long),
        Err(Refusal::TextTooLong)
    );
}

#[test]
fn approving_is_for_the_owner_person_only() {
    let p = policy(Mode::Live);
    assert_eq!(
        check_actor(&p, Who::Person, "pers-a", "pers-a"),
        Ok(Mode::Live)
    );
    assert_eq!(
        check_actor(&p, Who::Other, "pers-a", "pers-a"),
        Err(Refusal::NotAPerson)
    );
    assert_eq!(
        check_actor(&p, Who::Person, "pers-b", "pers-a"),
        Err(Refusal::NotOwner)
    );
    let mut q = policy(Mode::Live);
    q.opted_in.clear();
    assert_eq!(
        check_actor(&q, Who::Person, "pers-a", "pers-a"),
        Err(Refusal::NotOptedIn)
    );
    assert_eq!(
        check_actor(&policy(Mode::Off), Who::Person, "pers-a", "pers-a"),
        Err(Refusal::Off)
    );
}

#[test]
fn quiet_hours_wrap_midnight_and_only_hold_proposals() {
    let q = QuietHours {
        start_min: 22 * 60,
        end_min: 7 * 60,
    };
    assert!(q.contains(23 * 60) && q.contains(0) && q.contains(6 * 60 + 59));
    assert!(!q.contains(7 * 60) && !q.contains(NOON) && !q.contains(21 * 60 + 59));
    let day = QuietHours {
        start_min: 13 * 60,
        end_min: 14 * 60,
    };
    assert!(day.contains(13 * 60 + 30) && !day.contains(14 * 60));
    assert!(
        !QuietHours {
            start_min: 5,
            end_min: 5
        }
        .contains(5)
    );
    let mut p = policy(Mode::Live);
    assert!(!held_by_quiet_hours(&p, 3 * 60));
    p.quiet = Some(q);
    assert!(held_by_quiet_hours(&p, 3 * 60));
    assert!(!held_by_quiet_hours(&p, NOON));
}

#[test]
fn rate_limits_and_first_confirm_and_undo_deadline() {
    let p = policy(Mode::Live);
    assert_eq!(check_rate(&p, p.daily_limit - 1, 0), Ok(()));
    assert_eq!(check_rate(&p, p.daily_limit, 0), Err(Refusal::DailyLimit));
    assert_eq!(check_rate(&p, 0, p.burst_limit), Err(Refusal::BurstLimit));
    assert!(needs_first_confirm(false, false));
    assert!(!needs_first_confirm(false, true));
    assert!(!needs_first_confirm(true, false));
    assert_eq!(undo_deadline(&p, NOW, true), Some(NOW + p.undo_window_secs));
    assert_eq!(undo_deadline(&p, NOW, false), None);
}

#[test]
fn ids_are_plain() {
    assert!(valid_id("pers-a") && valid_id("a:b_c.1"));
    assert!(!valid_id("") && !valid_id("a b") && !valid_id("a\nb") && !valid_id(&"x".repeat(65)));
}

#[test]
fn a_recipient_is_a_contact_with_a_number_of_theirs() {
    let b = book();
    let r = resolve(&b, 1, None, "33").unwrap();
    assert_eq!(r.phone, "+33600000001");
    assert_eq!(r.hint(), "…01");
    assert_eq!(
        resolve(&b, 99, None, "33"),
        Err(RecipientError::NotInContacts)
    );
    assert_eq!(resolve(&b, 3, None, "33"), Err(RecipientError::IsGroup));
    assert_eq!(resolve(&b, 4, None, "33"), Err(RecipientError::NoNumber));
    assert_eq!(
        resolve(&b, 2, None, "33"),
        Err(RecipientError::AmbiguousNumber)
    );
    assert_eq!(
        resolve(&b, 2, Some("+33 6 00 00 00 03"), "33")
            .unwrap()
            .phone,
        "+33600000003"
    );
    // a number that is not the contact's is refused, even when it is in ANOTHER contact
    assert_eq!(
        resolve(&b, 1, Some("+33600000002"), "33"),
        Err(RecipientError::NumberNotOfContact)
    );
    assert_eq!(
        resolve(&b, 1, Some("+33699999999"), "33"),
        Err(RecipientError::NumberNotOfContact)
    );
    assert_eq!(
        resolve(&b, 1, Some("abc"), "33"),
        Err(RecipientError::NumberNotOfContact)
    );
}

#[test]
fn refusal_codes_are_unique_and_plain() {
    use std::collections::HashSet;
    let all = [
        Refusal::Off,
        Refusal::NotOptedIn,
        Refusal::NotAPerson,
        Refusal::NotOwner,
        Refusal::BadId,
        Refusal::TextEmpty,
        Refusal::TextTooLong,
        Refusal::UnknownCard,
        Refusal::NotPending,
        Refusal::Expired,
        Refusal::NotYetShown,
        Refusal::InFlight,
        Refusal::SendUnknown,
        Refusal::KeyReused,
        Refusal::DailyLimit,
        Refusal::BurstLimit,
        Refusal::NotSent,
        Refusal::CannotUndo,
        Refusal::UndoWindowOver,
        Refusal::BridgeTransient,
        Refusal::BridgeRefused,
        Refusal::Recipient(RecipientError::NotInContacts),
        Refusal::Recipient(RecipientError::IsGroup),
        Refusal::Recipient(RecipientError::NoNumber),
        Refusal::Recipient(RecipientError::AmbiguousNumber),
        Refusal::Recipient(RecipientError::NumberNotOfContact),
    ];
    let codes: HashSet<_> = all.iter().map(|r| r.code()).collect();
    assert_eq!(codes.len(), all.len());
    assert!(
        codes
            .iter()
            .all(|c| c.chars().all(|ch| ch.is_ascii_lowercase() || ch == '_'))
    );
}

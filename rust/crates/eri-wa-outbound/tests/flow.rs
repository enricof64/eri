// SPDX-License-Identifier: MPL-2.0
//! The approval flow end to end over the fake bridge.
mod common;
use common::*;
use eri_wa_outbound::bridge::BridgeError;
use eri_wa_outbound::card::UndoNote;
use eri_wa_outbound::engine::Outcome;
use eri_wa_outbound::policy::{Mode, QuietHours};
use eri_wa_outbound::recipient::RecipientError;
use eri_wa_outbound::rules::Refusal;

fn proposed(r: &Rig, key: &str, contact: i64) -> String {
    r.engine
        .propose(
            &person("pers-a"),
            &req(key, contact, "invented text"),
            &book(),
            NOW,
            NOON,
        )
        .unwrap()
        .card_id
}

#[test]
fn off_means_no_card_and_no_send() {
    let r = rig(policy(Mode::Off), true);
    assert_eq!(
        r.engine
            .propose(&person("pers-a"), &req("k1", 1, "x"), &book(), NOW, NOON),
        Err(Refusal::Off)
    );
    assert!(r.bridge.sent().is_empty());
}

#[test]
fn an_agent_can_only_propose_and_a_person_must_approve() {
    let r = rig(policy(Mode::Live), true);
    let p = r
        .engine
        .propose(&agent("pers-a"), &req("k1", 1, "hello"), &book(), NOW, NOON)
        .unwrap();
    assert!(!p.duplicate && p.state == "pending");
    // the agent cannot approve its own proposal, nor can another person
    assert_eq!(
        r.engine
            .approve(&agent("pers-a"), &p.card_id, true, &book(), NOW),
        Err(Refusal::NotAPerson)
    );
    assert_eq!(
        r.engine
            .approve(&person("pers-b"), &p.card_id, true, &book(), NOW),
        Err(Refusal::NotOwner)
    );
    assert!(r.bridge.sent().is_empty());
    let v = r.engine.view(&person("pers-a"), &p.card_id, NOW).unwrap();
    assert!(v.proposed_by_other && v.first_contact && v.channel == "whatsapp");
    let out = r
        .engine
        .approve(&person("pers-a"), &p.card_id, true, &book(), NOW)
        .unwrap();
    assert!(matches!(out, Outcome::Sent { .. }));
    assert_eq!(r.bridge.sent().len(), 1);
    assert_eq!(r.bridge.sent()[0].phone, "+33600000001");
}

#[test]
fn nobody_who_did_not_opt_in_gets_a_card() {
    let r = rig(policy(Mode::Live), true);
    assert_eq!(
        r.engine
            .propose(&person("pers-b"), &req("k1", 1, "x"), &book(), NOW, NOON),
        Err(Refusal::NotOptedIn)
    );
}

#[test]
fn the_first_message_to_a_contact_needs_one_more_yes_then_not_again() {
    let r = rig(policy(Mode::Live), true);
    let c1 = proposed(&r, "k1", 1);
    assert_eq!(
        r.engine
            .approve(&person("pers-a"), &c1, false, &book(), NOW),
        Ok(Outcome::NeedsFirstConfirm)
    );
    assert!(r.bridge.sent().is_empty());
    assert!(matches!(
        r.engine.approve(&person("pers-a"), &c1, true, &book(), NOW),
        Ok(Outcome::Sent { .. })
    ));
    // a second card to the same contact: no extra confirmation
    let c2 = proposed(&r, "k2", 1);
    assert!(
        !r.engine
            .view(&person("pers-a"), &c2, NOW)
            .unwrap()
            .first_contact
    );
    assert!(matches!(
        r.engine
            .approve(&person("pers-a"), &c2, false, &book(), NOW + 1000),
        Ok(Outcome::Sent { .. })
    ));
    // another contact: asks again
    let mut q = req("k3", 2, "x");
    q.phone = Some("+33600000002".into());
    let c3 = r
        .engine
        .propose(&person("pers-a"), &q, &book(), NOW, NOON)
        .unwrap()
        .card_id;
    assert_eq!(
        r.engine
            .approve(&person("pers-a"), &c3, false, &book(), NOW + 2000),
        Ok(Outcome::NeedsFirstConfirm)
    );
}

#[test]
fn same_key_same_card_and_approving_twice_sends_once() {
    let r = rig(policy(Mode::Live), true);
    let a = r
        .engine
        .propose(&person("pers-a"), &req("k1", 1, "x"), &book(), NOW, NOON)
        .unwrap();
    let b = r
        .engine
        .propose(
            &person("pers-a"),
            &req("k1", 1, "x"),
            &book(),
            NOW + 5,
            NOON,
        )
        .unwrap();
    assert_eq!(a.card_id, b.card_id);
    assert!(b.duplicate);
    assert!(matches!(
        r.engine
            .approve(&person("pers-a"), &a.card_id, true, &book(), NOW),
        Ok(Outcome::Sent { .. })
    ));
    assert_eq!(
        r.engine
            .approve(&person("pers-a"), &a.card_id, true, &book(), NOW + 1),
        Ok(Outcome::AlreadyDone)
    );
    assert_eq!(r.bridge.sent().len(), 1);
    // the key is per owner: the same key by another opted-in person is another card
    let mut p = policy(Mode::Live);
    p.opted_in.insert("pers-b".into());
    let r2 = rig(p, true);
    let x = r2
        .engine
        .propose(&person("pers-a"), &req("k1", 1, "x"), &book(), NOW, NOON)
        .unwrap();
    let y = r2
        .engine
        .propose(&person("pers-b"), &req("k1", 1, "x"), &book(), NOW, NOON)
        .unwrap();
    assert_ne!(x.card_id, y.card_id);
}

#[test]
fn dry_run_goes_through_the_whole_flow_and_never_calls_the_bridge() {
    let r = rig(policy(Mode::DryRun), true);
    let c = proposed(&r, "k1", 1);
    assert_eq!(
        r.engine.approve(&person("pers-a"), &c, true, &book(), NOW),
        Ok(Outcome::DryRun)
    );
    assert!(r.bridge.sent().is_empty());
    assert_eq!(
        r.engine
            .approve(&person("pers-a"), &c, true, &book(), NOW + 1),
        Ok(Outcome::AlreadyDone)
    );
}

#[test]
fn the_kill_switch_stops_an_already_pending_card() {
    let r = rig(policy(Mode::Live), true);
    let c = proposed(&r, "k1", 1);
    let mut p = policy(Mode::Live);
    p.kill = true;
    r.engine.set_policy(p);
    assert_eq!(
        r.engine.approve(&person("pers-a"), &c, true, &book(), NOW),
        Err(Refusal::Off)
    );
    assert!(r.bridge.sent().is_empty());
}

#[test]
fn no_group_no_stranger_no_foreign_number() {
    let r = rig(policy(Mode::Live), true);
    let ask = |contact: i64, phone: Option<&str>| {
        let mut q = req(&format!("k{contact}{}", phone.is_some()), contact, "x");
        q.phone = phone.map(String::from);
        r.engine.propose(&person("pers-a"), &q, &book(), NOW, NOON)
    };
    assert_eq!(
        ask(3, None),
        Err(Refusal::Recipient(RecipientError::IsGroup))
    );
    assert_eq!(
        ask(99, None),
        Err(Refusal::Recipient(RecipientError::NotInContacts))
    );
    assert_eq!(
        ask(1, Some("+33611111111")),
        Err(Refusal::Recipient(RecipientError::NumberNotOfContact))
    );
    assert_eq!(
        ask(2, None),
        Err(Refusal::Recipient(RecipientError::AmbiguousNumber))
    );
    assert!(ask(2, Some("0600000003")).is_ok());
    assert!(r.bridge.sent().is_empty());
}

#[test]
fn a_contact_that_lost_the_number_cannot_be_written_to_at_approval() {
    let r = rig(policy(Mode::Live), true);
    let c = proposed(&r, "k1", 1);
    let mut b = book();
    b.insert(
        1,
        eri_wa_outbound::recipient::Kind::Person,
        &["+33 6 00 00 00 77"],
        "33",
    );
    assert_eq!(
        r.engine.approve(&person("pers-a"), &c, true, &b, NOW),
        Err(Refusal::Recipient(RecipientError::NumberNotOfContact))
    );
    assert!(r.bridge.sent().is_empty());
}

#[test]
fn quiet_hours_hold_the_proposal_until_they_end() {
    let mut p = policy(Mode::Live);
    p.quiet = Some(QuietHours {
        start_min: 22 * 60,
        end_min: 7 * 60,
    });
    let r = rig(p, true);
    let held = r
        .engine
        .propose(&agent("pers-a"), &req("k1", 1, "x"), &book(), NOW, 23 * 60)
        .unwrap();
    assert_eq!(held.state, "held");
    assert_eq!(
        r.engine.view(&person("pers-a"), &held.card_id, NOW),
        Err(Refusal::NotYetShown)
    );
    assert_eq!(
        r.engine
            .approve(&person("pers-a"), &held.card_id, true, &book(), NOW),
        Err(Refusal::NotYetShown)
    );
    assert_eq!(r.engine.release_held(NOW, 23 * 60), 0);
    assert_eq!(r.engine.release_held(NOW + 8 * 3600, 8 * 60), 1);
    assert_eq!(
        r.engine
            .view(&person("pers-a"), &held.card_id, NOW + 8 * 3600)
            .unwrap()
            .state,
        "pending"
    );
    assert!(r.bridge.sent().is_empty());
}

#[test]
fn limits_daily_and_burst() {
    let mut p = policy(Mode::Live);
    p.daily_limit = 2;
    p.burst_limit = 1;
    let r = rig(p, true);
    let send = |key: &str, at: i64| {
        let c = r
            .engine
            .propose(&person("pers-a"), &req(key, 1, "x"), &book(), at, NOON)
            .unwrap()
            .card_id;
        r.engine.approve(&person("pers-a"), &c, true, &book(), at)
    };
    assert!(matches!(send("a", NOW), Ok(Outcome::Sent { .. })));
    assert_eq!(send("b", NOW + 10), Err(Refusal::BurstLimit));
    assert!(matches!(send("c", NOW + 1000), Ok(Outcome::Sent { .. })));
    assert_eq!(send("d", NOW + 2000), Err(Refusal::DailyLimit));
    assert_eq!(r.bridge.sent().len(), 2);
    // a day later the count is fresh
    assert!(matches!(send("e", NOW + 90_000), Ok(Outcome::Sent { .. })));
}

#[test]
fn cards_expire() {
    let r = rig(policy(Mode::Live), true);
    let c = proposed(&r, "k1", 1);
    let late = NOW + r.engine.policy().card_ttl_secs;
    assert_eq!(
        r.engine.approve(&person("pers-a"), &c, true, &book(), late),
        Err(Refusal::Expired)
    );
    assert_eq!(
        r.engine.approve(&person("pers-a"), &c, true, &book(), late),
        Err(Refusal::NotPending)
    );
    let c2 = proposed(&r, "k2", 1);
    assert_eq!(r.engine.sweep(late), 1);
    assert_eq!(
        r.engine
            .approve(&person("pers-a"), &c2, true, &book(), late),
        Err(Refusal::NotPending)
    );
    assert!(r.bridge.sent().is_empty());
}

#[test]
fn reject_is_the_owners_and_final() {
    let r = rig(policy(Mode::Live), true);
    let c = proposed(&r, "k1", 1);
    assert_eq!(
        r.engine.reject(&agent("pers-a"), &c, NOW),
        Err(Refusal::NotAPerson)
    );
    assert_eq!(
        r.engine.reject(&person("pers-b"), &c, NOW),
        Err(Refusal::NotOwner)
    );
    assert_eq!(r.engine.reject(&person("pers-a"), &c, NOW), Ok(()));
    assert_eq!(
        r.engine.approve(&person("pers-a"), &c, true, &book(), NOW),
        Err(Refusal::NotPending)
    );
    assert!(r.bridge.sent().is_empty());
}

#[test]
fn transient_failure_keeps_the_card_and_refusal_closes_it() {
    let r = rig(policy(Mode::Live), true);
    let c = proposed(&r, "k1", 1);
    r.bridge.fail_next(BridgeError::NotConnected);
    assert_eq!(
        r.engine.approve(&person("pers-a"), &c, true, &book(), NOW),
        Err(Refusal::BridgeTransient)
    );
    // nothing retried by itself; the person approves again and it goes
    assert!(r.bridge.sent().is_empty());
    assert!(matches!(
        r.engine
            .approve(&person("pers-a"), &c, true, &book(), NOW + 1),
        Ok(Outcome::Sent { .. })
    ));
    let c2 = proposed(&r, "k2", 1);
    r.bridge.fail_next(BridgeError::Refused);
    assert_eq!(
        r.engine
            .approve(&person("pers-a"), &c2, true, &book(), NOW + 1000),
        Err(Refusal::BridgeRefused)
    );
    assert_eq!(
        r.engine
            .approve(&person("pers-a"), &c2, true, &book(), NOW + 1001),
        Err(Refusal::NotPending)
    );
}

#[test]
fn undo_inside_the_window_deletes_for_everyone() {
    let r = rig(policy(Mode::Live), true);
    let c = proposed(&r, "k1", 1);
    assert_eq!(
        r.engine.view(&person("pers-a"), &c, NOW).unwrap().undo,
        UndoNote::Window(120)
    );
    let Ok(Outcome::Sent {
        message_id,
        undo_until,
    }) = r.engine.approve(&person("pers-a"), &c, true, &book(), NOW)
    else {
        panic!("not sent")
    };
    assert_eq!(undo_until, Some(NOW + 120));
    assert_eq!(
        r.engine.undo(&agent("pers-a"), &c, NOW + 5),
        Err(Refusal::NotAPerson)
    );
    assert_eq!(r.engine.undo(&person("pers-a"), &c, NOW + 5), Ok(()));
    assert_eq!(r.bridge.revoked(), vec![message_id]);
    assert_eq!(
        r.engine.undo(&person("pers-a"), &c, NOW + 6),
        Err(Refusal::NotSent)
    );
}

#[test]
fn undo_after_the_window_is_refused() {
    let r = rig(policy(Mode::Live), true);
    let c = proposed(&r, "k1", 1);
    r.engine
        .approve(&person("pers-a"), &c, true, &book(), NOW)
        .unwrap();
    assert_eq!(
        r.engine.undo(&person("pers-a"), &c, NOW + 121),
        Err(Refusal::UndoWindowOver)
    );
    assert!(r.bridge.revoked().is_empty());
}

#[test]
fn a_bridge_that_cannot_delete_says_so_before_and_after() {
    let r = rig(policy(Mode::Live), false);
    let c = proposed(&r, "k1", 1);
    assert_eq!(
        r.engine.view(&person("pers-a"), &c, NOW).unwrap().undo,
        UndoNote::CannotUndo
    );
    let Ok(Outcome::Sent { undo_until, .. }) =
        r.engine.approve(&person("pers-a"), &c, true, &book(), NOW)
    else {
        panic!("not sent")
    };
    assert_eq!(undo_until, None);
    assert_eq!(
        r.engine.undo(&person("pers-a"), &c, NOW + 1),
        Err(Refusal::CannotUndo)
    );
}

#[test]
fn bad_ids_are_refused_before_anything_exists() {
    let r = rig(policy(Mode::Live), true);
    assert_eq!(
        r.engine.propose(
            &person("pers-a"),
            &req("bad key\n", 1, "x"),
            &book(),
            NOW,
            NOON
        ),
        Err(Refusal::BadId)
    );
    assert_eq!(
        r.engine.view(&person("pers-a"), "nope", NOW),
        Err(Refusal::UnknownCard)
    );
}

#[test]
fn a_timeout_means_unknown_and_is_never_approved_again() {
    let r = rig(policy(Mode::Live), true);
    let c = proposed(&r, "k1", 1);
    r.bridge.fail_next(BridgeError::Transient);
    assert_eq!(
        r.engine.approve(&person("pers-a"), &c, true, &book(), NOW),
        Err(Refusal::SendUnknown)
    );
    assert_eq!(
        r.engine
            .approve(&person("pers-a"), &c, true, &book(), NOW + 1),
        Err(Refusal::SendUnknown)
    );
    assert!(r.bridge.sent().is_empty());
    // the person checks the chat and closes the card; a new message is a new card
    assert_eq!(r.engine.reject(&person("pers-a"), &c, NOW + 2), Ok(()));
}

#[test]
fn a_key_reused_for_another_message_is_refused_not_answered_with_the_old_card() {
    let r = rig(policy(Mode::Live), true);
    let a = r
        .engine
        .propose(
            &person("pers-a"),
            &req("k1", 1, "first"),
            &book(),
            NOW,
            NOON,
        )
        .unwrap();
    let same = r
        .engine
        .propose(
            &person("pers-a"),
            &req("k1", 1, "first"),
            &book(),
            NOW,
            NOON,
        )
        .unwrap();
    assert!(same.duplicate && same.card_id == a.card_id);
    for other in [req("k1", 1, "second"), req("k1", 2, "first")] {
        let mut o = other;
        if o.contact_id == 2 {
            o.phone = Some("+33600000002".into());
        }
        assert_eq!(
            r.engine.propose(&person("pers-a"), &o, &book(), NOW, NOON),
            Err(Refusal::KeyReused)
        );
    }
}

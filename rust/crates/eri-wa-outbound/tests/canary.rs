// SPDX-License-Identifier: MPL-2.0
//! Logs carry ids and codes, never what a person wrote or a number. A canary goes into the text, the numbers and the refusals;
//! it must not appear in a single audit line, a Debug rendering, or a refusal code.
mod common;
use common::*;
use eri_wa_outbound::bridge::BridgeError;
use eri_wa_outbound::policy::{Mode, QuietHours};
use eri_wa_outbound::recipient::{ContactBook, Kind};

const TEXT_CANARY: &str = "canary-text-9f3a-do-not-log";
const NUM_CANARY: &str = "5550142";

#[test]
fn nothing_private_reaches_a_log_line_in_any_path() {
    let mut p = policy(Mode::Live);
    p.quiet = Some(QuietHours {
        start_min: 22 * 60,
        end_min: 7 * 60,
    });
    p.daily_limit = 3;
    let r = rig(p, true);
    let mut b = ContactBook::default();
    b.insert(1, Kind::Person, &[&format!("+3360{NUM_CANARY}")], "33");
    b.insert(2, Kind::Group, &[&format!("+3361{NUM_CANARY}")], "33");
    let text = format!("hello {TEXT_CANARY}");
    let a = person("pers-a");
    let mut dbg = String::new();

    // propose: ok, held, duplicate, group, stranger, number that is not theirs, empty
    let held = r
        .engine
        .propose(&agent("pers-a"), &req("k0", 1, &text), &b, NOW, 23 * 60)
        .unwrap();
    r.engine.release_held(NOW + 1, NOON);
    let mut q = req("k1", 1, &text);
    q.phone = Some(format!("+3362{NUM_CANARY}"));
    dbg.push_str(&format!("{q:?}"));
    for (k, c) in [("k2", 2), ("k3", 99)] {
        let _ = r.engine.propose(&a, &req(k, c, &text), &b, NOW, NOON);
    }
    let _ = r.engine.propose(&a, &q, &b, NOW, NOON);
    let _ = r.engine.propose(&a, &req("k4", 1, ""), &b, NOW, NOON);
    let _ = r
        .engine
        .propose(&agent("pers-a"), &req("k0", 1, &text), &b, NOW, NOON);

    // view / approve (needs first, sent, again) / transient / undo / reject / refused actors
    let v = r.engine.view(&a, &held.card_id, NOW).unwrap();
    dbg.push_str(&format!("{v:?} {:?}", r.engine.policy()));
    let _ = r
        .engine
        .approve(&agent("pers-a"), &held.card_id, true, &b, NOW);
    let _ = r.engine.approve(&a, &held.card_id, false, &b, NOW);
    r.bridge.fail_next(BridgeError::NotConnected);
    let _ = r.engine.approve(&a, &held.card_id, true, &b, NOW);
    let _ = r.engine.approve(&a, &held.card_id, true, &b, NOW + 1);
    let _ = r.engine.undo(&a, &held.card_id, NOW + 2);
    let c2 = r
        .engine
        .propose(&a, &req("k5", 1, &text), &b, NOW + 3, NOON)
        .unwrap();
    let _ = r.engine.reject(&a, &c2.card_id, NOW + 4);
    let _ = r.engine.approve(&a, &c2.card_id, true, &b, NOW + 5);
    r.engine.sweep(NOW + 10 * 86_400);
    dbg.push_str(&format!("{:?}", r.bridge.sent()));

    let lines = r.audit.lines();
    assert!(lines.len() > 10, "the paths ran: {}", lines.len());
    for l in &lines {
        assert!(!l.contains(TEXT_CANARY) && !l.contains(NUM_CANARY), "{l}");
        assert!(l.starts_with("wa_outbound kind="), "{l}");
    }
    let all = format!("{} {:?} {dbg}", lines.join("\n"), r.audit.events());
    assert!(!all.contains(TEXT_CANARY), "text leaked");
    assert!(!all.contains(NUM_CANARY), "number leaked");
    assert!(
        r.bridge.sent().iter().any(|m| m.text.contains(TEXT_CANARY)),
        "the canary did go to the bridge (the fake)"
    );
}

#[test]
fn refusal_codes_never_carry_a_value() {
    use eri_wa_outbound::rules::Refusal;
    let r = rig(policy(Mode::Live), true);
    let e = r
        .engine
        .propose(
            &person("pers-a"),
            &req("k", 99, TEXT_CANARY),
            &book(),
            NOW,
            NOON,
        )
        .unwrap_err();
    assert!(!format!("{e:?} {}", e.code()).contains(TEXT_CANARY));
    assert_eq!(
        e,
        Refusal::Recipient(eri_wa_outbound::recipient::RecipientError::NotInContacts)
    );
}

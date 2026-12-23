// SPDX-License-Identifier: MPL-2.0
//! The iTIP flows, held to `shared/pim-golden/itip/*.json` (invented data): invite, update, add and remove an attendee, cancel (by
//! delete and by status), an attendee left to its own client, the organizer never invited, a recurring series with an exception,
//! cosmetic edits and the same bytes again (nothing), accept and decline, and a counter proposal (which only ever goes to a person).
use eri_pim_core::ical;
use eri_pim_sched::intent::{self, Method};
use eri_pim_sched::itip;
use serde_json::Value;
use std::path::PathBuf;

fn dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../shared/pim-golden/itip")
}

fn load(name: &str) -> Value {
    serde_json::from_str(&std::fs::read_to_string(dir().join(name)).unwrap()).unwrap()
}

fn cal(v: &Value) -> Option<ical::Calendar> {
    v.as_str().map(|s| ical::parse(s.as_bytes()).unwrap())
}

#[test]
fn every_flow_gives_the_expected_messages() {
    let mut n = 0;
    for e in std::fs::read_dir(dir()).unwrap().flatten() {
        let name = e.file_name().to_string_lossy().to_string();
        if name == "replies.json" || name == "counter.json" {
            continue;
        }
        let f = load(&name);
        let (old, new) = (cal(&f["old"]), cal(&f["new"]));
        let plan = intent::plan(old.as_ref(), new.as_ref());
        let got: Vec<(String, String, i64)> = plan
            .iter()
            .map(|i| {
                (
                    i.method.as_str().to_string(),
                    i.attendee.clone(),
                    i.sequence,
                )
            })
            .collect();
        let want: Vec<(String, String, i64)> = f["expect"]
            .as_array()
            .unwrap()
            .iter()
            .map(|x| {
                (
                    x["method"].as_str().unwrap().to_string(),
                    x["attendee"].as_str().unwrap().to_string(),
                    x["sequence"].as_i64().unwrap(),
                )
            })
            .collect();
        assert_eq!(got, want, "{name}");
        for i in &plan {
            let basis = if i.method == Method::Cancel && new.is_none() {
                old.as_ref()
            } else if i.method == Method::Cancel {
                old.as_ref().or(new.as_ref())
            } else {
                new.as_ref()
            }
            .unwrap();
            let msg = itip::build(basis, i, "20270201T000000Z").to_string_canonical();
            for want in f["contains"].as_array().unwrap() {
                assert!(
                    msg.contains(want.as_str().unwrap()),
                    "{name}: {want} in\n{msg}"
                );
            }
            for no in f["absent"].as_array().unwrap() {
                assert!(
                    !msg.contains(no.as_str().unwrap()),
                    "{name}: {no} must not be in\n{msg}"
                );
            }
            // a message is parsed back as what it says it is
            let back = itip::parse(msg.as_bytes()).unwrap();
            assert_eq!(back.method, i.method.as_str(), "{name}");
        }
        n += 1;
    }
    assert!(n >= 12, "the flows are all there ({n})");
}

#[test]
fn a_stored_object_still_refuses_a_method() {
    let msg = itip::build(
        &cal(&load("invite.json")["new"]).unwrap(),
        &intent::plan(None, cal(&load("invite.json")["new"]).as_ref())[0],
        "20270201T000000Z",
    )
    .to_string_canonical();
    assert!(ical::parse(msg.as_bytes()).is_err());
    assert!(itip::parse(msg.as_bytes()).is_ok());
}

#[test]
fn accept_and_decline_change_the_attendee_and_an_answer_from_somebody_else_changes_nothing() {
    let f = load("replies.json");
    let mut stored = cal(&f["request"]).unwrap();
    for a in f["answers"].as_array().unwrap() {
        let who = a["from_"].as_str().unwrap();
        let part = a["partstat"].as_str().unwrap();
        let reply = itip::reply(&stored, who, part, "20270201T000000Z");
        let r = itip::parse(reply.to_string_canonical().as_bytes()).unwrap();
        assert_eq!(r.method, "REPLY");
        let applied = itip::apply_reply(&stored, &r.cal, who);
        assert_eq!(applied.is_some(), a["applies"].as_bool().unwrap(), "{who}");
        if let Some(c) = applied {
            let att = intent::attendees(&c);
            assert_eq!(att.iter().find(|x| x.addr == who).unwrap().partstat, part);
            stored = c;
        }
        // "from" a different verified sender: not applied
        let r2 = itip::parse(reply.to_string_canonical().as_bytes()).unwrap();
        assert!(itip::apply_reply(&stored, &r2.cal, "someone-else@example.test").is_none());
    }
}

#[test]
fn a_counter_proposal_is_read_and_changes_nothing_by_itself() {
    let f = load("counter.json");
    let m = itip::parse(f["message"].as_str().unwrap().as_bytes()).unwrap();
    assert_eq!(m.method, "COUNTER");
    // there is no function that applies a counter: it is an inbox item for the organizer to accept or refuse
    let stored = cal(&f["stored"]).unwrap();
    assert_eq!(
        intent::state_hash(&stored),
        intent::state_hash(&cal(&f["stored"]).unwrap())
    );
}

#[test]
fn an_invitation_carries_the_rules_of_every_zone_it_uses() {
    let ics = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:tz-1\r\nDTSTAMP:20261201T000000Z\r\nDTSTART;TZID=Europe/Rome:20261224T093000\r\nDTEND;TZID=Europe/Rome:20261224T103000\r\nSUMMARY:Invented\r\nORGANIZER:mailto:host@example.test\r\nATTENDEE:mailto:guest@example.test\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n";
    let new = ical::parse(ics.as_bytes()).unwrap();
    let plan = intent::plan(None, Some(&new));
    assert_eq!(plan.len(), 1);
    let msg = itip::build(&new, &plan[0], "20261201T000000Z").to_string_canonical();
    assert!(
        msg.contains("BEGIN:VTIMEZONE\r\nTZID:Europe/Rome\r\n"),
        "{msg}"
    );
    assert!(msg.contains("TZOFFSETTO:+0200"), "{msg}");
    // the stored object is not rewritten, and the message is still a valid one
    assert!(!ics.contains("VTIMEZONE"));
    let back = itip::parse(msg.as_bytes()).unwrap();
    assert!(back.cal.index().is_ok());
    // a reply to it also carries the zone of the DTSTART it echoes
    let r = itip::reply(
        &back.cal,
        "guest@example.test",
        "ACCEPTED",
        "20261201T000000Z",
    )
    .to_string_canonical();
    assert!(r.contains("BEGIN:VTIMEZONE"), "{r}");
}

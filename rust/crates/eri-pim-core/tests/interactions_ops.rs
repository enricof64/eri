// SPDX-License-Identifier: MPL-2.0
//! The rules of the interaction and commitment routes (phase C2), without a database, held to `shared/pim-golden/interactions/rules.json`.

use eri_pim_core::interactions_ops::*;
use serde_json::Value;
use std::path::PathBuf;

fn golden() -> Value {
    let p = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../../shared/pim-golden/interactions/rules.json");
    serde_json::from_slice(&std::fs::read(p).unwrap()).unwrap()
}

fn who(v: &Value) -> Who {
    match v["who"].as_str().unwrap() {
        "person" => Who::Person,
        _ => Who::Agent,
    }
}

fn s(v: &Value, k: &str) -> Option<String> {
    v.get(k).and_then(Value::as_str).map(String::from)
}

#[test]
fn the_interaction_cases_hold() {
    for c in golden()["interactions"].as_array().unwrap() {
        let r#ref = match c.get("external_ref_len").and_then(Value::as_u64) {
            Some(n) => Some("r".repeat(n as usize)),
            None => s(c, "external_ref"),
        };
        let n = NewInteraction {
            summary: s(c, "summary").unwrap(),
            description: String::new(),
            kind: s(c, "kind").unwrap(),
            source: s(c, "source").unwrap(),
            external_ref: r#ref,
            recording_consent: s(c, "recording_consent").unwrap_or_else(|| "none".into()),
        };
        let got = check_interaction(who(c), &n).err().map(IxError::code);
        assert_eq!(got, c["expect"].as_str(), "{}", c["name"]);
    }
}

#[test]
fn a_long_text_is_refused_not_cut() {
    let mut n = NewInteraction {
        summary: "x".repeat(SUMMARY_MAX + 1),
        kind: "note".into(),
        source: "manual".into(),
        recording_consent: "none".into(),
        ..Default::default()
    };
    assert_eq!(
        check_interaction(Who::Person, &n),
        Err(IxError::SummaryTooLong)
    );
    n.summary = "x".into();
    n.description = "y".repeat(DESCRIPTION_MAX + 1);
    assert_eq!(
        check_interaction(Who::Person, &n),
        Err(IxError::DescriptionTooLong)
    );
}

#[test]
fn the_commitment_cases_hold() {
    let g = golden();
    for c in g["commitment_new"].as_array().unwrap() {
        let got = plan_new(who(c), c["status"].as_str(), c["source"].as_str());
        match &c["expect"] {
            Value::String(code) => {
                assert_eq!(got.err().map(CmError::code), Some(code.as_str()), "{c}")
            }
            Value::Array(a) => assert_eq!(
                got,
                Ok((a[0].as_str().unwrap(), a[1].as_str().unwrap())),
                "{c}"
            ),
            _ => panic!(),
        }
    }
    for c in g["commitment_change"].as_array().unwrap() {
        let got = plan_change(
            who(c),
            c["from"].as_str().unwrap(),
            c["to"].as_str(),
            c["edits"].as_bool().unwrap(),
        );
        let want = c["expect"].as_str().unwrap();
        match got {
            Ok(st) => assert_eq!(st, want, "{c}"),
            Err(e) => assert_eq!(e.code(), want, "{c}"),
        }
    }
    for c in g["commitment_delete"].as_array().unwrap() {
        let got = may_delete(who(c), c["status"].as_str().unwrap()).is_ok();
        assert_eq!(got, c["expect"].as_bool().unwrap(), "{c}");
    }
    for p in g["origin_of"].as_array().unwrap() {
        assert_eq!(origin_of(p[0].as_str().unwrap()), p[1].as_str().unwrap());
    }
}

#[test]
fn an_agent_can_never_reach_a_decided_state_by_any_path() {
    // exhaustive: every (from, to) an agent could ask for is either a no-op or a refusal
    for from in STATUSES {
        for to in STATUSES.into_iter().map(Some).chain([None]) {
            for edits in [false, true] {
                if let Ok(end) = plan_change(Who::Agent, from, to, edits) {
                    assert_eq!(end, from, "an agent moved {from} -> {end}");
                }
            }
        }
        if from != "proposed" {
            assert!(plan_new(Who::Agent, Some(from), None).is_err());
        }
    }
}

#[test]
fn a_never_record_person_gets_no_call_entry() {
    let never: Vec<String> = NEVER_RECORD_TAGS.iter().map(|t| t.to_string()).collect();
    let flagged = vec!["Family".to_string(), "Privato".to_string()];
    let plain = vec!["family".to_string()];
    // call_note carries no consent field: the flag is what stops it
    assert_eq!(
        check_never_record("call_note", &flagged, &never),
        Err(IxError::NeverRecord)
    );
    assert_eq!(
        check_never_record("call_transcript", &flagged, &never),
        Err(IxError::NeverRecord)
    );
    assert_eq!(IxError::NeverRecord.code(), "pim.never_record");
    // a person without the tag, and sources that are not calls, are untouched
    assert_eq!(check_never_record("call_note", &plain, &never), Ok(()));
    assert_eq!(check_never_record("manual", &flagged, &never), Ok(()));
    assert_eq!(check_never_record("mail", &flagged, &never), Ok(()));
    // an empty list never refuses; the list is the owner's to set
    assert_eq!(check_never_record("call_note", &flagged, &[]), Ok(()));
    assert_eq!(
        check_never_record(
            "call_note",
            &["x-never".to_string()],
            &["X-Never".to_string()]
        ),
        Err(IxError::NeverRecord)
    );
}

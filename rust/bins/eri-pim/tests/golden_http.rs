// SPDX-License-Identifier: MPL-2.0
//! The golden steps of `shared/pim-golden` (the `/v1/crm` ones) replayed over HTTP against the native service, on a real
//! Postgres. Skipped without `ERI_PIM_TEST_DSN` (see common.rs). The calendar steps belong to the calendar phase.

mod common;
use common::*;
use serde_json::{Value, json};
use std::collections::BTreeMap;

/// Accepted differences between the native service and the routes it replaces (docs: bins/eri-pim/DEVIATIONS.md). The test
/// pins each one: a step that is not listed here must match the oracle.
fn deviations() -> BTreeMap<&'static str, (u16, &'static str)> {
    BTreeMap::from([
        // The oracle's fake upstream was ONE world for every scope. Contacts are per scope here: another scope never sees
        // contact 1, so there is no note to hide (the privacy rule holds a fortiori).
        ("crm_get_sensitive_other_scope", (404, "contact not found")),
    ])
}

fn query_string(q: &serde_json::Map<String, Value>) -> String {
    q.iter()
        .map(|(k, v)| {
            let val = match v {
                Value::Bool(b) => b.to_string(),
                Value::String(s) => s.clone(),
                o => o.to_string(),
            };
            let enc: String = val
                .bytes()
                .map(|b| {
                    if b.is_ascii_alphanumeric() || b"-_.~".contains(&b) {
                        (b as char).to_string()
                    } else {
                        format!("%{b:02X}")
                    }
                })
                .collect();
            format!("{k}={enc}")
        })
        .collect::<Vec<_>>()
        .join("&")
}

#[tokio::test(flavor = "multi_thread")]
async fn the_crm_golden_steps_pass_over_http() {
    if base_dsn().is_none() {
        eprintln!("skipped: ERI_PIM_TEST_DSN is not set");
        return;
    }
    let db = Db::new(true).await;
    let store = db.store();
    seed_golden(&db, &store).await;
    let run = start(store, true, None).await;

    let cases: Value =
        serde_json::from_str(&std::fs::read_to_string(golden_dir().join("cases.json")).unwrap())
            .unwrap();
    let expected: Value =
        serde_json::from_str(&std::fs::read_to_string(golden_dir().join("expected.json")).unwrap())
            .unwrap();
    let exp: BTreeMap<String, Value> = expected["steps"]
        .as_array()
        .unwrap()
        .iter()
        .map(|s| {
            (
                s["name"].as_str().unwrap().to_string(),
                s["response"].clone(),
            )
        })
        .collect();
    let dev = deviations();
    let (mut played, mut failures) = (0, Vec::new());
    for st in cases["steps"].as_array().unwrap() {
        let name = st["name"].as_str().unwrap();
        let req = &st["request"];
        let path = req["path"].as_str().unwrap();
        if !path.starts_with("/v1/crm") {
            continue;
        }
        *run.today.lock().unwrap() = chrono::NaiveDate::parse_from_str(
            st["today"].as_str().unwrap_or("2026-12-23"),
            "%Y-%m-%d",
        )
        .unwrap();
        let q = req["query"].as_object().cloned().unwrap_or_default();
        let body = req.get("body").cloned();
        // the scope the call is for is the caller (the placeholder guard: a person's services are their own)
        let user = q
            .get("user_id")
            .or_else(|| body.as_ref().and_then(|b| b.get("user_id")))
            .and_then(|v| v.as_str())
            .unwrap_or(st["actor"]["user"].as_str().unwrap())
            .to_string();
        let mut headers: Vec<(&str, String)> = h(&user);
        if st["actor"]["space"].as_bool() == Some(true) {
            headers.push(("x-eri-space", "work".into()));
        }
        let hs: Vec<(&str, &str)> = headers.iter().map(|(k, v)| (*k, v.as_str())).collect();
        let target = if q.is_empty() {
            path.to_string()
        } else {
            format!("{path}?{}", query_string(&q))
        };
        let broke = st["fail_notes"].as_bool() == Some(true);
        if broke {
            db.admin
                .batch_execute("ALTER TABLE pim.person_note RENAME TO person_note_off")
                .await
                .unwrap();
        }
        let (status, got) = json_http(
            run.addr,
            req["method"].as_str().unwrap(),
            &target,
            &hs,
            body.as_ref(),
        )
        .await;
        if broke {
            db.admin
                .batch_execute("ALTER TABLE pim.person_note_off RENAME TO person_note")
                .await
                .unwrap();
        }
        played += 1;
        let want = &exp[name];
        let mut errs = Vec::new();
        if let Some((s, d)) = dev.get(name) {
            if status != *s || got["detail"] != json!(d) {
                errs.push(format!("deviation changed: {status} {got}"));
            }
        } else if let Some(b) = want.get("body") {
            if status != 200 {
                errs.push(format!("status {status}, expected 200: {got}"));
            }
            contains(&got, b, "$", &mut errs);
        } else {
            if i64::from(status) != want["status"].as_i64().unwrap() {
                errs.push(format!("status {status}, expected {}", want["status"]));
            }
            if got["detail"] != want["detail"] {
                errs.push(format!("detail {} != {}", got["detail"], want["detail"]));
            }
        }
        if !errs.is_empty() {
            failures.push(format!("{name}: {}", errs.join("; ")));
        }
    }
    db.drop().await;
    eprintln!(
        "replayed {played} crm steps, {} deviation(s) pinned",
        dev.len()
    );
    assert!(played >= 38, "only {played} crm steps were replayed");
    assert!(
        failures.is_empty(),
        "{} of {played} golden steps differ:\n{}",
        failures.len(),
        failures.join("\n")
    );
}

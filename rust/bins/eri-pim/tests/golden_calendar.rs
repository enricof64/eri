// SPDX-License-Identifier: MPL-2.0
//! The calendar steps of `shared/pim-golden` (the `cal_*` ones) replayed over HTTP against the native service, on a real Postgres.
//! Skipped without `ERI_PIM_TEST_DSN` (see common.rs). The accepted differences are in `DEVIATIONS.md` and pinned here.

mod common;
use common::*;
use eri_pim_core::mirror::{CollKind, Collection, Item, Tree};
use eri_pim_core::model::{Acl, Role, Source};
use serde_json::{Value, json};
use std::collections::BTreeMap;

fn ics_for(instances: &[&Value]) -> String {
    let e = instances[0];
    let s = |k: &str| e[k].as_str().unwrap_or("").to_string();
    let when = |name: &str, v: &str| -> String {
        if e["all_day"].as_bool() == Some(true) {
            format!("{name};VALUE=DATE:{}", v.replace('-', ""))
        } else {
            // "2026-12-21T09:00:00+01:00": the wall time in the zone the event was written in
            let naive = v.get(..19).unwrap_or(v).replace(['-', ':'], "");
            format!("{name};TZID=Europe/Rome:{naive}")
        }
    };
    let mut out = String::from(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Example//Golden//EN\r\nBEGIN:VEVENT\r\n",
    );
    out.push_str(&format!(
        "UID:{}\r\nDTSTAMP:20261201T000000Z\r\n{}\r\n{}\r\nSUMMARY:{}\r\n",
        s("uid"),
        when("DTSTART", &s("start")),
        when("DTEND", &s("end")),
        s("summary")
    ));
    for (k, f) in [("LOCATION", "location"), ("DESCRIPTION", "description")] {
        if !s(f).is_empty() {
            out.push_str(&format!("{k}:{}\r\n", s(f)));
        }
    }
    if e["transparent"].as_bool() == Some(true) {
        out.push_str("TRANSP:TRANSPARENT\r\n");
    }
    if instances.len() > 1 {
        out.push_str(&format!("RRULE:FREQ=WEEKLY;COUNT={}\r\n", instances.len()));
    }
    out.push_str("END:VEVENT\r\nEND:VCALENDAR\r\n");
    out
}

fn calendar_tree() -> Tree {
    let ds = dataset();
    let mut cols = Vec::new();
    for (owner, cals) in ds["calendars"].as_object().unwrap() {
        for c in cals.as_array().unwrap() {
            let name = c["name"].as_str().unwrap();
            if c.get("fail").is_some() {
                continue; // a calendar whose server fails has no counterpart here
            }
            let mut by_uid: BTreeMap<String, Vec<&Value>> = BTreeMap::new();
            for e in c["events"].as_array().unwrap() {
                by_uid
                    .entry(e["uid"].as_str().unwrap().to_string())
                    .or_default()
                    .push(e);
            }
            let items = by_uid
                .iter()
                .map(|(uid, ev)| Item {
                    href: format!("{uid}.ics"),
                    uid: uid.clone(),
                    person_id: None,
                    raw: ics_for(ev).into_bytes(),
                })
                .collect();
            cols.push(Collection {
                kind: CollKind::Calendar,
                slug: name.to_lowercase(),
                display_name: name.into(),
                owner_scope: owner.clone(),
                color: None,
                components: vec!["VEVENT".into()],
                shared: owner == "family",
                acl: if owner == "family" {
                    vec![Acl {
                        user_id: "alice".into(),
                        role: Role::Write,
                    }]
                } else {
                    vec![]
                },
                source: if c["why"].as_str() == Some("subscribed") {
                    Source::Import
                } else {
                    Source::Native
                },
                sync_seq: 0,
                items,
            });
        }
    }
    Tree {
        generated_at: "t".into(),
        collections: cols,
        brain_data: vec![],
    }
}

fn query_string(q: &serde_json::Map<String, Value>) -> String {
    q.iter()
        .map(|(k, v)| {
            let val = match v {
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

/// What the oracle's world had that this one cannot: a calendar whose server fails.
fn adjust(name: &str, want: &mut Value) {
    match name {
        "cal_calendars_alice" => {
            if let Some(a) = want["body"]["calendars"].as_array_mut() {
                a.retain(|c| c["name"] != "Broken");
            }
        }
        "cal_events_range" | "cal_events_both_agendas" => {
            if let Some(o) = want["body"].as_object_mut() {
                o.remove("calendar_errors");
            }
        }
        // a generated UID is a fresh one here (the oracle's double handed out gen-1, gen-2)
        "cal_create_timed" | "cal_create_all_day" => {
            if let Some(o) = want["body"].as_object_mut() {
                o.remove("uid");
            }
        }
        _ => {}
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn the_calendar_golden_steps_pass_over_http() {
    if base_dsn().is_none() {
        eprintln!("skipped: ERI_PIM_TEST_DSN is not set");
        return;
    }
    let db = Db::new(true).await;
    let store = db.store();
    store.restore_tree(&calendar_tree()).await.unwrap();
    db.admin.execute("UPDATE brain_settings SET value = '{\"value\": true}'::jsonb WHERE key = 'pim.enabled'", &[]).await.unwrap();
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
    // not replayable: the oracle injected a failure of its CalDAV library
    let skipped = ["cal_create_other_failure"];
    let (mut played, mut failures) = (0, Vec::new());
    for st in cases["steps"].as_array().unwrap() {
        let name = st["name"].as_str().unwrap();
        let req = &st["request"];
        let path = req["path"].as_str().unwrap();
        if !path.starts_with("/v1/calendar") || skipped.contains(&name) {
            continue;
        }
        let q = req["query"].as_object().cloned().unwrap_or_default();
        let body = req.get("body").cloned();
        let user = q
            .get("user_id")
            .or_else(|| body.as_ref().and_then(|b| b.get("user_id")))
            .and_then(|v| v.as_str())
            .unwrap_or("alice")
            .to_string();
        let target = if q.is_empty() {
            path.to_string()
        } else {
            format!("{path}?{}", query_string(&q))
        };
        let headers = vec![
            ("x-eri-person".to_string(), user.clone()),
            ("Content-Type".to_string(), "application/json".to_string()),
        ];
        let payload = body.as_ref().map(|b| b.to_string()).unwrap_or_default();
        let (status, hs, rb) = raw_http(
            run.addr,
            req["method"].as_str().unwrap(),
            &target,
            &headers,
            payload.as_bytes(),
        )
        .await;
        let got: Value = serde_json::from_slice(&rb).unwrap_or(Value::Null);
        played += 1;
        let mut want = exp[name].clone();
        adjust(name, &mut want);
        let mut errs = Vec::new();
        if let Some(b) = want.get("body") {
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
            let code = hs
                .iter()
                .find(|(k, _)| k == "x-error-code")
                .map(|(_, v)| json!(v))
                .unwrap_or(Value::Null);
            if code != want["error_code"] {
                errs.push(format!("error code {code} != {}", want["error_code"]));
            }
        }
        if !errs.is_empty() {
            failures.push(format!("{name}: {}", errs.join("; ")));
        }
    }
    db.drop().await;
    eprintln!("replayed {played} calendar steps");
    assert!(played >= 20, "only {played} calendar steps were replayed");
    assert!(
        failures.is_empty(),
        "{} of {played} golden steps differ:\n{}",
        failures.len(),
        failures.join("\n")
    );
}

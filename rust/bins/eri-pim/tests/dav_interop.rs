// SPDX-License-Identifier: MPL-2.0
//! The interoperability suite: request patterns of real clients (Apple Contacts, an Android DAV sync app, a generic DAV client)
//! replayed over HTTP against the CardDAV listener, on the invented golden world, with the answers checked.
//!
//! The patterns in `shared/pim-golden/dav/*.json` are RECONSTRUCTED from the documented behaviour of those clients, not
//! recorded from devices: they are to be checked against the real ones with `docs/dev/eri-pim-dav-devices.md`. Needs
//! `ERI_PIM_TEST_DSN` (see common.rs).

mod common;
use common::*;
use serde_json::Value;
use std::collections::BTreeMap;

fn between(body: &str, open: &str, close: &str) -> Option<String> {
    let i = body.find(open)? + open.len();
    let j = body[i..].find(close)? + i;
    Some(body[i..j].to_string())
}

fn subst(s: &str, caps: &BTreeMap<String, String>) -> String {
    let mut out = s.to_string();
    for (k, v) in caps {
        out = out
            .replace(&format!("{{{{etag:{k}}}}}"), v)
            .replace(&format!("{{{{sync:{k}}}}}"), v);
    }
    out
}

async fn run_fixture(file: &str) {
    let db = Db::new(true).await;
    let store = db.store();
    let world = dav_world(&db, &store).await;
    let dav = start_dav(store, 1000).await;
    let fx: Value = serde_json::from_str(
        &std::fs::read_to_string(golden_dir().join("dav").join(file)).unwrap(),
    )
    .unwrap();
    let mut caps: BTreeMap<String, String> = BTreeMap::new();
    let mut failures = Vec::new();
    for st in fx["steps"].as_array().unwrap() {
        let name = st["name"].as_str().unwrap();
        let rq = &st["request"];
        let mut headers: Vec<(String, String)> = rq["headers"]
            .as_object()
            .map(|m| {
                m.iter()
                    .map(|(k, v)| (k.clone(), subst(v.as_str().unwrap(), &caps)))
                    .collect()
            })
            .unwrap_or_default();
        if let Some(who) = rq["auth"].as_str() {
            let (user, pass) = &world.tokens[who];
            headers.push(("Authorization".into(), basic_header(user, pass)));
        }
        let body_s = rq["body"].as_str().unwrap_or("");
        let body: Vec<u8> = if body_s == "@@BIGPHOTO@@" {
            let b64 = "QUJD".repeat(100_000); // 300 000 bytes of photo
            format!("BEGIN:VCARD\r\nVERSION:3.0\r\nUID:big\r\nFN:Big Photo\r\nPHOTO;ENCODING=b;TYPE=JPEG:{b64}\r\nEND:VCARD\r\n").into_bytes()
        } else {
            subst(body_s, &caps).into_bytes()
        };
        let (status, hs, rb) = raw_http(
            dav.addr,
            rq["method"].as_str().unwrap(),
            rq["path"].as_str().unwrap(),
            &headers,
            &body,
        )
        .await;
        let text = String::from_utf8_lossy(&rb).to_string();
        let ex = &st["expect"];
        let mut errs = Vec::new();
        if i64::from(status) != ex["status"].as_i64().unwrap() {
            errs.push(format!("status {status}, expected {}", ex["status"]));
        }
        for (k, v) in ex["headers"].as_object().into_iter().flatten() {
            let want = subst(v.as_str().unwrap(), &caps).to_lowercase();
            if !hs
                .iter()
                .any(|(hk, hv)| hk == &k.to_lowercase() && hv.to_lowercase().contains(&want))
            {
                errs.push(format!("header {k} lacks `{want}`: {hs:?}"));
            }
        }
        // the structural guarantee, on every answer: no scheduling class in the capability line, no scheduling property anywhere
        if hs
            .iter()
            .any(|(k, v)| k == "dav" && v.contains("calendar-auto-schedule"))
            || text.contains("schedule-outbox")
            || text.contains("schedule-inbox")
            || text.contains("calendar-auto-schedule")
        {
            errs.push("a scheduling capability is advertised".into());
        }
        for w in ex["body_has"].as_array().into_iter().flatten() {
            let w = subst(w.as_str().unwrap(), &caps);
            if !text.contains(&w) {
                errs.push(format!("body lacks `{w}`"));
            }
        }
        for w in ex["body_lacks"].as_array().into_iter().flatten() {
            let w = subst(w.as_str().unwrap(), &caps);
            if text.contains(&w) {
                errs.push(format!("body has `{w}`"));
            }
        }
        for (cname, how) in st["capture"].as_object().into_iter().flatten() {
            let how = how.as_str().unwrap();
            let v = if let Some(h) = how.strip_prefix("header:") {
                hs.iter().find(|(k, _)| k == h).map(|(_, v)| v.clone())
            } else if let Some(t) = how.strip_prefix("xml:") {
                let (p, l) = t.split_once(':').unwrap();
                between(&text, &format!("<{p}:{l}>"), &format!("</{p}:{l}>"))
            } else {
                None
            };
            match v {
                Some(v) => {
                    caps.insert(cname.clone(), v);
                }
                None => errs.push(format!("nothing to capture for {cname}")),
            }
        }
        if !errs.is_empty() {
            failures.push(format!(
                "{file}: {name}: {}\n  body: {}",
                errs.join("; "),
                text.chars().take(400).collect::<String>()
            ));
        }
    }
    db.drop().await;
    assert!(
        failures.is_empty(),
        "{} step(s) differ:\n{}",
        failures.len(),
        failures.join("\n")
    );
}

macro_rules! fixture {
    ($name:ident, $file:expr) => {
        #[tokio::test(flavor = "multi_thread")]
        async fn $name() {
            if base_dsn().is_none() {
                eprintln!("skipped: ERI_PIM_TEST_DSN is not set");
                return;
            }
            run_fixture($file).await;
        }
    };
}

fixture!(apple_contacts, "apple-contacts.json");
fixture!(android_dav_sync, "android-dav-sync.json");
fixture!(generic_dav_client, "generic-dav.json");
fixture!(caldav_apple, "caldav-apple.json");
fixture!(caldav_android, "caldav-android.json");
fixture!(caldav_generic, "caldav-generic.json");
fixture!(brain_task_backend, "brain-task-backend.json");
fixture!(caldav_thunderbird, "caldav-thunderbird.json");
fixture!(caldav_tasks_client, "caldav-tasks-client.json");
fixture!(
    cross_contacts_4_0_then_apple,
    "cross-contacts-4-0-then-apple.json"
);

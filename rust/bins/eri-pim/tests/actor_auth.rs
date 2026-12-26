// SPDX-License-Identifier: MPL-2.0
//! Who may call the internal API: only a signed actor. The signature covers the method, the path as sent, the time, the
//! request id and the actor; a signature is good once; a person reaches their own scope and the groups they belong to,
//! and a read-only grant does not open the live service. Needs `ERI_PIM_TEST_DSN` (see common.rs).

mod common;
use common::*;
use eri_pim_server::actorauth::ActorAuth;
use serde_json::json;

macro_rules! need_pg {
    () => {
        if base_dsn().is_none() {
            eprintln!("skipped: ERI_PIM_TEST_DSN is not set");
            return;
        }
    };
}

fn hs(v: &[(&str, &str)]) -> Vec<(String, String)> {
    v.iter()
        .map(|(a, b)| (a.to_string(), b.to_string()))
        .collect()
}

fn now() -> i64 {
    (eri_pim_server::actorauth::system_now())()
}

async fn world() -> (Db, Running) {
    let db = Db::new(true).await;
    let store = db.store();
    store.provision_scope("alice").await.unwrap();
    store.provision_scope("bob").await.unwrap();
    store.provision_scope("family").await.unwrap();
    let run = start(store, true, None).await;
    (db, run)
}

async fn status(run: &Running, method: &str, target: &str, headers: &[(String, String)]) -> u16 {
    raw_http(run.addr, method, target, headers, b"").await.0
}

#[test]
fn there_is_no_unsigned_mode() {
    assert!(ActorAuth::new("", eri_pim_server::actorauth::system_now()).is_err());
    assert!(ActorAuth::new("short", eri_pim_server::actorauth::system_now()).is_err());
    assert!(ActorAuth::new(&"k".repeat(32), eri_pim_server::actorauth::system_now()).is_ok());
}

#[tokio::test(flavor = "multi_thread")]
async fn the_old_placeholder_headers_alone_are_refused() {
    need_pg!();
    let (db, run) = world().await;
    let unsigned = hs(&[
        ("x-test-unsigned", "1"),
        ("x-eri-person", "alice"),
        ("x-eri-actor-kind", "service"),
    ]);
    assert_eq!(
        status(&run, "GET", "/v1/crm/contacts", &unsigned).await,
        403
    );
    assert_eq!(
        status(&run, "GET", "/v1/calendar/calendars", &unsigned).await,
        403
    );
    assert_eq!(
        status(&run, "GET", "/v1/pim/export.zip", &unsigned).await,
        403
    );
    assert_eq!(status(&run, "GET", "/health", &[]).await, 200);
    // and signed, the same call is served
    assert_eq!(
        status(
            &run,
            "GET",
            "/v1/crm/contacts",
            &hs(&[("x-eri-person", "alice")])
        )
        .await,
        200
    );
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_signature_is_bound_to_its_request_its_time_and_its_secret() {
    need_pg!();
    let (db, run) = world().await;
    let who = hs(&[("x-eri-person", "alice"), ("x-test-unsigned", "1")]);
    let signed = |m: &str, t: &str, ts: i64, rid: &str| {
        let mut h = sign_headers(m, t, &hs(&[("x-eri-person", "alice")]), Some(ts), Some(rid));
        h.extend(hs(&[("x-test-unsigned", "1")]));
        h
    };
    let _ = who;
    // good
    assert_eq!(
        status(
            &run,
            "GET",
            "/v1/crm/contacts",
            &signed("GET", "/v1/crm/contacts", now(), "r-1")
        )
        .await,
        200
    );
    // the same signature again: replay
    let once = signed("GET", "/v1/crm/contacts", now(), "r-2");
    assert_eq!(status(&run, "GET", "/v1/crm/contacts", &once).await, 200);
    assert_eq!(status(&run, "GET", "/v1/crm/contacts", &once).await, 403);
    // signed for another path or method
    assert_eq!(
        status(
            &run,
            "GET",
            "/v1/crm/contacts",
            &signed("GET", "/v1/crm/reminders", now(), "r-3")
        )
        .await,
        403
    );
    assert_eq!(
        status(
            &run,
            "DELETE",
            "/v1/crm/contacts/1",
            &signed("GET", "/v1/crm/contacts/1", now(), "r-4")
        )
        .await,
        403
    );
    // too old, too far ahead
    assert_eq!(
        status(
            &run,
            "GET",
            "/v1/crm/contacts",
            &signed("GET", "/v1/crm/contacts", now() - 120, "r-5")
        )
        .await,
        403
    );
    assert_eq!(
        status(
            &run,
            "GET",
            "/v1/crm/contacts",
            &signed("GET", "/v1/crm/contacts", now() + 120, "r-6")
        )
        .await,
        403
    );
    // a different actor under the same signature
    let mut t = signed("GET", "/v1/crm/contacts", now(), "r-7");
    let other = sign_headers(
        "GET",
        "/v1/crm/contacts",
        &hs(&[("x-eri-person", "bob")]),
        Some(now()),
        Some("r-7"),
    );
    for (k, v) in &mut t {
        if k == eri_actorsig::H_ACTOR {
            *v = other
                .iter()
                .find(|(n, _)| n == eri_actorsig::H_ACTOR)
                .unwrap()
                .1
                .clone();
        }
    }
    assert_eq!(status(&run, "GET", "/v1/crm/contacts", &t).await, 403);
    // a header missing
    let mut t = signed("GET", "/v1/crm/contacts", now(), "r-8");
    t.retain(|(k, _)| k != eri_actorsig::H_REQUEST_ID);
    assert_eq!(status(&run, "GET", "/v1/crm/contacts", &t).await, 403);
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn the_path_is_signed_as_sent_so_an_encoded_uid_still_matches() {
    need_pg!();
    let (db, run) = world().await;
    // a uid with a space, an `@` and a slash, percent-encoded on the wire: signed as sent and served (404: no such event)
    let t = "/v1/calendar/events/a%20b%40c%2Fd";
    let h = hs(&[("x-eri-person", "alice")]);
    assert_eq!(status(&run, "GET", t, &h).await, 404);
    // the same path signed in another spelling does not verify
    let mut bad = sign_headers(
        "GET",
        "/v1/calendar/events/a%2520b%40c%2Fd",
        &h,
        Some(now()),
        Some("dec-1"),
    );
    bad.extend(hs(&[("x-test-unsigned", "1")]));
    assert_eq!(status(&run, "GET", t, &bad).await, 403);
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn the_family_address_book_and_calendar_follow_the_actors_scopes() {
    need_pg!();
    let (db, run) = world().await;
    let member = hs(&[("x-eri-person", "alice"), ("x-eri-scopes", "family")]);
    let reader = hs(&[
        ("x-eri-person", "alice"),
        ("x-eri-scopes", "family"),
        ("x-eri-write-scopes", "alice"),
    ]);
    let outsider = hs(&[("x-eri-person", "bob")]);
    let denied = hs(&[
        ("x-eri-person", "alice"),
        ("x-eri-scopes", "family"),
        ("x-eri-deny", "family"),
    ]);
    // a member adds a contact to the family book, and reads it back
    let (s, _) = json_http(
        run.addr,
        "POST",
        "/v1/crm/contacts",
        &member
            .iter()
            .map(|(a, b)| (a.as_str(), b.as_str()))
            .collect::<Vec<_>>(),
        Some(&json!({"first_name": "Dora", "last_name": "Fam", "user_id": "family"})),
    )
    .await;
    assert_eq!(s, 200);
    let list = |h: &Vec<(String, String)>, t: &str| {
        let h: Vec<(String, String)> = h.clone();
        let t = t.to_string();
        let run_addr = run.addr;
        async move {
            let hh: Vec<(&str, &str)> = h.iter().map(|(a, b)| (a.as_str(), b.as_str())).collect();
            json_http(run_addr, "GET", &t, &hh, None).await
        }
    };
    let (s, b) = list(&member, "/v1/crm/contacts?user_id=family").await;
    assert_eq!(s, 200);
    assert_eq!(b["total"], 1);
    // a person outside the group, a read-only grant, and a denied scope do not get it
    assert_eq!(
        list(&outsider, "/v1/crm/contacts?user_id=family").await.0,
        403
    );
    assert_eq!(
        list(&reader, "/v1/crm/contacts?user_id=family").await.0,
        403
    );
    assert_eq!(
        list(&denied, "/v1/crm/contacts?user_id=family").await.0,
        403
    );
    // the family calendar too
    assert_eq!(
        list(
            &member,
            "/v1/calendar/events?user_id=family&start=2026-12-01&end=2026-12-31"
        )
        .await
        .0,
        200
    );
    assert_eq!(
        list(
            &outsider,
            "/v1/calendar/events?user_id=family&start=2026-12-01&end=2026-12-31"
        )
        .await
        .0,
        403
    );
    // somebody else's personal scope: not even for a member of the group
    assert_eq!(list(&member, "/v1/crm/contacts?user_id=bob").await.0, 403);
    // a service credential has no limit
    let svc = hs(&[("x-eri-person", "gateway"), ("x-eri-actor-kind", "service")]);
    assert_eq!(list(&svc, "/v1/crm/contacts?user_id=bob").await.0, 200);
    db.drop().await;
}

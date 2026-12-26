// SPDX-License-Identifier: MPL-2.0
//! Logs never carry what a request carried. A canary goes into every place a request holds something private (the Authorization
//! header, a device token, the body, the query, a path segment, an e-mail address in an attendee line), through requests that
//! succeed, fail, are refused and are malformed, with the subscriber at the LOWEST level (TRACE, so WARN and every level above it
//! are covered too); nothing of it may appear in a single log line. One test per binary: the subscriber is global.
//! Needs `ERI_PIM_TEST_DSN` (see common.rs).

mod common;
use common::*;
use eri_obs::JsonLines;
use serde_json::json;
use std::sync::{Arc, Mutex};

#[derive(Clone, Default)]
struct Buf(Arc<Mutex<Vec<u8>>>);

impl std::io::Write for Buf {
    fn write(&mut self, b: &[u8]) -> std::io::Result<usize> {
        self.0.lock().unwrap().extend_from_slice(b);
        Ok(b.len())
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

const BODY_CANARY: &str = "CANARY-BODY-9d2f41";
const PATH_CANARY: &str = "canary-path-7c1e";
const MAIL_CANARY: &str = "canary-mail-3b8a@example.test";
const QUERY_CANARY: &str = "canary-query-5a60";
const ALIAS_CANARY: &str = "canary-alias-8e44";
const NOTE_CANARY: &str = "canary-note-2f71";
const REF_CANARY: &str = "canary-ref-6d03";
const PHOTO_CANARY: &str = "canary-photo-4e19";
const ACCOUNT_CANARY: &str = "canary-account-7b52";

fn b64(s: &str) -> String {
    // the same encoder the tests use for Basic: the encoded form is a canary too
    basic_header("alice", s)
}

#[tokio::test(flavor = "multi_thread")]
async fn nothing_a_request_carried_reaches_a_log_line() {
    if base_dsn().is_none() {
        eprintln!("skipped: ERI_PIM_TEST_DSN is not set");
        return;
    }
    let buf = Buf::default();
    eri_obs::tracing::subscriber::set_global_default(JsonLines::new(
        "eri-pim-test",
        eri_obs::tracing::Level::TRACE,
        buf.clone(),
    ))
    .expect("one subscriber per test binary");
    let db = Db::new(true).await;
    let store = db.store();
    store.provision_scope("alice").await.unwrap();
    let dav = start_dav(store.clone(), 1000).await;
    let api = start(store.clone(), true, None).await;
    let (_, tok) = make_token(&store, "alice", "phone").await;
    let bad_tok = "erip_canary-wrong-token-0000";
    let cal = "/dav/calendars/alice/calendar";
    let ics = format!(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:{PATH_CANARY}\r\nDTSTAMP:20261201T000000Z\r\nDTSTART:20270301T100000Z\r\nSUMMARY:{BODY_CANARY}\r\nORGANIZER:mailto:{MAIL_CANARY}\r\nATTENDEE:mailto:{MAIL_CANARY}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    );
    let good = vec![("Authorization".to_string(), basic_header("alice", &tok))];
    let bad = vec![("Authorization".to_string(), basic_header("alice", bad_tok))];
    // accepted, refused (wrong token, no token), malformed (not a calendar, garbage XML), too big, a path that is not there
    raw_http(
        dav.addr,
        "PUT",
        &format!("{cal}/{PATH_CANARY}.ics"),
        &good,
        ics.as_bytes(),
    )
    .await;
    raw_http(
        dav.addr,
        "PUT",
        &format!("{cal}/{PATH_CANARY}-2.ics"),
        &bad,
        ics.as_bytes(),
    )
    .await;
    raw_http(
        dav.addr,
        "PUT",
        &format!("{cal}/x.ics"),
        &[],
        ics.as_bytes(),
    )
    .await;
    raw_http(
        dav.addr,
        "PUT",
        &format!("{cal}/{PATH_CANARY}-3.ics"),
        &good,
        format!("not a calendar {BODY_CANARY}").as_bytes(),
    )
    .await;
    raw_http(
        dav.addr,
        "REPORT",
        &format!("{cal}/"),
        &good,
        format!("<broken {BODY_CANARY}").as_bytes(),
    )
    .await;
    raw_http(
        dav.addr,
        "GET",
        &format!("{cal}/{PATH_CANARY}-none.ics?q={QUERY_CANARY}"),
        &good,
        b"",
    )
    .await;
    raw_http(
        dav.addr,
        "PROPFIND",
        &format!("/dav/calendars/bob-{PATH_CANARY}/"),
        &good,
        b"",
    )
    .await;
    // the internal API: signed, unsigned, a bad body, a sensitive-looking query
    json_http(
        api.addr,
        "POST",
        "/v1/calendar/events",
        &[("x-eri-person", "alice")],
        Some(&json!({"summary": BODY_CANARY, "start": "not a date", "user_id": "alice"})),
    )
    .await;
    json_http(
        api.addr,
        "GET",
        &format!("/v1/calendar/events?user_id=alice&start={QUERY_CANARY}"),
        &[("x-eri-person", "alice")],
        None,
    )
    .await;
    json_http(
        api.addr,
        "GET",
        &format!("/v1/calendar/events/{PATH_CANARY}"),
        &[("x-test-unsigned", "1"), ("x-eri-person", "alice")],
        None,
    )
    .await;
    // an attempt to make the scheduling code complain about a row
    raw_http(
        dav.addr,
        "PUT",
        &format!("{cal}/{PATH_CANARY}.ics"),
        &good,
        ics.replace("20270301", "20270302").as_bytes(),
    )
    .await;

    // phase C1: relations and aliases. A person, an alias, a question and a refused type each carry a canary.
    db.admin
        .execute(
            "UPDATE brain_settings SET value = '{\"enabled\": true}'::jsonb WHERE key = 'pim.relations'",
            &[],
        )
        .await
        .unwrap();
    let ego: i64 = db
        .admin
        .query_one(
            "INSERT INTO pim.person (owner_scope, kind) VALUES ('alice', 'self') RETURNING id",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    let other: i64 = db
        .admin
        .query_one(
            "INSERT INTO pim.person (owner_scope, kind) VALUES ('alice', 'external') RETURNING id",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    let who = [("x-eri-person", "alice"), ("x-eri-via", "oidc")];
    for (m, path, body) in [
        (
            "POST",
            format!("/v1/pim/people/{other}/aliases"),
            json!({"alias": ALIAS_CANARY, "kind": "nickname"}),
        ),
        (
            "POST",
            format!("/v1/pim/people/{other}/aliases"),
            json!({"alias": format!("{ALIAS_CANARY} {BODY_CANARY}"), "kind": "bogus"}),
        ),
        (
            "POST",
            "/v1/pim/relations".to_string(),
            json!({"person_id": other, "other_id": ego, "type": BODY_CANARY}),
        ),
        (
            "POST",
            "/v1/pim/relations".to_string(),
            json!({"person_id": other, "other_id": ego, "type": "grandparent", "side": "maternal"}),
        ),
        (
            "POST",
            "/v1/pim/relations/resolve/choose".to_string(),
            json!({"answer": ALIAS_CANARY, "choices": [other]}),
        ),
    ] {
        json_http(api.addr, m, &path, &who, Some(&body)).await;
    }
    json_http(
        api.addr,
        "GET",
        &format!("/v1/pim/relations/resolve?q={ALIAS_CANARY}%20{QUERY_CANARY}"),
        &who,
        None,
    )
    .await;
    json_http(
        api.addr,
        "GET",
        &format!("/v1/pim/relations/resolve?q=x&lang={QUERY_CANARY}"),
        &who,
        None,
    )
    .await;

    // phase C2: interactions and commitments. The text of a note, a pointer (also a duplicate one, whose database error would name its
    // key), a refused date and a commitment each carry a canary, on the good paths and on the refused ones.
    db.admin
        .execute(
            "INSERT INTO brain_settings (key, value) VALUES ('pim.interactions', '{\"enabled\": true}'::jsonb) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            &[],
        )
        .await
        .unwrap();
    let agent = [("x-eri-person", "alice"), ("x-eri-via", "mcp-token")];
    let ixp = format!("/v1/pim/people/{other}/interactions");
    let cmp = format!("/v1/pim/people/{other}/commitments");
    for (m, path, who_, body) in [
        (
            "POST",
            ixp.clone(),
            &who,
            json!({"summary": NOTE_CANARY, "description": NOTE_CANARY, "source": "call_note"}),
        ),
        (
            "POST",
            ixp.clone(),
            &agent,
            json!({"summary": NOTE_CANARY, "source": "mail", "external_ref": REF_CANARY}),
        ),
        (
            "POST",
            ixp.clone(),
            &agent,
            json!({"summary": NOTE_CANARY, "source": "mail", "external_ref": REF_CANARY}),
        ),
        (
            "POST",
            ixp.clone(),
            &agent,
            json!({"summary": NOTE_CANARY, "source": "mail", "external_ref": REF_CANARY.repeat(40)}),
        ),
        (
            "POST",
            ixp.clone(),
            &who,
            json!({"summary": NOTE_CANARY, "date": NOTE_CANARY}),
        ),
        (
            "POST",
            ixp.clone(),
            &who,
            json!({"summary": NOTE_CANARY, "occurred_at": NOTE_CANARY}),
        ),
        (
            "POST",
            ixp.clone(),
            &agent,
            json!({"summary": NOTE_CANARY, "source": "call_transcript", "recording_consent": "person_declares"}),
        ),
        (
            "POST",
            ixp.clone(),
            &who,
            json!({"summary": NOTE_CANARY, "source": NOTE_CANARY}),
        ),
        (
            "POST",
            cmp.clone(),
            &agent,
            json!({"text": NOTE_CANARY, "direction": "owed_by_me"}),
        ),
        (
            "POST",
            cmp.clone(),
            &agent,
            json!({"text": NOTE_CANARY, "direction": "owed_by_me", "status": "open"}),
        ),
        (
            "POST",
            cmp.clone(),
            &who,
            json!({"text": NOTE_CANARY, "direction": NOTE_CANARY}),
        ),
        (
            "POST",
            cmp.clone(),
            &who,
            json!({"text": NOTE_CANARY, "direction": "owed_by_me", "due": NOTE_CANARY}),
        ),
        (
            "POST",
            cmp.clone(),
            &who,
            json!({"text": NOTE_CANARY, "direction": "owed_by_me", "interaction_id": 999999}),
        ),
    ] {
        json_http(api.addr, m, &path, who_, Some(&body)).await;
    }
    json_http(
        api.addr,
        "GET",
        &format!("{ixp}?from={NOTE_CANARY}&source={QUERY_CANARY}"),
        &who,
        None,
    )
    .await;
    json_http(
        api.addr,
        "GET",
        &format!("/v1/pim/people/{other}/heatmap?year={NOTE_CANARY}&kind={REF_CANARY}"),
        &who,
        None,
    )
    .await;
    json_http(
        api.addr,
        "GET",
        &format!("/v1/pim/commitments?status={NOTE_CANARY}"),
        &who,
        None,
    )
    .await;
    json_http(
        api.addr,
        "PATCH",
        "/v1/pim/commitments/1",
        &agent,
        Some(&json!({"text": NOTE_CANARY, "status": NOTE_CANARY})),
    )
    .await;
    // phase C4: the id of a person of the photo service, the account it lives in, and a refused one (bad characters), on the good paths
    // (a link, the same link again, another contact taking it, a day count) and on the refused ones.
    db.admin
        .execute(
            "INSERT INTO brain_settings (key, value) VALUES ('pim.photos', '{\"enabled\": true}'::jsonb) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            &[],
        )
        .await
        .unwrap();
    let pl = format!("/v1/pim/people/{other}/photo-links");
    for (m, path, who_, body) in [
        (
            "POST",
            pl.clone(),
            &who,
            json!({"provider_person_id": PHOTO_CANARY, "provider_account": ACCOUNT_CANARY}),
        ),
        (
            "POST",
            pl.clone(),
            &who,
            json!({"provider_person_id": PHOTO_CANARY, "provider_account": ACCOUNT_CANARY}),
        ),
        (
            "POST",
            pl.clone(),
            &agent,
            json!({"provider_person_id": PHOTO_CANARY, "provider_account": ACCOUNT_CANARY}),
        ),
        (
            "POST",
            pl.clone(),
            &who,
            json!({"provider_person_id": format!("{PHOTO_CANARY}/../x y"), "provider_account": ACCOUNT_CANARY}),
        ),
        (
            "POST",
            pl.clone(),
            &who,
            json!({"provider": PHOTO_CANARY, "provider_person_id": PHOTO_CANARY}),
        ),
        (
            "PUT",
            format!("/v1/pim/people/{other}/photo-days"),
            &who,
            json!({"days": [{"day": "2026-12-20", "n": 3}, {"day": PHOTO_CANARY, "n": 1}]}),
        ),
        (
            "PUT",
            format!("/v1/pim/people/{other}/photo-days"),
            &who,
            json!({"days": [{"day": "2026-12-20", "n": 3}]}),
        ),
    ] {
        json_http(api.addr, m, &path, who_, Some(&body)).await;
    }
    json_http(
        api.addr,
        "GET",
        &format!("/v1/pim/photo-links?provider_person_id={PHOTO_CANARY}%2F{ACCOUNT_CANARY}"),
        &who,
        None,
    )
    .await;
    json_http(
        api.addr,
        "GET",
        &format!("/v1/pim/photo-links?provider_person_id={PHOTO_CANARY}"),
        &who,
        None,
    )
    .await;
    // the mirror and /health serve what the writer last said: it must not hold a note either
    let (_, health) = json_http(api.addr, "GET", "/health", &[], None).await;
    assert!(
        !health.to_string().contains(NOTE_CANARY)
            && !health.to_string().contains(REF_CANARY)
            && !health.to_string().contains(PHOTO_CANARY),
        "{health}"
    );

    let logs = String::from_utf8(buf.0.lock().unwrap().clone()).unwrap();
    assert!(
        logs.contains("\"msg\":\"dav\"") || logs.contains("dav refused"),
        "the audit lines exist: {logs}"
    );
    for (what, c) in [
        ("device token", tok.as_str()),
        ("wrong token", bad_tok),
        ("authorization header (good)", &good[0].1),
        ("authorization header (bad)", &bad[0].1),
        ("encoded token", &b64(&tok)),
        ("body", BODY_CANARY),
        ("path", PATH_CANARY),
        ("e-mail address", MAIL_CANARY),
        ("query", QUERY_CANARY),
        ("alias", ALIAS_CANARY),
        ("alias, normalised", "canary alias 8e44"),
        ("note text", NOTE_CANARY),
        ("pointer of an interaction", REF_CANARY),
        ("person of the photo service", PHOTO_CANARY),
        ("account of the photo service", ACCOUNT_CANARY),
        ("Basic scheme with a credential", "Basic "),
        ("person name in a log", "\"alice\""),
    ] {
        assert!(!logs.contains(c), "{what} reached the logs:\n{logs}");
    }
    db.drop().await;
}

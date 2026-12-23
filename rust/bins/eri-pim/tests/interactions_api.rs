// SPDX-License-Identifier: MPL-2.0
//! Phase C2: interactions, commitments and the heatmap against a real database (migrations 0033-0036). Invented names. Needs
//! `ERI_PIM_TEST_DSN`.

mod common;
use common::*;
use eri_pim_core::mirror;
use serde_json::{Value, json};
use std::sync::atomic::Ordering;

macro_rules! need_pg {
    () => {
        if base_dsn().is_none() {
            eprintln!("skipped: ERI_PIM_TEST_DSN is not set");
            return;
        }
    };
}

const PERSON: [(&str, &str); 2] = [("x-eri-person", "alice"), ("x-eri-via", "oidc")];
const AGENT: [(&str, &str); 2] = [("x-eri-person", "alice"), ("x-eri-via", "mcp-token")];
const SPACE: [(&str, &str); 3] = [
    ("x-eri-person", "alice"),
    ("x-eri-via", "oidc"),
    ("x-eri-space", "work1"),
];
const NOTE: &str = "the secret words of a call about Dora's garden";

struct W {
    db: Db,
    api: Running,
    dora: i64,
    gino: i64,
}

async fn contact(api: &Running, first: &str) -> i64 {
    let (st, v) = json_http(
        api.addr,
        "POST",
        "/v1/crm/contacts",
        &PERSON,
        Some(&json!({"first_name": first, "last_name": "Example", "user_id": "alice"})),
    )
    .await;
    assert_eq!(st, 200, "{v}");
    v["id"].as_i64().unwrap()
}

async fn set_flag(db: &Db, on: bool) {
    db.admin
        .execute(
            "INSERT INTO brain_settings (key, value) VALUES ('pim.interactions', jsonb_build_object('enabled', $1::boolean))
             ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            &[&on],
        )
        .await
        .unwrap();
}

async fn world(on: bool) -> W {
    let db = Db::new(true).await;
    let store = db.store();
    store.provision_scope("alice").await.unwrap();
    store.provision_scope("bob").await.unwrap();
    db.admin
        .execute("UPDATE brain_settings SET value = '{\"value\": true}'::jsonb WHERE key = 'pim.enabled'", &[])
        .await
        .unwrap();
    if on {
        set_flag(&db, true).await;
    }
    let api = start(store, true, None).await;
    let dora = contact(&api, "Dora").await;
    let gino = contact(&api, "Gino").await;
    W {
        db,
        api,
        dora,
        gino,
    }
}

async fn call(w: &W, m: &str, who: &[(&str, &str)], path: &str, b: Option<Value>) -> (u16, Value) {
    json_http(w.api.addr, m, path, who, b.as_ref()).await
}

fn writes(w: &W) -> u64 {
    w.api.app.mirror.brain_writes.load(Ordering::SeqCst)
}

async fn count(w: &W, table: &str) -> i64 {
    w.db.admin
        .query_one(&format!("SELECT count(*) FROM pim.{table}"), &[])
        .await
        .unwrap()
        .get(0)
}

fn ix_path(p: i64) -> String {
    format!("/v1/pim/people/{p}/interactions")
}

fn cm_path(p: i64) -> String {
    format!("/v1/pim/people/{p}/commitments")
}

#[tokio::test(flavor = "multi_thread")]
async fn the_routes_are_off_until_the_setting_is_on() {
    need_pg!();
    let w = world(false).await;
    for (m, path, body) in [
        ("GET", ix_path(w.dora), None),
        ("POST", ix_path(w.dora), Some(json!({"summary": "x"}))),
        (
            "POST",
            cm_path(w.dora),
            Some(json!({"text": "x", "direction": "owed_by_me"})),
        ),
        ("GET", "/v1/pim/commitments".to_string(), None),
        ("GET", format!("/v1/pim/people/{}/heatmap", w.dora), None),
    ] {
        let (st, v) = call(&w, m, &PERSON, &path, body).await;
        assert_eq!(
            (st, v["detail"].as_str()),
            (404, Some("pim.interactions_disabled")),
            "{m} {path}"
        );
    }
    assert_eq!(count(&w, "commitment").await, 0);
    assert_eq!(
        w.db.admin
            .query_one(
                "SELECT count(*) FROM pim.interaction WHERE source <> 'manual'",
                &[]
            )
            .await
            .unwrap()
            .get::<_, i64>(0),
        0
    );
    // turning it on needs no restart
    set_flag(&w.db, true).await;
    assert_eq!(
        call(&w, "GET", &PERSON, &ix_path(w.dora), None).await.0,
        200
    );
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn an_interaction_is_a_summary_and_a_pointer_and_a_second_ingest_is_the_same_row() {
    need_pg!();
    let w = world(true).await;
    let before = writes(&w);
    let (st, v) = call(&w, "POST", &PERSON, &ix_path(w.dora), Some(json!({
        "summary": "called about Sunday", "description": NOTE, "source": "call_note", "occurred_at": "2026-12-20T18:30:00+01:00"}))).await;
    assert_eq!(st, 200, "{v}");
    assert_eq!(
        (
            v["kind"].as_str(),
            v["date"].as_str(),
            v["recording_consent"].as_str()
        ),
        (Some("call"), Some("2026-12-20"), Some("none"))
    );
    assert!(writes(&w) > before, "the plain files follow");

    // an agent (a mail ingest) writes a pointer; the same pointer again is the row that is there
    let body = json!({"summary": "mail about the lease", "source": "mail", "external_ref": "mail-0001", "date": "2026-12-21"});
    let (st, a) = call(&w, "POST", &AGENT, &ix_path(w.dora), Some(body.clone())).await;
    assert_eq!((st, a["created"].as_bool()), (200, Some(true)), "{a}");
    let mid = writes(&w);
    let (st, b) = call(&w, "POST", &AGENT, &ix_path(w.dora), Some(body)).await;
    assert_eq!(
        (st, b["created"].as_bool(), &b["id"]),
        (200, Some(false), &a["id"])
    );
    assert_eq!(writes(&w), mid, "nothing written, nothing to mirror");
    assert_eq!(count(&w, "interaction").await, 2);

    // a pointer is required for a message or a photo; it is short; a wrong type is refused without an echo
    for (body, code) in [
        (
            json!({"summary": "x", "source": "messaging"}),
            "pim.external_ref_required",
        ),
        (
            json!({"summary": "x", "source": "mail", "external_ref": "r".repeat(201)}),
            "pim.external_ref_too_long",
        ),
        (
            json!({"summary": "x", "kind": "party"}),
            "pim.bad_interaction_kind",
        ),
        (json!({"summary": "x", "date": "yesterday"}), "pim.bad_date"),
        (
            json!({"summary": "x", "occurred_at": "noon"}),
            "pim.bad_instant",
        ),
        (json!({"summary": 7}), "pim.bad_field"),
        (json!({}), "pim.summary_required"),
    ] {
        let (st, v) = call(&w, "POST", &PERSON, &ix_path(w.dora), Some(body)).await;
        assert_eq!((st, v["detail"].as_str()), (422, Some(code)));
    }

    // list, filter, change (not the source), move to another person, delete
    let (_, l) = call(
        &w,
        "GET",
        &PERSON,
        &format!("{}?source=mail", ix_path(w.dora)),
        None,
    )
    .await;
    assert_eq!(l["interactions"].as_array().unwrap().len(), 1);
    let id = v["id"].as_i64().unwrap();
    let (st, p) = call(
        &w,
        "PATCH",
        &PERSON,
        &format!("/v1/pim/interactions/{id}"),
        Some(json!({"source": "mail"})),
    )
    .await;
    assert_eq!(
        (st, p["detail"].as_str()),
        (422, Some("pim.immutable_field"))
    );
    let (st, p) = call(
        &w,
        "PATCH",
        &PERSON,
        &format!("/v1/pim/interactions/{id}"),
        Some(json!({"summary": "called about Monday", "person_id": w.gino})),
    )
    .await;
    assert_eq!((st, p["person_id"].as_i64()), (200, Some(w.gino)), "{p}");
    let (st, _) = call(
        &w,
        "PATCH",
        &PERSON,
        &format!("/v1/pim/interactions/{id}"),
        Some(json!({"person_id": 999_999})),
    )
    .await;
    assert_eq!(st, 404);
    let (st, _) = call(
        &w,
        "DELETE",
        &PERSON,
        &format!("/v1/pim/interactions/{id}"),
        None,
    )
    .await;
    assert_eq!(st, 200);
    assert_eq!(count(&w, "interaction").await, 1);
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn nothing_is_recorded_by_default_and_an_agent_never_declares_consent() {
    need_pg!();
    let w = world(true).await;
    let t = |c: Option<&str>| {
        let mut b = json!({"summary": "call", "source": "call_transcript", "description": NOTE});
        if let Some(c) = c {
            b["recording_consent"] = json!(c);
        }
        b
    };
    let (st, v) = call(&w, "POST", &PERSON, &ix_path(w.dora), Some(t(None))).await;
    assert_eq!(
        (st, v["detail"].as_str()),
        (422, Some("pim.recording_consent_required"))
    );
    let (st, v) = call(
        &w,
        "POST",
        &AGENT,
        &ix_path(w.dora),
        Some(t(Some("person_declares"))),
    )
    .await;
    assert_eq!(
        (st, v["detail"].as_str()),
        (403, Some("pim.recording_consent_person_only"))
    );
    let (st, v) = call(
        &w,
        "POST",
        &PERSON,
        &ix_path(w.dora),
        Some(
            json!({"summary": "x", "source": "call_note", "recording_consent": "person_declares"}),
        ),
    )
    .await;
    assert_eq!(
        (st, v["detail"].as_str()),
        (422, Some("pim.consent_not_a_recording"))
    );
    assert_eq!(count(&w, "interaction").await, 0);
    // a person who declares it gets a transcript; an agent cannot delete it
    let (st, v) = call(
        &w,
        "POST",
        &PERSON,
        &ix_path(w.dora),
        Some(t(Some("person_declares"))),
    )
    .await;
    assert_eq!(
        (st, v["recording_consent"].as_str()),
        (200, Some("person_declares")),
        "{v}"
    );
    let id = v["id"].as_i64().unwrap();
    let (st, _) = call(
        &w,
        "DELETE",
        &AGENT,
        &format!("/v1/pim/interactions/{id}"),
        None,
    )
    .await;
    assert_eq!(st, 403);
    assert_eq!(count(&w, "interaction").await, 1);
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn an_agents_commitment_is_a_proposal_only_a_person_confirms() {
    need_pg!();
    let w = world(true).await;
    // an agent cannot write anything but a proposal, whatever it asks
    let (st, v) = call(&w, "POST", &AGENT, &cm_path(w.dora), Some(json!({"text": "bring the book", "direction": "owed_by_me", "status": "open", "source": "manual"}))).await;
    assert_eq!(
        (st, v["detail"].as_str()),
        (403, Some("pim.person_required"))
    );
    let (st, v) = call(
        &w,
        "POST",
        &AGENT,
        &cm_path(w.dora),
        Some(json!({"text": "bring the book", "direction": "owed_by_me", "due": "2027-01-10"})),
    )
    .await;
    assert_eq!(
        (
            st,
            v["status"].as_str(),
            v["source"].as_str(),
            v["needs_confirmation"].as_bool()
        ),
        (200, Some("proposed"), Some("agent"), Some(true)),
        "{v}"
    );
    let id = v["id"].as_i64().unwrap();
    // it may refine its own proposal, never decide it
    let (st, v) = call(
        &w,
        "PATCH",
        &AGENT,
        &format!("/v1/pim/commitments/{id}"),
        Some(json!({"text": "bring the blue book"})),
    )
    .await;
    assert_eq!((st, v["status"].as_str()), (200, Some("proposed")), "{v}");
    for body in [
        json!({"status": "open"}),
        json!({"status": "done"}),
        json!({"status": "dismissed"}),
    ] {
        let (st, v) = call(
            &w,
            "PATCH",
            &AGENT,
            &format!("/v1/pim/commitments/{id}"),
            Some(body),
        )
        .await;
        assert_eq!(
            (st, v["detail"].as_str()),
            (403, Some("pim.person_required"))
        );
    }
    let (_, v) = call(
        &w,
        "GET",
        &PERSON,
        &format!("/v1/pim/commitments/{id}"),
        None,
    )
    .await;
    assert_eq!(v["status"], "proposed", "the refusals left the row alone");
    // a person confirms, then closes; an agent can then touch nothing
    let (st, v) = call(
        &w,
        "PATCH",
        &PERSON,
        &format!("/v1/pim/commitments/{id}"),
        Some(json!({"status": "open"})),
    )
    .await;
    assert_eq!((st, v["status"].as_str()), (200, Some("open")));
    let (st, v) = call(
        &w,
        "PATCH",
        &AGENT,
        &format!("/v1/pim/commitments/{id}"),
        Some(json!({"text": "other"})),
    )
    .await;
    assert_eq!(
        (st, v["detail"].as_str()),
        (403, Some("pim.proposals_only"))
    );
    let (st, _) = call(
        &w,
        "DELETE",
        &AGENT,
        &format!("/v1/pim/commitments/{id}"),
        None,
    )
    .await;
    assert_eq!(st, 403);
    let (st, v) = call(
        &w,
        "PATCH",
        &PERSON,
        &format!("/v1/pim/commitments/{id}"),
        Some(json!({"status": "proposed"})),
    )
    .await;
    assert_eq!(
        (st, v["detail"].as_str()),
        (409, Some("pim.bad_transition"))
    );
    let (st, v) = call(
        &w,
        "PATCH",
        &PERSON,
        &format!("/v1/pim/commitments/{id}"),
        Some(json!({"status": "done"})),
    )
    .await;
    assert_eq!((st, v["status"].as_str()), (200, Some("done")));
    // a person writes an open one directly; an agent's proposal can be deleted by the agent
    let (st, v) = call(
        &w,
        "POST",
        &PERSON,
        &cm_path(w.gino),
        Some(json!({"text": "wait for his answer", "direction": "owed_to_me"})),
    )
    .await;
    assert_eq!(
        (st, v["status"].as_str(), v["source"].as_str()),
        (200, Some("open"), Some("manual"))
    );
    let (_, p) = call(
        &w,
        "POST",
        &AGENT,
        &cm_path(w.gino),
        Some(json!({"text": "ring him", "direction": "owed_by_me"})),
    )
    .await;
    let (st, _) = call(
        &w,
        "DELETE",
        &AGENT,
        &format!("/v1/pim/commitments/{}", p["id"]),
        None,
    )
    .await;
    assert_eq!(st, 200);
    // the open between us, per person and in the scope
    let (_, l) = call(&w, "GET", &PERSON, "/v1/pim/commitments?status=open", None).await;
    assert_eq!(l["commitments"].as_array().unwrap().len(), 1);
    let (_, l) = call(
        &w,
        "GET",
        &PERSON,
        &format!("{}?direction=owed_by_me", cm_path(w.dora)),
        None,
    )
    .await;
    assert_eq!(l["commitments"].as_array().unwrap().len(), 1);
    // bad input
    for (body, code) in [
        (json!({"direction": "owed_by_me"}), "pim.text_required"),
        (
            json!({"text": "x", "direction": "sideways"}),
            "pim.bad_direction",
        ),
        (
            json!({"text": "x", "direction": "owed_by_me", "due": "soon"}),
            "pim.bad_date",
        ),
        (
            json!({"text": "x", "direction": "owed_by_me", "status": "waiting"}),
            "pim.bad_status",
        ),
        (
            json!({"text": "x", "direction": "owed_by_me", "source": "agent"}),
            "pim.bad_commitment_source",
        ),
    ] {
        let (st, v) = call(&w, "POST", &PERSON, &cm_path(w.dora), Some(body)).await;
        assert_eq!((st, v["detail"].as_str()), (422, Some(code)));
    }
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_commitment_can_name_only_an_interaction_of_the_same_person() {
    need_pg!();
    let w = world(true).await;
    let (_, i) = call(
        &w,
        "POST",
        &PERSON,
        &ix_path(w.dora),
        Some(json!({"summary": "lunch", "date": "2026-12-01"})),
    )
    .await;
    let iid = i["id"].as_i64().unwrap();
    let (st, v) = call(
        &w,
        "POST",
        &PERSON,
        &cm_path(w.dora),
        Some(json!({"text": "send the photos", "direction": "owed_by_me", "interaction_id": iid})),
    )
    .await;
    assert_eq!((st, v["interaction_id"].as_i64()), (200, Some(iid)), "{v}");
    let (st, _) = call(
        &w,
        "POST",
        &PERSON,
        &cm_path(w.gino),
        Some(json!({"text": "x", "direction": "owed_by_me", "interaction_id": iid})),
    )
    .await;
    assert_eq!(st, 404);
    // moving the interaction away does not leave a link across people
    let (st, _) = call(
        &w,
        "PATCH",
        &PERSON,
        &format!("/v1/pim/interactions/{iid}"),
        Some(json!({"person_id": w.gino})),
    )
    .await;
    assert_eq!(st, 200);
    let (_, c) = call(
        &w,
        "GET",
        &PERSON,
        &format!("/v1/pim/commitments/{}", v["id"]),
        None,
    )
    .await;
    assert!(c["interaction_id"].is_null(), "{c}");
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn scope_and_visibility() {
    need_pg!();
    let w = world(true).await;
    let bob: i64 = w
        .db
        .admin
        .query_one(
            "INSERT INTO pim.person (owner_scope, kind) VALUES ('bob', 'external') RETURNING id",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    // a person of another scope is not found, and the scope itself is not alice's
    for (m, path, body) in [
        ("GET", ix_path(bob), None),
        ("POST", ix_path(bob), Some(json!({"summary": "x"}))),
        (
            "POST",
            cm_path(bob),
            Some(json!({"text": "x", "direction": "owed_by_me"})),
        ),
        ("GET", format!("/v1/pim/people/{bob}/heatmap"), None),
    ] {
        let (st, _) = call(&w, m, &PERSON, &path, body).await;
        assert_eq!(st, 404, "{m} {path}");
    }
    let (st, v) = call(&w, "GET", &PERSON, "/v1/pim/commitments?user_id=bob", None).await;
    assert_eq!(
        (st, v["detail"].as_str()),
        (403, Some("pim.scope_not_allowed"))
    );
    // a row of bob's is invisible by id
    let bi: i64 = w
        .db
        .admin
        .query_one("INSERT INTO pim.interaction (person_id, summary, happened_at) VALUES ($1, 'x', '2026-01-01') RETURNING id", &[&bob])
        .await
        .unwrap()
        .get(0);
    assert_eq!(
        call(
            &w,
            "GET",
            &PERSON,
            &format!("/v1/pim/interactions/{bi}"),
            None
        )
        .await
        .0,
        404
    );
    assert_eq!(
        call(
            &w,
            "DELETE",
            &PERSON,
            &format!("/v1/pim/interactions/{bi}"),
            None
        )
        .await
        .0,
        404
    );
    assert_eq!(count(&w, "interaction").await, 1);
    // a work space sees none of it, read or write
    for (m, path, body) in [
        ("GET", ix_path(w.dora), None),
        ("POST", ix_path(w.dora), Some(json!({"summary": "x"}))),
        ("GET", cm_path(w.dora), None),
        ("GET", "/v1/pim/commitments".to_string(), None),
        ("GET", format!("/v1/pim/people/{}/heatmap", w.dora), None),
    ] {
        let (st, v) = call(&w, m, &SPACE, &path, body).await;
        assert_eq!(
            (st, v["detail"].as_str()),
            (403, Some("pim.space_not_allowed")),
            "{m} {path}"
        );
    }
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn the_heatmap_is_counts_from_the_interactions_and_carries_no_text() {
    need_pg!();
    let w = world(true).await;
    for (src, kind, date, rf) in [
        ("call_note", "call", "2026-12-20", None),
        ("call_note", "call", "2026-12-20", None),
        ("mail", "mail", "2026-12-21", Some("m1")),
        ("messaging", "message", "2026-12-22", Some("w1")),
        ("photo", "photo", "2026-12-22", Some("asset-1")),
        ("manual", "note", "2025-06-01", None),
    ] {
        let mut b = json!({"summary": NOTE, "description": NOTE, "source": src, "kind": kind, "date": date});
        if let Some(r) = rf {
            b["external_ref"] = json!(r);
        }
        let (st, v) = call(&w, "POST", &PERSON, &ix_path(w.dora), Some(b)).await;
        assert_eq!(st, 200, "{v}");
    }
    let (st, h) = call(
        &w,
        "GET",
        &PERSON,
        &format!("/v1/pim/people/{}/heatmap?year=2026", w.dora),
        None,
    )
    .await;
    assert_eq!(st, 200, "{h}");
    assert!(
        !h.to_string().contains("secret"),
        "the heatmap carries no text: {h}"
    );
    let day = |d: &str| {
        h["days"]
            .as_array()
            .unwrap()
            .iter()
            .find(|x| x["day"] == d)
            .cloned()
    };
    assert_eq!(day("2026-12-20").unwrap()["counts"], json!({"call": 2}));
    assert_eq!(day("2026-12-21").unwrap()["counts"], json!({"mail": 1}));
    // a photo reference is a timeline entry; photo DAYS come from the photo service, so the reference does not count here
    assert_eq!(day("2026-12-22").unwrap()["counts"], json!({"message": 1}));
    assert!(day("2025-06-01").is_none(), "another year");
    assert_eq!(h["summary"]["last_contact"], "2026-12-22");
    assert_eq!(
        (
            h["summary"]["current_streak"].as_u64(),
            h["summary"]["longest_streak"].as_u64(),
            h["summary"]["total"].as_u64()
        ),
        (Some(3), Some(3), Some(5))
    );
    let (_, h) = call(
        &w,
        "GET",
        &PERSON,
        &format!("/v1/pim/people/{}/heatmap?year=2026&kind=call", w.dora),
        None,
    )
    .await;
    assert_eq!(h["days"].as_array().unwrap().len(), 1);
    let (st, _) = call(
        &w,
        "GET",
        &PERSON,
        &format!("/v1/pim/people/{}/heatmap?kind=bogus", w.dora),
        None,
    )
    .await;
    assert_eq!(st, 422);
    // a change, a move and a delete show on the next read, whoever wrote the rows
    let (_, l) = call(
        &w,
        "GET",
        &PERSON,
        &format!("{}?source=mail", ix_path(w.dora)),
        None,
    )
    .await;
    let mid = l["interactions"][0]["id"].as_i64().unwrap();
    call(
        &w,
        "PATCH",
        &PERSON,
        &format!("/v1/pim/interactions/{mid}"),
        Some(json!({"person_id": w.gino})),
    )
    .await;
    w.db.admin
        .execute(
            "DELETE FROM pim.interaction WHERE source = 'messaging'",
            &[],
        )
        .await
        .unwrap();
    let (_, h) = call(
        &w,
        "GET",
        &PERSON,
        &format!("/v1/pim/people/{}/heatmap?year=2026", w.dora),
        None,
    )
    .await;
    assert_eq!(h["summary"]["total"], 3, "two calls and the note of 2025");
    let (_, g) = call(
        &w,
        "GET",
        &PERSON,
        &format!("/v1/pim/people/{}/heatmap?year=2026", w.gino),
        None,
    )
    .await;
    assert_eq!(g["summary"]["total"], 1);
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn the_plain_files_carry_interactions_and_commitments_and_a_rebuild_gives_the_same_answers() {
    need_pg!();
    let w = world(true).await;
    let (_, i) = call(&w, "POST", &PERSON, &ix_path(w.dora), Some(json!({"summary": "called", "source": "call_note", "occurred_at": "2026-12-20T10:00:00Z", "date": "2026-12-20"}))).await;
    call(&w, "POST", &PERSON, &ix_path(w.dora), Some(json!({"summary": "a mail", "source": "mail", "external_ref": "m9", "date": "2026-12-19"}))).await;
    call(&w, "POST", &AGENT, &cm_path(w.dora), Some(json!({"text": "ask about the lease", "direction": "owed_to_me", "interaction_id": i["id"]}))).await;
    call(
        &w,
        "POST",
        &PERSON,
        &cm_path(w.gino),
        Some(json!({"text": "return the ladder", "direction": "owed_by_me", "due": "2027-02-01"})),
    )
    .await;
    let (_, before_i) = call(&w, "GET", &PERSON, &ix_path(w.dora), None).await;
    let (_, before_c) = call(&w, "GET", &PERSON, "/v1/pim/commitments", None).await;
    let (_, before_h) = call(
        &w,
        "GET",
        &PERSON,
        &format!("/v1/pim/people/{}/heatmap?year=2026", w.dora),
        None,
    )
    .await;

    let tree =
        w.db.store()
            .load_tree("2026-12-23T10:00:00Z")
            .await
            .unwrap();
    let files = mirror::export(&tree).unwrap();
    let (back, rep) = mirror::rebuild(&files, false).unwrap();
    assert!(rep.derived_skipped.is_empty(), "{:?}", rep.derived_skipped);
    w.db.drop().await;

    let db2 = Db::new(true).await;
    db2.store().restore_tree(&back).await.unwrap();
    db2.admin.execute("UPDATE brain_settings SET value = '{\"value\": true}'::jsonb WHERE key = 'pim.enabled'", &[]).await.unwrap();
    set_flag(&db2, true).await;
    let api2 = start(db2.store(), true, None).await;
    let w2 = W {
        db: db2,
        api: api2,
        dora: w_id(&before_i),
        gino: 0,
    };
    let (_, after_i) = call(&w2, "GET", &PERSON, &ix_path(w2.dora), None).await;
    let (_, after_c) = call(&w2, "GET", &PERSON, "/v1/pim/commitments", None).await;
    let (_, after_h) = call(
        &w2,
        "GET",
        &PERSON,
        &format!("/v1/pim/people/{}/heatmap?year=2026", w2.dora),
        None,
    )
    .await;
    assert_eq!(after_i, before_i);
    assert_eq!(after_c, before_c);
    assert_eq!(after_h, before_h);
    // the proposal is still a proposal after the round trip
    assert!(
        after_c["commitments"]
            .as_array()
            .unwrap()
            .iter()
            .any(|c| c["status"] == "proposed" && c["source"] == "agent")
    );
    w2.db.drop().await;
}

fn w_id(list: &Value) -> i64 {
    list["person_id"].as_i64().unwrap()
}

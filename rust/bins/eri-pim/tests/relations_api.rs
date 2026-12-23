// SPDX-License-Identifier: MPL-2.0
//! Phase C1: the relations routes against a real database (migrations 0033-0036). Invented names. Needs `ERI_PIM_TEST_DSN`.

mod common;
use common::*;
use serde_json::{Value, json};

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

struct W {
    db: Db,
    api: Running,
    ego: i64,
    dora: i64,
    rosa: i64,
    gino: i64,
    bea: i64,
}

async fn contact(api: &Running, first: &str, last: &str) -> i64 {
    let (st, v) = json_http(
        api.addr,
        "POST",
        "/v1/crm/contacts",
        &PERSON,
        Some(&json!({"first_name": first, "last_name": last, "user_id": "alice"})),
    )
    .await;
    assert_eq!(st, 200, "{v}");
    v["id"].as_i64().unwrap()
}

async fn world(relations_on: bool) -> W {
    let db = Db::new(true).await;
    let store = db.store();
    store.provision_scope("alice").await.unwrap();
    store.provision_scope("bob").await.unwrap();
    db.admin
        .execute("UPDATE brain_settings SET value = '{\"value\": true}'::jsonb WHERE key = 'pim.enabled'", &[])
        .await
        .unwrap();
    if relations_on {
        db.admin
            .execute("UPDATE brain_settings SET value = '{\"enabled\": true}'::jsonb WHERE key = 'pim.relations'", &[])
            .await
            .unwrap();
    }
    let api = start(store, true, None).await;
    let ego = contact(&api, "Ego", "Test").await;
    db.admin
        .execute("UPDATE pim.person SET kind = 'self' WHERE id = $1", &[&ego])
        .await
        .unwrap();
    let dora = contact(&api, "Dora", "Example").await;
    let rosa = contact(&api, "Rosa", "Example").await;
    let gino = contact(&api, "Gino", "Example").await;
    let bea = contact(&api, "Bea", "Example").await;
    W {
        db,
        api,
        ego,
        dora,
        rosa,
        gino,
        bea,
    }
}

async fn post(w: &W, who: &[(&str, &str)], path: &str, b: Value) -> (u16, Value) {
    json_http(w.api.addr, "POST", path, who, Some(&b)).await
}

async fn get(w: &W, path: &str) -> (u16, Value) {
    json_http(w.api.addr, "GET", path, &PERSON, None).await
}

async fn grandparents(w: &W) {
    for (who, side, g) in [
        (w.dora, "maternal", "f"),
        (w.rosa, "paternal", "f"),
        (w.gino, "paternal", "m"),
    ] {
        let (st, v) = post(w, &PERSON, "/v1/pim/relations", json!({"person_id": who, "other_id": w.ego, "type": "grandparent", "side": side, "term_gender": g})).await;
        assert_eq!(st, 200, "{v}");
        assert_eq!(v["source"], "manual");
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn the_routes_are_off_until_the_setting_is_on() {
    need_pg!();
    let w = world(false).await;
    let (st, v) = get(&w, "/v1/pim/relations").await;
    assert_eq!(
        (st, v["detail"].as_str()),
        (404, Some("pim.relations_disabled"))
    );
    let (st, _) = post(
        &w,
        &PERSON,
        "/v1/pim/relations",
        json!({"person_id": w.dora, "other_id": w.ego, "type": "friend"}),
    )
    .await;
    assert_eq!(st, 404);
    assert_eq!(
        w.db.admin
            .query_one("SELECT count(*) FROM pim.relationship", &[])
            .await
            .unwrap()
            .get::<_, i64>(0),
        0
    );
    // turning it on needs no restart
    w.db.admin.execute("UPDATE brain_settings SET value = '{\"enabled\": true}'::jsonb WHERE key = 'pim.relations'", &[]).await.unwrap();
    assert_eq!(get(&w, "/v1/pim/relations").await.0, 200);
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn add_list_inverse_duplicate_and_side_rules() {
    need_pg!();
    let w = world(true).await;
    grandparents(&w).await;
    // the same fact from the other side, and with another side for the same pair
    let (st, v) = post(
        &w,
        &PERSON,
        "/v1/pim/relations",
        json!({"person_id": w.ego, "other_id": w.dora, "type": "grandchild", "side": "maternal"}),
    )
    .await;
    assert_eq!(
        (st, v["detail"].as_str()),
        (409, Some("pim.relation_exists"))
    );
    let (st, v) = post(
        &w,
        &PERSON,
        "/v1/pim/relations",
        json!({"person_id": w.dora, "other_id": w.ego, "type": "grandparent", "side": "paternal"}),
    )
    .await;
    assert_eq!(
        (st, v["detail"].as_str()),
        (409, Some("pim.relation_side_conflict"))
    );
    // refusals that have no meaning
    for (b, code) in [
        (
            json!({"person_id": w.bea, "other_id": w.bea, "type": "friend"}),
            "pim.relation_to_self",
        ),
        (
            json!({"person_id": w.bea, "other_id": w.ego, "type": "friend", "side": "maternal"}),
            "pim.side_not_allowed",
        ),
        (
            json!({"person_id": w.bea, "other_id": w.ego, "type": "teacher"}),
            "pim.unknown_relation_type",
        ),
        (
            json!({"person_id": w.bea, "other_id": w.ego, "type": "sibling", "term_gender": "f"}),
            "pim.term_not_allowed",
        ),
        (
            json!({"person_id": w.bea, "other_id": w.ego, "type": "friend", "side": "left"}),
            "pim.bad_side",
        ),
    ] {
        let (st, v) = post(&w, &PERSON, "/v1/pim/relations", b).await;
        assert_eq!((st, v["detail"].as_str()), (422, Some(code)));
    }
    // a "child" is written as the parent row, once, and a symmetric one with the smaller id first
    let (st, v) = post(
        &w,
        &PERSON,
        "/v1/pim/relations",
        json!({"person_id": w.ego, "other_id": w.bea, "type": "child"}),
    )
    .await;
    assert_eq!(st, 200);
    assert_eq!(
        (
            v["person_id"].as_i64(),
            v["type"].as_str(),
            v["inverse"].as_str()
        ),
        (Some(w.bea), Some("parent"), Some("child"))
    );
    let (st, _) = post(
        &w,
        &PERSON,
        "/v1/pim/relations",
        json!({"person_id": w.bea, "other_id": w.ego, "type": "parent"}),
    )
    .await;
    assert_eq!(st, 409);
    let (_, v) = post(
        &w,
        &PERSON,
        "/v1/pim/relations",
        json!({"person_id": w.rosa, "other_id": w.dora, "type": "friend"}),
    )
    .await;
    assert!(v["person_id"].as_i64() < v["other_id"].as_i64());
    let (_, list) = get(&w, "/v1/pim/relations").await;
    assert_eq!(list["ego"].as_i64(), Some(w.ego));
    assert_eq!(list["relations"].as_array().unwrap().len(), 5);
    // `kind` carries the code, so the old contract still prints something
    let kinds: i64 =
        w.db.admin
            .query_one(
                "SELECT count(*) FROM pim.relationship WHERE kind = type_code",
                &[],
            )
            .await
            .unwrap()
            .get(0);
    assert_eq!(kinds, 5);
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn call_grandma_asks_and_the_answer_resolves() {
    need_pg!();
    let w = world(true).await;
    grandparents(&w).await;
    let (st, v) = get(&w, "/v1/pim/relations/resolve?q=chiama%20nonna").await;
    assert_eq!(st, 200, "{v}");
    assert_eq!(v["status"], "ask");
    let c = v["candidates"].as_array().unwrap();
    let ids: Vec<i64> = c.iter().map(|x| x["person_id"].as_i64().unwrap()).collect();
    assert_eq!(ids, [w.dora.min(w.rosa), w.dora.max(w.rosa)]);
    let dora = c
        .iter()
        .find(|x| x["person_id"].as_i64() == Some(w.dora))
        .unwrap();
    assert_eq!(
        (
            dora["relation"].as_str(),
            dora["side"].as_str(),
            dora["name"].as_str()
        ),
        (Some("grandparent"), Some("maternal"), Some("Dora Example"))
    );
    // the answer, by name and by side
    let (_, v) = post(
        &w,
        &PERSON,
        "/v1/pim/relations/resolve/choose",
        json!({"answer": "nonna Dora", "choices": ids}),
    )
    .await;
    assert_eq!(
        (v["status"].as_str(), v["person_id"].as_i64()),
        (Some("unique"), Some(w.dora))
    );
    let (_, v) = post(
        &w,
        &PERSON,
        "/v1/pim/relations/resolve/choose",
        json!({"answer": "nonna paterna", "choices": ids}),
    )
    .await;
    assert_eq!(v["person_id"].as_i64(), Some(w.rosa));
    // one grandfather, one answer; English works too
    let (_, v) = get(&w, "/v1/pim/relations/resolve?q=chiama%20nonno").await;
    assert_eq!(v["person_id"].as_i64(), Some(w.gino));
    let (_, v) = get(&w, "/v1/pim/relations/resolve?q=call%20grandma&lang=en").await;
    assert_eq!(v["status"], "ask");
    // nobody
    let (_, v) = get(&w, "/v1/pim/relations/resolve?q=chiama%20zia").await;
    assert_eq!(v["status"], "not_found");
    assert_eq!(
        get(&w, "/v1/pim/relations/resolve?q=nonna&lang=xx").await.0,
        422
    );
    assert_eq!(get(&w, "/v1/pim/relations/resolve").await.0, 422);
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn an_alias_is_a_label_of_mine_and_a_kinship_word_is_refused() {
    need_pg!();
    let w = world(true).await;
    grandparents(&w).await;
    let p = format!("/v1/pim/people/{}/aliases", w.dora);
    let (st, v) = post(
        &w,
        &PERSON,
        &p,
        json!({"alias": "nonna", "kind": "nickname"}),
    )
    .await;
    assert_eq!(
        (st, v["detail"].as_str()),
        (422, Some("pim.alias_reserved"))
    );
    let (st, v) = post(&w, &PERSON, &p, json!({"alias": "  ", "kind": "nickname"})).await;
    assert_eq!((st, v["detail"].as_str()), (422, Some("pim.alias_empty")));
    let (st, v) = post(
        &w,
        &PERSON,
        &p,
        json!({"alias": "Nonna Dodo", "kind": "label"}),
    )
    .await;
    assert_eq!(st, 200, "{v}");
    assert_eq!(v["mine"], true);
    assert_eq!(
        post(
            &w,
            &PERSON,
            &p,
            json!({"alias": "nonna  dodo", "kind": "label"})
        )
        .await
        .0,
        409
    );
    // a label can only be the caller's own
    assert_eq!(
        post(
            &w,
            &PERSON,
            &p,
            json!({"alias": "Zia Mimi", "kind": "label", "mine": false})
        )
        .await
        .0,
        422
    );
    let (_, v) = get(&w, &p).await;
    assert_eq!(v["aliases"].as_array().unwrap().len(), 1);
    // the label answers by itself
    let (_, v) = get(&w, "/v1/pim/relations/resolve?q=nonna%20dodo").await;
    assert_eq!(v["person_id"].as_i64(), Some(w.dora));
    // and shows in the question
    let (_, v) = get(&w, "/v1/pim/relations/resolve?q=nonna").await;
    let dora = v["candidates"]
        .as_array()
        .unwrap()
        .iter()
        .find(|c| c["person_id"].as_i64() == Some(w.dora))
        .unwrap()
        .clone();
    assert_eq!(dora["aliases"], json!(["nonna dodo"]));
    // delete
    let id = {
        let (_, v) = get(&w, &p).await;
        v["aliases"][0]["id"].as_i64().unwrap()
    };
    assert_eq!(
        json_http(
            w.api.addr,
            "DELETE",
            &format!("/v1/pim/aliases/{id}"),
            &PERSON,
            None
        )
        .await
        .0,
        200
    );
    assert_eq!(
        json_http(
            w.api.addr,
            "DELETE",
            &format!("/v1/pim/aliases/{id}"),
            &PERSON,
            None
        )
        .await
        .0,
        404
    );
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn an_agents_relation_is_a_proposal_until_a_person_confirms_it() {
    need_pg!();
    let w = world(true).await;
    let (st, v) = post(&w, &AGENT, "/v1/pim/relations", json!({"person_id": w.dora, "other_id": w.ego, "type": "grandparent", "side": "maternal", "term_gender": "f"})).await;
    assert_eq!((st, v["source"].as_str()), (200, Some("proposed")));
    let id = v["id"].as_i64().unwrap();
    // it shows in the tree, and answers nothing
    let (_, t) = get(&w, &format!("/v1/pim/people/{}/tree", w.ego)).await;
    assert_eq!(t["relations"][0]["is"], "grandparent");
    assert_eq!(t["relations"][0]["source"], "proposed");
    let (_, v) = get(&w, "/v1/pim/relations/resolve?q=nonna").await;
    assert_eq!(v["status"], "not_found");
    // a person confirms it
    let (st, v) = json_http(
        w.api.addr,
        "PATCH",
        &format!("/v1/pim/relations/{id}"),
        &PERSON,
        Some(&json!({})),
    )
    .await;
    assert_eq!((st, v["source"].as_str()), (200, Some("manual")));
    let (_, v) = get(&w, "/v1/pim/relations/resolve?q=nonna").await;
    assert_eq!(v["person_id"].as_i64(), Some(w.dora));
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn change_delete_and_the_tree() {
    need_pg!();
    let w = world(true).await;
    grandparents(&w).await;
    let (_, list) = get(&w, "/v1/pim/relations").await;
    let dora_row = list["relations"]
        .as_array()
        .unwrap()
        .iter()
        .find(|r| r["person_id"].as_i64() == Some(w.dora))
        .unwrap()["id"]
        .as_i64()
        .unwrap();
    // a changed side; a side that makes a second fact the same as another is refused
    let (st, v) = json_http(
        w.api.addr,
        "PATCH",
        &format!("/v1/pim/relations/{dora_row}"),
        &PERSON,
        Some(&json!({"side": "paternal"})),
    )
    .await;
    assert_eq!((st, v["side"].as_str()), (200, Some("paternal")));
    let (_, v) = get(&w, "/v1/pim/relations/resolve?q=nonna%20materna").await;
    assert_eq!(v["status"], "not_found");
    // a type that has no side cannot keep one; clearing it in the same change is allowed
    let (st, v) = json_http(
        w.api.addr,
        "PATCH",
        &format!("/v1/pim/relations/{dora_row}"),
        &PERSON,
        Some(&json!({"type": "friend"})),
    )
    .await;
    assert_eq!(
        (st, v["detail"].as_str()),
        (422, Some("pim.side_not_allowed"))
    );
    let (st, v) = json_http(
        w.api.addr,
        "PATCH",
        &format!("/v1/pim/relations/{dora_row}"),
        &PERSON,
        Some(&json!({"type": "friend", "side": null, "term_gender": null})),
    )
    .await;
    assert_eq!(
        (st, v["type"].as_str(), v["side"].is_null()),
        (200, Some("friend"), true)
    );
    let (_, t) = get(&w, &format!("/v1/pim/people/{}/tree", w.ego)).await;
    let rows = t["relations"].as_array().unwrap();
    assert_eq!(rows.len(), 3);
    assert!(
        rows.iter()
            .any(|r| r["person_id"].as_i64() == Some(w.dora) && r["is"] == "friend")
    );
    // a change that makes this the same fact as another one is refused (Rosa is already the paternal grandmother)
    let gino_row = list["relations"]
        .as_array()
        .unwrap()
        .iter()
        .find(|r| r["person_id"].as_i64() == Some(w.gino))
        .unwrap()["id"]
        .as_i64()
        .unwrap();
    let (st, _) = json_http(
        w.api.addr,
        "PATCH",
        &format!("/v1/pim/relations/{gino_row}"),
        &PERSON,
        Some(&json!({"side": "maternal"})),
    )
    .await;
    assert_eq!(
        st, 200,
        "a different person with a different side is a different fact"
    );
    // delete, then it is gone
    assert_eq!(
        json_http(
            w.api.addr,
            "DELETE",
            &format!("/v1/pim/relations/{dora_row}"),
            &PERSON,
            None
        )
        .await
        .0,
        200
    );
    assert_eq!(
        json_http(
            w.api.addr,
            "DELETE",
            &format!("/v1/pim/relations/{dora_row}"),
            &PERSON,
            None
        )
        .await
        .0,
        404
    );
    assert_eq!(
        json_http(
            w.api.addr,
            "PATCH",
            &format!("/v1/pim/relations/{dora_row}"),
            &PERSON,
            Some(&json!({}))
        )
        .await
        .0,
        404
    );
    let (_, t) = get(&w, &format!("/v1/pim/people/{}/tree", w.ego)).await;
    assert_eq!(t["relations"].as_array().unwrap().len(), 2);
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_pair_an_import_wrote_both_ways_is_one_edge_and_goes_in_one_delete() {
    need_pg!();
    let w = world(true).await;
    // what an importer leaves: both readings of one pair, typed
    for (a, b, t) in [
        (w.dora, w.ego, "grandparent"),
        (w.ego, w.dora, "grandchild"),
    ] {
        w.db.admin
            .execute(
                "INSERT INTO pim.relationship (person_id, other_id, kind, type_code, source) VALUES ($1, $2, $3, $3, 'import')",
                &[&a, &b, &t],
            )
            .await
            .unwrap();
    }
    let (_, list) = get(&w, "/v1/pim/relations").await;
    assert_eq!(list["relations"].as_array().unwrap().len(), 1);
    let id = list["relations"][0]["id"].as_i64().unwrap();
    let (st, v) = json_http(
        w.api.addr,
        "DELETE",
        &format!("/v1/pim/relations/{id}"),
        &PERSON,
        None,
    )
    .await;
    assert_eq!((st, v["deleted"].as_i64()), (200, Some(2)));
    assert_eq!(
        w.db.admin
            .query_one("SELECT count(*) FROM pim.relationship", &[])
            .await
            .unwrap()
            .get::<_, i64>(0),
        0
    );
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_person_never_reaches_another_scope_and_a_write_is_mirrored() {
    need_pg!();
    let w = world(true).await;
    // somebody in another scope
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
    let (st, _) = post(
        &w,
        &PERSON,
        "/v1/pim/relations",
        json!({"person_id": bob, "other_id": w.ego, "type": "friend"}),
    )
    .await;
    assert_eq!(st, 404);
    let (st, v) = json_http(
        w.api.addr,
        "GET",
        "/v1/pim/relations?user_id=bob",
        &PERSON,
        None,
    )
    .await;
    assert_eq!(
        (st, v["detail"].as_str()),
        (403, Some("pim.scope_not_allowed"))
    );
    // no self person, no kinship
    let (st, v) = json_http(
        w.api.addr,
        "GET",
        "/v1/pim/relations/resolve?q=nonna",
        &[("x-eri-person", "bob"), ("x-eri-via", "oidc")],
        None,
    )
    .await;
    assert_eq!(st, 409, "{v}");
    // nothing about the pair leaks through the tree of a person that is not in the scope
    let (st, _) = get(&w, &format!("/v1/pim/people/{bob}/tree")).await;
    assert_eq!(st, 404);
    let before = w
        .api
        .app
        .mirror
        .brain_writes
        .load(std::sync::atomic::Ordering::SeqCst);
    let (st, _) = post(
        &w,
        &PERSON,
        "/v1/pim/relations",
        json!({"person_id": w.bea, "other_id": w.ego, "type": "friend"}),
    )
    .await;
    assert_eq!(st, 200);
    assert!(
        w.api
            .app
            .mirror
            .brain_writes
            .load(std::sync::atomic::Ordering::SeqCst)
            > before,
        "the plain files must follow"
    );
    w.db.drop().await;
}

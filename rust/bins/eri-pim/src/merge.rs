// SPDX-License-Identifier: MPL-2.0
//! `POST /v1/pim/people/merge`: two cards of one person become one (roadmap, "Merging two people").
//!
//! * Behind the service flag and `pim.relations` (the merge re-points the tree, the aliases and the rest of that phase's data); off
//!   answers `404 pim.relations_disabled`.
//! * **A preview by default.** Without `confirm: true` the whole merge runs and is rolled back, and the answer says what a real one
//!   would move and what it would drop (`dry_run: true`). `confirm: true` does it, once, in one transaction.
//! * A person's act: an agent, a service or an impersonation gets `403 pim.person_required`; a work space is refused. Both people must be
//!   live people of the caller's scope; the account's own person and the members of a shared scope can be the survivor, never the
//!   merged one (`409 pim.merge_protected`).
//! * Nothing is logged but counts, and no name is echoed.

use crate::relations::{body_json, int, is_person, s};
use crate::{Actor, App, Verified, detail, ok};
use axum::Router;
use axum::body::Bytes;
use axum::extract::{Extension, State};
use axum::http::HeaderValue;
use axum::response::Response;
use axum::routing::post;
use eri_pim_store::merge::{MergeError, MergeReport};
use serde_json::{Value, json};

pub fn routes() -> Router<App> {
    Router::new().route("/v1/pim/people/merge", post(merge))
}

fn coded(status: u16, msg: &str, code: &str) -> Response {
    let mut r = detail(status, msg);
    if let Ok(v) = HeaderValue::from_str(code) {
        r.headers_mut().insert("x-error-code", v);
    }
    r
}

pub fn report_json(r: &MergeReport, dry_run: bool) -> Value {
    json!({
        "dry_run": dry_run, "merged": !dry_run, "winner_id": r.winner, "loser_id": r.loser,
        "moved": {"notes": r.moved_notes, "interactions": r.moved_interactions, "commitments": r.moved_commitments,
                  "reminders": r.moved_reminders, "tags": r.moved_tags, "special_dates": r.moved_special_dates,
                  "aliases": r.moved_aliases, "relations": r.moved_relations, "photo_links": r.moved_photo_links,
                  "event_links": r.moved_event_links},
        "dropped": {"interactions": r.dropped_interactions, "tags": r.dropped_tags, "special_dates": r.dropped_special_dates,
                    "aliases": r.dropped_aliases, "relations": r.dropped_relations, "loop_relations": r.loop_relations,
                    "photo_links": r.dropped_photo_links, "event_links": r.dropped_event_links},
        "name_alias_added": r.name_alias_added,
        "card": {"deleted": r.cards_deleted, "moved": r.cards_moved, "emails_added": r.emails_added, "phones_added": r.phones_added,
                 "redirects": r.redirects},
        "undo": {"supported": false},
    })
}

async fn merge(State(app): State<App>, h: Extension<Verified>, body: Bytes) -> Response {
    let m = match body_json(&body) {
        Ok(m) => m,
        Err(r) => return r,
    };
    if !app.enabled {
        return detail(404, "pim.disabled");
    }
    let Ok(act) = &h.0.0 else {
        return detail(403, "pim.actor_required");
    };
    let act: Actor = act.clone();
    if act.in_space {
        return detail(403, "pim.space_not_allowed");
    }
    match app.store.relations_enabled().await {
        Ok(true) => {}
        Ok(false) => return detail(404, "pim.relations_disabled"),
        Err(_) => return detail(500, "pim.database"),
    }
    let u = s(&m, "user_id").unwrap_or_default().trim().to_lowercase();
    let scope = if u.is_empty() { act.default_scope() } else { u };
    if !act.can_use(&scope) {
        return detail(403, "pim.scope_not_allowed");
    }
    // who a person is, is for a person to say
    if !is_person(&act) {
        return detail(403, "pim.person_required");
    }
    match app.store.default_book(&scope).await {
        Ok(Some(_)) => {}
        Ok(None) => return detail(503, "pim.scope_not_provisioned"),
        Err(_) => return detail(500, "pim.database"),
    }
    let (Some(winner), Some(loser)) = (int(&m, "winner_id"), int(&m, "loser_id")) else {
        return detail(422, "winner_id and loser_id are required");
    };
    let confirm = match m.get("confirm") {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        Some(_) => return detail(422, "confirm must be true or false"),
    };
    let who = format!("api:{scope}");
    match app
        .store
        .merge_people(&scope, winner, loser, confirm, &who)
        .await
    {
        Ok(r) => {
            if confirm {
                app.mirror.touch();
            }
            ok(report_json(&r, !confirm))
        }
        Err(MergeError::NotFound) => coded(404, "not found", "pim.person_not_found"),
        Err(MergeError::SamePerson) => coded(
            422,
            "winner_id and loser_id are the same person",
            "pim.merge_same_person",
        ),
        Err(MergeError::Protected) => coded(
            409,
            "this person cannot be merged into another",
            "pim.merge_protected",
        ),
        Err(MergeError::Store(_)) => detail(500, "pim.database"),
    }
}

// SPDX-License-Identifier: MPL-2.0
//! `/v1/pim/...` the link to a person of the photo service, and the days of photos together (roadmap phase C4).
//!
//! * Behind two switches: the service flag and `pim.photos` of `brain_settings` (off by default, read on every request). Off answers
//!   `404 pim.photos_disabled`.
//! * **Only the link is kept**: the id of the person inside the photo service's account, and the *count* of photos a day. No photo,
//!   thumbnail, face data, asset id or caption ever reaches this service. It does not talk to the photo service at all: reading it
//!   (its address and key are the connector's, in the Python side) is eri-brain-api's job, read-only.
//! * Linking is a person's act (an agent gets `403 pim.person_required`): who a face belongs to is not for a model to decide.
//! * The days are the heatmap's `photo` rows. A photo-source interaction stays a timeline pointer and does not count (phase C2); these
//!   days are the only way a photo counts.
//! * Everything is scoped to the person's `owner_scope`; a caller in a work space is refused outright. Nothing here logs a request
//!   value, and no error echoes one.

use crate::relations::{body_json, db, is_person, one, pairs, s};
use crate::{Actor, App, Verified, detail, ok};
use axum::Router;
use axum::body::Bytes;
use axum::extract::{Extension, Path, RawQuery, State};
use axum::response::Response;
use axum::routing::{delete, get};
use chrono::NaiveDate;
use eri_pim_store::photos::{LinkRow, Linked};
use serde_json::{Value, json};

/// The photo services a link can name.
pub const PROVIDERS: [&str; 1] = ["immich"];
const MAX_DAYS: usize = 4000;
const MAX_COUNT: i64 = 100_000;

pub fn routes() -> Router<App> {
    Router::new()
        .route(
            "/v1/pim/people/{id}/photo-links",
            get(links_of).post(link_add),
        )
        .route("/v1/pim/photo-links", get(links_all))
        .route("/v1/pim/photo-links/{id}", delete(link_remove))
        .route(
            "/v1/pim/people/{id}/photo-days",
            axum::routing::put(days_set),
        )
}

type R<T> = Result<T, Response>;

struct Ctx {
    scope: String,
    person: bool,
}

async fn open(app: &App, h: &Extension<Verified>, user_id: &str) -> R<Ctx> {
    if !app.enabled {
        return Err(detail(404, "pim.disabled"));
    }
    let Ok(act) = &h.0.0 else {
        return Err(detail(403, "pim.actor_required"));
    };
    let act: Actor = act.clone();
    // who is in whose photos is about other people: a work space never sees it
    if act.in_space {
        return Err(detail(403, "pim.space_not_allowed"));
    }
    match app.store.photos_enabled().await {
        Ok(true) => {}
        Ok(false) => return Err(detail(404, "pim.photos_disabled")),
        Err(_) => return Err(detail(500, "pim.database")),
    }
    let u = user_id.trim().to_lowercase();
    let scope = if u.is_empty() { act.default_scope() } else { u };
    if !act.can_use(&scope) {
        return Err(detail(403, "pim.scope_not_allowed"));
    }
    match app.store.default_book(&scope).await {
        Ok(Some(_)) => {}
        Ok(None) => return Err(detail(503, "pim.scope_not_provisioned")),
        Err(_) => return Err(detail(500, "pim.database")),
    }
    Ok(Ctx {
        scope,
        person: is_person(&act),
    })
}

async fn in_scope(app: &App, c: &Ctx, person: i64) -> R<()> {
    match app.store.person_in_scope(&c.scope, person).await {
        Ok(true) => Ok(()),
        Ok(false) => Err(detail(404, "not found")),
        Err(e) => Err(db(e)),
    }
}

fn link_json(l: &LinkRow) -> Value {
    json!({"id": l.id, "person_id": l.person_id, "provider": l.provider, "provider_account": l.provider_account,
           "provider_person_id": l.provider_person_id, "linked_by": l.linked_by, "created_at": l.created_at})
}

/// An id of the photo service or of its account: short, no spaces, no path characters (it ends up in a URL on the other side).
fn id_ok(x: &str) -> bool {
    (1..=64).contains(&x.len())
        && x.chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '-' | '_' | '.'))
}

async fn links_of(
    State(app): State<App>,
    h: Extension<Verified>,
    Path(person): Path<i64>,
    RawQuery(q): RawQuery,
) -> Response {
    let p = pairs(q);
    let c = match open(&app, &h, one(&p, "user_id").unwrap_or("")).await {
        Ok(c) => c,
        Err(r) => return r,
    };
    if let Err(r) = in_scope(&app, &c, person).await {
        return r;
    }
    match app.store.photo_links(&c.scope, Some(person), None).await {
        Ok(rows) => ok(
            json!({"person_id": person, "links": rows.iter().map(link_json).collect::<Vec<_>>()}),
        ),
        Err(e) => db(e),
    }
}

async fn links_all(
    State(app): State<App>,
    h: Extension<Verified>,
    RawQuery(q): RawQuery,
) -> Response {
    let p = pairs(q);
    let c = match open(&app, &h, one(&p, "user_id").unwrap_or("")).await {
        Ok(c) => c,
        Err(r) => return r,
    };
    let pp = one(&p, "provider_person_id").filter(|v| !v.is_empty());
    if pp.is_some_and(|v| !id_ok(v)) {
        return detail(422, "pim.bad_photo_id");
    }
    match app.store.photo_links(&c.scope, None, pp).await {
        Ok(rows) => ok(json!({"links": rows.iter().map(link_json).collect::<Vec<_>>()})),
        Err(e) => db(e),
    }
}

async fn link_add(
    State(app): State<App>,
    h: Extension<Verified>,
    Path(person): Path<i64>,
    body: Bytes,
) -> Response {
    let m = match body_json(&body) {
        Ok(m) => m,
        Err(r) => return r,
    };
    let c = match open(&app, &h, &s(&m, "user_id").unwrap_or_default()).await {
        Ok(c) => c,
        Err(r) => return r,
    };
    if !c.person {
        return detail(403, "pim.person_required");
    }
    if let Err(r) = in_scope(&app, &c, person).await {
        return r;
    }
    let provider = s(&m, "provider").unwrap_or_else(|| PROVIDERS[0].to_string());
    let account = s(&m, "provider_account").unwrap_or_else(|| c.scope.clone());
    let Some(pp) = s(&m, "provider_person_id") else {
        return detail(422, "pim.bad_photo_id");
    };
    if !PROVIDERS.contains(&provider.as_str()) {
        return detail(422, "pim.bad_provider");
    }
    if !id_ok(&pp) || !id_ok(&account) {
        return detail(422, "pim.bad_photo_id");
    }
    match app
        .store
        .add_photo_link(&c.scope, person, &provider, &account, &pp, "person")
        .await
    {
        Ok(Linked::Created(l)) => {
            app.mirror.touch();
            ok(json!({"created": true, "link": link_json(&l)}))
        }
        Ok(Linked::Exists(l)) => ok(json!({"created": false, "link": link_json(&l)})),
        Ok(Linked::Taken) => detail(409, "pim.photo_person_taken"),
        Err(e) => db(e),
    }
}

async fn link_remove(
    State(app): State<App>,
    h: Extension<Verified>,
    Path(id): Path<i64>,
    RawQuery(q): RawQuery,
) -> Response {
    let p = pairs(q);
    let c = match open(&app, &h, one(&p, "user_id").unwrap_or("")).await {
        Ok(c) => c,
        Err(r) => return r,
    };
    if !c.person {
        return detail(403, "pim.person_required");
    }
    match app.store.remove_photo_link(&c.scope, id).await {
        Ok(true) => {
            app.mirror.touch();
            ok(json!({"deleted": 1}))
        }
        Ok(false) => detail(404, "not found"),
        Err(e) => db(e),
    }
}

/// `{days: [{day: "YYYY-MM-DD", n: 3}, ...]}`: replaces the person's photo days with what the photo service says (counts only).
async fn days_set(
    State(app): State<App>,
    h: Extension<Verified>,
    Path(person): Path<i64>,
    body: Bytes,
) -> Response {
    let m = match body_json(&body) {
        Ok(m) => m,
        Err(r) => return r,
    };
    let c = match open(&app, &h, &s(&m, "user_id").unwrap_or_default()).await {
        Ok(c) => c,
        Err(r) => return r,
    };
    if let Err(r) = in_scope(&app, &c, person).await {
        return r;
    }
    let Some(list) = m.get("days").and_then(Value::as_array) else {
        return detail(422, "pim.bad_field");
    };
    if list.len() > MAX_DAYS {
        return detail(422, "pim.too_many_days");
    }
    let mut days: Vec<(String, i32)> = Vec::with_capacity(list.len());
    for d in list {
        let (Some(day), Some(n)) = (
            d.get("day").and_then(Value::as_str),
            d.get("n").and_then(Value::as_i64),
        ) else {
            return detail(422, "pim.bad_field");
        };
        let Ok(day) = NaiveDate::parse_from_str(day, "%Y-%m-%d") else {
            return detail(422, "pim.bad_date");
        };
        if !(0..=MAX_COUNT).contains(&n) {
            return detail(422, "pim.bad_field");
        }
        days.push((day.format("%Y-%m-%d").to_string(), n as i32));
    }
    days.sort();
    days.dedup_by(|a, b| a.0 == b.0);
    // a day of photos means a link to the photo service: without one there is nothing it could have come from
    match app.store.photo_links(&c.scope, Some(person), None).await {
        Ok(l) if l.is_empty() => return detail(409, "pim.no_photo_link"),
        Ok(_) => {}
        Err(e) => return db(e),
    }
    match app.store.set_photo_days(person, &days).await {
        Ok(()) => {
            ok(json!({"person_id": person, "days": days.iter().filter(|(_, n)| *n > 0).count()}))
        }
        Err(e) => db(e),
    }
}

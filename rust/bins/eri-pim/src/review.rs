// SPDX-License-Identifier: MPL-2.0
//! `/v1/pim/note-review` and `/v1/pim/import-review`: a person settles what an import left to review.
//!
//! * **Notes.** An imported note without a fact marker is `to_review`: withheld from the RAG and the assistant until a person
//!   says what it is. `POST /v1/pim/note-review` with `action: confirm | keep_private` sets it `ordinary` or `sensitive`: one note,
//!   a list of notes, one person's notes (`person_id`) or all of the person's (`all: true`).
//! * **A preview first.** `dry_run: true` answers the count and writes nothing. A real action may carry `expect_count` (the count
//!   the person was shown): a different count writes nothing and answers `409 pim.review_count_changed`.
//! * **Import review items.** `crm_only_contact` means "this CRM contact had no card, one was made from its fields": looking at the
//!   card settles it. `POST /v1/pim/import-review/dismiss` marks them resolved (one person's or all), same preview/expect contract.
//! * **A person's act, in the personal space, on their own data.** An agent, a service, an impersonation or a work space gets
//!   `403` (`pim.person_required`, `pim.space_not_allowed`); another scope is `403 pim.scope_not_allowed`. Reads of the notes
//!   are person-only too: they are exactly what the assistant must not see.
//! * Each action writes one `pim.review_audit` row (ids and counts) in the same transaction; nothing logs a text or a name.

use crate::contact::read_card;
use crate::relations::{body_json, db, int, is_person, one, pairs, s};
use crate::{App, Verified, detail, ok};
use axum::Router;
use axum::body::Bytes;
use axum::extract::{Extension, RawQuery, State};
use axum::response::Response;
use axum::routing::{get, post};
use eri_pim_store::note_review::{Outcome, ReviewError, Selector};
use serde_json::{Map, Value, json};

/// Most notes one request may name by id (a bulk action uses `person_id` or `all`).
const MAX_IDS: usize = 500;
const PAGE_MAX: i64 = 200;
/// The one import review code a person can dismiss here.
const DISMISSABLE: [&str; 1] = ["crm_only_contact"];

pub fn routes() -> Router<App> {
    Router::new()
        .route("/v1/pim/note-review", get(summary).post(act))
        .route("/v1/pim/note-review/notes", get(notes))
        .route("/v1/pim/import-review/dismiss", post(dismiss))
}

type R<T> = Result<T, Response>;

/// The gate of every route here: flag, a person, personal space, own scope. Returns `(scope, actor tag)`.
async fn open(app: &App, h: &Extension<Verified>, user_id: &str) -> R<(String, String)> {
    if !app.enabled {
        return Err(detail(404, "pim.disabled"));
    }
    let Ok(act) = &h.0.0 else {
        return Err(detail(403, "pim.actor_required"));
    };
    if !is_person(act) {
        return Err(detail(403, "pim.person_required"));
    }
    if act.in_space {
        return Err(detail(403, "pim.space_not_allowed"));
    }
    let u = user_id.trim().to_lowercase();
    let scope = if u.is_empty() { act.default_scope() } else { u };
    if scope != act.person || !act.can_use(&scope) {
        return Err(detail(403, "pim.scope_not_allowed"));
    }
    match app.store.default_book(&scope).await {
        Ok(Some(_)) => Ok((scope.clone(), format!("api:{scope}"))),
        Ok(None) => Err(detail(503, "pim.scope_not_provisioned")),
        Err(_) => Err(detail(500, "pim.database")),
    }
}

fn name_of(raw: Option<&[u8]>) -> String {
    raw.map(|r| read_card(r).complete_name())
        .unwrap_or_default()
}

fn review_err(e: ReviewError) -> Response {
    match e {
        ReviewError::CountChanged { .. } => {
            let mut r = detail(409, "pim.review_count_changed");
            if let Ok(v) = axum::http::HeaderValue::from_str("pim.review_count_changed") {
                r.headers_mut().insert("x-error-code", v);
            }
            r
        }
        ReviewError::Store(e) => db(e),
    }
}

fn flag(m: &Map<String, Value>, k: &str) -> R<bool> {
    match m.get(k) {
        None | Some(Value::Null) => Ok(false),
        Some(Value::Bool(b)) => Ok(*b),
        Some(_) => Err(detail(422, &format!("{k} must be true or false"))),
    }
}

fn expect(m: &Map<String, Value>) -> R<Option<i64>> {
    match m.get("expect_count") {
        None | Some(Value::Null) => Ok(None),
        Some(v) => v
            .as_i64()
            .filter(|n| *n >= 0)
            .map(Some)
            .ok_or_else(|| detail(422, "expect_count must be a non-negative integer")),
    }
}

fn outcome(o: &Outcome, dry: bool) -> Value {
    json!({"dry_run": dry, "count": o.count, "skipped": o.skipped, "applied": o.applied})
}

/// `GET /v1/pim/note-review`: how much waits. People are listed with the count of their notes (ids and names, never a text).
async fn summary(
    State(app): State<App>,
    h: Extension<Verified>,
    RawQuery(q): RawQuery,
) -> Response {
    let p = pairs(q);
    let (scope, _) = match open(&app, &h, one(&p, "user_id").unwrap_or("")).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let (total, per) = match app.store.review_note_counts(&scope).await {
        Ok(v) => v,
        Err(e) => return db(e),
    };
    let imports = match app.store.import_review_counts(&scope).await {
        Ok(v) => v,
        Err(e) => return db(e),
    };
    let mut people = Vec::new();
    for (pid, n) in per.iter().take(500) {
        let name = match app.store.person(&scope, *pid).await {
            Ok(Some(v)) => name_of(v.card_raw.as_deref()),
            _ => String::new(),
        };
        people.push(json!({"person_id": pid, "name": name, "count": n}));
    }
    ok(json!({
        "notes_to_review": total,
        "people": people,
        "people_total": per.len(),
        "import_reviews": imports.iter().map(|(c, n)| json!({"code": c, "count": n, "dismissable": DISMISSABLE.contains(&c.as_str())})).collect::<Vec<_>>(),
    }))
}

/// `GET /v1/pim/note-review/notes?person_id=&limit=&offset=`: the notes to read before deciding (the text: person-only).
async fn notes(State(app): State<App>, h: Extension<Verified>, RawQuery(q): RawQuery) -> Response {
    let p = pairs(q);
    let (scope, _) = match open(&app, &h, one(&p, "user_id").unwrap_or("")).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let person = match one(&p, "person_id").filter(|v| !v.is_empty()) {
        None => None,
        Some(v) => match v.parse::<i64>() {
            Ok(n) => Some(n),
            Err(_) => return detail(422, "person_id must be a number"),
        },
    };
    let num = |k: &str, d: i64| one(&p, k).and_then(|v| v.parse::<i64>().ok()).unwrap_or(d);
    let limit = num("limit", 50).clamp(1, PAGE_MAX);
    let offset = num("offset", 0).max(0);
    let rows = match app
        .store
        .review_notes(&scope, person, limit + 1, offset)
        .await
    {
        Ok(v) => v,
        Err(e) => return db(e),
    };
    let more = rows.len() as i64 > limit;
    let mut out = Vec::new();
    let mut names: std::collections::HashMap<i64, String> = std::collections::HashMap::new();
    for n in rows.into_iter().take(limit as usize) {
        if let std::collections::hash_map::Entry::Vacant(e) = names.entry(n.person_id) {
            let nm = match app.store.person(&scope, n.person_id).await {
                Ok(Some(v)) => name_of(v.card_raw.as_deref()),
                _ => String::new(),
            };
            e.insert(nm);
        }
        out.push(json!({"id": n.id, "person_id": n.person_id, "person_name": names[&n.person_id], "body": n.body, "created_at": n.created_at}));
    }
    let imports = match person {
        Some(pid) => match app.store.import_reviews_of(&scope, pid).await {
            Ok(v) => v.iter().map(|r| json!({"id": r.id, "code": r.code, "dismissable": DISMISSABLE.contains(&r.code.as_str())})).collect(),
            Err(e) => return db(e),
        },
        None => vec![],
    };
    ok(json!({"notes": out, "more": more, "import_reviews": imports}))
}

/// The selector of a request: exactly one of `note_ids`, `person_id`, `all: true`.
fn selector(m: &Map<String, Value>) -> R<Selector> {
    let ids = m.get("note_ids");
    let person = int(m, "person_id");
    let all = flag(m, "all")?;
    let picked = usize::from(ids.is_some_and(|v| !v.is_null()))
        + usize::from(person.is_some())
        + usize::from(all);
    if picked != 1 {
        return Err(detail(422, "pim.review_one_selector"));
    }
    if let Some(v) = ids.filter(|v| !v.is_null()) {
        let arr = v
            .as_array()
            .ok_or_else(|| detail(422, "note_ids must be a list"))?;
        if arr.is_empty() || arr.len() > MAX_IDS {
            return Err(detail(422, "pim.review_ids_limit"));
        }
        let ids: Option<Vec<i64>> = arr.iter().map(Value::as_i64).collect();
        return ids
            .map(Selector::Ids)
            .ok_or_else(|| detail(422, "note_ids must be numbers"));
    }
    Ok(match person {
        Some(p) => Selector::Person(p),
        None => Selector::All,
    })
}

/// `POST /v1/pim/note-review` `{action, note_ids | person_id | all, dry_run?, expect_count?, user_id?}`.
async fn act(State(app): State<App>, h: Extension<Verified>, body: Bytes) -> Response {
    let m = match body_json(&body) {
        Ok(m) => m,
        Err(r) => return r,
    };
    let (scope, who) = match open(&app, &h, &s(&m, "user_id").unwrap_or_default()).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let to = match s(&m, "action").as_deref() {
        Some("confirm") => "ordinary",
        Some("keep_private") => "sensitive",
        _ => return detail(422, "pim.review_bad_action"),
    };
    let sel = match selector(&m) {
        Ok(v) => v,
        Err(r) => return r,
    };
    let dry = match flag(&m, "dry_run") {
        Ok(v) => v,
        Err(r) => return r,
    };
    let exp = match expect(&m) {
        Ok(v) => v,
        Err(r) => return r,
    };
    if let Selector::Person(pid) = &sel {
        match app.store.person(&scope, *pid).await {
            Ok(Some(_)) => {}
            Ok(None) => return detail(404, "contact not found"),
            Err(e) => return db(e),
        }
    }
    match app
        .store
        .review_set_notes(&scope, &sel, to, !dry, exp, &who)
        .await
    {
        Ok(o) => {
            if o.applied {
                app.mirror.touch();
            }
            ok(outcome(&o, dry))
        }
        Err(e) => review_err(e),
    }
}

/// `POST /v1/pim/import-review/dismiss` `{code, person_id?, dry_run?, expect_count?, user_id?}`.
async fn dismiss(State(app): State<App>, h: Extension<Verified>, body: Bytes) -> Response {
    let m = match body_json(&body) {
        Ok(m) => m,
        Err(r) => return r,
    };
    let (scope, who) = match open(&app, &h, &s(&m, "user_id").unwrap_or_default()).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let code = s(&m, "code").unwrap_or_default();
    if !DISMISSABLE.contains(&code.as_str()) {
        return detail(422, "pim.review_bad_code");
    }
    let dry = match flag(&m, "dry_run") {
        Ok(v) => v,
        Err(r) => return r,
    };
    let exp = match expect(&m) {
        Ok(v) => v,
        Err(r) => return r,
    };
    match app
        .store
        .review_dismiss_imports(&scope, &code, int(&m, "person_id"), !dry, exp, &who)
        .await
    {
        Ok(o) => ok(outcome(&o, dry)),
        Err(e) => review_err(e),
    }
}

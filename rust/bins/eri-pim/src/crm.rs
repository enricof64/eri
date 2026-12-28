// SPDX-License-Identifier: MPL-2.0
//! `/v1/crm/*`: the contract of docs/dev/eri-pim-contract.md section 3.1, served from schema `pim`.
//!
//! What differs from the routes it replaces is listed in `DEVIATIONS.md` next to this crate; anything else is a bug.

use crate::contact::{self, Contact, Edit, native, read_card};
use crate::contacts_export::{self, Entry};
use crate::contacts_import::{self, Existing};
use crate::{Actor, App, Verified, detail, ok};
use axum::Router;
use axum::body::Bytes;
use axum::extract::{DefaultBodyLimit, Extension, Path, RawQuery, State};
use axum::response::Response;
use axum::routing::{delete, get, patch, post};
use chrono::{Datelike, Duration, Months, NaiveDate};
use eri_pim_core::facts;
use eri_pim_store::StoreError;
use eri_pim_store::people::PersonView;
use percent_encoding::percent_decode_str;
use serde_json::{Map, Value, json};

const BIRTHDAY_TAG: &str = "notifica-compleanno";

pub fn routes() -> Router<App> {
    Router::new()
        .route("/v1/crm/contacts", get(list_contacts).post(create_contact))
        .route(
            "/v1/crm/contacts/{id}",
            get(get_contact).patch(update_contact),
        )
        .route(
            "/v1/crm/contacts/{id}/birthday-notify",
            post(birthday_notify),
        )
        .route("/v1/crm/notes", post(add_note))
        .route("/v1/crm/notes/{id}", patch(patch_note).delete(delete_note))
        .route("/v1/crm/activities", post(add_activity))
        .route("/v1/crm/activities/{id}", delete(delete_activity))
        .route("/v1/crm/phone-index", get(phone_index))
        .route("/v1/crm/contacts-export", get(contacts_export))
        .route(
            "/v1/crm/contacts-import",
            post(contacts_import).layer(DefaultBodyLimit::max(16 << 20)),
        )
        .route("/v1/crm/birthdays-today", get(birthdays_today))
        .route("/v1/crm/reminders", post(add_reminder).get(list_reminders))
}

pub(crate) type R<T> = Result<T, Response>;

fn pairs(q: Option<String>) -> Vec<(String, String)> {
    q.unwrap_or_default()
        .split('&')
        .filter(|s| !s.is_empty())
        .map(|kv| {
            let (k, v) = kv.split_once('=').unwrap_or((kv, ""));
            let dec = |s: &str| {
                percent_decode_str(&s.replace('+', " "))
                    .decode_utf8_lossy()
                    .into_owned()
            };
            (dec(k), dec(v))
        })
        .collect()
}

fn one<'a>(p: &'a [(String, String)], k: &str) -> Option<&'a str> {
    p.iter().find(|(a, _)| a == k).map(|(_, v)| v.as_str())
}

pub(crate) fn body_json(b: &Bytes) -> R<Map<String, Value>> {
    match serde_json::from_slice::<Value>(b) {
        Ok(Value::Object(m)) => Ok(m),
        _ => Err(detail(422, "the body must be a JSON object")),
    }
}

pub(crate) fn s(m: &Map<String, Value>, k: &str) -> Option<String> {
    m.get(k).and_then(|v| v.as_str()).map(String::from)
}

/// Gate: flag, caller, scope, and "this scope has a contacts service".
pub(crate) async fn open(app: &App, h: &Extension<Verified>, user_id: &str) -> R<(Actor, String)> {
    if !app.enabled {
        return Err(detail(404, "pim.disabled"));
    }
    let Ok(act) = &h.0.0 else {
        return Err(detail(403, "pim.actor_required"));
    };
    let act = act.clone();
    let u = user_id.trim().to_lowercase();
    let scope = if u.is_empty() { act.default_scope() } else { u };
    // a person's services are the person's own, or a shared group's they belong to: what the Brain's guard says
    if !act.can_use(&scope) {
        return Err(detail(403, "pim.scope_not_allowed"));
    }
    match app.store.default_book(&scope).await {
        Ok(Some(_)) => Ok((act, scope)),
        Ok(None) => Err(detail(
            503,
            &format!("CRM not configured for profile '{scope}'"),
        )),
        Err(_) => Err(detail(500, "pim.database")),
    }
}

pub(crate) fn db(e: StoreError) -> Response {
    match e {
        StoreError::NotFound => detail(404, "contact not found"),
        _ => detail(500, "pim.database"),
    }
}

/// Sensitive notes leave only to the person themself, in the personal space, when they ask for them.
fn sensitive_ok(act: &Actor, scope: &str, include: bool) -> bool {
    include && !act.in_space && scope == act.person
}

fn today(app: &App) -> NaiveDate {
    (app.clock)()
}

async fn everyone(app: &App, scope: &str) -> R<Vec<(PersonView, Contact)>> {
    let people = app.store.people(scope).await.map_err(db)?;
    Ok(people
        .into_iter()
        .map(|p| {
            let c = p.card_raw.as_deref().map(read_card).unwrap_or_default();
            (p, c)
        })
        .collect())
}

fn slim(p: &PersonView, c: &Contact) -> Value {
    json!({"id": p.id, "name": c.complete_name(), "complete_name": c.complete_name(),
           "first_name": c.first, "last_name": opt(&c.last), "nickname": opt(&c.nickname), "is_self": p.kind == "self",
           "job": opt(&c.job), "company": opt(&c.company),
           "description": opt(&p.description), "last_updated": p.updated_at})
}

fn opt(s: &str) -> Value {
    if s.is_empty() {
        Value::Null
    } else {
        Value::String(s.to_string())
    }
}

// ── contacts ─────────────────────────────────────────────────────────────────────

async fn list_contacts(
    State(app): State<App>,
    h: Extension<Verified>,
    RawQuery(q): RawQuery,
) -> Response {
    let p = pairs(q);
    let (_, scope) = match open(&app, &h, one(&p, "user_id").unwrap_or("")).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let all = match everyone(&app, &scope).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let query = one(&p, "query").unwrap_or("").to_lowercase();
    let limit: usize = one(&p, "limit").and_then(|v| v.parse().ok()).unwrap_or(0);
    let hits: Vec<&(PersonView, Contact)> = all
        .iter()
        .filter(|(_, c)| query.is_empty() || c.complete_name().to_lowercase().contains(&query))
        .collect();
    let total = hits.len();
    let take = if !query.is_empty() {
        if limit > 0 { limit.min(100) } else { 100 }
    } else if limit > 0 {
        limit.min(100)
    } else {
        usize::MAX
    };
    ok(
        json!({"contacts": hits.iter().take(take).map(|(p, c)| slim(p, c)).collect::<Vec<_>>(), "total": total}),
    )
}

async fn relationships_of(app: &App, scope: &str, person: i64) -> Value {
    let rels = app.store.relations(scope, person).await.unwrap_or_default();
    let mut out = Map::new();
    for r in rels {
        let name = match app.store.person(scope, r.other_id).await {
            Ok(Some(p)) => p
                .card_raw
                .as_deref()
                .map(read_card)
                .unwrap_or_default()
                .plain_name(),
            _ => String::new(),
        };
        let e = out
            .entry(r.kind.clone())
            .or_insert_with(|| json!({"contacts": []}));
        if let Some(a) = e.get_mut("contacts").and_then(|c| c.as_array_mut()) {
            a.push(json!({"relationship": {"name": r.kind}, "contact": {"complete_name": name}}));
        }
    }
    Value::Object(out)
}

/// Next occurrence of a reminder on or after `today` (a one-time reminder is its own date).
fn next_date(initial: NaiveDate, freq: &str, n: i32, today: NaiveDate) -> NaiveDate {
    if freq == "one_time" || n < 1 {
        return initial;
    }
    for k in 0..20_000i64 {
        let step = k * i64::from(n);
        let d = match freq {
            "week" => initial.checked_add_signed(Duration::weeks(step)),
            "month" => initial.checked_add_months(Months::new(step as u32)),
            "year" => initial.checked_add_months(Months::new((step * 12) as u32)),
            _ => return initial,
        };
        match d {
            Some(d) if d >= today => return d,
            Some(_) => {}
            None => return initial,
        }
    }
    initial
}

fn reminder_json(r: &eri_pim_store::people::ReminderRow, today: NaiveDate) -> Value {
    let init = NaiveDate::parse_from_str(&r.initial_date, "%Y-%m-%d").unwrap_or(today);
    json!({"id": r.id, "title": r.title, "initial_date": r.initial_date,
           "next_expected_date": next_date(init, &r.frequency_type, r.frequency_number, today).format("%Y-%m-%d").to_string(),
           "frequency_type": r.frequency_type})
}

async fn get_contact(
    State(app): State<App>,
    h: Extension<Verified>,
    Path(id): Path<i64>,
    RawQuery(q): RawQuery,
) -> Response {
    let p = pairs(q);
    let (act, scope) = match open(&app, &h, one(&p, "user_id").unwrap_or("")).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let include = sensitive_ok(
        &act,
        &scope,
        one(&p, "include_sensitive").is_some_and(|v| v.eq_ignore_ascii_case("true")),
    );
    let person = match app.store.person(&scope, id).await {
        Ok(Some(p)) => p,
        Ok(None) => return detail(404, "contact not found"),
        Err(e) => return db(e),
    };
    let c = person
        .card_raw
        .as_deref()
        .map(read_card)
        .unwrap_or_default();
    let day = today(&app);
    let (notes, notes_error) = match app.store.notes(&scope, id).await {
        Ok(rows) => (rows, false),
        Err(_) => (vec![], true),
    };
    let notes: Vec<Value> = notes
        .into_iter()
        .filter_map(|n| {
            let fact = facts::parse_note(&n.body);
            if !include && note_is_sensitive(&n.sensitivity, &n.body) {
                return None;
            }
            let mut row = json!({"id": n.id, "body": n.body, "created_at": n.created_at, "updated_at": n.updated_at});
            if let Some(f) = fact {
                row["fact"] = json!({"fact_id": f.fid, "tags": f.tags, "source": f.source, "date": f.date, "manual": f.manual, "text": f.text});
            }
            Some(row)
        })
        .collect();
    let activities = app.store.activities(&scope, id).await.unwrap_or_default();
    let reminders = app
        .store
        .reminders(&scope, Some(id))
        .await
        .unwrap_or_default();
    let mut fields: Vec<Value> = c
        .phones
        .iter()
        .map(|v| json!({"type": "phone", "label": "Phone", "value": v}))
        .collect();
    fields.extend(
        c.emails
            .iter()
            .map(|v| json!({"type": "email", "label": "Email", "value": v})),
    );
    let rel = relationships_of(&app, &scope, id).await;
    ok(json!({
        "contact": native(&person, &c, day, rel),
        "fields": fields,
        "addresses": c.addresses.iter().map(|a| json!({"street": opt(&a[0]), "city": opt(&a[1]), "postal_code": opt(&a[2]), "province": null, "country": if a[3].is_empty() { Value::Null } else { json!({"name": a[3]}) }})).collect::<Vec<_>>(),
        "activities": activities.iter().take(50).map(|a| json!({"id": a.id, "summary": a.summary, "description": a.description, "happened_at": a.happened_at})).collect::<Vec<_>>(),
        "notes": notes,
        "notes_error": notes_error,
        "reminders": reminders.iter().take(50).map(|r| reminder_json(r, day)).collect::<Vec<_>>(),
        "tags": person.tags,
    }))
}

/// A list of texts from the body: `None` when absent, 422 when it is not a list of short one-line strings.
fn text_list(m: &Map<String, Value>, k: &str) -> Result<Option<Vec<String>>, Response> {
    let Some(v) = m.get(k) else { return Ok(None) };
    let bad = || detail(422, &format!("crm.bad_{k}"));
    let a = v.as_array().ok_or_else(bad)?;
    if a.len() > contact::MAX_LIST {
        return Err(detail(422, &format!("crm.too_many_{k}")));
    }
    a.iter()
        .map(|x| match x.as_str() {
            Some(t) if t.chars().count() <= contact::MAX_TEXT && !t.contains(['\n', '\r']) => {
                Ok(t.to_string())
            }
            _ => Err(bad()),
        })
        .collect::<Result<Vec<_>, _>>()
        .map(Some)
}

fn address_list(m: &Map<String, Value>) -> Result<Option<Vec<[String; 4]>>, Response> {
    let Some(v) = m.get("addresses") else {
        return Ok(None);
    };
    let bad = || detail(422, "crm.bad_addresses");
    let a = v.as_array().ok_or_else(bad)?;
    if a.len() > contact::MAX_LIST {
        return Err(detail(422, "crm.too_many_addresses"));
    }
    let mut out = vec![];
    for x in a {
        let o = x.as_object().ok_or_else(bad)?;
        let mut row: [String; 4] = Default::default();
        for (i, k) in ["street", "city", "postal_code", "country"]
            .iter()
            .enumerate()
        {
            match o.get(*k) {
                None | Some(Value::Null) => {}
                Some(Value::String(t))
                    if t.chars().count() <= contact::MAX_TEXT && !t.contains(['\n', '\r']) =>
                {
                    row[i] = t.clone()
                }
                _ => return Err(bad()),
            }
        }
        out.push(row);
    }
    Ok(Some(out))
}

fn edit_of(m: &Map<String, Value>) -> Result<Edit, Response> {
    Ok(Edit {
        first: s(m, "first_name"),
        last: s(m, "last_name"),
        nickname: s(m, "nickname"),
        birthdate: s(m, "birthdate"),
        email: s(m, "email"),
        phone: s(m, "phone"),
        org: s(m, "organisation").or_else(|| s(m, "company")),
        title: s(m, "title").or_else(|| s(m, "job")),
        phones: text_list(m, "phones")?,
        emails: text_list(m, "emails")?,
        addresses: address_list(m)?,
    })
}

async fn create_contact(State(app): State<App>, h: Extension<Verified>, body: Bytes) -> Response {
    let m = match body_json(&body) {
        Ok(m) => m,
        Err(r) => return r,
    };
    let (_, scope) = match open(&app, &h, &s(&m, "user_id").unwrap_or_default()).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    if s(&m, "first_name").is_none_or(|f| f.trim().is_empty()) {
        return detail(422, "first_name is required");
    }
    let edit = match edit_of(&m) {
        Ok(e) => e,
        Err(r) => return r,
    };
    let (uid, raw) = contact::new_card(&edit);
    let desc = s(&m, "description").unwrap_or_default();
    let id = match app.store.create_person(&scope, &desc, &uid, &raw).await {
        Ok(i) => i,
        Err(e) => return db(e),
    };
    app.mirror.touch();
    one_contact(&app, &scope, id).await
}

async fn update_contact(
    State(app): State<App>,
    h: Extension<Verified>,
    Path(id): Path<i64>,
    body: Bytes,
) -> Response {
    let m = match body_json(&body) {
        Ok(m) => m,
        Err(r) => return r,
    };
    let (_, scope) = match open(&app, &h, &s(&m, "user_id").unwrap_or_default()).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let desc = s(&m, "description");
    // an edit is made FROM the card as read: if a device wrote the card meanwhile the store says so and the edit is made again
    // from the new card, once; a second clash is the caller's to see (409), never a silent overwrite
    for attempt in 0..2 {
        let person = match app.store.person(&scope, id).await {
            Ok(Some(p)) => p,
            Ok(None) => return detail(404, "contact not found"),
            Err(e) => return db(e),
        };
        let mut edit = match edit_of(&m) {
            Ok(e) => e,
            Err(r) => return r,
        };
        (edit.email, edit.phone) = (None, None); // the single `email`/`phone` are for create; a PATCH sets whole lists (`emails`, `phones`)
        let card = match person.card_raw.as_deref().map(eri_pim_core::vcard::parse) {
            Some(Ok(mut card)) => {
                contact::edit_card(&mut card, &edit);
                let uid = card.index("").uid.unwrap_or_default();
                Some((uid, card.to_string_canonical().into_bytes()))
            }
            _ => None,
        };
        let r = app
            .store
            .update_person(
                &scope,
                id,
                desc.as_deref(),
                card.as_ref().map(|(u, b)| (u.as_str(), b.as_slice())),
                person.card_etag.as_deref(),
            )
            .await;
        match r {
            Ok(()) => {
                app.mirror.touch();
                return one_contact(&app, &scope, id).await;
            }
            Err(StoreError::Conflict) if attempt == 0 => continue,
            Err(StoreError::Conflict) => return detail(409, "crm.conflict"),
            Err(e) => return db(e),
        }
    }
    detail(409, "crm.conflict")
}

async fn one_contact(app: &App, scope: &str, id: i64) -> Response {
    match app.store.person(scope, id).await {
        Ok(Some(p)) => {
            let c = p.card_raw.as_deref().map(read_card).unwrap_or_default();
            let rel = relationships_of(app, scope, id).await;
            ok(native(&p, &c, today(app), rel))
        }
        Ok(None) => detail(404, "contact not found"),
        Err(e) => db(e),
    }
}

async fn birthday_notify(
    State(app): State<App>,
    h: Extension<Verified>,
    Path(id): Path<i64>,
    body: Bytes,
) -> Response {
    let m = match body_json(&body) {
        Ok(m) => m,
        Err(r) => return r,
    };
    let (_, scope) = match open(&app, &h, &s(&m, "user_id").unwrap_or_default()).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let Some(enabled) = m.get("enabled").and_then(|v| v.as_bool()) else {
        return detail(422, "enabled is required");
    };
    if let Err(e) = app.store.set_tag(&scope, id, BIRTHDAY_TAG, enabled).await {
        return db(e);
    }
    app.mirror.touch();
    ok(json!({"contact_id": id, "tag": BIRTHDAY_TAG, "enabled": enabled}))
}

// ── notes ────────────────────────────────────────────────────────────────────────

/// A note is withheld when the fact header says so OR the stored sensitivity does (`to_review` is sensitive until reviewed).
fn note_is_sensitive(stored: &str, body: &str) -> bool {
    stored != "ordinary" || facts::is_sensitive(body)
}

/// The sensitivity after an edit: a note still to review stays so; otherwise the header decides.
fn sensitivity_after(stored: &str, new_body: &str) -> &'static str {
    if stored == "to_review" && !facts::is_sensitive(new_body) {
        "to_review"
    } else {
        sensitivity_of(new_body)
    }
}

fn sensitivity_of(body: &str) -> &'static str {
    if facts::is_sensitive(body) {
        "sensitive"
    } else {
        "ordinary"
    }
}

async fn add_note(State(app): State<App>, h: Extension<Verified>, body: Bytes) -> Response {
    let m = match body_json(&body) {
        Ok(m) => m,
        Err(r) => return r,
    };
    let (_, scope) = match open(&app, &h, &s(&m, "user_id").unwrap_or_default()).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let (Some(cid), Some(text)) = (m.get("contact_id").and_then(|v| v.as_i64()), s(&m, "body"))
    else {
        return detail(422, "contact_id and body are required");
    };
    match app
        .store
        .add_note(&scope, cid, &text, sensitivity_of(&text))
        .await
    {
        Ok(n) => {
            app.mirror.touch();
            ok(
                json!({"id": n.id, "body": n.body, "created_at": n.created_at, "updated_at": n.updated_at, "contact": {"id": cid}}),
            )
        }
        Err(e) => db(e),
    }
}

async fn patch_note(
    State(app): State<App>,
    h: Extension<Verified>,
    Path(id): Path<i64>,
    body: Bytes,
) -> Response {
    let m = match body_json(&body) {
        Ok(m) => m,
        Err(r) => return r,
    };
    let (act, scope) = match open(&app, &h, &s(&m, "user_id").unwrap_or_default()).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let text = s(&m, "text");
    let tags: Option<Vec<String>> = m.get("tags").and_then(|v| v.as_array()).map(|a| {
        a.iter()
            .filter_map(|t| t.as_str().map(String::from))
            .collect()
    });
    if text.is_none() && tags.is_none() {
        return detail(400, "nothing to change: pass text and/or tags");
    }
    if text.as_deref().is_some_and(|t| t.trim().is_empty()) {
        return detail(400, "empty text: delete the note instead");
    }
    let cur = match app.store.note(&scope, id).await {
        Ok(Some(n)) => n,
        Ok(None) => return detail(404, "note not found"),
        Err(e) => return db(e),
    };
    if note_is_sensitive(&cur.sensitivity, &cur.body) && !sensitive_ok(&act, &scope, true) {
        return detail(403, "sensitive note: owner in a personal context only");
    }
    let new_body = facts::edit_note(&cur.body, text.as_deref(), tags.as_deref());
    match app
        .store
        .set_note_body(
            &scope,
            id,
            &new_body,
            sensitivity_after(&cur.sensitivity, &new_body),
        )
        .await
    {
        Ok(true) => {
            app.mirror.touch();
            ok(
                json!({"id": id, "body": new_body, "fact_id": facts::parse_note(&new_body).and_then(|f| f.fid)}),
            )
        }
        Ok(false) => detail(404, "note not found"),
        Err(e) => db(e),
    }
}

async fn delete_note(
    State(app): State<App>,
    h: Extension<Verified>,
    Path(id): Path<i64>,
    RawQuery(q): RawQuery,
) -> Response {
    let p = pairs(q);
    let (act, scope) = match open(&app, &h, one(&p, "user_id").unwrap_or("")).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    // the same rule as reading and editing: a sensitive note is not deleted by a caller that may not see it
    match app.store.note(&scope, id).await {
        Ok(Some(n)) => {
            if note_is_sensitive(&n.sensitivity, &n.body) && !sensitive_ok(&act, &scope, true) {
                return detail(403, "sensitive note: owner in a personal context only");
            }
        }
        Ok(None) => return detail(404, "note not found"),
        Err(e) => return db(e),
    }
    match app.store.delete_note(&scope, id).await {
        Ok(true) => {
            app.mirror.touch();
            ok(json!({"deleted": id}))
        }
        Ok(false) => detail(404, "note not found"),
        Err(e) => db(e),
    }
}

// ── activities ───────────────────────────────────────────────────────────────────

async fn add_activity(State(app): State<App>, h: Extension<Verified>, body: Bytes) -> Response {
    let m = match body_json(&body) {
        Ok(m) => m,
        Err(r) => return r,
    };
    let (_, scope) = match open(&app, &h, &s(&m, "user_id").unwrap_or_default()).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let (Some(cid), Some(summary)) = (
        m.get("contact_id").and_then(|v| v.as_i64()),
        s(&m, "summary"),
    ) else {
        return detail(422, "contact_id and summary are required");
    };
    let when = s(&m, "happened_at")
        .filter(|v| !v.is_empty())
        .unwrap_or_else(|| today(&app).format("%Y-%m-%d").to_string());
    if NaiveDate::parse_from_str(&when, "%Y-%m-%d").is_err() {
        return detail(422, "happened_at must be YYYY-MM-DD");
    }
    match app
        .store
        .add_activity(
            &scope,
            cid,
            &summary,
            &s(&m, "description").unwrap_or_default(),
            &when,
        )
        .await
    {
        Ok(a) => {
            app.mirror.touch();
            ok(
                json!({"id": a.id, "summary": a.summary, "description": a.description, "happened_at": a.happened_at}),
            )
        }
        Err(e) => db(e),
    }
}

async fn delete_activity(
    State(app): State<App>,
    h: Extension<Verified>,
    Path(id): Path<i64>,
    RawQuery(q): RawQuery,
) -> Response {
    let p = pairs(q);
    let (_, scope) = match open(&app, &h, one(&p, "user_id").unwrap_or("")).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    match app.store.delete_activity(&scope, id).await {
        Ok(true) => {
            app.mirror.touch();
            ok(json!({"deleted": id}))
        }
        Ok(false) => detail(404, "activity not found"),
        Err(e) => db(e),
    }
}

// ── reminders, birthdays, the caller index ───────────────────────────────────────

async fn add_reminder(State(app): State<App>, h: Extension<Verified>, body: Bytes) -> Response {
    let m = match body_json(&body) {
        Ok(m) => m,
        Err(r) => return r,
    };
    let (_, scope) = match open(&app, &h, &s(&m, "user_id").unwrap_or_default()).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let (Some(cid), Some(title), Some(initial)) = (
        m.get("contact_id").and_then(|v| v.as_i64()),
        s(&m, "title"),
        s(&m, "initial_date"),
    ) else {
        return detail(422, "contact_id, title and initial_date are required");
    };
    let freq = s(&m, "frequency_type").unwrap_or_else(|| "one_time".into());
    let n = m
        .get("frequency_number")
        .and_then(|v| v.as_i64())
        .unwrap_or(1)
        .clamp(1, 1000) as i32;
    if !["one_time", "week", "month", "year"].contains(&freq.as_str())
        || NaiveDate::parse_from_str(&initial, "%Y-%m-%d").is_err()
    {
        return detail(422, "frequency_type or initial_date is not valid");
    }
    match app
        .store
        .add_reminder(&scope, cid, &title, &initial, &freq, n)
        .await
    {
        Ok(r) => {
            app.mirror.touch();
            ok(
                json!({"id": r.id, "title": r.title, "initial_date": r.initial_date, "frequency_type": r.frequency_type, "contact_id": cid}),
            )
        }
        Err(e) => db(e),
    }
}

async fn list_reminders(
    State(app): State<App>,
    h: Extension<Verified>,
    RawQuery(q): RawQuery,
) -> Response {
    let p = pairs(q);
    let (_, scope) = match open(&app, &h, one(&p, "user_id").unwrap_or("")).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let days: i64 = one(&p, "days").and_then(|v| v.parse().ok()).unwrap_or(30);
    let day = today(&app);
    let horizon = day + Duration::days(days);
    let all = match everyone(&app, &scope).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let rows = match app.store.reminders(&scope, None).await {
        Ok(r) => r,
        Err(e) => return db(e),
    };
    let mut out: Vec<(NaiveDate, Value)> = Vec::new();
    for r in rows {
        let init = NaiveDate::parse_from_str(&r.initial_date, "%Y-%m-%d").unwrap_or(day);
        let nxt = next_date(init, &r.frequency_type, r.frequency_number, day);
        if nxt > horizon {
            continue;
        }
        let who = all.iter().find(|(p, _)| p.id == r.person_id);
        // a yearly reminder on the day of a card's birthday is the OLD birthday record: the birthday list has it once, from the
        // card, so it is not listed a second time here
        if r.frequency_type == "year"
            && who.is_some_and(|(_, c)| {
                c.birthday
                    .is_some_and(|(_, m, d)| m == init.month() && d == init.day())
            })
        {
            continue;
        }
        let name = who.map(|(_, c)| c.complete_name()).unwrap_or_default();
        out.push((nxt, json!({"id": r.id, "title": r.title, "next_expected_date": nxt.format("%Y-%m-%d").to_string(), "frequency_type": r.frequency_type, "contact_id": r.person_id, "contact_name": name})));
    }
    out.sort_by_key(|(d, _)| *d);
    let v: Vec<Value> = out.into_iter().map(|(_, v)| v).collect();
    ok(json!({"days": days, "count": v.len(), "reminders": v}))
}

async fn birthdays_today(
    State(app): State<App>,
    h: Extension<Verified>,
    RawQuery(q): RawQuery,
) -> Response {
    let p = pairs(q);
    let (_, scope) = match open(&app, &h, one(&p, "user_id").unwrap_or("")).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let tag = one(&p, "tag").unwrap_or(BIRTHDAY_TAG).to_string();
    // `all=1`: every matching contact with a birthday, not only today's, with the month and the day as numbers (the year may be
    // unknown, and then `birthdate` is null). It is how a caller keeps one calendar event per opted-in contact. Without it the
    // answer is exactly what it always was.
    let every = one(&p, "all").is_some_and(|v| v == "1" || v == "true");
    let day = today(&app);
    let all = match everyone(&app, &scope).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let mut out = Vec::new();
    for (p, c) in &all {
        let Some((y, m, d)) = c.birthday else {
            continue;
        };
        if !tag.is_empty() && !p.tags.contains(&tag) {
            continue;
        }
        if !every && (m != day.month() || d != day.day()) {
            continue;
        }
        let age = y
            .filter(|y| *y > 1900 && *y <= day.year())
            .map(|y| day.year() - y);
        let mut row = json!({"id": p.id, "name": c.complete_name(), "first_name": c.first, "nickname": opt(&c.nickname),
                        "birthdate": c.birthdate_iso(), "age": age, "description": opt(&p.description), "tags": p.tags});
        if every && let Some(o) = row.as_object_mut() {
            o.insert("month".into(), json!(m));
            o.insert("day".into(), json!(d));
            o.insert("year".into(), json!(y.filter(|y| *y > 1900)));
        }
        out.push(row);
    }
    ok(
        json!({"date": day.format("%Y-%m-%d").to_string(), "tag": tag, "count": out.len(), "birthdays": out}),
    )
}

async fn phone_index(
    State(app): State<App>,
    h: Extension<Verified>,
    RawQuery(q): RawQuery,
) -> Response {
    let p = pairs(q);
    let (_, scope) = match open(&app, &h, one(&p, "user_id").unwrap_or("")).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let all = match everyone(&app, &scope).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let mut entries = Vec::new();
    for (p, c) in &all {
        for phone in c.phones.iter().filter(|v| !v.trim().is_empty()) {
            entries.push(json!({"contact_id": p.id, "name": c.complete_name(), "first_name": c.first, "last_name": opt(&c.last),
                                "nickname": opt(&c.nickname), "is_self": p.kind == "self", "phone": phone.trim(), "description": opt(&p.description),
                                "job": opt(&c.job), "company": opt(&c.company), "birthdate": c.birthdate_iso(), "tags": p.tags}));
        }
    }
    let total = entries.len();
    ok(json!({"entries": entries, "total": total}))
}

// ── the whole address book as files ──────────────────────────────────────────────

/// `GET /v1/crm/contacts-export?user_id=`: every contact of the person as one vCard 4.0 text and one CSV text (what is in them and
/// what is left out: `contacts_export.rs`). Read only. The person's own services only (the same gate as every `/v1/crm` route);
/// notes that are sensitive or still to review are never in it, whoever asks.
async fn contacts_export(
    State(app): State<App>,
    h: Extension<Verified>,
    RawQuery(q): RawQuery,
) -> Response {
    let p = pairs(q);
    let (_, scope) = match open(&app, &h, one(&p, "user_id").unwrap_or("")).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let people = match app.store.people(&scope).await {
        Ok(v) => v,
        Err(e) => return db(e),
    };
    let names: std::collections::HashMap<i64, String> = people
        .iter()
        .map(|p| {
            let c = p.card_raw.as_deref().map(read_card).unwrap_or_default();
            (p.id, c.plain_name())
        })
        .collect();
    let (mut vcf, mut rows, mut skipped) = (String::new(), Vec::new(), 0usize);
    for person in &people {
        let Some(raw) = person.card_raw.clone() else {
            skipped += 1;
            continue;
        };
        let notes: Vec<String> = match app.store.notes(&scope, person.id).await {
            Ok(v) => v
                .into_iter()
                .filter(|n| !note_is_sensitive(&n.sensitivity, &n.body))
                .map(|n| facts::parse_note(&n.body).map_or(n.body.clone(), |f| f.text))
                .collect(),
            Err(e) => return db(e),
        };
        let relations: Vec<(String, String)> = match app.store.relations(&scope, person.id).await {
            Ok(v) => v
                .into_iter()
                .map(|r| (r.kind, names.get(&r.other_id).cloned().unwrap_or_default()))
                .collect(),
            Err(e) => return db(e),
        };
        let entry = Entry {
            card_raw: raw,
            notes,
            relations,
        };
        match (
            contacts_export::vcard_of(&entry),
            contacts_export::csv_record(&entry),
        ) {
            (Some(v), Some(r)) => {
                vcf.push_str(&v);
                rows.push(r);
            }
            _ => skipped += 1,
        }
    }
    ok(json!({
        "user_id": scope,
        "count": rows.len(),
        "skipped": skipped,
        "generated_on": today(&app).format("%Y-%m-%d").to_string(),
        "vcf": vcf,
        "csv": contacts_export::csv_text(&rows),
    }))
}

// ── a vCard file into the address book (preview first) ───────────────────────────

/// `POST /v1/crm/contacts-import` `{user_id, vcf, apply}`: the contacts of a vCard file. Without `apply: true` nothing is written
/// and the answer is the preview (counts, and a row per card: new, duplicate of whom and by what, repeated in the file, invalid,
/// group). With it, only the cards that are new are added; the same matching is done again, so a second run adds nothing.
async fn contacts_import(State(app): State<App>, h: Extension<Verified>, body: Bytes) -> Response {
    let m = match body_json(&body) {
        Ok(m) => m,
        Err(r) => return r,
    };
    let (_, scope) = match open(&app, &h, &s(&m, "user_id").unwrap_or_default()).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let Some(text) = s(&m, "vcf").filter(|t| !t.trim().is_empty()) else {
        return detail(422, "vcf is required");
    };
    let apply = m.get("apply").and_then(|v| v.as_bool()).unwrap_or(false);
    let people = match app.store.people(&scope).await {
        Ok(v) => v,
        Err(e) => return db(e),
    };
    let cc = app.store.default_cc().to_string();
    let existing: Vec<Existing> = people
        .iter()
        .map(|p| {
            let ix = p
                .card_raw
                .as_deref()
                .and_then(|r| eri_pim_core::vcard::parse(r).ok())
                .map(|c| c.index(&cc))
                .unwrap_or_default();
            let name = p
                .card_raw
                .as_deref()
                .map(read_card)
                .unwrap_or_default()
                .plain_name();
            Existing {
                id: p.id,
                name,
                phones: ix.phones_e164,
                emails: ix.emails,
            }
        })
        .collect();
    let items = contacts_import::plan(&text, &existing, &cc, || {
        format!("urn:uuid:{}", uuid::Uuid::now_v7())
    });
    if items.len() > contacts_import::MAX_CARDS {
        return detail(413, "too many cards in one file: split it");
    }
    let (mut created, mut failed) = (0usize, 0usize);
    if apply {
        for it in items
            .iter()
            .filter(|i| i.verdict == contacts_import::Verdict::New)
        {
            let Some(card) = it.card.as_deref() else {
                continue;
            };
            match app.store.create_person(&scope, "", &it.uid, card).await {
                Ok(_) => created += 1,
                Err(_) => failed += 1,
            }
        }
        if created > 0 {
            app.mirror.touch();
        }
    }
    let mut out = contacts_import::summary(&items);
    if let Some(o) = out.as_object_mut() {
        o.insert("dry_run".into(), json!(!apply));
        o.insert("created".into(), json!(created));
        o.insert("failed".into(), json!(failed));
    }
    ok(out)
}

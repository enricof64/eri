// SPDX-License-Identifier: MPL-2.0
//! `/v1/pim/...` interactions, commitments and the heatmap of a person (roadmap phase C2).
//!
//! * Behind two switches: the service flag and `pim.interactions` of `brain_settings` (off by default, read on every request). Off
//!   answers `404 pim.interactions_disabled`.
//! * The rules are `eri_pim_core::interactions_ops` (the same functions the golden tests call); this file moves bytes and rows.
//! * An interaction is a summary and a pointer (`external_ref`), never a copy of a message, a mail or a photo. Nothing is recorded by
//!   default: a call transcript exists only if a person declares they may record it.
//! * A commitment an agent writes is a **proposal** (`status: proposed`); only a person confirms, closes or dismisses it.
//! * Everything is scoped to the person's `owner_scope`; a caller in a work space is refused outright: this is data about other people.
//! * The heatmap is counts per day and kind, computed from the interactions at read time: it carries no text.
//! * Nothing here logs a request value, and no error echoes one.

use crate::relations::{body_json, db, int, is_person, one, pairs, s};
use crate::{Actor, App, Verified, detail, ok};
use axum::Router;
use axum::body::Bytes;
use axum::extract::{Extension, Path, RawQuery, State};
use axum::response::Response;
use axum::routing::get;
use chrono::{Datelike, NaiveDate};
use eri_pim_core::heatmap;
use eri_pim_core::interactions_ops::{self as ops, CmError, IxError, NewInteraction, Who};
use eri_pim_store::interactions::{CmFilter, CmRow, IxFilter, IxNew, IxRow};
use serde_json::{Map, Value, json};

pub fn routes() -> Router<App> {
    Router::new()
        .route(
            "/v1/pim/people/{id}/interactions",
            get(ix_list).post(ix_add),
        )
        .route(
            "/v1/pim/interactions/{id}",
            get(ix_one).patch(ix_change).delete(ix_remove),
        )
        .route("/v1/pim/people/{id}/heatmap", get(heat))
        .route(
            "/v1/pim/people/{id}/commitments",
            get(cm_of_person).post(cm_add),
        )
        .route("/v1/pim/commitments", get(cm_list))
        .route(
            "/v1/pim/commitments/{id}",
            get(cm_one).patch(cm_change).delete(cm_remove),
        )
}

type R<T> = Result<T, Response>;

struct Ctx {
    scope: String,
    who: Who,
}

async fn open(app: &App, h: &Extension<Verified>, user_id: &str) -> R<Ctx> {
    if !app.enabled {
        return Err(detail(404, "pim.disabled"));
    }
    let Ok(act) = &h.0.0 else {
        return Err(detail(403, "pim.actor_required"));
    };
    let act: Actor = act.clone();
    // what somebody did with somebody, and what is owed: a work space never sees it
    if act.in_space {
        return Err(detail(403, "pim.space_not_allowed"));
    }
    match app.store.interactions_enabled().await {
        Ok(true) => {}
        Ok(false) => return Err(detail(404, "pim.interactions_disabled")),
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
    let who = if is_person(&act) {
        Who::Person
    } else {
        Who::Agent
    };
    Ok(Ctx { scope, who })
}

async fn in_scope(app: &App, c: &Ctx, person: i64) -> R<()> {
    match app.store.person_in_scope(&c.scope, person).await {
        Ok(true) => Ok(()),
        Ok(false) => Err(detail(404, "not found")),
        Err(e) => Err(db(e)),
    }
}

// ── field readers: a wrong type is a 422 with stable text, never an echo ─────

fn opt_str(m: &Map<String, Value>, k: &str) -> R<Option<String>> {
    match m.get(k) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(x)) => Ok(Some(x.clone())),
        _ => Err(detail(422, "pim.bad_field")),
    }
}

fn parse_date(x: &str) -> R<String> {
    NaiveDate::parse_from_str(x, "%Y-%m-%d")
        .map(|d| d.format("%Y-%m-%d").to_string())
        .map_err(|_| detail(422, "pim.bad_date"))
}

/// An RFC 3339 instant, kept as UTC.
fn parse_instant(x: &str) -> R<(String, String)> {
    let t = chrono::DateTime::parse_from_rfc3339(x).map_err(|_| detail(422, "pim.bad_instant"))?;
    let u = t.with_timezone(&chrono::Utc);
    Ok((
        u.format("%Y-%m-%dT%H:%M:%SZ").to_string(),
        u.date_naive().format("%Y-%m-%d").to_string(),
    ))
}

/// The tags that mean «never record»: `ERI_PIM_NEVER_RECORD_TAGS` (comma separated), else the default pair.
fn never_record_tags() -> Vec<String> {
    let l = eri_config::list(&eri_config::Env, "ERI_PIM_NEVER_RECORD_TAGS");
    if l.is_empty() {
        ops::NEVER_RECORD_TAGS
            .iter()
            .map(|t| t.to_string())
            .collect()
    } else {
        l
    }
}

fn ix_error(e: IxError) -> Response {
    match e {
        IxError::ConsentByPersonOnly | IxError::NeverRecord => detail(403, e.code()),
        _ => detail(422, e.code()),
    }
}

fn cm_error(e: CmError) -> Response {
    match e {
        CmError::PersonRequired | CmError::ProposalsOnly => detail(403, e.code()),
        CmError::BadTransition => detail(409, e.code()),
        _ => detail(422, e.code()),
    }
}

fn default_kind(source: &str) -> &'static str {
    match source {
        "call_note" | "call_transcript" => "call",
        "messaging" => "message",
        "mail" => "mail",
        "photo" => "photo",
        _ => "note",
    }
}

fn ix_json(r: &IxRow) -> Value {
    json!({"id": r.id, "person_id": r.person_id, "summary": r.summary, "description": r.description,
           "date": r.happened_at, "occurred_at": r.occurred_at, "kind": r.kind, "source": r.source,
           "external_ref": r.external_ref, "recording_consent": r.recording_consent})
}

fn cm_json(c: &CmRow) -> Value {
    json!({"id": c.id, "person_id": c.person_id, "interaction_id": c.interaction_id, "text": c.text,
           "direction": c.direction, "due": c.due, "status": c.status,
           "source": ops::origin_of(&c.proposed_by), "needs_confirmation": c.status == "proposed"})
}

// ── interactions ─────────────────────────────────────────────────────────────

async fn ix_list(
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
    let date = |k: &str| match one(&p, k).filter(|v| !v.is_empty()) {
        None => Ok(None),
        Some(v) => parse_date(v).map(Some),
    };
    let (from, to) = match (date("from"), date("to")) {
        (Ok(a), Ok(b)) => (a, b),
        (Err(r), _) | (_, Err(r)) => return r,
    };
    let limit = one(&p, "limit")
        .and_then(|l| l.parse::<i64>().ok())
        .unwrap_or(100)
        .clamp(1, 500);
    let f = IxFilter {
        source: one(&p, "source")
            .filter(|v| !v.is_empty())
            .map(String::from),
        kind: one(&p, "kind").filter(|v| !v.is_empty()).map(String::from),
        from,
        to,
        limit,
    };
    match app.store.ix_list(&c.scope, person, &f).await {
        Ok(rows) => ok(
            json!({"person_id": person, "interactions": rows.iter().map(ix_json).collect::<Vec<_>>()}),
        ),
        Err(e) => db(e),
    }
}

async fn ix_one(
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
    match app.store.ix_get(&c.scope, id).await {
        Ok(Some(r)) => ok(ix_json(&r)),
        Ok(None) => detail(404, "not found"),
        Err(e) => db(e),
    }
}

async fn ix_add(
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
    let fields = (|| -> R<_> {
        Ok((
            opt_str(&m, "summary")?,
            opt_str(&m, "description")?,
            opt_str(&m, "kind")?,
            opt_str(&m, "source")?,
            opt_str(&m, "date")?,
            opt_str(&m, "occurred_at")?,
            opt_str(&m, "external_ref")?,
            opt_str(&m, "recording_consent")?,
        ))
    })();
    let (summary, description, kind, source, date, occurred, xref, consent) = match fields {
        Ok(f) => f,
        Err(r) => return r,
    };
    let source = source.unwrap_or_else(|| "manual".into());
    let n = NewInteraction {
        summary: summary.unwrap_or_default(),
        description: description.unwrap_or_default(),
        kind: kind.unwrap_or_else(|| default_kind(&source).into()),
        source,
        external_ref: xref.filter(|r| !r.trim().is_empty()),
        recording_consent: consent.unwrap_or_else(|| "none".into()),
    };
    if let Err(e) = ops::check_interaction(c.who, &n) {
        return ix_error(e);
    }
    // an entry that comes out of a call is refused for a person flagged «never record» (call_note has no consent field of its own)
    if ops::CALL_SOURCES.contains(&n.source.as_str()) {
        let tags = match app.store.person(&c.scope, person).await {
            Ok(Some(p)) => p.tags,
            Ok(None) => return detail(404, "not found"),
            Err(e) => return db(e),
        };
        if let Err(e) = ops::check_never_record(&n.source, &tags, &never_record_tags()) {
            return ix_error(e);
        }
    }
    let (occurred_at, day_of_instant) = match occurred.as_deref().map(parse_instant) {
        None => (None, None),
        Some(Ok((t, d))) => (Some(t), Some(d)),
        Some(Err(r)) => return r,
    };
    let happened_at = match date.as_deref().map(parse_date) {
        Some(Ok(d)) => d,
        Some(Err(r)) => return r,
        None => day_of_instant.unwrap_or_else(|| (app.clock)().format("%Y-%m-%d").to_string()),
    };
    let new = IxNew {
        summary: n.summary,
        description: n.description,
        happened_at,
        occurred_at,
        kind: n.kind,
        source: n.source,
        external_ref: n.external_ref,
        recording_consent: n.recording_consent,
    };
    match app.store.ix_insert(&c.scope, person, &new).await {
        Ok((row, created)) => {
            if created {
                app.mirror.touch();
            }
            let mut v = ix_json(&row);
            v["created"] = json!(created);
            ok(v)
        }
        Err(e) => db(e),
    }
}

async fn ix_change(
    State(app): State<App>,
    h: Extension<Verified>,
    Path(id): Path<i64>,
    RawQuery(q): RawQuery,
    body: Bytes,
) -> Response {
    let m = match body_json(&body) {
        Ok(m) => m,
        Err(r) => return r,
    };
    let p = pairs(q);
    let c = match open(&app, &h, one(&p, "user_id").unwrap_or("")).await {
        Ok(c) => c,
        Err(r) => return r,
    };
    // where a thing came from, and whether a recording was declared, is not edited afterwards
    if ["source", "external_ref", "recording_consent"]
        .iter()
        .any(|k| m.contains_key(*k))
    {
        return detail(422, "pim.immutable_field");
    }
    let cur = match app.store.ix_get(&c.scope, id).await {
        Ok(Some(r)) => r,
        Ok(None) => return detail(404, "not found"),
        Err(e) => return db(e),
    };
    let mut next = cur.clone();
    let fields = (|| -> R<_> {
        Ok((
            opt_str(&m, "summary")?,
            opt_str(&m, "description")?,
            opt_str(&m, "kind")?,
            opt_str(&m, "date")?,
            opt_str(&m, "occurred_at")?,
        ))
    })();
    let (summary, description, kind, date, occurred) = match fields {
        Ok(f) => f,
        Err(r) => return r,
    };
    if let Some(x) = summary {
        next.summary = x;
    }
    if let Some(x) = description {
        next.description = x;
    }
    if let Some(x) = kind {
        next.kind = x;
    }
    if let Some(x) = date {
        match parse_date(&x) {
            Ok(d) => next.happened_at = d,
            Err(r) => return r,
        }
    }
    if m.contains_key("occurred_at") {
        match occurred.as_deref().map(parse_instant) {
            None => next.occurred_at = None,
            Some(Ok((t, d))) => {
                next.occurred_at = Some(t);
                if !m.contains_key("date") {
                    next.happened_at = d;
                }
            }
            Some(Err(r)) => return r,
        }
    }
    if let Some(to) = int(&m, "person_id") {
        next.person_id = to;
    } else if m.contains_key("person_id") {
        return detail(422, "pim.bad_field");
    }
    // only what this request changes is judged: an older row (an import) keeps whatever it had
    let rules = NewInteraction {
        summary: if next.summary == cur.summary {
            "x".into()
        } else {
            next.summary.clone()
        },
        description: if next.description == cur.description {
            String::new()
        } else {
            next.description.clone()
        },
        kind: if next.kind == cur.kind {
            "other".into()
        } else {
            next.kind.clone()
        },
        source: next.source.clone(),
        external_ref: next.external_ref.clone(),
        recording_consent: next.recording_consent.clone(),
    };
    if let Err(e) = ops::check_interaction(c.who, &rules) {
        return ix_error(e);
    }
    match app.store.ix_update(&c.scope, id, &next).await {
        Ok(()) => {
            app.mirror.touch();
            ok(ix_json(&next))
        }
        Err(e) => db(e),
    }
}

async fn ix_remove(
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
    let cur = match app.store.ix_get(&c.scope, id).await {
        Ok(Some(r)) => r,
        Ok(None) => return detail(404, "not found"),
        Err(e) => return db(e),
    };
    // a recorded call is a person's to delete
    if cur.source == "call_transcript" && c.who != Who::Person {
        return detail(403, CmError::PersonRequired.code());
    }
    match app.store.ix_delete(&c.scope, id).await {
        Ok(_) => {
            app.mirror.touch();
            ok(json!({"deleted": 1}))
        }
        Err(e) => db(e),
    }
}

// ── the heatmap: counts per day, no text ─────────────────────────────────────

async fn heat(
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
    let today = (app.clock)();
    let year = match one(&p, "year").filter(|v| !v.is_empty()) {
        None => today.year(),
        Some(y) => match y.parse::<i32>() {
            Ok(y) if (1900..=2200).contains(&y) => y,
            _ => return detail(422, "pim.bad_year"),
        },
    };
    let kinds: Vec<String> = one(&p, "kind")
        .unwrap_or("")
        .split(',')
        .map(str::trim)
        .filter(|k| !k.is_empty())
        .map(String::from)
        .collect();
    const KNOWN: [&str; 7] = [
        "call", "message", "mail", "meeting", "event", "note", "photo",
    ];
    if kinds.iter().any(|k| !KNOWN.contains(&k.as_str())) {
        return detail(422, "pim.bad_kind");
    }
    let only: Vec<&str> = kinds.iter().map(String::as_str).collect();
    // the days are derived: made again from the interactions on every read, so whoever wrote them (this API, an import, a restore) is
    // counted the same way
    if let Err(e) = app.store.refresh_interaction_days(person).await {
        return db(e);
    }
    let rows = match app.store.interaction_days(person).await {
        Ok(r) => r,
        Err(e) => return db(e),
    };
    let days: Vec<Value> = heatmap::year(&rows, year, &only)
        .into_iter()
        .filter(|d| d.weight > 0)
        .map(|d| json!({"day": d.day.format("%Y-%m-%d").to_string(), "counts": d.counts, "weight": d.weight, "level": d.level}))
        .collect();
    let sm = heatmap::summary(&rows, today, &only);
    ok(
        json!({"person_id": person, "year": year, "kinds": kinds, "days": days,
              "summary": {"last_contact": sm.last_contact.map(|d| d.format("%Y-%m-%d").to_string()),
                          "days_since": sm.days_since, "current_streak": sm.current_streak,
                          "longest_streak": sm.longest_streak, "days_with_contact": sm.days_with_contact, "total": sm.total}}),
    )
}

// ── commitments ──────────────────────────────────────────────────────────────

fn cm_filter(p: &[(String, String)], person: Option<i64>) -> R<CmFilter> {
    let status = one(p, "status").filter(|v| !v.is_empty()).map(String::from);
    if status
        .as_deref()
        .is_some_and(|s| !ops::STATUSES.contains(&s))
    {
        return Err(detail(422, CmError::BadStatus.code()));
    }
    let direction = one(p, "direction")
        .filter(|v| !v.is_empty())
        .map(String::from);
    if direction
        .as_deref()
        .is_some_and(|d| !ops::DIRECTIONS.contains(&d))
    {
        return Err(detail(422, CmError::BadDirection.code()));
    }
    let person_id = match person {
        Some(p) => Some(p),
        None => match one(p, "person_id").filter(|v| !v.is_empty()) {
            None => None,
            Some(v) => Some(v.parse::<i64>().map_err(|_| detail(422, "pim.bad_field"))?),
        },
    };
    Ok(CmFilter {
        person_id,
        status,
        direction,
    })
}

async fn cm_of_person(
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
    list_cm(&app, &c, cm_filter(&p, Some(person))).await
}

async fn cm_list(
    State(app): State<App>,
    h: Extension<Verified>,
    RawQuery(q): RawQuery,
) -> Response {
    let p = pairs(q);
    let c = match open(&app, &h, one(&p, "user_id").unwrap_or("")).await {
        Ok(c) => c,
        Err(r) => return r,
    };
    list_cm(&app, &c, cm_filter(&p, None)).await
}

async fn list_cm(app: &App, c: &Ctx, f: R<CmFilter>) -> Response {
    let f = match f {
        Ok(f) => f,
        Err(r) => return r,
    };
    match app.store.cm_list(&c.scope, &f).await {
        Ok(rows) => ok(json!({"commitments": rows.iter().map(cm_json).collect::<Vec<_>>()})),
        Err(e) => db(e),
    }
}

async fn cm_one(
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
    match app.store.cm_get(&c.scope, id).await {
        Ok(Some(r)) => ok(cm_json(&r)),
        Ok(None) => detail(404, "not found"),
        Err(e) => db(e),
    }
}

async fn cm_add(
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
    let fields = (|| -> R<_> {
        Ok((
            opt_str(&m, "text")?,
            opt_str(&m, "direction")?,
            opt_str(&m, "due")?,
            opt_str(&m, "status")?,
            opt_str(&m, "source")?,
        ))
    })();
    let (text, direction, due, status, source) = match fields {
        Ok(f) => f,
        Err(r) => return r,
    };
    let text = text.unwrap_or_default();
    let direction = direction.unwrap_or_default();
    if let Err(e) = ops::check_text(&text).and(ops::check_direction(&direction)) {
        return cm_error(e);
    }
    let (status, origin) = match ops::plan_new(c.who, status.as_deref(), source.as_deref()) {
        Ok(x) => x,
        Err(e) => return cm_error(e),
    };
    let due = match due.as_deref().map(parse_date) {
        None => None,
        Some(Ok(d)) => Some(d),
        Some(Err(r)) => return r,
    };
    let interaction_id = match m.get("interaction_id") {
        None | Some(Value::Null) => None,
        Some(v) => match v.as_i64() {
            Some(i) => Some(i),
            None => return detail(422, "pim.bad_field"),
        },
    };
    let row = CmRow {
        id: 0,
        person_id: person,
        interaction_id,
        text,
        direction,
        due,
        status: status.into(),
        proposed_by: origin.into(),
    };
    match app.store.cm_insert(&c.scope, &row).await {
        Ok(id) => {
            app.mirror.touch();
            ok(cm_json(&CmRow { id, ..row }))
        }
        Err(e) => db(e),
    }
}

async fn cm_change(
    State(app): State<App>,
    h: Extension<Verified>,
    Path(id): Path<i64>,
    RawQuery(q): RawQuery,
    body: Bytes,
) -> Response {
    let m = match body_json(&body) {
        Ok(m) => m,
        Err(r) => return r,
    };
    let p = pairs(q);
    let c = match open(&app, &h, one(&p, "user_id").unwrap_or("")).await {
        Ok(c) => c,
        Err(r) => return r,
    };
    let cur = match app.store.cm_get(&c.scope, id).await {
        Ok(Some(r)) => r,
        Ok(None) => return detail(404, "not found"),
        Err(e) => return db(e),
    };
    let mut next = cur.clone();
    let fields = (|| -> R<_> {
        Ok((
            opt_str(&m, "text")?,
            opt_str(&m, "direction")?,
            opt_str(&m, "due")?,
            opt_str(&m, "status")?,
        ))
    })();
    let (text, direction, due, status) = match fields {
        Ok(f) => f,
        Err(r) => return r,
    };
    let mut edits = false;
    if let Some(t) = text {
        if let Err(e) = ops::check_text(&t) {
            return cm_error(e);
        }
        next.text = t;
        edits = true;
    }
    if let Some(d) = direction {
        if let Err(e) = ops::check_direction(&d) {
            return cm_error(e);
        }
        next.direction = d;
        edits = true;
    }
    if m.contains_key("due") {
        next.due = match due.as_deref().map(parse_date) {
            None => None,
            Some(Ok(d)) => Some(d),
            Some(Err(r)) => return r,
        };
        edits = true;
    }
    if m.contains_key("interaction_id") {
        next.interaction_id = match m.get("interaction_id") {
            Some(Value::Null) => None,
            Some(v) => match v.as_i64() {
                Some(i) => Some(i),
                None => return detail(422, "pim.bad_field"),
            },
            None => None,
        };
        edits = true;
    }
    if m.contains_key("person_id") {
        match int(&m, "person_id") {
            Some(to) => next.person_id = to,
            None => return detail(422, "pim.bad_field"),
        }
        edits = true;
    }
    // an agent never decides: the status moves only by a person's hand, and what a person has already accepted is theirs to edit
    match ops::plan_change(c.who, &cur.status, status.as_deref(), edits) {
        Ok(st) => next.status = st.into(),
        Err(e) => return cm_error(e),
    }
    match app.store.cm_update(&c.scope, id, &next).await {
        Ok(()) => {
            app.mirror.touch();
            ok(cm_json(&next))
        }
        Err(e) => db(e),
    }
}

async fn cm_remove(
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
    let cur = match app.store.cm_get(&c.scope, id).await {
        Ok(Some(r)) => r,
        Ok(None) => return detail(404, "not found"),
        Err(e) => return db(e),
    };
    if let Err(e) = ops::may_delete(c.who, &cur.status) {
        return cm_error(e);
    }
    match app.store.cm_delete(&c.scope, id).await {
        Ok(_) => {
            app.mirror.touch();
            ok(json!({"deleted": 1}))
        }
        Err(e) => db(e),
    }
}

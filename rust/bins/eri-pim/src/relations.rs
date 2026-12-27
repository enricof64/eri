// SPDX-License-Identifier: MPL-2.0
//! `/v1/pim/relations/*` and the family tree of a card (roadmap phase C1): typed relations with their derived inverse, maternal or
//! paternal side, aliases, and "who do you mean?" ("call grandma" asks which one).
//!
//! * Behind two switches: the service flag and `pim.relations` of `brain_settings` (off by default, read on every request so that
//!   turning it on needs no restart). Off answers `404 pim.relations_disabled`.
//! * The rules are `eri_pim_core::relations_ops` (the same functions the tests call); this file moves bytes and rows.
//! * A person writes a relation as `manual`; anything that is not a person at a keyboard or on their own device (an agent, a service,
//!   an impersonation) writes `proposed`, which shows in the tree but never answers "who do you mean?" until a person confirms it.
//! * Kinship is relative to the caller: the "I" of a request is the caller's own person (`Store::ego`), never somebody else's.
//! * Nothing here logs a request value, and an alias is not echoed into an error.

use crate::contact::read_card;
use crate::{Actor, App, Verified, detail, ok};
use axum::Router;
use axum::body::Bytes;
use axum::extract::{Extension, Path, RawQuery, State};
use axum::response::Response;
use axum::routing::{delete, get, post};
use eri_pim_core::relations::{self as rel, Edge, Kinship, PersonRef, Resolved};
use eri_pim_core::relations_ops::{self as ops, AddError, AliasError, Scope};
use eri_pim_store::StoreError;
use eri_pim_store::relations::{RelRow, as_aliases};
use serde_json::{Map, Value, json};
use std::collections::BTreeMap;

pub fn routes() -> Router<App> {
    Router::new()
        .route("/v1/pim/relations", get(list).post(add))
        .route(
            "/v1/pim/relations/suggestions",
            get(suggestions).post(propose),
        )
        .route("/v1/pim/relations/resolve", get(resolve_q))
        .route("/v1/pim/relations/resolve/choose", post(choose))
        .route(
            "/v1/pim/relations/{id}",
            axum::routing::patch(change).delete(remove),
        )
        .route("/v1/pim/people/{id}/tree", get(tree))
        .route("/v1/pim/people/{id}/aliases", get(aliases).post(add_alias))
        .route("/v1/pim/aliases/{id}", delete(remove_alias))
        .route(
            "/v1/pim/people/{id}/self",
            axum::routing::put(set_self).delete(clear_self),
        )
}

type R<T> = Result<T, Response>;

struct Ctx {
    act: Actor,
    scope: String,
    ego: Option<i64>,
}

pub(crate) fn pairs(q: Option<String>) -> Vec<(String, String)> {
    q.unwrap_or_default()
        .split('&')
        .filter(|s| !s.is_empty())
        .map(|kv| {
            let (k, v) = kv.split_once('=').unwrap_or((kv, ""));
            let dec = |s: &str| {
                percent_encoding::percent_decode_str(&s.replace('+', " "))
                    .decode_utf8_lossy()
                    .into_owned()
            };
            (dec(k), dec(v))
        })
        .collect()
}

pub(crate) fn one<'a>(p: &'a [(String, String)], k: &str) -> Option<&'a str> {
    p.iter().find(|(a, _)| a == k).map(|(_, v)| v.as_str())
}

pub(crate) fn body_json(b: &Bytes) -> R<Map<String, Value>> {
    match serde_json::from_slice::<Value>(b) {
        Ok(Value::Object(m)) => Ok(m),
        _ => Err(detail(422, "the body must be a JSON object")),
    }
}

pub(crate) fn s(m: &Map<String, Value>, k: &str) -> Option<String> {
    m.get(k).and_then(Value::as_str).map(String::from)
}

pub(crate) fn int(m: &Map<String, Value>, k: &str) -> Option<i64> {
    m.get(k).and_then(Value::as_i64)
}

pub(crate) fn db(e: StoreError) -> Response {
    match e {
        StoreError::NotFound => detail(404, "not found"),
        StoreError::Conflict => detail(409, "pim.relations_conflict"),
        _ => detail(500, "pim.database"),
    }
}

/// A person at a keyboard or on their own device (the `via` values of `eri-authz`), not an agent, a service or an impersonation.
pub(crate) fn is_person(a: &Actor) -> bool {
    !a.service && a.impersonator.is_empty() && matches!(a.via.as_str(), "oidc" | "device")
}

async fn open(app: &App, h: &Extension<Verified>, user_id: &str) -> R<Ctx> {
    if !app.enabled {
        return Err(detail(404, "pim.disabled"));
    }
    let Ok(act) = &h.0.0 else {
        return Err(detail(403, "pim.actor_required"));
    };
    let act = act.clone();
    match app.store.relations_enabled().await {
        Ok(true) => {}
        Ok(false) => return Err(detail(404, "pim.relations_disabled")),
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
    // a service acts for a person, not as one: its "I" is the scope's own person
    let who = if act.service {
        scope.clone()
    } else {
        act.person.clone()
    };
    let ego = app.store.ego(&scope, &who).await.map_err(db)?;
    Ok(Ctx { act, scope, ego })
}

fn ego(c: &Ctx) -> R<i64> {
    c.ego.ok_or_else(|| detail(409, "pim.no_self"))
}

fn langs(p: &[(String, String)]) -> R<Vec<Kinship>> {
    let want = one(p, "lang").unwrap_or("it,en");
    let mut out = Vec::new();
    for l in want.split(',').map(str::trim).filter(|l| !l.is_empty()) {
        out.push(rel::kinship(l).ok_or_else(|| detail(422, "pim.unknown_language"))?);
    }
    if out.is_empty() {
        return Err(detail(422, "pim.unknown_language"));
    }
    Ok(out)
}

struct Roster {
    refs: Vec<PersonRef>,
    names: BTreeMap<i64, String>,
}

async fn roster(app: &App, scope: &str) -> R<Roster> {
    let people = app.store.people(scope).await.map_err(db)?;
    let mut refs = Vec::new();
    let mut names = BTreeMap::new();
    for p in people {
        let c = p.card_raw.as_deref().map(read_card).unwrap_or_default();
        let plain = c.plain_name();
        names.insert(
            p.id,
            if plain.is_empty() {
                c.nickname.clone()
            } else {
                plain.clone()
            },
        );
        refs.push(PersonRef {
            id: p.id,
            names: [plain, c.nickname.clone(), c.first.clone(), c.last.clone()]
                .into_iter()
                .filter(|n| !n.is_empty())
                .collect(),
        });
    }
    Ok(Roster { refs, names })
}

fn name(r: &Roster, id: i64) -> Value {
    r.names.get(&id).map_or(Value::Null, |n| json!(n))
}

/// `scope` says whose relation it is: `mine` when the caller's own person is one end, `others` when it links two other people.
fn edge_json(r: &Roster, ego: Option<i64>, row_id: Option<i64>, e: &Edge, source: &str) -> Value {
    json!({"id": row_id, "person_id": e.from, "other_id": e.to, "type": e.code,
           "inverse": rel::inverse(&e.code), "side": e.side, "term_gender": e.term_gender.map(|g| g.to_string()),
           "source": source, "scope": ops::scope_of(e, ego).as_str(),
           "person_name": name(r, e.from), "other_name": name(r, e.to),
           "reads": format!("{} is {} of {}", e.from, e.code, e.to),
           "links": {"person": tree_link(e.from), "other": tree_link(e.to)}})
}

/// Where the card of a person (their relations, from their point of view) is read.
fn tree_link(id: i64) -> String {
    format!("/v1/pim/people/{id}/tree")
}

/// Each fact once, in canonical orientation, with the id of the oldest row that says it.
fn canonical_rows(rows: &[RelRow]) -> Vec<(i64, Edge, String)> {
    let mut seen = BTreeMap::new();
    let mut out = Vec::new();
    for r in rows {
        let Ok(c) = rel::canonical(&r.edge) else {
            continue;
        };
        let key = (c.from, c.to, c.code.clone(), c.side.clone());
        if seen.insert(key, ()).is_none() {
            out.push((r.id, c, r.source.clone()));
        }
    }
    out
}

fn add_error(e: AddError) -> Response {
    match e {
        AddError::Duplicate => detail(409, "pim.relation_exists"),
        AddError::SideConflict => detail(409, "pim.relation_side_conflict"),
        AddError::Edge(rel::EdgeError::UnknownType) => detail(422, "pim.unknown_relation_type"),
        AddError::Edge(rel::EdgeError::SideNotAllowed) => detail(422, "pim.side_not_allowed"),
        AddError::Edge(rel::EdgeError::TermNotAllowed) => detail(422, "pim.term_not_allowed"),
        AddError::Edge(rel::EdgeError::SelfEdge) => detail(422, "pim.relation_to_self"),
    }
}

fn parse_side(m: &Map<String, Value>) -> R<Option<String>> {
    match m.get("side") {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(x)) if x == "maternal" || x == "paternal" => Ok(Some(x.clone())),
        _ => Err(detail(422, "pim.bad_side")),
    }
}

fn parse_gender(m: &Map<String, Value>) -> R<Option<char>> {
    match m.get("term_gender") {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(x)) if x == "f" => Ok(Some('f')),
        Some(Value::String(x)) if x == "m" => Ok(Some('m')),
        _ => Err(detail(422, "pim.bad_term_gender")),
    }
}

// ── relations ────────────────────────────────────────────────────────────────

async fn list(State(app): State<App>, h: Extension<Verified>, RawQuery(q): RawQuery) -> Response {
    let p = pairs(q);
    let c = match open(&app, &h, one(&p, "user_id").unwrap_or("")).await {
        Ok(c) => c,
        Err(r) => return r,
    };
    let (rows, roster) = match (
        app.store.rel_rows(&c.scope).await,
        roster(&app, &c.scope).await,
    ) {
        (Ok(a), Ok(b)) => (a, b),
        (Err(e), _) => return db(e),
        (_, Err(r)) => return r,
    };
    // `?scope=mine` keeps the relations that have the caller's own person at an end, `?scope=others` the ones between two other people
    let want = match one(&p, "scope") {
        None | Some("") | Some("all") => None,
        Some(x) => match Scope::parse(x) {
            Some(s) => Some(s),
            None => return detail(422, "pim.bad_scope"),
        },
    };
    let edges: Vec<Value> = canonical_rows(&rows)
        .iter()
        .filter(|(_, e, _)| want.is_none_or(|w| ops::scope_of(e, c.ego) == w))
        .map(|(id, e, src)| edge_json(&roster, c.ego, Some(*id), e, src))
        .collect();
    ok(json!({"ego": c.ego, "relations": edges}))
}

async fn add(State(app): State<App>, h: Extension<Verified>, body: Bytes) -> Response {
    let m = match body_json(&body) {
        Ok(m) => m,
        Err(r) => return r,
    };
    let c = match open(&app, &h, &s(&m, "user_id").unwrap_or_default()).await {
        Ok(c) => c,
        Err(r) => return r,
    };
    let (Some(from), Some(to), Some(code)) =
        (int(&m, "person_id"), int(&m, "other_id"), s(&m, "type"))
    else {
        return detail(422, "person_id, other_id and type are required");
    };
    let (side, g) = match (parse_side(&m), parse_gender(&m)) {
        (Ok(a), Ok(b)) => (a, b),
        (Err(r), _) | (_, Err(r)) => return r,
    };
    let new = Edge {
        from,
        to,
        code,
        side,
        term_gender: g,
    };
    let rows = match app.store.rel_rows(&c.scope).await {
        Ok(r) => r,
        Err(e) => return db(e),
    };
    let existing: Vec<Edge> = rows.iter().map(|r| r.edge.clone()).collect();
    let canon = match ops::plan_add(&existing, &new) {
        Ok(e) => e,
        Err(e) => return add_error(e),
    };
    let source = if is_person(&c.act) {
        "manual"
    } else {
        "proposed"
    };
    let id = match app.store.rel_insert(&c.scope, &canon, source).await {
        Ok(id) => id,
        Err(e) => return db(e),
    };
    app.mirror.touch();
    let r = match roster(&app, &c.scope).await {
        Ok(r) => r,
        Err(r) => return r,
    };
    ok(edge_json(&r, c.ego, Some(id), &canon, source))
}

async fn change(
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
    let rows = match app.store.rel_rows(&c.scope).await {
        Ok(r) => r,
        Err(e) => return db(e),
    };
    let Some(cur) = rows.iter().find(|r| r.id == id) else {
        return detail(404, "not found");
    };
    let Ok(base) = rel::canonical(&cur.edge) else {
        return detail(409, "pim.relation_unreadable");
    };
    let mut next = base.clone();
    if let Some(t) = s(&m, "type") {
        next.code = t;
    }
    if m.contains_key("side") {
        next.side = match parse_side(&m) {
            Ok(s) => s,
            Err(r) => return r,
        };
    }
    if m.contains_key("term_gender") {
        next.term_gender = match parse_gender(&m) {
            Ok(g) => g,
            Err(r) => return r,
        };
    }
    // the facts the row keeps are the others: this fact (every row that says it) is being replaced
    let same = ops::rows_of_same_edge(&rows.iter().map(RelRow::row).collect::<Vec<_>>(), id);
    let others: Vec<Edge> = rows
        .iter()
        .filter(|r| !same.contains(&r.id))
        .map(|r| r.edge.clone())
        .collect();
    let canon = match ops::plan_add(&others, &next) {
        Ok(e) => e,
        Err(e) => return add_error(e),
    };
    // only a person confirms or keeps `manual`; an agent's edit of anything stays a proposal
    let source = if is_person(&c.act) {
        "manual"
    } else {
        "proposed"
    };
    if let Err(e) = app.store.rel_replace(&c.scope, id, &canon, source).await {
        return db(e);
    }
    // an import may have written the pair both ways: the other rows were the same fact
    let dup: Vec<i64> = same.into_iter().filter(|r| *r != id).collect();
    if !dup.is_empty()
        && let Err(e) = app.store.rel_delete(&c.scope, &dup).await
    {
        return db(e);
    }
    app.mirror.touch();
    let r = match roster(&app, &c.scope).await {
        Ok(r) => r,
        Err(r) => return r,
    };
    ok(edge_json(&r, c.ego, Some(id), &canon, source))
}

async fn remove(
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
    let rows = match app.store.rel_rows(&c.scope).await {
        Ok(r) => r,
        Err(e) => return db(e),
    };
    let ids = ops::rows_of_same_edge(&rows.iter().map(RelRow::row).collect::<Vec<_>>(), id);
    if ids.is_empty() {
        return detail(404, "not found");
    }
    match app.store.rel_delete(&c.scope, &ids).await {
        Ok(n) => {
            app.mirror.touch();
            ok(json!({"deleted": n}))
        }
        Err(e) => db(e),
    }
}

/// The card of ANY person of the scope (not only mine): who is what to them, and how the people around them are related to each other.
/// Every entry says whose relation it is (`scope`) and links to the card of the other person.
async fn tree(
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
    match app.store.person_in_scope(&c.scope, id).await {
        Ok(true) => {}
        Ok(false) => return detail(404, "not found"),
        Err(e) => return db(e),
    }
    let (rows, roster) = match (
        app.store.rel_rows(&c.scope).await,
        roster(&app, &c.scope).await,
    ) {
        (Ok(a), Ok(b)) => (a, b),
        (Err(e), _) => return db(e),
        (_, Err(r)) => return r,
    };
    let canon = canonical_rows(&rows);
    let sources: BTreeMap<(i64, i64, String), String> = canon
        .iter()
        .map(|(_, e, s)| ((e.from, e.to, e.code.clone()), s.clone()))
        .collect();
    let source_of = |e: &Edge| {
        sources
            .get(&(e.from, e.to, e.code.clone()))
            .or_else(|| {
                sources.get(&(
                    e.to,
                    e.from,
                    rel::inverse(&e.code).unwrap_or_default().to_string(),
                ))
            })
            .cloned()
            .unwrap_or_default()
    };
    let edges: Vec<Edge> = canon.iter().map(|(_, e, _)| e.clone()).collect();
    let mut out: Vec<Value> = rel::both(&edges)
        .into_iter()
        .filter(|e| e.to == id)
        .map(|e| {
            json!({"person_id": e.from, "name": name(&roster, e.from), "is": e.code, "of": id, "side": e.side,
                   "term_gender": e.term_gender.map(|g| g.to_string()), "source": source_of(&e),
                   "scope": ops::scope_of(&e, c.ego).as_str(), "link": tree_link(e.from)})
        })
        .collect();
    out.sort_by_key(|v| (v["person_id"].as_i64(), v["is"].as_str().map(String::from)));
    // the people around them, and how those relate to each other ("Dora is Gino's partner"), canonical and once
    let around: Vec<Value> = ops::among_others(&edges, id)
        .iter()
        .map(|e| edge_json(&roster, c.ego, None, e, &source_of(e)))
        .collect();
    ok(
        json!({"person_id": id, "is_me": c.ego == Some(id), "relations": out, "among_others": around}),
    )
}

// ── suggestions ──────────────────────────────────────────────────────────────

/// What the accepted relations imply and nobody has said: "A is the partner of B, C is B's child" suggests "A is C's parent". The
/// premises are edges a person wrote or confirmed; what already exists (proposals included) is not suggested again.
async fn compute_suggestions(app: &App, c: &Ctx) -> R<(Vec<ops::Suggestion>, Roster)> {
    let rows = app.store.rel_rows(&c.scope).await.map_err(db)?;
    let all: Vec<Edge> = rows.iter().map(|r| r.edge.clone()).collect();
    let accepted: Vec<Edge> = rows
        .iter()
        .filter(|r| r.source != "proposed")
        .map(|r| r.edge.clone())
        .collect();
    Ok((
        ops::suggest_parentage(&accepted, &all),
        roster(app, &c.scope).await?,
    ))
}

fn suggestion_json(r: &Roster, ego: Option<i64>, id: Option<i64>, s: &ops::Suggestion) -> Value {
    let mut v = edge_json(r, ego, id, &s.edge, "proposed");
    v["why"] = json!("partner_of_a_parent");
    v["via_person_id"] = json!(s.via);
    v
}

/// Reads the suggestions without writing anything. `?person_id=` keeps the ones that name that person.
async fn suggestions(
    State(app): State<App>,
    h: Extension<Verified>,
    RawQuery(q): RawQuery,
) -> Response {
    let p = pairs(q);
    let c = match open(&app, &h, one(&p, "user_id").unwrap_or("")).await {
        Ok(c) => c,
        Err(r) => return r,
    };
    let only = one(&p, "person_id").and_then(|v| v.parse::<i64>().ok());
    let (list, roster) = match compute_suggestions(&app, &c).await {
        Ok(x) => x,
        Err(r) => return r,
    };
    let items: Vec<Value> = list
        .iter()
        .filter(|s| only.is_none_or(|i| s.edge.from == i || s.edge.to == i))
        .map(|s| suggestion_json(&roster, c.ego, None, s))
        .collect();
    ok(json!({"suggestions": items}))
}

/// Writes the suggestions as `proposed` rows, for ANY caller: a person who asks for them still gets proposals, which they confirm or
/// delete one by one (`PATCH` with an empty body confirms; only a person's `PATCH` does). Nothing here can write `manual`.
async fn propose(State(app): State<App>, h: Extension<Verified>, body: Bytes) -> Response {
    let m = if body.is_empty() {
        Map::new()
    } else {
        match body_json(&body) {
            Ok(m) => m,
            Err(r) => return r,
        }
    };
    let c = match open(&app, &h, &s(&m, "user_id").unwrap_or_default()).await {
        Ok(c) => c,
        Err(r) => return r,
    };
    let (list, roster) = match compute_suggestions(&app, &c).await {
        Ok(x) => x,
        Err(r) => return r,
    };
    let mut written = Vec::new();
    for s in &list {
        match app.store.rel_insert(&c.scope, &s.edge, "proposed").await {
            Ok(id) => written.push(suggestion_json(&roster, c.ego, Some(id), s)),
            // somebody wrote the same row between the read and the insert: it is there, which is what was asked
            Err(StoreError::Conflict) => {}
            Err(e) => return db(e),
        }
    }
    if !written.is_empty() {
        app.mirror.touch();
    }
    ok(json!({"proposed": written.len(), "relations": written}))
}

// ── aliases ──────────────────────────────────────────────────────────────────

fn alias_json(a: &eri_pim_store::relations::AliasRow) -> Value {
    json!({"id": a.id, "person_id": a.person_id, "alias": a.alias, "kind": a.kind, "mine": a.seen_by.is_some()})
}

async fn aliases(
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
    match app.store.aliases(&c.scope, Some(id)).await {
        // the labels of somebody else are not mine to read
        Ok(rows) => ok(
            json!({"aliases": rows.iter().filter(|a| a.seen_by.is_none_or(|s| Some(s) == c.ego)).map(alias_json).collect::<Vec<_>>()}),
        ),
        Err(e) => db(e),
    }
}

async fn add_alias(
    State(app): State<App>,
    h: Extension<Verified>,
    Path(id): Path<i64>,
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
    let Some(alias) = s(&m, "alias") else {
        return detail(422, "alias is required");
    };
    let kind = s(&m, "kind").unwrap_or_else(|| "nickname".into());
    if !["nickname", "label", "former_name"].contains(&kind.as_str()) {
        return detail(422, "pim.bad_alias_kind");
    }
    let langs: Vec<Kinship> = ["it", "en"]
        .iter()
        .filter_map(|l| rel::kinship(l))
        .collect();
    let norm = match ops::alias_norm(&alias, &langs) {
        Ok(n) => n,
        Err(AliasError::Empty) => return detail(422, "pim.alias_empty"),
        Err(AliasError::TooLong) => return detail(422, "pim.alias_too_long"),
        Err(AliasError::ReservedWord) => return detail(422, "pim.alias_reserved"),
    };
    // a label is how THIS caller names somebody; a nickname is anybody's. Only the caller's own person may be a speaker.
    let mine = m
        .get("mine")
        .and_then(Value::as_bool)
        .unwrap_or(kind == "label");
    let seen_by = if mine {
        match ego(&c) {
            Ok(e) => Some(e),
            Err(r) => return r,
        }
    } else if kind == "label" {
        return detail(422, "pim.label_is_mine");
    } else {
        None
    };
    match app
        .store
        .alias_insert(&c.scope, id, alias.trim(), &norm, &kind, seen_by)
        .await
    {
        Ok(new) => {
            app.mirror.touch();
            ok(
                json!({"id": new, "person_id": id, "alias": alias.trim(), "kind": kind, "mine": seen_by.is_some()}),
            )
        }
        Err(e) => db(e),
    }
}

async fn remove_alias(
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
    // somebody else's label is not mine to delete
    let rows = match app.store.aliases(&c.scope, None).await {
        Ok(r) => r,
        Err(e) => return db(e),
    };
    match rows.iter().find(|a| a.id == id) {
        Some(a) if a.seen_by.is_none_or(|s| Some(s) == c.ego) => {}
        _ => return detail(404, "not found"),
    }
    match app.store.alias_delete(&c.scope, id).await {
        Ok(true) => {
            app.mirror.touch();
            ok(json!({"deleted": 1}))
        }
        Ok(false) => detail(404, "not found"),
        Err(e) => db(e),
    }
}

// ── "this is me" ─────────────────────────────────────────────────────────────

/// The scope must be the caller's own: "I" is a person of one's own address book. In a shared book a user is a `member`
/// person, which is not this route's business.
fn own_scope(c: &Ctx) -> R<()> {
    if c.scope == c.act.person {
        Ok(())
    } else {
        Err(detail(422, "pim.self_personal_only"))
    }
}

/// `PUT /v1/pim/people/{id}/self`: mark this contact as the person "I" am (the one `my father` is resolved from). A person's act:
/// an agent or a service gets `403 pim.person_required`. Whoever was marked before is unmarked; the answer names them.
async fn set_self(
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
    if !is_person(&c.act) {
        return detail(403, "pim.person_required");
    }
    if let Err(r) = own_scope(&c) {
        return r;
    }
    match app.store.set_self(&c.scope, id).await {
        Ok(prev) => {
            app.mirror.touch();
            ok(json!({"person_id": id, "is_self": true, "previous": prev.filter(|x| *x != id)}))
        }
        Err(e) => db(e),
    }
}

/// `DELETE /v1/pim/people/{id}/self`: this contact is not "me" (any more). A person's act too.
async fn clear_self(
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
    if !is_person(&c.act) {
        return detail(403, "pim.person_required");
    }
    if let Err(r) = own_scope(&c) {
        return r;
    }
    match app.store.clear_self(&c.scope, id).await {
        Ok(changed) => {
            if changed {
                app.mirror.touch();
            }
            ok(json!({"person_id": id, "is_self": false, "changed": changed}))
        }
        Err(e) => db(e),
    }
}

// ── who do you mean? ─────────────────────────────────────────────────────────

struct Ground {
    roster: Roster,
    edges: Vec<Edge>,
    aliases: Vec<eri_pim_core::relations::Alias>,
}

/// What the resolver reads: every person, the callers' aliases, and the caller's own edges that a person has accepted (a proposal does
/// not answer, and neither does a relation between two other people).
async fn ground(app: &App, c: &Ctx) -> R<Ground> {
    let rows = app.store.rel_rows(&c.scope).await.map_err(db)?;
    let al = app.store.aliases(&c.scope, None).await.map_err(db)?;
    let accepted: Vec<Edge> = rows
        .into_iter()
        .filter(|r| r.source != "proposed")
        .map(|r| r.edge)
        .collect();
    // and only the ones that are mine: a relation between two other people never answers "call grandma"
    let edges = c
        .ego
        .map(|me| ops::mine_only(&accepted, me))
        .unwrap_or_default();
    Ok(Ground {
        roster: roster(app, &c.scope).await?,
        edges,
        aliases: as_aliases(&al),
    })
}

fn answer(g: &Ground, ego: i64, r: Resolved) -> Response {
    match r {
        Resolved::Unique(id) => {
            ok(json!({"status": "unique", "person_id": id, "name": name(&g.roster, id)}))
        }
        Resolved::NotFound => ok(json!({"status": "not_found", "candidates": []})),
        Resolved::Ask(ids) => {
            let cands: Vec<Value> = ops::describe(ego, &ids, &g.edges, &g.aliases)
                .into_iter()
                .map(|c| {
                    json!({"person_id": c.id, "name": name(&g.roster, c.id), "relation": c.relation, "side": c.side,
                           "term_gender": c.term_gender.map(|g| g.to_string()), "aliases": c.aliases})
                })
                .collect();
            ok(json!({"status": "ask", "candidates": cands}))
        }
    }
}

async fn resolve_q(
    State(app): State<App>,
    h: Extension<Verified>,
    RawQuery(q): RawQuery,
) -> Response {
    let p = pairs(q);
    let c = match open(&app, &h, one(&p, "user_id").unwrap_or("")).await {
        Ok(c) => c,
        Err(r) => return r,
    };
    let Some(text) = one(&p, "q").filter(|t| !t.trim().is_empty() && t.len() <= 200) else {
        return detail(422, "q is required (up to 200 characters)");
    };
    let (ego, langs) = match (ego(&c), langs(&p)) {
        (Ok(e), Ok(l)) => (e, l),
        (Err(r), _) | (_, Err(r)) => return r,
    };
    let g = match ground(&app, &c).await {
        Ok(g) => g,
        Err(r) => return r,
    };
    let r = rel::resolve(text, ego, &g.roster.refs, &g.aliases, &g.edges, &langs);
    answer(&g, ego, r)
}

async fn choose(State(app): State<App>, h: Extension<Verified>, body: Bytes) -> Response {
    let m = match body_json(&body) {
        Ok(m) => m,
        Err(r) => return r,
    };
    let c = match open(&app, &h, &s(&m, "user_id").unwrap_or_default()).await {
        Ok(c) => c,
        Err(r) => return r,
    };
    let Some(text) = s(&m, "answer").filter(|t| !t.trim().is_empty() && t.len() <= 200) else {
        return detail(422, "answer is required (up to 200 characters)");
    };
    let choices: Vec<i64> = m
        .get("choices")
        .and_then(Value::as_array)
        .map(|a| a.iter().filter_map(Value::as_i64).collect())
        .unwrap_or_default();
    if choices.is_empty() || choices.len() > 50 {
        return detail(422, "choices is required (1 to 50 person ids)");
    }
    let p = vec![(
        "lang".to_string(),
        s(&m, "lang").unwrap_or_else(|| "it,en".into()),
    )];
    let (ego, langs) = match (ego(&c), langs(&p)) {
        (Ok(e), Ok(l)) => (e, l),
        (Err(r), _) | (_, Err(r)) => return r,
    };
    let g = match ground(&app, &c).await {
        Ok(g) => g,
        Err(r) => return r,
    };
    let r = rel::follow_up(
        &text,
        ego,
        &choices,
        &g.roster.refs,
        &g.aliases,
        &g.edges,
        &langs,
    );
    answer(&g, ego, r)
}

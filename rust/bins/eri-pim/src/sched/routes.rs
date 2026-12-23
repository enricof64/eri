// SPDX-License-Identifier: MPL-2.0
//! `/v1/pim/sched/*`: what a person does about invitations (see the ledger, confirm an address, approve what an agent proposed,
//! allow invitations on an event that was imported) and the one door through which the mail layer hands over what arrived.

use super::{Sched, Writer};
use crate::{App, Verified, detail, ok};
use axum::Router;
use axum::body::Bytes;
use axum::extract::{Extension, Path, State};
use axum::response::Response;
use axum::routing::{get, post};
use eri_pim_core::ical;
use eri_pim_sched::gate::{self, Who};
use eri_pim_sched::intent::{self, Intent, Method};
use eri_pim_sched::itip;
use eri_pim_store::cal::ObjPut;
use eri_pim_store::dav::Cond;
use serde_json::{Value, json};

pub fn routes() -> Router<App> {
    Router::new()
        .route("/v1/pim/sched/ledger", get(ledger))
        .route("/v1/pim/sched/confirm", post(confirm))
        .route("/v1/pim/sched/enable", post(enable))
        .route("/v1/pim/sched/proposals/{id}/approve", post(approve))
        .route("/v1/pim/sched/inbound", post(inbound))
}

fn writer(v: &Verified) -> Result<(Writer, bool), Response> {
    let Ok(a) = &v.0 else {
        return Err(detail(403, "pim.actor_required"));
    };
    Ok((
        Writer {
            person: a.person.clone(),
            via: a.via.clone(),
            impersonator: a.impersonator.clone(),
            service: a.service,
            source: format!("api:{}", a.person),
        },
        a.service,
    ))
}

/// Only a person (not an agent, an impersonation or a service) may answer for themselves.
fn person(v: &Verified) -> Result<Writer, Response> {
    let (w, _) = writer(v)?;
    if gate::who(&w.via, &w.impersonator, w.service) != Who::Person {
        return Err(detail(403, "pim.person_required"));
    }
    Ok(w)
}

fn body(b: &Bytes) -> Result<serde_json::Map<String, Value>, Response> {
    match serde_json::from_slice::<Value>(b) {
        Ok(Value::Object(m)) => Ok(m),
        _ => Err(detail(422, "the body must be a JSON object")),
    }
}

async fn ledger(State(app): State<App>, h: Extension<Verified>) -> Response {
    if !app.enabled {
        return detail(404, "pim.disabled");
    }
    let (w, _) = match writer(&h.0) {
        Ok(w) => w,
        Err(r) => return r,
    };
    match app.sched.store.ledger_list(&w.person, 100).await {
        Ok(rows) => ok(json!({"messages": rows.iter().map(|r| json!({
            "id": r.id, "event": r.uid, "attendee": r.attendee, "method": r.method, "sequence": r.sequence,
            "status": r.status, "reason": r.reason, "at": r.created_at})).collect::<Vec<_>>()})),
        Err(_) => detail(500, "pim.database"),
    }
}

async fn confirm(State(app): State<App>, h: Extension<Verified>, b: Bytes) -> Response {
    if !app.enabled {
        return detail(404, "pim.disabled");
    }
    let w = match person(&h.0) {
        Ok(w) => w,
        Err(r) => return r,
    };
    let m = match body(&b) {
        Ok(m) => m,
        Err(r) => return r,
    };
    let Some(addr) = m
        .get("address")
        .and_then(|v| v.as_str())
        .map(|s| s.trim().to_ascii_lowercase())
        .filter(|s| s.contains('@'))
    else {
        return detail(422, "address is required");
    };
    match app.sched.store.confirm_address(&w.person, &addr).await {
        Ok(()) => ok(json!({"confirmed": addr})),
        Err(_) => detail(500, "pim.database"),
    }
}

async fn find(s: &Sched, person: &str, uid: &str) -> Option<(i64, eri_pim_store::cal::ObjRow)> {
    for c in s.store.calendars_for(person).await.ok()? {
        if !c.writable() || c.owner != person {
            continue;
        }
        if let Ok(Some(o)) = s.store.object_by_uid(c.id, uid).await {
            return Some((c.id, o));
        }
    }
    None
}

/// A person allows invitations on an event the server marked "no scheduling" (an imported one, or one an agent made). Nothing is
/// sent by this: the next edit that changes what attendees plan around is what writes to them.
async fn enable(State(app): State<App>, h: Extension<Verified>, b: Bytes) -> Response {
    if !app.enabled {
        return detail(404, "pim.disabled");
    }
    let w = match person(&h.0) {
        Ok(w) => w,
        Err(r) => return r,
    };
    let m = match body(&b) {
        Ok(m) => m,
        Err(r) => return r,
    };
    let Some(uid) = m.get("uid").and_then(|v| v.as_str()) else {
        return detail(422, "uid is required");
    };
    let Some((cal, o)) = find(&app.sched, &w.person, uid).await else {
        return detail(404, "event not found");
    };
    match app.sched.store.set_sched_mode(cal, &o.href, "person").await {
        Ok(()) => ok(json!({"uid": uid, "invitations": "enabled"})),
        Err(_) => detail(500, "pim.database"),
    }
}

/// A person approves what an agent proposed: the proposal is carried out through the gate as the person's own, if the event is still
/// the one that was proposed about.
async fn approve(State(app): State<App>, h: Extension<Verified>, Path(id): Path<i64>) -> Response {
    if !app.enabled {
        return detail(404, "pim.disabled");
    }
    let w = match person(&h.0) {
        Ok(w) => w,
        Err(r) => return r,
    };
    let s = &app.sched;
    let Ok(Some((cal, uid, intents))) = s.store.proposal_take(&w.person, id).await else {
        return detail(404, "proposal not found");
    };
    let Ok(Some(o)) = s.store.object_by_uid(cal, &uid).await else {
        return detail(409, "the event is gone");
    };
    let Ok(basis) = ical::parse(&o.raw) else {
        return detail(409, "the event cannot be read");
    };
    let now_state = intent::state_hash(&basis);
    let mut list = Vec::new();
    for x in intents.as_array().cloned().unwrap_or_default() {
        let method = match x["method"].as_str() {
            Some("REQUEST") => Method::Request,
            Some("CANCEL") => Method::Cancel,
            _ => continue,
        };
        if x["state_hash"].as_str() != Some(now_state.as_str()) && method == Method::Request {
            return detail(
                409,
                "the event changed since it was proposed: propose again",
            );
        }
        list.push(Intent {
            method,
            uid: uid.clone(),
            recurrence_id: String::new(),
            attendee: x["attendee"].as_str().unwrap_or_default().to_string(),
            sequence: x["sequence"].as_i64().unwrap_or(0),
            state_hash: x["state_hash"].as_str().unwrap_or_default().to_string(),
        });
    }
    // approving is the person's explicit yes to inviting from this event
    if s.store
        .set_sched_mode(cal, &o.href, "person")
        .await
        .is_err()
    {
        return detail(500, "pim.database");
    }
    let (policy, _) = s.policy_for_routes().await;
    match s
        .execute(
            &w,
            Who::Person,
            cal,
            &basis,
            &list,
            true,
            &policy,
            (s.now)(),
        )
        .await
    {
        Ok(out) => ok(
            json!({"sent": out.sent, "dry_run": out.dry_run, "pending": out.pending, "suppressed": out.suppressed}),
        ),
        Err(_) => detail(500, "pim.scheduling"),
    }
}

/// The mail layer hands over a scheduling mail: `{user_id, sender, ics}` where `sender` is the address it verified. Service callers
/// only. An answer (REPLY) from the verified sender is recorded on the organizer's event (the data path: it sends nothing, to nobody,
/// and nothing replies); anything else (a request, a cancellation, a counter-proposal, an answer "from" somebody else) becomes an
/// item in the inbox for the person.
async fn inbound(State(app): State<App>, h: Extension<Verified>, b: Bytes) -> Response {
    if !app.enabled {
        return detail(404, "pim.disabled");
    }
    match &h.0.0 {
        Ok(a) if a.service => {}
        _ => return detail(403, "pim.service_only"),
    }
    let m = match body(&b) {
        Ok(m) => m,
        Err(r) => return r,
    };
    let (Some(user), Some(sender), Some(ics)) = (
        m.get("user_id")
            .and_then(|v| v.as_str())
            .map(|s| s.trim().to_ascii_lowercase()),
        m.get("sender")
            .and_then(|v| v.as_str())
            .map(|s| s.trim().to_ascii_lowercase()),
        m.get("ics").and_then(|v| v.as_str()),
    ) else {
        return detail(422, "user_id, sender and ics are required");
    };
    let Ok(msg) = itip::parse(ics.as_bytes()) else {
        return detail(422, "not a scheduling message");
    };
    let uid = msg
        .cal
        .items()
        .first()
        .and_then(|c| c.prop("UID"))
        .map(|l| l.value.trim().to_string())
        .unwrap_or_default();
    let s = &app.sched;
    if msg.method == "REPLY"
        && let Some((cal, o)) = find(s, &user, &uid).await
        && let Ok(stored) = ical::parse(&o.raw)
        && let Some(updated) = itip::apply_reply(&stored, &msg.cal, &sender)
    {
        let put = s
            .store
            .put_object(
                cal,
                &o.href,
                updated.to_string_canonical().as_bytes(),
                &Cond {
                    if_match: Some(o.etag.clone()),
                    ..Cond::default()
                },
                &format!("itip:{sender}"),
            )
            .await;
        if matches!(put, Ok(ObjPut::Updated(_))) {
            app.mirror.touch();
            return ok(json!({"applied": true}));
        }
    }
    match s
        .store
        .inbox_insert(&user, &uid, &msg.method, &sender, ics.as_bytes())
        .await
    {
        Ok(id) => ok(json!({"applied": false, "inbox": id})),
        Err(_) => detail(500, "pim.database"),
    }
}

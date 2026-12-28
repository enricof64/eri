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
use eri_pim_sched::{imip, itip};
use eri_pim_store::cal::ObjPut;
use eri_pim_store::dav::Cond;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

pub fn routes() -> Router<App> {
    Router::new()
        .route("/v1/pim/sched/ledger", get(ledger))
        .route("/v1/pim/sched/confirm", post(confirm))
        .route("/v1/pim/sched/enable", post(enable))
        .route("/v1/pim/sched/proposals/{id}/approve", post(approve))
        .route("/v1/pim/sched/inbound", post(inbound))
        .route("/v1/pim/sched/inbox", get(inbox))
        .route("/v1/pim/sched/inbox/{id}/accept", post(accept))
        .route("/v1/pim/sched/inbox/{id}/dismiss", post(dismiss))
        .route("/v1/pim/sched/rsvp", post(rsvp))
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
    let (Some(user), Some(sender)) = (
        m.get("user_id")
            .and_then(|v| v.as_str())
            .map(|s| s.trim().to_ascii_lowercase()),
        m.get("sender")
            .and_then(|v| v.as_str())
            .map(|s| s.trim().to_ascii_lowercase()),
    ) else {
        return detail(422, "user_id, sender and ics (or mime) are required");
    };
    // the calendar part, either handed over already (`ics`) or found in the whole mail (`mime`, RFC 5322 text)
    let ics_owned: String;
    let ics: &str = if let Some(i) = m.get("ics").and_then(|v| v.as_str()) {
        i
    } else if let Some(raw) = m.get("mime").and_then(|v| v.as_str()) {
        let Some(found) = imip::extract(raw.as_bytes()) else {
            return detail(422, "no calendar part in the mail");
        };
        ics_owned = String::from_utf8_lossy(&found.ics).into_owned();
        // what the part announces must be what the calendar says: a mismatch is a message built to be read two ways
        let said = itip::parse(ics_owned.as_bytes())
            .map(|x| x.method)
            .unwrap_or_default();
        if !found.announced_method.is_empty() && found.announced_method != said {
            return detail(422, "the announced method and the calendar's method differ");
        }
        &ics_owned
    } else {
        return detail(422, "user_id, sender and ics (or mime) are required");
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
    // the same mail delivered twice is one item
    if let Ok(Some(id)) = s
        .store
        .inbox_seen(&user, &sender, &msg.method, ics.as_bytes())
        .await
    {
        return ok(json!({"applied": false, "inbox": id, "duplicate": true}));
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

/// What the person sees of the inbox: who sent it, what it asks, and whether the sender is the organizer it names (an invitation whose
/// organizer is somebody else cannot be accepted).
async fn inbox(State(app): State<App>, h: Extension<Verified>) -> Response {
    if !app.enabled {
        return detail(404, "pim.disabled");
    }
    let w = match person(&h.0) {
        Ok(w) => w,
        Err(r) => return r,
    };
    match app.sched.store.inbox_list(&w.person, 100).await {
        Ok(rows) => ok(json!({"items": rows.iter().map(|r| {
            let m = itip::parse(&r.raw).ok();
            let org = m.as_ref().and_then(|m| intent::organizer(&m.cal));
            let first = m.as_ref().and_then(|m| m.cal.items().first().map(|c| {
                let t = |n: &str| c.prop(n).map(|l| eri_pim_core::content::unescape_text(&l.value)).unwrap_or_default();
                (c.name.clone(), t("SUMMARY"), c.prop("DTSTART").map(|l| l.value.clone()).unwrap_or_default())
            }));
            json!({"id": r.id, "uid": r.uid, "method": r.method, "sender": r.sender, "status": r.status, "received_at": r.received_at,
                "organizer_is_sender": org.as_deref() == Some(r.sender.as_str()),
                "component": first.as_ref().map(|f| f.0.clone()), "title": first.as_ref().map(|f| f.1.clone()), "start": first.as_ref().map(|f| f.2.clone())})
        }).collect::<Vec<_>>()})),
        Err(_) => detail(500, "pim.database"),
    }
}

async fn dismiss(State(app): State<App>, h: Extension<Verified>, Path(id): Path<i64>) -> Response {
    if !app.enabled {
        return detail(404, "pim.disabled");
    }
    let w = match person(&h.0) {
        Ok(w) => w,
        Err(r) => return r,
    };
    match app
        .sched
        .store
        .inbox_close(&w.person, id, "dismissed")
        .await
    {
        Ok(true) => ok(json!({"dismissed": id})),
        Ok(false) => detail(409, "the item is not new"),
        Err(_) => detail(500, "pim.database"),
    }
}

/// A person accepts what arrived by mail: an invitation becomes an event in their calendar, an update replaces the one they have (only
/// a higher `SEQUENCE`, only from the organizer), a cancellation marks it cancelled. It is written through the data path, never the
/// scheduling one: it marks nothing for invitations and **sends nothing**, not even an answer to the organizer (that is a message of
/// its own, a separate step).
async fn accept(State(app): State<App>, h: Extension<Verified>, Path(id): Path<i64>) -> Response {
    if !app.enabled {
        return detail(404, "pim.disabled");
    }
    let w = match person(&h.0) {
        Ok(w) => w,
        Err(r) => return r,
    };
    let s = &app.sched;
    let Ok(Some(row)) = s.store.inbox_get(&w.person, id).await else {
        return detail(404, "inbox item not found");
    };
    if row.status != "new" {
        return detail(409, "the item is not new");
    }
    let Ok(msg) = itip::parse(&row.raw) else {
        return detail(409, "the item cannot be read");
    };
    if !matches!(msg.method.as_str(), "REQUEST" | "CANCEL") {
        return detail(422, "pim.not_acceptable");
    }
    // the mail layer verified `sender`; an invitation must come from the organizer it names
    if intent::organizer(&msg.cal).as_deref() != Some(row.sender.as_str()) {
        return detail(409, "pim.organizer_mismatch");
    }
    let mut stored = msg.cal.clone();
    stored.root.props.retain(|l| l.name != "METHOD");
    for c in &mut stored.root.children {
        // what an outsider writes is data: our own private extensions are never taken from it
        c.props.retain(|l| !l.name.starts_with("X-ERI-"));
    }
    if stored.items().first().is_none_or(|c| c.name != "VEVENT") {
        return detail(422, "only events are accepted by mail");
    }
    let existing = find(s, &w.person, &row.uid).await;
    let (cal, href, cond, bytes) = match (msg.method.as_str(), existing) {
        ("REQUEST", None) => {
            let Ok(Some(c)) = s.store.calendar_at(&w.person, &w.person, "calendar").await else {
                return detail(409, "no calendar to put it in");
            };
            let digest = Sha256::digest(row.uid.as_bytes());
            let href = format!(
                "{}.ics",
                digest
                    .iter()
                    .take(12)
                    .map(|b| format!("{b:02x}"))
                    .collect::<String>()
            );
            (
                c.id,
                href,
                Cond {
                    if_none_match_star: true,
                    ..Cond::default()
                },
                stored.to_string_canonical().into_bytes(),
            )
        }
        ("REQUEST", Some((cal, o))) => {
            let Ok(old) = ical::parse(&o.raw) else {
                return detail(409, "the event cannot be read");
            };
            if intent::organizer(&old).as_deref() != Some(row.sender.as_str()) {
                return detail(409, "pim.organizer_mismatch");
            }
            if itip::sequence(&stored) <= itip::sequence(&old) {
                return detail(409, "pim.stale_update");
            }
            (
                cal,
                o.href.clone(),
                Cond {
                    if_match: Some(o.etag.clone()),
                    ..Cond::default()
                },
                stored.to_string_canonical().into_bytes(),
            )
        }
        ("CANCEL", Some((cal, o))) => {
            let Ok(old) = ical::parse(&o.raw) else {
                return detail(409, "the event cannot be read");
            };
            if intent::organizer(&old).as_deref() != Some(row.sender.as_str()) {
                return detail(409, "pim.organizer_mismatch");
            }
            let seq = itip::sequence(&msg.cal)
                .max(itip::sequence(&old))
                .to_string();
            let mut out = old.clone();
            for c in out.root.children.iter_mut().filter(|c| c.name == "VEVENT") {
                c.props
                    .retain(|l| l.name != "STATUS" && l.name != "SEQUENCE");
                c.props
                    .push(eri_pim_core::content::Line::new("STATUS", "CANCELLED"));
                c.props
                    .push(eri_pim_core::content::Line::new("SEQUENCE", &seq));
            }
            (
                cal,
                o.href.clone(),
                Cond {
                    if_match: Some(o.etag.clone()),
                    ..Cond::default()
                },
                out.to_string_canonical().into_bytes(),
            )
        }
        ("CANCEL", None) => return detail(404, "the event is not in your calendars"),
        _ => return detail(422, "pim.not_acceptable"),
    };
    let put = s
        .store
        .put_object(cal, &href, &bytes, &cond, &format!("itip:{}", row.sender))
        .await;
    match put {
        Ok(ObjPut::Created(_) | ObjPut::Updated(_)) => {
            let _ = s.store.inbox_close(&w.person, id, "applied").await;
            app.mirror.touch();
            ok(json!({"applied": true, "uid": row.uid, "method": msg.method}))
        }
        Ok(ObjPut::PreconditionFailed) => detail(409, "the event changed meanwhile: try again"),
        Ok(ObjPut::UidConflict(_)) => detail(409, "another event has this uid"),
        Ok(ObjPut::WrongComponent) => detail(422, "the calendar does not take this"),
        Err(_) => detail(500, "pim.database"),
    }
}

/// A person answers an invitation they hold (`{"uid", "partstat": ACCEPTED | DECLINED | TENTATIVE}`): their own `ATTENDEE` line records
/// it in their calendar (the data path: it marks nothing and invites nobody), and, scheduling being on, a `REPLY` goes to the organizer
/// only, through the ledger and the same switches as an invitation. A person only; an agent or a service gets 403.
async fn rsvp(State(app): State<App>, h: Extension<Verified>, b: Bytes) -> Response {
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
    let partstat = m
        .get("partstat")
        .and_then(|v| v.as_str())
        .map(|s| s.trim().to_ascii_uppercase())
        .filter(|s| matches!(s.as_str(), "ACCEPTED" | "DECLINED" | "TENTATIVE"));
    let Some(partstat) = partstat else {
        return detail(422, "partstat must be ACCEPTED, DECLINED or TENTATIVE");
    };
    let s = &app.sched;
    let Some((cal, o)) = find(s, &w.person, uid).await else {
        return detail(404, "event not found");
    };
    let Ok(mut stored) = ical::parse(&o.raw) else {
        return detail(409, "the event cannot be read");
    };
    let Some(organizer) = intent::organizer(&stored) else {
        return detail(409, "pim.no_organizer");
    };
    let own = s.addresses_of(&w.person);
    let attendees = intent::attendees(&stored);
    let Some(own_addr) = own
        .iter()
        .find(|a| attendees.iter().any(|t| &t.addr == *a))
        .cloned()
    else {
        return detail(409, "pim.not_an_attendee");
    };
    if own.contains(&organizer) {
        return detail(409, "pim.you_organize");
    }
    // the person's own copy first, through the data path (no gate: this write invites nobody)
    let mut changed = false;
    for c in stored
        .root
        .children
        .iter_mut()
        .filter(|c| c.name == "VEVENT")
    {
        for l in c.props.iter_mut().filter(|l| {
            l.name == "ATTENDEE" && intent::addr_of(l).as_deref() == Some(own_addr.as_str())
        }) {
            if l.param("PARTSTAT")
                .map(|v| v.to_ascii_uppercase())
                .as_deref()
                != Some(partstat.as_str())
            {
                l.params
                    .retain(|(k, _)| !k.eq_ignore_ascii_case("PARTSTAT"));
                l.params.push(("PARTSTAT".into(), vec![partstat.clone()]));
                changed = true;
            }
        }
    }
    if changed {
        let put = s
            .store
            .put_object(
                cal,
                &o.href,
                stored.to_string_canonical().as_bytes(),
                &Cond {
                    if_match: Some(o.etag.clone()),
                    ..Cond::default()
                },
                &w.source,
            )
            .await;
        match put {
            Ok(ObjPut::Updated(_)) => app.mirror.touch(),
            Ok(ObjPut::PreconditionFailed) => {
                return detail(409, "the event changed meanwhile: try again");
            }
            _ => return detail(500, "pim.database"),
        }
    }
    match s.rsvp(&w, cal, &stored, &own_addr, &partstat).await {
        Ok(a) => ok(
            json!({"uid": uid, "partstat": partstat, "answer": a.as_str(),
            "reason": match &a { super::Answer::Suppressed(r) => r.as_str(), _ => "" }}),
        ),
        Err(_) => detail(500, "pim.scheduling"),
    }
}

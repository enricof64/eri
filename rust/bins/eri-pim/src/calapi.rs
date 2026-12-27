// SPDX-License-Identifier: MPL-2.0
//! `/v1/calendar/*`: the contract of docs/dev/eri-pim-contract.md section 3.2, served from schema `pim`.
//!
//! Events are read from the person's own calendars and the ones shared with them, recurrences expanded; writes edit the
//! stored object (a new object is written as UTC). Birthdays come from ONE source, the birthday of the cards (a derived,
//! read-only calendar, never stored): neither a `special_date` row nor a reminder ever becomes a calendar event, so a
//! birthday is never listed twice. Nothing here can contact an attendee: attendees are data.

use crate::sched::guests::{self as calguests, Guest};
use crate::{Actor, App, Verified, detail, ok};
use axum::Router;
use axum::body::Bytes;
use axum::extract::{Extension, Path, RawQuery, State};
use axum::http::{HeaderValue, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::get;
use chrono::{DateTime, Datelike, Duration, FixedOffset, NaiveDate, NaiveDateTime, TimeZone, Utc};
use eri_pim_core::content::{Line, escape_text};
use eri_pim_core::ical::{self, Calendar, Component};
use eri_pim_core::recur::{self, Instance, When, Zone};
use eri_pim_store::cal::{CalInfo, ObjPut};
use eri_pim_store::dav::Cond;
use percent_encoding::percent_decode_str;
use serde_json::{Map, Value, json};

pub fn routes() -> Router<App> {
    Router::new()
        .route("/v1/calendar/calendars", get(list_calendars))
        .route("/v1/calendar/events", get(list_events).post(create_event))
        .route(
            "/v1/calendar/events/{uid}",
            get(get_event).patch(update_event).delete(delete_event),
        )
}

type R<T> = Result<T, Response>;

/// Who wrote, for the change journal (`eri_pim_store::sync::origin_of`): a person's own call is `api:`; an agent token, an
/// impersonation or a service credential is `agent:`, which is never allowed to put guests on a remote calendar.
fn who_tag(act: &Actor, scope: &str) -> String {
    if act.service
        || !act.impersonator.is_empty()
        || matches!(
            act.via.as_str(),
            "mcp-token" | "impersonation" | "service-token"
        )
    {
        format!("agent:{scope}")
    } else {
        format!("api:{scope}")
    }
}

const BIRTHDAYS: &str = "Birthdays (from contacts)";

fn coded(status: u16, msg: &str, code: &str) -> Response {
    let mut r = detail(status, msg);
    if let Ok(v) = HeaderValue::from_str(code) {
        r.headers_mut().insert("x-error-code", v);
    }
    r
}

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

fn s(m: &Map<String, Value>, k: &str) -> Option<String> {
    m.get(k).and_then(|v| v.as_str()).map(String::from)
}

async fn open(
    app: &App,
    h: &Extension<Verified>,
    user_id: &str,
) -> R<(Actor, String, Vec<CalInfo>)> {
    if !app.enabled {
        return Err(detail(404, "pim.disabled"));
    }
    let Ok(act) = &h.0.0 else {
        return Err(detail(403, "pim.actor_required"));
    };
    let act = act.clone();
    let u = user_id.trim().to_lowercase();
    let scope = if u.is_empty() { act.default_scope() } else { u };
    if !act.can_use(&scope) {
        return Err(detail(403, "pim.scope_not_allowed"));
    }
    let cals = app
        .store
        .calendars_for(&scope)
        .await
        .map_err(|_| detail(500, "pim.database"))?;
    let cals: Vec<CalInfo> = cals
        .into_iter()
        .filter(|c| c.components.iter().any(|k| k == "VEVENT"))
        // the task-deadlines calendar is a view for a phone's calendar app (CalDAV only): here the tasks are already their own
        // list, so listing it would show every deadline twice in the brief, the assistant and the booking busy time
        .filter(|c| !(c.source == "import" && c.slug == eri_pim_dates::DUE_SLUG))
        .collect();
    if cals.is_empty() {
        return Err(detail(
            503,
            &format!("calendar not configured for profile '{scope}'"),
        ));
    }
    Ok((act, scope, cals))
}

fn reason(c: &CalInfo) -> &'static str {
    if c.source == "import" {
        "subscribed"
    } else if !c.access.can_write() {
        "read_only"
    } else {
        ""
    }
}

/// With the special-dates calendar present, birthdays come from it as ordinary events: the virtual list would show them twice.
async fn has_special_dates_calendar(app: &App, scope: &str) -> bool {
    app.store
        .calendar_at(scope, scope, eri_pim_dates::SLUG)
        .await
        .is_ok_and(|c| c.is_some_and(|c| c.source == "import"))
}

async fn has_birthdays(app: &App, scope: &str) -> bool {
    if has_special_dates_calendar(app, scope).await {
        return false;
    }
    app.store
        .birthday_rows(scope)
        .await
        .is_ok_and(|r| !r.is_empty())
}

async fn list_calendars(
    State(app): State<App>,
    h: Extension<Verified>,
    RawQuery(q): RawQuery,
) -> Response {
    let p = pairs(q);
    let (_, scope, cals) = match open(&app, &h, one(&p, "user_id").unwrap_or("")).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let mut out: Vec<Value> = cals.iter().map(|c| json!({"name": c.display_name, "owner": c.owner, "writable": c.writable(), "read_only_reason": reason(c)})).collect();
    if has_birthdays(&app, &scope).await {
        out.push(json!({"name": BIRTHDAYS, "owner": scope, "writable": false, "read_only_reason": "derived"}));
    }
    // what this service can do beyond the first contract: a client enables a feature only when it reads it here
    ok(
        json!({"calendars": out, "capabilities": {"guests": true, "series_scopes": ["all", "this"], "occurrence_edit": true,
        "update_fields": ["transparent", "rrule"]}}),
    )
}

// ── bounds and time ──────────────────────────────────────────────────────────────

/// A range bound as the route has always read it: a bare date or a date-time without offset is read in the service's zone, a
/// value with an offset or `Z` keeps it. Returns the instant and the ISO text to print.
fn bound(sv: &str, local: chrono_tz::Tz) -> Option<(DateTime<Utc>, String)> {
    let v = sv.trim().replace('Z', "+00:00");
    if let Ok(d) = DateTime::<FixedOffset>::parse_from_rfc3339(&v) {
        return Some((d.with_timezone(&Utc), d.to_rfc3339()));
    }
    let naive = ["%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"]
        .iter()
        .find_map(|f| NaiveDateTime::parse_from_str(&v, f).ok())
        .or_else(|| {
            NaiveDate::parse_from_str(&v[..v.len().min(10)], "%Y-%m-%d")
                .ok()
                .and_then(|d| d.and_hms_opt(0, 0, 0))
        })?;
    let l = local.from_local_datetime(&naive).earliest()?;
    Some((l.with_timezone(&Utc), l.to_rfc3339()))
}

fn today_midnight(app: &App) -> DateTime<Utc> {
    let d = (app.clock)();
    app.local_tz
        .from_local_datetime(&d.and_hms_opt(0, 0, 0).unwrap_or_default())
        .earliest()
        .map_or_else(Utc::now, |x| x.with_timezone(&Utc))
}

fn event_json(i: &Instance, cal: &str, owner: &str, local: chrono_tz::Tz) -> Value {
    json!({"uid": i.uid, "calendar": cal, "summary": i.summary, "start": i.start.iso(local), "end": i.end.iso(local), "all_day": i.all_day,
           "location": i.location, "description": i.description, "transparent": i.transparent, "owner": owner})
}

/// All the occurrences of the readable calendars in a window, plus the derived birthdays.
async fn events_in(
    app: &App,
    scope: &str,
    cals: &[CalInfo],
    from: DateTime<Utc>,
    to: DateTime<Utc>,
    calendar: Option<&str>,
    owner: Option<&str>,
) -> R<Vec<Value>> {
    let mut out = Vec::new();
    for c in cals {
        if calendar.is_some_and(|n| n != c.display_name)
            || owner.is_some_and(|o| !o.eq_ignore_ascii_case(&c.owner))
        {
            continue;
        }
        let rows = app
            .store
            .objects_in_range(c.id, &from.to_rfc3339(), &to.to_rfc3339(), Some("VEVENT"))
            .await
            .map_err(|_| detail(500, "pim.database"))?;
        for r in rows {
            let Ok(cal) = ical::parse(&r.raw) else {
                continue;
            };
            let (att, lk) = master_of(&cal)
                .map(|m| (calguests::guests_json(m), calguests::linked_uids(m)))
                .unwrap_or_default();
            let people = if lk.is_empty() {
                vec![]
            } else {
                linked_json(app, &c.owner, &lk).await
            };
            let rule = master_of(&cal)
                .and_then(|m| m.prop("RRULE"))
                .map(|l| l.value.clone());
            let recurs = rule.is_some()
                || master_of(&cal).is_some_and(|m| m.prop("RDATE").is_some())
                || cal
                    .items()
                    .iter()
                    .any(|x| x.prop("RECURRENCE-ID").is_some());
            for i in recur::instances(&cal, from, to, app.local_tz, 5000).unwrap_or_default() {
                let mut e = event_json(&i, &c.display_name, &c.owner, app.local_tz);
                e["attendees"] = json!(att);
                e["linked_people"] = json!(people);
                if let Some(r) = &rule {
                    e["recurring"] = json!(true);
                    e["rrule"] = json!(r);
                    e["recurrence_id"] = json!(rid_text(
                        &i.start,
                        i.overridden_from.unwrap_or(i.start_utc),
                        app.local_tz
                    ));
                } else if recurs {
                    // a series whose rule is gone (only overrides) or an RDATE list
                    e["recurring"] = json!(true);
                    e["recurrence_id"] = json!(rid_text(
                        &i.start,
                        i.overridden_from.unwrap_or(i.start_utc),
                        app.local_tz
                    ));
                }
                out.push(e);
            }
        }
    }
    if calendar.is_none_or(|n| n == BIRTHDAYS)
        && owner.is_none_or(|o| o.eq_ignore_ascii_case(scope))
    {
        out.extend(birthday_events(app, scope, from, to).await?);
    }
    out.sort_by(|a, b| a["start"].as_str().cmp(&b["start"].as_str()));
    Ok(out)
}

/// The derived birthday calendar: one all-day yearly event per person with a birthday on their card.
async fn birthday_events(
    app: &App,
    scope: &str,
    from: DateTime<Utc>,
    to: DateTime<Utc>,
) -> R<Vec<Value>> {
    if has_special_dates_calendar(app, scope).await {
        return Ok(Vec::new());
    }
    let rows = app
        .store
        .birthday_rows(scope)
        .await
        .map_err(|_| detail(500, "pim.database"))?;
    let mut out = Vec::new();
    let (y0, y1) = (
        from.with_timezone(&app.local_tz).year() - 1,
        to.with_timezone(&app.local_tz).year() + 1,
    );
    for (pid, name, m, d, _) in rows {
        for y in y0..=y1 {
            let Some(day) = NaiveDate::from_ymd_opt(y, m as u32, d as u32) else {
                continue;
            }; // 29 February in a common year: no event
            let start = When {
                zone: Zone::Date,
                naive: day.and_hms_opt(0, 0, 0).unwrap_or_default(),
            };
            let end = When {
                zone: Zone::Date,
                naive: start.naive + Duration::days(1),
            };
            let (si, ei) = (start.instant(app.local_tz), end.instant(app.local_tz));
            if si < to && ei > from {
                out.push(json!({"uid": format!("birthday-{pid}"), "calendar": BIRTHDAYS, "summary": format!("Birthday: {name}"), "start": start.iso(app.local_tz),
                                "end": end.iso(app.local_tz), "all_day": true, "location": "", "description": "", "transparent": true, "owner": scope}));
            }
        }
    }
    Ok(out)
}

async fn list_events(
    State(app): State<App>,
    h: Extension<Verified>,
    RawQuery(q): RawQuery,
) -> Response {
    let p = pairs(q);
    let (_, scope, cals) = match open(&app, &h, one(&p, "user_id").unwrap_or("")).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let day = today_midnight(&app);
    let (from, from_iso) = match one(&p, "start").filter(|v| !v.is_empty()) {
        Some(v) => match bound(v, app.local_tz) {
            Some(b) => b,
            None => return detail(422, "start is not a date"),
        },
        None => {
            let d = day - Duration::days(7);
            (d, d.with_timezone(&app.local_tz).to_rfc3339())
        }
    };
    let (to, to_iso) = match one(&p, "end").filter(|v| !v.is_empty()) {
        Some(v) => match bound(v, app.local_tz) {
            Some(b) => b,
            None => return detail(422, "end is not a date"),
        },
        None => {
            let d = day + Duration::days(30);
            (d, d.with_timezone(&app.local_tz).to_rfc3339())
        }
    };
    let events = match events_in(
        &app,
        &scope,
        &cals,
        from,
        to,
        one(&p, "calendar").filter(|v| !v.is_empty()),
        one(&p, "calendar_owner").filter(|v| !v.is_empty()),
    )
    .await
    {
        Ok(e) => e,
        Err(r) => return r,
    };
    let mut users: Vec<String> = Vec::new();
    let only = one(&p, "calendar_owner").filter(|v| !v.is_empty());
    for c in cals
        .iter()
        .filter(|c| only.is_none_or(|o| o.eq_ignore_ascii_case(&c.owner)))
    {
        if !users.contains(&c.owner) {
            users.push(c.owner.clone());
        }
    }
    ok(
        json!({"start": from_iso, "end": to_iso, "count": events.len(), "events": events, "users": users}),
    )
}

// ── guests, linked people, the invitation safeguard ───────────────────────────────

/// What a write asks about guests (see `calguests`).
struct Wants {
    guests: Option<Vec<Guest>>,
    linked: Option<Vec<i64>>,
    /// `send_invitations` as sent: only `true` ever lets an invitation out
    send: bool,
    organizer: Option<String>,
}

fn wants(m: &Map<String, Value>) -> R<Wants> {
    let bad = |(code, msg): (&str, &str)| coded(422, msg, code);
    Ok(Wants {
        guests: calguests::guests_of(m).map_err(bad)?,
        linked: calguests::linked_ids_of(m).map_err(bad)?,
        send: calguests::send_of(m).map_err(bad)?.unwrap_or(false),
        organizer: calguests::organizer_of(m).map_err(bad)?,
    })
}

/// The card uids of the people a request links (of the calendar owner's own contacts: anything else is refused, not skipped).
async fn linked_cards(app: &App, owner: &str, ids: &[i64]) -> R<Vec<String>> {
    let mut out = Vec::new();
    for id in ids {
        match app.store.card_uid_of_person(owner, *id).await {
            Ok(Some(u)) => out.push(u),
            Ok(None) => {
                return Err(coded(
                    422,
                    "a linked person is not a contact of this calendar's owner",
                    "calendar.linked_person_unknown",
                ));
            }
            Err(_) => return Err(detail(500, "pim.database")),
        }
    }
    Ok(out)
}

/// The people an event names, as `[{id, name}]` (the name is the card's, never the request's).
async fn linked_json(app: &App, owner: &str, uids: &[String]) -> Vec<Value> {
    let mut seen: Vec<i64> = Vec::new();
    let mut out = Vec::new();
    for (_, id, name) in app
        .store
        .people_of_cards(owner, uids)
        .await
        .unwrap_or_default()
    {
        if !seen.contains(&id) {
            seen.push(id);
            out.push(json!({"id": id, "name": name}));
        }
    }
    out
}

/// The calendar this write goes through has a link that writes to a remote calendar: the REMOTE schedules, ERI never duplicates it.
async fn remote_link(app: &App, cal: i64) -> R<Option<eri_pim_store::sync::LinkRow>> {
    app.store
        .calendar_write_link(cal)
        .await
        .map_err(|_| detail(500, "pim.database"))
}

/// New guests without the flag must not be able to make the remote server write to them: a link that lets the remote notify (or passes
/// guests through) would, whatever ERI does, so the write is refused instead.
fn guard_remote(link: &Option<eri_pim_store::sync::LinkRow>, wants: &Wants) -> R<()> {
    let guests = wants.guests.as_ref().is_some_and(|g| !g.is_empty());
    if let Some(l) = link
        && guests
        && !wants.send
        && (l.notify == "remote_schedules" || l.invited == "pass_through")
    {
        return Err(coded(
            409,
            "this calendar's sync link lets the remote server invite guests: say send_invitations to add them",
            "calendar.remote_would_invite",
        ));
    }
    Ok(())
}

fn master_of(cal: &Calendar) -> Option<&Component> {
    let items = cal.items();
    items
        .iter()
        .copied()
        .find(|x| x.prop("RECURRENCE-ID").is_none())
        .or_else(|| items.first().copied())
}

/// The answer of a write: the event, what was asked, and what the gate did.
fn write_answer(
    mut ev: Value,
    send: bool,
    remote: bool,
    held: usize,
    o: &crate::sched::Outcome,
) -> Response {
    ev["send_invitations"] = json!(send);
    ev["invitations"] = json!({"requested": send, "remote_schedules": remote, "held": held, "sent": o.sent, "dry_run": o.dry_run,
        "pending": o.pending, "suppressed": o.suppressed, "proposed": o.proposed, "duplicate": o.duplicate});
    ok(ev)
}

/// An event as the single-event routes print it: the master, its guests and the people it links.
async fn full_json(app: &App, cal: &Calendar, c: &CalInfo) -> Value {
    let mut v = master_json(cal, c, app.local_tz);
    let m = master_of(cal);
    v["attendees"] = json!(m.map(calguests::guests_json).unwrap_or_default());
    let lk = m.map(calguests::linked_uids).unwrap_or_default();
    v["linked_people"] = if lk.is_empty() {
        json!([])
    } else {
        json!(linked_json(app, &c.owner, &lk).await)
    };
    v
}

// ── series: the rule, one occurrence, the scope of an edit ─────────────────────────

/// The rule the routes accept (the editor's own grammar): `FREQ` first, then any of `INTERVAL` (1-99), `BYDAY` (weekly), `COUNT`
/// (1-999) or `UNTIL` (a date), each once, never both `COUNT` and `UNTIL`.
fn valid_rrule(r: &str) -> bool {
    let mut it = r.split(';');
    let freq = it.next().and_then(|p| p.strip_prefix("FREQ="));
    let Some(freq @ ("DAILY" | "WEEKLY" | "MONTHLY" | "YEARLY")) = freq else {
        return false;
    };
    let mut seen: Vec<&str> = Vec::new();
    for p in it {
        let Some((k, v)) = p.split_once('=') else {
            return false;
        };
        if seen.contains(&k) {
            return false;
        }
        let ok = match k {
            "INTERVAL" => v.parse::<u32>().is_ok_and(|n| (1..=99).contains(&n)) && v.len() <= 2,
            "COUNT" => v.parse::<u32>().is_ok_and(|n| (1..=999).contains(&n)) && v.len() <= 3,
            "UNTIL" => v.len() == 8 && NaiveDate::parse_from_str(v, "%Y%m%d").is_ok(),
            "BYDAY" => {
                freq == "WEEKLY"
                    && v.split(',').count() <= 7
                    && v.split(',')
                        .all(|d| matches!(d, "MO" | "TU" | "WE" | "TH" | "FR" | "SA" | "SU"))
            }
            _ => false,
        };
        if !ok {
            return false;
        }
        seen.push(k);
    }
    !(seen.contains(&"COUNT") && seen.contains(&"UNTIL"))
}

/// The edit of one occurrence is `scope: "this"` with the `recurrence_id` the list printed; `all` (the default) edits the series.
/// `this_and_following` is not offered: it would split the series in two, and nothing here does that yet.
#[derive(Debug, Clone, PartialEq, Eq)]
enum Scope {
    All,
    This(String),
}

fn scope_of(m: &Map<String, Value>) -> R<Scope> {
    match s(m, "scope").as_deref() {
        None | Some("" | "all") => Ok(Scope::All),
        Some("this") => match s(m, "recurrence_id").filter(|v| !v.is_empty()) {
            Some(r) => Ok(Scope::This(r)),
            None => Err(coded(
                422,
                "scope \"this\" needs the recurrence_id of the occurrence",
                "calendar.recurrence_id_required",
            )),
        },
        Some("this_and_following") => Err(coded(
            422,
            "editing this and the following occurrences is not supported: edit one occurrence or the whole series",
            "calendar.scope_unsupported",
        )),
        Some(_) => Err(coded(
            422,
            "scope must be all or this",
            "calendar.bad_scope",
        )),
    }
}

/// An occurrence's identity as the routes print it and read it back: an instant in UTC, or a date for an all-day event.
fn rid_text(start: &When, at: DateTime<Utc>, local: chrono_tz::Tz) -> String {
    if start.zone == Zone::Date {
        at.with_timezone(&local).format("%Y-%m-%d").to_string()
    } else {
        at.format("%Y-%m-%dT%H:%M:%SZ").to_string()
    }
}

/// A time as a property in the zone form of `like` (the series' own `DTSTART`): the `RECURRENCE-ID` of an override must be written
/// the way the series writes its start, or the occurrence would appear twice.
fn when_like(name: &str, w: &When, like: &Line) -> Line {
    let mut l = Line::new(name, "");
    match w.zone {
        Zone::Date => {
            l.value = w.naive.format("%Y%m%d").to_string();
            l.params.push(("VALUE".into(), vec!["DATE".into()]));
        }
        Zone::Utc => l.value = w.naive.format("%Y%m%dT%H%M%SZ").to_string(),
        _ => {
            l.value = w.naive.format("%Y%m%dT%H%M%S").to_string();
            l.params = like
                .params
                .iter()
                .filter(|(n, _)| n.eq_ignore_ascii_case("TZID"))
                .cloned()
                .collect();
        }
    }
    l
}

/// The index of the component that holds ONE occurrence of a series: the override that already exists, or a new one made from the
/// series (its times, text and alarms; never its rule, its guests or its links). 404 when the occurrence does not exist.
fn occurrence_component(cal: &mut Calendar, rid: &str, local: chrono_tz::Tz) -> R<usize> {
    let Some((at, _)) = bound(rid, local) else {
        return Err(coded(
            422,
            "recurrence_id is not a date",
            "calendar.bad_recurrence_id",
        ));
    };
    let zs = eri_pim_core::vtz::Zones::of(cal);
    let kids = &cal.root.children;
    if let Some(i) = kids.iter().position(|c| {
        c.name == "VEVENT"
            && recur::when_of(c, "RECURRENCE-ID", &zs).is_some_and(|w| w.instant(local) == at)
    }) {
        return Ok(i);
    }
    let Some(mi) = kids
        .iter()
        .position(|c| c.name == "VEVENT" && c.prop("RECURRENCE-ID").is_none())
    else {
        return Err(detail(422, "this object has no event"));
    };
    let master = &kids[mi];
    if master.prop("RRULE").is_none() && master.prop("RDATE").is_none() {
        return Err(coded(
            422,
            "this event does not repeat",
            "calendar.not_recurring",
        ));
    }
    let hit = recur::instances(
        cal,
        at - Duration::days(1),
        at + Duration::days(1),
        local,
        200,
    )
    .unwrap_or_default()
    .into_iter()
    .find(|i| i.start_utc == at && i.overridden_from.is_none());
    let Some(inst) = hit else {
        return Err(coded(
            404,
            "the series has no such occurrence",
            "calendar.occurrence_not_found",
        ));
    };
    let Some(like) = master.prop("DTSTART").cloned() else {
        return Err(detail(422, "this object has no start"));
    };
    let mut o = master.clone();
    o.props.retain(|l| {
        !matches!(
            l.name.as_str(),
            "RRULE"
                | "RDATE"
                | "EXDATE"
                | "EXRULE"
                | "ATTENDEE"
                | "ORGANIZER"
                | "X-ERI-LINKED-PERSON"
                | "RECURRENCE-ID"
                | "DTSTART"
                | "DTEND"
                | "DURATION"
                | "DTSTAMP"
        )
    });
    o.props.push(Line::new(
        "DTSTAMP",
        &Utc::now().format("%Y%m%dT%H%M%SZ").to_string(),
    ));
    o.props.push(when_like("RECURRENCE-ID", &inst.start, &like));
    o.props.push(when_like("DTSTART", &inst.start, &like));
    o.props.push(when_like("DTEND", &inst.end, &like));
    cal.root.children.push(o);
    Ok(cal.root.children.len() - 1)
}

// ── one event ────────────────────────────────────────────────────────────────────

/// The master component as the route prints it (an event is shown by its own first component, not expanded).
fn master_json(cal: &Calendar, c: &CalInfo, local: chrono_tz::Tz) -> Value {
    let items = cal.items();
    let m = items
        .iter()
        .copied()
        .find(|x| x.prop("RECURRENCE-ID").is_none())
        .or_else(|| items.first().copied());
    let Some(m) = m else { return json!({}) };
    let zs = eri_pim_core::vtz::Zones::of(cal);
    let when = |k: &str| {
        m.prop(k).and_then(|l| {
            When::parse_with(
                &l.value,
                l.param("TZID").as_deref(),
                l.has_param_value("VALUE", "DATE"),
                &zs,
            )
        })
    };
    let txt = |k: &str| {
        m.prop(k)
            .map(|l| eri_pim_core::content::unescape_text(&l.value))
            .unwrap_or_default()
    };
    let start = when("DTSTART");
    json!({"uid": txt("UID"), "calendar": c.display_name, "summary": txt("SUMMARY"),
           "start": start.map(|w| w.iso(local)).unwrap_or_default(), "end": when("DTEND").map(|w| w.iso(local)).unwrap_or_default(),
           "all_day": start.is_some_and(|w| w.zone == Zone::Date), "location": txt("LOCATION"), "description": txt("DESCRIPTION"),
           "transparent": m.prop("TRANSP").is_some_and(|l| l.value.trim().eq_ignore_ascii_case("TRANSPARENT")), "owner": c.owner,
           "recurring": m.prop("RRULE").is_some() || m.prop("RDATE").is_some(), "rrule": m.prop("RRULE").map(|l| l.value.clone()).unwrap_or_default()})
}

struct Found {
    cal: CalInfo,
    href: String,
    etag: String,
    parsed: Calendar,
}

async fn find(app: &App, cals: &[CalInfo], uid: &str) -> R<Option<Found>> {
    for c in cals {
        if let Some(r) = app
            .store
            .object_by_uid(c.id, uid)
            .await
            .map_err(|_| detail(500, "pim.database"))?
            && let Ok(parsed) = ical::parse(&r.raw)
        {
            return Ok(Some(Found {
                cal: c.clone(),
                href: r.href,
                etag: r.etag,
                parsed,
            }));
        }
    }
    Ok(None)
}

fn not_found_event(uid: &str) -> Response {
    coded(
        404,
        &format!("event '{uid}' not found in any calendar"),
        "calendar.event_not_found",
    )
}

async fn get_event(
    State(app): State<App>,
    h: Extension<Verified>,
    Path(uid): Path<String>,
    RawQuery(q): RawQuery,
) -> Response {
    let p = pairs(q);
    let (_, _, cals) = match open(&app, &h, one(&p, "user_id").unwrap_or("")).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    match find(&app, &cals, &uid).await {
        Ok(Some(f)) => ok(full_json(&app, &f.parsed, &f.cal).await),
        Ok(None) => not_found_event(&uid),
        Err(r) => r,
    }
}

/// A value of a request as a stored time: a date (all-day), or an instant written in UTC.
fn when_of(v: &str, all_day: bool, local: chrono_tz::Tz) -> Option<(String, bool)> {
    let v = v.trim();
    if all_day || v.len() <= 10 {
        let d = NaiveDate::parse_from_str(&v[..v.len().min(10)], "%Y-%m-%d").ok()?;
        return Some((d.format("%Y%m%d").to_string(), true));
    }
    let (i, _) = bound(v, local)?;
    Some((i.format("%Y%m%dT%H%M%SZ").to_string(), false))
}

fn date_line(name: &str, v: &str, date: bool) -> Line {
    let mut l = Line::new(name, v);
    if date {
        l.params.push(("VALUE".into(), vec!["DATE".into()]));
    }
    l
}

fn serialize(cal: &Calendar) -> Vec<u8> {
    cal.to_string_canonical().into_bytes()
}

async fn create_event(State(app): State<App>, h: Extension<Verified>, body: Bytes) -> Response {
    let Ok(Value::Object(m)) = serde_json::from_slice::<Value>(&body) else {
        return detail(422, "the body must be a JSON object");
    };
    let (act, scope, cals) = match open(&app, &h, &s(&m, "user_id").unwrap_or_default()).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let (Some(summary), Some(start)) = (s(&m, "summary"), s(&m, "start")) else {
        return detail(422, "summary and start are required");
    };
    let name = s(&m, "calendar").filter(|v| !v.is_empty());
    let owner = s(&m, "calendar_owner").filter(|v| !v.is_empty());
    let pick = cals
        .iter()
        .filter(|c| {
            owner
                .as_deref()
                .is_none_or(|o| o.eq_ignore_ascii_case(&c.owner))
        })
        .find(|c| name.as_deref().is_none_or(|n| n == c.display_name));
    let Some(cal) = pick else {
        return coded(
            404,
            &format!("calendar '{}' not found", name.unwrap_or_default()),
            "calendar.not_found",
        );
    };
    if !cal.writable() {
        return coded(
            409,
            &format!("calendar '{}' is read-only", cal.display_name),
            "calendar.read_only",
        );
    }
    let all_day = m.get("all_day").and_then(|v| v.as_bool()).unwrap_or(false);
    let Some((dtstart, date)) = when_of(&start, all_day, app.local_tz) else {
        return detail(422, "start is not a date");
    };
    let dtend = match s(&m, "end").filter(|v| !v.is_empty()) {
        Some(e) => match when_of(&e, all_day, app.local_tz) {
            Some(x) => x.0,
            None => return detail(422, "end is not a date"),
        },
        None if date => NaiveDate::parse_from_str(&dtstart, "%Y%m%d")
            .map(|d| (d + Duration::days(1)).format("%Y%m%d").to_string())
            .unwrap_or_default(),
        None => NaiveDateTime::parse_from_str(&dtstart, "%Y%m%dT%H%M%SZ")
            .map(|d| {
                (d + Duration::hours(1))
                    .format("%Y%m%dT%H%M%SZ")
                    .to_string()
            })
            .unwrap_or_default(),
    };
    let uid = s(&m, "uid")
        .filter(|v| !v.is_empty())
        .unwrap_or_else(|| format!("urn:uuid:{}", uuid::Uuid::now_v7()));
    if app
        .store
        .object_by_uid(cal.id, &uid)
        .await
        .ok()
        .flatten()
        .is_some()
    {
        return coded(
            409,
            &format!(
                "an event with this uid already exists in '{}'",
                cal.display_name
            ),
            "calendar.uid_exists",
        );
    }
    let mut ev = Component {
        name: "VEVENT".into(),
        props: vec![],
        children: vec![],
    };
    ev.props.push(Line::new("UID", &uid));
    ev.props.push(Line::new(
        "DTSTAMP",
        &Utc::now().format("%Y%m%dT%H%M%SZ").to_string(),
    ));
    ev.props.push(date_line("DTSTART", &dtstart, date));
    ev.props.push(date_line("DTEND", &dtend, date));
    ev.props.push(Line::new("SUMMARY", &escape_text(&summary)));
    for (k, f) in [("LOCATION", "location"), ("DESCRIPTION", "description")] {
        if let Some(v) = s(&m, f).filter(|v| !v.is_empty()) {
            ev.props.push(Line::new(k, &escape_text(&v)));
        }
    }
    if m.get("transparent")
        .and_then(|v| v.as_bool())
        .unwrap_or(false)
    {
        ev.props.push(Line::new("TRANSP", "TRANSPARENT"));
    }
    if let Some(r) = s(&m, "rrule").filter(|v| !v.is_empty()) {
        if !valid_rrule(&r) {
            return coded(
                422,
                "the repeat rule is not one this calendar writes",
                "calendar.bad_rrule",
            );
        }
        ev.props.push(Line::new("RRULE", &r));
    }
    if let Some(mins) = m.get("alarm_minutes").and_then(|v| v.as_i64()) {
        let mut al = Component {
            name: "VALARM".into(),
            props: vec![],
            children: vec![],
        };
        al.props.push(Line::new("ACTION", "DISPLAY"));
        al.props
            .push(Line::new("DESCRIPTION", &escape_text(&summary)));
        al.props
            .push(Line::new("TRIGGER", &format!("-PT{}M", mins.max(0))));
        ev.children.push(al);
    }
    let want = match wants(&m) {
        Ok(w) => w,
        Err(r) => return r,
    };
    let link = match remote_link(&app, cal.id).await {
        Ok(l) => l,
        Err(r) => return r,
    };
    if let Err(r) = guard_remote(&link, &want) {
        return r;
    }
    // guests are written held unless the request says send_invitations: ERI never invites by accident
    if let Some(g) = &want.guests {
        calguests::apply_guests(&mut ev, g, want.send);
    }
    if let Some(o) = &want.organizer {
        calguests::set_organizer(&mut ev, o);
    }
    if let Some(ids) = &want.linked {
        match linked_cards(&app, &cal.owner, ids).await {
            Ok(u) => calguests::set_linked(&mut ev, &u),
            Err(r) => return r,
        }
    }
    let held = calguests::held_count(&ev);
    let root = Component {
        name: "VCALENDAR".into(),
        props: vec![
            Line::new("VERSION", "2.0"),
            Line::new("PRODID", "-//ERI//PIM//EN"),
        ],
        children: vec![ev],
    };
    let parsed = Calendar { root };
    let href = format!("{}.ics", uid.replace(['/', '\\', ':'], "_"));
    match app
        .store
        .put_object(
            cal.id,
            &href,
            &serialize(&parsed),
            &Cond {
                if_none_match_star: true,
                ..Cond::default()
            },
            &who_tag(&act, &scope),
        )
        .await
    {
        Ok(ObjPut::Created(_) | ObjPut::Updated(_)) => {
            app.mirror.touch();
            // an event a person just made: the only way it can invite (the gate decides, and says nothing when scheduling is off)
            // a calendar that writes to a remote one is scheduled BY the remote: ERI's own gate stays out of it
            let w = crate::sched::Writer::from_actor(&act);
            let out = if link.is_some() {
                crate::sched::Outcome::default()
            } else {
                app.sched
                    .after_write(
                        &w,
                        cal.id,
                        &href,
                        None,
                        Some(&parsed),
                        crate::sched::Pre::default(),
                    )
                    .await
            };
            write_answer(
                full_json(&app, &parsed, cal).await,
                want.send,
                link.is_some(),
                held,
                &out,
            )
        }
        Ok(ObjPut::UidConflict(_) | ObjPut::PreconditionFailed) => coded(
            409,
            &format!(
                "an event with this uid already exists in '{}'",
                cal.display_name
            ),
            "calendar.uid_exists",
        ),
        _ => coded(
            502,
            &format!("calendar '{}' did not accept the event", cal.display_name),
            "calendar.write_failed",
        ),
    }
}

fn set_prop(c: &mut Component, name: &str, line: Option<Line>) {
    c.props.retain(|l| l.name != name);
    if let Some(l) = line {
        c.props.push(l);
    }
}

async fn update_event(
    State(app): State<App>,
    h: Extension<Verified>,
    Path(uid): Path<String>,
    body: Bytes,
) -> Response {
    update_inner(app, h, uid, body, true).await
}

/// The edit is made FROM the object as read and written back with its ETag as `If-Match`: if a device wrote the object
/// meanwhile, the edit is made again from the new one, once; a second clash is a 409 for the caller, never a silent overwrite.
async fn update_inner(
    app: App,
    h: Extension<Verified>,
    uid: String,
    body: Bytes,
    retry: bool,
) -> Response {
    let Ok(Value::Object(m)) = serde_json::from_slice::<Value>(&body) else {
        return detail(422, "the body must be a JSON object");
    };
    let (act, scope, cals) = match open(&app, &h, &s(&m, "user_id").unwrap_or_default()).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let mut f = match find(&app, &cals, &uid).await {
        Ok(Some(f)) => f,
        Ok(None) => return not_found_event(&uid),
        Err(r) => return r,
    };
    if !f.cal.writable() {
        return coded(
            409,
            &format!("calendar '{}' is read-only", f.cal.display_name),
            "calendar.read_only",
        );
    }
    let edit_scope = match scope_of(&m) {
        Ok(v) => v,
        Err(r) => return r,
    };
    // `rrule`: a rule replaces the series' rule, "" removes it; `transparent`: free (true) or busy (false)
    let new_rule: Option<Option<String>> = match m.get("rrule") {
        None => None,
        Some(Value::Null) => Some(None),
        Some(Value::String(v)) if v.is_empty() => Some(None),
        Some(Value::String(v)) if valid_rrule(v) => Some(Some(v.clone())),
        Some(_) => {
            return coded(
                422,
                "the repeat rule is not one this calendar writes",
                "calendar.bad_rrule",
            );
        }
    };
    let transp: Option<bool> = match m.get("transparent") {
        None | Some(Value::Null) => None,
        Some(Value::Bool(b)) => Some(*b),
        Some(_) => return detail(422, "transparent must be true or false"),
    };
    if matches!(edit_scope, Scope::This(_))
        && ["rrule", "attendees", "linked_people", "organizer"]
            .iter()
            .any(|k| m.get(*k).is_some_and(|v| !v.is_null()))
    {
        return coded(
            422,
            "one occurrence has no repeat rule, guests or links of its own: edit the series",
            "calendar.scope_field",
        );
    }
    let want = match wants(&m) {
        Ok(w) => w,
        Err(r) => return r,
    };
    let link = match remote_link(&app, f.cal.id).await {
        Ok(l) => l,
        Err(r) => return r,
    };
    if let Err(r) = guard_remote(&link, &want) {
        return r;
    }
    let linked_uids = match &want.linked {
        Some(ids) => match linked_cards(&app, &f.cal.owner, ids).await {
            Ok(u) => Some(u),
            Err(r) => return r,
        },
        None => None,
    };
    let local = app.local_tz;
    let idx = f
        .parsed
        .root
        .children
        .iter()
        .position(|c| c.name == "VEVENT" && c.prop("RECURRENCE-ID").is_none())
        .or_else(|| {
            f.parsed
                .root
                .children
                .iter()
                .position(|c| c.name == "VEVENT")
        });
    let Some(idx) = idx else {
        return detail(422, "this object has no event");
    };
    let zs = eri_pim_core::vtz::Zones::of(&f.parsed);
    let old_cal = f.parsed.clone();
    let pre = app.sched.pre(f.cal.id, &f.href).await;
    let has_overrides = f
        .parsed
        .items()
        .iter()
        .any(|c| c.prop("RECURRENCE-ID").is_some());
    let target = match &edit_scope {
        Scope::All => idx,
        Scope::This(rid) => match occurrence_component(&mut f.parsed, rid, local) {
            Ok(i) => i,
            Err(r) => return r,
        },
    };
    if edit_scope == Scope::All && new_rule == Some(None) && has_overrides {
        return coded(
            409,
            "this series has edited occurrences: removing its rule would orphan them",
            "calendar.series_has_overrides",
        );
    }
    let comp = &mut f.parsed.root.children[target];
    let cur_all_day = comp.prop("DTSTART").is_some_and(|l| {
        l.has_param_value("VALUE", "DATE") || (l.value.len() == 8 && !l.value.contains('T'))
    });
    let all_day = m
        .get("all_day")
        .and_then(|v| v.as_bool())
        .unwrap_or(cur_all_day);
    for (key, field) in [
        ("SUMMARY", "summary"),
        ("LOCATION", "location"),
        ("DESCRIPTION", "description"),
    ] {
        if let Some(v) = m.get(field).and_then(|v| v.as_str()) {
            set_prop(
                comp,
                key,
                (!v.is_empty()).then(|| Line::new(key, &escape_text(v))),
            );
        }
    }
    if let Some(t) = transp {
        set_prop(
            comp,
            "TRANSP",
            Some(Line::new(
                "TRANSP",
                if t { "TRANSPARENT" } else { "OPAQUE" },
            )),
        );
    }
    if let Some(r) = &new_rule {
        set_prop(comp, "RRULE", r.as_deref().map(|v| Line::new("RRULE", v)));
    }
    let cur_iso = |c: &Component, k: &str| {
        c.prop(k)
            .and_then(|l| {
                When::parse_with(
                    &l.value,
                    l.param("TZID").as_deref(),
                    l.has_param_value("VALUE", "DATE"),
                    &zs,
                )
            })
            .map(|w| w.iso(local))
            .unwrap_or_default()
    };
    if m.contains_key("start") || m.contains_key("all_day") {
        let src = s(&m, "start")
            .filter(|v| !v.is_empty())
            .unwrap_or_else(|| cur_iso(comp, "DTSTART"));
        let Some((v, date)) = when_of(&src, all_day, local) else {
            return detail(422, "start is not a date");
        };
        set_prop(comp, "DTSTART", Some(date_line("DTSTART", &v, date)));
    }
    if m.contains_key("end") || m.contains_key("all_day") {
        let src = s(&m, "end")
            .filter(|v| !v.is_empty())
            .unwrap_or_else(|| cur_iso(comp, "DTEND"));
        if !src.is_empty() {
            let Some((v, date)) = when_of(&src, all_day, local) else {
                return detail(422, "end is not a date");
            };
            set_prop(comp, "DTEND", Some(date_line("DTEND", &v, date)));
        }
    }
    if let Some(g) = &want.guests {
        calguests::apply_guests(comp, g, want.send);
    }
    if want.send {
        // the flag releases every guest still held: the gate invites them, once
        calguests::release_held(comp);
    }
    if let Some(o) = &want.organizer {
        calguests::set_organizer(comp, o);
    }
    if let Some(u) = &linked_uids {
        calguests::set_linked(comp, u);
    }
    let held = calguests::held_count(comp);
    match app
        .store
        .put_object(
            f.cal.id,
            &f.href,
            &serialize(&f.parsed),
            &Cond {
                if_match: Some(f.etag.clone()),
                ..Cond::default()
            },
            &who_tag(&act, &scope),
        )
        .await
    {
        Ok(ObjPut::Updated(_) | ObjPut::Created(_)) => {
            app.mirror.touch();
            // an edit informs guests only when the request says so, and never on a calendar a remote server schedules
            let w = crate::sched::Writer::from_actor(&act);
            let out = if want.send && link.is_none() {
                app.sched
                    .after_write(&w, f.cal.id, &f.href, Some(&old_cal), Some(&f.parsed), pre)
                    .await
            } else {
                crate::sched::Outcome::default()
            };
            write_answer(
                full_json(&app, &f.parsed, &f.cal).await,
                want.send,
                link.is_some(),
                held,
                &out,
            )
        }
        Ok(ObjPut::PreconditionFailed) if retry => {
            Box::pin(update_inner(
                app.clone(),
                h.clone(),
                uid.clone(),
                body.clone(),
                false,
            ))
            .await
        }
        Ok(ObjPut::PreconditionFailed) => coded(
            409,
            &format!("the event changed meanwhile in '{}'", f.cal.display_name),
            "calendar.conflict",
        ),
        _ => coded(
            502,
            &format!("calendar '{}' did not accept the event", f.cal.display_name),
            "calendar.write_failed",
        ),
    }
}

async fn delete_event(
    State(app): State<App>,
    h: Extension<Verified>,
    Path(uid): Path<String>,
    RawQuery(q): RawQuery,
) -> Response {
    let p = pairs(q);
    let (act, scope, cals) = match open(&app, &h, one(&p, "user_id").unwrap_or("")).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let f = match find(&app, &cals, &uid).await {
        Ok(Some(f)) => f,
        Ok(None) => return not_found_event(&uid),
        Err(r) => return r,
    };
    if !f.cal.writable() {
        return coded(
            409,
            &format!("calendar '{}' is read-only", f.cal.display_name),
            "calendar.read_only",
        );
    }
    let pre = app.sched.pre(f.cal.id, &f.href).await;
    match app
        .store
        .delete_object(f.cal.id, &f.href, None, &who_tag(&act, &scope))
        .await
    {
        Ok(_) => {
            app.mirror.touch();
            let w = crate::sched::Writer::from_actor(&act);
            app.sched
                .after_write(&w, f.cal.id, &f.href, Some(&f.parsed), None, pre)
                .await;
            ok(json!({"deleted": uid, "calendar": f.cal.display_name}))
        }
        Err(_) => (StatusCode::INTERNAL_SERVER_ERROR, "").into_response(),
    }
}

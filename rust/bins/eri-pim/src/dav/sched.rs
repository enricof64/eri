// SPDX-License-Identifier: MPL-2.0
//! CalDAV scheduling collections (RFC 6638), the READ-ONLY half: `schedule-inbox` (what arrived by mail, one resource per item),
//! `schedule-outbox` (a free/busy request is answered; nothing else is accepted) and the principal properties that point to them.
//!
//! Exists only while scheduling is configured on (`ERI_PIM_SCHED_MODE` `dry_run` or `live`, the setting on, the kill switch off):
//! with it off every URL here is a plain 404, as before. **Nothing in this file sends a message.** There is no import of the
//! sender or of the gate: a `POST` to the outbox reads calendars and answers the client that asked, a `DELETE` in the inbox only
//! dismisses an item (the same thing the JSON route does), and a client that wants to accept an invitation writes the event to
//! its calendar like any other event, which is data movement and marks nothing.

use super::xml::{self, CAL, DAV, Req, esc, esc_text};
use super::{
    Dav, Who, db_error, enc, forbidden, hv, not_found, principal_href, resp, tag_of, xml_resp,
};
use axum::body::Body;
use axum::http::HeaderMap;
use axum::response::Response;
use chrono::{DateTime, NaiveDateTime, TimeZone, Utc};
use eri_pim_core::ical;
use eri_pim_core::recur;
use eri_pim_sched::{gate::Mode, intent, itip};
use sha2::{Digest, Sha256};

pub fn inbox_href(p: &str) -> String {
    format!("/dav/calendars/{}/inbox/", enc(p))
}
pub fn outbox_href(p: &str) -> String {
    format!("/dav/calendars/{}/outbox/", enc(p))
}
fn item_href(p: &str, id: i64) -> String {
    format!("/dav/calendars/{}/inbox/{id}.ics", enc(p))
}

/// Are the scheduling collections served right now? Read at every request, so the kill switch acts at once.
pub async fn visible(d: &Dav) -> bool {
    d.sched.policy_for_routes().await.0.effective() != Mode::Off
}

fn etag_of(raw: &[u8]) -> String {
    let h = Sha256::digest(raw);
    format!(
        "\"{}\"",
        h.iter()
            .take(12)
            .map(|b| format!("{b:02x}"))
            .collect::<String>()
    )
}

fn id_of(href: &str) -> Option<i64> {
    href.strip_suffix(".ics")?.parse().ok().filter(|n| *n > 0)
}

fn privileges(inbox: bool) -> String {
    let extra = if inbox {
        "<D:privilege><D:unbind/></D:privilege>"
    } else {
        "<D:privilege><CAL:schedule-send-freebusy/></D:privilege>"
    };
    format!(
        "<D:current-user-privilege-set><D:privilege><D:read/></D:privilege><D:privilege><D:read-current-user-privilege-set/></D:privilege>{extra}</D:current-user-privilege-set>"
    )
}

enum Res<'a> {
    Box(bool),
    Item(&'a eri_pim_store::sched::InboxRow),
}

fn prop(res: &Res<'_>, ns: &str, local: &str, me: &str) -> Option<String> {
    match (ns, local, res) {
        (DAV, "resourcetype", Res::Box(true)) => {
            Some("<D:resourcetype><D:collection/><CAL:schedule-inbox/></D:resourcetype>".into())
        }
        (DAV, "resourcetype", Res::Box(false)) => {
            Some("<D:resourcetype><D:collection/><CAL:schedule-outbox/></D:resourcetype>".into())
        }
        (DAV, "resourcetype", Res::Item(_)) => Some("<D:resourcetype/>".into()),
        (DAV, "displayname", Res::Box(true)) => Some("<D:displayname>Inbox</D:displayname>".into()),
        (DAV, "displayname", Res::Box(false)) => {
            Some("<D:displayname>Outbox</D:displayname>".into())
        }
        (DAV, "displayname", Res::Item(r)) => Some(format!(
            "<D:displayname>{}</D:displayname>",
            esc_text(&r.uid)
        )),
        (DAV, "getetag", Res::Item(r)) => Some(format!(
            "<D:getetag>{}</D:getetag>",
            esc_text(&etag_of(&r.raw))
        )),
        (DAV, "getcontenttype", Res::Item(r)) => Some(format!(
            "<D:getcontenttype>text/calendar; charset=utf-8; method={}</D:getcontenttype>",
            esc_text(&r.method)
        )),
        (DAV, "current-user-privilege-set", Res::Box(inbox)) => Some(privileges(*inbox)),
        (DAV, "current-user-privilege-set", Res::Item(_)) => Some(privileges(true)),
        (DAV, "current-user-principal", _) => Some(format!(
            "<D:current-user-principal><D:href>{}</D:href></D:current-user-principal>",
            esc(&principal_href(me))
        )),
        _ => None,
    }
}

const ALLPROP: [(&str, &str); 4] = [
    (DAV, "resourcetype"),
    (DAV, "displayname"),
    (DAV, "getetag"),
    (DAV, "getcontenttype"),
];

fn response_for(href: String, res: &Res<'_>, rq: &Req, me: &str) -> xml::Response {
    let all = rq.propname || rq.allprop || rq.props.is_empty();
    let asked: Vec<(String, String)> = if all {
        ALLPROP
            .iter()
            .map(|(n, l)| (n.to_string(), l.to_string()))
            .collect()
    } else {
        rq.props.clone()
    };
    let (mut found, mut missing) = (Vec::new(), Vec::new());
    for (ns, local) in &asked {
        match prop(res, ns, local, me) {
            Some(_) if rq.propname => found.push(tag_of(ns, local)),
            Some(x) => found.push(x),
            None if all => {}
            None => missing.push(tag_of(ns, local)),
        }
    }
    let mut groups = vec![];
    if !found.is_empty() {
        groups.push((200, found));
    }
    if !missing.is_empty() {
        groups.push((404, missing));
    }
    xml::Response {
        href,
        groups,
        status: None,
        error: None,
    }
}

/// The two collections as entries of the calendar home (a `Depth: 1` listing), when they are served.
pub fn box_responses(person: &str, rq: &Req) -> Vec<xml::Response> {
    vec![
        response_for(inbox_href(person), &Res::Box(true), rq, person),
        response_for(outbox_href(person), &Res::Box(false), rq, person),
    ]
}

/// The scheduling properties of a principal, added to the answer when they were asked for by name (never in `allprop`).
pub fn extend_principal(r: &mut xml::Response, rq: &Req, person: &str, addresses: &[String]) {
    let mut add = Vec::new();
    for (ns, local) in &rq.props {
        if ns != CAL {
            continue;
        }
        let x = match local.as_str() {
            "schedule-inbox-URL" => format!(
                "<CAL:schedule-inbox-URL><D:href>{}</D:href></CAL:schedule-inbox-URL>",
                esc(&inbox_href(person))
            ),
            "schedule-outbox-URL" => format!(
                "<CAL:schedule-outbox-URL><D:href>{}</D:href></CAL:schedule-outbox-URL>",
                esc(&outbox_href(person))
            ),
            "calendar-user-address-set" => {
                let mut hs = format!("<D:href>{}</D:href>", esc(&principal_href(person)));
                for a in addresses {
                    hs.push_str(&format!("<D:href>mailto:{}</D:href>", esc(a)));
                }
                format!("<CAL:calendar-user-address-set>{hs}</CAL:calendar-user-address-set>")
            }
            _ => continue,
        };
        let name = tag_of(ns, local);
        for g in r.groups.iter_mut() {
            g.1.retain(|m| *m != name);
        }
        add.push(x);
    }
    r.groups.retain(|g| !g.1.is_empty());
    if !add.is_empty() {
        match r.groups.iter_mut().find(|g| g.0 == 200) {
            Some(g) => g.1.extend(add),
            None => r.groups.insert(0, (200, add)),
        }
    }
}

pub(crate) async fn propfind(
    d: &Dav,
    who: &Who,
    owner: &str,
    item: Option<&str>,
    inbox: bool,
    depth: &str,
    body: &[u8],
) -> Response {
    if !visible(d).await {
        return not_found();
    }
    let me = who.person.as_str();
    if owner != me {
        return forbidden();
    }
    if depth.eq_ignore_ascii_case("infinity") {
        return super::dav_error(403, "<D:propfind-finite-depth/>");
    }
    let Ok(rq) = xml::parse(body) else {
        return resp(400, &[("content-length", "0")], Body::empty());
    };
    let mut out = Vec::new();
    match item {
        None => {
            let href = if inbox {
                inbox_href(me)
            } else {
                outbox_href(me)
            };
            out.push(response_for(href, &Res::Box(inbox), &rq, me));
            if inbox && depth == "1" {
                let Ok(rows) = d.store.inbox_list(me, 200).await else {
                    return db_error();
                };
                for r in rows.iter().filter(|r| r.status == "new") {
                    out.push(response_for(item_href(me, r.id), &Res::Item(r), &rq, me));
                }
            }
        }
        Some(h) => {
            if !inbox {
                return not_found();
            }
            let Some(id) = id_of(h) else {
                return not_found();
            };
            match d.store.inbox_get(me, id).await {
                Ok(Some(r)) if r.status == "new" => {
                    out.push(response_for(item_href(me, r.id), &Res::Item(&r), &rq, me))
                }
                Ok(_) => return not_found(),
                Err(_) => return db_error(),
            }
        }
    }
    xml_resp(207, xml::multistatus(&out, None))
}

pub(crate) async fn get_item(d: &Dav, who: &Who, owner: &str, href: &str, head: bool) -> Response {
    if !visible(d).await {
        return not_found();
    }
    if owner != who.person {
        return forbidden();
    }
    let Some(id) = id_of(href) else {
        return not_found();
    };
    match d.store.inbox_get(&who.person, id).await {
        Ok(Some(r)) if r.status == "new" => {
            let etag = etag_of(&r.raw);
            let ct = format!(
                "text/calendar; charset=utf-8; method={}",
                r.method.replace(['\r', '\n', ';', ' '], "")
            );
            resp(
                200,
                &[
                    ("content-type", &ct),
                    ("etag", &etag),
                    ("x-content-type-options", "nosniff"),
                ],
                if head {
                    Body::empty()
                } else {
                    Body::from(r.raw)
                },
            )
        }
        Ok(_) => not_found(),
        Err(_) => db_error(),
    }
}

/// Deleting an inbox resource dismisses the item. It answers nothing to the organizer and sends nothing.
pub(crate) async fn delete_item(
    d: &Dav,
    who: &Who,
    h: &HeaderMap,
    owner: &str,
    href: &str,
) -> Response {
    if !visible(d).await {
        return not_found();
    }
    if owner != who.person {
        return forbidden();
    }
    let Some(id) = id_of(href) else {
        return not_found();
    };
    let Ok(Some(r)) = d.store.inbox_get(&who.person, id).await else {
        return not_found();
    };
    if r.status != "new" {
        return not_found();
    }
    if let Some(m) = hv(h, "if-match")
        && !super::etag_matches(Some(m), &etag_of(&r.raw))
    {
        return resp(412, &[("content-length", "0")], Body::empty());
    }
    match d.store.inbox_close(&who.person, id, "dismissed").await {
        Ok(_) => resp(204, &[], Body::empty()),
        Err(_) => db_error(),
    }
}

fn utc(s: &str) -> Option<DateTime<Utc>> {
    let v = s.trim().strip_suffix('Z')?;
    NaiveDateTime::parse_from_str(v, "%Y%m%dT%H%M%S")
        .ok()
        .map(|n| Utc.from_utc_datetime(&n))
}

fn stamp(t: DateTime<Utc>) -> String {
    t.format("%Y%m%dT%H%M%SZ").to_string()
}

fn response_xml(recipient: &str, status: &str, data: Option<&str>) -> String {
    format!(
        "<CAL:response><CAL:recipient><D:href>{}</D:href></CAL:recipient><CAL:request-status>{}</CAL:request-status>{}</CAL:response>",
        esc(recipient),
        esc_text(status),
        data.map_or_else(String::new, |c| format!(
            "<CAL:calendar-data>{}</CAL:calendar-data>",
            esc_text(c)
        ))
    )
}

fn scheduling_error(inner: &str) -> Response {
    super::dav_error(403, inner)
}

/// `POST` to the outbox. Only a free/busy request (iTIP `REQUEST` with a `VFREEBUSY`) is served: the answer is computed from the
/// calendars the caller may already read and goes to the caller. Everything else is refused, because delivering an invitation is the
/// gate's job on a write, never a side effect of a request to a collection.
pub(crate) async fn post_outbox(d: &Dav, who: &Who, owner: &str, body: &[u8]) -> Response {
    if !visible(d).await {
        return not_found();
    }
    let me = who.person.as_str();
    if owner != me {
        return forbidden();
    }
    let Ok(msg) = itip::parse(body) else {
        return scheduling_error("<CAL:valid-scheduling-message/>");
    };
    let fb = msg.cal.root.children.iter().find(|c| c.name == "VFREEBUSY");
    let (true, Some(fb)) = (msg.method == "REQUEST", fb) else {
        return scheduling_error("<CAL:valid-scheduling-message/>");
    };
    let (Some(from), Some(to)) = (
        fb.prop("DTSTART").and_then(|l| utc(&l.value)),
        fb.prop("DTEND").and_then(|l| utc(&l.value)),
    ) else {
        return scheduling_error("<CAL:valid-scheduling-message/>");
    };
    // a window of at most two years: the answer is built in memory
    if to <= from || (to - from).num_days() > 731 {
        return scheduling_error("<CAL:valid-scheduling-message/>");
    }
    // the organizer must be the caller (their principal or one of their own addresses)
    let own = d.sched.addresses_of(me);
    let organizer_ok = fb.prop("ORGANIZER").is_some_and(|l| {
        intent::addr_of(l).is_some_and(|a| own.contains(&a)) || l.value.trim() == principal_href(me)
    });
    if !organizer_ok {
        return scheduling_error("<CAL:organizer-allowed/>");
    }
    let mut responses = String::new();
    let mut n = 0usize;
    for l in fb.props.iter().filter(|l| l.name == "ATTENDEE") {
        n += 1;
        if n > 50 {
            break;
        }
        let who_raw = l.value.trim().to_string();
        let Some(addr) = intent::addr_of(l) else {
            responses.push_str(&response_xml(&who_raw, "3.7;Invalid calendar user", None));
            continue;
        };
        let target = d.sched.person_of(&addr);
        let Some(target) = target else {
            // an address this installation does not host: nothing is asked of anybody
            responses.push_str(&response_xml(
                &format!("mailto:{addr}"),
                "5.3;No scheduling support for user",
                None,
            ));
            continue;
        };
        // which calendars of `target` may the caller read? their own, or those shared with them
        let Ok(cals) = d.store.calendars_for(me).await else {
            return db_error();
        };
        let mut parsed: Vec<ical::Calendar> = Vec::new();
        let mut seen = false;
        for c in cals
            .iter()
            .filter(|c| c.owner == target && c.components.iter().any(|k| k == "VEVENT"))
        {
            seen = true;
            let Ok(rows) = d
                .store
                .objects_in_range(c.id, &from.to_rfc3339(), &to.to_rfc3339(), Some("VEVENT"))
                .await
            else {
                return db_error();
            };
            parsed.extend(rows.iter().filter_map(|r| ical::parse(&r.raw).ok()));
        }
        if !seen {
            responses.push_str(&response_xml(
                &format!("mailto:{addr}"),
                "3.8;No authority",
                None,
            ));
            continue;
        }
        let refs: Vec<&ical::Calendar> = parsed.iter().collect();
        let Ok(spans) = recur::busy(&refs, from, to, d.cfg.local_tz) else {
            return db_error();
        };
        let mut out = format!(
            "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//ERI//PIM//EN\r\nMETHOD:REPLY\r\nBEGIN:VFREEBUSY\r\nDTSTAMP:{}\r\nDTSTART:{}\r\nDTEND:{}\r\nATTENDEE:mailto:{addr}\r\n",
            stamp(Utc::now()),
            stamp(from),
            stamp(to)
        );
        if !spans.is_empty() {
            out.push_str(&format!(
                "FREEBUSY;FBTYPE=BUSY:{}\r\n",
                spans
                    .iter()
                    .map(|(s, e)| format!("{}/{}", stamp(*s), stamp(*e)))
                    .collect::<Vec<_>>()
                    .join(",")
            ));
        }
        out.push_str("END:VFREEBUSY\r\nEND:VCALENDAR\r\n");
        responses.push_str(&response_xml(
            &format!("mailto:{addr}"),
            "2.0;Success",
            Some(&out),
        ));
    }
    xml_resp(
        200,
        format!(
            "{}<CAL:schedule-response xmlns:D=\"DAV:\" xmlns:CAL=\"urn:ietf:params:xml:ns:caldav\">{responses}</CAL:schedule-response>\n",
            xml::HEAD
        ),
    )
}

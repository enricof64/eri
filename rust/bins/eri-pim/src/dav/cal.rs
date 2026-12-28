// SPDX-License-Identifier: MPL-2.0
//! CalDAV (RFC 4791) for events and task lists: discovery, PROPFIND, REPORT (`calendar-query`, `calendar-multiget`,
//! `sync-collection`, and `free-busy-query`, READ only), GET / PUT / DELETE with ETags, MKCALENDAR and a small PROPPATCH.
//!
//! **This file has no scheduling in it, by construction.** `ATTENDEE` and `ORGANIZER` are stored as data and nothing here acts on
//! them; the scheduling collections (`schedule-inbox`, `schedule-outbox`, RFC 6638) live in `sched.rs`, only while scheduling is on,
//! and read and answer without sending anything. A stored object may not carry
//! a `METHOD`. A `free-busy-query` only READS the person's own calendars and answers the client that asked; nothing is
//! published. Attachments are references (a URI): inline binary data is refused.

use super::Route;
use super::xml::{self, CAL, DAV, Filter, Req, esc, esc_text};
use super::{
    Dav, Who, dav_error, db_error, dec, enc, etag_matches, forbidden, hv, not_found,
    principal_href, privileges, resp, tag_of, xml_resp,
};
use axum::body::Body;
use axum::http::HeaderMap;
use axum::response::Response;
use chrono::{DateTime, NaiveDateTime, TimeZone, Utc};
use eri_pim_core::ical::{self, Component};
use eri_pim_core::recur;
use eri_pim_store::cal::{CalInfo, ObjMeta, ObjPut, ObjRow};
use eri_pim_store::dav::{Access, Cond, DeleteOutcome};

pub fn cal_home_href(p: &str) -> String {
    format!("/dav/calendars/{}/", enc(p))
}

pub fn cal_href(c: &CalInfo) -> String {
    if c.owner == c.viewer {
        format!("/dav/calendars/{}/{}/", enc(&c.owner), enc(&c.slug))
    } else {
        format!(
            "/dav/calendars/{}/{}~{}/",
            enc(&c.viewer),
            enc(&c.owner),
            enc(&c.slug)
        )
    }
}

fn obj_href(c: &CalInfo, href: &str) -> String {
    format!("{}{}", cal_href(c), enc(href))
}

fn token(id: i64, seq: i64) -> String {
    format!("urn:eri-pim:cal{id}:{seq}")
}

/// `urn:eri-pim:cal<id>:<seq>[:<url-encoded href>]`
fn parse_token(t: &str, id: i64) -> Option<(i64, Option<String>)> {
    let rest = t.strip_prefix("urn:eri-pim:cal")?;
    let mut it = rest.splitn(3, ':');
    if it.next()?.parse::<i64>().ok()? != id {
        return None;
    }
    let seq: i64 = it.next()?.parse().ok()?;
    (seq >= 0).then(|| (seq, it.next().map(dec)))
}

enum Res<'a> {
    Home(&'a str),
    Cal(&'a CalInfo),
    Obj(&'a CalInfo, &'a ObjMeta),
}

const REPORTS: &str = "<D:supported-report-set>\
<D:supported-report><D:report><CAL:calendar-query/></D:report></D:supported-report>\
<D:supported-report><D:report><CAL:calendar-multiget/></D:report></D:supported-report>\
<D:supported-report><D:report><CAL:free-busy-query/></D:report></D:supported-report>\
<D:supported-report><D:report><D:sync-collection/></D:report></D:supported-report>\
</D:supported-report-set>";

fn prop(res: &Res<'_>, ns: &str, local: &str, me: &str) -> Option<String> {
    match (ns, local) {
        (DAV, "resourcetype") => Some(match res {
            Res::Home(_) => "<D:resourcetype><D:collection/></D:resourcetype>".into(),
            Res::Cal(_) => "<D:resourcetype><D:collection/><CAL:calendar/></D:resourcetype>".into(),
            Res::Obj(..) => "<D:resourcetype/>".into(),
        }),
        (DAV, "displayname") => Some(format!(
            "<D:displayname>{}</D:displayname>",
            esc_text(match res {
                Res::Home(p) => p,
                Res::Cal(c) => &c.display_name,
                Res::Obj(_, o) => &o.uid,
            })
        )),
        (DAV, "getetag") => match res {
            Res::Obj(_, o) => Some(format!("<D:getetag>{}</D:getetag>", esc_text(&o.etag))),
            _ => None,
        },
        (DAV, "getcontenttype") => match res {
            Res::Obj(_, o) => Some(format!("<D:getcontenttype>text/calendar; charset=utf-8; component={}</D:getcontenttype>", o.component)),
            _ => None,
        },
        (xml::CS, "getctag") => match res {
            Res::Cal(c) => Some(format!("<CS:getctag>eri-cal-{}-{}</CS:getctag>", c.id, c.sync_seq)),
            _ => None,
        },
        (DAV, "sync-token") => match res {
            Res::Cal(c) => Some(format!("<D:sync-token>{}</D:sync-token>", token(c.id, c.sync_seq))),
            _ => None,
        },
        (DAV, "supported-report-set") => matches!(res, Res::Cal(_)).then(|| REPORTS.to_string()),
        (DAV, "current-user-privilege-set") => Some(match res {
            Res::Cal(c) | Res::Obj(c, _) => privileges(if c.writable() { Access::Write } else { Access::Read }, matches!(res, Res::Cal(_))),
            Res::Home(_) => privileges(Access::Read, true),
        }),
        (DAV, "current-user-principal") => Some(format!("<D:current-user-principal><D:href>{}</D:href></D:current-user-principal>", esc(&principal_href(me)))),
        (DAV, "owner") => match res {
            Res::Cal(c) => Some(format!("<D:owner><D:href>{}</D:href></D:owner>", esc(&principal_href(&c.owner)))),
            _ => None,
        },
        (CAL, "supported-calendar-component-set") => match res {
            Res::Cal(c) => Some(format!("<CAL:supported-calendar-component-set>{}</CAL:supported-calendar-component-set>", c.components.iter().map(|k| format!("<CAL:comp name=\"{}\"/>", esc(k))).collect::<String>())),
            _ => None,
        },
        (CAL, "supported-calendar-data") => matches!(res, Res::Cal(_)).then(|| "<CAL:supported-calendar-data><CAL:calendar-data content-type=\"text/calendar\" version=\"2.0\"/></CAL:supported-calendar-data>".to_string()),
        (CAL, "max-resource-size") => matches!(res, Res::Cal(_)).then(|| "<CAL:max-resource-size>1048576</CAL:max-resource-size>".to_string()),
        (xml::APPLE, "calendar-color") => match res {
            Res::Cal(c) => c.color.as_ref().map(|v| format!("<A:calendar-color>{}</A:calendar-color>", esc_text(v))),
            _ => None,
        },
        (xml::APPLE, "calendar-order") => match res {
            Res::Cal(c) => Some(format!("<A:calendar-order>{}</A:calendar-order>", c.sort_order)),
            _ => None,
        },
        _ => None,
    }
}

const ALLPROP: [(&str, &str); 7] = [
    (DAV, "resourcetype"),
    (DAV, "displayname"),
    (DAV, "getetag"),
    (DAV, "getcontenttype"),
    (DAV, "supported-report-set"),
    (DAV, "current-user-privilege-set"),
    (DAV, "sync-token"),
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

pub(crate) async fn propfind(d: &Dav, who: &Who, r: Route, depth: &str, body: &[u8]) -> Response {
    if depth.eq_ignore_ascii_case("infinity") {
        return dav_error(403, "<D:propfind-finite-depth/>");
    }
    let Ok(rq) = xml::parse(body) else {
        return resp(400, &[("content-length", "0")], Body::empty());
    };
    let me = who.person.as_str();
    let deep = depth == "1";
    let mut out = Vec::new();
    match r {
        Route::CalHome(o) => {
            if o != me {
                return forbidden();
            }
            out.push(response_for(cal_home_href(&o), &Res::Home(&o), &rq, me));
            if deep {
                let Ok(cals) = d.store.calendars_for(me).await else {
                    return db_error();
                };
                for c in cals.iter().filter(|c| !who.brain || c.is_tasks()) {
                    out.push(response_for(cal_href(c), &Res::Cal(c), &rq, me));
                }
                if super::sched::visible(d).await {
                    out.extend(super::sched::box_responses(me, &rq));
                }
            }
        }
        Route::Cal(o, s) => {
            let Ok(Some(c)) = d.store.calendar_at(me, &o, &s).await else {
                return not_found();
            };
            out.push(response_for(cal_href(&c), &Res::Cal(&c), &rq, me));
            if deep {
                let Ok(metas) = d.store.object_metas(c.id).await else {
                    return db_error();
                };
                for m in &metas {
                    out.push(response_for(
                        obj_href(&c, &m.href),
                        &Res::Obj(&c, m),
                        &rq,
                        me,
                    ));
                }
            }
        }
        Route::Obj(o, s, h) => {
            let Ok(Some(c)) = d.store.calendar_at(me, &o, &s).await else {
                return not_found();
            };
            let Ok(m) = d
                .store
                .object_metas_by_hrefs(c.id, std::slice::from_ref(&h))
                .await
            else {
                return db_error();
            };
            let Some(m) = m.first() else {
                return not_found();
            };
            out.push(response_for(
                obj_href(&c, &m.href),
                &Res::Obj(&c, m),
                &rq,
                me,
            ));
        }
        _ => return not_found(),
    }
    xml_resp(207, xml::multistatus(&out, None))
}

// ── reports ──────────────────────────────────────────────────────────────────────

fn calendar_data(row: &ObjRow) -> String {
    format!(
        "<CAL:calendar-data>{}</CAL:calendar-data>",
        esc_text(&String::from_utf8_lossy(&row.raw))
    )
}

async fn object_responses(
    d: &Dav,
    c: &CalInfo,
    metas: &[ObjMeta],
    rq: &Req,
    me: &str,
) -> Result<Vec<xml::Response>, ()> {
    let want = rq.calendar_data
        || rq
            .props
            .iter()
            .any(|(n, l)| n == CAL && l == "calendar-data");
    let mut raws = std::collections::HashMap::new();
    if want {
        for chunk in metas.chunks(200) {
            let hrefs: Vec<String> = chunk.iter().map(|m| m.href.clone()).collect();
            for row in d.store.objects_raw(c.id, &hrefs).await.map_err(|_| ())? {
                raws.insert(row.href.clone(), row);
            }
        }
    }
    let plain = Req {
        props: rq
            .props
            .iter()
            .filter(|(n, l)| !(n == CAL && l == "calendar-data"))
            .cloned()
            .collect(),
        ..Req::default()
    };
    let mut out = Vec::new();
    for m in metas {
        let mut r = response_for(obj_href(c, &m.href), &Res::Obj(c, m), &plain, me);
        if want && let Some(row) = raws.get(&m.href) {
            if let Some(g) = r.groups.iter_mut().find(|(code, _)| *code == 200) {
                g.1.push(calendar_data(row));
            } else {
                r.groups.insert(0, (200, vec![calendar_data(row)]));
            }
        }
        out.push(r);
    }
    Ok(out)
}

fn parse_utc(s: &str) -> Option<DateTime<Utc>> {
    let v = s.trim().trim_end_matches('Z');
    NaiveDateTime::parse_from_str(v, "%Y%m%dT%H%M%S")
        .ok()
        .map(|n| Utc.from_utc_datetime(&n))
}

fn range_of(rq: &Req) -> Option<(DateTime<Utc>, DateTime<Utc>)> {
    let (a, b) = rq.time_range.as_ref()?;
    let from = parse_utc(a).unwrap_or_else(|| Utc.with_ymd_and_hms(1970, 1, 1, 0, 0, 0).unwrap());
    let to = parse_utc(b).unwrap_or_else(|| Utc.with_ymd_and_hms(2200, 1, 1, 0, 0, 0).unwrap());
    Some((from, to))
}

fn master(c: &ical::Calendar) -> Option<&Component> {
    let items = c.items();
    items
        .iter()
        .copied()
        .find(|x| x.prop("RECURRENCE-ID").is_none())
        .or_else(|| items.first().copied())
}

fn text_filter_ok(f: &Filter, cal: &ical::Calendar) -> bool {
    let Some(m) = master(cal) else { return false };
    let one = |p: &xml::PropFilter| -> bool {
        let vals: Vec<String> = m
            .props
            .iter()
            .filter(|l| l.name == p.name)
            .map(|l| eri_pim_core::content::unescape_text(&l.value))
            .collect();
        if p.not_defined {
            return vals.is_empty();
        }
        if p.texts.is_empty() {
            return !vals.is_empty();
        }
        let test = |t: &xml::TextMatch| {
            let needle = t.value.to_lowercase();
            let hit = vals.iter().any(|v| {
                let v = v.to_lowercase();
                match t.match_type.as_str() {
                    "equals" => v == needle,
                    "starts-with" => v.starts_with(&needle),
                    "ends-with" => v.ends_with(&needle),
                    _ => v.contains(&needle),
                }
            });
            hit != t.negate
        };
        if p.any_of {
            p.texts.iter().any(test)
        } else {
            p.texts.iter().all(test)
        }
    };
    f.props.iter().all(one)
}

/// Does the object match a `calendar-query`: component type, text filters, and (for the exact answer) a time range.
fn query_matches(
    rq: &Req,
    row: &ObjRow,
    range: Option<(DateTime<Utc>, DateTime<Utc>)>,
    local: chrono_tz::Tz,
) -> bool {
    if let Some(kind) = rq.comp_names.get(1)
        && kind != &row.component
    {
        return false;
    }
    let Ok(cal) = ical::parse(&row.raw) else {
        return false;
    };
    if let Some(f) = &rq.filter
        && !f.props.is_empty()
        && !text_filter_ok(f, &cal)
    {
        return false;
    }
    if let Some((from, to)) = range {
        // a task has its own rule (RFC 4791 9.9): DUE alone, COMPLETED and CREATED count, a task with no dates is always inside
        if row.component == "VTODO" {
            return eri_pim_core::tasks::in_range(&cal, from, to, local);
        }
        // an object without any date matches every range
        let dated = master(&cal).is_some_and(|m| {
            m.prop("DTSTART").is_some() || m.prop("DUE").is_some() || m.prop("DTEND").is_some()
        });
        if !dated {
            return true;
        }
        return recur::instances(&cal, from, to, local, 1).is_ok_and(|v| !v.is_empty());
    }
    true
}

pub(crate) async fn report(d: &Dav, who: &Who, owner: &str, slug: &str, body: &[u8]) -> Response {
    let me = who.person.as_str();
    let Ok(rq) = xml::parse(body) else {
        return resp(400, &[("content-length", "0")], Body::empty());
    };
    let Ok(Some(c)) = d.store.calendar_at(me, owner, slug).await else {
        return not_found();
    };
    let local = d.cfg.local_tz;
    match rq.root.as_str() {
        "sync-collection" => sync_collection(d, &c, &rq, me).await,
        "calendar-multiget" => {
            let prefix = dec(&cal_href(&c));
            let (mut hrefs, mut missing) = (Vec::new(), Vec::new());
            for h in &rq.hrefs {
                let path = match h.split_once("://") {
                    Some((_, rest)) => rest.find('/').map_or("", |i| &rest[i..]),
                    None => h.as_str(),
                };
                match dec(path).strip_prefix(&prefix) {
                    Some(rest) if !rest.is_empty() && !rest.contains('/') => {
                        hrefs.push(rest.to_string())
                    }
                    _ => missing.push(h.clone()),
                }
            }
            if hrefs.len() > 2000 {
                return dav_error(403, "<D:number-of-matches-within-limits/>");
            }
            let Ok(metas) = d.store.object_metas_by_hrefs(c.id, &hrefs).await else {
                return db_error();
            };
            let Ok(mut out) = object_responses(d, &c, &metas, &rq, me).await else {
                return db_error();
            };
            for h in hrefs
                .iter()
                .filter(|h| !metas.iter().any(|m| &m.href == *h))
            {
                out.push(xml::Response {
                    href: obj_href(&c, h),
                    groups: vec![],
                    status: Some(404),
                    error: None,
                });
            }
            for h in missing {
                out.push(xml::Response {
                    href: h,
                    groups: vec![],
                    status: Some(404),
                    error: None,
                });
            }
            xml_resp(207, xml::multistatus(&out, None))
        }
        "calendar-query" => {
            let range = range_of(&rq);
            let comp = rq.comp_names.get(1).map(String::as_str);
            let rows: Vec<ObjRow> = match range {
                Some((a, b)) => match d
                    .store
                    .objects_in_range(c.id, &a.to_rfc3339(), &b.to_rfc3339(), comp)
                    .await
                {
                    Ok(r) => r,
                    Err(_) => return db_error(),
                },
                None => {
                    let Ok(metas) = d.store.object_metas(c.id).await else {
                        return db_error();
                    };
                    let mut rows = Vec::new();
                    for chunk in metas.chunks(200) {
                        let hrefs: Vec<String> = chunk.iter().map(|m| m.href.clone()).collect();
                        match d.store.objects_raw(c.id, &hrefs).await {
                            Ok(mut r) => rows.append(&mut r),
                            Err(_) => return db_error(),
                        }
                    }
                    rows
                }
            };
            let matched: Vec<ObjMeta> = rows
                .iter()
                .filter(|r| query_matches(&rq, r, range, local))
                .map(|r| ObjMeta {
                    href: r.href.clone(),
                    uid: r.uid.clone(),
                    etag: r.etag.clone(),
                    component: r.component.clone(),
                })
                .collect();
            let truncated = matched.len() > d.cfg.page;
            let page: Vec<ObjMeta> = matched.into_iter().take(d.cfg.page).collect();
            let Ok(mut out) = object_responses(d, &c, &page, &rq, me).await else {
                return db_error();
            };
            if truncated {
                out.push(xml::Response {
                    href: cal_href(&c),
                    groups: vec![],
                    status: Some(507),
                    error: Some("<D:number-of-matches-within-limits/>".into()),
                });
            }
            xml_resp(207, xml::multistatus(&out, None))
        }
        "free-busy-query" => {
            let Some((from, to)) = range_of(&rq) else {
                return dav_error(400, "<CAL:valid-filter/>");
            };
            if !c.components.iter().any(|k| k == "VEVENT") {
                return dav_error(403, "<CAL:supported-component/>");
            }
            let Ok(rows) = d
                .store
                .objects_in_range(c.id, &from.to_rfc3339(), &to.to_rfc3339(), Some("VEVENT"))
                .await
            else {
                return db_error();
            };
            let cals: Vec<ical::Calendar> = rows
                .iter()
                .filter_map(|r| ical::parse(&r.raw).ok())
                .collect();
            let refs: Vec<&ical::Calendar> = cals.iter().collect();
            let Ok(spans) = recur::busy(&refs, from, to, local) else {
                return db_error();
            };
            let f = |t: DateTime<Utc>| t.format("%Y%m%dT%H%M%SZ").to_string();
            let mut out = format!(
                "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//ERI//PIM//EN\r\nBEGIN:VFREEBUSY\r\nDTSTART:{}\r\nDTEND:{}\r\n",
                f(from),
                f(to)
            );
            if !spans.is_empty() {
                out.push_str(&format!(
                    "FREEBUSY;FBTYPE=BUSY:{}\r\n",
                    spans
                        .iter()
                        .map(|(s, e)| format!("{}/{}", f(*s), f(*e)))
                        .collect::<Vec<_>>()
                        .join(",")
                ));
            }
            out.push_str("END:VFREEBUSY\r\nEND:VCALENDAR\r\n");
            resp(
                200,
                &[("content-type", "text/calendar; charset=utf-8")],
                out,
            )
        }
        _ => dav_error(403, "<D:supported-report/>"),
    }
}

async fn sync_collection(d: &Dav, c: &CalInfo, rq: &Req, me: &str) -> Response {
    let invalid = || dav_error(403, "<D:valid-sync-token/>");
    if rq.sync_level.as_deref().is_some_and(|l| l != "1") {
        return resp(400, &[("content-length", "0")], Body::empty());
    }
    let page = rq.nresults.unwrap_or(d.cfg.page).clamp(1, d.cfg.page);
    let tok = rq.sync_token.as_deref().filter(|t| !t.is_empty());
    // the token first, then floor, head and the changes in ONE snapshot
    let parsed = match tok {
        None => None,
        Some(t) => match parse_token(t, c.id) {
            None => return invalid(),
            p => p,
        },
    };
    let since_arg = parsed
        .as_ref()
        .and_then(|(s, after)| after.is_none().then_some(*s));
    let Ok(view) = d.store.sync_view("calendar", c.id, since_arg).await else {
        return db_error();
    };
    let (floor, head) = (view.floor, view.head);
    let initial = match parsed {
        None => Some((head, None)),
        Some((seq, _)) if seq < floor || seq > head => return invalid(),
        Some((seq, Some(after))) => Some((seq, Some(after))),
        Some((_, None)) => None,
    };
    let mut out: Vec<xml::Response> = Vec::new();
    let new_token;
    if let Some((seq0, after)) = initial {
        let Ok(mut metas) = d
            .store
            .object_metas_after(c.id, after.as_deref(), page as i64 + 1)
            .await
        else {
            return db_error();
        };
        let more = metas.len() > page;
        metas.truncate(page);
        let Ok(rs) = object_responses(d, c, &metas, rq, me).await else {
            return db_error();
        };
        out.extend(rs);
        if more {
            out.push(xml::Response {
                href: cal_href(c),
                groups: vec![],
                status: Some(507),
                error: Some("<D:number-of-matches-within-limits/>".into()),
            });
            new_token = format!(
                "urn:eri-pim:cal{}:{}:{}",
                c.id,
                seq0,
                enc(&metas.last().map(|m| m.href.clone()).unwrap_or_default())
            );
        } else {
            new_token = token(c.id, seq0);
        }
    } else {
        let since = tok
            .and_then(|t| parse_token(t, c.id))
            .map(|(s, _)| s)
            .unwrap_or(0);
        let changes = view.changes;
        let more = changes.len() > page;
        let taken: Vec<_> = changes.iter().take(page).collect();
        let live: Vec<String> = taken
            .iter()
            .filter(|x| !x.deleted)
            .map(|x| x.href.clone())
            .collect();
        let Ok(metas) = d.store.object_metas_by_hrefs(c.id, &live).await else {
            return db_error();
        };
        let Ok(mut rs) = object_responses(d, c, &metas, rq, me).await else {
            return db_error();
        };
        for x in &taken {
            if x.deleted || !metas.iter().any(|m| m.href == x.href) {
                out.push(xml::Response {
                    href: obj_href(c, &x.href),
                    groups: vec![],
                    status: Some(404),
                    error: None,
                });
            } else if let Some(i) = rs.iter().position(|r| r.href == obj_href(c, &x.href)) {
                out.push(rs.remove(i));
            }
        }
        if more {
            out.push(xml::Response {
                href: cal_href(c),
                groups: vec![],
                status: Some(507),
                error: Some("<D:number-of-matches-within-limits/>".into()),
            });
            new_token = token(c.id, taken.last().map_or(since, |x| x.seq));
        } else {
            new_token = token(c.id, head);
        }
    }
    xml_resp(207, xml::multistatus(&out, Some(&new_token)))
}

// ── objects ──────────────────────────────────────────────────────────────────────

async fn open_cal(d: &Dav, who: &Who, o: &str, s: &str, write: bool) -> Result<CalInfo, Response> {
    match d.store.calendar_at(&who.person, o, s).await {
        Ok(Some(c)) if !write || c.writable() => Ok(c),
        Ok(Some(_)) => Err(dav_error(403, "<D:need-privileges/>")),
        Ok(None) => Err(not_found()),
        Err(_) => Err(db_error()),
    }
}

pub(crate) async fn get_object(
    d: &Dav,
    who: &Who,
    h: &HeaderMap,
    o: &str,
    s: &str,
    href: &str,
    head: bool,
) -> Response {
    let c = match open_cal(d, who, o, s, false).await {
        Ok(c) => c,
        Err(r) => return r,
    };
    let Ok(row) = d.store.object_row(c.id, href).await else {
        return db_error();
    };
    let Some(row) = row else { return not_found() };
    if etag_matches(hv(h, "if-none-match"), &row.etag) {
        return resp(304, &[("etag", &row.etag)], Body::empty());
    }
    let len = row.raw.len().to_string();
    resp(
        200,
        &[
            ("content-type", "text/calendar; charset=utf-8"),
            ("etag", &row.etag),
            ("content-length", &len),
        ],
        if head {
            Body::empty()
        } else {
            Body::from(row.raw)
        },
    )
}

/// Attachments are references: any `ATTACH` that carries binary data is refused.
pub fn has_inline_attachment(c: &ical::Calendar) -> bool {
    fn walk(c: &Component) -> bool {
        c.props.iter().any(|l| {
            l.name == "ATTACH"
                && (l.has_param_value("ENCODING", "BASE64")
                    || l.has_param_value("ENCODING", "b")
                    || l.has_param_value("VALUE", "BINARY")
                    || !l.value.contains(':'))
        }) || c.children.iter().any(walk)
    }
    walk(&c.root)
}

pub(crate) async fn put_object(
    d: &Dav,
    who: &Who,
    h: &HeaderMap,
    o: &str,
    s: &str,
    href: &str,
    body: &[u8],
) -> Response {
    let c = match open_cal(d, who, o, s, true).await {
        Ok(c) => c,
        Err(r) => return r,
    };
    if body.len() > d.cfg.max_card {
        return dav_error(413, "<CAL:max-resource-size/>");
    }
    let parsed = match ical::parse(body) {
        Ok(p) => p,
        Err(eri_pim_core::Error::TooLarge) => return dav_error(413, "<CAL:max-resource-size/>"),
        // includes a scheduling message (METHOD): a stored object is never one
        Err(_) => return dav_error(403, "<CAL:valid-calendar-data/>"),
    };
    if parsed.index().is_err() {
        return dav_error(403, "<CAL:valid-calendar-object-resource/>");
    }
    if has_inline_attachment(&parsed) || eri_pim_core::tasks::check(&parsed).is_err() {
        return dav_error(403, "<CAL:valid-calendar-object-resource/>");
    }
    let cond = Cond {
        if_match: hv(h, "if-match").map(String::from),
        if_none_match_star: hv(h, "if-none-match").is_some_and(|v| v.trim() == "*"),
    };
    // what a device's own write may imply (scheduling is off unless an administrator turned it on): read what it replaces first
    let (old_cal, pre) = if d.sched.is_off() {
        (None, crate::sched::Pre::default())
    } else {
        (
            d.store
                .object_row(c.id, href)
                .await
                .ok()
                .flatten()
                .and_then(|r| crate::sched::parse_stored(&r.raw)),
            d.sched.pre(c.id, href).await,
        )
    };
    let sw = who.writer();
    match d
        .store
        .put_object(c.id, href, body, &cond, &who.origin())
        .await
    {
        Ok(ObjPut::Created(e)) => {
            d.mirror.touch();
            d.sched
                .after_write(&sw, c.id, href, None, Some(&parsed), pre)
                .await;
            resp(201, &[("etag", &e), ("content-length", "0")], Body::empty())
        }
        Ok(ObjPut::Updated(e)) => {
            d.mirror.touch();
            d.sched
                .after_write(&sw, c.id, href, old_cal.as_ref(), Some(&parsed), pre)
                .await;
            resp(204, &[("etag", &e), ("content-length", "0")], Body::empty())
        }
        Ok(ObjPut::PreconditionFailed) => resp(412, &[("content-length", "0")], Body::empty()),
        Ok(ObjPut::UidConflict(other)) => dav_error(
            409,
            &format!(
                "<CAL:no-uid-conflict><D:href>{}</D:href></CAL:no-uid-conflict>",
                esc(&obj_href(&c, &other))
            ),
        ),
        Ok(ObjPut::WrongComponent) => dav_error(403, "<CAL:supported-calendar-component/>"),
        Err(eri_pim_store::StoreError::Core(_)) => dav_error(403, "<CAL:valid-calendar-data/>"),
        Err(_) => db_error(),
    }
}

pub(crate) async fn delete_object(
    d: &Dav,
    who: &Who,
    h: &HeaderMap,
    o: &str,
    s: &str,
    href: &str,
) -> Response {
    let c = match open_cal(d, who, o, s, true).await {
        Ok(c) => c,
        Err(r) => return r,
    };
    let (old_cal, pre) = if d.sched.is_off() {
        (None, crate::sched::Pre::default())
    } else {
        (
            d.store
                .object_row(c.id, href)
                .await
                .ok()
                .flatten()
                .and_then(|r| crate::sched::parse_stored(&r.raw)),
            d.sched.pre(c.id, href).await,
        )
    };
    match d
        .store
        .delete_object(c.id, href, hv(h, "if-match"), &who.origin())
        .await
    {
        Ok(DeleteOutcome::Deleted) => {
            d.mirror.touch();
            let sw = who.writer();
            d.sched
                .after_write(&sw, c.id, href, old_cal.as_ref(), None, pre)
                .await;
            resp(204, &[("content-length", "0")], Body::empty())
        }
        Ok(DeleteOutcome::NotFound) => not_found(),
        Ok(DeleteOutcome::PreconditionFailed) => {
            resp(412, &[("content-length", "0")], Body::empty())
        }
        Err(_) => db_error(),
    }
}

fn valid_slug(s: &str) -> bool {
    !s.is_empty()
        && s.len() <= 64
        && !s.contains(['/', '~', '\\'])
        && !s.starts_with('.')
        && !eri_pim_core::mirror::is_derived_slug(s)
}

/// `MKCALENDAR` in the person's own home (iOS creates calendars and reminder lists this way).
pub(crate) async fn mkcalendar(
    d: &Dav,
    who: &Who,
    owner: &str,
    slug: &str,
    body: &[u8],
) -> Response {
    // `inbox` and `outbox` are the scheduling collections' names (RFC 6638), never a calendar's
    if owner != who.person || !valid_slug(slug) || matches!(slug, "inbox" | "outbox") {
        return forbidden();
    }
    let Ok(rq) = xml::parse(body) else {
        return resp(400, &[("content-length", "0")], Body::empty());
    };
    let comps: Vec<String> = if rq.comps.is_empty() {
        vec!["VEVENT".into()]
    } else {
        rq.comps
            .iter()
            .filter(|k| *k == "VEVENT" || *k == "VTODO")
            .cloned()
            .collect()
    };
    if comps.is_empty()
        || (who.brain && comps.iter().any(|k| k != "VTODO"))
        || (who.brain && rq.comps.is_empty())
    {
        return dav_error(403, "<CAL:supported-calendar-component/>");
    }
    let val = |k: &str| {
        rq.set_values
            .iter()
            .find(|(n, _)| n == k)
            .map(|(_, v)| v.clone())
    };
    let name = val("displayname").unwrap_or_else(|| slug.to_string());
    match d
        .store
        .create_calendar(owner, slug, &name, &comps, val("calendar-color").as_deref())
        .await
    {
        Ok(true) => {
            d.mirror.touch();
            resp(201, &[("content-length", "0")], Body::empty())
        }
        Ok(false) => resp(405, &[("content-length", "0")], Body::empty()),
        Err(_) => db_error(),
    }
}

/// `PROPPATCH` of a calendar: name, colour, order. Only people who may write to it.
///
/// All or nothing (RFC 4918 9.2): if any property cannot be changed, **none** is, the property that failed carries its own status
/// (`403` not a property this server stores or changes that way, `409` a value it cannot take) and every other property of the
/// request is `424 Failed Dependency`. The answer never says `200` for something that was dropped.
pub(crate) async fn proppatch(
    d: &Dav,
    who: &Who,
    owner: &str,
    slug: &str,
    body: &[u8],
) -> Response {
    let c = match open_cal(d, who, owner, slug, true).await {
        Ok(c) => c,
        Err(r) => return r,
    };
    let Ok(rq) = xml::parse(body) else {
        return resp(400, &[("content-length", "0")], Body::empty());
    };
    const A: &str = xml::APPLE;
    const DAV_NS: &str = xml::DAV;
    let tag = |ns: &str, k: &str| match (ns, k) {
        (DAV_NS, "displayname") => "<D:displayname/>".to_string(),
        (A, "calendar-color") => "<A:calendar-color/>".to_string(),
        (A, "calendar-order") => "<A:calendar-order/>".to_string(),
        // an unknown property is named with its own namespace, so a client can match it
        (ns, k) => format!("<X:{} xmlns:X=\"{}\"/>", esc(k), esc(ns)),
    };
    let mut name: Option<String> = None;
    let mut color: Option<String> = None;
    let mut order: Option<i32> = None;
    // (status, property) for every property that cannot be applied
    let mut refused: Vec<(u16, usize)> = Vec::new();
    for (i, (ns, k, remove, v)) in rq.prop_ops.iter().enumerate() {
        match (ns.as_str(), k.as_str(), *remove) {
            (DAV_NS, "displayname", false) if !v.is_empty() && v.len() <= 200 => {
                name = Some(v.clone())
            }
            (A, "calendar-color", false) if valid_color(v) => color = Some(v.clone()),
            (A, "calendar-order", false) => match v.parse::<i32>() {
                Ok(n) => order = Some(n),
                Err(_) => refused.push((409, i)),
            },
            // the right property with a value this server cannot take
            (DAV_NS, "displayname", false) | (A, "calendar-color", false) => refused.push((409, i)),
            // everything else (a removal, a protected property such as `resourcetype`, a property the server does not store)
            _ => refused.push((403, i)),
        }
    }
    let ok = refused.is_empty() && !rq.prop_ops.is_empty();
    if ok {
        if d.store
            .set_calendar_props(c.id, name.as_deref(), color.as_deref(), order)
            .await
            .is_err()
        {
            return db_error();
        }
        d.mirror.touch();
    }
    let mut groups: Vec<(u16, Vec<String>)> = Vec::new();
    if ok {
        groups.push((
            200,
            rq.prop_ops.iter().map(|(n, k, _, _)| tag(n, k)).collect(),
        ));
    } else {
        for code in [403u16, 409] {
            let hit: Vec<String> = refused
                .iter()
                .filter(|(s, _)| *s == code)
                .map(|(_, i)| tag(&rq.prop_ops[*i].0, &rq.prop_ops[*i].1))
                .collect();
            if !hit.is_empty() {
                groups.push((code, hit));
            }
        }
        let dep: Vec<String> = rq
            .prop_ops
            .iter()
            .enumerate()
            .filter(|(i, _)| !refused.iter().any(|(_, r)| r == i))
            .map(|(_, (n, k, _, _))| tag(n, k))
            .collect();
        if !dep.is_empty() {
            groups.push((424, dep));
        }
        if groups.is_empty() {
            // an update that names no property at all
            return resp(400, &[("content-length", "0")], Body::empty());
        }
    }
    let r = xml::Response {
        href: cal_href(&c),
        groups,
        status: None,
        error: None,
    };
    xml_resp(207, xml::multistatus(&[r], None))
}

/// `#RGB`, `#RRGGBB` or `#RRGGBBAA`: what the calendar apps send.
fn valid_color(v: &str) -> bool {
    v.strip_prefix('#')
        .is_some_and(|h| matches!(h.len(), 3 | 6 | 8) && h.bytes().all(|b| b.is_ascii_hexdigit()))
}

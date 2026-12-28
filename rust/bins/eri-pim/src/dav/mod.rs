// SPDX-License-Identifier: MPL-2.0
//! CardDAV (RFC 6352) on top of the store: discovery, PROPFIND, REPORT (`addressbook-query`, `addressbook-multiget`,
//! `sync-collection` with tokens from the change log), GET / PUT / DELETE with ETags and preconditions.
//!
//! **Authentication.** Only device tokens: HTTP Basic, user name = the person, password = an `erip_...` token that belongs to
//! that person (`pim.device_token`, BLAKE3 hash, scope `pim`, revocable). This listener never reads the placeholder identity
//! headers of the internal API and never accepts the Brain's own token. The signed actor of `eri-authz` is not needed here:
//! the token IS the credential, bound to one person.
//!
//! **The Brain's tasks (signed actor, off by default).** `ERI_PIM_DAV_ACTOR_ALLOW` (empty = off) names the address ranges, matched on the
//! connecting peer itself (never a forwarded address), from which the Brain may use this listener with the signed actor of the
//! internal API instead of a device token, for TASK LISTS only: person = the actor's person, nothing wider (an administrator
//! or `all` grant, a service flag or an impersonation do not widen it), no CardDAV, no calendar that is not a task list, no
//! scheduling. See `docs/dev/eri-pim-tasks.md`.
//!
//! **What it never does.** No scheduling, no `calendar-*`, no `schedule-outbox`: nothing in this crate can send anything.

pub mod auth;
pub mod cal;
pub mod sched;
pub mod xml;

use crate::MirrorShared;
use auth::{Cidr, Limits, basic, client_ip, hash_token};
use axum::Router;
use axum::body::Body;
use axum::extract::{ConnectInfo, State};
use axum::http::{HeaderMap, Method, Request, StatusCode};
use axum::response::Response;
use eri_pim_core::vcard::{self, Photo};
use eri_pim_store::Store;
use eri_pim_store::dav::{Access, BookInfo, CardMeta, CardRow, Cond, DeleteOutcome, PutOutcome};
use percent_encoding::{AsciiSet, NON_ALPHANUMERIC, percent_decode_str, utf8_percent_encode};
use std::net::SocketAddr;
use std::sync::Arc;
use xml::{CARD, CS, DAV, Filter, Req, esc, esc_text};

pub struct DavConfig {
    pub allow: Vec<Cidr>,
    pub trusted_proxies: Vec<Cidr>,
    /// most entries in one `sync-collection` / query answer before a 507 and a resumable token
    pub page: usize,
    /// largest accepted card, in bytes
    pub max_card: usize,
    /// largest accepted inline photo, in bytes
    pub max_photo: usize,
    /// the zone in which floating times and all-day dates are read (`ERI_PIM_TZ`)
    pub local_tz: chrono_tz::Tz,
    /// ranges (matched on the direct peer) from which the Brain's signed actor is accepted for task lists; empty = off
    pub actor_allow: Vec<Cidr>,
    /// the verifier of that signed actor (its own replay memory); `None` = off
    pub actor: Option<Arc<crate::actorauth::ActorAuth>>,
}

/// What the Brain's signed actor must say to be accepted here: nothing else is a task client.
pub const TASKS_VIA: &str = "brain-tasks";

impl Default for DavConfig {
    fn default() -> Self {
        DavConfig {
            allow: vec![],
            trusted_proxies: vec![],
            page: 1000,
            max_card: 1 << 20,
            max_photo: 256 << 10,
            local_tz: chrono_tz::UTC,
            actor_allow: vec![],
            actor: None,
        }
    }
}

#[derive(Clone)]
pub struct Dav {
    pub store: Store,
    /// scheduling: a device's own writes may invite, through the gate (off by default)
    pub sched: Arc<crate::sched::Sched>,
    pub enabled: bool,
    pub cfg: Arc<DavConfig>,
    pub limits: Arc<Limits>,
    pub mirror: Arc<MirrorShared>,
}

pub fn router(d: Dav) -> Router {
    Router::new()
        .fallback(handle)
        .layer(axum::middleware::from_fn_with_state(
            d.mirror.clone(),
            crate::ops::track_dav,
        ))
        .with_state(d)
}

const SEG: &AsciiSet = &NON_ALPHANUMERIC
    .remove(b'-')
    .remove(b'.')
    .remove(b'_')
    .remove(b'~')
    .remove(b'@')
    .remove(b'+')
    .remove(b'=')
    .remove(b',')
    .remove(b':');

pub(crate) fn enc(s: &str) -> String {
    utf8_percent_encode(s, SEG).to_string()
}

pub(crate) fn dec(s: &str) -> String {
    percent_decode_str(s).decode_utf8_lossy().into_owned()
}

pub(crate) fn principal_href(p: &str) -> String {
    format!("/dav/principals/{}/", enc(p))
}
pub(crate) fn home_href(p: &str) -> String {
    format!("/dav/addressbooks/{}/", enc(p))
}
/// Where a book lives for the person looking at it: their own books under their name, a book SHARED with them inside their
/// home as `<owner>~<slug>` (a client expects the members of its home to be under it).
fn book_href(b: &BookInfo) -> String {
    if b.owner == b.viewer {
        format!("/dav/addressbooks/{}/{}/", enc(&b.owner), enc(&b.slug))
    } else {
        format!(
            "/dav/addressbooks/{}/{}~{}/",
            enc(&b.viewer),
            enc(&b.owner),
            enc(&b.slug)
        )
    }
}
fn card_href(b: &BookInfo, href: &str) -> String {
    format!("{}{}", book_href(b), enc(href))
}
fn sync_token(book: i64, seq: i64) -> String {
    format!("urn:eri-pim:{book}:{seq}")
}

pub(crate) fn resp(status: u16, headers: &[(&str, &str)], body: impl Into<Body>) -> Response {
    let mut b = Response::builder()
        .status(StatusCode::from_u16(status).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR));
    for (k, v) in headers {
        b = b.header(*k, *v);
    }
    b.body(body.into())
        .unwrap_or_else(|_| Response::new(Body::empty()))
}

pub(crate) fn xml_resp(status: u16, body: String) -> Response {
    resp(
        status,
        &[
            ("content-type", "application/xml; charset=utf-8"),
            ("dav", "1, 3, addressbook, calendar-access"),
        ],
        body,
    )
}

pub(crate) fn dav_error(status: u16, inner: &str) -> Response {
    xml_resp(status, xml::error_body(inner))
}

fn unauthorized() -> Response {
    resp(
        401,
        &[
            ("www-authenticate", "Basic realm=\"ERI\", charset=\"UTF-8\""),
            ("content-length", "0"),
        ],
        Body::empty(),
    )
}

fn too_many(secs: u64) -> Response {
    resp(
        429,
        &[("retry-after", &secs.to_string()), ("content-length", "0")],
        Body::empty(),
    )
}

pub(crate) struct Who {
    pub(crate) person: String,
    /// the device token's id; 0 for the Brain's signed actor
    pub(crate) token: i64,
    /// the Brain's signed actor: task lists only, never invitations
    pub(crate) brain: bool,
}

impl Who {
    pub(crate) fn writer(&self) -> crate::sched::Writer {
        if self.brain {
            crate::sched::Writer::brain(&self.person)
        } else {
            crate::sched::Writer::device(&self.person, &self.token.to_string())
        }
    }

    /// Who wrote it, for the change log.
    pub(crate) fn origin(&self) -> String {
        if self.brain {
            format!("brain:{}", self.person)
        } else {
            format!("device:{}", self.token)
        }
    }
}

/// Check the credentials. The failure window is per SOURCE ADDRESS only: tokens are 256 random bits, so counting failures per user
/// name would protect nothing and would let anyone lock a named person's devices out. The error carries a reason code for the
/// audit line (never a name).
async fn authenticate(
    d: &Dav,
    parts: &axum::http::request::Parts,
    peer: std::net::IpAddr,
    ip: &str,
) -> Result<Who, (&'static str, Response)> {
    let headers = &parts.headers;
    let ipk = format!("ip:{ip}");
    if d.limits.failures.blocked(&ipk) {
        return Err(("locked_out", too_many(d.limits.failures.span_secs())));
    }
    let fail = |reason: &'static str| {
        d.limits.failures.hit(&ipk);
        (reason, unauthorized())
    };
    if headers.contains_key(eri_actorsig::H_ACTOR) || headers.contains_key(eri_actorsig::H_SIG) {
        return brain_actor(d, parts, peer, &fail);
    }
    let Some((user, pass)) = basic(headers) else {
        return Err(("no_credentials", unauthorized()));
    };
    if !pass.starts_with("erip_") {
        return Err(fail("not_a_device_token"));
    }
    match d.store.token_lookup(&hash_token(&pass)).await {
        Ok(Some((id, person))) if person.eq_ignore_ascii_case(user.trim()) => {
            if !d.limits.requests.hit(&format!("t:{id}")) {
                return Err(("rate_limited", too_many(60)));
            }
            let _ = d.store.token_touch(id).await;
            Ok(Who {
                person: person.to_lowercase(),
                token: id,
                brain: false,
            })
        }
        Ok(_) => Err(fail("bad_token")),
        Err(_) => Err((
            "database",
            resp(503, &[("content-length", "0")], Body::empty()),
        )),
    }
}

/// The Brain's signed actor. Accepted only from `actor_allow` (the direct peer, so a forwarded header cannot claim it), with a
/// valid unreplayed signature over the method and the path as sent, `via` = [`TASKS_VIA`], and nothing that could widen the
/// person: the actor acts as its own person and nobody else. A person with no PIM scope is refused here (a distinct 403, not an
/// empty home that would read as "no tasks").
fn brain_actor(
    d: &Dav,
    parts: &axum::http::request::Parts,
    peer: std::net::IpAddr,
    fail: &dyn Fn(&'static str) -> (&'static str, Response),
) -> Result<Who, (&'static str, Response)> {
    let (Some(a), false) = (d.cfg.actor.as_ref(), d.cfg.actor_allow.is_empty()) else {
        return Err(("actor_off", unauthorized()));
    };
    if !d.cfg.actor_allow.iter().any(|c| c.contains(peer)) {
        return Err(fail("actor_peer_not_allowed"));
    }
    let v = a.verify(parts.method.as_str(), parts.uri.path(), &parts.headers);
    let who = match v.0 {
        Ok(actor) => actor,
        Err(why) => {
            return Err(fail(if why == "replay" {
                "actor_replay"
            } else {
                "actor_refused"
            }));
        }
    };
    if who.via != TASKS_VIA
        || who.admin
        || !who.impersonator.is_empty()
        || who.scopes.iter().any(|s| s == "all")
        || !who.can_use(&who.person)
    {
        return Err(fail("actor_not_tasks"));
    }
    if !d.limits.requests.hit(&format!("a:{}", who.person)) {
        return Err(("rate_limited", too_many(60)));
    }
    Ok(Who {
        person: who.person,
        token: 0,
        brain: true,
    })
}

/// The audit line of a request that was refused before it reached a resource: a reason code and the status, nothing else.
fn refused(reason: &'static str, r: Response) -> Response {
    eri_obs::tracing::info!(reason = reason, status = r.status().as_u16(), "dav refused");
    r
}

pub(crate) enum Route {
    WellKnown,
    Root,
    Principal(String),
    Home(String),
    Book(String, String),
    Card(String, String, String),
    CalHome(String),
    Cal(String, String),
    Obj(String, String, String),
    /// the scheduling inbox (`true`) or outbox (`false`) of a person; they exist only while scheduling is on
    SchedBox(String, bool),
    SchedItem(String, String),
    Other,
}

fn route(path: &str) -> Route {
    if path == "/.well-known/carddav" || path == "/.well-known/caldav" {
        return Route::WellKnown;
    }
    let Some(rest) = path.strip_prefix("/dav") else {
        return Route::Other;
    };
    let segs: Vec<String> = rest.split('/').filter(|s| !s.is_empty()).map(dec).collect();
    match segs
        .iter()
        .map(String::as_str)
        .collect::<Vec<_>>()
        .as_slice()
    {
        [] => Route::Root,
        ["principals"] | ["addressbooks"] | ["calendars"] => Route::Root,
        ["principals", p] => Route::Principal((*p).to_string()),
        ["addressbooks", o] => Route::Home((*o).to_string()),
        ["calendars", o] => Route::CalHome((*o).to_string()),
        ["calendars", o, "inbox"] => Route::SchedBox((*o).to_string(), true),
        ["calendars", o, "outbox"] => Route::SchedBox((*o).to_string(), false),
        ["calendars", o, "inbox", h] => Route::SchedItem((*o).to_string(), (*h).to_string()),
        ["calendars", o, sl] => Route::Cal((*o).to_string(), (*sl).to_string()),
        ["calendars", o, sl, h] => {
            Route::Obj((*o).to_string(), (*sl).to_string(), (*h).to_string())
        }
        ["addressbooks", o, s] => Route::Book((*o).to_string(), (*s).to_string()),
        ["addressbooks", o, s, h] => {
            Route::Card((*o).to_string(), (*s).to_string(), (*h).to_string())
        }
        _ => Route::Other,
    }
}

async fn handle(
    State(d): State<Dav>,
    ConnectInfo(peer): ConnectInfo<SocketAddr>,
    req: Request<Body>,
) -> Response {
    if !d.enabled {
        return resp(404, &[("content-length", "0")], Body::empty());
    }
    let (parts, body) = req.into_parts();
    let ip = client_ip(peer.ip(), &parts.headers, &d.cfg.trusted_proxies);
    if !d.cfg.allow.is_empty() && !d.cfg.allow.iter().any(|c| c.contains(ip)) {
        return refused(
            "not_allowed",
            resp(403, &[("content-length", "0")], Body::empty()),
        );
    }
    let path = parts.uri.path().to_string();
    let method = parts.method.as_str().to_string();
    let r = route(&path);
    if matches!(r, Route::WellKnown) {
        return resp(
            301,
            &[("location", "/dav/"), ("content-length", "0")],
            Body::empty(),
        );
    }
    if matches!(r, Route::Other) {
        return resp(404, &[("content-length", "0")], Body::empty());
    }
    if parts.method == Method::OPTIONS {
        return resp(
            200,
            &[
                ("dav", "1, 3, addressbook, calendar-access"),
                ("allow", "OPTIONS, GET, HEAD, PUT, DELETE, PROPFIND, REPORT"),
                ("content-length", "0"),
            ],
            Body::empty(),
        );
    }
    let who = match authenticate(&d, &parts, peer.ip(), &ip.to_string()).await {
        Ok(w) => w,
        Err((reason, r)) => return refused(reason, r),
    };
    let limit = d.cfg.max_card + (64 << 10);
    let bytes = match axum::body::to_bytes(body, limit).await {
        Ok(b) => b,
        Err(_) => return dav_error(413, "<C:max-resource-size/>"),
    };
    if who.brain {
        // the Brain's actor is a task client: no address books, no principals, no calendar that is not a task list
        let ok = match &r {
            Route::CalHome(_) => {
                // a person who is not provisioned has no lists at all: say so, an empty home would read as "no tasks"
                match d.store.calendars_for(&who.person).await {
                    Ok(c) if c.iter().any(|c| c.owner == who.person) => true,
                    Ok(_) => {
                        return refused(
                            "actor_person_not_provisioned",
                            resp(
                                403,
                                &[
                                    ("x-error-code", "pim.person_not_provisioned"),
                                    ("content-length", "0"),
                                ],
                                Body::empty(),
                            ),
                        );
                    }
                    Err(_) => return db_error(),
                }
            }
            Route::Cal(o, s) | Route::Obj(o, s, _) => {
                parts.method.as_str() == "MKCALENDAR" || {
                    matches!(d.store.calendar_at(&who.person, o, s).await,
                        Ok(Some(c)) if c.is_tasks())
                }
            }
            _ => false,
        };
        if !ok {
            return refused(
                "actor_not_a_task_list",
                resp(403, &[("content-length", "0")], Body::empty()),
            );
        }
    }
    let (label, out) = dispatch(&d, &who, &parts.method, &parts.headers, r, &bytes).await;
    let rid = parts
        .extensions
        .get::<crate::ops::RequestId>()
        .map_or("", |r| r.0.as_str());
    eri_obs::tracing::info!(
        request_id = rid,
        token = who.token,
        method = method.as_str(),
        route = label,
        status = out.status().as_u16(),
        "dav"
    );
    out
}

async fn dispatch(
    d: &Dav,
    who: &Who,
    m: &Method,
    h: &HeaderMap,
    r: Route,
    body: &[u8],
) -> (&'static str, Response) {
    let depth = h
        .get("depth")
        .and_then(|v| v.to_str().ok())
        .map(str::trim)
        .unwrap_or("0")
        .to_string();
    match (m.as_str(), r) {
        ("PROPFIND", Route::SchedBox(o, inbox)) => (
            "propfind",
            sched::propfind(d, who, &o, None, inbox, &depth, body).await,
        ),
        ("PROPFIND", Route::SchedItem(o, item)) => (
            "propfind",
            sched::propfind(d, who, &o, Some(&item), true, &depth, body).await,
        ),
        ("GET" | "HEAD", Route::SchedItem(o, item)) => (
            "get",
            sched::get_item(d, who, &o, &item, m == Method::HEAD).await,
        ),
        ("DELETE", Route::SchedItem(o, item)) => {
            ("delete", sched::delete_item(d, who, h, &o, &item).await)
        }
        ("POST", Route::SchedBox(o, false)) => ("post", sched::post_outbox(d, who, &o, body).await),
        // the scheduling collections are made by the server: nothing creates, changes or fills them
        (
            "MKCALENDAR" | "MKCOL" | "PROPPATCH" | "PUT" | "MOVE" | "COPY",
            Route::SchedBox(..) | Route::SchedItem(..),
        ) => (
            "refused",
            resp(403, &[("content-length", "0")], Body::empty()),
        ),
        ("PROPFIND", r @ (Route::CalHome(_) | Route::Cal(..) | Route::Obj(..))) => {
            ("propfind", cal::propfind(d, who, r, &depth, body).await)
        }
        ("REPORT", Route::Cal(o, s)) => ("report", cal::report(d, who, &o, &s, body).await),
        ("GET" | "HEAD", Route::Obj(o, s, href)) => (
            "get",
            cal::get_object(d, who, h, &o, &s, &href, m == Method::HEAD).await,
        ),
        ("PUT", Route::Obj(o, s, href)) => {
            ("put", cal::put_object(d, who, h, &o, &s, &href, body).await)
        }
        ("DELETE", Route::Obj(o, s, href)) => {
            ("delete", cal::delete_object(d, who, h, &o, &s, &href).await)
        }
        ("MKCALENDAR", Route::Cal(o, s)) => {
            ("mkcalendar", cal::mkcalendar(d, who, &o, &s, body).await)
        }
        ("PROPPATCH", Route::Cal(o, s)) => {
            ("proppatch", cal::proppatch(d, who, &o, &s, body).await)
        }
        ("PROPFIND", r) => ("propfind", propfind(d, who, r, &depth, body).await),
        ("REPORT", Route::Book(o, s)) => ("report", report(d, who, &o, &s, body).await),
        ("REPORT", _) => ("report", dav_error(403, "<D:supported-report/>")),
        ("GET" | "HEAD", Route::Card(o, s, href)) => (
            "get",
            get_card(d, who, h, &o, &s, &href, m == Method::HEAD).await,
        ),
        ("PUT", Route::Card(o, s, href)) => ("put", put_card(d, who, h, &o, &s, &href, body).await),
        ("DELETE", Route::Card(o, s, href)) => {
            ("delete", delete_card(d, who, h, &o, &s, &href).await)
        }
        ("PROPPATCH" | "MKCOL" | "DELETE" | "MOVE" | "COPY" | "PUT", _) => (
            "refused",
            resp(403, &[("content-length", "0")], Body::empty()),
        ),
        _ => (
            "other",
            resp(
                405,
                &[
                    ("allow", "OPTIONS, GET, HEAD, PUT, DELETE, PROPFIND, REPORT"),
                    ("content-length", "0"),
                ],
                Body::empty(),
            ),
        ),
    }
}

// ── properties ───────────────────────────────────────────────────────────────────

enum Res<'a> {
    Root,
    Principal(&'a str),
    Home(&'a str),
    Book(&'a BookInfo),
    Card(&'a BookInfo, &'a CardMeta),
}

pub(crate) fn privileges(a: Access, collection: bool) -> String {
    let mut p = String::from(
        "<D:privilege><D:read/></D:privilege><D:privilege><D:read-current-user-privilege-set/></D:privilege>",
    );
    if a.can_write() {
        p.push_str(
            "<D:privilege><D:write/></D:privilege><D:privilege><D:write-content/></D:privilege>",
        );
        if collection {
            p.push_str(
                "<D:privilege><D:bind/></D:privilege><D:privilege><D:unbind/></D:privilege>",
            );
        }
    }
    format!("<D:current-user-privilege-set>{p}</D:current-user-privilege-set>")
}

const REPORTS: &str = "<D:supported-report-set>\
<D:supported-report><D:report><C:addressbook-query/></D:report></D:supported-report>\
<D:supported-report><D:report><C:addressbook-multiget/></D:report></D:supported-report>\
<D:supported-report><D:report><D:sync-collection/></D:report></D:supported-report>\
</D:supported-report-set>";

fn prop(res: &Res<'_>, ns: &str, local: &str, me: &str) -> Option<String> {
    let user_principal = || {
        format!(
            "<D:current-user-principal><D:href>{}</D:href></D:current-user-principal>",
            esc(&principal_href(me))
        )
    };
    match (ns, local) {
        (DAV, "resourcetype") => Some(match res {
            Res::Root | Res::Home(_) => "<D:resourcetype><D:collection/></D:resourcetype>".into(),
            Res::Principal(_) => "<D:resourcetype><D:collection/><D:principal/></D:resourcetype>".into(),
            Res::Book(_) => "<D:resourcetype><D:collection/><C:addressbook/></D:resourcetype>".into(),
            Res::Card(..) => "<D:resourcetype/>".into(),
        }),
        (DAV, "displayname") => Some(format!(
            "<D:displayname>{}</D:displayname>",
            esc_text(match res {
                Res::Root => "ERI",
                Res::Principal(p) | Res::Home(p) => p,
                Res::Book(b) => &b.display_name,
                Res::Card(_, c) => &c.fn_,
            })
        )),
        (DAV, "getetag") => match res {
            Res::Card(_, c) => Some(format!("<D:getetag>{}</D:getetag>", esc_text(&c.etag))),
            _ => None,
        },
        (DAV, "getcontenttype") => match res {
            Res::Card(..) => Some("<D:getcontenttype>text/vcard; charset=utf-8</D:getcontenttype>".into()),
            _ => None,
        },
        (CS, "getctag") => match res {
            Res::Book(b) => Some(format!("<CS:getctag>eri-{}-{}</CS:getctag>", b.id, b.sync_seq)),
            _ => None,
        },
        (DAV, "sync-token") => match res {
            Res::Book(b) => Some(format!("<D:sync-token>{}</D:sync-token>", sync_token(b.id, b.sync_seq))),
            _ => None,
        },
        (DAV, "supported-report-set") => match res {
            Res::Book(_) => Some(REPORTS.into()),
            _ => None,
        },
        (DAV, "current-user-privilege-set") => Some(match res {
            Res::Book(b) => privileges(b.access, true),
            Res::Card(b, _) => privileges(b.access, false),
            _ => privileges(Access::Read, true),
        }),
        (DAV, "current-user-principal") => Some(user_principal()),
        (DAV, "principal-URL") => match res {
            Res::Principal(p) => Some(format!("<D:principal-URL><D:href>{}</D:href></D:principal-URL>", esc(&principal_href(p)))),
            _ => None,
        },
        (DAV, "owner") => match res {
            Res::Book(b) => Some(format!("<D:owner><D:href>{}</D:href></D:owner>", esc(&principal_href(&b.owner)))),
            _ => None,
        },
        (xml::CAL, "calendar-home-set") => match res {
            Res::Principal(p) => Some(format!("<CAL:calendar-home-set><D:href>{}</D:href></CAL:calendar-home-set>", esc(&cal::cal_home_href(p)))),
            _ => None,
        },
        (CARD, "addressbook-home-set") => match res {
            Res::Principal(p) => Some(format!("<C:addressbook-home-set><D:href>{}</D:href></C:addressbook-home-set>", esc(&home_href(p)))),
            _ => None,
        },
        (CARD, "supported-address-data") => match res {
            Res::Book(_) => Some("<C:supported-address-data><C:address-data-type content-type=\"text/vcard\" version=\"3.0\"/><C:address-data-type content-type=\"text/vcard\" version=\"4.0\"/></C:supported-address-data>".into()),
            _ => None,
        },
        (CARD, "max-resource-size") => match res {
            Res::Book(_) => Some("<C:max-resource-size>1048576</C:max-resource-size>".into()),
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

pub(crate) fn tag_of(ns: &str, local: &str) -> String {
    match ns {
        DAV => format!("<D:{local}/>"),
        CARD => format!("<C:{local}/>"),
        CS => format!("<CS:{local}/>"),
        _ => format!("<X:{local} xmlns:X=\"{}\"/>", esc(ns)),
    }
}

fn response_for(href: String, res: &Res<'_>, rq: &Req, me: &str) -> xml::Response {
    let asked: Vec<(String, String)> = if rq.propname || rq.allprop || rq.props.is_empty() {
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
            Some(x) if rq.propname => {
                let _ = x;
                found.push(tag_of(ns, local));
            }
            Some(x) => found.push(x),
            None if rq.allprop || rq.props.is_empty() => {}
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

pub(crate) fn forbidden() -> Response {
    resp(403, &[("content-length", "0")], Body::empty())
}

pub(crate) fn not_found() -> Response {
    resp(404, &[("content-length", "0")], Body::empty())
}

pub(crate) fn db_error() -> Response {
    resp(500, &[("content-length", "0")], Body::empty())
}

async fn propfind(d: &Dav, who: &Who, r: Route, depth: &str, body: &[u8]) -> Response {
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
        Route::Root => out.push(response_for("/dav/".into(), &Res::Root, &rq, me)),
        Route::Principal(p) => {
            if p != me {
                return forbidden();
            }
            let mut r = response_for(principal_href(&p), &Res::Principal(&p), &rq, me);
            // RFC 6638: where the scheduling collections are and which addresses are this person's (only while scheduling is on)
            if sched::visible(d).await {
                sched::extend_principal(&mut r, &rq, me, &d.sched.addresses_of(me));
            }
            out.push(r);
        }
        Route::Home(o) => {
            if o != me {
                return forbidden();
            }
            out.push(response_for(home_href(&o), &Res::Home(&o), &rq, me));
            if deep {
                match d.store.books_for(me).await {
                    Ok(books) => {
                        for b in &books {
                            out.push(response_for(book_href(b), &Res::Book(b), &rq, me));
                        }
                    }
                    Err(_) => return db_error(),
                }
            }
        }
        Route::Book(o, s) => {
            let Ok(Some(b)) = d.store.book_at(me, &o, &s).await else {
                return not_found();
            };
            out.push(response_for(book_href(&b), &Res::Book(&b), &rq, me));
            if deep {
                match d.store.card_metas(b.id).await {
                    Ok(cards) => {
                        for c in &cards {
                            out.push(response_for(
                                card_href(&b, &c.href),
                                &Res::Card(&b, c),
                                &rq,
                                me,
                            ));
                        }
                    }
                    Err(_) => return db_error(),
                }
            }
        }
        Route::Card(o, s, h) => {
            let Ok(Some(b)) = d.store.book_at(me, &o, &s).await else {
                return not_found();
            };
            let Ok(c) = d
                .store
                .card_metas_by_hrefs(b.id, std::slice::from_ref(&h))
                .await
            else {
                return db_error();
            };
            let Some(c) = c.first() else {
                return not_found();
            };
            out.push(response_for(
                card_href(&b, &c.href),
                &Res::Card(&b, c),
                &rq,
                me,
            ));
        }
        Route::WellKnown
        | Route::Other
        | Route::CalHome(_)
        | Route::Cal(..)
        | Route::Obj(..)
        | Route::SchedBox(..)
        | Route::SchedItem(..) => {
            return not_found();
        }
    }
    xml_resp(207, xml::multistatus(&out, None))
}

// ── reports ──────────────────────────────────────────────────────────────────────

fn address_data(row: &CardRow, version: Option<&str>) -> String {
    let text = match (version, row.version.as_str()) {
        (Some("4.0"), "3.0") => vcard::parse(&row.raw)
            .map(|c| c.to_v4().to_string_canonical())
            .unwrap_or_else(|_| String::from_utf8_lossy(&row.raw).into_owned()),
        (Some("3.0"), "4.0") => vcard::parse(&row.raw)
            .map(|c| c.to_v3().to_string_canonical())
            .unwrap_or_else(|_| String::from_utf8_lossy(&row.raw).into_owned()),
        _ => String::from_utf8_lossy(&row.raw).into_owned(),
    };
    format!("<C:address-data>{}</C:address-data>", esc_text(&text))
}

/// The response elements of some cards of a book: the properties asked for, with the vCard when `address-data` is among them.
async fn card_responses(
    d: &Dav,
    b: &BookInfo,
    metas: &[CardMeta],
    rq: &Req,
    me: &str,
) -> Result<Vec<xml::Response>, ()> {
    let want_data = rq.address_data.is_some()
        || rq
            .props
            .iter()
            .any(|(n, l)| n == CARD && l == "address-data");
    let version = rq.address_data.clone().flatten();
    let mut raws = std::collections::HashMap::new();
    if want_data {
        for chunk in metas.chunks(200) {
            let hrefs: Vec<String> = chunk.iter().map(|c| c.href.clone()).collect();
            for row in d.store.cards_raw(b.id, &hrefs).await.map_err(|_| ())? {
                raws.insert(row.href.clone(), row);
            }
        }
    }
    let mut out = Vec::new();
    for c in metas {
        let mut r = response_for(
            card_href(b, &c.href),
            &Res::Card(b, c),
            &Req {
                props: rq
                    .props
                    .iter()
                    .filter(|(n, l)| !(n == CARD && l == "address-data"))
                    .cloned()
                    .collect(),
                ..Req::default()
            },
            me,
        );
        if want_data && let Some(row) = raws.get(&c.href) {
            if let Some(g) = r.groups.iter_mut().find(|(code, _)| *code == 200) {
                g.1.push(address_data(row, version.as_deref()));
            } else {
                r.groups
                    .insert(0, (200, vec![address_data(row, version.as_deref())]));
            }
        }
        out.push(r);
    }
    Ok(out)
}

async fn report(d: &Dav, who: &Who, owner: &str, slug: &str, body: &[u8]) -> Response {
    let me = who.person.as_str();
    let Ok(rq) = xml::parse(body) else {
        return resp(400, &[("content-length", "0")], Body::empty());
    };
    let Ok(Some(b)) = d.store.book_at(me, owner, slug).await else {
        return not_found();
    };
    match rq.root.as_str() {
        "sync-collection" => sync_collection(d, &b, &rq, me).await,
        "addressbook-multiget" => {
            let prefix = dec(&book_href(&b));
            let mut hrefs: Vec<String> = Vec::new();
            let mut missing = Vec::new();
            for h in &rq.hrefs {
                // RFC 4918: a client may send an absolute URL; only its path counts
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
            let Ok(metas) = d.store.card_metas_by_hrefs(b.id, &hrefs).await else {
                return db_error();
            };
            let Ok(mut out) = card_responses(d, &b, &metas, &rq, me).await else {
                return db_error();
            };
            for h in hrefs
                .iter()
                .filter(|h| !metas.iter().any(|m| &m.href == *h))
            {
                out.push(xml::Response {
                    href: card_href(&b, h),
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
        "addressbook-query" => {
            let Ok(all) = d.store.card_metas(b.id).await else {
                return db_error();
            };
            let limit = rq.nresults.unwrap_or(d.cfg.page).min(d.cfg.page);
            let matched = match &rq.filter {
                Some(f) if !f.props.is_empty() => match filter_cards(d, &b, &all, f).await {
                    Ok(m) => m,
                    Err(()) => return db_error(),
                },
                _ => all,
            };
            let truncated = matched.len() > limit;
            let page: Vec<CardMeta> = matched.into_iter().take(limit).collect();
            let Ok(mut out) = card_responses(d, &b, &page, &rq, me).await else {
                return db_error();
            };
            if truncated {
                out.push(xml::Response {
                    href: book_href(&b),
                    groups: vec![],
                    status: Some(507),
                    error: Some("<D:number-of-matches-within-limits/>".into()),
                });
            }
            xml_resp(207, xml::multistatus(&out, None))
        }
        _ => dav_error(403, "<D:supported-report/>"),
    }
}

/// Evaluate a filter against the cards, reading them in chunks.
async fn filter_cards(
    d: &Dav,
    b: &BookInfo,
    metas: &[CardMeta],
    f: &Filter,
) -> Result<Vec<CardMeta>, ()> {
    let mut out = Vec::new();
    for chunk in metas.chunks(200) {
        let hrefs: Vec<String> = chunk.iter().map(|c| c.href.clone()).collect();
        let rows = d.store.cards_raw(b.id, &hrefs).await.map_err(|_| ())?;
        for c in chunk {
            if let Some(row) = rows.iter().find(|r| r.href == c.href)
                && card_matches(f, &row.raw)
            {
                out.push(c.clone());
            }
        }
    }
    Ok(out)
}

fn values_of(card: &vcard::VCard, name: &str) -> Vec<String> {
    card.lines
        .iter()
        .filter(|l| l.name == name)
        .map(|l| {
            let v = eri_pim_core::content::unescape_text(&l.value);
            match name {
                "N" | "ORG" | "ADR" => eri_pim_core::content::split_unescaped(&l.value, ';')
                    .iter()
                    .map(|p| eri_pim_core::content::unescape_text(p))
                    .filter(|p| !p.is_empty())
                    .collect::<Vec<_>>()
                    .join(" "),
                "TEL" => v.trim_start_matches("tel:").to_string(),
                "EMAIL" => v.trim_start_matches("mailto:").to_string(),
                _ => v,
            }
        })
        .collect()
}

pub fn card_matches(f: &Filter, raw: &[u8]) -> bool {
    let Ok(card) = vcard::parse(raw) else {
        return false;
    };
    let one = |p: &xml::PropFilter| -> bool {
        let vals = values_of(&card, &p.name);
        if p.not_defined {
            return vals.is_empty();
        }
        if p.texts.is_empty() {
            return !vals.is_empty();
        }
        let test = |t: &xml::TextMatch| -> bool {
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
    if f.any_of {
        f.props.iter().any(one)
    } else {
        f.props.iter().all(one)
    }
}

/// Parse `urn:eri-pim:<book>:<seq>[:<url-encoded href>]`.
fn parse_token(t: &str, book: i64) -> Option<(i64, Option<String>)> {
    let rest = t.strip_prefix("urn:eri-pim:")?;
    let mut it = rest.splitn(3, ':');
    let b: i64 = it.next()?.parse().ok()?;
    let seq: i64 = it.next()?.parse().ok()?;
    if b != book || seq < 0 {
        return None;
    }
    Some((seq, it.next().map(dec)))
}

async fn sync_collection(d: &Dav, b: &BookInfo, rq: &Req, me: &str) -> Response {
    let invalid = || dav_error(403, "<D:valid-sync-token/>");
    if rq.sync_level.as_deref().is_some_and(|l| l != "1") {
        return resp(400, &[("content-length", "0")], Body::empty());
    }
    let page = rq.nresults.unwrap_or(d.cfg.page).clamp(1, d.cfg.page);
    let token = rq.sync_token.as_deref().filter(|t| !t.is_empty());
    // the token is read first (a malformed one is refused at once), then everything the answer needs in ONE snapshot
    let parsed = match token {
        None => None,
        Some(t) => match parse_token(t, b.id) {
            None => return invalid(),
            p => p,
        },
    };
    let since_arg = parsed
        .as_ref()
        .and_then(|(s, after)| after.is_none().then_some(*s));
    let Ok(view) = d.store.sync_view("addressbook", b.id, since_arg).await else {
        return db_error();
    };
    let (floor, head) = (view.floor, view.head);
    let mut out: Vec<xml::Response> = Vec::new();
    let new_token;
    // first synchronisation, or the next page of one
    let initial = match parsed {
        None => Some((head, None)),
        Some((seq, after)) => {
            if seq < floor || seq > head {
                return invalid();
            }
            after.map(|a| (seq, Some(a)))
        }
    };
    if let Some((seq0, after)) = initial {
        let Ok(mut metas) = d
            .store
            .card_metas_after(b.id, after.as_deref(), page as i64 + 1)
            .await
        else {
            return db_error();
        };
        let more = metas.len() > page;
        metas.truncate(page);
        let Ok(rs) = card_responses(d, b, &metas, rq, me).await else {
            return db_error();
        };
        out.extend(rs);
        if more {
            let last = metas.last().map(|m| m.href.clone()).unwrap_or_default();
            out.push(xml::Response {
                href: book_href(b),
                groups: vec![],
                status: Some(507),
                error: Some("<D:number-of-matches-within-limits/>".into()),
            });
            new_token = format!("urn:eri-pim:{}:{}:{}", b.id, seq0, enc(&last));
        } else {
            new_token = sync_token(b.id, seq0);
        }
    } else {
        let since = token
            .and_then(|t| parse_token(t, b.id))
            .map(|(s, _)| s)
            .unwrap_or(0);
        let changes = view.changes;
        let more = changes.len() > page;
        let taken: Vec<_> = changes.iter().take(page).collect();
        let live: Vec<String> = taken
            .iter()
            .filter(|c| !c.deleted)
            .map(|c| c.href.clone())
            .collect();
        let Ok(metas) = d.store.card_metas_by_hrefs(b.id, &live).await else {
            return db_error();
        };
        let Ok(mut rs) = card_responses(d, b, &metas, rq, me).await else {
            return db_error();
        };
        // keep the change order; a card that vanished meanwhile is a 404 as well
        for c in &taken {
            if c.deleted || !metas.iter().any(|m| m.href == c.href) {
                out.push(xml::Response {
                    href: card_href(b, &c.href),
                    groups: vec![],
                    status: Some(404),
                    error: None,
                });
            } else if let Some(i) = rs.iter().position(|r| r.href == card_href(b, &c.href)) {
                out.push(rs.remove(i));
            }
        }
        if more {
            out.push(xml::Response {
                href: book_href(b),
                groups: vec![],
                status: Some(507),
                error: Some("<D:number-of-matches-within-limits/>".into()),
            });
            new_token = sync_token(b.id, taken.last().map_or(since, |c| c.seq));
        } else {
            new_token = sync_token(b.id, head);
        }
    }
    xml_resp(207, xml::multistatus(&out, Some(&new_token)))
}

// ── resources ────────────────────────────────────────────────────────────────────

pub(crate) fn etag_matches(header: Option<&str>, etag: &str) -> bool {
    header.is_some_and(|h| {
        h.split(',')
            .any(|t| t.trim() == "*" || t.trim().trim_start_matches("W/") == etag)
    })
}

async fn open_book(
    d: &Dav,
    who: &Who,
    o: &str,
    s: &str,
    write: bool,
) -> Result<BookInfo, Response> {
    match d.store.book_at(&who.person, o, s).await {
        Ok(Some(b)) if !write || b.access.can_write() => Ok(b),
        Ok(Some(_)) => Err(dav_error(403, "<D:need-privileges/>")),
        Ok(None) => Err(not_found()),
        Err(_) => Err(db_error()),
    }
}

pub(crate) fn hv<'a>(h: &'a HeaderMap, k: &str) -> Option<&'a str> {
    h.get(k).and_then(|v| v.to_str().ok())
}

async fn get_card(
    d: &Dav,
    who: &Who,
    h: &HeaderMap,
    o: &str,
    s: &str,
    href: &str,
    head: bool,
) -> Response {
    let b = match open_book(d, who, o, s, false).await {
        Ok(b) => b,
        Err(r) => return r,
    };
    let Ok(row) = d.store.card_row(b.id, href).await else {
        return db_error();
    };
    let Some(row) = row else { return not_found() };
    if etag_matches(hv(h, "if-none-match"), &row.etag) {
        return resp(304, &[("etag", &row.etag)], Body::empty());
    }
    // `Accept: text/vcard; version=3.0` (or 4.0) gets that version; anything else gets the stored bytes
    let want = hv(h, "accept").and_then(|a| {
        a.split(',').find_map(|p| {
            p.split(';').skip(1).find_map(|q| {
                q.trim()
                    .strip_prefix("version=")
                    .map(|v| v.trim_matches('"').to_string())
            })
        })
    });
    let bytes: Vec<u8> = match (want.as_deref(), row.version.as_str()) {
        (Some("4.0"), "3.0") => vcard::parse(&row.raw)
            .map(|c| c.to_v4().to_string_canonical().into_bytes())
            .unwrap_or(row.raw.clone()),
        (Some("3.0"), "4.0") => vcard::parse(&row.raw)
            .map(|c| c.to_v3().to_string_canonical().into_bytes())
            .unwrap_or(row.raw.clone()),
        _ => row.raw.clone(),
    };
    let len = bytes.len().to_string();
    resp(
        200,
        &[
            ("content-type", "text/vcard; charset=utf-8"),
            ("etag", &row.etag),
            ("content-length", &len),
        ],
        if head {
            Body::empty()
        } else {
            Body::from(bytes)
        },
    )
}

async fn put_card(
    d: &Dav,
    who: &Who,
    h: &HeaderMap,
    o: &str,
    s: &str,
    href: &str,
    body: &[u8],
) -> Response {
    let b = match open_book(d, who, o, s, true).await {
        Ok(b) => b,
        Err(r) => return r,
    };
    if body.len() > d.cfg.max_card {
        return dav_error(413, "<C:max-resource-size/>");
    }
    let card = match vcard::parse(body) {
        Ok(c) => c,
        Err(eri_pim_core::Error::TooLarge) => return dav_error(413, "<C:max-resource-size/>"),
        Err(_) => return dav_error(403, "<C:valid-address-data/>"),
    };
    if let Some(Photo::Inline { approx_bytes }) = card.index("").photo
        && approx_bytes > d.cfg.max_photo
    {
        return dav_error(413, "<C:max-resource-size/>");
    }
    let cond = Cond {
        if_match: hv(h, "if-match").map(String::from),
        if_none_match_star: hv(h, "if-none-match").is_some_and(|v| v.trim() == "*"),
    };
    match d
        .store
        .put_card_dav(b.id, &b.owner, href, body, &cond, &who.origin())
        .await
    {
        Ok(PutOutcome::Created(e)) => {
            d.mirror.touch();
            resp(201, &[("etag", &e), ("content-length", "0")], Body::empty())
        }
        Ok(PutOutcome::Updated(e)) => {
            d.mirror.touch();
            resp(204, &[("etag", &e), ("content-length", "0")], Body::empty())
        }
        Ok(PutOutcome::PreconditionFailed) => resp(412, &[("content-length", "0")], Body::empty()),
        Ok(PutOutcome::UidConflict(other)) => dav_error(
            409,
            &format!(
                "<C:no-uid-conflict><D:href>{}</D:href></C:no-uid-conflict>",
                esc(&card_href(&b, &other))
            ),
        ),
        Err(eri_pim_store::StoreError::Core(_)) => dav_error(403, "<C:valid-address-data/>"),
        Err(_) => db_error(),
    }
}

async fn delete_card(d: &Dav, who: &Who, h: &HeaderMap, o: &str, s: &str, href: &str) -> Response {
    let b = match open_book(d, who, o, s, true).await {
        Ok(b) => b,
        Err(r) => return r,
    };
    match d
        .store
        .delete_card_dav(b.id, href, hv(h, "if-match"), &who.origin())
        .await
    {
        Ok(DeleteOutcome::Deleted) => {
            d.mirror.touch();
            resp(204, &[("content-length", "0")], Body::empty())
        }
        Ok(DeleteOutcome::NotFound) => not_found(),
        Ok(DeleteOutcome::PreconditionFailed) => {
            resp(412, &[("content-length", "0")], Body::empty())
        }
        Err(_) => db_error(),
    }
}

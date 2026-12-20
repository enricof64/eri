// SPDX-License-Identifier: MPL-2.0
//! The narrow API of the helper (spec 992.7). Every handler runs the same four steps: network gate, owner token and
//! session, the operation (on a blocking thread, from an approved root descriptor), and the audit line, which is
//! written BEFORE the answer is sent. There is no route for anything else.

use crate::audit::{Audit, Rec};
use crate::authn::{self, Deny, Gate};
use crate::fsx::{self, Entry, FsErr, Kind, RootFd};
use crate::policy::{Mode, Policy};
use crate::sizes::{Jobs, Start};
use crate::unraid;
use axum::extract::{ConnectInfo, Path, Query, State};
use axum::http::{HeaderMap, HeaderValue, StatusCode, header};
use axum::response::{IntoResponse, Response};
use axum::routing::{delete, get, post};
use serde_json::{Value, json};
use std::collections::{BTreeMap, HashMap};
use std::io::Read;
use std::net::SocketAddr;
use std::path::PathBuf;
use std::sync::Arc;

pub struct Hostro {
    pub policy: Arc<Policy>,
    pub roots: Vec<RootFd>,
    pub gate: Gate,
    pub audit: Audit,
    pub audit_path: PathBuf,
    pub jobs: Jobs,
    pub inflight: tokio::sync::Semaphore,
}

impl Hostro {
    /// Open every approved root and check what must hold before the first request (spec 992.5).
    pub fn new(policy: Policy, gate: Gate, audit_path: PathBuf) -> Result<Hostro, String> {
        let mut roots = Vec::new();
        for r in &policy.roots {
            let fd = RootFd::open(&r.path)
                .map_err(|e| format!("root `{}` ({}): {e}", r.name, r.path.display()))?;
            fd.probe_openat2()?;
            if policy.require_readonly && !fd.readonly {
                return Err(format!(
                    "root `{}` is not mounted read-only (mount it `ro`, or set require_readonly false for a test)",
                    r.name
                ));
            }
            roots.push(fd);
        }
        let audit =
            Audit::open(&audit_path, &policy.hash).map_err(|e| format!("audit log: {e}"))?;
        Ok(Hostro {
            policy: Arc::new(policy),
            roots,
            gate,
            audit,
            audit_path,
            jobs: Jobs::default(),
            inflight: tokio::sync::Semaphore::new(16),
        })
    }

    fn root(&self, name: &str) -> Result<(&crate::policy::RootDef, &RootFd), ApiErr> {
        self.policy
            .roots
            .iter()
            .zip(&self.roots)
            .find(|(d, _)| d.name == name)
            .ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such root"))
    }
}

pub struct ApiErr(pub StatusCode, pub &'static str, pub String);

fn err(s: StatusCode, code: &'static str, msg: &str) -> ApiErr {
    ApiErr(s, code, msg.to_owned())
}

impl From<FsErr> for ApiErr {
    fn from(e: FsErr) -> ApiErr {
        match e {
            FsErr::BadPath => err(
                StatusCode::BAD_REQUEST,
                "bad_path",
                "that path is not acceptable",
            ),
            FsErr::NotFound => err(StatusCode::NOT_FOUND, "not_found", "not found"),
            FsErr::Denied => err(
                StatusCode::FORBIDDEN,
                "denied",
                "the helper may not read this (permissions)",
            ),
            // a symlink is something this view never follows: report it as absent, not as a different answer
            FsErr::Symlink => err(
                StatusCode::NOT_FOUND,
                "not_found",
                "not found (symbolic links are not followed)",
            ),
            FsErr::Mount => err(
                StatusCode::NOT_FOUND,
                "not_found",
                "not found (another filesystem: not entered)",
            ),
            FsErr::NotDir => err(StatusCode::BAD_REQUEST, "not_dir", "not a directory"),
            FsErr::NotRegular => err(
                StatusCode::UNSUPPORTED_MEDIA_TYPE,
                "not_regular",
                "not a regular file",
            ),
            FsErr::TooManyOpen => err(
                StatusCode::SERVICE_UNAVAILABLE,
                "busy",
                "too many open files",
            ),
            FsErr::Other(n) => ApiErr(
                StatusCode::INTERNAL_SERVER_ERROR,
                "io",
                format!("filesystem error {n}"),
            ),
        }
    }
}

fn plain(s: StatusCode, v: Value) -> Response {
    let mut r = (s, axum::Json(v)).into_response();
    harden(r.headers_mut());
    r
}

fn harden(h: &mut HeaderMap) {
    h.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    h.insert(
        header::X_CONTENT_TYPE_OPTIONS,
        HeaderValue::from_static("nosniff"),
    );
    h.insert(
        header::CONTENT_SECURITY_POLICY,
        HeaderValue::from_static("default-src 'none'; sandbox"),
    );
    h.insert(
        header::REFERRER_POLICY,
        HeaderValue::from_static("no-referrer"),
    );
}

fn err_response(e: &ApiErr) -> Response {
    plain(e.0, json!({"error": {"code": e.1, "message": e.2}}))
}

type A = State<Arc<Hostro>>;
type Q = Query<HashMap<String, String>>;
type Peer = ConnectInfo<SocketAddr>;

pub fn router(app: Arc<Hostro>) -> axum::Router {
    axum::Router::new()
        .route("/health", get(|| async { "ok" }))
        .route("/v1/ro/session", post(session_open).delete(session_close))
        .route("/v1/ro/roots", get(roots))
        .route("/v1/ro/shares", get(shares))
        .route("/v1/ro/list", get(list))
        .route("/v1/ro/share/list", get(share_list))
        .route("/v1/ro/stat", get(stat))
        .route("/v1/ro/read", get(read))
        .route("/v1/ro/size", post(size_start))
        .route("/v1/ro/size/{id}", get(size_get))
        .route("/v1/ro/size/{id}", delete(size_cancel))
        .route("/v1/ro/audit", get(audit_tail))
        .with_state(app)
}

// ---- the gates ------------------------------------------------------------------------------------

struct Ctx {
    client: String,
    sid: String,
}

fn bearer(h: &HeaderMap) -> Option<&str> {
    h.get(header::AUTHORIZATION)?
        .to_str()
        .ok()?
        .strip_prefix("Bearer ")
        .map(str::trim)
}

fn note(app: &Hostro, client: &str, sid: &str, action: &str, path: &str, result: &str) {
    // a refusal is audited best-effort: the answer is a refusal either way
    let _ = app.audit.log(&Rec {
        peer: client,
        sid,
        action,
        root: "",
        path,
        result,
        bytes: 0,
    });
}

fn gate(
    app: &Hostro,
    peer: SocketAddr,
    h: &HeaderMap,
    action: &str,
    need_session: bool,
) -> Result<Ctx, Response> {
    let client = match authn::check_network(peer.ip(), h) {
        Ok(c) => c,
        Err(why) => {
            note(app, &peer.ip().to_string(), "-", action, why, "forbidden");
            return Err(err_response(&err(
                StatusCode::FORBIDDEN,
                "forbidden",
                "this service answers on the private network only",
            )));
        }
    };
    let unauthorized = |app: &Hostro, why: &str| {
        note(app, &client, "-", action, why, "unauthorized");
        err_response(&err(
            StatusCode::UNAUTHORIZED,
            "unauthorized",
            "owner token and session required",
        ))
    };
    let Some(tok) = bearer(h) else {
        return Err(unauthorized(app, "no bearer"));
    };
    if !need_session {
        return if app.gate.owner_ok(tok) {
            Ok(Ctx {
                client,
                sid: "-".into(),
            })
        } else {
            Err(unauthorized(app, "bad owner token"))
        };
    }
    let sess = h
        .get("x-ro-session")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("");
    match app.gate.check(tok, sess, &client) {
        Ok(()) => Ok(Ctx {
            client,
            sid: sess.chars().take(8).collect(),
        }),
        Err(Deny::Locked | Deny::Unauthorized) => Err(unauthorized(app, "bad session")),
    }
}

enum Out {
    Json(Value),
    Bytes {
        ctype: &'static str,
        body: Vec<u8>,
        total: u64,
        inline: bool,
    },
}

impl Out {
    fn bytes_len(&self) -> u64 {
        match self {
            Out::Json(_) => 0,
            Out::Bytes { body, .. } => body.len() as u64,
        }
    }
}

/// Run `f` on a blocking thread, audit it (before answering), answer.
async fn run<F>(
    app: &Arc<Hostro>,
    ctx: &Ctx,
    action: &'static str,
    root: &str,
    path: &str,
    f: F,
) -> Response
where
    F: FnOnce(&Hostro) -> Result<Out, ApiErr> + Send + 'static,
{
    let Ok(_permit) = app.inflight.try_acquire() else {
        return err_response(&err(
            StatusCode::TOO_MANY_REQUESTS,
            "busy",
            "too many requests at once",
        ));
    };
    let a = app.clone();
    let res = tokio::task::spawn_blocking(move || f(&a))
        .await
        .unwrap_or_else(|_| {
            Err(err(
                StatusCode::INTERNAL_SERVER_ERROR,
                "internal",
                "internal error",
            ))
        });
    let (result, bytes) = match &res {
        Ok(o) => ("ok", o.bytes_len()),
        Err(e) => (e.1, 0),
    };
    if app
        .audit
        .log(&Rec {
            peer: &ctx.client,
            sid: &ctx.sid,
            action,
            root,
            path,
            result,
            bytes,
        })
        .is_err()
    {
        return err_response(&err(
            StatusCode::SERVICE_UNAVAILABLE,
            "audit_failed",
            "the audit log cannot be written: nothing is served",
        ));
    }
    match res {
        Err(e) => err_response(&e),
        Ok(Out::Json(v)) => plain(StatusCode::OK, v),
        Ok(Out::Bytes {
            ctype,
            body,
            total,
            inline,
        }) => {
            let mut r = (StatusCode::OK, body.clone()).into_response();
            harden(r.headers_mut());
            let h = r.headers_mut();
            h.insert(header::CONTENT_TYPE, HeaderValue::from_static(ctype));
            h.insert(
                header::CONTENT_DISPOSITION,
                HeaderValue::from_static(if inline { "inline" } else { "attachment" }),
            );
            if let Ok(v) = HeaderValue::from_str(&total.to_string()) {
                h.insert("x-ro-size", v);
            }
            if (body.len() as u64) < total {
                h.insert("x-ro-truncated", HeaderValue::from_static("1"));
            }
            r
        }
    }
}

fn q<'a>(m: &'a HashMap<String, String>, k: &str) -> &'a str {
    m.get(k).map_or("", String::as_str)
}

fn flag(m: &HashMap<String, String>, k: &str) -> bool {
    matches!(q(m, k), "1" | "true" | "yes")
}

// ---- session --------------------------------------------------------------------------------------

async fn session_open(
    State(app): A,
    ConnectInfo(peer): Peer,
    h: HeaderMap,
    body: axum::body::Bytes,
) -> Response {
    let ctx = match gate(&app, peer, &h, "session-open", false) {
        Ok(c) => c,
        Err(r) => return r,
    };
    let code = serde_json::from_slice::<Value>(&body)
        .ok()
        .and_then(|v| v.get("code").and_then(Value::as_str).map(str::to_owned))
        .unwrap_or_default();
    let tok = bearer(&h).unwrap_or("").to_owned();
    let a = app.clone();
    let client = ctx.client.clone();
    let res = tokio::task::spawn_blocking(move || a.gate.open_session(&tok, &code, &client))
        .await
        .unwrap_or(Err(Deny::Unauthorized));
    match res {
        Ok(id) => {
            let sid: String = id.chars().take(8).collect();
            if app
                .audit
                .log(&Rec {
                    peer: &ctx.client,
                    sid: &sid,
                    action: "session-open",
                    root: "",
                    path: "",
                    result: "ok",
                    bytes: 0,
                })
                .is_err()
            {
                app.gate.close_session(&id);
                return err_response(&err(
                    StatusCode::SERVICE_UNAVAILABLE,
                    "audit_failed",
                    "the audit log cannot be written",
                ));
            }
            plain(
                StatusCode::OK,
                json!({"session": id, "expires_in": app.policy.limits.session_ttl_seconds}),
            )
        }
        Err(Deny::Locked) => {
            note(&app, &ctx.client, "-", "session-open", "", "locked");
            let mut r = err_response(&err(
                StatusCode::TOO_MANY_REQUESTS,
                "locked",
                "too many wrong codes: wait a few minutes",
            ));
            r.headers_mut()
                .insert(header::RETRY_AFTER, HeaderValue::from_static("300"));
            r
        }
        Err(Deny::Unauthorized) => {
            note(&app, &ctx.client, "-", "session-open", "", "unauthorized");
            err_response(&err(StatusCode::UNAUTHORIZED, "unauthorized", "wrong code"))
        }
    }
}

async fn session_close(State(app): A, ConnectInfo(peer): Peer, h: HeaderMap) -> Response {
    let ctx = match gate(&app, peer, &h, "session-close", true) {
        Ok(c) => c,
        Err(r) => return r,
    };
    let sess = h
        .get("x-ro-session")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("")
        .to_owned();
    app.gate.close_session(&sess);
    note(&app, &ctx.client, &ctx.sid, "session-close", "", "ok");
    plain(StatusCode::OK, json!({"ok": true}))
}

// ---- entries ----------------------------------------------------------------------------------------

fn entry_json(h: &Hostro, root: &str, dir: &[&str], e: &Entry) -> Value {
    let mut comps: Vec<&str> = dir.to_vec();
    comps.push(&e.name);
    let mode = if e.unaddressable {
        Mode::Metadata
    } else {
        h.policy.effective(root, &comps)
    };
    let mut v = json!({"name": e.name, "policy": mode.as_str(), "unaddressable": e.unaddressable});
    match (&e.meta, &e.error) {
        (Some(m), _) => {
            v["type"] = json!(m.kind.as_str());
            if m.kind == Kind::File {
                v["size"] = json!(m.size);
                v["allocated"] = json!(m.allocated);
            }
            v["mtime"] = json!(m.mtime);
            v["perm"] = json!(format!("{:o}", m.mode));
            v["uid"] = json!(m.uid);
            v["gid"] = json!(m.gid);
            v["readable"] =
                json!(m.kind == Kind::File && mode == Mode::Content && !e.unaddressable);
        }
        (None, Some(er)) => {
            v["type"] = json!("unknown");
            v["error"] = json!(if *er == FsErr::Denied {
                "denied"
            } else {
                "error"
            });
        }
        _ => {}
    }
    v
}

fn visible(h: &Hostro, rootname: &str, comps: &[&str]) -> Result<Mode, ApiErr> {
    match h.policy.effective(rootname, comps) {
        // no oracle: a denied path answers exactly like one that does not exist
        Mode::Deny => Err(err(StatusCode::NOT_FOUND, "not_found", "not found")),
        m => Ok(m),
    }
}

/// A disk that is asleep, or whose state we cannot read, is not touched unless the owner says `wake` (spec 992.8). A cache
/// pool is flash: no spin state. An array root with no `disks.ini` entry is "unknown", and unknown counts as asleep:
/// failing open here would wake every disk on the first look at the Shares view.
fn spin_gate(h: &Hostro, def: &crate::policy::RootDef, wake: bool) -> Result<(), ApiErr> {
    if wake || def.kind != "array" {
        return Ok(());
    }
    let st = unraid::load(h.policy.unraid_state_dir.as_deref());
    let state = def
        .disk
        .as_deref()
        .and_then(|n| st.disks.get(n))
        .and_then(|d| d.spundown);
    if state == Some(false) {
        return Ok(());
    }
    Err(err(
        StatusCode::CONFLICT,
        "spun_down",
        if state.is_none() {
            "the spin state of that disk is unknown, so it is treated as asleep; asking again with wake=1 will read it"
        } else {
            "that disk is asleep; asking again with wake=1 will spin it up"
        },
    ))
}

// ---- roots, shares ------------------------------------------------------------------------------------

async fn roots(State(app): A, ConnectInfo(peer): Peer, h: HeaderMap) -> Response {
    let ctx = match gate(&app, peer, &h, "roots", true) {
        Ok(c) => c,
        Err(r) => return r,
    };
    run(&app, &ctx, "roots", "", "", |h| {
        let st = unraid::load(h.policy.unraid_state_dir.as_deref());
        let out: Vec<Value> = h
            .policy
            .roots
            .iter()
            .zip(&h.roots)
            .map(|(d, fd)| {
                let disk = d.disk.as_deref().and_then(|n| st.disks.get(n));
                json!({"name": d.name, "kind": d.kind, "label": d.label, "disk": d.disk,
                    "spundown": disk.and_then(|x| x.spundown), "state_known": d.kind != "array" || disk.and_then(|x| x.spundown).is_some(), "device": disk.map(|x| x.device.clone()),
                    "readonly": fd.readonly, "default_policy": h.policy.mode_of(&d.name, &[]).as_str()})
            })
            .collect();
        Ok(Out::Json(json!({"roots": out})))
    })
    .await
}

async fn shares(State(app): A, ConnectInfo(peer): Peer, h: HeaderMap, Query(qs): Q) -> Response {
    let ctx = match gate(&app, peer, &h, "shares", true) {
        Ok(c) => c,
        Err(r) => return r,
    };
    let wake = flag(&qs, "wake");
    run(&app, &ctx, "shares", "*", "", move |h| {
        let st = unraid::load(h.policy.unraid_state_dir.as_deref());
        let mut by_name: BTreeMap<String, Vec<Value>> = BTreeMap::new();
        let mut unknown = Vec::new();
        for (d, fd) in h.policy.roots.iter().zip(&h.roots) {
            if spin_gate(h, d, wake).is_err() {
                unknown.push(d.name.clone());
                continue;
            }
            let keep = |n: &str| h.policy.effective(&d.name, &[n]) != Mode::Deny;
            match fsx::list_dir(fd, &[], None, usize::MAX, h.policy.limits.dir_max_entries, &keep) {
                Ok(p) => {
                    for e in p.entries {
                        if e.meta.as_ref().is_some_and(|m| m.kind == Kind::Dir) && !e.unaddressable {
                            by_name.entry(e.name.clone()).or_default().push(json!({"root": d.name, "kind": d.kind}));
                        }
                    }
                }
                Err(FsErr::Denied) => unknown.push(d.name.clone()),
                Err(e) => return Err(e.into()),
            }
        }
        for n in st.shares.keys() {
            by_name.entry(n.clone()).or_default();
        }
        let list: Vec<Value> = by_name
            .into_iter()
            .map(|(name, locs)| {
                let cfg = st.shares.get(&name);
                json!({"name": name, "locations": locs,
                    "config": cfg.map(|c| json!({"use_cache": c.use_cache, "cache_pool": c.cache_pool,
                        "include": c.include, "exclude": c.exclude, "allocator": c.allocator}))})
            })
            .collect();
        Ok(Out::Json(json!({"shares": list, "unknown_roots": unknown})))
    })
    .await
}

// ---- list, stat, read -----------------------------------------------------------------------------------

async fn list(State(app): A, ConnectInfo(peer): Peer, h: HeaderMap, Query(qs): Q) -> Response {
    let ctx = match gate(&app, peer, &h, "list", true) {
        Ok(c) => c,
        Err(r) => return r,
    };
    let (rootname, path) = (q(&qs, "root").to_owned(), q(&qs, "path").to_owned());
    let (after, wake) = (qs.get("after").cloned(), flag(&qs, "wake"));
    let limit_q = q(&qs, "limit").parse::<usize>().ok();
    let (r2, p2) = (rootname.clone(), path.clone());
    run(&app, &ctx, "list", &rootname, &path, move |h| {
        let (def, fd) = h.root(&r2)?;
        let comps = fsx::parse_rel(&p2)?;
        visible(h, &r2, &comps)?;
        spin_gate(h, def, wake)?;
        let limit = limit_q.unwrap_or(200).clamp(1, h.policy.limits.list_page_max);
        let keep = |n: &str| {
            let mut c = comps.clone();
            c.push(n);
            h.policy.effective(&r2, &c) != Mode::Deny
        };
        let page = fsx::list_dir(fd, &comps, after.as_deref(), limit, h.policy.limits.dir_max_entries, &keep)?;
        let entries: Vec<Value> = page.entries.iter().map(|e| entry_json(h, &r2, &comps, e)).collect();
        Ok(Out::Json(json!({"root": r2, "path": comps.join("/"), "policy": h.policy.effective(&r2, &comps).as_str(),
            "entries": entries, "next": page.next, "truncated": page.scan_truncated, "scanned": page.total_seen})))
    })
    .await
}

async fn stat(State(app): A, ConnectInfo(peer): Peer, h: HeaderMap, Query(qs): Q) -> Response {
    let ctx = match gate(&app, peer, &h, "stat", true) {
        Ok(c) => c,
        Err(r) => return r,
    };
    let (rootname, path) = (q(&qs, "root").to_owned(), q(&qs, "path").to_owned());
    let wake = flag(&qs, "wake");
    let (r2, p2) = (rootname.clone(), path.clone());
    run(&app, &ctx, "stat", &rootname, &path, move |h| {
        let (def, fd) = h.root(&r2)?;
        let comps = fsx::parse_rel(&p2)?;
        visible(h, &r2, &comps)?;
        spin_gate(h, def, wake)?;
        let m = fsx::stat_path(fd, &comps)?;
        let (name, parent) = comps.split_last().map_or(("", &comps[..]), |(n, p)| (n, p));
        let e = Entry {
            name: name.to_owned(),
            unaddressable: false,
            meta: Some(m),
            error: None,
        };
        Ok(Out::Json(entry_json(h, &r2, parent, &e)))
    })
    .await
}

fn sniff(head: &[u8]) -> (&'static str, bool) {
    if head.starts_with(b"\x89PNG\r\n\x1a\n") {
        ("image/png", true)
    } else if head.starts_with(&[0xff, 0xd8, 0xff]) {
        ("image/jpeg", true)
    } else if head.starts_with(b"GIF87a") || head.starts_with(b"GIF89a") {
        ("image/gif", true)
    } else if head.len() >= 12 && &head[0..4] == b"RIFF" && &head[8..12] == b"WEBP" {
        ("image/webp", true)
    } else if !head.contains(&0) && std::str::from_utf8(head).is_ok() || is_cut_utf8(head) {
        ("text/plain; charset=utf-8", true)
    } else {
        ("application/octet-stream", false)
    }
}

/// A text that was cut in the middle of a multi-byte character is still text.
fn is_cut_utf8(b: &[u8]) -> bool {
    !b.contains(&0) && std::str::from_utf8(b).is_err_and(|e| e.error_len().is_none())
}

async fn read(State(app): A, ConnectInfo(peer): Peer, h: HeaderMap, Query(qs): Q) -> Response {
    let ctx = match gate(&app, peer, &h, "read", true) {
        Ok(c) => c,
        Err(r) => return r,
    };
    let (rootname, path) = (q(&qs, "root").to_owned(), q(&qs, "path").to_owned());
    let (wake, max_q) = (flag(&qs, "wake"), q(&qs, "max").parse::<u64>().ok());
    let (r2, p2) = (rootname.clone(), path.clone());
    run(&app, &ctx, "read", &rootname, &path, move |h| {
        let (def, fd) = h.root(&r2)?;
        let comps = fsx::parse_rel(&p2)?;
        match visible(h, &r2, &comps)? {
            Mode::Content => {}
            _ => {
                return Err(err(
                    StatusCode::FORBIDDEN,
                    "not_content",
                    "the policy of this directory shows names and sizes only",
                ));
            }
        }
        spin_gate(h, def, wake)?;
        let mut f = fsx::open_file(fd, &comps)?;
        let total = f.metadata().map_or(0, |m| m.len());
        let max = max_q
            .unwrap_or(1024 * 1024)
            .clamp(1, h.policy.limits.read_max_bytes);
        let mut body = Vec::new();
        f.by_ref().take(max).read_to_end(&mut body).map_err(|e| {
            if e.kind() == std::io::ErrorKind::PermissionDenied {
                ApiErr::from(FsErr::Denied)
            } else {
                ApiErr::from(FsErr::Other(e.raw_os_error().unwrap_or(0)))
            }
        })?;
        let (ctype, inline) = sniff(&body);
        Ok(Out::Bytes {
            ctype,
            body,
            total,
            inline,
        })
    })
    .await
}

// ---- the merged view of a logical share ----------------------------------------------------------------

async fn share_list(
    State(app): A,
    ConnectInfo(peer): Peer,
    h: HeaderMap,
    Query(qs): Q,
) -> Response {
    let ctx = match gate(&app, peer, &h, "share-list", true) {
        Ok(c) => c,
        Err(r) => return r,
    };
    let (share, path) = (q(&qs, "share").to_owned(), q(&qs, "path").to_owned());
    let (after, wake) = (qs.get("after").cloned(), flag(&qs, "wake"));
    let want: Option<Vec<String>> = qs.get("locations").map(|l| {
        l.split(',')
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .map(str::to_owned)
            .collect()
    });
    let limit_q = q(&qs, "limit").parse::<usize>().ok();
    let (s2, p2) = (share.clone(), path.clone());
    run(&app, &ctx, "share-list", "*", &format!("{share}/{path}"), move |h| {
        let mut comps = vec![s2.as_str()];
        let rest = fsx::parse_rel(&p2)?;
        comps.extend(rest.iter().copied());
        if s2.contains('/') || fsx::parse_rel(&s2)?.len() != 1 {
            return Err(FsErr::BadPath.into());
        }
        let limit = limit_q.unwrap_or(200).clamp(1, h.policy.limits.list_page_max);
        let mut merged: BTreeMap<String, Vec<Value>> = BTreeMap::new();
        let mut kinds: BTreeMap<String, Vec<&'static str>> = BTreeMap::new();
        let (mut more, mut skipped, mut used) = (false, Vec::new(), Vec::new());
        for (d, fd) in h.policy.roots.iter().zip(&h.roots) {
            if want.as_ref().is_some_and(|w| !w.contains(&d.name)) {
                continue;
            }
            // visibility is decided per root (a rule may deny the share on one disk only)
            if h.policy.effective(&d.name, &comps) == Mode::Deny {
                continue;
            }
            if spin_gate(h, d, wake).is_err() {
                skipped.push(d.name.clone());
                continue;
            }
            let keep = |n: &str| {
                let mut c = comps.clone();
                c.push(n);
                h.policy.effective(&d.name, &c) != Mode::Deny
            };
            let page = match fsx::list_dir(fd, &comps, after.as_deref(), limit, h.policy.limits.dir_max_entries, &keep) {
                Ok(p) => p,
                Err(FsErr::NotFound | FsErr::NotDir) => continue,
                Err(FsErr::Denied) => {
                    skipped.push(d.name.clone());
                    continue;
                }
                Err(e) => return Err(e.into()),
            };
            used.push(d.name.clone());
            more |= page.next.is_some();
            for e in &page.entries {
                let Some(m) = &e.meta else { continue };
                merged.entry(e.name.clone()).or_default().push(json!({"root": d.name, "type": m.kind.as_str(),
                    "size": if m.kind == Kind::File { json!(m.size) } else { Value::Null }, "mtime": m.mtime,
                    "policy": h.policy.effective(&d.name, &[comps.as_slice(), &[e.name.as_str()]].concat()).as_str()}));
                kinds.entry(e.name.clone()).or_default().push(m.kind.as_str());
            }
        }
        let total = merged.len();
        let mut out = Vec::new();
        let mut last = None;
        for (name, locs) in merged.into_iter().take(limit) {
            let k = &kinds[&name];
            let files = k.iter().filter(|x| **x == "file").count();
            out.push(json!({"name": name, "type": k[0], "locations": locs,
                // the same FILE on two physical places: the stale copy a mover or a restore left behind
                "duplicate": files > 1, "conflict_types": k.iter().any(|x| *x != k[0])}));
            last = Some(name);
        }
        let next = if more || total > limit { last } else { None };
        Ok(Out::Json(json!({"share": s2, "path": rest.join("/"), "entries": out, "next": next,
            "locations_read": used, "locations_skipped": skipped})))
    })
    .await
}

// ---- sizes ------------------------------------------------------------------------------------------------

async fn size_start(
    State(app): A,
    ConnectInfo(peer): Peer,
    h: HeaderMap,
    Query(qs): Q,
) -> Response {
    let ctx = match gate(&app, peer, &h, "size-start", true) {
        Ok(c) => c,
        Err(r) => return r,
    };
    let (rootname, path) = (q(&qs, "root").to_owned(), q(&qs, "path").to_owned());
    let wake = flag(&qs, "wake");
    let (r2, p2) = (rootname.clone(), path.clone());
    let mut resp = run(&app, &ctx, "size-start", &rootname, &path, move |h| {
        let (def, fd) = h.root(&r2)?;
        let comps = fsx::parse_rel(&p2)?;
        visible(h, &r2, &comps)?;
        spin_gate(h, def, wake)?;
        // the target must be a directory below the root, resolved now
        let m = fsx::stat_path(fd, &comps)?;
        if m.kind != Kind::Dir {
            return Err(err(
                StatusCode::BAD_REQUEST,
                "not_dir",
                "sizes are computed for directories",
            ));
        }
        let own = fd.try_clone().map_err(|_| {
            err(
                StatusCode::INTERNAL_SERVER_ERROR,
                "io",
                "cannot duplicate the root",
            )
        })?;
        match h
            .jobs
            .start(
                &h.policy,
                &r2,
                own,
                comps.iter().map(|c| (*c).to_owned()).collect(),
            )
            .map_err(|e| ApiErr(StatusCode::INTERNAL_SERVER_ERROR, "internal", e))?
        {
            Start::Started(id) => Ok(Out::Json(json!({"job": id, "state": "running"}))),
            Start::Busy(id) => Err(ApiErr(
                StatusCode::TOO_MANY_REQUESTS,
                "busy",
                format!("a size job is already running: {id}"),
            )),
        }
    })
    .await;
    if resp.status() == StatusCode::OK {
        *resp.status_mut() = StatusCode::ACCEPTED;
    }
    resp
}

fn job_id(id: &str) -> bool {
    id.len() == 16 && id.bytes().all(|b| b.is_ascii_hexdigit())
}

async fn size_get(
    State(app): A,
    ConnectInfo(peer): Peer,
    h: HeaderMap,
    Path(id): Path<String>,
) -> Response {
    let ctx = match gate(&app, peer, &h, "size-get", true) {
        Ok(c) => c,
        Err(r) => return r,
    };
    let id2 = id.clone();
    run(&app, &ctx, "size-get", "", &id, move |h| {
        if !job_id(&id2) {
            return Err(err(StatusCode::NOT_FOUND, "not_found", "no such job"));
        }
        h.jobs
            .get(&id2)
            .map(Out::Json)
            .ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such job"))
    })
    .await
}

async fn size_cancel(
    State(app): A,
    ConnectInfo(peer): Peer,
    h: HeaderMap,
    Path(id): Path<String>,
) -> Response {
    let ctx = match gate(&app, peer, &h, "size-cancel", true) {
        Ok(c) => c,
        Err(r) => return r,
    };
    let id2 = id.clone();
    run(&app, &ctx, "size-cancel", "", &id, move |h| {
        if job_id(&id2) && h.jobs.cancel(&id2) {
            Ok(Out::Json(json!({"cancelling": true})))
        } else {
            Err(err(StatusCode::NOT_FOUND, "not_found", "no such job"))
        }
    })
    .await
}

async fn audit_tail(
    State(app): A,
    ConnectInfo(peer): Peer,
    h: HeaderMap,
    Query(qs): Q,
) -> Response {
    let ctx = match gate(&app, peer, &h, "audit-read", true) {
        Ok(c) => c,
        Err(r) => return r,
    };
    let n = q(&qs, "limit").parse::<usize>().unwrap_or(50).clamp(1, 500);
    run(&app, &ctx, "audit-read", "", "", move |h| {
        let lines = Audit::tail_lines(&h.audit_path, n).map_err(|_| {
            err(
                StatusCode::INTERNAL_SERVER_ERROR,
                "io",
                "cannot read the audit log",
            )
        })?;
        Ok(Out::Json(json!({"lines": lines})))
    })
    .await
}

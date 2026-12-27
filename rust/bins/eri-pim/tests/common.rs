// SPDX-License-Identifier: MPL-2.0
//! Test harness: a throwaway database with migration 0033 applied (the test setup is the only place that executes DDL),
//! the invented golden dataset loaded, the service on a loopback port, and a tiny HTTP client.
//!
//! Needs a Postgres server: `ERI_PIM_TEST_DSN=postgres://user:pass@127.0.0.1:55432/postgres` (a superuser: the harness creates
//! and drops its own databases). Without it every test here is skipped, so the Rust CI job (no database) stays green;
//! docs/dev/eri-pim.md says how to run them with Docker.
#![allow(dead_code)]

use chrono::NaiveDate;
use eri_pim_core::content::Line;
use eri_pim_core::facts;
use eri_pim_core::mirror::{CollKind, Collection, Item, Tree};
use eri_pim_core::model::{
    BrainData, Frequency, Interaction, Person, PersonKind, PersonNote, PersonTag, Relationship,
    Reminder, Sensitivity, Source,
};
use eri_pim_core::vcard::{VCard, Version};
use eri_pim_server::actorauth::{ActorAuth, system_now};
use eri_pim_server::{App, MirrorShared, admin, router};
use eri_pim_store::Store;
use serde_json::Value;
use serde_json::json;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio_postgres::NoTls;

pub fn base_dsn() -> Option<String> {
    std::env::var("ERI_PIM_TEST_DSN")
        .ok()
        .filter(|s| !s.is_empty())
}

pub fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..")
}

pub struct Db {
    pub dsn: String,
    pub name: String,
    pub admin: tokio_postgres::Client,
    base: String,
}

impl Db {
    pub async fn new(with_schema: bool) -> Db {
        let base = base_dsn().expect("ERI_PIM_TEST_DSN");
        let (c, conn) = tokio_postgres::connect(&base, NoTls).await.unwrap();
        tokio::spawn(async move {
            let _ = conn.await;
        });
        // a counter too: two tests of one process can read the same clock tick (it failed once in CI: duplicate database name)
        static N: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
        let name = format!(
            "pim_t_{}_{}_{}",
            std::process::id(),
            N.fetch_add(1, std::sync::atomic::Ordering::SeqCst),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .subsec_nanos()
        );
        c.batch_execute(&format!("CREATE DATABASE {name}"))
            .await
            .unwrap();
        let dsn = format!("{}/{name}", base.rsplit_once('/').unwrap().0);
        let (a, conn) = tokio_postgres::connect(&dsn, NoTls).await.unwrap();
        tokio::spawn(async move {
            let _ = conn.await;
        });
        if with_schema {
            let sql = std::fs::read_to_string(
                repo_root().join("packages/brain_core/db/migrations/0033_pim_schema.sql"),
            )
            .unwrap();
            a.batch_execute("CREATE TABLE brain_settings (key text PRIMARY KEY, value jsonb NOT NULL);
                             CREATE TABLE schema_migrations (version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now(), checksum text NOT NULL DEFAULT '')").await.unwrap();
            a.batch_execute(&sql).await.unwrap();
            let sched = std::fs::read_to_string(
                repo_root().join("packages/brain_core/db/migrations/0035_pim_scheduling.sql"),
            )
            .unwrap();
            a.batch_execute(&sched).await.unwrap();
            let rel = std::fs::read_to_string(
                repo_root().join("packages/brain_core/db/migrations/0036_pim_relations.sql"),
            )
            .unwrap();
            a.batch_execute(&rel).await.unwrap();
            let sync = std::fs::read_to_string(
                repo_root().join("packages/brain_core/db/migrations/0038_pim_sync.sql"),
            )
            .unwrap();
            a.batch_execute(&sync).await.unwrap();
            let audit = std::fs::read_to_string(
                repo_root().join("packages/brain_core/db/migrations/0046_pim_review_audit.sql"),
            )
            .unwrap();
            a.batch_execute(&audit).await.unwrap();
            a.batch_execute("INSERT INTO schema_migrations (version) VALUES ('0033_pim_schema')")
                .await
                .unwrap();
        }
        Db {
            dsn,
            name,
            admin: a,
            base,
        }
    }

    pub fn store(&self) -> Store {
        Store::new(admin::pool(&self.dsn, 4).unwrap(), "39")
    }

    pub async fn drop(self) {
        drop(self.admin);
        let (c, conn) = tokio_postgres::connect(&self.base, NoTls).await.unwrap();
        tokio::spawn(async move {
            let _ = conn.await;
        });
        let _ = c
            .batch_execute(&format!(
                "DROP DATABASE IF EXISTS {} WITH (FORCE)",
                self.name
            ))
            .await;
    }
}

// ── the golden dataset as a tree ─────────────────────────────────────────────────

pub fn golden_dir() -> PathBuf {
    repo_root().join("shared/pim-golden")
}

pub fn dataset() -> Value {
    serde_json::from_str(&std::fs::read_to_string(golden_dir().join("dataset.json")).unwrap())
        .unwrap()
}

fn card_of(c: &Value) -> (String, Vec<u8>) {
    let s = |k: &str| c[k].as_str().unwrap_or("").to_string();
    let id = c["id"].as_i64().unwrap();
    let uid = format!("urn:uuid:00000000-0000-4000-8000-{id:012}");
    let mut lines = vec![Line::new("UID", &uid)];
    lines.push(Line::new(
        "N",
        &format!("{};{};;;", s("last_name"), s("first_name")),
    ));
    lines.push(Line::new(
        "FN",
        format!("{} {}", s("first_name"), s("last_name")).trim(),
    ));
    if !s("nickname").is_empty() {
        lines.push(Line::new("NICKNAME", &s("nickname")));
    }
    if !s("company").is_empty() {
        lines.push(Line::new("ORG", &s("company")));
    }
    if !s("job").is_empty() {
        lines.push(Line::new("TITLE", &s("job")));
    }
    if let Some(b) = c["birthdate"].as_str() {
        lines.push(Line::new("BDAY", b));
    }
    for p in c["phones"].as_array().unwrap() {
        lines.push(Line::new("TEL", p.as_str().unwrap()));
    }
    for e in c["emails"].as_array().unwrap() {
        lines.push(Line::new("EMAIL", e.as_str().unwrap()));
    }
    for a in c["addresses"].as_array().unwrap() {
        let g = |k: &str| a[k].as_str().unwrap_or("");
        lines.push(Line::new(
            "ADR",
            &format!(
                ";;{};{};;{};{}",
                g("street"),
                g("city"),
                g("postal_code"),
                g("country")
            ),
        ));
    }
    (
        uid.clone(),
        VCard {
            version: Version::V4,
            lines,
        }
        .to_string_canonical()
        .into_bytes(),
    )
}

/// The golden dataset as a mirror tree: scope `alice` with six people, scope `bob` with an empty book.
pub fn golden_tree() -> Tree {
    let ds = dataset();
    let mut items = Vec::new();
    let mut b = BrainData {
        scope: "alice".into(),
        ..BrainData::default()
    };
    let contacts = ds["contacts"].as_array().unwrap();
    for c in contacts {
        let id = c["id"].as_i64().unwrap();
        let (uid, raw) = card_of(c);
        items.push(Item {
            href: format!("{uid}.vcf"),
            uid,
            person_id: Some(id),
            raw,
        });
        let name = format!(
            "{} {}",
            c["first_name"].as_str().unwrap(),
            c["last_name"].as_str().unwrap()
        )
        .to_lowercase();
        b.persons.push(Person {
            id,
            owner_scope: "alice".into(),
            kind: PersonKind::External,
            display_name_idx: name,
            description: c["description"].as_str().unwrap_or("").into(),
            brain_user_id: None,
            legacy_ref: None,
            deleted_at: None,
        });
        for t in c["tags"].as_array().unwrap() {
            b.tags.push(PersonTag {
                person_id: id,
                tag: t.as_str().unwrap().into(),
            });
        }
        for r in c["relationships"].as_array().unwrap() {
            let other = contacts
                .iter()
                .find(|o| {
                    format!(
                        "{} {}",
                        o["first_name"].as_str().unwrap(),
                        o["last_name"].as_str().unwrap()
                    ) == r["name"].as_str().unwrap()
                })
                .unwrap();
            b.relationships.push(Relationship {
                id: b.relationships.len() as i64 + 1,
                person_id: id,
                other_id: other["id"].as_i64().unwrap(),
                kind: r["kind"].as_str().unwrap().into(),
            });
        }
    }
    for (cid, notes) in ds["notes"].as_object().unwrap() {
        for n in notes.as_array().unwrap() {
            let body = n["body"].as_str().unwrap();
            b.notes.push(PersonNote {
                id: n["id"].as_i64().unwrap(),
                person_id: cid.parse().unwrap(),
                body: body.into(),
                sensitivity: if facts::is_sensitive(body) {
                    Sensitivity::Sensitive
                } else {
                    Sensitivity::Ordinary
                },
                favorited: false,
                legacy_ref: None,
                created_at: n["created_at"].as_str().unwrap().into(),
                updated_at: n["updated_at"].as_str().unwrap().into(),
            });
        }
    }
    for (cid, acts) in ds["activities"].as_object().unwrap() {
        for a in acts.as_array().unwrap() {
            b.interactions.push(Interaction {
                id: a["id"].as_i64().unwrap(),
                person_id: cid.parse().unwrap(),
                summary: a["summary"].as_str().unwrap().into(),
                description: a["description"].as_str().unwrap().into(),
                happened_at: a["happened_at"].as_str().unwrap().into(),
                kind: "other".into(),
                legacy_ref: None,
            });
        }
    }
    for r in ds["reminders"].as_array().unwrap() {
        b.reminders.push(Reminder {
            id: r["id"].as_i64().unwrap(),
            person_id: r["contact_id"].as_i64().unwrap(),
            title: r["title"].as_str().unwrap().into(),
            initial_date: r["initial_date"].as_str().unwrap().into(),
            frequency_type: match r["frequency_type"].as_str().unwrap() {
                "year" => Frequency::Year,
                "week" => Frequency::Week,
                "month" => Frequency::Month,
                _ => Frequency::OneTime,
            },
            frequency_number: 1,
            next_expected_date: Some(r["next_expected_date"].as_str().unwrap().into()),
            legacy_ref: None,
        });
    }
    let book = |owner: &str, items| Collection {
        kind: CollKind::AddressBook,
        slug: "contacts".into(),
        display_name: "Contacts".into(),
        owner_scope: owner.into(),
        color: None,
        components: vec![],
        shared: false,
        acl: vec![],
        source: Source::Native,
        sync_seq: 0,
        items,
    };
    Tree {
        generated_at: "2026-12-23T00:00:00Z".into(),
        collections: vec![book("alice", items), book("bob", vec![])],
        brain_data: vec![b],
    }
}

/// Load the golden tree through the restore path, then give the rows the timestamps and the id counters the oracle had.
pub async fn seed_golden(db: &Db, store: &Store) {
    store.restore_tree(&golden_tree()).await.unwrap();
    for c in dataset()["contacts"].as_array().unwrap() {
        db.admin
            .execute(
                "UPDATE pim.person SET updated_at = $2::text::timestamptz WHERE id = $1",
                &[
                    &c["id"].as_i64().unwrap(),
                    &c["updated_at"].as_str().unwrap(),
                ],
            )
            .await
            .unwrap();
    }
    // the oracle's next ids: contact 7, everything else 101
    for (t, v) in [
        ("person", 6i64),
        ("person_note", 100),
        ("interaction", 100),
        ("reminder", 100),
    ] {
        db.admin
            .execute(
                &format!("SELECT setval(pg_get_serial_sequence('pim.{t}', 'id'), {v})"),
                &[],
            )
            .await
            .unwrap();
    }
    db.admin.execute("UPDATE brain_settings SET value = '{\"value\": true}'::jsonb WHERE key = 'pim.enabled'", &[]).await.unwrap();
}

// ── the service on a loopback port ───────────────────────────────────────────────

pub struct Running {
    pub addr: std::net::SocketAddr,
    pub today: Arc<Mutex<NaiveDate>>,
    pub app: App,
}

pub async fn start(store: Store, enabled: bool, export_dir: Option<PathBuf>) -> Running {
    start_with_lag(store, enabled, export_dir, 300.0).await
}

pub async fn start_with_lag(
    store: Store,
    enabled: bool,
    export_dir: Option<PathBuf>,
    max_lag: f64,
) -> Running {
    let sched = Arc::new(eri_pim_server::sched::Sched::off(store.clone()));
    start_full(store, enabled, export_dir, max_lag, sched).await
}

pub async fn start_full(
    store: Store,
    enabled: bool,
    export_dir: Option<PathBuf>,
    max_lag: f64,
    sched: Arc<eri_pim_server::sched::Sched>,
) -> Running {
    let today = Arc::new(Mutex::new(NaiveDate::from_ymd_opt(2026, 12, 23).unwrap()));
    let t = today.clone();
    let app = App {
        sched,
        auth: Arc::new(ActorAuth::new(TEST_SECRET, system_now()).unwrap()),
        store,
        enabled,
        clock: Arc::new(move || *t.lock().unwrap()),
        mirror: Arc::new(MirrorShared::default()),
        export_dir,
        export_max_lag_secs: max_lag,
        local_tz: chrono_tz::Europe::Rome,
    };
    let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = l.local_addr().unwrap();
    let r = router(app.clone());
    tokio::spawn(async move {
        let _ = axum::serve(l, r).await;
    });
    Running { addr, today, app }
}

pub const TEST_SECRET: &str = "test-secret-test-secret-test-secret-0123";

/// The API accepts only a signed actor. Tests keep saying who they are with three plain words (`x-eri-person`,
/// `x-eri-actor-kind`, `x-eri-space`); this turns them into the headers the Brain's API sends, signed with the test secret:
/// a person reads and writes their own scope plus the groups named in `x-eri-scopes`; a service reads and writes anyone's.
/// The three words themselves are dropped: the server must not see them (one test sends them alone and expects 403).
pub fn sign_headers(
    method: &str,
    target: &str,
    headers: &[(String, String)],
    ts: Option<i64>,
    request_id: Option<&str>,
) -> Vec<(String, String)> {
    let get = |k: &str| {
        headers
            .iter()
            .find(|(n, _)| n.eq_ignore_ascii_case(k))
            .map(|(_, v)| v.clone())
    };
    let mut out: Vec<(String, String)> = headers
        .iter()
        .filter(|(n, _)| {
            ![
                "x-eri-person",
                "x-eri-actor-kind",
                "x-eri-space",
                "x-eri-scopes",
                "x-eri-via",
                "x-eri-write-scopes",
                "x-eri-deny",
                "x-test-unsigned",
            ]
            .contains(&n.to_ascii_lowercase().as_str())
        })
        .cloned()
        .collect();
    // `x-test-unsigned`: send exactly the headers given (a test of what the server refuses)
    let Some(person) = get("x-eri-person").filter(|_| get("x-test-unsigned").is_none()) else {
        return out;
    };
    let service = get("x-eri-actor-kind").as_deref() == Some("service");
    let mut scopes = vec![person.clone()];
    scopes.extend(
        get("x-eri-scopes")
            .unwrap_or_default()
            .split(',')
            .filter(|s| !s.is_empty())
            .map(String::from),
    );
    if service {
        scopes = vec!["all".into()];
    }
    let space = get("x-eri-space").map(|id| {
        json!({"id": id, "kind": "work", "scope_id": format!("space-{id}"), "role": "member", "bound": false,
               "project_filter": null, "project_slugs": null})
    });
    let actor = json!({
        "user_id": person, "is_admin": false, "via": get("x-eri-via").unwrap_or_else(|| "test".into()), "email": "", "scopes": scopes,
        "write_scopes": get("x-eri-write-scopes").map(|w| w.split(',').filter(|s| !s.is_empty()).map(String::from).collect::<Vec<_>>()),
        "space": space, "deny": get("x-eri-deny").unwrap_or_default().split(',').filter(|s| !s.is_empty()).map(String::from).collect::<Vec<_>>(), "bound_space": "", "bound_project": "", "capabilities": null,
        "service": service, "read_only": false, "impersonator": "", "imp_session": "",
    });
    let b64 = eri_actorsig::b64::encode(&eri_actorsig::canon::canonical_bytes(&actor).unwrap());
    let ts = ts.unwrap_or_else(|| (system_now())());
    let rid = request_id.map_or_else(
        || {
            use std::sync::atomic::{AtomicU64, Ordering};
            static N: AtomicU64 = AtomicU64::new(1);
            format!("t-{}", N.fetch_add(1, Ordering::SeqCst))
        },
        String::from,
    );
    let path = target.split('?').next().unwrap_or(target);
    let sg = eri_actorsig::sig::sign(TEST_SECRET, method, path, ts, &rid, &b64).unwrap();
    out.push((eri_actorsig::H_ACTOR.into(), b64));
    out.push((eri_actorsig::H_TS.into(), ts.to_string()));
    out.push((eri_actorsig::H_SIG.into(), sg));
    out.push((eri_actorsig::H_REQUEST_ID.into(), rid));
    out
}

/// One HTTP/1.1 request, `Connection: close`. Returns (status, body).
pub async fn http(
    addr: std::net::SocketAddr,
    method: &str,
    target: &str,
    headers: &[(&str, &str)],
    body: Option<&Value>,
) -> (u16, Vec<u8>) {
    let mut s = tokio::net::TcpStream::connect(addr).await.unwrap();
    let payload = body.map(|b| b.to_string()).unwrap_or_default();
    let mut req = format!("{method} {target} HTTP/1.1\r\nHost: pim.test\r\nConnection: close\r\n");
    let own: Vec<(String, String)> = headers
        .iter()
        .map(|(k, v)| (k.to_string(), v.to_string()))
        .collect();
    for (k, v) in &sign_headers(method, target, &own, None, None) {
        req.push_str(&format!("{k}: {v}\r\n"));
    }
    if body.is_some() {
        req.push_str(&format!(
            "Content-Type: application/json\r\nContent-Length: {}\r\n",
            payload.len()
        ));
    }
    req.push_str("\r\n");
    s.write_all(req.as_bytes()).await.unwrap();
    s.write_all(payload.as_bytes()).await.unwrap();
    let mut raw = Vec::new();
    s.read_to_end(&mut raw).await.unwrap();
    let split = raw.windows(4).position(|w| w == b"\r\n\r\n").unwrap();
    let head = String::from_utf8_lossy(&raw[..split]).to_string();
    let status: u16 = head.split_whitespace().nth(1).unwrap().parse().unwrap();
    let mut body = raw[split + 4..].to_vec();
    if head
        .to_ascii_lowercase()
        .contains("transfer-encoding: chunked")
    {
        body = dechunk(&body);
    }
    (status, body)
}

fn dechunk(b: &[u8]) -> Vec<u8> {
    let mut out = Vec::new();
    let mut i = 0;
    while let Some(p) = b[i..].windows(2).position(|w| w == b"\r\n") {
        let n =
            usize::from_str_radix(String::from_utf8_lossy(&b[i..i + p]).trim(), 16).unwrap_or(0);
        i += p + 2;
        if n == 0 {
            break;
        }
        out.extend_from_slice(&b[i..i + n]);
        i += n + 2;
    }
    out
}

pub async fn json_http(
    addr: std::net::SocketAddr,
    method: &str,
    target: &str,
    headers: &[(&str, &str)],
    body: Option<&Value>,
) -> (u16, Value) {
    let (s, b) = http(addr, method, target, headers, body).await;
    (s, serde_json::from_slice(&b).unwrap_or(Value::Null))
}

/// `want` is contained in `got`: every key of an expected object is present and contained, arrays have the same length and
/// are contained element by element, scalars are equal. The golden file holds the projection the consumers read; the
/// service may carry more.
pub fn contains(got: &Value, want: &Value, path: &str, errs: &mut Vec<String>) {
    match (got, want) {
        (Value::Object(g), Value::Object(w)) => {
            for (k, wv) in w {
                match g.get(k) {
                    Some(gv) => contains(gv, wv, &format!("{path}.{k}"), errs),
                    None => errs.push(format!("{path}.{k}: missing")),
                }
            }
        }
        (Value::Array(g), Value::Array(w)) => {
            if g.len() != w.len() {
                errs.push(format!("{path}: {} items, expected {}", g.len(), w.len()));
            }
            for (i, (gv, wv)) in g.iter().zip(w).enumerate() {
                contains(gv, wv, &format!("{path}[{i}]"), errs);
            }
        }
        _ => {
            if got != want {
                errs.push(format!("{path}: {got} != {want}"));
            }
        }
    }
}

pub fn h(person: &str) -> Vec<(&'static str, String)> {
    vec![
        ("x-eri-person", person.to_string()),
        ("x-eri-actor-kind", "person".to_string()),
    ]
}

// ── the DAV listener ─────────────────────────────────────────────────────────────

use eri_pim_server::dav::{self, Dav, DavConfig, auth};

pub struct DavRun {
    pub addr: std::net::SocketAddr,
    pub app: Dav,
}

pub async fn start_dav(store: Store, page: usize) -> DavRun {
    let sched = Arc::new(eri_pim_server::sched::Sched::off(store.clone()));
    start_dav_sched(store, page, sched).await
}

pub async fn start_dav_sched(
    store: Store,
    page: usize,
    sched: Arc<eri_pim_server::sched::Sched>,
) -> DavRun {
    let app = Dav {
        sched,
        store,
        enabled: true,
        cfg: Arc::new(DavConfig {
            page,
            local_tz: chrono_tz::Europe::Rome,
            ..DavConfig::default()
        }),
        limits: Arc::new(auth::Limits::new(10, 100_000)),
        mirror: Arc::new(MirrorShared::default()),
    };
    let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = l.local_addr().unwrap();
    let r = dav::router(app.clone());
    tokio::spawn(async move {
        let _ = axum::serve(
            l,
            r.into_make_service_with_connect_info::<std::net::SocketAddr>(),
        )
        .await;
    });
    DavRun { addr, app }
}

/// A new device token for `person`; returns the token (the database keeps only its hash).
pub async fn make_token(store: &Store, person: &str, name: &str) -> (i64, String) {
    let t = auth::new_token().unwrap();
    let id = store
        .token_create(person, name, &auth::hash_token(&t))
        .await
        .unwrap();
    (id, t)
}

pub fn basic_header(user: &str, pass: &str) -> String {
    const T: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let raw = format!("{user}:{pass}");
    let b = raw.as_bytes();
    let mut out = String::new();
    for c in b.chunks(3) {
        let n = (u32::from(c[0]) << 16)
            | (u32::from(*c.get(1).unwrap_or(&0)) << 8)
            | u32::from(*c.get(2).unwrap_or(&0));
        out.push(T[(n >> 18) as usize & 63] as char);
        out.push(T[(n >> 12) as usize & 63] as char);
        out.push(if c.len() > 1 {
            T[(n >> 6) as usize & 63] as char
        } else {
            '='
        });
        out.push(if c.len() > 2 {
            T[n as usize & 63] as char
        } else {
            '='
        });
    }
    format!("Basic {out}")
}

/// One HTTP/1.1 request with a raw body. Returns (status, lower-cased headers, body).
pub async fn raw_http(
    addr: std::net::SocketAddr,
    method: &str,
    target: &str,
    headers: &[(String, String)],
    body: &[u8],
) -> (u16, Vec<(String, String)>, Vec<u8>) {
    let mut s = tokio::net::TcpStream::connect(addr).await.unwrap();
    let mut req = format!("{method} {target} HTTP/1.1\r\nHost: dav.test\r\nConnection: close\r\n");
    for (k, v) in &sign_headers(method, target, headers, None, None) {
        req.push_str(&format!("{k}: {v}\r\n"));
    }
    req.push_str(&format!("Content-Length: {}\r\n\r\n", body.len()));
    s.write_all(req.as_bytes()).await.unwrap();
    s.write_all(body).await.unwrap();
    let mut raw = Vec::new();
    s.read_to_end(&mut raw).await.unwrap();
    let split = raw.windows(4).position(|w| w == b"\r\n\r\n").unwrap();
    let head = String::from_utf8_lossy(&raw[..split]).to_string();
    let status: u16 = head.split_whitespace().nth(1).unwrap().parse().unwrap();
    let hs: Vec<(String, String)> = head
        .lines()
        .skip(1)
        .filter_map(|l| l.split_once(':'))
        .map(|(k, v)| (k.trim().to_lowercase(), v.trim().to_string()))
        .collect();
    let mut b = raw[split + 4..].to_vec();
    if hs
        .iter()
        .any(|(k, v)| k == "transfer-encoding" && v.contains("chunked"))
    {
        b = dechunk(&b);
    }
    (status, hs, b)
}

/// The golden world of the DAV tests: alice (six people), bob (empty book), a shared household book that alice may write and
/// bob may only read, and one device token for each, plus a revoked one.
pub struct World {
    pub tokens: std::collections::BTreeMap<String, (String, String)>,
}

pub async fn dav_world(db: &Db, store: &Store) -> World {
    seed_golden(db, store).await;
    db.admin.batch_execute(
        "INSERT INTO pim.addressbook (owner_scope, slug, display_name, shared) VALUES ('family', 'household', 'Household', true);
         INSERT INTO pim.addressbook_acl (book_id, user_id, role) SELECT id, 'alice', 'write' FROM pim.addressbook WHERE owner_scope = 'family';
         INSERT INTO pim.addressbook_acl (book_id, user_id, role) SELECT id, 'bob', 'read' FROM pim.addressbook WHERE owner_scope = 'family';",
    )
    .await
    .unwrap();
    // calendars: events of the corpus in alice's calendar, a task, a shared household calendar
    store.provision_scope("alice").await.unwrap();
    store.provision_scope("bob").await.unwrap();
    let corpus = repo_root().join("rust/crates/eri-pim-core/tests/corpus");
    let cal = store
        .calendar_at("alice", "alice", "calendar")
        .await
        .unwrap()
        .unwrap();
    for (href, file) in [
        ("ev-0001.ics", "ev_simple.ics"),
        ("ev-0002.ics", "ev_allday.ics"),
        ("ev-0004.ics", "ev_weekly_exceptions.ics"),
        ("ev-0005.ics", "ev_count_rule.ics"),
        ("ev-0009.ics", "ev_attendees_alarm.ics"),
    ] {
        store
            .put_object(
                cal.id,
                href,
                &std::fs::read(corpus.join(file)).unwrap(),
                &eri_pim_store::dav::Cond::default(),
                "seed",
            )
            .await
            .unwrap();
    }
    let tasks = store
        .calendar_at("alice", "alice", "tasks")
        .await
        .unwrap()
        .unwrap();
    store
        .put_object(
            tasks.id,
            "todo-0001.ics",
            &std::fs::read(corpus.join("todo_simple.ics")).unwrap(),
            &eri_pim_store::dav::Cond::default(),
            "seed",
        )
        .await
        .unwrap();
    db.admin.batch_execute(
        "INSERT INTO pim.calendar (owner_scope, slug, display_name, shared, components) VALUES ('family', 'household', 'Household', true, '{VEVENT}');
         INSERT INTO pim.calendar_acl (calendar_id, user_id, role) SELECT id, 'alice', 'write' FROM pim.calendar WHERE owner_scope = 'family';
         INSERT INTO pim.calendar_acl (calendar_id, user_id, role) SELECT id, 'bob', 'read' FROM pim.calendar WHERE owner_scope = 'family';",
    )
    .await
    .unwrap();
    let hh = store
        .calendar_at("alice", "family", "household")
        .await
        .unwrap()
        .unwrap();
    store.put_object(hh.id, "bins.ics", b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:household-bins\r\nDTSTAMP:20261201T000000Z\r\nDTSTART;VALUE=DATE:20261224\r\nSUMMARY:Bins out\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n", &eri_pim_store::dav::Cond::default(), "seed").await.unwrap();
    let mut t = std::collections::BTreeMap::new();
    let (_, a) = make_token(store, "alice", "alice phone").await;
    let (_, b) = make_token(store, "bob", "bob phone").await;
    let (rid, r) = make_token(store, "alice", "alice old").await;
    store.token_revoke(rid).await.unwrap();
    t.insert("alice".to_string(), ("alice".to_string(), a));
    t.insert("bob".to_string(), ("bob".to_string(), b.clone()));
    t.insert("bob-as-alice".to_string(), ("alice".to_string(), b));
    t.insert("alice-revoked".to_string(), ("alice".to_string(), r));
    t.insert(
        "alice-wrong".to_string(),
        ("alice".to_string(), format!("erip_{}", "0".repeat(64))),
    );
    t.insert(
        "alice-brain".to_string(),
        ("alice".to_string(), "sbmcp_not_a_device_token".to_string()),
    );
    World { tokens: t }
}

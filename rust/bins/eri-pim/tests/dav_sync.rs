// SPDX-License-Identifier: MPL-2.0
//! The CardDAV listener under load and abuse: paging and resuming a large book, tokens that are too old, lock-out and rate
//! limits, the source allow-list, concurrent writers, and what a device write does to the people and the mirror.
//! Needs `ERI_PIM_TEST_DSN` (see common.rs).

mod common;
use common::*;
use eri_pim_server::dav::{Dav, DavConfig, auth, router};
use eri_pim_server::mirror_writer;
use eri_pim_store::dav::{Cond, PutOutcome};
use serde_json::json;
use std::sync::Arc;

macro_rules! need_pg {
    () => {
        if base_dsn().is_none() {
            eprintln!("skipped: ERI_PIM_TEST_DSN is not set");
            return;
        }
    };
}

const NS: &str = "xmlns:D=\"DAV:\" xmlns:C=\"urn:ietf:params:xml:ns:carddav\"";
const BOOK: &str = "/dav/addressbooks/alice/contacts/";

fn card(i: usize) -> Vec<u8> {
    format!("BEGIN:VCARD\r\nVERSION:3.0\r\nUID:bulk-{i:05}\r\nFN:Person {i}\r\nN:Person;{i};;;\r\nEND:VCARD\r\n").into_bytes()
}

fn auth_h(person: &str, token: &str) -> Vec<(String, String)> {
    vec![
        ("Authorization".into(), basic_header(person, token)),
        ("Content-Type".into(), "application/xml".into()),
    ]
}

fn sync_body(token: &str, n: Option<usize>) -> Vec<u8> {
    let limit = n
        .map(|n| format!("<D:limit><D:nresults>{n}</D:nresults></D:limit>"))
        .unwrap_or_default();
    format!("<?xml version=\"1.0\"?><D:sync-collection {NS}><D:sync-token>{token}</D:sync-token><D:sync-level>1</D:sync-level>{limit}<D:prop><D:getetag/></D:prop></D:sync-collection>").into_bytes()
}

fn hrefs_of(body: &str) -> Vec<String> {
    body.split("<D:href>")
        .skip(1)
        .filter_map(|s| s.split("</D:href>").next())
        .filter(|h| h.ends_with(".vcf"))
        .map(String::from)
        .collect()
}

fn token_of(body: &str) -> String {
    let i = body.rfind("<D:sync-token>").unwrap() + 14;
    body[i..]
        .split("</D:sync-token>")
        .next()
        .unwrap()
        .to_string()
}

async fn setup(page: usize) -> (Db, eri_pim_store::Store, DavRun, String) {
    let db = Db::new(true).await;
    let store = db.store();
    store
        .restore_tree(&eri_pim_core::mirror::Tree {
            generated_at: "t".into(),
            collections: vec![],
            brain_data: vec![],
        })
        .await
        .unwrap();
    store.provision_scope("alice").await.unwrap();
    let (_, t) = make_token(&store, "alice", "phone").await;
    let dav = start_dav(store.clone(), page).await;
    (db, store, dav, t)
}

#[tokio::test(flavor = "multi_thread")]
async fn a_large_book_is_paged_and_resumable() {
    need_pg!();
    let (db, store, dav, tok) = setup(50).await;
    let book = store.default_book("alice").await.unwrap().unwrap();
    for i in 0..120 {
        assert!(matches!(
            store
                .put_card_dav(
                    book,
                    "alice",
                    &format!("bulk-{i:05}.vcf"),
                    &card(i),
                    &Cond::default(),
                    "t"
                )
                .await
                .unwrap(),
            PutOutcome::Created(_)
        ));
    }
    let h = auth_h("alice", &tok);
    // first synchronisation: 50 + 50 + 20, each page but the last ends in a 507 and a token that resumes
    let (mut token, mut seen, mut pages) = (String::new(), Vec::new(), 0);
    loop {
        let (s, _, b) = raw_http(dav.addr, "REPORT", BOOK, &h, &sync_body(&token, None)).await;
        assert_eq!(s, 207);
        let t = String::from_utf8(b).unwrap();
        seen.extend(hrefs_of(&t));
        token = token_of(&t);
        pages += 1;
        if !t.contains("507 Insufficient Storage") {
            break;
        }
        assert!(t.contains("<D:number-of-matches-within-limits/>"));
        assert!(pages < 10);
    }
    assert_eq!((pages, seen.len()), (3, 120));
    seen.sort();
    seen.dedup();
    assert_eq!(seen.len(), 120, "no card twice, none missing");
    // a client may ask for fewer than the server's page
    let (_, _, b) = raw_http(dav.addr, "REPORT", BOOK, &h, &sync_body("", Some(7))).await;
    assert_eq!(hrefs_of(&String::from_utf8(b).unwrap()).len(), 7);
    // changes after the last token: 5 edits and one delete, fetched two at a time
    for i in 0..5 {
        store
            .put_card_dav(
                book,
                "alice",
                &format!("bulk-{i:05}.vcf"),
                &card(1000 + i),
                &Cond::default(),
                "t",
            )
            .await
            .unwrap();
    }
    store
        .delete_card_dav(book, "bulk-00100.vcf", None, "t")
        .await
        .unwrap();
    let (mut got, mut tk, mut rounds) = (Vec::new(), token.clone(), 0);
    loop {
        let (s, _, b) = raw_http(dav.addr, "REPORT", BOOK, &h, &sync_body(&tk, Some(2))).await;
        assert_eq!(s, 207);
        let t = String::from_utf8(b).unwrap();
        got.extend(hrefs_of(&t));
        let more = t.contains("507 Insufficient Storage");
        tk = token_of(&t);
        rounds += 1;
        if !more || rounds > 10 {
            break;
        }
    }
    assert_eq!((rounds, got.len()), (3, 6), "{got:?}");
    assert!(got.contains(&format!("{BOOK}bulk-00100.vcf")));
    // and then nothing
    let (_, _, b) = raw_http(dav.addr, "REPORT", BOOK, &h, &sync_body(&tk, None)).await;
    assert!(hrefs_of(&String::from_utf8(b).unwrap()).is_empty());
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_token_older_than_the_log_needs_a_full_sync() {
    need_pg!();
    let (db, store, dav, tok) = setup(1000).await;
    let book = store.default_book("alice").await.unwrap().unwrap();
    for i in 0..6 {
        store
            .put_card_dav(
                book,
                "alice",
                &format!("c-{i}.vcf"),
                &card(i),
                &Cond::default(),
                "t",
            )
            .await
            .unwrap();
    }
    let h = auth_h("alice", &tok);
    let invalid =
        |s: u16, b: &[u8]| s == 403 && String::from_utf8_lossy(b).contains("<D:valid-sync-token/>");
    // seq 3 is still reachable
    let (s, _, _) = raw_http(
        dav.addr,
        "REPORT",
        BOOK,
        &h,
        &sync_body(&format!("urn:eri-pim:{book}:3"), None),
    )
    .await;
    assert_eq!(s, 207);
    // the log is pruned up to seq 4: tokens below 4 are gone (the tombstones they would need are)
    db.admin
        .execute("DELETE FROM pim.change_log WHERE seq <= 4", &[])
        .await
        .unwrap();
    let (s, _, b) = raw_http(
        dav.addr,
        "REPORT",
        BOOK,
        &h,
        &sync_body(&format!("urn:eri-pim:{book}:3"), None),
    )
    .await;
    assert!(invalid(s, &b));
    let (s, _, _) = raw_http(
        dav.addr,
        "REPORT",
        BOOK,
        &h,
        &sync_body(&format!("urn:eri-pim:{book}:4"), None),
    )
    .await;
    assert_eq!(s, 207);
    // a token from the future, from another book, or malformed
    for t in [
        format!("urn:eri-pim:{book}:99"),
        "urn:eri-pim:9999:1".to_string(),
        "garbage".to_string(),
        format!("urn:eri-pim:{book}:-1"),
    ] {
        let (s, _, b) = raw_http(dav.addr, "REPORT", BOOK, &h, &sync_body(&t, None)).await;
        assert!(invalid(s, &b), "{t}");
    }
    // after a rebuild the log is empty and the sync token stays: the current token works, an older one starts over
    db.admin
        .execute("DELETE FROM pim.change_log", &[])
        .await
        .unwrap();
    let (s, _, _) = raw_http(
        dav.addr,
        "REPORT",
        BOOK,
        &h,
        &sync_body(&format!("urn:eri-pim:{book}:6"), None),
    )
    .await;
    assert_eq!(s, 207);
    let (s, _, b) = raw_http(
        dav.addr,
        "REPORT",
        BOOK,
        &h,
        &sync_body(&format!("urn:eri-pim:{book}:5"), None),
    )
    .await;
    assert!(invalid(s, &b));
    // a first synchronisation always works
    let (s, _, b) = raw_http(dav.addr, "REPORT", BOOK, &h, &sync_body("", None)).await;
    assert_eq!(
        (s, hrefs_of(&String::from_utf8(b).unwrap()).len()),
        (207, 6)
    );
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn failed_logins_lock_out_the_source_not_the_person_and_the_rate_is_limited() {
    need_pg!();
    let (db, store, _dav, tok) = setup(1000).await;
    // behind a proxy at 127.0.0.1 that is trusted: the client address comes from X-Forwarded-For
    let app = Dav {
        sched: Arc::new(eri_pim_server::sched::Sched::off(store.clone())),
        store: store.clone(),
        enabled: true,
        cfg: Arc::new(DavConfig {
            trusted_proxies: auth::parse_cidrs(&["127.0.0.0/8".to_string()]).unwrap(),
            ..DavConfig::default()
        }),
        limits: Arc::new(auth::Limits::new(5, 8)),
        mirror: Arc::new(eri_pim_server::MirrorShared::default()),
    };
    let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = l.local_addr().unwrap();
    let r = router(app);
    tokio::spawn(async move {
        let _ = axum::serve(
            l,
            r.into_make_service_with_connect_info::<std::net::SocketAddr>(),
        )
        .await;
    });
    let from = |ip: &str, mut h: Vec<(String, String)>| {
        h.push(("X-Forwarded-For".into(), ip.into()));
        h
    };
    // an attacker at one address names the person and fails five times: that ADDRESS is locked out, even with the right token
    for _ in 0..5 {
        let (s, h, _) = raw_http(
            addr,
            "PROPFIND",
            "/dav/",
            &from("203.0.113.66", auth_h("alice", "erip_wrong")),
            b"",
        )
        .await;
        assert_eq!(s, 401);
        assert!(
            h.iter()
                .any(|(k, v)| k == "www-authenticate" && v.starts_with("Basic"))
        );
    }
    let (s, h, _) = raw_http(
        addr,
        "PROPFIND",
        "/dav/",
        &from("203.0.113.66", auth_h("alice", &tok)),
        b"",
    )
    .await;
    assert_eq!(s, 429);
    assert!(h.iter().any(|(k, _)| k == "retry-after"));
    // ... but the person's own phone, from its own address, is not touched
    let good = from("198.51.100.20", auth_h("alice", &tok));
    assert_eq!(raw_http(addr, "PROPFIND", "/dav/", &good, b"").await.0, 207);
    // the per-token rate: 8 a minute in all, then the next is told to wait
    for i in 0..7 {
        assert_eq!(
            raw_http(addr, "PROPFIND", "/dav/", &good, b"").await.0,
            207,
            "request {i}"
        );
    }
    assert_eq!(raw_http(addr, "PROPFIND", "/dav/", &good, b"").await.0, 429);
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn the_source_allow_list_and_the_flag() {
    need_pg!();
    let (db, store, _dav, tok) = setup(1000).await;
    let mk = |enabled: bool, allow: &str| Dav {
        sched: Arc::new(eri_pim_server::sched::Sched::off(store.clone())),
        store: store.clone(),
        enabled,
        cfg: Arc::new(DavConfig {
            allow: auth::parse_cidrs(&[allow.to_string()]).unwrap(),
            ..DavConfig::default()
        }),
        limits: Arc::new(auth::Limits::new(10, 1000)),
        mirror: Arc::new(eri_pim_server::MirrorShared::default()),
    };
    let serve = |d: Dav| async move {
        let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let a = l.local_addr().unwrap();
        let r = router(d);
        tokio::spawn(async move {
            let _ = axum::serve(
                l,
                r.into_make_service_with_connect_info::<std::net::SocketAddr>(),
            )
            .await;
        });
        a
    };
    let h = auth_h("alice", &tok);
    // private installation: only the listed ranges get any answer, not even the 401
    let private = serve(mk(true, "192.0.2.0/24")).await;
    assert_eq!(raw_http(private, "PROPFIND", "/dav/", &h, b"").await.0, 403);
    assert_eq!(raw_http(private, "OPTIONS", "/dav/", &[], b"").await.0, 403);
    // the same binary, allow-list widened: served
    let open = serve(mk(true, "127.0.0.0/8")).await;
    assert_eq!(raw_http(open, "PROPFIND", "/dav/", &h, b"").await.0, 207);
    // flag off: nothing
    let off = serve(mk(false, "0.0.0.0/0")).await;
    assert_eq!(raw_http(off, "PROPFIND", "/dav/", &h, b"").await.0, 404);
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn writers_are_ordered_and_one_wins_a_create() {
    need_pg!();
    let (db, store, dav, tok) = setup(1000).await;
    let book = store.default_book("alice").await.unwrap().unwrap();
    let before = store.book_seq(book).await.unwrap();
    let mut joins = Vec::new();
    for i in 0..20 {
        let (a, h) = (dav.addr, auth_h("alice", &tok));
        joins.push(tokio::spawn(async move {
            raw_http(a, "PUT", &format!("{BOOK}p-{i}.vcf"), &h, &card(i))
                .await
                .0
        }));
    }
    for j in joins {
        assert_eq!(j.await.unwrap(), 201);
    }
    assert_eq!(store.book_seq(book).await.unwrap(), before + 20);
    let r = db
        .admin
        .query_one(
            "SELECT count(DISTINCT seq), count(*) FROM pim.change_log WHERE collection_id = $1",
            &[&book],
        )
        .await
        .unwrap();
    assert_eq!(
        (r.get::<_, i64>(0), r.get::<_, i64>(1)),
        (20, 20),
        "every change has its own token"
    );
    // ten clients create the same card at once: exactly one gets 201, the rest 412
    let mut joins = Vec::new();
    for _ in 0..10 {
        let (a, mut h) = (dav.addr, auth_h("alice", &tok));
        h.push(("If-None-Match".into(), "*".into()));
        joins.push(tokio::spawn(async move {
            raw_http(a, "PUT", &format!("{BOOK}race.vcf"), &h, &card(777))
                .await
                .0
        }));
    }
    let mut codes = Vec::new();
    for j in joins {
        codes.push(j.await.unwrap());
    }
    assert_eq!(codes.iter().filter(|c| **c == 201).count(), 1, "{codes:?}");
    assert_eq!(codes.iter().filter(|c| **c == 412).count(), 9, "{codes:?}");
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_device_write_is_a_person_it_is_mirrored_and_it_comes_back_byte_for_byte() {
    need_pg!();
    let db = Db::new(true).await;
    let store = db.store();
    seed_golden(&db, &store).await;
    let (_, tok) = make_token(&store, "alice", "phone").await;
    let dav = start_dav(store.clone(), 1000).await;
    let api = start(store.clone(), true, None).await;
    let h = auth_h("alice", &tok);
    // a card with a photo, a group property and an unknown property, exactly as a client wrote it (note the odd folding)
    let sent = b"BEGIN:VCARD\r\nVERSION:3.0\r\nUID:dev-1\r\nFN:Gina Rosa\r\nN:Rosa;Gina;;;\r\nX-CUSTOM:keep me\r\nPHOTO;ENCODING=b;TYPE=JPEG:QUJDREVGR0hJSktM\r\n TU5PUFFSU1RVVldYWVo=\r\nEND:VCARD\r\n".to_vec();
    let (s, hs, _) = raw_http(dav.addr, "PUT", &format!("{BOOK}dev-1.vcf"), &h, &sent).await;
    assert_eq!(s, 201);
    let etag = hs.iter().find(|(k, _)| k == "etag").unwrap().1.clone();
    assert_eq!(
        etag,
        eri_pim_core::etag(&sent),
        "the ETag is the hash of the bytes the client sent"
    );
    let (s, _, b) = raw_http(dav.addr, "GET", &format!("{BOOK}dev-1.vcf"), &h, b"").await;
    assert_eq!(
        (s, b),
        (200, sent.clone()),
        "the card comes back byte for byte"
    );
    // the Brain sees the new person at once
    let (_, l) = json_http(
        api.addr,
        "GET",
        "/v1/crm/contacts?query=gina",
        &[("x-eri-person", "alice")],
        None,
    )
    .await;
    assert_eq!(l["total"], json!(1));
    // the mirror carries it
    let dir = std::env::temp_dir().join(format!("eri-pim-dav-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    assert!(
        mirror_writer::sync_once(&store, &dir, &dav.app.mirror, true)
            .await
            .unwrap()
    );
    let orig = std::fs::read(dir.join("addressbooks/alice/contacts/original/dev-1.vcf"))
        .expect("the original bytes are kept next to the 4.0 file");
    assert_eq!(orig, sent);
    assert!(
        String::from_utf8(
            std::fs::read(dir.join("addressbooks/alice/contacts/dev-1.vcf")).unwrap()
        )
        .unwrap()
        .contains("VERSION:4.0")
    );
    // deleting the last card of a person retires the person, keeps their notes
    let pid: i64 = l["contacts"][0]["id"].as_i64().unwrap();
    api_note(&api, pid).await;
    let (s, _, _) = raw_http(dav.addr, "DELETE", &format!("{BOOK}dev-1.vcf"), &h, b"").await;
    assert_eq!(s, 204);
    let (_, l2) = json_http(
        api.addr,
        "GET",
        "/v1/crm/contacts?query=gina",
        &[("x-eri-person", "alice")],
        None,
    )
    .await;
    assert_eq!(l2["total"], json!(0));
    let r = db
        .admin
        .query_one(
            "SELECT count(*) FROM pim.person_note WHERE person_id = $1",
            &[&pid],
        )
        .await
        .unwrap();
    assert_eq!(r.get::<_, i64>(0), 1);
    let _ = std::fs::remove_dir_all(&dir);
    db.drop().await;
}

async fn api_note(api: &Running, pid: i64) {
    let (s, _) = json_http(
        api.addr,
        "POST",
        "/v1/crm/notes",
        &[("x-eri-person", "alice")],
        Some(&json!({"contact_id": pid, "body": "kept", "user_id": "alice"})),
    )
    .await;
    assert_eq!(s, 200);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_revoked_token_stops_working_at_once() {
    need_pg!();
    let (db, store, dav, _tok) = setup(1000).await;
    let (id, t) = make_token(&store, "alice", "lost phone").await;
    let h = auth_h("alice", &t);
    assert_eq!(
        raw_http(dav.addr, "PROPFIND", "/dav/", &h, b"").await.0,
        207
    );
    assert!(store.token_revoke(id).await.unwrap());
    assert_eq!(
        raw_http(dav.addr, "PROPFIND", "/dav/", &h, b"").await.0,
        401
    );
    // the list shows it revoked and never shows a token
    let l = store.token_list(Some("alice")).await.unwrap();
    assert!(l.iter().any(|x| x.id == id && x.revoked));
    db.drop().await;
}

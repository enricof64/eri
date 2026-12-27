// SPDX-License-Identifier: MPL-2.0
//! Operations: request ids on both listeners, a health probe that touches the database, the metrics text (counts only), and the
//! tombstone floor with its pruning job. Invented data. Needs `ERI_PIM_TEST_DSN` (see common.rs).

mod common;
use common::*;

macro_rules! need_pg {
    () => {
        if base_dsn().is_none() {
            eprintln!("skipped: ERI_PIM_TEST_DSN is not set");
            return;
        }
    };
}

const CAL: &str = "/dav/calendars/alice/calendar/";

fn event(i: usize) -> Vec<u8> {
    format!("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:ops-{i:04}\r\nDTSTAMP:20261201T000000Z\r\nDTSTART:20270301T100000Z\r\nDTEND:20270301T110000Z\r\nSUMMARY:Item {i}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n").into_bytes()
}

fn header(hs: &[(String, String)], k: &str) -> Option<String> {
    hs.iter().find(|(n, _)| n == k).map(|(_, v)| v.clone())
}

fn sync_body(token: &str) -> Vec<u8> {
    format!("<?xml version=\"1.0\"?><D:sync-collection xmlns:D=\"DAV:\"><D:sync-token>{token}</D:sync-token><D:sync-level>1</D:sync-level><D:prop><D:getetag/></D:prop></D:sync-collection>").into_bytes()
}

#[tokio::test(flavor = "multi_thread")]
async fn health_touches_the_database_and_metrics_carry_counts_only() {
    need_pg!();
    let db = Db::new(true).await;
    let store = db.store();
    store.provision_scope("alice").await.unwrap();
    let run = start(store.clone(), true, None).await;
    let (s, v) = json_http(run.addr, "GET", "/health", &[], None).await;
    assert_eq!(s, 200);
    assert_eq!(v["database"]["ok"], true);
    assert!(v["database"]["latency_ms"].is_u64());
    let (s, body) = http(run.addr, "GET", "/metrics", &[], None).await;
    assert_eq!(s, 200);
    let text = String::from_utf8(body).unwrap();
    assert!(text.contains("eri_pim_database_up 1"), "{text}");
    assert!(text.contains("eri_pim_calendars 2"), "{text}"); // the calendar and the task list of one person
    assert!(text.contains("eri_pim_http_requests_total{listener=\"api\",class=\"2xx\"}"));
    // counts, never a name: the person, a scope or an address does not appear
    for leak in ["alice", "@", "urn:"] {
        assert!(!text.contains(leak), "metrics leak {leak:?}: {text}");
    }
    // the health answer counted itself
    assert!(run.app.mirror.ops.request_count(0, 0) >= 1);
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn the_database_going_away_turns_health_red() {
    need_pg!();
    let db = Db::new(true).await;
    let run = start(db.store(), true, None).await;
    let (s, _) = http(run.addr, "GET", "/health", &[], None).await;
    assert_eq!(s, 200);
    // terminate every connection and drop the database: the next round trip fails
    let name = db.name.clone();
    let admin = db.admin;
    let (c, conn) = tokio_postgres::connect(&base_dsn().unwrap(), tokio_postgres::NoTls)
        .await
        .unwrap();
    tokio::spawn(async move {
        let _ = conn.await;
    });
    drop(admin);
    c.batch_execute(&format!("DROP DATABASE {name} WITH (FORCE)"))
        .await
        .unwrap();
    let (s, v) = json_http(run.addr, "GET", "/health", &[], None).await;
    assert_eq!(s, 503, "{v}");
    assert_eq!(v["database"]["ok"], false);
    assert_eq!(v["status"], "degraded");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_request_id_is_kept_when_it_looks_like_one_and_replaced_when_it_does_not() {
    need_pg!();
    let db = Db::new(true).await;
    let store = db.store();
    store.provision_scope("alice").await.unwrap();
    let run = start(store.clone(), true, None).await;
    let (s, hs, _) = raw_http(
        run.addr,
        "GET",
        "/health",
        &[("X-Request-Id".into(), "req-abc.123:x".into())],
        b"",
    )
    .await;
    assert_eq!(s, 200);
    assert_eq!(
        header(&hs, "x-request-id").as_deref(),
        Some("req-abc.123:x")
    );
    for bad in ["has space", "someone@example.test", "a/b", &"x".repeat(65)] {
        let (_, hs, _) = raw_http(
            run.addr,
            "GET",
            "/health",
            &[("X-Request-Id".into(), bad.to_string())],
            b"",
        )
        .await;
        let got = header(&hs, "x-request-id").unwrap();
        assert!(got.starts_with("pim-"), "{bad:?} -> {got:?}");
    }
    // no id sent: one is made, and two requests do not share it
    let (_, a, _) = raw_http(run.addr, "GET", "/health", &[], b"").await;
    let (_, b, _) = raw_http(run.addr, "GET", "/health", &[], b"").await;
    assert_ne!(header(&a, "x-request-id"), header(&b, "x-request-id"));
    // a refused request carries one too (the signature check does not skip the layer)
    let (s, hs, _) = raw_http(
        run.addr,
        "GET",
        "/v1/pim/sched/ledger",
        &[("x-test-unsigned".into(), "1".into())],
        b"",
    )
    .await;
    assert_eq!(s, 403);
    assert!(header(&hs, "x-request-id").is_some());
    // the DAV listener: an unauthenticated PROPFIND is a 401 with an id
    let dav = start_dav(store, 1000).await;
    let (s, hs, _) = raw_http(dav.addr, "PROPFIND", CAL, &[], b"").await;
    assert_eq!(s, 401);
    assert!(header(&hs, "x-request-id").is_some());
    assert!(dav.app.mirror.ops.request_count(1, 2) >= 1);
    db.drop().await;
}

struct W {
    db: Db,
    dav: DavRun,
    tok: String,
    cal: i64,
}

async fn world() -> W {
    let db = Db::new(true).await;
    let store = db.store();
    store.provision_scope("alice").await.unwrap();
    let cal = store
        .calendar_at("alice", "alice", "calendar")
        .await
        .unwrap()
        .unwrap()
        .id;
    let (_, tok) = make_token(&store, "alice", "phone").await;
    let dav = start_dav(store, 1000).await;
    W { db, dav, tok, cal }
}

fn auth(w: &W) -> Vec<(String, String)> {
    vec![
        ("Authorization".into(), basic_header("alice", &w.tok)),
        ("Content-Type".into(), "application/xml".into()),
    ]
}

async fn put_del(w: &W, n: usize, deleted: usize) {
    for i in 0..n {
        let (s, _, _) = raw_http(
            w.dav.addr,
            "PUT",
            &format!("{CAL}o{i}.ics"),
            &auth(w),
            &event(i),
        )
        .await;
        assert!([201, 204].contains(&s));
    }
    for i in 0..deleted {
        let (s, _, _) = raw_http(
            w.dav.addr,
            "DELETE",
            &format!("{CAL}o{i}.ics"),
            &auth(w),
            b"",
        )
        .await;
        assert_eq!(s, 204);
    }
}

async fn sync_status(w: &W, token: &str) -> u16 {
    raw_http(w.dav.addr, "REPORT", CAL, &auth(w), &sync_body(token))
        .await
        .0
}

#[tokio::test(flavor = "multi_thread")]
async fn pruning_moves_the_floor_and_a_device_below_it_starts_over() {
    need_pg!();
    let w = world().await;
    let store = w.dav.app.store.clone();
    put_del(&w, 6, 3).await; // seq 1..=9
    let cal = w.cal;
    let token = |seq: i64| format!("urn:eri-pim:cal{cal}:{seq}");
    assert_eq!(sync_status(&w, &token(2)).await, 207);
    // nothing is old yet: nothing goes
    assert_eq!(store.prune_change_log(90, false).await.unwrap().removed, 0);
    // the first 5 rows are 120 days old, the rest recent
    w.db.admin
        .execute("UPDATE pim.change_log SET at = now() - interval '120 days' WHERE collection_kind = 'calendar' AND seq <= 5", &[])
        .await
        .unwrap();
    let r = store.prune_change_log(90, false).await.unwrap();
    assert_eq!((r.removed, r.collections), (5, 1));
    assert_eq!(store.cal_floor(cal).await.unwrap(), 5);
    // a token below the floor: valid-sync-token, start over; at the floor and above: a normal answer
    let (s, _, b) = raw_http(w.dav.addr, "REPORT", CAL, &auth(&w), &sync_body(&token(2))).await;
    assert_eq!(s, 403);
    assert!(String::from_utf8_lossy(&b).contains("valid-sync-token"));
    assert_eq!(sync_status(&w, &token(5)).await, 207);
    assert_eq!(sync_status(&w, &token(9)).await, 207);
    assert_eq!(sync_status(&w, "").await, 207);
    // the tombstones after the floor are still reported to a client at the floor
    let (_, _, b) = raw_http(w.dav.addr, "REPORT", CAL, &auth(&w), &sync_body(&token(5))).await;
    assert!(String::from_utf8_lossy(&b).contains("404"));
    // and a second pass finds nothing more
    assert_eq!(store.prune_change_log(90, false).await.unwrap().removed, 0);
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn rows_the_mirror_or_a_sync_link_has_not_handled_are_never_pruned() {
    need_pg!();
    let w = world().await;
    let store = w.dav.app.store.clone();
    put_del(&w, 4, 0).await; // seq 1..=4
    let cal = w.cal;
    w.db.admin
        .execute(
            "UPDATE pim.change_log SET at = now() - interval '200 days'",
            &[],
        )
        .await
        .unwrap();
    // the mirror has written up to seq 2 only
    w.db.admin
        .execute(
            "INSERT INTO pim.export_state (collection_kind, collection_key, exported_seq) VALUES ('calendar', $1, 2)
             ON CONFLICT (collection_kind, collection_key) DO UPDATE SET exported_seq = 2",
            &[&cal.to_string()],
        )
        .await
        .unwrap();
    // an enabled link that has handled up to seq 1
    w.db.admin
        .execute(
            "INSERT INTO pim.sync_link (id, calendar_id, owner_scope, kind, remote_ref, enabled) VALUES ('lnk-ops', $1, 'alice', 'caldav', 'r1', true)",
            &[&cal],
        )
        .await
        .unwrap();
    // no state yet: everything is protected
    assert_eq!(store.prune_change_log(90, true).await.unwrap().removed, 0);
    w.db.admin
        .execute("INSERT INTO pim.sync_state (link_id, state) VALUES ('lnk-ops', '{\"local_seq\": 1}'::jsonb)", &[])
        .await
        .unwrap();
    assert_eq!(store.prune_change_log(90, true).await.unwrap().removed, 1);
    // the link moves on to 4: now the mirror (seq 2) is the limit
    w.db.admin
        .execute(
            "UPDATE pim.sync_state SET state = '{\"local_seq\": 4}'::jsonb",
            &[],
        )
        .await
        .unwrap();
    assert_eq!(store.prune_change_log(90, true).await.unwrap().removed, 1);
    // a link that is switched off keeps protecting (the runner would not notice a pruned journal); with no mirror configured the
    // export state is ignored
    w.db.admin
        .execute("UPDATE pim.sync_link SET enabled = false", &[])
        .await
        .unwrap();
    w.db.admin
        .execute(
            "UPDATE pim.sync_state SET state = '{\"local_seq\": 3}'::jsonb",
            &[],
        )
        .await
        .unwrap();
    assert_eq!(store.prune_change_log(90, false).await.unwrap().removed, 1);
    // a link that is deleted protects nothing
    w.db.admin
        .execute("DELETE FROM pim.sync_link", &[])
        .await
        .unwrap();
    assert_eq!(store.prune_change_log(90, false).await.unwrap().removed, 1);
    w.db.drop().await;
}

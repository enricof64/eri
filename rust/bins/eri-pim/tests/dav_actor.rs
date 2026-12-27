// SPDX-License-Identifier: MPL-2.0
//! The Brain's task client on the DAV listener: the signed actor, task lists only. Invented people (alice, bob, carol, family).
//! Needs `ERI_PIM_TEST_DSN` (see common.rs).

mod common;
use common::*;
use eri_pim_server::actorauth::{ActorAuth, system_now};
use eri_pim_server::dav::{self, Dav, DavConfig, auth};
use std::sync::Arc;

macro_rules! need_pg {
    () => {
        if base_dsn().is_none() {
            eprintln!("skipped: ERI_PIM_TEST_DSN is not set");
            return;
        }
    };
}

fn hs(v: &[(&str, &str)]) -> Vec<(String, String)> {
    v.iter()
        .map(|(a, b)| (a.to_string(), b.to_string()))
        .collect()
}

/// A signed actor of the Brain's task client for `person`.
fn brain(person: &str) -> Vec<(String, String)> {
    hs(&[("x-eri-person", person), ("x-eri-via", "brain-tasks")])
}

fn ics(uid: &str) -> Vec<u8> {
    format!("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Fixture//EN\r\nBEGIN:VTODO\r\nUID:{uid}\r\nDTSTAMP:20261201T000000Z\r\nSUMMARY:Buy bread\r\nEND:VTODO\r\nEND:VCALENDAR\r\n").into_bytes()
}

const PROPFIND: &[u8] = b"<?xml version=\"1.0\"?><d:propfind xmlns:d=\"DAV:\"><d:prop><d:displayname/></d:prop></d:propfind>";

async fn serve(store: eri_pim_store::Store, allow: &[&str], actor: bool) -> std::net::SocketAddr {
    let cfg = DavConfig {
        actor_allow: auth::parse_cidrs(&allow.iter().map(|s| s.to_string()).collect::<Vec<_>>())
            .unwrap(),
        actor: actor.then(|| Arc::new(ActorAuth::new(TEST_SECRET, system_now()).unwrap())),
        ..DavConfig::default()
    };
    let app = Dav {
        sched: Arc::new(eri_pim_server::sched::Sched::off(store.clone())),
        store,
        enabled: true,
        cfg: Arc::new(cfg),
        limits: Arc::new(auth::Limits::new(1000, 100_000)),
        mirror: Arc::new(eri_pim_server::MirrorShared::default()),
    };
    let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = l.local_addr().unwrap();
    let r = dav::router(app);
    tokio::spawn(async move {
        let _ = axum::serve(
            l,
            r.into_make_service_with_connect_info::<std::net::SocketAddr>(),
        )
        .await;
    });
    addr
}

async fn world() -> (Db, eri_pim_store::Store, std::net::SocketAddr) {
    let db = Db::new(true).await;
    let store = db.store();
    for p in ["alice", "bob", "family"] {
        store.provision_scope(p).await.unwrap();
    }
    // the family task list: alice writes, bob only reads
    db.admin.batch_execute(
        "INSERT INTO pim.calendar (owner_scope, slug, display_name, shared, components) VALUES ('family', 'chores', 'Chores', true, '{VTODO}');
         INSERT INTO pim.calendar_acl (calendar_id, user_id, role) SELECT id, 'alice', 'write' FROM pim.calendar WHERE slug = 'chores';
         INSERT INTO pim.calendar_acl (calendar_id, user_id, role) SELECT id, 'bob', 'read' FROM pim.calendar WHERE slug = 'chores';",
    )
    .await
    .unwrap();
    let addr = serve(store.clone(), &["127.0.0.0/8"], true).await;
    (db, store, addr)
}

async fn st(addr: std::net::SocketAddr, m: &str, t: &str, h: &[(String, String)], b: &[u8]) -> u16 {
    raw_http(addr, m, t, h, b).await.0
}

#[tokio::test(flavor = "multi_thread")]
async fn a_person_reaches_their_own_task_lists_and_nothing_else() {
    need_pg!();
    let (db, _store, addr) = world().await;
    let a = brain("alice");
    // the home lists task lists only (alice's `calendar` is an event calendar and stays out)
    let (s, _, body) = raw_http(
        addr,
        "PROPFIND",
        "/dav/calendars/alice/",
        &[a.clone(), hs(&[("Depth", "1")])].concat(),
        PROPFIND,
    )
    .await;
    let t = String::from_utf8_lossy(&body).to_string();
    assert_eq!(s, 207);
    assert!(
        t.contains("/alice/tasks/") && !t.contains("/alice/calendar/"),
        "{t}"
    );
    // create, read back, replace with If-Match, delete
    assert_eq!(
        st(
            addr,
            "PUT",
            "/dav/calendars/alice/tasks/t1.ics",
            &[a.clone(), hs(&[("If-None-Match", "*")])].concat(),
            &ics("t1")
        )
        .await,
        201
    );
    let (g, gh, gb) = raw_http(addr, "GET", "/dav/calendars/alice/tasks/t1.ics", &a, b"").await;
    assert_eq!(g, 200);
    assert!(String::from_utf8_lossy(&gb).contains("UID:t1"));
    let etag = gh.iter().find(|(k, _)| k == "etag").unwrap().1.clone();
    assert_eq!(
        st(
            addr,
            "PUT",
            "/dav/calendars/alice/tasks/t1.ics",
            &[a.clone(), hs(&[("If-Match", "\"nope\"")])].concat(),
            &ics("t1")
        )
        .await,
        412
    );
    assert_eq!(
        st(
            addr,
            "DELETE",
            "/dav/calendars/alice/tasks/t1.ics",
            &[a.clone(), hs(&[("If-Match", &etag)])].concat(),
            b""
        )
        .await,
        204
    );
    // bob's lists are not reachable: not the home, not a list, not an object
    assert_eq!(
        st(
            addr,
            "PROPFIND",
            "/dav/calendars/bob/",
            &[a.clone(), hs(&[("Depth", "1")])].concat(),
            PROPFIND
        )
        .await,
        403
    );
    assert!(matches!(
        st(addr, "PUT", "/dav/calendars/bob/tasks/x.ics", &a, &ics("x")).await,
        403 | 404
    ));
    assert!(matches!(
        st(addr, "GET", "/dav/calendars/bob/tasks/x.ics", &a, b"").await,
        403 | 404
    ));
    // even an actor whose scopes name bob acts as its own person only
    let wide = hs(&[
        ("x-eri-person", "alice"),
        ("x-eri-via", "brain-tasks"),
        ("x-eri-scopes", "bob"),
    ]);
    assert!(matches!(
        st(
            addr,
            "PUT",
            "/dav/calendars/bob/tasks/x.ics",
            &wide,
            &ics("x")
        )
        .await,
        403 | 404
    ));
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn the_family_list_follows_the_acl_of_the_person() {
    need_pg!();
    let (db, _store, addr) = world().await;
    let path = "/dav/calendars/family/chores/c1.ics";
    // alice (write) creates, bob (read) reads and is refused a write, carol is unknown
    assert_eq!(
        st(addr, "PUT", path, &brain("alice"), &ics("c1")).await,
        201
    );
    assert_eq!(st(addr, "GET", path, &brain("bob"), b"").await, 200);
    assert_eq!(
        st(
            addr,
            "PUT",
            "/dav/calendars/family/chores/c2.ics",
            &brain("bob"),
            &ics("c2")
        )
        .await,
        403
    );
    assert_eq!(st(addr, "DELETE", path, &brain("bob"), b"").await, 403);
    // acting as the family itself reaches its own lists
    assert_eq!(st(addr, "GET", path, &brain("family"), b"").await, 200);
    assert_eq!(st(addr, "DELETE", path, &brain("alice"), b"").await, 204);
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn it_is_a_task_client_and_never_a_calendar_or_address_book_client() {
    need_pg!();
    let (db, store, addr) = world().await;
    let a = brain("alice");
    // an event calendar, an event, a card route, the principal
    assert_eq!(
        st(
            addr,
            "PROPFIND",
            "/dav/calendars/alice/calendar/",
            &a,
            PROPFIND
        )
        .await,
        403
    );
    assert_eq!(
        st(addr, "PUT", "/dav/calendars/alice/calendar/e.ics", &a, b"x").await,
        403
    );
    assert_eq!(
        st(
            addr,
            "PROPFIND",
            "/dav/addressbooks/alice/contacts/",
            &a,
            PROPFIND
        )
        .await,
        403
    );
    assert_eq!(
        st(addr, "PROPFIND", "/dav/principals/alice/", &a, PROPFIND).await,
        403
    );
    // a list is made with VTODO only
    let mk = |c: &str| {
        format!(
            "<?xml version=\"1.0\"?><C:mkcalendar xmlns:D=\"DAV:\" xmlns:C=\"urn:ietf:params:xml:ns:caldav\"><D:set><D:prop><C:supported-calendar-component-set>{c}</C:supported-calendar-component-set></D:prop></D:set></C:mkcalendar>"
        )
    };
    assert_eq!(
        st(
            addr,
            "MKCALENDAR",
            "/dav/calendars/alice/ev/",
            &a,
            mk("<C:comp name=\"VEVENT\"/>").as_bytes()
        )
        .await,
        403
    );
    assert_eq!(
        st(
            addr,
            "MKCALENDAR",
            "/dav/calendars/alice/both/",
            &a,
            mk("<C:comp name=\"VEVENT\"/><C:comp name=\"VTODO\"/>").as_bytes()
        )
        .await,
        403
    );
    assert_eq!(
        st(addr, "MKCALENDAR", "/dav/calendars/alice/plain/", &a, b"").await,
        403
    );
    assert_eq!(
        st(
            addr,
            "MKCALENDAR",
            "/dav/calendars/alice/shop/",
            &a,
            mk("<C:comp name=\"VTODO\"/>").as_bytes()
        )
        .await,
        201
    );
    // nobody else's home
    assert_eq!(
        st(
            addr,
            "MKCALENDAR",
            "/dav/calendars/bob/shop/",
            &a,
            mk("<C:comp name=\"VTODO\"/>").as_bytes()
        )
        .await,
        403
    );
    // the change log names the Brain, not a device
    let c = store
        .calendar_at("alice", "alice", "tasks")
        .await
        .unwrap()
        .unwrap();
    assert_eq!(
        st(
            addr,
            "PUT",
            "/dav/calendars/alice/tasks/o.ics",
            &a,
            &ics("o")
        )
        .await,
        201
    );
    let who: String = db
        .admin
        .query_one(
            "SELECT changed_by FROM pim.change_log WHERE collection_kind = 'calendar' AND collection_id = $1 AND href = 'o.ics'",
            &[&c.id],
        )
        .await
        .unwrap()
        .get(0);
    assert_eq!(who, "brain:alice");
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn nothing_widens_the_actor_and_a_signature_is_good_once() {
    need_pg!();
    let (db, _store, addr) = world().await;
    let path = "/dav/calendars/alice/tasks/";
    let d1 = hs(&[("Depth", "1")]);
    let ok = |h: &[(String, String)]| [h.to_vec(), d1.clone()].concat();
    // a service credential (scopes `all`), a different `via`, an actor of another purpose: all 401
    let svc = hs(&[
        ("x-eri-person", "alice"),
        ("x-eri-via", "brain-tasks"),
        ("x-eri-actor-kind", "service"),
    ]);
    assert_eq!(st(addr, "PROPFIND", path, &ok(&svc), PROPFIND).await, 401);
    let other = hs(&[("x-eri-person", "alice"), ("x-eri-via", "mcp-token")]);
    assert_eq!(st(addr, "PROPFIND", path, &ok(&other), PROPFIND).await, 401);
    let plain = hs(&[("x-eri-person", "alice")]);
    assert_eq!(st(addr, "PROPFIND", path, &ok(&plain), PROPFIND).await, 401);
    // replay: the same signed request twice
    let now = (system_now())();
    let signed = sign_headers(
        "PROPFIND",
        path,
        &[brain("alice"), d1.clone()].concat(),
        Some(now),
        Some("rid-replay-1"),
    );
    assert_eq!(st(addr, "PROPFIND", path, &signed, PROPFIND).await, 207);
    assert_eq!(st(addr, "PROPFIND", path, &signed, PROPFIND).await, 401);
    // stale and future timestamps
    for ts in [now - 120, now + 120] {
        let h = sign_headers(
            "PROPFIND",
            path,
            &[brain("alice"), d1.clone()].concat(),
            Some(ts),
            Some(&format!("rid-{ts}")),
        );
        assert_eq!(st(addr, "PROPFIND", path, &h, PROPFIND).await, 401);
    }
    // a signature is bound to its path and method
    let h = sign_headers(
        "GET",
        "/dav/calendars/alice/tasks/a.ics",
        &brain("alice"),
        None,
        None,
    );
    assert_eq!(
        st(addr, "GET", "/dav/calendars/alice/tasks/b.ics", &h, b"").await,
        401
    );
    assert_eq!(
        st(addr, "DELETE", "/dav/calendars/alice/tasks/a.ics", &h, b"").await,
        401
    );
    // a tampered actor
    let mut t = sign_headers(
        "GET",
        "/dav/calendars/alice/tasks/a.ics",
        &brain("alice"),
        None,
        None,
    );
    for (k, v) in t.iter_mut() {
        if k == "X-ERI-Actor" {
            v.push('A');
        }
    }
    assert_eq!(
        st(addr, "GET", "/dav/calendars/alice/tasks/a.ics", &t, b"").await,
        401
    );
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn it_is_off_unless_a_range_and_a_secret_say_so() {
    need_pg!();
    let (db, store, _addr) = world().await;
    let path = "/dav/calendars/alice/tasks/";
    for (allow, actor) in [
        (vec![], true),
        (vec!["127.0.0.0/8"], false),
        (vec!["192.0.2.0/24"], true),
    ] {
        let a = serve(store.clone(), &allow, actor).await;
        assert_eq!(
            st(a, "PROPFIND", path, &brain("alice"), PROPFIND).await,
            401,
            "{allow:?} {actor}"
        );
    }
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_person_who_is_not_provisioned_is_refused_plainly() {
    need_pg!();
    let (db, _store, addr) = world().await;
    let (s, h, _) = raw_http(
        addr,
        "PROPFIND",
        "/dav/calendars/carol/",
        &[brain("carol"), hs(&[("Depth", "1")])].concat(),
        PROPFIND,
    )
    .await;
    assert_eq!(s, 403);
    assert!(
        h.iter()
            .any(|(k, v)| k == "x-error-code" && v == "pim.person_not_provisioned")
    );
    // the same request for a provisioned person is a normal answer
    assert_eq!(
        st(
            addr,
            "PROPFIND",
            "/dav/calendars/bob/",
            &[brain("bob"), hs(&[("Depth", "1")])].concat(),
            PROPFIND
        )
        .await,
        207
    );
    db.drop().await;
}

// SPDX-License-Identifier: MPL-2.0
//! F4 over real HTTP: membership (read, write, owner), revocation that takes effect on the next request, quota with
//! concurrent writers (507 over the API and WebDAV), advisory locks that never block, and the proof that the host-ro
//! namespace never reaches the index, search, WebDAV or the journal (spec 992).

use eri_files_core::httpc;
use eri_files_core::{Actor, Base, Put, Store, StoreConfig};
use eri_files_server::config::Config;
use eri_files_server::{App, router};
use serde_json::{Value, json};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;

struct Srv {
    base: String,
    app: Arc<App>,
    store: Arc<Store>,
    dir: PathBuf,
    alice: String,
    bob: String,
    carol: String,
    admin: String,
    _rt: tokio::runtime::Runtime,
}

impl Drop for Srv {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

fn start() -> Srv {
    let dir = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join(format!(
            "erif-f4-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
    std::fs::create_dir_all(dir.join("vol")).unwrap();
    let vol = format!("main={}", dir.join("vol").display());
    let map = dir.join("identity.json");
    std::fs::write(
        &map,
        r#"{"alice@example.com":"alice","bob@example.com":"bob","carol@example.com":"carol"}"#,
    )
    .unwrap();
    let mapp = map.display().to_string();
    let cfg = Config::from_source(
        &[
            ("ERI_FILES_IDENTITY_MAP_FILE", mapp.as_str()),
            ("ERI_FILES_VOLUMES", vol.as_str()),
            ("ERI_FILES_RESERVE_MB", "0"),
        ][..],
    )
    .unwrap();
    let store = Arc::new(Store::open(cfg.volumes.clone(), StoreConfig::default()).unwrap());
    for (n, scope) in [
        ("personal-alice", "alice"),
        ("personal-bob", "bob"),
        ("personal-carol", "carol"),
    ] {
        store.add_space(n, "personal", scope, "main", None).unwrap();
    }
    let tok = |name: &str, scope: &str| {
        let t = eri_files_server::auth::new_token().unwrap();
        store.add_device(name, scope, &t).unwrap();
        t
    };
    let (alice, bob, carol, admin) = (
        tok("alice-phone", "alice"),
        tok("bob-phone", "bob"),
        tok("carol-phone", "carol"),
        tok("owner", "all"),
    );
    let app = Arc::new(App::new(store.clone(), cfg, Default::default()));
    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(4)
        .enable_all()
        .build()
        .unwrap();
    let l = rt
        .block_on(tokio::net::TcpListener::bind("127.0.0.1:0"))
        .unwrap();
    let addr = l.local_addr().unwrap();
    let a2 = app.clone();
    rt.spawn(async move {
        let _ = axum::serve(l, router(a2, true)).await;
    });
    Srv {
        base: format!("http://{addr}"),
        app,
        store,
        dir,
        alice,
        bob,
        carol,
        admin,
        _rt: rt,
    }
}

fn call(s: &Srv, tok: &str, method: &str, path: &str, body: &[u8]) -> httpc::Resp {
    let auth = format!("Bearer {tok}");
    httpc::request(
        method,
        &format!("{}{path}", s.base),
        &[
            ("Authorization", &auth),
            ("Content-Type", "application/json"),
        ],
        body,
        Duration::from_secs(30),
        32 * 1024 * 1024,
    )
    .unwrap()
}
fn get(s: &Srv, tok: &str, path: &str) -> httpc::Resp {
    call(s, tok, "GET", path, b"")
}
fn json_of(r: &httpc::Resp) -> Value {
    serde_json::from_slice(&r.body).unwrap_or_default()
}
fn put_file(s: &Srv, space: &str, path: &str, data: &[u8]) -> [u8; 16] {
    let sp = s.store.space(space).unwrap();
    let st = s.store.stage_path(&sp);
    std::fs::write(&st, data).unwrap();
    let rel: Vec<String> = path.split('/').map(str::to_owned).collect();
    s.store
        .commit_put(&sp, &rel, &st, &Put::new(&Base::Any, &Actor::new("test")))
        .unwrap()
        .uid
}
fn uid_str(u: &[u8; 16]) -> String {
    let h = eri_files_core::model::hex(u);
    format!(
        "{}-{}-{}-{}-{}",
        &h[..8],
        &h[8..12],
        &h[12..16],
        &h[16..20],
        &h[20..]
    )
}
fn member(s: &Srv, who: &str, space: &str, member: &str, role: &str) -> httpc::Resp {
    call(
        s,
        who,
        "PUT",
        &format!("/v1/files/{space}/members/{member}"),
        json!({"role": role}).to_string().as_bytes(),
    )
}
fn space_names(r: &httpc::Resp) -> Vec<String> {
    json_of(r)["spaces"]
        .as_array()
        .unwrap()
        .iter()
        .map(|x| x["name"].as_str().unwrap().to_owned())
        .collect()
}
fn png() -> Vec<u8> {
    let img = image::RgbImage::from_pixel(32, 32, image::Rgb([7, 8, 9]));
    let mut out = std::io::Cursor::new(Vec::new());
    img.write_to(&mut out, image::ImageFormat::Png).unwrap();
    out.into_inner()
}

// ---- membership --------------------------------------------------------------------------------------------

#[test]
fn a_member_reads_or_writes_according_to_the_role_and_never_manages() {
    let s = start();
    let uid = put_file(&s, "personal-alice", "plan.txt", b"the plan");
    let item = format!("/v1/files/personal-alice/items/{}", uid_str(&uid));
    // nobody else sees it
    assert_eq!(
        space_names(&get(&s, &s.bob, "/v1/files/spaces")),
        ["personal-bob"]
    );
    assert_eq!(get(&s, &s.bob, &item).status, 404);
    assert!(matches!(
        get(&s, &s.bob, "/dav/personal-alice/plan.txt").status,
        403 | 404
    ));
    // alice shares read-only
    assert_eq!(
        member(&s, &s.alice, "personal-alice", "bob", "read").status,
        200
    );
    let sp = json_of(&get(&s, &s.bob, "/v1/files/spaces"));
    let mine = sp["spaces"]
        .as_array()
        .unwrap()
        .iter()
        .find(|x| x["name"] == "personal-alice")
        .unwrap()
        .clone();
    assert_eq!(
        (
            mine["role"].as_str(),
            mine["writable"].as_bool(),
            mine["manage"].as_bool()
        ),
        (Some("read"), Some(false), Some(false))
    );
    assert_eq!(get(&s, &s.bob, &item).status, 200);
    assert_eq!(
        get(&s, &s.bob, &format!("{item}/content")).body,
        b"the plan"
    );
    assert_eq!(get(&s, &s.bob, "/v1/files/search?q=plan").status, 200);
    assert!(
        get(&s, &s.bob, "/v1/files/search?q=plan")
            .text()
            .contains("plan.txt")
    );
    assert_eq!(
        get(&s, &s.bob, "/dav/personal-alice/plan.txt").body,
        b"the plan"
    );
    // read-only: no write through the API or WebDAV
    assert_eq!(
        call(
            &s,
            &s.bob,
            "PUT",
            "/v1/files/personal-alice/content?path=bob.txt",
            b"x"
        )
        .status,
        403
    );
    assert_eq!(
        call(&s, &s.bob, "PUT", "/dav/personal-alice/bob.txt", b"x").status,
        403
    );
    assert_eq!(
        call(&s, &s.bob, "DELETE", "/dav/personal-alice/plan.txt", b"").status,
        403
    );
    // a member cannot see or change who else has access
    assert_eq!(
        get(&s, &s.bob, "/v1/files/personal-alice/members").status,
        403
    );
    assert_eq!(
        member(&s, &s.bob, "personal-alice", "carol", "read").status,
        403
    );
    // upgrade to write: now he writes, still without managing
    assert_eq!(
        member(&s, &s.alice, "personal-alice", "bob", "write").status,
        200
    );
    assert!(matches!(
        call(
            &s,
            &s.bob,
            "PUT",
            "/v1/files/personal-alice/content?path=bob.txt",
            b"hello"
        )
        .status,
        200 | 201
    ));
    assert!(matches!(
        call(&s, &s.bob, "PUT", "/dav/personal-alice/bob2.txt", b"hello").status,
        200 | 201 | 204
    ));
    assert_eq!(
        member(&s, &s.bob, "personal-alice", "carol", "read").status,
        403
    );
    assert_eq!(
        call(
            &s,
            &s.bob,
            "DELETE",
            "/v1/files/personal-alice/members/bob",
            b""
        )
        .status,
        403
    );
    // the owner sees the list; carol still sees nothing
    let l = json_of(&get(&s, &s.alice, "/v1/files/personal-alice/members"));
    assert_eq!(
        (
            l["owner"].as_str(),
            l["members"][0]["member"].as_str(),
            l["members"][0]["role"].as_str()
        ),
        (Some("alice"), Some("bob"), Some("write"))
    );
    assert_eq!(get(&s, &s.carol, &item).status, 404);
    // nonsense
    assert_eq!(
        member(&s, &s.alice, "personal-alice", "alice", "read").status,
        400
    );
    assert_eq!(
        member(&s, &s.alice, "personal-alice", "all", "read").status,
        400
    );
    assert_eq!(
        member(&s, &s.alice, "personal-alice", "bob", "root").status,
        400
    );
}

#[test]
fn removing_a_member_ends_access_on_the_very_next_request_on_every_path() {
    let s = start();
    let uid = put_file(&s, "personal-alice", "plan.txt", b"the plan");
    let png_uid = put_file(&s, "personal-alice", "pic.png", &png());
    let item = format!("/v1/files/personal-alice/items/{}", uid_str(&uid));
    let thumb = format!("/v1/files/personal-alice/items/{}/thumb", uid_str(&png_uid));
    assert_eq!(
        member(&s, &s.alice, "personal-alice", "bob", "write").status,
        200
    );
    // everything works, and bob warms the caches (thumbnail, listing)
    assert_eq!(get(&s, &s.bob, &item).status, 200);
    assert_eq!(get(&s, &s.bob, &thumb).status, 200);
    assert_eq!(get(&s, &s.bob, "/v1/files/personal-alice/tree").status, 200);
    assert!(
        get(&s, &s.bob, "/v1/files/search?q=pic")
            .text()
            .contains("pic.png")
    );
    assert!(matches!(
        call(&s, &s.bob, "PROPFIND", "/dav/personal-alice/", b"").status,
        207
    ));
    // revoke: no waiting, no sleeping
    assert_eq!(
        call(
            &s,
            &s.alice,
            "DELETE",
            "/v1/files/personal-alice/members/bob",
            b""
        )
        .status,
        204
    );
    assert_eq!(
        space_names(&get(&s, &s.bob, "/v1/files/spaces")),
        ["personal-bob"]
    );
    for p in [
        item.clone(),
        format!("{item}/content"),
        thumb.clone(),
        format!("{item}/preview"),
        "/v1/files/personal-alice/tree".to_owned(),
        "/v1/files/personal-alice/changes".to_owned(),
        "/v1/files/personal-alice/trash".to_owned(),
        "/v1/files/personal-alice/search?q=pic".to_owned(),
    ] {
        assert_eq!(get(&s, &s.bob, &p).status, 404, "{p}");
    }
    assert!(
        !get(&s, &s.bob, "/v1/files/search?q=pic")
            .text()
            .contains("pic.png")
    );
    assert_eq!(
        call(
            &s,
            &s.bob,
            "PUT",
            "/v1/files/personal-alice/content?path=late.txt",
            b"x"
        )
        .status,
        404
    );
    let dav = call(&s, &s.bob, "PROPFIND", "/dav/personal-alice/", b"");
    assert!(matches!(dav.status, 403 | 404), "{}", dav.status);
    assert!(matches!(
        get(&s, &s.bob, "/dav/personal-alice/plan.txt").status,
        403 | 404
    ));
    // an upload opened while he was a member cannot be committed after
    assert_eq!(
        member(&s, &s.alice, "personal-alice", "bob", "write").status,
        200
    );
    let up = call(
        &s,
        &s.bob,
        "POST",
        "/v1/files/personal-alice/uploads",
        json!({"path": "big.bin", "size": 3}).to_string().as_bytes(),
    );
    assert!(
        matches!(up.status, 200 | 201),
        "{} {}",
        up.status,
        up.text()
    );
    let id = json_of(&up)["id"].as_str().unwrap_or("").to_owned();
    assert!(!id.is_empty(), "{}", up.text());
    assert_eq!(
        call(
            &s,
            &s.alice,
            "DELETE",
            "/v1/files/personal-alice/members/bob",
            b""
        )
        .status,
        204
    );
    let r = call(
        &s,
        &s.bob,
        "POST",
        &format!("/v1/files/personal-alice/uploads/{id}/commit"),
        b"{}",
    );
    assert_eq!(r.status, 404);
    assert!(
        s.store
            .lookup(
                s.store.space("personal-alice").unwrap().id,
                &["late.txt".to_owned()]
            )
            .unwrap()
            .is_none()
    );
}

#[test]
fn every_route_of_a_space_answers_not_found_to_somebody_with_no_access() {
    let s = start();
    let uid = put_file(&s, "personal-alice", "plan.txt", b"the plan");
    let png_uid = put_file(&s, "personal-alice", "pic.png", &png());
    let (u, pu) = (uid_str(&uid), uid_str(&png_uid));
    let sp = "/v1/files/personal-alice";
    let gets = [
        format!("{sp}/changes"),
        format!("{sp}/items/{u}"),
        format!("{sp}/items/{u}/content"),
        format!("{sp}/items/{u}/versions"),
        format!("{sp}/items/{pu}/thumb"),
        format!("{sp}/items/{pu}/preview"),
        format!("{sp}/content?path=plan.txt"),
        format!("{sp}/trash"),
        format!("{sp}/docs"),
        format!("{sp}/deadlines"),
        format!("{sp}/anomalies"),
        format!("{sp}/search?q=plan"),
        format!("{sp}/tree"),
        format!("{sp}/members"),
        format!("{sp}/locks"),
        format!("{sp}/locks?item={u}"),
    ];
    // warm every cache as the owner first
    for p in &gets {
        let r = get(&s, &s.alice, p);
        assert!(
            r.status == 200 || r.status == 403,
            "owner {p}: {}",
            r.status
        );
    }
    for p in &gets {
        for who in [&s.bob, &s.carol] {
            assert_eq!(get(&s, who, p).status, 404, "GET {p}");
        }
    }
    let writes = [
        ("POST", format!("{sp}/ops"), "{}"),
        ("POST", format!("{sp}/uploads"), "{}"),
        ("POST", format!("{sp}/scan"), "{}"),
        ("POST", format!("{sp}/reconcile"), "{}"),
        ("POST", format!("{sp}/locks"), "{}"),
        ("PUT", format!("{sp}/content?path=x"), "x"),
        ("PUT", format!("{sp}/members/carol"), r#"{"role":"read"}"#),
        ("DELETE", format!("{sp}/members/bob"), ""),
        ("POST", format!("{sp}/trash/1/restore"), ""),
        ("PATCH", format!("{sp}/docs/{u}"), "{}"),
    ];
    for (m, p, b) in &writes {
        let r = call(&s, &s.bob, m, p, b.as_bytes());
        assert_eq!(r.status, 404, "{m} {p}: {}", r.text());
    }
    // the all-scope owner and only the owner may call the revocation hook
    assert_eq!(
        call(
            &s,
            &s.alice,
            "POST",
            "/v1/files/auth/invalidate",
            br#"{"all":true}"#
        )
        .status,
        403
    );
    assert_eq!(
        call(
            &s,
            &s.admin,
            "POST",
            "/v1/files/auth/invalidate",
            br#"{"all":true}"#
        )
        .status,
        200
    );
    assert_eq!(
        call(
            &s,
            &s.admin,
            "POST",
            "/v1/files/auth/invalidate",
            br#"{"token_sha256":"zz"}"#
        )
        .status,
        400
    );
}

// ---- quota ---------------------------------------------------------------------------------------------------

#[test]
fn concurrent_uploads_over_the_api_and_webdav_stop_at_the_quota_with_507() {
    let s = start();
    s.store.set_quota("personal-alice", Some(1000)).unwrap();
    let base = s.base.clone();
    let tok = s.alice.clone();
    let hs: Vec<_> = (0..20)
        .map(|i| {
            let (base, tok) = (base.clone(), tok.clone());
            std::thread::spawn(move || {
                let (path, method) = if i % 2 == 0 {
                    (
                        format!("/v1/files/personal-alice/content?path=api{i}"),
                        "PUT",
                    )
                } else {
                    (format!("/dav/personal-alice/dav{i}"), "PUT")
                };
                httpc::request(
                    method,
                    &format!("{base}{path}"),
                    &[("Authorization", &format!("Bearer {tok}"))],
                    &[b'x'; 100],
                    Duration::from_secs(30),
                    1 << 20,
                )
                .unwrap()
            })
        })
        .collect();
    let rs: Vec<httpc::Resp> = hs.into_iter().map(|h| h.join().unwrap()).collect();
    let ok = rs
        .iter()
        .filter(|r| matches!(r.status, 200 | 201 | 204))
        .count();
    let over: Vec<&httpc::Resp> = rs.iter().filter(|r| r.status == 507).collect();
    assert_eq!(
        ok,
        10,
        "{:?}",
        rs.iter().map(|r| r.status).collect::<Vec<_>>()
    );
    assert_eq!(over.len(), 10);
    let sp = s.store.space("personal-alice").unwrap();
    assert_eq!(s.store.usage(sp.id).unwrap(), 1000);
    assert_eq!(
        std::fs::read_dir(s.dir.join("vol/spaces/personal-alice"))
            .unwrap()
            .count(),
        10,
        "refused uploads left nothing behind"
    );
    // the API's 507 says why and by how much
    let r = call(
        &s,
        &s.alice,
        "PUT",
        "/v1/files/personal-alice/content?path=one-more",
        &[b'x'; 100],
    );
    assert_eq!(r.status, 507);
    let e = &json_of(&r)["error"];
    assert_eq!(
        (
            e["code"].as_str(),
            e["used_bytes"].as_u64(),
            e["quota_bytes"].as_u64(),
            e["incoming_bytes"].as_u64()
        ),
        (Some("quota"), Some(1000), Some(1000), Some(100))
    );
    // an upload that declares too much is refused when it is OPENED
    let r = call(
        &s,
        &s.alice,
        "POST",
        "/v1/files/personal-alice/uploads",
        json!({"path": "huge.bin", "size": 5000})
            .to_string()
            .as_bytes(),
    );
    assert_eq!(r.status, 507, "{}", r.text());
    // the shared space of a member counts against the OWNER's quota, whoever writes
    assert_eq!(
        member(&s, &s.alice, "personal-alice", "bob", "write").status,
        200
    );
    assert_eq!(
        call(
            &s,
            &s.bob,
            "PUT",
            "/v1/files/personal-alice/content?path=bobs",
            &[b'x'; 100]
        )
        .status,
        507
    );
    // deleting moves bytes to the trash (still counted), replacing counts the old size as freed
    // (which of the twenty got in is a race: delete one that did)
    let kept = std::fs::read_dir(s.dir.join("vol/spaces/personal-alice"))
        .unwrap()
        .next()
        .unwrap()
        .unwrap()
        .file_name()
        .into_string()
        .unwrap();
    assert_eq!(
        call(
            &s,
            &s.alice,
            "DELETE",
            &format!("/dav/personal-alice/{kept}"),
            b""
        )
        .status,
        204
    );
    // ... but a deleted file sits in the trash, and the trash counts: the room comes back when the trash is emptied
    assert_eq!(
        call(
            &s,
            &s.bob,
            "PUT",
            "/v1/files/personal-alice/content?path=bobs",
            &[b'x'; 100]
        )
        .status,
        507
    );
    assert_eq!(
        call(
            &s,
            &s.alice,
            "DELETE",
            "/v1/files/personal-alice/trash",
            b""
        )
        .status,
        200
    );
    assert!(matches!(
        call(
            &s,
            &s.bob,
            "PUT",
            "/v1/files/personal-alice/content?path=bobs",
            &[b'x'; 100]
        )
        .status,
        200 | 201
    ));
    assert!(matches!(
        call(
            &s,
            &s.alice,
            "PUT",
            "/dav/personal-alice/bobs",
            &[b'z'; 100]
        )
        .status,
        200 | 201 | 204
    ));
}

// ---- locks ------------------------------------------------------------------------------------------------------

#[test]
fn a_lock_is_advice_one_holder_visible_and_never_blocks_a_write() {
    let s = start();
    let uid = put_file(&s, "personal-alice", "report.txt", b"v1");
    let u = uid_str(&uid);
    assert_eq!(
        member(&s, &s.alice, "personal-alice", "bob", "write").status,
        200
    );
    assert_eq!(
        member(&s, &s.alice, "personal-alice", "carol", "read").status,
        200
    );
    let take = |who: &str| {
        call(
            &s,
            who,
            "POST",
            "/v1/files/personal-alice/locks",
            json!({"item": u, "ttl_s": 600}).to_string().as_bytes(),
        )
    };
    let l = take(&s.alice);
    assert_eq!(l.status, 200, "{}", l.text());
    let token = json_of(&l)["token"].as_str().unwrap().to_owned();
    // a second person is told who holds it
    let r = take(&s.bob);
    assert_eq!(r.status, 409);
    assert_eq!(json_of(&r)["error"]["code"], "locked");
    assert!(json_of(&r)["error"]["lock"]["owner"].is_string());
    assert!(
        json_of(&r)["error"]["lock"].get("token").is_none(),
        "the token never leaves the holder"
    );
    // read-only members cannot lock
    assert_eq!(take(&s.carol).status, 403);
    // everyone with read sees it, without the token
    let list = get(
        &s,
        &s.carol,
        &format!("/v1/files/personal-alice/locks?item={u}"),
    );
    assert_eq!(json_of(&list)["locks"].as_array().unwrap().len(), 1);
    assert!(!list.text().contains(&token));
    let item = json_of(&get(
        &s,
        &s.carol,
        &format!("/v1/files/personal-alice/items/{u}"),
    ));
    assert_eq!(
        item["locked_by"]["owner"],
        json_of(&r)["error"]["lock"]["owner"]
    );
    // THE point: the lock does not stop bob writing, over the API or WebDAV, nor alice's own delete
    assert!(matches!(
        call(
            &s,
            &s.bob,
            "PUT",
            "/v1/files/personal-alice/content?path=report.txt",
            b"v2 by bob"
        )
        .status,
        200 | 201
    ));
    assert!(matches!(
        call(
            &s,
            &s.bob,
            "PUT",
            "/dav/personal-alice/report.txt",
            b"v3 by bob"
        )
        .status,
        200 | 201 | 204
    ));
    assert_eq!(
        get(&s, &s.alice, "/dav/personal-alice/report.txt").body,
        b"v3 by bob"
    );
    // refresh and release (by the holder's token)
    let rf = call(
        &s,
        &s.alice,
        "PUT",
        &format!("/v1/files/personal-alice/locks/{token}"),
        br#"{"ttl_s":1200}"#,
    );
    assert_eq!(rf.status, 200);
    assert_eq!(
        call(
            &s,
            &s.alice,
            "DELETE",
            &format!("/v1/files/personal-alice/locks/{token}"),
            b""
        )
        .status,
        204
    );
    assert_eq!(
        call(
            &s,
            &s.alice,
            "DELETE",
            &format!("/v1/files/personal-alice/locks/{token}"),
            b""
        )
        .status,
        404
    );
    assert_eq!(take(&s.bob).status, 200);
    // a folder cannot be locked, nor an id of another space
    let dir = s
        .store
        .commit_mkdir(
            &s.store.space("personal-alice").unwrap(),
            &["D".to_owned()],
            &Actor::new("t"),
        )
        .unwrap();
    let r = call(
        &s,
        &s.alice,
        "POST",
        "/v1/files/personal-alice/locks",
        json!({"item": uid_str(&dir.uid)}).to_string().as_bytes(),
    );
    assert_eq!(r.status, 404);
}

// ---- host-ro never reaches Files ----------------------------------------------------------------------------------

#[test]
fn nothing_browsed_through_host_ro_reaches_the_index_search_dav_or_the_journal() {
    use eri_files_hostro::api::{Hostro, router as ro_router};
    use eri_files_hostro::authn::{self, Gate};
    use eri_files_hostro::policy::Policy;
    let s = start();
    // a "server" tree with names no Files user ever created
    let host = s.dir.join("hostside");
    for d in ["cache/share/zq9xv-folder", "cache/Docs"] {
        std::fs::create_dir_all(host.join(d)).unwrap();
    }
    std::fs::write(
        host.join("cache/share/zq9xv-folder/zq9xv-secret-name.txt"),
        "zq9xv content",
    )
    .unwrap();
    std::fs::write(host.join("cache/Docs/zq9xv-readable.txt"), "zq9xv readable").unwrap();
    let pol = Policy::parse(&format!(
        r#"{{"version":1,"require_readonly":false,"allow_root":true,"roots":[{{"name":"cache","kind":"cache","path":"{}"}}],"rules":[{{"root":"*","path":"Docs","mode":"content"}}]}}"#,
        host.join("cache").display()
    ))
    .unwrap();
    let secret = b"0123456789abcdef0123456789abcdef".to_vec();
    let gate = Gate::new(
        authn::sha256(b"owner"),
        secret.clone(),
        Duration::from_secs(900),
    );
    let ro = Arc::new(Hostro::new(pol, gate, s.dir.join("audit.jsonl")).unwrap());
    let l = s
        ._rt
        .block_on(tokio::net::TcpListener::bind("127.0.0.1:0"))
        .unwrap();
    let ro_addr = l.local_addr().unwrap();
    let r2 = ro_router(ro.clone());
    s._rt.spawn(async move {
        let _ = axum::serve(
            l,
            r2.into_make_service_with_connect_info::<std::net::SocketAddr>(),
        )
        .await;
    });
    // browse, read and size through the helper
    let counter = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_secs()
        / 30;
    let code = format!("{:06}", authn::totp_at(&secret, counter));
    let h = |m: &str, p: &str, extra: &[(&str, &str)], b: &[u8]| {
        let mut hs = vec![("Authorization", "Bearer owner")];
        hs.extend_from_slice(extra);
        httpc::request(
            m,
            &format!("http://{ro_addr}{p}"),
            &hs,
            b,
            Duration::from_secs(10),
            1 << 20,
        )
        .unwrap()
    };
    let sess = json_of(&h(
        "POST",
        "/v1/ro/session",
        &[],
        json!({"code": code}).to_string().as_bytes(),
    ))["session"]
        .as_str()
        .unwrap()
        .to_owned();
    let x = [("X-Ro-Session", sess.as_str())];
    assert_eq!(
        h(
            "GET",
            "/v1/ro/list?root=cache&path=share/zq9xv-folder",
            &x,
            b""
        )
        .status,
        200
    );
    assert!(
        h(
            "GET",
            "/v1/ro/read?root=cache&path=Docs/zq9xv-readable.txt",
            &x,
            b""
        )
        .text()
        .contains("zq9xv readable")
    );
    assert_eq!(
        h("POST", "/v1/ro/size?root=cache&path=share", &x, b"").status,
        202
    );
    std::thread::sleep(Duration::from_millis(200));
    // Files: nothing of it, anywhere
    assert!(
        !get(&s, &s.admin, "/v1/files/search?q=zq9xv")
            .text()
            .contains("zq9xv")
    );
    assert_eq!(
        json_of(&get(&s, &s.admin, "/v1/files/search?q=zq9xv"))["items"]
            .as_array()
            .unwrap()
            .len(),
        0
    );
    assert!(
        !get(&s, &s.admin, "/v1/files/spaces")
            .text()
            .contains("hostside")
    );
    for sp in ["personal-alice", "personal-bob", "personal-carol"] {
        let ch = json_of(&get(&s, &s.admin, &format!("/v1/files/{sp}/changes")));
        assert_eq!(ch["changes"].as_array().unwrap().len(), 0, "{sp}");
    }
    let dav = call(&s, &s.admin, "PROPFIND", "/dav/", b"");
    assert!(!dav.text().contains("hostside") && !dav.text().contains("zq9xv"));
    for p in [
        "/dav/cache/share",
        "/dav/hostside",
        "/remote.php/dav/files/admin/zq9xv-folder",
    ] {
        assert!(
            matches!(call(&s, &s.admin, "GET", p, b"").status, 403 | 404),
            "{p}"
        );
    }
    // the periodic scan of every space sees only the spaces' own trees
    for sp in s.store.spaces() {
        let _ = s
            .store
            .scan_space(&sp, &eri_files_core::scan::ScanOpts::default());
    }
    // the database has no row that names it, in any table that holds a name or a path
    let n: i64 = s
        .store
        .read(|c| {
            let mut total = 0_i64;
            for (t, col) in [
                ("item", "name"),
                ("item", "search_key"),
                ("doc_identity", "href"),
                ("journal", "name"),
                ("trash", "orig_path"),
                ("anomaly", "path"),
                ("pending", "p1"),
                ("version", "rel"),
            ] {
                total += c.query_row(
                    &format!("SELECT count(*) FROM {t} WHERE {col} LIKE '%zq9xv%'"),
                    [],
                    |r| r.get::<_, i64>(0),
                )?;
            }
            Ok(total)
        })
        .unwrap();
    assert_eq!(n, 0);
    // and the Files router has no door to the helper
    for p in [
        "/v1/ro/list?root=cache",
        "/host-ro-api/v1/ro/roots",
        "/v1/ro/session",
    ] {
        assert!(
            matches!(call(&s, &s.admin, "GET", p, b"").status, 404 | 405),
            "{p}"
        );
    }
    let _ = &s.app;
}

#[test]
fn two_web_users_are_two_lock_holders_even_though_the_identity_header_gives_them_one_credential_name()
 {
    let s = start();
    let uid = put_file(&s, "personal-alice", "shared.txt", b"v1");
    let u = uid_str(&uid);
    assert_eq!(
        member(&s, &s.alice, "personal-alice", "bob", "write").status,
        200
    );
    let by = |who: &str, m: &str, p: &str, b: &[u8]| {
        httpc::request(
            m,
            &format!("{}{p}", s.base),
            &[("X-Eri-User", who), ("Content-Type", "application/json")],
            b,
            Duration::from_secs(30),
            1 << 20,
        )
        .unwrap()
    };
    let body = json!({"item": u, "ttl_s": 600}).to_string();
    let a = by(
        "alice@example.com",
        "POST",
        "/v1/files/personal-alice/locks",
        body.as_bytes(),
    );
    assert_eq!(a.status, 200, "{}", a.text());
    // Bob, through the very same kind of credential, is another person: 409, not a quiet refresh of Alice's lock
    let b = by(
        "bob@example.com",
        "POST",
        "/v1/files/personal-alice/locks",
        body.as_bytes(),
    );
    assert_eq!(b.status, 409, "{}", b.text());
    assert_eq!(json_of(&b)["error"]["lock"]["owner"], "alice");
    // Alice asking again is a refresh with the same token
    let a2 = by(
        "alice@example.com",
        "POST",
        "/v1/files/personal-alice/locks",
        body.as_bytes(),
    );
    assert_eq!(json_of(&a2)["token"], json_of(&a)["token"]);
    // the same person on a device token is the same holder (the subject is the person, not the credential)
    let dev = call(
        &s,
        &s.alice,
        "POST",
        "/v1/files/personal-alice/locks",
        body.as_bytes(),
    );
    assert_eq!(json_of(&dev)["token"], json_of(&a)["token"]);
    // and a grant is attributed to the person
    let l = json_of(&by(
        "alice@example.com",
        "GET",
        "/v1/files/personal-alice/members",
        b"",
    ));
    assert_eq!(l["members"][0]["granted_by"], "alice");
}

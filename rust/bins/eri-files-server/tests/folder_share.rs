// SPDX-License-Identifier: MPL-2.0
//! Folder sharing over real HTTP (docs/dev/eri-files-folder-sharing.md): a person with ONE folder of somebody else's space sees that
//! subtree and nothing else, writes only where a grant says so, and loses everything on the next request when the grant goes.
//!
//! The grants are written straight into the store here: the routes that manage them are tested with the routes themselves.

use eri_files_core::httpc;
use eri_files_core::members::Role;
use eri_files_core::{Actor, Base, Put, Store, StoreConfig};
use eri_files_server::config::Config;
use eri_files_server::{App, router};
use serde_json::{Value, json};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;

struct Srv {
    base: String,
    store: Arc<Store>,
    dir: PathBuf,
    alice: String,
    bob: String,
    carol: String,
    _rt: tokio::runtime::Runtime,
}

impl Drop for Srv {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

fn start(sharing: bool) -> Srv {
    let dir = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join(format!(
            "erif-fs-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
    std::fs::create_dir_all(dir.join("vol")).unwrap();
    let vol = format!("main={}", dir.join("vol").display());
    let mut env = vec![
        ("ERI_FILES_VOLUMES", vol.as_str()),
        ("ERI_FILES_RESERVE_MB", "0"),
    ];
    if sharing {
        env.push(("ERI_FILES_FOLDER_SHARING", "1"));
    }
    let cfg = Config::from_source(&env[..]).unwrap();
    let store = Arc::new(Store::open(cfg.volumes.clone(), StoreConfig::default()).unwrap());
    for (n, scope) in [("personal-alice", "alice"), ("personal-bob", "bob")] {
        store.add_space(n, "personal", scope, "main", None).unwrap();
    }
    let tok = |name: &str, scope: &str| {
        let t = eri_files_server::auth::new_token().unwrap();
        store.add_device(name, scope, &t).unwrap();
        t
    };
    let (alice, bob, carol) = (
        tok("alice-phone", "alice"),
        tok("bob-phone", "bob"),
        tok("carol-phone", "carol"),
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
        store,
        dir,
        alice,
        bob,
        carol,
        _rt: rt,
    }
}

fn call_h(
    s: &Srv,
    tok: &str,
    method: &str,
    path: &str,
    body: &[u8],
    extra: &[(&str, &str)],
) -> httpc::Resp {
    let auth = format!("Bearer {tok}");
    let mut h = vec![
        ("Authorization", auth.as_str()),
        ("Content-Type", "application/json"),
    ];
    h.extend_from_slice(extra);
    httpc::request(
        method,
        &format!("{}{path}", s.base),
        &h,
        body,
        Duration::from_secs(30),
        32 * 1024 * 1024,
    )
    .unwrap()
}
fn call(s: &Srv, tok: &str, method: &str, path: &str, body: &[u8]) -> httpc::Resp {
    call_h(s, tok, method, path, body, &[])
}
fn get(s: &Srv, tok: &str, path: &str) -> httpc::Resp {
    call(s, tok, "GET", path, b"")
}
fn json_of(r: &httpc::Resp) -> Value {
    serde_json::from_slice(&r.body).unwrap_or_default()
}
fn rel(p: &str) -> Vec<String> {
    p.split('/')
        .filter(|c| !c.is_empty())
        .map(str::to_owned)
        .collect()
}
fn put_file(s: &Srv, path: &str, data: &[u8]) -> [u8; 16] {
    let sp = s.store.space("personal-alice").unwrap();
    let st = s.store.stage_path(&sp);
    std::fs::write(&st, data).unwrap();
    s.store
        .commit_put(
            &sp,
            &rel(path),
            &st,
            &Put::new(&Base::Any, &Actor::new("test")),
        )
        .unwrap()
        .uid
}
fn mkdir(s: &Srv, path: &str) -> [u8; 16] {
    let sp = s.store.space("personal-alice").unwrap();
    s.store
        .commit_mkdir(&sp, &rel(path), &Actor::new("test"))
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
fn grant(s: &Srv, folder: &[u8; 16], who: &str, role: Role) {
    let sp = s.store.space("personal-alice").unwrap();
    s.store
        .set_folder_member(sp.id, "alice", folder, who, role, "alice")
        .unwrap();
}
fn ungrant(s: &Srv, folder: &[u8; 16], who: &str) {
    let sp = s.store.space("personal-alice").unwrap();
    assert!(s.store.remove_folder_member(sp.id, folder, who).unwrap());
}
fn png() -> Vec<u8> {
    let img = image::RgbImage::from_pixel(32, 32, image::Rgb([7, 8, 9]));
    let mut out = std::io::Cursor::new(Vec::new());
    img.write_to(&mut out, image::ImageFormat::Png).unwrap();
    out.into_inner()
}

const SP: &str = "/v1/files/personal-alice";

/// alice's space: `Pics` (shared read with bob), `Work` (nobody's), `Shared` (bob writes).
struct World {
    pics: [u8; 16],
    work: [u8; 16],
    shared: [u8; 16],
    trip_png: [u8; 16],
    note: [u8; 16],
    secret: [u8; 16],
    plan: [u8; 16],
    doc: [u8; 16],
}

fn world(s: &Srv) -> World {
    let pics = mkdir(s, "Pics");
    mkdir(s, "Pics/trip");
    let trip_png = put_file(s, "Pics/trip/a.png", &png());
    let note = put_file(s, "Pics/b.txt", b"hello from pics");
    let work = mkdir(s, "Work");
    let secret = put_file(s, "Work/secret.txt", b"top secret");
    mkdir(s, "Work/plan");
    let plan = put_file(s, "Work/plan/x.txt", b"the plan");
    let shared = mkdir(s, "Shared");
    let doc = put_file(s, "Shared/doc.txt", b"shared doc");
    grant(s, &pics, "bob", Role::Read);
    grant(s, &shared, "bob", Role::Write);
    World {
        pics,
        work,
        shared,
        trip_png,
        note,
        secret,
        plan,
        doc,
    }
}

fn names(v: &Value, key: &str) -> Vec<String> {
    v[key]
        .as_array()
        .map(|a| {
            a.iter()
                .filter_map(|x| x["name"].as_str().map(str::to_owned))
                .collect()
        })
        .unwrap_or_default()
}

#[test]
fn a_person_with_one_folder_sees_that_subtree_and_nothing_around_it() {
    let s = start(true);
    let w = world(&s);
    let (pics, work) = (uid_str(&w.pics), uid_str(&w.work));
    // the space list: the folders, and nothing about the space as a whole
    let r = get(&s, &s.bob, "/v1/files/spaces");
    let sps = json_of(&r)["spaces"].as_array().unwrap().clone();
    let e = sps.iter().find(|x| x["name"] == "personal-alice").unwrap();
    assert_eq!(e["role"], "folder");
    assert!(e["root"].is_null());
    for k in [
        "used_bytes",
        "head",
        "epoch",
        "quota_bytes",
        "versions_bytes",
    ] {
        assert!(e.get(k).is_none(), "{k} of the whole space leaked: {e}");
    }
    let roots = e["shared_roots"].as_array().unwrap();
    assert!(roots.contains(&json!(pics)) && roots.contains(&json!(uid_str(&w.shared))));
    // browsing: inside works, the space root, the parent and a sibling folder are not even there
    let r = get(&s, &s.bob, &format!("{SP}/tree?parent={pics}"));
    assert_eq!(r.status, 200);
    let t = json_of(&r);
    assert_eq!(names(&t, "items"), vec!["b.txt", "trip"]);
    assert_eq!(t["items"][0]["parent"], json!(pics));
    for p in [work.clone(), uid_str(&[9; 16])] {
        assert_eq!(
            get(&s, &s.bob, &format!("{SP}/tree?parent={p}")).status,
            404
        );
    }
    assert_eq!(
        get(&s, &s.bob, &format!("{SP}/tree")).status,
        404,
        "the space root is not listable"
    );
    // the granted folder has no parent, and a path relative to it
    let g = json_of(&get(&s, &s.bob, &format!("{SP}/items/{pics}")));
    assert!(g["parent"].is_null(), "{g}");
    assert_eq!(g["path"], "");
    let n = json_of(&get(
        &s,
        &s.bob,
        &format!("{SP}/items/{}", uid_str(&w.trip_png)),
    ));
    assert_eq!(n["path"], "trip/a.png");
    assert_eq!(n["root"], json!(pics));
    // an item outside answers exactly like one that does not exist
    let gone = get(&s, &s.bob, &format!("{SP}/items/{}", uid_str(&[9; 16])));
    for u in [&w.secret, &w.work, &w.plan] {
        let r = get(&s, &s.bob, &format!("{SP}/items/{}", uid_str(u)));
        assert_eq!((r.status, &r.body), (404, &gone.body), "item_get");
        for tail in ["content", "versions", "thumb", "preview"] {
            let r = get(&s, &s.bob, &format!("{SP}/items/{}/{tail}", uid_str(u)));
            assert_eq!(r.status, 404, "{tail}");
        }
    }
    // content, thumbnails and previews inside
    assert_eq!(
        get(
            &s,
            &s.bob,
            &format!("{SP}/items/{}/content", uid_str(&w.note))
        )
        .body,
        b"hello from pics"
    );
    assert_eq!(
        get(
            &s,
            &s.bob,
            &format!("{SP}/items/{}/thumb?size=128", uid_str(&w.trip_png))
        )
        .status,
        200
    );
    assert_eq!(
        get(
            &s,
            &s.bob,
            &format!("{SP}/items/{}/preview", uid_str(&w.note))
        )
        .status,
        200
    );
    // by path: relative to the granted folder, named by `root`
    assert_eq!(
        get(&s, &s.bob, &format!("{SP}/content?path=b.txt&root={pics}")).body,
        b"hello from pics"
    );
    for bad in [
        format!("{SP}/content?path=b.txt"), // no root
        format!("{SP}/content?path=../Work/secret.txt&root={pics}"), // a way out
        format!("{SP}/content?path=secret.txt&root={work}"), // a folder that is not granted
        format!("{SP}/content?path=Work/secret.txt&root={pics}"), // the space path, not relative
    ] {
        assert_eq!(get(&s, &s.bob, &bad).status, 404, "{bad}");
    }
    // search: inside only, with paths below the granted folder
    let hits = json_of(&get(&s, &s.bob, &format!("{SP}/search?q=txt")));
    let mut found = names(&hits, "items");
    found.sort();
    assert_eq!(found, vec!["b.txt".to_owned(), "doc.txt".to_owned()]);
    let all = hits.to_string();
    for outside in ["secret", "Work", "plan", "personal-bob"] {
        assert!(!all.contains(outside), "{outside} leaked in search: {all}");
    }
    let one = json_of(&get(&s, &s.bob, &format!("{SP}/search?q=a.png")));
    assert_eq!(one["items"][0]["path"], "trip/a.png");
    let across = json_of(&get(&s, &s.bob, "/v1/files/search?q=secret"));
    assert!(across["items"].as_array().unwrap().is_empty());
    // the whole-space routes stay shut: documents, deadlines, anomalies, scan, reconcile, DAV
    for p in ["docs", "deadlines", "anomalies", "members"] {
        assert_eq!(get(&s, &s.bob, &format!("{SP}/{p}")).status, 404, "{p}");
    }
    for p in ["scan", "reconcile"] {
        assert_eq!(
            call(&s, &s.bob, "POST", &format!("{SP}/{p}"), b"{}").status,
            404,
            "{p}"
        );
    }
    assert!(
        get(&s, &s.bob, "/dav/personal-alice/Pics/b.txt").status >= 400,
        "WebDAV is not part of folder sharing"
    );
    // somebody with no grant at all sees nothing, as before
    assert_eq!(
        get(&s, &s.carol, &format!("{SP}/tree?parent={pics}")).status,
        404
    );
}

#[test]
fn the_feed_of_a_folder_hides_everything_outside_and_its_cursor_is_sealed() {
    let s = start(true);
    let w = world(&s);
    let pics = uid_str(&w.pics);
    // no cursor: a start from the beginning of the journal is a resync that hands out a sealed cursor
    let r = get(&s, &s.bob, &format!("{SP}/changes"));
    assert_eq!(r.status, 410);
    let c0 = json_of(&r)["cursor"].as_str().unwrap().to_owned();
    for k in ["head", "epoch"] {
        assert!(
            json_of(&r).get(k).is_none(),
            "{k} in the resync: {}",
            String::from_utf8_lossy(&r.body)
        );
    }
    // changes outside, then one inside
    let sp = s.store.space("personal-alice").unwrap();
    let a = Actor::new("t");
    for i in 0..25 {
        let st = s.store.stage_path(&sp);
        std::fs::write(&st, format!("x{i}")).unwrap();
        s.store
            .commit_put(
                &sp,
                &rel(&format!("Work/noise{i}.txt")),
                &st,
                &Put::new(&Base::Any, &a),
            )
            .unwrap();
    }
    put_file(&s, "Pics/new.txt", b"n");
    s.store
        .commit_move(
            &sp,
            &rel("Pics/b.txt"),
            &rel("Work/moved-out.txt"),
            false,
            &Base::Any,
            &a,
        )
        .unwrap();
    let r = get(&s, &s.bob, &format!("{SP}/changes?cursor={c0}"));
    assert_eq!(r.status, 200, "{}", String::from_utf8_lossy(&r.body));
    let j = json_of(&r);
    for k in ["head", "epoch"] {
        assert!(j.get(k).is_none(), "{k} reveals the size of the journal");
    }
    let rows = j["changes"].as_array().unwrap();
    for c in rows {
        assert!(
            c.get("seq").is_none(),
            "a sequence number of the space: {c}"
        );
    }
    let shown: Vec<(String, String)> = rows
        .iter()
        .map(|c| {
            (
                c["op"].as_str().unwrap().to_owned(),
                c["name"].as_str().unwrap().to_owned(),
            )
        })
        .collect();
    assert_eq!(
        shown,
        vec![
            ("create".to_owned(), "new.txt".to_owned()),
            ("delete".to_owned(), String::new())
        ]
    );
    let text = j.to_string();
    for outside in ["noise", "Work", "moved-out", "secret"] {
        assert!(
            !text.contains(outside),
            "{outside} leaked in the feed: {text}"
        );
    }
    // two cursors for the same place differ, a forged one and one of another set of grants are a resync, a bad one too
    let c1 = j["cursor"].as_str().unwrap().to_owned();
    let again = json_of(&get(&s, &s.bob, &format!("{SP}/changes?cursor={c0}")));
    assert_ne!(again["cursor"], j["cursor"]);
    let forged = format!("{}00", &c1[..c1.len() - 2]);
    assert_eq!(
        get(&s, &s.bob, &format!("{SP}/changes?cursor={forged}")).status,
        410
    );
    assert_eq!(
        get(&s, &s.bob, &format!("{SP}/changes?cursor=12.34")).status,
        410
    );
    assert_eq!(
        get(&s, &s.bob, &format!("{SP}/changes?cursor={c1}")).status,
        200
    );
    // another person cannot use bob's cursor for a different set of grants
    ungrant(&s, &w.shared, "bob");
    assert_eq!(
        get(&s, &s.bob, &format!("{SP}/changes?cursor={c1}")).status,
        410,
        "a change of grants invalidates old cursors"
    );
    let _ = pics;
}

#[test]
fn a_write_needs_a_write_grant_and_lands_only_inside_the_folder() {
    let s = start(true);
    let w = world(&s);
    let (pics, shared) = (uid_str(&w.pics), uid_str(&w.shared));
    // read-only folder: refused, and nothing is written
    let r = call(
        &s,
        &s.bob,
        "PUT",
        &format!("{SP}/content?path=new.txt&root={pics}"),
        b"x",
    );
    assert_eq!(r.status, 403);
    let ops = |root: &str, list: Value| -> Value {
        json_of(&call(
            &s,
            &s.bob,
            "POST",
            &format!("{SP}/ops"),
            json!({"root": root, "ops": list}).to_string().as_bytes(),
        ))
    };
    let r = ops(&pics, json!([{"op":"mkdir","path":"d"}]));
    assert_eq!(r["results"][0]["status"], 403, "{r}");
    // writable folder
    let r = call(
        &s,
        &s.bob,
        "PUT",
        &format!("{SP}/content?path=new.txt&root={shared}"),
        b"hello",
    );
    assert_eq!(r.status, 200, "{}", String::from_utf8_lossy(&r.body));
    assert!(json_of(&r)["parent"] == json!(shared));
    let sp = s.store.space("personal-alice").unwrap();
    assert!(
        s.store
            .lookup(sp.id, &rel("Shared/new.txt"))
            .unwrap()
            .is_some()
    );
    let r = ops(
        &shared,
        json!([
            {"op":"mkdir","path":"sub"},
            {"op":"move","from":"new.txt","to":"sub/new.txt"},
            {"op":"delete","path":"doc.txt"},
            {"op":"move","from":"sub/new.txt","to":"../Work/escaped.txt"},
            {"op":"mkdir","path":"../Work/x"},
        ]),
    );
    let st: Vec<i64> = r["results"]
        .as_array()
        .unwrap()
        .iter()
        .map(|x| x["status"].as_i64().unwrap_or(200))
        .collect();
    assert_eq!(st[..3], [200, 200, 200], "{r}");
    assert!(
        st[3] >= 400 && st[4] >= 400,
        "a path cannot climb out of the granted folder: {r}"
    );
    assert!(
        s.store
            .lookup(sp.id, &rel("Shared/sub/new.txt"))
            .unwrap()
            .is_some()
    );
    assert!(
        s.store
            .lookup(sp.id, &rel("Work/escaped.txt"))
            .unwrap()
            .is_none()
    );
    // the granted folder itself can neither be removed nor renamed by the person it is shared with
    let r = json_of(&call(
        &s,
        &s.bob,
        "POST",
        &format!("{SP}/ops"),
        json!({"ops":[{"op":"delete","path":"Shared","root": uid_str(&w.pics)}]})
            .to_string()
            .as_bytes(),
    ));
    assert!(r["results"][0]["status"].as_i64().unwrap() >= 400, "{r}");
    // a revoked grant ends everything at the next request
    ungrant(&s, &w.shared, "bob");
    let r = call(
        &s,
        &s.bob,
        "PUT",
        &format!("{SP}/content?path=late.txt&root={shared}"),
        b"x",
    );
    assert_eq!(r.status, 404);
    assert_eq!(
        get(&s, &s.bob, &format!("{SP}/tree?parent={shared}")).status,
        404
    );
}

#[test]
fn rename_and_move_of_the_shared_folder_keep_the_share_and_an_open_upload_follows_it() {
    let s = start(true);
    let w = world(&s);
    let shared = uid_str(&w.shared);
    let sp = s.store.space("personal-alice").unwrap();
    // an upload opened before the owner renames and moves the folder
    let body = b"0123456789";
    let r = call(
        &s,
        &s.bob,
        "POST",
        &format!("{SP}/uploads"),
        json!({"path": "big.bin", "root": shared, "size": body.len()})
            .to_string()
            .as_bytes(),
    );
    assert_eq!(r.status, 201, "{}", String::from_utf8_lossy(&r.body));
    let up = json_of(&r)["id"].as_str().unwrap().to_owned();
    // the owner renames the shared folder and moves it under another one
    mkdir(&s, "Archive");
    s.store
        .commit_move(
            &sp,
            &rel("Shared"),
            &rel("Archive/Shared2"),
            false,
            &Base::Any,
            &Actor::new("t"),
        )
        .unwrap();
    let r = call_h(
        &s,
        &s.bob,
        "PATCH",
        &format!("{SP}/uploads/{up}"),
        body,
        &[
            ("Upload-Offset", "0"),
            ("Content-Type", "application/offset+octet-stream"),
        ],
    );
    assert_eq!(r.status, 204, "{}", String::from_utf8_lossy(&r.body));
    // another person with their own grant cannot touch it
    let other = mkdir(&s, "Other");
    grant(&s, &other, "carol", Role::Write);
    assert_eq!(
        call_h(
            &s,
            &s.carol,
            "HEAD",
            &format!("{SP}/uploads/{up}"),
            b"",
            &[]
        )
        .status,
        404
    );
    let r = call(
        &s,
        &s.bob,
        "POST",
        &format!("{SP}/uploads/{up}/commit"),
        b"",
    );
    assert_eq!(r.status, 200, "{}", String::from_utf8_lossy(&r.body));
    assert!(
        s.store
            .lookup(sp.id, &rel("Archive/Shared2/big.bin"))
            .unwrap()
            .is_some(),
        "the bytes went where the folder is now"
    );
    // bob still has the share, found by the same id
    assert_eq!(
        get(&s, &s.bob, &format!("{SP}/tree?parent={shared}")).status,
        200
    );
    // revocation reaches an upload that is already open
    let r = call(
        &s,
        &s.bob,
        "POST",
        &format!("{SP}/uploads"),
        json!({"path": "two.bin", "root": shared, "size": 3})
            .to_string()
            .as_bytes(),
    );
    let up2 = json_of(&r)["id"].as_str().unwrap().to_owned();
    ungrant(&s, &w.shared, "bob");
    for (m, p, b) in [
        ("HEAD", format!("{SP}/uploads/{up2}"), &b""[..]),
        ("PATCH", format!("{SP}/uploads/{up2}"), &b"abc"[..]),
        ("POST", format!("{SP}/uploads/{up2}/commit"), &b""[..]),
        ("DELETE", format!("{SP}/uploads/{up2}"), &b""[..]),
    ] {
        let r = call_h(&s, &s.bob, m, &p, b, &[("Upload-Offset", "0")]);
        assert_eq!(r.status, 404, "{m}");
    }
    assert!(
        s.store
            .lookup(sp.id, &rel("Archive/Shared2/two.bin"))
            .unwrap()
            .is_none()
    );
}

#[test]
fn a_reader_of_the_space_writes_only_in_the_folder_with_a_write_grant_and_the_quota_stays_the_owners()
 {
    let s = start(true);
    let w = world(&s);
    let sp = s.store.space("personal-alice").unwrap();
    s.store
        .set_member(sp.id, "alice", "carol", Role::Read, "alice")
        .unwrap();
    let shared = uid_str(&w.shared);
    grant(&s, &w.shared, "carol", Role::Write);
    // carol reads the whole space as before
    assert_eq!(
        get(&s, &s.carol, &format!("{SP}/items/{}", uid_str(&w.secret))).status,
        200
    );
    // inside the folder she writes, by the space path (she has the space), outside it is the old 403
    let r = call(
        &s,
        &s.carol,
        "PUT",
        &format!("{SP}/content?path=Shared/c.txt"),
        b"x",
    );
    assert_eq!(r.status, 200, "{}", String::from_utf8_lossy(&r.body));
    let r = call(
        &s,
        &s.carol,
        "PUT",
        &format!("{SP}/content?path=Work/c.txt"),
        b"x",
    );
    assert_eq!(r.status, 403);
    // the quota is the owner's and a full space answers 507 to the member too
    s.store.set_quota("personal-alice", Some(200)).unwrap();
    let r = call(
        &s,
        &s.carol,
        "PUT",
        &format!("{SP}/content?path=Shared/big.bin"),
        &vec![1_u8; 4096],
    );
    assert_eq!(r.status, 507, "{}", String::from_utf8_lossy(&r.body));
    let _ = shared;
}

#[test]
fn the_trash_of_a_folder_lists_only_what_was_in_it_and_restores_only_there() {
    let s = start(true);
    let w = world(&s);
    let sp = s.store.space("personal-alice").unwrap();
    let a = Actor::new("t");
    s.store
        .commit_delete(&sp, &rel("Work/secret.txt"), &Base::Any, &a)
        .unwrap();
    s.store
        .commit_delete(&sp, &rel("Shared/doc.txt"), &Base::Any, &a)
        .unwrap();
    let t = json_of(&get(&s, &s.bob, &format!("{SP}/trash")));
    let rows = t["trash"].as_array().unwrap();
    assert_eq!(rows.len(), 1, "{t}");
    assert_eq!(rows[0]["path"], "doc.txt");
    assert!(!t.to_string().contains("secret") && !t.to_string().contains("Work"));
    let id = rows[0]["id"].as_i64().unwrap();
    // restore (write grant): back in place
    assert_eq!(
        call(&s, &s.bob, "POST", &format!("{SP}/trash/{id}/restore"), b"").status,
        200
    );
    assert!(
        s.store
            .lookup(sp.id, &rel("Shared/doc.txt"))
            .unwrap()
            .is_some()
    );
    // the entry of the outside is not there for bob, restore included
    let outside = s
        .store
        .trash_list(sp.id)
        .unwrap()
        .into_iter()
        .map(|r| r.0)
        .next()
        .unwrap();
    assert_eq!(
        call(
            &s,
            &s.bob,
            "POST",
            &format!("{SP}/trash/{outside}/restore"),
            b""
        )
        .status,
        404
    );
    let _ = w;
}

#[test]
fn locks_follow_the_folder_and_op_lookup_does_not_confirm_outside_operations() {
    let s = start(true);
    let w = world(&s);
    let (note, secret, doc) = (uid_str(&w.note), uid_str(&w.secret), uid_str(&w.doc));
    // a lock on a file in a READ folder is refused (403), in the WRITE folder it works, outside it does not exist
    assert_eq!(
        call(
            &s,
            &s.bob,
            "POST",
            &format!("{SP}/locks"),
            json!({"item": note}).to_string().as_bytes()
        )
        .status,
        403
    );
    assert_eq!(
        call(
            &s,
            &s.bob,
            "POST",
            &format!("{SP}/locks"),
            json!({"item": secret}).to_string().as_bytes()
        )
        .status,
        404
    );
    let r = call(
        &s,
        &s.bob,
        "POST",
        &format!("{SP}/locks"),
        json!({"item": doc}).to_string().as_bytes(),
    );
    assert_eq!(r.status, 200);
    let tok = json_of(&r)["token"].as_str().unwrap().to_owned();
    // alice locks something outside: bob's list does not show it
    let r = call(
        &s,
        &s.alice,
        "POST",
        &format!("{SP}/locks"),
        json!({"item": secret}).to_string().as_bytes(),
    );
    assert_eq!(r.status, 200);
    let l = json_of(&get(&s, &s.bob, &format!("{SP}/locks")));
    assert_eq!(l["locks"].as_array().unwrap().len(), 1, "{l}");
    assert_eq!(
        get(&s, &s.bob, &format!("{SP}/locks?item={secret}")).status,
        404
    );
    assert_eq!(
        call(&s, &s.bob, "DELETE", &format!("{SP}/locks/{tok}"), b"").status,
        204
    );
    // an operation applied outside is unknown to bob, one inside is not
    let op_out = "11111111-1111-4111-8111-111111111111";
    let op_in = "22222222-2222-4222-8222-222222222222";
    let r = call(
        &s,
        &s.alice,
        "POST",
        &format!("{SP}/ops"),
        json!({"ops":[{"op":"mkdir","path":"Work/made","op_id":op_out}]})
            .to_string()
            .as_bytes(),
    );
    assert_eq!(r.status, 200);
    let r = call(
        &s,
        &s.bob,
        "POST",
        &format!("{SP}/ops"),
        json!({"root": uid_str(&w.shared), "ops":[{"op":"mkdir","path":"made","op_id":op_in}]})
            .to_string()
            .as_bytes(),
    );
    assert_eq!(
        json_of(&r)["results"][0]["ok"],
        true,
        "{}",
        String::from_utf8_lossy(&r.body)
    );
    assert_eq!(get(&s, &s.bob, &format!("{SP}/ops/{op_in}")).status, 200);
    let hidden = get(&s, &s.bob, &format!("{SP}/ops/{op_out}"));
    assert_eq!(hidden.status, 404);
    assert_eq!(json_of(&hidden)["error"]["code"], "unknown_op");
    assert_eq!(get(&s, &s.alice, &format!("{SP}/ops/{op_out}")).status, 200);
}

#[test]
fn the_folder_revision_and_the_etag_are_sealed_and_a_recursive_delete_still_works_on_them() {
    let s = start(true);
    let w = world(&s);
    let shared = uid_str(&w.shared);
    let sp = s.store.space("personal-alice").unwrap();
    let t = json_of(&get(&s, &s.bob, &format!("{SP}/tree?parent={shared}")));
    // a folder revision seen by bob is not the journal sequence number
    let real = s
        .store
        .lookup(sp.id, &rel("Shared"))
        .unwrap()
        .unwrap()
        .dir_rev;
    assert_ne!(t["etag"], json!(format!("d{real}")));
    // make a non-empty folder, read its revision as bob, delete it with that revision
    let r = json_of(&call(&s, &s.bob, "POST", &format!("{SP}/ops"), json!({"root": shared, "ops":[{"op":"mkdir","path":"dir"},{"op":"mkdir","path":"dir/inner"}]}).to_string().as_bytes()));
    let dir = r["results"][0]["item"].clone();
    let seen = dir["dir_rev"].as_i64().unwrap();
    let real_dir = s
        .store
        .lookup(sp.id, &rel("Shared/dir"))
        .unwrap()
        .unwrap()
        .dir_rev;
    assert_ne!(seen, real_dir);
    // the revision of the folder changed after bob saw it (the inner mkdir): the stale one is refused
    let t = json_of(&get(&s, &s.bob, &format!("{SP}/tree?parent={shared}")));
    let fresh = t["items"]
        .as_array()
        .unwrap()
        .iter()
        .find(|x| x["name"] == "dir")
        .unwrap()["dir_rev"]
        .as_i64()
        .unwrap();
    let r = json_of(&call(
        &s,
        &s.bob,
        "POST",
        &format!("{SP}/ops"),
        json!({"root": shared, "ops":[{"op":"delete","path":"dir","base_dir_rev": seen}]})
            .to_string()
            .as_bytes(),
    ));
    assert_ne!(r["results"][0]["ok"], true, "{r}");
    let r = json_of(&call(
        &s,
        &s.bob,
        "POST",
        &format!("{SP}/ops"),
        json!({"root": shared, "ops":[{"op":"delete","path":"dir","base_dir_rev": fresh}]})
            .to_string()
            .as_bytes(),
    ));
    assert_eq!(r["results"][0]["ok"], true, "{r}");
}

#[test]
fn with_the_switch_off_a_folder_grant_changes_nothing() {
    let s = start(false);
    let w = world(&s);
    let (pics, secret) = (uid_str(&w.pics), uid_str(&w.secret));
    let sp = s.store.space("personal-alice").unwrap();
    assert!(!s.store.folder_sharing());
    assert_eq!(
        get(&s, &s.bob, &format!("{SP}/tree?parent={pics}")).status,
        404
    );
    assert_eq!(
        get(&s, &s.bob, &format!("{SP}/items/{}", uid_str(&w.note))).status,
        404
    );
    assert_eq!(get(&s, &s.bob, &format!("{SP}/changes")).status, 404);
    let sps = json_of(&get(&s, &s.bob, "/v1/files/spaces"));
    assert!(!sps.to_string().contains("personal-alice"));
    // and a reader of the space does not gain write through a row that is switched off
    s.store
        .set_member(sp.id, "alice", "carol", Role::Read, "alice")
        .unwrap();
    grant(&s, &w.shared, "carol", Role::Write);
    assert_eq!(
        call(
            &s,
            &s.carol,
            "PUT",
            &format!("{SP}/content?path=Shared/c.txt"),
            b"x"
        )
        .status,
        403
    );
    let _ = secret;
}

// ---- the golden table of routes ------------------------------------------------------------------------

/// principal x route x position -> status, checked against `shared/authz-golden/files-folder-routes.jsonl`.
/// Positions: at the granted folder, inside it, above it, beside it, and an id that does not exist.
#[test]
fn the_route_matrix_matches_the_golden_file() {
    let s = start(true);
    let top = mkdir(&s, "Top");
    let g = mkdir(&s, "Top/G");
    let inside = put_file(&s, "Top/G/in.png", &png());
    let beside = put_file(&s, "Top/side.png", &png());
    let sibling = mkdir(&s, "Top/Sib");
    let above = top;
    let nothing = [9_u8; 16];
    let sp = s.store.space("personal-alice").unwrap();
    s.store
        .set_member(sp.id, "alice", "carol", Role::Read, "alice")
        .unwrap();
    let principals: Vec<(&str, String, Option<Role>)> = vec![
        ("folder-read", s.bob.clone(), Some(Role::Read)),
        ("folder-write", s.bob.clone(), Some(Role::Write)),
        ("no-grant", s.bob.clone(), None),
        (
            "space-reader+folder-write",
            s.carol.clone(),
            Some(Role::Write),
        ),
    ];
    let positions: Vec<(&str, [u8; 16])> = vec![
        ("at", g),
        ("inside", inside),
        ("above", above),
        ("beside", beside),
        ("sibling-folder", sibling),
        ("nothing", nothing),
    ];
    let mut lines = Vec::new();
    for (label, tok, role) in &principals {
        let who = if tok == &s.carol { "carol" } else { "bob" };
        s.store.remove_folder_member(sp.id, &g, who).ok();
        if let Some(r) = role {
            grant(&s, &g, who, *r);
        }
        for (pos, uid) in &positions {
            let u = uid_str(uid);
            let routes: Vec<(String, String, Vec<u8>)> = vec![
                ("GET".into(), format!("{SP}/items/{u}"), vec![]),
                ("GET".into(), format!("{SP}/items/{u}/content"), vec![]),
                ("GET".into(), format!("{SP}/items/{u}/versions"), vec![]),
                ("GET".into(), format!("{SP}/items/{u}/thumb"), vec![]),
                ("GET".into(), format!("{SP}/items/{u}/preview"), vec![]),
                ("GET".into(), format!("{SP}/tree?parent={u}"), vec![]),
                (
                    "POST".into(),
                    format!("{SP}/locks"),
                    json!({"item": u}).to_string().into_bytes(),
                ),
                ("GET".into(), format!("{SP}/locks?item={u}"), vec![]),
            ];
            for (m, p, b) in routes {
                let r = call(&s, tok, &m, &p, &b);
                // release a lock we may just have taken, so the next principal starts clean
                if m == "POST"
                    && r.status == 200
                    && let Some(t) = json_of(&r)["token"].as_str()
                {
                    call(&s, tok, "DELETE", &format!("{SP}/locks/{t}"), b"");
                }
                let route = p.replace(&u, "<id>");
                lines.push(json!({"principal": label, "method": m, "route": route, "pos": pos, "status": r.status}).to_string());
            }
        }
    }
    let text = lines.join("\n") + "\n";
    let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../../shared/authz-golden/files-folder-routes.jsonl");
    if std::env::var_os("ERI_FILES_GOLDEN_WRITE").is_some() {
        std::fs::write(&path, &text).unwrap();
    }
    let want = std::fs::read_to_string(&path).unwrap_or_default();
    assert_eq!(
        want, text,
        "stale: ERI_FILES_GOLDEN_WRITE=1 cargo test -p eri-files-server --test folder_share"
    );
    // two properties of the table itself, whatever the file says: an outside item and a missing one are the same answer, and the
    // statuses of somebody with no grant are all 404
    let lookup = |who: &str, route: &str, pos: &str| -> i64 {
        text.lines()
            .map(|l| serde_json::from_str::<Value>(l).unwrap())
            .find(|v| {
                v["principal"] == who
                    && v["route"] == route
                    && v["pos"] == pos
                    && v["method"] != "POST"
            })
            .map(|v| v["status"].as_i64().unwrap())
            .unwrap()
    };
    for route in [
        format!("{SP}/items/<id>"),
        format!("{SP}/items/<id>/content"),
        format!("{SP}/tree?parent=<id>"),
    ] {
        for pos in ["above", "beside", "sibling-folder"] {
            assert_eq!(
                lookup("folder-read", &route, pos),
                lookup("folder-read", &route, "nothing"),
                "{route} {pos}"
            );
        }
        if route.contains("/items/") && !route.ends_with("thumb") && !route.ends_with("preview") {
            assert_eq!(lookup("folder-read", &route, "inside"), 200, "{route}");
        }
        assert_eq!(lookup("no-grant", &route, "inside"), 404, "{route}");
    }
}

#[test]
fn a_full_space_is_a_507_without_the_numbers_of_the_whole_space() {
    let s = start(true);
    let w = world(&s);
    s.store.set_quota("personal-alice", Some(300)).unwrap();
    let shared = uid_str(&w.shared);
    // the declared size alone is enough for the refusal: no byte is written, and no number of the space comes back
    let r = call(
        &s,
        &s.bob,
        "PUT",
        &format!("{SP}/content?path=big.bin&root={shared}"),
        &vec![1_u8; 4096],
    );
    assert_eq!(r.status, 507);
    let up = call(
        &s,
        &s.bob,
        "POST",
        &format!("{SP}/uploads"),
        json!({"path": "big.bin", "root": shared, "size": 1_000_000})
            .to_string()
            .as_bytes(),
    );
    assert_eq!(up.status, 507);
    for r in [r, up] {
        let text = String::from_utf8_lossy(&r.body).into_owned();
        for k in ["used_bytes", "quota_bytes", "incoming_bytes"] {
            assert!(!text.contains(k), "{k} of the whole space in a 507: {text}");
        }
        assert_eq!(json_of(&r)["error"]["code"], "quota");
    }
    // the owner still gets the numbers
    let r = call(
        &s,
        &s.alice,
        "PUT",
        &format!("{SP}/content?path=big.bin"),
        &vec![1_u8; 4096],
    );
    assert_eq!(r.status, 507);
    assert!(json_of(&r)["error"]["quota_bytes"].is_number());
}

// ---- the routes that manage grants ---------------------------------------------------------------------

fn put_member(s: &Srv, who: &str, folder: &[u8; 16], member: &str, role: &str) -> httpc::Resp {
    call(
        s,
        who,
        "PUT",
        &format!("{SP}/items/{}/members/{member}", uid_str(folder)),
        json!({"role": role}).to_string().as_bytes(),
    )
}

#[test]
fn the_owner_shares_a_folder_through_the_routes_and_revokes_it_at_once() {
    let s = start(true);
    let pics = mkdir(&s, "Pics");
    mkdir(&s, "Pics/trip");
    let note = put_file(&s, "Pics/b.txt", b"hi");
    let (p, note_u) = (uid_str(&pics), uid_str(&note));
    assert_eq!(
        get(&s, &s.bob, &format!("{SP}/tree?parent={p}")).status,
        404
    );
    // the owner shares; the grant is live on the next request, and PUT is idempotent
    assert_eq!(put_member(&s, &s.alice, &pics, "bob", "read").status, 200);
    assert_eq!(put_member(&s, &s.alice, &pics, "bob", "read").status, 200);
    assert_eq!(
        get(&s, &s.bob, &format!("{SP}/tree?parent={p}")).status,
        200
    );
    assert_eq!(
        get(&s, &s.bob, &format!("{SP}/items/{note_u}/content")).body,
        b"hi"
    );
    // the sheet: direct grants, and (for a subfolder) the inherited one with where it comes from
    let sheet = json_of(&get(&s, &s.alice, &format!("{SP}/items/{p}/members")));
    assert_eq!(sheet["members"][0]["member"], "bob");
    assert_eq!(sheet["members"][0]["role"], "read");
    let trip = s
        .store
        .lookup(
            s.store.space("personal-alice").unwrap().id,
            &rel("Pics/trip"),
        )
        .unwrap()
        .unwrap();
    let sheet = json_of(&get(
        &s,
        &s.alice,
        &format!("{SP}/items/{}/members", uid_str(&trip.uid)),
    ));
    assert!(sheet["members"].as_array().unwrap().is_empty());
    assert_eq!(sheet["inherited"][0]["from"]["name"], "Pics");
    // a lower direct grant is allowed (and is a no-op); the maximum rules
    assert_eq!(
        put_member(&s, &s.alice, &trip.uid, "bob", "read").status,
        200
    );
    // revoke: gone on the very next request, everywhere
    let r = call(
        &s,
        &s.alice,
        "DELETE",
        &format!("{SP}/items/{p}/members/bob"),
        b"",
    );
    assert_eq!(r.status, 204);
    for path in [
        format!("{SP}/tree?parent={p}"),
        format!("{SP}/items/{note_u}/content"),
        format!("{SP}/items/{note_u}"),
    ] {
        assert_eq!(get(&s, &s.bob, &path).status, 404, "{path}");
    }
    assert_eq!(
        call(
            &s,
            &s.alice,
            "DELETE",
            &format!("{SP}/items/{p}/members/bob"),
            b""
        )
        .status,
        404
    );
}

#[test]
fn only_the_owner_manages_folder_grants_and_only_on_folders() {
    let s = start(true);
    let w = world(&s);
    let sp = s.store.space("personal-alice").unwrap();
    // bob has WRITE on Shared: he still cannot share it on, and does not even see the route
    assert_eq!(
        put_member(&s, &s.bob, &w.shared, "carol", "read").status,
        404
    );
    assert_eq!(
        get(
            &s,
            &s.bob,
            &format!("{SP}/items/{}/members", uid_str(&w.shared))
        )
        .status,
        404
    );
    // a member with write on the SPACE is not the owner either
    s.store
        .set_member(sp.id, "alice", "carol", Role::Write, "alice")
        .unwrap();
    assert_eq!(
        put_member(&s, &s.carol, &w.shared, "bob", "read").status,
        403
    );
    assert_eq!(
        call(
            &s,
            &s.carol,
            "DELETE",
            &format!("{SP}/items/{}/members/bob", uid_str(&w.shared)),
            b""
        )
        .status,
        403
    );
    // a file takes read or write (SPEC 1001, F1) but never admin; then the space root, an unknown id, a bad role, the owner, nonsense
    assert_eq!(put_member(&s, &s.alice, &w.note, "bob", "read").status, 200);
    assert_ne!(
        put_member(&s, &s.alice, &w.note, "bob", "admin").status,
        200
    );
    let root = s.store.get(sp.root_item).unwrap().unwrap().uid;
    assert_eq!(put_member(&s, &s.alice, &root, "bob", "read").status, 404);
    assert_eq!(
        put_member(&s, &s.alice, &[9; 16], "bob", "read").status,
        404
    );
    assert_eq!(
        put_member(&s, &s.alice, &w.pics, "bob", "owner").status,
        400
    );
    assert_eq!(
        put_member(&s, &s.alice, &w.pics, "alice", "read").status,
        400
    );
    assert_eq!(put_member(&s, &s.alice, &w.pics, "all", "read").status, 400);
    // a member of another space cannot manage this one
    assert_eq!(
        call(
            &s,
            &s.bob,
            "DELETE",
            &format!("{SP}/items/{}/members/bob", uid_str(&w.pics)),
            b""
        )
        .status,
        404
    );
}

#[test]
fn the_shared_tab_lists_what_is_given_to_me_and_what_i_gave() {
    let s = start(true);
    let w = world(&s);
    let sp = s.store.space("personal-alice").unwrap();
    s.store
        .set_member(sp.id, "alice", "carol", Role::Read, "alice")
        .unwrap();
    let b = json_of(&get(&s, &s.bob, "/v1/files/shared"));
    let with_me = b["with_me"].as_array().unwrap();
    assert_eq!(with_me.len(), 2, "{b}");
    let pics = with_me.iter().find(|x| x["name"] == "Pics").unwrap();
    assert_eq!(
        (
            pics["kind"].as_str(),
            pics["role"].as_str(),
            pics["owner"].as_str()
        ),
        (Some("folder"), Some("read"), Some("alice"))
    );
    assert_eq!(pics["space"], "personal-alice");
    assert_eq!(pics["item"], json!(uid_str(&w.pics)));
    assert_eq!(
        with_me.iter().find(|x| x["name"] == "Shared").unwrap()["role"],
        "write"
    );
    assert!(b["by_me"].as_array().unwrap().is_empty());
    // carol has the space itself
    let c = json_of(&get(&s, &s.carol, "/v1/files/shared"));
    assert_eq!(c["with_me"][0]["kind"], "space");
    assert_eq!(c["with_me"][0]["role"], "read");
    // alice: the space she gave to carol and the two folders she gave to bob
    let a = json_of(&get(&s, &s.alice, "/v1/files/shared"));
    assert!(a["with_me"].as_array().unwrap().is_empty());
    let by = a["by_me"].as_array().unwrap();
    assert_eq!(by.len(), 3, "{a}");
    assert!(
        by.iter()
            .any(|x| x["kind"] == "space" && x["members"][0]["member"] == "carol")
    );
    assert!(
        by.iter()
            .any(|x| x["name"] == "Pics" && x["members"][0]["member"] == "bob")
    );
    // nothing about other people's spaces
    assert!(!b.to_string().contains("personal-bob"));
}

#[test]
fn with_the_switch_off_the_folder_sharing_routes_do_not_exist() {
    let s = start(false);
    let pics = mkdir(&s, "Pics");
    assert_eq!(get(&s, &s.alice, "/v1/files/shared").status, 404);
    assert_eq!(put_member(&s, &s.alice, &pics, "bob", "read").status, 404);
    assert_eq!(
        get(
            &s,
            &s.alice,
            &format!("{SP}/items/{}/members", uid_str(&pics))
        )
        .status,
        404
    );
    assert_eq!(
        call(
            &s,
            &s.alice,
            "DELETE",
            &format!("{SP}/items/{}/members/bob", uid_str(&pics)),
            b""
        )
        .status,
        404
    );
}

#[test]
fn a_grant_on_one_file_shows_that_file_and_nothing_around_it() {
    let s = start(true);
    let w = world(&s);
    let secret = uid_str(&w.secret);
    // a file takes read or write, never admin; a missing item is still not found
    let sp = s.store.space("personal-alice").unwrap();
    assert!(
        s.store
            .set_folder_member(sp.id, "alice", &w.secret, "bob", Role::Admin, "alice")
            .is_err()
    );
    grant(&s, &w.secret, "bob", Role::Read);
    // the file is a root of its own: content readable, its folder, its sibling and the tree are not there
    let r = get(&s, &s.bob, &format!("{SP}/items/{secret}/content"));
    assert_eq!(
        (r.status, r.body.as_slice()),
        (200, b"top secret".as_slice())
    );
    for u in [&w.work, &w.plan] {
        let r = get(&s, &s.bob, &format!("{SP}/items/{}", uid_str(u)));
        assert_eq!(r.status, 404);
    }
    assert_eq!(
        get(
            &s,
            &s.bob,
            &format!("{SP}/tree?parent={}", uid_str(&w.work))
        )
        .status,
        404
    );
    // a read grant does not write
    let r = call(
        &s,
        &s.bob,
        "PUT",
        &format!("{SP}/content?path=Work/secret.txt"),
        b"x",
    );
    assert_ne!(r.status, 200, "a read grant on a file must not write");
    // the shared tab says it is a file, and it is offered to nobody else
    let sh = json_of(&get(&s, &s.bob, "/v1/files/shared"));
    assert!(
        sh["with_me"]
            .as_array()
            .unwrap()
            .iter()
            .any(|e| e["kind"] == "file" && e["item"] == json!(secret)),
        "{sh}"
    );
    let carol = get(&s, &s.carol, &format!("{SP}/items/{secret}/content"));
    assert_eq!(carol.status, 404);
    // revocation is immediate
    ungrant(&s, &w.secret, "bob");
    assert_eq!(
        get(&s, &s.bob, &format!("{SP}/items/{secret}/content")).status,
        404
    );
}

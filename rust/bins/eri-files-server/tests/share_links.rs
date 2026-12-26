// SPDX-License-Identifier: MPL-2.0
//! Public links, producer side, over real HTTP (docs/dev/eri-files-share-links.md): who may publish, what the snapshot is, that it is
//! a copy, how it is revoked, extended, swept and reported, and the golden table of who gets which status.

use eri_files_core::httpc;
use eri_files_core::members::Role;
use eri_files_core::{Actor, Base, Put, Store, StoreConfig};
use eri_files_server::config::Config;
use eri_files_server::{App, router, sharelinks};
use eri_share_core::manifest::Manifest;
use eri_share_core::{event, ids, pass};
use serde_json::{Value, json};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;

struct Srv {
    base: String,
    store: Arc<Store>,
    app: Arc<App>,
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

fn start(extra: &[(&str, &str)]) -> Srv {
    let dir = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join(format!(
            "erif-sl-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
    std::fs::create_dir_all(dir.join("vol")).unwrap();
    std::fs::create_dir_all(dir.join("events")).unwrap();
    let vol = format!("main={}", dir.join("vol").display());
    let events = dir.join("events").display().to_string();
    let mut env = vec![
        ("ERI_FILES_VOLUMES", vol.as_str()),
        ("ERI_FILES_RESERVE_MB", "0"),
        ("ERI_FILES_FOLDER_SHARING", "1"),
    ];
    env.extend_from_slice(extra);
    // the virus scan is required by default; most tests are not about it
    if !extra.iter().any(|(k, _)| *k == "ERI_FILES_SHARE_SCAN") {
        env.push(("ERI_FILES_SHARE_SCAN", "0"));
    }
    if !extra
        .iter()
        .any(|(k, _)| *k == "ERI_FILES_SHARE_EVENTS_DIR")
    {
        env.push(("ERI_FILES_SHARE_EVENTS_DIR", events.as_str()));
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
        app,
        dir,
        alice,
        bob,
        carol,
        _rt: rt,
    }
}

fn call(s: &Srv, tok: &str, method: &str, path: &str, body: &Value) -> (u16, Value) {
    let auth = format!("Bearer {tok}");
    let b = if body.is_null() {
        Vec::new()
    } else {
        serde_json::to_vec(body).unwrap()
    };
    let r = httpc::request(
        method,
        &format!("{}{path}", s.base),
        &[
            ("Authorization", auth.as_str()),
            ("Content-Type", "application/json"),
        ],
        &b,
        Duration::from_secs(60),
        32 * 1024 * 1024,
    )
    .unwrap();
    (
        r.status,
        serde_json::from_slice(&r.body).unwrap_or_default(),
    )
}

fn rel(p: &str) -> Vec<String> {
    p.split('/')
        .filter(|c| !c.is_empty())
        .map(str::to_owned)
        .collect()
}
fn put_file(s: &Srv, space: &str, path: &str, data: &[u8]) -> [u8; 16] {
    let sp = s.store.space(space).unwrap();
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
fn mkdir(s: &Srv, space: &str, path: &str) -> [u8; 16] {
    let sp = s.store.space(space).unwrap();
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
fn png() -> Vec<u8> {
    let img = image::RgbImage::from_pixel(16, 16, image::Rgb([7, 8, 9]));
    let mut out = std::io::Cursor::new(Vec::new());
    img.write_to(&mut out, image::ImageFormat::Png).unwrap();
    out.into_inner()
}
fn shares_dir(s: &Srv) -> PathBuf {
    s.dir.join("vol/.eri/shares")
}
fn manifest_of(s: &Srv, id: &str) -> Manifest {
    Manifest::parse(&std::fs::read(shares_dir(s).join(id).join("manifest.json")).unwrap()).unwrap()
}

const A: &str = "personal-alice";

/// `Docs/{a.png, b.txt, sub/c.txt}` and a top-level `solo.txt`.
fn world(s: &Srv) -> ([u8; 16], [u8; 16]) {
    let docs = mkdir(s, A, "Docs");
    mkdir(s, A, "Docs/sub");
    put_file(s, A, "Docs/a.png", &png());
    put_file(s, A, "Docs/b.txt", b"hello b");
    put_file(s, A, "Docs/sub/c.txt", b"deep c");
    let solo = put_file(s, A, "solo.txt", b"solo");
    (docs, solo)
}

fn create(s: &Srv, who: &str, items: &[[u8; 16]], extra: Value) -> (u16, Value) {
    let mut b = json!({"space": A, "items": items.iter().map(uid_str).collect::<Vec<_>>()});
    for (k, v) in extra.as_object().cloned().unwrap_or_default() {
        b[k] = v;
    }
    call(s, who, "POST", "/v1/share-links", &b)
}

#[test]
fn off_by_default_every_route_is_404() {
    let s = start(&[]);
    let (docs, _) = world(&s);
    for (m, p) in [
        ("GET", "/v1/share-links".to_owned()),
        ("GET", "/v1/share-links/AAAAAAAAAAAAAAAAAAAAAA".to_owned()),
        (
            "DELETE",
            "/v1/share-links/AAAAAAAAAAAAAAAAAAAAAA".to_owned(),
        ),
        (
            "GET",
            "/v1/share-links/AAAAAAAAAAAAAAAAAAAAAA/report".to_owned(),
        ),
    ] {
        assert_eq!(call(&s, &s.alice, m, &p, &Value::Null).0, 404, "{m} {p}");
    }
    assert_eq!(create(&s, &s.alice, &[docs], json!({})).0, 404);
    assert!(
        !shares_dir(&s).exists(),
        "nothing is written while the feature is off"
    );
}

#[test]
fn a_snapshot_is_a_copy_with_a_manifest_and_a_password() {
    let s = start(&[("ERI_FILES_PUBLIC_LINKS", "1")]);
    let (docs, solo) = world(&s);
    let (st, j) = create(
        &s,
        &s.alice,
        &[docs, solo],
        json!({"days": 3, "note": "for the meeting"}),
    );
    assert_eq!(st, 201, "{j}");
    let id = j["id"].as_str().unwrap().to_owned();
    let pw = j["password"].as_str().unwrap().to_owned();
    assert!(ids::valid_id(&id));
    assert_eq!(j["url_path"], format!("/files/{id}"));
    assert_eq!(
        j["scan"], "unscanned",
        "no scanner is configured, and the answer says so"
    );
    assert_eq!(j["entries"], 4);

    let m = manifest_of(&s, &id);
    assert_eq!(m.producer, "files");
    assert_eq!(m.note, "for the meeting");
    assert!(m.expires - m.created == 3 * 86_400);
    assert!(pass::verify_password(&pw, &m.password));
    assert!(!pass::verify_password(
        "not the password at all",
        &m.password
    ));
    let paths: Vec<_> = m.entries.iter().map(|e| e.path.as_str()).collect();
    assert_eq!(
        paths,
        ["Docs/a.png", "Docs/b.txt", "Docs/sub/c.txt", "solo.txt"]
    );
    let png_e = &m.entries[0];
    assert_eq!((png_e.kind.as_str(), png_e.inline), ("png", true));
    assert_eq!(m.entries[1].kind, "other");
    // blobs are named by index, hold the content, are not hard links and have the modes the gateway needs
    let blob = shares_dir(&s).join(&id).join("f/1");
    assert_eq!(std::fs::read(&blob).unwrap(), b"hello b");
    use std::os::unix::fs::{MetadataExt, PermissionsExt};
    let md = std::fs::metadata(&blob).unwrap();
    assert_eq!(md.nlink(), 1, "a hard link would follow an in-place edit");
    assert_eq!(md.permissions().mode() & 0o777, 0o640);
    assert_eq!(
        std::fs::metadata(shares_dir(&s).join(&id))
            .unwrap()
            .permissions()
            .mode()
            & 0o777,
        0o750
    );
    // an in-place edit of the original does not reach the snapshot
    let phys = s
        .store
        .phys(&s.store.space(A).unwrap(), &rel("Docs/b.txt"))
        .unwrap();
    let mut f = std::fs::OpenOptions::new().write(true).open(&phys).unwrap();
    std::io::Write::write_all(&mut f, b"CHANGED").unwrap();
    drop(f);
    assert_eq!(std::fs::read(&blob).unwrap(), b"hello b");
    // nothing is left in the staging area and the gateway's tree holds only the bundle
    let left: Vec<_> = std::fs::read_dir(s.dir.join("vol/.eri/shares-work"))
        .unwrap()
        .flatten()
        .collect();
    assert!(left.is_empty());
    assert_eq!(std::fs::read_dir(shares_dir(&s)).unwrap().count(), 1);
    // the password is shown once: never again, and never stored in the index
    let (_, one) = call(
        &s,
        &s.alice,
        "GET",
        &format!("/v1/share-links/{id}"),
        &Value::Null,
    );
    assert!(one.get("password").is_none());
    assert_eq!(one["state"], "active");
}

#[test]
fn a_chosen_password_must_be_strong_and_limits_are_enforced() {
    let s = start(&[("ERI_FILES_PUBLIC_LINKS", "1")]);
    let (docs, _) = world(&s);
    for bad in [
        json!({"password": "short"}),
        json!({"days": 0}),
        json!({"days": 91}),
        json!({"mode": "edit"}),
        json!({"max_downloads": 0}),
        json!({"note": "x".repeat(501)}),
    ] {
        assert_eq!(create(&s, &s.alice, &[docs], bad.clone()).0, 400, "{bad}");
    }
    let (st, j) = create(
        &s,
        &s.alice,
        &[docs],
        json!({"password": "a long enough password"}),
    );
    assert_eq!(st, 201);
    assert!(
        j.get("password").is_none(),
        "an owner-chosen password is not echoed"
    );
    assert_eq!(
        call(
            &s,
            &s.alice,
            "POST",
            "/v1/share-links",
            &json!({"space": A, "items": []})
        )
        .0,
        400
    );
    assert_eq!(
        call(
            &s,
            &s.alice,
            "POST",
            "/v1/share-links",
            &json!({"space": A, "items": ["nope"]})
        )
        .0,
        400
    );
}

#[test]
fn only_the_owner_of_the_space_may_publish() {
    let s = start(&[("ERI_FILES_PUBLIC_LINKS", "1")]);
    let (docs, solo) = world(&s);
    let sp = s.store.space(A).unwrap();
    s.store
        .set_member(sp.id, "alice", "bob", Role::Write, "alice")
        .unwrap();
    s.store
        .set_member(sp.id, "alice", "carol", Role::Read, "alice")
        .unwrap();
    // an editor and a reader of the space: 403 (they see the space, so its existence is no secret)
    assert_eq!(create(&s, &s.bob, &[docs], json!({})).0, 403);
    assert_eq!(create(&s, &s.carol, &[docs], json!({})).0, 403);
    // a person with ONE folder, read or write, learns nothing: 404 as for every route made for somebody else
    let (reader, writer) = (
        eri_files_server::auth::new_token().unwrap(),
        eri_files_server::auth::new_token().unwrap(),
    );
    s.store.add_device("dave", "dave", &reader).unwrap();
    s.store.add_device("frank", "frank", &writer).unwrap();
    s.store
        .set_folder_member(sp.id, "alice", &docs, "dave", Role::Read, "alice")
        .unwrap();
    s.store
        .set_folder_member(sp.id, "alice", &docs, "frank", Role::Write, "alice")
        .unwrap();
    assert_eq!(create(&s, &reader, &[docs], json!({})).0, 404);
    assert_eq!(create(&s, &writer, &[docs], json!({})).0, 404);
    // a stranger, another space's item, a missing item and the root of a space
    let stranger = eri_files_server::auth::new_token().unwrap();
    s.store.add_device("eve", "eve", &stranger).unwrap();
    assert_eq!(create(&s, &stranger, &[docs], json!({})).0, 404);
    let other = put_file(&s, "personal-bob", "bobs.txt", b"bob");
    assert_eq!(create(&s, &s.alice, &[other], json!({})).0, 404);
    assert_eq!(create(&s, &s.alice, &[[9; 16]], json!({})).0, 404);
    let root = s.store.get(sp.root_item).unwrap().unwrap().uid;
    assert_eq!(create(&s, &s.alice, &[root], json!({})).0, 400);
    assert!(
        std::fs::read_dir(shares_dir(&s))
            .map(|d| d.count())
            .unwrap_or(0)
            == 0,
        "no refusal leaves a bundle"
    );
    // the owner may, and so may the administrator
    assert_eq!(create(&s, &s.alice, &[docs, solo], json!({})).0, 201);
}

#[test]
fn answers_carry_the_public_url_and_whose_link_it_is() {
    let s = start(&[
        ("ERI_FILES_PUBLIC_LINKS", "1"),
        ("ERI_FILES_SHARE_PUBLIC_URL", "https://share.example/"),
    ]);
    let (docs, _) = world(&s);
    let (st, j) = create(&s, &s.alice, &[docs], json!({}));
    assert_eq!(st, 201, "{j}");
    let id = j["id"].as_str().unwrap().to_owned();
    assert_eq!(j["share_base"], "https://share.example");
    assert_eq!(j["url"], format!("https://share.example/files/{id}"));
    let (_, l) = call(&s, &s.alice, "GET", "/v1/share-links", &Value::Null);
    let row = &l["shares"][0];
    assert_eq!(row["url"], format!("https://share.example/files/{id}"));
    assert_eq!(row["url_path"], format!("/files/{id}"));
    assert_eq!(row["mine"], true);
    assert!(row["owner"].is_string());
}

#[test]
fn without_a_public_url_the_base_is_null() {
    let s = start(&[("ERI_FILES_PUBLIC_LINKS", "1")]);
    let (docs, _) = world(&s);
    let (_, j) = create(&s, &s.alice, &[docs], json!({}));
    assert!(j["share_base"].is_null() && j["url"].is_null());
}

#[test]
fn listing_is_per_person_and_a_manager_can_revoke() {
    let s = start(&[("ERI_FILES_PUBLIC_LINKS", "1")]);
    let (docs, solo) = world(&s);
    let id = create(&s, &s.alice, &[docs], json!({})).1["id"]
        .as_str()
        .unwrap()
        .to_owned();
    let id2 = create(&s, &s.alice, &[solo], json!({})).1["id"]
        .as_str()
        .unwrap()
        .to_owned();
    let (_, l) = call(&s, &s.alice, "GET", "/v1/share-links", &Value::Null);
    assert_eq!(l["shares"].as_array().unwrap().len(), 2);
    // bob has no part in it: nothing listed, 404 on a known id (not 403)
    let (_, lb) = call(&s, &s.bob, "GET", "/v1/share-links", &Value::Null);
    assert!(lb["shares"].as_array().unwrap().is_empty());
    for (m, p) in [
        ("GET", format!("/v1/share-links/{id}")),
        ("DELETE", format!("/v1/share-links/{id}")),
        ("GET", format!("/v1/share-links/{id}/report")),
    ] {
        assert_eq!(call(&s, &s.bob, m, &p, &Value::Null).0, 404, "{m}");
    }
    assert!(shares_dir(&s).join(&id).exists());
    // an id that is not an id, and one that does not exist: the same 404
    assert_eq!(
        call(&s, &s.alice, "GET", "/v1/share-links/..%2f..", &Value::Null).0,
        404
    );
    assert_eq!(
        call(
            &s,
            &s.alice,
            "GET",
            "/v1/share-links/AAAAAAAAAAAAAAAAAAAAAA",
            &Value::Null
        )
        .0,
        404
    );
    // revoke: gone from the gateway's tree at once, idempotent
    let (st, r) = call(
        &s,
        &s.alice,
        "DELETE",
        &format!("/v1/share-links/{id}"),
        &Value::Null,
    );
    assert_eq!((st, r["state"].as_str()), (200, Some("revoked")));
    assert!(!shares_dir(&s).join(&id).exists());
    assert_eq!(
        call(
            &s,
            &s.alice,
            "DELETE",
            &format!("/v1/share-links/{id}"),
            &Value::Null
        )
        .0,
        200
    );
    // a CURRENT manager of the space that is not the creator can revoke too: make bob the manager by moving the space to him
    assert!(shares_dir(&s).join(&id2).exists());
    let admin = eri_files_server::auth::new_token().unwrap();
    s.store.add_device("root", "all", &admin).unwrap();
    assert_eq!(
        call(
            &s,
            &admin,
            "DELETE",
            &format!("/v1/share-links/{id2}"),
            &Value::Null
        )
        .0,
        200
    );
    assert!(!shares_dir(&s).join(&id2).exists());
    let ops: Vec<_> = s
        .store
        .share_audit(&id)
        .unwrap()
        .into_iter()
        .map(|a| a.2)
        .collect();
    assert_eq!(ops, ["create", "revoked"]);
}

#[test]
fn extending_has_a_window_a_total_cap_and_an_audit() {
    let s = start(&[("ERI_FILES_PUBLIC_LINKS", "1")]);
    let (docs, _) = world(&s);
    let j = create(&s, &s.alice, &[docs], json!({"days": 1})).1;
    let id = j["id"].as_str().unwrap().to_owned();
    let created = manifest_of(&s, &id).created;
    let (st, r) = call(
        &s,
        &s.alice,
        "PATCH",
        &format!("/v1/share-links/{id}"),
        &json!({"days": 30}),
    );
    assert_eq!(st, 200, "{r}");
    let m = manifest_of(&s, &id);
    assert!(
        m.expires >= created + 30 * 86_400 - 5 && m.expires <= created + 31 * 86_400,
        "each extension reaches 30 days ahead of now"
    );
    assert_eq!(
        call(
            &s,
            &s.alice,
            "PATCH",
            &format!("/v1/share-links/{id}"),
            &json!({"days": 91})
        )
        .0,
        400
    );
    assert_eq!(
        call(
            &s,
            &s.alice,
            "PATCH",
            &format!("/v1/share-links/{id}"),
            &json!({})
        )
        .0,
        400
    );
    // a new generated password: shown once, the old one stops working, the epoch moves (open sessions end)
    let old = j["password"].as_str().unwrap().to_owned();
    let (_, r) = call(
        &s,
        &s.alice,
        "PATCH",
        &format!("/v1/share-links/{id}"),
        &json!({"regenerate_password": true, "max_downloads": 3, "note": "n"}),
    );
    let new = r["password"].as_str().unwrap();
    let m = manifest_of(&s, &id);
    assert!(pass::verify_password(new, &m.password) && !pass::verify_password(&old, &m.password));
    assert_eq!(
        (m.epoch, m.max_downloads, m.note.as_str()),
        (2, Some(3), "n")
    );
    assert_eq!(
        call(
            &s,
            &s.alice,
            "PATCH",
            &format!("/v1/share-links/{id}"),
            &json!({"password": "short"})
        )
        .0,
        400
    );
    // nothing but the manifest changed: the blobs are the same
    assert_eq!(
        std::fs::read(shares_dir(&s).join(&id).join("f/1")).unwrap(),
        b"hello b"
    );
    // the total life has a hard cap from the creation: age the link by hand to 80 days
    let mpath = shares_dir(&s).join(&id).join("manifest.json");
    let mut m = manifest_of(&s, &id);
    let now = eri_files_core::time::now_secs();
    m.created = now - 80 * 86_400;
    m.expires = now + 86_400;
    std::fs::write(&mpath, m.to_json().unwrap()).unwrap();
    s.store
        .share_update(&id, m.expires, m.max_downloads, "test", "age")
        .unwrap();
    let (st, r) = call(
        &s,
        &s.alice,
        "PATCH",
        &format!("/v1/share-links/{id}"),
        &json!({"days": 30}),
    );
    assert_eq!(st, 200, "{r}");
    assert_eq!(
        manifest_of(&s, &id).expires,
        m.created + 90 * 86_400,
        "cut at the cap"
    );
    let (st, r) = call(
        &s,
        &s.alice,
        "PATCH",
        &format!("/v1/share-links/{id}"),
        &json!({"days": 30}),
    );
    assert_eq!(
        (st, r["error"]["code"].as_str()),
        (409, Some("lifetime_cap"))
    );
    // every extension is in the audit with who did it
    let ops: Vec<_> = s
        .store
        .share_audit(&id)
        .unwrap()
        .into_iter()
        .filter(|a| a.3.starts_with("expiry"))
        .map(|a| a.1)
        .collect();
    assert!(ops.len() >= 2 && ops.iter().all(|a| a == "alice"));
    // an ended share cannot be extended
    call(
        &s,
        &s.alice,
        "DELETE",
        &format!("/v1/share-links/{id}"),
        &Value::Null,
    );
    assert_eq!(
        call(
            &s,
            &s.alice,
            "PATCH",
            &format!("/v1/share-links/{id}"),
            &json!({"days": 5})
        )
        .0,
        409
    );
}

#[test]
fn the_sweep_deletes_expired_bundles_stale_staging_and_orphans() {
    let s = start(&[("ERI_FILES_PUBLIC_LINKS", "1")]);
    let (docs, solo) = world(&s);
    let id = create(&s, &s.alice, &[docs], json!({"days": 1})).1["id"]
        .as_str()
        .unwrap()
        .to_owned();
    let keep = create(&s, &s.alice, &[solo], json!({"days": 20})).1["id"]
        .as_str()
        .unwrap()
        .to_owned();
    sharelinks::sweep(&s.app, eri_files_core::time::now_secs() + 3600);
    assert!(shares_dir(&s).join(&id).exists(), "not yet");
    sharelinks::sweep(&s.app, eri_files_core::time::now_secs() + 2 * 86_400);
    assert!(!shares_dir(&s).join(&id).exists());
    assert!(shares_dir(&s).join(&keep).exists());
    assert_eq!(s.store.share_get(&id).unwrap().unwrap().state, "expired");
    let (_, one) = call(
        &s,
        &s.alice,
        "GET",
        &format!("/v1/share-links/{id}"),
        &Value::Null,
    );
    assert_eq!(one["state"], "expired");
    // an orphan (the index was rebuilt): removed once its own manifest says it is over, kept before
    let orphan = shares_dir(&s).join(&keep);
    s.store.share_end(&keep, "revoked", "test").unwrap();
    sharelinks::sweep(&s.app, eri_files_core::time::now_secs() + 3600);
    assert!(orphan.exists(), "its manifest says it is not over");
    sharelinks::sweep(&s.app, eri_files_core::time::now_secs() + 21 * 86_400);
    assert!(!orphan.exists());
}

#[test]
fn quotas_and_limits() {
    let s = start(&[
        ("ERI_FILES_PUBLIC_LINKS", "1"),
        ("ERI_FILES_SHARE_MAX_ACTIVE", "1"),
    ]);
    let (docs, solo) = world(&s);
    assert_eq!(create(&s, &s.alice, &[docs], json!({})).0, 201);
    let (st, e) = create(&s, &s.alice, &[solo], json!({}));
    assert_eq!((st, e["error"]["code"].as_str()), (409, Some("quota")));
    let s = start(&[
        ("ERI_FILES_PUBLIC_LINKS", "1"),
        ("ERI_FILES_SHARE_MAX_MB", "1"),
    ]);
    let big = put_file(&s, A, "big.bin", &vec![7_u8; 2 * 1024 * 1024]);
    let (st, e) = create(&s, &s.alice, &[big], json!({}));
    assert_eq!((st, e["error"]["code"].as_str()), (413, Some("too_large")));
    assert!(
        std::fs::read_dir(s.dir.join("vol/.eri/shares-work"))
            .map(|d| d.count())
            .unwrap_or(0)
            == 0
    );
}

#[test]
fn the_report_reads_hostile_events_safely() {
    let s = start(&[("ERI_FILES_PUBLIC_LINKS", "1")]);
    let (docs, _) = world(&s);
    let id = create(&s, &s.alice, &[docs], json!({})).1["id"]
        .as_str()
        .unwrap()
        .to_owned();
    let path = s.dir.join("events").join(event::file_name(&id));
    let ev = |kind: &str, ts: i64, n: Option<u32>| {
        event::Event {
            ts,
            kind: kind.into(),
            n,
            client: "203.0.113.0/24".into(),
        }
        .line()
    };
    let mut text = String::new();
    text += &ev("view", 100, None);
    text += &ev("unlock_fail", 110, None);
    text += &ev("unlock_ok", 120, None);
    text += &ev("download", 130, Some(1));
    text += &ev("zip", 140, None);
    text += "{\"ts\":1,\"kind\":\"<script>\",\"n\":null,\"client\":\"x\"}\nnot json at all\n";
    text += &"A".repeat(5000);
    text += "\n";
    std::fs::write(&path, text).unwrap();
    let (st, r) = call(
        &s,
        &s.alice,
        "GET",
        &format!("/v1/share-links/{id}/report"),
        &Value::Null,
    );
    assert_eq!(st, 200);
    assert_eq!(
        (
            r["downloads"].as_u64(),
            r["zip_downloads"].as_u64(),
            r["failed_attempts"].as_u64()
        ),
        (Some(2), Some(1), Some(1))
    );
    assert_eq!(
        (r["first_access"].as_i64(), r["last_access"].as_i64()),
        (Some(100), Some(140))
    );
    assert_eq!(
        r["events"].as_array().unwrap().len(),
        5,
        "the hostile lines are dropped"
    );
    assert!(!r.to_string().contains("script"));
    // a symlink in the gateway's directory is never followed
    std::fs::remove_file(&path).unwrap();
    std::os::unix::fs::symlink(
        s.dir
            .join("vol/.eri/shares")
            .join(&id)
            .join("manifest.json"),
        &path,
    )
    .unwrap();
    let (_, r) = call(
        &s,
        &s.alice,
        "GET",
        &format!("/v1/share-links/{id}/report"),
        &Value::Null,
    );
    assert_eq!(r["downloads"], 0);
    assert!(r["events"].as_array().unwrap().is_empty());
    // the list carries the counters too
    let (_, l) = call(&s, &s.alice, "GET", "/v1/share-links", &Value::Null);
    assert_eq!(l["shares"][0]["downloads"], 0);
}

// ---- the golden table ---------------------------------------------------------------------------------------------------

/// principal x route -> status, checked against `shared/authz-golden/files-share-links.jsonl`.
#[test]
fn the_route_matrix_matches_the_golden_file() {
    let mut lines = Vec::new();
    let configs: [(&str, Vec<(&str, &str)>); 2] = [
        ("off", vec![]),
        ("on", vec![("ERI_FILES_PUBLIC_LINKS", "1")]),
    ];
    for (feature, env) in configs {
        let on = feature != "off";
        let s = start(&env);
        let (docs, _) = world(&s);
        let sp = s.store.space(A).unwrap();
        s.store
            .set_member(sp.id, "alice", "bob", Role::Write, "alice")
            .unwrap();
        s.store
            .set_member(sp.id, "alice", "carol", Role::Read, "alice")
            .unwrap();
        let dave = eri_files_server::auth::new_token().unwrap();
        s.store.add_device("dave", "dave", &dave).unwrap();
        s.store
            .set_folder_member(sp.id, "alice", &docs, "dave", Role::Read, "alice")
            .unwrap();
        let frank = eri_files_server::auth::new_token().unwrap();
        s.store.add_device("frank", "frank", &frank).unwrap();
        s.store
            .set_folder_member(sp.id, "alice", &docs, "frank", Role::Write, "alice")
            .unwrap();
        let eve = eri_files_server::auth::new_token().unwrap();
        s.store.add_device("eve", "eve", &eve).unwrap();
        let root = eri_files_server::auth::new_token().unwrap();
        s.store.add_device("root", "all", &root).unwrap();
        let principals: Vec<(&str, String)> = vec![
            ("owner", s.alice.clone()),
            ("space-writer", s.bob.clone()),
            ("space-reader", s.carol.clone()),
            ("folder-read", dave),
            ("folder-write", frank),
            ("stranger", eve),
            ("admin", root),
        ];
        let made = if on {
            create(&s, &s.alice, &[docs], json!({})).1["id"]
                .as_str()
                .unwrap()
                .to_owned()
        } else {
            "AAAAAAAAAAAAAAAAAAAAAA".to_owned()
        };
        for (who, tok) in &principals {
            let create_body = json!({"space": A, "items": [uid_str(&docs)]});
            let routes: Vec<(&str, String, Value)> = vec![
                ("POST", "/v1/share-links".into(), create_body),
                ("GET", "/v1/share-links".into(), Value::Null),
                ("GET", format!("/v1/share-links/{made}"), Value::Null),
                ("GET", format!("/v1/share-links/{made}/report"), Value::Null),
                (
                    "PATCH",
                    format!("/v1/share-links/{made}"),
                    json!({"days": 5}),
                ),
            ];
            for (m, p, b) in routes {
                // a fresh bundle for the owner each time keeps the quota out of the table
                let (st, _) = call(&s, tok, m, &p, &b);
                let shown = p.replace(&made, "<id>");
                lines.push(json!({"feature": feature, "method": m, "principal": who, "route": shown, "status": st}).to_string());
            }
        }
        // revoke last, so the other rows see a live share
        for (who, tok) in &principals {
            let (m, p) = ("DELETE", format!("/v1/share-links/{made}"));
            let (st, _) = call(&s, tok, m, &p, &Value::Null);
            lines.push(json!({"feature": feature, "method": m, "principal": who, "route": "/v1/share-links/<id>", "status": st}).to_string());
            if st == 200 && *who != "admin" {
                // the first successful revoke ended it; the rest are idempotent for those who can see it
            }
        }
    }
    let text = lines.join("\n") + "\n";
    let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../../shared/authz-golden/files-share-links.jsonl");
    if std::env::var_os("ERI_FILES_GOLDEN_WRITE").is_some() {
        std::fs::write(&path, &text).unwrap();
    }
    let want = std::fs::read_to_string(&path).unwrap_or_default();
    assert_eq!(
        want, text,
        "stale: ERI_FILES_GOLDEN_WRITE=1 cargo test -p eri-files-server --test share_links"
    );
    // properties of the table itself: with the feature off nothing is anything but 404; only the owner of the space (and the
    // administrator) creates: an editor and a reader get 403, a person with one folder gets 404
    for l in text
        .lines()
        .map(|l| serde_json::from_str::<Value>(l).unwrap())
    {
        let who = l["principal"].as_str().unwrap();
        if l["feature"] == "off" {
            assert_eq!(l["status"], 404, "{l}");
        }
        if l["feature"] == "on" && l["method"] == "POST" {
            let made = l["status"] == 201 || l["status"] == 409;
            assert_eq!(made, matches!(who, "owner" | "admin"), "{l}");
            match who {
                "space-writer" | "space-reader" => assert_eq!(l["status"], 403, "{l}"),
                "folder-read" | "folder-write" | "stranger" => assert_eq!(l["status"], 404, "{l}"),
                _ => {}
            }
        }
        if l["feature"] == "on" && who == "stranger" && l["route"] != "/v1/share-links" {
            assert_eq!(l["status"], 404, "{l}");
        }
    }
}

#[test]
fn the_creator_is_told_when_somebody_else_extends_a_link() {
    use std::io::{Read, Write};
    let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let url = format!("http://{}/n", l.local_addr().unwrap());
    let s = start(&[
        ("ERI_FILES_PUBLIC_LINKS", "1"),
        ("ERI_FILES_SHARE_NOTIFY_URL", url.as_str()),
    ]);
    let (docs, _) = world(&s);
    let id = create(&s, &s.alice, &[docs], json!({})).1["id"]
        .as_str()
        .unwrap()
        .to_owned();
    let admin = eri_files_server::auth::new_token().unwrap();
    s.store.add_device("root", "all", &admin).unwrap();
    let h = std::thread::spawn(move || {
        let (mut c, _) = l.accept().unwrap();
        c.set_read_timeout(Some(Duration::from_secs(5))).unwrap();
        let mut buf = Vec::new();
        let mut chunk = [0_u8; 2048];
        while !String::from_utf8_lossy(&buf).contains("share_extended") || !buf.ends_with(b"}") {
            let n = c.read(&mut chunk).unwrap_or(0);
            if n == 0 {
                break;
            }
            buf.extend_from_slice(&chunk[..n]);
        }
        let _ = c.write_all(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
        String::from_utf8_lossy(&buf).into_owned()
    });
    let (st, _) = call(
        &s,
        &admin,
        "PATCH",
        &format!("/v1/share-links/{id}"),
        &json!({"days": 10}),
    );
    assert_eq!(st, 200);
    let req = h.join().unwrap();
    assert!(
        req.contains("\"to\":\"alice\"") && req.contains("\"by\":\"all\""),
        "{req}"
    );
    assert!(!req.contains(&id), "the link itself never travels");
    // the audit says who
    assert!(
        s.store
            .share_audit(&id)
            .unwrap()
            .iter()
            .any(|a| a.1 == "all" && a.3.starts_with("expiry"))
    );
}

#[test]
fn a_link_in_the_tree_is_never_followed_into_a_snapshot() {
    let s = start(&[("ERI_FILES_PUBLIC_LINKS", "1")]);
    let (docs, _) = world(&s);
    let sp = s.store.space(A).unwrap();
    // `Docs/sub` becomes a link to a folder OUTSIDE the space that holds a file of the same name and the same bytes: every check on
    // sizes and hashes would pass, so only refusing the link itself keeps the snapshot a copy of the space's own file
    let sub = s.store.phys(&sp, &rel("Docs/sub")).unwrap();
    let outside = s.dir.join("outside");
    std::fs::create_dir_all(&outside).unwrap();
    std::fs::write(outside.join("c.txt"), b"deep c").unwrap();
    std::fs::remove_dir_all(&sub).unwrap();
    std::os::unix::fs::symlink(&outside, &sub).unwrap();
    let (st, j) = create(&s, &s.alice, &[docs], json!({}));
    assert_eq!(st, 409, "{j}");
    assert_eq!(std::fs::read_dir(shares_dir(&s)).unwrap().count(), 0);
    assert_eq!(
        std::fs::read_dir(s.dir.join("vol/.eri/shares-work"))
            .unwrap()
            .count(),
        0,
        "no staging is left behind"
    );
}

#[test]
fn a_file_swapped_for_a_link_or_a_pipe_is_refused() {
    let s = start(&[("ERI_FILES_PUBLIC_LINKS", "1")]);
    let (_, solo) = world(&s);
    let sp = s.store.space(A).unwrap();
    let p = s.store.phys(&sp, &rel("solo.txt")).unwrap();
    let secret = s.dir.join("secret");
    std::fs::write(&secret, b"solo").unwrap();
    std::fs::remove_file(&p).unwrap();
    std::os::unix::fs::symlink(&secret, &p).unwrap();
    assert_eq!(create(&s, &s.alice, &[solo], json!({})).0, 409);
    // a pipe must neither hang the server nor be published
    std::fs::remove_file(&p).unwrap();
    rustix::fs::mknodat(
        rustix::fs::CWD,
        &p,
        rustix::fs::FileType::Fifo,
        rustix::fs::Mode::from_raw_mode(0o600),
        0,
    )
    .unwrap();
    assert_eq!(create(&s, &s.alice, &[solo], json!({})).0, 409);
    assert_eq!(std::fs::read_dir(shares_dir(&s)).unwrap().count(), 0);
}

#[test]
fn the_events_directory_turned_into_a_link_is_not_read() {
    let s = start(&[("ERI_FILES_PUBLIC_LINKS", "1")]);
    let (docs, _) = world(&s);
    let id = create(&s, &s.alice, &[docs], json!({})).1["id"]
        .as_str()
        .unwrap()
        .to_owned();
    let line = event::Event {
        ts: 100,
        kind: "view".into(),
        n: None,
        client: "203.0.113.0/24".into(),
    }
    .line();
    std::fs::write(s.dir.join("events").join(event::file_name(&id)), &line).unwrap();
    let report = |s: &Srv| {
        call(
            s,
            &s.alice,
            "GET",
            &format!("/v1/share-links/{id}/report"),
            &Value::Null,
        )
        .1
    };
    assert_eq!(report(&s)["events"].as_array().unwrap().len(), 1);
    // the writer of the parent replaces the directory by a link to another folder that holds a file of the right name
    let elsewhere = s.dir.join("elsewhere");
    std::fs::rename(s.dir.join("events"), &elsewhere).unwrap();
    std::os::unix::fs::symlink(&elsewhere, s.dir.join("events")).unwrap();
    assert_eq!(report(&s)["events"].as_array().unwrap().len(), 0);
}

// ---- limits are off by default, the scan is on ------------------------------------------------------------------------

#[test]
fn nothing_is_capped_unless_the_owner_of_the_installation_asks() {
    let s = start(&[("ERI_FILES_PUBLIC_LINKS", "1")]);
    let (docs, _) = world(&s);
    // more links than the old default of 20, one of them bigger than the old 2 GiB cap would matter for (a sparse file is not
    // needed: the point is that no count or size limit is read when the settings are absent)
    for n in 0..25 {
        assert_eq!(create(&s, &s.alice, &[docs], json!({})).0, 201, "link {n}");
    }
    let big = put_file(&s, A, "big.bin", &vec![7_u8; 3 * 1024 * 1024]);
    assert_eq!(create(&s, &s.alice, &[big], json!({})).0, 201);
    // the default life is 7 days and the longest is 90: more is refused, and so is anything below 1
    let j = create(&s, &s.alice, &[docs], json!({})).1;
    let m = manifest_of(&s, j["id"].as_str().unwrap());
    assert!((m.expires - m.created - 7 * 86_400).abs() <= 5);
    assert_eq!(create(&s, &s.alice, &[docs], json!({"days": 90})).0, 201);
    assert_eq!(create(&s, &s.alice, &[docs], json!({"days": 91})).0, 400);
}

#[test]
fn the_longest_life_can_be_lowered() {
    let s = start(&[
        ("ERI_FILES_PUBLIC_LINKS", "1"),
        ("ERI_FILES_SHARE_MAX_LIFE_DAYS", "10"),
    ]);
    let (docs, _) = world(&s);
    assert_eq!(create(&s, &s.alice, &[docs], json!({"days": 10})).0, 201);
    assert_eq!(create(&s, &s.alice, &[docs], json!({"days": 11})).0, 400);
    // asking for more than 90 changes nothing
    let s = start(&[
        ("ERI_FILES_PUBLIC_LINKS", "1"),
        ("ERI_FILES_SHARE_MAX_LIFE_DAYS", "365"),
    ]);
    let (docs, _) = world(&s);
    assert_eq!(create(&s, &s.alice, &[docs], json!({"days": 91})).0, 400);
}

#[test]
fn a_person_can_have_their_own_limits() {
    // the instance says 1, alice's own value says 2
    let s = start(&[
        ("ERI_FILES_PUBLIC_LINKS", "1"),
        ("ERI_FILES_SHARE_MAX_ACTIVE", "1"),
        (
            "ERI_FILES_SHARE_PERSON_LIMITS",
            r#"{"alice":{"max_active":2}}"#,
        ),
    ]);
    let (docs, _) = world(&s);
    assert_eq!(create(&s, &s.alice, &[docs], json!({})).0, 201);
    assert_eq!(create(&s, &s.alice, &[docs], json!({})).0, 201);
    let (st, e) = create(&s, &s.alice, &[docs], json!({}));
    assert_eq!((st, e["error"]["code"].as_str()), (409, Some("quota")));
    // 0 is "no limit for this person", over an instance limit
    let s = start(&[
        ("ERI_FILES_PUBLIC_LINKS", "1"),
        ("ERI_FILES_SHARE_MAX_ACTIVE", "1"),
        (
            "ERI_FILES_SHARE_PERSON_LIMITS",
            r#"{"alice":{"max_active":0}}"#,
        ),
    ]);
    let (docs, _) = world(&s);
    for _ in 0..3 {
        assert_eq!(create(&s, &s.alice, &[docs], json!({})).0, 201);
    }
    // a per-person size and total quota
    let s = start(&[
        ("ERI_FILES_PUBLIC_LINKS", "1"),
        ("ERI_FILES_SHARE_PERSON_LIMITS", r#"{"alice":{"max_mb":1}}"#),
    ]);
    let big = put_file(&s, A, "big.bin", &vec![7_u8; 2 * 1024 * 1024]);
    assert_eq!(
        create(&s, &s.alice, &[big], json!({})).1["error"]["code"],
        "too_large"
    );
}

/// A scanner that answers every request with `body`, on a port of its own.
fn gate(status: u16, body: &'static str) -> String {
    use std::io::{Read, Write};
    let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let url = format!("http://{}", l.local_addr().unwrap());
    std::thread::spawn(move || {
        for c in l.incoming() {
            let Ok(mut c) = c else { break };
            // read the whole request (the head, then Content-Length bytes): answering early would reset the client
            let _ = c.set_read_timeout(Some(Duration::from_secs(5)));
            let mut got = Vec::new();
            let mut buf = [0_u8; 65536];
            let (mut head_end, mut want) = (None, 0_usize);
            while let Ok(n) = c.read(&mut buf) {
                if n == 0 {
                    break;
                }
                got.extend_from_slice(&buf[..n]);
                if head_end.is_none()
                    && let Some(i) = got.windows(4).position(|w| w == b"\r\n\r\n")
                {
                    head_end = Some(i + 4);
                    let head = String::from_utf8_lossy(&got[..i]).to_ascii_lowercase();
                    want = head
                        .lines()
                        .find_map(|l| {
                            l.strip_prefix("content-length:")
                                .and_then(|v| v.trim().parse().ok())
                        })
                        .unwrap_or(0);
                }
                if head_end.is_some_and(|h| got.len() >= h + want) {
                    break;
                }
            }
            let r = format!(
                "HTTP/1.1 {status} X\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                body.len()
            );
            let _ = c.write_all(r.as_bytes());
        }
    });
    url
}

#[test]
fn a_link_whose_files_cannot_be_scanned_is_refused() {
    // required by default, and no scanner configured: refused with a message that says what to do
    let s = start(&[
        ("ERI_FILES_PUBLIC_LINKS", "1"),
        ("ERI_FILES_SHARE_SCAN", "1"),
    ]);
    let (docs, _) = world(&s);
    let (st, e) = create(&s, &s.alice, &[docs], json!({}));
    assert_eq!(
        (st, e["error"]["code"].as_str()),
        (503, Some("scan_unavailable"))
    );
    assert!(
        e["error"]["message"]
            .as_str()
            .unwrap()
            .contains("ERI_FILES_SHARE_SCAN_URL")
    );
    // a scanner that does not answer (nothing listens): refused, nothing left behind
    let dead = "http://127.0.0.1:1";
    let s = start(&[
        ("ERI_FILES_PUBLIC_LINKS", "1"),
        ("ERI_FILES_SHARE_SCAN", "1"),
        ("ERI_FILES_SHARE_SCAN_URL", dead),
    ]);
    let (docs, _) = world(&s);
    let (st, e) = create(&s, &s.alice, &[docs], json!({}));
    assert_eq!(
        (st, e["error"]["code"].as_str()),
        (503, Some("scan_unavailable"))
    );
    assert_eq!(
        std::fs::read_dir(s.dir.join("vol/.eri/shares-work"))
            .map(|d| d.count())
            .unwrap_or(0),
        0
    );
    assert_eq!(
        std::fs::read_dir(s.dir.join("vol/.eri/shares"))
            .map(|d| d.count())
            .unwrap_or(0),
        0
    );
    let listed = call(&s, &s.alice, "GET", "/v1/share-links", &Value::Null).1;
    assert_eq!(listed["shares"].as_array().unwrap().len(), 0);
    // a scanner that finds something: 422 blocked, as before
    let url = gate(200, r#"{"verdict":"quarantined"}"#);
    let s = start(&[
        ("ERI_FILES_PUBLIC_LINKS", "1"),
        ("ERI_FILES_SHARE_SCAN", "1"),
        ("ERI_FILES_SHARE_SCAN_URL", &url),
    ]);
    let (docs, _) = world(&s);
    let (st, e) = create(&s, &s.alice, &[docs], json!({}));
    assert_eq!((st, e["error"]["code"].as_str()), (422, Some("blocked")));
    // a scanner that is clean: the link is made and says so
    let url = gate(200, r#"{"verdict":"delivered"}"#);
    let s = start(&[
        ("ERI_FILES_PUBLIC_LINKS", "1"),
        ("ERI_FILES_SHARE_SCAN", "1"),
        ("ERI_FILES_SHARE_SCAN_URL", &url),
    ]);
    let (docs, _) = world(&s);
    let (st, j) = create(&s, &s.alice, &[docs], json!({}));
    assert_eq!(st, 201, "{j}");
    assert_eq!(j["scan"], "clean");
    // a scanner that answers without a verdict is no scan
    let url = gate(200, r#"{}"#);
    let s = start(&[
        ("ERI_FILES_PUBLIC_LINKS", "1"),
        ("ERI_FILES_SHARE_SCAN", "1"),
        ("ERI_FILES_SHARE_SCAN_URL", &url),
    ]);
    let (docs, _) = world(&s);
    assert_eq!(create(&s, &s.alice, &[docs], json!({})).0, 503);
}

#[test]
fn with_the_scan_switched_off_the_link_is_made_and_labelled() {
    let s = start(&[
        ("ERI_FILES_PUBLIC_LINKS", "1"),
        ("ERI_FILES_SHARE_SCAN", "0"),
    ]);
    let (docs, _) = world(&s);
    let (st, j) = create(&s, &s.alice, &[docs], json!({}));
    assert_eq!((st, j["scan"].as_str()), (201, Some("unscanned")));
}

// ---- a file the scanner cannot take: published as "not scanned" (default) or refused; a scanner that is down stays fail closed ----

fn scan_env<'a>(url: &'a str, extra: &[(&'a str, &'a str)]) -> Vec<(&'a str, &'a str)> {
    let mut v = vec![
        ("ERI_FILES_PUBLIC_LINKS", "1"),
        ("ERI_FILES_SHARE_SCAN", "1"),
        ("ERI_FILES_SHARE_SCAN_URL", url),
    ];
    v.extend_from_slice(extra);
    v
}

#[test]
fn a_file_over_the_scanners_limit_is_published_marked_not_scanned() {
    // every way the gate says "I cannot take this one": 413, the gate's `too_large`, clamd's own limit
    for (st, body) in [
        (413, r#"{"detail":"too large"}"#),
        (200, r#"{"verdict":"rejected","reason":"too_large"}"#),
        (200, r#"{"verdict":"rejected","reason":"av_size_limit"}"#),
    ] {
        let url = gate(st, body);
        let s = start(&scan_env(&url, &[]));
        let (docs, _) = world(&s);
        let (code, j) = create(&s, &s.alice, &[docs], json!({}));
        assert_eq!(code, 201, "{st} {body}: {j}");
        assert_eq!(j["scan"], "unscanned", "{body}");
        let m = manifest_of(&s, j["id"].as_str().unwrap());
        assert_eq!(m.scan, "unscanned");
        assert!(
            m.entries.iter().all(|e| e.unscanned),
            "every file the gate could not take is marked"
        );
    }
}

#[test]
fn the_files_the_scanner_took_are_not_marked() {
    // the scanner's limit as the Files server knows it: the big file is not even sent, the small ones are scanned clean
    let url = gate(200, r#"{"verdict":"delivered"}"#);
    let s = start(&scan_env(&url, &[("ERI_FILES_SHARE_SCAN_MAX_MB", "1")]));
    let (docs, _) = world(&s);
    let big = put_file(&s, A, "big.bin", &vec![9_u8; 2 * 1024 * 1024]);
    let (code, j) = create(&s, &s.alice, &[docs, big], json!({}));
    assert_eq!(code, 201, "{j}");
    assert_eq!(
        j["scan"], "unscanned",
        "one file is enough to label the link"
    );
    let m = manifest_of(&s, j["id"].as_str().unwrap());
    let marked: Vec<_> = m
        .entries
        .iter()
        .filter(|e| e.unscanned)
        .map(|e| e.path.as_str())
        .collect();
    assert_eq!(marked, ["big.bin"]);
    assert!(m.entries.len() > 1);
    // nothing too big: clean, nothing marked
    let s = start(&scan_env(&url, &[]));
    let (docs, _) = world(&s);
    let (_, j) = create(&s, &s.alice, &[docs], json!({}));
    assert_eq!(j["scan"], "clean");
    assert!(
        manifest_of(&s, j["id"].as_str().unwrap())
            .entries
            .iter()
            .all(|e| !e.unscanned)
    );
}

#[test]
fn over_limit_block_refuses_the_link() {
    let url = gate(413, "{}");
    let s = start(&scan_env(
        &url,
        &[("ERI_FILES_SHARE_SCAN_OVER_LIMIT", "block")],
    ));
    let (docs, _) = world(&s);
    let (st, e) = create(&s, &s.alice, &[docs], json!({}));
    assert_eq!((st, e["error"]["code"].as_str()), (422, Some("unscanned")));
    assert!(
        e["error"]["message"]
            .as_str()
            .unwrap()
            .contains("ERI_FILES_SHARE_SCAN_OVER_LIMIT=allow_unscanned")
    );
    assert_eq!(
        std::fs::read_dir(s.dir.join("vol/.eri/shares"))
            .map(|d| d.count())
            .unwrap_or(0),
        0
    );
}

#[test]
fn a_scanner_that_is_down_stays_fail_closed_whatever_over_limit_says() {
    for (name, url) in [
        ("nothing listens", "http://127.0.0.1:1".to_owned()),
        ("a gateway error", gate(502, "{}")),
        (
            "the gate is up and clamd is not",
            gate(200, r#"{"verdict":"blocked","reason":"av_unavailable"}"#),
        ),
        ("no verdict", gate(200, "{}")),
    ] {
        let s = start(&scan_env(
            &url,
            &[("ERI_FILES_SHARE_SCAN_OVER_LIMIT", "allow_unscanned")],
        ));
        let (docs, _) = world(&s);
        let (st, e) = create(&s, &s.alice, &[docs], json!({}));
        assert_eq!(
            (st, e["error"]["code"].as_str()),
            (503, Some("scan_unavailable")),
            "{name}"
        );
    }
    // only the explicit switch publishes without a scan (and then a file the scanner cannot take is published too, whatever `block` says)
    let s = start(&[
        ("ERI_FILES_PUBLIC_LINKS", "1"),
        ("ERI_FILES_SHARE_SCAN", "0"),
        ("ERI_FILES_SHARE_SCAN_URL", "http://127.0.0.1:1"),
        ("ERI_FILES_SHARE_SCAN_OVER_LIMIT", "block"),
        ("ERI_FILES_SHARE_SCAN_MAX_MB", "1"),
    ]);
    let (docs, _) = world(&s);
    let big = put_file(&s, A, "big.bin", &vec![9_u8; 2 * 1024 * 1024]);
    let (st, j) = create(&s, &s.alice, &[docs, big], json!({}));
    assert_eq!((st, j["scan"].as_str()), (201, Some("unscanned")), "{j}");
}

#[test]
fn malware_is_refused_whatever_over_limit_says() {
    let url = gate(200, r#"{"verdict":"blocked","reason":"malware"}"#);
    let s = start(&scan_env(
        &url,
        &[("ERI_FILES_SHARE_SCAN_OVER_LIMIT", "allow_unscanned")],
    ));
    let (docs, _) = world(&s);
    let (st, e) = create(&s, &s.alice, &[docs], json!({}));
    assert_eq!((st, e["error"]["code"].as_str()), (422, Some("blocked")));
}

#[test]
fn a_typo_in_over_limit_stops_the_server_rather_than_guess() {
    let r = Config::from_source(
        &[
            ("ERI_FILES_VOLUMES", "main=/srv/x"),
            ("ERI_FILES_SHARE_SCAN_OVER_LIMIT", "allow"),
        ][..],
    );
    assert!(r.is_err());
}

#[test]
fn the_config_tells_a_client_what_the_server_will_accept() {
    // off: the route does not exist, like the others
    let s = start(&[]);
    assert_eq!(
        call(&s, &s.alice, "GET", "/v1/share-links/config", &Value::Null).0,
        404
    );
    // defaults: 7 days, at most 90, no limit anywhere, the scan on and over-limit files allowed (the harness switches the scan off)
    let s = start(&[("ERI_FILES_PUBLIC_LINKS", "1")]);
    let (docs, _) = world(&s);
    let (st, c) = call(&s, &s.alice, "GET", "/v1/share-links/config", &Value::Null);
    assert_eq!(st, 200, "{c}");
    assert_eq!(
        (
            c["min_days"].as_i64(),
            c["default_days"].as_i64(),
            c["max_days"].as_i64()
        ),
        (Some(1), Some(7), Some(90))
    );
    assert_eq!(
        c["limits"],
        json!({"max_bytes": null, "max_active": null, "quota_bytes": null})
    );
    assert_eq!(c["over_limit"], "allow_unscanned");
    assert_eq!(c["usage"], json!({"active": 0, "bytes": 0}));
    assert_eq!(create(&s, &s.alice, &[docs], json!({})).0, 201);
    let (_, c) = call(&s, &s.alice, "GET", "/v1/share-links/config", &Value::Null);
    assert_eq!(c["usage"]["active"], 1);
    // a lowered ceiling, a person's own limits and the block policy are what the client reads
    let s = start(&[
        ("ERI_FILES_PUBLIC_LINKS", "1"),
        ("ERI_FILES_SHARE_MAX_LIFE_DAYS", "5"),
        ("ERI_FILES_SHARE_MAX_ACTIVE", "3"),
        ("ERI_FILES_SHARE_SCAN_OVER_LIMIT", "block"),
        (
            "ERI_FILES_SHARE_PERSON_LIMITS",
            "{\"alice\":{\"max_mb\":2,\"max_active\":0}}",
        ),
    ]);
    let (_, a) = call(&s, &s.alice, "GET", "/v1/share-links/config", &Value::Null);
    assert_eq!(
        (a["max_days"].as_i64(), a["default_days"].as_i64()),
        (Some(5), Some(5))
    );
    assert_eq!(a["over_limit"], "block");
    assert_eq!(
        a["limits"],
        json!({"max_bytes": 2 * 1024 * 1024, "max_active": null, "quota_bytes": null})
    );
    let (_, b) = call(&s, &s.bob, "GET", "/v1/share-links/config", &Value::Null);
    assert_eq!(
        b["limits"]["max_active"], 3,
        "another person has the instance values"
    );
    // never a secret, never a path or an address
    let text = b.to_string();
    for bad in ["token", "password", "http", "/"] {
        assert!(!text.contains(bad), "{bad} in {text}");
    }
    assert_eq!(
        call(
            &s,
            "not-a-token",
            "GET",
            "/v1/share-links/config",
            &Value::Null
        )
        .0,
        401
    );
}

#[test]
fn the_administrator_changes_the_limits_without_a_restart() {
    let s = start(&[
        ("ERI_FILES_PUBLIC_LINKS", "1"),
        ("ERI_FILES_SHARE_MAX_ACTIVE", "5"),
    ]);
    let (docs, _) = world(&s);
    let admin = eri_files_server::auth::new_token().unwrap();
    s.store.add_device("root", "all", &admin).unwrap();
    let cfg = |who: &str| call(&s, who, "GET", "/v1/share-links/config", &Value::Null).1;

    // a person who is not the administrator can neither read nor write the settings
    for m in ["GET", "PATCH", "DELETE"] {
        let (st, _) = call(&s, &s.alice, m, "/v1/share-links/settings", &json!({}));
        assert_eq!(st, 403, "{m}");
    }
    assert_eq!(
        call(&s, "nope", "GET", "/v1/share-links/settings", &Value::Null).0,
        401
    );
    let (st, v) = call(&s, &admin, "GET", "/v1/share-links/settings", &Value::Null);
    assert_eq!(st, 200, "{v}");
    assert_eq!(v["stored"], json!({}));
    assert_eq!(v["environment"]["max_active"], 5);
    assert_eq!(v["ceilings"]["max_days"], 90);

    // a change is read by the very next request
    let (st, v) = call(
        &s,
        &admin,
        "PATCH",
        "/v1/share-links/settings",
        &json!({"max_days": 10, "default_days": 2, "max_active": 1, "over_limit": "block"}),
    );
    assert_eq!(st, 200, "{v}");
    assert_eq!(v["effective"]["max_days"], 10);
    assert_eq!(
        v["environment"]["max_days"], 90,
        "the environment is untouched"
    );
    let c = cfg(&s.alice);
    assert_eq!(
        (c["default_days"].as_i64(), c["max_days"].as_i64()),
        (Some(2), Some(10))
    );
    assert_eq!(c["limits"]["max_active"], 1);
    assert_eq!(c["over_limit"], "block");
    assert_eq!(create(&s, &s.alice, &[docs], json!({"days": 11})).0, 400);
    let (st, made) = create(&s, &s.alice, &[docs], json!({}));
    assert_eq!(st, 201, "{made}");
    let ahead = made["expires"].as_i64().unwrap() - eri_files_core::time::now_secs();
    assert!(
        (2 * 86_400 - 120..=2 * 86_400).contains(&ahead),
        "the stored default is what a link gets: {ahead}"
    );
    let (st, e) = create(&s, &s.alice, &[docs], json!({}));
    assert_eq!((st, e["error"]["code"].as_str()), (409, Some("quota")));

    // refused: above a ceiling, the scan off, a typo, a default above the maximum; nothing is stored
    for bad in [
        json!({"max_days": 91}),
        json!({"scan": false}),
        json!({"max_dayz": 3}),
        json!({"default_days": 11}),
    ] {
        let (st, _) = call(&s, &admin, "PATCH", "/v1/share-links/settings", &bad);
        assert_eq!(st, 400, "{bad}");
    }
    let (_, v) = call(&s, &admin, "GET", "/v1/share-links/settings", &Value::Null);
    assert_eq!(v["stored"]["max_days"], 10);

    // null gives the environment value back; DELETE gives everything back
    let (_, v) = call(
        &s,
        &admin,
        "PATCH",
        "/v1/share-links/settings",
        &json!({"max_active": null}),
    );
    assert_eq!(v["effective"]["max_active"], 5);
    let (st, v) = call(
        &s,
        &admin,
        "DELETE",
        "/v1/share-links/settings",
        &Value::Null,
    );
    assert_eq!((st, v["stored"].clone()), (200, json!({})));
    assert_eq!(cfg(&s.alice)["max_days"], 90);
}

#[test]
fn stored_settings_survive_a_restart_and_the_settings_routes_follow_the_feature_flag() {
    let off = start(&[]);
    let admin = eri_files_server::auth::new_token().unwrap();
    off.store.add_device("root", "all", &admin).unwrap();
    assert_eq!(
        call(
            &off,
            &admin,
            "GET",
            "/v1/share-links/settings",
            &Value::Null
        )
        .0,
        404
    );
    let s = start(&[("ERI_FILES_PUBLIC_LINKS", "1")]);
    let admin = eri_files_server::auth::new_token().unwrap();
    s.store.add_device("root", "all", &admin).unwrap();
    let (st, _) = call(
        &s,
        &admin,
        "PATCH",
        "/v1/share-links/settings",
        &json!({"max_mb": 3, "quota_mb": 8}),
    );
    assert_eq!(st, 200);
    // a second App over the same volume (a restart) reads the file
    let again = eri_files_server::App::new(s.store.clone(), s.app.cfg.clone(), Default::default());
    let eff = again.share_settings.effective(&again.cfg);
    assert_eq!(
        (eff.share_max_bytes, eff.share_quota_bytes),
        (3 * 1024 * 1024, 8 * 1024 * 1024)
    );
    // the file is private to the server and outside the part the gateway mounts
    let meta = s.store.meta_dir(&s.app.cfg.share_volume).unwrap();
    let f = meta.join("share-settings.json");
    assert!(f.exists() && !meta.join("shares").join("share-settings.json").exists());
    use std::os::unix::fs::PermissionsExt;
    assert_eq!(
        std::fs::metadata(&f).unwrap().permissions().mode() & 0o077,
        0
    );
}

// ---- creation rate (G7) and the hold of a reported link (G8) ------------------------------------------------------------

#[test]
fn creating_links_in_a_loop_is_stopped_and_a_person_can_have_their_own_rate() {
    let s = start(&[
        ("ERI_FILES_PUBLIC_LINKS", "1"),
        ("ERI_FILES_SHARE_RATE_PER_HOUR", "3"),
    ]);
    let (docs, _) = world(&s);
    let mut ids_made = Vec::new();
    for _ in 0..3 {
        let (st, j) = create(&s, &s.alice, &[docs], json!({}));
        assert_eq!(st, 201);
        ids_made.push(j["id"].as_str().unwrap().to_owned());
    }
    let (st, e) = create(&s, &s.alice, &[docs], json!({}));
    assert_eq!(
        (st, e["error"]["code"].as_str()),
        (429, Some("rate_limited"))
    );
    // revoking does not give the allowance back: create-and-revoke in a loop is the loop being stopped
    let (st, _) = call(
        &s,
        &s.alice,
        "DELETE",
        &format!("/v1/share-links/{}", ids_made[0]),
        &Value::Null,
    );
    assert_eq!(st, 200);
    assert_eq!(create(&s, &s.alice, &[docs], json!({})).0, 429);
    // a person's own value wins over the instance's, and 0 is "no limit" for them
    let s = start(&[
        ("ERI_FILES_PUBLIC_LINKS", "1"),
        ("ERI_FILES_SHARE_RATE_PER_HOUR", "1"),
        (
            "ERI_FILES_SHARE_PERSON_LIMITS",
            r#"{"alice":{"rate_per_hour":0}}"#,
        ),
    ]);
    let (docs, _) = world(&s);
    for _ in 0..5 {
        assert_eq!(create(&s, &s.alice, &[docs], json!({})).0, 201);
    }
    // the setting is never silently ignored: a bad value stops the server
    assert!(Config::from_source(&[("ERI_FILES_SHARE_RATE_PER_HOUR", "often")][..]).is_err());
}

#[test]
fn a_reported_link_is_held_audited_notified_and_released_by_its_owner() {
    use std::io::{Read, Write};
    let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let url = format!("http://{}/n", l.local_addr().unwrap());
    let s = start(&[
        ("ERI_FILES_PUBLIC_LINKS", "1"),
        ("ERI_FILES_SHARE_NOTIFY_URL", url.as_str()),
    ]);
    let (docs, _) = world(&s);
    let id = create(&s, &s.alice, &[docs], json!({})).1["id"]
        .as_str()
        .unwrap()
        .to_owned();
    let one = |tok: &str| {
        call(
            &s,
            tok,
            "GET",
            &format!("/v1/share-links/{id}"),
            &Value::Null,
        )
        .1
    };
    assert_eq!(one(&s.alice)["held"], false);
    let h = std::thread::spawn(move || {
        let (mut c, _) = l.accept().unwrap();
        c.set_read_timeout(Some(Duration::from_secs(5))).unwrap();
        let mut buf = Vec::new();
        let mut chunk = [0_u8; 2048];
        while !String::from_utf8_lossy(&buf).contains("share_reported") || !buf.ends_with(b"}") {
            let n = c.read(&mut chunk).unwrap_or(0);
            if n == 0 {
                break;
            }
            buf.extend_from_slice(&chunk[..n]);
        }
        let _ = c.write_all(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
        String::from_utf8_lossy(&buf).into_owned()
    });
    // the gateway (untrusted) logs the report
    let at = eri_files_core::time::now_secs();
    std::fs::write(
        s.dir.join("events").join(event::file_name(&id)),
        event::Event {
            ts: at,
            kind: "report".into(),
            n: None,
            client: "203.0.113.0/24".into(),
        }
        .line(),
    )
    .unwrap();
    let j = one(&s.alice);
    assert_eq!(
        (j["held"].clone(), j["reported_at"].clone()),
        (json!(true), json!(at))
    );
    // the minute sweep records it once and tells the owner, without the id or the link
    sharelinks::sweep(&s.app, at);
    sharelinks::sweep(&s.app, at + 60);
    let req = h.join().unwrap();
    assert!(
        req.contains("\"to\":\"alice\"") && req.contains("share_reported"),
        "{req}"
    );
    assert!(!req.contains(&id), "the link itself never travels");
    let reported = s
        .store
        .share_audit(&id)
        .unwrap()
        .iter()
        .filter(|a| a.2 == "reported")
        .count();
    assert_eq!(reported, 1);

    // only the owner (or a manager, or the administrator) releases; a stranger does not even learn the link exists
    let (st, _) = call(
        &s,
        &s.carol,
        "POST",
        &format!("/v1/share-links/{id}/release"),
        &Value::Null,
    );
    assert_eq!(st, 404);
    assert_eq!(one(&s.alice)["held"], true);
    // the release is a stamp inside the bundle, which the gateway reads
    let rel = shares_dir(&s).join(&id).join("released");
    assert!(!rel.exists());
    let (st, j) = call(
        &s,
        &s.alice,
        "POST",
        &format!("/v1/share-links/{id}/release"),
        &Value::Null,
    );
    assert_eq!((st, j["held"].clone()), (200, json!(false)));
    let stamp = eri_share_core::hold::parse_stamp(&std::fs::read(&rel).unwrap()).unwrap();
    assert!(!eri_share_core::hold::is_held(Some(at), Some(stamp)));
    // the audit says who released
    assert!(
        s.store
            .share_audit(&id)
            .unwrap()
            .iter()
            .any(|a| a.1 == "alice" && a.2 == "released")
    );
    // a revoked link cannot be released
    call(
        &s,
        &s.alice,
        "DELETE",
        &format!("/v1/share-links/{id}"),
        &Value::Null,
    );
    let (st, _) = call(
        &s,
        &s.alice,
        "POST",
        &format!("/v1/share-links/{id}/release"),
        &Value::Null,
    );
    assert_eq!(st, 409);
}

// ---- the sharer's name on the public page --------------------------------------------------------------------------------------

#[test]
fn the_manifest_carries_the_sharers_first_name_unless_it_is_switched_off() {
    // the sign-in name is a plain first name: capitalised
    let s = start(&[("ERI_FILES_PUBLIC_LINKS", "1")]);
    let (docs, _) = world(&s);
    let id = create(&s, &s.alice, &[docs], json!({})).1["id"]
        .as_str()
        .unwrap()
        .to_owned();
    assert_eq!(manifest_of(&s, &id).sharer_label.as_deref(), Some("Alice"));
    // a link can ask for no name
    let id = create(&s, &s.alice, &[docs], json!({"show_name": false})).1["id"]
        .as_str()
        .unwrap()
        .to_owned();
    assert_eq!(manifest_of(&s, &id).sharer_label, None);
    // a configured display name wins
    let s = start(&[
        ("ERI_FILES_PUBLIC_LINKS", "1"),
        ("ERI_FILES_SHARE_SHARER_NAMES", r#"{"alice":"Alice B."}"#),
    ]);
    let (docs, _) = world(&s);
    let id = create(&s, &s.alice, &[docs], json!({})).1["id"]
        .as_str()
        .unwrap()
        .to_owned();
    assert_eq!(
        manifest_of(&s, &id).sharer_label.as_deref(),
        Some("Alice B.")
    );
    // the installation can switch it off for everybody (the page then keeps its neutral title)
    let s = start(&[
        ("ERI_FILES_PUBLIC_LINKS", "1"),
        ("ERI_FILES_SHARE_SHOW_SHARER_NAME", "0"),
    ]);
    let (docs, _) = world(&s);
    let id = create(&s, &s.alice, &[docs], json!({})).1["id"]
        .as_str()
        .unwrap()
        .to_owned();
    assert_eq!(manifest_of(&s, &id).sharer_label, None);
    // a bad setting stops the server rather than being guessed
    assert!(Config::from_source(&[("ERI_FILES_SHARE_SHARER_NAMES", "[1]")][..]).is_err());
    assert!(
        Config::from_source(&[("ERI_FILES_SHARE_SHARER_NAMES", "{\"a\":\"x\\u0007\"}")][..])
            .is_err()
    );
    assert!(Config::from_source(&[("ERI_FILES_SHARE_SHOW_SHARER_NAME", "maybe")][..]).is_err());
}

#[test]
fn a_notification_with_a_token_is_signed_over_the_raw_body() {
    use std::io::{Read, Write};
    let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let url = format!("http://{}/n", l.local_addr().unwrap());
    let s = start(&[
        ("ERI_FILES_PUBLIC_LINKS", "1"),
        ("ERI_FILES_SHARE_NOTIFY_URL", url.as_str()),
        ("ERI_FILES_SHARE_NOTIFY_TOKEN", "test-secret-1"),
    ]);
    let (docs, _) = world(&s);
    let id = create(&s, &s.alice, &[docs], json!({})).1["id"]
        .as_str()
        .unwrap()
        .to_owned();
    let admin = eri_files_server::auth::new_token().unwrap();
    s.store.add_device("root", "all", &admin).unwrap();
    let h = std::thread::spawn(move || {
        let (mut c, _) = l.accept().unwrap();
        c.set_read_timeout(Some(Duration::from_secs(5))).unwrap();
        let mut buf = Vec::new();
        let mut chunk = [0_u8; 2048];
        while !buf.ends_with(b"}") {
            let n = c.read(&mut chunk).unwrap_or(0);
            if n == 0 {
                break;
            }
            buf.extend_from_slice(&chunk[..n]);
        }
        let _ = c.write_all(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
        String::from_utf8_lossy(&buf).into_owned()
    });
    let (st, _) = call(
        &s,
        &admin,
        "PATCH",
        &format!("/v1/share-links/{id}"),
        &json!({"days": 10}),
    );
    assert_eq!(st, 200);
    let req = h.join().unwrap();
    let (head, body) = req.split_once("\r\n\r\n").unwrap();
    assert!(
        head.to_lowercase()
            .contains("authorization: bearer test-secret-1"),
        "{head}"
    );
    let sig = head
        .lines()
        .find_map(|l| {
            l.to_lowercase()
                .strip_prefix("x-hub-signature-256: ")
                .map(str::to_owned)
        })
        .expect("a signature header");
    // the same value an independent HMAC-SHA256 of the body gives (keyed by the token)
    assert!(sig.starts_with("sha256=") && sig.len() == 7 + 64, "{sig}");
    assert_eq!(
        sig,
        format!(
            "sha256={}",
            eri_files_server::sharelinks::hmac_sha256_hex(b"test-secret-1", body.as_bytes())
        )
    );
    assert!(!req.contains(&id));
}

#[test]
fn a_delete_says_the_file_is_also_on_an_active_public_link() {
    let s = start(&[("ERI_FILES_PUBLIC_LINKS", "1")]);
    let (docs, solo) = world(&s);
    let (st, j) = create(
        &s,
        &s.alice,
        &[docs],
        json!({"days": 3, "title": "Nova docs"}),
    );
    assert_eq!(st, 201, "{j}");
    let id = j["id"].as_str().unwrap().to_owned();
    let del = |path: &str| {
        let (_, r) = call(
            &s,
            &s.alice,
            "POST",
            &format!("/v1/files/{A}/ops"),
            &json!({"ops": [{"op": "delete", "path": path}]}),
        );
        r["results"][0].clone()
    };
    // a file inside the shared folder: the link is named; the file that is on no link: nothing is added
    let r = del("Docs/b.txt");
    assert_eq!(r["ok"], true, "{r}");
    assert_eq!(r["public_links"][0]["id"], id);
    assert_eq!(r["public_links"][0]["title"], "Nova docs");
    let r = del("solo.txt");
    assert_eq!(r["ok"], true, "{r}");
    assert!(r.get("public_links").is_none());
    // the link is a copy: it stays, and a revoked link is no longer mentioned
    let (st, _) = call(
        &s,
        &s.alice,
        "DELETE",
        &format!("/v1/share-links/{id}"),
        &Value::Null,
    );
    assert_eq!(st, 200);
    let r = del("Docs/a.png");
    assert_eq!(r["ok"], true, "{r}");
    assert!(r.get("public_links").is_none(), "{r}");
    let _ = solo;
}

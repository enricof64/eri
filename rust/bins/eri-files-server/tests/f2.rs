// SPDX-License-Identifier: MPL-2.0
//! F2 over real HTTP: search, folder pages, thumbnails and previews, with the isolation between spaces
//! (tokens, identity-header aliases, shared scopes) and the bounds on decoding.

use eri_files_core::httpc;
use eri_files_core::{Actor, Base, Put, Store, StoreConfig};
use eri_files_server::config::Config;
use eri_files_server::{App, router};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Duration;

struct Srv {
    base: String,
    app: Arc<App>,
    store: Arc<Store>,
    dir: PathBuf,
    alice: String,
    bob: String,
    _rt: tokio::runtime::Runtime,
}

fn png(w: u32, h: u32, c: [u8; 3]) -> Vec<u8> {
    let img = image::RgbImage::from_pixel(w, h, image::Rgb(c));
    let mut out = std::io::Cursor::new(Vec::new());
    img.write_to(&mut out, image::ImageFormat::Png).unwrap();
    out.into_inner()
}

fn crc32(data: &[u8]) -> u32 {
    let mut c = 0xffff_ffff_u32;
    for b in data {
        c ^= u32::from(*b);
        for _ in 0..8 {
            c = if c & 1 == 1 {
                (c >> 1) ^ 0xedb8_8320
            } else {
                c >> 1
            };
        }
    }
    !c
}

/// A PNG whose header claims `w` x `h` and that holds no real pixel data: what a decompression bomb
/// looks like to a decoder that trusts the header.
fn png_bomb(w: u32, h: u32) -> Vec<u8> {
    let mut v = vec![0x89, b'P', b'N', b'G', 0x0d, 0x0a, 0x1a, 0x0a];
    let mut ihdr = Vec::new();
    ihdr.extend_from_slice(&w.to_be_bytes());
    ihdr.extend_from_slice(&h.to_be_bytes());
    ihdr.extend_from_slice(&[8, 2, 0, 0, 0]);
    let mut chunk = b"IHDR".to_vec();
    chunk.extend_from_slice(&ihdr);
    v.extend_from_slice(&13_u32.to_be_bytes());
    v.extend_from_slice(&chunk);
    v.extend_from_slice(&crc32(&chunk).to_be_bytes());
    // a well-formed but empty IDAT and the end marker: the decoder reads the header, finds nothing
    for (kind, body) in [
        (
            b"IDAT",
            vec![0x78_u8, 0x9c, 0x03, 0x00, 0x00, 0x00, 0x00, 0x01],
        ),
        (b"IEND", vec![]),
    ] {
        let mut c = kind.to_vec();
        c.extend_from_slice(&body);
        v.extend_from_slice(&u32::try_from(body.len()).unwrap().to_be_bytes());
        v.extend_from_slice(&c);
        v.extend_from_slice(&crc32(&c).to_be_bytes());
    }
    v
}

fn put(store: &Store, space: &str, path: &str, data: &[u8]) -> [u8; 16] {
    let sp = store.space(space).unwrap();
    let st = store.stage_path(&sp);
    std::fs::write(&st, data).unwrap();
    let a = Actor::new("test");
    let rel: Vec<String> = path.split('/').map(str::to_owned).collect();
    store
        .commit_put(&sp, &rel, &st, &Put::new(&Base::Any, &a))
        .unwrap()
        .uid
}

fn uid_str(u: &[u8; 16]) -> String {
    uuid_like(u)
}
fn uuid_like(u: &[u8; 16]) -> String {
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

fn start(workers: &str, trusted: bool) -> Srv {
    let dir = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join(format!(
            "erif-f2-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
    std::fs::create_dir_all(&dir).unwrap();
    let map = dir.join("identity.json");
    std::fs::write(
        &map,
        r#"{"alice@example.com":"alice","bob@example.com":"bob"}"#,
    )
    .unwrap();
    let vol = format!("main={}", dir.join("vol").display());
    let mapp = map.display().to_string();
    let cfg = Config::from_source(
        &[
            ("ERI_FILES_VOLUMES", vol.as_str()),
            ("ERI_FILES_RESERVE_MB", "0"),
            ("ERI_FILES_THUMB_WORKERS", workers),
            ("ERI_FILES_IDENTITY_MAP_FILE", mapp.as_str()),
            ("ERI_FILES_IDENTITY_SHARED_SCOPES", "family"),
        ][..],
    )
    .unwrap();
    std::fs::create_dir_all(dir.join("vol")).unwrap();
    let store = Arc::new(Store::open(cfg.volumes.clone(), StoreConfig::default()).unwrap());
    for (n, scope) in [
        ("personal-alice", "alice"),
        ("personal-bob", "bob"),
        ("family-home", "family"),
    ] {
        store.add_space(n, "personal", scope, "main", None).unwrap();
    }
    let (alice, bob) = (
        eri_files_server::auth::new_token().unwrap(),
        eri_files_server::auth::new_token().unwrap(),
    );
    store.add_device("alice-phone", "alice", &alice).unwrap();
    store.add_device("bob-phone", "bob", &bob).unwrap();
    let app = Arc::new(App::new(store.clone(), cfg, Default::default()));
    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()
        .unwrap();
    let l = rt
        .block_on(tokio::net::TcpListener::bind("127.0.0.1:0"))
        .unwrap();
    let addr = l.local_addr().unwrap();
    let a2 = app.clone();
    rt.spawn(async move {
        let _ = axum::serve(l, router(a2, trusted)).await;
    });
    Srv {
        base: format!("http://{addr}"),
        app,
        store,
        dir,
        alice,
        bob,
        _rt: rt,
    }
}

fn get(s: &Srv, token: &str, path: &str) -> httpc::Resp {
    get_h(s, &[("Authorization", &format!("Bearer {token}"))], path)
}
fn get_h(s: &Srv, h: &[(&str, &str)], path: &str) -> httpc::Resp {
    httpc::request(
        "GET",
        &format!("{}{path}", s.base),
        h,
        b"",
        Duration::from_secs(30),
        32 * 1024 * 1024,
    )
    .unwrap()
}
fn json(r: &httpc::Resp) -> serde_json::Value {
    serde_json::from_slice(&r.body).unwrap_or_default()
}
fn names(r: &httpc::Resp) -> Vec<String> {
    json(r)["items"]
        .as_array()
        .unwrap()
        .iter()
        .map(|i| i["name"].as_str().unwrap().to_owned())
        .collect()
}

impl Drop for Srv {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

#[test]
fn search_is_per_caller_diacritics_blind_and_never_crosses_spaces() {
    let s = start("2", false);
    put(&s.store, "personal-alice", "Caf\u{e9} menu.txt", b"a");
    put(&s.store, "personal-alice", "invoice.pdf", b"a");
    put(&s.store, "personal-bob", "bob cafe secret.txt", b"b");
    put(&s.store, "family-home", "family cafe photo.txt", b"f");
    let r = get(&s, &s.alice, "/v1/files/search?q=CAFE");
    assert_eq!(r.status, 200, "{}", r.text());
    let n = names(&r);
    // a device token reaches its own scope only (the shared `family` scope is granted by the identity header)
    assert_eq!(n, ["Caf\u{e9} menu.txt"], "{n:?}");
    // the space of each hit is named, and bob's file is not there
    assert!(!r.text().contains("secret"));
    // naming another person's space is "no such space", the same answer as a space that does not exist
    let r = get(&s, &s.alice, "/v1/files/search?q=cafe&space=personal-bob");
    assert_eq!(r.status, 404);
    let r = get(&s, &s.alice, "/v1/files/search?q=cafe&space=nonexistent");
    assert_eq!(r.status, 404);
    let r = get(&s, &s.alice, "/v1/files/personal-bob/search?q=cafe");
    assert_eq!(r.status, 404);
    let r = get(&s, &s.bob, "/v1/files/search?q=cafe");
    assert_eq!(names(&r), ["bob cafe secret.txt"]);
    assert_eq!(get(&s, &s.alice, "/v1/files/search?q=").status, 400);
    assert_eq!(get_h(&s, &[], "/v1/files/search?q=cafe").status, 401);
}

#[test]
fn aliases_the_identity_header_and_shared_scopes_reach_exactly_their_spaces() {
    // the internal listener trusts the identity header; an e-mail is an alias of a scope
    let s = start("2", true);
    put(&s.store, "personal-alice", "alice-only.txt", b"a");
    put(&s.store, "personal-bob", "bob-only.txt", b"b");
    put(&s.store, "family-home", "shared.txt", b"f");
    let by = |who: &str, q: &str| get_h(&s, &[("X-Eri-User", who)], q);
    // Alice's e-mail maps to `alice`, and the installation's shared scope `family` is added
    let r = by("Alice@Example.com", "/v1/files/search?q=only");
    assert_eq!(names(&r), ["alice-only.txt"]);
    let r = by("alice@example.com", "/v1/files/search?q=shared");
    assert_eq!(names(&r), ["shared.txt"]);
    // an e-mail with no alias is refused; a bare name is the scope itself and nothing else
    assert_eq!(
        by("mallory@example.com", "/v1/files/search?q=only").status,
        401
    );
    let r = by("bob", "/v1/files/search?q=only");
    assert_eq!(names(&r), ["bob-only.txt"]);
    // bob's item through alice's space and alice's alias: not found, in every route
    let bob_uid = s
        .store
        .lookup(
            s.store.space("personal-bob").unwrap().id,
            &["bob-only.txt".to_owned()],
        )
        .unwrap()
        .unwrap()
        .uid;
    for route in ["content", "thumb", "preview"] {
        let u = format!(
            "/v1/files/personal-alice/items/{}/{route}",
            uid_str(&bob_uid)
        );
        assert_eq!(by("alice@example.com", &u).status, 404, "{route}");
        let u = format!("/v1/files/personal-bob/items/{}/{route}", uid_str(&bob_uid));
        assert_eq!(
            by("alice@example.com", &u).status,
            404,
            "{route} by the real space"
        );
    }
}

#[test]
fn cross_space_item_ids_are_not_found_for_content_thumb_preview_and_listing() {
    let s = start("2", false);
    let bob_img = put(&s.store, "personal-bob", "pic.png", &png(40, 40, [9, 9, 9]));
    let bob_txt = put(&s.store, "personal-bob", "note.txt", b"private words");
    let bob_dir = s
        .store
        .commit_mkdir(
            &s.store.space("personal-bob").unwrap(),
            &["Folder".to_owned()],
            &Actor::new("t"),
        )
        .unwrap();
    // bob can read his own
    let r = get(
        &s,
        &s.bob,
        &format!("/v1/files/personal-bob/items/{}/thumb", uid_str(&bob_img)),
    );
    assert_eq!(r.status, 200);
    // alice cannot, through her own space or through bob's
    for (space, who) in [("personal-alice", &s.alice), ("personal-bob", &s.alice)] {
        for (uid, route) in [
            (&bob_img, "thumb"),
            (&bob_img, "preview"),
            (&bob_img, "content"),
            (&bob_txt, "preview"),
            (&bob_txt, "content"),
        ] {
            let r = get(
                &s,
                who,
                &format!("/v1/files/{space}/items/{}/{route}", uid_str(uid)),
            );
            assert_eq!(r.status, 404, "{space} {route}");
            assert!(!r.text().contains("private words"));
        }
    }
    // a folder of another space as `parent` of a page of mine
    let r = get(
        &s,
        &s.alice,
        &format!(
            "/v1/files/personal-alice/tree?parent={}",
            uid_str(&bob_dir.uid)
        ),
    );
    assert_eq!(r.status, 404);
}

#[test]
fn folder_pages_follow_the_cursor_to_the_end() {
    let s = start("2", false);
    for i in 0..7 {
        put(&s.store, "personal-alice", &format!("f{i}.txt"), b"x");
    }
    let mut seen = Vec::new();
    let mut after = String::new();
    let mut pages = 0;
    loop {
        let r = get(
            &s,
            &s.alice,
            &format!("/v1/files/personal-alice/tree?limit=3&after={after}"),
        );
        assert_eq!(r.status, 200, "{}", r.text());
        seen.extend(names(&r));
        pages += 1;
        match json(&r)["next"].as_str() {
            Some(n) => after = n.to_owned(),
            None => break,
        }
    }
    assert_eq!(pages, 3);
    assert_eq!(
        seen,
        (0..7).map(|i| format!("f{i}.txt")).collect::<Vec<_>>()
    );
}

#[test]
fn a_thumbnail_is_a_small_jpeg_cached_by_content_and_revalidated() {
    let s = start("2", false);
    let u = put(
        &s.store,
        "personal-alice",
        "big.png",
        &png(900, 600, [200, 10, 10]),
    );
    let url = format!(
        "/v1/files/personal-alice/items/{}/thumb?size=128",
        uid_str(&u)
    );
    let r = get(&s, &s.alice, &url);
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(r.header("content-type"), Some("image/jpeg"));
    assert_eq!(r.header("x-content-type-options"), Some("nosniff"));
    assert!(r.header("cache-control").unwrap().contains("private"));
    let img = image::load_from_memory(&r.body).unwrap();
    assert_eq!(img.width().max(img.height()), 128);
    let first = s
        .app
        .media
        .started
        .load(std::sync::atomic::Ordering::SeqCst);
    assert_eq!(first, 1);
    // the cache is on disk, outside the tree, keyed by content
    let cached: Vec<_> = walk(&s.dir.join("vol/.eri/thumbs"));
    assert_eq!(cached.len(), 1, "{cached:?}");
    // the second request is a cache hit: no decode
    assert_eq!(get(&s, &s.alice, &url).status, 200);
    assert_eq!(
        s.app
            .media
            .started
            .load(std::sync::atomic::Ordering::SeqCst),
        1
    );
    // the same bytes under another name and in another space share the entry and cost no decode
    let u2 = put(
        &s.store,
        "personal-bob",
        "copy.png",
        &png(900, 600, [200, 10, 10]),
    );
    let r2 = get(
        &s,
        &s.bob,
        &format!(
            "/v1/files/personal-bob/items/{}/thumb?size=128",
            uid_str(&u2)
        ),
    );
    assert_eq!(r2.status, 200);
    assert_eq!(
        s.app
            .media
            .started
            .load(std::sync::atomic::Ordering::SeqCst),
        1
    );
    // revalidation
    let etag = r.header("etag").unwrap().to_owned();
    let r3 = get_h(
        &s,
        &[
            ("Authorization", &format!("Bearer {}", s.alice)),
            ("If-None-Match", &etag),
        ],
        &url,
    );
    assert_eq!(r3.status, 304);
    // sizes are a closed set
    assert_eq!(
        get(&s, &s.alice, &url.replace("size=128", "size=100000")).status,
        400
    );
    // the scanner and verify do not see the cache as content
    assert_eq!(s.store.names_inconsistent().unwrap(), 0);
}

fn walk(p: &Path) -> Vec<PathBuf> {
    let mut v = Vec::new();
    if let Ok(rd) = std::fs::read_dir(p) {
        for e in rd.flatten() {
            if e.path().is_dir() {
                v.extend(walk(&e.path()));
            } else {
                v.push(e.path());
            }
        }
    }
    v
}

#[test]
fn hostile_or_unsuitable_files_are_refused_before_they_are_decoded() {
    let s = start("2", false);
    let bomb = put(
        &s.store,
        "personal-alice",
        "bomb.png",
        &png_bomb(30_000, 30_000),
    );
    let fake = put(
        &s.store,
        "personal-alice",
        "fake.png",
        b"this is not a picture at all",
    );
    let svg = put(
        &s.store,
        "personal-alice",
        "x.svg",
        b"<svg onload=alert(1)/>",
    );
    let zip = put(&s.store, "personal-alice", "a.zip", b"PK\x03\x04");
    let t = |u: &[u8; 16], route: &str| {
        get(
            &s,
            &s.alice,
            &format!("/v1/files/personal-alice/items/{}/{route}", uid_str(u)),
        )
        .status
    };
    assert_eq!(
        t(&bomb, "thumb"),
        422,
        "30,000 x 30,000 px is refused from the header"
    );
    assert_eq!(t(&bomb, "preview"), 422);
    assert_eq!(t(&fake, "thumb"), 415);
    assert_eq!(
        t(&svg, "thumb"),
        415,
        "no SVG is ever passed through or rendered"
    );
    assert_eq!(t(&svg, "preview"), 415);
    assert_eq!(t(&zip, "preview"), 415);
    assert_eq!(
        s.app
            .media
            .decoded
            .load(std::sync::atomic::Ordering::SeqCst),
        0,
        "no pixel was decoded"
    );
}

#[test]
fn previews_of_text_markdown_images_and_the_pdf_left_to_the_browser() {
    let s = start("2", false);
    let long = "line\n".repeat(30_000);
    let t = put(&s.store, "personal-alice", "log.txt", long.as_bytes());
    let m = put(
        &s.store,
        "personal-alice",
        "readme.md",
        b"# Title\n\n<script>x</script>",
    );
    let bin = put(&s.store, "personal-alice", "data.txt", b"ab\0cd");
    let pdf = put(&s.store, "personal-alice", "doc.pdf", b"%PDF-1.4");
    let img = put(
        &s.store,
        "personal-alice",
        "wide.png",
        &png(3000, 1000, [1, 2, 3]),
    );
    let p = |u: &[u8; 16]| {
        get(
            &s,
            &s.alice,
            &format!("/v1/files/personal-alice/items/{}/preview", uid_str(u)),
        )
    };
    let r = p(&t);
    assert_eq!(r.status, 200);
    assert_eq!(r.header("x-preview-truncated"), Some("1"));
    assert_eq!(r.header("x-preview-kind"), Some("text"));
    assert_eq!(r.body.len(), 64 * 1024);
    assert_eq!(r.header("content-type"), Some("text/plain; charset=utf-8"));
    assert!(
        r.header("content-security-policy")
            .unwrap()
            .contains("sandbox")
    );
    let r = p(&m);
    assert_eq!(r.header("x-preview-kind"), Some("markdown"));
    assert_eq!(r.header("x-preview-truncated"), Some("0"));
    assert_eq!(p(&bin).status, 415);
    let r = p(&pdf);
    assert_eq!(r.status, 415);
    assert!(r.text().contains("client_render"));
    let r = p(&img);
    assert_eq!(r.status, 200);
    assert_eq!(r.header("x-preview-kind"), Some("image"));
    let i = image::load_from_memory(&r.body).unwrap();
    assert_eq!((i.width(), i.height()), (1600, 533));
}

#[test]
fn decoding_is_bounded_by_the_worker_count_and_a_dropped_request_never_starts() {
    let s = start("2", false);
    s.app
        .media
        .test_delay_ms
        .store(250, std::sync::atomic::Ordering::SeqCst);
    let mut urls = Vec::new();
    for i in 0..8_u8 {
        let u = put(
            &s.store,
            "personal-alice",
            &format!("i{i}.png"),
            &png(64, 64, [i * 10, 3, 3]),
        );
        urls.push(format!(
            "/v1/files/personal-alice/items/{}/thumb?size=128",
            uid_str(&u)
        ));
    }
    std::thread::scope(|sc| {
        let hs: Vec<_> = urls
            .iter()
            .map(|u| sc.spawn(|| get(&s, &s.alice, u).status))
            .collect();
        for h in hs {
            assert_eq!(h.join().unwrap(), 200);
        }
    });
    let peak = s.app.media.peak.load(std::sync::atomic::Ordering::SeqCst);
    assert!(peak <= 2, "at most 2 decodes at once, saw {peak}");
    assert_eq!(
        s.app
            .media
            .started
            .load(std::sync::atomic::Ordering::SeqCst),
        8
    );
}

#[test]
fn a_client_that_leaves_while_queued_costs_no_decode() {
    let s = start("1", false);
    s.app
        .media
        .test_delay_ms
        .store(2500, std::sync::atomic::Ordering::SeqCst);
    let mut urls = Vec::new();
    for i in 0..4_u8 {
        let u = put(
            &s.store,
            "personal-alice",
            &format!("q{i}.png"),
            &png(64, 64, [i * 20, 9, 9]),
        );
        urls.push(format!(
            "/v1/files/personal-alice/items/{}/thumb?size=128",
            uid_str(&u)
        ));
    }
    let tok = s.alice.clone();
    let base = s.base.clone();
    std::thread::scope(|sc| {
        // the first request takes the only permit
        let first = sc.spawn(|| get(&s, &tok, &urls[0]).status);
        // wait (bounded) until it really holds the only permit: no guess about scheduling
        for _ in 0..500 {
            if s.app
                .media
                .running
                .load(std::sync::atomic::Ordering::SeqCst)
                == 1
            {
                break;
            }
            std::thread::sleep(Duration::from_millis(10));
        }
        assert_eq!(
            s.app
                .media
                .running
                .load(std::sync::atomic::Ordering::SeqCst),
            1
        );
        // three more queue behind it and give up after 200 ms (the connection closes)
        for u in &urls[1..] {
            let r = httpc::request(
                "GET",
                &format!("{base}{u}"),
                &[("Authorization", &format!("Bearer {tok}"))],
                b"",
                Duration::from_millis(200),
                1 << 20,
            );
            assert!(r.is_err(), "the client gave up");
        }
        assert_eq!(first.join().unwrap(), 200);
    });
    // the abandoned ones never got a permit-and-decode after the first finished
    std::thread::sleep(Duration::from_millis(3000));
    let started = s
        .app
        .media
        .started
        .load(std::sync::atomic::Ordering::SeqCst);
    assert_eq!(
        started, 1,
        "queued requests that were dropped must not decode"
    );
}

#[test]
fn the_archive_search_finds_names_without_regard_to_case_or_diacritics_too() {
    let s = start("2", false);
    put(
        &s.store,
        "personal-alice",
        "R\u{e9}sum\u{e9} 2026.txt",
        b"x",
    );
    // the document row exists once the pipeline has seen the file; make one so `docs` lists it
    let item = s
        .store
        .lookup(
            s.store.space("personal-alice").unwrap().id,
            &["R\u{e9}sum\u{e9} 2026.txt".to_owned()],
        )
        .unwrap()
        .unwrap();
    let c = rusqlite::Connection::open(s.dir.join("vol/.eri/meta.sqlite")).unwrap();
    c.execute_batch("PRAGMA busy_timeout=5000").unwrap();
    c.execute(
        "INSERT INTO doc(item,status,updated) VALUES(?1,'done',1)",
        [item.id],
    )
    .unwrap();
    let r = get(&s, &s.alice, "/v1/files/personal-alice/docs?q=RESUME");
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(
        json(&r)["items"].as_array().unwrap().len(),
        1,
        "{}",
        r.text()
    );
}

/// S1: a file of the tree replaced (from outside the server) by a symbolic link must never be served,
/// previewed or thumbnailed, whether the link is the file itself or a directory on the way to it.
#[test]
fn a_symlink_swapped_into_the_tree_is_never_followed_by_a_content_route() {
    let s = start("2", false);
    let secret = s.dir.join("secret.txt");
    std::fs::write(
        &secret,
        "TOPSECRET host file that is longer than the original",
    )
    .unwrap();
    let secret_dir = s.dir.join("secret-dir");
    std::fs::create_dir_all(&secret_dir).unwrap();
    std::fs::write(secret_dir.join("f.txt"), "TOPSECRET in a linked directory").unwrap();
    std::fs::write(secret_dir.join("p.png"), png(20, 20, [1, 2, 3])).unwrap();
    let txt = put(&s.store, "personal-alice", "a.txt", b"public words");
    let img = put(&s.store, "personal-alice", "p.png", &png(20, 20, [9, 9, 9]));
    s.store
        .commit_mkdir(
            &s.store.space("personal-alice").unwrap(),
            &["d".to_owned()],
            &Actor::new("t"),
        )
        .unwrap();
    let inner = put(&s.store, "personal-alice", "d/f.txt", b"public inner");
    let root = s.store.space("personal-alice").unwrap().root;
    let route =
        |uid: &[u8; 16], r: &str| format!("/v1/files/personal-alice/items/{}/{r}", uid_str(uid));
    // sanity: served before the swap
    assert_eq!(
        get(&s, &s.alice, &route(&txt, "content")).body,
        b"public words"
    );
    // the file becomes a link to a host file
    std::fs::remove_file(root.join("a.txt")).unwrap();
    std::os::unix::fs::symlink(&secret, root.join("a.txt")).unwrap();
    std::fs::remove_file(root.join("p.png")).unwrap();
    std::os::unix::fs::symlink(secret_dir.join("p.png"), root.join("p.png")).unwrap();
    for (uid, r) in [
        (&txt, "content"),
        (&txt, "preview"),
        (&img, "thumb"),
        (&img, "preview"),
    ] {
        let resp = get(&s, &s.alice, &route(uid, r));
        assert!(!resp.text().contains("TOPSECRET"), "{r}");
        assert_ne!(resp.status, 200, "{r} followed a link");
    }
    let by_path = get(&s, &s.alice, "/v1/files/personal-alice/content?path=a.txt");
    assert!(!by_path.text().contains("TOPSECRET"));
    assert_ne!(by_path.status, 200);
    let dav = get(&s, &s.alice, "/dav/personal-alice/a.txt");
    assert!(!dav.text().contains("TOPSECRET"));
    assert_ne!(dav.status, 200);
    // a directory on the way becomes a link
    std::fs::remove_dir_all(root.join("d")).unwrap();
    std::os::unix::fs::symlink(&secret_dir, root.join("d")).unwrap();
    for (uid, r) in [(&inner, "content"), (&inner, "preview")] {
        let resp = get(&s, &s.alice, &route(uid, r));
        assert!(!resp.text().contains("TOPSECRET"), "{r}");
        assert_ne!(resp.status, 200, "{r} followed a directory link");
    }
    let dav = get(&s, &s.alice, "/dav/personal-alice/d/f.txt");
    assert!(!dav.text().contains("TOPSECRET"));
    assert_ne!(dav.status, 200);
}

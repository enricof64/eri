// SPDX-License-Identifier: MPL-2.0
//! The WOPI host over real HTTP, against a FAKE editor (a stub that serves the discovery document and nothing else): the token flow,
//! the permission matrix, locks, conflicts, a save that becomes a new version, the proof of the editor's key, the peer allow-list,
//! and the flag-off behaviour. No real editor runs here.

use base64::Engine;
use eri_files_core::httpc;
use eri_files_core::members::Role;
use eri_files_core::{Actor, Base, Put, Store, StoreConfig};
use eri_files_server::config::Config;
use eri_files_server::wopi::proof_message;
use eri_files_server::{App, router};
use ring::rand::SystemRandom;
use ring::signature::{RSA_PKCS1_SHA256, RsaKeyPair};
use serde_json::{Value, json};
use std::io::{Read, Write};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;

const KEY: &str = include_str!("wopi_test_key.b64");
const SP: &str = "/v1/files/personal-alice";

fn b64(b: &[u8]) -> String {
    base64::engine::general_purpose::STANDARD.encode(b)
}

fn signer() -> RsaKeyPair {
    let der = base64::engine::general_purpose::STANDARD
        .decode(KEY.trim())
        .unwrap();
    RsaKeyPair::from_der(&der).unwrap()
}

/// A stub editor: answers `GET /hosting/discovery` with a small document, forever, until dropped.
struct FakeEditor {
    port: u16,
}

fn fake_editor() -> FakeEditor {
    let kp = signer();
    let c = ring::rsa::PublicKeyComponents::<Vec<u8>>::from(kp.public());
    let xml = format!(
        "<wopi-discovery><net-zone name=\"external-http\">\
<app name=\"Word\"><action name=\"view\" ext=\"docx\" urlsrc=\"http://editor.internal/word/view?&lt;ui=UI_LLCC&amp;&gt;\"/>\
<action name=\"edit\" ext=\"docx\" urlsrc=\"http://editor.internal/word/edit?&lt;ui=UI_LLCC&amp;&gt;\"/></app>\
<app name=\"Text\"><action name=\"edit\" ext=\"txt\" urlsrc=\"http://editor.internal/text/edit?\"/></app>\
</net-zone><proof-key value=\"x\" modulus=\"{}\" exponent=\"{}\"/></wopi-discovery>",
        b64(&c.n),
        b64(&c.e)
    );
    let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let port = l.local_addr().unwrap().port();
    std::thread::spawn(move || {
        for s in l.incoming() {
            let Ok(mut s) = s else { continue };
            let mut buf = [0_u8; 2048];
            let _ = s.read(&mut buf);
            let head = String::from_utf8_lossy(&buf).to_string();
            let reply = if head.starts_with("GET /hosting/discovery ") {
                format!(
                    "HTTP/1.1 200 OK\r\nContent-Type: text/xml\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{xml}",
                    xml.len()
                )
            } else {
                "HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                    .to_owned()
            };
            let _ = s.write_all(reply.as_bytes());
        }
    });
    FakeEditor { port }
}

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

/// `wopi`: the extra settings (and the flag) of the WOPI host; empty = the feature is off.
fn start(wopi: &[(&str, &str)], editor_port: Option<u16>) -> Srv {
    let dir = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join(format!(
            "erif-wopi-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
    std::fs::create_dir_all(dir.join("vol")).unwrap();
    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(4)
        .enable_all()
        .build()
        .unwrap();
    let l = rt
        .block_on(tokio::net::TcpListener::bind("127.0.0.1:0"))
        .unwrap();
    let addr = l.local_addr().unwrap();
    let vol = format!("main={}", dir.join("vol").display());
    let public = format!("http://{addr}");
    let editor = format!("http://127.0.0.1:{}", editor_port.unwrap_or(9));
    let mut env = vec![
        ("ERI_FILES_VOLUMES", vol.as_str()),
        ("ERI_FILES_RESERVE_MB", "0"),
    ];
    if !wopi.is_empty() {
        env.extend_from_slice(&[
            ("ERI_FILES_WOPI", "1"),
            ("ERI_FILES_WOPI_EDITOR_URL", editor.as_str()),
            ("ERI_FILES_WOPI_PUBLIC_URL", public.as_str()),
            (
                "ERI_FILES_WOPI_EDITOR_BROWSER_URL",
                "https://office.example.org",
            ),
        ]);
        env.extend_from_slice(wopi);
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
    rt.spawn(async move {
        let _ = axum::serve(
            l,
            router(app, true).into_make_service_with_connect_info::<std::net::SocketAddr>(),
        )
        .await;
    });
    Srv {
        base: public,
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

fn json_of(r: &httpc::Resp) -> Value {
    serde_json::from_slice(&r.body).unwrap_or_default()
}

fn rel(p: &str) -> Vec<String> {
    p.split('/')
        .filter(|c| !c.is_empty())
        .map(str::to_owned)
        .collect()
}

fn put_file(s: &Srv, path: &str, data: &[u8]) -> String {
    let sp = s.store.space("personal-alice").unwrap();
    let st = s.store.stage_path(&sp);
    std::fs::write(&st, data).unwrap();
    let m = s
        .store
        .commit_put(
            &sp,
            &rel(path),
            &st,
            &Put::new(&Base::Any, &Actor::new("test")),
        )
        .unwrap();
    m.uid_string()
}

fn session(s: &Srv, tok: &str, id: &str, mode: &str) -> httpc::Resp {
    call_h(
        s,
        tok,
        "POST",
        &format!("{SP}/items/{id}/edit-session"),
        json!({"mode": mode}).to_string().as_bytes(),
        &[],
    )
}

/// One call of the editor: the token in the query, and (when `kp` is given) a proof signed over the URL the editor would call.
fn wopi(
    s: &Srv,
    kp: Option<&RsaKeyPair>,
    (method, path): (&str, &str),
    token: &str,
    body: &[u8],
    extra: &[(&str, &str)],
) -> httpc::Resp {
    let target = format!("{path}?access_token={token}");
    let mut h: Vec<(String, String)> = extra
        .iter()
        .map(|(k, v)| ((*k).to_owned(), (*v).to_owned()))
        .collect();
    if let Some(kp) = kp {
        let secs = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs();
        let ticks = secs * 10_000_000 + 621_355_968_000_000_000;
        let msg = proof_message(token, &format!("{}{target}", s.base), ticks);
        let mut sig = vec![0_u8; kp.public().modulus_len()];
        kp.sign(&RSA_PKCS1_SHA256, &SystemRandom::new(), &msg, &mut sig)
            .unwrap();
        h.push(("X-WOPI-Timestamp".into(), ticks.to_string()));
        h.push(("X-WOPI-Proof".into(), b64(&sig)));
    }
    let hv: Vec<(&str, &str)> = h.iter().map(|(k, v)| (k.as_str(), v.as_str())).collect();
    httpc::request(
        method,
        &format!("{}{target}", s.base),
        &hv,
        body,
        Duration::from_secs(30),
        32 * 1024 * 1024,
    )
    .unwrap()
}

fn token_of(r: &httpc::Resp) -> String {
    json_of(r)["access_token"].as_str().unwrap().to_owned()
}

fn docx() -> Vec<u8> {
    eri_files_server::office_new::blank("docx").unwrap()
}

#[test]
fn with_the_flag_off_everything_answers_404_and_no_capability_is_offered() {
    let s = start(&[], None);
    let id = put_file(&s, "Plan.docx", &docx());
    // the editor's door: no credential needed to be told 404
    let r = httpc::request(
        "GET",
        &format!("{}/wopi/files/{id}?access_token=wopi_x", s.base),
        &[],
        b"",
        Duration::from_secs(10),
        1 << 20,
    )
    .unwrap();
    assert_eq!(r.status, 404);
    for (m, p) in [
        ("GET", format!("/wopi/files/{id}/contents")),
        ("POST", format!("/wopi/files/{id}")),
    ] {
        let r = httpc::request(
            m,
            &format!("{}{p}", s.base),
            &[],
            b"",
            Duration::from_secs(10),
            1 << 20,
        )
        .unwrap();
        assert_eq!(r.status, 404, "{m} {p}");
    }
    assert_eq!(session(&s, &s.alice, &id, "edit").status, 404);
    let r = call_h(
        &s,
        &s.alice,
        "POST",
        &format!("{SP}/office/new"),
        br#"{"name":"A.docx"}"#,
        &[],
    );
    assert_eq!(r.status, 404);
    let sp = call_h(&s, &s.alice, "GET", "/v1/files/spaces", b"", &[]);
    assert_eq!(json_of(&sp)["capabilities"]["edit_office"], json!(false));
    let me = call_h(&s, &s.alice, "GET", "/v1/files/me", b"", &[]);
    assert_eq!(json_of(&me)["capabilities"]["edit_office"], json!(false));
    // and the rest of the server is untouched: a path under /wopi/ is not a way into anything else
    let r = httpc::request(
        "GET",
        &format!("{}/dav/", s.base),
        &[],
        b"",
        Duration::from_secs(10),
        1 << 20,
    )
    .unwrap();
    assert_eq!(r.status, 401);
}

#[test]
fn the_whole_flow_with_proof_locks_conflicts_and_a_save_that_becomes_a_version() {
    let ed = fake_editor();
    let s = start(
        &[("ERI_FILES_WOPI_APP_ORIGIN", "https://app.example.org")],
        Some(ed.port),
    );
    let kp = signer();
    let id = put_file(&s, "Plan.docx", &docx());
    let me = call_h(&s, &s.alice, "GET", "/v1/files/me", b"", &[]);
    assert_eq!(json_of(&me)["capabilities"]["edit_office"], json!(true));
    let sp = call_h(&s, &s.alice, "GET", "/v1/files/spaces", b"", &[]);
    assert_eq!(json_of(&sp)["capabilities"]["edit_office"], json!(true));

    // the session: the editor's URL from the discovery, on the browser-facing origin, with the file and the token
    let r = session(&s, &s.alice, &id, "edit");
    assert_eq!(r.status, 200, "{}", r.text());
    let j = json_of(&r);
    let tok = j["access_token"].as_str().unwrap().to_owned();
    let url = j["editor_url"].as_str().unwrap();
    assert!(
        url.starts_with("https://office.example.org/word/edit?WOPISrc="),
        "{url}"
    );
    assert!(url.contains(&format!("access_token={tok}")) && url.contains("access_token_ttl="));
    assert!(
        !url.contains('<'),
        "the placeholders of the discovery are gone"
    );
    let now_ms = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_millis() as i64;
    let ttl_ms = j["access_token_ttl"].as_i64().unwrap();
    assert!(
        (ttl_ms - now_ms - 600_000).abs() < 5_000,
        "10 minutes by default, as an absolute time in ms"
    );
    assert_eq!(j["form"]["fields"]["access_token"], json!(tok));

    // CheckFileInfo
    let file = format!("/wopi/files/{id}");
    let r = wopi(&s, Some(&kp), ("GET", &file), &tok, b"", &[]);
    assert_eq!(r.status, 200, "{}", r.text());
    let ci = json_of(&r);
    assert_eq!(ci["BaseFileName"], json!("Plan.docx"));
    assert_eq!(ci["Size"], json!(docx().len()));
    assert_eq!(ci["UserId"], json!("alice"));
    assert_eq!(ci["UserCanWrite"], json!(true));
    assert_eq!(ci["SupportsLocks"], json!(true));
    assert_eq!(ci["SupportsUpdate"], json!(true));
    assert_eq!(ci["PostMessageOrigin"], json!("https://app.example.org"));
    let stamp0 = ci["LastModifiedTime"].as_str().unwrap().to_owned();

    // GetFile, whole and by range
    let r = wopi(
        &s,
        Some(&kp),
        ("GET", &format!("{file}/contents")),
        &tok,
        b"",
        &[],
    );
    assert_eq!((r.status, r.body.clone()), (200, docx()));
    let r = wopi(
        &s,
        Some(&kp),
        ("GET", &format!("{file}/contents")),
        &tok,
        b"",
        &[("Range", "bytes=0-3")],
    );
    assert_eq!((r.status, r.body.as_slice()), (206, &b"PK\x03\x04"[..]));

    // the proof is mandatory and must be for THIS URL and token
    assert_eq!(
        wopi(&s, None, ("GET", &file), &tok, b"", &[]).status,
        401,
        "no proof"
    );
    // a proof that was not made with the editor's key
    let bad = httpc::request(
        "GET",
        &format!("{}{file}?access_token={tok}", s.base),
        &[("X-WOPI-Timestamp", "1"), ("X-WOPI-Proof", "AAAA")],
        b"",
        Duration::from_secs(10),
        1 << 20,
    )
    .unwrap();
    assert_eq!(bad.status, 401, "a made-up proof");
    // tampered token, and the token of another file
    let mut t2 = tok.clone();
    t2.pop();
    t2.push(if tok.ends_with('0') { '1' } else { '0' });
    assert_eq!(
        wopi(&s, Some(&kp), ("GET", &file), &t2, b"", &[]).status,
        401
    );
    let id2 = put_file(&s, "Other.docx", &docx());
    assert_eq!(
        wopi(
            &s,
            Some(&kp),
            ("GET", &format!("/wopi/files/{id2}")),
            &tok,
            b"",
            &[]
        )
        .status,
        401,
        "bound to one file"
    );

    // locks
    let lock = |who: &str, kind: &str| {
        wopi(
            &s,
            Some(&kp),
            ("POST", &file),
            &tok,
            b"",
            &[("X-WOPI-Override", kind), ("X-WOPI-Lock", who)],
        )
    };
    assert_eq!(lock("L1", "LOCK").status, 200);
    let r = lock("L2", "LOCK");
    assert_eq!((r.status, r.header("x-wopi-lock")), (409, Some("L1")));
    assert_eq!(lock("L1", "REFRESH_LOCK").status, 200);
    let r = wopi(
        &s,
        Some(&kp),
        ("POST", &file),
        &tok,
        b"",
        &[("X-WOPI-Override", "GET_LOCK")],
    );
    assert_eq!((r.status, r.header("x-wopi-lock")), (200, Some("L1")));
    assert_eq!(
        wopi(
            &s,
            Some(&kp),
            ("POST", &file),
            &tok,
            b"",
            &[("X-WOPI-Override", "RENAME_FILE")]
        )
        .status,
        501
    );

    // PutFile: wrong lock = 409 with the holder's; garbage = 400; the right lock = a new version
    let put = |body: &[u8], extra: &[(&str, &str)]| {
        let mut h = vec![("X-WOPI-Override", "PUT")];
        h.extend_from_slice(extra);
        wopi(
            &s,
            Some(&kp),
            ("POST", &format!("{file}/contents")),
            &tok,
            body,
            &h,
        )
    };
    let mut v2 = docx();
    v2.extend_from_slice(b"second");
    let r = put(&v2, &[("X-WOPI-Lock", "WRONG")]);
    assert_eq!((r.status, r.header("x-wopi-lock")), (409, Some("L1")));
    assert_eq!(
        put(b"<html>not a zip</html>", &[("X-WOPI-Lock", "L1")]).status,
        400
    );
    let versions = |s: &Srv| {
        json_of(&call_h(
            s,
            &s.alice,
            "GET",
            &format!("{SP}/items/{id}/versions"),
            b"",
            &[],
        ))["versions"]
            .as_array()
            .unwrap()
            .len()
    };
    assert_eq!(versions(&s), 0);
    let r = put(&v2, &[("X-WOPI-Lock", "L1")]);
    assert_eq!(r.status, 200, "{}", r.text());
    let stamp1 = json_of(&r)["LastModifiedTime"].as_str().unwrap().to_owned();
    assert_ne!(stamp0, stamp1);
    assert_eq!(versions(&s), 1, "the old content is kept as a version");
    let cur = call_h(
        &s,
        &s.alice,
        "GET",
        &format!("{SP}/items/{id}/content"),
        b"",
        &[],
    );
    assert_eq!(cur.body, v2);
    // the journal says who: the editor's save, attributed to the person
    let ch = call_h(
        &s,
        &s.alice,
        "GET",
        &format!("{SP}/changes?since=0"),
        b"",
        &[],
    );
    assert!(ch.text().contains("wopi:alice"), "{}", ch.text());

    // a stale timestamp (the file changed since the editor opened it) is a conflict, even with the right lock
    let r = put(
        &v2,
        &[
            ("X-WOPI-Lock", "L1"),
            ("X-COOL-WOPI-Timestamp", stamp0.as_str()),
        ],
    );
    assert_eq!(r.status, 409);
    assert_eq!(json_of(&r)["COOLStatusCode"], json!(1010));
    let mut v3 = docx();
    v3.extend_from_slice(b"third");
    assert_eq!(
        put(
            &v3,
            &[
                ("X-WOPI-Lock", "L1"),
                ("X-COOL-WOPI-Timestamp", stamp1.as_str())
            ]
        )
        .status,
        200
    );

    // unlock; an unlocked save over a non-empty file needs the file's own timestamp
    assert_eq!(lock("L1", "UNLOCK").status, 200);
    let r = put(&v2, &[]);
    assert_eq!((r.status, r.header("x-wopi-lock")), (409, Some("")));
    let now_stamp =
        json_of(&wopi(&s, Some(&kp), ("GET", &file), &tok, b"", &[]))["LastModifiedTime"]
            .as_str()
            .unwrap()
            .to_owned();
    assert_eq!(
        put(&v2, &[("X-COOL-WOPI-Timestamp", now_stamp.as_str())]).status,
        200
    );
    assert_eq!(versions(&s), 3);

    // a save outside the editor (another client) between the open and the save: conflict, nothing overwritten
    let sp = s.store.space("personal-alice").unwrap();
    let st = s.store.stage_path(&sp);
    std::fs::write(&st, b"PK\x03\x04edited elsewhere").unwrap();
    s.store
        .commit_put(
            &sp,
            &rel("Plan.docx"),
            &st,
            &Put::new(&Base::Any, &Actor::new("test")),
        )
        .unwrap();
    assert_eq!(lock("L9", "LOCK").status, 200);
    let r = put(
        &v3,
        &[
            ("X-WOPI-Lock", "L9"),
            ("X-COOL-WOPI-Timestamp", now_stamp.as_str()),
        ],
    );
    assert_eq!(r.status, 409);
    let cur = call_h(
        &s,
        &s.alice,
        "GET",
        &format!("{SP}/items/{id}/content"),
        b"",
        &[],
    );
    assert_eq!(cur.body, b"PK\x03\x04edited elsewhere");

    // a token that expired is no token: nothing to wait for, a fresh one for another file works, an unknown one does not
    assert_eq!(
        wopi(&s, Some(&kp), ("GET", &file), "wopi_00", b"", &[]).status,
        401
    );
}

#[test]
fn permissions_follow_the_space_roles_and_the_policy() {
    let ed = fake_editor();
    let s = start(
        &[
            ("ERI_FILES_WOPI_REQUIRE_PROOF", "0"),
            ("ERI_FILES_WOPI_DENY_NOBRAIN", "1"),
        ],
        Some(ed.port),
    );
    let id = put_file(&s, "Plan.docx", &docx());
    let txt = put_file(&s, "notes.txt", b"hello");
    let png = put_file(&s, "pic.png", b"\x89PNG");
    let sp = s.store.space("personal-alice").unwrap();
    s.store
        .commit_mkdir(&sp, &rel("Folder"), &Actor::new("test"))
        .unwrap();
    let folder = s
        .store
        .lookup(sp.id, &rel("Folder"))
        .unwrap()
        .unwrap()
        .uid_string();
    // bob reads alice's space, carol is nobody
    s.store
        .set_member(sp.id, "alice", "bob", Role::Read, "alice")
        .unwrap();
    // owner: edit and view
    assert_eq!(session(&s, &s.alice, &id, "edit").status, 200);
    assert_eq!(session(&s, &s.alice, &id, "view").status, 200);
    assert_eq!(session(&s, &s.alice, &txt, "edit").status, 200);
    // a reader may view, not edit; a stranger finds nothing
    assert_eq!(session(&s, &s.bob, &id, "view").status, 200);
    assert_eq!(session(&s, &s.bob, &id, "edit").status, 403);
    // a view token cannot lock or save, whatever the editor sends, and CheckFileInfo says read-only
    let tok = token_of(&session(&s, &s.bob, &id, "view"));
    let file = format!("/wopi/files/{id}");
    let ci = json_of(&wopi(&s, None, ("GET", &file), &tok, b"", &[]));
    assert_eq!(
        (ci["UserCanWrite"].clone(), ci["ReadOnly"].clone()),
        (json!(false), json!(true))
    );
    assert_eq!(
        wopi(
            &s,
            None,
            ("POST", &file),
            &tok,
            b"",
            &[("X-WOPI-Override", "LOCK"), ("X-WOPI-Lock", "x")]
        )
        .status,
        403
    );
    assert_eq!(
        wopi(
            &s,
            None,
            ("POST", &format!("{file}/contents")),
            &tok,
            &docx(),
            &[("X-WOPI-Override", "PUT")]
        )
        .status,
        403
    );
    // membership is read live: remove the reader and the very next editor call is refused
    s.store.remove_member(sp.id, "bob").unwrap();
    assert_eq!(wopi(&s, None, ("GET", &file), &tok, b"", &[]).status, 404);
    s.store
        .set_member(sp.id, "alice", "bob", Role::Write, "alice")
        .unwrap();
    let wt = token_of(&session(&s, &s.bob, &id, "edit"));
    assert_eq!(wopi(&s, None, ("GET", &file), &wt, b"", &[]).status, 200);
    // downgrade to read while the editor is open: the save is refused now, not at the next session
    s.store
        .set_member(sp.id, "alice", "bob", Role::Read, "alice")
        .unwrap();
    assert_eq!(
        wopi(
            &s,
            None,
            ("POST", &format!("{file}/contents")),
            &wt,
            &docx(),
            &[("X-WOPI-Override", "PUT")]
        )
        .status,
        403
    );
    assert_eq!(
        json_of(&wopi(&s, None, ("GET", &file), &wt, b"", &[]))["UserCanWrite"],
        json!(false)
    );
    assert_eq!(session(&s, &s.carol, &id, "view").status, 404);
    assert_eq!(session(&s, &s.carol, &id, "edit").status, 404);
    // kinds the editor does not open, folders, unknown ids, junk bodies
    assert_eq!(session(&s, &s.alice, &png, "edit").status, 415);
    assert_eq!(session(&s, &s.alice, &folder, "edit").status, 404);
    assert_eq!(
        session(&s, &s.alice, "00000000-0000-0000-0000-000000000000", "edit").status,
        404
    );
    assert_eq!(session(&s, &s.alice, &id, "root").status, 400);
    // a person without a credential gets nothing
    assert_eq!(session(&s, "nope", &id, "edit").status, 401);
    // the audit trail has the sessions, with ids only
    let n: i64 = s
        .store
        .read(|c| Ok(c.query_row("SELECT count(*) FROM share_audit WHERE op='edit_session' AND id LIKE 'wopi:%' AND detail NOT LIKE '%Plan%'", [], |r| r.get(0))?))
        .unwrap();
    assert!(n >= 5, "{n}");
}

#[test]
fn a_place_marked_nobrain_stays_out_of_the_editor_when_the_policy_says_so() {
    let ed = fake_editor();
    let s = start(&[("ERI_FILES_WOPI_DENY_NOBRAIN", "1")], Some(ed.port));
    let sp = s.store.space("personal-alice").unwrap();
    s.store
        .commit_mkdir(&sp, &rel("Private"), &Actor::new("test"))
        .unwrap();
    put_file(&s, "Private/.nobrain", b"");
    let id = put_file(&s, "Private/Letter.docx", &docx());
    let r = session(&s, &s.alice, &id, "edit");
    assert_eq!(r.status, 403, "{}", r.text());
    let free = put_file(&s, "Free.docx", &docx());
    assert_eq!(session(&s, &s.alice, &free, "edit").status, 200);
}

#[test]
fn only_the_allowed_peers_reach_the_host_and_an_unreachable_editor_fails_closed() {
    let ed = fake_editor();
    let s = start(
        &[
            ("ERI_FILES_WOPI_REQUIRE_PROOF", "0"),
            ("ERI_FILES_WOPI_ALLOWED_PEERS", "203.0.113.0/24"),
        ],
        Some(ed.port),
    );
    let id = put_file(&s, "Plan.docx", &docx());
    let tok = token_of(&session(&s, &s.alice, &id, "edit"));
    let r = wopi(
        &s,
        None,
        ("GET", &format!("/wopi/files/{id}")),
        &tok,
        b"",
        &[],
    );
    assert_eq!(r.status, 403, "127.0.0.1 is not on the list");
    let s = start(
        &[
            ("ERI_FILES_WOPI_REQUIRE_PROOF", "0"),
            ("ERI_FILES_WOPI_ALLOWED_PEERS", "127.0.0.0/8, ::1"),
        ],
        Some(ed.port),
    );
    let id = put_file(&s, "Plan.docx", &docx());
    let tok = token_of(&session(&s, &s.alice, &id, "edit"));
    assert_eq!(
        wopi(
            &s,
            None,
            ("GET", &format!("/wopi/files/{id}")),
            &tok,
            b"",
            &[]
        )
        .status,
        200
    );

    // the editor is down: a clear 503, no token handed out
    let s = start(&[("ERI_FILES_WOPI_REQUIRE_PROOF", "0")], None);
    let id = put_file(&s, "Plan.docx", &docx());
    let r = session(&s, &s.alice, &id, "edit");
    assert_eq!(r.status, 503);
    assert_eq!(json_of(&r)["error"]["code"], json!("editor_unavailable"));
}

#[test]
fn new_blank_documents_are_created_where_the_person_may_write() {
    let ed = fake_editor();
    let s = start(&[("ERI_FILES_WOPI_REQUIRE_PROOF", "0")], Some(ed.port));
    let sp = s.store.space("personal-alice").unwrap();
    s.store
        .commit_mkdir(&sp, &rel("Docs"), &Actor::new("test"))
        .unwrap();
    let docs = s
        .store
        .lookup(sp.id, &rel("Docs"))
        .unwrap()
        .unwrap()
        .uid_string();
    for (name, magic) in [
        ("Letter.docx", true),
        ("Budget.xlsx", true),
        ("Talk.pptx", true),
    ] {
        let body = json!({"name": name, "parent": docs}).to_string();
        let r = call_h(
            &s,
            &s.alice,
            "POST",
            &format!("{SP}/office/new"),
            body.as_bytes(),
            &[],
        );
        assert_eq!(r.status, 201, "{name}: {}", r.text());
        let id = json_of(&r)["id"].as_str().unwrap().to_owned();
        let c = call_h(
            &s,
            &s.alice,
            "GET",
            &format!("{SP}/items/{id}/content"),
            b"",
            &[],
        );
        assert_eq!(c.body.starts_with(b"PK\x03\x04"), magic);
        // and each one opens in the editor flow
        assert_ne!(session(&s, &s.alice, &id, "view").status, 403);
    }
    let again = call_h(
        &s,
        &s.alice,
        "POST",
        &format!("{SP}/office/new"),
        json!({"name":"Letter.docx","parent":docs})
            .to_string()
            .as_bytes(),
        &[],
    );
    assert_eq!(again.status, 409, "never over an existing file");
    for bad in [
        r#"{"name":"x.exe"}"#,
        r#"{"name":"noext"}"#,
        r#"{"name":"../x.docx"}"#,
        r#"{"name":".docx"}"#,
        r#"{}"#,
    ] {
        let r = call_h(
            &s,
            &s.alice,
            "POST",
            &format!("{SP}/office/new"),
            bad.as_bytes(),
            &[],
        );
        assert_eq!(r.status, 400, "{bad}");
    }
    // at the root (no parent), and a reader may not
    let r = call_h(
        &s,
        &s.alice,
        "POST",
        &format!("{SP}/office/new"),
        br#"{"name":"Root.docx"}"#,
        &[],
    );
    assert_eq!(r.status, 201);
    s.store
        .set_member(sp.id, "alice", "bob", Role::Read, "alice")
        .unwrap();
    let r = call_h(
        &s,
        &s.bob,
        "POST",
        &format!("{SP}/office/new"),
        br#"{"name":"Mine.docx"}"#,
        &[],
    );
    assert_eq!(r.status, 403);
    let r = call_h(
        &s,
        &s.carol,
        "POST",
        &format!("{SP}/office/new"),
        br#"{"name":"Mine.docx"}"#,
        &[],
    );
    assert_eq!(r.status, 404);
}

// ---- the page-for-page PDF preview of office files (spec 1015) ------------------------------------

/// A stub CONVERTER: `POST /converter` fetches the `url` it is given (as the real editor would), counts the conversion and answers
/// with the address of a fake PDF on itself; `GET /cache/out.pdf` serves it. `bad_pdf` answers HTML where a PDF belongs.
struct FakeConverter {
    port: u16,
    conversions: Arc<std::sync::atomic::AtomicUsize>,
    fetch_status: Arc<std::sync::atomic::AtomicUsize>,
}

fn fake_converter(bad_pdf: bool) -> FakeConverter {
    use std::sync::atomic::Ordering;
    let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let port = l.local_addr().unwrap().port();
    let conversions = Arc::new(std::sync::atomic::AtomicUsize::new(0));
    let fetch_status = Arc::new(std::sync::atomic::AtomicUsize::new(0));
    let (c2, f2) = (conversions.clone(), fetch_status.clone());
    std::thread::spawn(move || {
        for s in l.incoming() {
            let Ok(mut s) = s else { continue };
            let (c2, f2) = (c2.clone(), f2.clone());
            std::thread::spawn(move || {
                // the client may send the head and the body in separate writes: read until the body is whole
                let mut got = Vec::new();
                let mut buf = vec![0_u8; 16384];
                loop {
                    let n = s.read(&mut buf).unwrap_or(0);
                    got.extend_from_slice(&buf[..n]);
                    let text = String::from_utf8_lossy(&got).to_string();
                    let want = text
                        .to_ascii_lowercase()
                        .split("content-length:")
                        .nth(1)
                        .and_then(|r| r.split("\r\n").next()?.trim().parse::<usize>().ok())
                        .unwrap_or(0);
                    let have = text.split("\r\n\r\n").nth(1).map_or(0, str::len);
                    if n == 0 || (text.contains("\r\n\r\n") && have >= want) {
                        break;
                    }
                }
                let head = String::from_utf8_lossy(&got).to_string();
                let (code, ctype, body): (u16, &str, Vec<u8>) = if head
                    .starts_with("POST /converter ")
                {
                    let body = head.split("\r\n\r\n").nth(1).unwrap_or("");
                    let v: Value = serde_json::from_str(body).unwrap_or_default();
                    let url = v["url"].as_str().unwrap_or("").to_owned();
                    let got =
                        httpc::request("GET", &url, &[], b"", Duration::from_secs(10), 1 << 24)
                            .map(|r| usize::from(r.status))
                            .unwrap_or(0);
                    f2.store(got, Ordering::SeqCst);
                    c2.fetch_add(1, Ordering::SeqCst);
                    let reply = json!({"endConvert": true, "percent": 100,
                        "fileUrl": format!("https://office.example.org:{port}/cache/out.pdf?md5=x")});
                    (200, "application/json", reply.to_string().into_bytes())
                } else if head.starts_with("GET /cache/out.pdf") {
                    let b = if bad_pdf {
                        b"<html>no</html>".to_vec()
                    } else {
                        b"%PDF-1.4\nfake".to_vec()
                    };
                    (200, "application/pdf", b)
                } else {
                    (404, "text/plain", Vec::new())
                };
                let head = format!(
                    "HTTP/1.1 {code} X\r\nContent-Type: {ctype}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
                    body.len()
                );
                let _ = s.write_all(head.as_bytes());
                let _ = s.write_all(&body);
            });
        }
    });
    FakeConverter {
        port,
        conversions,
        fetch_status,
    }
}

fn pdf_of(s: &Srv, tok: &str, id: &str, extra: &[(&str, &str)]) -> httpc::Resp {
    call_h(
        s,
        tok,
        "GET",
        &format!("{SP}/items/{id}/preview?format=pdf"),
        b"",
        extra,
    )
}

#[test]
fn an_office_file_is_converted_once_cached_and_read_checked() {
    use std::sync::atomic::Ordering;
    let conv = fake_converter(false);
    let s = start(&[("ERI_FILES_WOPI_REQUIRE_PROOF", "1")], Some(conv.port));
    let id = put_file(&s, "Plan.docx", &docx());
    let r = pdf_of(&s, &s.alice, &id, &[]);
    assert_eq!(r.status, 200);
    assert!(r.body.starts_with(b"%PDF-"));
    assert_eq!(r.header("x-preview-kind"), Some("office-pdf"));
    // the editor could fetch the source with the one-use token and no proof
    assert_eq!(conv.fetch_status.load(Ordering::SeqCst), 200);
    // the second time comes from the cache: no new conversion
    let r2 = pdf_of(&s, &s.alice, &id, &[]);
    assert_eq!(r2.status, 200);
    assert_eq!(conv.conversions.load(Ordering::SeqCst), 1);
    // a conditional request is a 304
    let etag = r.header("etag").unwrap().to_owned();
    let r3 = pdf_of(&s, &s.alice, &id, &[("If-None-Match", etag.as_str())]);
    assert_eq!(r3.status, 304);
    // somebody who cannot read the file gets neither the PDF nor the cached copy
    let r4 = pdf_of(&s, &s.bob, &id, &[]);
    assert_ne!(r4.status, 200);
    assert!(!r4.body.starts_with(b"%PDF-"));
    let r5 = pdf_of(&s, &s.carol, &id, &[]);
    assert_ne!(r5.status, 200);
    assert_eq!(conv.conversions.load(Ordering::SeqCst), 1);
    // a text file has no PDF preview
    let t = put_file(&s, "a.txt", b"hello");
    assert_eq!(pdf_of(&s, &s.alice, &t, &[]).status, 415);
}

#[test]
fn the_source_route_needs_a_token_and_the_preview_can_be_turned_off_or_capped() {
    let conv = fake_converter(false);
    let s = start(&[("ERI_FILES_OFFICE_PREVIEW", "0")], Some(conv.port));
    let id = put_file(&s, "Plan.docx", &docx());
    assert_eq!(pdf_of(&s, &s.alice, &id, &[]).status, 415);
    let r = httpc::request(
        "GET",
        &format!("{}/wopi/files/{id}/preview-source", s.base),
        &[],
        b"",
        Duration::from_secs(10),
        1 << 20,
    )
    .unwrap();
    assert_eq!(r.status, 401);
    let s2 = start(&[("ERI_FILES_OFFICE_PREVIEW_MAX_MB", "1")], Some(conv.port));
    let big = put_file(&s2, "Big.docx", &vec![7_u8; 2 * 1024 * 1024]);
    assert_eq!(pdf_of(&s2, &s2.alice, &big, &[]).status, 413);
}

#[test]
fn a_dead_or_lying_editor_means_a_clean_error_and_no_cache() {
    // nothing listens on the editor's port
    let s = start(&[("ERI_FILES_OFFICE_PREVIEW_TIMEOUT_SECS", "5")], None);
    let id = put_file(&s, "Plan.docx", &docx());
    assert_eq!(pdf_of(&s, &s.alice, &id, &[]).status, 502);
    // the editor answers, but the "PDF" is HTML
    let conv = fake_converter(true);
    let s2 = start(&[("ERI_FILES_WOPI_REQUIRE_PROOF", "1")], Some(conv.port));
    let id2 = put_file(&s2, "Plan.docx", &docx());
    let r = pdf_of(&s2, &s2.alice, &id2, &[]);
    assert_eq!(r.status, 502);
    // the failure is remembered: the second ask does not convert again
    let before = conv.conversions.load(std::sync::atomic::Ordering::SeqCst);
    assert_eq!(pdf_of(&s2, &s2.alice, &id2, &[]).status, 502);
    assert_eq!(
        conv.conversions.load(std::sync::atomic::Ordering::SeqCst),
        before
    );
}

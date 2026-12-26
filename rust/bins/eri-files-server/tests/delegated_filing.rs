// SPDX-License-Identifier: MPL-2.0
//! A delegated filing session (SPEC §999.7): the person's own access, narrowed to some spaces and some operations, stamped
//! `filing:<person>` in the journal. A route allowlist refuses everything else before a handler runs (WebDAV, members, devices,
//! docs writes); the handlers refuse an overwrite, a replacing move, and a delete or restore of anything the session did not write
//! (or the source of a verified cross-space copy). Invented names and keys.

use ed25519_compact::{KeyPair, Seed};
use eri_files_core::httpc;
use eri_files_core::{Store, StoreConfig};
use eri_files_server::config::Config;
use eri_files_server::{App, router};
use serde_json::{Value, json};
use std::io::{Read, Write};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;

const KID: &str = "kid-a";

fn b64(b: &[u8]) -> String {
    const T: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    let mut out = String::new();
    for c in b.chunks(3) {
        let n = (u32::from(c[0]) << 16)
            | (u32::from(*c.get(1).unwrap_or(&0)) << 8)
            | u32::from(*c.get(2).unwrap_or(&0));
        for i in 0..=c.len() {
            out.push(T[((n >> (18 - 6 * i)) & 63) as usize] as char);
        }
    }
    out
}

fn kp(tag: u8) -> KeyPair {
    KeyPair::from_seed(Seed::new([tag; 32]))
}

fn now() -> i64 {
    eri_files_core::time::now_secs()
}

fn claims(sub: &str, rd: &[&str], wr: &[&str], dev: &str) -> Value {
    let t = now();
    json!({"iss": "second-brain", "aud": "eri-files", "sub": sub, "dev": dev, "rd": rd, "wr": wr,
        "iat": t, "nbf": t, "exp": t + 600, "jti": format!("jti-{dev}")})
}

fn sign(key: &KeyPair, kid: &str, typ: &str, c: &Value) -> String {
    let head = json!({"alg": "EdDSA", "typ": typ, "kid": kid});
    let seg = format!(
        "{}.{}",
        b64(head.to_string().as_bytes()),
        b64(c.to_string().as_bytes())
    );
    let sig = key.sk.sign(seg.as_bytes(), None);
    format!("{seg}.{}", b64(sig.as_ref()))
}

fn session(key: &KeyPair, kid: &str, c: &Value) -> String {
    sign(key, kid, "eri-files-session+jwt", c)
}

fn http_server(handler: impl Fn(&str, &str) -> (u16, String) + Send + 'static) -> String {
    let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let port = l.local_addr().unwrap().port();
    std::thread::spawn(move || {
        for st in l.incoming() {
            let Ok(mut st) = st else { break };
            let mut data: Vec<u8> = Vec::new();
            loop {
                let mut buf = [0_u8; 4096];
                let n = st.read(&mut buf).unwrap_or(0);
                if n == 0 {
                    break;
                }
                data.extend_from_slice(&buf[..n]);
                let t = String::from_utf8_lossy(&data).to_string();
                if let Some((h, b)) = t.split_once("\r\n\r\n") {
                    let want = h
                        .lines()
                        .find_map(|l| {
                            l.to_ascii_lowercase()
                                .strip_prefix("content-length: ")
                                .and_then(|v| v.trim().parse::<usize>().ok())
                        })
                        .unwrap_or(0);
                    if b.len() >= want {
                        break;
                    }
                }
            }
            let text = String::from_utf8_lossy(&data).to_string();
            let path = text.split_whitespace().nth(1).unwrap_or("").to_owned();
            let body = text.split("\r\n\r\n").nth(1).unwrap_or("").to_owned();
            let (code, out) = handler(&path, &body);
            let _ = st.write_all(format!("HTTP/1.1 {code} X\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{out}", out.len()).as_bytes());
        }
    });
    format!("http://127.0.0.1:{port}")
}

fn jwks_json(keys: &[(&str, &KeyPair)]) -> String {
    let ks: Vec<Value> = keys
        .iter()
        .map(|(kid, k)| json!({"kty": "OKP", "crv": "Ed25519", "x": b64(k.pk.as_ref()), "kid": kid, "use": "sig", "alg": "EdDSA"}))
        .collect();
    json!({"keys": ks}).to_string()
}

struct Srv {
    base: String,
    dir: PathBuf,
    store: Arc<Store>,
    full: String,
    filer: String,
    _rt: tokio::runtime::Runtime,
}

impl Drop for Srv {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

fn start(sp: &[&str], ops: &[&str]) -> Srv {
    let key = kp(1);
    let jwks = jwks_json(&[(KID, &key)]);
    let url = http_server(move |_p, _b| (200, jwks.clone()));
    let jwks_url = format!("{url}/v1/broker/jwks");
    let dir = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join(format!(
            "erif-del-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
    std::fs::create_dir_all(dir.join("vol")).unwrap();
    let vol = format!("main={}", dir.join("vol").display());
    let env = [
        ("ERI_FILES_VOLUMES", vol.as_str()),
        ("ERI_FILES_RESERVE_MB", "0"),
        ("ERI_FILES_SESSION_JWKS_URL", jwks_url.as_str()),
    ];
    let cfg = Config::from_source(&env[..]).unwrap();
    let store = Arc::new(Store::open(cfg.volumes.clone(), StoreConfig::default()).unwrap());
    for (n, scope) in [
        ("personal-alice", "alice"),
        ("family-space", "family"),
        ("personal-bob", "bob"),
    ] {
        store.add_space(n, "personal", scope, "main", None).unwrap();
    }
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
    rt.spawn(async move {
        let _ = axum::serve(l, router(app, true)).await;
    });
    let mut c = claims("alice", &["alice", "family"], &["alice", "family"], "dev-1");
    let full = session(&key, KID, &c);
    c["jti"] = json!("jti-filer");
    c["dev"] = json!("dev-filer");
    c["agt"] = json!("filing");
    c["sp"] = json!(sp);
    c["ops"] = json!(ops);
    let filer = session(&key, KID, &c);
    Srv {
        base: format!("http://{addr}"),
        dir,
        store,
        full,
        filer,
        _rt: rt,
    }
}

fn call(
    s: &Srv,
    tok: &str,
    method: &str,
    path: &str,
    body: &[u8],
    extra: &[(&str, &str)],
) -> httpc::Resp {
    let auth = format!("Bearer {tok}");
    let mut h = vec![("Authorization", auth.as_str())];
    h.extend_from_slice(extra);
    httpc::request(
        method,
        &format!("{}{path}", s.base),
        &h,
        body,
        Duration::from_secs(30),
        1 << 20,
    )
    .unwrap()
}

fn j(r: &httpc::Resp) -> Value {
    serde_json::from_slice(&r.body).unwrap_or_default()
}

fn put(s: &Srv, tok: &str, space: &str, name: &str, data: &[u8], create_only: bool) -> httpc::Resp {
    let extra: Vec<(&str, &str)> = if create_only {
        vec![("If-None-Match", "*")]
    } else {
        vec![]
    };
    call(
        s,
        tok,
        "PUT",
        &format!("/v1/files/{space}/content?path={name}"),
        data,
        &extra,
    )
}

fn ops(s: &Srv, tok: &str, space: &str, o: Value) -> Value {
    let r = call(
        s,
        tok,
        "POST",
        &format!("/v1/files/{space}/ops"),
        json!({"ops": [o]}).to_string().as_bytes(),
        &[("Content-Type", "application/json")],
    );
    j(&r)["results"][0].clone()
}

const ALL: [&str; 5] = ["read", "mkdir", "move", "put_create_only", "trash_own"];

#[test]
fn a_delegated_session_sees_only_its_spaces_and_calls_only_its_routes() {
    let s = start(&["personal-alice"], &ALL);
    let sp = j(&call(&s, &s.filer, "GET", "/v1/files/spaces", b"", &[]));
    let names: Vec<&str> = sp["spaces"]
        .as_array()
        .unwrap()
        .iter()
        .filter_map(|x| x["name"].as_str())
        .collect();
    assert_eq!(
        names,
        vec!["personal-alice"],
        "the other spaces are not listed"
    );
    let full = j(&call(&s, &s.full, "GET", "/v1/files/spaces", b"", &[]));
    assert!(
        full["spaces"].as_array().unwrap().len() >= 2,
        "an ordinary session still sees its spaces"
    );
    for (m, p) in [
        ("GET", "/v1/files/family-space/tree"), // not in `sp`
        ("GET", "/v1/files/personal-alice/members"),
        ("GET", "/v1/files/devices"),
        ("GET", "/v1/files/search?q=x"),
        ("GET", "/v1/files/personal-alice/versions"),
        ("PATCH", "/v1/files/personal-alice/docs/abc"),
        ("POST", "/v1/files/personal-alice/scan"),
        ("DELETE", "/v1/files/personal-alice/trash"),
        ("GET", "/dav/personal-alice/"),
        ("PROPFIND", "/dav/personal-alice/"),
        ("GET", "/remote.php/dav/files/alice/"),
    ] {
        assert_eq!(call(&s, &s.filer, m, p, b"", &[]).status, 403, "{m} {p}");
    }
    assert_eq!(
        call(
            &s,
            &s.filer,
            "GET",
            "/v1/files/personal-alice/tree",
            b"",
            &[]
        )
        .status,
        200
    );
    // a session without `read` cannot read
    let t = start(&["personal-alice"], &["mkdir"]);
    assert_eq!(
        call(
            &t,
            &t.filer,
            "GET",
            "/v1/files/personal-alice/tree",
            b"",
            &[]
        )
        .status,
        403
    );
}

#[test]
fn it_creates_never_overwrites_and_every_act_is_stamped_with_its_actor() {
    let s = start(&["personal-alice"], &ALL);
    assert_eq!(
        put(
            &s,
            &s.full,
            "personal-alice",
            "Existing.txt",
            b"mine",
            false
        )
        .status,
        200
    );
    assert_eq!(
        put(
            &s,
            &s.filer,
            "personal-alice",
            "Existing.txt",
            b"theirs",
            false
        )
        .status,
        403,
        "no If-None-Match: refused"
    );
    assert_eq!(
        put(
            &s,
            &s.filer,
            "personal-alice",
            "Existing.txt",
            b"theirs",
            true
        )
        .status,
        412,
        "create-only over an existing name is stale, not a silent overwrite"
    );
    let r = put(&s, &s.filer, "personal-alice", "New.txt", b"fresh", true);
    assert_eq!(r.status, 200);
    let uid = j(&r)["id"].as_str().unwrap().to_owned();
    let sp = s.store.space("personal-alice").unwrap();
    let u = eri_files_server::api::uid_of(&uid).unwrap();
    assert_eq!(
        s.store.last_actor_of_uid(sp.id, &u).unwrap().as_deref(),
        Some("filing:alice")
    );
    let mine = j(&put(&s, &s.full, "personal-alice", "Human.txt", b"h", true))["id"]
        .as_str()
        .unwrap()
        .to_owned();
    let hu = eri_files_server::api::uid_of(&mine).unwrap();
    assert_eq!(
        s.store.last_actor_of_uid(sp.id, &hu).unwrap().as_deref(),
        Some("api"),
        "a human write keeps `api`"
    );
    // the control files are never the filer's, even for the owner's own session
    assert_eq!(
        put(
            &s,
            &s.filer,
            "personal-alice",
            ".eri-filing.json",
            b"{}",
            true
        )
        .status,
        403
    );
    assert_eq!(
        put(
            &s,
            &s.full,
            "personal-alice",
            ".eri-filing.json",
            b"{}",
            true
        )
        .status,
        200,
        "the owner's own session still can"
    );
}

#[test]
fn it_moves_but_never_replaces_and_deletes_only_what_it_wrote() {
    let s = start(&["personal-alice"], &ALL);
    put(&s, &s.full, "personal-alice", "Human.txt", b"h", true);
    let mine = j(&put(&s, &s.filer, "personal-alice", "Mine.txt", b"m", true))["id"]
        .as_str()
        .unwrap()
        .to_owned();
    assert_eq!(
        ops(
            &s,
            &s.filer,
            "personal-alice",
            json!({"op": "mkdir", "path": "Taxes"})
        )["ok"],
        true
    );
    assert_eq!(
        ops(
            &s,
            &s.filer,
            "personal-alice",
            json!({"op": "move", "from": "Human.txt", "to": "Taxes/Human.txt"})
        )["ok"],
        true
    );
    put(&s, &s.full, "personal-alice", "Taxes/Other.txt", b"o", true);
    let r = ops(
        &s,
        &s.filer,
        "personal-alice",
        json!({"op": "move", "from": "Mine.txt", "to": "Taxes/Other.txt", "replace": true}),
    );
    assert_eq!(
        r["status"], 403,
        "a replacing move is never the filer's: {r}"
    );
    // delete: not the human's file, not without expected_item, yes its own
    let human_uid = {
        let sp = s.store.space("personal-alice").unwrap();
        let m = s
            .store
            .lookup(sp.id, &["Taxes".to_owned(), "Human.txt".to_owned()])
            .unwrap()
            .unwrap();
        m.uid_string()
    };
    let r = ops(
        &s,
        &s.filer,
        "personal-alice",
        json!({"op": "delete", "path": "Taxes/Human.txt", "expected_item": human_uid}),
    );
    assert_eq!(
        r["status"], 403,
        "a file the filer only MOVED is not its own to delete: {r}"
    );
    let r = ops(
        &s,
        &s.filer,
        "personal-alice",
        json!({"op": "delete", "path": "Mine.txt"}),
    );
    assert_eq!(r["status"], 403, "no expected_item: {r}");
    let r = ops(
        &s,
        &s.filer,
        "personal-alice",
        json!({"op": "delete", "path": "Mine.txt", "expected_item": mine}),
    );
    assert_eq!(r["ok"], true, "{r}");
    // restore: its own deletion yes, a human's deletion no
    let trash = j(&call(
        &s,
        &s.filer,
        "GET",
        "/v1/files/personal-alice/trash",
        b"",
        &[],
    ));
    let id = trash["trash"][0]["id"].as_i64().unwrap();
    assert_eq!(
        call(
            &s,
            &s.filer,
            "POST",
            &format!("/v1/files/personal-alice/trash/{id}/restore"),
            b"",
            &[]
        )
        .status,
        200
    );
    let r = ops(
        &s,
        &s.full,
        "personal-alice",
        json!({"op": "delete", "path": "Taxes/Other.txt"}),
    );
    assert_eq!(r["ok"], true, "{r}");
    let trash = j(&call(
        &s,
        &s.filer,
        "GET",
        "/v1/files/personal-alice/trash",
        b"",
        &[],
    ));
    let id2 = trash["trash"][0]["id"].as_i64().unwrap();
    assert_eq!(
        call(
            &s,
            &s.filer,
            "POST",
            &format!("/v1/files/personal-alice/trash/{id2}/restore"),
            b"",
            &[]
        )
        .status,
        403,
        "a human's deletion is not the filer's to undo"
    );
    assert_eq!(
        ops(
            &s,
            &s.filer,
            "personal-alice",
            json!({"op": "restore", "trash_id": id2})
        )["status"],
        403
    );
}

#[test]
fn the_source_of_a_verified_cross_space_copy_may_be_deleted_and_nothing_else() {
    let s = start(&["personal-alice", "family-space"], &ALL);
    let src = j(&put(
        &s,
        &s.full,
        "personal-alice",
        "Contract.txt",
        b"same bytes",
        true,
    ))["id"]
        .as_str()
        .unwrap()
        .to_owned();
    let copy = j(&put(
        &s,
        &s.filer,
        "family-space",
        "Contract.txt",
        b"same bytes",
        true,
    ))["id"]
        .as_str()
        .unwrap()
        .to_owned();
    let other = j(&put(
        &s,
        &s.filer,
        "family-space",
        "Other.txt",
        b"different",
        true,
    ))["id"]
        .as_str()
        .unwrap()
        .to_owned();
    let human_copy = j(&put(
        &s,
        &s.full,
        "family-space",
        "ByHand.txt",
        b"same bytes",
        true,
    ))["id"]
        .as_str()
        .unwrap()
        .to_owned();
    let del = |proof: Value| {
        ops(
            &s,
            &s.filer,
            "personal-alice",
            json!({"op": "delete", "path": "Contract.txt", "expected_item": src, "copy_verified": proof}),
        )
    };
    assert_eq!(
        del(json!({"space": "family-space", "item": other}))["status"],
        403,
        "a copy with other bytes proves nothing"
    );
    assert_eq!(
        del(json!({"space": "family-space", "item": human_copy}))["status"],
        403,
        "a copy the filer did not make proves nothing"
    );
    assert_eq!(
        del(json!({"space": "personal-alice", "item": copy}))["status"],
        403,
        "the copy lives in ANOTHER space"
    );
    assert_eq!(del(json!({"item": copy}))["status"], 403);
    assert_eq!(
        del(json!({"space": "family-space", "item": copy}))["ok"],
        true
    );
    // a space outside `sp` is no proof either
    let t = start(&["personal-alice"], &ALL);
    let src = j(&put(&t, &t.full, "personal-alice", "C.txt", b"x", true))["id"]
        .as_str()
        .unwrap()
        .to_owned();
    let c2 = j(&put(&t, &t.full, "family-space", "C.txt", b"x", true))["id"]
        .as_str()
        .unwrap()
        .to_owned();
    let r = ops(
        &t,
        &t.filer,
        "personal-alice",
        json!({"op": "delete", "path": "C.txt", "expected_item": src, "copy_verified": {"space": "family-space", "item": c2}}),
    );
    assert_eq!(r["status"], 403, "{r}");
}

#[test]
fn a_session_is_delegated_completely_or_not_at_all() {
    let key = kp(1);
    let s = start(&["personal-alice"], &ALL);
    for (k, v) in [
        ("sp", json!(["personal-alice"])),
        ("ops", json!(["read"])),
        ("agt", json!("filing")),
    ] {
        let mut c = claims("alice", &["alice"], &["alice"], "dev-x");
        c[k] = v;
        let tok = session(&key, KID, &c);
        assert_eq!(
            call(&s, &tok, "GET", "/v1/files/spaces", b"", &[]).status,
            401,
            "{k} alone is not a delegation"
        );
    }
    for (agt, sp, op) in [
        ("coding", json!(["personal-alice"]), "read"),
        ("filing", json!([]), "read"),
        ("filing", json!(["personal-alice"]), "everything"),
    ] {
        let mut c = claims("alice", &["alice"], &["alice"], "dev-y");
        c["agt"] = json!(agt);
        c["sp"] = sp;
        c["ops"] = json!([op]);
        let tok = session(&key, KID, &c);
        assert_eq!(
            call(&s, &tok, "GET", "/v1/files/spaces", b"", &[]).status,
            401
        );
    }
}

#[test]
fn a_delegated_move_never_crosses_a_nobrain_boundary_or_into_another_audience() {
    let s = start(&["personal-alice"], &ALL);
    let sp = "personal-alice";
    for d in ["Open", "Open2", "Private", "Shared"] {
        assert_eq!(
            ops(&s, &s.full, sp, json!({"op": "mkdir", "path": d}))["ok"],
            true
        );
    }
    assert_eq!(
        put(&s, &s.full, sp, "Private/.nobrain", b"", true).status,
        200
    );
    put(&s, &s.full, sp, "Open/a.txt", b"a", true);
    put(&s, &s.full, sp, "Private/x.txt", b"x", true);
    // Shared is a folder somebody else can see
    let space = s.store.space(sp).unwrap();
    let shared = s
        .store
        .lookup(space.id, &["Shared".to_owned()])
        .unwrap()
        .unwrap();
    s.store
        .set_folder_member(
            space.id,
            "alice",
            &shared.uid,
            "bob",
            eri_files_core::members::Role::Read,
            "alice",
        )
        .unwrap();
    let mv = |from: &str, to: &str| {
        ops(
            &s,
            &s.filer,
            sp,
            json!({"op": "move", "from": from, "to": to}),
        )
    };
    // into a `.nobrain` folder, out of one, into a folder with another audience: refused
    for (from, to) in [
        ("Open/a.txt", "Private/a.txt"),
        ("Private/x.txt", "Open/x.txt"),
        ("Open/a.txt", "Shared/a.txt"),
        ("Private/.nobrain", "Open/.nobrain"),
    ] {
        let r = mv(from, to);
        assert_eq!(r["status"], 403, "{from} -> {to}: {r}");
    }
    // the same file is not touched, and a move that stays inside its boundary is fine
    assert!(
        s.store
            .lookup(space.id, &["Open".to_owned(), "a.txt".to_owned()])
            .unwrap()
            .is_some()
    );
    assert_eq!(mv("Open/a.txt", "Open2/a.txt")["ok"], true);
    assert_eq!(
        ops(
            &s,
            &s.filer,
            sp,
            json!({"op": "mkdir", "path": "Private/sub"})
        )["ok"],
        true
    );
    assert_eq!(mv("Private/x.txt", "Private/sub/x.txt")["ok"], true);
    // and the person herself is not held to it
    let r = ops(
        &s,
        &s.full,
        sp,
        json!({"op": "move", "from": "Open2/a.txt", "to": "Private/a.txt"}),
    );
    assert_eq!(r["ok"], true, "{r}");
    // the item answer says what the place's policy is NOW, inherited
    let get = |p: &[&str]| {
        let m = s
            .store
            .lookup(
                space.id,
                &p.iter().map(|x| (*x).to_owned()).collect::<Vec<_>>(),
            )
            .unwrap()
            .unwrap();
        j(&call(
            &s,
            &s.full,
            "GET",
            &format!("/v1/files/{sp}/items/{}", m.uid_string()),
            b"",
            &[],
        ))
    };
    assert_eq!(get(&["Private", "sub", "x.txt"])["nobrain"], true);
    assert_eq!(get(&["Private", "a.txt"])["nobrain"], true);
    put(&s, &s.full, sp, "Open/b.txt", b"b", true);
    assert_eq!(get(&["Open", "b.txt"])["nobrain"], false);
}

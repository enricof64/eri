// SPDX-License-Identifier: MPL-2.0
//! Sharing with an answer (docs/dev/eri-files-identity-and-invites.md): an offer of a space or a folder gives nothing until the person
//! accepts it as themselves; who may offer what is the rule of the direct grants; the person is told through the assistant's signed
//! internal endpoint; and a person lists and revokes only their own devices. Every name is invented.

use eri_files_core::httpc;
use eri_files_core::{Actor, Base, Store, StoreConfig};
use eri_files_server::config::Config;
use eri_files_server::{App, router};
use serde_json::{Value, json};
use std::io::{Read, Write};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::Duration;

struct Srv {
    base: String,
    store: Arc<Store>,
    dir: PathBuf,
    admin: String,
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

fn start(notify: Option<(&str, &str)>) -> Srv {
    let dir = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join(format!(
            "erif-off-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
    std::fs::create_dir_all(dir.join("vol")).unwrap();
    let vol = format!("main={}", dir.join("vol").display());
    let secrets = dir.join("secrets.json");
    let mut env = vec![
        ("ERI_FILES_VOLUMES", vol.clone()),
        ("ERI_FILES_RESERVE_MB", "0".to_owned()),
        ("ERI_FILES_FOLDER_SHARING", "1".to_owned()),
    ];
    if let Some((url, secret_json)) = notify {
        std::fs::write(&secrets, secret_json).unwrap();
        env.push(("ERI_FILES_NOTIFY_URL", url.to_owned()));
        env.push((
            "ERI_FILES_NOTIFY_SECRETS_FILE",
            secrets.display().to_string(),
        ));
    }
    let env: Vec<(&str, &str)> = env.iter().map(|(k, v)| (*k, v.as_str())).collect();
    let cfg = Config::from_source(&env[..]).unwrap();
    let store = Arc::new(Store::open(cfg.volumes.clone(), StoreConfig::default()).unwrap());
    for (n, scope) in [
        ("personal-alice", "alice"),
        ("personal-bob", "bob"),
        ("family-space", "family"),
    ] {
        store.add_space(n, "personal", scope, "main", None).unwrap();
    }
    let tok = |name: &str, scope: &str| {
        let t = eri_files_server::auth::new_token().unwrap();
        store.add_device(name, scope, &t).unwrap();
        t
    };
    let (admin, alice, bob, carol) = (
        tok("owner", "all"),
        tok("alice-phone", "alice+family"),
        tok("bob-phone", "bob+family"),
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
        admin,
        alice,
        bob,
        carol,
        _rt: rt,
    }
}

fn call(s: &Srv, tok: Option<&str>, method: &str, path: &str, body: &Value) -> httpc::Resp {
    let auth = tok.map(|t| format!("Bearer {t}"));
    let mut h = vec![("Content-Type", "application/json")];
    if let Some(a) = auth.as_deref() {
        h.push(("Authorization", a));
    }
    let b = if body.is_null() {
        Vec::new()
    } else {
        body.to_string().into_bytes()
    };
    httpc::request(
        method,
        &format!("{}{path}", s.base),
        &h,
        &b,
        Duration::from_secs(30),
        1 << 20,
    )
    .unwrap()
}
fn j(r: &httpc::Resp) -> Value {
    serde_json::from_slice(&r.body).unwrap_or_default()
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
fn mkdir(s: &Srv, path: &str) -> String {
    let sp = s.store.space("personal-alice").unwrap();
    let rel: Vec<String> = path.split('/').map(str::to_owned).collect();
    uid_str(
        &s.store
            .commit_mkdir(&sp, &rel, &Actor::new("test"))
            .unwrap()
            .uid,
    )
}
fn offer(s: &Srv, tok: &str, space: &str, body: Value) -> httpc::Resp {
    call(
        s,
        Some(tok),
        "POST",
        &format!("/v1/files/{space}/invitations"),
        &body,
    )
}
fn can_read_alice(s: &Srv, tok: &str) -> u16 {
    call(
        s,
        Some(tok),
        "GET",
        "/v1/files/personal-alice/tree",
        &Value::Null,
    )
    .status
}
fn inbox(s: &Srv, tok: &str, key: &str) -> Vec<Value> {
    j(&call(
        s,
        Some(tok),
        "GET",
        "/v1/files/invitations",
        &Value::Null,
    ))[key]
        .as_array()
        .cloned()
        .unwrap_or_default()
}

#[test]
fn a_space_offer_gives_nothing_until_the_person_accepts_as_themselves() {
    let s = start(None);
    assert_ne!(can_read_alice(&s, &s.bob), 200);
    let r = offer(
        &s,
        &s.alice,
        "personal-alice",
        json!({"member": "bob", "role": "write"}),
    );
    assert_eq!(r.status, 201, "{}", String::from_utf8_lossy(&r.body));
    let id = j(&r)["id"].as_i64().unwrap();
    // still nothing: an offer is not a grant
    assert_ne!(can_read_alice(&s, &s.bob), 200);
    let rec = inbox(&s, &s.bob, "received");
    assert_eq!(rec.len(), 1);
    assert_eq!(rec[0]["from"], "alice");
    assert_eq!(rec[0]["kind"], "space");
    assert_eq!(rec[0]["role"], "write");
    // it is bob's alone: carol sees nothing and cannot answer; the owner credential cannot answer for bob either
    assert!(inbox(&s, &s.carol, "received").is_empty());
    for t in [&s.carol, &s.admin, &s.alice] {
        assert_eq!(
            call(
                &s,
                Some(t),
                "POST",
                &format!("/v1/files/invitations/{id}/accept"),
                &Value::Null
            )
            .status,
            404
        );
    }
    assert_ne!(can_read_alice(&s, &s.bob), 200);
    assert_eq!(
        call(
            &s,
            None,
            "POST",
            &format!("/v1/files/invitations/{id}/accept"),
            &Value::Null
        )
        .status,
        401
    );
    // bob accepts, once
    let a = call(
        &s,
        Some(&s.bob),
        "POST",
        &format!("/v1/files/invitations/{id}/accept"),
        &Value::Null,
    );
    assert_eq!(a.status, 200);
    assert_eq!(can_read_alice(&s, &s.bob), 200);
    assert_eq!(
        call(
            &s,
            Some(&s.bob),
            "POST",
            &format!("/v1/files/invitations/{id}/accept"),
            &Value::Null
        )
        .status,
        404
    );
    assert!(inbox(&s, &s.bob, "received").is_empty());
    let sent = inbox(&s, &s.alice, "sent");
    assert_eq!(sent[0]["status"], "accepted");
    assert_eq!(sent[0]["member"], "bob");
    // taking it back afterwards is the ordinary member route
    assert_eq!(
        call(
            &s,
            Some(&s.alice),
            "DELETE",
            "/v1/files/personal-alice/members/bob",
            &Value::Null
        )
        .status,
        204
    );
    assert_ne!(can_read_alice(&s, &s.bob), 200);
}

#[test]
fn declining_withdrawing_and_offering_twice() {
    let s = start(None);
    let id = j(&offer(
        &s,
        &s.alice,
        "personal-alice",
        json!({"member": "bob", "role": "read"}),
    ))["id"]
        .as_i64()
        .unwrap();
    // the same thing to the same person while it waits
    assert_eq!(
        offer(
            &s,
            &s.alice,
            "personal-alice",
            json!({"member": "bob", "role": "read"})
        )
        .status,
        409
    );
    assert_eq!(
        call(
            &s,
            Some(&s.bob),
            "POST",
            &format!("/v1/files/invitations/{id}/decline"),
            &Value::Null
        )
        .status,
        200
    );
    assert_ne!(can_read_alice(&s, &s.bob), 200);
    // declined: it can be offered again; withdrawing is for the inviter (and the owner), not for the invitee or a stranger
    let id2 = j(&offer(
        &s,
        &s.alice,
        "personal-alice",
        json!({"member": "bob", "role": "read"}),
    ))["id"]
        .as_i64()
        .unwrap();
    for t in [&s.bob, &s.carol] {
        assert_eq!(
            call(
                &s,
                Some(t),
                "DELETE",
                &format!("/v1/files/invitations/{id2}"),
                &Value::Null
            )
            .status,
            404
        );
    }
    assert_eq!(
        call(
            &s,
            Some(&s.alice),
            "DELETE",
            &format!("/v1/files/invitations/{id2}"),
            &Value::Null
        )
        .status,
        204
    );
    assert_eq!(
        call(
            &s,
            Some(&s.bob),
            "POST",
            &format!("/v1/files/invitations/{id2}/accept"),
            &Value::Null
        )
        .status,
        404
    );
    assert_ne!(can_read_alice(&s, &s.bob), 200);
}

#[test]
fn who_may_offer_what_is_the_rule_of_the_direct_grants() {
    let s = start(None);
    let folder = mkdir(&s, "Top");
    let alice_space = s.store.space("personal-alice").unwrap();
    s.store
        .set_member(
            alice_space.id,
            "alice",
            "bob",
            eri_files_core::members::Role::Read,
            "alice",
        )
        .unwrap();
    for (who, tok, space, body, want) in [
        (
            "a family member offers the family space they co-own",
            &s.bob,
            "family-space",
            json!({"member": "carol", "role": "read"}),
            201,
        ),
        (
            "owner of the space",
            &s.alice,
            "personal-alice",
            json!({"member": "carol", "role": "read"}),
            201,
        ),
        (
            "a stranger",
            &s.carol,
            "personal-alice",
            json!({"member": "bob", "role": "read"}),
            404,
        ),
        (
            "a reader of the space",
            &s.bob,
            "personal-alice",
            json!({"member": "dave", "role": "read"}),
            403,
        ),
        (
            "to yourself",
            &s.alice,
            "personal-alice",
            json!({"member": "alice", "role": "read"}),
            400,
        ),
        (
            "to the owner of the space",
            &s.bob,
            "personal-bob",
            json!({"member": "bob", "role": "read"}),
            400,
        ),
        (
            "a role that does not exist",
            &s.alice,
            "personal-alice",
            json!({"member": "bob", "role": "owner"}),
            400,
        ),
        (
            "admin of a whole space",
            &s.alice,
            "personal-alice",
            json!({"member": "bob", "role": "admin"}),
            400,
        ),
        (
            "a folder, as the owner",
            &s.alice,
            "personal-alice",
            json!({"member": "bob", "role": "admin", "item": folder}),
            201,
        ),
        (
            "a folder nobody gave you",
            &s.carol,
            "personal-alice",
            json!({"member": "bob", "role": "read", "item": folder}),
            404,
        ),
        (
            "a folder that does not exist",
            &s.alice,
            "personal-alice",
            json!({"member": "bob", "role": "read", "item": "00000000-0000-0000-0000-000000000000"}),
            404,
        ),
        (
            "the owner credential names anybody",
            &s.admin,
            "personal-bob",
            json!({"member": "carol", "role": "write"}),
            201,
        ),
    ] {
        let r = offer(&s, tok, space, body);
        assert_eq!(
            r.status,
            want,
            "{who}: {}",
            String::from_utf8_lossy(&r.body)
        );
    }
    // a person holding only a folder cannot offer it onward, and a folder admin cannot offer themselves a bigger role
    let sp = s.store.space("personal-alice").unwrap();
    let u = eri_files_core::model::parse_hex(&folder.replace('-', "")).unwrap();
    let mut a16 = [0_u8; 16];
    a16.copy_from_slice(&u);
    s.store
        .set_folder_member(
            sp.id,
            "alice",
            &a16,
            "carol",
            eri_files_core::members::Role::Write,
            "alice",
        )
        .unwrap();
    assert_eq!(
        offer(
            &s,
            &s.carol,
            "personal-alice",
            json!({"member": "bob", "role": "read", "item": folder})
        )
        .status,
        404,
        "write on a folder is not the right to share it (a person who holds only folders does not even see the route)"
    );
}

#[test]
fn a_folder_offer_shows_up_in_shared_after_the_answer_only() {
    let s = start(None);
    let folder = mkdir(&s, "Trip");
    let id = j(&offer(
        &s,
        &s.alice,
        "personal-alice",
        json!({"member": "carol", "role": "read", "item": folder}),
    ))["id"]
        .as_i64()
        .unwrap();
    let rec = inbox(&s, &s.carol, "received");
    assert_eq!(rec[0]["kind"], "folder");
    assert_eq!(rec[0]["name"], "Trip");
    assert_eq!(rec[0]["item"], folder);
    let with_me = |t: &str| {
        j(&call(&s, Some(t), "GET", "/v1/files/shared", &Value::Null))["with_me"]
            .as_array()
            .unwrap()
            .len()
    };
    assert_eq!(with_me(&s.carol), 0);
    assert_eq!(
        call(
            &s,
            Some(&s.carol),
            "POST",
            &format!("/v1/files/invitations/{id}/accept"),
            &Value::Null
        )
        .status,
        200
    );
    assert_eq!(with_me(&s.carol), 1);
    // the folder is deleted before the person answers: the answer is a clean 404 and nothing is granted
    let f2 = mkdir(&s, "Gone");
    let id2 = j(&offer(
        &s,
        &s.alice,
        "personal-alice",
        json!({"member": "bob", "role": "read", "item": f2}),
    ))["id"]
        .as_i64()
        .unwrap();
    let sp = s.store.space("personal-alice").unwrap();
    s.store
        .commit_delete(&sp, &["Gone".to_owned()], &Base::Any, &Actor::new("test"))
        .unwrap();
    let r = call(
        &s,
        Some(&s.bob),
        "POST",
        &format!("/v1/files/invitations/{id2}/accept"),
        &Value::Null,
    );
    assert_eq!(r.status, 404, "{}", String::from_utf8_lossy(&r.body));
    assert_eq!(with_me(&s.bob), 0);
}

#[test]
fn the_person_is_told_through_the_signed_internal_endpoint() {
    // a one-shot HTTP receiver
    let got: Arc<Mutex<Vec<(String, String, String)>>> = Arc::new(Mutex::new(Vec::new()));
    let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let port = l.local_addr().unwrap().port();
    let g2 = got.clone();
    std::thread::spawn(move || {
        for st in l.incoming() {
            let Ok(mut st) = st else { break };
            // the headers and the body can arrive in two segments: read until the declared length is there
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
            let sig = text
                .lines()
                .find_map(|l| {
                    l.to_ascii_lowercase()
                        .strip_prefix("x-hub-signature-256: ")
                        .map(str::to_owned)
                })
                .unwrap_or_default();
            let body = text.split("\r\n\r\n").nth(1).unwrap_or("").to_owned();
            g2.lock().unwrap().push((path, sig, body));
            let _ = st
                .write_all(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok");
        }
    });
    let s = start(Some((
        &format!("http://127.0.0.1:{port}/v1/internal/push"),
        r#"{"push-bob":"s3cret-bob"}"#,
    )));
    assert_eq!(
        offer(
            &s,
            &s.alice,
            "personal-alice",
            json!({"member": "bob", "role": "read"})
        )
        .status,
        201
    );
    // the notice is sent after the answer: wait a little for it
    for _ in 0..50 {
        if !got.lock().unwrap().is_empty() {
            break;
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    let v = got.lock().unwrap().clone();
    assert_eq!(v.len(), 1, "{v:?}");
    let (path, sig, body) = &v[0];
    assert_eq!(path, "/v1/internal/push/push-bob");
    let want = format!(
        "sha256={}",
        eri_files_core::model::hex(&eri_files_server::notify::hmac_sha256(
            b"s3cret-bob",
            body.as_bytes()
        ))
    );
    assert_eq!(sig, &want);
    let b: Value = serde_json::from_str(body).unwrap();
    assert!(
        b["deep_link"]
            .as_str()
            .unwrap()
            .starts_with("brain://files/invitations?id=")
    );
    assert!(!body.contains("s3cret"));
    // a person with no secret configured is simply not notified; the offer still stands
    assert_eq!(
        offer(
            &s,
            &s.alice,
            "personal-alice",
            json!({"member": "carol", "role": "read"})
        )
        .status,
        201
    );
    std::thread::sleep(Duration::from_millis(500));
    assert_eq!(got.lock().unwrap().len(), 1);
}

#[test]
fn a_person_lists_and_revokes_only_their_own_devices() {
    let s = start(None);
    let mine = |tok: &str| -> Vec<String> {
        j(&call(
            &s,
            Some(tok),
            "GET",
            "/v1/files/devices",
            &Value::Null,
        ))["devices"]
            .as_array()
            .unwrap()
            .iter()
            .map(|d| d["name"].as_str().unwrap().to_owned())
            .collect()
    };
    // alice and bob both hold the family scope; neither sees the other's phone
    assert_eq!(mine(&s.alice), vec!["alice-phone"]);
    assert_eq!(mine(&s.bob), vec!["bob-phone"]);
    assert_eq!(mine(&s.admin).len(), 4);
    let bob_id = s
        .store
        .device_list()
        .unwrap()
        .into_iter()
        .find(|d| d.name == "bob-phone")
        .unwrap()
        .id;
    assert_eq!(
        call(
            &s,
            Some(&s.alice),
            "DELETE",
            &format!("/v1/files/devices/{bob_id}"),
            &Value::Null
        )
        .status,
        404
    );
    assert_eq!(
        call(&s, Some(&s.bob), "GET", "/v1/files/spaces", &Value::Null).status,
        200
    );
    // minting follows the same ceiling: only for yourself
    assert_eq!(
        call(
            &s,
            Some(&s.alice),
            "POST",
            "/v1/files/devices",
            &json!({"name": "x", "scope": "bob"})
        )
        .status,
        403
    );
    assert_eq!(
        call(
            &s,
            Some(&s.alice),
            "POST",
            "/v1/files/devices",
            &json!({"name": "x", "scope": "family+alice"})
        )
        .status,
        403
    );
    assert_eq!(
        call(
            &s,
            Some(&s.alice),
            "POST",
            "/v1/files/devices",
            &json!({"name": "x", "scope": "all"})
        )
        .status,
        403
    );
    let r = call(
        &s,
        Some(&s.alice),
        "POST",
        "/v1/files/devices",
        &json!({"name": "tablet", "scope": "alice", "readonly": true}),
    );
    assert_eq!(r.status, 201);
    let tok = j(&r)["token"].as_str().unwrap().to_owned();
    assert_eq!(
        r.headers
            .iter()
            .find(|(k, _)| k.eq_ignore_ascii_case("cache-control"))
            .map(|(_, v)| v.as_str()),
        Some("no-store")
    );
    // the read-only device reads and never writes
    assert_eq!(
        call(
            &s,
            Some(&tok),
            "GET",
            "/v1/files/personal-alice/tree",
            &Value::Null
        )
        .status,
        200
    );
    let put = httpc::request(
        "PUT",
        &format!("{}/v1/files/personal-alice/content?path=a.txt", s.base),
        &[("Authorization", &format!("Bearer {tok}"))],
        b"hi",
        Duration::from_secs(30),
        1 << 20,
    )
    .unwrap();
    assert_eq!(put.status, 403);
    // it is alice's to revoke (and the owner's), and the token stops at once
    let id = s
        .store
        .device_list()
        .unwrap()
        .into_iter()
        .find(|d| d.name == "tablet")
        .unwrap()
        .id;
    assert_eq!(
        call(
            &s,
            Some(&s.bob),
            "DELETE",
            &format!("/v1/files/devices/{id}"),
            &Value::Null
        )
        .status,
        404
    );
    assert_eq!(
        call(
            &s,
            Some(&s.alice),
            "DELETE",
            &format!("/v1/files/devices/{id}"),
            &Value::Null
        )
        .status,
        204
    );
    assert_eq!(
        call(&s, Some(&tok), "GET", "/v1/files/spaces", &Value::Null).status,
        401
    );
}

#[test]
fn the_route_matrix_matches_the_golden_file() {
    let s = start(None);
    let folder = mkdir(&s, "Top");
    let principals: Vec<(&str, Option<String>)> = vec![
        ("owner", Some(s.admin.clone())),
        ("alice-space-owner", Some(s.alice.clone())),
        ("bob-family-member", Some(s.bob.clone())),
        ("carol-stranger", Some(s.carol.clone())),
        ("anonymous", None),
    ];
    let mut lines = Vec::new();
    for (who, tok) in &principals {
        let cases: Vec<(&str, String, Value)> = vec![
            (
                "offer space read",
                "POST personal-alice".into(),
                json!({"member": "dave", "role": "read"}),
            ),
            (
                "offer space write",
                "POST personal-alice".into(),
                json!({"member": "erin", "role": "write"}),
            ),
            (
                "offer folder admin",
                "POST personal-alice".into(),
                json!({"member": "frank", "role": "admin", "item": folder}),
            ),
            (
                "offer family space",
                "POST family-space".into(),
                json!({"member": "gina", "role": "read"}),
            ),
        ];
        for (label, route, body) in cases {
            let space = route.trim_start_matches("POST ");
            let r = call(
                &s,
                tok.as_deref(),
                "POST",
                &format!("/v1/files/{space}/invitations"),
                &body,
            );
            lines.push(json!({"principal": who, "route": "POST /v1/files/{space}/invitations", "case": label, "space": space, "status": r.status}).to_string());
        }
        for (m, p) in [
            ("GET", "/v1/files/invitations"),
            ("DELETE", "/v1/files/invitations/999999"),
            ("POST", "/v1/files/invitations/999999/accept"),
            ("POST", "/v1/files/invitations/999999/decline"),
            ("GET", "/v1/files/devices"),
            ("DELETE", "/v1/files/devices/999999"),
        ] {
            let r = call(&s, tok.as_deref(), m, p, &Value::Null);
            lines.push(json!({"principal": who, "route": format!("{m} {p}"), "case": "-", "space": "-", "status": r.status}).to_string());
        }
    }
    let text = lines.join("\n") + "\n";
    let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../../shared/authz-golden/files-offers.jsonl");
    if std::env::var_os("ERI_FILES_GOLDEN_WRITE").is_some() {
        std::fs::write(&path, &text).unwrap();
    }
    let want = std::fs::read_to_string(&path).unwrap_or_default();
    assert_eq!(
        want, text,
        "stale: ERI_FILES_GOLDEN_WRITE=1 cargo test -p eri-files-server --test offers"
    );
    // properties of the table, whatever the file says: a stranger and an anonymous caller never create an offer, and nobody but the
    // owner credential or the owner of a space offers its space
    for l in text.lines() {
        let v: Value = serde_json::from_str(l).unwrap();
        if v["route"] == "POST /v1/files/{space}/invitations" && v["status"] == 201 {
            let who = v["principal"].as_str().unwrap();
            assert!(
                ["owner", "alice-space-owner"].contains(&who) || v["space"] == "family-space",
                "{l}"
            );
            assert_ne!(who, "carol-stranger");
        }
    }
}

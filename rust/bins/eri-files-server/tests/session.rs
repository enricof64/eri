// SPDX-License-Identifier: MPL-2.0
//! The short-lived session tokens over real HTTP (docs/dev/eri-files-identity-and-invites.md, `src/session.rs`): a person comes in with a
//! signed assertion verified offline against a published JWKS; every refusal that matters; the broker identity that must never work here;
//! revoking a device; key rotation without a call per request; and the three credential families kept apart. Invented names and keys.

use ed25519_compact::{KeyPair, Seed};
use eri_files_core::httpc;
use eri_files_core::{Store, StoreConfig};
use eri_files_server::config::Config;
use eri_files_server::{App, router};
use serde_json::{Value, json};
use std::io::{Read, Write};
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

const KEY_A: &str = "kid-a";
const KEY_B: &str = "kid-b";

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
    admin: String,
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
            "erif-ses-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
    std::fs::create_dir_all(dir.join("vol")).unwrap();
    let vol = format!("main={}", dir.join("vol").display());
    let mut env: Vec<(&str, &str)> = vec![
        ("ERI_FILES_VOLUMES", vol.as_str()),
        ("ERI_FILES_RESERVE_MB", "0"),
        ("ERI_FILES_FOLDER_SHARING", "1"),
    ];
    env.extend_from_slice(extra);
    let cfg = Config::from_source(&env[..]).unwrap();
    let store = Arc::new(Store::open(cfg.volumes.clone(), StoreConfig::default()).unwrap());
    for (n, scope) in [
        ("personal-alice", "alice"),
        ("personal-bob", "bob"),
        ("family-space", "family"),
    ] {
        store.add_space(n, "personal", scope, "main", None).unwrap();
    }
    let admin = eri_files_server::auth::new_token().unwrap();
    store.add_device("owner", "all", &admin).unwrap();
    let app = Arc::new(App::new(store, cfg, Default::default()));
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
        dir,
        admin,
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

fn status(s: &Srv, tok: &str, path: &str) -> u16 {
    call(s, Some(tok), "GET", path, &Value::Null).status
}

/// Files server + a JWKS endpoint that serves whatever `served` holds, and counts its hits.
fn with_jwks(served: Arc<Mutex<String>>, hits: Arc<AtomicUsize>, extra: &[(&str, &str)]) -> Srv {
    let url = http_server(move |_p, _b| {
        hits.fetch_add(1, Ordering::SeqCst);
        (200, served.lock().unwrap().clone())
    });
    let jwks = format!("{url}/v1/broker/jwks");
    let mut e: Vec<(&str, &str)> = vec![("ERI_FILES_SESSION_JWKS_URL", jwks.as_str())];
    e.extend_from_slice(extra);
    start(&e)
}

#[test]
fn a_person_comes_in_with_a_signed_session_and_is_that_person() {
    let a = kp(1);
    let served = Arc::new(Mutex::new(jwks_json(&[(KEY_A, &a)])));
    let hits = Arc::new(AtomicUsize::new(0));
    let s = with_jwks(served, hits.clone(), &[]);
    let alice = session(
        &a,
        KEY_A,
        &claims("alice", &["alice", "family"], &["alice", "family"], "dev-1"),
    );
    let bob = session(
        &a,
        KEY_A,
        &claims("bob", &["bob", "family"], &["bob", "family"], "dev-2"),
    );
    let names: Vec<String> = call(&s, Some(&alice), "GET", "/v1/files/spaces", &Value::Null)
        .body
        .pipe(|b| serde_json::from_slice::<Value>(&b).unwrap())["spaces"]
        .as_array()
        .unwrap()
        .iter()
        .map(|x| x["name"].as_str().unwrap().to_owned())
        .collect();
    assert!(
        names.contains(&"personal-alice".to_owned())
            && names.contains(&"family-space".to_owned())
            && !names.contains(&"personal-bob".to_owned()),
        "{names:?}"
    );
    // offered and accepted as the person in the claims, with no call to anybody per request
    let r = call(
        &s,
        Some(&alice),
        "POST",
        "/v1/files/personal-alice/invitations",
        &json!({"member": "bob", "role": "read"}),
    );
    assert_eq!(r.status, 201, "{}", String::from_utf8_lossy(&r.body));
    let id = serde_json::from_slice::<Value>(&r.body).unwrap()["id"]
        .as_i64()
        .unwrap();
    assert_eq!(status(&s, &bob, "/v1/files/personal-alice/tree"), 404);
    assert_eq!(
        call(
            &s,
            Some(&bob),
            "POST",
            &format!("/v1/files/invitations/{id}/accept"),
            &Value::Null
        )
        .status,
        200
    );
    assert_eq!(status(&s, &bob, "/v1/files/personal-alice/tree"), 200);
    // one JWKS fetch for the lot (it is cached)
    assert_eq!(hits.load(Ordering::SeqCst), 1);
    // a session is never the owner credential, whatever it names
    assert_eq!(
        call(
            &s,
            Some(&alice),
            "POST",
            "/v1/files/auth/invalidate",
            &json!({"all": true})
        )
        .status,
        403
    );
}

trait Pipe: Sized {
    fn pipe<R>(self, f: impl FnOnce(Self) -> R) -> R {
        f(self)
    }
}
impl<T> Pipe for T {}

#[test]
fn every_refusal_that_matters_is_a_401() {
    let a = kp(1);
    let other = kp(2);
    let served = Arc::new(Mutex::new(jwks_json(&[(KEY_A, &a)])));
    let s = with_jwks(served, Arc::new(AtomicUsize::new(0)), &[]);
    let ok = claims("alice", &["alice"], &["alice"], "dev-1");
    let t = now();
    let mut expired = ok.clone();
    expired["iat"] = json!(t - 2000);
    expired["nbf"] = json!(t - 2000);
    expired["exp"] = json!(t - 1000);
    let mut wrong_aud = ok.clone();
    wrong_aud["aud"] = json!("https://tool.example.test");
    let mut long = ok.clone();
    long["exp"] = json!(t + 3600);
    let mut future = ok.clone();
    future["nbf"] = json!(t + 3600);
    future["exp"] = json!(t + 4000);
    future["iat"] = json!(t);
    let mut owner = ok.clone();
    owner["rd"] = json!(["all"]);
    owner["wr"] = json!(["all"]);
    let mut no_dev = ok.clone();
    no_dev.as_object_mut().unwrap().remove("dev");
    let mut no_scopes = ok.clone();
    no_scopes.as_object_mut().unwrap().remove("rd");
    // the claims of a broker identity, as a tool server would present them
    let broker = json!({"iss": "second-brain", "sub": "alice", "aud": "https://tool.example.test", "iat": t, "exp": t + 120, "jti": "j", "conns": [], "cred": ""});
    let cases: Vec<(&str, String)> = vec![
        ("the good one", session(&a, KEY_A, &ok)),
        ("expired", session(&a, KEY_A, &expired)),
        ("wrong audience", session(&a, KEY_A, &wrong_aud)),
        ("lifetime over the cap", session(&a, KEY_A, &long)),
        ("not yet valid", session(&a, KEY_A, &future)),
        ("wrong key under a known kid", session(&other, KEY_A, &ok)),
        ("unknown kid", session(&other, "kid-z", &ok)),
        ("the owner scope", session(&a, KEY_A, &owner)),
        ("no device", session(&a, KEY_A, &no_dev)),
        ("no readable scopes", session(&a, KEY_A, &no_scopes)),
        (
            "a broker identity, as signed by the same key",
            sign(&a, KEY_A, "sb-broker+jwt", &broker),
        ),
        (
            "a broker identity relabelled with this audience",
            sign(
                &a,
                KEY_A,
                "sb-broker+jwt",
                &claims("alice", &["alice"], &["alice"], "d"),
            ),
        ),
        (
            "a long-lived-looking token that is not a JWS",
            "eyJhbGciOiJub25lIn0.e30.".to_owned(),
        ),
        ("garbage", "eyJ.x.y".to_owned()),
    ];
    for (name, tok) in &cases {
        let want = if *name == "the good one" { 200 } else { 401 };
        assert_eq!(status(&s, tok, "/v1/files/spaces"), want, "{name}");
    }
    // the second segment tampered: the signature no longer matches
    let good = session(&a, KEY_A, &ok);
    let mut p: Vec<&str> = good.split('.').collect();
    let forged = b64(claims("bob", &["bob"], &["bob"], "dev-1")
        .to_string()
        .as_bytes());
    p[1] = &forged;
    assert_eq!(status(&s, &p.join("."), "/v1/files/spaces"), 401);
}

#[test]
fn a_session_cannot_mint_a_device_without_a_step_up() {
    let a = kp(1);
    let s = with_jwks(
        Arc::new(Mutex::new(jwks_json(&[(KEY_A, &a)]))),
        Arc::new(AtomicUsize::new(0)),
        &[],
    );
    let body = json!({"name": "phone", "scope": "alice"});
    let plain = session(
        &a,
        KEY_A,
        &claims("alice", &["alice"], &["alice"], "dev-d1"),
    );
    assert_eq!(
        call(&s, Some(&plain), "POST", "/v1/files/devices", &body).status,
        403,
        "an ordinary session never becomes a long-lived credential"
    );
    // `devices` must be exactly `true`: a string or a number is no step-up
    for v in [json!("true"), json!(1), json!(false)] {
        let mut c = claims("alice", &["alice"], &["alice"], "dev-d2");
        c["devices"] = v;
        let t = session(&a, KEY_A, &c);
        assert_eq!(
            call(&s, Some(&t), "POST", "/v1/files/devices", &body).status,
            403
        );
    }
    let mut c = claims("alice", &["alice"], &["alice"], "dev-d3");
    c["devices"] = json!(true);
    let stepped = session(&a, KEY_A, &c);
    let r = call(&s, Some(&stepped), "POST", "/v1/files/devices", &body);
    assert_eq!(r.status, 201);
    // the new device lists with an expiry about a year out, and the owner's device (an installation `all`) with 30 days
    let list = call(&s, Some(&stepped), "GET", "/v1/files/devices", &Value::Null)
        .body
        .pipe(|b| serde_json::from_slice::<Value>(&b).unwrap());
    let exp = list["devices"][0]["expires"].as_i64().unwrap();
    let left = exp - now();
    assert!((364 * 86_400..=366 * 86_400).contains(&left), "{left}");
    // the admin device is never minted by a session either way, and lists its own short expiry
    let all = call(&s, Some(&s.admin), "GET", "/v1/files/devices", &Value::Null)
        .body
        .pipe(|b| serde_json::from_slice::<Value>(&b).unwrap());
    let owner = all["devices"]
        .as_array()
        .unwrap()
        .iter()
        .find(|d| d["name"] == "owner")
        .unwrap();
    assert!(owner["expires"].as_i64().unwrap() - now() <= 30 * 86_400);
}

#[test]
fn a_read_only_session_reads_and_never_writes() {
    let a = kp(1);
    let s = with_jwks(
        Arc::new(Mutex::new(jwks_json(&[(KEY_A, &a)]))),
        Arc::new(AtomicUsize::new(0)),
        &[],
    );
    let t = session(&a, KEY_A, &claims("alice", &["alice"], &[], "dev-ro"));
    assert_eq!(status(&s, &t, "/v1/files/personal-alice/tree"), 200);
    let put = httpc::request(
        "PUT",
        &format!("{}/v1/files/personal-alice/content?path=a.txt", s.base),
        &[("Authorization", &format!("Bearer {t}"))],
        b"hi",
        Duration::from_secs(30),
        1 << 20,
    )
    .unwrap();
    assert_eq!(put.status, 403);
}

#[test]
fn a_denied_device_stops_at_once_and_its_neighbours_do_not() {
    let a = kp(1);
    let s = with_jwks(
        Arc::new(Mutex::new(jwks_json(&[(KEY_A, &a)]))),
        Arc::new(AtomicUsize::new(0)),
        &[],
    );
    let phone = session(
        &a,
        KEY_A,
        &claims("alice", &["alice"], &["alice"], "dev-phone"),
    );
    let laptop = session(
        &a,
        KEY_A,
        &claims("alice", &["alice"], &["alice"], "dev-laptop"),
    );
    assert_eq!(status(&s, &phone, "/v1/files/spaces"), 200);
    // only the owner credential denies, and a bad id is refused
    assert_eq!(
        call(
            &s,
            Some(&phone),
            "POST",
            "/v1/files/auth/invalidate",
            &json!({"device": "dev-phone"})
        )
        .status,
        403
    );
    assert_eq!(
        call(
            &s,
            Some(&s.admin),
            "POST",
            "/v1/files/auth/invalidate",
            &json!({"device": "../x"})
        )
        .status,
        400
    );
    assert_eq!(
        call(
            &s,
            Some(&s.admin),
            "POST",
            "/v1/files/auth/invalidate",
            &json!({"device": "dev-phone"})
        )
        .status,
        200
    );
    assert_eq!(status(&s, &phone, "/v1/files/spaces"), 401);
    assert_eq!(status(&s, &laptop, "/v1/files/spaces"), 200);
    // a fresh token of the same device (a refresh) is refused too, until the old ones would have expired anyway
    let again = session(
        &a,
        KEY_A,
        &claims("alice", &["alice"], &["alice"], "dev-phone"),
    );
    assert_eq!(status(&s, &again, "/v1/files/spaces"), 401);
}

#[test]
fn a_rotated_key_is_picked_up_without_a_call_per_request() {
    let (a, b) = (kp(1), kp(2));
    let served = Arc::new(Mutex::new(jwks_json(&[(KEY_A, &a)])));
    let hits = Arc::new(AtomicUsize::new(0));
    let s = with_jwks(
        served.clone(),
        hits.clone(),
        &[("ERI_FILES_SESSION_JWKS_MIN_GAP", "1")],
    );
    let old = session(&a, KEY_A, &claims("alice", &["alice"], &["alice"], "d1"));
    let new = session(&b, KEY_B, &claims("alice", &["alice"], &["alice"], "d2"));
    assert_eq!(status(&s, &old, "/v1/files/spaces"), 200);
    // the issuer rotates: both keys are published for a while
    *served.lock().unwrap() = jwks_json(&[(KEY_A, &a), (KEY_B, &b)]);
    // the first token with the new kid forces ONE refetch (once the gap since the last fetch has passed) ...
    std::thread::sleep(Duration::from_millis(1200));
    assert_eq!(status(&s, &new, "/v1/files/spaces"), 200);
    assert_eq!(hits.load(Ordering::SeqCst), 2);
    // ... and a flood of unknown kids is not an amplifier at the issuer
    let junk = session(
        &kp(3),
        "kid-unknown",
        &claims("alice", &["alice"], &["alice"], "d3"),
    );
    for _ in 0..25 {
        assert_eq!(status(&s, &junk, "/v1/files/spaces"), 401);
    }
    assert!(
        hits.load(Ordering::SeqCst) <= 3,
        "{} fetches",
        hits.load(Ordering::SeqCst)
    );
    // both keys keep working from the cache
    assert_eq!(status(&s, &old, "/v1/files/spaces"), 200);
    assert_eq!(status(&s, &new, "/v1/files/spaces"), 200);
}

#[test]
fn an_unreachable_issuer_keeps_the_keys_already_known_and_trusts_nothing_new() {
    let (a, b) = (kp(1), kp(2));
    let served = Arc::new(Mutex::new(jwks_json(&[(KEY_A, &a)])));
    let s = with_jwks(served.clone(), Arc::new(AtomicUsize::new(0)), &[]);
    let old = session(&a, KEY_A, &claims("alice", &["alice"], &["alice"], "d1"));
    assert_eq!(status(&s, &old, "/v1/files/spaces"), 200);
    *served.lock().unwrap() = "{\"keys\":[]}".to_owned(); // an answer with no usable key is not a rotation
    let new = session(&b, KEY_B, &claims("alice", &["alice"], &["alice"], "d2"));
    assert_eq!(status(&s, &new, "/v1/files/spaces"), 401);
    assert_eq!(status(&s, &old, "/v1/files/spaces"), 200);
}

#[test]
fn the_three_credential_families_stay_apart() {
    let a = kp(1);
    let jwks = Arc::new(Mutex::new(jwks_json(&[(KEY_A, &a)])));
    // a stand-in for eri-brain-api that would grant ANY long-lived token: it must not even be asked
    let asked = Arc::new(AtomicUsize::new(0));
    let a2 = asked.clone();
    let brain = http_server(move |_p, _b| {
        a2.fetch_add(1, Ordering::SeqCst);
        (200, json!({"valid": true, "name": "x", "user_scope": "alice", "allowed_scopes": ["alice"], "writable_scopes": ["alice"], "person": "alice"}).to_string())
    });
    // with a session JWKS the long-lived ERI token is off by default
    let s = with_jwks(
        jwks.clone(),
        Arc::new(AtomicUsize::new(0)),
        &[("ERI_FILES_BRAIN_API", brain.as_str())],
    );
    assert_eq!(
        status(&s, "sbmcp_longlivedtokenlongliv", "/v1/files/spaces"),
        401
    );
    assert_eq!(
        asked.load(Ordering::SeqCst),
        0,
        "the long-lived token never reaches the verifier"
    );
    // the owner's device token is a family of its own and keeps working
    assert_eq!(status(&s, &s.admin, "/v1/files/spaces"), 200);
    // switched on explicitly (a mixed period), the long-lived token works again
    let s2 = with_jwks(
        jwks,
        Arc::new(AtomicUsize::new(0)),
        &[
            ("ERI_FILES_BRAIN_API", brain.as_str()),
            ("ERI_FILES_ACCEPT_ERI_TOKENS", "1"),
        ],
    );
    assert_eq!(
        status(&s2, "sbmcp_longlivedtokenlongliv", "/v1/files/spaces"),
        200
    );
    assert!(asked.load(Ordering::SeqCst) >= 1);
    // a session token is never mistaken for a device token or the other way round
    let t = session(&a, KEY_A, &claims("alice", &["alice"], &["alice"], "d1"));
    assert_eq!(status(&s2, &format!("erif_{t}"), "/v1/files/spaces"), 401);
}

#[test]
fn without_a_published_key_session_tokens_are_not_a_credential_at_all() {
    let a = kp(1);
    let s = start(&[]);
    let t = session(&a, KEY_A, &claims("alice", &["alice"], &["alice"], "d1"));
    assert_eq!(status(&s, &t, "/v1/files/spaces"), 401);
    assert_eq!(status(&s, &s.admin, "/v1/files/spaces"), 200);
}

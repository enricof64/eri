// SPDX-License-Identifier: MPL-2.0
//! The signed-actor gate of the bound service (`guarded`): invented data only, an empty store, no network beyond loopback.
//! What is checked: no signature = 403 whatever headers are sent; a good signature of a person reaches the route; a repeated
//! signature, a wrong secret, a stale time and a path the signature was not made for are refused; a caller that is not a plain
//! person (service, work space, admin, impersonation, LAN) is `mail.person_only`; the flag off answers `404 mail.disabled`;
//! `/health` is open and tells nothing about anyone.

mod common;
use common::{NOW, SECRET, actor, request, signed};
use eri_mail_core::crypto::MasterKey;
use eri_mail_core::unified::Service;
use eri_mail_server::actorauth::ActorAuth;
use eri_mail_server::{App, Gate, guarded, router};
use serde_json::{Value, json};
use std::net::{SocketAddr, TcpListener};
use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};

fn serve(enabled: bool) -> SocketAddr {
    static N: AtomicUsize = AtomicUsize::new(0);
    let dir = std::env::temp_dir().join(format!(
        "eri-mail-auth-{}-{}",
        std::process::id(),
        N.fetch_add(1, Ordering::Relaxed)
    ));
    std::fs::create_dir_all(&dir).unwrap();
    let master = MasterKey::from_key_text("QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVpBQkNERUY=").unwrap();
    let svc = Service::new(dir, master, r#"{"persons": {"ada": []}}"#, Box::new(|| NOW)).unwrap();
    let app = App {
        service: Arc::new(svc),
        enabled,
        pin_writes: false,
    };
    let auth = ActorAuth::new(SECRET, Arc::new(|| NOW)).unwrap();
    let r = guarded(
        router(app.clone()),
        &app,
        Gate {
            auth: Arc::new(auth),
            enabled,
        },
    );
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    l.set_nonblocking(true).unwrap();
    let addr = l.local_addr().unwrap();
    std::thread::spawn(move || {
        let rt = tokio::runtime::Builder::new_multi_thread()
            .worker_threads(2)
            .enable_all()
            .build()
            .unwrap();
        rt.block_on(async {
            let l = tokio::net::TcpListener::from_std(l).unwrap();
            axum::serve(l, r).await.unwrap();
        });
    });
    addr
}

fn http(addr: SocketAddr, target: &str, headers: &[(String, String)]) -> (u16, Value) {
    request(addr, "GET", target, headers, "")
}

fn code(v: &Value) -> &str {
    v["error"]["code"].as_str().unwrap_or("")
}

#[test]
fn unsigned_requests_are_refused_whatever_headers_they_carry() {
    let a = serve(true);
    let spoof = vec![
        ("X-ERI-Person".to_string(), "ada".to_string()),
        ("X-ERI-Actor-Kind".to_string(), "person".to_string()),
    ];
    let (st, v) = http(a, "/v1/mail/inbox", &spoof);
    assert_eq!((st, code(&v)), (403, "mail.actor_required"));
    let (st, v) = http(a, "/v1/mail/outbox/status", &spoof);
    assert_eq!((st, code(&v)), (403, "mail.actor_required"));
    let (st, _) = http(a, "/v1/mail/inbox", &[]);
    assert_eq!(st, 403);
}

#[test]
fn a_signed_person_reaches_the_route_and_a_replay_does_not() {
    let a = serve(true);
    let h = signed(
        SECRET,
        "GET",
        "/v1/mail/inbox/counts",
        NOW,
        "r-1",
        &actor("ada", "oidc"),
    );
    let (st, v) = http(a, "/v1/mail/inbox/counts", &h);
    assert_eq!(st, 200, "{v}");
    let (st, v) = http(a, "/v1/mail/inbox/counts", &h);
    assert_eq!(
        (st, code(&v)),
        (403, "mail.actor_required"),
        "a signature is good once"
    );
}

#[test]
fn a_bad_secret_a_stale_time_and_another_path_are_refused() {
    let a = serve(true);
    let ok = actor("ada", "oidc");
    let wrong = signed(
        "another-invented-secret-32-bytes-long!!",
        "GET",
        "/v1/mail/inbox",
        NOW,
        "r-2",
        &ok,
    );
    assert_eq!(http(a, "/v1/mail/inbox", &wrong).0, 403);
    let stale = signed(SECRET, "GET", "/v1/mail/inbox", NOW - 120, "r-3", &ok);
    assert_eq!(http(a, "/v1/mail/inbox", &stale).0, 403);
    let other_path = signed(SECRET, "GET", "/v1/mail/search", NOW, "r-4", &ok);
    assert_eq!(http(a, "/v1/mail/inbox", &other_path).0, 403);
}

#[test]
fn only_a_plain_person_opens_a_mailbox_even_when_the_signature_is_good() {
    let a = serve(true);
    let cases: Vec<(&str, Value)> = vec![
        (
            "service",
            json!({"user_id": "ada", "service": true, "space": null, "is_admin": false, "via": "service-token", "impersonator": ""}),
        ),
        (
            "work space",
            json!({"user_id": "ada", "service": false, "space": {"id": "w"}, "is_admin": false, "via": "oidc", "impersonator": ""}),
        ),
        (
            "admin",
            json!({"user_id": "ada", "service": false, "space": null, "is_admin": true, "via": "oidc", "impersonator": ""}),
        ),
        (
            "impersonation",
            json!({"user_id": "ada", "service": false, "space": null, "is_admin": false, "via": "oidc", "impersonator": "grace"}),
        ),
        ("lan", actor("ada", "lan")),
        ("admin token", actor("ada", "admin-token")),
    ];
    for (i, (name, act)) in cases.iter().enumerate() {
        let h = signed(
            SECRET,
            "GET",
            "/v1/mail/inbox/counts",
            NOW,
            &format!("p-{i}"),
            act,
        );
        let (st, v) = http(a, "/v1/mail/inbox/counts", &h);
        assert_eq!((st, code(&v)), (403, "mail.person_only"), "{name}");
    }
}

#[test]
fn the_flag_off_answers_404_and_health_is_open() {
    let a = serve(false);
    let (st, v) = http(a, "/v1/mail/inbox", &[]);
    assert_eq!((st, code(&v)), (404, "mail.disabled"));
    let h = signed(
        SECRET,
        "GET",
        "/v1/mail/inbox",
        NOW,
        "r-5",
        &actor("ada", "oidc"),
    );
    assert_eq!(code(&http(a, "/v1/mail/inbox", &h).1), "mail.disabled");
    let (st, v) = http(a, "/health", &[]);
    assert_eq!(st, 200);
    assert_eq!(v["status"], "ok");
    assert_eq!(v["enabled"], false);
}

#[test]
fn a_secret_below_32_bytes_is_refused_and_there_is_no_unsigned_mode() {
    assert!(ActorAuth::new("", Arc::new(|| NOW)).is_err());
    assert!(ActorAuth::new("too-short", Arc::new(|| NOW)).is_err());
}

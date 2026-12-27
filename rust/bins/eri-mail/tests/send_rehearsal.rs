// SPDX-License-Identifier: MPL-2.0
//! A rehearsal of the owner's checklist for the first real-provider run (docs/operate/mail-client.md), for every step that does
//! not need a real provider: the service as it is deployed (config files on disk, the signed actor, the real SMTP sender over a
//! loopback socket, the real outbox file, wall-clock undo window), against a FAKE SMTP server that records what it is given.
//! Invented names and the reserved `example.test` domain only. What it can NOT show: that a real provider keeps the Message-ID,
//! threads the reply, rewrites nothing in From, or accepts the credential - those stay with the owner.
//!
//! Checklist steps covered: 3 (dry run reaches no provider), 4 (live: one message, `In-Reply-To` and `References` set), 5 (our side
//! of the Message-ID: `<eri.<28 hex>@domain>`, the one the unknown-outcome lookup relies on), 6 (undo inside the window sends
//! nothing), 7 (a send-as address is the From, a stranger's is refused), 10 (the kill switch holds a waiting card, then lets it go).

mod common;
use common::{NOW, SECRET, actor, request, signed};
use eri_mail_core::crypto::MasterKey;
use eri_mail_core::unified::Service;
use eri_mail_send::engine::{Engine, Mode};
use eri_mail_server::actorauth::ActorAuth;
use eri_mail_server::{App, Gate, guarded, router, send_wiring};
use serde_json::{Value, json};
use std::io::{BufRead, BufReader, Write};
use std::net::{SocketAddr, TcpListener};
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};

type Received = Arc<Mutex<Vec<(String, String)>>>;

/// A tiny SMTP server: records the envelope sender and the DATA of every message, answers 250 to everything it should.
fn fake_smtp() -> (u16, Received) {
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = l.local_addr().unwrap().port();
    let got: Received = Arc::default();
    let sink = got.clone();
    std::thread::spawn(move || {
        for conn in l.incoming() {
            let Ok(s) = conn else { continue };
            let sink = sink.clone();
            std::thread::spawn(move || {
                let mut w = s.try_clone().unwrap();
                let mut r = BufReader::new(s);
                let _ = w.write_all(b"220 fake.example.test ESMTP\r\n");
                let (mut from, mut data, mut in_data) = (String::new(), String::new(), false);
                let mut line = String::new();
                loop {
                    line.clear();
                    if r.read_line(&mut line).unwrap_or(0) == 0 {
                        return;
                    }
                    if in_data {
                        if line == ".\r\n" {
                            in_data = false;
                            sink.lock()
                                .unwrap()
                                .push((from.clone(), std::mem::take(&mut data)));
                            let _ = w.write_all(b"250 2.0.0 queued\r\n");
                        } else {
                            data.push_str(
                                line.strip_prefix("..")
                                    .map_or(line.as_str(), |_| &line[1..]),
                            );
                        }
                        continue;
                    }
                    let up = line.to_ascii_uppercase();
                    let reply: &[u8] = if up.starts_with("EHLO") {
                        b"250-fake.example.test\r\n250 8BITMIME\r\n"
                    } else if up.starts_with("MAIL FROM:") {
                        from = line["MAIL FROM:".len()..]
                            .trim()
                            .trim_matches(['<', '>'])
                            .to_string();
                        b"250 ok\r\n"
                    } else if up.starts_with("DATA") {
                        in_data = true;
                        b"354 go\r\n"
                    } else if up.starts_with("QUIT") {
                        let _ = w.write_all(b"221 bye\r\n");
                        return;
                    } else {
                        b"250 ok\r\n"
                    };
                    let _ = w.write_all(reply);
                }
            });
        }
    });
    (port, got)
}

struct Rig {
    addr: SocketAddr,
    engine: Arc<Engine>,
    got: Received,
    rt: tokio::runtime::Runtime,
    rid: AtomicUsize,
}

fn rig(mode: &str) -> Rig {
    static N: AtomicUsize = AtomicUsize::new(0);
    let dir: PathBuf = std::env::temp_dir().join(format!(
        "eri-mail-rehearsal-{}-{}",
        std::process::id(),
        N.fetch_add(1, Ordering::Relaxed)
    ));
    let (store, outbox) = (dir.join("store"), dir.join("outbox"));
    std::fs::create_dir_all(&store).unwrap();
    std::fs::create_dir_all(&outbox).unwrap();
    let (port, got) = fake_smtp();
    std::fs::write(dir.join("send.key"), "ab".repeat(32)).unwrap();
    {
        use std::os::unix::fs::PermissionsExt; // the key file must not be open to others (as the Python store checks)
        std::fs::set_permissions(dir.join("send.key"), std::fs::Permissions::from_mode(0o600))
            .unwrap();
    }
    let boxes = json!({"ada": {"box1": {
        "address": "ada@example.test", "aliases": ["ada.work@example.test"], "send_enabled": true, "undo_s": 5,
        "smtp": {"host": "127.0.0.1", "port": port, "tls": "plain", "insecure_plain": true}
    }}});
    std::fs::write(dir.join("send-boxes.json"), boxes.to_string()).unwrap();
    let p = |n: &str| dir.join(n).to_string_lossy().into_owned();
    let (outbox_s, key_s, boxes_s) = (
        outbox.to_string_lossy().into_owned(),
        p("send.key"),
        p("send-boxes.json"),
    );
    let env = [
        ("ERI_MAIL_SEND_DIR", outbox_s.as_str()),
        ("ERI_MAIL_SEND_KEY_FILE", key_s.as_str()),
        ("ERI_MAIL_SEND_MAILBOXES_FILE", boxes_s.as_str()),
        ("ERI_MAIL_SEND", mode),
    ];
    let engine = send_wiring::build(&env)
        .unwrap()
        .expect("sending is configured");
    let master = MasterKey::from_key_text("QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVpBQkNERUY=").unwrap();
    let svc = Service::new(
        store,
        master,
        r#"{"persons": {"ada": []}}"#,
        Box::new(|| NOW),
    )
    .unwrap();
    let app = App {
        service: Arc::new(svc),
        enabled: true,
        pin_writes: false,
    };
    let inner = router(app.clone()).merge(eri_mail_send::http::router(eri_mail_send::http::App {
        engine: engine.clone(),
        enabled: true,
    }));
    // the real clock here (the window is real): the signature's time is the real time too
    let auth = ActorAuth::new(SECRET, eri_mail_server::actorauth::system_now()).unwrap();
    let r = guarded(
        inner,
        &app,
        Gate {
            auth: Arc::new(auth),
            enabled: true,
        },
    );
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    l.set_nonblocking(true).unwrap();
    let addr = l.local_addr().unwrap();
    std::thread::spawn(move || {
        tokio::runtime::Builder::new_multi_thread()
            .worker_threads(2)
            .enable_all()
            .build()
            .unwrap()
            .block_on(async {
                axum::serve(tokio::net::TcpListener::from_std(l).unwrap(), r)
                    .await
                    .unwrap();
            });
    });
    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()
        .unwrap();
    Rig {
        addr,
        engine,
        got,
        rt,
        rid: AtomicUsize::new(0),
    }
}

impl Rig {
    fn call(&self, method: &str, path: &str, body: &Value) -> (u16, Value) {
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs() as i64;
        let rid = format!("rh-{}", self.rid.fetch_add(1, Ordering::Relaxed));
        let h = signed(SECRET, method, path, now, &rid, &actor("ada", "oidc"));
        request(self.addr, method, path, &h, &body.to_string())
    }
    /// create + send now; returns (card id, nonce, send answer)
    fn card_and_send(&self, draft: Value) -> (String, String, (u16, Value)) {
        let (st, v) = self.call("POST", "/v1/mail/outbox/mailboxes/box1/cards", &draft);
        assert_eq!(st, 200, "{v}");
        let (id, nonce) = (
            v["id"].as_str().unwrap().to_string(),
            v["nonce"].as_str().unwrap().to_string(),
        );
        let sent = self.call(
            "POST",
            &format!("/v1/mail/outbox/cards/{id}/send"),
            &json!({"nonce": nonce}),
        );
        (id, nonce, sent)
    }
    fn state(&self, id: &str) -> String {
        self.call("GET", &format!("/v1/mail/outbox/cards/{id}"), &json!({}))
            .1["state"]
            .as_str()
            .unwrap_or("")
            .to_string()
    }
    /// let the 5 s undo window pass and run one scheduler pass
    fn wait_window_and_tick(&self) {
        std::thread::sleep(std::time::Duration::from_millis(5_600));
        self.rt.block_on(self.engine.tick()).unwrap();
    }
    fn received(&self) -> Vec<(String, String)> {
        self.got.lock().unwrap().clone()
    }
}

fn draft() -> Value {
    json!({"to": ["grace@example.test"], "subject": "Rehearsal", "body": "An invented body."})
}

fn header<'a>(raw: &'a str, name: &str) -> Option<&'a str> {
    let head = raw.split("\r\n\r\n").next().unwrap_or("");
    head.lines()
        .find_map(|l| l.strip_prefix(&format!("{name}: ")))
}

fn is_eri_message_id(v: &str) -> bool {
    v.strip_prefix("<eri.")
        .and_then(|r| r.strip_suffix("@example.test>"))
        .is_some_and(|hex| {
            hex.len() == 28
                && hex
                    .bytes()
                    .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
        })
}

#[test]
fn step_3_a_dry_run_runs_everything_but_the_provider() {
    let r = rig("dry_run");
    let (id, _, (st, v)) = r.card_and_send(draft());
    assert_eq!((st, v["state"].as_str()), (200, Some("sending")), "{v}");
    r.wait_window_and_tick();
    let v = r
        .call("GET", &format!("/v1/mail/outbox/cards/{id}"), &json!({}))
        .1;
    assert_eq!(
        (v["state"].as_str(), v["result"].as_str()),
        (Some("sent"), Some("dry_run"))
    );
    assert!(
        r.received().is_empty(),
        "no connection reached the provider"
    );
}

#[test]
fn steps_4_and_5_live_sends_once_with_our_message_id_and_the_reply_headers() {
    let r = rig("live");
    let mut d = draft();
    d["in_reply_to"] = json!("<orig.1@example.test>");
    d["references"] = json!("<orig.0@example.test> <orig.1@example.test>");
    let (id, ..) = r.card_and_send(d);
    r.wait_window_and_tick();
    assert_eq!(r.state(&id), "sent");
    let got = r.received();
    assert_eq!(got.len(), 1, "exactly one message");
    let (envelope_from, raw) = &got[0];
    assert_eq!(envelope_from, "ada@example.test");
    assert!(
        is_eri_message_id(header(raw, "Message-ID").unwrap()),
        "{:?}",
        header(raw, "Message-ID")
    );
    assert_eq!(header(raw, "In-Reply-To"), Some("<orig.1@example.test>"));
    assert!(
        header(raw, "References")
            .unwrap()
            .ends_with("<orig.1@example.test>")
    );
    assert_eq!(header(raw, "From"), Some("ada@example.test"));
    // a second pass sends nothing more
    r.rt.block_on(r.engine.tick()).unwrap();
    assert_eq!(r.received().len(), 1);
}

#[test]
fn step_6_undo_inside_the_window_sends_nothing_and_after_it_is_refused() {
    let r = rig("live");
    let (id, nonce, _) = r.card_and_send(draft());
    let (st, v) = r.call(
        "POST",
        &format!("/v1/mail/outbox/cards/{id}/undo"),
        &json!({"nonce": nonce}),
    );
    assert_eq!((st, v["state"].as_str()), (200, Some("undone")), "{v}");
    r.wait_window_and_tick();
    assert!(r.received().is_empty());
    // send again, let the window pass, then undo: refused, and the message was sent
    let (st, _) = r.call(
        "POST",
        &format!("/v1/mail/outbox/cards/{id}/send"),
        &json!({"nonce": nonce}),
    );
    assert_eq!(st, 200);
    r.wait_window_and_tick();
    let (st, v) = r.call(
        "POST",
        &format!("/v1/mail/outbox/cards/{id}/undo"),
        &json!({"nonce": nonce}),
    );
    assert_eq!(
        (st, v["undo_refused"].as_str(), v["state"].as_str()),
        (200, Some("mail.too_late"), Some("sent")),
        "{v}"
    );
    assert_eq!(r.received().len(), 1);
}

#[test]
fn step_7_a_send_as_address_is_the_from_and_a_strangers_is_refused() {
    let r = rig("live");
    let mut d = draft();
    d["from"] = json!("ada.work@example.test");
    let (id, ..) = r.card_and_send(d);
    r.wait_window_and_tick();
    assert_eq!(r.state(&id), "sent");
    assert_eq!(
        header(&r.received()[0].1, "From"),
        Some("ada.work@example.test")
    );
    let mut bad = draft();
    bad["from"] = json!("mallory@example.test");
    let (st, v) = r.call("POST", "/v1/mail/outbox/mailboxes/box1/cards", &bad);
    assert_eq!(
        (st, v["error"]["code"].as_str()),
        (422, Some("mail.from_alias")),
        "{v}"
    );
    assert_eq!(r.received().len(), 1);
}

#[test]
fn step_10_the_kill_switch_holds_a_waiting_card_and_lets_it_go_when_lifted() {
    let r = rig("live");
    let (id, ..) = r.card_and_send(draft());
    r.engine.set_mode(Mode::Off);
    r.wait_window_and_tick();
    assert_eq!((r.state(&id).as_str(), r.received().len()), ("sending", 0));
    r.engine.set_mode(Mode::Live);
    r.rt.block_on(r.engine.tick()).unwrap();
    assert_eq!((r.state(&id).as_str(), r.received().len()), ("sent", 1));
}

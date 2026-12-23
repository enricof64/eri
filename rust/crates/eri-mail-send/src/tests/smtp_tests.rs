// SPDX-License-Identifier: MPL-2.0
//! The SMTP sender against a scripted server on loopback.
use crate::error::Outcome;
use crate::sender::{Authority, Prepared, Sender};
use crate::smtp::{Auth, SmtpConfig, SmtpSender, TcpConnector, Tls, TokenSource};
use crate::tls::RustlsConnector;
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
use tokio::net::TcpListener;

#[derive(Clone, Default)]
pub struct Behavior {
    pub greet: Option<&'static str>,
    pub caps: Vec<&'static str>,
    pub auth_reply: Option<&'static str>,
    pub mail_reply: Option<&'static str>,
    pub rcpt_reply: Option<&'static str>,
    pub data_reply: Option<&'static str>,
    /// `None` = accept (250); `Some("")` = drop the connection without answering; else the literal reply line.
    pub final_reply: Option<&'static str>,
}

#[derive(Default)]
pub struct Seen {
    pub connections: usize,
    pub auth: Vec<String>,
    pub mail_from: Vec<String>,
    pub rcpt: Vec<String>,
    pub data: Vec<String>,
}

async fn put(r: &mut BufReader<Box<dyn crate::smtp::Stream>>, b: impl AsRef<[u8]>) {
    let _ = r.get_mut().write_all(b.as_ref()).await;
    let _ = r.get_mut().flush().await; // a TLS stream sends nothing until it is flushed
}

pub async fn server(script: Vec<Behavior>) -> (u16, Arc<Mutex<Seen>>) {
    server_tls(script, None, false).await
}

/// `tls`: the server certificate; `implicit`: TLS from the first byte (else offered through STARTTLS).
pub async fn server_tls(
    script: Vec<Behavior>,
    tls: Option<Arc<rustls::ServerConfig>>,
    implicit: bool,
) -> (u16, Arc<Mutex<Seen>>) {
    let l = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let port = l.local_addr().unwrap().port();
    let seen = Arc::new(Mutex::new(Seen::default()));
    let s2 = seen.clone();
    let script = Arc::new(Mutex::new(std::collections::VecDeque::from(script)));
    tokio::spawn(async move {
        loop {
            let Ok((sock, _)) = l.accept().await else {
                return;
            };
            let b = script.lock().unwrap().pop_front().unwrap_or_default();
            s2.lock().unwrap().connections += 1;
            let seen = s2.clone();
            let acceptor = tls.clone().map(tokio_rustls::TlsAcceptor::from);
            tokio::spawn(async move {
                let mut stream: Box<dyn crate::smtp::Stream> = Box::new(sock);
                if implicit {
                    match acceptor.as_ref().unwrap().accept(stream).await {
                        Ok(t) => stream = Box::new(t),
                        Err(_) => return,
                    }
                }
                let mut r = BufReader::new(stream);
                put(
                    &mut r,
                    format!("{}\r\n", b.greet.unwrap_or("220 test ESMTP")).as_bytes(),
                )
                .await;
                let mut line = String::new();
                loop {
                    line.clear();
                    if r.read_line(&mut line).await.unwrap_or(0) == 0 {
                        return;
                    }
                    let l = line.trim_end().to_string();
                    let up = l.to_ascii_uppercase();
                    let reply = if up.starts_with("EHLO") {
                        let mut s = String::from("250-test\r\n");
                        for c in &b.caps {
                            s += &format!("250-{c}\r\n");
                        }
                        s + "250 8BITMIME"
                    } else if up == "STARTTLS" {
                        put(&mut r, b"220 ready\r\n").await;
                        let Some(acc) = acceptor.as_ref() else {
                            continue;
                        };
                        match acc.accept(r.into_inner()).await {
                            Ok(t) => r = BufReader::new(Box::new(t)),
                            Err(_) => return,
                        }
                        continue;
                    } else if up.starts_with("AUTH") {
                        seen.lock().unwrap().auth.push(l.clone());
                        b.auth_reply.unwrap_or("235 ok").to_string()
                    } else if up.starts_with("MAIL FROM") {
                        seen.lock().unwrap().mail_from.push(l.clone());
                        b.mail_reply.unwrap_or("250 ok").to_string()
                    } else if up.starts_with("RCPT TO") {
                        seen.lock().unwrap().rcpt.push(l.clone());
                        b.rcpt_reply.unwrap_or("250 ok").to_string()
                    } else if up == "DATA" {
                        let rep = b.data_reply.unwrap_or("354 go");
                        put(&mut r, format!("{rep}\r\n").as_bytes()).await;
                        if !rep.starts_with("354") {
                            continue;
                        }
                        let mut data = String::new();
                        loop {
                            line.clear();
                            if r.read_line(&mut line).await.unwrap_or(0) == 0 {
                                return;
                            }
                            if line == ".\r\n" {
                                break;
                            }
                            data += &line;
                        }
                        seen.lock().unwrap().data.push(data);
                        match b.final_reply {
                            Some("") => return, // the answer is lost
                            Some(x) => x.to_string(),
                            None => "250 queued".to_string(),
                        }
                    } else if up == "QUIT" {
                        put(&mut r, b"221 bye\r\n").await;
                        return;
                    } else {
                        "250 ok".to_string()
                    };
                    put(&mut r, format!("{reply}\r\n").as_bytes()).await;
                }
            });
        }
    });
    (port, seen)
}

fn cfg(port: u16, auth: Auth) -> SmtpConfig {
    SmtpConfig {
        host: "127.0.0.1".into(),
        port,
        tls: Tls::Plain,
        auth,
        helo: "client.test".into(),
        timeout: Duration::from_secs(3),
        insecure_plain: true,
    }
}

fn msg() -> Prepared {
    Prepared {
        mailbox: "box1".into(),
        mail_from: "alice@example.com".into(),
        rcpt: vec!["bob@example.com".into(), "carol@example.com".into()],
        message_id: "<m@example.com>".into(),
        thread_id: String::new(),
        rfc822: b"Subject: x\r\n\r\n.leading dot\r\nbody\r\n".to_vec(),
    }
}

fn auth() -> Authority {
    Authority::person_click("alice", "box1")
}

async fn go(
    b: Behavior,
    a: Auth,
) -> (
    Result<crate::sender::SendResult, crate::error::SendError>,
    Arc<Mutex<Seen>>,
) {
    let (port, seen) = server(vec![b]).await;
    let s = SmtpSender::new(cfg(port, a), Arc::new(TcpConnector));
    (s.send(&msg(), &auth()).await, seen)
}

#[tokio::test]
async fn happy_path_dot_stuffs_and_sends_the_envelope() {
    let (r, seen) = go(Behavior::default(), Auth::None).await;
    assert!(r.is_ok());
    let s = seen.lock().unwrap();
    assert_eq!(s.rcpt.len(), 2);
    assert!(s.mail_from[0].contains("<alice@example.com>"));
    assert!(
        s.data[0].contains("\r\n..leading dot\r\n"),
        "{:?}",
        s.data[0]
    );
}

#[tokio::test]
async fn password_auth_is_plain_base64_and_failure_is_final() {
    let (r, seen) = go(
        Behavior {
            caps: vec!["AUTH PLAIN LOGIN"],
            ..Default::default()
        },
        Auth::Password {
            user: "alice".into(),
            pass: "pw-invented".into(),
        },
    )
    .await;
    assert!(r.is_ok());
    assert!(seen.lock().unwrap().auth[0].starts_with("AUTH PLAIN "));
    let (r, _) = go(
        Behavior {
            caps: vec!["AUTH PLAIN"],
            auth_reply: Some("535 bad"),
            ..Default::default()
        },
        Auth::Password {
            user: "a".into(),
            pass: "b".into(),
        },
    )
    .await;
    let e = r.unwrap_err();
    assert_eq!(
        (e.code, e.outcome, e.retryable),
        ("mail.auth_failed", Outcome::NotSent, false)
    );
}

struct Tok;
impl TokenSource for Tok {
    fn token<'a>(&'a self) -> crate::sender::BoxFut<'a, Result<String, crate::error::SendError>> {
        Box::pin(async { Ok("tok-invented".to_string()) })
    }
}

#[tokio::test]
async fn xoauth2_uses_the_callers_token() {
    let (r, seen) = go(
        Behavior {
            caps: vec!["AUTH XOAUTH2"],
            ..Default::default()
        },
        Auth::XOAuth2 {
            user: "alice@example.com".into(),
            tokens: Arc::new(Tok),
        },
    )
    .await;
    assert!(r.is_ok());
    assert!(seen.lock().unwrap().auth[0].starts_with("AUTH XOAUTH2 "));
}

#[tokio::test]
async fn refusals_before_data_are_not_sent_and_say_whether_to_retry() {
    let (r, _) = go(
        Behavior {
            greet: Some("421 busy"),
            ..Default::default()
        },
        Auth::None,
    )
    .await;
    let e = r.unwrap_err();
    assert_eq!((e.outcome, e.retryable), (Outcome::NotSent, true));
    let (r, _) = go(
        Behavior {
            rcpt_reply: Some("450 try later"),
            ..Default::default()
        },
        Auth::None,
    )
    .await;
    assert!(r.unwrap_err().retryable);
    let (r, seen) = go(
        Behavior {
            rcpt_reply: Some("550 no such user"),
            ..Default::default()
        },
        Auth::None,
    )
    .await;
    let e = r.unwrap_err();
    assert_eq!((e.code, e.retryable), ("mail.rcpt_rejected", false));
    assert!(seen.lock().unwrap().data.is_empty());
}

#[tokio::test]
async fn after_the_end_of_data_only_a_5xx_is_not_sent() {
    let (r, _) = go(
        Behavior {
            final_reply: Some("554 refused"),
            ..Default::default()
        },
        Auth::None,
    )
    .await;
    let e = r.unwrap_err();
    assert_eq!((e.code, e.outcome), ("mail.rejected", Outcome::NotSent));
    let (r, _) = go(
        Behavior {
            final_reply: Some("451 try later"),
            ..Default::default()
        },
        Auth::None,
    )
    .await;
    assert_eq!(r.unwrap_err().outcome, Outcome::Unknown);
    let (r, seen) = go(
        Behavior {
            final_reply: Some(""),
            ..Default::default()
        },
        Auth::None,
    )
    .await;
    assert_eq!(r.unwrap_err().outcome, Outcome::Unknown);
    assert_eq!(seen.lock().unwrap().data.len(), 1); // the server HAD the message: that is why it is unknown
}

#[tokio::test]
async fn plain_text_needs_an_explicit_flag_and_tls_needs_a_connector() {
    let (port, _) = server(vec![Behavior::default()]).await;
    let mut c = cfg(port, Auth::None);
    c.insecure_plain = false;
    let e = SmtpSender::new(c, Arc::new(TcpConnector))
        .send(&msg(), &auth())
        .await
        .unwrap_err();
    assert_eq!(e.code, "mail.tls_required");
    let mut c = cfg(port, Auth::None);
    c.tls = Tls::Implicit;
    let e = SmtpSender::new(c, Arc::new(TcpConnector))
        .send(&msg(), &auth())
        .await
        .unwrap_err();
    assert_eq!(
        (e.code, e.outcome),
        ("mail.tls_unavailable", Outcome::NotSent)
    );
    let (port, _) = server(vec![Behavior {
        caps: vec!["STARTTLS"],
        ..Default::default()
    }])
    .await;
    let mut c = cfg(port, Auth::None);
    c.tls = Tls::StartTls;
    let e = SmtpSender::new(c, Arc::new(TcpConnector))
        .send(&msg(), &auth())
        .await
        .unwrap_err();
    assert_eq!(e.code, "mail.tls_unavailable");
}

#[tokio::test]
async fn a_wrong_mailbox_proof_moves_no_byte() {
    let (port, seen) = server(vec![Behavior::default()]).await;
    let s = SmtpSender::new(cfg(port, Auth::None), Arc::new(TcpConnector));
    let e = s
        .send(&msg(), &Authority::person_click("alice", "other-box"))
        .await
        .unwrap_err();
    assert_eq!(e.code, "mail.person_only");
    assert_eq!(seen.lock().unwrap().connections, 0);
}

#[tokio::test]
async fn nothing_listening_is_a_retryable_not_sent() {
    let l = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let port = l.local_addr().unwrap().port();
    drop(l);
    let e = SmtpSender::new(cfg(port, Auth::None), Arc::new(TcpConnector))
        .send(&msg(), &auth())
        .await
        .unwrap_err();
    assert_eq!((e.outcome, e.retryable), (Outcome::NotSent, true));
}

/// A private CA and a server certificate for `localhost`, plus the client roots that trust the CA.
fn pki() -> (Arc<rustls::ServerConfig>, rustls::RootCertStore) {
    use rcgen::{BasicConstraints, CertificateParams, IsCa, KeyPair};
    use rustls::pki_types::{PrivateKeyDer, PrivatePkcs8KeyDer};
    let ca_key = KeyPair::generate().unwrap();
    let mut ca_params = CertificateParams::new(Vec::<String>::new()).unwrap();
    ca_params.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
    let ca = ca_params.self_signed(&ca_key).unwrap();
    let key = KeyPair::generate().unwrap();
    let issuer = rcgen::Issuer::new(ca_params, ca_key);
    let leaf = CertificateParams::new(vec!["localhost".to_string()])
        .unwrap()
        .signed_by(&key, &issuer)
        .unwrap();
    #[allow(deprecated)]
    let provider = Arc::new(rustls::crypto::ring::default_provider());
    let server = rustls::ServerConfig::builder_with_provider(provider)
        .with_safe_default_protocol_versions()
        .unwrap()
        .with_no_client_auth()
        .with_single_cert(
            vec![leaf.der().clone()],
            PrivateKeyDer::Pkcs8(PrivatePkcs8KeyDer::from(key.serialize_der())),
        )
        .unwrap();
    let mut roots = rustls::RootCertStore::empty();
    roots.add(ca.der().clone()).unwrap();
    (Arc::new(server), roots)
}

fn tls_cfg(port: u16, tls: Tls, a: Auth) -> SmtpConfig {
    SmtpConfig {
        host: "localhost".into(),
        port,
        tls,
        auth: a,
        helo: "client.test".into(),
        timeout: Duration::from_secs(5),
        insecure_plain: false,
    }
}

#[tokio::test]
async fn implicit_tls_and_starttls_deliver_and_credentials_only_travel_encrypted() {
    let (srv, roots) = pki();
    // implicit TLS
    let (port, seen) = server_tls(
        vec![Behavior {
            caps: vec!["AUTH PLAIN"],
            ..Default::default()
        }],
        Some(srv.clone()),
        true,
    )
    .await;
    let c = Arc::new(RustlsConnector::with_roots(roots.clone()));
    let s = SmtpSender::new(
        tls_cfg(
            port,
            Tls::Implicit,
            Auth::Password {
                user: "alice".into(),
                pass: "pw-invented".into(),
            },
        ),
        c,
    );
    assert!(s.send(&msg(), &auth()).await.is_ok());
    assert_eq!(seen.lock().unwrap().data.len(), 1);
    assert!(seen.lock().unwrap().auth[0].starts_with("AUTH PLAIN "));
    // STARTTLS: the server offers it, the client upgrades, EHLO again, then AUTH
    let (port, seen) = server_tls(
        vec![Behavior {
            caps: vec!["STARTTLS", "AUTH PLAIN"],
            ..Default::default()
        }],
        Some(srv),
        false,
    )
    .await;
    let c = Arc::new(RustlsConnector::with_roots(roots));
    let s = SmtpSender::new(
        tls_cfg(
            port,
            Tls::StartTls,
            Auth::Password {
                user: "alice".into(),
                pass: "pw-invented".into(),
            },
        ),
        c,
    );
    assert!(s.send(&msg(), &auth()).await.is_ok());
    {
        let g = seen.lock().unwrap();
        assert_eq!((g.auth.len(), g.data.len()), (1, 1));
    }
}

#[tokio::test]
async fn an_untrusted_certificate_is_a_final_tls_failure_and_nothing_is_sent() {
    let (srv, _roots) = pki();
    let (port, seen) = server_tls(
        vec![Behavior {
            caps: vec!["AUTH PLAIN"],
            ..Default::default()
        }],
        Some(srv),
        true,
    )
    .await;
    // the client trusts only the public web PKI: the private CA is not in it
    let s = SmtpSender::new(
        tls_cfg(
            port,
            Tls::Implicit,
            Auth::Password {
                user: "alice".into(),
                pass: "pw-invented".into(),
            },
        ),
        Arc::new(RustlsConnector::webpki()),
    );
    let e = s.send(&msg(), &auth()).await.unwrap_err();
    assert_eq!(
        (e.code, e.outcome, e.retryable),
        ("mail.tls_failed", Outcome::NotSent, false)
    );
    let seen = seen.lock().unwrap();
    assert!(seen.auth.is_empty() && seen.data.is_empty());
}

#[tokio::test]
async fn a_certificate_for_another_name_is_refused() {
    let (srv, roots) = pki();
    let (port, seen) = server_tls(vec![Behavior::default()], Some(srv), true).await;
    let mut c = tls_cfg(port, Tls::Implicit, Auth::None);
    c.host = "127.0.0.1".into(); // the certificate is for `localhost`
    let e = SmtpSender::new(c, Arc::new(RustlsConnector::with_roots(roots)))
        .send(&msg(), &auth())
        .await
        .unwrap_err();
    assert_eq!(e.code, "mail.tls_failed");
    assert!(seen.lock().unwrap().data.is_empty());
}

// SPDX-License-Identifier: MPL-2.0
//! The SMTP sender against a scripted server on loopback.
use crate::error::Outcome;
use crate::sender::{Authority, Prepared, Sender};
use crate::smtp::{Auth, SmtpConfig, SmtpSender, TcpConnector, Tls, TokenSource};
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

pub async fn server(script: Vec<Behavior>) -> (u16, Arc<Mutex<Seen>>) {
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
            tokio::spawn(async move {
                let (r, mut w) = sock.into_split();
                let mut r = BufReader::new(r);
                let _ = w
                    .write_all(format!("{}\r\n", b.greet.unwrap_or("220 test ESMTP")).as_bytes())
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
                        "220 ready".to_string()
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
                        let _ = w.write_all(format!("{rep}\r\n").as_bytes()).await;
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
                        let _ = w.write_all(b"221 bye\r\n").await;
                        return;
                    } else {
                        "250 ok".to_string()
                    };
                    let _ = w.write_all(format!("{reply}\r\n").as_bytes()).await;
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

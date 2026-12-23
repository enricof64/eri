// SPDX-License-Identifier: MPL-2.0
//! The adapter against the REAL outbox engine with a scripted provider. Invented data only (`example.test`).

use eri_imip_bridge::EngineOutbound;
use eri_mail_send::clock::FakeClock;
use eri_mail_send::engine::{Config, Directory, Engine, MailboxInfo, Mode};
use eri_mail_send::error::SendError as MailError;
use eri_mail_send::outbox::Outbox;
use eri_mail_send::sender::{Authority, BoxFut, Prepared, SendResult, Sender};
use eri_pim_core::ical;
use eri_pim_sched::imip;
use eri_pim_sched::intent::{Intent, Method};
use eri_pim_sched::itip;
use eri_pim_sched::outbound::{OutMessage, Outbound, SendError};
use std::collections::VecDeque;
use std::sync::{Arc, Mutex};

#[derive(Default)]
struct Provider {
    script: Mutex<VecDeque<Result<SendResult, MailError>>>,
    calls: Mutex<Vec<Prepared>>,
}

impl Sender for Provider {
    fn kind(&self) -> &'static str {
        "fake"
    }
    fn send<'a>(
        &'a self,
        msg: &'a Prepared,
        _auth: &'a Authority,
    ) -> BoxFut<'a, Result<SendResult, MailError>> {
        Box::pin(async move {
            self.calls.lock().unwrap().push(msg.clone());
            self.script
                .lock()
                .unwrap()
                .pop_front()
                .unwrap_or(Ok(SendResult::default()))
        })
    }
    fn find_sent<'a>(&'a self, _m: &'a str, _id: &'a str) -> BoxFut<'a, Option<bool>> {
        Box::pin(async { None })
    }
}

struct Dir {
    sender: Arc<Provider>,
    send_enabled: bool,
}

impl Directory for Dir {
    fn mailbox(&self, person: &str, mailbox: &str) -> Option<MailboxInfo> {
        (person == "alice" && mailbox == "alice@home.example.test").then(|| MailboxInfo {
            address: "alice@home.example.test".into(),
            aliases: vec![],
            send_enabled: self.send_enabled,
            undo_s: 10,
            provider: "fake".into(),
            sender: self.sender.clone(),
        })
    }
}

struct Rig {
    out: EngineOutbound,
    engine: Arc<Engine>,
    provider: Arc<Provider>,
    _dir: std::path::PathBuf,
}

fn rig(mode: Mode, send_enabled: bool) -> Rig {
    let dir = std::env::temp_dir().join(format!(
        "eri-imip-bridge-{}-{:?}",
        std::process::id(),
        std::time::SystemTime::now()
    ));
    std::fs::create_dir_all(&dir).unwrap();
    let provider = Arc::new(Provider::default());
    let engine = Arc::new(Engine::new(
        Outbox::open(&dir.join("outbox.db"), &[7u8; 32]).unwrap(),
        Arc::new(Dir {
            sender: provider.clone(),
            send_enabled,
        }),
        Arc::new(FakeClock::new(1_800_000_000)),
        Config::new(b"msgid-key"),
        mode,
    ));
    Rig {
        out: EngineOutbound::new(engine.clone()),
        engine,
        provider,
        _dir: dir,
    }
}

const EVENT: &str = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Fixture//EN\r\nBEGIN:VEVENT\r\nUID:ev-1@home.example.test\r\nDTSTAMP:20270115T080000Z\r\nDTSTART:20270301T100000Z\r\nDTEND:20270301T110000Z\r\nSUMMARY:Planning\r\nSEQUENCE:1\r\nORGANIZER:mailto:alice@home.example.test\r\nATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:bob@example.test\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n";

fn msg(method: Method, to: &str, key: &str) -> OutMessage {
    let cal = ical::parse(EVENT.as_bytes()).unwrap();
    let i = Intent {
        method,
        uid: "ev-1@home.example.test".into(),
        recurrence_id: String::new(),
        attendee: to.into(),
        sequence: 1,
        state_hash: "h".into(),
    };
    let body = itip::build(&cal, &i, "20270115T090000Z");
    let mime = imip::render(
        &imip::Mail {
            from: "alice@home.example.test",
            to,
            subject: "Invitation: Planning",
            text: "You are invited.",
            method: method.as_str(),
            message_id: "abc123@eri-pim",
            date: "Fri, 15 Jan 2027 09:00:00 +0000",
        },
        &body,
    );
    OutMessage {
        person: "alice".into(),
        mailbox: "alice@home.example.test".into(),
        idempotency_key: key.into(),
        envelope_from: "alice@home.example.test".into(),
        envelope_to: vec![to.into()],
        mime,
    }
}

#[tokio::test]
async fn an_invitation_goes_through_the_real_engine_once() {
    let r = rig(Mode::Live, true);
    let m = msg(Method::Request, "bob@example.test", "k1");
    r.out.send(&m).await.unwrap();
    r.out.send(&m).await.unwrap(); // same key: the engine's claim makes it a replay
    let calls = r.provider.calls.lock().unwrap().clone();
    assert_eq!(calls.len(), 1);
    assert_eq!(calls[0].rcpt, vec!["bob@example.test".to_string()]);
    assert_eq!(calls[0].message_id, "<abc123@eri-pim>");
    let raw = String::from_utf8_lossy(&calls[0].rfc822).to_string();
    assert!(raw.contains("Content-Type: text/calendar; charset=UTF-8; method=REQUEST"));
    drop(r.engine);
}

#[tokio::test]
async fn cancel_goes_the_same_way() {
    let r = rig(Mode::Live, true);
    r.out
        .send(&msg(Method::Cancel, "bob@example.test", "k2"))
        .await
        .unwrap();
    assert_eq!(r.provider.calls.lock().unwrap().len(), 1);
}

#[tokio::test]
async fn only_an_imip_message_leaves() {
    let r = rig(Mode::Live, true);
    let mut m = msg(Method::Request, "bob@example.test", "k3");
    m.mime = b"From: alice@home.example.test\r\nTo: bob@example.test\r\nMessage-ID: <x@y>\r\nSubject: hi\r\n\r\nplain mail\r\n".to_vec();
    assert!(matches!(r.out.send(&m).await, Err(SendError::Refused(_))));
    assert!(r.provider.calls.lock().unwrap().is_empty());
}

#[tokio::test]
async fn a_hidden_recipient_is_refused_by_the_mail_layer() {
    let r = rig(Mode::Live, true);
    let mut m = msg(Method::Request, "bob@example.test", "k4");
    let s = String::from_utf8(m.mime).unwrap();
    m.mime = s
        .replacen("\r\nSubject:", "\r\nBcc: eve@example.test\r\nSubject:", 1)
        .into_bytes();
    assert!(matches!(r.out.send(&m).await, Err(SendError::Refused(_))));
    assert!(r.provider.calls.lock().unwrap().is_empty());
}

#[tokio::test]
async fn the_mail_layers_switches_hold() {
    // its kill switch
    let r = rig(Mode::Off, true);
    assert!(matches!(
        r.out
            .send(&msg(Method::Request, "bob@example.test", "k5"))
            .await,
        Err(SendError::Held(_))
    ));
    // the person's own send switch
    let r2 = rig(Mode::Live, false);
    assert!(matches!(
        r2.out
            .send(&msg(Method::Request, "bob@example.test", "k6"))
            .await,
        Err(SendError::Held(_))
    ));
    // its dry run is not a delivery
    let r3 = rig(Mode::DryRun, true);
    assert!(matches!(
        r3.out
            .send(&msg(Method::Request, "bob@example.test", "k7"))
            .await,
        Err(SendError::Held(_))
    ));
    for x in [&r, &r2, &r3] {
        assert!(x.provider.calls.lock().unwrap().is_empty());
    }
}

#[tokio::test]
async fn provider_outcomes_map_to_what_the_ledger_needs() {
    let r = rig(Mode::Live, true);
    {
        let mut s = r.provider.script.lock().unwrap();
        s.push_back(Err(MailError::retry("mail.rate_limited", 60)));
        s.push_back(Err(MailError::unknown("mail.unknown")));
        s.push_back(Err(MailError::not_sent("mail.rejected")));
    }
    assert!(matches!(
        r.out
            .send(&msg(Method::Request, "bob@example.test", "a"))
            .await,
        Err(SendError::Transient(_))
    ));
    assert!(matches!(
        r.out
            .send(&msg(Method::Request, "bob@example.test", "b"))
            .await,
        Err(SendError::Unknown(_))
    ));
    assert!(matches!(
        r.out
            .send(&msg(Method::Request, "bob@example.test", "c"))
            .await,
        Err(SendError::Refused(_))
    ));
    // a mailbox the mail layer does not know
    let mut m = msg(Method::Request, "bob@example.test", "d");
    m.mailbox = "nobody@home.example.test".into();
    assert!(matches!(r.out.send(&m).await, Err(SendError::Refused(_))));
}

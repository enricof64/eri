// SPDX-License-Identifier: MPL-2.0
//! Tests: fakes only (a scripted SMTP server on loopback, a fake Gmail HTTP, a scripted sender). Invented data.
mod engine_golden;
mod gmail_tests;
mod http_tests;
mod httpc_tests;
mod jmap_tests;
mod smtp_tests;

use crate::clock::FakeClock;
use crate::engine::{Config, Directory, Engine, MailboxInfo, Mode};
use crate::error::SendError;
use crate::message::Draft;
use crate::outbox::Outbox;
use crate::sender::{Authority, BoxFut, Prepared, SendResult, Sender};
use std::collections::{HashMap, VecDeque};
use std::sync::{Arc, Mutex};

pub const KEY: [u8; 32] = [7u8; 32];
pub const T0: i64 = 1_800_000_000; // 2027-01-15 (a Friday), UTC

/// A sender that answers from a script and records what it was given.
#[derive(Default)]
pub struct FakeSender {
    pub script: Mutex<VecDeque<Result<SendResult, SendError>>>,
    pub found: Mutex<VecDeque<Option<bool>>>,
    pub calls: Mutex<Vec<Prepared>>,
}

impl FakeSender {
    pub fn push(&self, r: Result<SendResult, SendError>) {
        self.script.lock().unwrap().push_back(r);
    }
    pub fn push_found(&self, f: Option<bool>) {
        self.found.lock().unwrap().push_back(f);
    }
    pub fn count(&self) -> usize {
        self.calls.lock().unwrap().len()
    }
}

impl Sender for FakeSender {
    fn kind(&self) -> &'static str {
        "fake"
    }
    fn send<'a>(
        &'a self,
        msg: &'a Prepared,
        auth: &'a Authority,
    ) -> BoxFut<'a, Result<SendResult, SendError>> {
        Box::pin(async move {
            assert!(auth.valid_for(&msg.mailbox));
            self.calls.lock().unwrap().push(msg.clone());
            self.script
                .lock()
                .unwrap()
                .pop_front()
                .unwrap_or(Ok(SendResult::default()))
        })
    }
    fn find_sent<'a>(&'a self, _m: &'a str, _id: &'a str) -> BoxFut<'a, Option<bool>> {
        Box::pin(async move { self.found.lock().unwrap().pop_front().unwrap_or(None) })
    }
}

pub struct TestDir {
    pub boxes: Mutex<HashMap<(String, String), MailboxInfo>>,
}

impl TestDir {
    pub fn with(sender: Arc<dyn Sender>) -> Arc<TestDir> {
        let mut m = HashMap::new();
        m.insert(
            ("alice".to_string(), "box1".to_string()),
            MailboxInfo {
                address: "alice@example.com".into(),
                aliases: vec!["alice.work@example.com".into()],
                send_enabled: true,
                undo_s: 10,
                provider: "fake".into(),
                sender,
            },
        );
        Arc::new(TestDir {
            boxes: Mutex::new(m),
        })
    }
    pub fn set_send(&self, on: bool) {
        for v in self.boxes.lock().unwrap().values_mut() {
            v.send_enabled = on;
        }
    }
}

impl Directory for TestDir {
    fn mailbox(&self, p: &str, m: &str) -> Option<MailboxInfo> {
        self.boxes
            .lock()
            .unwrap()
            .get(&(p.to_string(), m.to_string()))
            .cloned()
    }
    fn knows(&self, _p: &str, a: &str) -> bool {
        a != "stranger@example.net"
    }
}

pub fn tmp(name: &str) -> std::path::PathBuf {
    let p = std::env::temp_dir().join(format!(
        "eri-mail-send-{name}-{}-{:?}",
        std::process::id(),
        std::time::SystemTime::now()
    ));
    std::fs::create_dir_all(&p).unwrap();
    p
}

pub fn engine_on(dir: &std::path::Path, d: Arc<TestDir>, clock: &FakeClock, mode: Mode) -> Engine {
    let out = Outbox::open(&dir.join("outbox.db"), &KEY).unwrap();
    Engine::new(
        out,
        d,
        Arc::new(clock.clone()),
        Config::new(b"msgid-key"),
        mode,
    )
}

pub fn draft() -> Draft {
    Draft {
        from: String::new(),
        to: vec!["bob@example.com".into()],
        subject: "Lunch".into(),
        body: "See you at noon.".into(),
        ..Default::default()
    }
}

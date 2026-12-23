// SPDX-License-Identifier: MPL-2.0
//! Shared by the integration tests: a fresh invented store, and the `_mailworld.env_` defaults.
#![allow(dead_code)]

use eri_mail_core::crypto::MasterKey;
use eri_mail_core::writer::{Envelope, Writer};
use std::collections::BTreeSet;
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};

static N: AtomicUsize = AtomicUsize::new(0);
pub const T0: i64 = 1_796_112_000 + 8 * 3600; // 2026-12-01T08:00:00Z

pub fn tmp() -> PathBuf {
    let p = std::env::temp_dir().join(format!(
        "eri-mail-t-{}-{}",
        std::process::id(),
        N.fetch_add(1, Ordering::Relaxed)
    ));
    let _ = std::fs::remove_dir_all(&p);
    std::fs::create_dir_all(&p).unwrap();
    p
}

pub fn master() -> MasterKey {
    MasterKey::from_key_text("ZXJpLW1haWwtdGVzdC1rZXktaW52ZW50ZWQtMzItYnl0ZXMhISE\n").unwrap()
}

pub fn store(name: &str) -> Writer {
    Writer::create(
        &tmp(),
        &master(),
        "erin",
        name,
        &["owner@example.test".to_string()],
    )
    .unwrap()
}

/// `env_` of the oracle's test world.
pub struct E(pub Envelope);

pub fn env(id: &str, minutes: i64) -> E {
    E(Envelope {
        id: id.into(),
        from_name: "Ann".into(),
        from_addr: "ann@example.test".into(),
        to: vec!["owner@example.test".into()],
        subject: "Hello".into(),
        date: T0 + minutes * 60,
        seen: true,
        containers: vec!["INBOX".into()],
        size: 1000,
        message_id: format!("<{}@example.test>", id.replace(':', "-")),
        ..Default::default()
    })
}

impl E {
    pub fn subject(mut self, s: &str) -> E {
        self.0.subject = s.into();
        self
    }
    pub fn from(mut self, name: &str, addr: &str) -> E {
        self.0.from_name = name.into();
        self.0.from_addr = addr.into();
        self
    }
    pub fn to(mut self, to: &[&str]) -> E {
        self.0.to = to.iter().map(|s| s.to_string()).collect();
        self
    }
    pub fn irt(mut self, v: &str) -> E {
        self.0.in_reply_to = v.into();
        self
    }
    pub fn refs(mut self, v: &[String]) -> E {
        self.0.references = v.to_vec();
        self
    }
    pub fn thread(mut self, v: &str) -> E {
        self.0.thread_id = v.into();
        self
    }
    pub fn no_mid(mut self) -> E {
        self.0.message_id.clear();
        self
    }
    pub fn containers(mut self, c: &[&str]) -> E {
        self.0.containers = c.iter().map(|s| s.to_string()).collect();
        self
    }
}

/// The partition of the stored messages into conversations.
pub fn groups(w: &Writer) -> BTreeSet<BTreeSet<String>> {
    let mut by: std::collections::BTreeMap<String, BTreeSet<String>> = Default::default();
    for (mid, ck) in w.partition() {
        by.entry(ck).or_default().insert(mid);
    }
    by.into_values().collect()
}

pub fn set(ids: &[&str]) -> BTreeSet<String> {
    ids.iter().map(|s| s.to_string()).collect()
}

// SPDX-License-Identifier: MPL-2.0
//! The only way out. The service wires a real sender in; this crate and the data path never do.
//!
//! The trait is small on purpose: bytes, an envelope and the idempotency key. The mail layer (ERI Mail's sender) decides how it
//! reaches a mailbox; a sender must treat a repeated `idempotency_key` as the same message.

use std::future::Future;
use std::pin::Pin;
use std::sync::Mutex;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OutMessage {
    /// the person whose invitation this is (the mail layer decides with whose mailbox and limits it leaves)
    pub person: String,
    /// the mailbox it leaves from: the organizer's own address, which this installation hosts
    pub mailbox: String,
    pub idempotency_key: String,
    pub envelope_from: String,
    pub envelope_to: Vec<String>,
    /// the whole RFC 5322 message
    pub mime: Vec<u8>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SendError {
    /// the sender refused it: do not try again
    Refused(String),
    /// try again later (the ledger keeps the row; nothing retries by itself)
    Transient(String),
    /// the mail layer cannot say whether it left: the ledger keeps it as failed with that reason and nothing ever resends it
    Unknown(String),
    /// the mail layer took it but did not send it (its own dry run or kill switch): not a delivery, recorded as suppressed
    Held(String),
}

pub type SendFuture<'a> = Pin<Box<dyn Future<Output = Result<(), SendError>> + Send + 'a>>;

pub trait Outbound: Send + Sync {
    fn send<'a>(&'a self, m: &'a OutMessage) -> SendFuture<'a>;
}

/// A test double that keeps what it was asked to send.
#[derive(Default)]
pub struct Recorder {
    sent: Mutex<Vec<OutMessage>>,
}

impl Recorder {
    pub fn sent(&self) -> Vec<OutMessage> {
        self.sent.lock().map(|g| g.clone()).unwrap_or_default()
    }
}

impl Outbound for Recorder {
    fn send<'a>(&'a self, m: &'a OutMessage) -> SendFuture<'a> {
        Box::pin(async move {
            if let Ok(mut g) = self.sent.lock() {
                g.push(m.clone());
            }
            Ok(())
        })
    }
}

/// What the service has until a real sender exists: it refuses everything.
pub struct NoSender;

impl Outbound for NoSender {
    fn send<'a>(&'a self, _m: &'a OutMessage) -> SendFuture<'a> {
        Box::pin(async { Err(SendError::Refused("no sender is configured".into())) })
    }
}

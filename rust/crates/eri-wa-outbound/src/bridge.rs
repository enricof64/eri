// SPDX-License-Identifier: MPL-2.0
//! The only way out. The real implementation (a later PR) calls the wa-bridge `POST /send`; this crate never does.
//!
//! The trait is blocking on purpose (a service adapts it with `spawn_blocking`): it keeps the flow testable without a runtime.
//! A bridge must treat a repeated `idempotency_key` as the same message.

use std::sync::Mutex;

/// What goes to the bridge. `text` and `phone` are private: `Debug` shows neither.
#[derive(Clone, PartialEq, Eq)]
pub struct Outgoing {
    pub idempotency_key: String,
    /// E.164, always one person's number (there is no field for a group)
    pub phone: String,
    pub text: String,
}

impl std::fmt::Debug for Outgoing {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "Outgoing(key={})", self.idempotency_key)
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SentAck {
    /// the bridge's id of the message, what a delete-for-everyone needs
    pub message_id: String,
}

/// Errors carry no text on purpose: the bridge's own message could echo the number or the body.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BridgeError {
    /// the bridge is not paired or not connected: **definitely not sent**, the card stays pending
    NotConnected,
    /// a timeout or a broken answer: the message **may** have gone out. The card becomes `unknown` and is not approved again
    Transient,
    /// refused: do not try again
    Refused,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RevokeError {
    Unsupported,
    /// WhatsApp no longer lets the sender delete it for everyone
    TooLate,
    Failed,
}

pub trait WaBridge: Send + Sync {
    fn send(&self, m: &Outgoing) -> Result<SentAck, BridgeError>;
    /// Whether this bridge can delete a sent message for everyone. When it cannot, no undo window is offered and the card says so.
    fn can_revoke(&self) -> bool;
    fn revoke(&self, phone: &str, message_id: &str) -> Result<(), RevokeError>;
}

/// What the service has until a real bridge is wired: it refuses everything.
pub struct NoBridge;

impl WaBridge for NoBridge {
    fn send(&self, _m: &Outgoing) -> Result<SentAck, BridgeError> {
        Err(BridgeError::Refused)
    }
    fn can_revoke(&self) -> bool {
        false
    }
    fn revoke(&self, _phone: &str, _message_id: &str) -> Result<(), RevokeError> {
        Err(RevokeError::Unsupported)
    }
}

/// A test double. It records what it was asked and never touches a network.
pub struct FakeBridge {
    revocable: bool,
    next_error: Mutex<Option<BridgeError>>,
    sent: Mutex<Vec<Outgoing>>,
    revoked: Mutex<Vec<String>>,
}

impl FakeBridge {
    pub fn new(revocable: bool) -> Self {
        FakeBridge {
            revocable,
            next_error: Mutex::new(None),
            sent: Mutex::new(Vec::new()),
            revoked: Mutex::new(Vec::new()),
        }
    }
    /// The next `send` fails with this error, once.
    pub fn fail_next(&self, e: BridgeError) {
        if let Ok(mut g) = self.next_error.lock() {
            *g = Some(e);
        }
    }
    pub fn sent(&self) -> Vec<Outgoing> {
        self.sent.lock().map(|g| g.clone()).unwrap_or_default()
    }
    pub fn revoked(&self) -> Vec<String> {
        self.revoked.lock().map(|g| g.clone()).unwrap_or_default()
    }
}

impl WaBridge for FakeBridge {
    fn send(&self, m: &Outgoing) -> Result<SentAck, BridgeError> {
        if let Some(e) = self.next_error.lock().ok().and_then(|mut g| g.take()) {
            return Err(e);
        }
        let mut g = self.sent.lock().map_err(|_| BridgeError::Refused)?;
        g.push(m.clone());
        Ok(SentAck {
            message_id: format!("fake-msg-{}", g.len()),
        })
    }
    fn can_revoke(&self) -> bool {
        self.revocable
    }
    fn revoke(&self, _phone: &str, message_id: &str) -> Result<(), RevokeError> {
        if !self.revocable {
            return Err(RevokeError::Unsupported);
        }
        if let Ok(mut g) = self.revoked.lock() {
            g.push(message_id.to_string());
        }
        Ok(())
    }
}

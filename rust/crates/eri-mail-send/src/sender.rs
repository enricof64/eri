// SPDX-License-Identifier: MPL-2.0
//! The provider-agnostic sending contract. A `Sender` decides HOW a finished message leaves, never WHETHER: the card, its undo
//! window, the caps and the gate do that. Every sender verifies the person's proof before it moves a byte.
use crate::error::SendError;
use std::future::Future;
use std::pin::Pin;

pub type BoxFut<'a, T> = Pin<Box<dyn Future<Output = T> + Send + 'a>>;

/// What the provider handed back (all optional, none of it content).
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct SendResult {
    pub provider_id: String,
    pub thread_id: String,
    /// e.g. `sent_copy_not_saved` (delivered all the same).
    pub note: &'static str,
}

/// A finished message plus its envelope. The envelope recipients are explicit: a sender never parses headers to decide who gets it.
#[derive(Debug, Clone)]
pub struct Prepared {
    pub mailbox: String,
    pub mail_from: String,
    pub rcpt: Vec<String>,
    pub message_id: String,
    pub thread_id: String,
    pub rfc822: Vec<u8>,
}

/// The proof of a person's click (or of a caller's allow-listed request). Only `person_click` and `allow_listed` build it, and
/// only this crate's engine and HTTP layer call those; a `Sender` rejects anything else.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Authority {
    person: String,
    mailbox: String,
    kind: AuthKind,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AuthKind {
    Click,
    AllowListed,
}

impl Authority {
    pub(crate) fn person_click(person: &str, mailbox: &str) -> Self {
        Authority {
            person: person.to_string(),
            mailbox: mailbox.to_string(),
            kind: AuthKind::Click,
        }
    }
    pub(crate) fn allow_listed(person: &str, mailbox: &str) -> Self {
        Authority {
            person: person.to_string(),
            mailbox: mailbox.to_string(),
            kind: AuthKind::AllowListed,
        }
    }
    pub fn valid_for(&self, mailbox: &str) -> bool {
        !self.person.is_empty() && self.mailbox == mailbox
    }
    pub fn kind(&self) -> AuthKind {
        self.kind
    }
}

pub trait Sender: Send + Sync {
    fn kind(&self) -> &'static str;
    fn send<'a>(
        &'a self,
        msg: &'a Prepared,
        auth: &'a Authority,
    ) -> BoxFut<'a, Result<SendResult, SendError>>;
    /// `Some(true)`: the message with this Message-ID is in the sent mail. `Some(false)`: it is not. `None`: cannot tell.
    fn find_sent<'a>(&'a self, mailbox: &'a str, message_id: &'a str) -> BoxFut<'a, Option<bool>>;
}

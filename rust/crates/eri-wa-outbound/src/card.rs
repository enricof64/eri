// SPDX-License-Identifier: MPL-2.0
//! The approval card: what a person is shown and decides on. An outbound message is ALWAYS one of these.
//!
//! text, recipient (a contact, with the last two digits of the number), channel. The card is the unit of consent: approving it sends
//! exactly this text to exactly this number, and nothing else.

use crate::recipient::Resolved;
use crate::rules::Who;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum State {
    /// proposed in quiet hours: not shown yet
    Held,
    /// shown, waiting for the person
    Pending,
    /// the bridge call is in flight (a second approval is refused, not repeated)
    Sending,
    /// the bridge failed after the point where the message may have gone out (a timeout): it may or may not have been sent, so the
    /// card cannot be approved again. The person looks at the chat and rejects the card; a new message is a new card with a new key
    Unknown,
    Sent {
        message_id: String,
        at: i64,
        undo_until: Option<i64>,
    },
    DryRun {
        at: i64,
    },
    Rejected,
    Expired,
    Undone {
        at: i64,
    },
    Failed,
}

impl State {
    pub fn code(&self) -> &'static str {
        match self {
            State::Held => "held",
            State::Pending => "pending",
            State::Sending => "sending",
            State::Unknown => "unknown",
            State::Sent { .. } => "sent",
            State::DryRun { .. } => "dry_run",
            State::Rejected => "rejected",
            State::Expired => "expired",
            State::Undone { .. } => "undone",
            State::Failed => "failed",
        }
    }
}

#[derive(Clone)]
pub struct Card {
    pub id: String,
    /// the client's idempotency key, scoped to the owner
    pub key: String,
    /// the person whose account sends, and the only one who can approve
    pub owner: String,
    pub proposed_by: Who,
    pub to: Resolved,
    pub text: String,
    pub created_at: i64,
    pub expires_at: i64,
    pub state: State,
}

/// The text is private: `Debug` shows ids and the state only.
impl std::fmt::Debug for Card {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(
            f,
            "Card(id={}, contact={}, state={})",
            self.id,
            self.to.contact_id,
            self.state.code()
        )
    }
}

/// What the card says about taking the message back.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum UndoNote {
    /// delete for everyone is possible for this many seconds after sending
    Window(i64),
    /// it cannot be taken back: the card must say so before the person approves
    CannotUndo,
}

#[derive(Clone, PartialEq, Eq)]
pub struct CardView {
    pub id: String,
    pub channel: &'static str,
    pub contact_id: i64,
    pub phone_hint: String,
    pub text: String,
    /// an agent or a service proposed it (a person drafted nothing)
    pub proposed_by_other: bool,
    /// the first message to this contact through here: approving asks one more yes
    pub first_contact: bool,
    pub undo: UndoNote,
    pub expires_at: i64,
    pub state: &'static str,
}

impl std::fmt::Debug for CardView {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(
            f,
            "CardView(id={}, contact={}, state={})",
            self.id, self.contact_id, self.state
        )
    }
}

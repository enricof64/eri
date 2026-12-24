// SPDX-License-Identifier: MPL-2.0
//! The pure decisions. The first reason to stop wins; nothing here reads a clock, a store or the environment.
//!
//! Propose: switches, opt-in, text, recipient. Approve: switches, who (only a person), owner, opt-in, then (in the engine) the
//! card's state, the recipient again, the first-message confirmation, the limits, the idempotency key.

use crate::policy::{Mode, Policy};
use crate::recipient::RecipientError;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Who {
    Person,
    /// an agent, an impersonation, a service credential, or anything not known to be a person: it can only PROPOSE
    Other,
}

/// `via` values (`eri-authz`) of a person at a keyboard or on their own device, with no impersonation.
pub fn who(via: &str, impersonator: &str, service: bool) -> Who {
    if service || !impersonator.is_empty() {
        return Who::Other;
    }
    match via {
        "oidc" | "device" => Who::Person,
        _ => Who::Other,
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Refusal {
    Off,
    NotOptedIn,
    NotAPerson,
    NotOwner,
    BadId,
    TextEmpty,
    TextTooLong,
    Recipient(RecipientError),
    UnknownCard,
    /// the card is not waiting for approval (already approved, rejected, expired, undone or failed)
    NotPending,
    Expired,
    /// proposed in quiet hours: the person has not been shown it yet
    NotYetShown,
    InFlight,
    /// the bridge failed in a way that leaves it unknown whether the message went out: check the chat, do not approve again
    SendUnknown,
    /// the same idempotency key was used for a different message
    KeyReused,
    DailyLimit,
    BurstLimit,
    NotSent,
    CannotUndo,
    UndoWindowOver,
    /// the bridge could not send now; the card is still pending and nothing retries by itself
    BridgeTransient,
    BridgeRefused,
}

impl Refusal {
    /// Stable code for logs and answers. Never carries a value.
    pub fn code(self) -> &'static str {
        match self {
            Refusal::Off => "off",
            Refusal::NotOptedIn => "not_opted_in",
            Refusal::NotAPerson => "not_a_person",
            Refusal::NotOwner => "not_owner",
            Refusal::BadId => "bad_id",
            Refusal::TextEmpty => "text_empty",
            Refusal::TextTooLong => "text_too_long",
            Refusal::Recipient(RecipientError::NotInContacts) => "recipient_not_in_contacts",
            Refusal::Recipient(RecipientError::IsGroup) => "recipient_is_group",
            Refusal::Recipient(RecipientError::NoNumber) => "recipient_no_number",
            Refusal::Recipient(RecipientError::AmbiguousNumber) => "recipient_ambiguous_number",
            Refusal::Recipient(RecipientError::NumberNotOfContact) => {
                "recipient_number_not_of_contact"
            }
            Refusal::UnknownCard => "unknown_card",
            Refusal::NotPending => "not_pending",
            Refusal::Expired => "expired",
            Refusal::NotYetShown => "not_yet_shown",
            Refusal::InFlight => "in_flight",
            Refusal::SendUnknown => "send_unknown",
            Refusal::KeyReused => "key_reused",
            Refusal::DailyLimit => "daily_limit",
            Refusal::BurstLimit => "burst_limit",
            Refusal::NotSent => "not_sent",
            Refusal::CannotUndo => "cannot_undo",
            Refusal::UndoWindowOver => "undo_window_over",
            Refusal::BridgeTransient => "bridge_transient",
            Refusal::BridgeRefused => "bridge_refused",
        }
    }
}

/// Ids that go into logs and the ledger: short, plain, no spaces or control characters (no log injection, no free text).
pub fn valid_id(s: &str) -> bool {
    !s.is_empty()
        && s.len() <= 64
        && s.chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '-' | '_' | ':' | '.'))
}

pub fn check_text(policy: &Policy, text: &str) -> Result<(), Refusal> {
    if text.trim().is_empty() {
        Err(Refusal::TextEmpty)
    } else if text.chars().count() > policy.max_text_chars {
        Err(Refusal::TextTooLong)
    } else {
        Ok(())
    }
}

/// May a card be made? (Anybody may propose, a person or an agent, once the owner opted in.)
pub fn check_propose(policy: &Policy, owner: &str, text: &str) -> Result<(), Refusal> {
    if policy.effective() == Mode::Off {
        return Err(Refusal::Off);
    }
    if !policy.opted_in(owner) {
        return Err(Refusal::NotOptedIn);
    }
    check_text(policy, text)
}

/// Quiet hours hold a PROPOSAL (nobody is shown a card at night); they never stop a person who is looking at a card.
pub fn held_by_quiet_hours(policy: &Policy, local_minute: u16) -> bool {
    policy.quiet.is_some_and(|q| q.contains(local_minute))
}

/// May this actor approve (or undo) a card of `owner`? Returns the mode in force.
pub fn check_actor(policy: &Policy, who: Who, actor: &str, owner: &str) -> Result<Mode, Refusal> {
    let mode = policy.effective();
    if mode == Mode::Off {
        return Err(Refusal::Off);
    }
    if who != Who::Person {
        return Err(Refusal::NotAPerson);
    }
    if actor != owner {
        return Err(Refusal::NotOwner);
    }
    if !policy.opted_in(owner) {
        return Err(Refusal::NotOptedIn);
    }
    Ok(mode)
}

pub fn check_rate(policy: &Policy, sent_today: usize, recent_burst: usize) -> Result<(), Refusal> {
    if sent_today >= policy.daily_limit {
        Err(Refusal::DailyLimit)
    } else if recent_burst >= policy.burst_limit {
        Err(Refusal::BurstLimit)
    } else {
        Ok(())
    }
}

/// The first message to a contact this person never wrote to through here needs one more explicit yes.
pub fn needs_first_confirm(known_recipient: bool, confirmed: bool) -> bool {
    !known_recipient && !confirmed
}

/// Until when a sent message may be taken back. `None` when the bridge cannot delete for everyone: the card then says so.
pub fn undo_deadline(policy: &Policy, sent_at: i64, bridge_can_revoke: bool) -> Option<i64> {
    (bridge_can_revoke && policy.undo_window_secs > 0).then(|| sent_at + policy.undo_window_secs)
}

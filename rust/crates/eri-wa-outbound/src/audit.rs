// SPDX-License-Identifier: MPL-2.0
//! The audit trail: ids and codes only. There is no field that could hold a message text, a number or a name, so a line cannot
//! leak one (a canary test in `tests/canary.rs` checks it anyway).

use std::sync::Mutex;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Proposed,
    Held,
    Released,
    Approved,
    NeedsFirstConfirm,
    DryRun,
    Sent,
    SendFailed,
    Rejected,
    Expired,
    Undone,
    Refused,
}

impl Kind {
    pub fn as_str(self) -> &'static str {
        match self {
            Kind::Proposed => "proposed",
            Kind::Held => "held",
            Kind::Released => "released",
            Kind::Approved => "approved",
            Kind::NeedsFirstConfirm => "needs_first_confirm",
            Kind::DryRun => "dry_run",
            Kind::Sent => "sent",
            Kind::SendFailed => "send_failed",
            Kind::Rejected => "rejected",
            Kind::Expired => "expired",
            Kind::Undone => "undone",
            Kind::Refused => "refused",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Event {
    pub kind: Kind,
    /// card id, or `-` when a refusal happened before one existed
    pub card: String,
    pub owner: String,
    pub contact_id: i64,
    /// `person` or `other` (agent, service, impersonation)
    pub who: &'static str,
    /// a `Refusal::code()` or a short fixed word
    pub code: &'static str,
    pub at: i64,
}

impl std::fmt::Display for Event {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(
            f,
            "wa_outbound kind={} card={} owner={} contact={} who={} code={} at={}",
            self.kind.as_str(),
            self.card,
            self.owner,
            self.contact_id,
            self.who,
            self.code,
            self.at
        )
    }
}

pub trait Audit: Send + Sync {
    fn record(&self, e: &Event);
}

/// Keeps the formatted lines (tests, and the shape the service logs).
#[derive(Default)]
pub struct MemAudit {
    lines: Mutex<Vec<String>>,
    events: Mutex<Vec<Event>>,
}

impl MemAudit {
    pub fn lines(&self) -> Vec<String> {
        self.lines.lock().map(|g| g.clone()).unwrap_or_default()
    }
    pub fn events(&self) -> Vec<Event> {
        self.events.lock().map(|g| g.clone()).unwrap_or_default()
    }
}

impl Audit for MemAudit {
    fn record(&self, e: &Event) {
        if let Ok(mut g) = self.lines.lock() {
            g.push(e.to_string());
        }
        if let Ok(mut g) = self.events.lock() {
            g.push(e.clone());
        }
    }
}

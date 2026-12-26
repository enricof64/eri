// SPDX-License-Identifier: MPL-2.0
//! The gate: every message passes it, in this order, and the first reason to stop wins.
//!
//! Pure: the service gathers the facts (what the ledger holds, how many were sent today, which addresses a person confirmed) and
//! the gate decides. Nothing here reads the environment or the clock.
//!
//! 1. the switches: the kill switch, the setting and the mode (`off` | `dry_run` | `live`), all three read again at send time;
//! 2. who: only a person sends; an agent, an impersonation or a service credential **proposes**;
//! 3. the event: it carries the "a person may invite from it" mark, which no import or restore ever sets;
//! 4. the organizer is an address this installation hosts (a Google-hosted organizer keeps inviting through Google);
//! 5. the same message was not already planned (the ledger's idempotency key);
//! 6. the person's daily limit (messages, not events) and the burst limit of a device token;
//! 7. an address that is not an ERI person and was never confirmed waits for the person's yes;
//! 8. dry-run renders and records; live sends.

use crate::intent::Intent;
use chrono::{DateTime, Utc};
use std::collections::HashSet;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mode {
    Off,
    DryRun,
    Live,
}

impl Mode {
    /// Anything that is not exactly `dry_run` or `live` is off.
    pub fn parse(s: &str) -> Mode {
        match s.trim().to_ascii_lowercase().as_str() {
            "dry_run" | "dry-run" => Mode::DryRun,
            "live" => Mode::Live,
            _ => Mode::Off,
        }
    }
}

#[derive(Debug, Clone)]
pub struct Policy {
    pub mode: Mode,
    /// `brain_settings['pim.scheduling'].enabled`
    pub setting_on: bool,
    /// `ERI_PIM_SCHED_KILL`: always wins
    pub kill: bool,
    /// the domains whose mailboxes this installation hosts: only their addresses may organise
    pub hosted_domains: Vec<String>,
    pub daily_limit: usize,
    pub burst_limit: usize,
}

impl Policy {
    /// What is really in force: off unless the mode, the setting and the absence of the kill switch all agree.
    pub fn effective(&self) -> Mode {
        if self.kill || !self.setting_on {
            Mode::Off
        } else {
            self.mode
        }
    }

    pub fn hosts(&self, addr: &str) -> bool {
        addr.rsplit_once('@').is_some_and(|(_, d)| {
            self.hosted_domains
                .iter()
                .any(|h| h.trim().eq_ignore_ascii_case(d))
        })
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Who {
    Person,
    /// an agent, an impersonation, a service credential, or anything not known to be a person: proposes only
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

/// Whether an event may ever invite from this server. Decided once, when the event is written by a person.
pub fn may_invite_when_created(
    live_since: Option<DateTime<Utc>>,
    created: Option<DateTime<Utc>>,
    last_occurrence: Option<DateTime<Utc>>,
    unbounded: bool,
    now: DateTime<Utc>,
    uid_known: bool,
) -> bool {
    let Some(live) = live_since else { return false };
    if uid_known {
        return false; // already in the store, in the ledger or in the archive: not new
    }
    if !unbounded && last_occurrence.is_some_and(|l| l < now) {
        return false; // entirely in the past
    }
    // CREATED (or DTSTAMP) before go-live: a device uploading what it had
    created.is_none_or(|c| c >= live)
}

#[derive(Debug, Clone, Default)]
pub struct Facts {
    /// idempotency keys already in the ledger
    pub known_keys: HashSet<String>,
    /// messages this person planned in the last 24 hours
    pub planned_today: usize,
    /// messages this device token made eligible in the burst window
    pub recent_burst: usize,
    /// external addresses this person confirmed
    pub confirmed: HashSet<String>,
    /// addresses of ERI persons (no confirmation needed)
    pub internal: HashSet<String>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Reason {
    Off,
    EventNotMarked,
    OrganizerNotHosted,
    DailyLimit,
}

impl Reason {
    pub fn as_str(self) -> &'static str {
        match self {
            Reason::Off => "scheduling is off",
            Reason::EventNotMarked => {
                "the event was not created or enabled by a person after go-live"
            }
            Reason::OrganizerNotHosted => "the organizer is not an address hosted here",
            Reason::DailyLimit => "daily limit reached",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Verdict {
    Send,
    DryRun,
    /// an agent, or an actor that is not known to be a person: recorded as a proposal for a person to approve
    Propose,
    /// waits for the person to confirm the address (or the burst to be reviewed)
    PendingConfirmation,
    Suppress(Reason),
    /// the ledger already holds this message
    Duplicate,
}

pub struct Ask<'a> {
    pub policy: &'a Policy,
    pub who: Who,
    /// the event carries the mark (`sched_mode = 'person'`)
    pub event_marked: bool,
    pub organizer: Option<&'a str>,
    pub intent: &'a Intent,
    pub key: &'a str,
    pub facts: &'a Facts,
}

pub fn decide(a: &Ask) -> Verdict {
    let mode = a.policy.effective();
    if mode == Mode::Off {
        return Verdict::Suppress(Reason::Off);
    }
    if a.who != Who::Person {
        return Verdict::Propose;
    }
    if !a.event_marked {
        return Verdict::Suppress(Reason::EventNotMarked);
    }
    if !a.organizer.is_some_and(|o| a.policy.hosts(o)) {
        return Verdict::Suppress(Reason::OrganizerNotHosted);
    }
    if a.facts.known_keys.contains(a.key) {
        return Verdict::Duplicate;
    }
    if a.facts.planned_today >= a.policy.daily_limit {
        return Verdict::Suppress(Reason::DailyLimit);
    }
    if a.facts.recent_burst >= a.policy.burst_limit {
        return Verdict::PendingConfirmation;
    }
    let to = a.intent.attendee.as_str();
    if !a.facts.internal.contains(to) && !a.facts.confirmed.contains(to) {
        return Verdict::PendingConfirmation;
    }
    if mode == Mode::DryRun {
        Verdict::DryRun
    } else {
        Verdict::Send
    }
}

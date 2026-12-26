// SPDX-License-Identifier: MPL-2.0
//! What is in force. Everything defaults to off; the kill switch always wins.

use std::collections::HashSet;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mode {
    Off,
    /// cards are made and approved, the bridge is never called, the ledger records a dry run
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

/// A daily window that may wrap midnight (22:00..07:00). Minutes of the person's LOCAL day, 0..1440.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct QuietHours {
    pub start_min: u16,
    pub end_min: u16,
}

impl QuietHours {
    pub fn contains(&self, minute: u16) -> bool {
        let m = minute % 1440;
        if self.start_min == self.end_min {
            false
        } else if self.start_min < self.end_min {
            m >= self.start_min && m < self.end_min
        } else {
            m >= self.start_min || m < self.end_min
        }
    }
}

#[derive(Debug, Clone)]
pub struct Policy {
    pub mode: Mode,
    /// `brain_settings['contacts.outbound'].enabled`, read again at every call
    pub setting_on: bool,
    /// `ERI_WA_SEND_KILL`: always wins
    pub kill: bool,
    /// person ids that turned it on for their own account; nobody by default
    pub opted_in: HashSet<String>,
    pub daily_limit: usize,
    pub burst_limit: usize,
    pub burst_window_secs: i64,
    pub max_text_chars: usize,
    /// how long a person may take back a sent message, when the bridge can delete for everyone
    pub undo_window_secs: i64,
    /// a card nobody approved dies after this
    pub card_ttl_secs: i64,
    /// proposals made inside it are held (not shown) until it ends
    pub quiet: Option<QuietHours>,
    /// default country code for a national number in a contact (digits)
    pub default_cc: String,
}

impl Default for Policy {
    fn default() -> Self {
        Policy {
            mode: Mode::Off,
            setting_on: false,
            kill: false,
            opted_in: HashSet::new(),
            daily_limit: 20,
            burst_limit: 3,
            burst_window_secs: 300,
            max_text_chars: 4000,
            undo_window_secs: 120,
            card_ttl_secs: 24 * 3600,
            quiet: None,
            default_cc: "33".into(),
        }
    }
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

    pub fn opted_in(&self, person: &str) -> bool {
        self.opted_in.contains(person)
    }

    /// Reads `ERI_WA_SEND_KILL` and `ERI_WA_SEND_MODE` through `get` (the caller owns the environment). The kill switch fails
    /// closed: any value except an explicit "0", "false", "no" or "off" turns it on.
    pub fn from_env(get: impl Fn(&str) -> Option<String>) -> Policy {
        let kill = match get("ERI_WA_SEND_KILL") {
            None => false,
            Some(v) => {
                let v = v.trim().to_ascii_lowercase();
                !(v.is_empty() || matches!(v.as_str(), "0" | "false" | "no" | "off"))
            }
        };
        Policy {
            mode: get("ERI_WA_SEND_MODE")
                .map(|s| Mode::parse(&s))
                .unwrap_or(Mode::Off),
            kill,
            ..Policy::default()
        }
    }
}

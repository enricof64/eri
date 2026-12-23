// SPDX-License-Identifier: MPL-2.0
//! ERI Mail core (first slice, READ-ONLY): opens the per-mailbox stores written by the Python oracle
//! (`brain-assist/assist/mailclient/store.py`, schema v2) and answers the unified inbox, one conversation and the
//! counts of `docs/dev/eri-mail-core-contract.md`. Search and the writer are the next slices (docs/dev/eri-mail.md).
//! Nothing here logs mail text; errors carry stable codes only.

pub mod crypto;
#[cfg(any(test, feature = "fixtures"))]
pub mod fixture;
pub mod query;
pub mod schema;
pub mod store;
pub mod threads;
pub mod time;
pub mod unified;
pub mod writer;

/// A failure with a stable machine code (`mail.*`), never text from a message.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MailError {
    pub status: u16,
    pub code: &'static str,
}

impl MailError {
    pub const fn new(status: u16, code: &'static str) -> Self {
        MailError { status, code }
    }
}

impl std::fmt::Display for MailError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{} {}", self.status, self.code)
    }
}

// SPDX-License-Identifier: MPL-2.0
//! Errors with stable codes. `Display` shows the code only.

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Outcome {
    /// The provider refused before accepting anything: nothing left.
    NotSent,
    /// The provider may have accepted it: never retried blindly.
    Unknown,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SendError {
    pub code: &'static str,
    pub outcome: Outcome,
    pub retryable: bool,
    pub retry_after_s: u64,
}

impl SendError {
    pub const fn not_sent(code: &'static str) -> Self {
        SendError {
            code,
            outcome: Outcome::NotSent,
            retryable: false,
            retry_after_s: 0,
        }
    }
    pub const fn retry(code: &'static str, after_s: u64) -> Self {
        SendError {
            code,
            outcome: Outcome::NotSent,
            retryable: true,
            retry_after_s: after_s,
        }
    }
    pub const fn unknown(code: &'static str) -> Self {
        SendError {
            code,
            outcome: Outcome::Unknown,
            retryable: false,
            retry_after_s: 0,
        }
    }
}

impl std::fmt::Display for SendError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(self.code)
    }
}

/// A request-level failure (HTTP status plus stable code).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ApiError {
    pub status: u16,
    pub code: &'static str,
}

impl ApiError {
    pub const fn new(status: u16, code: &'static str) -> Self {
        ApiError { status, code }
    }
}

impl std::fmt::Display for ApiError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{} {}", self.status, self.code)
    }
}

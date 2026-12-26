// SPDX-License-Identifier: MPL-2.0
//! The one error type of the engine: a stable machine code, a message for
//! people and, when known, the JSON path of the offending field.

use serde::Serialize;

/// A rejected request. `code` is part of the contract (see
/// `docs/dev/eri-finance-engine.md`); `message` is for humans and may change.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct EngineError {
    pub code: &'static str,
    pub message: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub path: Option<String>,
}

pub type Result<T> = std::result::Result<T, EngineError>;

impl EngineError {
    pub fn new(code: &'static str, message: impl Into<String>) -> Self {
        Self {
            code,
            message: message.into(),
            path: None,
        }
    }
    pub fn at(mut self, path: impl Into<String>) -> Self {
        self.path = Some(path.into());
        self
    }
    /// A field that failed validation.
    pub fn invalid(path: &str, message: impl Into<String>) -> Self {
        Self::new("invalid_input", message).at(path)
    }
    /// A request bigger than the hard limits.
    pub fn too_large(path: &str, message: impl Into<String>) -> Self {
        Self::new("limit_exceeded", message).at(path)
    }
}

impl std::fmt::Display for EngineError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match &self.path {
            Some(p) => write!(f, "{}: {} ({p})", self.code, self.message),
            None => write!(f, "{}: {}", self.code, self.message),
        }
    }
}

impl std::error::Error for EngineError {}

/// Rejects NaN and infinities (serde_json already refuses the literals, but
/// the arithmetic of a previous step must never smuggle one in).
pub fn finite(path: &str, x: f64) -> Result<f64> {
    if x.is_finite() {
        Ok(x)
    } else {
        Err(EngineError::invalid(path, "must be a finite number"))
    }
}

/// Finite and inside `[lo, hi]`.
pub fn in_range(path: &str, x: f64, lo: f64, hi: f64) -> Result<f64> {
    finite(path, x)?;
    if x < lo || x > hi {
        return Err(EngineError::invalid(
            path,
            format!("must be between {lo} and {hi}"),
        ));
    }
    Ok(x)
}

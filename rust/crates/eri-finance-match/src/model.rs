// SPDX-License-Identifier: MPL-2.0
//! Plain input types shared by the four engines. Money is integer cents (signed: outflows are
//! negative), dates are ISO days. Nothing here reads a clock or the network.

use crate::date::Date;
use serde::{Deserialize, Serialize};

fn eur() -> String {
    "EUR".into()
}

fn bank() -> String {
    "bank".into()
}

#[derive(Clone, Debug, Deserialize, Serialize)]
pub struct Tx {
    pub id: String,
    pub date: Date,
    /// Signed cents.
    pub cents: i64,
    pub account: String,
    #[serde(default)]
    pub desc: String,
    /// The feed's merchant, when it has one. Empty: derived from `desc`.
    #[serde(default)]
    pub merchant: String,
    /// The feed's own category (the baseline of a dry run).
    #[serde(default)]
    pub category: String,
    #[serde(default = "eur")]
    pub currency: String,
    #[serde(default)]
    pub pending: bool,
    /// The person categorised it as real spend: never linked as a transfer.
    #[serde(default)]
    pub manual_spend: bool,
    /// The feed's kind of movement (a leaf of the rule language).
    #[serde(default)]
    pub kind: String,
    /// `entrata | uscita | trasferimento | investimento` as the feed says it.
    #[serde(default)]
    pub tipo: String,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
pub struct Account {
    pub id: String,
    #[serde(default)]
    pub name: String,
    #[serde(default = "bank")]
    pub kind: String,
    /// Last four characters at most: never a full number.
    #[serde(default)]
    pub mask: String,
    #[serde(default = "eur")]
    pub currency: String,
    #[serde(default)]
    pub is_card: bool,
    /// The person's own names, for the text signal.
    #[serde(default)]
    pub holders: Vec<String>,
    /// Whose account it is. Pairs across two different persons need `cross_person`.
    #[serde(default)]
    pub person: String,
    /// A joint account (attribution splits its spending).
    #[serde(default)]
    pub joint: bool,
}

/// `value` rounded half-to-even to `n` decimals as Python's `round` does (exact decimal expansion).
pub fn round_n(x: f64, n: usize) -> f64 {
    format!("{x:.n$}").parse().unwrap_or(x)
}

// SPDX-License-Identifier: MPL-2.0
//! ERI Finance matching cores: pure, deterministic, no I/O and no clock.
//!
//! * [`transfers`]: reconciliation of transfers between a person's own accounts (optimal one-to-one
//!   assignment, many-to-one behind a flag).
//! * [`subs`]: recurring payments and subscriptions with their events.
//! * [`rules`]: the transaction classification rule engine, with explanations and conflicts.
//! * [`period`]: the pay period derived from the income account and the account-role suggestions (cash-flow layer).
//! * [`pairs`]: the pairing of transfers between the person's own accounts (cash-flow layer, CF1b).
//! * [`expected`]: expected occurrences of recurring items against the booked payments (cash-flow layer, CF3).
//! * [`reserve`]: the reserve plan, the set-aside schedule of the annual reserves and the cap on irregular ones (cash-flow layer, CF4).
//! * [`annual`]: annual and irregular recurring costs and the regularity profile (the `drift` mode of `subs`, cash-flow layer).
//! * [`attrib`]: attribution of joint-account spending, shares in basis points that always add up.
//! * [`contract`]: the versioned JSON contract `eri.finance.match/v1` over all of them.
//!
//! Python keeps orchestration, data access and AI suggestions; this crate is the fast, tested
//! core. Where Python already had a rule (`plan/transfers.py`, `plan/rules.py`,
//! `plan/subscriptions.py`, `plan/merchants.py`) the Rust code is a port held to the same cases by
//! `shared/finance-match-golden`.

pub mod annual;
pub mod attrib;
pub mod contract;
pub mod date;
pub mod expected;
pub mod hungarian;
pub mod model;
pub mod pairs;
pub mod period;
pub mod reserve;
pub mod rules;
pub mod sha1;
pub mod subs;
pub mod text;
pub mod transfers;

/// A bounded, single-line excerpt of user-supplied text for an error message.
pub fn clip(s: &str) -> String {
    s.chars().filter(|c| !c.is_control()).take(120).collect()
}

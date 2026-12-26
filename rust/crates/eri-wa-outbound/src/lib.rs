// SPDX-License-Identifier: MPL-2.0
//! ERI Contatti C5: sending a message from a person's own WhatsApp account, only after that person approves THAT message.
//!
//! This crate is the contract and the plumbing, and it is **unreachable** on purpose: no binary depends on it, no route exists,
//! and every switch defaults to off (docs/dev/eri-contacts-c5-outbound.md). Nothing here opens a connection, reads the clock or
//! the environment: the bridge is the [`bridge::WaBridge`] trait (the real one is the wa-bridge `POST /send`, wired by a later
//! PR), time is a parameter, the environment is read by the caller and handed to [`policy::Policy::from_env`].
//!
//! - [`policy`]: the switches (kill, setting, mode), the per-person opt-in, the limits, the quiet hours;
//! - [`recipient`]: a recipient is always resolved from a contact, never typed as a number; groups are refused;
//! - [`rules`]: the pure decisions (propose, approve, undo), one reason at a time;
//! - [`card`]: the approval card and its states;
//! - [`engine`]: the flow that ties them together, over a bridge and an audit sink;
//! - [`audit`]: ids and codes only, never a message text or a number;
//! - [`bridge`]: the only way out, plus [`bridge::FakeBridge`] for tests.

pub mod audit;
pub mod bridge;
pub mod card;
pub mod engine;
pub mod policy;
pub mod recipient;
pub mod rules;

// SPDX-License-Identifier: MPL-2.0
//! ERI Fiscale, the parameter packs (docs/dev/eri-finance-cashflow.md, sections 27.2 and 27.8).
//!
//! A *pack* is a versioned set of tax parameters for one country and one tax year, written as data. This module LOADS them: it
//! parses a JSON document, validates it against the closed vocabulary of rule primitives and hands back a typed [`Pack`], and it keeps
//! the versions of a set apart ([`PackSet`]). The calculation ([`estimate::estimate`], op `tax_estimate`) reads what this module returns.
//!
//! * **Pure.** No file, no network, no clock: the caller passes the text, as the engine contract says (the pack travels in the request).
//! * **Closed vocabulary.** A rule whose `primitive` is not in [`pack::PRIMITIVES`] rejects the WHOLE pack with `unknown_primitive`.
//!   Nothing is skipped and nothing is hard-coded: a rule the vocabulary cannot express blocks its pack until the vocabulary grows.
//! * **No country in code.** The country is a two-letter value of the data; no branch of this module looks at it.
//! * **Integers only.** Money is integer cents, rates are basis points (1 bp = 0.01%), so a load is bit-identical on any machine.
//! * **Never edited.** A version is added, never changed: the same (origin, owner, country, year, version) twice is refused.
//! * **A missing pack is never guessed.** [`PackSet::resolve`] answers `no_pack` and the caller offers the custom mode.

pub mod estimate;
pub mod pack;
pub mod registry;
mod validate;

pub use estimate::{EstimateParams, EstimateResult, estimate};
pub use pack::{Confidence, Origin, Pack, load_pack};
pub use registry::{PackSet, Selector};

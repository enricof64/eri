// SPDX-License-Identifier: MPL-2.0
//! ERI Share contract (docs/dev/eri-files-share-links.md): what a producer writes and the public gateway reads.
//!
//! * [`manifest`]: the manifest of a published bundle, strictly validated by whoever reads it.
//! * [`event`]: one access-event line, written by the gateway (untrusted) and read by the producer's server.
//! * [`hold`]: when a reported link is held and when the owner releases it.
//! * [`ids`]: random ids and passwords from the operating system generator.
//! * [`pass`]: argon2id hashing and verification with a fixed parameter set.
//! * [`names`]: entry names, and the magic-byte sniffing that decides what may be shown inline.

pub mod event;
pub mod hold;
pub mod ids;
pub mod manifest;
pub mod names;
pub mod pass;

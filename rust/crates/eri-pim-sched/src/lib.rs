// SPDX-License-Identifier: MPL-2.0
//! ERI PIM scheduling (phase 6): what an invitation is, who may cause one, and how it is rendered.
//!
//! Nothing in this crate opens a connection, speaks a mail protocol or reads the clock or the environment: sending is the
//! [`outbound::Outbound`] trait, which only the running service wires in (docs/dev/eri-pim.md, "Scheduling and invitations").
//! The data path of the PIM (`eri-pim-core`, `eri-pim-store`, the importers, the mirror, `rebuild`) does not depend on this crate:
//! a test fails if it can reach it.
//!
//! - [`intent`]: what changed in an event, as the messages it implies (invite, update, cancel) and their idempotency key;
//! - [`gate`]: the one decision every message passes (switches, who, mark, organizer, duplicates, limits, confirmation);
//! - [`itip`]: the iTIP messages (RFC 5546): request, cancel, reply, and reading one that arrived;
//! - [`imip`]: the e-mail that carries one (RFC 6047);
//! - [`outbound`]: the sender trait, a recording double and a refusing one.

pub mod gate;
pub mod imip;
pub mod intent;
pub mod itip;
pub mod outbound;

// SPDX-License-Identifier: MPL-2.0
//! ERI Files sync engine, the part that can be tested without a Mac.
//!
//! * [`plan`]: the PURE planner `plan(local, remote, base) -> ops` (no I/O, no clock, no threads).
//!   This is what the simulation drives a million times.
//! * [`engine`]: one sync round over three abstract seams: [`Transport`] (the server),
//!   [`LocalFs`] (the folder) and [`StateStore`] (the client database).
//! * [`sim`]: the deterministic simulation: an in-memory model server, an in-memory folder with
//!   fault injection, a seeded scenario generator and the invariants of plan section 14.
//!
//! The sync model is the plan's section 5 (`docs/dev/eri-files-sync.md`): one authoritative server,
//! a per-item revision pair (`content_rev`, `place_rev`), conditional writes, operation UUIDs, three
//! trees (local, remote, base) and conflict COPIES instead of any silent loss.

pub mod engine;
pub mod ignore;
pub mod names;
pub mod plan;
pub mod rooted;
pub mod sim;
pub mod state;
pub mod transport;
pub mod types;

pub use engine::{Engine, EngineCfg, Env, RoundReport};
pub use plan::{Direction, Op, Plan, PlanCfg};
pub use state::{Delta, State, StateStore};
pub use transport::{LocalFs, PutBase, TErr, Transport};
pub use types::{BaseEntry, Hash, LocalEntry, RItem, Rid};

// SPDX-License-Identifier: MPL-2.0
//! The write grant: the one way a write reaches an adapter.
//!
//! Every method of [`crate::RemoteCalendar`] that changes the remote takes `&WriteGrant`, and the only constructor is
//! [`WriteGrant::issue`], which checks, in this order, the conditions of the design (docs/dev/eri-pim-twoway-sync.md, "The write
//! grant"). There is no `Default`, no `Clone` and no public field: a connector, an importer, a rebuild or an agent has no way to
//! build one, so "write verbs only through a grant issued for a calendar explicitly enabled for write" is a property of the types.

use crate::types::{GlobalFlags, LinkConfig, LinkState, RunMode};

/// Why no grant was issued. Stable codes (`code()`), safe to put in an audit record.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Denied {
    KillSwitch,
    GlobalFlagOff,
    LinkDisabled,
    ReadOnlyLock,
    DirectionRead,
    FirstSync,
    DryRun,
}

impl Denied {
    pub fn code(self) -> &'static str {
        match self {
            Denied::KillSwitch => "kill_switch",
            Denied::GlobalFlagOff => "global_flag_off",
            Denied::LinkDisabled => "link_disabled",
            Denied::ReadOnlyLock => "read_only_lock",
            Denied::DirectionRead => "direction_read",
            Denied::FirstSync => "first_sync",
            Denied::DryRun => "dry_run",
        }
    }
}

/// Proof that a write to one link is allowed right now. Not `Clone`, not `Copy`: it is issued per run and per link.
#[derive(Debug)]
pub struct WriteGrant {
    link_id: String,
    _sealed: (),
}

impl WriteGrant {
    /// Issue a grant, or say why not. The order of the checks is the order of the codes in the audit record.
    pub fn issue(
        link: &LinkConfig,
        flags: &GlobalFlags,
        state: &LinkState,
        mode: RunMode,
    ) -> Result<WriteGrant, Denied> {
        if flags.kill_switch {
            return Err(Denied::KillSwitch);
        }
        if !flags.write_enabled {
            return Err(Denied::GlobalFlagOff);
        }
        if !link.enabled {
            return Err(Denied::LinkDisabled);
        }
        if link.read_only_lock {
            return Err(Denied::ReadOnlyLock);
        }
        if !link.direction.writes() {
            return Err(Denied::DirectionRead);
        }
        if !state.first_sync_done {
            return Err(Denied::FirstSync);
        }
        if mode == RunMode::DryRun {
            return Err(Denied::DryRun);
        }
        Ok(WriteGrant {
            link_id: link.link_id.clone(),
            _sealed: (),
        })
    }

    /// The link this grant is for. An adapter checks it against its own link before it writes.
    pub fn link_id(&self) -> &str {
        &self.link_id
    }
}

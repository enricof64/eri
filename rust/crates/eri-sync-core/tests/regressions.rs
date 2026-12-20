// SPDX-License-Identifier: MPL-2.0
//! Seeds the simulation once failed, shrunk to what they show, kept as named tests. Each one runs the whole scenario
//! (the seed is the reproduction) in the real planner and engine and asserts every invariant.

use eri_sync_core::sim::scenario::{ModelSim, Opts, run_scenario};

fn passes(seed: u64) {
    let mut srv = ModelSim::new();
    if let Err(e) = run_scenario(seed, &mut srv, &Opts::default()) {
        panic!("{e}");
    }
}

/// A file renamed by hand after the server moved and deleted it, then an epoch change: its bytes were synced once and the
/// server no longer has them, so after the resync they are quarantined (matched by content, not by the old path).
#[test]
fn renamed_file_after_an_epoch_change_is_not_uploaded_as_new() {
    passes(697);
}

/// Bytes the server deleted (its trash holds them) are never uploaded as new: `/reconcile` evidence, not a guess.
#[test]
fn a_local_file_with_server_deleted_bytes_is_quarantined() {
    for s in [590, 1009, 1170, 1419] {
        passes(s);
    }
}

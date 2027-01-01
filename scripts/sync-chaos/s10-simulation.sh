#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# S10: the seeded simulation at a larger size (S10_SEEDS, default 20000 per suite; 1000000 for the full run, use --release).
# The simulated local filesystem is still the perfect one (no unreadable entries, no symlinks): the run proves the planner
# has not regressed, not that the bugs S1/S2 are gone. Exit 78 = PARTIAL for that reason until an "imperfect" MemFs exists.
set -u   # not -e: a scenario records failed expectations and keeps going (see lib.sh)
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
echo "== S10-simulation"
command -v cargo >/dev/null || sc_skip "cargo not found (run through container.sh)"
cd "$SC_ROOT/rust" || exit 1
export ERI_SIM_SEEDS="${S10_SEEDS:-20000}"
out="$(nice -n 10 cargo test -j2 ${CARGO_NET_OFFLINE:+--offline} -p eri-sync-core --test sim_model --test sim_cluster --test sim_real -- --test-threads=2 2>&1)"; rc=$?
echo "$out" | grep -E 'test result|FAILED|panicked|SIM_SEED' | head -20 | sed 's/^/  | /'
[ "$rc" -eq 0 ] || { echo "RESULT: expectation(s) not met"; exit 1; }
echo "RESULT: partial: ERI_SIM_SEEDS=$ERI_SIM_SEEDS passed, perfect local filesystem only"
exit 78

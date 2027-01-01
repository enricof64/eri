#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# S8: inode reuse. Deterministic planner test (no privilege, no loop mount): in one round a file is deleted and a NEW file
# takes the freed inode number. Runs `rust/crates/eri-sync-core/tests/chaos_inode_reuse.rs` in the four directions.
# Expected: never "the old item renamed and rewritten"; with upload-keep the old bytes stay on the server.
set -u   # not -e: a scenario records failed expectations and keeps going (see lib.sh)
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
echo "== S8-inode-reuse"
command -v cargo >/dev/null || sc_skip "cargo not found (run through container.sh)"
cd "$SC_ROOT/rust" || exit 1
out="$(cargo test -j2 ${CARGO_NET_OFFLINE:+--offline} -p eri-sync-core --test chaos_inode_reuse -- --ignored --test-threads=2 2>&1)"; rc=$?
echo "$out" | grep -E '^test |test result|panicked|left:|right:' | sed 's/^/  | /'
[ "$rc" -eq 0 ] && { echo "RESULT: ok"; exit 0; }
echo "RESULT: expectation(s) not met"; exit 1

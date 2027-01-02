#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# S9: fuzzing of the parsers (names, ignore rules, the HTTP response parser, the root-confinement of paths).
# The repository has no cargo-fuzz targets yet, so this runs what exists: the property tests of the name and ignore
# modules and the path tests of the real directory seam. Exit 78 = PARTIAL (it ran, but it is not the fuzz run of the plan).
set -u   # not -e: a scenario records failed expectations and keeps going (see lib.sh)
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
echo "== S9-fuzz"
command -v cargo >/dev/null || sc_skip "cargo not found (run through container.sh)"
cd "$SC_ROOT/rust" || exit 1
off="${CARGO_NET_OFFLINE:+--offline}"
rc=0
cargo test -j2 $off -p eri-sync-core --lib -- names ignore --test-threads=2 2>&1 | grep -E 'test result|FAILED|panicked' | sed 's/^/  | /'
[ "${PIPESTATUS[0]}" -eq 0 ] || rc=1
cargo test -j2 $off -p eri-sync-fs --test dirfs --test security -- --test-threads=2 2>&1 | grep -E 'test result|FAILED|panicked' | sed 's/^/  | /'
[ "${PIPESTATUS[0]}" -eq 0 ] || rc=1
[ "$rc" -eq 0 ] || { echo "RESULT: expectation(s) not met"; exit 1; }
echo "RESULT: partial: property/path tests only; no cargo-fuzz targets exist yet (names, ignore, HTTP parser, DirFs::abs)"
exit 78

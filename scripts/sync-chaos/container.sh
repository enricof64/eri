#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Runs the whole chaos suite in a throw-away container (loopback only, no network at all), niced and under the shared
# heavy-job lock. Needs a dev image with the Rust toolchain and python3 (default: eri-rust-dev:1.100.0) and a populated
# cargo registry cache (the build is offline).
#
#   scripts/sync-chaos/container.sh [run-all.sh options]      e.g. --strict, --ids S1,S3
#
# Phase A (root): build the two binaries, run the scenarios that need cargo (S8 S9 S10).
# Phase B (uid 1000, because chmod 000 means nothing to root): the scenarios that drive the real binaries (S1-S7),
#   with a tiny tmpfs at /full for S7.
# Environment: IMAGE, CARGO_REGISTRY (host dir), TARGET_DIR (host dir for build output), LOCK_FILE.

set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
IMAGE="${IMAGE:-eri-rust-dev:1.100.0}"
CARGO_REGISTRY="${CARGO_REGISTRY:-/mnt/cache/projects/_cargo-target/cargo-home-rs/registry}"
TARGET_DIR="${TARGET_DIR:-/mnt/cache/projects/_cargo-target/sync-chaos}"
LOCK_FILE="${LOCK_FILE:-/mnt/cache/projects/_locks/heavy.lock}"
NAME="tmp-eri-sync-chaos"
RES="$(mktemp -d "${TMPDIR:-/tmp}/sync-chaos-res.XXXXXX")"
trap 'docker rm -f "$NAME" >/dev/null 2>&1; rm -rf "$RES"' EXIT
mkdir -p "$TARGET_DIR"; chmod 777 "$RES"

common=(docker run --rm --name "$NAME" --network none --cpus 2 --shm-size 1g
  -v "$REPO:/w:ro" -v "$TARGET_DIR:/t" -v "$CARGO_REGISTRY:/usr/local/cargo/registry" -v "$RES:/res"
  -e SYNC_CHAOS_TMP=/tmp -e CARGO_TARGET_DIR=/t -e CARGO_BUILD_JOBS=2 -e CARGO_NET_OFFLINE=true -e SYNC_CHAOS_RESULTS=/res
  -e ERI_SYNC_BIN=/t/debug/eri-sync -e ERI_FILES_BIN=/t/debug/eri-files -w /w/rust)
run() { flock -w 3600 "$LOCK_FILE" nice -n 10 ionice -c3 "$@"; }

ids_of() { # the --ids value, if any
  local a; while [ $# -gt 0 ]; do [ "$1" = "--ids" ] && { echo "$2"; return; }; shift; done; echo ""
}
WANT="$(ids_of "$@")"
pick() { # pick the wanted ids out of a group
  local g="$1" out="" i
  for i in $g; do [ -z "$WANT" ] || case ",$WANT," in *",$i,"*) ;; *) continue ;; esac; out="$out,$i"; done
  echo "${out#,}"
}
PASS=(); skip=0
for a in "$@"; do
  if [ "$skip" = 1 ]; then skip=0; continue; fi
  if [ "$a" = "--ids" ]; then skip=1; continue; fi
  PASS+=("$a")
done

A="$(pick "S8 S9 S10")"; B="$(pick "S1 S2 S3 S4 S5 S6 S7")"

echo "== phase A: build + cargo scenarios (root)"
run "${common[@]}" "$IMAGE" sh -c "cargo build -j2 --offline -p eri-sync-fs -p eri-files-server 2>&1 | tail -3 && \
  { [ -z '$A' ] || /w/scripts/sync-chaos/run-all.sh --no-table --ids '$A' ${PASS[*]}; }"
echo "== phase B: binary scenarios (uid 1000, loopback only)"
if [ -n "$B" ]; then
  run "${common[@]}" --user 1000:1000 -e HOME=/tmp --tmpfs /full:size=1m,uid=1000,mode=1777 -e SYNC_CHAOS_FULLDIR=/full \
    "$IMAGE" /w/scripts/sync-chaos/run-all.sh --no-table --ids "$B" "${PASS[@]}"
fi
echo
SYNC_CHAOS_RESULTS="$RES" "$HERE/run-all.sh" --table-only "${PASS[@]}"

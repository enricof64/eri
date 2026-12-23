#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# Materialise the golden stores with the Python oracle (needs the brain-assist image once; the Rust writer replaces this).
#   rust/crates/eri-mail-core/tests/materialise.sh <out dir> [image]
# then:  ERI_MAIL_GOLDEN_STORE=<out dir> cargo test -p eri-mail-server --test golden
set -eu
OUT=$(mkdir -p "$1" && cd "$1" && pwd)
IMAGE=${2:-ghcr.io/enricof64/eri/brain-assist:latest}
ROOT=$(cd "$(dirname "$0")/../../../.." && pwd)
docker run --rm --network none --entrypoint python -v "$ROOT:/repo" -v "$OUT:/out" -w /repo/brain-assist "$IMAGE" -I \
  /repo/rust/crates/eri-mail-core/tests/materialise.py /out

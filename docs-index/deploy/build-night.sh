#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Nightly (or one-off) build of the docs index (SPEC 781). NOT installed by anything: copy it where your cron
# or scheduler can run it, after reading the notes below.
#
#   DOCS_PYTHON=/path/to/python3 DOCS_INDEX_DIR=/fast/disk/docs-index/shards \
#   DOCS_ZIM_DIR=/data-disk/zims:/cache-disk/zims DOCS_SRC_DIR=/fast/disk/docs-index/sources \
#   EMBED_BASE_URL=http://llama-swap:8080/v1 EMBED_MODEL=bge-m3 ./build-night.sh [shard,shard] [window-end HH:MM]
#
# What it does for you:
#   - low priority (ionice idle + nice 19) and a memory ceiling through systemd-run / a cgroup v2 slice when
#     available, so a runaway parser cannot starve the host;
#   - one run at a time (flock): a second invocation exits at once;
#   - stops by itself at the window end (checkpoint, exit 75) and resumes from there the next night;
#   - embeddings go to the OpenAI-compatible endpoint in EMBED_BASE_URL at --rate units/s (default 90). Point it
#     straight at the embedding backend, not at a router with a CPU fallback: a silent fallback would turn the
#     night into a CPU job (same vectors, a hundred times slower);
#   - read the ZIMs from the data disk, never through a FUSE user share; the index goes on fast local storage.
#
# The python at DOCS_PYTHON needs docs-index/requirements.txt plus python-libzim (GPL-3.0-or-later: host only).
#
# Before the FIRST run: make sure the GPU embedder can be used for the window (the driver model may be swapped
# out by the embedder only if your inference stack does that; check free VRAM first) and that nothing else
# heavy runs at that hour. Exit codes: 0 done, 75 stopped early (run again), 2 embedder down.
set -euo pipefail

SHARDS="${1:-devdocs,mdn,man,pep,tldr,ours,se,so}"   # small and valuable first, Stack Overflow last
WINDOW_END="${2:-06:30}"
: "${DOCS_PYTHON:?DOCS_PYTHON (python 3.11+ with docs-index/requirements.txt installed)}"
: "${DOCS_INDEX_DIR:?DOCS_INDEX_DIR}" "${DOCS_ZIM_DIR:?DOCS_ZIM_DIR}" "${DOCS_SRC_DIR:?DOCS_SRC_DIR}"
RATE="${DOCS_RATE:-90}"
WORKERS="${DOCS_WORKERS:-3}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
# The lock lives next to the index, not in a world-writable /tmp under a name anyone can
# predict: `exec 9>` follows a symlink planted there and truncates whatever it points at.
mkdir -p "$DOCS_INDEX_DIR"
LOCK="${DOCS_LOCK:-$DOCS_INDEX_DIR/.docs-index-build.lock}"

exec 9>"$LOCK"
flock -n 9 || { echo "another docs-index build is running"; exit 0; }

cmd=(ionice -c3 nice -n19 "$DOCS_PYTHON" -m docs_index.build
     --out "$DOCS_INDEX_DIR" --zim-dir "$DOCS_ZIM_DIR" --src-dir "$DOCS_SRC_DIR"
     --shards "$SHARDS" --rate "$RATE" --workers "$WORKERS" --window-end "$WINDOW_END")
if [ -n "${EMBED_BASE_URL:-}" ]; then
  cmd+=(--embed-url "$EMBED_BASE_URL" --embed-model "${EMBED_MODEL:-eri-embed}")
else
  echo "no EMBED_BASE_URL: building keyword-only shards (run again with it to add vectors)" >&2
  cmd+=(--no-embed)
fi
cd "$HERE"
if command -v systemd-run >/dev/null 2>&1 && [ -d /sys/fs/cgroup/system.slice ]; then
  exec systemd-run --scope -q -p MemoryMax="${DOCS_MEM_MAX:-6G}" -p MemoryHigh="${DOCS_MEM_HIGH:-5G}" "${cmd[@]}"
fi
exec "${cmd[@]}"

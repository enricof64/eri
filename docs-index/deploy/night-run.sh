#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# One resumable night of the docs index build (SPEC 781.14): fetch -> Stack Overflow passes 1-3 -> embedding. Run it again every
# night until it prints "ALL DONE": every step resumes (curl -C -, phase markers of the dump staging, shard checkpoints).
#
#   DOCS_NIGHT_ENV=<file with the settings below> night-run.sh [--dry-run] [--only acquire|passes|embed]
#
# The settings file (a shell file, kept OUT of the repository because it holds this machine's paths) must define:
#   DOCS_PYTHON         python 3.11+ with docs-index/requirements.txt (+ python-libzim for ZIM sources)
#   DOCS_PYTHONPATH     extra module folder for it (may be empty)
#   DOCS_RAW_DIR        raw dumps: a DATA disk (tens of GB, never a FUSE share, never the cache SSD)
#   DOCS_SRC_DIR        small source trees (python docs, rfc, rust book...): the fast local disk
#   DOCS_INDEX_DIR      the shards (fast local disk)         DOCS_STAGING_DIR   the dump staging (fast local disk, a few GB)
#   DOCS_LOG_DIR        logs and state markers               DOCS_ZIM_DIR       ZIM folders separated by `:`
#   EMBED_BASE_URL, EMBED_MODEL   the embedder: straight on llama-swap, model bge-m3 (NOT a router with a CPU fallback)
#   SEVENZIP_DIR        folder with 7zz (deploy/install-7zip.sh)
# optional: WINDOW_END (06:30)  GPU_MINUTES (240)  LOAD_MAX (40)  MIN_FREE_RAW_GB (150)  MIN_FREE_FAST_GB (30)  PASS_MAX_HOURS (6)
#           SO_TIER (full)  SO_LANGS ("" = the whole perimeter)  EMBED_RATE (90)  ACQUIRE_IDS
#
# Exit: 0 all done, 75 not finished (run again), 2 bad setup, 3 not enough disk, 4 another run is active.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; PKG="$(cd "$HERE/.." && pwd)"
dry=0; only=""
while [ $# -gt 0 ]; do case "$1" in --dry-run) dry=1;; --only) only="${2:-}"; shift;; *) echo "unknown argument $1"; exit 2;; esac; shift; done
[ -n "${DOCS_NIGHT_ENV:-}" ] || { echo "DOCS_NIGHT_ENV: the settings file (see the header of this script)"; exit 2; }
# shellcheck disable=SC1090
. "$DOCS_NIGHT_ENV"
for v in DOCS_PYTHON DOCS_RAW_DIR DOCS_SRC_DIR DOCS_INDEX_DIR DOCS_STAGING_DIR DOCS_LOG_DIR DOCS_ZIM_DIR EMBED_BASE_URL EMBED_MODEL SEVENZIP_DIR; do
  [ -n "${!v:-}" ] || { echo "setting $v is missing in $DOCS_NIGHT_ENV"; exit 2; }
done
WINDOW_END="${WINDOW_END:-06:30}"; GPU_MINUTES="${GPU_MINUTES:-240}"; LOAD_MAX="${LOAD_MAX:-40}"
MIN_RAW="${MIN_FREE_RAW_GB:-150}"; MIN_FAST="${MIN_FREE_FAST_GB:-30}"; PASS_HOURS="${PASS_MAX_HOURS:-6}"
SO_TIER="${SO_TIER:-full}"; SO_LANGS="${SO_LANGS:-}"; RATE="${EMBED_RATE:-90}"
SO_HOT_ONLY="${SO_HOT_ONLY:-0}"           # 1: embed only the hot questions first (a smaller searchable shard; the later full run reuses its vectors)
EMBED_SHARDS="${EMBED_SHARDS:-}"          # override of the shard order, e.g. "so,official,rfc" (the first one gets the night's GPU minutes)
IDS="${ACQUIRE_IDS:-stackoverflow-dump python-docs rfc rust-book go-docs}"
STATE="$DOCS_LOG_DIR/state"; LOG="$DOCS_LOG_DIR/night-$(date +%Y%m%d).log"
POSTS="$DOCS_RAW_DIR/stackoverflow/stackoverflow.com-Posts.7z"; USERS="$DOCS_RAW_DIR/stackoverflow/stackoverflow.com-Users.7z"
export PATH="$SEVENZIP_DIR:$PATH" PYTHONPATH="$PKG${DOCS_PYTHONPATH:+:$DOCS_PYTHONPATH}"
LOWPRIO=(nice -n 19 ionice -c3)

free_gb() { local p="$1"; while [ ! -e "$p" ] && [ "$p" != "/" ]; do p="$(dirname "$p")"; done; df --output=avail -BG "$p" 2>/dev/null | tail -1 | tr -dc '0-9'; }   # the nearest folder that exists
secs_to_window() { local now end; now=$(date +%s); end=$(date -d "today $WINDOW_END" +%s); [ "$end" -le "$now" ] && end=$(date -d "tomorrow $WINDOW_END" +%s); echo $((end - now)); }
say() { echo "$(date '+%F %T') $*"; }
need_space() {   # path min_gb label
  local f; f="$(free_gb "$1")"; f="${f:-0}"
  if [ "$f" -lt "$2" ]; then say "REFUSED: $3 has $f GB free, $2 needed ($1)"; exit 3; fi
  say "space ok: $3 $f GB free (>= $2)"
}
step_done() { [ -f "$STATE/$1.done" ]; }
mark() { mkdir -p "$STATE"; date '+%F %T' > "$STATE/$1.done"; }

plan() {
  say "PLAN (window end $WINDOW_END, GPU budget $GPU_MINUTES min, load limit $LOAD_MAX)"
  say "  1 acquire  : $IDS"
  say "               raw dump -> $DOCS_RAW_DIR (about 22 GB: Posts 20 + Users 1), other trees -> $DOCS_SRC_DIR (about 0.2 GB)"
  say "  2 passes   : stackoverflow dump, tier $SO_TIER, langs '${SO_LANGS:-all}': staging $DOCS_STAGING_DIR (4-8 GB, deleted by you when the shard is done)"
  say "               needs 7zz in $SEVENZIP_DIR; CPU only; at most $PASS_HOURS h per run; phases resume, a phase cut in the middle restarts"
  say "  3 embed    : shards official,rfc,so -> $DOCS_INDEX_DIR (about 8.4 GB for so + 0.5 GB), bge-m3 at <= $RATE units/s on GPU 0,"
  say "               stops on load > $LOAD_MAX, GPU 0 < 2 GiB free, $GPU_MINUTES GPU minutes or $WINDOW_END; about 8-9 h of GPU in all (estimate)"
  say "DISK now: raw $(free_gb "$DOCS_RAW_DIR") GB free (need $MIN_RAW) | fast $(free_gb "$DOCS_INDEX_DIR") GB free (need $MIN_FAST)"
  say "done markers: $(ls "$STATE" 2>/dev/null | tr '\n' ' ')"
  say "logs: $LOG"
}

if [ "$dry" = 1 ]; then
  plan
  ok=1
  [ "$(free_gb "$DOCS_RAW_DIR")" -ge "$MIN_RAW" ] 2>/dev/null || { say "WOULD REFUSE: raw disk below $MIN_RAW GB"; ok=0; }
  [ "$(free_gb "$DOCS_INDEX_DIR")" -ge "$MIN_FAST" ] 2>/dev/null || { say "WOULD REFUSE: fast disk below $MIN_FAST GB"; ok=0; }
  [ -x "$SEVENZIP_DIR/7zz" ] || say "NOTE: $SEVENZIP_DIR/7zz is missing: run deploy/install-7zip.sh before step 2"
  [ "$ok" = 1 ] && exit 0 || exit 3
fi

mkdir -p "$DOCS_LOG_DIR" "$STATE"
exec > >(tee -a "$LOG") 2>&1
exec 9>"$DOCS_LOG_DIR/night.lock"
flock -n 9 || { say "another night run is active"; exit 4; }
plan
rc=0

run_acquire() {
  need_space "$DOCS_RAW_DIR" "$MIN_RAW" "raw disk"; need_space "$DOCS_SRC_DIR" "$MIN_FAST" "fast disk"
  for id in $IDS; do
    if step_done "acquire-$id"; then say "acquire $id: already done"; continue; fi
    say "acquire $id"
    DOCS_RAW_DIR="$DOCS_RAW_DIR" DOCS_SRC_DIR="$DOCS_SRC_DIR" "${LOWPRIO[@]}" timeout "$(secs_to_window)" bash "$HERE/acquire.sh" "$id" --run \
      && mark "acquire-$id" || { say "acquire $id stopped (timeout or error): run again"; rc=75; return; }
  done
}

run_passes() {
  step_done passes && { say "passes: already done"; return; }
  [ -x "$SEVENZIP_DIR/7zz" ] || { say "7zz missing in $SEVENZIP_DIR: run deploy/install-7zip.sh"; exit 2; }
  [ -f "$POSTS" ] || { say "no $POSTS: the acquire step is not finished"; rc=75; return; }
  need_space "$DOCS_STAGING_DIR" "$MIN_FAST" "fast disk (staging)"
  say "passes 1-3 of the Stack Overflow dump"
  "${LOWPRIO[@]}" timeout "${PASS_HOURS}h" "$DOCS_PYTHON" -m docs_index.so_dump prepare --posts "$POSTS" ${USERS:+--users "$USERS"} \
      --staging "$DOCS_STAGING_DIR" --langs "$SO_LANGS" --tier "$SO_TIER" && mark passes || { say "passes not finished: run again"; rc=75; }
}

run_embed() {
  need_space "$DOCS_INDEX_DIR" "$MIN_FAST" "fast disk (index)"
  step_done passes || { say "embedding of so waits for the passes"; }
  shards="official,rfc"; step_done passes && shards="$shards,so"
  [ -z "$EMBED_SHARDS" ] || shards="$EMBED_SHARDS"
  say "embedding: $shards"
  set +e
  "${LOWPRIO[@]}" "$DOCS_PYTHON" -m docs_index.build --out "$DOCS_INDEX_DIR" --zim-dir "$DOCS_ZIM_DIR" --src-dir "$DOCS_SRC_DIR" \
      --so-posts "$POSTS" ${USERS:+--so-users "$USERS"} --so-staging "$DOCS_STAGING_DIR" --so-tier "$SO_TIER" --so-langs "$SO_LANGS" $([ "$SO_HOT_ONLY" = 1 ] && echo --so-hot-only) \
      --shards "$shards" --embed-url "$EMBED_BASE_URL" --embed-model "$EMBED_MODEL" --rate "$RATE" --workers 2 \
      --window-end "$WINDOW_END" --max-gpu-minutes "$GPU_MINUTES" --load-max "$LOAD_MAX"
  r=$?; set -e
  case $r in 0) say "embedding finished for: $shards"; [ "$shards" = "official,rfc,so" ] && [ "$SO_HOT_ONLY" != 1 ] && mark embed || rc=75;; 75) rc=75;; *) say "embedding failed with $r"; exit "$r";; esac
}

[ -z "$only" ] || [ "$only" = acquire ] && run_acquire
[ "$rc" = 0 ] && { [ -z "$only" ] || [ "$only" = passes ]; } && run_passes
[ "$rc" = 0 ] && { [ -z "$only" ] || [ "$only" = embed ]; } && run_embed
if [ "$rc" = 0 ] && step_done embed; then say "ALL DONE"; else say "NOT FINISHED: run the same command again tomorrow night"; rc=75; fi
exit "$rc"

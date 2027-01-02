#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Shared helpers of the sync chaos scripts. Source it; do not run it.
#
# Everything happens in a scratch directory that is removed on exit, against a throw-away `eri-files` server on
# 127.0.0.1 with a token made on the spot. Nothing here can reach a real server or a real folder.
#
# Exit codes of a scenario: 0 = expectation met, 1 = expectation NOT met, 2 = DATA LOSS (a byte string a person
# did not delete is nowhere to be found), 77 = skipped (missing prerequisite).

set -u
SC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SC_ROOT="$(cd "$SC_DIR/../.." && pwd)"
: "${ERI_SYNC_BIN:=}"
: "${ERI_FILES_BIN:=}"

sc_die() { echo "chaos: $*" >&2; exit 1; }
sc_skip() { echo "SKIP: $*"; exit 77; }
sc_note() { echo "  - $*"; }

sc_find_bins() {
  local t="${CARGO_TARGET_DIR:-$SC_ROOT/rust/target}"
  [ -n "$ERI_SYNC_BIN" ] || ERI_SYNC_BIN="$t/debug/eri-sync"
  [ -n "$ERI_FILES_BIN" ] || ERI_FILES_BIN="$t/debug/eri-files"
  [ -x "$ERI_SYNC_BIN" ] || sc_die "eri-sync not found at $ERI_SYNC_BIN (cargo build -p eri-sync-fs, or set ERI_SYNC_BIN)"
  [ -x "$ERI_FILES_BIN" ] || sc_die "eri-files not found at $ERI_FILES_BIN (cargo build -p eri-files-server, or set ERI_FILES_BIN)"
}

SC_FAILS=()
# sc_check "what" <command...>: records a failure and keeps going, so one run shows every broken expectation.
sc_check() {
  local what="$1"; shift
  if "$@"; then sc_note "ok   $what"; else sc_note "FAIL $what"; SC_FAILS+=("$what"); fi
}
sc_fail() { sc_note "FAIL $1"; SC_FAILS+=("$1"); }

SC_PIDS=()
SC_LOSS=0
sc_cleanup() {
  local p
  for p in "${SC_PIDS[@]:-}"; do [ -n "$p" ] && kill -9 "$p" 2>/dev/null; done
  if [ -n "${SC_TMP:-}" ] && [ -d "$SC_TMP" ]; then
    chmod -R u+rwX "$SC_TMP" 2>/dev/null
    rm -rf "$SC_TMP"
  fi
}

# sc_begin NAME: scratch dir (RAM by default), cleanup trap, binaries.
sc_begin() {
  sc_find_bins
  local base="${SYNC_CHAOS_TMP:-/dev/shm}"
  if [ ! -d "$base" ] || [ ! -w "$base" ]; then base="${TMPDIR:-/tmp}"; fi
  SC_TMP="$(mktemp -d "$base/sync-chaos-$1.XXXXXX")" || sc_die "no scratch dir"
  SC_LEDGER="$SC_TMP/ledger"; : > "$SC_LEDGER"
  trap sc_cleanup EXIT
  trap 'exit 130' INT TERM
  echo "== $1"
}

# sc_end: exit with the right code.
sc_end() {
  if [ "$SC_LOSS" -ne 0 ]; then echo "RESULT: DATA LOSS"; exit 2; fi
  if [ "${#SC_FAILS[@]}" -ne 0 ]; then echo "RESULT: ${#SC_FAILS[@]} expectation(s) not met"; exit 1; fi
  echo "RESULT: ok"; exit 0
}

# ---- the throw-away server ---------------------------------------------------------------------------------------

sc_free_port() {
  python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()'
}

sc_port_open() {
  python3 -c '
import socket, sys
s = socket.socket(); s.settimeout(0.2)
try: s.connect(("127.0.0.1", int(sys.argv[1])))
except OSError: sys.exit(1)' "$1"
}

# sc_server_start: sets SRV_VOL, SRV_PORT, SRV_URL, SRV_PID. The token is made up and valid only for this server.
sc_server_start() {
  SRV_VOL="$SC_TMP/vol"; mkdir -p "$SRV_VOL"
  SRV_PORT="$(sc_free_port)"; SRV_URL="http://127.0.0.1:$SRV_PORT"
  export ERI_FILES_VOLUMES="main=$SRV_VOL" ERI_FILES_SCAN_INTERVAL=0
  "$ERI_FILES_BIN" space-add --name docs --scope alice >/dev/null || sc_die "space-add failed"
  local tok
  tok="$("$ERI_FILES_BIN" device-add --name test --scope alice)" || sc_die "device-add failed"
  printf '%s' "$tok" > "$SC_TMP/token"; chmod 600 "$SC_TMP/token"
  sc_server_up
}
sc_server_up() {
  ERI_FILES_LISTEN="127.0.0.1:$SRV_PORT" "$ERI_FILES_BIN" serve >"$SC_TMP/server.log" 2>&1 &
  SRV_PID=$!; SC_PIDS+=("$SRV_PID"); disown "$SRV_PID" 2>/dev/null
  local i
  for i in $(seq 1 200); do
    sc_port_open "$SRV_PORT" && return 0
    sleep 0.1
  done
  sc_die "the test server did not come up"
}
sc_server_dir() { echo "$SRV_VOL/spaces/docs"; }

# sc_folder_init NAME [init-args...]: sets F_<NAME> to the directory.
sc_folder_init() {
  local name="$1"; shift
  local d="$SC_TMP/folder-$name"; mkdir -p "$d"
  "$ERI_SYNC_BIN" init --dir "$d" --url "${SC_URL_OVERRIDE:-$SRV_URL}" --space docs --token-file "$SC_TMP/token" \
    --device "$name" --adopt "$@" >"$SC_TMP/init-$name.log" 2>&1 || { cat "$SC_TMP/init-$name.log" >&2; sc_die "init $name failed"; }
  printf -v "F_$name" '%s' "$d"
}

# sc_once DIR [args]: one pass; exit code in SC_RC, output in SC_OUT.
sc_once() {
  local d="$1"; shift
  SC_OUT="$(timeout -k 5 "${SC_PASS_TIMEOUT:-120}" "$ERI_SYNC_BIN" once --dir "$d" "$@" 2>&1)"; SC_RC=$?
  if [ -n "${SC_TRACE:-}" ]; then echo "    once($d) -> $SC_RC: $(echo "$SC_OUT" | tail -2 | tr '\n' ' ')"; fi
}
# sc_until_synced DIR [n]: passes until exit 0 (SC_CONFIRM=1: a person confirms the writer's deletions, which were on purpose).
sc_until_synced() {
  local d="$1" n="${2:-30}" i
  for i in $(seq 1 "$n"); do
    sc_once "$d" ${SC_CONFIRM:+--confirm-mass-delete}; [ "$SC_RC" -eq 0 ] && return 0
    sleep 0.2
  done
  return 1
}
sc_status_json() { "$ERI_SYNC_BIN" status --json --dir "$1" 2>/dev/null; }

# ---- files and the oracle ----------------------------------------------------------------------------------------

sc_sha() { sha256sum | cut -d' ' -f1; }
sc_ledger_add_str() { printf '%s' "$1" | sc_sha >> "$SC_LEDGER"; }

# sc_write DIR REL CONTENT: writes a file, makes it old enough for the "still being written" window, records its hash.
sc_write() {
  mkdir -p "$(dirname "$1/$2")"
  printf '%s' "$3" > "$1/$2"
  touch -d "@$(date +%s.%N | awk '{printf "%.9f", $1 - 120}')" "$1/$2"   # old enough for the settle window, a distinct mtime per write
  sc_ledger_add_str "$3"
}

# sc_hash_pool: every byte string that exists anywhere a person could get it back from: the server volume (tree, trash,
# versions), every local folder and its own trash.
sc_hash_pool() {
  find "$SC_TMP" -type f \( -path "$SC_TMP/vol/*" -o -path "$SC_TMP/folder-*" -o -path "$SC_TMP/full/*" \) -print0 2>/dev/null \
    | xargs -0 -r sha256sum 2>/dev/null | cut -d' ' -f1 | sort -u
}

# sc_assert_no_loss: every hash in the ledger (bytes a person wrote and did not delete on purpose) is in the pool.
sc_assert_no_loss() {
  local missing
  missing="$(sort -u "$SC_LEDGER" | comm -23 - <(sc_hash_pool) | wc -l)"
  if [ "$missing" -ne 0 ]; then
    echo "  - DATA LOSS: $missing byte string(s) written by the test exist nowhere (server tree, trash, versions, folders, local trash)"
    SC_LOSS=1
    return 1
  fi
  sc_note "ok   no data loss: every ledger hash ($(sort -u "$SC_LEDGER" | wc -l)) was found"
}
# sc_ledger_forget_str CONTENT: the test removed these bytes on purpose; they may disappear.
sc_ledger_forget_str() {
  local h; h="$(printf '%s' "$1" | sc_sha)"
  grep -v "^$h\$" "$SC_LEDGER" > "$SC_LEDGER.n"; mv "$SC_LEDGER.n" "$SC_LEDGER"
}

# Live server tree (not the trash).
sc_server_has() { [ -f "$(sc_server_dir)/$1" ]; }
sc_server_count() { find "$(sc_server_dir)" -type f 2>/dev/null | wc -l; }

# sc_tree DIR: "relpath hash" (files) and "relpath/" (dirs), without the sync's own state.
sc_tree() {
  (cd "$1" && find . -path ./.eri-sync -prune -o -name '.eri-root' -prune -o -name '*.eri-part' -prune -o -print \
    | sed 's|^\./||' | grep -v '^\.$' | sort | while IFS= read -r p; do
      if [ -d "$p" ] && [ ! -L "$p" ]; then echo "$p/"; else echo "$p $(sha256sum < "$p" 2>/dev/null | cut -d' ' -f1)"; fi
    done)
}
sc_same_tree() { [ "$(sc_tree "$1")" = "$(sc_tree "$2")" ]; }

# sc_make_files DIR N PREFIX SUBDIRS: N small files with distinct invented content, spread over SUBDIRS folders.
sc_make_files() {
  local d="$1" n="$2" pfx="${3:-f}" sub="${4:-1}" i
  for i in $(seq 1 "$n"); do
    sc_write "$d" "$pfx$((i % sub))/file-$i.txt" "content $pfx $i of the invented set $RANDOM$RANDOM"
  done
}

# sc_random_ops DIR SECONDS MODELFILE: a writer that creates, edits, renames and deletes, keeping a model of what must exist.
# MODELFILE lines: "relpath<TAB>content". Every content is unique, so a hash identifies one write.
sc_random_ops() {
  local d="$1" end=$((SECONDS + $2)) model="$3" n=0 op f c to
  : > "$model"
  while [ "$SECONDS" -lt "$end" ]; do
    n=$((n + 1)); op=$((RANDOM % 8)); [ "$op" -ge 6 ] && op=$((RANDOM % 4))   # deletes are rarer than the rest
    case "$op" in
      0|1) f="dir$((RANDOM % 3))/new-$n.txt"; c="new file $n $RANDOM$RANDOM$RANDOM"
           sc_write "$d" "$f" "$c"; printf '%s\t%s\n' "$f" "$c" >> "$model" ;;
      2)   f="$(cut -f1 "$model" | shuf -n1)"; [ -n "$f" ] || continue
           c="edit $n $RANDOM$RANDOM$RANDOM"
           sc_write "$d" "$f" "$c"
           awk -F'\t' -v f="$f" -v c="$c" 'BEGIN{OFS="\t"} $1==f{$2=c} {print}' "$model" > "$model.n" && mv "$model.n" "$model" ;;
      3)   f="$(cut -f1 "$model" | shuf -n1)"; [ -n "$f" ] || continue
           to="dir$((RANDOM % 3))/moved-$n.txt"
           mkdir -p "$d/$(dirname "$to")"; mv "$d/$f" "$d/$to" 2>/dev/null || continue
           awk -F'\t' -v f="$f" -v t="$to" 'BEGIN{OFS="\t"} $1==f{$1=t} {print}' "$model" > "$model.n" && mv "$model.n" "$model" ;;
      4)   f="$(cut -f1 "$model" | shuf -n1)"; [ -n "$f" ] || continue
           rm -f "$d/$f"; awk -F'\t' -v f="$f" '$1!=f' "$model" > "$model.n" && mv "$model.n" "$model" ;;
      5)   sleep 0.3 ;;
    esac
    sleep 0.1
  done
}

# sc_model_matches DIR MODELFILE: the folder holds exactly the model's files with the model's bytes (empty folders ignored).
sc_model_matches() {
  local d="$1" model="$2" bad=0 f c
  while IFS=$'\t' read -r f c; do
    if ! { [ -f "$d/$f" ] && [ "$(sc_sha < "$d/$f")" = "$(printf '%s' "$c" | sc_sha)" ]; }; then
      echo "    model file missing or different: $f"; bad=1
    fi
  done < "$model"
  local have want
  have="$(cd "$d" && find . -path ./.eri-sync -prune -o -type f ! -name '.eri-root' ! -name '*.eri-part' -print | sed 's|^\./||' | sort)"
  want="$(cut -f1 "$model" | sort)"
  if [ "$have" != "$want" ]; then
    echo "    file set differs from the model:"; diff <(echo "$want") <(echo "$have") | head -8 | sed 's/^/      /'; bad=1
  fi
  return $bad
}

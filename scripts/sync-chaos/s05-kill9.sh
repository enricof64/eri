#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# S5: `eri-sync once` killed with SIGKILL at random moments (0-300 ms into a pass, S5_MAX_MS) while a writer creates, edits, renames and
# deletes files. Default 45 s; S5_SECONDS=7200 for the two-hour run of the plan.
# Expected: after a few quiet passes the folder equals the model of what the writer left, the server equals the folder,
# and no byte the writer did not delete on purpose is missing anywhere.
set -u   # not -e: a scenario records failed expectations and keeps going (see lib.sh)
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
SC_CONFIRM=1
sc_begin S5-kill9
SECS="${S5_SECONDS:-45}"
sc_server_start
sc_folder_init a
MODEL="$SC_TMP/model"
sc_random_ops "$F_a" "$SECS" "$MODEL" &
GEN=$!; SC_PIDS+=("$GEN")
kills=0
while kill -0 "$GEN" 2>/dev/null; do
  "$ERI_SYNC_BIN" once --dir "$F_a" >/dev/null 2>&1 &
  p=$!
  # a pass on a small folder lasts tens of milliseconds: kill between 0 and S5_MAX_MS (default 300) after the start
  sleep "0.$(printf '%03d' $((RANDOM % ${S5_MAX_MS:-300})))"
  if kill -9 "$p" 2>/dev/null; then kills=$((kills + 1)); fi
  wait "$p" 2>/dev/null
done
wait "$GEN" 2>/dev/null
sc_note "the writer stopped; $kills pass(es) were killed"
sc_until_synced "$F_a" 40 || { sc_fail "the folder did not converge after the kills"; echo "$SC_OUT" | tail -3; sc_status_json "$F_a" | cut -c1-600; }
sc_once "$F_a"; sc_once "$F_a"; sc_once "$F_a"
sc_check "the folder equals what the writer left" sc_model_matches "$F_a" "$MODEL"
sc_check "the server tree equals the folder (files)" bash -c "diff <(cd '$F_a' && find . -type f ! -path './.eri-sync/*' ! -name .eri-root | sed 's|^\./||' | sort) <(cd '$(sc_server_dir)' && find . -type f | sed 's|^\./||' | sort) >/dev/null"
# bytes of overwritten or deleted versions may go; the final ones may not
: > "$SC_LEDGER"; while IFS=$'\t' read -r _ c; do sc_ledger_add_str "$c"; done < "$MODEL"
sc_assert_no_loss
sc_end

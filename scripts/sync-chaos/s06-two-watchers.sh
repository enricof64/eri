#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# S6: two `eri-sync watch` processes on the SAME folder (what a login item plus a LaunchAgent can do), with a writer.
# Default 45 s; S6_SECONDS=3600 for the hour of the plan.
# Expected: no "(conflict ...)" copy without a real concurrent edit (there is one writer), and the folder, the server and
# the writer's model agree at the end.
set -u   # not -e: a scenario records failed expectations and keeps going (see lib.sh)
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
SC_CONFIRM=1
sc_begin S6-two-watchers
SECS="${S6_SECONDS:-45}"
sc_server_start
sc_folder_init a
WATCHERS=()
for _ in $(seq 1 "${S6_WATCHERS:-2}"); do
  "$ERI_SYNC_BIN" watch --dir "$F_a" --interval 2 --no-events >"$SC_TMP/watch-$_.log" 2>&1 &
  WATCHERS+=("$!"); SC_PIDS+=("$!"); disown "$!" 2>/dev/null
done
MODEL="$SC_TMP/model"
sc_random_ops "$F_a" "$SECS" "$MODEL"
sleep 6
for p in "${WATCHERS[@]}"; do kill -9 "$p" 2>/dev/null; done
sc_until_synced "$F_a" 40 || { sc_fail "the folder did not converge once the watchers stopped"; echo "$SC_OUT" | tail -3; sc_status_json "$F_a" | cut -c1-500; }
sc_once "$F_a"; sc_once "$F_a"
sc_check "no conflict copy without a concurrent edit (local)" bash -c "! find '$F_a' -name '*(conflict*' | grep -q ."
sc_check "no conflict copy without a concurrent edit (server)" bash -c "! find '$(sc_server_dir)' -name '*(conflict*' | grep -q ."
sc_check "the folder equals what the writer left" sc_model_matches "$F_a" "$MODEL"
: > "$SC_LEDGER"; while IFS=$'\t' read -r _ c; do sc_ledger_add_str "$c"; done < "$MODEL"
sc_assert_no_loss
sc_end

#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# S4: a hostile middlebox between the client and the server (see chaos-proxy.py): missing Content-Length, chunked bodies,
# bodies cut in half, 200 with an HTML page or an empty object, connections closed early.
# A device that already has a history (a base) keeps syncing through the proxy while a second device adds and edits files.
# Expected: a damaged answer is a network problem for that pass, never a reason to delete on either side. Every file the
# server had, and every file only this device had, survives; with the proxy quiet again the two sides agree.
# SYNC_CHAOS_SEED changes the damage pattern; S4_PASSES sets the number of damaged passes (default 16).
set -u   # not -e: a scenario records failed expectations and keeps going (see lib.sh)
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
sc_begin S4-hostile-proxy
sc_server_start
PPORT="$(sc_free_port)"
proxy() { # RATE [MODES]: (re)start the proxy on PPORT
  [ -z "${PROXY_PID:-}" ] || { kill -9 "$PROXY_PID" 2>/dev/null; wait "$PROXY_PID" 2>/dev/null; }
  python3 "$SC_DIR/chaos-proxy.py" "$PPORT" "$SRV_PORT" --seed "${SYNC_CHAOS_SEED:-7}" --rate "$1" ${2:+--modes "$2"} >>"$SC_TMP/proxy.log" 2>&1 &
  PROXY_PID=$!; SC_PIDS+=("$PROXY_PID"); disown "$PROXY_PID" 2>/dev/null
  local _; for _ in $(seq 1 50); do sc_port_open "$PPORT" && return 0; sleep 0.1; done
  sc_die "the proxy did not come up"
}
proxy 0
SC_URL_OVERRIDE="http://127.0.0.1:$PPORT" sc_folder_init a
sc_folder_init seed                       # a second device, straight to the server
sc_make_files "$F_a" 20 base 4
sc_write "$F_a" only-here.txt "a file only this device has $RANDOM"
sc_until_synced "$F_a" || sc_fail "setup: a did not converge through a quiet proxy"
sc_until_synced "$F_seed" || sc_fail "setup: seed did not converge"
base_count="$(find "$F_a" -name 'file-*.txt' | wc -l)"; server_before="$(sc_server_count)"
sc_note "setup: $server_before files on the server, $base_count synced files on the device"

damage() { # RATE MODES PASSES TAG: the second device keeps working while this device syncs through a damaged path
  local i
  proxy "$1" "$2"
  for i in $(seq 1 "$3"); do
    sc_write "$F_seed" "added/$4-$i.txt" "added by the second device $4 $i $RANDOM"
    sc_until_synced "$F_seed" 5 >/dev/null
    sc_write "$F_a" "local/$4-$i.txt" "added here meanwhile $4 $i $RANDOM"
    SC_PASS_TIMEOUT=60 sc_once "$F_a"
  done
  sc_note "$4: the proxy damaged $(grep -c '^chaos-proxy' "$SC_TMP/proxy.log") connection(s) so far: $(grep '^chaos-proxy' "$SC_TMP/proxy.log" | sort | uniq -c | tr '\n' ' ')"
  sc_check "$4: the server lost no file it had" test "$(sc_server_count)" -ge "$server_before"
  sc_check "$4: no synced file disappeared from the device" test "$(find "$F_a" -name 'file-*.txt' | wc -l)" -ge "$base_count"
  sc_check "$4: the files only this device had are still here" test -f "$F_a/only-here.txt" -a -f "$F_a/local/$4-1.txt"
  proxy 0
  sc_until_synced "$F_a" 40 || { sc_fail "$4: after the damage a did not converge"; echo "$SC_OUT" | tail -2; }
  sc_until_synced "$F_seed" 40 || sc_fail "$4: after the damage seed did not converge"
  sc_until_synced "$F_a" 40 >/dev/null
  if sc_same_tree "$F_a" "$F_seed"; then sc_note "ok   $4: with the proxy quiet again the two folders are equal"
  else
    sc_fail "$4: with the proxy quiet again the two folders are equal"
    diff <(sc_tree "$F_a") <(sc_tree "$F_seed") | head -6 | sed 's/^/      /'
    sc_status_json "$F_a" | grep -o '"blocked":\[.\{0,260\}' | sed 's/^/      /'
  fi
}
# stage 1: every kind of damage; stage 2: answers that LOOK fine (200 with an empty object or an HTML page)
damage 0.5 "" "${S4_PASSES:-12}" mixed
damage 0.5 empty200,html200 "${S4_PASSES:-12}" garbage200
sc_assert_no_loss
sc_end

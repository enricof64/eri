#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# S7: the disk fills up during a download. The synced folder lives on a tiny filesystem (SYNC_CHAOS_FULLDIR, a tmpfs of
# about 1 MiB that container.sh mounts at /full); the sync state lives elsewhere. A second device puts a 3 MiB file on the server.
# Expected: the pass reports a full disk, no `.eri-part` is left behind, the files already in the folder are intact, and the
# server is unchanged.
set -u   # not -e: a scenario records failed expectations and keeps going (see lib.sh)
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
FULL="${SYNC_CHAOS_FULLDIR:-}"
[ -n "$FULL" ] && [ -d "$FULL" ] && [ -w "$FULL" ] || sc_skip "no small filesystem: set SYNC_CHAOS_FULLDIR to a writable tmpfs of about 1 MiB (container.sh does)"
sc_begin S7-disk-full
sc_server_start
sc_folder_init big
sc_write "$F_big" keep/small.txt "a small file already in the folder $RANDOM"
head -c 3145728 /dev/urandom > "$F_big/huge.bin"; touch -d '-120 seconds' "$F_big/huge.bin"; sc_ledger_forget_str ""; sha256sum < "$F_big/huge.bin" | cut -d' ' -f1 >> "$SC_LEDGER"
sc_until_synced "$F_big" || sc_fail "setup: the big file did not upload"

D="$FULL/sync-chaos-$$"; mkdir -p "$D"
trap 'rm -rf "$D"; sc_cleanup' EXIT
STATE="$SC_TMP/state-small"
"$ERI_SYNC_BIN" init --dir "$D" --url "$SRV_URL" --space docs --token-file "$SC_TMP/token" --device small --adopt --state-dir "$STATE" >/dev/null 2>&1 \
  || sc_die "init on the small filesystem failed"
printf 'keep me' > "$D/local-only.txt"; touch -d '-120 seconds' "$D/local-only.txt"
server_before="$(sc_server_count)"
ERI_SYNC_DEBUG=1 sc_once "$D" --state-dir "$STATE"; echo "$SC_OUT" | tail -4 | cut -c1-300 | sed "s/^/    debug: /"
sc_note "pass result: exit $SC_RC; $(echo "$SC_OUT" | tail -1)"
sc_check "the pass did not claim success (exit is not 0)" test "$SC_RC" -ne 0
sc_check "no .eri-part staging file is left behind" bash -c "! find '$D' -name '*.eri-part' | grep -q ."
sc_check "the local file is intact" test "$(cat "$D/local-only.txt")" = "keep me"
sc_check "the server did not lose anything" test "$(sc_server_count)" -ge "$server_before"
sc_check "the status file says the disk is full (state disk_full)" grep -Eq '"state": *"disk_full"' "$STATE/status.json"
sc_note "status.json state: $(grep -o "\"state\": *\"[a-z_]*\"" "$STATE/status.json" | head -1) message: $(grep -o "\"message\": *[^,]*" "$STATE/status.json" | head -1)"
sc_assert_no_loss
rm -rf "$D"
sc_end

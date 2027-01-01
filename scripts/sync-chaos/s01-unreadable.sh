#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# S1: a folder or a file the client cannot read must never become "deleted on the server".
#   (a) chmod 000 on a sub-folder while the folder is synced;  (b) chmod 000 on one file, then a NEW process (the hash
#   of a file that does not change is cached in a running `watch`, so only a fresh start reads it again).
# Expected: the server keeps every file; the bytes are never lost; after chmod back, the folder is quiet again with
# nothing quarantined. Needs a non-root user (root ignores permissions): S1_FILES=3000 for the big folder.
set -u   # not -e: a scenario records failed expectations and keeps going (see lib.sh)
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
[ "$(id -u)" -ne 0 ] || sc_skip "running as root: chmod 000 does not block root (use container.sh, which runs this as uid 1000)"
sc_begin S1-unreadable
N="${S1_FILES:-30}"
sc_server_start
sc_folder_init a
sc_make_files "$F_a" "$((N - N / 3))" top 1
sc_make_files "$F_a" "$((N / 3))" sub 1   # lands in sub0/
sc_until_synced "$F_a" || sc_fail "setup: the first sync did not converge"
before="$(sc_server_count)"
sc_note "setup: $before files on the server"

# (a) the sub-folder becomes unreadable
chmod 000 "$F_a/sub0"
sc_once "$F_a"; sc_once "$F_a"
sc_check "(a) the server still has all $before files (unreadable folder)" test "$(sc_server_count)" -eq "$before"
sc_check "(a) status reports the unreadable folder under blocked" bash -c "$(declare -f sc_status_json); ERI_SYNC_BIN='$ERI_SYNC_BIN'; sc_status_json '$F_a' | grep -q 'sub0'"
chmod 755 "$F_a/sub0"
sc_until_synced "$F_a" || sc_fail "(a) the folder did not return to quiet after chmod back"
sc_check "(a) still all files on the server after recovery" test "$(sc_server_count)" -eq "$before"
sc_check "(a) no file was quarantined as 'deleted on the server'" bash -c "! '$ERI_SYNC_BIN' status --dir '$F_a' 2>&1 | grep -qi 'deleted_on_server\|quarantin'"

# (b) one unreadable file, read by a fresh process
victim="$(cd "$F_a" && ls top0/ | head -1)"
chmod 000 "$F_a/top0/$victim"
touch -d '-130 seconds' "$F_a/top0/$victim" 2>/dev/null   # a changed mtime forces a re-read in any process
sc_once "$F_a"; sc_once "$F_a"
sc_check "(b) the server still has all $before files (unreadable file)" test "$(sc_server_count)" -eq "$before"
chmod 644 "$F_a/top0/$victim"
sc_until_synced "$F_a" || sc_fail "(b) the folder did not return to quiet after chmod back"
sc_check "(b) the file is still on the server after recovery" test "$(sc_server_count)" -eq "$before"
sc_check "(b) the local file is intact" test -s "$F_a/top0/$victim"
sc_assert_no_loss
sc_end

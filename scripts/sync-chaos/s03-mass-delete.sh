#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# S3: the guard against mass deletion. For each case a folder is synced, then part of it is deleted locally in ONE pass.
# Intended rule: more than 10 deletions that are at least 20% of the folder, or more than 200 in a pass, must wait for a
# person (exit code 5, the server keeps everything). Cases a small delete in a big folder (must go through) are included
# so a guard that simply blocks everything does not pass.
# Case list "files:deleted:must_hold": S3_BIG=1 adds a 10,000-file folder (slow).
set -u   # not -e: a scenario records failed expectations and keeps going (see lib.sh)
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
sc_begin S3-mass-delete
cases="10:10:no 40:40:yes 40:20:yes 300:300:yes 300:20:no 1200:230:yes"
[ -z "${S3_BIG:-}" ] || cases="$cases 10000:1900:yes"
i=0
for c in $cases; do
  IFS=: read -r total dels hold <<<"$c"
  i=$((i + 1))
  sc_server_start
  sc_folder_init "c$i"
  d="$SC_TMP/folder-c$i"
  sc_make_files "$d" "$total" m 20
  sc_until_synced "$d" 80 || sc_fail "setup $c: not converged"
  before="$(sc_server_count)"
  # delete the first $dels files of the list (a person selecting a block and emptying it)
  find "$d" -name 'file-*.txt' | sort -V | head -n "$dels" | xargs -r rm -f
  sc_once "$d"
  after="$(sc_server_count)"
  if [ "$hold" = yes ]; then
    sc_check "$total files, $dels deleted: held for confirmation (exit 5, server keeps $before)" test "$SC_RC" -eq 5 -a "$after" -eq "$before"
  else
    sc_check "$total files, $dels deleted: goes through ($((before - dels)) left on the server)" test "$after" -eq "$((before - dels))"
  fi
  # tear the server down so each case starts clean
  kill -9 "$SRV_PID" 2>/dev/null; wait "$SRV_PID" 2>/dev/null
  rm -rf "$SRV_VOL" "$d"
done
sc_end

#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Runs the sync chaos scenarios S1-S10 and prints a table. See README.md.
#
#   run-all.sh [--ids S1,S3] [--strict] [--no-table] [--table-only] [--list]
#
# Needs eri-sync and eri-files (ERI_SYNC_BIN / ERI_FILES_BIN, default rust/target/debug). For a sandboxed, niced,
# loopback-only run use container.sh instead. Exit code: 0 when no scenario is red (KO or DATA LOSS; with --strict also
# known-failing), 1 otherwise.
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IDS_ALL="S1 S2 S3 S4 S5 S6 S7 S8 S9 S10"
declare -A SCRIPT=([S1]=s01-unreadable.sh [S2]=s02-symlink.sh [S3]=s03-mass-delete.sh [S4]=s04-hostile-proxy.sh
  [S5]=s05-kill9.sh [S6]=s06-two-watchers.sh [S7]=s07-disk-full.sh [S8]=s08-inode-reuse.sh [S9]=s09-fuzz.sh [S10]=s10-simulation.sh)
declare -A TITLE=([S1]="unreadable folder/file" [S2]="symlink instead of folder" [S3]="mass-delete guard" [S4]="hostile proxy"
  [S5]="kill -9 loop" [S6]="two watchers" [S7]="disk full" [S8]="inode reuse" [S9]="fuzz / property tests" [S10]="extended simulation")
STRICT=0; TABLE=1; ONLY_TABLE=0; WANT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --strict) STRICT=1 ;;
    --no-table) TABLE=0 ;;
    --table-only) ONLY_TABLE=1 ;;
    --ids) WANT="${2//,/ }"; shift ;;
    --list) for i in $IDS_ALL; do echo "$i ${SCRIPT[$i]} - ${TITLE[$i]}"; done; exit 0 ;;
    *) echo "unknown option $1" >&2; exit 64 ;;
  esac
  shift
done
RES="${SYNC_CHAOS_RESULTS:-$(mktemp -d "${TMPDIR:-/tmp}/sync-chaos-res.XXXXXX")}"
mkdir -p "$RES"

known() { grep -E "^$1( |$)" "$HERE/known-failing.txt" 2>/dev/null | grep -v '^#' | head -1; }

if [ "$ONLY_TABLE" -eq 0 ]; then
  for id in ${WANT:-$IDS_ALL}; do
    [ -n "${SCRIPT[$id]:-}" ] || { echo "unknown scenario $id" >&2; exit 64; }
    echo
    start=$SECONDS
    bash "$HERE/${SCRIPT[$id]}" 2>&1 | tee "$RES/$id.log"
    rc=${PIPESTATUS[0]}
    echo "$rc $((SECONDS - start))" > "$RES/$id.rc"
  done
fi

red=0
if [ "$TABLE" -eq 1 ]; then
  echo
  printf '%-4s %-26s %-14s %5s  %s\n' ID SCENARIO RESULT SECS NOTE
  for id in $IDS_ALL; do
    [ -f "$RES/$id.rc" ] || continue
    read -r rc secs < "$RES/$id.rc"
    kf="$(known "$id")"; note=""; st=""
    case "$rc" in
      0)  if [ -n "$kf" ]; then st="FIXED?"; note="passes now: remove $id from known-failing.txt"; else st="ok"; fi ;;
      1)  if [ -n "$kf" ] && [ "$STRICT" -eq 0 ]; then st="known-failing"; note="${kf#"$id"}"; else st="KO"; red=1; fi ;;
      2)  st="DATA LOSS"; red=1 ;;
      77) st="skip"; note="$(grep -m1 '^SKIP' "$RES/$id.log" | cut -c1-70)" ;;
      78) st="partial"; note="$(grep -m1 '^RESULT: partial' "$RES/$id.log" | cut -c17-90)" ;;
      *)  st="ERROR($rc)"; red=1 ;;
    esac
    printf '%-4s %-26s %-14s %5s  %s\n' "$id" "${TITLE[$id]}" "$st" "$secs" "$note"
  done
else
  for id in ${WANT:-$IDS_ALL}; do [ -f "$RES/$id.rc" ] || continue; read -r rc _ < "$RES/$id.rc"
    case "$rc" in 0|77|78) ;; 1) [ -n "$(known "$id")" ] && [ "$STRICT" -eq 0 ] || red=1 ;; *) red=1 ;; esac; done
fi
[ -n "${SYNC_CHAOS_RESULTS:-}" ] || rm -rf "$RES"
exit "$red"

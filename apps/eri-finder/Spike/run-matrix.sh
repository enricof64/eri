#!/bin/bash
# SPDX-License-Identifier: MPL-2.0
# SPIKE test matrix (docs/dev/eri-files-finder.md section 7): runs on the Mac, in the login session, against the in-memory TEST domain.
# Needs ONE manual step first: System Settings > General > Login Items & Extensions > File Providers: turn on "ERI Files TEST".
# (A domain starts user-disabled; the testing-mode entitlement that skips this needs a provisioning profile.)
# Usage: run-matrix.sh <out-dir with "ERI Files TEST.app"> ; removes the domain at the end whatever happens.
set -u
OUT=${1:?dir with the built app}
APP="$OUT/ERI Files TEST.app"
EXT=org.example.erifinder.spike.provider
# `open -W` can return before the host process has written its answer ("Unable to block on application"), so poll the output file
# until it holds more than the first "process=" line (up to 20 s) instead of reading it once.
host() { local f i; f=$(mktemp); open -W --stdout "$f" --stderr "$f" -a "$APP" --args "$@" 2>/dev/null
  for i in $(seq 1 40); do [ "$(wc -l < "$f")" -ge 2 ] && break; sleep 0.5; done; sleep 0.5; cat "$f"; rm -f "$f"; }
pass=0; fail=0
ok()  { echo "PASS $1"; pass=$((pass+1)); }
bad() { echo "FAIL $1"; fail=$((fail+1)); }
check() { local name=$1; shift; if "$@" >/dev/null 2>&1; then ok "$name"; else bad "$name"; fi; }
trap 'host remove >/dev/null' EXIT

pluginkit -a "$APP/Contents/PlugIns/Provider.appex"; pluginkit -e use -i "$EXT"
host add | tee /dev/stderr | grep -q "add -> ok" && ok "register domain" || { bad "register domain"; exit 1; }
D=$(host url | sed -n 's/^url=\(.*\) err=.*/\1/p')
[ -n "$D" ] && [ -d "$D" ] || { bad "root folder exists ($D)"; exit 1; }
# the domain must be enabled by the person: wait up to 60 s for the folder to answer
for i in $(seq 1 30); do perl -e 'alarm 4; exec @ARGV' ls "$D" >/dev/null 2>&1 && break; sleep 2; done
perl -e 'alarm 4; exec @ARGV' ls "$D" >/dev/null 2>&1 || { bad "enumeration (is the extension turned on in System Settings?)"; exit 1; }
ok "enumeration"
check "root lists Notes.txt, Recipes, large.bin" bash -c "ls '$D' | grep -q Notes.txt && ls '$D' | grep -q Recipes && ls '$D' | grep -q large.bin"
check "subfolder lists soup.txt" test -e "$D/Recipes/soup.txt"
check "materialise on open (cat Notes.txt)" bash -c "[ \"\$(cat '$D/Notes.txt')\" = 'hello notes' ]"
check "large file (40 MB) arrives whole" bash -c "[ \$(wc -c < '$D/large.bin') -eq 41943040 ]"
echo "created from the shell" > "$D/new.txt"; sleep 3
check "create a file (stays readable)" bash -c "[ \"\$(cat '$D/new.txt')\" = 'created from the shell' ]"
mv "$D/new.txt" "$D/renamed.txt"; sleep 3
check "rename" bash -c "[ -e '$D/renamed.txt' ] && [ ! -e '$D/new.txt' ]"
echo "second line" >> "$D/renamed.txt"; sleep 3
check "modify content" bash -c "grep -q 'second line' '$D/renamed.txt'"
mkdir "$D/Made" && mv "$D/renamed.txt" "$D/Made/"; sleep 3
check "mkdir + move into it" test -e "$D/Made/renamed.txt"
rm "$D/Made/renamed.txt"; sleep 3
check "delete" bash -c "[ ! -e '$D/Made/renamed.txt' ]"
echo "pass=$pass fail=$fail"
[ "$fail" -eq 0 ]

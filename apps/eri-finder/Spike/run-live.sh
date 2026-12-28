#!/bin/bash
# SPDX-License-Identifier: MPL-2.0
# Live matrix (docs/dev/eri-files-finder.md section 11): the ONLINE half, against a TEST server of ERI Files, from the Mac's login session.
# Needs: the domain registered AND turned on (System Settings > File Providers), a test server reachable at $SERVER (a tunnel to
# 127.0.0.1 keeps App Transport Security quiet), the settings file used by the extension in $CFG (it holds the token: never printed here),
# and the seeded files: Notes.txt ("meeting notes v1"), Recipes/draft.txt ("draft one"), big.bin (300 MiB, $BIG_SHA = first 16 hex of its
# sha256). The OFFLINE half needs someone to cut and restore the network between steps: see the document.
# Usage: SERVER=http://127.0.0.1:18795 CFG=~/x/config.json BIG_SHA=... run-live.sh <domain folder>
set -u
D=${1:?domain folder}; SERVER=${SERVER:?}; CFG=${CFG:?}; BIG_SHA=${BIG_SHA:-}
SPACE=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["space"])' "$CFG")
api() { local m=$1 p=$2; shift 2; curl -s -m 30 -X "$m" -H "Authorization: Bearer $(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["token"])' "$CFG")" "$@" "$SERVER/v1/files/$SPACE$p"; }
guard() { perl -e 'alarm shift; exec @ARGV' "$@"; }          # no read in this script may hang forever
waitfor() { local n=$1; shift; for i in $(seq 1 "$n"); do "$@" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
pass=0; fail=0
ok()  { echo "PASS $1"; pass=$((pass+1)); }
bad() { echo "FAIL $1"; fail=$((fail+1)); }
check() { local name=$1; shift; if "$@" >/dev/null 2>&1; then ok "$name"; else bad "$name"; fi; }
srv_text() { api GET "/content" -G --data-urlencode "path=$1"; }     # the server's bytes of a path

# the listing is whatever the system enumerated last: the seeded server files must have shown up (the watcher signals within seconds)
waitfor 60 bash -c "[ -e '$D/Notes.txt' ] && [ -e '$D/big.bin' ] && [ -e '$D/Recipes' ]"
check "list root (Notes.txt, Recipes, big.bin)" bash -c "guard() { perl -e 'alarm shift; exec @ARGV' \"\$@\"; }; guard 30 ls '$D' | grep -q Notes.txt && guard 30 ls '$D' | grep -q Recipes && guard 30 ls '$D' | grep -q big.bin"
check "materialise on open (Notes.txt)" bash -c "[ \"\$(perl -e 'alarm 30; exec @ARGV' cat '$D/Notes.txt')\" = 'meeting notes v1' ]"
if [ -n "$BIG_SHA" ]; then
  t0=$(date +%s); got=$(guard 300 shasum -a 256 "$D/big.bin" | cut -c1-16); t1=$(date +%s)
  [ "$got" = "$BIG_SHA" ] && ok "large file (300 MiB) arrives whole, checksum equal, $((t1-t0)) s" || bad "large file checksum ($got)"
fi
# Finder -> server
echo "second line from the Mac" >> "$D/Notes.txt"
check "edit in Finder reaches the server" waitfor 40 bash -c "[ \"\$($(declare -f api srv_text); SERVER='$SERVER' CFG='$CFG' SPACE='$SPACE'; srv_text Notes.txt)\" = \"\$(printf 'meeting notes v1\nsecond line from the Mac\n')\" ]"
echo "new file from the Mac" > "$D/created-in-finder.txt"
check "new file in Finder reaches the server" waitfor 40 bash -c "$(declare -f api); SERVER='$SERVER' CFG='$CFG' SPACE='$SPACE'; api GET /content -G --data-urlencode path=created-in-finder.txt | grep -q 'new file from the Mac'"
mkdir "$D/Made-in-finder" && echo inside > "$D/Made-in-finder/a.txt"
check "folder and file inside reach the server" waitfor 40 bash -c "$(declare -f api); SERVER='$SERVER' CFG='$CFG' SPACE='$SPACE'; api GET /content -G --data-urlencode path=Made-in-finder/a.txt | grep -q inside"
mv "$D/created-in-finder.txt" "$D/renamed-in-finder.txt"
check "rename in Finder reaches the server" waitfor 40 bash -c "$(declare -f api); SERVER='$SERVER' CFG='$CFG' SPACE='$SPACE'; api GET /content -G --data-urlencode path=renamed-in-finder.txt | grep -q 'new file from the Mac'"
mv "$D/renamed-in-finder.txt" "$D/Made-in-finder/"
check "move into a folder reaches the server" waitfor 40 bash -c "$(declare -f api); SERVER='$SERVER' CFG='$CFG' SPACE='$SPACE'; api GET /content -G --data-urlencode path=Made-in-finder/renamed-in-finder.txt | grep -q 'new file from the Mac'"
rm "$D/Made-in-finder/renamed-in-finder.txt"
check "delete in Finder reaches the server" waitfor 40 bash -c "$(declare -f api); SERVER='$SERVER' CFG='$CFG' SPACE='$SPACE'; ! api GET /content -G --data-urlencode path=Made-in-finder/renamed-in-finder.txt | grep -q 'new file from the Mac'"
# server -> Finder (the extension polls the server every 5 s and signals the working set)
api PUT "/content?path=from-server.txt" -H 'If-None-Match: *' --data-binary 'written on the server' >/dev/null
check "new file on the server shows in Finder (<= 40 s)" waitfor 40 bash -c "[ -e '$D/from-server.txt' ]"
check "and its content opens" bash -c "[ \"\$(perl -e 'alarm 30; exec @ARGV' cat '$D/from-server.txt')\" = 'written on the server' ]"
etag=$(api GET "/items/$(api GET /tree -G --data-urlencode limit=500 | python3 -c 'import json,sys;print([i["id"] for i in json.load(sys.stdin)["items"] if i["name"]=="from-server.txt"][0])')" | python3 -c 'import json,sys;print(json.load(sys.stdin)["etag"])')
api PUT "/content?path=from-server.txt" -H "If-Match: \"$etag\"" --data-binary 'edited on the server' >/dev/null
check "an edit on the server reaches the downloaded file (<= 40 s)" waitfor 40 bash -c "[ \"\$(perl -e 'alarm 20; exec @ARGV' cat '$D/from-server.txt')\" = 'edited on the server' ]"
echo "pass=$pass fail=$fail"
[ "$fail" -eq 0 ]

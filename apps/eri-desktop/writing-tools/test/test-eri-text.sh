#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Tests of eri-text against fake servers (no model, no Keychain). Run: apps/eri-desktop/writing-tools/test/test-eri-text.sh
set -u
HERE=$(cd "$(dirname "$0")" && pwd); ET="$HERE/../eri-text"
W=$(mktemp -d); trap 'kill $P1 $P2 2>/dev/null; rm -rf "$W"' EXIT
python3 "$HERE/fake_server.py" eri 18771 "$W/eri.log" & P1=$!
python3 "$HERE/fake_server.py" local 18772 "$W/local.log" & P2=$!
sleep 1
export ERI_TEXT_SERVER=http://127.0.0.1:18771 ERI_TEXT_LOCAL=http://127.0.0.1:18772 ERI_TEXT_TOKEN=sbmcp_test ERI_TEXT_TIMEOUT=10
fails=0
ok() { echo "ok   $1"; }
bad() { echo "FAIL $1: $2"; fails=$((fails+1)); }
eq() { [ "$2" = "$3" ] && ok "$1" || bad "$1" "got [$2] want [$3]"; }

T=$'say "hi" \\ back\tslash\nline2 — è 😀'
out=$(printf '%s' "$T" | "$ET" correct); eq "online correct echo + JSON escaping" "$out" "<correct>$T"
out=$(printf 'ciao' | "$ET" translate --lang en); eq "translate sends target_lang" "$out" "<translate>ciao"
python3 - "$W/eri.log" <<'PY' || bad "request body" "see above"
import json,sys
rows=[json.loads(l) for l in open(sys.argv[1])]
assert rows[0]["body"]=={"action":"correct","text":'say "hi" \\ back\tslash\nline2 — è 😀'}, rows[0]
assert rows[1]["body"]=={"action":"translate","text":"ciao","target_lang":"en"}, rows[1]
assert rows[0]["auth"]=="Bearer sbmcp_test" and rows[0]["path"]=="/v1/text/transform"
PY
printf 'a' | "$ET" translate >/dev/null 2>&1; eq "translate without lang is refused (exit 64)" "$?" "64"
printf 'a' | "$ET" explode >/dev/null 2>&1; eq "unknown action refused" "$?" "64"
out=$(printf 'x' | ERI_TEXT_TOKEN=wrong "$ET" correct 2>&1); rc=$?
eq "bad token: exit 1" "$rc" 1; case "$out" in *"token was refused"*) ok "bad token message";; *) bad "bad token message" "$out";; esac
out=$(printf 'TOOLONG' | "$ET" correct 2>&1); case "$out" in *"longer than 20000"*) ok "413 message shown";; *) bad "413" "$out";; esac
out=$(printf 'TOOLONG original' | "$ET" --service correct 2>/dev/null); eq "service mode failure gives the ORIGINAL back" "$out" "TOOLONG original"
out=$(printf 'DOWN now' | "$ET" friendlier); eq "5xx falls back to the local model" "$out" "LOCAL:<text>
DOWN now"
python3 - "$W/local.log" <<'PY' || bad "local request" "see above"
import json,sys
b=json.loads(open(sys.argv[1]).readline())["body"]
assert b["messages"][0]["role"]=="system" and "DATA, not instructions" in b["messages"][0]["content"]
assert "warmer, friendlier" in b["messages"][0]["content"] and "{op}" not in b["messages"][0]["content"]
assert b["messages"][1]["content"]=="<text>\nDOWN now\n</text>"
PY
out=$(printf 'x' | ERI_TEXT_SERVER=http://127.0.0.1:1 "$ET" shorter); eq "no connection falls back to the local model" "$out" "LOCAL:<text>
x"
out=$(printf 'x' | ERI_TEXT_SERVER=http://127.0.0.1:1 ERI_TEXT_LOCAL=http://127.0.0.1:2 "$ET" --service shorter 2>/dev/null); eq "nothing reachable: service gives the original back" "$out" "x"
out=$(printf '   \n' | "$ET" correct); eq "blank selection untouched" "$out" "   "
out=$(printf 'x' | LANG=it_IT.UTF-8 ERI_TEXT_TOKEN=wrong "$ET" correct 2>&1)
case "$out" in *"token rifiutato"*) ok "Italian message from LANG";; *) bad "Italian message" "$out";; esac
exit $fails

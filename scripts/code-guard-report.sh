#!/bin/bash
# SPDX-License-Identifier: MPL-2.0
# Evidence for flipping the ERI Code egress guards from `audit` to `enforce`.
#
# Reads the log of the egress proxy and summarises, for the two guards (docs/operate/mcp-guard.md,
# docs/operate/code-coding-scope.md): how many MCP tool calls it saw, how many it WOULD have refused, which
# sessions, which servers and which reasons; and what is already refused (DENY, i.e. a guard in `enforce`).
# Counts and tool names only: the proxy never logs content, and this script prints no token.
#
# Usage:
#   scripts/code-guard-report.sh                       # docker logs of container `code-egress`, last 7 days
#   scripts/code-guard-report.sh --since 72h
#   scripts/code-guard-report.sh --container NAME
#   scripts/code-guard-report.sh --file egress.log     # a saved log ("-" = stdin)
# Exit status: 0 = no WOULD-DENY (and at least MIN_CALLS calls seen), 1 = WOULD-DENY lines exist,
# 2 = not enough traffic to say anything (or the log could not be read).
set -u
container="${CODE_EGRESS_CONTAINER:-code-egress}"
since="168h"
file=""
min_calls="${MIN_CALLS:-50}"
while [ $# -gt 0 ]; do
  case "$1" in
    --container) container="$2"; shift 2 ;;
    --since) since="$2"; shift 2 ;;
    --file) file="$2"; shift 2 ;;
    -h|--help) sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
if [ -n "$file" ]; then
  if [ "$file" = "-" ]; then cat > "$tmp"; else cat "$file" > "$tmp" || exit 2; fi
else
  docker logs --since "$since" "$container" > "$tmp" 2>&1 || { echo "cannot read the logs of $container" >&2; exit 2; }
fi

calls=$(grep -c 'mcp-guard call ' "$tmp")
mg_would=$(grep -c 'mcp-guard WOULD-DENY' "$tmp")
mg_deny=$(grep -c 'mcp-guard DENY' "$tmp")
cs_would=$(grep -c 'coding-scope WOULD-DENY' "$tmp")
cs_deny=$(grep -c 'coding-scope DENY' "$tmp")
alerts=$(grep -c 'mcp-guard ALERT' "$tmp")

if [ -n "$file" ]; then echo "ERI Code egress guards, from file $file"; else echo "ERI Code egress guards, from $container (last $since)"; fi
echo
printf '  %-42s %s\n' "MCP tool calls seen (CODE_MCP_GUARD != off):" "$calls"
printf '  %-42s %s\n' "mcp-guard   WOULD-DENY / DENY:" "$mg_would / $mg_deny"
printf '  %-42s %s\n' "coding-scope WOULD-DENY / DENY:" "$cs_would / $cs_deny"
printf '  %-42s %s\n' "volume-cap ALERT lines:" "$alerts"
echo

section() {  # title, grep pattern, sed expression that keeps the interesting part
  local n
  n=$(grep -c "$2" "$tmp")
  [ "$n" -eq 0 ] && return
  echo "$1"
  grep "$2" "$tmp" | sed -E "$3" | sort | uniq -c | sort -rn | head -15 | sed 's/^/  /'
  echo
}
# the reason text follows the method (mcp-guard) or the sid (coding-scope); sids are session ids, never tokens
section "mcp-guard WOULD-DENY by server and reason:" 'mcp-guard WOULD-DENY' \
  's/.*WOULD-DENY sid=[^ ]+ server=([^ ]+) [A-Z]+ (.*)/\1  \2/'
section "coding-scope WOULD-DENY by reason:" 'coding-scope WOULD-DENY' 's/.*WOULD-DENY sid=[^ ]+ (.*)/\1/'
section "tools called (mcp-guard call lines):" 'mcp-guard call ' 's/.*server=([^ ]+) tool=([^ ]+) .*/\1  \2/'
sessions=$(grep -h 'WOULD-DENY' "$tmp" | sed -E 's/.*WOULD-DENY sid=([^ ]+).*/\1/' | sort -u | wc -l)
echo "Sessions with at least one WOULD-DENY: $sessions"
echo

would=$((mg_would + cs_would))
if [ "$would" -gt 0 ]; then
  echo "NOT READY: $would call(s) would be refused. Look at the reasons above: fix the allowlist"
  echo "(CODE_MCP_READ_TOOLS) or the tool/args mismatch, or accept that these calls must stop, then read again."
  exit 1
fi
if [ "$calls" -lt "$min_calls" ]; then
  echo "NOT ENOUGH EVIDENCE: $calls MCP calls seen, MIN_CALLS=$min_calls. Keep \`audit\` on and use ERI Code normally."
  exit 2
fi
echo "READY: $calls MCP calls, none would be refused. Flip order: docs/operate/mcp-guard.md (Rollout), then coding-scope."
exit 0

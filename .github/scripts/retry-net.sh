#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Runs a command; if it fails AND its output shows a transient network/registry
# error, runs it ONE more time (after RETRY_NET_SLEEP seconds, default 15). Any
# other failure is returned at once: a real error is never retried.
#   retry-net.sh <command...>
set -uo pipefail
PATTERN='Could not (resolve|GET|HEAD)|UnknownHostException|Temporary failure in name resolution|Connection (reset|refused|timed out)|Read timed out|TLS handshake timeout|i/o timeout|toomanyrequests|50[23] (Bad Gateway|Service Unavailable)|ETIMEDOUT|ECONNRESET|EAI_AGAIN|curl: \([0-9]+\)|HTTP error 5[0-9][0-9]|read timeout|Failed to connect|early EOF'
LOG=$(mktemp "${RUNNER_TEMP:-/tmp}/retry-net.XXXXXX")
trap 'rm -f "$LOG"' EXIT
"$@" 2>&1 | tee "$LOG"; rc=${PIPESTATUS[0]}
[ "$rc" -eq 0 ] && exit 0
if grep -qE "$PATTERN" "$LOG"; then
  echo "::warning::Transient network error, retrying once: $*"
  sleep "${RETRY_NET_SLEEP:-15}"
  "$@"; exit $?
fi
exit "$rc"

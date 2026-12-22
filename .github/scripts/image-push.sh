#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# ──────────────────────────────────────────────────────────────────────────────
# image-push.sh TAG... — push the tags of ONE already-built image to GHCR and
# print the manifest digest the registry holds (stdout, last line).
#
# GHCR sometimes answers `unknown blob` (or 429/5xx) to a push of a perfectly
# good image; it has failed whole PR runs. A push is idempotent (same image,
# --provenance=false: same manifest, same digest), so a transient refusal is
# retried — the push only, never the build — with a growing pause. A refusal
# that retrying cannot fix (denied, unauthorized, invalid name) fails at once.
#
# Exit 0 = pushed, digest on stdout. Exit 1 = failed; the last stderr line is
# `push failed: <reason> (retried N times)` (images-build.sh shows it in the summary).
# Environment: PUSH_RETRIED_BASE (retries already made by the caller, only for the message), PUSH_ATTEMPTS (default 4 = 3 retries), PUSH_RETRY_SLEEP (seconds
# before the first retry, default 10, doubled each time).
# ──────────────────────────────────────────────────────────────────────────────
set -uo pipefail
[ $# -gt 0 ] || { echo "usage: image-push.sh TAG..." >&2; exit 2; }
ATTEMPTS="${PUSH_ATTEMPTS:-4}"; PAUSE="${PUSH_RETRY_SLEEP:-10}"
TRANSIENT='unknown blob|blob upload unknown|toomanyrequests|(^|[^0-9])(429|50[0-9])([^0-9]|$)|Bad Gateway|Service Unavailable|Gateway Time-?out|EOF|Connection (reset|refused|timed out)|connection reset|i/o timeout|TLS handshake timeout|Temporary failure|timeout'
FATAL='denied|unauthorized|name invalid|requested access to the resource is denied'
OUT="$(mktemp)"; trap 'rm -f "$OUT"' EXIT

reason_of() {
  grep -oiE 'unknown blob|blob upload unknown|toomanyrequests|too many requests|denied|unauthorized|name invalid|(^|[^0-9])50[0-9]([^0-9]|$)|Bad Gateway|Service Unavailable|EOF|connection reset|i/o timeout|timeout' "$OUT" | head -1 | tr -d '\n' | sed 's/^[^0-9A-Za-z]*//; s/[^0-9A-Za-z]*$//'
}

why() { local r; r="$(reason_of)"; [ -n "$r" ] || r="$(grep -v '^$' "$OUT" | tail -1 | cut -c1-80)"; echo "${r:-error}"; }

push_all() {
  local t
  for t in "$@"; do
    echo "push $t" >&2
    docker push -q "$t" > /dev/null 2> "$OUT" || { cat "$OUT" >&2; return 1; }
  done
}

for ((try = 1; try <= ATTEMPTS; try++)); do
  if push_all "$@"; then
    dig="$(docker buildx imagetools inspect "$1" --format '{{json .Manifest}}' 2> "$OUT" | jq -r '.digest // empty')"
    if [ -n "$dig" ]; then echo "$dig"; exit 0; fi
    cat "$OUT" >&2; echo "no digest for $1" > "$OUT"
  fi
  retried=$((try - 1 + ${PUSH_RETRIED_BASE:-0}))
  if grep -qiE "$FATAL" "$OUT" && ! grep -qiE 'unknown blob' "$OUT"; then
    echo "push failed: $(why) (not retried)" >&2; exit 1
  fi
  if [ "$try" -lt "$ATTEMPTS" ] && grep -qiE "$TRANSIENT|no digest" "$OUT"; then
    echo "::warning::push of $1 refused ($(why)), retry $try of $((ATTEMPTS - 1)) in ${PAUSE}s" >&2
    sleep "$PAUSE"; PAUSE=$((PAUSE * 2)); continue
  fi
  echo "push failed: $(why) (retried $retried times)" >&2; exit 1
done

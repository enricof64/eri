#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Launches a brain-assist job from the HOST's cron (P9 §4.4). To be wrapped in hc-run:
#   hc-run "Brain Assist Compleanni" bash /path/to/brain-assist/run-job.sh compleanni
#
# - the service token lives in a file (600) outside the repo, NEVER in the cron line;
# - the token reaches curl on stdin (`-K -`), never as an argument: a command line is
#   readable by every process on the host with `ps`;
# - HTTP != 200 (status undelivered/error) => exit 22 and the job's `detail` on
#   stderr (the why, e.g. «push: device token revoked...»), not just
#   «curl: (22) 502»: it is the text that ends up in the alert => hc-run reports a fail;
# - optional JSON body as second argument, e.g. '{"mode":"now"}'.
set -u
JOB="${1:?usage: run-job.sh <name> [json]}"
# The name ends up in a URL path: a job name only, never `../x` or `a?b`.
case "$JOB" in *[!a-z0-9_-]*|"") echo "run-job: not a valid job name: '$JOB'" >&2; exit 2 ;; esac
BODY="${2:-{\}}"
# Default: brain-assist on the host's own published port, token next to this
# script (no IP/path of a specific server).
BASE="${BRAIN_ASSIST_URL:-http://localhost:8790}"
TOKEN_FILE="${INTERNAL_TOKEN_FILE:-$(cd "$(dirname "$0")" && pwd)/internal-token}"
[ -r "$TOKEN_FILE" ] || { echo "run-job: token missing ($TOKEN_FILE)" >&2; exit 2; }
# The file must be the owner's alone (600/400): it says so, it does not fix it.
case "$(ls -ld "$TOKEN_FILE" 2>/dev/null | cut -c5-10)" in
  ------) ;;
  *) echo "run-job: WARNING $TOKEN_FILE is readable by other users: chmod 600" >&2 ;;
esac
TOKEN="$(tr -d '\r\n' < "$TOKEN_FILE")"
case "$TOKEN" in *[!A-Za-z0-9._~+/=-]*|"") echo "run-job: the token in $TOKEN_FILE is empty or has characters that are not allowed" >&2; exit 2 ;; esac
out=$(printf 'header = "Authorization: Bearer %s"\n' "$TOKEN" | curl -sS --max-time 240 -w '\n%{http_code}' \
  -X POST "$BASE/v1/internal/jobs/$JOB" -K - -H 'Content-Type: application/json' \
  --data "$BODY") || exit $?
TOKEN=""
code=${out##*$'\n'}
body=${out%$'\n'*}
if [ "$code" = 200 ]; then
  printf '%s\n' "$body"
  exit 0
fi
detail=$(printf '%s' "$body" | sed -n 's/.*"detail":"\([^"]*\)".*/\1/p')
echo "job $JOB: HTTP $code: ${detail:-${body:0:300}}" >&2
exit 22

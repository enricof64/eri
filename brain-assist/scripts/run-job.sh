#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Lancia un job di brain-assist dal cron dell'HOST (P9 §4.4). Da avvolgere in hc-run:
#   hc-run "Brain Assist Compleanni" bash /path/to/brain-assist/run-job.sh compleanni
#
# - il token di servizio sta in un file (600) fuori dal repo, MAI nella riga di cron;
# - HTTP != 200 (status undelivered/error) => exit 22 e su stderr il `detail` del
#   job (il perche', es. «push: token del dispositivo revocato...»), non solo
#   «curl: (22) 502»: e' il testo che arriva nell'avviso => hc-run segnala fail;
# - corpo JSON facoltativo come secondo argomento, es. '{"mode":"now"}'.
set -u
JOB="${1:?uso: run-job.sh <nome> [json]}"
BODY="${2:-{\}}"
# Default: brain-assist sulla porta pubblicata dell'host stesso, token accanto
# a questo script (nessun IP/percorso di un server preciso).
BASE="${BRAIN_ASSIST_URL:-http://localhost:8790}"
TOKEN_FILE="${INTERNAL_TOKEN_FILE:-$(cd "$(dirname "$0")" && pwd)/internal-token}"
[ -r "$TOKEN_FILE" ] || { echo "run-job: token mancante ($TOKEN_FILE)" >&2; exit 2; }
out=$(curl -sS --max-time 240 -w '\n%{http_code}' -X POST "$BASE/v1/internal/jobs/$JOB" \
  -H "Authorization: Bearer $(cat "$TOKEN_FILE")" -H 'Content-Type: application/json' \
  --data "$BODY") || exit $?
code=${out##*$'\n'}
body=${out%$'\n'*}
if [ "$code" = 200 ]; then
  printf '%s\n' "$body"
  exit 0
fi
detail=$(printf '%s' "$body" | sed -n 's/.*"detail":"\([^"]*\)".*/\1/p')
echo "job $JOB: HTTP $code: ${detail:-${body:0:300}}" >&2
exit 22

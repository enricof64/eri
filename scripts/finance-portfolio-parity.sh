#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Daily native-portfolio parity run that feeds the probation (docs/operate/finance-portfolio.md, "Operating the probation").
#
#   finance-portfolio-parity.sh PERSON BOUNDARY_YYYY-MM-DD WEALTHFOLIO_ACCOUNT_ID [WEALTHFOLIO_ACCOUNT_ID ...]
#
# Runs `finance_agent.native.portfolio.parity --record` inside the finance container (a dry run: it only reads, and appends one line
# per day to the probation file). Only the headline and the probation line reach the log: the differences themselves carry amounts,
# so they are never printed here (read them with the command of the docs, by hand).
# Exit: 0 clean, 1 a blocking difference (the streak resets), 2 refused (flag off, no file, nothing compared), 3 bad usage.
# Cron has a minimal PATH: absolute paths below. Example crontab line (one per person), after the prices job:
#   47 6 * * *  /usr/bin/flock -n /tmp/finance-parity.lock /bin/bash /path/to/scripts/finance-portfolio-parity.sh alice 2026-01-01 acc-1 acc-2
set -u
CONTAINER="${FINANCE_CONTAINER:-second_brain-finance-agent-1}"
PY="${FINANCE_PYTHON:-/usr/local/bin/python3}"
[ "$#" -ge 3 ] || { echo "usage: $0 PERSON BOUNDARY ACCOUNT [ACCOUNT ...]" >&2; exit 3; }
person="$1"; boundary="$2"; shift 2
args=()
for a in "$@"; do args+=(--account "$a"); done
out="$(/usr/bin/docker exec "$CONTAINER" "$PY" -m finance_agent.native.portfolio.parity \
        --person "$person" --boundary "$boundary" "${args[@]}" --record 2>&1)"
rc=$?
printf '%s\n' "$out" | grep -E '^(parity |probation:|refused:|nothing could be compared)' | sed "s/^/$(date +%F) /"
exit "$rc"

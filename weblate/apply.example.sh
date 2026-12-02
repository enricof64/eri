#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# EXAMPLE, not run by CI and not executable on purpose. Creates the Weblate
# components of weblate/components.example.json through the REST API.
#
#   export WEBLATE_URL=https://hosted.weblate.org
#   export WEBLATE_TOKEN=...            # personal API token, never commit it
#   bash weblate/apply.example.sh
#
# Equivalent with the official client (wlc), one component at a time:
#   pip install wlc
#   wlc --url "$WEBLATE_URL/api/" --key "$WEBLATE_TOKEN" list-components
# (wlc reads and updates translations; component creation is the API call below.)
set -euo pipefail

: "${WEBLATE_URL:?set WEBLATE_URL}"
: "${WEBLATE_TOKEN:?set WEBLATE_TOKEN}"
cfg="$(dirname "$0")/components.example.json"
project="$(jq -r .project "$cfg")"

jq -c --argjson d "$(jq .defaults "$cfg")" '.components[] | $d + (del(.["$comment"]))' "$cfg" |
while read -r payload; do
  slug="$(jq -r .slug <<<"$payload")"
  echo "creating component $project/$slug"
  # the token goes to curl on stdin (`-K -`), not as an argument that `ps` shows to every user
  printf 'header = "Authorization: Token %s"\n' "$WEBLATE_TOKEN" | \
    curl -fsS -X POST "$WEBLATE_URL/api/projects/$project/components/" -K - \
    -H "Content-Type: application/json" \
    -d "$payload" >/dev/null
done

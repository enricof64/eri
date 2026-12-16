#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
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

api() { # the token goes to curl on stdin (`-K -`), not as an argument that `ps` shows to every user
  printf 'header = "Authorization: Token %s"\n' "$WEBLATE_TOKEN" | \
    curl -fsS -K - -H "Content-Type: application/json" "$@"
}

# Categories: one URL per path ("Android/Chat" -> category "Android" > "Chat").
declare -A cat_url
category_url() { # $1 = JSON array of display names, outermost first
  local path slug parent="null" name key="" url
  for name in $(jq -r '.[] | gsub(" "; "_")' <<<"$1"); do
    name="${name//_/ }"
    slug="$(tr '[:upper:] ' '[:lower:]-' <<<"$name")"
    key="$key/$slug"
    if [[ -z "${cat_url[$key]:-}" ]]; then
      url="$(api -X POST "$WEBLATE_URL/api/categories/" -d "$(jq -n --arg n "$name" --arg s "$slug" \
        --arg p "$WEBLATE_URL/api/projects/$project/" --argjson c "$parent" \
        '{name:$n,slug:$s,project:$p,category:$c}')" | jq -r .url)"
      cat_url[$key]="$url"
    fi
    parent="\"${cat_url[$key]}\""
  done
  echo "${cat_url[$key]}"
}

create() { # $1 = payload; a "category" list is turned into the category URL
  local payload="$1" slug cat
  slug="$(jq -r .slug <<<"$payload")"
  cat="$(jq -c '.category // empty' <<<"$payload")"
  if [[ -n "$cat" ]]; then
    payload="$(jq -c --arg u "$(category_url "$cat")" '.category = $u' <<<"$payload")"
  fi
  echo "creating component $project/$slug"
  api -X POST "$WEBLATE_URL/api/projects/$project/components/" -d "$payload" >/dev/null
}

# web and errors carry the repository; the app components share it (repo=weblate://eri/web)
while read -r payload; do create "$payload"; done < <(
  jq -c --argjson d "$(jq .defaults "$cfg")" '.components[] | $d + (del(.["$comment"]))' "$cfg")
while read -r payload; do create "$payload"; done < <(
  jq -c --argjson d "$(jq .app_defaults "$cfg")" '.app_components[] | $d + (del(.["$comment"]))' "$cfg")

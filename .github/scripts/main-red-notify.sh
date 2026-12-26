#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Tells the owner that main is red (or green again). Used by main-guard.yml only.
#
#   main-red-notify.sh red   "<what failed>" "<run url>"
#   main-red-notify.sh green "<what passed>" "<run url>"
#
# Env: GH_TOKEN (needs issues: write), GITHUB_REPOSITORY, GITHUB_SHA,
#      MAIN_GUARD_NOTIFY_URL (optional secret: an ntfy-style endpoint; plain-text
#      POST. Unset = no push, only the issue. The value is never printed).
#
# One open issue labelled `main-red` at a time: a second red run adds a comment, the
# next green run comments and closes it. REST only.
set -uo pipefail
state=${1:?red|green}; what=${2:-main guard}; url=${3:-}
repo=${GITHUB_REPOSITORY:?}; short=${GITHUB_SHA:0:7}
label=main-red

gh api -X POST "repos/$repo/labels" -f name="$label" -f color=B60205 \
  -f description="main does not build or its post-merge guard is red" >/dev/null 2>&1 || true

num=$(gh api "repos/$repo/issues?state=open&labels=$label&per_page=1" --jq '.[0].number // empty' 2>/dev/null || true)

if [ "$state" = red ]; then
  body="**main is red** at \`$short\`: $what.

Run: $url

The last merge probably combined two PRs that were each green alone (a semantic conflict). Fix forward or revert the newest merge; see docs/dev/ci.md."
  if [ -n "$num" ]; then
    gh api -X POST "repos/$repo/issues/$num/comments" -f body="$body" >/dev/null
  else
    gh api -X POST "repos/$repo/issues" -f title="main is red ($short)" -f body="$body" -f "labels[]=$label" >/dev/null
  fi
  if [ -n "${MAIN_GUARD_NOTIFY_URL:-}" ]; then
    curl -fsS -m 15 -H "Title: main is red" -H "Priority: high" -H "Tags: rotating_light" \
      -d "main is red at $short: $what" "$MAIN_GUARD_NOTIFY_URL" >/dev/null 2>&1 \
      || echo "::warning::the notification endpoint did not answer"
  fi
  echo "::error title=main is red::$what ($short)"
else
  if [ -n "$num" ]; then
    gh api -X POST "repos/$repo/issues/$num/comments" -f body="main is green again at \`$short\` ($what). Run: $url" >/dev/null
    gh api -X PATCH "repos/$repo/issues/$num" -f state=closed >/dev/null
  fi
fi
exit 0

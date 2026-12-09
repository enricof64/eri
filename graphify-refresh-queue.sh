#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Host-side consumer of the graph refresh queue (SPEC §854.14). NOT installed by the repository: the operator copies it next
# to update-graphs.sh and runs it from cron (for example every 5 minutes), or at the start of the nightly job.
#
# brain-assist writes one `<repo>.req` file per APPROVED request into GRAPH_REFRESH_QUEUE. This script reads only the repository
# name from it, checks the name against a strict pattern AND against the graphs index, then runs update-graphs.sh for that one
# repository (GRAPHIFY_ONLY). Nothing else in a request is ever used: no path, no command, no text.
#
# Settings: GRAPH_REFRESH_QUEUE (the queue directory, required), GRAPH_REFRESH_INDEX (graphs/index.json, required),
#           GRAPHIFY_UPDATE (the update script; default: update-graphs.sh beside this file).
set -u
QUEUE="${GRAPH_REFRESH_QUEUE:?GRAPH_REFRESH_QUEUE is required}"
INDEX="${GRAPH_REFRESH_INDEX:?GRAPH_REFRESH_INDEX is required}"
HERE="$(cd "$(dirname "$0")" && pwd)"
UPDATE="${GRAPHIFY_UPDATE:-$HERE/update-graphs.sh}"
[ -d "$QUEUE" ] || exit 0
exec 9>"$QUEUE/.consumer.lock"
flock -n 9 || exit 0                          # one consumer at a time
MAX_TRIES="${GRAPH_REFRESH_MAX_TRIES:-3}"       # a request that fails this many times is set aside (.rejected)
COOLDOWN="${GRAPH_REFRESH_COOLDOWN_S:-3600}"    # seconds to wait after a failure before the next try
now="$(date +%s)"
for f in "$QUEUE"/*.req; do
  [ -e "$f" ] || continue
  repo="$(basename "$f" .req)"
  if ! [[ "$repo" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$ ]]; then
    echo "graphify-refresh-queue: refusing a request with an invalid name" >&2
    mv -f "$f" "$f.rejected"; continue
  fi
  if ! python3 - "$INDEX" "$repo" <<'PY'
import json, sys
index, repo = sys.argv[1], sys.argv[2]
rows = json.load(open(index))
sys.exit(0 if any(isinstance(r, dict) and r.get("id") == repo for r in rows) else 1)
PY
  then
    echo "graphify-refresh-queue: $repo is not in the graphs index: request dropped" >&2
    mv -f "$f" "$f.rejected"; continue
  fi
  # failures so far: "<count> <epoch of the last one>" beside the request; wait out the cooldown, give up after MAX_TRIES
  fail="$QUEUE/$repo.fail"; tries=0; last=0
  [ -f "$fail" ] && read -r tries last < "$fail"
  tries="${tries:-0}"; last="${last:-0}"
  if [ "$tries" -ge "$MAX_TRIES" ]; then
    echo "graphify-refresh-queue: $repo failed $tries times: request set aside" >&2
    mv -f "$f" "$f.rejected"; rm -f "$fail"; continue
  fi
  if [ "$tries" -gt 0 ] && [ $((now - last)) -lt "$COOLDOWN" ]; then continue; fi
  # what the file was when we read it: a newer approval may replace it while the update runs, and must not be lost
  before="$(stat -c '%Y:%i:%s' "$f")"
  echo "graphify-refresh-queue: refreshing $repo"
  if GRAPHIFY_ONLY="$repo" "$UPDATE"; then
    rm -f "$fail"
    if [ "$(stat -c '%Y:%i:%s' "$f" 2>/dev/null)" = "$before" ]; then rm -f "$f"
    else echo "graphify-refresh-queue: $repo was requested again meanwhile: the new request stays" >&2; fi
  else
    rc=$?
    # exit 76 = partial (the night's budget ran out): it counts as a try too, the next run resumes after the cooldown
    echo "$((tries + 1)) $(date +%s)" > "$fail"
    echo "graphify-refresh-queue: update of $repo ended with $rc; the request stays (try $((tries + 1)) of $MAX_TRIES)" >&2
  fi
done

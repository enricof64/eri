#!/bin/bash
# SPDX-License-Identifier: MPL-2.0
# Nightly graphify update — run from the host crontab (06:00)
# graphify (pypi: graphifyy) is NOT installed on the host (RAM-rooted /root gets
# wiped on reboot, which is how the June install silently disappeared). Instead
# the extraction runs in a throwaway container from the coding MCP image, which
# ships the same graphifyy dependency the MCP server uses.
#
# Image: GRAPHIFY_IMAGE if set; otherwise the image the running coding-MCP
# container uses (GRAPHIFY_IMAGE_CONTAINERS, space-separated container names,
# default eri-mcp). The throwaway container runs as root (--user 0:0): the eri-mcp image itself is non-root, this job writes the graphs. Asking the live container is deliberate: an image
# that no container uses is removed by the first `docker image prune`, and a
# tag written by hand goes stale when the service moves to a newer one. If
# neither gives an image the job fails loudly instead of guessing.
#
# Settings (environment or SB_HOST_ENV file; see second-brain-host.env.example):
#   BRAIN_DIR                       installation folder [the folder of this script]
#   SB_IO_REMAP_FROM / SB_IO_REMAP_TO  optional path prefix swap for host-side I/O:
#                                   the job reads and writes under the TO prefix
#                                   while the container still sees the FROM paths
#                                   (e.g. a FUSE share vs the disk behind it) [empty: off]
#   SECOND_BRAIN_ENV_FILE           env file holding GRAPHIFY_LLM_KEY
#   GRAPHIFY_LLM_BASE_URL, GRAPHIFY_MODEL  LLM endpoint AS SEEN FROM THE CONTAINER and model
#                                   [LLM_BASE_URL, else host.docker.internal :8083/v1; local-nothink]
#   GRAPHIFY_*                      budgets: see docs/dev/graphify-update.md
set -e

# Host configuration (second-brain-host.env.example): plain KEY=value lines, read
# only if the file exists. A variable already set in the environment wins.
SB_HOST_ENV="${SB_HOST_ENV:-/boot/config/second-brain-host.env}"  # privacy-guard: allow
if [ -f "$SB_HOST_ENV" ]; then
    while IFS= read -r _line || [ -n "$_line" ]; do
        [[ "$_line" == *=* ]] || continue
        _k="${_line%%=*}"; _v="${_line#*=}"
        _k="${_k#"${_k%%[![:space:]]*}"}"; _k="${_k#export }"; _k="${_k%"${_k##*[![:space:]]}"}"
        [[ "$_k" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
        _v="${_v#"${_v%%[![:space:]]*}"}"; _v="${_v%"${_v##*[![:space:]]}"}"
        _v="${_v#[\"\']}"; _v="${_v%[\"\']}"
        [ -z "${!_k+x}" ] && export "$_k=$_v"
    done < "$SB_HOST_ENV"
    unset _line _k _v
fi

# Host-side I/O may go through another path than the one the container sees
# (SB_IO_REMAP_*): graphs cite the BASE paths, so inside the container the
# folder is mounted at BASE.
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
# BRAIN_DIR wins. Otherwise, when the script sits in <base>/scripts/graphify/, the base is two levels up
# (the repository layout, also mirrored on the host); a copy placed directly in <base> uses its own folder.
case "$SCRIPT_DIR" in
  */scripts/graphify) DEFAULT_BASE="$(cd "$SCRIPT_DIR/../.." && pwd)" ;;
  *) DEFAULT_BASE="$SCRIPT_DIR" ;;
esac
BASE="${BRAIN_DIR:-$DEFAULT_BASE}"
HOST_BASE="${HOST_BASE:-$BASE}"
if [ -n "${SB_IO_REMAP_FROM:-}" ] && [ -n "${SB_IO_REMAP_TO:-}" ] && [ "$HOST_BASE" = "$BASE" ] \
   && [ "${BASE#"$SB_IO_REMAP_FROM"}" != "$BASE" ]; then
  HOST_BASE="$SB_IO_REMAP_TO${BASE#"$SB_IO_REMAP_FROM"}"
fi
REPOS_DIR="$HOST_BASE/repos"

# Keep the lock for the entire container lifetime, including timeout cleanup.
STATE_DIR="${HOST_BASE:-$BASE}/graphify-state"
mkdir -p "$STATE_DIR"
exec 9>"$STATE_DIR/update.lock"
if ! flock -n 9; then
  echo "Graphify update already running; skipped."
  exit 0
fi
[ -f "$SCRIPT_DIR/graphify_guard.py" ] || { echo "Missing graphify_guard.py" >&2; exit 1; }
GRAPHIFY_RUN_ID="$(date -u +%Y%m%dT%H%M%SZ)-$$"
JOB_NAME="graphify-update-$$"
cleanup_graphify() {
  docker stop --time 10 "$JOB_NAME" >/dev/null 2>&1 || true
}
trap cleanup_graphify EXIT
trap 'exit 143' TERM
trap 'exit 130' INT
export GRAPHIFY_RUN_ID

echo "=== Graphify update start: $(date) ==="

# 1. Git pull all repos (host has git; the image doesn't)
cd "$REPOS_DIR"
for d in */; do
  repo="${d%/}"
  [ -d "$repo/.git" ] || continue
  git -C "$repo" pull --quiet --ff-only 2>/dev/null && echo "Pulled: $repo" || echo "Pull skipped: $repo"
done

# 2. Graphify extract + graph copy + global graph + index.json, inside the image
# LLM key comes from the compose .env (GRAPHIFY_LLM_KEY) — never hardcoded here.
SECOND_BRAIN_ENV_FILE="${SECOND_BRAIN_ENV_FILE:-/etc/second-brain/second_brain.env}"
GRAPHIFY_LLM_KEY=$(grep -m1 '^GRAPHIFY_LLM_KEY=' "$SECOND_BRAIN_ENV_FILE" | cut -d= -f2-)
# The image is ASKED to the live service, never written by hand: a pinned tag
# goes stale when the service moves on, and an image no container uses is
# deleted by the first prune or retention job.
if [ -n "${GRAPHIFY_IMAGE:-}" ]; then
  IMMAGINE="$GRAPHIFY_IMAGE"
else
  IMMAGINE=""
  for c in ${GRAPHIFY_IMAGE_CONTAINERS:-eri-mcp-coding eri-mcp eri-coding-mcp}; do
    IMMAGINE=$(docker inspect -f '{{.Config.Image}}' "$c" 2>/dev/null) && [ -n "$IMMAGINE" ] && break
    IMMAGINE=""
  done
  [ -n "$IMMAGINE" ] || { echo "No graphify image: set GRAPHIFY_IMAGE, or run the coding MCP container (GRAPHIFY_IMAGE_CONTAINERS)" >&2; exit 1; }
fi
echo "Graphify image: $IMMAGINE"
# Repos in repos/ may be symlinks pointing outside $BASE: without mounting the
# target too, the link is broken inside the container and graphify fails
# silently (2>/dev/null), leaving the graph stale for weeks.
LINK_MOUNTS=()
for l in "$REPOS_DIR"/*; do
  [ -L "$l" ] || continue
  t=$(readlink -f "$l")
  th="$t"
  if [ -n "${SB_IO_REMAP_FROM:-}" ] && [ -n "${SB_IO_REMAP_TO:-}" ] && [ "${t#"$SB_IO_REMAP_FROM"}" != "$t" ]; then
    th="$SB_IO_REMAP_TO${t#"$SB_IO_REMAP_FROM"}"   # same path in the container, I/O from the remapped one
  fi
  [ -d "$th" ] || th="$t"
  [ -d "$t" ] && LINK_MOUNTS+=(-v "$th":"$t")
done
# timeout alone only stops the Docker client; EXIT cleanup also stops its container.
export OLLAMA_API_KEY="$GRAPHIFY_LLM_KEY"
# After this deadline the guard starts no new model call (it defers to the next
# night), so the outer timeout never kills the job halfway through a write.
JOB_SECONDS="${GRAPHIFY_JOB_SECONDS:-5400}"
export GRAPHIFY_DEADLINE=$(( $(date +%s) + JOB_SECONDS - 900 ))
timeout --foreground --signal=TERM --kill-after=15 "${JOB_SECONDS}s" \
 docker run --rm -i --user 0:0 --name "$JOB_NAME" --label eri.graphify.update=1 \
  -v "$SCRIPT_DIR/graphify_guard.py:/opt/graphify_guard.py:ro" \
  -e PYTHONHASHSEED=0 \
  -e GRAPHIFY_RUN_ID \
  -e GRAPHIFY_GUARD_STATE="$BASE/graphify-state" \
  -e GRAPHIFY_DEADLINE \
  -e GRAPHIFY_ONLY="${GRAPHIFY_ONLY:-}" \
  -e GRAPHIFY_CALL_BUDGET="${GRAPHIFY_CALL_BUDGET:-120}" \
  -e GRAPHIFY_TOKEN_BUDGET="${GRAPHIFY_TOKEN_BUDGET:-600000}" \
  -e GRAPHIFY_REPO_SECONDS="${GRAPHIFY_REPO_SECONDS:-3000}" \
  -e GRAPHIFY_REPO_CALL_SHARE="${GRAPHIFY_REPO_CALL_SHARE:-80}" \
  -e GRAPHIFY_FILE_CALL_SHARE="${GRAPHIFY_FILE_CALL_SHARE:-60}" \
  -e GRAPHIFY_STALE_DAYS="${GRAPHIFY_STALE_DAYS:-14}" \
  -e GRAPHIFY_MAX_OUTPUT_TOKENS="${GRAPHIFY_MAX_OUTPUT_TOKENS:-4096}" \
  -e GRAPHIFY_RETRY_OUTPUT_TOKENS="${GRAPHIFY_RETRY_OUTPUT_TOKENS:-8192}" \
  -e GRAPHIFY_SLICE_CHARS="${GRAPHIFY_SLICE_CHARS:-6000}" \
  -e GRAPHIFY_FAILURE_LIMIT="${GRAPHIFY_FAILURE_LIMIT:-2}" \
  -e GRAPHIFY_CONSECUTIVE_LIMIT="${GRAPHIFY_CONSECUTIVE_LIMIT:-5}" \
  -e GRAPHIFY_API_TIMEOUT="${GRAPHIFY_API_TIMEOUT:-90}" \
  --add-host=host.docker.internal:host-gateway \
  -v "$HOST_BASE":"$BASE" \
  "${LINK_MOUNTS[@]}" \
  -e OLLAMA_BASE_URL="${GRAPHIFY_LLM_BASE_URL:-${LLM_BASE_URL:-http://host.docker.internal:8083/v1}}" \
  -e OLLAMA_API_KEY \
  -e OLLAMA_MODEL="${GRAPHIFY_MODEL:-local-nothink}" \
  -e BASE="$BASE" \
  -w "$BASE/repos" \
  "$IMMAGINE" \
  bash -s <<'INNER'
set -e
REPOS_DIR="$BASE/repos"
GRAPHS_DIR="$BASE/graphify-graphs"
GLOBAL_DIR="$BASE/graphify-global"
cd "$REPOS_DIR"
FALLITI=""
RIUSCITI=""
PARZIALI=""
mkdir -p "$BASE/graphify-state/logs/$GRAPHIFY_RUN_ID"

# Incremental extract (only changed files)
for d in */; do
  repo="${d%/}"
  [ -d "$repo" ] || continue
  # GRAPHIFY_ONLY="repo1 repo2": for manual runs only (cron does not set it)
  [ -n "$GRAPHIFY_ONLY" ] && [[ " $GRAPHIFY_ONLY " != *" $repo "* ]] && continue
  echo "--- graphify: $repo"
  log="$BASE/graphify-state/logs/$GRAPHIFY_RUN_ID/$repo.log"
  # Preserve the actual Python exit code, not the exit code of tee/grep.
  set +e
  python3 /opt/graphify_guard.py extract "./$repo" \
    --backend ollama --update --max-concurrency 1 \
    --token-budget 1500 --no-viz --no-cluster 2>&1 | tee "$log"
  extract_status=${PIPESTATUS[0]}
  set -e
  # Exit 76 = partial (the night's budget ran out, fragments deferred or
  # suspended). Not a failure: the work done stays cached and the next night
  # resumes from there. It becomes an error only if the published graph gets
  # older than GRAPHIFY_STALE_DAYS.
  if [ "$extract_status" -eq 76 ] && ! grep -qE "all semantic chunks failed|error: path not found|save_semantic_cache:.*skipped|incremental cache checkpoint failed" "$log"; then
    echo "WARNING graphify: $repo partial, continuing next night" >&2
    PARZIALI="$PARZIALI $repo"
  elif [ "$extract_status" -ne 0 ] || grep -qE "all semantic chunks failed|error: path not found|save_semantic_cache:.*skipped|incremental cache checkpoint failed" "$log"; then
    echo "ERRORE graphify: $repo (exit $extract_status); published graph retained" >&2
    FALLITI="$FALLITI $repo"
    # Circuit breaker (75 = broken model) stops the job, rather than starting the
    # same broken model on the next repository.
    [ "$extract_status" -eq 75 ] && break
  else
    RIUSCITI="$RIUSCITI $repo"
  fi
done

# Copy updated graphs
mkdir -p "$GRAPHS_DIR" "$GLOBAL_DIR"
# cp -p: the published file keeps the date graphify wrote the graph, so the
# staleness check below measures the graph, not the copy.
for repo in $RIUSCITI $PARZIALI; do
  src="./$repo/graphify-out/graph.json"
  [ -f "$src" ] && cp -p "$src" "$GRAPHS_DIR/${repo}.json" && echo "Graph updated: $repo"
done
for repo in $PARZIALI; do
  f="$GRAPHS_DIR/${repo}.json"
  if [ -f "$f" ] && [ -z "$(find "$f" -mtime -"${GRAPHIFY_STALE_DAYS:-14}")" ]; then
    echo "ERROR graphify: $repo partial and graph stale for over ${GRAPHIFY_STALE_DAYS:-14} days" >&2
    FALLITI="$FALLITI $repo"
  fi
done

# Snapshot of each repo's docker-compose services for the project's
# «Architettura» view (#355): the MCP server reads the compose files from the
# clone, but a clone that is a symlink outside /repos cannot be opened from
# in there. Only names, ports and edges, never the variable values. In a
# subfolder: every *.json in the root is taken for a graph (index, global
# graph).
if [ -f /app/architecture.py ]; then
  mkdir -p "$GRAPHS_DIR/architecture"
  for d in */; do
    repo="${d%/}"
    python3 /app/architecture.py compose-snapshot "./$repo" "$GRAPHS_DIR/architecture/${repo}.compose.json" \
      || echo "Compose snapshot failed: $repo" >&2
  done
fi

# Rebuild global graph (registry is ephemeral in this container — re-add all)
for f in "$GRAPHS_DIR"/*.json; do
  [ "$f" = "$GRAPHS_DIR/index.json" ] && continue
  repo=$(basename "$f" .json)
  graphify global add "$f" "$repo" 2>/dev/null || true
done
GLOBAL_PATH=$(graphify global path 2>/dev/null)
[ -n "$GLOBAL_PATH" ] && [ -f "$GLOBAL_PATH" ] && cp "$GLOBAL_PATH" "$GLOBAL_DIR/global.json"

# Regenerate index.json — a single generator, in build-index.py.
# There used to be a verbatim copy here, with the list of repos inside
# (customers included): two sources bound to diverge, and an information
# leak in a versioned file.
GRAPHS_DIR="$GRAPHS_DIR" python3 "$SCRIPT_DIR/build-index.py"

# Visible failure: ntfy-run notifies if the script exits non-zero.
[ -z "$PARZIALI" ] || echo "WARNING: partial graph (resumes tomorrow) for:$PARZIALI"
[ -z "$FALLITI" ] || { echo "Graph NOT updated for:$FALLITI" >&2; exit 1; }
INNER

echo "=== Graphify update complete: $(date) ==="

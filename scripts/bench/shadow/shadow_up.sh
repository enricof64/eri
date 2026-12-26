#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Start / stop the shadow `essential` stack (project `eribench`) used by the rust-bench.
#   bash shadow_up.sh up [REPO]     copy the compose files from REPO (default: the checkout holding this script), write a fresh .env, start
#   bash shadow_up.sh down          stop and DELETE the shadow (volumes included)
#   bash shadow_up.sh dc <args>     run `docker compose` with exactly the same project / -f files / SB_TAG as `up`
#   bash shadow_up.sh images        print "<container> <image> <image id>" of the shadow; exit 1 if one is not at SB_TAG
# Images: every ERI image is pulled at SB_TAG = BENCH_SB_TAG (default sha-f2655f9, the first image with the whole of
# phase 0). `latest` is refused unless BENCH_SB_TAG=latest is set on purpose. The tag is exported AND rewritten into
# .env on every `up` (an old .env used to win silently: the 2026-12-21 "quiet" baseline measured `latest` of 18/12).
# Stub: the model stub answers with TCP_NODELAY (overlay docker-compose.stub-nodelay.yml), like production; the stock
# http.server stub adds ~40 ms of delayed-ACK artefact (BENCH_STUB_NAGLE=1 brings it back, only to reproduce that).
# Isolation: internal network only, no published port, named volumes of project eribench, no GPU, model stub.
set -euo pipefail
cd "$(dirname "$0")"; HERE=$PWD
REPO=${2:-$(git -C "$PWD" rev-parse --show-toplevel)}
export SB_TAG=${BENCH_SB_TAG:-sha-f2655f9}
FILES=(-f docker-compose.yml -f docker-compose.core.yml -f docker-compose.bench.yml)
[ "${BENCH_STUB_NAGLE:-0}" = 1 ] || FILES+=(-f docker-compose.stub-nodelay.yml)
DC=(docker compose -p eribench "${FILES[@]}")
case "${1:-up}" in
  up)
    # compose files of the commit the images were built from (SB_TAG=sha-<commit>), else of the checkout
    REF=${BENCH_COMPOSE_REF:-}; case "$SB_TAG" in sha-*) [ -n "$REF" ] || REF=${SB_TAG#sha-};; esac
    if [ -n "$REF" ] && git -C "$REPO" cat-file -e "$REF:docker-compose.core.yml" 2>/dev/null; then
      git -C "$REPO" show "$REF:docker-compose.yml" > docker-compose.yml; git -C "$REPO" show "$REF:docker-compose.core.yml" > docker-compose.core.yml
    else
      cp "$REPO/docker-compose.yml" "$REPO/docker-compose.core.yml" .
    fi
    if [ ! -f .env ]; then
      umask 077
      cat > .env <<EOF2
LLM_BASE_URL=http://stub:4000/v1
LLM_API_KEY=dummy
LLM_MODEL=stub
EMBED_MODEL=stub-embed
EMBED_DIMENSIONS=1024
BRAIN_DEFAULT_USER=bench
BRAIN_PRIMARY_NAME=Bench
BRAIN_PRIMARY_EMAIL=bench@example.org
TZ=Europe/Paris
POSTGRES_PASSWORD=$(openssl rand -hex 16)
BRAIN_ADMIN_TOKEN=$(openssl rand -hex 32)
BRAIN_REST_TOKEN=$(openssl rand -hex 32)
RERANK_URL=
SB_TAG=$SB_TAG
SB_RESTART_POLICY=no
SB_POSTGRES_MEM_LIMIT=2g
EOF2
      cat > brain-assist.env <<EOF2
LITELLM_BASE=http://stub:4000/v1
LITELLM_KEY=dummy
EOF2
    else
      sed -i "s/^SB_TAG=.*/SB_TAG=$SB_TAG/" .env
    fi
    nice -n 10 "${DC[@]}" up -d postgres eri-core brain-assist eri-brain-ingest stub
    # the compose has no migration service: a fresh database starts with the 29 migrations "pending" and parts of the API
    # (memories/search: HTTP 500) do not work until they are applied. Idempotent (docs/operate/upgrade.md).
    for _ in $(seq 1 60); do [ "$(docker inspect -f '{{.State.Health.Status}}' eribench-eri-core-1 2>/dev/null)" = healthy ] && break; sleep 5; done
    docker exec eribench-eri-core-1 python /app/packages/brain_core/db/migrate.py >/dev/null
    bash "$HERE/shadow_up.sh" images >/dev/null   # fails (set -e) if any container is not at SB_TAG
    ;;
  images)
    rc=0
    for c in eribench-postgres-1 eribench-eri-core-1 eribench-brain-assist-1 eribench-eri-brain-ingest-1 eribench-stub-1; do
      img=$(docker inspect -f '{{.Config.Image}} {{.Image}}' "$c")
      echo "$c $img"
      case "$c" in eribench-postgres-1|eribench-stub-1) ;; *) case "$img" in *:"$SB_TAG"\ *) ;; *) echo "NOT at $SB_TAG: $c" >&2; rc=1;; esac;; esac
    done
    # the stub's source file proves which one answered (no Nagle = stub_llm_nodelay.py)
    echo "stub-source $(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/stub/stub_llm.py"}}{{.Source}}{{end}}{{end}}' eribench-stub-1)"
    exit $rc
    ;;
  down)
    "${DC[@]}" --profile bench down -v --remove-orphans
    ;;
  dc)
    shift; "${DC[@]}" "$@"
    ;;
esac

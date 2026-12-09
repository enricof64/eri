#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Regenerates docs/assets/ui-demo.gif: a sped-up recording of the REAL web UI on a throw-away stack.
#
#   scripts/readme-demo/record.sh          # up -> record -> down (about 3 minutes)
#   scripts/readme-demo/record.sh up       # only start the stack (to develop record.py against it)
#   scripts/readme-demo/record.sh record   # only record (stack already up)
#   scripts/readme-demo/record.sh down     # remove everything it created
#
# What it needs: Docker (Linux, Compose v2), git, network access to pull the images. Nothing is installed on the host:
# the browser runs in Microsoft's Playwright image (Pillow and Playwright are pip-installed INSIDE that container).
# What it does NOT touch: any other Compose project. The stack has its own project name (DEMO_PROJECT), network and
# 127.0.0.1 ports (DEMO_PORT_BASE+...), user `alice`, e-mail alice@example.test, no real data and no real model:
# scripts/readme-demo/stub_llm.py plays a scripted model (demo-script.json), so the recording is repeatable.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
PROJECT="${DEMO_PROJECT:-eri-demorec}"
BASE="${DEMO_PORT_BASE:-28000}"
WORK="${DEMO_WORK:-/tmp/${PROJECT}-work}"
PW_IMAGE="${PW_IMAGE:-mcr.microsoft.com/playwright/python:v1.49.1-noble}"
PY_IMAGE="${PY_IMAGE:-python:3.12-slim}"
OUT="${DEMO_OUT:-$ROOT/docs/assets}"
NET="${PROJECT}_default"
export COMPOSE_PROJECT_NAME="$PROJECT"        # wins over the `name:` line of docker-compose.yml

up() {
  rm -rf "$WORK/checkout"; mkdir -p "$WORK/checkout"
  git -C "$ROOT" archive HEAD | tar -x -C "$WORK/checkout"   # a clean checkout: install.sh writes .env and secrets next to it
  docker network create --label "com.docker.compose.project=$PROJECT" --label com.docker.compose.network=default "$NET" >/dev/null
  docker run -d --name "$PROJECT-llm" --network "$NET" --network-alias fake-llm \
    -v "$HERE:/s:ro" "$PY_IMAGE" python /s/stub_llm.py /s/demo-script.json >/dev/null
  cd "$WORK/checkout"
  cp .env.essential .env
  LLM_BASE_URL=http://fake-llm:8000/v1 LLM_API_KEY=demo-key LLM_MODEL=demo-chat EMBED_MODEL=demo-embed \
  ERI_USER=alice ERI_EMAIL=alice@example.test TZ=Europe/Paris \
  SB_DASHBOARD_PORT="127.0.0.1:$((BASE + 769))" SB_BRAIN_ASSIST_PORT="127.0.0.1:$((BASE + 790))" \
  SB_HOOKS_PUBLISH="127.0.0.1:$((BASE + 791))" SB_MEM0_MCP_PORT="127.0.0.1:$((BASE + 767))" \
  SB_CODING_MCP_PORT="127.0.0.1:$((BASE + 768))" SB_API_PORT="$((BASE + 50))" \
    ./install.sh -y --pull
}

record() {
  mkdir -p "$OUT" "$WORK/frames"
  docker run --rm --network "$NET" --cpus "${DEMO_CPUS:-4}" \
    -v "$HERE:/demo:ro" -v "$WORK/frames:/frames" -v "$OUT:/out" \
    "$PW_IMAGE" sh -c 'pip install -q playwright==1.49.1 pillow==11.0.0 >/dev/null 2>&1 && python /demo/record.py http://mem0-dashboard:8769 /frames/install.log'
}

down() {
  [ -d "$WORK/checkout" ] && (cd "$WORK/checkout" && docker compose down -v --remove-orphans >/dev/null 2>&1 || true)
  docker rm -f "$PROJECT-llm" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}

case "${1:-all}" in
  up) up ;;
  record) record ;;
  down) down ;;
  all) mkdir -p "$WORK/frames"; trap down EXIT; up 2>&1 | tee "$WORK/frames/install.log" >/dev/null; record ;;
  *) echo "usage: $0 [up|record|down|all]" >&2; exit 2 ;;
esac

#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# A/B of brain-assist images on the shadow stack: for each image, shadow up, chat_only N twice, down -v.
#   bash ab_assist_chat.sh TAG N IMAGE_A IMAGE_B
# Only brain-assist changes (overlay docker-compose.assist-image.yml); results in results/ab-chat-<TAG>.jsonl
set -uo pipefail
cd "$(dirname "$0")"
TAG=$1; N=${2:-300}; shift 2
OUT=results/ab-chat-$TAG.jsonl; : > "$OUT"
DC=(docker compose -p eribench -f docker-compose.yml -f docker-compose.core.yml -f docker-compose.bench.yml -f docker-compose.assist-image.yml ${EXTRA_OVERLAY:+-f $EXTRA_OVERLAY})
trap '(cd shadow && "${DC[@]}" --profile bench down -v --remove-orphans >/dev/null 2>&1)' EXIT
for IMG in "$@"; do
  export BENCH_ASSIST_IMAGE=$IMG
  (cd shadow && cp "${REPO:-$(git rev-parse --show-toplevel)}"/docker-compose.yml "${REPO:-$(git rev-parse --show-toplevel)}"/docker-compose.core.yml . \
     && nice -n 10 "${DC[@]}" up -d postgres eri-core brain-assist eri-brain-ingest stub >/dev/null 2>&1)
  for i in $(seq 1 60); do
    [ "$(docker inspect -f '{{.State.Health.Status}}' eribench-brain-assist-1 2>/dev/null)" = healthy ] && break; sleep 5
  done
  img_id=$(docker inspect -f '{{.Image}}' eribench-brain-assist-1)
  sleep 30
  for r in 1 2; do
    res=$(cd shadow && nice "${DC[@]}" --profile bench run --rm -T bench /bench/chat_only.py "$N" 2>/dev/null | tail -1)
    echo "{\"image\": \"$IMG\", \"id\": \"$img_id\", \"run\": $r, \"load\": \"$(cut -d' ' -f1 /proc/loadavg)\", \"res\": $res}" | tee -a "$OUT"
  done
  (cd shadow && "${DC[@]}" --profile bench down -v --remove-orphans >/dev/null 2>&1)
done

#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# The nightly quality eval (audit E-1). NOT scheduled by the repository: see nightly.cron.example.
#
#   1. the whole-turn sets inside brain-assist (router, packs, Brain prefetch, tools, safety), 3 repeats, pass at 2
#   2. the model A/B (`run.py`) under the REAL system prompt and tool block of production, dumped by
#      `python -m assist.eval dump-prompt`, so a model is scored on what it will actually read
#
# Both talk to the live model: run it only when the GPU is meant to be free. Needs: docker, and the eval key in
# the environment variable named by EVAL_API_KEY_ENV (default EVAL_API_KEY). Writes under $EVAL_OUT.
set -eu

CONTAINER="${BRAIN_ASSIST_CONTAINER:-brain-assist}"
HERE="$(cd "$(dirname "$0")" && pwd)"
PY="${PYTHON:-python3}"
OUT="${EVAL_OUT:-${HERE}/results}"
DAY="$(date +%F)"
: "${EVAL_BASE_URL:?set EVAL_BASE_URL (an OpenAI-compatible endpoint, e.g. your LiteLLM /v1)}"
: "${EVAL_MODEL:?set EVAL_MODEL (the model alias under test)}"
MAX_MIN="${EVAL_MAX_MINUTES:-100}"
DEFAULT_BODY='{"chat_template_kwargs":{"enable_thinking":false}}'
EXTRA_BODY="${EVAL_EXTRA_BODY:-${DEFAULT_BODY}}"
mkdir -p "${OUT}/prompt"

# 1. whole turns (read-only: the sets pin their own fixtures; nothing is written to the Brain)
for set in smoke memory safety core; do
  docker exec "${CONTAINER}" python -m assist.eval run --set "${set}" --model "${EVAL_MODEL}" --repeat 3 --pass-at 2 --json \
    > "${OUT}/turns-${set}-${DAY}.json" || echo "eval set ${set}: exit $? (see ${OUT}/turns-${set}-${DAY}.json)" >&2
done

# 2. the model A/B with the production prompt
docker exec "${CONTAINER}" python -m assist.eval dump-prompt --out /tmp/eval-prompt --surface chat >/dev/null
docker cp "${CONTAINER}:/tmp/eval-prompt/." "${OUT}/prompt/"
"${PY}" "${HERE}/run.py" run --base-url "${EVAL_BASE_URL}" --model "${EVAL_MODEL}" --label "nightly-${DAY}" \
  --system-file "${OUT}/prompt/system.txt" --extra-tools-file "${OUT}/prompt/tools.json" \
  --repeat 3 --max-minutes "${MAX_MIN}" --out "${OUT}/ab-${DAY}.json" \
  --extra-body "${EXTRA_BODY}"

#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# ──────────────────────────────────────────────────────────────────────────────
# images-build.sh SERVICE... — build, smoke-test, THEN push (images.yml `build`).
#
# One job builds every touched image, up to $PARALLEL at a time, in the same
# BuildKit. Before 2026-10-21 each image was its own matrix job: a full run
# was 19 jobs queued on 3 self-hosted runners (up to 16 min of queue for
# ~1 min of build each), and an image was pushed the moment it was built.
#
# Order, per image:  build (--load, nothing pushed)  →  image-smoke.sh  →  push.
# An image that fails to build or to start never gets a tag on GHCR, so it
# can't be promoted by a merge nor deployed. The others still go through (a
# broken Dockerfile shouldn't hold back unrelated images), but the job fails.
#
# Environment (set by images.yml):
#   PREFIX     ghcr.io/<owner>/<repo>
#   TAGS       metadata-action tags for the image `@@img@@`, one per line
#   LABELS     metadata-action labels, one per line
#   PUBBLICA   true = push after the smoke test
#   CACHE      gha = GitHub cache per service (GitHub's runners); empty =
#              the builder's own local cache (self-hosted dind)
#   PARALLEL   concurrent builds (default 3 = what 3 runners did before)
# ──────────────────────────────────────────────────────────────────────────────
set -uo pipefail

PREFIX="${PREFIX:?}"; PUBBLICA="${PUBBLICA:-false}"; CACHE="${CACHE:-}"; PARALLEL="${PARALLEL:-3}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOGS="$(mktemp -d)"
SUMMARY="${GITHUB_STEP_SUMMARY:-/dev/null}"
mapfile -t TAG_T < <(grep -v '^\s*$' <<< "${TAGS:?}")
mapfile -t LABEL_L < <(grep -v '^\s*$' <<< "${LABELS:-}")

# Dockerfile of a catalog service: `dockerfile` in images.json, else <name>/Dockerfile.
dockerfile_of() { jq -r --arg s "$1" '.[] | select(.name == $s) | .dockerfile // ($s + "/Dockerfile")' "$HERE/../images.json"; }

tags_of() { local t; for t in "${TAG_T[@]}"; do echo "${t//@@img@@/$PREFIX/$1}"; done; }

build() {
  local s=$1 args=() t l start=$SECONDS
  for t in $(tags_of "$s"); do args+=(-t "$t"); done
  # A build-time --label wins over the Dockerfile's LABEL: when the Dockerfile
  # states its own licence (wa-bridge and vdirsyncer are GPL-3.0 as a whole,
  # NOTICE), the metadata-action's repository licence must not replace it.
  local own_licence=false
  grep -q '^LABEL org.opencontainers.image.licenses=' "$(dockerfile_of "$s")" && own_licence=true
  for l in "${LABEL_L[@]}"; do
    [ "$own_licence" = true ] && [[ "$l" == org.opencontainers.image.licenses=* ]] && continue
    args+=(--label "$l")
  done
  if [ "$CACHE" = gha ]; then
    args+=(--cache-from "type=gha,scope=$s" --cache-to "type=gha,mode=max,scope=$s")
  fi
  docker buildx build --load --provenance=false --progress=plain \
    -f "$(dockerfile_of "$s")" "${args[@]}" . > "$LOGS/$s.build" 2>&1
  echo $? > "$LOGS/$s.rc"
  echo $((SECONDS - start)) > "$LOGS/$s.build_s"
}

# ── 1. build, $PARALLEL at a time ────────────────────────────────────────────
declare -A RC=() PUSH_WHY=()
running=0
for s in "$@"; do
  build "$s" &
  running=$((running + 1))
  if [ $running -ge "$PARALLEL" ]; then wait -n; running=$((running - 1)); fi
done
wait
for s in "$@"; do
  if [ "$(cat "$LOGS/$s.rc" 2>/dev/null)" = 0 ]; then RC[$s]=ok; else RC[$s]=build; fi
  echo "::group::build $s ($(cat "$LOGS/$s.build_s" 2>/dev/null || echo ?)s) — ${RC[$s]}"
  grep -E '^#[0-9]+ (\[|CACHED|DONE|ERROR)|^ERROR|error:' "$LOGS/$s.build" | tail -80
  [ "${RC[$s]}" = ok ] || tail -40 "$LOGS/$s.build"
  echo "::endgroup::"
done

# ── 2. smoke test what was built ─────────────────────────────────────────────
for s in "$@"; do
  [ "${RC[$s]}" = ok ] || continue
  start=$SECONDS
  echo "::group::smoke $s"
  if "$HERE/image-smoke.sh" "$s" "$(tags_of "$s" | head -1)"; then :; else RC[$s]=smoke; fi
  echo "::endgroup::"
  echo $((SECONDS - start)) > "$LOGS/$s.smoke_s"
  [ "${RC[$s]}" = ok ] || echo "::error title=$s::the image was built but does not start (smoke test): NOT pushed. See the 'smoke $s' group."
done

# ── 3. push only what passed ─────────────────────────────────────────────────
# Pass 1: up to $PARALLEL pushes at once, ONE attempt each (the fast path).
# Pass 2: whatever GHCR refused (`unknown blob`, 429, 5xx...) is pushed again one
# at a time, with backoff (image-push.sh): the same image, so the same digest.
push() {
  local s=$1 start=$SECONDS dig
  # shellcheck disable=SC2046
  dig="$("$HERE/image-push.sh" $(tags_of "$s") 2>> "$LOGS/$s.push")" || return 1
  printf '%s\n' "$dig" | tail -1 > "$LOGS/$s.digest"
  echo $((SECONDS - start)) > "$LOGS/$s.push_s"
}
if [ "$PUBBLICA" = true ]; then
  running=0
  for s in "$@"; do
    [ "${RC[$s]}" = ok ] || continue
    PUSH_ATTEMPTS=1 push "$s" &
    running=$((running + 1))
    if [ $running -ge "$PARALLEL" ]; then wait -n; running=$((running - 1)); fi
  done
  wait
  for s in "$@"; do
    [ "${RC[$s]}" = ok ] || continue
    [ -f "$LOGS/$s.push_s" ] && continue
    echo "::warning title=$s::first push attempt refused by the registry, retrying alone"
    : > "$LOGS/$s.push"
    PUSH_RETRIED_BASE=1 PUSH_ATTEMPTS="${PUSH_ATTEMPTS:-3}" push "$s"
  done
  for s in "$@"; do
    [ "${RC[$s]}" = ok ] || continue
    [ -f "$LOGS/$s.push_s" ] && continue
    RC[$s]=push
    PUSH_WHY[$s]="$(grep -h '^push failed' "$LOGS/$s.push" | tail -1)"; : "${PUSH_WHY[$s]:=push failed}"
    echo "::error title=$s::${PUSH_WHY[$s]}"; cat "$LOGS/$s.push"
  done
fi

# Only when the registry's refusal is the SOLE failure (nothing broke in a build
# or smoke test) tell "Fail-fast" it is infrastructure: the run is not cancelled.
only_push=0
for s in "$@"; do [ "${RC[$s]}" = push ] && [[ "${PUSH_WHY[$s]}" == *"(retried"* ]] && only_push=1; done
for s in "$@"; do case "${RC[$s]}" in build|smoke) only_push=0; break ;; push) [[ "${PUSH_WHY[$s]}" == *"(retried"* ]] || { only_push=0; break; } ;; esac; done
[ $only_push = 1 ] && echo "INFRA-PUSH-REFUSED: GHCR refused the push of an image that built and started fine"

# ── digests to attest (images.yml `attest` job: one matrix entry per image) ───
if [ "$PUBBLICA" = true ] && [ -n "${GITHUB_OUTPUT:-}" ]; then
  for s in "$@"; do
    [ "${RC[$s]}" = ok ] && [ -s "$LOGS/$s.digest" ] && printf '%s %s\n' "$s" "$(cat "$LOGS/$s.digest")"
  done | jq -R -s -c 'split("\n") | map(select(length>0) | split(" ") | {image: .[0], digest: .[1]}) | {include: .}' \
    | sed 's/^/attest=/' >> "$GITHUB_OUTPUT"
fi

# ── summary ──────────────────────────────────────────────────────────────────
fail=0
for s in "$@"; do [ "${RC[$s]}" = ok ] || fail=1; done
{
  echo "### Images: build → smoke → push"
  echo
  echo "| Service | Result | build | smoke | push |"
  echo "| --- | --- | --- | --- | --- |"
  for s in "$@"; do
    case "${RC[$s]}" in
      ok) e="✅ $([ "$PUBBLICA" = true ] && echo published || echo 'built (not published)')" ;;
      build) e="❌ build failed" ;;
      smoke) e="❌ **does not start** (smoke test): not published" ;;
      push) e="❌ ${PUSH_WHY[$s]:-push failed}" ;;
    esac
    r() { if [ -f "$LOGS/$s.$1" ]; then echo "$(cat "$LOGS/$s.$1") s"; else echo –; fi; }
    echo "| $s | $e | $(r build_s) | $(r smoke_s) | $(r push_s) |"
  done
} | tee -a "$SUMMARY"
exit $fail

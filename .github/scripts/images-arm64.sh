#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# ──────────────────────────────────────────────────────────────────────────────
# images-arm64.sh SERVICE... — linux/arm64 images (images-arm64.yml, #377).
#
# Per service, in order:
#   1. build linux/arm64 from this commit (--load: nothing pushed yet);
#   2. image-smoke.sh on it (under QEMU on an x86 runner);
#   3. push <prefix>/<service>:arm64-sha-<short>;
#   4. read the amd64 digest of the amd64 image of the SAME build (images.yml):
#      on a v* tag run its version tag (X.Y.Z), otherwise `dev` (newest main),
#      else `latest` as a last resort; and publish the index
#      <service>:multiarch and :multiarch-sha-<short> = that amd64 digest +
#      the arm64 image of step 3.
#
# It never writes `latest`, `sha-*`, `pr-*` or semver tags: those belong to
# images.yml and the deploys. A service that fails stops at its own step and
# the others go on; the job fails at the end so the failure is visible.
#
# Environment: PREFIX (ghcr.io/<owner>/<repo>), CACHE (gha or empty),
# SMOKE_TIMEOUT (passed to image-smoke.sh), GITHUB_SHA, GITHUB_STEP_SUMMARY.
# ──────────────────────────────────────────────────────────────────────────────
set -uo pipefail

PREFIX="${PREFIX:?}"; CACHE="${CACHE:-}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Dockerfile of a catalog service: `dockerfile` in images.json, else <name>/Dockerfile.
dockerfile_of() { jq -r --arg s "$1" '.[] | select(.name == $s) | .dockerfile // ($s + "/Dockerfile")' "$HERE/../images.json"; }
SHORT="${GITHUB_SHA:?}"; SHORT="${SHORT:0:7}"
SUMMARY="${GITHUB_STEP_SUMMARY:-/dev/null}"
LOGS="$(mktemp -d)"
declare -A ESITO=() T_BUILD=() T_SMOKE=() T_PUSH=()
ATTEST="$LOGS/attest.lines"; : > "$ATTEST"   # "<service> <digest>" lines, see the end

# amd64 digest of an image reference, whether it is a plain manifest or an index.
amd64_digest() {
  local raw
  raw="$(docker buildx imagetools inspect --raw "$1" 2>/dev/null)" || return 1
  if jq -e '.manifests' >/dev/null <<<"$raw"; then
    jq -r '[.manifests[] | select(.platform.os=="linux" and .platform.architecture=="amd64")][0].digest // empty' <<<"$raw"
  else
    docker buildx imagetools inspect "$1" --format '{{json .Manifest}}' | jq -r '.digest'
  fi
}

start_all=$SECONDS
for s in "$@"; do
  img="$PREFIX/$s"
  tag="$img:arm64-sha-$SHORT"
  args=(--platform linux/arm64 --load --provenance=false --progress=plain -f "$(dockerfile_of "$s")" -t "$tag")
  if [ "$CACHE" = gha ]; then
    args+=(--cache-from "type=gha,scope=arm64-$s" --cache-to "type=gha,mode=max,scope=arm64-$s")
  fi

  t=$SECONDS
  echo "::group::build $s (arm64)"
  if docker buildx build "${args[@]}" . > "$LOGS/$s.build" 2>&1; then rc=0; else rc=1; fi
  grep -E '^#[0-9]+ (\[|DONE|ERROR)|^ERROR|error:' "$LOGS/$s.build" | tail -60
  [ $rc = 0 ] || tail -40 "$LOGS/$s.build"
  echo "::endgroup::"
  T_BUILD[$s]=$((SECONDS - t))
  if [ $rc != 0 ]; then ESITO[$s]="❌ build"; echo "::error title=$s::arm64 build failed"; continue; fi

  t=$SECONDS
  echo "::group::smoke $s (arm64)"
  if "$HERE/image-smoke.sh" "$s" "$tag"; then rc=0; else rc=1; fi
  echo "::endgroup::"
  T_SMOKE[$s]=$((SECONDS - t))
  if [ $rc != 0 ]; then ESITO[$s]="❌ smoke"; echo "::error title=$s::arm64 image does not start: not pushed"; continue; fi

  t=$SECONDS
  if ! docker push -q "$tag" > /dev/null; then ESITO[$s]="❌ push"; continue; fi
  # Digest of the pushed arm64 image (a single manifest: --provenance=false), for the `attest` job.
  armd="$(docker buildx imagetools inspect "$tag" --format '{{json .Manifest}}' | jq -r '.digest // empty')"
  [ -n "$armd" ] && echo "$s $armd" >> "$ATTEST"
  amd=""
  case "${GITHUB_REF:-}" in refs/tags/v*) amd="$(amd64_digest "$img:${GITHUB_REF#refs/tags/v}")" ;; esac
  [ -n "$amd" ] || amd="$(amd64_digest "$img:dev")"
  [ -n "$amd" ] || amd="$(amd64_digest "$img:latest")"
  if [ -z "$amd" ]; then
    ESITO[$s]="⚠️ arm64 pushed, no amd64 \`dev\`/\`latest\` to pair (no multiarch)"
  elif docker buildx imagetools create -t "$img:multiarch" -t "$img:multiarch-sha-$SHORT" \
         "$img@$amd" "$tag" > "$LOGS/$s.index" 2>&1; then
    ESITO[$s]="✅ multiarch"
    # The index is a NEW digest (the amd64 one was attested by images.yml).
    idxd="$(docker buildx imagetools inspect "$img:multiarch" --format '{{json .Manifest}}' | jq -r '.digest // empty')"
    [ -n "$idxd" ] && echo "$s $idxd" >> "$ATTEST"
  else
    ESITO[$s]="❌ index"; cat "$LOGS/$s.index"
  fi
  T_PUSH[$s]=$((SECONDS - t))
  docker image rm "$tag" > /dev/null 2>&1 || true
done

if [ -n "${GITHUB_OUTPUT:-}" ]; then
  jq -R -s -c 'split("\n") | map(select(length>0) | split(" ") | {image: .[0], digest: .[1]}) | {include: .}' "$ATTEST" \
    | sed 's/^/attest=/' >> "$GITHUB_OUTPUT"
fi

fail=0
for s in "$@"; do case "${ESITO[$s]}" in ✅*) ;; *) fail=1 ;; esac; done
{
  echo "### arm64 images ($(( (SECONDS - start_all) / 60 )) min in total)"
  echo
  echo "| Service | Result | build | smoke | push+index |"
  echo "| --- | --- | --- | --- | --- |"
  for s in "$@"; do
    echo "| $s | ${ESITO[$s]} | ${T_BUILD[$s]:-–} s | ${T_SMOKE[$s]:-–} s | ${T_PUSH[$s]:-–} s |"
  done
  echo
  echo "Tags: \`multiarch\` and \`multiarch-sha-$SHORT\` (amd64 = digest of the matching version tag or \`dev\`), \`arm64-sha-$SHORT\`."
  echo "The \`latest\`/\`sha-*\` tags used by deploys are untouched."
} | tee -a "$SUMMARY"
exit $fail

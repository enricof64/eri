#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Regenerates docs/assets/live-brain.gif and docs/assets/vision-action.gif. Needs docker, a browser-agent image and
# python3 with Pillow on the host. Usage: scripts/readme-gifs/run.sh [IMAGE]
set -euo pipefail
IMG="${1:-ghcr.io/enricof64/eri/browser-agent:sha-09ab9a1}"
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
run() {  # no network at all: the pages are served from localhost inside the container
  docker run --rm --network none --user 0 --entrypoint python \
    -v "$REPO":/repo:ro -v "$TMP":/out -v "$REPO/scripts/readme-gifs":/s:ro "$IMG" "$@"
}
run /s/capture_live.py   /repo /out/live 0 10000 12.5
run /s/capture_vision.py /repo /out/vis  12.5
python3 "$REPO/scripts/readme-gifs/assemble.py" "$TMP/live" "$REPO/docs/assets/live-brain.gif"     12.5 720 256
python3 "$REPO/scripts/readme-gifs/assemble.py" "$TMP/vis"  "$REPO/docs/assets/vision-action.gif"  12.5 720 256

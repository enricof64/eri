#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Regenerates docs/assets/live-brain.webp and docs/assets/eri-chat.webp. Needs docker, a browser-agent image and
# python3 with Pillow on the host. Usage: scripts/readme-gifs/run.sh [IMAGE [live|chat]]
set -euo pipefail
IMG="${1:-ghcr.io/enricof64/eri/browser-agent:sha-09ab9a1}"
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
run() {  # no network at all: the pages are served from localhost inside the container
  docker run --rm --network none --user 0 --entrypoint python \
    -v "$REPO":/repo:ro -v "$TMP":/out -v "$REPO/scripts/readme-gifs":/s:ro "$IMG" "$@"
}
# to_webp IN.gif OUT.webp: the README ships an animated WebP (about a fifth of the GIF's size); the GIF is only an intermediate.
to_webp() { python3 - "$1" "$2" <<'PY'
import sys
from PIL import Image, ImageSequence
im = Image.open(sys.argv[1])
d = [f.info.get("duration", 80) for f in ImageSequence.Iterator(Image.open(sys.argv[1]))]
fr = [f.convert("RGB") for f in ImageSequence.Iterator(im)]
fr[0].save(sys.argv[2], save_all=True, append_images=fr[1:], duration=d, loop=0, quality=70, method=6)
PY
}
# Pass "chat" or "live" as the second argument to rebuild only one of them (default: both).
ONLY="${2:-all}"
if [ "$ONLY" != chat ]; then
  run /s/capture_live.py   /repo /out/live 0 10000 12.5
  python3 "$REPO/scripts/readme-gifs/assemble.py" "$TMP/live" "$REPO/docs/assets/live-brain.gif"     12.5 720 256
  to_webp "$REPO/docs/assets/live-brain.gif" "$REPO/docs/assets/live-brain.webp"
  rm -f "$REPO/docs/assets/live-brain.gif"
fi
if [ "$ONLY" != live ]; then
  run /s/capture_chat.py   /repo /out/chat 8
  python3 "$REPO/scripts/readme-gifs/assemble.py" "$TMP/chat" "$REPO/docs/assets/eri-chat.gif"       8 720 256
  to_webp "$REPO/docs/assets/eri-chat.gif" "$REPO/docs/assets/eri-chat.webp"
  rm -f "$REPO/docs/assets/eri-chat.gif"
fi

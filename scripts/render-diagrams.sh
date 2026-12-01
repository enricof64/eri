#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Regenerate the README diagrams (docs/img/*.mmd -> *-light.svg / *-dark.svg)
# with mermaid-cli in Docker. Run from anywhere: ./scripts/render-diagrams.sh
#
# Labels are rendered as plain SVG <text> (htmlLabels: false), so the images
# also show up in viewers that drop <foreignObject>, e.g. GitHub's mobile app.
set -euo pipefail

IMAGE="${MERMAID_CLI_IMAGE:-minlag/mermaid-cli:11.4.2}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

for src in docs/img/*.mmd; do
  name="${src%.mmd}"
  for variant in light dark; do
    theme=default
    [ "$variant" = dark ] && theme=dark
    echo "-> ${name}-${variant}.svg"
    docker run --rm -u "$(id -u):$(id -g)" -v "$ROOT:/data" "$IMAGE" \
      -i "/data/$src" -o "/data/${name}-${variant}.svg" \
      -c /data/docs/img/mermaid.config.json -t "$theme" -b transparent >/dev/null
  done
done

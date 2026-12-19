#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# SPDX SBOM of an image by digest, with syft run as a container (no third-party Action: the
# repository only allows GitHub's own Actions and a short list, see tests/test_workflow_actions_allowed.py).
# Needs `docker login` already done (docker/login-action writes ~/.docker/config.json).
#   image-sbom.sh <image>@<sha256:digest> <output.spdx.json>
set -euo pipefail
REF="${1:?image@digest}"; OUT="${2:?output file}"
# syft v1.58.0, multi-arch index digest.
SYFT="anchore/syft:v1.58.0@sha256:1be4f32a53fdf0e20751603b88a26853044648089a017cc5cad7f5778a9fda03"
CFG="${DOCKER_CONFIG:-$HOME/.docker}"
tmp="$(mktemp)"
docker run --rm -v "$CFG:/root/.docker:ro" -e DOCKER_CONFIG=/root/.docker "$SYFT" -q "registry:$REF" -o spdx-json > "$tmp"
grep -q '"spdxVersion"' "$tmp" || { echo "syft produced no SPDX document for $REF" >&2; exit 1; }
mv "$tmp" "$OUT"

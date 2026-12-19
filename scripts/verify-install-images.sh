#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Anonymous check that EVERY image the installer can start exists under TAG on GHCR and is public.
#   scripts/verify-install-images.sh TAG [PREFIX]      (PREFIX default ghcr.io/enricof64/eri)
# No login, no docker: a token request and a manifest HEAD per image, exactly what a stranger's
# `docker pull` does. A private or missing image fails the run, so a stable bundle can never pin a
# tag that a stranger cannot pull. SB_VERIFY_REGISTRY_URL / SB_VERIFY_TOKEN_URL are for tests.
set -eu
TAG="${1:?usage: verify-install-images.sh TAG [PREFIX]}"; PREFIX="${2:-ghcr.io/enricof64/eri}"
# The services of install.sh (CORE/BUILT lists, both topologies; tests/test_install_bundle.py keeps this in step).
IMAGES="eri-core eri-brain-api eri-rag-api eri-mcp brain-assist eri-brain-dashboard eri-brain-ingest"
HOST="${PREFIX%%/*}"; REPO="${PREFIX#*/}"
REG="${SB_VERIFY_REGISTRY_URL:-https://$HOST}"; TOK="${SB_VERIFY_TOKEN_URL:-https://$HOST/token}"
bad=0
for s in $IMAGES; do
  t="$(curl -fsS "$TOK?service=$HOST&scope=repository:$REPO/$s:pull" 2>/dev/null | sed -n 's/.*"token" *: *"\([^"]*\)".*/\1/p')" || t=""
  code="$(curl -s -o /dev/null -w '%{http_code}' -I ${t:+-H "Authorization: Bearer $t"} \
    -H 'Accept: application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json' \
    "$REG/v2/$REPO/$s/manifests/$TAG" || true)"
  if [ "$code" = 200 ]; then echo "ok       $PREFIX/$s:$TAG"; else echo "MISSING  $PREFIX/$s:$TAG (HTTP $code: absent or not public)"; bad=1; fi
done
[ "$bad" = 0 ] || { echo "not every image exists anonymously under $TAG" >&2; exit 1; }

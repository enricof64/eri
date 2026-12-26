#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Regenerate the Python lock files (<service>/requirements.lock) from the
# human-edited requirements.txt, with exact versions and sha256 hashes.
#
#   ./scripts/lock-requirements.sh                  # every lock, keep current pins
#   ./scripts/lock-requirements.sh eri-brain-api         # one lock (the lock's directory)
#   ./scripts/lock-requirements.sh integrations/mealie/server
#   UPGRADE=fastapi ./scripts/lock-requirements.sh  # bump one package everywhere
#   UPGRADE=all ./scripts/lock-requirements.sh      # re-resolve to the newest allowed
#   UV_NATIVE=1 ./scripts/lock-requirements.sh      # uv from PATH instead of Docker (CI)
#
# Images install ONLY the lock (`pip install --require-hashes -r requirements.lock`):
# a rebuild installs exactly what was tested, never "whatever PyPI has today"
# (see docs/dev/pinning.md). requirements.txt stays the place where
# intent (ranges) is written and where the licence check reads names.
#
# The existing lock is uv's preference: without UPGRADE nothing that still
# satisfies requirements.txt moves. `pin-check.py` in CI fails when a lock no
# longer satisfies its requirements.txt, so editing one without the other is
# caught. Details: docs/dev/pinning.md.
set -euo pipefail

# uv in Docker, pinned by digest: same resolver for everyone, nothing to install.
UV_IMAGE="${UV_IMAGE:-ghcr.io/astral-sh/uv:0.13.1-python3.12-trixie-slim@sha256:e28141cccc682844c7bed0cb7e5b2b4522c1f72f1d5116c7d22710d0d421f7dc}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# lock file | Python of the base image (FROM, exact patch: requires-python
# markers like ">=3.11.5" depend on it) | libc of the image | requirements files
TARGETS=(
  "eri-brain-api/requirements.lock            3.14.8  gnu  eri-brain-api/requirements.txt"
  "eri-brain-ingest/requirements.lock         3.14.8  gnu  eri-brain-ingest/requirements.txt"
  "eri-mcp/requirements.lock                  3.14.8  gnu  eri-mcp/requirements.txt"
  "eri-rag-api/requirements.lock      3.14.8  gnu  eri-rag-api/requirements.txt"
  # The core image (ERI_ROLES): the api, rag and mcp roles share ONE environment, the union of the three.
  "eri-core/requirements.lock         3.14.8  gnu  eri-brain-api/requirements.txt eri-rag-api/requirements.txt eri-mcp/requirements.txt"
  "docs-index/requirements.lock       3.14.8  gnu  docs-index/requirements.txt"
  "noop-bridge/requirements.lock         3.14.8  gnu  noop-bridge/requirements.txt"
  "integrations/mealie/server/requirements.lock          3.14.8  gnu  integrations/mealie/server/requirements.txt"
  "integrations/portfolio-tracker/server/requirements.lock       3.14.8  gnu  integrations/portfolio-tracker/server/requirements.txt"
  "integrations/open-wearables/server/requirements.lock        3.14.8  gnu  integrations/open-wearables/server/requirements.txt"
  "matrix-login-proxy/requirements.lock  3.14.8  gnu  matrix-login-proxy/requirements.txt"
  "code-runner/requirements.lock         3.14.8  gnu  code-runner/requirements.txt"
  "brain-assist/requirements.lock        3.14.8  gnu  brain-assist/requirements.txt"
  "browser-agent/requirements.lock       3.14.8  gnu  browser-agent/requirements.txt"
  "attachment-gate/requirements.lock     3.14.8  gnu  attachment-gate/requirements.txt"
  "attachment-sandbox/requirements.lock  3.14.8  gnu  attachment-sandbox/requirements.txt"
  "vdirsyncer/requirements.lock          3.14.8  musl vdirsyncer/requirements.txt"
  "code-sandbox/requirements.lock        3.14.8  gnu  code-sandbox/requirements.txt brain-assist/requirements.txt code-runner/requirements.txt"
  # CI test runner: one file for every Python of the matrix, hence --universal.
  ".github/requirements-ci.lock          3.14.8  any  .github/requirements-ci.txt"
  ".github/requirements-smoke.lock       3.14.8  any  .github/requirements-smoke.txt"
  ".github/requirements-providers.lock   3.14.8  any  .github/requirements-providers.txt"
  # Real-Postgres tests (realdb.yml): pgserver has wheels only up to Python 3.12, hence 3.12.
  "tests-realdb/requirements.lock        3.12.12 gnu  tests-realdb/requirements.txt"
)

want=("$@")
for t in "${TARGETS[@]}"; do
  read -r lock py libc inputs <<<"$t"
  name="${lock%/*}"
  if [ ${#want[@]} -gt 0 ] && [[ " ${want[*]} " != *" $name "* ]]; then continue; fi
  args=(pip compile --quiet --generate-hashes --python-version "$py"
        --custom-compile-command "scripts/lock-requirements.sh $name" -o "$lock")
  case "$libc" in
    gnu)  args+=(--python-platform x86_64-unknown-linux-gnu) ;;
    musl) args+=(--python-platform x86_64-unknown-linux-musl) ;;
    any)  args+=(--universal) ;;
  esac
  case "${UPGRADE:-}" in
    "") ;;
    all) args+=(--upgrade) ;;
    *) for p in ${UPGRADE//,/ }; do args+=(--upgrade-package "$p"); done ;;
  esac
  # shellcheck disable=SC2086
  args+=($inputs)
  echo "-> $lock"
  if [ -n "${UV_NATIVE:-}" ]; then
    # uv already on PATH, same version as UV_IMAGE (the Renovate workflow
    # installs it: that runner's Docker is a remote dind, which cannot
    # bind-mount this checkout).
    uv "${args[@]}"
  else
    docker run --rm -u "$(id -u):$(id -g)" -e UV_CACHE_DIR=/tmp/uv-cache \
      -v "$ROOT:/src" -w /src "$UV_IMAGE" uv "${args[@]}"
  fi
done

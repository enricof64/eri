#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# Run BEFORE git push: the CI checks your change can turn red, offline, in seconds.
#   scripts/precheck.sh [--fast | --all] [--list] [--base REF] [--only a,b]
# Details in scripts/precheck.py and docs/dev/ci-policy.md.
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
py=$(command -v python3 || command -v python || true)
[ -n "$py" ] || { echo "precheck: python3 not found" >&2; exit 2; }
exec "$py" "$here/precheck.py" "$@"

#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# ──────────────────────────────────────────────────────────────────────────────
# image-channel.sh REF [REMOTE] — should this run move the `latest` image tag?
#
# Tag channels (docs/operate/upgrade.md):
#   dev         newest main            (moved by every push to main)
#   sha-<7>     one exact commit
#   X.Y.Z       a stable release       (built by a `vX.Y.Z` tag)
#   latest      newest STABLE release  (moved ONLY by this script saying yes)
#
# Prints `latest=true` or `latest=false` (plus `why=...`) on stdout, for
# $GITHUB_OUTPUT. `latest=true` only when ALL hold:
#   1. REF is `refs/tags/vX.Y.Z`, plain stable semver: a pre-release suffix
#      (v1.5.0-rc.1, v1.5.0-dev) or a four-part tag never moves latest;
#   2. no other stable `vX.Y.Z` tag on REMOTE (default: origin) is HIGHER: a
#      republished or late-built old tag (v1.4.1 after v1.5.0) never moves
#      latest backwards. `sort -V` compares the numbers, so 1.10.0 > 1.9.0.
# Anything else (main, a branch, a PR, a pre-release) is `latest=false`.
# ──────────────────────────────────────────────────────────────────────────────
set -uo pipefail
ref="${1:?usage: image-channel.sh REF [REMOTE]}"; remote="${2:-origin}"
stable='^v[0-9]+\.[0-9]+\.[0-9]+$'

out() { echo "latest=$1"; echo "why=$2"; exit 0; }

case "$ref" in refs/tags/v*) ;; *) out false "not a v* tag ($ref): main publishes dev, not latest" ;; esac
tag="${ref#refs/tags/}"
[[ "$tag" =~ $stable ]] || out false "$tag is not a plain vX.Y.Z (pre-release or odd suffix): never moves latest"

refs="$(git ls-remote --tags --refs "$remote" 'refs/tags/v*' 2>/dev/null)" || out false "cannot list the tags of $remote: not moving latest"
highest="$( { sed 's#.*refs/tags/##' <<<"$refs"; echo "$tag"; } | grep -E "$stable" | sort -V | tail -n 1)"
[ "$highest" = "$tag" ] || out false "$tag is older than $highest: latest does not move backwards"
out true "$tag is the highest stable release"

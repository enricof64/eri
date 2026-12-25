#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Builds the ERI install bundle: ONLY what ./install.sh needs, so a machine can install
# without cloning the repository (docs/install/quickstart.md, "Install without git").
#
#   scripts/make-install-bundle.sh --out DIR [--channel dev|stable] [--version V] [--image-tag TAG]
#
# Writes DIR/eri-install.tar.gz, DIR/SHA256SUMS (the tarball and get.sh) and DIR/get.sh.
# Reproducible: sorted members, mtime 0, owner 0, gzip without a name; the same commit and
# options give the same bytes (GNU tar needed).
#   dev      version "dev", image tag `latest` unless --image-tag (follows main)
#   stable   needs --version X.Y.Z and --image-tag (an explicit tag: never `latest`)
# BUNDLE (inside the tarball) records version, channel, commit and image_tag; get.sh exports
# image_tag as SB_TAG, so the installer pins the images this bundle was tested with.
set -eu
CALLER="$(pwd)"
cd "$(dirname "$0")/.."

OUT=; CHANNEL=dev; VERSION=; IMAGE_TAG=
while [ $# -gt 0 ]; do
  case "$1" in
    --out) OUT="${2:?}"; shift ;;
    --channel) CHANNEL="${2:?}"; shift ;;
    --version) VERSION="${2:?}"; shift ;;
    --image-tag) IMAGE_TAG="${2:?}"; shift ;;
    -h|--help) sed -n 2,14p "$0"; exit 0 ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
  shift
done
[ -n "$OUT" ] || { echo "--out DIR is required" >&2; exit 2; }
case "$OUT" in /*) ;; *) OUT="$CALLER/$OUT" ;; esac
case "$CHANNEL" in
  dev) VERSION="${VERSION:-dev}"; IMAGE_TAG="${IMAGE_TAG:-latest}" ;;
  stable)
    case "$VERSION" in [0-9]*.[0-9]*.[0-9]*) ;; *) echo "stable needs --version X.Y.Z" >&2; exit 2 ;; esac
    case "$IMAGE_TAG" in ""|latest|dev|multiarch) echo "stable needs an explicit --image-tag (x.y.z or sha-xxxxxxx), not '$IMAGE_TAG'" >&2; exit 2 ;; esac ;;
  *) echo "--channel is dev or stable" >&2; exit 2 ;;
esac
tar --version 2>/dev/null | grep -q 'GNU tar' || { echo "GNU tar is required (reproducible archive)" >&2; exit 1; }

# What the installer reads or runs. A file that install.sh needs and is missing here is caught by
# tests/test_install_bundle.py and by the CI job that runs --dry-run from the extracted bundle.
FILES="install.sh LICENSE .env.essential .env.example
docker-compose.yml docker-compose.memory.yml docker-compose.core.yml docker-compose.core-mcp.yml
docker-compose.mcp-split.yml docker-compose.models.yml docker-compose.models-gpu.yml
models/catalog.json models/eri_models.py scripts/demo-seed.py scripts/demo_world.py secrets/connectors/.gitignore
$(printf '%s ' install/*)"

COMMIT="$(git rev-parse HEAD 2>/dev/null || echo unknown)"
W="$(mktemp -d)"; trap 'rm -rf "$W"' EXIT
mkdir -p "$W/b"
for f in $FILES; do
  [ -f "$f" ] || { echo "missing $f" >&2; exit 1; }
  mkdir -p "$W/b/$(dirname "$f")"; cp "$f" "$W/b/$f"
done
printf 'version=%s\nchannel=%s\ncommit=%s\nimage_tag=%s\n' "$VERSION" "$CHANNEL" "$COMMIT" "$IMAGE_TAG" > "$W/b/BUNDLE"

mkdir -p "$OUT"
( cd "$W/b" && find . -type f | sed 's|^\./||' | LC_ALL=C sort > "$W/list" &&
  tar --format=ustar --mtime=@0 --owner=0 --group=0 --numeric-owner --mode='u=rwX,go=rX' \
      --no-recursion -cf - -T "$W/list" | gzip -n -9 > "$W/t.tgz" )
cp "$W/t.tgz" "$OUT/eri-install.tar.gz"
cp get.sh "$OUT/get.sh"
( cd "$OUT" && { sha256sum eri-install.tar.gz get.sh 2>/dev/null || shasum -a 256 eri-install.tar.gz get.sh; } > SHA256SUMS )
echo "bundle: $OUT/eri-install.tar.gz ($(wc -c < "$OUT/eri-install.tar.gz") bytes, $(wc -l < "$W/list") files), $VERSION/$CHANNEL, images $IMAGE_TAG"

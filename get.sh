#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# ERI installer bootstrap: downloads the install bundle (about 100 KB, not the repository), checks its
# SHA-256 BEFORE unpacking anything, unpacks it into ./eri and runs ./install.sh with your options.
#   curl -fsSL https://github.com/enricof64/eri/releases/latest/download/get.sh | sh -s -- [options] [install.sh options]
# Options (before the installer's own): --channel stable|dev (default stable), --version X.Y.Z|dev, --force
# (unpack over a non-empty directory). Env: ERI_DIR (target, default ./eri), ERI_RELEASES_URL (mirror/tests).
# No sudo, nothing written outside the target directory. Docs: docs/install/quickstart.md
set -eu
BASE="${ERI_RELEASES_URL:-https://github.com/enricof64/eri/releases}"
DIR="${ERI_DIR:-eri}"; CHANNEL=stable; VERSION=; FORCE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --channel) CHANNEL="${2:?--channel needs stable or dev}"; shift 2 ;;
    --version) VERSION="${2:?--version needs X.Y.Z or dev}"; shift 2 ;;
    --force) FORCE=1; shift ;;
    *) break ;;
  esac
done
[ "$VERSION" != dev ] || CHANNEL=dev
case "$CHANNEL" in stable|dev) ;; *) echo "--channel is stable or dev" >&2; exit 2 ;; esac
case "$VERSION" in ""|dev|[0-9]*.[0-9]*.[0-9]*) ;; *) echo "--version is X.Y.Z or dev" >&2; exit 2 ;; esac
if [ "$CHANNEL" = dev ]; then URL="$BASE/download/install-dev"
elif [ -n "$VERSION" ]; then URL="$BASE/download/install-v$VERSION"
else URL="$BASE/latest/download"; fi
if [ -d "$DIR" ] && [ -n "$(ls -A "$DIR")" ] && [ "$FORCE" = 0 ]; then
  echo "$DIR is not empty: use --force to unpack over it, or ERI_DIR=other-dir." >&2; exit 1
fi
mkdir -p "$DIR"; DL="$DIR/.download"; mkdir -p "$DL"; trap 'rm -rf "$DL"' EXIT
for f in eri-install.tar.gz SHA256SUMS; do curl -fsSL "$URL/$f" -o "$DL/$f" || { echo "download failed: $URL/$f" >&2; exit 1; }; done
want="$(awk '$2 == "eri-install.tar.gz" { print $1 }' "$DL/SHA256SUMS")"
if command -v sha256sum >/dev/null 2>&1; then got="$(sha256sum "$DL/eri-install.tar.gz" | awk '{ print $1 }')"
else got="$(shasum -a 256 "$DL/eri-install.tar.gz" | awk '{ print $1 }')"; fi
if [ -z "$want" ] || [ "$want" != "$got" ]; then echo "CHECKSUM MISMATCH for $URL/eri-install.tar.gz: nothing was unpacked." >&2; exit 1; fi
tar -xzf "$DL/eri-install.tar.gz" -C "$DIR"
echo "Downloaded $URL/eri-install.tar.gz ($(wc -c < "$DL/eri-install.tar.gz" | tr -d ' ') bytes, sha256 $got, verified)."
sed 's/^/  /' "$DIR/BUNDLE"
tag="$(sed -n 's/^image_tag=//p' "$DIR/BUNDLE")"
if [ -z "${SB_TAG:-}" ] && [ -n "$tag" ]; then SB_TAG="$tag"; export SB_TAG; fi
rm -rf "$DL"; cd "$DIR" && exec ./install.sh "$@"

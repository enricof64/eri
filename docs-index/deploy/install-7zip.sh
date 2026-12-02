#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Install the official 7-zip command line (7zz, Linux x64) so the Stack Exchange dump can be read as a .7z without extracting it.
# NOT run by anything. It will not install a file whose SHA-256 you have not given it:
#
#   1. SEVENZIP_VERSION=2501 ./install-7zip.sh          downloads, PRINTS the SHA-256, installs nothing (exit 3)
#   2. read the same hash for that file on https://github.com/ip7z/7zip/releases (or check it another way you trust), then
#      SEVENZIP_VERSION=2501 SEVENZIP_SHA256=<hash> SEVENZIP_DEST=<folder on PATH> ./install-7zip.sh
#
# The release number is the one in the file name on the download page (7z<number>-linux-x64.tar.xz).
set -euo pipefail
: "${SEVENZIP_VERSION:?the release number from the 7-zip download page, e.g. 2501}"
: "${SEVENZIP_DEST:?the folder where 7zz goes (it must end up on PATH)}"
want="${SEVENZIP_SHA256:-}"
url="https://github.com/ip7z/7zip/releases/download/${SEVENZIP_VERSION:0:2}.${SEVENZIP_VERSION:2}/7z${SEVENZIP_VERSION}-linux-x64.tar.xz"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT

echo "+ curl $url"
curl -fL --retry 5 -o "$tmp/7z.tar.xz" "$url"
got="$(sha256sum "$tmp/7z.tar.xz" | cut -d' ' -f1)"
echo "downloaded SHA-256: $got"
if [ -z "$want" ]; then
  echo "SEVENZIP_SHA256 is not set: compare the hash above with the official one, then run again with SEVENZIP_SHA256=<hash>. Nothing installed."
  exit 3
fi
if [ "$got" != "$want" ]; then
  echo "SHA-256 DOES NOT MATCH (wanted $want): nothing installed."
  exit 1
fi
tar -xJf "$tmp/7z.tar.xz" -C "$tmp" 7zz
mkdir -p "$SEVENZIP_DEST"
install -m 0755 "$tmp/7zz" "$SEVENZIP_DEST/7zz"
"$SEVENZIP_DEST/7zz" | head -2
echo "installed $SEVENZIP_DEST/7zz"

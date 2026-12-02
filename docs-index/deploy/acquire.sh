#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Fetch the raw material of the docs index (SPEC 781). DRY RUN by default: it prints what it would do. Nothing in the repo or the
# build runs it. Nothing big is downloaded without --run, and the raw dump of Stack Overflow goes to DOCS_RAW_DIR, which must be
# a data disk (never a FUSE share, never the fast cache disk).
#
#   DOCS_RAW_DIR=/path/on/a/data/disk DOCS_SRC_DIR=/path/on/fast/disk ./acquire.sh LIST
#   ./acquire.sh stackoverflow-dump            # prints the commands
#   ./acquire.sh stackoverflow-dump --run      # runs them (resumable: curl -C -)
# Ids: see docs-index/sources/catalog.json (licence, copy flag, update method of each).
set -euo pipefail
id="${1:-LIST}"; run=0; [ "${2:-}" = "--run" ] && run=1
RAW="${DOCS_RAW_DIR:-}"; SRC="${DOCS_SRC_DIR:-}"
DUMPS="${DOCS_DUMP_BASE:-https://archive.org/download/stackexchange}"

do_() { echo "+ $*"; if [ "$run" = 1 ]; then "$@"; fi; }          # a failing command must fail the step (a 404 once marked python-docs done)
need() { [ -n "${!1:-}" ] || { echo "set $1"; exit 2; }; }
clone() { local name=$1 repo=$2; shift 2; do_ git clone --depth 1 --filter=blob:none --sparse "$repo" "$SRC/$name"; [ $# -gt 0 ] && do_ git -C "$SRC/$name" sparse-checkout set "$@" || true; }

case "$id" in
  LIST) sed -n 's/.*"id": "\([a-z0-9-]*\)".*"shard": "\([a-z-]*\)".*"what": "\([^"]*\)".*/\1  (\2)  \3/p' "$(dirname "$0")/../sources/catalog.json" ;;
  stackoverflow-dump) need RAW
        echo "# about 22 GB: on a data disk, not the cache SSD. Needs the 7-zip CLI to read .7z (never extracted to disk by the build)."
        do_ mkdir -p "$RAW/stackoverflow"
        for f in stackoverflow.com-Posts.7z stackoverflow.com-Users.7z; do
          do_ curl -fL -C - --retry 20 --limit-rate "${DOCS_LIMIT:-25m}" -o "$RAW/stackoverflow/$f.part" "$DUMPS/$f"
          do_ mv "$RAW/stackoverflow/$f.part" "$RAW/stackoverflow/$f"
        done ;;
  stackexchange-sites) need RAW
        for site in softwareengineering codereview dba networkengineering unix serverfault security; do
          f="$site.stackexchange.com.7z"; do_ mkdir -p "$RAW/se"
          do_ curl -fL -C - --retry 20 -o "$RAW/se/$f.part" "$DUMPS/$f"; do_ mv "$RAW/se/$f.part" "$RAW/se/$f"
        done ;;
  python-docs) need SRC
        do_ mkdir -p "$SRC/python-docs"
        do_ curl -fL -o "$SRC/python-docs.tar.bz2" "https://docs.python.org/${PYTHON_DOCS_VERSION:-3.13}/archives/python-${PYTHON_DOCS_VERSION:-3.13}-docs-html.tar.bz2"
        do_ tar -xjf "$SRC/python-docs.tar.bz2" -C "$SRC/python-docs" --strip-components=1 ;;
  rust-book) need SRC; clone rust-book https://github.com/rust-lang/book src; clone rust-reference https://github.com/rust-lang/reference src ;;
  go-docs) need SRC; clone go-docs https://github.com/golang/website _content/doc _content/ref ;;
  typescript-handbook) need SRC; clone typescript-handbook https://github.com/microsoft/TypeScript-Website packages/documentation/copy/en
        echo "# read the LICENSE of the documentation text before you rely on copy: the catalogue marks it unknown (copy: no) until then" ;;
  rfc) need SRC; do_ mkdir -p "$SRC/rfc"; do_ rsync -av --dry-run rsync.rfc-editor.org::rfcs-text-only "$SRC/rfc/"
        echo "# looked at the size? run the same rsync without --dry-run" ;;
  mdn|devdocs|man-pages|pep|tldr|our-tools) echo "# see docs-index/sources/catalog.json and docs-index/deploy/build-night.sh: Kiwix ZIMs and sparse clones, already covered" ;;
  android-docs|xcode-docs) echo "# not scripted: see catalog.json" ;;
  *) echo "unknown id: $id (try LIST)"; exit 2 ;;
esac

#!/bin/bash
# SPDX-License-Identifier: MPL-2.0
# Signs "ERI Files.app" inside out: every Mach-O file in the bundle, the native libraries packed inside the jars (the notary
# service looks into them), then the bundle itself, with the hardened runtime and the entitlements of this folder.
#   sign-mac-app.sh "ERI Files.app" "Developer ID Application: Name (TEAMID)"     (identity "-" = ad hoc, for a local dry run)
set -euo pipefail
app="$1"; id="$2"
here="$(cd "$(dirname "$0")/.." && pwd)"
ent="$here/entitlements.plist"
opts=(--force --options runtime --entitlements "$ent" -s "$id")
if [ "$id" = "-" ]; then opts+=(--timestamp=none); else opts+=(--timestamp); fi

# 1. native libraries inside jars: unpack them, sign them, put them back (same paths)
find "$app" -name '*.jar' -print0 | while IFS= read -r -d '' jar; do
  libs=$(unzip -Z1 "$jar" | grep -E '\.(dylib|jnilib)$' || true)
  [ -z "$libs" ] && continue
  tmp=$(mktemp -d)
  unzip -q "$jar" $libs -d "$tmp"
  ( cd "$tmp" && while IFS= read -r l; do codesign "${opts[@]}" "$l"; done <<<"$libs" && zip -q -X "$jar" $libs )
  rm -rf "$tmp"
done

# 2. every Mach-O file of the bundle, deepest path first (a nested binary before the thing that contains it)
find "$app" -type f -print0 | while IFS= read -r -d '' f; do
  if file -b "$f" | grep -q 'Mach-O'; then printf '%s\n' "$f"; fi
done | awk '{ print length($0) "\t" $0 }' | sort -rn | cut -f2- | while IFS= read -r f; do
  codesign "${opts[@]}" "$f"
done

# 3. the bundle
codesign "${opts[@]}" "$app"
codesign --verify --deep --strict --verbose=2 "$app"

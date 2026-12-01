#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Build, sign and (optionally) notarize "ERI Writing Tools.app". Runs on a Mac; takes ~/eri-dev/.heavy.lock like the
# other heavy Mac jobs. Same secrets, same flow as .github/workflows/desktop-release.yml (Developer ID + notarytool).
#   apps/eri-desktop/writing-tools/app/scripts/package.sh [build|sign|notarize|all]      (default: build)
#
# Environment (never committed):
#   ERI_SIGN_IDENTITY   «Developer ID Application: Name (TEAMID)»  = the APPLE_SIGNING_IDENTITY secret.
#                       Unset: the app is signed ad hoc (runs on this Mac, Gatekeeper warns elsewhere).
#   ERI_ASC_KEY_FILE    the App Store Connect API key .p8  (APPLE_API_KEY_CONTENT written to a file)
#   ERI_ASC_KEY_ID      its key id                          (APPLE_API_KEY)
#   ERI_ASC_ISSUER      the issuer id                       (APPLE_API_ISSUER)
#   ERI_WT_VERSION      default: the version in Info.plist.in
#   ERI_WT_OUT          default: ./build
# The certificate must already be in a keychain the codesign can use (CI imports the .p12 APPLE_CERTIFICATE into
# a temporary keychain, as desktop-release.yml does). NOT released from here: a release is the tag
# `writing-tools-vX.Y.Z` (see ../README.md); this script only produces the artifact.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); PKG=$(cd "$HERE/.." && pwd)
STEP=${1:-build}
OUT=${ERI_WT_OUT:-$PKG/build}; APP="$OUT/ERI Writing Tools.app"
VERSION=${ERI_WT_VERSION:-$(sed -n 's/.*CFBundleShortVersionString<\/key><string>\(.*\)<\/string>.*/\1/p' "$HERE/Info.plist.in" | head -1)}
LOCK="$HOME/eri-dev/.heavy.lock"; HAVE=0
cleanup() { [ "$HAVE" = 1 ] && rmdir "$LOCK" 2>/dev/null || true; }
trap cleanup EXIT
take_lock() {
  mkdir -p "$(dirname "$LOCK")"
  until mkdir "$LOCK" 2>/dev/null; do echo "heavy lock busy, waiting..."; sleep 20; done; HAVE=1
}

build() {
  take_lock
  ( cd "$PKG" && swift build -c release --arch arm64 --arch x86_64 )
  BIN=$(cd "$PKG" && swift build -c release --arch arm64 --arch x86_64 --show-bin-path)/ERIWritingTools
  rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
  cp "$BIN" "$APP/Contents/MacOS/ERIWritingTools"
  # the String Catalogs (en, it) are compiled by SwiftPM into resource bundles that Bundle.module finds in Resources
  cp -R "$(dirname "$BIN")"/*.bundle "$APP/Contents/Resources/"
  mkdir -p "$APP/Contents/Resources/it.lproj"      # the Services menu entry in Italian
  printf '"ERI Writing Tools" = "ERI Writing Tools";\n' > "$APP/Contents/Resources/it.lproj/ServicesMenu.strings"
  sed "s|__VERSION__|$VERSION|g" "$HERE/Info.plist.in" > "$APP/Contents/Info.plist"
  plutil -lint "$APP/Contents/Info.plist" >/dev/null
  echo "built $APP ($VERSION)"
}

sign() {
  if [ -n "${ERI_SIGN_IDENTITY:-}" ]; then
    codesign --force --options runtime --timestamp --sign "$ERI_SIGN_IDENTITY" "$APP"      # hardened runtime, no sandbox (needs Accessibility + CGEvent)
  else
    echo "ERI_SIGN_IDENTITY not set: ad-hoc signature (not distributable)"; codesign --force --sign - "$APP"
  fi
  codesign --verify --strict --verbose=1 "$APP"
}

notarize() {
  : "${ERI_SIGN_IDENTITY:?notarization needs the Developer ID identity}"
  : "${ERI_ASC_KEY_FILE:?}" "${ERI_ASC_KEY_ID:?}" "${ERI_ASC_ISSUER:?}"
  ZIP="$OUT/ERI-Writing-Tools-$VERSION.zip"
  ditto -c -k --keepParent "$APP" "$ZIP"
  xcrun notarytool submit "$ZIP" --key "$ERI_ASC_KEY_FILE" --key-id "$ERI_ASC_KEY_ID" --issuer "$ERI_ASC_ISSUER" --wait
  xcrun stapler staple "$APP"
  xcrun stapler validate "$APP"
  rm -f "$ZIP"; ditto -c -k --keepParent "$APP" "$ZIP"      # the stapled app is what ships
  spctl --assess --type execute --verbose "$APP" || true
  echo "artifact: $ZIP"
}

case "$STEP" in
  build) build;;
  sign) sign;;
  notarize) notarize;;
  all) build; sign; notarize;;
  *) echo "usage: $0 [build|sign|notarize|all]" >&2; exit 2;;
esac

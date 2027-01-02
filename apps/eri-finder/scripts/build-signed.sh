#!/bin/bash
# SPDX-License-Identifier: MPL-2.0
# The SIGNED build of "ERI Files Finder" (docs/dev/eri-files-finder.md section 12): host app + File Provider extension with the App Group and
# the shared keychain access group, signed with an Apple identity and the two provisioning profiles. Nothing about the account is in this
# repository: the team id, the identity and the profiles come in as arguments.
#
# It must run where the signing key is usable: in Terminal.app, inside the owner's logged-in session (the login keychain is unlocked there).
# Over SSH the same command ends with `errSecInternalComponent` and that is NOT to be worked around.
#
# Usage:  ERI_APPLE_TEAM=<team id> scripts/build-signed.sh <out-dir> <identity hash> <host profile> <extension profile>
#   <identity hash>  from `security find-identity -v -p codesigning` (an "Apple Development" one for the development profiles)
#   <host profile>   ...files.mac_dev.provisionprofile        (or _devid with a Developer ID identity)
#   <extension profile> ...files.mac.provider_dev.provisionprofile
# Distribution (notarised build, .github/workflows/finder-mac-release.yml): ERI_DISTRIBUTION=1 with a "Developer ID Application" identity and the
#              _devid profiles adds the secure timestamp Apple's notary service requires, and refuses a build that is not fit to notarise
#              (no hardened runtime, a debug entitlement, an identity that is not Developer ID). ERI_VERSION=x.y.z sets the bundle versions.
# Environment: HOST_ID (default io.github.enricof64.eri.files.mac), APP_GROUP (default group.io.github.enricof64.eri),
#              KEYCHAIN_SUFFIX (default io.github.enricof64.eri.files: the access group is <team id>.<suffix>)
set -euo pipefail
OUT=${1:?out dir}; ID=${2:?identity hash}; HP=${3:?host profile}; PP=${4:?extension profile}
TEAM=${ERI_APPLE_TEAM:?set ERI_APPLE_TEAM}
HOST_ID=${HOST_ID:-io.github.enricof64.eri.files.mac}; EXT_ID="$HOST_ID.provider"
GROUP=${APP_GROUP:-group.io.github.enricof64.eri}; KCS=${KEYCHAIN_SUFFIX:-io.github.enricof64.eri.files}
SRC=$(cd "$(dirname "$0")/.." && pwd)
APP="$OUT/ERI Files Finder.app"; APPEX="$APP/Contents/PlugIns/Provider.appex"
DIST=${ERI_DISTRIBUTION:-0}; TS=(); [ "$DIST" = 1 ] && TS=(--timestamp)
die() { echo "build-signed: $*" >&2; exit 1; }

# 1. the profiles must belong to this team and these bundle ids, and the identity must be one the profile lists
check_profile() {   # profile expected-bundle-id
  local plist; plist=$(mktemp); security cms -D -i "$1" > "$plist" 2>/dev/null || die "cannot read profile $1"
  [ "$(plutil -extract Entitlements.com\\.apple\\.application-identifier raw "$plist" 2>/dev/null)" = "$TEAM.$2" ] || die "profile $(basename "$1") is not for $TEAM.$2"
  plutil -extract Entitlements.com\\.apple\\.security\\.application-groups xml1 -o - "$plist" | grep -q "$GROUP" || die "profile $(basename "$1") has no App Group $GROUP"
  local n=0 found=0 cert fp
  while cert=$(plutil -extract "DeveloperCertificates.$n" raw -o - "$plist" 2>/dev/null); do
    fp=$(echo "$cert" | base64 -D | openssl x509 -inform der -noout -fingerprint -sha1 | sed 's/.*=//; s/://g')
    [ "$fp" = "$(echo "$ID" | tr a-f A-F)" ] && found=1; n=$((n+1))
  done
  [ "$found" = 1 ] || die "the identity $ID is not one of the certificates in $(basename "$1"): use the matching identity or regenerate the profile"
  rm -f "$plist"
}
check_profile "$HP" "$HOST_ID"; check_profile "$PP" "$EXT_ID"

# 2. compile (the same commands as Spike/build.sh BACKEND=http, with the groups instead of the test settings file)
rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS" "$APPEX/Contents/MacOS"
MODS="$OUT/mods"; mkdir -p "$MODS"
swiftc -O -parse-as-library -module-name ERIFilesCore -target arm64-apple-macos14.0 -emit-module -emit-module-path "$MODS/ERIFilesCore.swiftmodule" \
  -emit-library -static "$SRC"/Sources/ERIFilesCore/*.swift -o "$MODS/libERIFilesCore.a"
swiftc -O -parse-as-library -application-extension -module-name ERIFilesExt -target arm64-apple-macos14.0 -I "$MODS" -L "$MODS" -lERIFilesCore \
  "$SRC/Sources/ERIFilesProvider/Provider.swift" "$SRC/Sources/ERIFilesProvider/ERIFilesExtension.swift" "$SRC/Sources/ERIFilesProvider/KnownFoldersApple.swift" \
  -framework FileProvider -framework UniformTypeIdentifiers -framework Security -Xlinker -e -Xlinker _NSExtensionMain -o "$APPEX/Contents/MacOS/Provider"
swiftc -O -target arm64-apple-macos14.0 -I "$MODS" -L "$MODS" -lERIFilesCore "$SRC/App/Host.swift" -o "$APP/Contents/MacOS/Host" \
  -framework AppKit -framework FileProvider -framework Network -framework ServiceManagement -framework Security

# 3. Info.plists: the two keys the code reads, written here and nowhere else
PI="$APPEX/Contents/Info.plist"; HI="$APP/Contents/Info.plist"
cp "$SRC/Spike/Provider-Info.plist" "$PI"; cp "$SRC/Spike/Host-Info.plist" "$HI"
plutil -replace CFBundleIdentifier -string "$EXT_ID" "$PI"; plutil -replace CFBundleIdentifier -string "$HOST_ID" "$HI"
plutil -replace CFBundleDisplayName -string "ERI Files" "$PI"; plutil -replace CFBundleName -string "ERI Files Finder" "$HI"
plutil -replace NSExtension.NSExtensionFileProviderDocumentGroup -string "$GROUP" "$PI"
for f in "$PI" "$HI"; do
  plutil -replace ERIFinderAppGroup -string "$GROUP" "$f"; plutil -replace ERIFinderKeychainGroup -string "$TEAM.$KCS" "$f"
done
if [ -n "${ERI_VERSION:-}" ]; then
  for f in "$PI" "$HI"; do plutil -replace CFBundleShortVersionString -string "$ERI_VERSION" "$f"; plutil -replace CFBundleVersion -string "$ERI_VERSION" "$f"; done
fi
cp "$HP" "$APP/Contents/embedded.provisionprofile"; cp "$PP" "$APPEX/Contents/embedded.provisionprofile"

# 4. entitlements from the templates, then sign (extension first)
ent() { sed -e "s/@TEAM@/$TEAM/g; s/@BUNDLE@/$2/g; s/@GROUP@/$GROUP/g; s/@KEYCHAIN@/$KCS/g" "$SRC/Signed/$1.entitlements.in" > "$3"; }
ent Provider "$EXT_ID" "$OUT/Provider.entitlements"; ent Host "$HOST_ID" "$OUT/Host.entitlements"
codesign -f -s "$ID" --entitlements "$OUT/Provider.entitlements" -o runtime ${TS[@]+"${TS[@]}"} "$APPEX"
codesign -f -s "$ID" --entitlements "$OUT/Host.entitlements" -o runtime ${TS[@]+"${TS[@]}"} "$APP"

# 5. the proof: what is really embedded
codesign -vvv --deep --strict "$APP" 2>&1 | tail -2
for t in "$APP" "$APPEX"; do
  codesign -d --entitlements :- "$t" 2>/dev/null | grep -q "keychain-access-groups" || die "$t carries no keychain-access-groups"
  codesign -d --entitlements :- "$t" 2>/dev/null | grep -q "$GROUP" || die "$t carries no App Group"
done
if [ "$DIST" = 1 ]; then   # fit to notarise: checked on the signed result, not assumed
  codesign -vvv --deep --strict "$APP" >/dev/null 2>&1 || die "codesign --verify --deep --strict failed"
  for t in "$APP" "$APPEX"; do
    info=$(codesign -dvv "$t" 2>&1); ents=$(codesign -d --entitlements :- "$t" 2>/dev/null)
    echo "$info" | grep -q "flags=.*runtime" || die "$(basename "$t"): hardened runtime is missing"
    echo "$info" | grep -q "^Authority=Developer ID Application" || die "$(basename "$t"): not signed with a Developer ID Application identity"
    echo "$info" | grep -q "^Timestamp=" || die "$(basename "$t"): no secure timestamp"
    echo "$ents" | grep -q "get-task-allow" && die "$(basename "$t"): carries get-task-allow (a debug build cannot be notarised)"
    echo "$ents" | grep -q "com.apple.security.app-sandbox" || die "$(basename "$t"): not sandboxed"
    [ -f "$t/Contents/embedded.provisionprofile" ] || die "$(basename "$t"): no embedded provisioning profile"
  done
  echo "distribution checks passed"
fi
echo "built: $APP"
echo "next:  open \"$APP\" --args connect <server>   (token on stdin) -- then the menu bar item, 'Show spaces in Finder'"

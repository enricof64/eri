#!/bin/bash
# SPDX-License-Identifier: MPL-2.0
# SPIKE build (docs/dev/eri-files-finder.md sections 7 and 11): assembles the host app and the extension by hand with swiftc and codesign, in a
# directory of your choice. No Xcode project, no provisioning profile, no App Group, no keychain group.
# Usage: build.sh <out-dir> <signing identity name or hash, or - for ad hoc>
# Environment:
#   BACKEND=http|fake        http (default): the real extension over the server API; fake: the in-memory spike extension
#   APPID=org.example.erifinder.spike   the bundle id of the host; the extension is "$APPID.provider". A bundle id whose domain was once
#                                        removed can stay refused by the system (-2001/-2014): build with a new id then.
#   DISPLAY_NAME="ERI Files TEST"       the extension name System Settings shows: give each run its own, to find its switch
#   TEST_CONFIG_REL=eri-dev/x/config.json   path of the test settings file, relative to the REAL home folder (BACKEND=http). The extension
#                                        may read exactly that folder (a read-write sandbox exception); it holds the device token: keep it
#                                        out of the repository and delete it after the test.
set -euo pipefail
OUT=${1:?out dir}; ID=${2:?identity}
BACKEND=${BACKEND:-http}; APPID=${APPID:-org.example.erifinder.spike}
SRC=$(cd "$(dirname "$0")/.." && pwd)
APP="$OUT/${DISPLAY_NAME:-ERI Files TEST}.app"   # System Settings lists the extension under the app file name
rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Helpers" "$APP/Contents/PlugIns/Provider.appex/Contents/MacOS"
# the portable core as its own module and static library, so that the provider sources can `import ERIFilesCore` as they do in the package
MODS="$OUT/mods"; mkdir -p "$MODS"
swiftc -O -parse-as-library -module-name ERIFilesCore -target arm64-apple-macos14.0 -emit-module -emit-module-path "$MODS/ERIFilesCore.swiftmodule" \
  -emit-library -static "$SRC"/Sources/ERIFilesCore/*.swift -o "$MODS/libERIFilesCore.a"
# the extension: module ERIFilesExt, entry point _NSExtensionMain
if [ "$BACKEND" = fake ]; then EXTSRC=("$SRC/Sources/ERIFilesProvider/Provider.swift" "$SRC/Spike/Extension.swift")
else EXTSRC=("$SRC/Sources/ERIFilesProvider/Provider.swift" "$SRC/Sources/ERIFilesProvider/ERIFilesExtension.swift" "$SRC/Sources/ERIFilesProvider/KnownFoldersApple.swift"); fi
swiftc -O -parse-as-library -application-extension -module-name ERIFilesExt -target arm64-apple-macos14.0 -I "$MODS" -L "$MODS" -lERIFilesCore \
  "${EXTSRC[@]}" -framework FileProvider -framework UniformTypeIdentifiers -framework Security -Xlinker -e -Xlinker _NSExtensionMain \
  -o "$APP/Contents/PlugIns/Provider.appex/Contents/MacOS/Provider"
PI="$APP/Contents/PlugIns/Provider.appex/Contents/Info.plist"
cp "$SRC/Spike/Provider-Info.plist" "$PI"
plutil -replace CFBundleIdentifier -string "$APPID.provider" "$PI"
# the name System Settings lists the extension under (and the first part of the folder in ~/Library/CloudStorage): make it unique per run
plutil -replace CFBundleDisplayName -string "${DISPLAY_NAME:-ERI Files TEST}" "$PI"
# entitlements of the extension: the sandbox, the network client, and (BACKEND=http) a read-write exception for the settings folder
PENT="$OUT/Provider.entitlements"; cp "$SRC/Spike/Provider.entitlements" "$PENT"
if [ "$BACKEND" = http ]; then
  PB=/usr/libexec/PlistBuddy
  $PB -c "Add :com.apple.security.network.client bool true" "$PENT"
  if [ -n "${TEST_CONFIG_REL:-}" ]; then
    plutil -replace ERIFinderTestConfigPath -string "$TEST_CONFIG_REL" "$PI"
    # a TEST server on a private address speaks plain http: App Transport Security must allow local networking in this build only
    plutil -replace NSAppTransportSecurity -json '{"NSAllowsLocalNetworking":true}' "$PI"
    $PB -c "Add :com.apple.security.temporary-exception.files.home-relative-path.read-write array" \
        -c "Add :com.apple.security.temporary-exception.files.home-relative-path.read-write:0 string /$(dirname "$TEST_CONFIG_REL")/" "$PENT"
  fi
fi
# the host: main executable (open) and the helper nested in Contents/Helpers (a shell can run it); the helper carries an embedded Info.plist
HENT="$OUT/Host.entitlements"; cp "$SRC/Spike/Host.entitlements" "$HENT"
if [ "$BACKEND" = http ]; then   # the host's `watch` command polls the server: network, and the same read-write settings folder
  /usr/libexec/PlistBuddy -c "Add :com.apple.security.network.client bool true" "$HENT"
  if [ -n "${TEST_CONFIG_REL:-}" ]; then
    /usr/libexec/PlistBuddy -c "Add :com.apple.security.temporary-exception.files.home-relative-path.read-write array" \
      -c "Add :com.apple.security.temporary-exception.files.home-relative-path.read-write:0 string /$(dirname "$TEST_CONFIG_REL")/" "$HENT"
  fi
fi
if [ "$BACKEND" = http ]; then
  # the real host app: menu-bar agent with the long-lived poller (App/Host.swift); no nested helper
  swiftc -O -target arm64-apple-macos14.0 -I "$MODS" -L "$MODS" -lERIFilesCore "$SRC/App/Host.swift" -o "$APP/Contents/MacOS/Host" \
    -framework AppKit -framework FileProvider -framework Network -framework ServiceManagement -framework Security
  rm -rf "$APP/Contents/Helpers"
else
  swiftc -O -target arm64-apple-macos14.0 -I "$MODS" -L "$MODS" -lERIFilesCore "$SRC/Spike/Host.swift" -o "$APP/Contents/MacOS/Host"
  swiftc -O -target arm64-apple-macos14.0 -I "$MODS" -L "$MODS" -lERIFilesCore "$SRC/Spike/Host.swift" -o "$APP/Contents/Helpers/helper" \
    -Xlinker -sectcreate -Xlinker __TEXT -Xlinker __info_plist -Xlinker "$SRC/Spike/Helper-Info.plist"
fi
cp "$SRC/Spike/Host-Info.plist" "$APP/Contents/Info.plist"
plutil -replace CFBundleIdentifier -string "$APPID" "$APP/Contents/Info.plist"
plutil -replace CFBundleName -string "${DISPLAY_NAME:-ERI Files TEST}" "$APP/Contents/Info.plist"
if [ "$BACKEND" = http ] && [ -n "${TEST_CONFIG_REL:-}" ]; then
  plutil -replace NSAppTransportSecurity -json '{"NSAllowsLocalNetworking":true}' "$APP/Contents/Info.plist"
  plutil -replace ERIFinderTestConfigPath -string "$TEST_CONFIG_REL" "$APP/Contents/Info.plist"
fi
codesign -f -s "$ID" --entitlements "$PENT" -o runtime "$APP/Contents/PlugIns/Provider.appex"
[ -e "$APP/Contents/Helpers/helper" ] && codesign -f -s "$ID" --entitlements "$HENT" -o runtime "$APP/Contents/Helpers/helper"
codesign -f -s "$ID" --entitlements "$HENT" -o runtime "$APP"
codesign -vvv --deep --strict "$APP" 2>&1 | tail -2
echo "built: $APP (extension id $APPID.provider)"

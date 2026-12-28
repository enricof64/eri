#!/bin/bash
# SPDX-License-Identifier: MPL-2.0
# SPIKE build (docs/dev/eri-files-finder.md section 7): assembles the host app and the extension by hand with swiftc and codesign, in a
# directory of your choice. No Xcode project, no provisioning profile, no App Group. Usage: build.sh <out-dir> <signing identity name or hash>
set -euo pipefail
OUT=${1:?out dir}; ID=${2:?identity}
SRC=$(cd "$(dirname "$0")/.." && pwd)
APPID=org.example.erifinder.spike
APP="$OUT/ERI Files TEST.app"
rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Helpers" "$APP/Contents/PlugIns/Provider.appex/Contents/MacOS"
# the portable core as its own module and static library, so that Provider.swift can `import ERIFilesCore` as it does in the package
MODS="$OUT/mods"; mkdir -p "$MODS"
swiftc -O -parse-as-library -module-name ERIFilesCore -target arm64-apple-macos14.0 -emit-module -emit-module-path "$MODS/ERIFilesCore.swiftmodule" \
  -emit-library -static "$SRC"/Sources/ERIFilesCore/*.swift -o "$MODS/libERIFilesCore.a"
# the extension: module ERIFilesExt, entry point _NSExtensionMain
swiftc -O -parse-as-library -application-extension -module-name ERIFilesExt -target arm64-apple-macos14.0 -I "$MODS" -L "$MODS" -lERIFilesCore \
  "$SRC/Sources/ERIFilesProvider/Provider.swift" "$SRC/Spike/Extension.swift" \
  -framework FileProvider -framework UniformTypeIdentifiers -Xlinker -e -Xlinker _NSExtensionMain \
  -o "$APP/Contents/PlugIns/Provider.appex/Contents/MacOS/Provider"
cp "$SRC/Spike/Provider-Info.plist" "$APP/Contents/PlugIns/Provider.appex/Contents/Info.plist"
# the host: main executable (open) and the helper nested in Contents/Helpers (a shell can run it); the helper carries an embedded Info.plist
swiftc -O -target arm64-apple-macos14.0 "$SRC/Spike/Host.swift" -o "$APP/Contents/MacOS/Host"
swiftc -O -target arm64-apple-macos14.0 "$SRC/Spike/Host.swift" -o "$APP/Contents/Helpers/helper" \
  -Xlinker -sectcreate -Xlinker __TEXT -Xlinker __info_plist -Xlinker "$SRC/Spike/Helper-Info.plist"
cp "$SRC/Spike/Host-Info.plist" "$APP/Contents/Info.plist"
codesign -f -s "$ID" --entitlements "$SRC/Spike/Provider.entitlements" -o runtime "$APP/Contents/PlugIns/Provider.appex"
codesign -f -s "$ID" --entitlements "$SRC/Spike/Host.entitlements" -o runtime "$APP/Contents/Helpers/helper"
codesign -f -s "$ID" --entitlements "${HOST_ENT:-$SRC/Spike/Host.entitlements}" -o runtime "$APP"
codesign -vvv --deep --strict "$APP" 2>&1 | tail -2
echo "built: $APP"

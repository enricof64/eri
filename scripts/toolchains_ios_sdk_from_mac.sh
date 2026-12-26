#!/bin/bash
# SPDX-License-Identifier: MPL-2.0
# Install the iOS SDK for xtool into the shared toolchain cache, from the Xcode of a Mac you own.
#
# Apple's SDK cannot be downloaded: it ships only inside Xcode. This script READS the
# platform SDKs of an Xcode.app over SSH (tar of the iPhoneOS/iPhoneSimulator/MacOSX platforms, the toolchain's usr/lib/swift and usr/lib/clang, and a few plists; nothing
# on the Mac is written or deleted), lets `xtool sdk build` turn them into a Swift SDK
# (darwin.xtoolsdk) in a scratch directory, and registers the result as the store item
# `ios-sdk` of a new generation (toolchains_fill.py --adopt-ios-sdk; every later fill
# carries it forward). The SDK is Apple content: it lives ONLY under <toolchains>/tc/store.
# Never commit or publish it, and use it only under the licence of the Xcode it came from.
#
# Required environment (no defaults on purpose: this repository is public)
#   ERI_MAC_SSH   user@host of the Mac
#   ERI_MAC_KEY   private key file used for that Mac
# Optional
#   ERI_MAC_XCODE   path of Xcode.app on the Mac           (default /Applications/Xcode.app)
#   ERI_TC_DIR      toolchains directory (holds tc/)       (default /mnt/cache/appdata/eri-toolchains)
#   ERI_IOS_SDK_FORCE=1   go on although the Mac's Swift differs from the cached Swift
#
# Prerequisite: a fill that installed Swift and xtool (tc/current/bin/xtool).
# Heavy (about 1 GB of copy, a few minutes): run it as
#   nice -n 10 flock -w 1800 <heavy lock> bash scripts/toolchains_ios_sdk_from_mac.sh
set -uo pipefail

: "${ERI_MAC_SSH:?set ERI_MAC_SSH=user@host of the Mac}"
: "${ERI_MAC_KEY:?set ERI_MAC_KEY=path of the ssh key for the Mac}"
XCODE="${ERI_MAC_XCODE:-/Applications/Xcode.app}"
D="${ERI_TC_DIR:-/mnt/cache/appdata/eri-toolchains}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_RUNNER="$(cd "$HERE/../code-runner" && pwd)"
WORK="$D/.ios-sdk-work"
STEP=start

say() { echo "ios-sdk: $*"; }
finish() {
  local rc=$?
  rm -rf "$WORK" 2>/dev/null || true
  if [ "$rc" -eq 0 ] && [ "$STEP" = done ]; then
    say "RESULT OK"
  else
    say "RESULT FAIL rc=$rc step=$STEP"
  fi
}
trap finish EXIT

case "$XCODE" in *[!A-Za-z0-9_./\ -]*) echo "ERI_MAC_XCODE has unexpected characters"; exit 2;; esac
SSH=(ssh -i "$ERI_MAC_KEY" -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=8
     -o StrictHostKeyChecking=accept-new -o "UserKnownHostsFile=$D/.mac-known-hosts" "$ERI_MAC_SSH")
XTOOL="$D/tc/current/bin/xtool"

STEP=prereq
[ -x "$XTOOL" ] || { say "xtool is not in tc/current/bin: run the update first (it installs Swift and xtool)"; exit 3; }
mkdir -p "$D"; rm -rf "$WORK"; mkdir -p "$WORK/in" "$WORK/out" || exit 4

STEP=mac-reachable
"${SSH[@]}" "test -d '$XCODE/Contents/Developer/Platforms/iPhoneOS.platform'" \
  || { say "the Mac is unreachable or $XCODE has no iPhoneOS platform"; exit 10; }

STEP=version
XVER=$("${SSH[@]}" "/usr/bin/xcodebuild -version 2>/dev/null | tr '\n' ' '" || true)
MAC_SWIFT=$("${SSH[@]}" "xcrun --find swift >/dev/null 2>&1 && swift --version 2>&1 | sed -n 's/.*Apple Swift version \([0-9.]*\).*/\1/p' | head -1" || true)
CACHED_SWIFT=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))['items']['swift']['version'].removeprefix('swift-'))" \
               "$D/tc/current/eri-toolchains.json" 2>/dev/null || true)
say "Mac Xcode: ${XVER:-unknown}; Mac Swift: ${MAC_SWIFT:-unknown}; cached Swift: ${CACHED_SWIFT:-none}"
if [ -n "$MAC_SWIFT" ] && [ -n "$CACHED_SWIFT" ] && [ "$MAC_SWIFT" != "$CACHED_SWIFT" ] && [ "${ERI_IOS_SDK_FORCE:-0}" != 1 ]; then
  say "Swift differs: set swift.version in toolchains.yaml to $MAC_SWIFT (and its sha256), or ERI_IOS_SDK_FORCE=1"
  exit 11
fi

STEP=copy
P=Contents/Developer/Platforms
T=Contents/Developer/Toolchains/XcodeDefault.xctoolchain
# READ-ONLY on the Mac: tar writes to stdout. Only what `xtool sdk build` reads.
"${SSH[@]}" "cd \"\$(dirname '$XCODE')\" && COPYFILE_DISABLE=1 tar -cf - \
  '$(basename "$XCODE")/Contents/version.plist' '$(basename "$XCODE")/Contents/Info.plist' \
  '$(basename "$XCODE")/$P/iPhoneOS.platform' '$(basename "$XCODE")/$P/iPhoneSimulator.platform' \
  '$(basename "$XCODE")/$P/MacOSX.platform' \
  '$(basename "$XCODE")/$T/usr/lib/swift' '$(basename "$XCODE")/$T/usr/lib/clang'" \
  | tar --warning=no-unknown-keyword -xf - -C "$WORK/in" || exit 20
APP="$WORK/in/$(basename "$XCODE")"
[ -d "$APP/$P/MacOSX.platform/Developer/SDKs/MacOSX.sdk" ] || { say "the copy is incomplete"; exit 21; }

STEP=xtool-sdk-build
nice -n 10 "$XTOOL" sdk build "$APP" "$WORK/out" > "$WORK/xtool.log" 2>&1 || { tr '\r' '\n' < "$WORK/xtool.log" | tail -5; exit 30; }
[ -d "$WORK/out/darwin.xtoolsdk" ] || { say "xtool built no darwin.xtoolsdk"; exit 31; }

STEP=adopt
IMG=$(docker inspect code-runner --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null | sed -n 's/^CODE_SANDBOX_IMAGE=//p' | head -1)
[ -n "$IMG" ] || { say "CODE_SANDBOX_IMAGE not found in the code-runner container"; exit 40; }
nice -n 10 docker run --rm --user 0 \
  --mount "type=bind,src=$D,dst=/out" \
  --mount "type=bind,src=$REPO_RUNNER,dst=/filler,readonly" \
  "$IMG" \
  python3 -u /filler/scripts/toolchains_fill.py --root /out/tc --manifest /filler/toolchains/toolchains.yaml \
    --adopt-ios-sdk /out/.ios-sdk-work/out --ios-sdk-label "${XVER:-Xcode}" --keep "${ERI_TC_KEEP:-3}" || exit 41

STEP=done

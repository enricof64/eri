#!/bin/bash
# SPDX-License-Identifier: MPL-2.0
# Archive, check, validate (and, only on an explicit go, upload) an ERI iOS app for TestFlight. Runs on the Mac over SSH, no GUI.
#   apps/brain-ios/scripts/testflight.sh <brain|chat|note|task|files|finance> <archive|export|check|validate|upload>
# Details, prerequisites and the manual steps in the Apple portal: docs/dev/testflight.md.
#
# Configuration comes from the environment or from the file named by ERI_TF_ENV (default ~/.eri-testflight.env, NOT in the repo, 0600):
#   ERI_APPLE_TEAM         10-character team id (never committed)
#   ERI_SIGNING            manual (default): Apple Distribution certificate in a temporary keychain + App Store profiles; the archive is unsigned
#                          and `export` signs it with codesign (xcodebuild's own manual signing rejects the push capabilities on Xcode 26.6)
#                          none: unsigned archive (compile/link/privacy checks only, cannot be exported)
#                          auto: Xcode cloud signing with the App Store Connect key (needs a key with the Admin or App Manager role)
#   ERI_DIST_P12, ERI_DIST_P12_PASS_FILE   manual: the Apple Distribution .p12 and a file with its password, mode 600, never put on a command line (deleted after the run if ERI_DIST_TEMP=1)
#   ERI_PROFILES_DIR      manual: folder with the App Store .mobileprovision files, each NAMED as its bundle id in the portal
#   ERI_ASC_KEY_FILE, ERI_ASC_KEY_ID, ERI_ASC_ISSUER   App Store Connect API key (.p8, key id, issuer id): auto signing, validate, upload
#   ERI_MARKETING_VERSION  optional X.Y.Z, default: apps/brain-ios/VERSION (the ONE source, = the Android release of the moment). It must never go
#                          DOWN for a bundle id already on App Store Connect; the release workflow writes the tag's version into VERSION
#   ERI_BUILD_NUMBER       optional, default: minutes since 2026-01-01 UTC (always increasing, same value for the app and its extensions)
#   ERI_UPLOAD_OK=1        required by `upload`: nothing is sent to App Store Connect without it
# Output (never committed): $ERI_TF_OUT (default ~/eri-dev/tf/out)/<App>/<build>/{<App>.xcarchive,export/*.ipa,*.log}
set -euo pipefail

APP="${1:-}"; ACTION="${2:-archive}"
case "$APP" in
  brain) NAME=ERIBrain; BUNDLE=io.github.enricof64.eri.brain.ios; EXTRAS="nse" ;;
  chat)  NAME=ERIChat;  BUNDLE=io.github.enricof64.eri.chat.ios;  EXTRAS="share widgets nse" ;;
  note)  NAME=ERINote;  BUNDLE=io.github.enricof64.eri.notes.ios; EXTRAS="share widgets nse" ;;
  task)  NAME=ERITask;  BUNDLE=io.github.enricof64.eri.tasks.ios; EXTRAS="share widgets nse" ;;
  # ERI Files: no push; the App Group on the app, the share extension (spec 1017) and the File Provider extension (ERI Files as locations of
  # the Files app, docs/dev/eri-files-ios-provider.md): three profiles, each carrying the group. ERI Finance: no push, no group, no extensions.
  files)   NAME=ERIFiles;   BUNDLE=io.github.enricof64.eri.files.ios;   EXTRAS="share provider"; export ERI_PUSH=0 ;;
  finance) NAME=ERIFinance; BUNDLE=io.github.enricof64.eri.finance.ios; EXTRAS=""; export ERI_PUSH=0 ERI_APP_GROUP=0 ;;
  *) echo "usage: $0 <brain|chat|note|task|files|finance> <archive|export|check|validate|upload>" >&2; exit 2 ;;
esac

# ERI_LOCK_DIR / ERI_TF_WORK_DIR default to the Mac's ~/eri-dev (unchanged); CI points them under the runner's temp dir
LOCK="${ERI_LOCK_DIR:-$HOME/eri-dev}/.heavy.lock"
TF_WORK="${ERI_TF_WORK_DIR:-$HOME/eri-dev/tf}"
KC=""; KC_DIR=""; OLD_KEYCHAINS=""; HAVE_LOCK=0
cleanup() {
  set +e
  if [ -n "$KC" ]; then
    # put the search list back as it was, then drop the temporary keychain (the login keychain is never unlocked or touched)
    [ -n "$OLD_KEYCHAINS" ] && eval "security list-keychains -d user -s $OLD_KEYCHAINS" >/dev/null 2>&1
    security delete-keychain "$KC" >/dev/null 2>&1
    rm -rf "$KC_DIR"
  fi
  [ "${ERI_DIST_TEMP:-0}" = 1 ] && rm -f "${ERI_DIST_P12:-/nonexistent}" "${ERI_DIST_P12_PASS_FILE:-/nonexistent}"
  [ -n "${ASC_P8_TMP:-}" ] && rm -f "$ASC_P8_TMP"
  [ "$HAVE_LOCK" = 1 ] && rm -rf "$LOCK" 2>/dev/null
}
trap cleanup EXIT   # installed BEFORE anything is read or created, so every exit path (also a missing variable below) removes the temporary .p12 / password / key

ENV_FILE="${ERI_TF_ENV:-$HOME/.eri-testflight.env}"
# shellcheck disable=SC1090
[ -f "$ENV_FILE" ] && . "$ENV_FILE"
: "${ERI_APPLE_TEAM:?ERI_APPLE_TEAM (10-character team id) is not set}"
SIGNING="${ERI_SIGNING:-manual}"
HERE="$(cd "$(dirname "$0")" && pwd)"
IOS="$(cd "$HERE/.." && pwd)"
REPO="$(cd "$IOS/../.." && pwd)"
OUT="${ERI_TF_OUT:-$HOME/eri-dev/tf/out}"
BUILD="${ERI_BUILD_NUMBER:-$(( ($(date -u +%s) - 1767225600) / 60 ))}"
VERSION="${ERI_MARKETING_VERSION:-$(tr -d '[:space:]' < "$IOS/VERSION" 2>/dev/null || true)}"
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "marketing version '$VERSION' must look like 1.2.3 (apps/brain-ios/VERSION or ERI_MARKETING_VERSION)" >&2; exit 1; }
STAMP_DIR="$OUT/$NAME"
# a later step (export, check, validate) works on the newest build of the app unless ERI_BUILD_NUMBER names one
if [ "$ACTION" != archive ] && [ -z "${ERI_BUILD_NUMBER:-}" ]; then
  # only a build that has an archive counts: a failed archive leaves an empty numbered folder that must not shadow the last good one
  BUILD=""
  for d in $(ls "$STAMP_DIR" 2>/dev/null | sort -n); do [ -d "$STAMP_DIR/$d/$NAME.xcarchive" ] && BUILD="$d"; done
  [ -n "$BUILD" ] || { echo "no archive of $NAME in $STAMP_DIR" >&2; exit 1; }
fi
WORK="$STAMP_DIR/$BUILD"
ARCHIVE="$WORK/$NAME.xcarchive"
EXPORT="$WORK/export"
mkdir -p "$WORK"
# the Kotlin/Native Release link runs out of the default 3 GB heap (observed 2026-11-30 on a 24 GB Mac)
export ERI_GRADLE_ARGS="${ERI_GRADLE_ARGS:--Dorg.gradle.jvmargs=-Xmx10g -Dkotlin.daemon.jvm.options=-Xmx10g -Pkotlin.daemon.jvmargs=-Xmx10g}"

take_lock() {   # one heavy job at a time on this Mac (shared with the other agents)
  local waited=0
  mkdir -p "$(dirname "$LOCK")"
  while ! mkdir "$LOCK" 2>/dev/null; do
    # a holder that was killed (SIGKILL, power loss) never ran its trap: its pid is gone, so the lock is stale
    local holder; holder="$(cat "$LOCK/pid" 2>/dev/null || true)"
    if [ -n "$holder" ] && ! kill -0 "$holder" 2>/dev/null; then rm -rf "$LOCK"; continue; fi
    [ "$waited" -ge 5400 ] && { echo "heavy lock still held after 90 min" >&2; exit 1; }
    sleep 30; waited=$((waited + 30))
  done
  HAVE_LOCK=1
  echo $$ > "$LOCK/pid"
}

bundle_ids() { echo "$BUNDLE"; for e in $EXTRAS; do echo "$BUNDLE.$e"; done; }

setup_manual_signing() {
  : "${ERI_DIST_P12:?ERI_DIST_P12 not set}"; : "${ERI_DIST_P12_PASS_FILE:?ERI_DIST_P12_PASS_FILE not set}"; : "${ERI_PROFILES_DIR:?ERI_PROFILES_DIR not set}"
  mkdir -p "$TF_WORK"
  KC_DIR="$(mktemp -d "$TF_WORK/kc.XXXXXX")"; KC="$KC_DIR/eri-tf.keychain-db"
  local pw; pw="$(openssl rand -hex 16)"
  OLD_KEYCHAINS="$(security list-keychains -d user | sed 's/^ *//' | tr '\n' ' ')"
  security create-keychain -p "$pw" "$KC"
  security set-keychain-settings -lut 7200 "$KC"
  security unlock-keychain -p "$pw" "$KC"
  # The real .p12 password never goes on a command line (`ps` shows argv to every user of this shared Mac): it is read by openssl from its
  # file (-passin file:), the key is re-wrapped in a throw-away .p12 under a random one-shot password kept in a 0600 file, and only that
  # random value reaches `security import -P` (the tool has no stdin/file option); both temporary files are deleted right after the import.
  local pf_mode; pf_mode="$(stat -f %Lp "$ERI_DIST_P12_PASS_FILE" 2>/dev/null || stat -c %a "$ERI_DIST_P12_PASS_FILE")"
  case "$pf_mode" in 400|600) ;; *) echo "$ERI_DIST_P12_PASS_FILE must be mode 600 (is $pf_mode)" >&2; exit 1 ;; esac
  local tmp_p12="$KC_DIR/wrap.p12" tmp_pass="$KC_DIR/wrap.pass" tmp_pem="$KC_DIR/wrap.pem"
  ( umask 077; openssl rand -hex 24 > "$tmp_pass"
    openssl pkcs12 -in "$ERI_DIST_P12" -passin "file:$ERI_DIST_P12_PASS_FILE" -nodes -out "$tmp_pem" 2>/dev/null \
      && openssl pkcs12 -export -in "$tmp_pem" -passout "file:$tmp_pass" -out "$tmp_p12" 2>/dev/null ) \
    || { rm -f "$tmp_p12" "$tmp_pass" "$tmp_pem"; echo "cannot read the .p12 with the password file" >&2; exit 1; }
  rm -f "$tmp_pem"
  security import "$tmp_p12" -k "$KC" -P "$(cat "$tmp_pass")" -T /usr/bin/codesign -T /usr/bin/security >/dev/null
  rm -f "$tmp_p12" "$tmp_pass"
  security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k "$pw" "$KC" >/dev/null
  eval "security list-keychains -d user -s \"$KC\" $OLD_KEYCHAINS"
  security find-identity -v -p codesigning "$KC" | grep -q "Apple Distribution" || { echo "no Apple Distribution identity in the .p12" >&2; exit 1; }
  # install the profiles; each must be named as its bundle id (that is what PROVISIONING_PROFILE_SPECIFIER uses below)
  mkdir -p "$HOME/Library/MobileDevice/Provisioning Profiles" "$HOME/Library/Developer/Xcode/UserData/Provisioning Profiles"
  for bid in $(bundle_ids); do
    local found=""
    for f in "$ERI_PROFILES_DIR"/*.mobileprovision; do
      [ -f "$f" ] || continue
      local plist; plist="$(security cms -D -i "$f" 2>/dev/null)"
      [ "$(echo "$plist" | plutil -extract Name raw -o - - 2>/dev/null)" = "$bid" ] || continue
      local uuid; uuid="$(echo "$plist" | plutil -extract UUID raw -o - -)"
      # Xcode 16+ reads the profiles of ~/Library/Developer/Xcode/UserData (found 2026-11-30: with only the old MobileDevice folder it answered
      # "Provisioning profile ... doesn't include the Push Notifications capability" for a profile that has it); the old folder is kept for altool and older tools
      cp "$f" "$HOME/Library/MobileDevice/Provisioning Profiles/$uuid.mobileprovision"
      cp "$f" "$HOME/Library/Developer/Xcode/UserData/Provisioning Profiles/$uuid.mobileprovision"; found=1
    done
    [ -n "$found" ] || { echo "no profile named '$bid' in $ERI_PROFILES_DIR (name it after the bundle id in the portal)" >&2; exit 1; }
  done
}

write_export_options() {
  local f="$WORK/ExportOptions.plist"
  {
    echo '<?xml version="1.0" encoding="UTF-8"?>'
    echo '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">'
    echo '<plist version="1.0"><dict>'
    echo '<key>method</key><string>app-store-connect</string>'
    echo "<key>teamID</key><string>$ERI_APPLE_TEAM</string>"
    echo '<key>destination</key><string>export</string>'
    echo '<key>manageAppVersionAndBuildNumber</key><false/>'
    echo '<key>uploadSymbols</key><true/>'
    echo '<key>stripSwiftSymbols</key><true/>'
    if [ "$SIGNING" = manual ]; then
      echo '<key>signingStyle</key><string>manual</string>'
      echo '<key>signingCertificate</key><string>Apple Distribution</string>'
      echo '<key>provisioningProfiles</key><dict>'
      for bid in $(bundle_ids); do echo "<key>$bid</key><string>$bid</string>"; done
      echo '</dict>'
    else
      echo '<key>signingStyle</key><string>automatic</string>'
    fi
    echo '</dict></plist>'
  } > "$f"
  plutil -lint "$f" >/dev/null
  echo "$f"
}

auth_args() {
  : "${ERI_ASC_KEY_FILE:?}"; : "${ERI_ASC_KEY_ID:?}"; : "${ERI_ASC_ISSUER:?ERI_ASC_ISSUER (issuer id) not set}"
  echo "-authenticationKeyPath $ERI_ASC_KEY_FILE -authenticationKeyID $ERI_ASC_KEY_ID -authenticationKeyIssuerID $ERI_ASC_ISSUER"
}

do_archive() {
  take_lock
  cd "$IOS"
  # the projects are generated (team, entitlements, icon, privacy manifest); ERIChat.xcodeproj is tracked, so it is put back afterwards
  local aps=development; [ "$SIGNING" = manual ] && aps=production
  restore_tracked_project() { [ "$NAME" = ERIChat ] && git -C "$REPO" checkout -- apps/brain-ios/ERIChat.xcodeproj 2>/dev/null || true; }
  # a failing generator may have written the team id into the tracked project: put it back before leaving
  ERI_APPLE_TEAM="$ERI_APPLE_TEAM" ERI_APS_ENV="$aps" ERI_MARKETING_VERSION="$VERSION" ruby generate-xcodeproj.rb "$NAME" 2>&1 | tee "$WORK/generate.log" \
    || { restore_tracked_project; echo "PROJECT GENERATION FAILED; see $WORK/generate.log" >&2; exit 1; }
  local sign=()
  if [ "$SIGNING" = none ] || [ "$SIGNING" = manual ]; then
    # manual: the archive is NOT signed by xcodebuild; `export` signs it with codesign (see do_export_manual for why)
    sign=(CODE_SIGNING_ALLOWED=NO)
  else
    # shellcheck disable=SC2046
    sign=(-allowProvisioningUpdates $(auth_args))
  fi
  # always pass it: the app AND every extension carry exactly this version (App Store Connect rejects an extension that differs from its host)
  local version=("MARKETING_VERSION=$VERSION")
  echo "marketing version $VERSION, build $BUILD"
  set +e
  xcodebuild archive -project "$NAME.xcodeproj" -scheme "$NAME" -configuration Release -destination 'generic/platform=iOS' \
    -archivePath "$ARCHIVE" "CURRENT_PROJECT_VERSION=$BUILD" ${version[@]+"${version[@]}"} "${sign[@]}" > "$WORK/archive.log" 2>&1
  local rc=$?
  set -e
  restore_tracked_project
  if [ $rc -ne 0 ]; then echo "ARCHIVE FAILED (exit $rc); last lines of $WORK/archive.log:" >&2; tail -40 "$WORK/archive.log" >&2; exit $rc; fi
  echo "archive: $ARCHIVE (build $BUILD)"
}

# Manual signing without xcodebuild's signer. Found 2026-11-30 on Xcode 26.6: `xcodebuild archive` with a manual App Store profile fails with
# "Provisioning profile ... doesn't include the Push Notifications capability" (also for Time Sensitive) although the profile carries
# aps-environment and the time-sensitive key (checked with `security cms -D`); with the entitlements file emptied the same command succeeds.
# So the archive is unsigned and each bundle (extensions first, then the app) is signed here with the Apple Distribution identity,
# its App Store profile embedded and the profile's own Entitlements dictionary as the entitlements: the same result Xcode's export produces.
profile_file_for() {   # path of the installed profile named $1 (the bundle id)
  local f
  for f in "$ERI_PROFILES_DIR"/*.mobileprovision; do
    [ -f "$f" ] || continue
    [ "$(security cms -D -i "$f" 2>/dev/null | plutil -extract Name raw -o - - 2>/dev/null)" = "$1" ] && { echo "$f"; return 0; }
  done
  return 1
}

# The signature carries the PROFILE's entitlements, not the generated <App>.entitlements, so a profile that lacks a capability the
# code relies on still exports and fails silently on a device (share sheet "unavailable", widgets empty, time-sensitive pushes downgraded).
# Refuse here, naming the missing key and the bundle, instead. `has_key` is PlistBuddy because plutil keypaths treat the dots as levels.
has_key() { /usr/libexec/PlistBuddy -c "Print :$1" "$2" >/dev/null 2>&1; }
expected_entitlements() {   # $1 = bundle id: the keys its profile must carry (same rules as generate-xcodeproj.rb)
  local bid="$1" k
  case "$bid" in
    *.ios)
      [ "${ERI_PUSH:-1}" = 0 ] || echo "aps-environment com.apple.developer.usernotifications.time-sensitive"
      case " $EXTRAS " in *" share "*|*" widgets "*|*" provider "*) [ "${ERI_APP_GROUP:-1}" = 0 ] || echo "com.apple.security.application-groups" ;; esac ;;
    *.ios.share|*.ios.widgets|*.ios.provider)
      [ "${ERI_APP_GROUP:-1}" = 0 ] || echo "com.apple.security.application-groups" ;;
  esac
}
require_entitlements() {   # $1 = bundle id, $2 = the entitlements plist that is about to be signed
  local bid="$1" ent="$2" k missing=""
  for k in $(expected_entitlements "$bid"); do has_key "$k" "$ent" || missing="$missing $k"; done
  [ -z "$missing" ] || { echo "the profile named '$bid' lacks:$missing (enable the capability in the portal and regenerate the profile)" >&2; exit 1; }
}

sign_bundle() {   # $1 = bundle dir (.app or .appex), $2 = identity sha1
  local b="$1" id bid pf ent
  bid="$(plutil -extract CFBundleIdentifier raw -o - "$b/Info.plist")"
  pf="$(profile_file_for "$bid")" || { echo "no profile for $bid" >&2; exit 1; }
  cp "$pf" "$b/embedded.mobileprovision"
  ent="$WORK/ent-$bid.plist"
  security cms -D -i "$pf" | plutil -extract Entitlements xml1 -o "$ent" -
  # SPEC 770: the four apps share one Keychain group (one login). The profile only carries the wildcard `<TEAM>.*`; the signature
  # names the groups, the app's own first (where its older tokens live and where an item without a group lands), then the shared one.
  # Host apps only (bundle id `...<name>.ios`): the share extension and the widgets never touch the login.
  case "$bid" in
    # SPEC 792: the Notification Service Extension reads the shared login only, so only the shared group
    # The File Provider extension of ERI Files reads the token its host stores in the shared group (Connection.swift): the same one group
    *.ios.nse|*.ios.provider)
      local team; team="$(plutil -extract application-identifier raw -o - "$ent")"; team="${team%%.*}"
      plutil -replace keychain-access-groups -json "[\"$team.io.github.enricof64.eri.shared\"]" "$ent" ;;
    *.ios)
      local team; team="$(plutil -extract application-identifier raw -o - "$ent")"; team="${team%%.*}"
      # Also `<TEAM>.*`: builds signed with the bare wildcard profile saved their tokens there, and a group missing from the
      # signature makes those items unreadable (the login looks lost). The profile carries the wildcard, so it is allowed.
      plutil -replace keychain-access-groups -json "[\"$team.$bid\",\"$team.io.github.enricof64.eri.shared\",\"$team.*\"]" "$ent" ;;
  esac
  require_entitlements "$bid" "$ent"
  codesign --force --sign "$2" --keychain "$KC" --entitlements "$ent" --generate-entitlement-der "$b"
  echo "signed $bid"
}

do_export_manual() {
  setup_manual_signing
  local app idsha ipa name
  app="$(echo "$ARCHIVE"/Products/Applications/*.app)"
  [ -d "$app" ] || { echo "no .app in the archive" >&2; exit 1; }
  idsha="$(security find-identity -v -p codesigning "$KC" | awk '/Apple Distribution/ {print $2; exit}')"
  rm -rf "$EXPORT"; mkdir -p "$EXPORT/Payload"
  cp -R "$app" "$EXPORT/Payload/"
  app="$EXPORT/Payload/$(basename "$app")"
  find "$app" -name _CodeSignature -prune -exec rm -rf {} + 2>/dev/null || true
  for x in "$app"/PlugIns/*.appex; do [ -d "$x" ] && sign_bundle "$x" "$idsha"; done
  for x in "$app"/Frameworks/*.framework "$app"/Frameworks/*.dylib; do [ -e "$x" ] && codesign --force --sign "$idsha" --keychain "$KC" "$x"; done
  sign_bundle "$app" "$idsha"
  codesign --verify --deep --strict "$app"
  name="$(basename "$app" .app)"
  ( cd "$EXPORT" && zip -qry "$name.ipa" Payload && rm -rf Payload )
  ls "$EXPORT"/*.ipa
}

do_export() {
  take_lock
  [ -d "$ARCHIVE" ] || { echo "no archive: $ARCHIVE" >&2; exit 1; }
  if [ "$SIGNING" = manual ]; then do_export_manual; return; fi
  local opts; opts="$(write_export_options)"
  local sign=()
  # (manual signing returned above: this path is none/auto only)
  # shellcheck disable=SC2046
  sign=(-allowProvisioningUpdates $(auth_args))
  rm -rf "$EXPORT"
  xcodebuild -exportArchive -archivePath "$ARCHIVE" -exportOptionsPlist "$opts" -exportPath "$EXPORT" ${sign[@]+"${sign[@]}"} > "$WORK/export.log" 2>&1 \
    || { echo "EXPORT FAILED; last lines of $WORK/export.log:" >&2; tail -40 "$WORK/export.log" >&2; exit 1; }
  ls "$EXPORT"/*.ipa
}

do_check() {   # offline checks: what App Store processing rejects most often (on the signed .ipa when there is one, else on the archive)
  local app ipa v; app="$(echo "$ARCHIVE"/Products/Applications/*.app)"
  ipa="$(echo "$EXPORT"/*.ipa)"
  if [ -f "$ipa" ]; then rm -rf "$WORK/ipa-check"; mkdir -p "$WORK/ipa-check"; unzip -q "$ipa" -d "$WORK/ipa-check"; app="$(echo "$WORK/ipa-check"/Payload/*.app)"; fi
  local plist="$app/Info.plist"
  echo "== $app"
  for k in CFBundleIdentifier CFBundleShortVersionString CFBundleVersion MinimumOSVersion ITSAppUsesNonExemptEncryption CFBundleIconName; do
    v="$(plutil -extract "$k" raw -o - "$plist" 2>/dev/null || true)"
    # the icon name lives under CFBundleIcons (iPhone) / CFBundleIcons~ipad, not at the top level
    [ -n "$v" ] || { [ "$k" = CFBundleIconName ] && v="$(plutil -extract CFBundleIcons.CFBundlePrimaryIcon.CFBundleIconName raw -o - "$plist" 2>/dev/null || true)"; }
    printf '%-34s %s\n' "$k" "${v:-MISSING}"
  done
  echo "== usage strings"; plutil -p "$plist" | grep "UsageDescription" || echo "(none)"
  echo "== privacy manifest"; ls "$app"/PrivacyInfo.xcprivacy 2>&1 || true
  echo "== icons"; ls "$app"/AppIcon*.png 2>&1 | head -3; xcrun assetutil --info "$app/Assets.car" 2>/dev/null | grep -c '"Name" : "AppIcon"' || true
  local bin="$app/$(plutil -extract CFBundleExecutable raw -o - "$plist")"
  echo "== privacy-sensitive frameworks linked (each needs a usage string, else ITMS-90683)"
  otool -L "$bin" | grep -E "Photos\.framework|Contacts\.framework|EventKit|Speech\.framework|CoreBluetooth|CoreMotion|HealthKit|CoreLocation|AVFoundation|LocalAuthentication|UserNotifications" || true
  echo "== required-reason API symbols in the binary (declare each category in Shared/PrivacyInfo.xcprivacy)"
  nm -u "$bin" 2>/dev/null | grep -E "_mach_absolute_time|_stat$|_fstat|_lstat|_getattrlist|_statfs|_fstatfs|_systemUptime|_clock_gettime_nsec_np|volumeAvailableCapacity|_NSUserDefaults|systemUptime" || true
  echo "== signature"; codesign -dvv "$app" 2>&1 | grep -E "Authority|TeamIdentifier|Identifier=" || true
  echo "== entitlements of the signature"; codesign -d --entitlements :- "$app" 2>/dev/null | plutil -p - 2>/dev/null || true
  for x in "$app"/PlugIns/*.appex; do [ -d "$x" ] && { echo "== extension $(basename "$x")"; codesign -d --entitlements :- "$x" 2>/dev/null | plutil -p - 2>/dev/null; } || true; done  # unsigned archive: no entitlements, not a failure
  echo "== embedded profile entitlements"; [ -f "$app/embedded.mobileprovision" ] && security cms -D -i "$app/embedded.mobileprovision" | plutil -extract Entitlements xml1 -o - - | head -30 || echo "(no profile: unsigned archive)"
}

do_validate() {
  local ipa; ipa="$(echo "$EXPORT"/*.ipa)"; [ -f "$ipa" ] || { echo "no .ipa in $EXPORT: run export first" >&2; exit 1; }
  : "${ERI_ASC_KEY_FILE:?}"; : "${ERI_ASC_KEY_ID:?}"; : "${ERI_ASC_ISSUER:?ERI_ASC_ISSUER (issuer id) not set}"
  # altool looks for AuthKey_<id>.p8 in ~/.private_keys: a private temporary copy, removed on exit
  ( umask 077; mkdir -p "$HOME/.private_keys" ); ASC_P8_TMP="$HOME/.private_keys/AuthKey_$ERI_ASC_KEY_ID.p8"
  [ -e "$ASC_P8_TMP" ] && ASC_P8_TMP="" || { ( umask 077; cp "$ERI_ASC_KEY_FILE" "$HOME/.private_keys/AuthKey_$ERI_ASC_KEY_ID.p8" ); chmod 600 "$HOME/.private_keys/AuthKey_$ERI_ASC_KEY_ID.p8"; ASC_P8_TMP="$HOME/.private_keys/AuthKey_$ERI_ASC_KEY_ID.p8"; }
  if [ "$ACTION" = upload ]; then
    [ "${ERI_UPLOAD_OK:-}" = 1 ] || { echo "upload refused: set ERI_UPLOAD_OK=1 only after the owner's explicit go for this upload" >&2; exit 1; }
    xcrun altool --upload-app -f "$ipa" -t ios --apiKey "$ERI_ASC_KEY_ID" --apiIssuer "$ERI_ASC_ISSUER" 2>&1 | tee "$WORK/upload.log"
  else
    xcrun altool --validate-app -f "$ipa" -t ios --apiKey "$ERI_ASC_KEY_ID" --apiIssuer "$ERI_ASC_ISSUER" 2>&1 | tee "$WORK/validate.log"
  fi
}

case "$ACTION" in
  archive)  do_archive ;;
  export)   do_export ;;
  check)    do_check ;;
  validate|upload) do_validate ;;
  *) echo "unknown action $ACTION" >&2; exit 2 ;;
esac

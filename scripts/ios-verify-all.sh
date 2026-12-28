#!/bin/bash
# SPDX-License-Identifier: MPL-2.0
# First Mac session for the four iOS apps (docs/dev/ios-mac-verification.md is the checklist, this is its script).
# Run from anywhere inside the repository, on a Mac with Xcode, JDK 17+ and Ruby (gem `xcodeproj`):
#   scripts/ios-verify-all.sh                       # everything, Chat -> Task -> Note -> Brain -> Files
#   ONLY="chat task" scripts/ios-verify-all.sh      # a subset
#   ERI_DEV_SERVER=https://host ERI_DEV_TOKEN=... scripts/ios-verify-all.sh   # real server instead of fixtures where the app has none
#   SIM_UDID=<udid> ...                             # default: the first iPhone simulator found (booted one preferred)
# Every command and its output also go to $LOG (default build/ios-verify/verify-<time>.log): send that file back on a failure.
# It stops at the first failing command and prints it. It never commits anything. Not run on the server (Kotlin/Native needs macOS).
set -u

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ANDROID="$REPO/apps/brain-android"
IOS="$REPO/apps/brain-ios"
OUT="$REPO/build/ios-verify"
mkdir -p "$OUT"
LOG="${LOG:-$OUT/verify-$(date +%Y%m%d-%H%M%S).log}"
ONLY="${ONLY:-chat task note brain files}"
SIM_UDID="${SIM_UDID:-}"
ERI_DEV_SERVER="${ERI_DEV_SERVER:-}"
ERI_DEV_TOKEN="${ERI_DEV_TOKEN:-}"

exec > >(tee -a "$LOG") 2>&1

say() { printf '\n==== %s\n' "$*"; }

# run <command...>: echo it, run it, on failure print it and stop the whole script.
run() {
  printf '+ %s\n' "$*"
  "$@"
  local rc=$?
  if [ $rc -ne 0 ]; then
    printf '\nFAILED (exit %s): %s\nLog: %s\n' "$rc" "$*" "$LOG"
    exit $rc
  fi
}

gradle() { pushd "$ANDROID" >/dev/null || exit 1; run ./gradlew --console=plain "$@"; popd >/dev/null || exit 1; }

wanted() { case " $ONLY " in *" $1 "*) return 0 ;; *) return 1 ;; esac; }

step_env() {
  say "environment"
  run xcodebuild -version
  run xcrun simctl list devices available
  run java -version
  run ruby -v
  run ruby -e 'require "xcodeproj"; puts "xcodeproj #{Xcodeproj::VERSION}"'
  run git -C "$REPO" status --short
  run git -C "$REPO" log -1 --oneline
}

step_simulator() {
  say "simulator"
  if [ -z "$SIM_UDID" ]; then
    SIM_UDID="$(xcrun simctl list devices booted | grep -Eo '[0-9A-F-]{36}' | head -1)"
  fi
  if [ -z "$SIM_UDID" ]; then
    SIM_UDID="$(xcrun simctl list devices available | grep -E 'iPhone' | grep -Eo '[0-9A-F-]{36}' | head -1)"
  fi
  if [ -z "$SIM_UDID" ]; then echo "FAILED: no iPhone simulator found (Xcode > Settings > Platforms)"; exit 1; fi
  echo "using simulator $SIM_UDID"
  xcrun simctl bootstatus "$SIM_UDID" -b >/dev/null 2>&1 || run xcrun simctl boot "$SIM_UDID"
  run open -a Simulator
}

step_shared_base() {
  say "shared base on Kotlin/Native (sync, store)"
  gradle :core:sync:iosSimulatorArm64Test :core:store:iosSimulatorArm64Test
}

# kotlin_tests <gradle modules...> ; link_framework <module>
kotlin_tests() {
  local tasks=() m
  for m in "$@"; do tasks+=(":$m:iosSimulatorArm64Test"); done
  gradle "${tasks[@]}"
}
link_framework() { gradle ":$1:linkDebugFrameworkIosSimulatorArm64"; }

# generate_project <App>: every app is generated (not committed), ERI Chat included: the tracked ERIChat.xcodeproj has no asset
# catalog, so building it as it is gives an app WITHOUT an icon (the generator adds the AppIcon catalog, like the release script).
# The tracked project is put back at the end (restore_chat_project, also on a failure).
generate_project() {
  run ruby "$IOS/generate-xcodeproj.rb" "$1"
}
restore_chat_project() {
  git -C "$REPO" checkout -- apps/brain-ios/ERIChat.xcodeproj 2>/dev/null || true
  git -C "$REPO" clean -fdq -- apps/brain-ios/ERIChat/Assets.xcassets 2>/dev/null || true
}
trap restore_chat_project EXIT

# build_app <App> <Display name>: xcodebuild for the simulator, no signing; the Compile Kotlin phase runs Gradle.
build_app() {
  run xcodebuild -project "$IOS/$1.xcodeproj" -scheme "$1" -sdk iphonesimulator \
    -destination "platform=iOS Simulator,id=$SIM_UDID" -derivedDataPath "$OUT/derived-$1" \
    CODE_SIGNING_ALLOWED=NO build
}

# launch_app <App> <Display name> <bundle id> <launch args...>
launch_app() {
  local app="$OUT/derived-$1/Build/Products/Debug-iphonesimulator/$2.app"
  [ -d "$app" ] || { echo "FAILED: $app not found"; exit 1; }
  run xcrun simctl install "$SIM_UDID" "$app"
  xcrun simctl terminate "$SIM_UDID" "$3" >/dev/null 2>&1
  run xcrun simctl launch "$SIM_UDID" "$3" "${@:4}"
  sleep 4
  run xcrun simctl io "$SIM_UDID" screenshot "$OUT/$1.png"
  echo "screenshot: $OUT/$1.png"
}

app_chat() {
  say "ERI Chat (the control: it ran before)"
  link_framework app-ios-chat
  generate_project ERIChat
  build_app ERIChat "ERI Chat"
  launch_app ERIChat "ERI Chat" io.github.enricof64.eri.chat.ios -eriDevFixture YES -eriDevOpenChat fx-long
}

app_task() {
  say "ERI Task"
  kotlin_tests core:tasks
  link_framework app-ios-task
  generate_project ERITask
  build_app ERITask "ERI Task"
  if [ -n "$ERI_DEV_SERVER" ] && [ -n "$ERI_DEV_TOKEN" ]; then
    launch_app ERITask "ERI Task" io.github.enricof64.eri.tasks.ios -eriDevServer "$ERI_DEV_SERVER" -eriDevToken "$ERI_DEV_TOKEN"
  else
    echo "ERI Task has no fixture: set ERI_DEV_SERVER and ERI_DEV_TOKEN to launch it (installing only)"
    run xcrun simctl install "$SIM_UDID" "$OUT/derived-ERITask/Build/Products/Debug-iphonesimulator/ERI Task.app"
  fi
}

app_note() {
  say "ERI Note"
  kotlin_tests core:notes
  link_framework app-ios-note
  generate_project ERINote
  build_app ERINote "ERI Note"
  launch_app ERINote "ERI Note" io.github.enricof64.eri.notes.ios -eriDevFixture YES -eriDevOpen "Weekend trip"
}

app_brain() {
  say "ERI Brain"
  kotlin_tests core:today core:brainshell
  link_framework app-ios-brain
  generate_project ERIBrain
  build_app ERIBrain "ERI Brain"
  # the fixture only fakes the chat tab: without a server the app shows the onboarding screen
  launch_app ERIBrain "ERI Brain" io.github.enricof64.eri.brain.ios -eriDevFixture YES \
    ${ERI_DEV_SERVER:+-eriDevServer "$ERI_DEV_SERVER" -eriDevToken "${ERI_DEV_TOKEN:-x}"}
  echo "Deep link check:"
  run xcrun simctl openurl "$SIM_UDID" "brain://today"
}

app_files() {
  say "ERI Files"
  kotlin_tests core:files core:filesui
  link_framework app-ios-files
  generate_project ERIFiles
  build_app ERIFiles "ERI Files"
  # the demo (invented files, a real PDF among them) opened on its PDF; no server needed
  launch_app ERIFiles "ERI Files" io.github.enricof64.eri.files.ios -eriDevFixture YES -eriDevOpen "alice/Reports/Quarterly summary.pdf"
}

main() {
  echo "log: $LOG"
  step_env
  step_simulator
  step_shared_base
  wanted chat && app_chat
  wanted task && app_task
  wanted note && app_note
  wanted brain && app_brain
  wanted files && app_files
  say "ALL STEPS PASSED. Now look at the screens: docs/dev/ios-mac-verification.md, section 'What to look at'."
}

main "$@"

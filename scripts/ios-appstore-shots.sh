#!/bin/bash
# SPDX-License-Identifier: MPL-2.0
# ON the Mac: App Store screenshots of one iOS app, on the simulator, from the built-in fixture / demo data (invented content, no server).
# Usage:  scripts/ios-appstore-shots.sh <brain|chat|note|task|files|finance> <udid> <out-dir> [app-path]
#   <udid>: a booted 6.9-inch iPhone simulator (`xcrun simctl list devices`; App Store Connect takes 1320x2868 or 1290x2796).
#   <app-path>: the DEBUG simulator build of the app (the fixture launch arguments exist only in Debug binaries); omit if already installed.
# Output: <out-dir>/<app>-<n>-<state>.png, status bar fixed at 9:41 / full battery / full signal. Never captures the Mac's screen.
# Process and the review checklist: docs/release/app-review/ios-submission-checklist.md (section "Screenshots").
set -euo pipefail
APP=${1:?app}; SIM=${2:?udid}; OUT=${3:?out dir}; PATH_APP=${4:-}
case "$APP" in
  brain)   B=io.github.enricof64.eri.brain.ios;   ARGS="-eriDevFixture YES";;
  chat)    B=io.github.enricof64.eri.chat.ios;    ARGS="-eriDevFixture YES -eriDevFocus NO";;
  note)    B=io.github.enricof64.eri.notes.ios;   ARGS="-eriDevFixture YES";;
  task)    B=io.github.enricof64.eri.tasks.ios;   ARGS="-eriDevFixture YES";;
  files)   B=io.github.enricof64.eri.files.ios;   ARGS="-eriDevFixture YES";;
  finance) B=io.github.enricof64.eri.finance.ios; ARGS="-eriDevDemo YES";;
  *) echo "unknown app '$APP'" >&2; exit 2;;
esac
mkdir -p "$OUT"
[ -n "$PATH_APP" ] && xcrun simctl install "$SIM" "$PATH_APP"
xcrun simctl status_bar "$SIM" override --time 9:41 --batteryState charged --batteryLevel 100 --cellularBars 4 --wifiBars 3 --operatorName "" >/dev/null
trap 'xcrun simctl status_bar "$SIM" clear >/dev/null 2>&1 || true' EXIT
n=0
shoot() {  # shoot <state> [wait-seconds] [extra launch args...]
  local state=$1 wait=${2:-6}; shift 2; n=$((n + 1))
  xcrun simctl terminate "$SIM" "$B" >/dev/null 2>&1 || true
  # shellcheck disable=SC2086
  xcrun simctl launch "$SIM" "$B" $ARGS -AppleLanguages "(${LANG_CODE:-en})" -AppleLocale "${LOCALE:-en_US}" "$@" >/dev/null
  sleep "$wait"
  xcrun simctl io "$SIM" screenshot "$OUT/$APP-$n-$state.png" >/dev/null 2>&1
  echo "wrote $OUT/$APP-$n-$state.png"
}
# LANG_CODE=it LOCALE=it_IT ... for the Italian set; FR: LANG_CODE=fr LOCALE=fr_FR. Five to eight screens per app are enough (the store takes up to ten).
case "$APP" in
  brain)   shoot today 6 -eriDevTab today; shoot agenda 6 -eriDevTab agenda; shoot memories 6 -eriDevTab memories; shoot journal 6 -eriDevTab journal; shoot chat 6 -eriDevTab eri;;
  chat)    shoot list 6; shoot conversation 6 -eriDevOpenChat fx-long; shoot approvals 6 -eriDevOpenChat fx-approvals; shoot new 6 -eriDevNewChat YES; shoot settings 6 -eriDevPage settings;;
  note)    shoot list 6; shoot open 8 -eriDevOpen "Weekend trip"; shoot preview 8 -eriDevOpen "Weekend trip" -eriDevPreview YES;;
  task)    shoot today 6; shoot list 6 -eriDevView list:home;;
  files)   shoot spaces 6; shoot folder 6 -eriDevOpen "alice/Reports"; shoot pdf 8 -eriDevOpen "alice/Reports/Quarterly summary.pdf";;
  finance) shoot home 6; shoot budget 6;;
esac
echo "done: $n screenshots in $OUT. Check each one by eye: no real data, no debug banner, right language."

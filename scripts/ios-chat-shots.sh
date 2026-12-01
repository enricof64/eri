#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# ON the Mac: screenshots of the states of ERI Chat for iOS on the simulator (fixture, no server), the ones SPEC 679 / 700 / 710
# name as verified. Usage:  scripts/ios-chat-shots.sh <udid> <out-dir> [app-path]
# <udid>: a booted iPhone simulator (`xcrun simctl list devices`); <app-path>: the built "ERI Chat.app" (default: the one
# xcodebuild put in ./build/ios-verify/DerivedData). One screenshot per state, named s-<state>.png, in <out-dir>.
# Needs the app installed once (INSTALL=1 does it). Never captures the Mac's screen: only `simctl io <udid> screenshot`.
set -euo pipefail
SIM=${1:?udid}; OUT=${2:?out dir}; APP=${3:-}
B=io.github.enricof64.eri.chat.ios
mkdir -p "$OUT"
[ -n "$APP" ] && xcrun simctl install "$SIM" "$APP"
shoot() {  # shoot <name> [wait-seconds] [launch args...]
  local name=$1 wait=${2:-6}; shift 2
  xcrun simctl terminate "$SIM" "$B" >/dev/null 2>&1 || true
  xcrun simctl launch "$SIM" "$B" -eriDevFixture YES -eriDevFocus NO "$@" >/dev/null
  sleep "$wait"
  xcrun simctl io "$SIM" screenshot "$OUT/s-$name.png" >/dev/null 2>&1
  echo "wrote $OUT/s-$name.png"
}
shoot list 6
shoot list-voice 6 -eriDevFilter voice
shoot list-code 6 -eriDevFilter code
shoot list-search 8 -eriDevSearch weekend
shoot open-long 6 -eriDevOpenChat fx-long
shoot open-trip 6 -eriDevOpenChat fx-trip
shoot mail 6 -eriDevOpenChat fx-mail
shoot approvals 6 -eriDevOpenChat fx-approvals
shoot approval-single 6 -eriDevOpenChat fx-approval-single
shoot branches 6 -eriDevOpenChat fx-branches
shoot ask 6 -eriDevOpenChat fx-ask
shoot newchat 6 -eriDevNewChat YES
shoot autosend 12 -eriDevAutoSend "Hello, what can you do?"
shoot pick-photos 8 -eriDevNewChat YES -eriDevPick photos -eriDevCanned YES
shoot dictate 8 -eriDevNewChat YES -eriDevDictate done -eriDevCanned YES
shoot focus 6 -eriDevOpenChat fx-long -eriDevFocus YES
shoot airplane-open 6 -eriDevAirplane YES -eriDevOpenChat fx-long
shoot airplane-queue 10 -eriDevAirplane YES -eriDevAutoSend "Written without a connection"
shoot source-doc 8 -eriDevOpenChat fx-long -eriDevSource doc
shoot work-dialog 6 -eriDevPanel projects -eriDevWorkDialog chat
shoot page-trash 6 -eriDevPage trash
shoot page-settings 6 -eriDevPage settings

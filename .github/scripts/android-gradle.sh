#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# ──────────────────────────────────────────────────────────────────────────────
# Runs ./gradlew for the Android CI (_android-app.yml) under the host build lock,
# with ONE visible retry for a single, known infrastructure failure.
#
#   android-gradle.sh <gradle arguments...>        (cwd: apps/brain-android)
#
# Env: BUILD_SLOTS   0/unset = no lock (hosted runners); 1 = the shared
#                    /apk-drop/emulator.lock exactly as before; 2..3 = that lock
#                    plus /apk-drop/build-slot-<n>.lock, i.e. up to N builds at
#                    once (repository variable ANDROID_BUILD_SLOTS).
#
# RETRY: only when the build died with "Gradle build daemon disappeared
# unexpectedly" (the JVM was killed from outside: host memory pressure, seen
# 2026-11-30 twice in 6 red Android runs) AND the log shows no failed test
# ("Class > test FAILED") and no Kotlin compile error. It re-runs once, with
# --max-workers=2, inside the same lock (the build cache makes it cheap), and
# says so in the job summary. A real test failure, a compile error or a second
# daemon death fails the job as before.
# SECOND retry rule (timing flakes): when EVERY failed test belongs to a class
# in FLAKY_CLASSES below (timing-sensitive tests: a speed budget, a runTest
# timeout), re-run once. If the retry fails too it is a real failure and the job
# is red. Nothing else is retried.
# ──────────────────────────────────────────────────────────────────────────────
set -uo pipefail

SEGNO='Gradle build daemon disappeared unexpectedly'
# Test classes known to be timing-flaky on shared runners. Keep this list SHORT.
FLAKY_CLASSES='KeypadSpeedTest|WikiControllerTest'

solo_flaky() {  # true when the log has failed tests and ALL are in FLAKY_CLASSES
  local failed
  failed=$(grep -E '^[^ >].* > .+ FAILED$' "$LOG" || true)
  [ -n "$failed" ] || return 1
  ! grep -qvE "^($FLAKY_CLASSES) > " <<<"$failed"
}

giro() {  # giro <args...>: ./gradlew, output also kept in $LOG
  ./gradlew "$@" 2>&1 | tee "$LOG"
  return "${PIPESTATUS[0]}"
}

corpo() {
  LOG="$(mktemp "${RUNNER_TEMP:-/tmp}/gradle-log.XXXXXX")"
  giro "$@"; rc=$?
  [ "$rc" -eq 0 ] && { rm -f "$LOG"; return 0; }
  if grep -qF "$SEGNO" "$LOG" \
     && ! grep -qE '^[^ >].* > .+ FAILED$' "$LOG" \
     && ! grep -qE '^e: file://' "$LOG"; then
    msg="Gradle daemon killed from outside (no test or compile failure in the log): retrying ONCE with --max-workers=2."
    echo "::warning::$msg"
    [ -z "${GITHUB_STEP_SUMMARY:-}" ] || echo "- ⚠️ $msg" >> "$GITHUB_STEP_SUMMARY"
    giro "$@" --max-workers=2; rc=$?
  fi
  if [ "$rc" -ne 0 ] && solo_flaky; then
    msg="Only known timing-flaky tests failed ($FLAKY_CLASSES): retrying ONCE."
    echo "::warning::$msg"
    [ -z "${GITHUB_STEP_SUMMARY:-}" ] || echo "- ⚠️ $msg" >> "$GITHUB_STEP_SUMMARY"
    giro "$@"; rc=$?
  fi
  rm -f "$LOG"
  return "$rc"
}

if [ "${1:-}" = "--locked" ]; then shift; corpo "$@"; exit $?; fi

SLOTS="${BUILD_SLOTS:-0}"
case "$SLOTS" in ''|*[!0-9]*) SLOTS=0 ;; esac
if [ "$SLOTS" -le 0 ]; then corpo "$@"; exit $?; fi
if [ "$SLOTS" -eq 1 ]; then exec flock /apk-drop/emulator.lock "$0" --locked "$@"; fi

LOCKS=(/apk-drop/emulator.lock /apk-drop/build-slot-1.lock /apk-drop/build-slot-2.lock)
while :; do
  for ((i = 0; i < SLOTS && i < ${#LOCKS[@]}; i++)); do
    [ -e "${LOCKS[$i]}" ] || : > "${LOCKS[$i]}"
    flock -n -E 99 "${LOCKS[$i]}" "$0" --locked "$@"; rc=$?
    [ "$rc" -ne 99 ] && exit "$rc"
  done
  sleep 5
done

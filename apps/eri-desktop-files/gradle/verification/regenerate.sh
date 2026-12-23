#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Regenerates gradle/verification-metadata.xml of the Mac app. Any machine with JDK 17 does (a Mac or Linux): the native runtimes of
# macOS arm64 and Linux x86_64 are both resolved (`allDesktopOs` in build.gradle.kts).
#
#   bash gradle/verification/regenerate.sh        (anywhere; it moves to apps/eri-desktop-files)
#
# Gradle merges into the existing file (it never drops an entry): re-running after a version bump only adds. Delete the file first to
# drop stale entries. A CLEAN Gradle home is required (a warm one leaves entries out): set GRADLE_USER_HOME yourself at your own risk.
set -uo pipefail
cd "$(dirname "$0")/../.."
export GRADLE_USER_HOME="${GRADLE_USER_HOME:-$(mktemp -d "${TMPDIR:-/tmp}/gradle-verify-XXXXXX")}"
echo "Gradle home: $GRADLE_USER_HOME (delete it when done)"
../brain-android/gradlew -I gradle/verification/resolve-all.init.gradle --no-daemon --continue --console=plain \
  --write-verification-metadata sha256 \
  resolveAll compileKotlinJvm jvmTest

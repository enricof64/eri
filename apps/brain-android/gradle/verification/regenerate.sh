#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Regenerates gradle/verification-metadata.xml. Run it on a Mac (Apple Silicon) with JDK 17 and the Android SDK
# (ANDROID_HOME): the iOS tasks need Xcode. See docs/dev/gradle-dependency-verification.md.
#
#   bash gradle/verification/regenerate.sh        (cwd: apps/brain-android)
#
# Gradle merges into the existing file (it never drops an entry), so re-running after a version bump only adds.
# Delete the file first to drop stale entries. A task that fails (tests, lint) does not matter here, a task that
# does not RUN does: read the "BUILD FAILED" cause before committing.
set -uo pipefail
cd "$(dirname "$0")/../.."
# A CLEAN Gradle home is required: Gradle writes a checksum only for what it downloads or resolves in this very
# build, so a warm ~/.gradle (cached module metadata) silently leaves entries out (seen: a plugin-classpath pom).
# Set GRADLE_USER_HOME yourself to reuse one, at your own risk.
export GRADLE_USER_HOME="${GRADLE_USER_HOME:-$(mktemp -d "${TMPDIR:-/tmp}/gradle-verify-XXXXXX")}"
echo "Gradle home: $GRADLE_USER_HOME (delete it when done)"
INIT=gradle/verification/resolve-all.init.gradle
# Every module's test, lint and debug build; the release (R8) build of the apps CI publishes; the iOS klibs.
./gradlew -I "$INIT" --no-daemon --continue --max-workers=3 --console=plain \
  -Dorg.gradle.jvmargs="-Xmx7g -XX:MaxMetaspaceSize=1g -Dfile.encoding=UTF-8" \
  --write-verification-metadata sha256 \
  resolveAll testDebugUnitTest lintDebug assembleDebug \
  :app-chat:assembleRelease :app-notes:assembleRelease :app-tasks:assembleRelease :app-phone:assembleRelease \
  compileKotlinIosSimulatorArm64 compileKotlinIosArm64 compileTestKotlinIosSimulatorArm64 compileCommonMainKotlinMetadata

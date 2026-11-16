#!/bin/bash
# Xcode "Compile Kotlin" build phase: builds and embeds the Kotlin framework of the iOS app
# (the Gradle module in $1, default :app-ios-chat) for the platform Xcode is building (env vars come from Xcode).
# JAVA_HOME and ANDROID_HOME: use the ones already set, else the toolchain of this machine
# (~/toolchains/jdk, ~/toolchains/android-sdk) or the system JDK; Gradle needs an Android SDK to configure the project.
set -euo pipefail
cd "$(dirname "$0")/../../brain-android"
if [ -z "${JAVA_HOME:-}" ] || [ ! -x "$JAVA_HOME/bin/java" ]; then
  if [ -x "$HOME/toolchains/jdk/Contents/Home/bin/java" ]; then export JAVA_HOME="$HOME/toolchains/jdk/Contents/Home"
  elif /usr/libexec/java_home >/dev/null 2>&1; then export JAVA_HOME="$(/usr/libexec/java_home)"; fi
fi
if [ -z "${ANDROID_HOME:-}" ] && [ -d "$HOME/toolchains/android-sdk" ]; then export ANDROID_HOME="$HOME/toolchains/android-sdk"; fi
./gradlew "${1:-:app-ios-chat}:embedAndSignAppleFrameworkForXcode"

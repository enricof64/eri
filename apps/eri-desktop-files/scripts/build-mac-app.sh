#!/bin/bash
# SPDX-License-Identifier: MPL-2.0
# Builds ERI Files for the Mac: the sync engine (Rust, release) is copied into the app's resources, then Compose Desktop packages
# the .app. Run it on a Mac (Apple silicon) with a JDK 17 and the Rust toolchain of rust/rust-toolchain.toml.
#   apps/eri-desktop-files/scripts/build-mac-app.sh            -> build/compose/binaries/main/app/ERI Files.app
# The app is NOT signed or notarised here (that needs the Developer ID of the owner): macOS asks to confirm the first start.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
repo="$(cd "$here/../.." && pwd)"
( cd "$repo/rust" && cargo build --release --locked -p eri-sync-fs )
mkdir -p "$here/resources/macos-arm64"
cp "$repo/rust/target/release/eri-sync" "$here/resources/macos-arm64/eri-sync"
chmod 755 "$here/resources/macos-arm64/eri-sync"
cd "$here"
../brain-android/gradlew --console=plain createDistributable
# the packager copies resources without the execute bit: the app looks for an executable eri-sync
chmod 755 "build/compose/binaries/main/app/ERI Files.app/Contents/app/resources/eri-sync"
echo "Built: $here/build/compose/binaries/main/app/ERI Files.app"

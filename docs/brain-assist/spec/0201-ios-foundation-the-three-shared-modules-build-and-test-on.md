## 201. iOS foundation: the three shared modules build and test on iOS (2026-11-15, branch `feat/ios-kmp`)

- **Targets**: `brain.kmp.library` (apps/brain-android/build-logic) now also declares `iosArm64()` and `iosSimulatorArm64()`.
  They build only on macOS; on Linux they stay disabled (`kotlin.native.ignoreDisabledTargets`), so the Android build and CI do not change.
- **Measured** on a Mac (Xcode 26.6, Kotlin 2.4.21): `:core:model` (198 tests), `:core:network` (379) and `:core:assist` (406)
  compile for the simulator and the device and pass on the iOS simulator; the Android unit tests of the same modules still pass (199/391/407).
- **iOS actuals** (`core/network/src/iosMain`): Ktor Darwin engine, `secureRandomBytes`/`sha256` (Security, CommonCrypto),
  `KeychainSecretStorage` (generic-password items; an access group shares the login between apps once the paid developer
  program exists) and `UserDefaultsKeyValueStorage` (optional App Group suite).
- **Common-code fixes the iOS compiler found**: `String.format` (JVM-only) in `Automation.kt` and `WorkProjectRules.kt`,
  `HashMap.putIfAbsent` in `ContactNavigation.kt`, and a real defect in `CodeApi.events`: it emitted from inside
  `HttpStatement.execute`, which the Darwin engine resumes on another dispatcher (flow-invariant violation) — now a `channelFlow`.
- **Not done yet** (next steps): Compose Multiplatform for `core:designsystem` and `core:onboarding` (`android.graphics` in
  `VoiceOrb.kt`, `ThemeSettings.kt`, `FileBrowser.kt`), a shared SQLite layer for Notes/Tasks/Messaggi, the iOS app shells,
  background sync and push. Out of v1: offline Gemma/sherpa, Android Auto/CarPlay, phone tools.
- Building iOS needs macOS + Xcode; the Mac builds from an rsync copy (no Git credentials there).


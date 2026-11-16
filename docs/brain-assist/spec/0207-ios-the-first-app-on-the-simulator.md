## 207. iOS: the first app on the simulator (2026-11-15, branch `feat/ios-app-chat`)

- `apps/brain-android/app-ios-chat` (`:app-ios-chat`): a Kotlin Multiplatform module with iOS targets only (`ERIChatShared`, a static framework). Its Compose UI is in
  `commonMain` (`ChatApp`: ERI's orb in every mode on the shared design system) and `iosMain` exposes `MainViewController()` (`ComposeUIViewController`).
- `apps/brain-ios`: the Xcode project of «ERI Chat» (SwiftUI shell that hosts the Compose view; bundle id `io.github.enricof64.eri.chat.ios`, iOS 16+, iPhone). Its first build
  phase runs `scripts/build-kotlin.sh` (Gradle `embedAndSignAppleFrameworkForXcode`). `generate-xcodeproj.rb` writes the project (`xcodeproj` gem from CocoaPods; no third-party
  binary is downloaded); the generated project is committed. The simulator slice is arm64 only (`EXCLUDED_ARCHS` x86_64).
- Checked on a Mac (Xcode 26.6, iPhone 17 Pro simulator, iOS 26.4): the app builds, installs, launches, and the orb renders and animates. Not checked: a physical iPhone (needs signing; a
  free account gives 7-day profiles), dark mode, the haptic tick, the touch ripples.
- Compose Multiplatform checks `Info.plist` on iPhone and aborts a few seconds after the first frame if `CADisableMinimumFrameDurationOnPhone` is missing (found by a crash report
  of the first build: the app drew, then died). `ERIChat/Info.plist` carries the key; after the fix the app ran for over a minute with the orb animating and no new crash report.
- Build: `xcodebuild -project apps/brain-ios/ERIChat.xcodeproj -scheme ERIChat -sdk iphonesimulator -destination 'platform=iOS Simulator,id=<udid>' CODE_SIGNING_ALLOWED=NO build`
  (needs a JDK and an Android SDK for Gradle: the script falls back to `~/toolchains/jdk` and `~/toolchains/android-sdk`).
- Next: Geist fonts from the bundle, `core:onboarding` on Compose resources, the real chat screen, the voice path, the shared Notes/Tasks store.


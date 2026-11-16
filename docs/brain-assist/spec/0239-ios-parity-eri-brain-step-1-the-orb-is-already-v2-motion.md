## 239. iOS parity, ERI Brain, step 1: the orb is already v2; motion tests in common code and a common `NavOrb` (2026-11-16, branch `feat/ios-parity-brain-1`)

- **Finding:** the iOS apps already draw EriOrb v2. §205 moved the whole motion model (`OrbMode`, `VoiceOrbMotion`, `VoiceVisuals`, `OrbStyle`, `ConicMath`) to
  `:core:designsystem` commonMain, and `VoiceOrbPlatform.ios.kt` repeats `AndroidOrbPainter` layer by layer (halo, rings, voice and tap ripples, thinking comets,
  living core with conic fill, plasma, specular, light-theme shadow, «on the phone» contour). What the owner saw as «no orb v2 on Brain» is that the iOS Brain
  shell never showed it: a Material `NavigationBar` with an icon, no orb in Today. Step 2 puts it there.
- `:core:designsystem` gets `commonTest` (`kotlin("test")`): `VoiceOrbMotionCommonTest` (Android's `EriOrbMotionTest` without its `ThemeSettings` line, which is androidMain)
  and `VoiceOrbSmoothingCommonTest` (the pure tests of app-chat's `VoiceOrbMotionTest`: level, smoothing, glide, haptic rule, throttle, bounds, context ring). They run
  as JVM tests and as `iosSimulatorArm64Test`. The Android originals stay.
- `NavOrb` (public, `ui.components`): the nav-bar orb as a button, the same gesture loop as Android's `HomeScreen.NavOrb` (tap, hold 450 ms = talk with a haptic tick,
  press swells the core). Additive; Android keeps its own internal copy for now.
- **Checked:** JVM tests (18 new) green; `compileKotlinIosSimulatorArm64` and `:androidApp`/`:app-chat` `compileDebugKotlin` green on Linux.


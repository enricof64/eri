## 205. iOS: the voice orb in common code (2026-11-15, branch `feat/ios-orb`)

- `VoiceOrb.kt` is split: `commonMain` has the motion model (`OrbMode`, `VoiceOrbMotion`, `VoiceVisuals`, `OrbStyle`, `ConicMath`), `rememberVoiceVisuals`,
  the composables (`VoiceOrb`, `EriOrb`, `EriHero`, `VoiceWaveform`) and the previews; the platform supplies five things through `expect`:
  `reducedMotion()`, `rememberScreenVisible()`, `rememberPowerSaver()`, `rememberHapticTick()` and `OrbPainter`.
- Android: unchanged drawing (`AndroidOrbPainter`, native paints and shaders) behind the `actual` (`VoiceOrbPlatform.android.kt`).
- iOS: `OrbPainter` draws with Compose calls (radial gradients, `BlendMode.Screen`, clip path, stroke arcs); the conic fill is a sweep gradient rotated
  inside the clipped core (Android keeps a bitmap shader to avoid a 1 px seam), and the light theme's shadow is a translucent radial gradient.
  Reduced motion, low power mode and a light haptic impact come from UIKit/Foundation.
- Checked on a Mac: the module compiles for the iOS simulator and device; Android lint, assemble and unit tests of every app that uses the design system pass.
  Not checked: how the iOS orb looks on a device (no screenshot test yet).


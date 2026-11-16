## 204. iOS: the design system is Compose Multiplatform (2026-11-15, branch `feat/ios-compose`)

- `:core:designsystem` is now a Kotlin Multiplatform library (`brain.kmp.library` + the Compose Multiplatform plugin 1.11.1, Kotlin 2.4.21):
  theme, tokens, charts, Markdown rendering, cards and chips are in `commonMain` and compile for Android and iOS; every Android app still builds
  and its unit tests pass.
- Platform code stays in `androidMain`: `VoiceOrb` (the orb is drawn with `android.graphics` paints and shaders), `ThemeSettings` (edge-to-edge system bars),
  `ThemePicker`, `FileBrowser` (bitmaps, back handler), `FileDownloads` (DownloadManager). Two `expect`s in common code: `BrainFonts` (Geist from
  Android resources; a system-font placeholder on iOS until the TTFs are loaded from the bundle) and `currentHourOfDay()`.
- Icons: `material-icons-extended` is frozen at 1.7.3 for Compose Multiplatform; the icons are plain `ImageVector`s, so the Android apps keep using it through this module.
- Previews in common code use `org.jetbrains.compose.ui.tooling.preview.Preview`.
- **Next**: an iOS implementation of the orb (Compose `DrawScope`: radial and sweep gradients, `BlendMode.Screen`) next to the Android one; `:core:onboarding`
  (strings are Android resources, QR scan, OIDC, share intents) needs its UI strings moved to Compose resources before it can go to iOS.


## 213. iOS: Geist fonts from the app bundle (2026-11-15, branch `feat/ios-fonts`)

- `BrainFonts` on iOS now loads Geist and Geist Mono from the app bundle (`NSBundle` → bytes → Compose `Font(identity, data, weight)`), at first use; a font missing from the bundle falls back to the system
  family. The TTFs are the files Android bundles (`core/designsystem/src/androidMain/res/font`, single source): `apps/brain-ios/generate-xcodeproj.rb` adds them as Xcode resources.
- Checked on the iPhone 17 Pro simulator: the bundle holds the 7 TTFs, the app runs without a crash report, and the screenshot shows Geist glyphs instead of the system font.


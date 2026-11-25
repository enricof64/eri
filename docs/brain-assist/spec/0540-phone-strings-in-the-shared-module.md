## 540. ERI Telefono: screenshot harness and strings in `:core:phone` (2026-11-25, branch `refactor/phone-share-1`)

First step of the audit `audit-messaggi-phone-20261125` for `:app-phone`: what is portable moves to `commonMain` so the repo has one shape for every app. iOS Phone is NOT planned (no dialer role, no `InCallService`, no call log on iOS): the shared module exists for coherence and for the pieces ERI Brain/Messaggi may want (contact model, T9, DialPlan). No visible change on Android; no function removed.

### 540.1 Screenshot harness
`:app-phone` had no way to prove «not a pixel changed». `PhoneParityTest` (in `src/testDebug/.../parity`, excluded from every normal run like the other apps) renders the 32 `@Preview` functions of `ui/*Preview.kt` at the size and background of their annotation, in en and it: 64 shots (`./gradlew :app-phone:recordParityShots -Pparity.out=DIR`). The previews became `internal` so the test can call them; `app-phone/tools/gen_parity_test.py` regenerates the test.

### 540.2 `:core:phone` (new module)
KMP + Compose Multiplatform (`brain.kmp.library`), namespace `io.github.enricof64.eri.core.phone`, Res class `io.github.enricof64.eri.phone.resources` (public: `:app-phone` reads it). In this step it holds only `composeResources` (`values/phone_strings.xml`, `values-it/phone_strings.xml`). No iOS app consumes it; the iOS targets come from the convention plugin and are not compiled on Linux. Shared build file change: one `include(":core:phone")` and one comment line in `settings.gradle.kts`.

### 540.3 Strings
230 of the 331 keys move (en + it), by `app-phone/tools/move_strings_to_phone.py` (the Chat script, re-runnable): every use is `stringResource` / `pluralStringResource`, no `formatted="false"`, only positional `%N$s`. Call sites `R.string.x` become `Res.string.x` (15 files). 101 keys stay in `res/` because something reads them with `getString` / `@StringRes` (notifications, in-call service, receivers, the manifest label) or passes the id to a helper; they can move when their readers do. Bare `%d`/`%s` became `%1$d`/`%1$s` and `%%` became `%`, as in Chat.

### 540.4 Checked
- Resolved text of the 460 moved entries compared with the old XML by a second, independent decoder: 0 differences.
- The 64 shots rendered before and after: byte-identical (`cmp`); en and it shots differ from each other (except 5 screens with no translated text), so the Italian path is exercised.
- `:core:phone:compileCommonMainKotlinMetadata`, `:app-phone:testDebugUnitTest`, `:app-phone:lintDebug`, `:app-phone:assembleDebug`; `scripts/spec-sections.py`.

### 540.5 Not checked
- iOS compilation of `:core:phone` (no Mac); on-device behaviour (nothing was run on an emulator).

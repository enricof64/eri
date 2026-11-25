## 541. ERI Telefono: the domain moves to `:core:phone` (2026-11-25, branch `refactor/phone-share-2`)

Step 2 of the audit for `:app-phone`, on top of §540. The pure rules of the dialer move to `commonMain`; no visible change on Android, no function removed. iOS Telefono is still not planned: the move is for the shape of the repo (one place for portable code), and for pieces ERI Brain / Messaggi may reuse.

### 541.1 What moved
18 of the 20 files of `phone/domain/` (1,845 lines) go to `:core:phone` `commonMain`, same package: `CallModel` (states, `CallUi`, `SimPicker`, `Dtmf`, `Adts`), `DialPlan`, `ExternalCall`, `ShellChat`, `T9`, `Recents` + `AfterCall`, `ContactDraft` / `ContactView` / `ContactPicker`, `CallMotion` (`RingPulse`, `SwipeAnswer`), `CallRing`, `InCallMotion`, `Readiness`, `Recording`, `Sim`, `Voip`, `BriefText`, `AfterCallLedger`. Ten test files and `RecentsTest` (all but the weekday-name test, which needs the platform and sits in `androidUnitTest`) move to `commonTest`.

### 541.2 What changed in the code, and why it is the same
- `Recents`: `java.time` becomes kotlinx-datetime (`TimeZone`, `LocalDate`, `daysUntil`); the day of a call, «yesterday» and «2..6 days ago» are the same calendar arithmetic. `weekdayName` takes a language tag instead of a `java.util.Locale` (default: the device language). `duration()` pads by hand instead of `"%d:%02d".format` (not in KMP). `AfterCall.memoryText` takes a kotlinx `LocalDate` (same ISO text); `PhoneViewModel` passes `Clock.System.todayIn(TimeZone.currentSystemDefault())`.
- Two `expect`/`actual` (`domain/Platform.kt`): `foldAccents` (T9; Android actual is the old `Normalizer` NFD line) and `weekdayDisplayName` (Android actual: `java.time.DayOfWeek.getDisplayName`, as before). The iOS actuals are explicit stubs (lowercase only; English weekday name): iOS Telefono is not planned, the stubs only keep the iOS targets compiling.
- `ContactDraft`: `putIfAbsent` becomes `if (it !in merged) merged[it] = …`. `T9` imports `kotlin.jvm.JvmName`.

### 541.3 Left in `:app-phone` on purpose
- `CallOrigin` (the screen-origin memory: access-ordered `LinkedHashMap` + `@Synchronized`, JVM-only; same package, own file) and `Safety`, `SimulatorGate` (they name `SecurityException`, the way Android refuses a platform call).
- Tests of those (`CallMotionTest`, `SafetyTest`, `SimulatorGateTest`), tests that read the manifest or `ui` (`Round3Test`, `KeypadSpeedTest`, `InitOrderTest`), `CallModelTest` (compares with `android.telecom.Call` constants) and the `ChannelStore` codec test (`ChannelCodecTest`, cut out of `RecentsTest`).
- `PhoneViewModel`, the `data/` stores and all screens (steps 3 and 4).

### 541.4 Checked
- `:core:phone:compileCommonMainKotlinMetadata` (compiles `commonMain` against the common stdlib: it is what caught `putIfAbsent`, `SecurityException`, `JvmName`), `PureCommonMainTest` for the module, `:core:phone:testDebugUnitTest` + `:app-phone:testDebugUnitTest` (112 tests: the 111 of before + the new `PureCommonMainTest`; none dropped), `:app-phone:lintDebug`, `:app-phone:assembleDebug`.
- The 64 parity shots of §540: byte-identical to those taken before §540.
- `scripts/spec-sections.py`.

### 541.5 Not checked
- iOS compilation (no Mac): the iOS actuals and `Regex`/`@Volatile`-style details are only checked by the common metadata compile. Behaviour of the dialer on a device (calls, T9 on a real address book).

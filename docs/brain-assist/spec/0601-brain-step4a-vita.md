## 601. ERI Brain for Android: Finanza, Salute and Sistema move to `:core:brainshell` (2026-11-26, branch `refactor/brain-step4a-vita`)

Step 4, part A, of the `androidApp` code-sharing plan (`_plans/audit-androidapp-20261125.md`), after 520, 550-552 and 562. Same method: the shared side grows to the superset of what Android does, Android draws the shared screen, the Android copy goes. iOS's light twins of the three sections (`FinanceSection`, `HealthSection`, `SystemSection` in `LifeSections.kt`) are gone; `CallsSection` stays there.

### 601.1 What moved
- **Screens** (`:core:brainshell` `sections/`): `FinanceScreen.kt` (net worth, chart with the 1M-2A chips, groups, accounts, «show zero accounts»), `HealthScreen.kt` (rings, recovery / sleep / strain cards, week bars, trend charts), `SystemScreen.kt` (ERI status with «Sync», services, memories per person, connectors, links and features). Verbatim from Android except for the seams below. They use the designsystem charts that were already shared (`LineChart`, `RingGauge`, `StatTile`, `ShareBar`).
- **Controllers** (`LifeControllers.kt`): `FinanceController` (period + one cached answer per period), `HealthController`, `SystemController` (loads the integrations quietly next to the status); all with `start`, `reset`, `reload`, `preview`. `Loader` got `reset()` and `preview()`.
- **Port** (`LifeBackend.kt`): `finance(days)`, `health(limit)`, `system()`, `integrations()`. `ApiLifeBackend` is the real one; `SectionsLifeBackend` reads a plain `SectionsBackend` (fakes, dev fixture). `SectionsBackend.lifePort` is the default member, as `memoriesPort`.
- **Formats** (`LifeFormat.kt`): `Money` and `fmt1` (were in the deleted Android files; `AndroidTodayFormats` now imports them from here), `formatCount`, relative day, short date, local time and narrow weekday on `kotlinx-datetime` and the shared month / weekday arrays: no `java.time`. The one platform piece is `expect fun formatDecimal(v, fractionDigits, grouping)`: Android's `actual` makes the same two calls the old code made (`NumberFormat` for sums, `String.format` for scores and percentages, both with `Locale.getDefault()`); iOS's uses `NSNumberFormatter` (half-even for sums, half-up for scores, as the two Android calls round).
- **Strings**: 90 keys `life_*` in `brain_strings_life.xml`, English and Italian. These screens had no `R.string` (their text was Italian in code, listed in `i18n-baseline.txt`: 31 lines gone), so `move_strings_to_shared.py` had nothing to move; the Italian is word for word Android's. Plurals for the counts. Old `sec_finance_*`, `sec_health_*` (except titles), `sec_system_*` and `fin_*` keys are gone with iOS's twins.
- **Android**: `FinanceScreen.kt` (278 lines), `HealthScreen.kt` (260) and `SystemScreen.kt` (303) became `LifeScreens.kt` (about 95 lines): the three view models holding the controllers (kept for the design gallery and the parity shots), the app version and the browser intent (https only).
- **iOS** (`BrainShell`): the three sections draw the shared screens through `SectionLoaders.finance / health / system`; links open with `LocalUriHandler`.

### 601.2 Choices
- `appVersion` and `openUrl` are slots of `SystemScreen` (Android: `BuildConfig`, an Intent; iOS: the app version of its env, the URI handler).
- Health history: one length for both, **60 days** (Android's; iOS asked 14).
- `IntegrationsUi` (state names, «Configurato in …», group titles) lives in `:core:model` and is Italian only: left alone, so English still shows those words there. Same for the server's own texts.

### 601.3 Differences, on purpose
1. **English no longer shows Italian** in the three screens (titles, card names, «FC a riposo», «Sincronizzo…», «Mostra anche N conti a zero», the period chips 1A / 2A become 1Y / 2Y). Italian is the same as before; the `-en` shots change, the `-it` ones do not.
2. «Mostra anche 1 conti a zero» is now «1 conto» (plural).
3. Document counts and memories per person use the locale's thousands separator: English «1,284» (was «1.284» in every language).
4. Loading and failure are the shared ones (five grey lines; a title and sentence per kind of failure instead of «Finanza non disponibile» and the raw message); the loader has the 15 s UI timeout; a refresh that fails keeps the rows. Transient states, not in the shots.
5. iOS: Finanza gets the chart with periods, the breakdown bar, the accounts list; Salute the recovery / sleep / strain cards and bars; Sistema the status card with «Sync», the memories per person and the links card. Sums read «12,345 €» in English (the Android form), not «€12,345». Salute loads 60 days.
6. Rounding of exact halves in sums on Android is unchanged (it is the same call).

### 601.4 Checked
- `BrainParityTest`-style shots for the three states, light / dark, en / it, at the phone's height and on a tall screen (`LifeParityTest`, `LifeTallParityTest`: 24 PNG), recorded on `origin/main` (commit before the move) and after it, the same day, one after the other. Results in the PR.
- `:core:brainshell:testDebugUnitTest` (new `LifeControllersTest`), `:androidApp:testDebugUnitTest`, `:androidApp:lintDebug`, `:core:brainshell:lintDebug`.
- iOS klibs on this host (see the PR).

### 601.5 Not checked
- No emulator; no iOS simulator: the three screens and `NSNumberFormatter` on a device, the browser opening from Sistema.
- Failure and loading states are not in the shots.

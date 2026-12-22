# ERI Finance app (scaffold, slice R-app 0)

ERI Finance is a standalone mobile app (Kotlin Multiplatform, Android and iOS) for the Finance view of the ERI server. This
page is the architecture of the scaffold and the roadmap of the slices that grow it. It follows the pattern of the other
single-purpose apps (ERI Task, ERI Note) and of the ERI Files app (`docs/dev/eri-files-app.md`): a contract module, a shared UI
module, an Android host, an iOS host, a catalog entry with **release off**. All figures in this page and in the demo are invented.

The scaffold is deliberately small: it reuses what the server contract and the ERI Brain Finance section already have, and adds
only what a standalone app needs. The product plan and the server slices (R4, C8-a, R7, ...) are in
`docs/dev/eri-finance-plan.md` (PR #187, not merged yet); the contracts are `docs/brain-assist/spec/0900-finance-read-contract.md`, `0905`-`0908`,
`0917`, `0923`.

The Budget, cash-flow, spending, split and Beni screens (slice R-app 1) and their audit are in `docs/dev/eri-finance-app-budget.md`.

## What already existed, and what this adds

| Piece | State before | This PR |
|---|---|---|
| `:core:finance` (contract models, read client, repository with offline copy, controllers, demo source, household rules) | built (SPEC 905) | **extended**, not duplicated: `FinanceSchema` (SQLite v1) + `SqlFinanceCache`, `FinanceSection` / `visibleSections` |
| `:core:brainshell/finance` (Today, Portfolio, Budget, Household screens) | built, `internal`, tied to ERI Brain's shell | **untouched** (see "Follow-ups") |
| `:core:financeui` | none | new: the standalone screens, the gate, the demo, i18n it/en |
| `:app-finance` | none | new: Android host, `io.github.enricof64.eri.finance`, label "ERI Finance" |
| `:app-ios-finance` + `apps/brain-ios/ERIFinance` | none | new: Kotlin framework + SwiftUI host, bundle `io.github.enricof64.eri.finance.ios` |

There is no second backend interface and no second set of models: the "backend" of the app is `FinanceSource` (`FinanceApi` for the
server, `FinanceDemoSource` for the demo), and the models are the contract's.

## How the phone reaches the data

```
ERI Finance app ──HTTPS, Bearer token of the profile──▶ brain-assist  GET /v1/finance/view/<path>  (and PUT household/consent)
                                                          └─▶ finance service  /app/view/v1/<path>   (internal, person token header)
```

- The profile (server address + token) is the same machinery as the other ERI apps: `:core:onboarding` (`OnboardingScreen`,
  `OnboardingViewModel`, QR invitation, token) over `BrainRepository` / `PersistentProfileStore`. On Android the token is encrypted
  with the app's own Keystore key; on iOS it is in the Keychain. The app does **not** join the shared login of the other apps.
- Reads go through `FinanceApi` (GET only, only the paths of the contract, an unknown path is refused before it leaves the phone).
  The only write is the person's own household sharing switch (`PUT household/consent`), never optimistic.
- The server decides what a person sees: finance routes are person-token only; another person's data answers 404, and the household
  models have no field for another adult's accounts, movements or categories (SPEC 917).

### Capability negotiation

There is no new mechanism: the server already says what it can do in `status.capabilities` and `meta.capabilities`, and a switched-off
view answers `finance.view_disabled`. `visibleSections(status, demo)` turns that into the list of sections the app shows (today
HOME, and FAMILY only when the server says a household is set up). A section or block the server cannot supply is **hidden or
written as "not available"**, never drawn as zero or as an empty chart. A server that is off, or has nothing linked, shows its reason
full screen (`StateCard`), not an error.

## The screens (`:core:financeui`)

| Screen | What it shows | State holder |
|---|---|---|
| Gate (`FinanceApp`) | lock hook, then demo or the active profile, else the shared onboarding with a visible **Try the demo** button (needs no server) | `FinanceAppEnv` |
| Home (personal) | net worth with its basis line (what it includes and leaves out, source, date) and the three total views; accounts grouped by kind with balances | `TodayController`, `PortfolioController` |
| Account detail | a bank account: balance, in/out, transactions by day; an investment account: value and holdings | `PortfolioController` (`open` / `close`) |
| Family | per-person totals (a person who did not share has no figure, never a zero), joint accounts (counted or not), and the person's own sharing switch | `HouseholdController` |
| States | loading, switched off, nothing linked, refused sign-in, app too old for the server, unreachable with retry, and the **offline** banner ("saved 3 days ago") | `FinanceRepository` |

Design system tokens (`BrainTheme`, `Space`, `BrainType`, `BrainCard`) come from `:core:designsystem`. Texts are Compose resources
(`composeResources/values`, `values-it`); the number separators and the symbol position are resources too, so it/en are one
mechanism. The module does not depend on `:core:brainshell` (that would drag chat, assistant and tasks into a finance-only app).

### Demo mode (also the App Review demo)

"Try the demo" on the connect screen opens the same screens over `FinanceDemoSource`: the contract's example answers with invented
numbers and a two-person household (Alice, Bob, one joint account). It uses its own owner and a memory cache, so nothing is sent
anywhere, nothing is written to the phone and it cannot be confused with a real profile; a banner says so on every screen and
"Leave the demo" returns to the connect screen. Launch arguments for screenshots: Android `am start ... --ez demo true`, iOS debug
builds `-eriDevDemo YES`.

## Privacy

- Financial data goes from the server to the phone and nowhere else. No analytics, no crash reporter, no logging of payloads
  (`:core:finance` has a test that bans logging calls).
- **Android**: `FLAG_SECURE` is set on the window before the first frame (no screenshots, no screen recording, blank recents
  thumbnail; a test pins the order); `allowBackup=false` and every domain excluded from cloud backup and device transfer; the cache
  lives in `noBackupFilesDir`.
- **iOS**: the cache directory is excluded from backups (`NSURLIsExcludedFromBackupKey`); no push, so no balance ever goes through
  a notification; no share extension, no widget.
- The cache is a copy of the server's answers, one SQLite file per profile (`FinanceSchema` v1: one table `payload(key, json,
  saved_at)`, keys are `<owner>|<path>?<query>`). Signing out deletes the file. It is a disposable cache: a schema change drops it.
  It is not encrypted beyond the platform's sandbox and device lock (a decision for a later slice, together with the app lock).
- **App lock**: `AppLock` is a hook. The gate already waits for `unlock()` before drawing a figure; the shipped hosts pass
  `AppLock.None`. R-app 2 plugs BiometricPrompt (Android) and LocalAuthentication (iOS, with `NSFaceIDUsageDescription`).

## Modules and CI

```
:app-finance      ──► :core:financeui, :core:finance, :core:onboarding, :core:designsystem, :core:network, :core:store
:app-ios-finance  ──► the same, iOS targets only (framework ERIFinanceShared)
:core:financeui   ──► :core:finance, :core:network, :core:designsystem, :core:onboarding   (Compose Multiplatform)
:core:finance     ──► :core:network, :core:store                                             (no UI)
```

- `.github/android-apps.json`: entry `eri-finance` (`release: false`, `github_release: false`): tests and lint of `:core:finance`,
  `:core:financeui` and `:app-finance` run on every change; the debug APK is built like ERI Auto's. The other entries exclude the new
  directories from their release paths, so a Finance change releases no other app.
- `.github/ios-apps.json` is generated by `.github/scripts/ios-catalog.py`: the `finance` entry comes from `UNRELEASED` and carries
  `"github_release": false`, which the shared planner skips: no tag, no TestFlight attempt. To release it later move it to `APPS`.
- `.github/workflows/ios-compile-linux.yml` compiles `:core:financeui` and `:app-ios-finance` klibs on Linux.
- `apps/brain-ios/generate-xcodeproj.rb`: row `ERIFinance` with `push: false` (no `aps-environment`, no Notification Service
  Extension). The project is generated on the Mac, not committed.

Tests (all JVM, CI-runnable): the client against a mock server, the repository and controllers (existing, `:core:finance`), the
SQLite cache on the real framework SQLite (Robolectric), `visibleSections`, number formatting it/en, the demo session end to end
(net worth, accounts, a bank account with transactions, the family view with a person who did not share), `FLAG_SECURE`, and the
sign-out cleanup.

## What the Mac worker must verify (iOS)

```sh
cd apps/brain-android
./gradlew :core:financeui:iosSimulatorArm64Test :core:finance:iosSimulatorArm64Test
./gradlew :app-ios-finance:linkDebugFrameworkIosSimulatorArm64
cd ../brain-ios && ruby scripts/generate_xcodeproj_test.rb       # the generator's push logic changed (`push: false` per app): ERIFinance has no test yet
ruby generate-xcodeproj.rb ERIFinance                            # then build ERIFinance.xcodeproj for a simulator
# scripts/ios-verify-all.sh has no ERIFinance entry yet: add it with the first Mac run
xcrun simctl launch <udid> io.github.enricof64.eri.finance.ios -eriDevDemo YES     # the demo, for screenshots
```

Check: the connect screen shows **Try the demo**; the demo opens Home, an account detail and Family; Italian strings; the cache
folder `Application Support/ERIFinance` exists after a real login and is gone after sign out; the app icon is missing until
`design/icons/options/png/B-orb-finance-dark.png` exists (the generator skips it). A SQLite iOS test of `SqlFinanceCache` is not
written yet (`:core:store` has the iOS harness `TestSupport.kt`); add it with the first real iOS run.

## Not in the scaffold

Budget, cash flow, categories, movers, goals (the contract and controllers exist; the screens are in ERI Brain's section),
assets and participations, writes, push, widgets, search and filters of transactions (the controller supports them), the app lock,
OIDC sign-in for this app (the server registers a redirect per app), the launcher icon (a copy of ERI Task's stands in), store
listing and release.

## Roadmap: slices of the app, tied to the server slices

Server slice names are those of `docs/dev/eri-finance-plan.md` (PR #187). Each app slice is one branch, one PR, release stays off until the owner decides.

| Slice | App | Needs from the server | Acceptance |
|---|---|---|---|
| R-app 0 | this scaffold: gate, demo, Home, account detail, Family, offline cache | read contract (built) | CI green; demo runs with no server |
| R-app 1 | Budget, cash flow and category screens; transaction search and filters; movers and goals on Home | read contract (built) | screens driven by existing controllers; parity with ERI Brain's section; goldens in `commonTest` |
| R-app 2 | app lock (biometric), encrypted cache, "hide amounts" toggle | none | the gate never draws a figure before unlock; cache unreadable off the device |
| R-app 3 | statement import from the phone (pick a file, preview, commit) | **R4** preview and commit through the ledger | preview counts equal commit counts; the same file twice changes nothing; the write is a phone approval card |
| R-app 4 | transactions show the derived layer: categories, notes, splits survive a rebuild | **C8-a** (`raw_id`, `normaliser_version`) | no client change needed for the read; the edit screens go through approval cards |
| R-app 5 | owner export from the phone (own session only) | **R7** `GET .../raw/export` | the file is built on the server, saved through the system share sheet; never through the assistant |
| R-app 6 | Beni (assets) and participations screens | assets phase 9, participations A6 | only the person's own share counts in totals |
| R-app 7 | household split and settle-up | household phases (spec 920, 921, 923) | only totals and joint accounts cross between adults |
| R-app 8 | native portfolio and budget screens | spec 942, 943 | a source switch per person on one Finance screen |
| R-app 9 | store listing, icon, release lane, privacy answers | owner decisions | release flags on in a dedicated PR |

## Expected merge conflicts

PR #140 (ERI Files S0) and the Files iOS branch touch the same lines: `.github/android-apps.json` (new entries and the exclude lists), `apps/brain-android/settings.gradle.kts`, `apps/brain-ios/generate-xcodeproj.rb`, `.github/workflows/ios-compile-linux.yml`, `docs/dev/android.md` and `docs/dev/README.md`. Resolve by keeping both sides.

## Follow-ups (recorded, not done here)

1. **Overlap with ERI Brain's Finance section.** Its screens are `internal` in `:core:brainshell` and use that module's resources.
   Moving the shared parts (state card, basis line, number formatting) into `:core:financeui` and having ERI Brain depend on it
   would remove the duplication; it touches ERI Brain and is a PR of its own.
2. The route list of `FinanceApi.PATH_RX` covers the read contract only; assets, liabilities and entities routes are added with R-app 6.
3. OIDC sign-in needs the server to register the `finance` redirect.

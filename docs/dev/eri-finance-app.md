# ERI Finance app (scaffold, slice R-app 0)

ERI Finance is a standalone mobile app (Kotlin Multiplatform, Android and iOS) for the Finance view of the ERI server. This
page is the architecture of the scaffold and the roadmap of the slices that grow it. It follows the pattern of the other
single-purpose apps (ERI Task, ERI Note) and of the ERI Files app (`docs/dev/eri-files-app.md`): a contract module, a shared UI
module, an Android host, an iOS host, a catalog entry released as a dev pre-release (`finance-vX.Y.Z`, Obtainium `^eri-finance-`). All figures in this page and in the demo are invented.

The scaffold is deliberately small: it reuses what the server contract and the ERI Brain Finance section already have, and adds
only what a standalone app needs. The product plan and the server slices (R4, C8-a, R7, ...) are in
`docs/dev/eri-finance-plan.md` (PR #187, not merged yet); the contracts are `docs/brain-assist/spec/0900-finance-read-contract.md`, `0905`-`0908`,
`0917`, `0923`.

The Budget, cash-flow, spending, split and Beni screens (slice R-app 1) and their audit are in `docs/dev/eri-finance-app-budget.md`.

## What already existed, and what this adds

| Piece | State before | This PR |
|---|---|---|
| `:core:finance` (contract models, read client, repository with offline copy, controllers, demo source, household rules) | built (SPEC 905) | **extended**, not duplicated: `FinanceSchema` (SQLite v2, sealed payloads) + `SqlFinanceCache` + `PayloadCipher`, `FinanceSection` / `visibleSections` |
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
  `OnboardingViewModel`, QR invitation, token, **«Accedi con <provider>»**) over `BrainRepository` / `PersistentProfileStore`. On
  Android the token is encrypted with the app's own Keystore key; on iOS it is in the Keychain. The app does **not** join the shared
  login of the other apps.

### Signing in (SPEC §94.6, runbook `docs/operate/finance-app-login.md`)

Nothing new was invented: ERI Finance is a fifth app of the existing browser sign-in (authorization code + PKCE S256, then
`POST /v1/auth/exchange` for the person's own device token). What registering an app means, in full:

| Where | What | Finance |
|---|---|---|
| `Oidc.APPS` (`:core:network`) | the app ids the client may build a redirect for | `finance` |
| `auth_exchange.APPS` (brain-assist) | the app ids the server accepts in `device.app` (400 `auth.bad_request` otherwise) | `finance` |
| the identity provider's public client | the allowed redirect addresses (a manual, production step) | `eri://oauth/callback/finance` |
| Android manifest | a VIEW/BROWSABLE intent filter for that exact path; `MainActivity` hands the intent to `OidcRedirects.offer` (`onCreate`, `onNewIntent`) | done |
| iOS | **nothing**: `ASWebAuthenticationSession(callbackURLScheme: "eri")` receives the redirect itself. The Info.plist deliberately has no `CFBundleURLTypes` entry for `eri`: no app registers it, and two apps sharing a scheme would make iOS routing ambiguous | done (no change) |
| gate (`Pairing`) | `oidcApp = "finance"` (the provider button appears when the server lists a `pkce` provider); QR and token stay | done |

**Sign-out revokes.** `FinanceSignOut`: the cached figures are deleted, then `POST /v1/auth/logout` (the device's own bearer,
`AuthApi.logout`, bounded to 4 s, an unreachable or refusing server never holds it back), then the profile and token leave the secure
store. A token the server has already forgotten (401/404) counts as revoked; `{"revoked":null}` does not. The result is not shown yet (follow-up: a one-line notice when the revocation was not confirmed). Errors of the sign-in itself use the shared messages
(`auth.identity_unknown`, `auth.rate_limited`, `oidc.*`) and a new one for `auth.bad_request`, which is what a server that predates
the `finance` registration answers.

Tests: `FinanceLoginTest` runs the whole login against a stub of the server and the provider (JVM, MockEngine): redirect, code
exchange, `device.app = finance`, the view's `status` read with the minted token, and the sign-out order and failure cases.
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
| Gate (`FinanceApp`) | the app lock (`AppLockController`), then demo or the active profile, else the shared onboarding with a visible **Try the demo** button (needs no server) | `FinanceAppEnv` |
| Home (personal) | net worth with its basis line (what it includes and leaves out, source, date) and the three total views; accounts grouped by kind with balances | `TodayController`, `PortfolioController` |
| Home cards (`OverviewCards`) | after the net-worth history: what needs attention (from the overview read), the allocation donut with a class / type / asset switch and its coverage, the goals with their progress, and the best and worst movers. A card with nothing to show is left out, never drawn as zero | `TodayController`, `PortfolioController` |
| Account detail | a bank account: balance, in/out, a search with direction, period and category filters (read again on the server, so the totals are of what is listed), transactions by day, and a detail sheet for one movement; an investment account: value and holdings | `PortfolioController` (`open` / `close`) |
| Activities (`ActivityScreen`, from the Budget tab) | read only: the books of a side activity (a let flat, a freelance job) month by month, what it sets aside and its forecast, and the month's report per account role. Creating one or changing its rules stays on the web | `ActivityController` |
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
- The cache is a copy of the server's answers, one SQLite file per profile (`FinanceSchema` v2: one table `payload(key, json,
  saved_at)`, keys are `<owner>|<path>?<query>`). **It is encrypted at rest** (below). It is a disposable cache: a schema change
  drops it, and signing out deletes the file AND the key that sealed it.
- **Encrypted cache.** Each `json` value is stored as base64 of an authenticated-encryption box (`PayloadCipher`); the row key is the
  authenticated data, so a box copied onto another row does not decrypt, and an unreadable row (key lost, tampered) is a cache miss
  that is deleted and refetched. The key is per profile and lives in the platform secure store, never in app memory longer than a call
  and never on disk or in a log: **Android** AES-256-GCM key generated *inside* the Keystore (non-exportable, hardware-backed where
  the phone has it; this is stronger than wrapping a random database key with a Keystore key, which would put the database key in
  app memory); **iOS** a random 64-byte key in the Keychain as `kSecAttrAccessibleWhenUnlockedThisDeviceOnly` (no backup, no
  migration to another device, unreadable while the phone is locked) used for AES-256-CBC + HMAC-SHA-256, encrypt-then-MAC, tag
  checked before decrypting (CommonCrypto; its AES-GCM is private API and CryptoKit is Swift-only). The iOS folder is also in the file
  protection class `complete` and excluded from backups.
  - **Why not SQLCipher.** It would encrypt the whole file (keys, timestamps, structure), but: there is no SQLCipher for Kotlin/Native
    in the repo's stack (`:core:store` runs iOS on the system SQLite through `androidx.sqlite`'s native driver), so iOS would need a
    prebuilt xcframework (CocoaPods/SPM) that cannot be verified or checksummed in this repo's Gradle/Linux CI; two different engines
    would fork `:core:store`, which Note, Task and Messaggi share; and Android would add a native library per ABI. Field-level
    encryption of the only sensitive column uses only OS primitives (no new licence) and is testable on the JVM. **What stays in
    clear in the file**: the row key (`<profile id>|<endpoint path>?<query>`: server-side ids, no amount, no name), `saved_at`, and the
    existence/size of the rows. Everything the server sent (figures, names, descriptions) is in the box.
  - **Migration.** Version 1 stored the JSON in clear. It is a cache, so it is **wiped and refetched**, not converted: v2 uses a new file
    name (`*.v2.db`) and both hosts unlink every older `.db` (and `-wal`/`-shm`/`-journal`) at start-up. (Dropping the table would leave
    the old text in the file's free pages; on flash storage an unlinked file's blocks can also linger until reused, which is why the
    file is only ever a copy of what the server holds.)
- **App lock** (`AppLockController` in `:core:financeui`, pure logic, memory-only state). **ON by default**; the person can turn it off
  in the Privacy card at the bottom of the screen (only reachable once unlocked) and choose the idle time (at once, 1 min = default,
  5, 15). It locks on a cold start and after the app has been in the background for longer than the idle time (a clock that went
  backwards counts as expired). While locked **nothing below the gate is composed**: no figure is drawn and no cache row is read, whatever
  intent started the app. Android: `androidx.biometric` `BiometricPrompt` with `BIOMETRIC_WEAK | DEVICE_CREDENTIAL` (a biometric or the
  screen-lock PIN/pattern/password in one system sheet; the OS rate-limits and locks out wrong attempts, the app never counts them);
  `FLAG_SECURE` blanks the recents thumbnail; the only exported component is `MainActivity` with the MAIN/LAUNCHER filter (no deep
  link; a test pins it), and the demo extra only chooses what the gate shows after the lock. iOS: `LAContext`
  `deviceOwnerAuthentication` (Face ID / Touch ID with the passcode fallback), `NSFaceIDUsageDescription` localised en/it, an opaque
  cover on `willResignActive` so the app switcher shows nothing, lock on launch and after the idle time.
  - A phone with **no screen lock / biometrics** cannot be asked anything: the app stays on a locked screen that explains it, and only the
    person's explicit **Continue without lock** opens it (that turns the lock off, visibly, in the settings). It never opens silently.
  - Limits, said plainly: the lock is a gate on the UI, not a key derivation: the cache key is not bound to the prompt, so protection of
    the file at rest comes from the Keystore/Keychain and the device lock, not from the biometric. Whoever knows the screen-lock
    credential can unlock (the credential belongs to the phone's user, not to a Finance profile), the same limit documented for ERI
    Brain's approvals. A rooted/jailbroken phone is out of scope.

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
- `.github/ios-apps.json` is generated by `.github/scripts/ios-catalog.py`: `finance` is a regular entry (since the Files/Finance iOS flow PR): the TestFlight workflow builds it like the other apps, tag `ios-finance-vX.Y.Z`,
  profile secret `IOS_PROFILE_FINANCE_IOS_BASE64`.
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

Check: on a device, **Accedi con <provider>** opens the system sheet and, after the provider, lands in the app (`eri://oauth/callback/finance`; needs the server and provider steps of `docs/operate/finance-app-login.md`), and **Sign out** removes the device on the server; the connect screen shows **Try the demo**; the demo opens Home, an account detail and Family; Italian strings; the cache
folder `Application Support/ERIFinance` exists after a real login and is gone after sign out; the app icon is missing until
`design/icons/options/png/B-orb-finance-dark.png` exists (the generator skips it). A SQLite iOS test of `SqlFinanceCache` is not
written yet (`:core:store` has the iOS harness `TestSupport.kt`); add it with the first real iOS run.

**App lock and encrypted cache, on a real device** (Face ID cannot be tested on Linux or in most simulators; the simulator can enrol a
fake Face ID from Features > Face ID): (1) first launch: Face ID prompt text is in the phone's language (en/it), a wrong face falls
back to the passcode, cancel leaves the lock screen with an Unlock button and does not loop; (2) background 30 s and return: no prompt;
background for more than the idle time (default 1 min): prompt on return; Settings idle choices 0 / 1 / 5 / 15 min behave; (3) the app
switcher card is blank (not the balances) and a call or the control centre over the app covers the figures; (4) toggle the lock off, kill
and relaunch: no prompt; on again; (5) a phone without a passcode: the locked screen explains, **Continue without lock** opens and the
toggle then shows off; (6) after a login, find the file in the app container (`xcrun simctl get_app_container <udid> <bundle> data`,
`Library/Application Support/ERIFinance/*.v2.db`): `strings` on it shows no amount or account name; its protection class is `complete`
(`xattr`/`NSURLFileProtectionKey`); an old `finance-*.db` from an earlier build is gone; (7) sign out: the `.v2.db` is gone and a new login
refetches (the Keychain item `eri.finance.cache.<profile>` is deleted: it is the item with service `io.github.enricof64.eri.finance.cache`);
(8) the new `CommonCryptoPrimitives` (AES-CBC, HMAC, random) round-trip on device: the shared `EtmCipher` framing is covered on the JVM with
the same algorithms (`EtmCipherRealCryptoTest`), the CommonCrypto calls only here.

## Not in the scaffold

Budget, cash flow, categories, movers, goals (the contract and controllers exist; the screens are in ERI Brain's section),
assets and participations, writes, push, widgets, search and filters of transactions (the controller supports them), the launcher icon (a copy of ERI Task's stands in), store
listing and release.

## Roadmap: slices of the app, tied to the server slices

Server slice names are those of `docs/dev/eri-finance-plan.md` (PR #187). Each app slice is one branch, one PR, the Android app is released as a dev pre-release through the normal flow (docs/dev/android.md).

| Slice | App | Needs from the server | Acceptance |
|---|---|---|---|
| R-app 0 | this scaffold: gate, demo, Home, account detail, Family, offline cache | read contract (built) | CI green; demo runs with no server |
| R-app 1 | Budget, cash flow and category screens; transaction search and filters; movers and goals on Home | read contract (built) | screens driven by existing controllers; parity with ERI Brain's section; goldens in `commonTest` |
| R-app 2 | app lock (biometric) and encrypted cache (built, see Privacy); "hide amounts" toggle still open | none | the gate never draws a figure before unlock; cache unreadable off the device |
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
3. iOS: verify «Accedi con <provider>» on a real device (the Mac worker): the ASWebAuthenticationSession sheet returns `eri://oauth/callback/finance`.

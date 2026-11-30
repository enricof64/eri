## 770. One login for the four iOS apps (shared Keychain group) (2026-11-30, branch `feat/ios-shared-keychain`)

ERI Brain, Chat, Note and Task on one iPhone share one login: sign in once, the other
three offer to use it. Same section fixes the grey «Sign in with your account» button of
the onboarding. Not done, on purpose: no automatic sign-in (a person who logged out of an
app must not be logged back in silently), nothing on Android.

### 770.1 Contract

- **Keychain group.** Tokens are stored in the access group `<TEAM>.io.github.enricof64.eri.shared`.
  The team prefix is never written in the repo: `IosKeychain.create()` learns it at runtime from the
  group an item without a group lands in (`KeychainGroups.teamPrefix`). Where it cannot be learned
  (simulator, unsigned build, no entitlement) the apps stay on their own group, exactly as before.
- **Migration.** `MigratingSecretStorage(primary = shared, legacy = the app's own group)`:
  read shared first; else read the old token from the app's own group, copy it to shared and drop
  the old copy only when the copy reads back. A write goes to shared and, if it does not read back
  (missing entitlement), to the own group, so a login is never lost to a capability. Logout removes both.
- **Entitlements.** Host apps carry `keychain-access-groups = [<TEAM>.<bundle id>, <TEAM>.io.github.enricof64.eri.shared]`
  (own group first: it stays the default and holds the old tokens). `generate-xcodeproj.rb` writes
  them for Xcode-signed builds; `testflight.sh` `sign_bundle` writes them into the signature, because
  that script signs with the profile's own entitlements, which only say the wildcard `<TEAM>.*` (allowed
  by all four profiles, so no profile was regenerated; Keychain sharing is not a portal capability).
  Extensions (share, widgets) never touch the login and do not get the group.
- **Login offer.** Each app's profile list lives in its own `NSUserDefaults`, so the shared Keychain
  alone does not log the others in. An app with an active profile leaves `{name, server_url, token, from}`
  under the key `shared.login.v1` (`SharedLoginPublisher`: at start, on every change; cleared by the app
  that left it when it logs out). The onboarding screen of an app with no profile shows
  «Use the login of ERI Brain» (`FilledTonalButton`), which runs the normal `connect` (the token is verified
  against the server first). It is the same token in every app: revoking it at the server logs all four out.
- **Grey button (onboarding).** The sign-in button stays disabled until the server's provider list is
  known. The lookup was one shot with the client's 90 s limit, and a failure fell back to the text «type
  the server address» and was never retried unless the address changed (server log: `GET /v1/auth/providers`
  cancelled by the phone after 1.4 s, 24 s, 5 s, answered in 30 ms a minute later). Now `lookupProviders`:
  12 s per attempt, two more attempts after 2 s and 5 s, then the status `UNREACHABLE` («tap here to try
  again», tap = ask again). `normalizeServerUrl` also accepts a capitalised scheme (`Https://`).
  The redirect (`eri://oauth/callback/chat`) is not involved: the button is grey before any redirect.

### 770.2 Tests and what is verified

- `SharedLoginTest` (10 tests, run on the iOS simulator target): migration, preference of the shared
  copy, fallback without entitlement, failed copy keeps the old token, logout, team prefix, offer
  publish/clear. `ProviderLookupTest`: stalled first attempt, retries, visible give-up, bad address,
  scheme case.
- Compiled for `iosSimulatorArm64` (all four apps) on the Mac. NOT verified: the real shared group on a
  signed device build (needs a TestFlight build), and the exact app that showed the grey button.

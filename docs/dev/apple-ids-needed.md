# Apple identifiers and profiles (state and the one manual step)

**Nobody needs to ask the owner for signing material again.** Everything is already on the owner's Mac or in GitHub, and the App Store Connect API
key can create App IDs, capabilities and profiles by itself (`apps/brain-ios/scripts/asc-ids.rb`). Where each thing lives:

| Thing | Where (names only) |
|-------|--------------------|
| App Store Connect API key (`.p8`), key id, issuer id | the Mac (`~/.eri-testflight.env`, file referenced by `ERI_ASC_KEY_FILE`); GitHub environments `testflight` and `testflight-build` (`IOS_ASC_KEY_P8_BASE64`, `IOS_ASC_KEY_ID`, `IOS_ASC_KEY_ISSUER`); environment `release` (`APPLE_API_KEY`, `APPLE_API_ISSUER`, `APPLE_API_KEY_CONTENT`) |
| Team id | `ERI_APPLE_TEAM` on the Mac; secret `APPLE_TEAM_ID` (`testflight`, `testflight-build`). Never in the repo |
| Apple Distribution certificate (iOS and TestFlight) | `IOS_DIST_P12_BASE64` + `IOS_DIST_P12_PASSWORD` in the two testflight environments; on the Mac a `.p12` referenced by `ERI_DIST_P12` (temporary keychain at build time) |
| Developer ID Application certificate (notarised Mac download) | `release` environment: `APPLE_CERTIFICATE`, `APPLE_CERTIFICATE_PASSWORD`, `APPLE_SIGNING_IDENTITY` |
| Developer ID profiles of the Finder app (`MAC_APP_DIRECT`, host and extension) | `release` environment: `MAC_PROFILE_FILES_HOST_DEVID_BASE64`, `MAC_PROFILE_FILES_PROVIDER_DEVID_BASE64` (used by `finder-mac-release.yml`; regenerate and reset them after any App ID change) |
| iOS App Store profiles | the Mac, `ERI_PROFILES_DIR`; GitHub `IOS_PROFILE_<APP>_<TARGET>_BASE64` in `testflight-build` |
| Development certificates | the Mac login keychain (locked over SSH, so Xcode cannot sign from a remote session) |

What the API can and cannot do (checked 2026-12-28): it creates App IDs, switches capabilities on and creates profiles of every type
(`IOS_APP_STORE`, `MAC_APP_DIRECT` = Developer ID, `MAC_APP_DEVELOPMENT`). It **cannot assign an App Group to an App ID**, so a profile made through it
carries no group. `xcodebuild -allowProvisioningUpdates` with the API key did not help from a remote session: it stops at "requires a development certificate"
because the login keychain is locked.

## The one manual portal step

For each of the five App IDs `files.ios`, `files.ios.share`, `files.ios.provider`, `files.mac`, `files.mac.provider` (prefix `io.github.enricof64.eri.`): Identifiers > the App ID >
App Groups > Configure > tick the existing group `group.io.github.enricof64.eri` > Save. Reason: Apple exposes no API for that assignment. Then regenerate the
profiles with `asc-ids.rb delprofile` + `profile` (the profile goes INVALID when the App ID changes). Keychain Sharing is not a portal capability: the group
`io.github.enricof64.eri.shared` is named by the signed entitlements.

## Reference: the App IDs and profiles

## 2. App IDs (Identifiers > App IDs > App) and their capabilities

"Keychain Sharing" is **not** a portal capability: the shared Keychain group (`io.github.enricof64.eri.shared`) is named by the signed entitlements, nothing to tick.

| # | Bundle id (explicit App ID) | Capabilities to tick |
|---|------------------------------|----------------------|
| 1 | `io.github.enricof64.eri.brain.ios` | Push Notifications, Time Sensitive Notifications |
| 2 | `io.github.enricof64.eri.chat.ios` | Push Notifications, Time Sensitive Notifications, App Groups (`group.io.github.enricof64.eri`) |
| 3 | `io.github.enricof64.eri.notes.ios` | Push Notifications, Time Sensitive Notifications, App Groups |
| 4 | `io.github.enricof64.eri.tasks.ios` | Push Notifications, Time Sensitive Notifications, App Groups |
| 5 | `io.github.enricof64.eri.chat.ios.share` | App Groups |
| 6 | `io.github.enricof64.eri.notes.ios.share` | App Groups |
| 7 | `io.github.enricof64.eri.tasks.ios.share` | App Groups |
| 8 | `io.github.enricof64.eri.chat.ios.widgets` | App Groups |
| 9 | `io.github.enricof64.eri.notes.ios.widgets` | App Groups |
| 10 | `io.github.enricof64.eri.tasks.ios.widgets` | App Groups |
| 11 | `io.github.enricof64.eri.brain.ios.nse` | none (SPEC 792: the Notification Service Extension) |
| 12 | `io.github.enricof64.eri.chat.ios.nse` | none |
| 13 | `io.github.enricof64.eri.notes.ios.nse` | none |
| 14 | `io.github.enricof64.eri.tasks.ios.nse` | none |
| 15 | `io.github.enricof64.eri.files.ios` | App Groups (group to assign in the portal) |
| 20 | `io.github.enricof64.eri.files.ios.share` | App Groups (idem): share extension of ERI Files iOS |
| 16 | `io.github.enricof64.eri.files.ios.provider` | App Groups (idem): File Provider extension of ERI Files iOS |
| 17 | `io.github.enricof64.eri.files.mac` | App Groups (idem): Finder host app |
| 18 | `io.github.enricof64.eri.files.mac.provider` | App Groups (idem): Finder File Provider extension |
| 19 | `io.github.enricof64.eri.mail.ios` | Push Notifications: ERI Mail iOS host (no extension yet) |

Rows 1-4 are the apps themselves (they exist already if TestFlight builds were uploaded). The Notification Service Extensions need no capability: they never register for push and the App Group is not used (they read the shared Keychain item only).

## 3. App Store provisioning profiles (Profiles > + > App Store Connect)

One per App ID above, signed with the Apple Distribution certificate, **named exactly as the bundle id** and downloaded to `ERI_PROFILES_DIR`:

```
io.github.enricof64.eri.brain.ios
io.github.enricof64.eri.chat.ios
io.github.enricof64.eri.notes.ios
io.github.enricof64.eri.tasks.ios
io.github.enricof64.eri.chat.ios.share
io.github.enricof64.eri.notes.ios.share
io.github.enricof64.eri.tasks.ios.share
io.github.enricof64.eri.chat.ios.widgets
io.github.enricof64.eri.notes.ios.widgets
io.github.enricof64.eri.tasks.ios.widgets
io.github.enricof64.eri.brain.ios.nse
io.github.enricof64.eri.chat.ios.nse
io.github.enricof64.eri.notes.ios.nse
io.github.enricof64.eri.tasks.ios.nse
io.github.enricof64.eri.files.ios
io.github.enricof64.eri.files.ios.share
io.github.enricof64.eri.files.ios.provider
```

17 profiles. If a profile is missing the script stops with `no profile named '<bundle id>'`.

## 4. App Store Connect

Four app records (one per host bundle id); the extensions have none. The push key (`.p8`, APNs) is already on the server and serves every app.

## 5. Without the extensions

`ERI_NSE=0` when generating the project leaves the Notification Service Extensions out (rows 11-14 and their profiles are then not needed): push still works, only the iOS delivery measure is a lower bound and a notification read elsewhere is removed when the app next opens (SPEC 792.2).

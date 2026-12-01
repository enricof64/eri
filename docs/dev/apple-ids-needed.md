# Apple identifiers and profiles to create (one session in the portal)

Everything below is created by the account holder at <https://developer.apple.com/account> (Certificates, Identifiers & Profiles). An agent cannot do it. The signing script (`apps/brain-ios/scripts/testflight.sh`, manual signing) looks each profile up **by its name, which must be exactly the bundle id**.

Team: the paid Apple Developer Program team (`ERI_APPLE_TEAM`). Certificate: one *Apple Distribution* certificate (already used by the script).

## 1. The App Group (once)

| Type | Identifier |
|------|------------|
| App Group | `group.io.github.enricof64.eri` |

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
```

14 profiles. If a profile is missing the script stops with `no profile named '<bundle id>'`.

## 4. App Store Connect

Four app records (one per host bundle id); the extensions have none. The push key (`.p8`, APNs) is already on the server and serves every app.

## 5. Without the extensions

`ERI_NSE=0` when generating the project leaves the Notification Service Extensions out (rows 11-14 and their profiles are then not needed): push still works, only the iOS delivery measure is a lower bound and a notification read elsewhere is removed when the app next opens (SPEC 792.2).

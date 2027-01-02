# ERI Files on iOS: the File Provider extension

Status: the code is written and its pure parts are unit-tested on Linux; **nothing Apple-side has been compiled or run** (see section 9).
Mac counterpart and shared core: [`eri-files-file-provider.md`](eri-files-file-provider.md). Share extension and scanner: spec 1017.

## 1. What it is

The ERI Files app for iOS adds its spaces as locations of the system Files app (Browse > Locations). The work is done by a File Provider
extension (`ERIFilesProvider`) that reuses the same Swift core as the Mac extension (`apps/eri-finder/Sources/ERIFilesCore`, plus
`ERIFilesExtension.swift` and `Provider.swift`). The app itself (`ERIFiles`, the "host") only registers the locations and keeps them up to date.

There is **one domain per space**, as on the Mac: each `NSFileProviderDomain` is one location and its display name is the space name. This keeps
roles separate (a viewer gets read-only items), lets a revoked space disappear alone, and keeps the `Domains`/`planDomains` code identical on both
platforms. If measurements on a device show that many domains are too heavy, the fallback is a single domain with the spaces as folders of its root
(not built).

## 2. The targets

| Target | Type | Sources | Min iOS | Bundle id suffix |
|---|---|---|---|---|
| `ERIFiles` | app | `ERIFilesApp.swift`, `FileProviderHost.swift` | 16.0 | `files.ios` |
| `ERIFilesCore` | static library | the shared core of `apps/eri-finder` | 16.0 | none |
| `ERIFilesShare` | app extension | `ShareExtension/ShareViewController.swift` | 16.0 | `files.ios.share` |
| `ERIFilesProvider` | app extension | `ERIFilesExtension.swift`, `Provider.swift` | 17.0 | `files.ios.provider` |

`generate-xcodeproj.rb` builds them; `ERI_FILE_PROVIDER=0` leaves the provider out. Both extensions carry the App Group; the provider also names the
shared keychain group. The testing-mode entitlement is never set.

## 3. Credential and sessions

- The host stores its settings in `<App Group>/eri-files/settings.json` and the token in the shared keychain group, under a service and account
  distinct from the Kotlin items. The group names reach the code through `Info.plist` keys filled from the build settings; without a team id they are
  empty and the locations stay off.
- The person's ERI token is never sent to the Files host. brain-assist exchanges it for a **15-minute session**. On iOS the app is usually not
  running, so the **extension mints its own sessions**: when `session_url` is set in the settings, `Connection.filesToken` asks a `SessionMinter`
  (in memory) for a token. It renews 60 s before expiry and waits 10 s after a failure. A failed mint yields an empty token, which the provider
  reports as `serverUnreachable` offline or `notAuthenticated` on a 401.
- A Files-only device token (`erif_` prefix) is used as it is.
- The existing HTTP backend already re-loads the connection on a 401, so renewal needs no change to the backend code.

## 4. Host round

There is **no poller**. One round runs at launch and on every return to the foreground:

1. the login is fetched from the Kotlin side (`FileProviderHooksKt.fileProviderLogin`);
2. the connection is saved for the extension;
3. one `GET /v1/files/spaces`;
4. `planHostRound` adds the missing domains and signals the spaces whose head changed (all of them on the first round or when the server changes);
5. `signalErrorResolved` for the unreachable and not-authenticated errors.

The round also runs at once when the profiles change (`FileProviderHooksKt.observeFileProviderLogin`): a sign-in activates the locations
immediately, and a sign-out removes the domains, the shared token, `settings.json` and the other account files (`planSignOut`) without waiting for
the next return to the foreground. Only the newest login waiting is looked at, so a sign-out is never lost behind a round that started earlier.

The Files server sends no change notifications today, so while the app is closed the system enumerates a folder when the person opens it. To
pick up what changed meanwhile, the extension asks the system to look for changes (`signalEnumerator(for: .workingSet)`) when a folder is opened,
at most once every 20 s (`RefreshThrottle`); nothing polls while no folder is open. A space that was created on the server while the app was
closed gets its location at the next launch of the app (the extension does not add domains). A push-based refresh would need a server endpoint
and is out of scope.

## 5. Errors and offline

The core maps backend error codes to provider failures in `failure(for:)` (`Errors.swift`). Offline the Files app shows "server unreachable"; the
extension never hangs and never deletes local files because of a network error. A failed round, or a login state of `unknown`, removes nothing.
Errors reach the system as `NSFileProviderError`, also the ones raised when an enumerator is created. After the first offline failure the
extension probes the server a few times (5 s, 10 s, 20 s, then every minute, 10 tries: `OfflineLatch`) and calls `signalErrorResolved(.serverUnreachable)`
as soon as it answers and also signals the working set, the root and the last folders opened, so the screen showing the error reloads; the host
does the same at its next round.

Notice order in the app: the "deletions stopped" alerts come one at a time, and the notification permission prompt only when none is showing.
After the sign-in the app shows a hint to switch the location on in the Files app (Browse > ... > Edit) with an "Open Files" button.

## 6. Delete guard

`DeleteGuard` is shared with the Mac. When the extension holds back a large batch of deletions, the host shows an alert (English and Italian) on the
next return to the app: "15 deletions stopped. These files are still on the server." Two answers, as on the Mac (`GuardAnswers`):
**Restore the files** (first; the extension rejects each stopped delete with `deletionRejected` when the system retries it, and the system puts
the item back; never `reimportItems`) and **Allow the deletion...** (asks again with the number, then allows for 10 minutes).

On iOS a delete in the Files app is a move to the system's trash (`allowsTrashing`, iOS only). The extension handles it as a guarded delete: the
server keeps what it deletes in the trash of the space. "Recently Deleted" lists that trash (`TrashEnumerator`, over `TrashMap` and
`HTTPBackend: TrashBackend`; entries are `eri.trash.<id>`, read whole up to 1000, changes compared with what the system was last told, and
"start again" when the extension has no baseline). **Recover** asks the server to restore the entry (`ops` restore: it goes back to its former
place, as the server decides) and hands the restored item to the system; **Delete** removes the entry for good and counts for the mass-delete
guard. Moves to anywhere else and renames are refused. Where the server puts an entry whose former folder no longer exists is the server's rule
and is not re-implemented here. The trash entry has its own identifier, so the item the system first trashed is replaced by the entry at the next
listing.

## 7. Limits on iOS

- **Removal only on sign-out.** Domains are removed only when the login state is `signed_out` (no profiles at all). On iOS, removing a domain drops
  the local copies and unsynced edits. A space that disappears from the list is not removed automatically.
- **Memory.** Transfers stream: downloads go to a file, uploads come from a file or in 4 MiB pieces, hashing reads through a file handle. No file is
  held whole in memory. Each piece is read inside its own autorelease pool (`inAutoreleasePool`): without it the pieces piled up until the end of
  the loop (measured on a Mac: peak footprint 301 MB for a 300 MB download, 129 MB for a 120 MB upload; with the pools 15 MB and 38 MB).
  The pool does not exist on Linux, so only its transparency is tested there. The extension uses an ordinary URLSession because the system keeps it alive during an operation; a background session is an
  optional later step.
- **No ranged reads yet.** `fetchPartialContents` is not implemented, so opening a big file downloads it whole.
- Conflict copies are named `name (conflict iPhone <date>).ext` (or `iPad`), never with the person's name.
- **No "keep downloaded" policy from the provider on iOS.** `contentPolicy` is declared from iOS 16, but the value
  `.downloadEagerlyAndKeepDownloaded` exists on macOS only; iOS offers just `.inherited` and `.downloadLazilyAndEvictOnRemoteUpdate`. So the provider
  always answers `.inherited` on iOS and the app makes no promise of "keep downloaded" there. What the person can do is the Files app's own
  "Keep Downloaded" action on an item or folder (the system decides; the provider sees ordinary reads). To be checked on a device: whether that
  action is offered for this provider and what it does to evictions. The pinned-files list of the Mac app stays a Mac feature.

## 8. How to test

Build checks on a Mac with Xcode: `swift build && swift test` in `apps/eri-finder`; `xcodebuild -scheme ERIFilesProvider -destination
'generic/platform=iOS' build`; generate the project with `ruby generate-xcodeproj.rb ERIFiles` and build for the simulator without signing.

Simulator with a fake server (invented data, a space called `nova-docs`): sign with a team so the App Group and keychain group work, paste a Files
device token in the app, then background and foreground the app and check the settings and heads files in the App Group container and the location in
the Files app. Try list, open, create folder, rename, delete (goes to the server trash), a conflict, the delete guard with many deletions, offline
(server stopped), and sign-out (the location disappears).

Device only: how the Files app shows several locations, the icon, extension memory with a large file, the Local Network prompt with a plain-HTTP LAN
server, the Files app's own Keep Downloaded action, a real session expiry after 15 minutes, and battery and traffic of the rounds.

On Linux: the Swift core tests (container `tmp-eri-swift-*`, `swift test -j 2`), the Ruby generator test, and the pytest iOS tests.

**Secrets** (environment `testflight-build`), one per signed target:
`IOS_PROFILE_FILES_IOS_BASE64`, `IOS_PROFILE_FILES_SHARE_BASE64`, `IOS_PROFILE_FILES_PROVIDER_BASE64`, plus the shared `IOS_DIST_P12_BASE64`,
`IOS_DIST_P12_PASSWORD`, `APPLE_TEAM_ID`, `IOS_ASC_KEY_ID`, `IOS_ASC_KEY_ISSUER`, `IOS_ASC_KEY_P8_BASE64`. The "Decode signing secrets" step stops in
the first minute and lists the missing names. The profiles are named as the bundle ids and each needs the App Groups capability with the shared group.

## 9. Not verified

- No Apple code has been compiled: `ERIFilesProvider`, `FileProviderHost.swift`, `ERIFilesApp.swift`, `Connection.filesToken`, the iOS keychain path.
- The Kotlin `FileProviderHooks.kt` has not been compiled.
- Signing, profiles and TestFlight have not been run; no secret has been set for this app.
- The behaviour of the Files app with several domains, and the cost of several extension instances, are unmeasured.

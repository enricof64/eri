# ERI Files in Finder (macOS) and in the Files app (iOS): decision and plan

Status: **design, the portable core, a first Mac session and the real-backend slice (2026-12-28, section 11).** `apps/eri-finder/ERIFilesCore` (item model, paging, change
anchors, error mapping, domain naming, a fake backend) is built and unit-tested (12 tests) with Swift on Linux and on a Mac. The Apple side
(`ERIFilesProvider`, inside `#if canImport(FileProvider)`) now **compiles** with the Xcode 26.6 SDK for macOS and for iOS (unsigned
`xcodebuild`). A spike harness (`apps/eri-finder/Spike`) registered a test domain on a real Mac; section 7 records what that showed and what
is still open; section 11 adds the real backend, section 12 the long-lived poller, the signed-build path and the protections. Where a claim comes from a page on developer.apple.com it says *(Apple docs)*; from the SDK headers or a run on the Mac it
says *(header)* or *(Mac)*; from this repository *(repo)*; everything else is *(unverified)*.

This page is the **owner-facing decision**. The engineering detail it builds on stays in force:
[`eri-files-mac.md`](eri-files-mac.md) (sections 2 to 4, 6, 11), [`eri-files-file-provider.md`](eri-files-file-provider.md) (mapping, C ABI,
milestones M1 to M6, checklist), [`eri-files-sync.md`](eri-files-sync.md) ("The Mac client contract"). Names here are generic and data is invented.

## 1. What the owner asked for

His spaces must be **real places in Finder**: a sidebar entry per space, openable from any app's Open/Save dialog, files downloaded only when
used, plus shortcuts (sidebar entries, Desktop shortcuts to spaces and folders), as the big cloud-drive clients do.

## 2. Recommendation (one paragraph)

Build a **File Provider extension** (`NSFileProviderReplicatedExtension`, Swift) with **one domain per space**, on top of the Rust core that
already exists (`eri-files-sync-ffi`, read half). It is the only route that gives all of: a persistent sidebar location, placeholders
(files on demand), Open/Save dialog integration, offline pinning, eviction and Quick Look, using the system's own machinery. The existing folder
engine (`eri-sync`, "Folders on this Mac") stays as the no-signing fallback. A WebDAV mount can be offered as a documented stop-gap, FUSE is
not an option. Ship in three slices (section 9). The owner must supply Apple-account items (section 8); everything else is ours.

## 3. Architecture choice, with evidence

### 3.1 The API *(Apple docs unless marked)*

* A **domain** (`NSFileProviderDomain`) "is a location in the Finder sidebar (macOS) or the Files app (iOS)". One extension can have several
  domains and **the system creates one extension instance per domain**. Domain display names must be unique (a clash returns
  `NSFileWriteFileExistsError`). Added with `NSFileProviderManager.add(_:)`.
* **Replicated** means the system owns the local copies and does the on-disk bookkeeping; the extension supplies metadata and content, and is told
  of local changes. Minimum: adopt `NSFileProviderReplicatedExtension` and `NSFileProviderEnumerating`, an enumerator, an item type with
  `NSFileProviderItemVersion`.
* **Working set** (`.workingSet`): items of interest; its enumerator must support `enumerateChanges(for:from:)`. A too-old anchor is answered
  with `NSFileProviderError.syncAnchorExpired` and the system restarts. The extension tells the system about remote changes with
  `NSFileProviderManager.signalEnumerator(for:)`. A PushKit `fileProvider` push type can trigger a working-set enumeration (we use polling plus a
  server hint, see `eri-files-mac.md` gap 3).
* **Dataless** items (metadata only) call `fetchContents(for:version:request:)`; `fetchPartialContents` (`NSFileProviderPartialContentFetching`)
  serves POSIX partial reads (our server supports `Range`, *repo*). `modifyItem` returns `remainingFields` and `shouldFetchContent`.
* **Materialisation and eviction:** `enumeratorForMaterializedItems()` tells the extension what is on disk; `evictItem(identifier:)`,
  `reimportItems(below:)`, `NSFileProviderContentPolicy` ("keep downloaded") and `claimKnownFolders` (Desktop and Documents, macOS 15+) exist on
  `NSFileProviderManager` (class availability macOS 11+).
* **Domain removal:** on macOS a `DomainRemovalMode` can keep downloaded files and files with unsynced edits. On iOS removal deletes the files.
* **Decorations (badges):** `NSFileProviderItemDecorating` (macOS 11+, iOS 16+), declared under `NSFileProviderDecorations` in the extension's
  Info.plist with categories `Badge`, `Sharing`, `FolderBadge`.
* **Custom actions:** declared under `NSExtensionFileProviderActions` (each with identifier, localised name and an **activation rule predicate,
  without which the action is not shown**; `TRUEPREDICATE` always shows it). Since macOS 11 an action can be implemented **inside** the File
  Provider extension (`NSFileProviderCustomAction`, runs without UI); an action that needs a window uses a File Provider UI extension
  (`FPUIActionExtensionViewController`, macOS 10.15+). `NSFileProviderUserInteractionSuppressing` is **not** an actions API: it suppresses system
  alerts (listed with the testing protocols).
* **Sidebar icon:** Apple has a page "Setting the Finder Sidebar Icon" (symbol name in the extension's bundle icons).
* **Testing:** `NSFileProviderDomain.testingModes` and the entitlement `com.apple.developer.fileprovider.testing-mode`, **development only**.
  Forum reports say the host app must carry it too, and some see error -2014 "extension not registered" with only testing mode on *(forum, not
  confirmed)*. It must never be in a release build.
* **Other domain properties** that matter: `isHidden`, `userEnabled`, `isDisconnected`, `supportsSyncingTrash`, `supportsStringSearchRequest`,
  `backingStoreIdentity`, and an initialiser with `volumeURL` (domains on an external volume; availability not verified).
* The Apple sample ("Synchronizing files using file provider extensions") states minimums of macOS 15 / iOS 18 for the sample itself; the
  framework class is macOS 11+. We target **macOS 14+ as floor** and use macOS 15 APIs behind `#available` *(decision, check on the Mac)*.
* Where the files live on the Mac (`~/Library/CloudStorage/<Provider>-<Domain>`) and the System Settings toggle for the extension are behaviours
  we know from using such clients but did **not** find in the pages read: *(unverified)*, first Mac checklist item. Never hard-code the path:
  ask `getUserVisibleURL(for:)`.

### 3.2 One domain per space, or one domain with spaces as folders

| | One domain per space (recommended) | One domain "ERI Files", spaces as top folders |
|---|---|---|
| Sidebar | one entry per space, named by us, **created by our code** | one entry; per-space entries only if the user drags folders into Favourites by hand |
| Programmatic shortcuts | `add(domain)` is the only supported way to put a place in the sidebar. Favourites have no public add API *(unverified: the old shared-file-list API is deprecated)* | none |
| Isolation | a revoked space or shared-folder member disconnects only that domain; one index per domain, one role set per domain (read-only viewers get read-only capabilities) | one working set mixes roles and scopes; a revocation touches part of a tree |
| Cross-space move | not possible: Finder copies across domains, which is what the server does too (a move across spaces is a copy plus delete) | looks like a move, must be emulated |
| Cost | N extension instances (system creates one per domain) and N change pollers. Mitigation: the host app polls once and signals the right domains; the user chooses which spaces are shown. Measure with 8 spaces on the first Mac session | one instance, one poller |
| Matches the existing design | yes (`eri-files-file-provider.md` section 2) | no |

Decision: **one domain per space**, with a host-app list "which spaces appear in Finder" (default: the person's own space plus spaces they pin).
`isHidden` / removing the domain hides one without touching the others. If measurement shows N instances too heavy, the fallback is the single
domain, and the Rust mapping does not change (the root becomes a synthetic folder of spaces).

### 3.3 The alternatives

**(1) WebDAV mount through the existing endpoint** (`/dav/<space>/`, *repo* `dav.rs`: PROPFIND, PUT, MKCOL, MOVE, COPY, DELETE and LOCK exist,
Basic with the device token as password, *repo* `auth.rs`). Cost: close to zero, no Apple account, works today with Finder "Connect to Server".
Limits, all *(unverified here, known Finder behaviour)*: no placeholders (Finder lists remotely, a file is downloaded whole when opened, no
Spotlight, no real offline), it is a network volume under `/Volumes` that disappears on sleep or network change and must be re-mounted, Finder
writes `.DS_Store` and `._*` files onto it, writes need class-2 locking, big files and many small files are slow. Verdict: **offer as a
documented stop-gap** (a "Connect with Finder" button that opens the `https` DAV address) until Slice 1 ships; not the product.

**(2) Mirror folders + sidebar favourite + Desktop alias** (what exists: "Folders on this Mac", *repo* `eri-files-mac.md` section 14). Reliable
and needs no Apple account, but every file is stored twice in full (no on-demand), the folder is an ordinary folder (a "space" is not a place),
and the owner's Mac disk fills with spaces he rarely opens. Verdict: **keep as the fallback and for people who want a full copy**.

**(3) FUSE-style mount (macFUSE, FUSE-T).** Reasons not to *(unverified, check licences before quoting)*: both are third-party installs the user
must trust and approve; macFUSE historically ships a kernel extension, which Apple deprecated in favour of system extensions, and needs
approval in Recovery on Apple silicon; FUSE-T avoids a kext but is closed-source and its licence terms limit redistribution; neither is an
Apple-blessed provider, so no placeholders in the Finder sense, no Quick Look/Spotlight integration, no Open/Save sidebar guarantees. A product
that needs a third-party driver to open a file is the wrong default. Verdict: **no**.

**Finder Sync extension** (`FIFinderSync`, the older mechanism): badges and menus over folders the extension *monitors*; it does not provide
content. It can decorate the mirror folders of option (2) but cannot make a place. Not used.

## 4. Language and layout in this repo

Swift is mandatory (the framework is Apple's). Layout, following the existing `apps/brain-ios` convention (a Ruby `xcodeproj` generator, nothing
generated is committed, the team id comes from `ERI_APPLE_TEAM` and is never written to the repo):

```
apps/eri-finder/
  README.md                       what it is, how to build, how to try, how to remove
  Package.swift                   SwiftPM: ERIFilesCore (pure Swift, builds and tests anywhere Swift runs) + ERIFilesProvider (imports FileProvider)
  Sources/ERIFilesCore/           Backend protocol, item model, anchors, the pure enumerator logic (no Apple import)
  Sources/ERIFilesProvider/       NSFileProviderReplicatedExtension, enumerator and item adapters, error mapping, Rust wrapper
  Tests/                          XCTest with a FAKE backend; no network, no Finder
  App/ and Extension/             host app (menu bar) and .appex sources, Info.plist, entitlements templates
  generate-xcodeproj.rb           builds ERIFinder.xcodeproj (host + extension + iOS extension) from the package
  scripts/mac-build-test.sh       rsync to ~/eri-dev, xcodebuild build/test, ad-hoc signed
```

**Where each thing is built and tested** (decided 2026-12-28; the owner's Mac is off and its signing material is already in GitHub secrets):

| What | Server (Linux) | Hosted macOS runner (`eri-finder-build.yml`, manual, unsigned) | Owner's Mac |
|---|---|---|---|
| `ERIFilesCore` build and XCTest (fake backend) | yes: Swift 6.3 from the shared toolchain store in the `eri-rust-dev` container (it has the C headers the bare host lacks) | yes (`swift test`) | not needed |
| Rust `eri-files-sync-ffi` tests and header test | yes | yes, plus the `aarch64-apple-darwin` static library | not needed |
| `ERIFilesProvider` (FileProvider.framework) compile | **no** (the Apple SDK is only in Xcode; xtool is iOS-oriented and its SDK needs the Mac once) | yes: `xcodebuild build -scheme ERIFilesProvider`, `CODE_SIGNING_ALLOWED=NO` | optional |
| Host app + `.appex` assembly, entitlements, profile | no | later: a signed job waits for the `release` environment approval | optional |
| Registering a domain, seeing the sidebar entry, Desktop alias, Quick Look, eviction | no | **no**: a hosted runner has no logged-in Finder session | **yes, only here** (registering works from the host app; the person must enable the provider once, section 7) |

So the hosted runner replaces the Mac for everything except the Finder session itself; the xtool/iOS-SDK step on the server is not needed for
this work (it stays an option if server-side Swift builds against Apple SDKs are ever wanted). Do not run macOS in a container or VM on the
server: Apple's licence allows macOS only on Apple hardware. Minutes: macOS runners bill about ten times, so the workflow is dispatch-only.

**Data path.** Extension (Swift) -> C ABI `eri_fs_*` (JSON) -> `eri-files-sync` -> server `/v1/files`. The server contract the extension needs
already exists *(repo)*: `GET /spaces`, `GET /{space}/tree` (paged), `GET /{space}/changes?cursor=<epoch>.<seq>` (a journal, 410 on an old
cursor or a new epoch), `GET /items/{id}`, `GET /items/{id}/content` (Range), conditional `PUT /content`, `POST /ops` (+ `GET /ops/{op_id}`),
resumable `/uploads`, `GET /items/{id}/versions`, `POST /versions/{vid}/restore`, trash routes, share links (`/v1/share-links`). Gaps remain as listed
in `eri-files-mac.md` section 9 (opaque cursor for folder-only members, no push, no tags).

**Sharing the device token (extension and app are different sandboxed processes).** The current Compose app keeps the token in a login-keychain
item written through `/usr/bin/security`; a sandboxed extension in another bundle cannot read that item. Plan: the token lives in the
**data-protection keychain under a shared keychain access group** (`<TEAMID>.<bundle prefix>.files`, entitlement `keychain-access-groups`) written by the
host helper; the Compose app hands a new token to the helper once (`eri-finder set-token`, token on standard input, never an argument) and
the extension reads it at `init(domain:)`. The domain list, per-space index (`<App Group>/domains/<space>/index.sqlite`) and non-secret
settings live in the **App Group container**. Both entitlements are restricted: they only work with a provisioning profile (section 8).

**Registering and removing domains from the Compose app.** `NSFileProviderManager.add/remove` are Apple API: the Kotlin/JVM app cannot call them
directly. A small **native helper** (Swift, "ERI Files Finder", menu-bar, no Dock icon) does it; the Compose app drives it with a CLI
(`eri-finder domains list|add <space>|remove <space> [--keep-files]|status`, JSON on stdout) or a URL scheme. **Open question to settle in the
first spike:** which process may call `add` for an extension: the app that *contains* the `.appex` almost certainly (that is how every sync
client works), so the helper app embeds the extension and the Compose app either nests the helper (`Contents/Library/...`) or ships it next to it.
Nesting keeps one download; if the system refuses a nested container, ship `ERI Files Finder.app` as a second, tiny app. This is the single
biggest architectural unknown and costs half a day to answer.

## 5. Shortcuts: how the owner actually gets them

**(i) A sidebar entry per space.** Adding a domain *is* adding the place; Finder shows it under Locations with the display name and the icon
the extension declares. Nothing else to do for the owner except one first-time approval of the extension in System Settings if the system
asks *(unverified)*. Display names must be unique: `<space name>` (a clash becomes `<space name> (<owner>)`).

**(ii) A shortcut to a folder, in the sidebar.** The owner drags the folder from Finder into the sidebar Favourites (standard Finder
behaviour for any folder). A programmatic "Add to Sidebar" has no supported API, so the host app offers "Show in Finder" and a one-line hint
("drag the folder to the sidebar"); we do not use deprecated private list APIs.

**(iii) Desktop shortcuts to a space or a folder.** The helper creates a **Finder alias**: ask the manager for the user-visible URL
(`getUserVisibleURL(for: .rootContainer)` or the item id; *Apple docs*: macOS 11+, and "calling it marks the process so that accessing the URL
does not materialise the item"), build bookmark data with `.suitableForBookmarkFile`, write it with `URL.writeBookmarkData(_:to:)` to
`~/Desktop/<name>`. An alias survives the target being renamed or moved and opens placeholders on demand; a symlink would not survive
a domain re-add and shows a generic icon. The write needs the user's one-time consent for the Desktop folder (the system asks the first
time; the helper must have the right purpose string) *(unverified)*. Also: **Dock stack** (drag a folder to the Dock's right side) is user
action, documented in the host app's help. **One-click from the menu bar:** yes. Menu items "Add Desktop shortcut" for each space, and "Desktop
shortcut..." in a folder's context menu through a custom action (Slice 3, `NSExtensionFileProviderActions`), both call the same helper
function. Aliases created by us are named like the space and never overwrite an existing file.

## 6. Phases

| Slice | Content | Server work | Hours (agent) | Needs the Mac |
|---|---|---|---|---|
| **0 (this PR)** | This design; a Swift skeleton with a fake backend only when a Mac can build it | none | 6 | no |
| **1 read-only** | Host helper, extension: enumerators for root and folders, working set with anchors from `eri_fs_changes_since`, `fetchContents` with progress, `fetchPartialContents`, one domain per space, sign-in handoff and keychain group, sidebar entries, Desktop aliases from the helper, capabilities read-only everywhere | none (opaque cursor for folder-only members is M1, `eri-files-mac.md` gap 1) | 70 to 100 (M1 + M2 of the old plan) | 70% |
| **2 write** | `createItem`, `modifyItem` (rename, move, content), `deleteItem` via conditional writes, durable operation ids, resumable uploads, conflict copies, mass-delete guard, role-based capabilities, trash container, errors shown as Finder messages | none expected | 90 to 130 (M3 + M4) | 50% |
| **3 actions and iOS** | Custom actions (Copy ERI link via `/v1/share-links`, Share..., Version history via `/versions` and restore, Keep downloaded, Desktop shortcut), decorations, thumbnails, search (`NSFileProviderSearching`), polling hint, **iOS/iPadOS extension target** from the same package (Files app location "ERI Files", one domain per space or one per account, user enables it in Files), Developer ID release job + TestFlight | push hint endpoint | 80 to 120 | 70% |

Total about 240 to 350 hours, in line with `eri-files-mac.md` section 11 (302 to 418 for M0 to M5 including parts already done). Each slice is one
branch and one PR. The 5-day soak of the old plan applies before "stable".

**iOS reuse.** The package is platform-neutral: `ERIFilesCore` and the extension class compile for macOS and iOS; only the host app, Info.plist
and entitlements differ. The Rust core becomes an xcframework (`aarch64-apple-darwin`, `aarch64-apple-ios`, `aarch64-apple-ios-sim`).
iOS has its own limits (tight extension memory budget, background execution through `URLSession`), already noted in
`eri-files-file-provider.md` section 3. The iOS app is `apps/brain-ios/ERIFiles`.

## 7. Risks and unknowns: what the first Mac session settled (2026-12-28, macOS 26.5, Xcode 26.6)

Method: the framework headers (`FileProvider.framework/Headers`), the File Provider extension template shipped in Xcode, and a spike
(`apps/eri-finder/Spike`): a host app plus an `.appex` assembled by hand with `swiftc` and `codesign`, ad-hoc signed, **no provisioning
profile, no App Group**, an in-memory backend with invented files, one test domain named "ERI Files TEST". Nothing of the owner's was touched;
the test domain was removed at the end. The spike could only prove what works **without** Apple-account items; section 8 lists what it needs.

| # | Question | Answer | Evidence |
|---|---|---|---|
| 1 | Which process may register domains | `NSFileProviderManager` may be used from the extension, the app containing it, sibling extensions and, on macOS only, **executables inside the main app bundle** whose bundle id is prefixed by the app's and that can reach the document group (`NSExtensionFileProviderDocumentGroup`). In the spike the **main executable of the host app**, started with `open` (a login session), did `add`, `getDomains`, `getUserVisibleURL` and `remove` correctly. A **nested helper executable** (`Contents/Helpers`, own embedded Info.plist, id prefixed by the app's) failed `add` with `NSFileProviderErrorDomain -2001` (underlying `-2014`, "extension not registered"), both from a shell and from a job in the GUI session, but that build had **no App Group**, which the header makes a condition: so the nested route is *not* excluded, only untested with a group. A helper `.app` nested in another `.app` was not tried. | *(header)* `NSFileProviderManager.h`; *(Mac)* spike |
| 1b | Consequence for the Compose app | The Compose app (a JVM process) cannot call the API itself. Decision: a small native host app "ERI Files Finder" **contains the `.appex` and does the registering from its own main executable**; the Compose app drives it with `open -a "ERI Files Finder" --args domains add <space>` and reads the answer from the file given to `open --stdout`. This was run end to end in the spike. The nested-helper layout is revisited once a profile with the App Group exists. | *(Mac)* |
| 2 | Signing without an Apple profile | Ad-hoc signed, sandboxed app and extension with only `com.apple.security.app-sandbox`: `pluginkit` finds the extension after `lsregister -f`, `addDomain` succeeds, the system creates the domain folder. A **restricted** entitlement (the File Provider testing mode was tried) without a profile makes the process fail to launch ("Code has restricted entitlements, but the validation of its code signature failed", launchd spawn error 163). App Groups and keychain access groups are restricted in the same way. | *(Mac)* |
| 3 | Entitlements and Info.plist | The Xcode template: `NSExtension` with `NSExtensionPointIdentifier = com.apple.fileprovider-nonui`, `NSExtensionPrincipalClass`, `NSExtensionFileProviderSupportsEnumeration = true`, optionally `NSExtensionFileProviderDocumentGroup`; the template entitlements are the sandbox (`ENABLE_APP_SANDBOX`), `com.apple.application-identifier` and `com.apple.security.application-groups`. `documentStorageURL` needs the document group (error without it). The spike runs without the group: `fileproviderctl dump` shows the provider as "document group name: none", "supports enumeration", "supports FPFS". | *(header)*, *(Xcode template)*, *(Mac)* |
| 4 | App Group and Keychain group | Both are restricted entitlements: they need App IDs with those capabilities and a provisioning profile embedded in the host app and in the extension (section 8). Not testable by the spike. The token hand-over plan of section 4 stays as written. | *(Mac)* for "restricted" |
| 5 | Where the files are, and enabling | `getUserVisibleURL(for: .rootContainer)` returned `~/Library/CloudStorage/<extension display name>-<domain display name>` with spaces removed, for example `ERIFilesTEST-ERIFilesTEST`: always ask the API. **A new domain starts `userEnabled = false`** and its folder does not answer (a listing times out) until the person turns the provider on in System Settings, General, Login Items & Extensions, File Providers. This is the one-time approval of section 8; `NSFileProviderDomain.testingModes = .alwaysEnabled` skips it but needs the restricted testing entitlement. `removeDomain(mode: .removeAll)` removed the folder and left nothing. | *(Mac)*, *(header)* |
| 6 | Desktop shortcut | A Finder alias made with Foundation (`URL.bookmarkData(options: .suitableForBookmarkFile)` plus `URL.writeBookmarkData(_:to:)`), with no Finder automation consent: `isAliasFile` is true and it still resolves to the folder after the folder is renamed. The current Compose helper uses AppleScript and needs the "control Finder" consent; the Foundation route is the way for the native helper. | *(Mac)* |
| 7 | macOS 26 / SDK differences | Headers read: `NSFileProviderDomainRemovalMode` (`removeAll`, `preserveDirtyUserData`, `preserveDownloadedUserData`), `claimKnownFolders` and `releaseKnownFolders` on `NSFileProviderManager`, an external-volume domain initialiser, `NSFileProviderDomainTestingModes` (`alwaysEnabled`, `interactive`). `ERIFilesProvider` builds for macOS and for iOS with `xcodebuild` (unsigned, no warnings) and the package floor (macOS 14, iOS 17) is fine. | *(header)*, *(Mac)* |
| 8 | Cost of N domains, custom action with the pasteboard, Developer ID plus group in one pipeline | **Not verified**: they need an enabled domain (approval, item 5) or the profiles (item 4). | open |

**What stays open for the owner's next session**, in order: turn the test provider on in System Settings and run
`apps/eri-finder/Spike/run-matrix.sh <build dir>` (it registers the domain, lists, opens a file so it is fetched, reads a 40 MB file, creates,
renames, modifies, moves and deletes from the shell, and removes the domain; **it has not been run to the end**, because of item 5); then
provide the App IDs, group and profiles of section 8 and repeat the registering test from a nested helper. Offline behaviour, conflicts and
uploads against the real server belong to Slice 2 and need the real backend behind the extension, not the in-memory one: **done in section 11**
(a test server, not production). One correction to this section: turning a new domain on does not need the owner (section 11, item 1).

## 8. What the owner must provide

* **Done on 2026-12-28, nothing to provide:** the Apple team, the App IDs (`io.github.enricof64.eri.files.mac` for the host app and `.files.mac.provider` for the
  extension; iOS: `.files.ios` and `.files.ios.provider`), the Developer ID and development profiles and the Mac device registration exist. The signing material
  (API key, certificates) is in the `release` environment and on the owner's Mac: see [`apple-ids-needed.md`](apple-ids-needed.md) for where each piece lives.
* **The portal step is done** *(verified on the Mac, 2027-01-02)*: the App Group is assigned to the four App IDs. The development profiles for the Mac
  (valid until 2027-12-28), the Developer ID profiles for the Mac and the iOS profiles all carry the App Group `group.io.github.enricof64.eri` and the
  keychain access groups, and `scripts/build-signed.sh` gets through to signing without errors when it runs in the owner's own graphical session
  (Terminal.app). Profiles are regenerated with `apps/brain-ios/scripts/asc-ids.rb` when an App ID changes.
* The owner's Mac has only Apple Development identities in the login keychain *(eri-files-mac.md section 6)*, locked over SSH: the distribution certificates are
  in GitHub secrets, so signed builds run in CI (`release` environment) or with the temporary-keychain script, not from a remote Xcode session.
* One approval at the first run: the extension in System Settings if asked, and consent for the Desktop folder when a shortcut is created.

## 9. How to try it on the owner's Mac (Slice 1, once it exists; nothing registers anything today)

1. In `~/eri-dev`, `scripts/mac-build-test.sh` builds and runs the package tests (fake backend, no Finder).
2. With his team id and a development profile: `ERI_APPLE_TEAM=XXXXXXXXXX ruby apps/eri-finder/generate-xcodeproj.rb`, build the host app in Xcode,
   run it. Debug builds carry the testing-mode entitlement.
3. In the helper's menu: "Add space..." registers one domain, a sidebar entry appears. Stop: "Remove" (keeps downloaded files by default).
4. Diagnostics when something looks wrong: `fileproviderctl` (shipped with macOS, *unverified options*), Console filtered on the subsystem.
5. Removal of everything: remove every domain from the helper (or `eri-finder domains remove --all --keep-files`), quit, delete the app. The
   per-space indexes live in the App Group container and can be deleted; his files are never in it.

## 10. Not decided here

Desktop and Documents redirection (stays opt-in, last, behind a spike), Finder tags (no wire support), content search of dataless files, the Mac App
Store, packages/bundles (`.app`, `.pages`) policy.

## 11. Slice 2: the real backend, offline and conflicts (2026-12-28, macOS 26.5.2, Xcode 26.6)

What was built: `ERIFilesCore/HTTPBackend.swift` (the `/v1/files` API over `URLSession`, Foundation only, so it also builds on Linux), the
write half of the backend (`WritableBackend`), the conflict rules (`WriteOps.swift`) and the real extension
(`ERIFilesProvider/ERIFilesExtension.swift`). **The Rust core (`eri_fs_*` C ABI) is not used yet**: its ABI is read-only and a Swift client of the
HTTP API needs no cross-compiled library; the Rust route stays the plan for the signed product if one implementation of the sync rules is wanted.
Differences from the design above, on purpose: the sync anchor is the **server journal cursor** (epoch in the high bits, sequence in the low 40),
not a local counter: it is already monotonic per epoch and a new epoch expires every old anchor; the item version is the server etag
(`contentVersion`) plus the place revision (`metadataVersion`), so `modifyItem` sends `If-Match` from `baseVersion` alone with no state kept.

How it was tested: a **test server** (the `eri-files` image in a throw-away container `tmp-eri-files-finder-test`, invented data, a device token of
that server only, reachable from the Mac through an SSH reverse tunnel to `127.0.0.1`, because App Transport Security refuses plain http even
to a private address and `NSAllowsLocalNetworking` did not cover a Tailscale one). Production was not touched. Ad-hoc signed, no profile.
`Spike/build.sh` builds the extension, `Spike/run-live.sh` is the online half of the matrix, the offline half was run by hand (below).

| # | Check | Result (real Mac, test server) |
|---|---|---|
| 1 | Enabling a new domain | A fresh bundle id starts `userEnabled=false`; the switch in System Settings > Login Items & Extensions > Added Extensions > File Provider was flipped with `osascript` from Terminal (accessibility works from there, not from the SSH shell). **After the extension was enabled once, removing and re-adding the domain gave `userEnabled=true` at once.** A bundle id whose domain had been removed earlier stayed refused (`-2001`/`-2014`): build with a new id. |
| 2 | List, open (materialise on touch) | pass: root and sub-folders from the server, a small file on `cat` |
| 3 | Large file (300 MiB, random bytes) | pass: arrives whole, SHA-256 equal, 81 to 84 s through the tunnel (the tunnel is the limit, not the client) |
| 4 | Large upload from Finder (150 MiB copied into the folder) | pass: size and SHA-256 equal on the server. Not resumable: when the extension process was killed in the middle the system restarted the whole upload |
| 5 | Edit in Finder, new file, new folder, rename, move, delete | pass, each reaches the server (`run-live.sh`, 12 of 12) |
| 6 | New file and edit on the server show in Finder | pass in 1 to 4 s **with the host `watch` command running**. Without it nothing arrived: the extension process is stopped when idle, so its own poll timer dies with it. The product needs a long-lived poller (the menu-bar host) or push. *(Closed in section 12: the host agent polls.)* |
| 7 | Offline: a file already downloaded | pass: opens and edits; the edit is kept |
| 8 | Offline: a file never downloaded | the read fails after about 1 s with `Operation timed out` (the system's face of `serverUnreachable`); a folder never listed does not list. Nothing hangs. With the server **hanging** (container paused) the read fails after 17 s (8 s request timeout, then one retry) |
| 9 | Offline: create a file and a folder, edit a file | pass: they stay on disk and **upload on their own after the network returned** (2 to 4 s) |
| 10 | Conflict: edit on the Mac offline, edit of the same file on the server, then reconnect | pass: the server keeps its version, the Mac's bytes become `Notes (conflict Mac 2026-12-28 194627).txt` (the stamp was UTC then; since 2027-01-02 it is the person's local time) on the server, and the Mac's `Notes.txt` shows the server version. Nothing was overwritten, nothing lost |
| 11 | Name taken on the server (the system creates `Notes.txt` locally while the server already has one) | seen once with the first build: a plain `cannotSynchronize` left the local file stuck as `Notes 2.txt` with the system retrying. The extension now answers the system's collision error carrying the server item (`fileProviderErrorForCollision`); **that fix was not exercised again** (the later runs never hit a collision). *(Section 12 re-ran it and found the fix was not enough: the server answers 412, not 409, to a create on a taken name.)* |
| 12 | "Keep downloaded" | declared by the extension per item (`contentPolicy`), today from the `keep_downloaded` names of the settings file: the files were downloaded **without being read**, stayed readable offline, and the system refused to evict them (`-2008`). The Finder context-menu "Keep Downloaded" was **not** tried (no UI scripting of Finder is allowed here), and the system sends the extension nothing when the person picks it, so a stored choice needs the shared container |
| 13 | Evict | `evictItem` works on a synced file; offline the evicted file then fails to open as in item 8; online it comes back |
| 14 | `.DS_Store`, `._*` | `.DS_Store` is not sent by the system; `._*` files are uploaded like any file |

**Not verified**, and why: the Finder UI itself (sidebar entry, Keep Downloaded and Remove Download in the context menu, the error text as
shown to the person, badges: no screenshots and no Finder scripting were allowed); a viewer (read-only) token: no such token was made;
disconnecting a domain after a revoked token (the code answers `notAuthenticated`, not run); folders with thousands of entries (the listing of a
folder is fetched whole and cached 20 s: a known limit); BLAKE3 of downloads (the size and the etag are checked, the hash is not: Swift has no
BLAKE3 in the standard library); mass-delete guard, trash, resumable uploads, partial reads: not built; signed build, App Group and shared
keychain for the token: not built (the test build reads a settings file under `~/eri-dev` through a read-only sandbox exception; the token is in
no log and no committed file); more than one domain; macOS older than 26.5.2; iOS.

Reproduce: `BACKEND=http APPID=<new id> TEST_CONFIG_REL=<path of the settings JSON under the home folder> Spike/build.sh <out> -`; register with
`pluginkit -a`, `host add`, turn the provider on, `host watch <settings>` in the background, then `Spike/run-live.sh <domain folder>`. The settings
file is `{"server","space","token","allow_plain_http","request_timeout","device_name","keep_downloaded"}`.

## 12. Slice 2b: the poller, the shared token, and the protections (2026-12-28, macOS 26.5.2, Xcode 26.6)

What was built: `App/Host.swift` (the host app "ERI Files Finder": a menu-bar agent, no Dock icon), `ERIFilesCore/Poller.swift` (the state machine and the
runner), `DeleteGuard.swift`, `Blake3.swift`, `Settings.swift` / `Keychain.swift` / `Connection.swift` (where the server address and the token live),
paged listings and resumable uploads in `HTTPBackend.swift`, `scripts/build-signed.sh` with `Signed/*.entitlements.in`. 50 unit tests (Mac, `swift test`).
The core also builds and tests on Linux (Swift 6.3.3 in a `tmp-eri-rust-*` container): 47 pass, 4 skipped (the stubbed download and upload tests: corelibs Foundation does not route those task kinds through a custom `URLProtocol`; they run on the Mac). That run found one line of the earlier code that did not compile there (`waitsForConnectivity`), now guarded.

### 12.1 The long-lived poller

The extension no longer polls (its timer died with the process). The host agent does, for as long as it runs:

* **One request per round**: `GET /v1/files/spaces` reports `epoch` and `head` of every space; a moved head signals that space's domain
  (`signalEnumerator(for: .workingSet)`). A request every 5 s while connected.
* **State** (menu title and `host-status.json`): `connected`, `offline, next try in N s`, `sign in again` (401: polling STOPS until the settings change),
  `waiting for the network` (the Mac's network path is down: nothing is sent), `error: <code>`.
* **Backoff**: delay `5 s x 2^n`, capped at 300 s, +-25% jitter. Measured offline (tunnel cut): retries after 12, 22, 45, 88 s; after the link
  came back the agent was connected again at the next scheduled retry (35 s later). Worst case after a long outage is the cap (about 5 minutes),
  unless the Mac's network path changes (NWPathMonitor: a round one second after the path is up).
* On recovery the agent declares the `serverUnreachable` errors resolved (the system retries at once) and signals every space once. The **first**
  answer after the agent starts does the same (found by a run: a file made on the server while the agent was not running never reached Finder, because
  the baseline was taken as "nothing moved").
* **Start at login**: `SMAppService.mainApp` (menu item "Open at login"; `login-item on|off|status` on the command line). **Verified:** register,
  `enabled`, unregister, and nothing left in the background-task list. **Not verified:** that it really starts after a login (needs one).
* The agent holds `ProcessInfo.beginActivity(.userInitiatedAllowingIdleSystemSleep)` so that App Nap does not stretch its timer, and does not touch
  system sleep. Measured: the average interval over the last rounds was **4.97 to 5.04 s** on runs of 1 to 12 minutes (12 to 64 rounds) with the Mac awake.
  **Not measured:** hours idle with the display asleep, which is where App Nap would show (12.5).
* **Pickup of a changed connection**: every 30 s the agent compares the settings it holds with what is stored; a rotated token or a new sign-in is taken
  without a restart (verified: after "sign in again", restoring the token returned the agent to `connected` in about 20 s and the file written while
  the token was dead reached the server).

Real run (test server, a Mac): a file created on the server was in Finder 4 s later **with no `watch` command running**. The regression script
`Spike/run-live.sh` (online half of section 11) ran twice: 11 of 12 (the one failure was the test data: the seeded `Notes.txt` had no trailing newline, and the
edit did reach the server) and, on a later build, 10 of 11 (`from-server.txt` already existed from the first run, so the script's own `If-None-Match: *` write got 412
and the old text stayed; the next check, the edit on the server, passed). No failure was a product failure.

### 12.2 The shared token (App Group and Keychain)

* The server address and non-secret settings live in `<App Group container>/eri-files/settings.json` (`SharedSettings`); the token lives in the
  **data-protection keychain under the access group `<TeamID>.io.github.enricof64.eri.files`** (`KeychainTokenStore(.shared)`), written by the host
  and read by the extension. The App Group is `group.io.github.enricof64.eri`. Both names reach the code through two Info.plist keys
  (`ERIFinderAppGroup`, `ERIFinderKeychainGroup`) that `scripts/build-signed.sh` writes into both bundles: **no team id or account detail is in the repository**.
* **Onboarding** (menu item "Connect..."): a server address field and a token field that hides what is typed; one request validates the pair
  (`/v1/files/spaces`), then the settings and the token are stored, the poller restarts and one domain per space is registered. The messages are
  fixed sentences (`the server did not accept this token`, `plain http would send the token in the clear`, ...): none carries the token.
  Command line equivalent: `connect <server>` with the token on standard input. **Verified:** the four refusal messages on the Mac and the
  validation request. **Not verified:** the alert window itself (no screenshots) and the final store, which needs the signed build.
* **What could be tested without a signature**: the add / read / rotate / delete logic of the keychain code, on a keychain FILE of its own
  (`KeychainTokenStore(.file)`, a random password kept in the same test folder, never printed): `host keychain-selftest <dir>`: 5 of 5 pass.
  **The access-group path itself is unverified**: an ad-hoc process cannot use it (`errSecMissingEntitlement`).
* **Update 2027-01-02:** the profiles now carry the App Group and the keychain groups, and the script reaches signing without errors in Terminal.app
  (graphical session). The paragraph below describes the first attempt over SSH, which stays true for remote sessions.
* **The signed build could not be made over SSH.** `scripts/build-signed.sh` runs through its checks (the profile belongs to the team and the bundle
  id, carries the App Group, and lists the certificate of the identity given), compiles the host and the extension, and stops at signing with
  `errSecInternalComponent`: the Apple Development key is in the login keychain, which is locked in a remote session. It was not worked around.
  **Command for the owner**, in **Terminal.app inside his own logged-in session** (not over SSH):

  ```
  cd <checkout>/apps/eri-finder
  ERI_APPLE_TEAM=<team id> scripts/build-signed.sh ~/eri-dev/finder-signed \
      <identity hash from: security find-identity -v -p codesigning> \
      ~/eri-dev/apple-signing/profiles/io.github.enricof64.eri.files.mac_dev.provisionprofile \
      ~/eri-dev/apple-signing/profiles/io.github.enricof64.eri.files.mac.provider_dev.provisionprofile
  open "~/eri-dev/finder-signed/ERI Files Finder.app"
  ```

  Then: menu bar item, "Connect..." (server address and a device token from the web app), "Show spaces in Finder", switch the provider on once in
  System Settings > Login Items & Extensions > File Providers. The script ends by printing `codesign -d --entitlements` proof of both groups. With the
  Developer ID profiles (`_devid`) and a Developer ID identity the same script makes the distribution build (notarisation: section 12.2.1).
  Do **not** run an ad-hoc build under the product bundle id (`io.github.enricof64.eri.files.mac`): a removed domain's id can stay refused
  (section 11, item 1), which would poison the real id on that Mac.

### 12.2.1 Notarised build in CI

`.github/workflows/finder-mac-release.yml` makes the distributable "ERI Files Finder.app" (host app + File Provider extension) without the owner's
Mac, the same way `files-mac-release.yml` does for ERI Files. It is `workflow_dispatch` only (macOS minutes bill ~10x), runs on `macos-15` in the
`release` environment (one approval per run) and has no unsigned fallback.

* **What it needs** (environment `release`, names only): the six existing secrets `APPLE_CERTIFICATE`, `APPLE_CERTIFICATE_PASSWORD`,
  `APPLE_SIGNING_IDENTITY` (a "Developer ID Application" identity), `APPLE_API_ISSUER`, `APPLE_API_KEY`, `APPLE_API_KEY_CONTENT`, plus two new ones: the
  Developer ID profiles of the host (`io.github.enricof64.eri.files.mac`) and of the extension (`...files.mac.provider`), `_devid`, as base64:
  `MAC_PROFILE_FILES_HOST_DEVID_BASE64` and `MAC_PROFILE_FILES_PROVIDER_DEVID_BASE64` (`base64 -i <profile> | gh secret set <name> --env release`).
  Both profiles must carry the App Group and the keychain access group (section 8). A missing secret stops the run at the first step, naming it.
* **How to run it**: Actions > "Finder Mac release" > Run workflow, tag `finder-mac-vX.Y.Z` (the number becomes the bundle version), approve the
  `release` environment. An existing zip on the Release is not rebuilt unless `rebuild` is ticked.
* **What it does**: a throwaway keychain with the certificate; the profiles are decoded and must be Developer ID ones (no device list); the team id is
  read from the host profile and masked in the log; `apps/eri-finder/scripts/build-signed.sh` with `ERI_DISTRIBUTION=1` (hardened runtime, secure
  timestamp, the entitlement templates in `Signed/`, which carry no `get-task-allow` and no testing setting); then it checks `codesign --verify --deep
  --strict`, and for both bundles the runtime flag, the Developer ID authority, the timestamp, the App Group, the keychain access group and the absence
  of `get-task-allow`. Then `notarytool submit --wait` (on refusal the Apple log is printed), `stapler staple`/`validate`, `spctl --assess`, the zip of the
  stapled app with `ditto`, build provenance, and the pre-release `finder-mac-v<version>` with `ERI-Files-Finder-mac.zip` and `SHA256SUMS`.
* **Not verified yet**: no run has happened. The first one may show a Developer ID specific problem (for example a restricted entitlement Apple
  rejects at notarisation); the notary log printed by the run says which.

### 12.3 Protections

* **Mass-delete guard** (`DeleteGuard`): more than 25 deletions inside 60 s (a folder counts for what is below it, counted up to the limit) TRIPS the guard; every
  further delete is refused (`cannotSynchronize`: nothing is sent, the item stays on the server; **on the Mac the items stay gone and the system keeps
  retrying the delete**) and the guard STAYS tripped for that domain (a latch: the system's retries after the window must not slip through, and it blocks
  EVERY later delete there). There are two ways out, both in the host menu (English and Italian, `GuardTexts`): **Restore the files** (recommended, first) and
  **Allow the deletion...** (asks again and repeats the number; "Do not allow" is the default button). The extension writes `guard-trip.json` beside the settings
  (format unchanged) and, next to it, `guard-refused.json` (the ids it refused). "Allow" writes `guard-allow.json` (an end time) and the agent tells the system the error
  is resolved so it retries at once.
  The trip survives an extension restart. **Verified:** 40 files deleted in a loop: 25 went (to the server trash), 15 were stopped, the status file
  showed `deletions_stopped: 15`, "allow" cleared the 15 within 3 s. A 60-file folder deleted whole: refused (counted as one call of weight 61).
  After "allow" it was deleted, but that run happened BEFORE the agent learned to resolve the error and took about ten minutes (the system's own
  retry schedule); the instant path was verified on files only.
  **Restore (verified on a Mac, 2027-01-02):** the host writes `guard-restore.json` (`at`, `space`), removes `guard-trip.json`, and calls
  `signalErrorResolved(.cannotSynchronize)` on the space's domain: the system retries the pending deletes at once and the extension answers each id in
  `guard-refused.json` with `NSError.fileProviderErrorForRejectedDeletion(of:)` (`deletionRejected`, code -1006, macOS 11+/iOS 16+, in `NSFileProviderError.h`),
  which makes the system recreate the item on the disk: 15 of 15 back in about a second, with their content. The extension also clears the latch, so a
  later deliberate delete works. `guard-restore.json` carries a SNAPSHOT (`ids`) of what was stopped at that moment; each id gets ONE rejection (for at most 30 minutes) and then leaves
  the snapshot, so a later delete of a restored file, or a new run of deletions, is judged by the guard as usual. Restore empties `guard-refused.json`; Allow removes the trip notice.
  The host menu (notice, answers, Connect, Show spaces, Remove, Open at login, Quit, the state line) reads English or Italian (`GuardTexts`, `MenuTexts`); the status file stays English.
  (An earlier version of this section said `deletionRejected` is not in the headers: it is.) **Never `reimportItems`** (root or folder): the system
  drops its database ("reimporting the root item, dropping the database") and the files never downloaded come back as 0-byte conflict copies on the
  server; a folder that already went through a reimport stays empty and is NOT recovered by this method. `guard-trip.json` and `guard-refused.json` are
  written together under one lock, and `refused` in the trip is the number of DISTINCT refused ids (the system retries the same delete, which must not raise the number the menu shows). CLI: `restore-deletions`.
  The limit is `guard_limit` in the settings.
* **Trash on the server**: a delete from Finder is the server's `delete` operation, which **moves to the space trash** (`GET /trash`, `restore`):
  confirmed on the test server (42 entries after the runs above). Nothing is deleted for good by the extension.
* **Download integrity**: every download is hashed (BLAKE3, plain Swift, checked against the official vectors) and compared with the hash the server
  holds for the item. A mismatch deletes the bytes and answers an error the system retries (`integrity`). Compared only when the item's etag is the
  etag that was downloaded (an edit made meanwhile is not corruption) and when the server has a hash. **Verified:** the 300 MiB file, hash check
  included, 89 s through the tunnel; the mismatch itself only in a unit test with a stubbed answer (the real server never sent a wrong byte).
* **Resumable uploads**: the server API supports them (`POST /uploads`, `PATCH` with `Upload-Offset`, `HEAD`, `commit` with `op_id`, `hash`, `create_only`
  or `base_content_rev`). From 8 MiB, in 4 MiB pieces; the session is written to the extension's own folder before the first byte and keyed by path,
  size and hash; the server verifies the hash at commit. **Verified:** a 150 MiB file copied into the domain, the extension process killed (`kill -9`)
  at about 24 MB: the same upload continued (one upload id on the server, the staged file kept growing), the file arrived with an equal SHA-256.
  Smaller files are still one conditional `PUT`.
* **Paged listings**: the server pages `/tree` by name cursor; the client now follows it a page at a time (500 per request) instead of fetching and
  sorting a whole folder, and serves the system's pages of 200 from it. **Verified:** a folder of 3000 entries listed on the Mac in 36 s (the system
  creating 3000 placeholders is most of that); unit test: one request for the first 200.
* **Errors that must not look alike**: 401 (token revoked) is `unauthorized` and the system is told `notAuthenticated`; 403 on one operation is
  `forbidden` and fails that item only (before, a viewer's refused write would have signalled a disconnected domain).

### 12.4 Re-runs asked for

* **Name collision** (`Notes 2.txt`): the earlier fix did not work, and the cause was found: a create of a taken name is a conditional `PUT` with
  `If-None-Match: *` and the server answers **412** (`stale_revision`), not the 409 the extension was waiting for, so it answered "cannot synchronize" for
  ever. And answering the system's collision error was itself wrong for a shared space: the system then **renamed the item that was already on the
  server** (seen: the server's `Report.txt` became `Report 2.txt`), against the repo's rule that the server keeps the name. Now a create on a taken name
  uploads the new bytes as `name (conflict <device> <date>).ext` and returns that item; a folder on a taken name is adopted; a retry adopts an
  existing file only when its BLAKE3 equals ours (same size is not enough). Re-run (agent stopped, `Report.txt` made on the server, then another
  `Report.txt` made in Finder): the server's `Report.txt` untouched, the Mac's bytes on the server as `Report (conflict Mac ...).txt`, and Finder shows
  both (the system accepted the different name; the server's file arrived once the agent signalled).
* **Read-only role** (a viewer token on a fresh domain): `touch`, `rm`, `mv`, `mkdir` inside a folder, and editing a file, are refused by the system
  (`Operation not permitted`); the server never saw them. **Limit found:** in the **root** of the domain the system still lets a file or folder be
  created locally; the server refuses it (403), the item stays on the Mac with a sync error and is never uploaded. A role change is applied to
  items as they are listed again (it does not rewrite items already described).
* **Offline again** (after the changes above, tunnel cut): a downloaded file, a folder already listed and the root answer at once; a folder never listed
  fails in 2.2 s with no hang; an edit made offline is kept and reached the server after the link came back. The role of the person is kept on disk
  (`role-<domain>.json`) and refreshed in the background, so the first listing after the extension restarts needs no network (only the very first
  ever does one request).
* **Revoked token**: the agent shows `sign in again` and stops polling; an already downloaded file stays readable; a file created afterwards
  stays on the Mac (`unauthorized`, nothing is deleted anywhere); after the token is restored everything resumes (12.1). The domain is not removed
  (`isDisconnected` stayed false): the system is only told `notAuthenticated`.

### 12.5 Not verified

* A long idle (hours, display asleep) under App Nap: 12.1 gives the interval over minutes only.
* The signed build *run end to end*, the App Group container and the access-group keychain in use: the profiles and the script's checks are verified (12.2), but the
  signed app and the token hand-over through the access group have not been exercised yet (command above).
* The menu-bar item itself, the onboarding alert, and a login actually starting the agent (no screenshots; no login/logout).
* More than one domain at the same time (a second space) and how heavy N extension instances are.
* An iOS build; macOS older than 26.5.2.
* "Keep Downloaded" from the Finder context menu; the error text as Finder shows it; badges.
* Role changes on already described items; resuming an upload after the *server* restarted.
* The 4 stubbed transfer tests on Linux (skipped there, run on the Mac).
* BLAKE3 speed: **measured 2026-12-28** (Mac M3, release build, 64 MiB in memory, best of 3): the first version **102 MiB/s**, the SIMD
  version (four lanes, unrolled rounds, no allocation per block, whole chunks hashed in place) **409 MiB/s**, 4.0x. Same digests: the
  official vectors, uneven pieces, every block/chunk split, and 300 random inputs compared old against new. A 300 MiB download now spends
  about 0.7 s hashing instead of about 3 s; the hash of an upload from 8 MiB is the same code. Not measured on an Intel Mac or on iOS.

Reproduce: `BACKEND=http APPID=<new id> DISPLAY_NAME="<unique app name>" TEST_CONFIG_REL=<settings JSON under the home folder> Spike/build.sh <out> -`; register
with `pluginkit -a`; `open -n -W --stdout <file> -a <app> --args add`; turn the provider on with `osascript Spike/enable-provider.applescript "<app name>"`
from Terminal.app; start the agent with `open -a <app>`; read `host-status.json` in the settings folder. `open -n` is needed for commands while the agent runs.

## 13. Audit (2026-12-28, after Slice 2b)

A read of the whole Finder path (client, server, docs) with fixes in small PRs. Each subsection says what was **verified** and how.

### 13.1 Sync correctness

* **No collision error anywhere any more.** Section 12.4 found that answering the system's collision error makes the system rename the item
  that is on the server. Two paths still did: a **rename or move onto a name taken on the server** (409 `name_exists`) and a **new folder on a
  name a FILE holds**. Now a move lands as `name (conflict <device> <date>).ext` (`moveTolerant`), a folder on a file's name becomes
  `name (conflict ...)` (`createFolderTolerant`, a folder keeps its whole name as the base), and an existing folder is adopted as before.
* **A retry after a lost reply is not a conflict.** A replace whose answer never arrived is sent again by the system on the old base: the
  server answers 412 and the old code made a conflict copy of the person's own bytes. `replaceOrConflictCopy` now compares the server's hash
  with the BLAKE3 of the local file first: equal is "done". (The `X-Op-Id` of each attempt is new, so the server's own idempotency never saw
  the retry; the large-file path ends in the same 412 at commit and the same rule.)
* **Names are compared as the server compares them**: `nameKey` = NFC + lower case, the server's `name_key` (case and normalisation
  insensitive, like APFS). A folder `photos` on the server is adopted by a `Photos` made in Finder; two names that differ only by case or by
  NFC/NFD cannot both exist on the server, so the Mac never sees such a pair.
* **`expected_item`** is sent with every move and delete: if the path now holds another item (renamed and recreated on the server between the
  lookup and the operation) the server answers `item_mismatch` instead of acting on the wrong item.
* **The mass-delete guard fails closed**: a lookup or a listing that fails while counting a folder is an error the system retries, not
  "weight 1" (before, a big folder whose listing did not arrive went through as one deletion).
* **Folder-only shares are not offered as domains**: `/v1/files/spaces` lists a space shared as some folders with `root: null`; such a domain
  could never list and said "sign in again" for ever. Skipped until folder grants are supported in the extension.
* **Plain http**: `127.` as a prefix accepted any NAME starting with it (`127.0.0.1.example.org`); only a dotted-quad loopback is accepted now.

Verified: unit tests on the Mac (`swift test`, 60 tests, FakeBackend and stubbed HTTP). **Not verified on a live domain**: the Finder rename
onto a server-taken name and the folder-on-a-file case (they need a race with the server that the scripted runs did not create).

**Known limit, not changed:** a folder delete sends the folder's `dir_rev` as read at the moment of the delete, not as the Mac last saw it
(the system's item version of a folder does not carry it). So a folder deleted on a Mac that was offline while files were added inside it on
the server takes those files to the server trash too (recoverable there). Carrying `dir_rev` in the folder's version would refuse every
folder delete after any change below it that the Mac made itself, because the extension does not report the folder as changed; a proper fix
needs the server to report the folder (or a delete "as of" a journal cursor). Proposed, not built.

### 13.2 Round trips and the cost of a poll (measured)

* **A poll no longer scans the space.** `GET /v1/files/spaces` summed the size of every item and every version of each space on every
  request (`usage`, `versions_usage`), and the agent asks every 5 s. The client now sends `?heads=1` (the server answers only epoch, head,
  root and role; an older server ignores it). Measured on a throw-away server (release build, invented data, median of 20 local requests):
  **100 200 items: 7.6 ms full, 0.25 ms with `heads=1`**; 50 100 items: 4.0 ms and 0.28 ms. The extension's role refresh and the
  onboarding check use the same light request.
* **A change round is one lookup, not one request per change.** `changeReport` asked `GET /items/{id}` for each changed item; it now uses
  `POST /v1/files/{space}/lookup` (500 ids a request). Measured, 1000 changed items, one kept-alive connection on the same machine:
  **1000 GETs 1.40 s, 2 lookups 0.017 s**. Through a network the difference is one round trip per item (1000 x the RTT). An older server
  without the route is asked one by one (probed once per process).
* **A write costs one lookup, whatever the depth.** `pathOf` walked up the folders (`GET /items/{id}` per level); it reads the server's
  `path` from one request. Requests per operation, before and after (folder depth d): create file d+1 -> 2, move 2d+3 -> 3, delete
  d+2 -> 2, download 3 -> 2 (the item read for the hash check is handed back to `fetchContents`).

Verified by unit tests that count requests (`testAWriteDeepInTheTreeCostsOneLookupNotOnePerFolder`, `testChangesAreDescribedInOneLookupNotOnePerChange`,
`testAnOlderServerWithoutLookupIsAskedOneByOneAndOnlyProbedOnce`) and by `cargo test -p eri-files-server --test sync_api` for the two
routes. **Not measured**: battery on the Mac (the request every 5 s is unchanged; only its server cost went down).

### 13.3 A replaced token

* **The extension kept the token it started with.** It reads the token once, when the system starts its process; the host re-reads it
  every 30 s, but a person who signed in again with a NEW token (after a revoke) left the extension sending the old one until the system
  happened to stop the process. Now a 401 makes the backend ask the keychain (`tokenSource`): a different stored token is used from then on
  and the request is tried once more; the same token, or none, keeps the 401 (`notAuthenticated`, sign in again).
* **The held items go at once.** When the host sees the connection change (a new token or server), or comes back from "sign in again"
  to "connected", it tells every domain that `notAuthenticated` is resolved, so the system retries what it was holding instead of waiting.

Verified: unit test `testA401WithANewStoredTokenRetriesOnceWithItAndTheSameTokenDoesNot` (one retry, with the new token, and it stays);
the host compiles (type-checked on the Mac). **Not verified on a live domain** (needs the signed build: the shared keychain).

## 14. Leaving the system cloud drive: check before you switch it off

A folder that the system's cloud service keeps in sync (Desktop, Documents) may hold **placeholders**: files whose bytes are not on the
disk. Copying or claiming such a folder silently skips them. So the order is fixed: **download, measure, compare, only then switch the
cloud option off and claim the folder.** The tool is `apps/eri-finder/scripts/folder-manifest.py` (Python 3 standard library; it uses the
`blake3` module or `b3sum` when one is installed, else a slow pure Python hash). It never writes to the folder or to the server: `scan`
writes one local manifest, `compare` only sends `GET` requests. Logs carry counts and the verdict; names live only in files that the
script writes with mode 0600.

1. **Back up the Mac first.** Nothing below replaces a backup.
2. **Download every placeholder.** In Finder, select the folder, choose "Download Now" (or the equivalent of your system version), and
   wait until nothing is waiting. A scan lists the placeholders it meets and the verdict will not pass until there are none:
   `folder-manifest.py scan ~/Documents --out before.json`. Repeat steps 2 and 3 until it reports `placeholders: 0`.
3. **Make the manifest** (count, bytes, BLAKE3 of every file) with the command above. Add `--dry-run` to only look at the numbers.
4. **Switch the cloud option off for that folder and claim it in ERI Files.** Only after steps 2 and 3 are clean.
5. **Compare with the space**, using a device token from the environment or a 0600 file (never on the command line):

   ```
   export ERI_FILES_TOKEN=...            # or: --token-file ~/.eri-token (chmod 600)
   folder-manifest.py compare before.json --server https://files.example.org --space nova-docs --report diff.json
   ```

   `--tree-file` takes a listing saved earlier (`--save-tree`) instead of the network.
6. **Read the verdict.**
   * `PASS`: 0 missing, 0 different, 0 placeholders, 0 without a server hash. Files that exist only in the space are reported and do not
     fail the check (another device may have added them); `--strict-extra` makes them fail.
   * `NOT PASS`: do not delete anything on the Mac. `diff.json` (names, local only) says what to look at; fix it and compare again.
   Exit code: 0 pass, 1 not pass, 2 an error (unreadable input, server unreachable).

Not covered: folders and empty directories are not counted, links are not followed, `.DS_Store` is skipped, and names are compared after
Unicode normalisation (NFC). Tags and extended attributes are not part of the manifest.

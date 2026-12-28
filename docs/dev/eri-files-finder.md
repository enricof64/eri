# ERI Files in Finder (macOS) and in the Files app (iOS): decision and plan

Status: **design, the portable core, a first Mac session and the real-backend slice (2026-12-28, section 11).** `apps/eri-finder/ERIFilesCore` (item model, paging, change
anchors, error mapping, domain naming, a fake backend) is built and unit-tested (12 tests) with Swift on Linux and on a Mac. The Apple side
(`ERIFilesProvider`, inside `#if canImport(FileProvider)`) now **compiles** with the Xcode 26.6 SDK for macOS and for iOS (unsigned
`xcodebuild`). A spike harness (`apps/eri-finder/Spike`) registered a test domain on a real Mac; section 7 records what that showed and what
is still open. Where a claim comes from a page on developer.apple.com it says *(Apple docs)*; from the SDK headers or a run on the Mac it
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

* **Apple Developer Program** account and its **Team ID** (10 characters). Given to the generator as `ERI_APPLE_TEAM`; never committed.
* In the portal: explicit **App IDs** for the host app, the extension (and the iOS pair); capabilities **App Groups** (one group) and **Keychain
  Sharing**; for development, the **File Provider Testing Mode** capability (development only).
* **Provisioning profiles** (restricted entitlements only work with a profile embedded in the bundle): macOS development profiles, and **Developer ID**
  profiles for the same IDs for notarised distribution. The `release` environment already holds the Developer ID Application certificate and the
  notarisation API key used by `files-mac-release.yml` *(repo)*; the profiles must be added as secrets by him.
* The owner's Mac currently has only Apple Development identities *(eri-files-mac.md section 6)*: enough for ad-hoc and development builds, **not for
  distribution**. TestFlight (internal) is the simplest route to a second Mac, the notarised download the route for the rest.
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
| 6 | New file and edit on the server show in Finder | pass in 1 to 4 s **with the host `watch` command running**. Without it nothing arrived: the extension process is stopped when idle, so its own poll timer dies with it. The product needs a long-lived poller (the menu-bar host) or push |
| 7 | Offline: a file already downloaded | pass: opens and edits; the edit is kept |
| 8 | Offline: a file never downloaded | the read fails after about 1 s with `Operation timed out` (the system's face of `serverUnreachable`); a folder never listed does not list. Nothing hangs. With the server **hanging** (container paused) the read fails after 17 s (8 s request timeout, then one retry) |
| 9 | Offline: create a file and a folder, edit a file | pass: they stay on disk and **upload on their own after the network returned** (2 to 4 s) |
| 10 | Conflict: edit on the Mac offline, edit of the same file on the server, then reconnect | pass: the server keeps its version, the Mac's bytes become `Notes (conflict Mac 2026-12-28 194627).txt` on the server, and the Mac's `Notes.txt` shows the server version. Nothing was overwritten, nothing lost |
| 11 | Name taken on the server (the system creates `Notes.txt` locally while the server already has one) | seen once with the first build: a plain `cannotSynchronize` left the local file stuck as `Notes 2.txt` with the system retrying. The extension now answers the system's collision error carrying the server item (`fileProviderErrorForCollision`); **that fix was not exercised again** (the later runs never hit a collision) |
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

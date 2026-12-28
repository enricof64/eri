# ERI Files on macOS: design and milestone plan

> Finder integration (File Provider, one domain per space, shortcuts, slices): [`eri-files-finder.md`](eri-files-finder.md).

Status: **the Mac app syncs folders** (crate `eri-files-sync`, Compose app). It is **not** a File Provider: that work (M3) has not started and there is no Swift File Provider code, so there is no Finder integration and no on-demand files yet (see `eri-files-file-provider.md`). The rest of this page is the original design and milestone plan. Everything marked *(verified)* was read from a
primary source on the day of writing (the macOS 26 SDK headers of Xcode 26.6, this repository, the running server code).
Everything marked *(unverified)* is from memory or from documentation that could not be fetched (Apple's pages are
rendered by script and came back empty) and **must be checked in M1 before anything is built on it**.

Read first: `eri-files.md` (the server), `eri-files-sync.md` (the folder engine and its simulation), `eri-files-folder-sharing.md`
(scoped members), `eri-files-app.md` (the Android/iOS contract). Wording rule of this page: the product is "a cloud-drive style sync".

## 1. Verdict

A first-class macOS experience (files on demand in Finder, offline pinning, eviction, conflict handling, fast incremental
sync) is **feasible**, and most of the hard part already exists:

* The server contract is sufficient for a client: `GET /spaces` (epoch, head, root), `GET /{space}/tree` (paged listing),
  `GET /{space}/changes?cursor=<epoch>.<seq>` (a journal that says "item X changed"), `GET /items/{id}` (the current state),
  `GET /items/{id}/content` with `Range`, `PUT /content` (conditional, atomic), `POST /ops` (mkdir, move, delete with base
  revisions and operation ids), `GET /ops/{op_id}` (was it applied), resumable `/uploads`. *(verified in `api.rs`)*
* The client engine exists and is verified by simulation: `eri-sync-core` (pure planner, 1,000,000 seeds green) and
  `eri-sync-fs` (`DirFs`, SQLite state, `HttpTransport`, the `eri-sync` command). It keeps **one ordinary folder** in step.
* What does not exist is the **provider side**: a File Provider extension does not own a folder. The system owns the files
  on disk (placeholders, materialised copies) and calls the extension. That needs a different, thinner core (an index of the
  remote tree, a change feed with an anchor, a hashed fetch, and a local-change pipeline). M0 builds the read half of it.

Estimated total to a daily-usable Mac client (M0..M6): **~340-470 agent hours**, of which about 45% needs the owner's Mac.

## 2. Architecture (recommended)

```
 Finder  <--->  fileproviderd  <--->  ERI Files.appex (Swift, NSFileProviderReplicatedExtension, sandboxed)
                                          |  narrow C ABI (static lib, ~25 functions, JSON in/out)
                                          v
                              liberi_files_sync  (Rust: eri-files-sync + eri-sync-core seams)
                                          |  SQLite in the App Group container, files in the domain's own folder
                                          v
                              /v1/files over HTTPS (URLSession in Swift supplies the Transport; or Rust + rustls)

 ERI Files.app (host, menu bar, SwiftUI): sign-in, domain add/remove, status, conflicts, pin/evict, settings
        |  XPC service exposed by the extension (NSFileProviderService) + shared App Group container + Keychain group
```

Eight rules:

1. **One Swift extension, one Rust core, one narrow boundary.** Swift owns everything Apple-shaped (enumerators, item
   objects, `NSFileProviderManager` calls, XPC, UI). Rust owns everything that must be right and testable without a Mac
   (index, anchors, journal client, hashing, transfers, queue, conflict policy). The boundary is a C ABI, see section 4.
2. **The item identifier is the server's item id** (a UUID, stable across rename and move). The working set is the set of
   items the index holds; the **sync anchor is a local monotonic counter** (`change.anchor`, M0), never the server cursor:
   the cursor moves in batches and is lost on a 410, while an anchor the extension owns can always be answered ("nothing
   since", "these items", or "unknown": `syncAnchorExpired`, which makes the system enumerate again).
3. **A 410 / new epoch is `syncAnchorExpired` plus a full listing**, and the listing never deletes local data by absence:
   what the system holds that the server lacks is reported upward as a new item to upload only with evidence (as the folder
   engine already does with `quarantine`), never silently dropped.
4. **Conditional writes only.** `modifyItem` carries the system's *base version*; the core maps it to `If-Match` / the base
   revisions of `/ops`. A 412/409 produces a **conflict copy** (the folder engine's rule: the server keeps the name, the local
   bytes become `name (conflict <device> <date>).ext` and are uploaded as a new item). Edit beats delete, delete beats rename.
5. **Unknown outcomes are durable**: operation ids are persisted before a request leaves and asked about (`GET /ops/{id}`)
   after a crash (the folder engine's invariant 3, reused as is).
6. **Content hash is BLAKE3 everywhere** (server `hash`, `X-Content-Blake3` on upload, verification after every fetch).
   `itemVersion.contentVersion` = the item's `content_rev` and hash; `metadataVersion` = `place_rev`.
7. **The host app is a menu-bar utility in SwiftUI, not the Tauri shell** (section 5).
8. **No new server wire types.** Reuse `eri-sync-core::{Transport, RItem}`; the gaps found are in section 9.

## 3. What the File Provider API gives us *(verified in the macOS 26 SDK headers unless marked)*

| Need | API | Notes |
|---|---|---|
| Register a drive | `NSFileProviderManager.add(NSFileProviderDomain)` | one domain per account/space set; shown in Finder's sidebar and under `~/Library/CloudStorage` *(unverified path, behaviour of macOS 12+)* |
| Replicated extension | `NSFileProviderReplicatedExtension` (macOS 11+) | `item(for:)`, `fetchContents`, `createItem`, `modifyItem`, `deleteItem`, `enumerator(for:)`, `materializedItemsDidChange`, `fetchPartialContents` (macOS 13+) |
| Working set + changes | `NSFileProviderEnumerator`: `currentSyncAnchor`, `enumerateChanges(for:from:)`; `signalEnumerator(for: .workingSet)` | `NSFileProviderError.syncAnchorExpired` restarts enumeration |
| Materialised set | `NSFileProviderManager.enumeratorForMaterializedItems`, notification `NSFileProviderMaterializedSetDidChange` | the roles are reversed: the system tells us what is on disk |
| Pending set | `enumeratorForPendingItems` (macOS 11+/iOS 16) | what is waiting to be uploaded: feeds the status UI |
| Pin / evict | `NSFileProviderContentPolicy` (`.downloadLazily`, `.downloadEagerlyAndKeepDownloaded`, macOS 13+); `evictItem(identifier:)` | eviction fails with `unsyncedEdits`, `nonEvictable`, `EBUSY` (open file) |
| Download on request | `requestDownloadForItem(withIdentifier:requestedRange:)` | used for "Keep downloaded" and prefetch |
| Reimport | `reimportItems(below:)` | after a resync: forces the system to re-read a subtree |
| Barrier | `waitForStabilization` | tests: wait until our changes are acknowledged |
| Thumbnails | `NSFileProviderThumbnailing` (`fetchThumbnails`) | the server already serves thumbnails (`media.rs`); cache by `contentVersion` |
| Finder badges / decorations | `NSFileProviderItemDecoration` (`decorations` on the item) | status icons (syncing, conflict, shared) *(unverified: macOS version floor)* |
| Quick Look / Spotlight | the system reads materialised files; `NSFileProviderSearching` for server-side search *(header present: `NSFileProviderSearch.h`)* | names and content of dataless files are NOT indexed by Spotlight; see section 7 |
| Host <-> extension | `NSFileProviderService` (XPC), App Group container | the extension is a separate sandboxed process |
| Disconnect | `NSFileProviderDomain.isDisconnected`, `NSFileProviderManager.disconnect(reason:options:)` | for sign-out / token revoked |
| Testing | `NSFileProviderDomain.testingModes`, `NSFileProviderTesting.h` | simulated operations for the Swift integration tests |

**Desktop & Documents folder redirection IS an API on macOS 15+** (`NSFileProviderKnownFolderLocations`,
`NSFileProviderManager.claimKnownFolders(_:localizedReason:)`, `releaseKnownFolders`, protocol
`NSFileProviderKnownFolderSupporting`; availability macro `macos(15.0)`, desktop only). *(verified in
`NSFileProviderKnownFolders.h`)*. This corrects the assumption that third parties cannot do it. What is **not** verified:
whether Apple gates it with an entitlement or a manual approval for non-Apple providers (the headers mention none, the
documentation could not be fetched), what the user must confirm, and how safe it is for real data (it moves the user's
Desktop and Documents into the domain: the highest-risk feature in the product). Decision: **last milestone (M6), opt-in,
behind a spike**, never default.

## 4. The boundary Swift <-> Rust: C ABI, not UniFFI, for the extension

| | UniFFI (Swift bindings) | C ABI (hand-written header, `cbindgen`) |
|---|---|---|
| Ergonomics in Swift | generated async/throws API, records, enums | thin wrapper written by hand (~300 lines Swift) |
| Weight in the extension | generated scaffolding, extra runtime support code, a proc-macro stack in the build | one static library, no generated glue |
| Memory in the extension | the extension is a short-lived process with a modest memory budget *(unverified numbers: ~20-30 MB is quoted for iOS; macOS is looser but not unlimited)* | smallest possible; we control every allocation |
| Evolution | bindings regenerate with the interface: great while the interface is large and moving | a stable, tiny surface does not need generation |
| Prior art in the repo | F0 spike: UniFFI 0.33 builds for Swift/macOS and Kotlin *(plan addendum)*; no UniFFI in production code yet | none |
| Testability without a Mac | the Rust side is the same either way | the C ABI can be exercised from Rust tests and from a 50-line C harness on Linux |

**Pick: C ABI with JSON messages for the macOS extension** (about 25 functions: `open(dir, config_json)`, `refresh()`,
`item(id)`, `children(id, page)`, `current_anchor()`, `changes_since(anchor)`, `fetch(id, dest_path)`, `create(json)`,
`modify(json)`, `delete(json)`, `queue_status()`, `close()`; every call is blocking and returns a JSON string the wrapper
frees). It is small, fully testable from Rust, has no generated code to audit, and the same functions are what the Tauri
side or a future iOS extension would call. UniFFI stays the choice for the **Android** binding (Kotlin has no comparable
hand-written alternative). If the C surface grows beyond ~40 functions in M3, switch the Swift side to UniFFI: the Rust
core does not change. `unsafe_code = "forbid"` is a workspace lint: the FFI lives in its own crate (`eri-files-sync-ffi`,
M2) which is the only place that allows `unsafe`, with a documented exception in `rust.md`.

Networking: **Swift supplies the `Transport` bytes (URLSession)** where the system needs it (background sessions,
system proxy, certificates, App Transport Security, `NSURLSession` upload tasks that survive extension suspension) and
Rust supplies the logic. Rust's own `HttpTransport` speaks `http://` and, since 2026-12-23, `https://` (rustls); for
a tool and for tests that is right, for the extension it is not. M2 defines the callback table the C ABI uses for HTTP.

## 5. Host app: SwiftUI menu-bar app, not the Tauri shell

| | Tauri shell (`apps/eri-desktop`) | Native SwiftUI host |
|---|---|---|
| Hosts a `.appex` | Possible but fights the tool: the extension is built by `xcodebuild`, copied to `Contents/PlugIns`, signed inside-out, and the Tauri bundler does not manage it (its bundle already carries a hardened-runtime entitlements file with only audio and network) | Native: one Xcode project, targets app + extension + shared framework |
| Entitlements and sandbox | The Tauri app is **not** sandboxed (WebView, microphone); a File Provider host does not need the sandbox but the extension does; mixed signing is manual | App and extension signed by Xcode with matching team and groups |
| XPC / `NSFileProviderManager` | needs an Objective-C/Swift bridge from Rust | direct |
| UI of the product | the same web UI as the rest of ERI (reuse) | a small native status/settings UI; the full Files UI stays in the ERI web app, opened with one click |
| Windows/Linux | same code | not applicable (separate clients) |
| Maintenance | one desktop wrapper | a second wrapper, but tiny (status, sign-in, pin, conflicts) |

**Pick: a native SwiftUI menu-bar host (`ERI Files.app`) in one Xcode project with the extension.** Reason: the extension
forces Xcode into the build anyway, and every File Provider API the host calls is native. The Tauri `eri-desktop` stays the
product for the rest of ERI and can open the Files section; it does not host the extension. The risk (two wrappers) is
bounded because the host contains no business logic: it calls the Rust core through the same C ABI and shows state.

## 6. Developer-account requirements: what the owner must enable

Observed on the owner's Mac *(verified, read-only, 2026-12-22)*: macOS 26.5.2, Xcode 26.6, Swift toolchain present, only
**Apple Development** signing identities (3), and 18 iOS-side provisioning profiles. There is **no Developer ID Application
identity and no distribution certificate** on that machine, and no Rust toolchain on the Mac's PATH (cargo exists in `~/.cargo`).

Needed, in the Apple Developer portal (paid Apple Developer Program account; the Team ID is the same one that signs the iOS apps):

1. **App IDs (explicit, not wildcard):** `<prefix>.eri.files` (host) and `<prefix>.eri.files.provider` (extension).
2. **Capabilities on both App IDs:** *App Groups* (one group, e.g. `group.<prefix>.eri.files`, for the shared SQLite and
   state), *Keychain Sharing* (or use the App Group's keychain access group) for the device token. **File Provider is not a
   separate capability toggle in the portal as far as is known** *(unverified: confirm in the portal; on iOS the extension
   point alone suffices; if a "FileProvider" / "File Provider Testing Mode" entitlement shows up, enable it)*.
3. **Certificates:** *Apple Development* (exists) for local runs; **Developer ID Application** (+ Developer ID Installer if a
   `.pkg` is wanted) for direct distribution with notarisation; *Apple Distribution* / *Mac Installer Distribution* if the
   Mac App Store is chosen.
4. **Provisioning profiles (macOS):** a development profile and a Developer ID (or App Store) profile for each of the two
   App IDs. A File Provider extension that uses an App Group needs a **provisioning profile embedded in the bundle**
   (restricted entitlements are only honoured with a profile), so a plain `codesign` of an unprofiled binary will not do.
5. **Notarisation:** an app-specific password or an App Store Connect API key for `notarytool`; the hardened runtime on
   both targets; the extension sandboxed (`com.apple.security.app-sandbox`) with `com.apple.security.network.client`
   and `com.apple.security.application-groups`.
6. **Test devices:** none for macOS development profiles tied to the Mac's own UDID; add the Mac in "Devices" if the portal
   asks.

Distribution:

| Channel | Works for a File Provider app | Limits |
|---|---|---|
| Direct download, Developer ID + notarisation | yes | needs the Developer ID certificate above; updates by us (a self-updater or Sparkle-style) |
| Mac App Store | yes, File Provider apps are allowed *(unverified in current review guidelines)* | sandbox mandatory on the host too; review of the cloud-account flow; no network listeners; slower release cycle |
| TestFlight for macOS | yes, same bundle as the App Store build | good for a second person's Mac without a notarisation pipeline |

**Recommendation:** TestFlight (internal testers) first, because the owner's account already runs it for iOS; Developer ID
direct download when a non-TestFlight install is needed. Do not plan the public App Store in this phase.

## 7. Cloud-drive features: feasible and not

| Feature | Verdict | How |
|---|---|---|
| Files on demand (dataless placeholders in Finder) | **Yes** | replicated extension, `fetchContents` |
| "Keep downloaded" / offline pinning | **Yes** | `contentPolicy = downloadEagerlyAndKeepDownloaded` per item, folder inherits |
| Optimise Mac storage (automatic eviction) | **Partly** | the system evicts items it may (`downloadLazily`), and `evictItem` lets us do it on a policy (LRU, low disk). It is a provider policy, not a system-wide switch like the one the built-in cloud drive has |
| Desktop & Documents sync | **API exists on macOS 15+, approval unverified, high risk** | M6 spike, opt-in |
| Selective sync | **Yes, by design** | excluded subtrees are simply not in the working set (and `AllowsExcludingFromSync` for per-item user opt-out, macOS 11.3+) |
| Conflict "versions" | **Partly** | no Finder "Versions" browser for third parties; conflicts are visible copies plus a status-bar list; server versions are restorable from the ERI Files app (`/versions`) |
| Finder tags | **Partly** | tags are extended attributes on the placeholder; the provider can carry them as item metadata `(unverified)` and the server has no tag field today: a protocol gap, not planned before M5 |
| Spotlight indexing | **Partly** | names of items the system knows appear in Finder search; **content** is indexed only for materialised files; server-side search can be offered through `NSFileProviderSearching` and the ERI search UI |
| Quick Look | **Yes** | on a placeholder the system downloads on demand; thumbnails from the server cache |
| Sharing a link | **Yes** (our server) | a host-app "Copy link" action (the file's path is mapped back to its item id; the link is made by the server). A Finder context-menu entry needs a separate extension: not planned |
| Real-time collaboration, the system share sheet with participants | **No** | system sharing UI for third parties is limited to what `NSFileProviderItem.isShared` and sharing-related properties expose |
| Time Machine | **No special support** | materialised files are backed up like any other; dataless are skipped by the system |
| Windows/Linux | not here | separate clients |

## 8. Scale, performance, failure modes

Targets (to be measured in M0/M3, none claimed yet):

* **100,000 items:** first listing under ~3 minutes on a LAN (500 items per page, 200 pages; the folder engine already pages
  at 500). Index memory under ~60 MiB resident in the extension. Enumeration pages of 200-500 items to the system.
* **Incremental change:** a remote edit appears in Finder within ~5 s of the journal moving (poll every few seconds while
  the host runs; the system does not give us a push channel: M5 adds the server's notification as a wake-up hint, polling
  stays the truth).
* **Fetch:** streamed to disk, never held whole in memory; resumable via `Range` for large files (the server supports it).
  Uploads: `PUT` today restarts a cut transfer; the resumable `/uploads` path exists server side and is used from M4.
* **Hash cost:** BLAKE3 ~1-3 GB/s per core on Apple silicon; hash while streaming, never as a separate pass.

Failure modes and the rule for each:

| Failure | Behaviour |
|---|---|
| Network lost mid-transfer | the temp file is dropped, the system retries (`NSFileProviderError.serverUnreachable`), nothing partial is installed |
| Token revoked / space revoked | domain `disconnect`, files stay on disk, **nothing is deleted** |
| 410 / new epoch | `syncAnchorExpired`, full listing, local-only items are reconciled by hash, never deleted by absence |
| Extension killed mid-commit | operation ids are persisted first; recovery asks `GET /ops/{id}` |
| Mass delete (e.g. a mounted volume vanished) | the folder engine's guard (20% and 50 files) applies before any delete is sent |
| Name APFS cannot hold / case collision | reported, never rewritten (`invalid_name`, `hidden_to_ci_client`) |
| Disk full | `NSFileProviderError.insufficientQuota`-style error to the system; no `.eri-part` left |
| fileproviderd restarts the extension | all state is in SQLite (WAL, `synchronous=FULL`); on start the core resumes from the last anchor |

## 9. Gaps in the protocol and the existing client (found while reading, not invented)

1. **Folder-only members use a sealed cursor** (`changes_scoped`): the cursor is an opaque, MAC-protected token, `changes`
   returns the item rows themselves (not just ids), and a first call without a cursor is a 410 that hands out a cursor.
   `HttpTransport` and the `Transport` seam assume `cursor = <epoch>.<seq>`, `head` from `/spaces` and `touched` ids. So a
   **shared-folder space cannot yet be mirrored** by the provider core or by `eri-sync`. M1 adds an opaque-cursor variant to
   the seam (`Changes.cursor` as an opaque string) and tests it against the scoped routes.
2. **Journal rows do not name ancestors** (known, `eri-files-sync.md`): the provider core relists a touched folder, which is
   correct and costs one `tree` call per touched folder per batch.
3. **No push channel for changes.** Polling only. A hint endpoint (server-sent events or the ntfy topic) is an M5 item.
4. **No tags / extended attributes on the wire.** Finder tags cannot round-trip.
5. **Thumbnails and previews are server routes** (`media.rs`) but not exposed through the `Transport` seam: M3.
6. **`HttpTransport` is `http://` only** and opens one connection per request (`Connection: close`). Fine for a CLI and
   tests; the extension needs HTTPS and connection reuse (M2: URLSession-backed callbacks).
7. **`Transport::put` uses `PUT /content`**, not resumable `/uploads`: a cut upload restarts. M4.
8. **Packages and bundles** (`.app`, `.pages`, `.photoslibrary`) are folders that apps rewrite in place: the File Provider
   system treats packages as opaque units. The engine still treats them as folders. Decision in M4.

## 10. Test strategy

* **Rust, no Mac:** unit and property tests for the index, anchors and mirror (M0 has the first ones); the integration tests
  start a **real `eri-files-server` in the same process** (as `sync_api.rs` does) with invented data; the existing
  `eri-sync-core` simulation (20,000 seeds in the gate, 1,000,000 on demand) keeps judging the shared planner and the conflict
  rules; M3 adds a *provider simulation* (the system's role played by a model: creates, modifies, evicts, signals) driven by
  the same seeds, with the invariants "no loss", "anchors answer exactly the changes", "no deletion by absence".
* **C ABI harness on Linux:** a small C program and a Rust test call the exported functions in the same order the Swift
  wrapper does (open, refresh, enumerate, fetch, close) and check JSON shapes.
* **Swift integration on the Mac:** XCTest using `NSFileProviderDomain.testingModes` and `NSFileProviderTesting` to drive
  `createItem/modifyItem/deleteItem` and the enumerators against a local `eri-files` binary (the Mac checklist already
  builds it for `aarch64-apple-darwin`); `waitForStabilization` as the barrier.
* **Manual checklist (Mac, a person):** the 14 items of `eri-files-sync.md` plus: dataless open of a 2 GB file; pin and evict
  a folder; edit while offline then reconnect; two Macs edit one file (a conflict copy, both versions recoverable); rename a
  folder with 10,000 children; sleep/wake mid-transfer; sign out and back in; revoke the device; fill the disk; case-only
  rename; NFC/NFD names; remove the domain with files materialised (data stays).
* **Soak:** five days of daily use on one real folder before any "stable" label, as the plan requires for F2.

## 11. Milestones (Sonnet-agent hours; "Mac" = needs the owner's Mac or a Mac session)

| | What | Hours | Mac |
|---|---|---|---|
| **M0** | Crate `eri-files-sync`: index (remote tree, local change anchor), journal client over the existing `Transport`, hashed atomic fetch, one-way `pull` command, tests against an in-process server. **In this PR.** | 14-18 (done in this PR) | no |
| **M1** | Spikes on the Mac: a hello-world replicated extension in Xcode with the real provisioning; run M0 as the data source through a static lib; verify section 3 *(unverified)* items; opaque-cursor `Transport` variant for folder-only members; decide the Developer-portal checklist | 28-40 | yes (half) |
| **M2** | `eri-files-sync-ffi` (C ABI, the `unsafe` exception), Swift wrapper, HTTP callback table (URLSession), host app skeleton (menu bar, sign-in via the system browser, Keychain, domain add/remove), read-only domain with placeholders and `fetchContents` | 60-80 | yes (70%) |
| **M3** | Enumerators with anchors and `signalEnumerator`, materialised-set tracking, thumbnails, pin and evict, Finder decorations, status UI, the provider simulation test | 60-80 | yes (50%) |
| **M4** | Write path: `createItem/modifyItem/deleteItem` through the engine's conditional writes, durable operation ids and op lookup, conflict copies, resumable uploads, mass-delete guard, packages decision | 80-110 | yes (50%) |
| **M5** | Robustness and polish: wake-up hint from the server, offline queue UI, sleep/wake and network changes, selective sync UI, notarised build + TestFlight pipeline, 5-day soak | 60-90 | yes (70%) |
| **M6** | Optional: Desktop & Documents claim (spike first), Finder tags, Spotlight/search integration | 40-70 | yes (90%) |

M0..M5 total **302-418 h**; with M6 **342-488 h**. The estimate is widest where Apple's behaviour is unverified (M1 narrows
it). Roughly 55% of the hours (M0, most of M2's Rust, the simulation, the C harness) run on this server without a Mac.

## 12. Decisions for the owner (five)

1. **Developer account and channel.** Enable the portal items of section 6 (two explicit App IDs, App Groups, Keychain
   sharing, profiles) and create a **Developer ID Application** certificate. *Recommendation:* yes; ship via TestFlight first
   (no notarisation pipeline needed for a second person's Mac), Developer ID direct download second, no public App Store now.
2. **Host app technology.** Native SwiftUI menu-bar host in one Xcode project with the extension, versus hosting the extension
   inside the Tauri shell. *Recommendation:* native SwiftUI (section 5); the Tauri app stays for the rest of ERI.
3. **Boundary.** C ABI with JSON for the extension (UniFFI for Android). *Recommendation:* C ABI; revisit if it passes ~40
   functions.
4. **Does the Mac get a folder engine too?** Keep `eri-sync` (a real folder, works today, no Apple account) as the
   power-user and fallback mode next to the File Provider, or retire it once M5 is stable. *Recommendation:* keep it; it is
   the only mode that works with no Apple signing, and it is the safety net while the provider matures.
5. **Desktop & Documents redirection (M6).** Offer it at all? *Recommendation:* not before M5 plus a month of soak; never on
   by default; only after the spike confirms the approval path and a tested way back (`releaseKnownFolders`).

## 13. M0 as built

`rust/crates/eri-files-sync` (library plus the `eri-files-sync` command), reusing `eri-sync-core::Transport`/`RItem` and
`eri-sync-fs::HttpTransport`; no wire type is redefined.

* `index.rs`: SQLite (WAL, `synchronous=FULL`): `item` (the remote tree), `change` (a local, monotonic log; its `anchor` is the
  File Provider sync anchor; `changes_since` collapses to the last kind per item and answers "expired" below the floor or for
  an unknown anchor), `local` (what `pull` wrote), `meta` (epoch, cursor, root).
* `mirror.rs`: `refresh` = full listing (first run, new epoch, 410; cursor taken from the head read BEFORE listing; absence
  from a complete listing drops the index entry, never a disk file) or the journal (each touched id `stat`ed; a touched
  folder is relisted; the cursor advances after the whole page).
* `fetch.rs`: stream, BLAKE3 while writing, verify size and hash against the index, fsync, atomic rename; a mismatch
  (`Changed`) or a cut leaves nothing behind.
* `pull.rs`: one-way mirror that never destroys a byte it did not write (`exists_untracked`, `locally_modified`,
  `kept_modified`), follows server renames, reports unwritable names and case collisions, and has the 20%/50-file guard.

```
ERI_TOKEN=... eri-files-sync pull --server http://HOST:PORT --space NAME --token-env ERI_TOKEN --dir ./mirror
eri-files-sync changes --dir ./mirror --anchor 12
```

The tests (`tests/mirror.rs`) start the real server in the process on a loopback port with invented data and cover: full
listing then a second no-op pull; journal path with edit, add, move and delete by another writer; anchors (future, expired
after compaction); resync after a lost epoch; refusals to touch untracked or locally edited files; and the command line with
the token in the environment.

Run it like every Rust job (`rust.md`): in the pinned image, one heavy command at a time, own target directory:
`cargo test -p eri-files-sync`.

## 14. The Mac app as built (2026-12-23): folders first, Compose Desktop

Decision recorded here because it differs from section 5: **the first Mac client is the folder engine plus a Compose Desktop shell**,
not the File Provider extension. The folder engine was always meant to stay (decision 4: the mode that works with no Apple signing and
the safety net while the provider matures); what the owner needed first was an app that shows spaces, folders, files, shares and
invitations and keeps real folders in step. The File Provider path (M1 to M6) is untouched and still the way to files on demand.

* **Shell.** `apps/eri-desktop-files` (its README says how to build): Compose Desktop on the JVM. The screens are the SAME as the phones':
  `FilesRoot` of `:core:filesui` (Files, Search, Shared; the files address, invitations, devices), over `:core:files` (`NativeBackend`,
  the offline cache, pins). The Mac adds a rail (Files, Folders, sign out), a connect page (server address, optional files address,
  token, or the demo with invented files) and **Folders on this Mac**.
* **How the code is shared.** The shared modules are Android + iOS only and each has `expect` declarations. Rather than add a desktop
  target to six modules (which would touch the Android/iOS build and its dependency verification), the Mac build compiles their
  `commonMain` sources by path and supplies the `actual`s (`Platform*.kt`: OkHttp, SHA-256, NFC, SQLite bundled in the app, inert
  orb, vector glyphs). A drawback is accepted on purpose: this build is not in CI yet.
* **Sync.** "Folders on this Mac" registers a folder and a space, starts one `eri-sync watch` child per folder (held by its process
  handle, ended when the app quits or the folder is removed) and shows what the engine writes in `.eri-sync/status.json`: state
  (in step, syncing, work left, offline with the changes kept, no longer shared, folder missing, a large deletion waiting, disk
  full), the last time in step, files waiting for a decision (with "Upload it") and names that cannot exist here. Removing a folder from the
  list never touches its files. The engines are started when the app opens with a usable account (not only on the Folders page), checked
  every 15 seconds and started again if one died; a watcher left by a force quit still counts as running while it keeps writing its status,
  and a second one on the same folder is refused by the engine's lock. The token reaches `eri-sync` through a private temporary file, never a command line.
* **What does not work yet, said in the screen.** The engine needs the Files host's own device token (`erif_...`), not the ERI token:
  the screen says so instead of failing in the child.
* **Closed after the first release (2026-12-23).**
  * *Private authority.* The shell's own HTTP client (`MacTrust`) trusts the system plus the PEM of the account (the same file the
    engine gets as `--ca-file`); it is read when a certificate fails the system's check and again when the file changes. Nothing is
    installed on the Mac.
  * *Keychain.* The device token is in the macOS Keychain (service `ERI Files`, account `device-token`) through `/usr/bin/security -i`
    (the secret is on its standard input, never in a command line); `config.json` says `"tokenIn": "keychain"` and has no token. A file
    written by the first version is moved the first time it is read. A token the interactive parser would read differently (a space, a
    quote, a backslash) stays in the 0600 file, as does everything when the Keychain refuses. A scratch `ERI_FILES_HOME` never touches
    the Keychain. The engine's own folder holds NO token any more (2026-12-25): its `.eri-sync/config.json` names the Keychain item
    (`sync-<hash of the path>`) and `eri-sync` reads it through `security`; a folder set up by an earlier version is moved on the next start (the
    login item's engine copy is replaced first). With no Keychain (a scratch home) the file keeps the token, 0600, as before. The app and the engine
    both refuse a plain `http://` address to any host but this Mac.
  * *LaunchAgent.* "Keep in step when the app is closed" per folder: `~/Library/LaunchAgents/io.github.enricof64.eri-sync.<hash>.plist`
    (RunAtLoad, KeepAlive, logs in `~/Library/Logs/ERI Files/`), loaded with `launchctl bootstrap gui/<uid>`. It runs a copy of the
    engine kept in `Application Support/ERI Files/bin/eri-sync`, so moving or replacing the app does not break it. While an agent keeps a
    folder the app starts no watcher of its own (the engine's lock would refuse it). Off removes the plist (`bootout`) and the app's own
    watcher takes over; the folder and its files are never touched. Not run from tests (launchctl is injected).
  * *Files the server does not render.* `MacLocalFileHost`: the original is downloaded in chunks (a half file continues with a range
    request, the same revision is reused, copies unused for 30 days are removed) under `Application Support/ERI Files/local/` with its
    real name; pictures (JPEG, PNG, GIF, WebP, BMP) are drawn by the shell, everything else gets the details card with "Open with" (the
    Mac's default application) and "Show in Finder". PDF is opened by the Mac, not drawn in the window.
  * *Upload from the shell.* "Upload files" uses the system file dialog and the phones' queue (`UploadManager`, the same SQLite store
    and driver, resumable); the Files screen runs it while it is open (there is no background worker on the Mac yet).
  * *Gradle dependency verification.* `gradle/verification-metadata.xml` of this build (sha256, generated for Linux x64 and macOS arm64).
    Regenerate with `gradle/verification/regenerate.sh` after a version change.
  The Geist font is still a follow-up.
* **Verified on an Apple M3 (macOS 26):** the build and 10 tests (the shell's logic, the screens drawn headless: connect page, demo, rail and
  Folders page, and an engine test that adds a folder through the shell's `SyncEngine` to the real `eri-sync` and the real `eri-files`
  server, sees the file arrive on the server and in a second folder, `status.json` go to `idle`, and the folder be removed and added again); `createDistributable` produces the `.app` with `eri-sync` inside
  (`Contents/app/resources`). The window itself was not seen: an SSH session has no display (the app starts and stops on a missing
  one), so the first look is the owner's.

### Signed and notarized release (workflow `files-mac-release.yml`)

Actions > "Files Mac release" > Run workflow (`tag` = `files-mac-vX.Y.Z`, `rebuild` to build again). The run stops at the **`release`
environment** and waits for ONE approval (the reviewer approves the whole run; the Apple secrets exist only in that environment and only the macOS job reads them).
It builds `ERI Files.app` (`build-mac-app.sh`), signs every Mach-O (eri-sync, the Java runtime, its launchers and `jspawnhelper`, the native
libraries, also those packed in jars) with the Developer ID Application identity and the hardened runtime (`sign-mac-app.sh`), verifies
(`codesign --verify --deep --strict`), has Apple notarize it (`notarytool --wait`, App Store Connect API key), staples the ticket,
checks `spctl --assess`, and publishes `ERI-Files-mac.zip` and `SHA256SUMS` on the pre-release `files-mac-v...`. No unsigned fallback: a missing secret fails the run.

Entitlements (`entitlements.plist`, only what a Java app needs under the hardened runtime): `allow-jit` and `allow-unsigned-executable-memory`
(HotSpot writes machine code), `disable-library-validation` (Skiko and SQLite unpack their native library into a temporary folder and load it; that copy is
not in the signed bundle). No camera, microphone or sandbox exceptions. `sign-mac-app.sh` also runs with identity `-` (ad hoc) for a dry run.

**Installing and updating:** download `ERI-Files-mac.zip` from the pre-release page, check `shasum -a 256 -c SHA256SUMS`, unzip, drag `ERI Files.app` to Applications.
A notarized app opens with a double click (Gatekeeper may say "downloaded from the Internet", once). To update, download the next release and replace the app;
its folders, account and cache live outside it (`~/Library/Application Support/ERI Files`). There is no automatic update yet.

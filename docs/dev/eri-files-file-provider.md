# ERI Files File Provider (macOS and iOS): design

> Owner-facing decision, alternatives, shortcuts (sidebar, Desktop aliases) and slices: [`eri-files-finder.md`](eri-files-finder.md) (2026-12-28).

Status: **design plus the Rust half of M1/M2** (crate `eri-files-sync-ffi`, header `rust/crates/eri-files-sync-ffi/include/eri_files_sync.h`).
**No Swift has been written or built.** On 2026-12-24 the Mac did not answer SSH (connection timed out, three tries), and
FileProvider.framework does not exist on Linux, so nothing Apple-side could be compiled or tested. Everything marked *(unverified)* is from the
design pass in [`eri-files-mac.md`](eri-files-mac.md) (sections 2 to 4 and 11 are the base; they stay in force) or from memory, and **must be checked
in the first Mac session** before code is built on it. This page adds what that one leaves open: the concrete mapping, the C surface, the
per-milestone contract and the checklist.

## 1. What the extension is

An **`NSFileProviderReplicatedExtension`** written in Swift, one per platform target, sharing the same Swift sources:

```
 Finder / Files app <-> fileproviderd <-> ERI Files extension (Swift, sandboxed)
                                              |  C ABI, JSON in/out (liberi_files_sync_ffi.a)
                                              v
                              eri-files-sync (index + anchors + hashed fetch)  ->  https  /v1/files
 ERI Files app (host) --- App Group container + Keychain access group + XPC (NSFileProviderService) --- extension
```

The Swift side owns everything Apple-shaped; the Rust side owns what must be right and testable without a Mac. Not the local HTTP/CLI contract:
the CLI (`eri-files-sync pull`) is a test and fallback tool, and a process per call would defeat anchors held in memory and the sandbox.
The folder engine (`eri-sync`, `.eri-sync/status.json`, resumable uploads) stays the no-signing mode and is **not** the engine of the extension: a
provider does not own a folder, the system does (decision 4 of `eri-files-mac.md`).

## 2. The mapping

| File Provider | ERI Files |
|---|---|
| Domain | **one per space** (`personal-alice`, a team space, a shared-folder space). Domain identifier = the space id, display name = the space name. One index file per domain: `<App Group>/domains/<space>/index.sqlite`. A domain never mixes two spaces, so a revoked space disconnects only itself |
| `NSFileProviderItemIdentifier` | the **server item id** (UUID, stable across rename and move). Never a path |
| `.rootContainer` | the space root `Rid`; the C ABI accepts the literal `"root"` for it (the root has no row of its own in the index, so it is synthesised) |
| `.trashContainer` | M6: the server's trash listing; until then the extension answers "no trash" (`noSuchItem`), and `deleteItem` is a server delete, not a local one |
| `.workingSet` | the items the index holds; its enumerator answers `enumerateChanges` from the change log |
| Sync anchor | **the local `change.anchor` counter**, not the server cursor (rule 2 of `eri-files-mac.md`). The server's change feed (`/changes?cursor=<epoch>.<seq>`) feeds the index (`eri_fs_refresh`); the index appends to its own monotonic log; the system's anchor is a position in that log. `eri_fs_changes_since` returns the changes, or `expired:true` which the Swift side turns into `NSFileProviderError.syncAnchorExpired` (the system enumerates again; a 410 or new epoch on the server produces the same through a full listing) |
| `itemVersion` | `contentVersion` = `content_version` (the server `content_rev`) plus the BLAKE3 hash; `metadataVersion` = `metadata_version` (`place_rev`). The system hands the same `baseVersion` back in `modifyItem`, which becomes `If-Match` / the base revision of `/ops` |
| Item JSON | `id, parent, name, is_dir, size, hash, content_version, metadata_version, etag`; `capabilities` and `contentType` are computed in Swift from the role of the member (read-only for a viewer) |

## 3. The C ABI (what exists now, read-only)

Ten functions, all blocking, thread-safe, JSON out, freed with `eri_fs_free_string` (see the header for the exact shapes):
`eri_fs_abi_version`, `eri_fs_open`, `eri_fs_refresh`, `eri_fs_item`, `eri_fs_children(handle, id, offset, limit)`,
`eri_fs_current_anchor`, `eri_fs_changes_since`, `eri_fs_fetch`, `eri_fs_close`, plus `eri_fs_free_string`.

Decisions that the tests pin:

* **A handle is a number**, looked up in a registry: a closed or invented handle is `bad_handle`, never undefined behaviour.
* **Concurrency.** fileproviderd calls an extension from several threads. The index sits behind a `Mutex`; the network transport is built per
  call, so a long `fetch` does not block an enumeration. (A `refresh` holds the index while it applies a page: a few milliseconds per batch.)
* **No panic crosses the boundary** (`catch_unwind` on every export, `{"error":{"code":"internal"}}`), null and non-UTF-8 arguments are
  errors.
* **The token** is in the `open` config JSON (Swift reads it from the Keychain access group), lives in the handle, is scrubbed from every
  message, and is never written to the index or to logs. A test greps all output for it.
* **Error codes** are stable strings: `bad_argument, bad_config, bad_handle, not_found, not_a_file, forbidden, changed, offline, transport, io,
  internal`. Swift maps: `offline` -> `.serverUnreachable`, `forbidden` -> disconnect the domain (nothing is deleted), `not_found` -> `.noSuchItem`,
  `changed` -> refresh then retry the fetch once, `io` with no space -> `.insufficientQuota`, the rest -> `.cannotSynchronize`.
* **Networking.** In M1 the Rust `HttpTransport` (http and https with rustls, an optional private CA PEM) is used, as a spike. From M2 the system's
  background `URLSession` supplies the bytes through a callback table (proxy, certificates, uploads that survive suspension); the table is added to
  the header in M2 and the `eri_fs_*` shapes do not change.
* `unsafe` is confined to `src/lib.rs` of this crate (the second exception to the workspace rule, `rust.md`).

Planned additions, by milestone: M3 `eri_fs_create / modify / delete / move` (JSON with the base version and an operation id persisted before the
request leaves), `eri_fs_queue_status`; M4 `eri_fs_poll` (change hint) and `eri_fs_pin / evict / set_materialised`; M5 `eri_fs_thumbnail`; M6
`eri_fs_conflicts`, `eri_fs_trash`. If the surface passes ~40 functions, switch the Swift side to UniFFI (decision 3 of `eri-files-mac.md`).

## 4. Milestones

Each is one branch, one PR. "Mac" = needs Xcode 26 on the Mac (build and XCTest only; the extension is **not** registered in anyone's real Finder
session by a test run: tests use `NSFileProviderDomain.testingModes` and a fake server on loopback).

| | Content | Where | State |
|---|---|---|---|
| **M1** | Static lib + header (done: this PR). Xcode project: host app, extension target, domain registration, `enumerator(for:)` for root and folders against `eri_fs_children`, read-only (`capabilities` = read). Opaque-cursor `Transport` for shared-folder members (gap 1). Verify every *(unverified)* item of `eri-files-mac.md` section 3 and the portal checklist (section 6) | Rust here; Swift on the Mac | **Rust half done, Swift not started** |
| **M2** | `fetchContents` through `eri_fs_fetch` into the URL the system gives (the system moves it into place), progress (`Progress.totalUnitCount` = size, completed by the callback table), `fetchPartialContents` with `Range`, URLSession callback table, host app sign-in (system browser), Keychain | Mac | not started |
| **M3** | `createItem / modifyItem / deleteItem` (rename and move are `modifyItem` with changed fields) through conditional writes; uploads through the **resumable `/uploads`** queue (the contract of #293: `.eri-sync/status.json` is the folder engine's; the provider keeps the same state names in its own `queue_status`), operation ids persisted first and asked about after a crash (`GET /ops/{id}`) | Rust + Mac | not started |
| **M4** | Change feed to Finder: a timer (and the server's hint when it exists) runs `eri_fs_refresh`; if the log moved, `NSFileProviderManager.signalEnumerator(for: .workingSet)`; `enumerateChanges(from:)` answers from `eri_fs_changes_since`; materialised-set tracking | Mac | not started |
| **M5** | "Make available offline" = `NSFileProviderContentPolicy.downloadEagerlyAndKeepDownloaded` on the item (pin, kept in the index so it survives re-install), eviction (`evictItem`, refused with unsynced edits), thumbnails (`NSFileProviderThumbnailing` over the server's thumbnail route, cached by `contentVersion`) | Mac | not started |
| **M6** | Conflicts: the server keeps the name, local bytes become `name (conflict <device> <date>).ext` and are uploaded as a new item; trash container; errors surfaced in Finder (`NSFileProviderError` with user-readable text, decorations for syncing / conflict / shared) and in the host app; **iOS target**: the same Swift package, an iOS extension target, Rust as an xcframework (`aarch64-apple-darwin`, `aarch64-apple-ios`, `aarch64-apple-ios-sim`), App Group shared with `ERIFiles` (`apps/brain-ios/ERIFiles`, bundle id `io.github.enricof64.eri.files.ios`) | Mac | not started |

**Swift layout (to create on the Mac, not before):** a Swift package `ERIFilesProvider` (sources shared by macOS and iOS: item type, enumerators,
the extension class, the Rust wrapper, the error mapping) plus two thin targets (macOS extension, iOS extension) and the host apps. The package
can be unit-tested with XCTest against the C library built for the host triple; CI cannot run it (no Mac runner), so it is **documented, not
automated**: Linux CI covers the Rust crates, including this one, and the header/export agreement test.

## 5. Security and data rules

* Token: Keychain, access group shared by app and extension; passed to `open`, never logged. Revoked token -> `forbidden` -> `disconnect(reason:)`;
  **files already on disk are never deleted**.
* Nothing is deleted by absence: a full listing that lacks an item drops it from the index only. A mass-delete guard (20% and 50 files, as the
  folder engine) applies before any delete is sent in M3.
* Conditional writes only; a 412/409 creates a conflict copy, never an overwrite.
* Names APFS cannot hold or that collide case-insensitively are reported, never rewritten.
* Spaces are isolated by domain; shared-folder members see only their folder (needs the opaque cursor, gap 1).
* The test server is in-process with invented data; nothing here reads a secret, signs or releases. Signing and notarisation stay in the `release`
  environment (`.github/workflows/files-mac-release.yml`); a TestFlight job for the extension comes with M6.

## 6. Manual verification checklist for the owner (real devices, nothing of this was run)

Run after the Swift milestones exist; for this PR only the Rust crate is testable.

1. Domain appears in Finder's sidebar with the space's name; a second space gives a second domain; removing a domain with materialised files keeps the files.
2. Browse a folder of 5,000 files: placeholders appear quickly, scrolling does not stall.
3. Open a 2 GB file: progress shows, cancelling leaves no partial file; open it with the network cut mid-way: a clear error, retried on reconnect.
4. Edit a file on another device: the Mac shows it within seconds; edit the same file on both while one is offline: a `(conflict ...)` copy, both versions recoverable.
5. Rename, move and delete on the Mac reach the server; delete beats nothing silently (a file edited elsewhere is not lost).
6. "Make available offline" on a folder, then airplane mode: everything opens; evict, then it is a placeholder again; evict with unsynced edits is refused.
7. Thumbnails in Finder and Quick Look for images and PDF.
8. Sleep and wake in the middle of a transfer; sign out and back in; revoke the device on the server (the domain disconnects, files stay).
9. Case-only rename, NFC/NFD names, a name APFS cannot hold: reported, never rewritten.
10. Disk full during a download: a clear error, no `.eri-part` file left.
11. iOS: Files app shows ERI Files, the same checks 1 to 8; a pinned file opens offline.
12. Token never visible in `log show` for the subsystem and not in the crash reports.

## 7. Not decided here

Desktop & Documents redirection (M6 spike, `eri-files-mac.md` section 12 decision 5), Finder tags (no wire support), Spotlight/search integration,
packages and bundles (`.app`, `.pages`: opaque units to the system, folders to the engine), and the server's push hint for changes (polling is the truth).

# ERI Files: gaps between the specs and the code

Snapshot of 2026-12-25, written from the specs (SPEC 991-995, 999, 1000, 1001), the pages `docs/dev/eri-files*.md` and a read of `main`.
It is a work list, not a promise. "Owned" means another open branch already carries it.

Legend: **done** (on main, on by default), **flag** (on main, off until switched on), **partial**, **missing**, **owned**.

## Server (`eri-files`)

| Feature | State | Note |
|---|---|---|
| Durable commit, versions, trash, journal, ops lookup (991, 994) | done | crash tests in `crash_tests.rs` |
| Space and folder sharing, offers, per-person devices (992) | flag | `ERI_FILES_FOLDER_SHARING=1` |
| Public links through the separate share gateway | flag | `ERI_FILES_PUBLIC_LINKS=1`; gateway image placeholder in `operate/share-gateway.md` |
| Content routes never follow a symlink; uploads reserve quota and never interleave | done | |
| Request limits, persisted session denylist | owned | #454 |
| Stage 6 removes deleted and `.nobrain` documents from the RAG | owned | #455; stays off until the cutover |
| File names with control characters | in review | #510; a backslash stays legal (valid on Linux) |
| Trash list paging | done | `GET .../trash?limit=&offset=` (default 200, max 1000); `next_offset` is present when more follows |
| Dead WebDAV properties and the lock table | done | per item 64 properties, 16 KiB a value, 128 KiB in all; locks capped at 10000 (500 per person) and never longer than an hour (`423` past the cap) |
| Thumbnail cache is keyed by the index hash, not checked on the file | missing | low |
| `ERI_FILES_INTERNAL_LISTEN` on a non-loopback address | done | still accepted, but the server logs a warning at start: an identity header is trusted there |
| Semantic search (`ask`) | server done, off by default | `POST /v1/files/ask` (docs/dev/eri-files-ask.md); the apps do not call it yet, the Ask mode stays hidden |
| Space move command | owned | |
| Filing policy and executor (999 slices 1-2) | owned | #498, #499 |
| Grant on a single file (1001 F1) | owned | #505 |

## Import tool (`eri-files-migrate`)

| Feature | State | Note |
|---|---|---|
| Dry-run-first WebDAV import, modification times kept | done | needs a server newer than #398 |
| A remote href ending in `/..` | in review | #510 (skipped, depth cap 64) |
| A future or negative remote mtime | in review | #510 (clamped) |
| Plain `http://` with Basic auth | done | refused off this machine unless `--allow-plain-http`; `localhost` and loopback stay fine |

## Sync engine and clients

| Feature | State | Note |
|---|---|---|
| Folder sync engine, simulation tests, status file | done | |
| Mac app (folder sync, no Finder integration) | partial | a File Provider (M3) has no Swift code; needs a Mac session |
| Mac token also stored in `.eri-sync/config.json` | partial | mode 0600; documented trade-off, the agent should read the Keychain |
| Desktop: Windows and Linux clients | missing | the engine is portable, no shell exists |
| Pull: an empty list never wipes the mirror | done | the mass-delete guard now also trips when the server lists nothing; `--confirm-mass-delete` to go on |
| Concurrent fetches to one target | done | each fetch has its own `.eri-part` file, created exclusively |
| Mac and the Rust transport accept `http://` anywhere | done | `HttpTransport::new` takes `http://` only for localhost and loopback addresses |

## Apps

| Feature | State | Note |
|---|---|---|
| Android browse, upload queue, PDF, Office blocks, pinning | done | |
| Android compact list, thumbnails, Share, Info, scan | owned | #506 |
| Android trash screen, move with a folder picker | missing | logic exists, no screen (check against #506 first) |
| iOS browse, PDF, Quick Look, document picker | done (not run on a device) | |
| iOS share extension | missing | needs an App Group and a signed build |
| iOS background uploads | missing | the queue runs only while the screen is shown |
| iOS TestFlight entry and icon | missing | not in `.github/ios-apps.json` on purpose |
| iOS File Provider | missing | no target planned yet |
| BLAKE3 hash on app uploads | missing | the server trusts the size |

## Release and operations

| Item | State | Note |
|---|---|---|
| Stable channel for Files | done (mechanism) | `android-promote.yml -f app=files -f channel=stable` flips a dev release; a release is still pre-release until someone runs it |
| Build provenance for APK and Mac zip | in review | #511 |
| Mac release | partial | the signing job needs approval and a macOS runner |
| User guide for ERI Files | missing | only developer pages existed (this PR adds `docs/guide/eri-files.md`) |
| Restore drill from the off-site copy | missing | only a local restore was tried |

## Specs

| Spec | State |
|---|---|
| 995 module page, files backend choice (M4) | partial: native now, WebDAV later |
| 999 filing assistant | owned (#498, #499); undo and delegated session in #499 |
| 1000 ERI Archive | owned (#497, skeleton A0) |
| 1001 notes and wiki spaces and sharing | owned (#501 to #505) |

## Order of work chosen for this branch series

1. This page and the user guide.
2. Small server and import-tool hardening (names, trash paging, `..` and mtime in the importer).
3. Provenance for the Android and Mac artifacts.

Everything that needs a Mac or a signed iOS build stays on the list above for a session that has one.

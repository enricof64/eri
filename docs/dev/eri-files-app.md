# ERI Files app (F5): the contract, step S0

The ERI Files app is a mobile client of the ERI Files server (`docs/dev/eri-files.md`; SPEC 991-994). S0 is the
**contract only**: models, the backend interface, what a backend can do, the rules the app must respect, a fake with
invented data, and tests. There is no screen, no HTTP client, no Android app module and no DocumentsProvider yet.

## Module map

`apps/brain-android/core/files` (`:core:files`, Kotlin Multiplatform, package `io.github.enricof64.eri.files`; depends on
`:core:model` only; `commonMain` has no `android.*` or `java.*`, a test enforces it).

| File | What it holds |
|---|---|
| `FilesModels.kt` | Wire models, one per server JSON shape (space, item, folder page, change, version, trash entry, member, op record, error envelope) plus `SemanticAnswer` (client side). Decoded with the app's lenient JSON: unknown fields ignored |
| `FilesError.kt` | One sealed error type. `FilesError.fromHttp(status, body)` is the only place the server's error codes are interpreted. Each error says what a caller may do (`Retry`) and has an i18n key `error.files.<code>` |
| `FilesNames.kt` | The name rules of the server (`valid_name`, hidden names, `name_key`) and path helpers. Unicode normalisation is **injected** (`NameNormalizer`) because `commonMain` has no `java.text` |
| `FilesCapabilities.kt` | `Capability`, `Capabilities` (+ `Capabilities.NATIVE`), `FilesAction` and `FilesGate`: an action is offered when the backend has the capabilities **and** the role in that space is high enough |
| `FilesBackend.kt` | The `FilesBackend` interface, the `FileOp` / `UploadRequest` request types, and `GatedBackend` (refuses a call whose capability is missing, in one place) |
| `FilesRepository.kt` | Repository over a backend: path carried down while browsing, last good answer per screen in a `FilesCache` (interface), offline age, pins as pure bookkeeping |
| `UploadQueue.kt` | The upload queue as pure logic: `UploadJob`, `UploadMachine` (transition function), `UploadQueue` (scheduling and collision rules), `UploadStore` (interface) |
| `FakeBackend.kt` | An in-memory backend that follows the server's rules, with invented people (Alice, Bob, Carla) and a failure injector |

## The `FilesBackend` contract

Everything suspends and fails with a `FilesError`. Paths are slash-separated, relative to the space, without a leading
slash. **Ops are addressed by path, items by id**, and a folder page carries no paths: the repository carries the folder
path down. A rename is a `Move` inside one folder.

| Group | Calls | Needs |
|---|---|---|
| browse | `spaces`, `listFolder(space, parent, after, limit)`, `item` | BROWSE |
| read | `readContent(offset, length)`, `thumbnail(size)`, `preview` | READ, THUMBNAILS, PREVIEW |
| search | `searchNames`, `ask` | NAME_SEARCH, SEMANTIC_SEARCH |
| write | `apply(space, ops)` with `Mkdir`, `Move`, `Delete`, `RestoreTrash` | WRITE |
| uploads | `openUpload`, `uploadOffset`, `appendUpload`, `commitUpload`, `abortUpload` | WRITE + RESUMABLE_UPLOAD |
| unknown outcomes | `opStatus(opId)` | OP_LOOKUP |
| journal | `changes(cursor)` | TWO_WAY_SYNC |
| versions, trash | `versions`, `restoreVersion`, `trash` | VERSIONS, TRASH |
| sharing | `members`, `setMember`, `removeMember` | SHARE_WITH_PEOPLE (owner) |

### Capabilities

`Capability`: BROWSE, READ, THUMBNAILS, PREVIEW, WRITE, RESUMABLE_UPLOAD, OP_LOOKUP, NAME_SEARCH, SEMANTIC_SEARCH,
SHARE_WITH_PEOPLE, EXTERNAL_LINKS, TWO_WAY_SYNC, VERSIONS, TRASH, TRASH_PURGE, SHARE_FOLDER, LOCKS, DOCUMENT_METADATA.
TRASH_PURGE, SHARE_FOLDER and EXTERNAL_LINKS are in no constant set: the first because the server has no such route, the other
two because they are learned (see S3 and "Public links" below).

| Backend | Has | Does not have |
|---|---|---|
| `Capabilities.NATIVE` (ERI Files server; constant, there is no negotiation route) | everything in the table above except the ones on the right | SEMANTIC_SEARCH (a Brain call), EXTERNAL_LINKS (learned with a probe) |
| generic file server over a standard (WebDAV), **S6, not built** | browse, read, write, name search at best, offline, queue | resumable upload, op lookup, two-way sync, versions, trash, sharing, locks, documents |

Two layers decide what the UI shows: the backend's capabilities, and the caller's role in the space
(`GET /v1/files/spaces`: `owner`, `write`, `read`). `FilesGate.allowed(action, caps, role)` is the one function; tests
pin that a reader sees no write or share action, that only the owner sees members, and that a backend without WRITE
hides write for everyone.

### Name rules (copied from the server, golden-tested)

- Valid: not empty, not `.` or `..`, no `/`, no NUL, at most **255 UTF-8 bytes** (not characters).
- Never listed: `.eri-root` and any name ending `.eri-part`. They are refused.
- Unique per folder by `lowercase(NFC(name))` (`name_key`): `A.txt` and `a.txt` collide, `Café` composed and decomposed
  collide. It is **not** a full case fold: `Straße` and `STRASSE` do not collide in `name_key` (they do in the search
  key, which only looks names up). A name is never rewritten by the client.
- Without a platform normaliser the client sees case collisions only; the server's 409 `name_exists` stays the
  authority. The Android implementation (`java.text.Normalizer`) is tested in `androidUnitTest`; the iOS one (`IosNameNormalizer`) in `iosTest` ([iOS](eri-files-ios.md)).

### The upload queue (restart-safe by design)

The queue is a transition function, not a thread. A platform driver loads the jobs, asks `UploadMachine.effectFor`,
**saves the new state before** running the effect, runs it, feeds the answer back as an event, saves again.

1. Every request field (operation id, path, size, hash, bases) is fixed before the FIRST request of the operation and never edited
   after it: the same operation id with another request is 409 `op_id_reused`. The hash is the one field chosen later than the
   enqueue: `UploadDriver` computes it when it opens the session (see 13).
2. The server registers the operation at **commit**. Everything before is safe to repeat.
3. A commit whose answer was lost, a restart while committing, or a session that answers 404 goes to `CHECKING`: the
   queue calls `GET /ops/{op_id}` first. `Applied` is done; `NotApplied` resumes (offset check, or a fresh session with
   the same id); `Expired` blocks for a person. It never assumes "failed".
4. 409 `offset` resumes from the offset the server reports. Lost connections do not count as attempts; other transient
   errors back off (2 s doubling to 15 min) and give up after 8 attempts into `BLOCKED(GAVE_UP)` until a person retries.
5. Errors a person must settle block with a reason: conflict (stale revision, other item at the path, changed outside),
   name collision, invalid name, quota, too large, sign-in, forbidden. For conflict, name collision, invalid name and too
   large a plain retry would fail the same way, so `Retry` does nothing: `UploadMachine.resolve` cancels the job and
   enqueues a **different request under a fresh operation id** (keep both = another path, replace = another base). Quota,
   sign-in and forbidden may retry the same request: the server records an operation only when it succeeds.
6. Scheduling: FIFO, one active job per path (a later edit waits behind it; a job that never reached a commit is
   superseded), no two active uploads whose names collide in one folder, nothing runs offline or on a metered
   connection that the person excluded.

The test sweep kills a fake driver at every upload call and every save (before the request and after it, with the answer
lost, with and without a lost commit answer) and asserts that the file lands exactly once.

### Sign-out and a shared token

`AccountManager.logout` revokes the device token (`POST /v1/auth/logout`) only when the profile's token is the app's own. A profile taken from
ERI Brain («Use the ERI Brain profile», `Profile.shared = true`) is only forgotten locally: the app wipes its local data and its own
registrations, and the token stays valid for ERI Brain and the other apps; sign out of ERI Brain to revoke it. Profiles saved by earlier builds
have no flag and are treated as the app's own (the first sign-out still revokes).

## GAPS (what the app needs and the server does not offer)

Nothing below is faked in the native client.

1. **Sharing is per space, not per folder.** Members hang off `/v1/files/{space}/members`. The owner decided (2026-12-21) that
   ERI Files shares **both per space and per folder**. The per-folder half needs a server change; the plan (schema, API,
   authz, what must be filtered) is in [eri-files-folder-sharing.md](eri-files-folder-sharing.md) and must be built before S5.
   Until then the app offers sharing of a space only and does not fake the folder.
2. **Members are scopes, not people.** There is no directory to pick a person from, and a member cannot see the other members.
3. **No "shared with me / shared by me" aggregate.** `spaces` lists what the caller can read (with `role`); "shared by me"
   is one `/members` call per owned space.
4. **No semantic search or answer card.** The server has name search only (stage 6, the document index, is off). The
   answer card is a call to the Second Brain that a composed backend adds; `ask` is in the interface and the fake only.
5. **External links** are built (see "Public links" below); several recipients with different passwords are not (not in the MVP).
6. **No capabilities route.** `Capabilities.NATIVE` is constant; an older or newer server is not detected.
7. **Tree items have no path.** Only `item_get`, search and `docs` return one.
8. **`conflict_of` is not in the item JSON**, so conflict copies are recognised only by their name; the conflicts
   screen of the mockup cannot list them from the server.
9. **Replacing through an upload cannot pin identity.** `expected_item` exists on `ops` only, not on an upload commit.
10. **No copy operation** (only mkdir, move, delete, restore).
11. **Folder pages sort by name only**; no sort by date or size.
12. **Thumbnail sizes are fixed** (128, 256, 512), images only.
13. **Hashes are BLAKE3.** `Blake3` (commonMain, pure Kotlin, pinned to the Rust crate's values) hashes the file in 1 MiB pieces when
    `UploadDriver` opens a session, the hash is saved with the job and sent in `POST /uploads`, and the server compares it with the
    bytes it received at the commit (`400 hash_mismatch`, the session restarts, bounded). The cost is one extra read of the file.
    A server that refuses the field (`400 bad_request` naming the hash) gets the same session opened again without it, and the
    job remembers (`hashSkipped`); a server that ignores the field simply does not check. `UploadRequest.hash` stays optional.
14. **A PDF preview is drawn by the client** from `/content` (415 `client_render`): the app needs a PDF renderer in S1.
15. **No push or watch for changes**; the app polls the journal.
16. **Streaming**: the contract reads and writes `ByteArray` chunks. Real streaming types arrive with the HTTP client.

## Not in S0

No `NativeBackend` (the HTTP client), no screens (`:core:filesui`), no Android app (`:app-files`), no WorkManager driver,
no DocumentsProvider, no scanning, no WebDAV adapter, no external links.

## S1: the read path (what is built, what is not)

Built in `:core:files` (branch `feat/eri-files-s1`, stacked on S0):

| Piece | What it does |
|---|---|
| `NativeBackend` | The read routes of the server over ktor: spaces, folder pages, item, content (HTTP `Range`), thumbnails (snapped to 128/256/512), preview, filename search, versions and trash (read). Bearer = the profile token. Every failure goes through `FilesError.fromHttp`. Its `capabilities` (`NativeBackend.READ_PATH`) do **not** include write, upload, op lookup, journal or members: those answer `Unsupported` and the UI never offers them |
| `FilesSchema`, `SqlFilesCache`, `SqlPinStore`, `LocalFileIndex` | The app's own SQLite file (never the Notes or Tasks one): last good answer per screen, pins per owner, and the index of downloaded copies that a viewer needs (one copy per item and revision, pinned files kept, the rest LRU under a cap, 512 MiB by default). The platform deletes the files the index names |
| `FileKinds`, `PreviewLoader`, `PreviewContent` | Which preview a file gets: image (HEIC and GIF from the original), PDF, text, Markdown, code, audio, video, Office blocks (SPEC 993), archive, **unknown = a real screen**, never a jump to another app |
| `BrowseController`, `PinSweep` | The state of the browse screen: folder stack, paging, folders first, cache age, pins, and which pins went stale |
| `AndroidNameNormalizer` | NFC through `java.text.Normalizer` (the iOS twin is `IosNameNormalizer`, see [iOS](eri-files-ios.md)) |

Tests: 13 on `NativeBackend` (URLs, escaping, ranges, error mapping, nothing leaves for what is not built), the file kinds and the
preview dispatch, the SQLite stores on real SQLite through Robolectric, the browse state, the pin sweep.

### The screens (`:core:filesui`) and the app (`:app-files`)

| Piece | What it does |
|---|---|
| `FilesRoot` | Three tabs, File · Cerca · Condivisi (an "Add" button is not a tab: it comes with the write path). Browse (spaces, folders, folders first, paging, cache age banner, pin), search by name, the Shared tab (the spaces you do not own; sharing one folder needs the server change of [eri-files-folder-sharing.md](eri-files-folder-sharing.md)) |
| Preview | A pager over the files of the folder (swipe). Image, text, Markdown and the Office blocks of SPEC 993 are drawn from the server's preview; PDF, picture originals (HEIC, GIF), audio, video and a ZIP listing from a local copy; every other file gets a details card with Share and "Open with" as secondary actions. No file jumps to another app |
| `LocalFileHost` | What the platform gives: a local copy (chunked download, resumable, in the index of `:core:files`), the drawing of the kinds only it can show, share and open-with through a read-only content URI. `NoLocalFiles` is the host of a platform without one; iOS has `IosLocalFileHost` ([iOS](eri-files-ios.md)) |
| `PdfEngine` | The PDF engine behind an interface. S1 ships Android's `PdfRenderer`; the comparison with PDFium and MuPDF is in [eri-files-pdf-engines.md](eri-files-pdf-engines.md) (a comparison, not a decision) |
| PDF viewer | `PdfPagesView` over `PdfEngine.open(path)` (a LOCAL file, never the network: a pinned PDF reads offline, a test proves that opening an indexed copy makes no server call). Pages are drawn only when they scroll into view, into a byte-budgeted LRU (`PageCache`, 96 MB, evicted bitmaps are forgotten, never recycled). Two fingers (or a double tap) zoom 1x to 4x; the render width is stepped, capped at 8 million pixels per page, and a blurry copy shows while the sharp one is drawn. The page chip opens "Go to page". A damaged, password-protected or empty PDF (`LocalFileHost.canRender`) goes to the details card with Share and "Open with", not a blank viewer; a page that fails to draw offers a retry. The platform engine serialises renders and defers `close()` until the page in flight is done. The logic (`PdfZoom`, `PageJump`, `PageCache`, `PdfOpenResult`) is pure Kotlin in `PdfLogic.kt` |
| Search | Name and **path** search over what the phone already knows: each folder page read is cached with its paths, `FilesRepository.localIndex()` builds the index once when the screen opens (case and accents folded the same way on both sides), and it answers at once while the server is asked. `SearchReducer` (pure) decides what shows: live results (the server's first, then the phone-only ones), the last saved answer with its age, the phone's own list with "No connection", an empty list that says whether it is the offline copy or everything, and a sign-in or permission error that is never hidden behind old data. "Ask" (an answer from the contents, `FilesBackend.ask`) is offered only when the backend has `SEMANTIC_SEARCH`: the server has no such route, so it is hidden today |
| `:app-files` | Sign-in with the family's onboarding (token or code), then the screens on `NativeBackend`; "Try with demo data" runs the same screens on the `FakeBackend` with a banner. The files server address is the profile's `files_url`, else derived from `server_url` (`FilesEndpoint`) |

Icon: ERI Files has its own (a folder on a sky-blue orb, distinct from ERI Note's lilac page-with-lines), generated from `design/icons/options/svg/B-orb-files-dark.svg` by `design/icons/build_files_finance_icons.py` into `design/icons/eri-files/` (Android layers copied into `:app-files`, `.icns` used by the Mac shell via `iconFile`); `scripts/launcher-icons-check.py` (CI) fails if `:app-files` ever shares its launcher layers with another app.

Strings are Compose Resources (en, it) like `:core:phone`; the error texts are generated from `i18n/src/*/errors.json` and a
test keeps them equal, so there is one truth. Whether Kotlin should read `i18n/src` directly is still the owner's decision.

Tests: the screens run on the JVM through Robolectric with the compose test library, against the `FakeBackend` (open a space and
a folder, pin a file, search by name); pure tests for sizes, dates, the cache age and the Office blocks; the texts test.

### Not yet in S1 (needs the owner or a device)

- **Not tried on a device**: scrolling feel, the PDF pages on a real file, the video player, share and "open with" intents,
  the keyboard on the search field, dark and light themes, a real server. No screenshot (image-comparison) test: none of the
  tooling for it is in this module yet.
- **The address of the files server.** Until it is known, the fallback of `FilesEndpoint` is used (a host that starts with
  `assist.` becomes `files.`; otherwise the same address).
- **Zoom** in the image viewer, text selection in a PDF, thumbnails in the list, the "Add" button, folder-level sharing.
- **Semantic search**: the server's `/v1/files/search` matches file names only (`search_names_in`), so `ask` stays in the interface and the Ask mode is hidden. It appears when a composed backend adds `SEMANTIC_SEARCH`.
- **Not tried on a device (PDF and search)**: pinch feel, the memory use of a 500-page file, the keyboard of the page field. The PDF engine decision (PDFium or MuPDF) is still open: [eri-files-pdf-engines.md](eri-files-pdf-engines.md).
- **iOS**: the hosts, the name normaliser and the SQLite wiring are in [eri-files-ios.md](eri-files-ios.md).

The next steps after S1 and what each needs from the owner are in the plan; the per-folder sharing server work that must precede
S5 is in [eri-files-folder-sharing.md](eri-files-folder-sharing.md).

## S2: the write path (logic in `:core:files`; screens are the next step)

Built, all with JVM unit tests (a scripted server, the `FakeBackend`, Robolectric for SQLite):

- **`NativeBackend` writes**: `apply` (`POST /ops`, one outcome per operation, paired in order), the resumable upload (`POST /uploads`,
  `HEAD`/`PATCH` with `Upload-Offset`, `commit`, `DELETE`), `opStatus` and `restoreVersion`. `NativeBackend.WRITE_PATH` adds `WRITE`,
  `RESUMABLE_UPLOAD` and `OP_LOOKUP` to the read path; `TWO_WAY_SYNC` and `SHARE_WITH_PEOPLE` stay out, `changes` and the members
  calls still answer `Unsupported`. The gate therefore offers upload, new folder, rename, move, trash, restore to a person with
  write on the space, and nothing else.
- **The lookup has three outcomes and only an explicit one is a "no".** 200 is applied; 404 `unknown_op` is "never applied"; 404
  `op_expired` is "unknown, older than the stored results". A bare 404, another code or no floor is an error, never "not applied":
  that guess would send a second copy of a file.
- **One interpretation of the server's codes.** `FilesError.from(status, error)` serves both a failed response and the
  `{ok:false, status, error}` entry of a batch.
- **One field-set policy for retries** (`OpsWire`). The server fingerprints an entry as its JSON minus `op_id`, so a retry must be
  identical: `replace` and `create_only` are always sent, optional fields never as `null`. Tested by encoding twice.
- **`UploadDriver`** (commonMain): the loop a WorkManager worker wraps. State is saved before every effect; a commit whose answer
  was lost is looked up, not repeated; a restart asks the server for the offset. `SqlUploadStore` keeps the jobs (schema v2 of
  the files database, one-way upgrade creates the table).
- **`WriteController`**: builds each operation from what the person saw (`expected_item`, base revisions, the folder's `dirRev` for
  a delete), refuses bad names, name collisions and a folder moved into itself before any request, and settles a lost answer by
  asking first. A trash restore has no stored result on the server, so a lost answer there is "unknown" and the screen refreshes.

- **Screens (`:core:filesui`)**: in a folder, the "+" menu (new folder, upload files) and a "more" menu per row (rename, move to
  trash, with a confirmation), each shown only when `FilesGate` allows it for the backend and the role in that space (a reader sees
  none of them). A failure shows its text; a lost answer shows "could not confirm" with "check again". Uploads are picked with the
  system document picker, queued (`UploadManager`, persistent) and run while the Files tab is on screen; the folder reloads when
  one ends; a blocked job shows its reason with retry and dismiss. `LocalFileHost` gained the picker and the byte source; the demo
  has no uploads.
- **Operation ids** are canonical UUIDs (`OpIds`): the server refuses anything else.

Not done: move with a folder picker, the trash list screen (restore from the trash and old versions have logic, no screen), the
WorkManager worker and the share-sheet entry (uploads run only while the Files tab is shown), the journal and sync, `root=` paths of a person who sees only one granted folder (S5), iOS.
Not tried on a device or against a real server.

## S3: move, trash, background uploads, share sheet, share one folder

Built on S2, all with JVM unit tests (`:core:files`, `:core:filesui`). Not tried on a device or against a real server.

- **Move with a folder picker.** `FolderPicker` (`:core:files`) is a `BrowseController` plus what a destination needs: only folders,
  all names of the folder shown (so `WriteController.move` can refuse a taken name before a request), a `disabled` rule and an optional
  space lock. For "Move" it is locked to the space of the item (the server has no move across spaces) and the moved folder with
  everything below it cannot be chosen. The same composable (`FolderPickerContent`) serves the share sheet.
- **Trash screen.** `TrashController`: list (newest first), restore (through `WriteController`, so a lost answer is settled by
  asking), delete for good, empty. Shown behind the trash button, for people who can restore (`RESTORE_TRASH`). **The server has no
  route to delete from the trash** (only the nightly purge), so `TRASH_PURGE` is in no constant set: "Delete for good" and "Empty
  trash" appear only for a backend that has it (the demo does) and ask for confirmation; on the real server the screen lists and
  restores, and says the server empties the trash by itself. Proposed routes, not built: `DELETE /v1/files/{space}/trash/{id}` and
  `DELETE /v1/files/{space}/trash`, role write and owner. `FilesAction.PURGE_TRASH_ITEM` needs write, `EMPTY_TRASH` the owner.
- **Uploads with the app closed.** One `UploadManager` per profile per process (`FilesContainer` keeps it), shared by the screen and
  the worker: `drain` is serialised by a lock and `start()` runs its restart transition once. `UploadWorker` (WorkManager,
  network required, exponential backoff, one unique chain per profile, appended so a kick during a run is not lost) drains the
  queue; what to do next is `UploadWorkPlan` (pure, tested): stay and wait for a short backoff, leave and be woken for a long one,
  go again at once when other jobs can run now (a round runs at most 8), stop when only people can move what is left or a round changed nothing. Finished jobs are forgotten (`dismissFinished`) by the screen and by the worker. A drain that is cancelled (the system stops the worker) puts only
  the job it cut in the state that asks the server first: a commit in flight is looked up, never repeated, and another worker's jobs
  are not touched. The delayed wake-up has its own work name, so a long backoff never holds back a new upload. The run is a foreground service of type `dataSync` with a low-importance channel
  ("Uploads") so a long upload is not killed; if the system refuses the start, it goes on as plain work. Without a worker
  (`FilesEnv.kickUploads` null) the Files screen drives the queue itself, as in S2.
- **"Send to ERI Files".** `SEND` and `SEND_MULTIPLE` in the manifest. The grant of a shared URI ends with the receiving screen and an
  upload can run hours later, so the streams are **copied** to `files/incoming/<id>/` first (`AndroidIncomingFiles`) and the queue
  holds a `file:` reference to the copy; the sweep deletes copies of jobs that are over. `ShareToFilesScreen` asks for the space
  and folder, then `enqueueIncoming` queues the files: a name that is taken gets a number (`report (2).pdf`) instead of a refusal,
  because the person never chose that name. Cost: a shared file is stored twice until its upload ends.
- **Share one folder.** Routes of [eri-files-folder-sharing.md](eri-files-folder-sharing.md) (`GET/PUT/DELETE .../items/{uid}/members`),
  in `NativeBackend`. The capability `SHARE_FOLDER` is **learned**: `refreshCapabilities()` probes `GET /v1/files/shared` once per
  screen: 200 = present, 404 = the server's switch is off (`ERI_FILES_FOLDER_SHARING`, off by default), anything else (no network,
  5xx) changes nothing. Until it answers, and whenever it is absent, the action is hidden. The sheet shows direct grants (remove)
  and inherited ones (from the space, or "the folder X"; the server's `from` is a word or an object, decoded as JSON), and refuses
  to send a grant that does not raise what the member already has from above (the server takes the maximum). **Roles are read and
  write**: the server has no folder admin and only the owner of the space manages grants, so the action needs `OWNER`. People are
  scopes, typed by name (there is no directory of people). Built against the documented API and a scripted server plus the
  `FakeBackend` in tests: the routes of that PR are not in this branch.

## S4: Shared with me, and the files server address

Logic in `:core:files` and `:core:filesui`; the only glue in `:app-files` is the address store over the profile. JVM unit tests
(`SharedWithMeTest`, `FilesConnectionTest`, Robolectric `FilesSharedTest`). Not tried on a device or against a real server.

- **Shared folders.** `GET /v1/files/shared` (`with_me`: `space`, `item`, `name`, `role`, `owner`) is `FilesBackend.sharedWithMe()`,
  read through `FilesRepository.shared()` (cached like every list, so an offline phone still shows the last answer). It is gated by
  `SHARE_FOLDER` (the capability learned from that same route): on a server without it the **Shared folders** section is not drawn at
  all and `GatedBackend` refuses the call before the network. The Shared tab keeps the spaces shared with the person (the owner of a
  space shared it as a whole) and adds the folders below them, each with its role ("You can edit" / "Read only") and who it is from.
  An unknown role word is read, never more.
- **Browsing a shared folder.** A person who sees only granted folders has no root to list: `GET /v1/files/spaces` marks their space
  with `shared_roots` and no `root` (`Space.folderOnly`), and the space list does not offer it as a space of its own. A shared folder
  opens as the top of the browser (`BrowseController.openShared`): the crumb is the folder, its id is the `parent` of
  `tree?parent=<item>`, the paths of everything below are **relative to the shared folder** (as the server returns them), and back from
  the top leaves the browser. The grant follows the person down (`Crumb.shared`). Previews, pins and search use ids, so they work as
  they do in a space. **Inside a shared folder the app only reads**, even with `write`: the documented API does not say how a
  person with folder grants only addresses the PATH of an `ops` or upload request (the `root=` form of S5 is not specified), and
  guessing it could write to the wrong place. A folder shared as `write` says so on screen. Moving, renaming, trashing and uploading
  there wait for that part of the server contract.
- **The files server address.** The profile's `files_url` (`Profile.filesUrl`) wins; without it `FilesEndpoint` derives it from the
  brain-assist address (`assist.` becomes `files.`, any other host is used as it is). A **Files server** screen (gear next to
  "Spaces", and a button under a failed spaces list) sets, tests, saves and clears it:
  - validation is `ServerUrlPolicy` (`FilesAddressRules`): `https://` always, plain `http://` only on a LAN, VPN or loopback; no
    credentials in the address; a missing scheme becomes `https://`;
  - **the connection test asks the files server itself**, `GET /v1/files/spaces` with the profile's token. The files server has no
    `/v1/me` (that route is brain-assist's), so `/v1/me` is not a test of it. 200 with the server's JSON = connected; **404, or an
    answer that is not the server's JSON = wrong host**, never success; 401/403 = the server refused the token; no answer =
    unreachable; another error = the server's status;
  - **Save is enabled only after a files server accepted the token for exactly the text in the field.** A wrong host or a refused
    token can never be saved from here. An address that could not be asked at all (offline, a server error) can be kept on purpose
    with "Save without a test". Clearing goes back to the derived address and needs no test. Saving rebuilds the session and the screens.
  - A failed spaces list that looks like a wrong host (404 or not JSON) says so and offers the setting.
- **Onboarding.** The sign-in is the family's shared one and is unchanged: its `Save anyway` after a `/v1/me` error stays, because a
  files server on its own (no brain-assist behind the address) answers `/v1/me` with 404 and has to be enterable. It no longer hides a
  wrong host: the first screen asks the files server, and a wrong host or a refused token is shown there with the way to fix it.

Not done: the delete-for-good route on the server (above), BLAKE3 for uploads, the journal and sync, writes inside a shared folder (the
addressing above), a files address field inside the first sign-in (it is set from the Files server screen), iOS.

## Public links ("Share with link")

The app creates and manages the public links of the Files server (`/v1/share-links`, design in
[`eri-files-share-links.md`](eri-files-share-links.md), gateway setup in [`../operate/share-gateway.md`](../operate/share-gateway.md)).
The addresses people outside open are on the gateway, one public host with the producer as the first path segment
(`https://share.example/files/<id>`); the Files server returns only the path.

* **Capability.** `EXTERNAL_LINKS` is learned like `SHARE_FOLDER`: `GET /v1/share-links` answers 200 when the server's switch is on and 404
  when it is off; any other answer leaves the last one. The action `CREATE_EXTERNAL_LINK` needs the capability and `manage` on the space
  (an editor or reader never sees it; the server answers 403 to an editor and 404 to a person who sees one folder anyway).
* **Create** (row menu, files and folders): expiry from 1 to 30 days (7 by default), the password made by the server (shown once, with
  copy) or chosen (12 characters at least), an optional note, "view only". Nothing is sent offline: the form says so and the button is off.
  A link made while the scanner was down says "Not scanned for viruses" here and on the page of the person who opens it; an infected file
  is refused (422 `blocked`).
* **My links** (from the spaces list and the folder header; the capability only, no role): state, expiry, downloads, wrong passwords,
  the scan label; **extend** (the slider starts at the days left plus one, because the server sets the expiry to now plus n days and an
  earlier choice would shorten the link; 409 `lifetime_cap` is final: create a new one), **new password** (shown once), **revoke**, **copy link**.
* **Public address.** The server's `url` comes first. The profile has an optional `share_url`; without it the app pairs `files.<domain>` with `share.<domain>`; otherwise
  it asks once and stores it with the profile. Without an address the link cannot be copied (the password still can).
* **Errors.** `forbidden`, `not_found` and `quota` have link wording (the storage text of `quota` would be wrong); `lifetime_cap`,
  `not_active`, `changed`, `blocked`, `too_many_files` and `bad_name` have their own texts in `i18n/src/*/errors.json`. "The gateway is
  unreachable" cannot happen in the app: the app talks to the Files server only, so the text is "the server cannot be reached".
* **Server contract (closed).** Every answer that names a link has `url_path` (`/files/<id>`) and `scan` (`clean` or `unscanned`); with
  `ERI_FILES_SHARE_PUBLIC_URL` set it also has `share_base` and the full `url`, which the app prefers over its own base. A row has `owner`
  and `mine`, so the extend dialog says whether the creator is told (`mine` true: no; false: yes; absent on an older server: the generic text).

Reference screenshots of the three screens (invented data, light theme, en and it) are in `docs/design/assets/files-share-links/`; they come from
`./gradlew :app-files:recordParityShots -Pparity.out=/abs/dir` (same harness as the other apps; `app-files/src/testDebug/.../parity`).

## File-manager list: compact rows, thumbnails, Share, Info, "+" and scanning (2026-12-25)

What a folder shows now (`:core:filesui`, `FilesScreens.kt`, `FilesThumbs.kt`, `FilesInfoUi.kt`):

- **Compact rows.** 56 dp minimum, 40 dp thumbnail, controls at least 48 dp. A name takes up to two lines; a name over 56 characters is shortened in the
  middle (`FilesFormat.shortName`) so the end and the extension stay visible.
- **Thumbnails.** Pictures the server decodes (JPEG, PNG, WebP, GIF, TIFF, BMP) come from `GET /v1/files/{space}/items/{uid}/thumb?size=128`
  (already there, SPEC F2/993). A PDF smaller than 3 MB is downloaded once (kept by the local index) and its first page is drawn on the phone, one at a
  time. **Not available:** video, HEIC/AVIF and Office documents have no thumbnail on the server (SPEC 993.2 and 993.3 say why); they show the icon of their
  kind. A video frame would need the whole file on the phone; an Office thumbnail needs a server-side rendition (SPEC 993.4, not built).
- **Row menu** (for every role): Share (system share sheet, sends the file: downloaded to the cache first, handed over as a read-only content URI),
  Share with link (the ERI public-link action, unchanged), Share folder, Info, Rename, Move, Move to trash. The write items still depend on the role.
- **Info** (bottom sheet): name, path, space, type, size, date, versions, lock, and, to the owner, who has access to the space. If the pipeline has read
  the file, `item_get` carries `doc` (title, type, correspondent, document date, amount, language, summary, tags, deadlines) and the sheet shows it.
  **Missing:** the extracted full text and per-page text are not exposed by the Files server (only by the Brain RAG search); the access list of a single
  folder grant is not shown for files; there is no "re-analyse" action.
- **"+" button** (bottom right, inside a folder, to a person who may write): New folder, New text file, Upload files, Scan document.
- **Scanning.** A real scanner without Google services: live CameraX preview with the sheet outline, automatic edge detection and perspective correction, per-page editing (corners, rotate, reorder, delete, retake, add, filters) and one multi-page PDF. Engine decision, limits and the quality check: [eri-files-scanner.md](eri-files-scanner.md). The result is queued as an ordinary upload in the current folder.

## Offline: cached lists first, opened files by time

- **Lists open from the cache.** `BrowseController.go` shows the last list of a folder at once (`FilesRepository.cachedFolder`, no network)
  and asks the server behind it. While it waits `BrowseState.refreshing` is true and `stale` carries the age; the list stays on screen and is
  replaced only when the answer arrives (same rows: nothing moves). A refusal (sign-in, forbidden, gone) clears the list, as before: old data
  never masks it. A transient failure ends as the existing "offline copy" banner. No cache = the loading state, as before. The small line
  under the folder name reads "Updating…" or "Updated N min ago" (`FreshnessLine`). There is no prefetch of the level below.
- **Opened files by time.** `LocalFileIndex.sweep(now)` removes the unpinned copies whose `last_used` is older than `KeepDays.days`
  (1, 7 default, 30, or 0 = always: only the size quota), then applies the quota. Pinned items are never removed. `find` renews `last_used`
  on every open. `PeriodicLocalSweep` runs it when the screen opens and every 24 hours while it stays open; the host deletes the files
  (`LocalFileHost.sweepExpired`). The choice is a row of the `setting` table (schema v3), per profile, shown in Settings.
- **Where the copies live.** Android: opened copies are in `filesDir/eri-files-opened` (the system never empties it); older versions kept
  them in `cacheDir/eri-files`, which is still read and moved out once (`LocalCopyStore.migrateLegacy`). Preview PDFs stay in the cache
  folder (cheap to make again). iOS: Application Support, unchanged. Mac: `MacLocalFileHost` uses the same index; folders and previews the
  index does not know (made before it existed) are removed by age, except those of pinned items.

## In the system Files app (Android documents provider)

The spaces of ERI Files show up as locations of the system Files app and of every "Open" and "Save as" picker (Storage Access Framework).
The code is `app-files/.../app/provider/` (`FilesDocumentsProvider` and small pieces: `DocId`, `ProviderRows`, `ProviderListing`,
`ProviderWrite`, `ProviderErrors`, `ProviderSessions`, `ProviderMime`, `ContainerDeps`); the manifest declares it exported and protected by
`MANAGE_DOCUMENTS`, with the `DOCUMENTS_PROVIDER` intent filter. It works on the same session, upload queue and local-copy host as the screens
(`FilesContainer.providerEnv`, one local-files host per profile), so what is pinned or opened in the app is what the provider serves.

**What you see**

- One location per space, for every signed-in profile (not only the active one, so an address another app kept keeps working after a switch).
  With more than one profile the profile name is the summary line. Free space and capacity are the space's quota; a space with no quota shows
  neither. No profile and the demo: no location at all. A space you see only through shared folders is not listed (see the limits).
- A read-only space is not a save target (no "create" flag on its location) and its files offer no write, rename, move or delete.
  Roles and capabilities come from `FilesGate`, the same gate as the screens.
- Lists open from the phone's cache first and the server is asked behind them; a list that is slow to come shows what is known with the
  loading indicator and refreshes by itself. A list read back from the cache because the server cannot be reached says so
  ("Offline — list from <date>"). A folder with more than 5000 entries shows the first 5000 and says so.
- Thumbnails for pictures, PDF and video where the server makes them; offline, a picture already on the phone is scaled down.

**What works**

| Action | How |
|---|---|
| Open / read | Through the app's local copy (`fetchLocalCopy`): a download in pieces with a hash check, **seekable**, so PDF and video apps can jump around. A pinned or already opened file of the same revision opens with no network. |
| Save / edit | The writer gets a private staging file (any mode, seekable). When it closes it, the result is queued as an ordinary upload: it survives a lost connection and a killed process, and the worker sends it. |
| Create file / folder | `createDocument`. A file is an empty upload committed at once (the server accepts a zero-byte upload: open with `size: 0`, commit with no append, proven by `rust/bins/eri-files-server/tests/upload_mtime.rs`); a taken name gets a number. |
| Rename, move | Rename keeps the document id. Move only inside one space; between spaces the system copies and deletes by itself. |
| Delete | To the server's trash (restorable from the app and the web). |
| Search | By name on the server; when it cannot be reached, from what the phone already knows, with a note. |

**Conflicts, never an overwrite.** An edit replaces the file only if the file is still the revision the edit started from (the upload carries the
revisions it was based on, so the server also refuses a stale one). If the file changed meanwhile, or the server cannot be asked when the editor
closes the file, the edit is saved as a new file next to it, named `name (conflict Android <date>).ext`, and the original is left as it is.

**Limits**

- Writes need the server when the file is opened; a save made while offline becomes a conflict copy, sent when the network is back.
- No copy on the server side (the system reads and writes), no "Recent" list yet, no streaming: a file is downloaded to the phone before it opens.
- Changes made on other devices show on the next listing; there is no change feed to the provider yet.
- Folders shared with you (the "Shared" tab) are not locations yet: writing inside them needs the path contract for folder-only members.
- One location per space: a space is not a folder of a single "ERI Files" location, because quota and role are per space.
- The provider's own strings (`provider_*`) are in the app's resources; the central `i18n/` catalog does not cover the Android group yet.

**How to try it (debug build, signed in to a test profile)**

1. Open the system Files app: one entry per space, with free space; a read-only space is there too.
2. Open a PDF and a photo from a space; seek inside a video.
3. From another app, "Save as" into a writable space and into a sub-folder: the file appears on the web with the right content.
4. Edit a text file from an editor opened through the Files app and save: a new version of the same file on the web. Change it on the web first and save on the phone: a `(conflict Android …)` copy appears.
5. Rename, move inside a space, delete: the web shows them; the deleted file is in the trash.
6. Airplane mode: a pinned or already opened file opens; a never opened one says it is not available; a list seen before still shows, marked offline.
7. Sign out in ERI Files: the locations disappear from the Files app.

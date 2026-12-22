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
SHARE_WITH_PEOPLE, EXTERNAL_LINKS, TWO_WAY_SYNC, VERSIONS, TRASH, LOCKS, DOCUMENT_METADATA.

| Backend | Has | Does not have |
|---|---|---|
| `Capabilities.NATIVE` (ERI Files server; constant, there is no negotiation route) | everything in the table above except the two on the right | SEMANTIC_SEARCH, EXTERNAL_LINKS |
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
  authority. The Android implementation (`java.text.Normalizer`) is tested in `androidUnitTest`; the iOS one arrives with S1.

### The upload queue (restart-safe by design)

The queue is a transition function, not a thread. A platform driver loads the jobs, asks `UploadMachine.effectFor`,
**saves the new state before** running the effect, runs it, feeds the answer back as an event, saves again.

1. Every request field (operation id, path, size, hash, bases) is fixed at enqueue time and never edited: the same
   operation id with another request is 409 `op_id_reused`.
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
5. **No external links** (needs its own SPEC and the exposure decision).
6. **No capabilities route.** `Capabilities.NATIVE` is constant; an older or newer server is not detected.
7. **Tree items have no path.** Only `item_get`, search and `docs` return one.
8. **`conflict_of` is not in the item JSON**, so conflict copies are recognised only by their name; the conflicts
   screen of the mockup cannot list them from the server.
9. **Replacing through an upload cannot pin identity.** `expected_item` exists on `ops` only, not on an upload commit.
10. **No copy operation** (only mkdir, move, delete, restore).
11. **Folder pages sort by name only**; no sort by date or size.
12. **Thumbnail sizes are fixed** (128, 256, 512), images only.
13. **Hashes are BLAKE3** and there is no Kotlin hasher in common code: `UploadRequest.hash` is optional.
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
| `AndroidNameNormalizer` | NFC through `java.text.Normalizer` (the iOS twin is for the Mac pass) |

Tests: 13 on `NativeBackend` (URLs, escaping, ranges, error mapping, nothing leaves for what is not built), the file kinds and the
preview dispatch, the SQLite stores on real SQLite through Robolectric, the browse state, the pin sweep.

### The screens (`:core:filesui`) and the app (`:app-files`)

| Piece | What it does |
|---|---|
| `FilesRoot` | Three tabs, File · Cerca · Condivisi (an "Add" button is not a tab: it comes with the write path). Browse (spaces, folders, folders first, paging, cache age banner, pin), search by name, the Shared tab (the spaces you do not own; sharing one folder needs the server change of [eri-files-folder-sharing.md](eri-files-folder-sharing.md)) |
| Preview | A pager over the files of the folder (swipe). Image, text, Markdown and the Office blocks of SPEC 993 are drawn from the server's preview; PDF, picture originals (HEIC, GIF), audio, video and a ZIP listing from a local copy; every other file gets a details card with Share and "Open with" as secondary actions. No file jumps to another app |
| `LocalFileHost` | What the platform gives: a local copy (chunked download, resumable, in the index of `:core:files`), the drawing of the kinds only it can show, share and open-with through a read-only content URI. `NoLocalFiles` is the host of a platform without one (iOS until the Mac pass) |
| `PdfEngine` | The PDF engine behind an interface. S1 ships Android's `PdfRenderer`; the comparison with PDFium and MuPDF is in [eri-files-pdf-engines.md](eri-files-pdf-engines.md) (a comparison, not a decision) |
| `:app-files` | Sign-in with the family's onboarding (token or code), then the screens on `NativeBackend`; "Try with demo data" runs the same screens on the `FakeBackend` with a banner. The files server address is the profile's `files_url`, else derived from `server_url` (`FilesEndpoint`) |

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
- **Semantic search**: the server has name search only; `ask` stays in the interface.
- **iOS**: Quick Look and PDFKit hosts, the iOS name normaliser and the SQLite wiring are for the Mac pass.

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
WorkManager worker and the share-sheet entry (uploads run only while the Files tab is shown), BLAKE3 for uploads (no hash is sent;
the server then trusts the size), the journal and sync, `root=` paths of a person who sees only one granted folder (S5), iOS.
Not tried on a device or against a real server.

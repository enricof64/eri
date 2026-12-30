## 1000. ERI Archive: an Android file manager with ERI Files built in (2026-12-24, branch `docs/eri-archive-android`)

**Why.** The owner wants one app on the phone that shows **every file on the device** (internal storage, SD card, USB drive,
Download, DCIM, app folders where Android allows it) and **the same app** shows ERI Files, the old file server and plain local
folders, with the same gestures everywhere: browse, open, upload, download, share. On top of that, one folder (Downloads) should be
the same on the Mac and on the phone (§1000.8, designed in `docs/dev/eri-files-shared-folders.md`). ERI Files (the app) is a
client of the server; it does not see the phone's own storage. ERI Archive is the missing half.

This section is the product scope and the architecture. Nothing is built yet except the skeleton of §1000.9 (slice A0). It reuses
`:core:files` (contract, HTTP backend, offline stores, upload queue), `:core:filesui` (browse, search, preview screens, the
local-file host, `AndroidIncomingFiles`), `:core:onboarding` (sign-in), `:core:designsystem`, and the engine of
`docs/dev/eri-files-sync.md` (`eri-sync-core`, `eri-sync-fs`) for the folder sync.

**Not done, on purpose.**
- No Google Play release. The distribution is a GitHub APK installed through Obtainium (§1000.3). The Play declaration for
  all-files access is described so nobody has to rediscover it, not so we submit it.
- No root, no access to `Android/data` or `Android/obb` of other apps (the system forbids it; §1000.3).
- No cloud accounts of third-party services as connectors. Connectors speak a protocol (WebDAV, SMB) or are ERI Files.
- No photo-library management: the pictures folders are browsable as any other folder; albums and the gallery are not rebuilt.
- No iOS version. iOS gets its own answer for the shared Downloads (§1000.8, `docs/dev/eri-files-shared-folders.md`).
- No change to the existing ERI Files app in this work (§1000.5).

### 1000.1 Decisions

1. **Android only, one app, one id.** `io.github.enricof64.eri.archive`, name «ERI Archive», module `:app-archive` in
   `apps/brain-android`, tag `archive-v*`.
2. **Sources are a list of «places».** A place is a root the person can open: *This phone*, *SD card* / *USB drive* (one per
   volume), *ERI Files* (one per signed-in profile), a *file server* (WebDAV or SMB), a *folder on this phone* the person added
   (a SAF grant). Every place implements the same small contract (`ArchiveSource`: list, stat, open for read, write, move, delete,
   capabilities), and the screens only know that contract. The ERI Files place is the existing `FilesBackend` behind an adapter, so
   it gets uploads, resumable transfers, versions, trash, spaces and folder shares for free.
3. **Local storage uses all-files access, with a safe fallback** (§1000.3). Without the permission the app still works: SAF
   folders the person picks, the Download folder through MediaStore and the share sheet.
4. **Search first.** The first screen has a search box above everything (names, in every place that can search).
5. **The ERI Files server stays the authority** for what lives there (rights, versions, trash). The app never decides on
   the server's behalf; it shows what the capabilities and the role allow (`FilesGate`).
6. **Sync folders are a feature of the app, not of the places** (§1000.8). A sync folder pairs one folder of the phone with one
   folder of an ERI Files space.
7. **Nothing leaves the phone by itself.** Browsing, opening, copying inside the phone never touch the network. The only
   automatic network traffic is a sync folder the person turned on.
8. **Privacy rule of the repository applies** to everything here: invented names in docs and tests (Alice, Bob, `example.org`).

### 1000.2 Screens (ADHD and dyslexia friendly)

Rules for every screen: touch targets of **56 dp or more**, one primary action per screen, short plain words in the person's language
(Italian first, English; no jargon such as «mount», «URI», «sync engine»), a left-aligned sans-serif with **no all-caps text**, wide line
spacing, no animation that moves content under the finger, the same place for the same thing, and **no clutter**: a screen shows
at most one list and one action bar. Nothing is hidden behind a long-press only: every long-press action also exists in the «⋮» menu of the
row. Colours never carry meaning alone (an icon and a word go with them). The offline state is a **sentence at the top**, not a red
error: «Offline. You see what is saved on this phone. Uploads wait.» Every list says why it is empty.

| # | Screen | What it does |
|---|---|---|
| 1 | **Home** | Search box. Below, *Places* as big cards: This phone, each SD card/USB, ERI Files, each file server, each added folder. Below, *Recent* (last 10 opened) and *Sync folders* (one line each with its state). Nothing else |
| 2 | **Place** | Opens a place at its root. For *This phone* the roots are the well-known folders first (Download, Documents, Pictures, DCIM, Music, Movies), then «All folders» |
| 3 | **Folder** | A list, sorted by name (default) or date, one tap to switch; breadcrumb on one line; select mode with big bottom bar: *Copy, Move, Share, Delete, More*. Paste bar when something is on the clipboard |
| 4 | **Search** | Name search over the chosen places; results say the place and folder in plain words |
| 5 | **File** | Preview where possible (the shared `filesui` viewers: PDF, picture, text), then the actions: *Open with…, Share, Save to ERI Files, Save to this phone, Details* |
| 6 | **Details** | Name, size, date, place, path in plain words; for ERI Files: versions, who has access, public link |
| 7 | **Transfers** | One list of uploads, downloads and copies with state (waiting, running, done, failed with the reason in a sentence) and one «Try again» |
| 8 | **Add a place** | Four big choices: *ERI Files* (the shared sign-in), *File server* (address, user, password, test), *Folder on this phone* (system picker), *SD card / USB* appear by themselves |
| 9 | **Sync folders** | List, *New sync folder* (pick the phone folder, pick the ERI Files folder, pick the rules: Wi-Fi only (default), charging only (off), large files over Wi-Fi). Per folder: state, last time in step, conflicts, problems; *Pause*, *Remove* (never deletes files) |
| 10 | **Permission explainer** | Before any system permission page: one screen, what it is for, what the app will not do, one button to the system page |

### 1000.3 Storage permissions on Android 11 to 16

Verified from developer.android.com on 2026-12-24 unless marked.

| Facts | Source |
|---|---|
| (verified) From Android 11, `ACTION_OPEN_DOCUMENT_TREE` cannot grant the root of the internal volume, the root of a *reliable* SD card volume, or the `Download` directory. `Android/data` and `Android/obb` cannot be picked at all (not even single files) | Storage Access Framework guide, «Access restrictions» |
| (verified) `MANAGE_EXTERNAL_STORAGE` («all-files access») gives read and write to all of shared storage, the SD card and USB roots, the MediaStore Files table, and direct file paths. It does **not** reach other apps' `Android/data`, nor most of `Android/`. The SAF gives nothing more with it | Manage all files guide |
| (verified) The permission is granted by the person on a system page opened with `ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION`; `Environment.isExternalStorageManager()` tells whether it is held. Lint warns about it | same |
| (verified) Google Play evaluates apps that declare it. File managers, backup, document management and on-device file search are listed among likely permitted uses. A declaration form is required | same, «Google Play notice» |
| (verified) Android 15: foreground services of type `dataSync` get 6 hours in 24 hours (reset when the person brings the app to the foreground); the app must stop in `onTimeout`. WorkManager and the user-initiated data transfer API are the recommended alternatives | Foreground service timeouts |
| (unverified here, from the docs of the same family) Android 14 asks for a foreground service type and its permission in the manifest; the app already does this for uploads (`FOREGROUND_SERVICE_DATA_SYNC`) | `app-files` manifest |

**Options.**

| Option | Download root and phone root | SD/USB | Footprint | Play | Verdict |
|---|---|---|---|---|---|
| **A. All-files access** | yes | yes (roots too) | one special permission, shown on a system page | needs the declaration (a file manager is a listed use) | **The primary mode.** Needed to see «ALL the files» and to keep `Download` in sync |
| **B. SAF folders** | no for Download and the roots; yes for any other folder | yes except reliable-volume roots | no permission; one grant per folder, persisted | none | **The fallback mode.** Gives browsing of picked folders, no Download sync |
| **C. MediaStore** | `Download` collection readable (own files, plus files of others through `READ_MEDIA_*` for media only; documents of other apps are not visible) | n/a | per-type media permissions | none | Used for *Save to Downloads* and the share sheet only |

**Decision.** Ask for **A** the first time the person opens *This phone*, after the explainer (screen 10). If the person says no,
the app runs in **B + C**: the Home shows *Add a folder*, and says in a sentence that Download cannot be kept in sync in this mode.
A sync folder on `Download` **requires A**; any other folder can sync under B. No code path requires A silently.

**Distribution.** Obtainium / GitHub APK first, so the app is built with `MANAGE_EXTERNAL_STORAGE` declared. If a Play listing is ever
wanted, the app is a *file manager with a document-management use* and would carry the permission declaration form, a short video of
the core use, and no other broad permission (`QUERY_ALL_PACKAGES` is **not** requested). That path stays open but is not worked on.

**Rules that follow.** Direct file paths (`java.io.File`) under A, `DocumentFile` / `DocumentsContract` under B, one
`ArchiveSource` per mode so the screens do not know which. `Android/data` and `Android/obb` rows are shown as «Protected by Android»
and never offered an action. Hidden files are hidden by default (a switch in the menu). A system folder the app cannot read is a
sentence, not a crash.

### 1000.4 Architecture

```
:app-archive  (Android app: manifest, application, activity, workers)
  ├─ :core:archive      (NEW, KMP-ready, pure logic: ArchiveSource contract, places, roots, sync-folder model, ignore rules, tests)
  ├─ :core:filesui      (shared screens, local-file host, AndroidIncomingFiles, FilesGate)
  ├─ :core:files        (FilesBackend, NativeBackend, repository, upload queue, offline stores)
  ├─ :core:onboarding   (sign-in: token, code, shared ERI profile)
  ├─ :core:designsystem, :core:network, :core:store
  └─ sync engine (Rust, §1000.8): `eri-sync-core` + `eri-sync-fs` behind a C ABI, one pass per call
```

- The skeleton (A0) does **not** create `:core:archive` yet: the first screen needs only the roots logic, which sits in the app. The
  module is created in A1 when a second consumer (tests of the contract, later an iOS reader) exists. This keeps the first PR small.
- **ERI Files place = `FilesBackend`.** Browse, search, previews, upload queue and capability gating are `:core:filesui` as is.
  `AndroidIncomingFiles` copies shared streams to private storage before queueing: used unchanged for «Send to ERI Archive» (the same
  intent filters as ERI Files).
- **Profiles and tokens** use the same stores as ERI Files (`PersistentProfileStore`, `KeystoreSecretStorage`). The app has its own
  Keystore key and its own database file (`eri-archive.db`): no data is shared with ERI Files except through the explicit
  «Use the ERI Brain profile» share the other apps already use.
- **Sync engine on Android.** `eri-sync-fs` is POSIX and has an `HttpTransport` on std TCP and rustls. Two ways to run it:
  (1) **a C ABI** `eri_sync_pass(config_json) -> status_json` in a new crate `eri-sync-ffi` built for the Android ABIs (arm64-v8a
  first) and loaded as a `.so` through JNI; (2) the `eri-sync` binary shipped as a native library (`liberi_sync.so` in
  `nativeLibraryDir`) and run as a child process. **Recommendation: (1)**, because a process is killed with no warning by the
  system when the app is cached, a library call lives inside a WorkManager job that the system already budgets, a result is
  structured, and `eri-files-sync-ffi` already proves the pattern (a narrow C ABI, JSON in and out). It is a slice of its own (A6).
- **Files sync state lives outside the synced folder** (needs an engine change, §1000.8).

### 1000.5 Relation to the existing ERI Files app

**Recommendation: keep both apps for now; share the modules; revisit at A7.** Reasons: ERI Files asks for **no** special
permission and can be recommended to anyone, including people who must not hold all-files access; ERI Archive asks for a
permission that is rightly scary, and is for the owner and people who want a file manager. They share `:core:files`, `:core:filesui`,
`:core:onboarding`, so no screen is written twice. ERI Files stays the place for the Share extension, invitations and public links.
When ERI Archive has the same screens plus the local places and has run for a few weeks, the choice is open: either ERI Archive
**replaces** ERI Files for people who want the file manager (the same applicationId cannot be reused, so there would be a migration
of profiles by the existing share mechanism), or both stay. Merging earlier would put an all-files permission in the app that the
other family members install. No refactor of `:app-files` is part of this work; the pieces that live in `FilesContainer` and
`PasteTokenScreen` and that the new app needs are copied in A0 and moved into a shared module by a later PR that touches both
apps with their parity tests.

### 1000.6 Connectors

A connector is a place with credentials. Protocols named in public text: **WebDAV** and **SMB**.

| Connector | Library | Notes |
|---|---|---|
| **ERI Files** | `:core:files` | Everything of §1000.1 point 2; the only one with versions, trash, shares and resumable uploads |
| **WebDAV** | a small client over the app's HTTP stack (PROPFIND, GET with Range, PUT, MKCOL, MOVE, DELETE) | The old server is read and written; no locks beyond what the server offers; capabilities: browse, read, write, name search at best. S6 of `docs/dev/eri-files-app.md` named this adapter; ERI Archive builds it as `ArchiveSource` and may later feed it back as a `FilesBackend` |
| **SMB** | an SMB2/3 client library (to be chosen with a license and a dependency-verification check in A5) | LAN only; the password is kept in the Keystore; SMB1 is refused |
| **Folder on this phone** | `DocumentFile` | SAF grant, persisted |

Rules: a connector that is http (not https) is allowed only on a private address or a VPN, with the same check as the token paste
screen; a certificate error is shown in a sentence with the option to trust one private authority file, never «ignore errors».
Connector credentials are stored as secrets with the Keystore, never in the database in the clear, never logged.

### 1000.7 Security

- **Tokens and passwords** in `KeystoreSecretStorage` (AES-GCM, key in the Keystore). `allowBackup="false"`. No secret in intents,
  logs or crash reports.
- **No cleartext** except the private-network case above; `usesCleartextTraffic` is not set globally.
- **Scoped exposure.** The app exports no content provider of the whole storage. «Open with» uses a `FileProvider` with
  per-file grants; «Share» uses the same.
- **Incoming files** (share sheet, «Send to ERI Archive») are copied to private storage first (`AndroidIncomingFiles`), then
  scanned before upload or open: size limit, type sniffing (the extension is not trusted), refusal of an APK or a script to be
  *installed or run* from the app (they can be moved and shared, never opened for install), and, when the server offers it, the
  server's own antivirus stage (the Files gate). Nothing is executed by the app.
- **All-files access is a power tool**: destructive actions (delete more than one file, delete a folder, overwrite) show a plain
  confirmation with the count and the names of the first three, and a «Move to the app's trash» instead of delete for a local
  file (30 days, the person can empty it). Sync folders never delete a local file without the engine's guards (§1000.8).
- **Ignored by sync and by the share-out**: files named `.nobrain` and folders containing one are never indexed by ERI; the app
  shows them with a small mark and the sentence «ERI will not read this folder».
- **Logging** is categories and counts, never file names beyond the screen the person is on.

### 1000.8 Sync folders (summary)

The complete design, with the realistic and the hard parts, is in `docs/dev/eri-files-shared-folders.md`. In short:

- A *sync folder* pairs a folder on the phone (for example `Download`) with a folder of an ERI Files space (for example
  `Alice/Da sistemare/Downloads`). The same ERI Files folder is paired on the Mac (folder `~/Downloads`), so it is **one Downloads
  folder in three places**. The partner does the same with their own folder and their own devices.
- The engine is the existing one, run by WorkManager (periodic, with file events as an accelerator), not by a foreground service
  that Android 15 would stop after 6 hours.
- Required engine changes are listed in the design page: state outside the folder, ignore rules, longer quiet guard,
  «moved out» as a case separate from «deleted», an Android build.

### 1000.9 Slice plan

| Slice | What | Size | Needs |
|---|---|---|---|
| **A0** | Skeleton: module `:app-archive`, launcher, first screen listing device storage roots, an ERI Files connection screen, CI matrix entry, release list entry, debug APK, unit tests. **No release, no all-files permission use yet** | S (~700 lines, mostly copied structure) | none |
| **A1** | `:core:archive` + `ArchiveSource` contract; *This phone* place under A (all-files) and B (SAF); folder screen, sort, hidden files; explainer screen | M | A0 |
| **A2** | ERI Files place, **read side. Done 2026-12-30:** spaces (mine, family, projects), favourites and folders shared with the person; folders and files in the app's own list with breadcrumb, sort, hidden switch, search by name; open (download to the cache, then a viewer) and save to the phone with progress and Stop; saved-list age when offline; kept-on-phone label from the Files client's pins. It reuses `:core:files` (`BrowseController`, `FilesRepository`, session exchange, `NativeBackend`) unchanged, and does not need an `ArchiveSource` adapter: that contract stays synchronous and is used by the phone places | M | A0 |
| **A2b** | ERI Files place, **write side. Done 2026-12-30:** upload from the folder on screen (system picker, queued in the resumable upload queue of `:core:files` and run by an Archive `UploadWorker` with its own work names and notification), the transfer list (waiting, sending, done, stopped with the reason in a sentence, «Try again»), «Send to ERI Archive» in the share sheet (copied to private storage first, the person opens the folder and says «Put them here»; nothing gets a default place), and keep-on-phone / remove-from-phone with the bytes fetched and pinned. Writing is offered only where the capabilities and the role allow it (`FilesGate`), and **never inside a folder someone else shared** (how one granted folder is addressed for a write is not documented, so it is not guessed). Sign-out cancels the work and deletes the queue and the incoming copies | M | A2 |
| **A3** | File operations. **Done 2026-12-30:** select mode with a bar (Copy, Move, Share, Delete, Rename, Select all), a «More» menu on every row, new folder, rename, share and open with for phone files (per-file grants), delete = the app's trash with a confirmation that names the count and the first three, «Protected by Android» for `Android/data` and `Android/obb`, and a clipboard across places: phone to phone is a copy or a move; phone to ERI Files is an upload (folders are created first, files go through the resumable queue); ERI Files to the phone is a download of files; inside one space of ERI Files only a move exists (the server has no copy). **Between places a «move» is a copy and the original stays** (said on screen before the button). A whole folder of ERI Files cannot be saved to the phone yet. Rules are pure and tested (`LocalOps`, `Paste`, `UploadTree`) | M | A1, A2b |
| **A4** | WebDAV connector + Add a place screen. **Done 2026-12-30:** a small WebDAV client over the app's HTTP stack (`PROPFIND` depth 1, `GET`, `PUT`, `MKCOL`, `MOVE`, `DELETE`), the saved-places list (password in the Keystore, never in the list), the «Add a place» screen (ERI Files, File server), and a folder screen for a file server with open, save to phone, upload, paste from the phone, new folder, rename and delete. Safety: no redirect is followed (a credential must not travel to a host nobody typed), plain http goes only to a private address, the answer of the server is parsed with a refusal of any DOCTYPE or entity and with links outside the place dropped, an upload sends `If-None-Match: *` and a move `Overwrite: F` (nothing is replaced; names get a number), delete is final and says so. Locks, search on the server and background transfers are not part of it: transfers run on screen with progress and Stop | M | A3 |
| **A5** | SMB connector. **Partly done 2026-12-30 (the part that needs no new dependency):** the write side of the narrow `SmbShareRw` interface, `SmbRemote` (a `RemoteSource`, so SMB shares use the same screens as WebDAV: plain paths only, blocking calls off the main thread, no replace, the library's failures turned into the app's kinds), the SMB form of «Add a place» (offered only when `SmbFeature.available`: the flag is on **and** a connector exists), tests against an in-memory share. **Not done, and why:** the smbj adapter and the dependency. A new dependency needs reviewed checksums in `gradle/verification-metadata.xml`, which the repository regenerates on the Mac (iOS tasks need Xcode; `docs/dev/gradle-dependency-verification.md`), and ADR 0017 asks for that as a supply-chain change in a PR of its own. Until then no build can add an SMB place | M | A4 |
| **A6** | Sync folders v1: Android build of the engine (C ABI), pair-a-folder screen, manual and periodic pass, status screen. Needs the engine changes of the design page | L | engine PRs, A1, A2 |
| **A7** | Sync folders v2. **Done 2026-12-30, except the owner decision:** the file-event accelerator (a WorkManager request with a content trigger on the media store: a pass about two minutes after something new lands in Download, at most 15 minutes later, under the same rules, armed again after every run; the periodic request stays as the safety net); the rules the person can change on the card (Wi-Fi only, charging only, and new **large files only on Wi-Fi** when Wi-Fi only is off: a large new file, 50 MB or more, newer than the last time the folder was in step makes the pass wait on a metered network; the engine has no per-file setting, so the app decides before the pass and small files wait that moment too); the **conflict list** (the engine writes `name (conflict <device> <date>).ext` as a plain file, so the app finds the copies by name, no engine change: *Keep as a file* under a free name, or *Move to trash*). Battery low always waits (already so in A6). **Open, owner decision:** merging ERI Archive and ERI Files (spec 1000.5, «revisit at A7»): nothing is changed, both apps stay | M | A6 |
| **A8** | Incoming scan, local trash, polish of accessibility. **Done 2026-12-30:** the local trash was already in (#674); the incoming scan (`IncomingScan`: a 4 GiB limit; the kind of a file from its BYTES, not its name: a program, a script or an Android package is never opened from the app, so never run or installed by it, and can still be moved, shared and uploaded; the server's own antivirus stage stays the second layer); buttons that wrap at large font sizes (folder, files and sync screens use `FlowRow`), a button role on every clickable row, headings, and selection said in words as well as state. **Not done: the pass with the owner** (TalkBack by hand, large text on a device) | M | A3 |

Each slice is one branch and one PR; sizes are S under 800 lines, M 800 to 2500, L above, tests included.

### 1000.10 Owner decisions (2026-12-25) and what is still open

Decided by the owner on 2026-12-25. They replace the recommendations that stood here.

1. **Downloads model.** Each device uploads its own downloads to the server and keeps them locally. The downloads of the *other*
   devices appear in the Archive as **server-only entries** (rows «on the server») and are fetched when the person taps one.
   **Nothing is mirrored to every device automatically.** So the phone side of the Download sync folder is **upload-only**
   (E6 `direction`, `docs/dev/eri-files-shared-folders.md`) and the device size cap (E9) is no longer needed for Downloads;
   E10 (`adopt_since`) stays optional.
2. **Device badge.** One subfolder per device under the Downloads area on the server (`Downloads/Mac`, `Downloads/Android`,
   `Downloads/iPhone`). The label comes from a setting and is never a real person's name. The app shows **one merged list** and
   takes the badge (Mac, Android, iPhone) from the subfolder name.
   *Layout settled 2026-12-28:* the area is `Da sistemare/Downloads/<label>` for every device, `Mail` is a fourth badge (attachments
   saved from ERI Mail), and the older `Downloads/<label>` at the space root is still read. See `docs/dev/eri-files-downloads.md`.
3. **Deleting on one device does not delete the server copy.** The server is the archive (E5, left versus deleted).
4. **Hidden files are not shown by default** (a switch on the folder screen).
5. **Local trash in the app: yes, 30 days.**

Decided after the spike:

6. **SMB library (spike done 2026-12-26): smbj** (Apache-2.0, SMB 2.0.2 to 3.1.1, no SMB1 code, signing and AES-GCM/CCM
   encryption), jcifs-ng (LGPL-2.1, SMB1 present) as the fallback. SMB1 is refused by the app itself too. The dependency and its
   verification metadata come with A5; the spike delivers the read-only source over a narrow interface, behind a flag, tested
   against a fake. Reasons, table and what is left open: `docs/adr/0017-archive-smb-library.md`.

### 1000.11 Tests and what is verified

Verified today: the Android facts of §1000.3 (marked), the module graph and CI wiring reading the repository. Not verified:
nothing runs on a device. A0 adds JVM unit tests for the root listing and the connection state. A7 adds `ConflictsTest` (the conflict name, finding copies at any level, keep without replacing, the large-file rule in `SyncRules`, the settings round trip); A8 adds `IncomingScanTest`. Not verified for A7 and A8: the content trigger on a device (and what Doze does to it), a conflict made by a real second device, TalkBack and large-font behaviour by hand. A5 adds `SmbRemoteTest` (an in-memory share: listing, download size check, no replace, a path that climbs out never reaches the library, failure kinds). Not verified for A5: smbj against any server, SMB signing and encryption, R8 rules. A4 adds `DavXmlTest` (hrefs, encoding, links outside the place, a DOCTYPE refused, other namespace prefixes), `DavClientTest` (request methods and headers on a mock engine, 401 vs unreachable, a redirect not followed, plain http to a public address refused, no replace on upload and move, a short read is an error), `PlacesTest` and `RemoteRulesTest`. Not verified for A4: any real WebDAV server, a certificate that does not match, plain http on a LAN (Android may refuse cleartext in this build), large files, the screens on a device. A3 adds JVM tests against a temporary directory (`LocalOpsTest`: names, numbering instead of overwrite, a folder never into itself, move across and inside folders, rename, protected folders, links skipped), `PasteTest` (what every pair of places turns into, and the gate) and `UploadTreeTest`. Not verified for A3: the screens, the share sheet and «Open with» on a device, a move across two volumes, a paste of a large folder. A2b adds JVM tests of the write rules (`ErifWriteTest`: role in a shared folder, the gate, job to status and reason, progress, retry and dismiss rules, list order). The upload queue itself is tested in `:core:files`. Not verified for A2b: the picker, the share sheet, the worker with the app closed and the notification, all on a device. A2 adds JVM tests of the ERI Files place with `FakeBackend`
(invented data): arrangement and sort, space groups, the few kinds of problem, saved-list age, offline fallback, a refusal not hidden by old
data, search by name and its offline fallback, chunked download with progress, and a short read being an error. Not verified: the screens
on a device or emulator (no Compose UI tests exist in `:app-archive`, so none were added), TalkBack and large-font behaviour by hand,
the session exchange against a real server, and «Save to phone» through the system document picker. Every later slice states its tests
in its PR: contract tests for `ArchiveSource` (run against a fake and a temporary directory), the sync engine's own simulation for the
engine changes, and Robolectric screenshots only where `:app-files` already has them.

# ERI Files: one Downloads folder on every device (shared folders, design)

> The layout that was built (one canonical path, device subfolders as badges, `upload-keep`) is in [`eri-files-downloads.md`](eri-files-downloads.md).

Status: **design**; E1 (owner's token, `--folder`), E2, E3, E4, E5 and E6 of section 8 are built in the engine (see [the sync engine](eri-files-sync.md): ignore rules, settle, left versus deleted); the rest is not. Written 2026-12-24 for the owner's request: *one Downloads folder that is the same on my Mac
and on my Android phone* (and the same for the partner's Mac and iPhone), and *the Mac Desktop visible in ERI Files*.
Read first: [the sync engine](eri-files-sync.md) (invariants, the Mac client contract), [ERI Files on the Mac](eri-files-mac.md),
[folder sharing](eri-files-folder-sharing.md), and the specs §1000 (ERI Archive, the Android app) and §999 (the filing assistant).
Wording rule: the product is "a cloud-drive style sync". Names in examples are invented: Alice, Bob, `example.org`.

Marks: **(verified)** read in this repository or in the platform documentation on the day; **(unverified)** from memory, to be
checked by the slice that builds on it.

## 1. Verdict

**Feasible, and mostly built.** The engine (`eri-sync-core` + `eri-sync-fs`) already keeps one local folder in step with a
space, runs on the Mac (verified on an Apple M3, 2026-12-23), and its conflict, offline, resumable-upload and mass-delete
rules are exactly what a Downloads folder needs. What is missing is **small and specific**: the engine syncs a whole *space*, not a
folder inside one; it keeps its state inside the synced folder; it has no ignore list; and it has not been built for Android.
The list is in section 8. The hard parts are not technical: Android's storage rules (§1000.3), the Mac's protected folders (section 5)
and iOS, which cannot do it at all (section 6).

Recommended shape: for each person, **one ERI Files folder `Downloads`** that is the Downloads of every device of that person.

```
 Alice's Mac   ~/Downloads ──┐
 Alice's phone  Download   ──┼──  ERI Files:  Alice / Da sistemare / Downloads   ──►  filing assistant (§999) files from it
 Alice's iPhone (share sheet)┘
 Bob's devices: the same, with  Bob / Da sistemare / Downloads
```

Downloads is **per person**, not shared by the couple: two people's downloads in one folder would be two inboxes mixed. What the
couple shares is a separate folder or space (the shared-space filing of §999), and a file moves there by filing, not by sharing Downloads.

## 2. Where the folder lives on the server

| Option | What it is | Cost | Verdict |
|---|---|---|---|
| **S. Its own space** (`Alice-Downloads`) | the space root is the folder; the engine works today | none in the engine; one more space per person, its own quota and policy file; the filer moves out of the space (cross-space asks, §999.6) | **Stage 0 only**: to prove the whole chain this month |
| **F. A folder in the inbox** (`Alice/Da sistemare/Downloads`) | a normal folder of the person's private space; the filer moves within the space | the engine must treat a folder as its root (section 8, E1) | **Target.** Filing stays inside one space (no approval for the cross-space case), and the folder is where the person already expects unsorted things |
| **G. A granted folder** | the server's folder sharing (`root=<uid>` addressing, sealed cursors) already scopes a person to one folder | the engine speaks `root=<uid>` already for the server; the client does not (E1) | **The way to implement F**: a device token scoped to the one folder is also the *least privilege* for a phone, which then cannot read the rest of the space even if it is lost |

So E1 is one change with two benefits: the client learns `root=<uid>` (a folder-scoped session), the server exposes that scoping to
the owner's own scoped tokens (today it is built for a member with folder grants only, `scope.rs`, verified in `eri-files-folder-sharing.md`).

## 3. The filing assistant and `.nobrain` (the tensions, decided)

§999 treats a folder with role `inbox` as the place new files appear and moves them out after they have been quiet for 120 s.
That meets a synced Downloads folder in five places.

1. **A filed file leaves every device.** Filing moves `Downloads/invoice.pdf` to `Alice/Archivio/Home/...`; the journal says the item left
   the synced folder; every client removes its copy. This is the **desired behaviour** (Downloads is an inbox) and the only one that
   keeps the folder small, but it surprises: the person sees a file vanish. Rule: the engine puts the local copy in the sync trash
   (`.eri-sync/trash`, kept 30 days, verified for downloads that replace a local file), the app and the Mac shell show a line
   «Filed by ERI: invoice.pdf → Home / Bills (undo)» from the filing move log (§999.6), and *undo* moves it back into Downloads.
   Slice F7.
2. **Moved out is not deleted.** The mass-delete guard (more than 20% **and** more than 50 files in one pass) would trip when the filer
   moves a batch (a batch is at most 50, but a first clean-up is bigger). The journal already distinguishes a move from a delete
   on the server. The client must classify *the item left the root but still exists* as **left**, not **deleted**, and exclude it from the guard
   (E5). A real delete still counts.
3. **`.nobrain`.** A `.nobrain` file on Downloads would make every filing out of it an *ask* (§999.7: leaving a `.nobrain` subtree asks)
   and would hide the files from the Brain while they are still unsorted. Downloads must **not** be `.nobrain`. But files in transit
   should not be indexed and then un-indexed either. Recommendation: a policy flag **`transit`** on the folder (new, in `.eri-filing.json`):
   the pipeline does not index it (as `.nobrain`), and leaving it is free. A person who puts a `.nobrain` file inside a Downloads
   *subfolder* still gets §999.7 for that subfolder. Change E8 (§999, a small policy addition).
4. **The burst guard.** Adopting an existing Downloads folder uploads thousands of files into an inbox at once. §999.7 sends more than 30 new items
   per hour to the `import_backlog` lane: correct, and slow on purpose. The first sync of a folder is therefore a **named import**:
   the app asks «This folder has 4,213 files. Start with the last 30 days?», and the engine adopts only files newer than the
   chosen date (E10: `adopt_since`); older files stay where they are, untouched. Never silently delete or hide the rest.
5. **Which folder has the `inbox` role.** `Downloads` is a **second inbox-role folder** next to `Da sistemare` (the role becomes a
   list in the policy; E8). The watcher keeps only creations and moves *into* a role-inbox folder, so files in Downloads are picked up by
   the same rules as a scan or a phone upload, with the same settle time.

## 4. Android (through ERI Archive, §1000)

**Mechanism: periodic WorkManager with file events as an accelerator**, the same rule as the Mac. The engine runs one pass per job (a C ABI in a
`.so`, §1000.4); no long-lived process, no foreground service for the steady state.

| Concern | Decision |
|---|---|
| Permission | The Download folder is not reachable through the system folder picker on Android 11+ (verified); a sync folder on it needs all-files access (verified). In the fallback mode (no all-files access) only other folders can sync, and the app says so in a sentence |
| Schedule | `PeriodicWorkRequest` every 15 minutes (the WorkManager floor); a **one-time expedited-style pass** when the app is opened, after a download notification, and from the accelerators below. Wi-Fi only by default (`UNMETERED`); battery not low; charging optional (off) |
| Accelerators | `FileObserver` on the folder (inotify; on Android's emulated storage it sees changes made through the storage layer, **unverified for every case**: a missed event costs one period, never a file) and a `ContentObserver` on the MediaStore Downloads collection (new browser downloads show up there; **unverified**). Both only *schedule* a pass |
| Long transfers | A pass that is moving a large file runs as a user-initiated data transfer job or, when the person taps «Sync now», a `dataSync` foreground service. Android 15 stops `dataSync` after 6 hours in 24 (verified), so the pass stops in `onTimeout` and resumes (resumable uploads of 8 MiB and up, verified in the engine) |
| Large files | Setting «Large files only on Wi-Fi» (default on, threshold 200 MB); a file above the **device size cap** is *not downloaded* to this phone and appears as a row «on the server» (E9, an engine change with an invariant to settle: a file absent by choice is not a deletion) |
| Metered / roaming | No transfer; the state says «waiting for Wi-Fi»; uploads wait in the engine's durable queue |
| Battery | No wake lock; passes are short; a pass that finds nothing changed does one `changes` call. The app shows the cost: «Last 24 hours: 3 passes, 12 MB» |
| Conflicts | The engine's rule, unchanged: the server keeps the name, the other copy becomes `name (conflict <device> <date>).ext` and is uploaded as a new file; edit beats delete. The Conflicts list is a screen of ERI Archive |
| Partial files | Ignore list (section 7) plus the file must have an unchanged size and mtime over two scans |
| Where the state lives | **Outside the folder** (E2): the app's private storage, with a record of the folder's identity so an unmounted card is `root_missing` |

## 5. Mac: Downloads, Desktop, Documents

The Mac app's **Folders on this Mac** already pairs a folder with a space (verified, `apps/eri-desktop-files`). Adding `~/Downloads`
needs the engine changes of section 8 and the Folder screen to offer «Downloads» as a one-tap choice. **Desktop and Documents are
different, in three ways.**

1. **Protected folders.** macOS asks the person once per app before an app reads Desktop, Documents or Downloads (the privacy
   prompts of the Files and Folders category; **unverified** whether the `eri-sync` child process is judged as the app that started it,
   which is how it is expected to behave: the Mac checklist must test it first). If the prompt is refused the engine sees a read error
   and must answer `root_missing`, not delete anything. The alternative (full disk access) is a larger permission and is not asked.
2. **The Mac's own cloud option for Desktop & Documents.** When the person already turned it on, those folders hold *placeholders*
   (files not downloaded) and are managed by the system. The shell must detect it and **refuse** to sync them, with a sentence; two
   sync systems on one folder is the classic way to lose files. **Unverified detection method** (the folder's resource keys):
   to be settled in the Mac checklist.
3. **Desktop is not an inbox.** It holds working files, aliases, packages. **Recommended mode for Desktop: «mirror to ERI Files»,
   upload only** (E6): the Mac stays the primary and ERI Files shows it (read for other devices, searchable, backed up), nothing comes back,
   nothing is deleted on the Mac. Two-way is a later option. Documents the same way, after Desktop has run for a month.
   Packages (`.app`, `.pages`) are the open item 6 of the Mac checklist (opaque units or excluded) and must be decided before Desktop ships.

Where it lives on the server: `Alice/Mac/Desktop` (a folder in her private space, not the inbox, **not** filed: the filer only
reads inbox roles, so Desktop is never rearranged). It is also what a person means by «the Mac Desktop visible in ERI Files».

macOS 15 can redirect Desktop and Documents into a File Provider domain (verified in `eri-files-mac.md` section 3: the API exists, approval
unverified, highest risk). That stays milestone M6 and is **not** the way to do this now.

## 6. iPhone (and the partner)

iOS apps cannot watch or sync an arbitrary folder, and there is no shared Downloads folder to point at. Options, in order of build:

| Step | What | Gives | Needs |
|---|---|---|---|
| I1 | **Share extension «Save to ERI Files»**: from any app, choose «Downloads» (preset) | a downloaded file lands in `Bob / Da sistemare / Downloads`, therefore on his Mac and phone, and is filed | an App Group, so a signed build (listed under *Not done yet* in `eri-files-ios.md`) |
| I2 | **The Files provider** (the extension of `eri-files-file-provider.md`, same technology as on the Mac, **an iOS target is not yet planned there**) | ERI Files appears in the system Files app; a browser can be told to save downloads into the folder (**unverified** that the browser setting accepts a provider folder) | the provider extension and a signed build |
| I3 | **An upload shortcut** (App Intent that uploads the files it is given into the Downloads folder) | one tap from the share sheet and automations | I1 |

Recommendation: I1 first (small, and it works for every app), I2 with the macOS provider work. The partner's iPhone is the same app with
their own profile; their Mac runs the same Mac app. What iOS cannot do is *receive* a file into a device-wide Downloads folder: the file is
opened from ERI Files on demand and pinned for offline.

## 7. What is realistic and what is hard

| Item | Verdict |
|---|---|
| Downloads Mac ⇄ server ⇄ Android, two-way | **Realistic**, after E1 to E7 |
| Same for the partner's Mac | **Realistic** (same app) |
| Partner's iPhone | **Share extension only** (I1); not a synced folder |
| Mac Desktop visible in ERI Files | **Realistic as upload-only mirror** (E6); protected-folder prompt and the system's own cloud option are checks, not obstacles |
| Mac Desktop two-way | Possible later; risk is packages, aliases, icon layout, working files edited in place |
| Mac Documents | As Desktop, after a month of Desktop |
| Android Download needs all-files access | **Hard constraint of the platform** (verified); not a design choice |
| Android continuous sync | **Periodic with accelerators**; not instant. 15 minutes at worst |
| File events on the Mac (FSEvents) | Built and tested (verified); an accelerator only |
| inotify on Android | Accelerator only; behaviour on emulated storage to be measured in slice A7 |
| Duplicates | The engine does not duplicate: names are the key, bytes the identity; the same download on two devices at once is a **conflict copy** if bytes differ, nothing if equal (verified, `eri-files-sync.md`). A browser's own `file (1).pdf` is an ordinary new file |
| Partial files | Ignore list + unchanged size and mtime over two scans + the engine's own 2 s guard |
| Names | The engine never renames, except the conflict suffix; Android file systems and the Mac differ in forbidden characters and case: `invalid_name` and `name_collision` are reported by name, not hidden |
| Very large files | Resumable uploads (verified); a device size cap (E9) |
| Mass changes | Guarded (verified) with the left-vs-deleted change (E5) |

**Ignore rules (default, editable per folder).** Never synced: `*.crdownload`, `*.part`, `*.partial`, `*.tmp`, `*.temp`, `*.download` (a package
folder written by a browser), `*.opdownload`, `~$*`, `.~lock.*#`, `.DS_Store`, `.localized`, `Thumbs.db`, `desktop.ini`, `.pending-*` and `.trashed-*`
(hidden names the Android media layer gives to a file being written or trashed, **unverified**), `.eri-part`, `.eri-swap-*` (the engine's own, kept distinct from
the lists above), and the engine's state folder. A file leaves the ignore list when its final name appears (a rename), and it is then an
ordinary new file. The list is data in the folder's configuration, not a hard-coded set, because browsers add extensions.

## 8. What must change (the list)

| # | Change | Where | Size | Why |
|---|---|---|---|---|
| E1 | **Folder as root**: the client syncs `root=<folder uid>`; the owner can mint a device token scoped to one folder | `eri-sync-fs` transport + `app.rs`; `eri-files-server` scope for the owner's own scoped token | M | section 2 |
| E2 | **State outside the folder**: `--state-dir`; the `.eri-root` sentinel becomes an identity record (volume id + root inode) kept in the state dir, so no hidden files sit in Downloads and an unmounted card is `root_missing` | `dirfs.rs`, `sqlite.rs`, `app.rs` | M | Android shared storage is visible to other apps; Downloads is a user-visible folder |
| E3 | **Ignore rules** (globs, defaults of section 7, per-folder override); an ignored file is never uploaded, never deleted and not reported as quarantined | `eri-sync-core` planner + scan | M | partial files |
| E4 | **Settle**: the quiet guard compares size and mtime over two scans (configurable, default 10 s), not only mtime newer than 2 s | `dirfs.rs`, `plan.rs` | S | stalled downloads |
| E5 | **Left vs deleted** in the mass-delete guard | planner | S | filing batches |
| E6 | **Direction**: `two-way` (default), `upload-only` (mirror), `download-only` | planner + CLI + status | M | Desktop mirror; read-only partner folders |
| E7 | **Android build** of the engine behind a C ABI `eri_sync_pass(config) -> status` (crate `eri-sync-ffi`, JNI in the app); `ring` and rustls build for the Android targets | new crate + CI | L | ERI Archive A6. **Crate built and tested on the host (2026-12-25)**, including the `jni` feature (clippy). **Cross-build verified** the same day with NDK r27c on the build server (`aarch64-linux-android`, API 24, `ring`, bundled SQLite and rustls all compile; 3.6 MB `.so`, the three `Java_..._NativeSync_*` and four `eri_sync_*` symbols exported): `rustup target add aarch64-linux-android`, then `CC_aarch64_linux_android`, `AR_aarch64_linux_android` and `CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER` pointing at the NDK's `aarch64-linux-android24-clang` / `llvm-ar`, then `cargo build -p eri-sync-ffi --features jni --target aarch64-linux-android --release`. **Not done:** the CI job that builds it and packs `liberi_sync_ffi.so` into the APK (`jniLibs/arm64-v8a`), and a run on a phone |
| E8 | **Filing policy**: `roles.inbox` as a list, `transit` flag (not indexed, free to leave) | §999 policy schema, `watcher.py`, pipeline stage 6 | M | section 3 |
| E9 | **Device size cap** with rows «on the server»: a file absent by choice is *not wanted*, neither deleted nor missing; the quiescence invariant (5) gets a third exemption «declared unwanted» | engine + simulation | L | phones with little room |
| E10 | **`adopt_since`**: adopt only files newer than a date at first sync | `init --adopt` | S | first import |
| E11 | **A Downloads setup** in the Mac app and in ERI Archive: one tap «Use my Downloads folder», which creates the folder, the policy role, and pairs it | shells | M | UX |
| E12 | **A notice list** of what the filer moved out of Downloads, with undo, from the move log | brain-assist route + both shells | M | section 3, point 1 |

**Built so far (2026-12-25), Mac app only.** E11: *Folders on this Mac* has two buttons, «Use my Downloads folder» (upload only, into `Da sistemare / Downloads / <device label, default Mac>` of
the person's own space) and «Use my Desktop» (upload only, into `Mac / Desktop`). The shell makes the server folders, then asks the engine through the
`FolderSync` seam (`apps/eri-desktop-files`, `Presets.kt`), with a fake engine in the tests. The **engine flags are provisional** until E1, E3 and E6 land:
`init --root <folder id> --direction <two-way|upload-only|download-only> --ignore <glob>` (repeated) and `eri-sync capabilities` (a JSON object of
`folder_root`, `state_dir`, `ignore_rules`, `direction`). An engine that does not answer `capabilities` is treated as having none of it and the presets are
refused: an old engine that ignored `--direction upload-only` would sync the Desktop both ways. Refused as well: a folder the system's own cloud option keeps
(**detection unverified on a Mac**: the folder resolves into the system's cloud container or holds its placeholders), a folder that cannot be read (the
system's privacy prompt was refused), and one that overlaps another synced folder. Nothing deletes or moves a local file.

E12 (Mac shell): a «Filed for you» page lists what the filing assistant moved, from `GET /v1/filing/log`, with one-tap `POST /v1/filing/log/{id}/undo`
(the routes of SPEC §999, PR 499). Those rows carry ids, evidence codes and states and **no names on purpose**, so the list says «a file» and the space it went to
until a route that returns names exists (the client already reads `name_to`, `name_from` and `folder_to` when a server sends them). It needs the person's ERI
sign-in: a device token is the Files server's own credential and is never sent to brain-assist. The phone shell and the names route are still to do.

E9 is the only one that touches an engine invariant; it goes through the simulation (1,000,000 seeds, strict) before anything ships.
E1, E2, E3 and E5 are the **minimum** for Downloads on the Mac; adding E7 gives the phone.

## 9. Slices

| Slice | What | Needs |
|---|---|---|
| F0 | **Stage 0, no engine change**: Alice's Mac syncs `~/Downloads` into the own space `Alice-Downloads` with the shipped Mac app (adopt with a new empty folder); look at what breaks. Owner's Mac | the Mac |
| F1 | E3 + E4 + E5 with simulation cases (ignore, settle, left-vs-deleted) | none |
| F2 | E2 state outside the folder | none |
| F3 | E1 folder as root, scoped token | server + engine |
| F4 | E6 direction; Mac app: `~/Downloads` one tap, `~/Desktop` as mirror | the Mac |
| F5 | E8 + E12 (filing: inbox list, `transit`, notices) | §999 slices |
| F6 | E7 Android build + ERI Archive sync folders (A6, A7 of §1000) | F1-F3 |
| F7 | iOS share extension (I1) | a signed build |
| F8 | E9 size cap, E10 adopt_since | simulation |

Order of value: F0 first (it costs nothing and shows the real problems), then F1 to F3 (the minimum), then F4 and F6 in parallel.

## 10. Safety rules that never bend

1. A sync folder **never deletes a local file** on a guess: absence, a lost index and an unmounted volume are `quarantine` or
   `root_missing` (verified engine rules).
2. A folder the platform protects, or that another sync system manages, is **refused**, not shared.
3. The token of a device is **scoped to the folder** it syncs once E1 exists; until then it is the space's token and the stage 0 space is
   dedicated.
4. Removing a sync folder in an app never deletes files, locally or on the server.
5. Nothing personal in tests or docs: invented names only.

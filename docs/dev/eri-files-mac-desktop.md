# ERI Files on the Mac: the Desktop, and how the choice was made

Status: **decision, 2026-12-28.** What exists today is described as built; what is open says so. Names are invented (Alice,
`example.org`). Read with [`eri-files-shared-folders.md`](eri-files-shared-folders.md) (section 5), [`eri-files-mac.md`](eri-files-mac.md),
[`eri-files-finder.md`](eri-files-finder.md) and [`eri-files-downloads.md`](eri-files-downloads.md).

## The question

The owner wants the Mac Desktop to be in ERI Files "almost natively": the files stay on the Desktop as they are, they are also in his
space, and nothing can be lost by it.

## Options

| | What it is | Native feel | Risk to the person's files | Needs |
|---|---|---|---|---|
| **A. The real Desktop kept in step by the sync engine (chosen)** | `~/Desktop` stays an ordinary folder; `eri-sync watch` (FSEvents plus a periodic scan) keeps it in step with `<space>/Mac/Desktop` | The Desktop is not touched: same icons, same Finder, same apps. The files are also in ERI Files, searchable and backed up | Lowest: the engine is the one with a million simulated seeds and the loss invariant (I1, `eri-files-sync.md`) | Nothing signed; works today |
| B. The File Provider "known folders" redirection | macOS moves Desktop and Documents *into* a File Provider domain (`claimKnownFolders`, macOS 15+) | Best on paper: placeholders, "keep downloaded" | Highest: the system moves the person's real folders; the approval path for third parties is not verified; the provider is not compiled yet | the File Provider (Slice 1 to 3), an Apple account, the owner's Mac |
| C. A symlink or alias of `~/Desktop` into a mirror folder | Desktop becomes a pointer | Poor: Finder treats it as an alias, apps save through the pointer, some refuse | High: moves the person's data under a path the apps do not expect | nothing, and not recommended |

**Decision: A now; B stays milestone M6 behind a spike, never the default; C is rejected.** *(2027-01-02: the owner chose B for his Macs; its design and a first implementation behind an off switch are in [`eri-files-finder.md`](eri-files-finder.md) section 14. A stays for everyone else, and the two never hold the same folder.)* A gives the same result the owner
asked for on the screen (the Desktop's files are in ERI Files) with no change to how the Mac behaves, and it can be turned off without
a trace (stop the folder: the files are where they always were).

## What A does, and where each safety rule lives

**Opt-in per folder, with a preview.** Nothing is synced until the person taps "Use my Desktop" (or "Keep a folder in step" for any
other folder). The dialog shows, before the first byte moves: the folder, the space and server path it goes to, how many top-level
entries it holds, up to five of the names that will be sent, how many are left out by the ignore rules, and a note when files already
exist ("they are uploaded the first time"). Code: `QuickSetup.preview` and `PresetDialog`.

**A backup mirror by default, two ways by choice.**

* *Backup (default, `upload-only`)*: the Mac is the primary. New files, edits and renames go up; **nothing is ever brought down and
  nothing on the Mac is changed or deleted because of the server**. A file deleted on the Mac is deleted on the server too, into the
  server's trash (and its earlier versions stay), so an accidental deletion is recoverable there.
* *Both ways (`two-way`, opt-in in the same dialog)*: what is saved on the Desktop appears in ERI Files and the reverse. Conflicts keep
  both: the server keeps the name, the local bytes become `name (conflict <device> <date>).ext`. A file replaced or removed on the Mac
  by the sync goes to `.eri-sync/trash` (30 days), hash-checked.

**Refusals, each a sentence and a no-op** (`PresetRefusal`): the engine is too old for the folder rules; macOS did not let the app read
the folder; the folder does not exist; the folder is kept by the system's own cloud option (two sync systems on one folder is how files
are lost); the personal space cannot be told from the others (the person chooses); another synced folder overlaps this one; the server
could not be reached; a plain `http://` address (the token would cross the network in the clear).

**Guards that are not specific to Desktop but matter most there:** a mass deletion (more than 10 files and 20% of the folder, or more
than 200 files, in a pass or over 24 hours) is held whole and waits for a person (`mass_delete` in `status.json`, answered with
`--confirm-mass-delete=<digest>` or `--restore-mass-delete=<digest>`; see `eri-files-sync.md`), shown as "A large deletion waits
for you"; a file still
being written is not read yet; partial downloads, editor lock files, `.DS_Store` and similar are never sent; the sync's own state lives
outside the folder (`--state-dir`); an unreadable or vanished folder ends the pass with `root_missing`, never with deletions.

**It keeps running when the app is closed** (the "Keep in step when the app is closed" switch installs a LaunchAgent that runs
`eri-sync watch`), and a watcher that died is started again by the app.

**Shortcuts.** A Finder alias to a synced folder can be put on the Desktop with one click (`FinderShortcuts`, asks Finder through
AppleScript; the system asks for Automation consent once; never overwrites a name). There is no supported way to add a folder to the
sidebar from an app, so the screen shows a one-line hint to drag it.

## Where it lives on the server

`<space>/Mac/Desktop`: a folder in the person's own space, not in the inbox, so the filing assistant never rearranges it. Downloads is
different on purpose: `<space>/Da sistemare/Downloads/<device>`.

## Not decided, not verified

* **Packages and bundles** (`.app`, `.pages`, `.photoslibrary`): apps rewrite them in place and the engine treats them as ordinary
  folders (item 6 of the Mac checklist in `eri-files-sync.md`). Until that is decided, a person with a large package on the Desktop should
  use the backup mode (nothing comes back) and may exclude it by moving it out.
* **The macOS privacy prompt and the system cloud detection** were written from documentation; they are checks for the first run on the
  owner's Mac, not facts. The detection is a heuristic (the folder resolves into the system's cloud container, or holds its placeholders).
* **Documents** is not offered yet (the plan was: after Desktop has run for a month).
* Real use over days (the five-day soak of the engine plan) has not happened on this Mac.

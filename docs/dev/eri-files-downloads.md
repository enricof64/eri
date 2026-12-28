# ERI Files: the Downloads of every device (decision and layout)

Status: **built for Android, the Mac app and the "Save to Downloads" action of the Files apps; Mail and the iPhone Downloads list follow** (see "Not done"). Names in examples are invented
(Alice, `example.org`). This page is the single reference for the layout; the design that led to it is
[`eri-files-shared-folders.md`](eri-files-shared-folders.md), the owner's answers are spec 1000.10.

## The rule in one paragraph

Each device uploads **its own** downloads to the server and keeps them. The server holds them in one place, one subfolder per
device, and the **name of the subfolder is the badge** (`Mac`, `Android`, `iPhone`, `Mail`). Other devices do not receive the files
automatically: they list them as "on the server" rows with the badge and download one when the person taps it. Deleting a file on a
device never deletes the server copy.

```
Alice / Da sistemare / Downloads / Mac       <- ~/Downloads of the Mac           (eri-sync, direction upload-keep)
                                 / Android   <- the Download folder of the phone (sync library, direction upload-keep)
                                 / iPhone    <- "Save to Downloads" in the Files app (upload, no folder to watch)
                                 / Mail      <- attachments the person saved from ERI Mail (upload)
```

* **One canonical path**, `<space>/Da sistemare/Downloads/<label>`, because Downloads is an inbox: the filing assistant files from it
  and the folder is where the person already expects unsorted things. The code is `DownloadsArea` in `:core:files`
  (`apps/brain-android/core/files/.../DownloadsArea.kt`), shared by Android, iOS and the Mac app, so two clients can never disagree.
* **The older place is still read.** An early Android build wrote `<space>/Downloads/<label>` at the space root. Those rows keep
  showing (merged with the canonical ones; the same device and path is one row, the canonical copy wins). Nothing is moved or
  deleted on the server by this change. After the update the phone's first pass sends its folder again to the canonical place
  (`adopt`); the old copies can be deleted by hand when the person likes.
* **Label rules** (`DeviceLabel`): letters, digits, space, `-` and `_`, at most 24 characters, never a slash or a dot, never a
  person's name (the apps suggest the platform). The same rule on every platform.
* **No server change, no new wire type.** A tag is a folder name. The server sees ordinary folders and files.

## What each device does

| Device | How its downloads reach the server | How it sees the others |
|---|---|---|
| Mac | "Use my Downloads folder" in the Mac app: `eri-sync watch` on `~/Downloads`, direction `upload-keep` | the **Downloads** page of the Mac app (merged list, grouped by device, click to fetch into the app's cache, "Open the Downloads folder" for the local one) |
| Android | the Archive app pairs the `Download` folder, direction `upload-keep` | the Downloads screen of the Archive app |
| iPhone | no folder can be watched on iOS: **"Add > Save to Downloads"** in the Files app (label `iPhone`; the Android Files app offers the same with label `Android`) sends the picked files to `Da sistemare/Downloads/iPhone`, through the normal upload queue | the Downloads list of the Files app (not yet) |
| Mail | "Save to ERI Files" on a scanned attachment (label `Mail`) | like any device |

## Semantics that matter

* **`upload-keep`** (engine `Direction::UploadKeep`): new files, edits and renames made on the device go up; nothing the server holds is
  brought back or changed on the device; **a file deleted on the device stays on the server** (a mirror would delete it there).
  The first Android build used `upload-only`, which mirrors deletions; that was a bug against owner decision 3 and is fixed here.
* **Partial files never go up**: `*.crdownload`, `*.part`, `*.partial`, `*.tmp`, `*.download`, `*.opdownload`, `~$*`, `.DS_Store` and
  the like are ignored, and a file must be quiet for a moment (the "settle" time) before it is read.
* **Fetching never feeds back**: a file fetched from the server is saved in the app's own cache, never in the watched folder, or it
  would be uploaded again under the wrong badge.
* **Trash**: the device's own copy of a file the engine replaced or removed is kept 30 days in `.eri-sync/trash`; the server keeps
  deleted files in its trash. Neither is touched by a device deleting its own download.
* **Hidden files** are not listed unless the person asks.
* **Hashes and duplicates** (tests in `rust/crates/eri-sync-core/tests/rooted.rs`, direction `upload-keep`):
  * a file is read and hashed once; an unchanged file is never sent again, also after the process restarts (`after_a_restart_nothing_is_sent_again`);
  * a **rename is a move** on the server, not a second upload (`a_renamed_download_is_a_move_not_a_second_upload`);
  * **two files with the same bytes under two names stay two entries**: the person sees two downloads (`invoice.pdf` and
    `invoice (1).pdf`), and silently dropping one would look like data loss. A content-addressed server store keeps the bytes once;
  * the command-line test against the real server binary (`two_devices_send_downloads_into_their_own_subfolders_and_a_deletion_stays_on_the_server`, `eri-sync-fs/tests/cli.rs`): two devices, two subfolders, partial files stay home, nothing of the other device comes in, a deleted download stays on the server;
  * a file the person deleted is not sent back after a restart, and the server keeps its copy (`a_file_the_person_deleted_is_not_sent_back_after_a_restart_either`).

## Not done (needs a device, a signed build, or its own branch)

* iPhone: a share-sheet extension (needs an App Group and a signed build; see `eri-files-ios.md`) and the Downloads list.
* A real Finder location for the Downloads space (waits for the File Provider, `eri-files-finder.md` Slice 1). Until then the Mac app
  has its own Downloads screen, and the device subfolders are ordinary folders in the Files web page.

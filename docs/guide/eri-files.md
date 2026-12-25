# ERI Files: user guide

ERI Files is your own cloud drive on your own server. Your files stay as ordinary files in ordinary folders; ERI adds search,
history, a trash, sharing and (optionally) reading and filing of documents.

## Spaces and folders

A **space** is a top-level area with its own owner and quota (for example a personal space and a family space). Inside it you
make folders as usual. Names are unique per folder ignoring capitals: `Report.pdf` and `report.pdf` cannot sit side by side.

## Apps

| Where | What you can do |
|---|---|
| Android (ERI Files) | browse, open PDFs, pictures, video and Office files, pin files for offline use, upload from the picker or the share sheet |
| iOS (ERI Files) | browse, open, Quick Look, upload from the document picker. Not on TestFlight yet; no share extension yet |
| Mac | keep a folder in step with a space. There is no Finder integration and no on-demand files yet |
| Web | the dashboard's Files page |
| Any WebDAV client | connect to `/dav/<space>/` with a device token as the password |

Install the Android app with Obtainium: see [Obtainium](obtainium.md). ERI Files is on the same channels as the other apps;
until its first stable release you need **Include prereleases** switched on for that entry.

## Uploading and conflicts

Uploads resume after a lost connection. If two people change the same file, nothing is lost: the older content is kept as a
**version**, and a sync client that cannot decide puts its copy aside under a conflict name instead of overwriting.

## History and trash

- **Versions**: each time a file is replaced the previous content is kept. Restore it from the file's Info page.
- **Trash**: a deleted item stays for 30 days, then goes for good. You can restore it, or empty the trash yourself.

## Sharing

- **With a person**: share a space, or a single folder, and choose a role. The person sees only what you shared.
- **With a link** (people without an account): an optional feature, off unless your administrator turned it on. A link has an
  expiry (at most 90 days by default), can have a password, and the file is checked for viruses before it is published. Anyone
  holding the link can download until it expires or you revoke it.

Revoking a person or a device token takes effect at once. A short-lived session may last up to about fifteen minutes more.

## Keeping something out of the assistant

Put a file named `.nobrain` in a folder: nothing in it is read or indexed by the assistant.

## When something looks wrong

- A file changed outside ERI (a shell, another tool) is **reported**, not silently adopted: ask your administrator to review the
  list, or accept it from the space's anomaly list.
- "Over quota": the space or the disk reserve is full. Delete from the trash to free room.
- Administrators: the server page is [eri-files.md](../dev/eri-files.md), migration from another drive is
  [files-migration](../operate/files-migration.md).

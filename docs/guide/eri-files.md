# ERI Files: your own cloud drive

ERI Files is a cloud drive on your own server. Your files stay as ordinary files in ordinary folders. ERI adds search, history,
a trash and sharing on top. Filing documents for you is a separate, optional part: see [Filing assistant](eri-files-filing.md).

## Spaces

A **space** is a top-level area. Each space has one **owner** and a size limit (quota).

Typical shapes (all names here are invented):

| Space | Who sees it |
|---|---|
| Personal, for example `Alice` | only you |
| Shared, for example `House` | the people you add |
| Work or project, for example `Acme project` | the people you add |

Your administrator creates the spaces. Inside a space you make folders as usual.

- Names are unique per folder, ignoring capitals. `Report.pdf` and `report.pdf` cannot sit side by side.
- ERI never rewrites a name.
- The space limit counts against the **owner** of the space, whoever writes. Versions and the trash count too.

## Apps

| Where | What you can do |
|---|---|
| Android (ERI Files) | browse, open PDFs, pictures, video and Office files, keep files on the phone, upload from the picker or the share sheet |
| iOS (ERI Files) | browse, open, Quick Look, upload from the document picker. Not on TestFlight yet. No share extension yet |
| Mac | keep a folder in step with a space. There is no Finder integration and no on-demand files yet |
| Web | the Files page of the dashboard |
| Any WebDAV client | connect to `/dav/<space>/` with a device token as the password |

Install the Android app with Obtainium: see [Obtainium](obtainium.md). Until its first stable release you need **Include
prereleases** switched on for that entry.

## Keep a Mac folder in step

This works in the Mac app, in **Folders on this Mac**.

1. Open the Mac app. Enter the server address and a **device token** (it starts with `erif_`). Your normal ERI token is not enough for sync.
2. Under **Folders on this Mac**, choose **Keep a folder in step**.
3. Pick the **Space** and **Choose the folder**. Then choose **Add**.
4. Save a file in the folder. It appears in the space. Save one in the space. It appears in the folder.

Both sides stay the same. Nothing is deleted on a guess.

- The tick **The files already in the folder are mine (first sync)** uploads what is already there the first time.
- **Keep in step when the app is closed** is a login item of yours. Turn it off to stop it.

- If the app cannot decide which copy is right, it keeps your copy aside under a conflict name. It never overwrites.
- If many files would vanish at once, the app stops and tells you. Check them first.
- Two ready-made buttons only **send**: **Use my Downloads folder** and **Use my Desktop**. See [ERI Archive](eri-archive.md#on-the-mac).

## Android and iOS

The phone apps **browse** and **upload**. They do not mirror a whole folder.

- **Keep on this phone** (Android) makes a file available offline.
- Uploads resume after a lost connection and continue in the background.
- To send your Download folder from a phone, use [ERI Archive](eri-archive.md).

## Uploads and conflicts

If two people change the same file, nothing is lost. The older content is kept as a **version**. A sync client that cannot decide
puts its copy aside under a conflict name.

## History and trash

- **Versions.** Each time a file is replaced, the old content is kept. Restore it from the file's Info page.
- **Trash.** A deleted item goes to the trash. It stays 30 days, then it is gone for good.

To restore or empty the trash:

1. Open the space.
2. Open **Trash**.
3. Choose **Restore**, **Delete for good** or **Empty trash**.

The trash lists where each item came from.

## Share a space or a folder with a person

Only the **owner** of a space can change who has access. Roles are **read** or **write**. The person sees them as
**Read only** or **You can edit**.

In the Android app you share a **folder**:

1. Open the folder and choose **Share folder**.
2. Type the person's sign-in name.
3. Pick **read** or **write**, then choose **Share**.
4. On a server that uses invitations, the person gets an **invitation**. It lasts 30 days.
5. The person opens **Invitations** (in the app's settings) and chooses **Accept**.

Until the person accepts, they see nothing. On a server without invitations the access starts at once.

The apps and the web page have no screen for sharing a **whole space** yet. Ask your administrator to do it.

- A person with a shared folder sees that folder and what is in it. They do not see its parents or its siblings.
- A person who can edit cannot re-share.
- Removing access works at once. A short-lived session can last about fifteen more minutes.
- Sharing a **single folder** is behind a server switch (`ERI_FILES_FOLDER_SHARING`, off by default). If you do not see
  **Share folder**, ask your administrator.
- Shared spaces and folders appear under **Shared**.

## Share with a person who has no account

Make a link. See [ERI Share](eri-share.md). It is an optional feature.

## Keep a folder out of the assistant

The assistant (the Brain) can read and index your files, if your administrator turned that on. To keep a folder out:

1. Create an empty file named `.nobrain` in the folder.
2. Done. Nothing in that folder or below it is read or indexed.

Good to know:

| Question | Answer |
|---|---|
| Does it cover subfolders? | Yes. |
| Does it work after a file was already indexed? | Yes. The file is taken out of the index. It can take about a minute. |

Files are still stored, searched by name and shared as usual. Only the Brain stays out.

## What the Brain indexes

| Where it comes from | Read by the Brain? |
|---|---|
| A folder without `.nobrain`, when the administrator turned on indexing for the space | Yes: text is read, scans go through OCR |
| A folder with `.nobrain` | No |

Indexing of Files by the Brain is off until your administrator turns it on. Ask them if you are unsure.

## When something looks wrong

| You see | Why | What to do |
|---|---|---|
| A file was changed outside ERI (a shell, another tool) | ERI **reports** it and does not adopt it silently | Ask your administrator to review the list and accept it |
| "Over quota" | The space or the disk reserve is full | Empty the trash, delete files, or ask for more room |
| A name is refused | Same name already there (capitals ignored), or a bad character | Choose another name |

## For administrators

- Server page: [eri-files.md](../dev/eri-files.md). Migration from another drive: [files-migration](../operate/files-migration.md).
- **Move a space to another disk.** The command is `eri-files space-move --space N --to-volume V`. Stop the server first.
  Add `--dry-run` to count, and `--verify` to compare after the copy. The old copy is kept. Nothing deletes it for you.
  Details are in [eri-files.md](../dev/eri-files.md#space-move-re-home-a-space-on-another-volume).
- Sharing one folder: `ERI_FILES_FOLDER_SHARING=1`. Public links: `ERI_FILES_PUBLIC_LINKS=1`.

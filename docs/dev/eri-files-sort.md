<!-- SPDX-License-Identifier: MPL-2.0 -->
# ERI Files: the To sort inbox and its suggestions

A person drops any file into **To sort** (a scan, an upload, a file shared into the app). ERI looks at each one, suggests the
folder it belongs to, and the person confirms with one tap: only then does the file move. Nothing moves by itself.

Switch: `ERI_FILES_SORT` (default **on**; `0`, `false`, `no` or `off` turns it off and the routes answer `404`).

## The folder

To sort is **a folder of the person's own personal space**, bound by its uid (table `sort_inbox`), not a separate space:

* it is found again by the filing assistant's policy (`roles.inbox.uid` in `.eri-filing.json`), or by its usual name
  (`To sort`, `Da sistemare`), so the app and the filing assistant share one inbox;
* `POST /v1/files/sort/open` creates it when it does not exist (`To sort`, or `Da sistemare` for `locale: "it"`) and keeps it out of
  the Brain (`index_policy = nobrain`: stage 6 skips it; reading, classifying and the Info sheet still work). A file that leaves the
  folder is indexed like any other;
* it can be renamed or moved, never deleted (`ops` answers `409 system_folder`).

## Downloads are read too

The files in `To sort/Downloads/` and in each device folder under it (`Downloads/Mac`, `Downloads/Android`: the layout of
[`eri-files-downloads.md`](eri-files-downloads.md)) wait in the same list, get the same suggestions and move on the same tap. The
folders themselves are not items. Only that one place is read: any other subfolder of To sort is left alone. The filing assistant's
watcher (`brain-assist/assist/filing/watcher.py`) reads the same files and proposes cards for them; a dropped folder named
`Downloads` is no longer one batch decision of the weekly session.

## Routes (all need the person's own login; a delegated filing session gets `403`)

| Route | What it does |
|---|---|
| `GET /v1/files/sort` | `{enabled, analysis: "on"\|"off", folder, count, items[]}`: what waits, each item with its `doc` (what the pipeline read, or `null`). Creates nothing. The app uses a `404` as "hide the entry" |
| `POST /v1/files/sort/open` `{locale?}` | creates and binds the folder (idempotent), answers like `GET` |
| `POST /v1/files/sort/suggest` `{item_ids: [..]}` (1 to 20) | per item: `analysis`, `doc_info`, and up to 3 `suggestions` `{space, folder_id, folder_path, confidence, reason_code, n, short_reason, shared, nobrain}`. Changes no file and writes no journal row |
| `POST /v1/files/sort/move` `{item_id, space, folder_id \| path, confirm_audience?}` | moves one file out of To sort. Same space: an ordinary move. Another space: copy, hash check, then the original goes to the trash (undoable). A name that exists gets ` (2)`, never an overwrite. `409 confirm_audience` when other people can see the destination, until the request repeats with `confirm_audience: true` |

`reason_code`: `rule`, `learned_correspondent`, `learned_type`, `learned_name`, `same_correspondent`, `same_type`, `similar_names`, `model`.
`short_reason` is an English fallback; the apps write the sentence from the code and `n`.

## How a suggestion is made

1. **Rules of the space** (`.eri-filing.json`, `rules[].when.doc_type` / `correspondent`, `then.folder`), only when a policy exists.
2. **What the person did before**: each tap on a move stores, per sender, type and file-name word, a hash and the folder uid
   (`sort_learned`; never a label or a text).
3. **Where similar files already live**: same sender, same type, similar names, counted from the index of the person's own spaces.
4. **A local model**, only for what 1-3 cannot settle (best score below 0.75): it picks ONE number among at most 25 folders that code
   listed. It sees the file name, type, sender, title and folder names, never the text of a file, never a summary; everything is inside
   `<data>` markers and the prompt says it is data. A model alias that does not start with `local-` is never called. An answer outside
   the list, an error or a timeout leaves the deterministic answer as it was.

The reason shown to the person is written by code from facts, never by the model.

## Who sees which folder

Folders are offered (and accepted by `move`) only in spaces the person owns or may write **as a whole**. A space that is read-only for
them, or that they reach only through a granted folder, contributes nothing. A destination read by other people (another owner, space
members, a folder grant) is flagged `shared` and needs `confirm_audience`.

## The app (Android, `core/files` + `core/filesui`)

* The **Spaces** screen shows a **To sort** row with the number of files waiting, only when `GET /v1/files/sort` answers (the kill
  switch or an older server hides it). The Italian label is **Da sistemare**, the filing assistant's word for the same folder.
* The review list (`FilesSortUi.kt`, logic in `SortController`): per file a thumbnail, name, what the server read (type, sender), up to
  two suggested folders as one-tap **Move to ...** buttons with the reason in plain words, **Other folder...** (the usual folder picker,
  any space the person may write) and **Not now**. **Suggest folders** asks for the files without an answer; the selection and
  **Move N selected** take the top suggestion of each, never a folder other people can see (those wait for a one-by-one confirmation).
* **Add**: the screen always has the "+" button (scan with the camera, scan from a network scanner, upload files). Whatever is added goes
  into To sort without asking for a space: the destination is the screen. `open` makes the folder first, with the app language
  (`FilesEnv.locale`); without a `locale` in the body the server uses the first tag of `Accept-Language`, and English as the last resort.
  An empty list shows one large **Scan** action. A finished upload reloads the list.
* Not done: the share sheet and the document scanner still ask for a folder as before. `SortController.open()` and the folder in
  `SortStatus` are the seam a "Save to To sort" target needs.

## Analysis (what the suggestions and the Info sheet need)

`suggest` never runs OCR or a model on a file inside the request. For a file the pipeline has not read: with `ERI_FILES_PIPELINE=1` it
queues the file (`analysis: "pending"`, ask again in a minute); with the pipeline off it answers from the file name and the person's own
history (`analysis: "off"`).

### What the Info sheet needs

The Info sheet of a file (`core/filesui`, `FilesInfoUi.kt`) draws a field only when the server sent it. Type, correspondent, date, amount,
tags and deadlines come from the `doc` row written by the pipeline's classify stage:

| To get | Needs |
|---|---|
| any document data at all | `ERI_FILES_PIPELINE=1` (starts the workers and queues new or changed content). `ERI_FILES_PIPELINE=on` is **not** read as on: the switch accepts `1`, `true`, `yes` |
| text of PDFs and images | `ERI_FILES_OCR_URL` (text files are read directly) |
| `summary` and the model's better type/sender | `ERI_FILES_LLM_URL` (+ `ERI_FILES_LLM_KEY`, `ERI_FILES_LLM_MODEL`); the rules alone never write a summary |
| the Brain index | not needed (`ERI_FILES_STAGE6`, the RAG) |

Files that were on the server before the pipeline was switched on are **not** queued by switching it on. `POST /v1/files/{space}/docs/{uid}/reprocess`
queues one; there is no route for a whole space yet.

## Not built, on purpose

Auto-filing above a confidence threshold. It would be a separate per-person setting, default off; nothing here moves a file without a tap.
`WebDAV` delete of the folder is not guarded (the next `open` binds a new one).

## Tests

`cargo test -p eri-files-server --test sort` (real HTTP, stand-in model that records what it is sent) and the unit tests in `sort.rs`.

## Choosing where a scan or upload goes (Android)

The "Which space?" sheet of the add flow (`SpaceChooserSheetContent`, logic in `SpaceChoices`) lists **To sort** first, selected by
default for a scan, a network scan and an upload (the folder is made on demand with `POST /v1/files/sort/open`, the files go into it
and the assistant suggests where they belong), then the space used last, then the person's spaces grouped as Mine, Family and
Projects. Rows show a readable name instead of the slug, an icon per kind and a one-line note (yours, shared with the family, shared by
someone, read only). A search field appears above 8 spaces. "Move to" and "Save to Files" reuse the same list (without To sort).

## Document info card

The Info sheet of a file shows the server's metadata for it: name, type, size, modified date, space and folder, versions, who has
access (owner view), and, when the pipeline has read the file, title, type, correspondent, document date, amount, tags, deadlines and
a summary. The summary is marked as written by the local assistant on this server (never a cloud model) unless a person edited it.
Tags can be edited by anyone who can write: `PATCH /v1/files/{space}/docs/{id}` with `tags`, same space access rules as any edit.
A field the server did not send is not drawn; with `ERI_FILES_PIPELINE` off only the file facts appear.

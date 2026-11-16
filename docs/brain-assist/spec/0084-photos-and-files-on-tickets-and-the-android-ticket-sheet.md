## 84. Photos and files on tickets, and the Android ticket sheet (2026-10-18, branch `feat/ticket-attachments`)

Builds on §61.2 (attachments: bytes in brain-assist, metadata in mem0-api), §64 (the sweep) and §74 (the
trash). No migration: `brain_ticket_attachments` (0008) already holds files of a ticket and of a comment.
Modules: brain-assist `work_hub.py`; Android `core:network` (`work/Work.kt`, `work/WorkRules.kt`,
`net/WorkApi.kt`), `androidApp` (`ui/work/WorkTicketSheet.kt` new, `WorkTickets.kt`, `WorkViewModel.kt`,
`WorkProjectTabs.kt`); web `js/work/{api,model,ticket-ui}.js`, `css/work.css`.

### 84.1 Serving a file (brain-assist)

`GET /v1/app/spaces/{sid}/attachments/{aid}` keeps the §61.2 rules (in the work space the URL names, only
after mem0-api confirmed the ticket is readable **as the person**, `no-store`, `nosniff`,
`X-Attachment-Type`) and adds:

- **`?inline=1`**: when the file's **own first bytes** are PNG, JPEG, GIF or WebP, it is answered with that
  type, `Content-Disposition: inline` and `Content-Security-Policy: default-src 'none'; img-src 'self'; sandbox`.
  Anything else (SVG, HTML, PDF, a file whose stored type says «image» but whose bytes do not) stays
  `application/octet-stream` as a download. The stored type and the name are never trusted for this.
- **No symlink is followed, nothing outside the store is served.** The id must be `ta_<ulid>` and the space
  `ws_<ulid>` (no `/`, no `..`); the space's folder must be a real folder (`lstat`, not a link); the file is
  opened with `O_NOFOLLOW` and must be a regular file whose resolved folder is the space's folder inside
  `TICKET_FILES_DIR`. Otherwise `404 tickets.attachment_missing`, with no byte of the target.
- An upload writes `<aid>.part` with `O_CREAT|O_EXCL|O_NOFOLLOW` (mode 0600), never through a linked space
  folder (refused as above); a delete does not unlink through one either.
- `Content-Disposition` carries the safe name (§13 `safe_filename`), RFC 5987 `filename*` when it is not
  plain ASCII. The file is streamed (64 KiB chunks) with `Content-Length`.

Unchanged: `TICKET_FILE_MAX_BYTES` (20 MB, `413 tickets.file_too_large`), empty file `422 tickets.file_empty`,
the type sniffed from the bytes at upload, 50 files per ticket (`409 tickets.too_many_attachments`), a file
on a comment only on the person's own comment (`comment_id`), the uploader or an owner/admin deletes.

### 84.2 Scope, trash, sweep

Exactly the ticket's: another space, a non-member, a project the person cannot read, or a ticket (or
comment) **in the trash** → mem0-api answers 404 and no byte is served (§74.2: hidden while trashed, kept
on disk, back with a restore, gone with the purge and the next sweep, §64).

### 84.3 Clients

- **Android** (Lavoro → Ticket, and a project's Ticket tab):
  - «Nuovo ticket» is a pill FAB in the space's accent (`workTint`), bottom-right over the list; the grey
    full-width button is gone.
  - The ticket opens **full screen** (a dialog over everything, not a bottom sheet over the list): a top bar
    with ✕, `KEY · project` and an «edit» action; the title; the **status as one chip** opening the
    workflow as a menu (closing statuses only with `can.close`); **Tipo · Priorità · Assegnato a · Scadenza**
    as rows of a card, the first three with an inline menu (one versioned `PATCH` each; «nessuno» clears the
    assignee with an explicit `null`), Scadenza opens the editor; the **description in a card**, tap to edit
    (an empty one says «Aggiungi una descrizione»); **Allegati**: image thumbnails (`?inline=1`, decoded
    down to 256 px; tap → full view with pinch-zoom), other files as tiles (tap → copied to the cache's
    `ticket-files/` and opened with a read-only `FileProvider` grant; emptied when the ticket closes), long
    press → delete after a confirmation, «Aggiungi» at the end; **comments** with the author's initials,
    name and relative time, and their own files; a **composer pinned at the bottom**: attach, the text, send
    (disabled while the text is empty), the chosen files as removable chips sent with the comment.
  - The pickers (one menu): **Foto e screenshot** (the system Photo Picker, up to 10, no storage
    permission; it strips the position), **Scatta una foto** (`TakePicture`, CAMERA asked on tap; the shot is
    re-encoded as JPEG ≤ 2560 px, so its EXIF and position never leave the phone), **Un file** (any type,
    `OpenMultipleDocuments`). Files over 20 MB are named and not sent; the rest go one by one (one refusal
    does not lose the others) with a progress row. The create sheet takes files too: they are sent right after
    the ticket exists.
  - Images are cached in memory only (24 MB, LRU), never on disk: the device may be shared between profiles.
- **Web** (the ticket drawer): images as thumbnails (blob URLs from `?inline=1`, revoked when the drawer
  closes) opening full size; files as rows with «Scarica»; «Allega un file» takes several; a screenshot can be
  **pasted** and files **dropped** on the drawer — onto the comment being written when its field has the
  focus (or when the person may comment but not edit), else onto the ticket; a comment's files go up after the
  comment exists, with its `comment_id`; «Commenta» is disabled while empty; «Nuovo ticket» takes files
  (button, paste, drop) sent after creation. The drawer's listeners are dropped on every re-render (they used
  to pile up: a click after a save ran twice).

### 84.4 Tracker sync (GitHub)

Attachments are **not** published to the tracker: a link would point to this server, behind the person's
login, useless to the issue's readers, and putting it in the body would come back on the next inbound sync.
The sync **never removes** an attachment: the inbound apply, the outbox and the mapping touch neither
`brain_ticket_attachments` nor the ticket row's existence (a guard test reads both sources); only the trash
purge does (§74).

### 84.5 Tests

- brain-assist `tests/test_work_hub.py`: inline only for PNG/JPEG/GIF/WebP by their bytes (HTML and SVG named
  `.png` stay downloads), sandbox CSP, non-ASCII and quoted names, another person and another space get
  nothing, a symlinked file and a symlinked space folder serve nothing (an upload and a delete do not go
  through them), a folder at the file's name, an upload on a comment with a hostile name and a lying type, an
  empty file.
- mem0-api `tests/test_tickets_api.py::test_tracker_sync_never_touches_attachments`.
- Android `core:network` `WorkTest`: attachments decode (and an older server without them), ticket vs comment
  files, sizes, safe names, initials, the new error codes, upload/download/delete with `X-Brain-Space` and
  `comment_id`, a refused upload's code.
- Web `tests/work.test.mjs`: images by type (never SVG), ticket vs comment files, the size cap, pasted names,
  the drawer's wiring.


## 313. Attachment viewer: open what you sent (2026-11-17, branch `feat/attachment-viewer`)

The owner: «when I share a photo, a file or anything else in a chat I want to OPEN it». Until now a
sent attachment was a chip with a name: the history kept name, type and size, and the bytes lived
**only in memory for `ATTACH_TTL_S`** (§81). There was nothing to open.

**Decision (changes the old «never on disk»):** the server now keeps a copy of each attachment of a
chat turn, one plain file under `ATTACH_FILES_DIR` (default `attachment-files/` beside the history
database), named by the history row id, mode 0600. `ATTACH_STORE=0` turns it off; files above
`ATTACH_STORE_MAX_BYTES` (25 MB, below the 50 MB upload cap) are not kept. Bytes never go in the
history database, the logs or the prompt. They die with their conversation (purge, trash
emptying) and a daily orphan sweep (in the trash purge) removes files with no row after 24 h (the file is written at upload, the row only when the turn is recorded: suspended and background turns can take hours).
Attachments of chats sent **before** this section have no copy: they stay as today (`available:false`).
What this does NOT cover: offline turns appended by the phone (`POST …/offline-turns` carries no bytes: metadata only), imported
chats (an import can never claim a stored copy: `add_attachments` honours `att_id`/`stored` only from the turn recorder), the
files of ERI Code sessions (their rows are references to the session's shared files, `code/service.py _code_att`: `available:false`;
they open through the Code session's own `…/shared/{file_id}` route), ticket attachments (§61/§84, served by their own route).
ERI Code session files are NOT openable here: their rows carry only a name (`available:false`), the bytes stay in the session's `.uploads`; the chips show but do not open.
A photo sent through the `image` field (not as a file) is stored as the REDUCED copy the model saw (≤ 896 px): the original is not kept.

### 313.1 Contract (server, shared by web, Android and iOS)

**History fields.** Every message of `GET /v1/history/conversations/{cid}` (and `/messages`) carries
`attachments: [{id, name, mime, size, kind, available, thumb, width, height}]`:

| field | meaning |
|---|---|
| `id` | 32 hex, opaque; the key of every call below |
| `mime` | type SNIFFED from the bytes at upload (the client label is ignored) |
| `kind` | `image`, `pdf`, `text`, `audio`, `video` or `other` (old value `file` is returned as `other`) |
| `available` | false: no stored copy (old chat, over the cap, store off) -> show the plain chip/card, NO open action |
| `thumb` | true: `variant=thumb` exists (raster images only; HEIC only if the server has a decoder; never SVG) |
| `width`,`height` | displayed size of a raster image (EXIF orientation applied), else null |

**Fetch.** `GET /v1/history/attachments/{id}[?variant=original|thumb][&disposition=inline|attachment]`,
same auth as the rest of the history (Bearer on native clients, the cookie on the web). It answers
404 (never 403) for an unknown id, a missing copy, a chat the person cannot read (other people,
shared accounts, work spaces and projects follow `readable()`), a trashed chat. `422` bad
parameter, `429` rate limit (`ATTACH_RATE_PER_MIN`, 600 per person per minute; links: 120).
- `variant=thumb`: WebP, longest side `ATTACH_THUMB_PX` (480), generated once and cached. Use it in
  the bubble and as a placeholder; open `original` in the viewer.
- **Range**: `Range: bytes=a-b | a- | -n` -> `206` + `Content-Range`; unsatisfiable -> `416` with
  `Content-Range: bytes */size`. Use it for video/audio seeking and for a bounded text preview
  (`bytes=0-65535`). `Accept-Ranges: bytes` always.
- **Type served is an allow-list on the sniffed type** (never the client's): `image/png|jpeg|gif|webp`,
  `application/pdf`, `audio/*` and `video/*` of the list in `attachment_files.py` are served as
  themselves, inline by default. All **text** (plain, markdown, csv, json, yaml, log...) and every
  ACTIVE type (HTML, XML, SVG) is served as `text/plain; charset=utf-8`, **attachment by default**;
  `disposition=inline` shows the source. Everything else (office files, archives, HEIC, unknown) is
  `application/octet-stream` + `Content-Disposition: attachment`. Every response carries
  `X-Content-Type-Options: nosniff`, `Cross-Origin-Resource-Policy: same-origin`,
  `Referrer-Policy: no-referrer`, `Cache-Control: private, max-age=300` and a restrictive
  `Content-Security-Policy` (`sandbox; default-src 'none'; ...`; for PDF without `sandbox`, because
  the browsers' PDF viewers refuse to run in a sandboxed response).

**Signed links, for the clients that cannot send `Authorization`** (WebView, `<video>`, a PDF viewer,
the system share sheet): `POST /v1/history/attachments/{id}/link[?variant=&disposition=]` ->
`{url, expires_at}`; `url` is a path to prefix with the server base (`.../signed?...&exp=&sig=`).
HMAC-SHA256 over (id, variant, disposition, expiry), valid 5 minutes, per-process secret (a server
restart invalidates links; `ATTACH_LINK_SECRET` makes them survive), the signature covers variant
and disposition (a thumb link does not open the original). The signed route re-checks that the
chat still exists and is not in the trash, but not the membership: that is why it is short-lived
and only issued after `readable()`. Signed responses carry `Cross-Origin-Resource-Policy: cross-origin` (the
authenticated ones `same-origin`): use a signed URL for native players (ExoPlayer, AVPlayer), PDF viewers, the system
viewer/share sheet or a WebView navigation; the link is a capability, never log or store it. Web does not need it: the dashboard's cookie authenticates
`<img>`/`<iframe>` same-origin.

### 313.2 What each client implements

Open from: the chip/thumbnail of a sent message (all surfaces) and the composer's pending files
(local bytes, no server call). Only when `available` is true.

| kind | in-app | hand off to the system |
|---|---|---|
| `image` with `thumb` | thumbnail in the bubble (fixed aspect ratio from `width`/`height`, lazy); tap -> full-screen viewer, pinch-zoom/pan, swipe between the message's images, `original` | share/save |
| `image` without `thumb` (HEIC, SVG, undecodable) | card | download + open with the system |
| `pdf` | native renderer (Android `PdfRenderer`, iOS `PDFKit`) on the downloaded bytes, or the system viewer | share/open in |
| `text` | read-only preview of the first 64 KB (`Range`), monospace, `disposition=inline` (always text, never rendered as HTML/Markdown-HTML), «truncated» note | download |
| `audio`, `video` | native player with a signed link (or the downloaded file) | share |
| `other` | card: name, type, size, Download | system share/open sheet |

Security rules for the apps: never load an attachment into a WebView that runs script or into
anything that renders HTML/SVG; HTML, SVG and XML are text source or download only; never trust
`name`/`mime` for the file extension of a saved copy (use the sniffed `mime`, sanitise `name`: last
path segment, no separators); do not log or persist signed URLs; do not cache originals outside the
app's private storage; a 404 on open means «no longer available» (card with a message), not a crash.

### 313.3 Tests and what is verified

`brain-assist/tests/test_attachment_viewer.py`: history fields (image, EXIF swap), headers
(nosniff, disposition, CSP), the client label ignored (HTML labelled `image/png`), SVG never as
SVG, PDF inline and without `sandbox`, binary as download, cross-person 404 on every variant and on
the link route, trashed chat, Range 206/416, WebP thumbnail, signed link (variant bound, expiry,
dead with the chat), the isolation matrix in `test_attachment_matrix.py` (own chat, shared account incl. a non-member whose token lists it, work space: personal reach, stranger, project-scoped member of another project, a private chat; fetch AND link), size cap and `ATTACH_STORE=0`, rate limit, HEIC without a decoder, purge and
orphan sweep, old rows `available:false`. Full brain-assist suite green.
Not done on purpose: HEIC conversion (needs `pillow-heif`, not in the lock: used only if present; an iPhone client should send JPEG, which the system picker does by default when asked for «most compatible»),
no server-side PDF thumbnails, no antivirus, no backfill of old attachments.
Web (PR 2): `mem0-dashboard/js/chat/attachment-model.js` (+ `tests/attachment-model.test.mjs`) and `attachment-viewer.js`; the dashboard CSP
gains `media-src 'self' blob:; frame-src 'self' blob:` (local previews of files not sent yet). The service worker never caches `/assist/`.
Not verified: the PDF iframe under the response CSP and the touch gestures in a real browser (no browser on the build host).

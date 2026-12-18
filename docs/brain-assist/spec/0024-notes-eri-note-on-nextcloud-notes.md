## 24. Notes — ERI Note on Nextcloud Notes (2026-10-08, branch `feat/eri-note-app`)

«The notes app must clearly work offline, caching the notes it creates, then sync with the
server when there is a connection.» Engine: the user's **Nextcloud Notes** (the Notes app,
files in the user's `Notes/` folder, already ingested into the RAG by mem0-ingest). SiYuan
stays the wiki. Code: `assist/notes.py`; tests `tests/test_notes.py` with a fake Notes API
(`tests/fake_notes.py`, also runnable as a standalone dev server); app
`apps/brain-android/app-notes`.

### 24.1 Which account
The token's principal user, through **his own** Nextcloud connector
(`docstores.nextcloud_conf`, registry of mem0-api, same as §13.3/§21.2). A shared account
(e.g. `family`) only reaches Nextcloud through `NEXTCLOUD_FALLBACK_ROOTS`, a folder inside the
primary user's account; the Notes API cannot be confined to a folder, so it would expose the
primary user's notes → **refused** (`configured: false`, `reason: shared_account`). No
family notes for now: per-user only. Credentials never reach the app nor a log.
Without a Nextcloud connector of one's own the person gets ERI's own store instead (§245).

### 24.2 API (Bearer `sbmcp_*`)
A thin proxy of `<nextcloud>/index.php/apps/notes/api/v1/notes`. A note is
`{id, etag, readonly, title, category, content, favorite, modified}` (`category` = folder path
with `/`, `modified` = epoch seconds).

| Method and path | |
|---|---|
| `GET /v1/notes/status` | `{configured, reason: null\|not_linked\|shared_account, user_id}` — never calls Notes |
| `GET /v1/notes?prune_before=&category=&exclude=` | `{notes, last_modified, etag}` (+ `ETag`, `X-Notes-LastModified` headers). With `prune_before` (the previous `last_modified`) unchanged notes come as `{id}` only; a note missing from the list was deleted. `If-None-Match: <etag>` → **304**. `last_modified` comes from `X-Notes-LastModified` or, on current Notes versions, the standard `Last-Modified` (verified 2026-10-08) |
| `GET /v1/notes/categories` | `{categories: [{name, count}]}` (derived from the list: Notes has no endpoint) |
| `GET /v1/notes/{id}` | the note (`ETag` header) |
| `POST /v1/notes` | `{content, title?, category?, favorite?, modified?}` → 201 the note |
| `PUT /v1/notes/{id}` | same body; `If-Match: "<etag>"` (or `etag` in the body). Changed meanwhile → **412** `{error: {code: "notes.conflict"}, note: <server's current version>}` |
| `DELETE /v1/notes/{id}` | 204 |
| `POST /v1/notes/transcribe` | multipart `audio` (+ `lang?`) → `{text}`: dictation with the server's STT (`STT_MODEL`), nothing stored, ≤ 25 MB |
| `POST /v1/notes/eri` | `{action: brief\|summary\|tasks, title, content, lang?}` → `{text}` or `{tasks: [title…]}`: «Chiedi a ERI» in the editor (§24.5) |
| `POST /v1/notes/{id}/attachments` | multipart `file` (JPEG/PNG/WebP/GIF/HEIC, ≤ 10 MB) → 201 `{path, markdown}`: an image next to the note (§24.6) |
| `GET /v1/notes/{id}/attachment?path=.attachments.<id>/<name>` | the image's bytes (images only, that note's folder only) |

Errors: 503 `notes.not_configured` (no own connector), 503 `notes.unavailable` (Notes app not
enabled), 502 `notes.provider_error` (credentials refused, Nextcloud down), 504
`notes.timeout`, 404 `notes.not_found`, 403 `notes.read_only` (a note shared read-only),
422 `notes.invalid` (a title is one line without `/`; a category has no `.`/`..` segments nor
control characters; content ≤ 1,000,000 characters).

### 24.3 Sync model (app)
- **The phone's database is the source of truth for the UI** (SQLite + FTS4, one file per
  profile in `no_backup/`). Every edit is saved locally at once (600 ms debounce), marked
  `dirty` with a local edit counter `rev`.
- **Push first**, oldest change first: new → `POST`; edited → `PUT` with
  `If-Match: <etag the edit started from>`; a note is marked clean only if `rev` did not move
  while the request was in flight. `modified` is **not** sent: the server stamps the write,
  otherwise an offline edit with an older phone time would fall before another device's
  `prune_before` and never be pulled there.
- **Conflict (412) — never lose text**: the server's version replaces the note in place; the
  phone's text becomes a new note «<title> (conflitto <d MMM HH:mm>)» flagged `conflict`
  (badge, banner «Segna come risolto»), pushed too. Same text on both sides = no copy.
  **A 412 is not a conflict** when the server's text is the one the phone last synced
  (`synced_hash`: only title/folder/star changed) or one of the phone's own writes whose
  answer never came back (`sent_hashes`, SHA-256 prefixes kept until a write is confirmed):
  the new etag is taken and the `PUT` is sent again (once).
- **Lost answers (2026-10-14 fix)**: a write the server applied but whose answer was lost
  (timeout, dropped connection, the sync cancelled mid-request) must not cost a conflict copy
  or a duplicate. Each note's write + bookkeeping runs non-cancellable; a newer edit restarts
  the 2 s wait, never a running sync. `POST` is not idempotent, so a create in doubt
  (`remote_id` null, `sent_hashes` set) is **not** sent again in the push: the pull looks for
  a server note with the same text not known locally and adopts it; only if there is none is
  it created, after the pull.
- **Deletions**: deleted offline = tombstone, sent later with `DELETE`; if the server copy
  changed after the phone last saw it, the server's text comes back instead. Deleted on the
  server but edited on the phone → created again. A never-synced note deleted = just gone.
- **Pull**: `prune_before` + `If-None-Match`; changed notes overwrite clean local copies (a
  dirty one waits for its push → 412 → conflict copy); notes absent from the list are removed
  locally unless they have unsent edits.
- **When**: after an edit (2 s), on app foreground, when the network comes back (the shared
  `ServerReachability` of `core:network`, also marked by sync failures/successes), and with
  WorkManager (one-shot with a network constraint after every edit — also with the app closed —
  plus hourly).
- A network error stops a sync (everything stays queued); `notes.not_configured` /
  `notes.unavailable` / auth errors stop it and are shown in Settings.

### 24.4 App
`io.github.enricof64.eri.notes` (name from `-Pbrain.notes.appName`, default «ERI Note»), same
onboarding, design system, signing key as the other apps. List with local search, folders
and favorites (drawer), sort by modified; Markdown editor with preview and real checkboxes;
two panes from 600 dp; share-in (`text/plain`); dictation (online only); **«Chiedi a ERI su
questa nota»** opens ERI Chat on a new chat with the note in the composer
(`brain://chat` + `EXTRA_TEXT`, explicit package; never sent for the user; ≤ 8,000
characters) — ERI Chat missing → its GitHub releases (`https://github.com/enricof64/eri/releases?q=chat-v`, `ChatLink.DOWNLOAD_URL`). CI: `android-notes-apk.yml`,
artifact `eri-note-debug`, file `eri-note-<ver>-debug.apk`; published under
`<server>/app/eri-note/`.

**Redesign v1 (2026-10-14, branch `feat/redesign-note`)** — the shared design system of
`core/designsystem` (monochrome tokens, Geist, EriOrb v2): list grouped by period
(«Questa settimana», then month), cards with folder chip and checklist progress, pill
«Nuova nota»; drawer with folder counts, «Nuova cartella» (a folder on Nextcloud Notes is a
note's category: the new folder starts with a new note in it) and a sync status dot;
editor with a separate title field (the first line of the Markdown, its `# ` kept),
body edited as blocks (paragraphs, real checklist rows — Enter adds an item, Enter on an
empty one ends the list, Backspace at the start turns it back into text — and images), a
format pill (bold, bullet list, checkbox, image, dictation) and the 44 dp orb that opens
«Chiedi a ERI» (§24.5); share (`ACTION_SEND`); Settings card with Sincronizzazione, Tema
(`ThemeSettings`), Dimensione testo (cards and editor, per phone) and ERI (whether the orb
may send the note to the server; off = it only offers ERI Chat). The note on the server is
still plain Markdown; «Chiedi in ERI Chat» stays in the editor's menu.

### 24.5 «Chiedi a ERI» on a note
`POST /v1/notes/eri` (Bearer, per user): ONE model call (`NOTES_ERI_MODEL`, default the
instance's default model), no tools, nothing stored. The phone sends the note it shows (also
a note not synced yet), so Nextcloud is not needed; the note reaches the model inside
`<dati_esterni>` (`untrusted.wrap_untrusted`: data, never instructions), cut at 20,000
characters. `brief` = two sentences, `summary` = 3–6 bullet points, `tasks` = up to 10 task
titles (parsed from the model's `- ` lines, deduplicated). Errors: 422 `notes.eri_empty`
(no title nor text), the model's `llm.*` errors.

The app: tap the orb → orb «thinking», popup «Leggo la nota…» → the two sentences (orb
«speaking» for a moment) and three actions, each a tap of the user's:
- **Riassumi** → `summary`, with «Aggiungi alla nota» (appended under «## Riassunto»).
- **Crea task** → the note's open checklist items when it has some (no model call),
  otherwise ERI's `tasks`; the user unticks what he does not want, then «Crea N task» →
  `POST /v1/app/tasks` for each (the user's own task store, description «Dalla nota «…»»).
  Tasks already created are never offered again after a partial failure.
- **Salva in memoria** → `POST /v1/app/memories` with «Nota «title»: <the two sentences>»
  (tag `eri-note`; mem0 extracts the facts as for any app memory).
Offline → «serve la connessione»; Settings → ERI off → the popup only offers ERI Chat.

### 24.6 Images in a note
Stored the way Nextcloud Notes stores them, so the Notes web app shows them too:
`<notesPath>/<category>/.attachments.<note id>/<random>.<ext>` in the user's files
(WebDAV of the same per-user connector; `notesPath` from the Notes settings API, default
`Notes`), referenced from the Markdown as `![](.attachments.<id>/<name>)`. Upload never
overwrites (`If-None-Match: *`); the read endpoint accepts only `.attachments.<that id>/<name>`
(no `..`, no other note's folder, images only). The app uploads after the note exists on the
server (a new note is synced first; offline → not available), re-encodes large or unusual
images as JPEG ≤ 2048 px, and shows images inline (decoded scaled, small in-memory cache);
an external image link is shown as a placeholder (never fetched).

### 24.7 Drawings and handwriting in a note (2026-10-14, branch `feat/notes-handwriting`)
A drawing block is an **image line of the note plus a vector sidecar**, so every Notes client
shows it and ERI Note can edit it again:
- `.attachments.<id>/drawing-<16 hex>.png`: what Nextcloud Notes (web, other apps) shows, on
  white paper (1.6 px per sheet unit, so 1600 px wide);
- `.attachments.<id>/drawing-<16 hex>.ink.json`: the strokes, format `eri-ink` v1
  `{"format":"eri-ink","version":1,"width":1000,"height":H,"background":"#FFFFFFFF",
  "strokes":[{"tool":"pen|highlighter","color":"#AARRGGBB","size":S,"points":[x,y,p,…]}]}`.
  Coordinates are sheet units (the width is always 1000, so a drawing looks the same on the
  cover screen and unfolded), with pressure 0..1. Readers ignore unknown fields.
- In the Markdown: `![drawing](.attachments.<id>/drawing-<hex>.png)`.

API (Bearer `sbmcp_*`, same per-user rules as §24.6):
- `POST /v1/notes/{id}/drawings` multipart `png` (image/png, ≤ 10 MB, PNG magic) + `ink`
  (`eri-ink` JSON, ≤ 2 MB) → 201 `{path, ink_path, markdown}`. The sidecar is written first,
  and neither file ever overwrites (`If-None-Match: *`). **Every save is a new pair**: the app
  swaps the drawing's line in the note, so the note's text changes, it syncs, and other
  devices see the edit instead of a cached old image. Old pairs are not deleted, because a
  note on another device may still show them (orphan cleanup is a follow-up).
- `GET /v1/notes/{id}/drawing?path=<the PNG path>` → the `eri-ink` JSON (only
  `.attachments.<that id>/drawing-<hex>.png`).

App: «Disegna» in the format pill opens the sheet over the editor. Tools: pen (width follows
pressure), highlighter (see-through, steady width), eraser (whole strokes), 6 + 4 colors,
3 sizes, undo/redo, «Più spazio sotto». A new sheet takes the shape of the screen it is drawn
on. The S Pen draws; its side button or its eraser end erases (`PointerType.Stylus/Eraser`,
`isSecondaryPressed`). Once a stylus has drawn, a finger or a palm no longer inks (palm
rejection, remembered; a top-bar toggle lets the finger draw again). A draft is written after
every stroke (`files/ink/<profile>/`), so a closed app or a failed save loses nothing. Saved
strokes are kept on the phone for editing offline. Saving needs the server (like images).
Tapping a drawing in the editor reopens it.


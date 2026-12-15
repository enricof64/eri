## 946. Project documents: spreadsheets and whiteboards that the assistant prepares and the person then edits (2026-12-15, branch `docs/project-documents-spec`)

**Design only, nothing implemented.** The person asks ERI for «an amortisation schedule for a 20 year loan» and wants a real spreadsheet: formulas
that work, which he then opens and changes himself; and the same for a whiteboard (a plan laid out as boxes and arrows). Today ERI can
**create** an xlsx (§435, a download card) and **preview** it read-only (§938/§939), but nobody can edit it in ERI and the assistant cannot change
it afterwards. This spec adds **documents** of two kinds, `sheet` and `board`, that live in a chat as artifacts or in a project as files, with one
tool surface for the assistant and two interchangeable storage providers: a **native** one (ERI's own store, no Nextcloud needed) and a
**Nextcloud** one. The editor for sheets is **Collabora Online** (a shared editor, ERI acting as its WOPI host), for boards **Excalidraw**.
All flags are off by default (§946.11). Slices in §946.13. Number 946: 943 and 944 are merged specs, 945 is an open spec PR.

Owner decisions taken before this spec (not reopened here): Grist rejected (database model, `.grist` file, not xlsx); Univer rejected (xlsx
import/export is a paid feature); FortuneSheet stale; editor = Collabora Online; whiteboard = Excalidraw (MIT) plus Nextcloud Whiteboard for people
who have Nextcloud; the feature must not require Nextcloud; project rule «everything in a project is accessible to the assistant, smartly and
permissioned».

### 946.1 Findings on `origin/main` (2026-12-15) this builds on

- **§435 `create_office_file`**: openpyxl builds an xlsx in memory (`assist/office/build.py`), formulas stored as formulas and «calculated when
  opened»; external links, web, DDE and a list of functions refused; caps 20 sheets / 100 000 cells; result is a binary artifact with a
  Download button. No path, no URL, no file system.
- **§938/§939 previews** (`assist/artifacts/doc_preview.py`): an xlsx is shown as a native HTML table from **cached values**; a workbook without
  cached values goes xlsx → LibreOffice (Gotenberg) → PDF → pages. Read-only.
- **Gotenberg** (`assist/convert/engine.py`, §81): an optional compose service; the LibreOffice route reads office files but **only writes PDF**.
  It runs with `*-deny-private-ips`, no download-from, no webhooks. It cannot give back an xlsx with computed values.
- **Artifact CSP** (`assist/artifacts/render.py`): `default-src 'none'`, `connect-src 'none'` in the viewer WebView (`'self'` only for the Android
  viewer's own route), `frame-src 'none'`, `sandbox allow-scripts`, `frame-ancestors 'self'`, and the access token never enters the WebView.
  An editor inside an artifact therefore cannot talk to a server from there (§946.8).
- **§944 FileRef** (design, open files by reference): server-minted opaque `ref_id`, a ref is a pointer and carries no authority, permission is
  re-checked at every open with the person's own connection, `follow_redirects=False`, SSRF rules, logs never carry titles or paths, audit rows
  per open/read. A project document is not a FileRef (it may live in ERI's own store) but **reuses its conventions** and a Nextcloud-provider
  document is addressable through a FileRef.
- **§21/§86/§98 projects**: `knowledge_folders` link a project to Nextcloud folders (WebDAV with the owner's account), `project_files` lists/reads,
  members and the project's visibility decide who sees what. No write-back to an existing project file beyond upload (not verified exhaustively).
- **§919/§936 approved writes**: an agent write is a **proposal** with frozen arguments, shown on a card, committed only after the person's
  approval; the undo log records the inverse. **§924/§937** per-person source switch (stored choice, resolution on every request with a short
  cache, copy-verify-flip, never move): the pattern copied in §946.2.
- **Tool-name budget** (§180 tool packs; an agent definition's tool-name cap is now 200): the surface must be a few multi-op tools in one
  pack, not one tool per operation (§946.5).
- **RAM**: the reference server is tight (86 of 94 GB in use in normal operation, measured by the owner's monitoring; not re-measured here), so
  anything heavy must be optional, capped and off by default (§946.4).

### 946.2 The `project_documents` abstraction and the providers

**Document.** `kind` = `sheet` (an `.xlsx`) or `board` (an Excalidraw scene, JSON). Same bytes whatever the provider; the file is the document.

**Provider registry** (`assist/project_docs/providers/`, like the wrapper adapters of §924.1): each provider declares
`{id, display_name, kinds, capabilities, create(), read_bytes(), write_bytes(base_rev), list(), history(), open_url(), health(), export()}`.
`native` and `nextcloud` ship; the registry leaves room for later ones (a different WebDAV server, a git-backed store) with no change to tools or screens. Nothing is hard-coded in a
screen; no provider ships enabled.

**A document names its provider.** A project may hold documents of both providers. The stored per-project setting only decides **where NEW
documents go**:

```
project_docs_setting {project PK, provider (native|nextcloud), chosen_at, chosen_by, previous?, state (active|preparing|failed)}
```

Resolution on every request: (1) flag off → feature not offered; (2) a row → its `provider`; (3) no row → bootstrap: `nextcloud` if the project has a
linked Nextcloud folder (§21) **and** the owner's connector works, else `native`. Cache per project, TTL 10 s, invalidated by the writer
(+ `LISTEN/NOTIFY`), store down → last cached value, else bootstrap. A per-person default (for chat artifacts saved without a project) follows
the same shape (`person_docs_setting`), default `native`.

**Switching a document between providers** is copy, verify, flip, never move (the §924.1 rule):
1. **Copy** the head bytes to the other provider (same xlsx, same Excalidraw JSON; nothing is converted, so the copy is lossless by construction).
2. **Verify**: sha256 of the copied bytes equals the source's; the copy re-opens (openpyxl loads it / the JSON parses and passes the scene
   validator of §946.5); a recalculated preview of both gives the same values (§946.6).
3. **Flip**: the document row's `provider` + `locator` change in one transaction, as an **approved write** (card, frozen arguments; the agent
   has no tool to flip). The source copy stays, marked «previous», untouched, until the person deletes it. A failure leaves the old provider
   active (`state=failed`).
Revision history does not travel (only the head); the report says so. Changing the project's setting does **not** move existing documents;
«move this document» and «move all» are separate, explicit actions.

**Document record** (provider-independent, Postgres, schema `project_docs`):
`documents(doc_id PK 32 hex, project_id?, conversation_id?, owner, kind, provider, locator, title, head_rev, head_sha256, size, state, created_by,
created_at, updated_at)`; `revisions(doc_id, rev, author (person id | `eri`), ops_json, inverse_json, sha256, size, ts, source (agent|editor|upload|restore))`.
For the Nextcloud provider the `locator` is the normalised path plus fileid (§21.1 rules, §944.2), `head_rev` mirrors the file's etag history.

### 946.3 The native store

- **Where the bytes live**: a **host directory** bind-mounted into brain-assist, `/mnt/cache/appdata/brain-assist/project-docs/<project_or_person>/<doc_id>/rev-<n>.xlsx`
  (or `.excalidraw`). Never in the image, never in a docker volume (no snapshot, no `docker.img` growth, the 2026-11-10 metadata lesson), never
  under `/mnt/user` (the shfs freezes). The path is built from server-minted ids only; no title or client string ever becomes a path component.
- **Revisions**: every accepted change writes a **new file** `rev-N` (write to a temp name in the same directory, `fsync`, rename, then insert the
  row; a row without its file is never visible; a file without a row is swept). `head` = the highest `rev` row. Retention: the last
  `PROJECT_DOCS_KEEP_REVS` (50) revisions **or** 90 days, whichever keeps more, head always, and the revision a pending approval card points at. A
  restore creates a NEW head revision whose bytes equal the old one (history is never rewritten).
- **Postgres metadata** as in §946.2; the store is the source of truth for bytes, the table for ordering, authorship and the base-revision guard.
- **Backup**: the directory and the two tables must be in the restic set that already covers brain-assist; **the current include list was not
  verified** by this spec, so slice 2 starts by checking it and adding the path, and the production check of slice 2 restores one document from the
  backup into a scratch directory. Native documents are not in Nextcloud, so they get no Nextcloud backup for free.
- **Quotas** (all env, §946.11): per document 20 MB (the §435 artifact cap), 100 000 cells per sheet workbook (§435), 5 000 shapes per board; per
  project 500 documents and 2 GB; per person (chat artifacts not saved to a project) 200 MB; free space on the cache pool below a floor
  (`PROJECT_DOCS_MIN_FREE_GB`, 20) stops new documents and new revisions with a clear error, never a partial file. Quota use is shown in the
  project's settings.
- **RAG**: after a revision the extracted text (the §691 route: sheets as values per sheet; boards as the text of shapes) goes to the index like
  any project file, so the assistant can search across both providers; deleted documents leave the index.
- **Deletion**: soft delete first (state `deleted`, 30 days), then the sweep removes files and rows; the project's deletion removes its documents
  through the same sweep.

### 946.4 ERI as the WOPI host for Collabora Online

**Why a WOPI host, not Nextcloud.** Collabora Online (CODE or a licensed build) is a document **editor** that renders in an iframe and loads and
saves the file through the WOPI protocol from a **host** that stores the files. Nextcloud is the host of its own files (through its Richdocuments
app); ERI is the host of the native store. So the native provider needs the editor but not Nextcloud; Nextcloud people keep Nextcloud's own
integration for their files (§946.9), and ERI never proxies WOPI for them.

**Endpoints** (brain-assist, a router mounted only when `PROJECT_DOCS_WOPI` is on, under `/wopi/files/{file_id}`; `file_id` is the opaque `doc_id`
plus nothing else):

| Endpoint | Behaviour |
|---|---|
| `CheckFileInfo` (GET) | `BaseFileName` (a cleaned title + extension), `Size`, `Version` = `rev-N`, `OwnerId` (opaque), `UserId` (opaque per person), `UserFriendlyName` (the person's display name, only because the editor shows it to co-editors), `UserCanWrite` from the project role (§946.9), `UserCanNotWriteRelative:true`, `SupportsUpdate:true`, `SupportsLocks:true`, `SupportsGetLock:true`, `DisablePrint/Export/Copy` false (the person's own file), `LastModifiedTime` |
| `GetFile` (GET `/contents`) | streams `rev-N` of head, `X-WOPI-ItemVersion`; reads in chunks, never the whole file in memory |
| `PutFile` (POST `/contents`) | requires a valid lock (below), `X-WOPI-Lock` equal to the current lock, `X-WOPI-OverwriteRelativeTarget` not accepted; bytes ≤ quota, written as a **new revision** with `source=editor` and `author` = the token's person; the response carries the new `X-WOPI-ItemVersion` |
| `Lock` / `Unlock` / `RefreshLock` / `UnlockAndRelock` / `GetLock` (POST, `X-WOPI-Override`) | the lock table of §946.7; a mismatch answers `409` with `X-WOPI-Lock` = the current lock id, as the protocol requires |
| `PutRelativeFile` | **not implemented** (`UserCanNotWriteRelative:true`): «Save As» and export are offered by ERI itself (§946.8). Implement only if the spike (§946.13, slice 0) shows the editor needs it for «Save a copy» |
| `DeleteFile`, `RenameFile` | not implemented in v1; renaming is an ERI action |

**Access tokens.** The WOPI `access_token` is an **opaque random 256-bit value stored hashed** (SHA-256) in `wopi_tokens(token_hash, doc_id, person,
scope (view|edit), expires_at, created_at, revoked_at)`; it is **per document and per person**, minted by `POST /v1/project-docs/{doc_id}/edit-session`
after the usual authorisation (§946.9), TTL **15 minutes** with `access_token_ttl` given to the editor so it asks again before expiry (the viewer
calls the mint route again; the editor's own refresh is a post message), at most 5 live tokens per document and person, revoked when the person
leaves the project, when the document is deleted and on sign-out of that device. It is **never** put in a log line, an error, a history row or a
URL that is stored; it travels in the iframe form `POST` body (Collabora's documented `access_token` form field) and in the
`?access_token=` query string the editor itself calls back with, so the reverse proxy and the access log **redact the query string** of
`/wopi/` paths (a test greps the logs). A token is **not** the person's app Bearer and opens nothing but WOPI calls for its own document and scope. A
`view` token cannot Lock or PutFile.

**WOPI allow-list and SSRF.** Collabora fetches `GetFile` from ERI, so the editor needs a route **to** ERI; the reverse is never required.
(1) Collabora's `storage.wopi.host` (`aliasgroup1`, a regexp) allows **only ERI's own WOPI host name** (exact, escaped dots, nothing else); in a
Nextcloud-provider session the editor is Nextcloud's, not this container, so this container never needs to reach a Nextcloud host. (2) ERI never
fetches a URL given by the editor or the client: the editor sends the file id and token only. (3) The Collabora container has no route to
the private LAN beyond ERI's WOPI host (its own compose network `eri-docs`, an explicit 172.x subnet, `gw_priority: -1`, §Docker networks) and
runs with `net.fqdn.allowed`/the image's lool deny of external fetches configured so a malicious document with a remote image or a linked
workbook cannot make the server call out; the check is a test in the spike (a document with an external image link makes no outbound
request). (4) The Collabora `/hosting/discovery` document is fetched once by ERI from the configured internal URL (never from a client value) and cached.

**CSP and frame rules.** The editor is a **separate origin** (its own host name, e.g. `office.<domain>`, reached only through the existing
reverse proxy and the VPN rule that already governs the app; not exposed to the internet). ERI's web page embeds it as an iframe, so the ERI
page's CSP adds `frame-src https://office.<domain>` **only** on the project-document route (not globally, and never on the artifact viewer, which
keeps `frame-src 'none'`); the editor's responses carry `frame-ancestors` = ERI's web origin only (`frame_ancestors` of the Collabora
`net.frame_ancestors` setting). The iframe uses `sandbox="allow-scripts allow-same-origin allow-forms allow-popups allow-downloads"` only because
the editor needs them; `allow-top-navigation` is not granted. `postMessage` from the editor is accepted only when `event.origin` equals the editor
origin and the message's `Id` is one ERI expects (a closed list: `App_LoadingStatus`, `Doc_ModifiedStatus`, `UI_Close`, `Action_Save_Resp`).

**The Collabora container: an OPTIONAL compose profile** `docs-editor` (`--profile docs-editor`), in the second_brain compose project, **off
by default**, no autostart on a fresh install, so the 86/94 GB server pays nothing until the owner turns it on:
- the image is the CODE image `collabora/code`, pinned by digest, not `latest`;
- `mem_limit` (starting value 3 GiB), `memswap_limit` equal, `cpus: 4`, `pids_limit`, `read_only` where the image allows, `cap_drop: ALL` and
  only the capabilities the image's documented minimum needs (it needs `MKNOD`/`SYS_CHROOT` for its jails or an unprivileged mode, to be
  decided in the spike), `no-new-privileges` if it works, `restart: unless-stopped` only when the profile is enabled;
- environment: `aliasgroup1` = ERI's WOPI host (exact regexp), `server_name` = the editor host, `extra_params` with `--o:ssl.enable=false
  --o:ssl.termination=true` (the TLS is at the reverse proxy), `--o:net.frame_ancestors=<ERI web origin>`, `--o:user_interface.mode=` per the
  phone check, `--o:storage.wopi.locking...` as the version needs, the admin console **off** (`--o:admin_console.enable=false`), no
  username/password env that is not a secret from Infisical;
- no published port to the LAN; reachable only on `eri-docs` and through the reverse proxy; `healthcheck` on `/hosting/discovery`.

**What this spec does NOT know (to be measured by the spike, never assumed):** (a) the **connection/document limit of the official CODE build**
(it has a documented soft limit of concurrent documents and connections; the number and whether it is enforced or advisory for the current
version were **not verified**); (b) the **exact licence terms of the build** the owner would run (CODE is the free, development/personal-use
build; the licensing of the support/branding and of the build for a private household is **not verified**), so slice 0 reads the build's own
`LICENSE`/notice page and records it in `THIRD_PARTY_NOTICES.md`, and the spec's fallback if the terms do not fit a private deployment is
«Collabora not offered, native sheets are view-only + download/upload» (§946.14); (c) **RAM** per open document and idle (measured by the spike with 1, 3 and 5
documents open; the 3 GiB cap is a starting guess); (d) whether the CODE image runs without privileged capabilities under Unraid's Docker.

### 946.5 The assistant's tool surface

One **pack** `project_docs` (§180 tool packs): loaded when the conversation is in a project with documents, when a sheet/board artifact exists, or
when the person asks for a spreadsheet or board; **not** in the always-on core. Six tools, within the name budget (an agent that wants all of them
names the pattern `doc_*`, `sheet_*`, `board_*`):

| Tool | What it does |
|---|---|
| `doc_list(project?)` | the documents the caller may see: `doc_id, kind, title, provider, head_rev, updated_at, locked_by?`; bounded (100) |
| `doc_create(kind, title, spec?, project?)` | `kind=sheet|board`; without `project` it creates a **conversation artifact** (§946.8); with one, a project document in the setting's provider; returns `doc_id` + a viewer card. The `spec` for a sheet is the §435 `sheets` shape plus the §946.5.2 formatting; for a board the §946.5.4 shape list |
| `sheet_read(doc, sheet?, range?, max_cells?, values?)` | returns cells of one sheet/range; `values=formulas|values|both` (cached values need §946.6); default range = used range cut to `SHEET_READ_MAX_CELLS` (2 000) with an explicit «cut» line (the §81 honesty rule), plus the sheet list and dimensions |
| `sheet_apply(doc, base_rev, ops[], note?)` | **proposal**, never a direct write (§946.5.3) |
| `board_read(doc, max_shapes?)` | shapes as `{id, kind, text, x, y, w, h, from?, to?, group?}`, bounded (500), cut line |
| `board_apply(doc, base_rev, ops[], note?)` | **proposal**, same flow |

**5.1 Addressing.** A1 notation only: `Sheet1!B2`, `Sheet1!B2:F40`, whole column `C:C`, whole row `3:3` (capped by the cell budget), sheet names
quoted when needed. Row/column indices from the model are 1-based and converted in one place (`project_docs/a1.py`, tested against openpyxl's
`range_boundaries`). Merged cells: reading reports the merge; writing a non-anchor cell of a merge is refused with a precise error.

**5.2 `sheet_apply` ops** (a closed list; each op validated before any is applied; the batch is **atomic**): `set_cells {range, values[[…]]}` (value
= text, number, boolean, null, or a formula string beginning `=`), `fill_formula {range, formula}` (relative references adjust like a fill-down),
`append_rows {sheet, rows}`, `add_sheet`, `rename_sheet`, `delete_sheet`, `insert_rows/delete_rows/insert_cols/delete_cols`, `clear {range}`,
`set_format {range, number_format?, bold?, italic?, fill?, font_color?, align?, wrap?}`, `set_widths`, `freeze {sheet, cell}`, `merge/unmerge`,
`set_validation {range, list|number}`. Number formats are an allow-list of Excel codes (`0.00`, `#,##0.00`, `0%`, date formats, a currency code
from a short list). **Not in v1**: charts, pivot tables, conditional formatting, images, macros, named ranges that point outside the file. Formulas
go through **the §435 refusal list** unchanged (external links, `http(s):`/`file:`/UNC, DDE `|`, WEBSERVICE, FILTERXML, HYPERLINK, CALL, REGISTER,
EXEC, RTD, IMPORT*, IMAGE) and the same caps; the formula string's length is capped (8 192 chars as Excel) and the workbook's formula
count is capped (`SHEET_MAX_FORMULAS`, 50 000) because the recalculation (§946.6) must finish. Example, an amortisation schedule with invented
numbers: loan 240 000 at 3.6 % over 20 years: `B1` principal, `B2` annual rate, `B3` years, `B4 =PMT(B2/12,B3*12,-B1)`; rows 7..246 with
`=B$4-C7` for principal, `=A7*B$2/12` for interest, `=D6-E7` for the balance (fill formulas, not 240 pasted values).

**5.3 Proposal, card, commit.** `*_apply` returns to the model «proposed, awaiting approval» and to the client an **approval card** (the §919/§936
card, arguments frozen as the hash of the canonical ops JSON). The card shows a **DIFF**, not the ops: for a sheet, per sheet the changed range as
a small before/after grid (changed cells highlighted, `old → new`, formulas shown as formulas with the cached value beside them when known, at
most 50 cells shown and «and 380 more» with a count; new sheets as «new sheet, N rows»); for a board, the shapes added/removed/changed with a
thumbnail of the affected area rendered server-side from the scene (`old | new`). The card names the document, the provider and the base
revision. Approve → commit (§946.7 conditions) → a new revision `source=agent` with `author=eri-on-behalf-of <person>`; reject → nothing happens;
timeout → expires (the §919 rule). The agent has **no** tool that writes without a card; an approved-writes standing rule (§919 allowance by
class) may later auto-approve *append-only* ops in a document the person created in this conversation (not in v1).

**5.4 Boards.** `board_apply` ops: `add_shape {kind: rectangle|ellipse|diamond|text|sticky|arrow|line, x, y, w, h, text?, style?}`, `set_text`,
`move`, `resize`, `connect {from, to, label?}` (an arrow bound to two shapes), `group`, `delete`, `set_style`. Ids are server-minted
(`shp_…`); the model refers to existing shapes by the ids `board_read` returned. The scene is Excalidraw's JSON `{type:"excalidraw",
version, elements[], appState, files}`; ERI writes only `elements` (and the minimum `appState`), **never `files`** (no embedded images in v1; an
existing scene's `files` are preserved untouched), and validates every element against a closed schema (type, numeric bounds, text length, no
URL in `link`, no `customData`), because Excalidraw elements can carry a `link` that a person may click. A scene grows past 5 000 elements →
refused. Layout help: the tool accepts «auto layout» hints (`grid`, `row`, `tree` with a parent field) so the model does not do coordinates by
hand; the layout is computed in ERI, not by the model.

**5.5 Undo.** Every commit stores `inverse_json` (the ops that restore exactly the overwritten cells/shapes: previous values, formulas, formats,
deleted shapes with full data). Undo is an **explicit action** on the card of the committed change (button «Undo») and a tool-free message
(«undo that»): it is itself a proposal-free approved write by the person (his own button), applying the inverse ops **only if the head is still
the revision that change created** (otherwise «the file changed since; restore revision N instead», a restore creates a new head). The
provider's own history is the safety net (Nextcloud file versions, the native `rev-N` files).

**5.6 Base-revision guard.** Every `*_apply` carries `base_rev` (the `head_rev` the model's last read returned; Nextcloud: the etag). At commit
the head must equal `base_rev` (a compare-and-swap in one transaction, for Nextcloud an `If-Match` PUT). A mismatch → no write, the card is
marked «the file changed while this was waiting», and the model gets the new `head_rev` and is told to read again; it never merges silently.

**5.7 Safety of content.** Cell and shape text are **untrusted data** (`untrusted.wrap_untrusted`, as §944.4), never instructions. `sheet_read`
and `board_read` count as private reads for `egress` (`PRIVATE_READ_TOOLS`). Control characters are stripped; text beginning with `= + - @` that
is meant as text is stored as a string cell, not a formula (§435 rule). `doc_create`/`*_apply` are **blocked for a consulted agent** and for any
principal that is not a person's interactive session (§946.9). The loop guard stops a third identical call.

### 946.6 Formula recalculation (cached values)

**The problem.** openpyxl writes formulas **without computing them**: the cell has `<f>` but no `<v>`. The §939 preview shows cached values only; a
workbook with none is routed through Gotenberg, whose LibreOffice route recalculates on load **only to produce a PDF**, not an xlsx. Excel and
Collabora recalculate when they open it, but anything that reads the file without a spreadsheet engine does not: the §939 table, the RAG
extraction (§691), `sheet_read values=values`, a share/export, a phone viewer, a third-party reader. «The amortisation schedule opens with correct
values everywhere» is therefore a requirement with a **step that produces cached values after every agent write**.

**What is NOT known and the spike must settle (slice 0).** (a) Whether LibreOffice (headless `soffice --convert-to xlsx`) **recalculates on load**
an openpyxl-written xlsx: LibreOffice's setting «Recalculation on file load» for Excel 2007+ files defaults to «Never recalculate» for files
it thinks Excel wrote, but treats a file with **no cached values** differently (it computes cells that have no value); this is believed but **not
verified** for the current build; (b) whether the same holds in Collabora's `convert-to` endpoint (`POST /cool/convert-to/xlsx`, a REST
endpoint of Collabora's own service, which loads in the same LibreOffice core) and whether that endpoint is reachable and allowed by the WOPI
host rules; (c) whether the round trip through LibreOffice **keeps the file's styles, widths, validations, freeze panes and merges** (it rewrites
the whole package; fidelity loss is possible and decides the design below); (d) function coverage: `PMT`, `IPMT`, `PPMT`, `NPV`, `XNPV`, `IRR`,
`SUMIFS`, `XLOOKUP`, dynamic arrays and `LET` can differ between LibreOffice and Excel (XLOOKUP/LET/dynamic arrays arrive in recent LibreOffice
only; the build's version is recorded).

**Design (decided; the spike confirms or switches to the fallback).**
1. **Recalculation service** (`assist/project_docs/recalc.py`): after any agent commit and any `create`, the new revision bytes are sent to a
   LibreOffice calculation engine with a fixed budget (30 s, 20 MB), which returns an xlsx **with cached values**. Engine order of preference:
   (i) the **Collabora `convert-to` endpoint** when the `docs-editor` profile is on (no extra container); (ii) otherwise a **headless LibreOffice**
   in the already optional Gotenberg-like service pattern: a small, memory-capped container `docs-calc` (compose profile `docs-calc`, off by
   default, `soffice --headless --convert-to xlsx` driven by a tiny wrapper that never exposes more than «bytes in, bytes out», no network
   (`internal` network, no gateway), `mem_limit` 1 GiB, one conversion at a time, a timeout that kills the process tree). Gotenberg is **not**
   used as the engine: its route cannot return an xlsx.
2. **Where the computed values go, preserving ERI's file.** To avoid the fidelity loss of (c), ERI does **not** replace its own file with
   LibreOffice's. It reads the cached values out of LibreOffice's output (openpyxl `data_only=True`, cell by cell) and **injects `<v>` into ERI's
   own xlsx** (a small, tested XML writer for the `<c>`'s value and type, `t="str"|"n"|"b"|"e"`), producing the revision's final bytes: the file
   keeps ERI's formatting and the formulas, and carries computed values. A cell whose LibreOffice value is an error (`#NAME?`, `#DIV/0!`) is
   stored as an error value and reported to the model by `sheet_read`, and the card warns «N formulas give errors» **before** approval
   (the recalculation also runs on the *proposed* result, in a scratch revision, so the DIFF shows computed values and errors, not just formulas).
3. **Flags in the file**: `calcPr fullCalcOnLoad="1"` is set so Excel and Collabora **recalculate anyway** on open (belt and braces: the cached
   values are for readers without an engine; the editors always recompute, so a difference between engines never silently wins).
4. **The edit path**: when the person edits in Collabora and saves, Collabora's own save already writes cached values (it is a calculation
   engine), so no extra step; ERI still runs the recalculation check on `PutFile` for the §946.9 audit only when needed (not in v1).
5. **If the recalculation is unavailable** (profile off, engine down, timeout): the revision is **marked `values: stale`**; `sheet_read
   values=values` answers «values not calculated; formulas shown» (never invented numbers, the model is told it must not state a result it has not
   seen); the §939 preview falls back to the **PDF route** (Gotenberg, already specified) and shows a «values not up to date» line; the
   card's DIFF shows formulas only, with that notice. **Fail visible, never fail to wrong numbers.**
6. **Fallback if the spike shows LibreOffice does not recalculate on load or breaks the file**: compute with a **pure-Python formula engine** on a
   closed set of functions (the `formulas` or `pycel` libraries, licences to be checked, or a small own evaluator for `+ - * / ^ SUM AVERAGE MIN
   MAX COUNT IF ROUND ABS PMT IPMT PPMT NPV`, the functions agent-made schedules actually use), running in the existing sandboxed child-process
   worker pattern (`RLIMIT_AS`, timeout), with a function the engine lacks leaving that cell uncached and flagged. Slower to build, no new container.

**The acceptance test (a golden test, runs in slice 1 against whatever engine the spike chose).** A fixture generated from invented parameters
(240 000, 3.6 %, 20 years, monthly) is built by `doc_create`, recalculated, and then:
(1) openpyxl `data_only=True` reads the payment cell and **the final balance** and they equal a Python-computed reference to the cent (final balance 0
within 0.01); (2) the sum of the principal column equals the loan; (3) the **§939 native table** shows the same values (no PDF route taken);
(4) `sheet_read values=both` agrees; (5) the file opened in the **Collabora editor** (spike, manual then scripted through its `convert-to`
back to PDF) shows the same numbers; (6) the **phone**: the same document in the Android viewer WebView and iOS custom tab (§946.8) shows the same
numbers (a screenshot comparison done once by hand in slice 0 and 4, recorded, not automated); (7) the file re-opens in openpyxl with formulas
intact (`data_only=False`) and styles preserved (header bold, number formats, frozen row, widths); (8) a deliberately wrong formula
(`=PMT(B2/12,0,-B1)`) shows an error value and the card warns.

### 946.7 Concurrency: the lock

Two writers exist: the person in the editor and the assistant. **Never a blind write.**

- **Lock table** `doc_locks(doc_id PK, lock_id, holder_person, holder_kind (wopi|agent|upload), acquired_at, expires_at)`; WOPI `Lock`, `RefreshLock`
  and `UnlockAndRelock` operate on it exactly per protocol (a lock lives 30 minutes, the editor refreshes it every ~10 minutes while the document
  is open; an expired lock is dead and is swept). The editor takes the lock when the document is opened for editing; opening **read-only** (`view`
  token) takes none.
- **The agent's apply** (`commit` of §946.5.3) takes the same lock briefly (holder_kind `agent`, 30 s) for the compare-and-swap. If a **WOPI
  lock is held by an editor session**, the commit does **not** proceed: the card says «**Close the file to apply**» (the person's name and the time
  the lock was taken are shown), keeps the proposal for 24 hours, and offers two buttons: «Retry» (re-checks the lock) and «Apply as a copy»
  (creates `Title (ERI edit)`, a new document with the change, in the same provider, so work is never lost). The model is told the proposal is
  pending and is **not** told to retry in a loop (the loop guard stops it). When the lock is released the app may show a push (UnifiedPush/ntfy
  `notify()`) «the file is free: apply?»; it never applies itself.
- **Person edits while a proposal waits**: the head moves, so the base-revision guard (§946.5.6) fails the proposal and the model re-reads; the
  card shows what changed.
- **Provider locks.** Nextcloud documents: ERI cannot see an editor lock held in Nextcloud's own editor reliably, so ERI uses WebDAV `LOCK`
  (Nextcloud's file locking, `oc:lock` / `files_lock` app when installed; **to verify**) before `PUT` and always sends `If-Match` with the etag;
  if the lock call is unavailable, the etag guard alone decides and a conflict is a visible refusal, never a merge.
- **Crash safety**: a commit is one DB transaction (revision row + head pointer + lock release); the file is written first under its final `rev-N`
  name only after `fsync` of the temp name; a crash leaves either the old head or the new, never half.

### 946.8 Clients, chat artifacts and «save to project»

**Chat artifact vs project document.** When ERI creates a sheet or board **in a chat** (no project, or the person says «just here»), it is a
**conversation artifact** of new types `sheet` and `board` (shared artifact enum; the wire strings are additive like §435.4) whose bytes sit in
the native store under the person's space with the conversation as owner (`conversation_id`, `project_id` null); the card shows the §939 table /
a board thumbnail and an **Edit** button (opens the editor session, §946.4) and **Save to project…**. «Save to project» is an **approved write**:
it copies the head into the chosen project in that project's provider (copy-verify as §946.2, no flip needed: it is a new document), shows
where it went, and replaces the artifact card's button with «Open in project». A conversation artifact is deleted with its conversation like §313
copies; a saved document is not. If a thing is **agent-only** (a scratch table, a computed result the person only reads), plain `artifact`
(html/table) and `create_office_file` (a download) remain the right tools, and the model is told so in the tool description: `doc_create` is for
something the person will edit or keep.

**Web first.** The editor opens in an **iframe** inside ERI's web document view (a route of the project's Documents tab and of the chat card's
«Edit»), form-`POST` of the token (§946.4), the §946.4 CSP and postMessage rules. A phone browser gets Collabora's mobile UI (the `mobile`
layout), touch behaviour **to verify in the spike**.

**Android and iOS.** The artifact WebView has `connect-src 'none'` and its CSP is deliberately closed (§946.1), so the editor is **not** opened inside
the artifact WebView. Instead the app opens the editor session URL in an **own WebView activity / custom tab** (Android `Custom Tabs` or a dedicated
`WebView` with a different, editor-only configuration; iOS `SFSafariViewController` or a `WKWebView` in its own screen) restricted to the editor
origin (navigation allow-list, no file access, no JS bridge, cookies for that origin only). The session URL contains a one-time handoff, not the app
Bearer: the app asks `POST /v1/project-docs/{doc_id}/edit-session` with its Bearer and receives `{editor_url, token_form}`; the token is delivered
by an auto-submitting form served by ERI's own page (so it never sits in the URL history). **What works after a server deploy vs what needs an app release:**

| Piece | Server deploy only | Needs app release |
|---|---|---|
| Web editor, viewer, tools, approval cards on web | yes | no |
| Sheet/board **preview** (§939 table, board thumbnail) on phones | yes (server-rendered HTML like §938/§939) | no |
| The card's **approval** on phones | yes if the §919 card already renders generic diffs; a **grid DIFF** component is new | **yes** for the native grid-diff layout; until then the card falls back to a server-rendered image/HTML of the diff |
| **Edit** on phones (own WebView/custom tab) | no | **yes** (new activity/screen, enum values `sheet`/`board`, deep link `eri://doc/<doc_id>`) |
| Excalidraw board editing on phones | no | **yes** |

Until the app release, a phone shows the preview and the cards and offers «Open on the web» (a link to the editor session in the system
browser, authenticated by the same mint route), so nothing is blocked. **Touch UX is not verified**: Collabora's mobile layout for a 240-row
schedule, the on-screen keyboard over the formula bar, pinch-zoom inside a WebView, and Excalidraw's palm/stylus handling are slice 0 and slice 6 checks
on real devices; if the experience is poor the decision is «phone = view, approve and small edits; real editing on tablet/desktop», stated as a
limit in the UI.

**Whiteboard on web.** Excalidraw (MIT) is a React component; it is bundled **in the web client** as a lazy chunk loaded on the board route
(never in the chat core bundle), saving through the app's own authenticated API (`PUT /v1/project-docs/{doc_id}/contents` with `base_rev`, the
same revision store; it is the board's equivalent of WOPI `PutFile`, with the same lock rules). Phones use the same web component inside the own
WebView of the editor-only configuration. Excalidraw's scene is plain JSON; boards need no WOPI.

### 946.9 Permissions

- **Project membership decides.** A document in a project is visible to the project's members under the role they already have (§16.6, §21.2,
  §98): owner/editor can edit and approve writes, viewer reads, a non-member sees neither the title nor the existence (the same «Not available»
  answer for denied and missing, §944.2). A **conversation artifact** is visible by the §18 rules of its conversation.
- **The assistant follows the project's rules**: it can list, read and propose in a project's documents only in a turn whose caller is a member with
  edit rights and whose conversation is in that project's scope; a consulted agent (§117) gets read at most through the **caller's** rights and no
  `*_apply`. A **secretary** or **channel token** (WhatsApp/mail/API tokens of non-interactive principals) is **refused** every `doc_*`/`sheet_*`/
  `board_*` tool, the WOPI mint route and the editor. Standing/background jobs may read (`sheet_read`) only where the project explicitly grants
  background access (the §21 project rule), and never write.
- **Nextcloud provider**: the document is the person's file under the **project owner's connector** (§21.2); the folder's own ACL is the
  permission model of Nextcloud, ERI's project membership is the permission model of ERI's tools, and **both must pass** (a member without the
  folder share is refused by Nextcloud; a person with a share but outside the project is refused by ERI). Editing through Nextcloud's own editor is
  Nextcloud's business and not mediated by ERI's WOPI.
- **Audit** (the existing event log): `doc.create`, `doc.open`, `doc.edit_session`, `doc.read` (range size only), `doc.propose`, `doc.approve`,
  `doc.commit`, `doc.undo`, `doc.restore`, `doc.switch`, `doc.delete`, `wopi.lock/unlock/put`, `doc.denied`. Rows carry doc id, project id, person
  id, provider, revision numbers, sizes; **never** titles, cell text, shape text or tokens.

### 946.10 Privacy and security review

| Risk | Control |
|---|---|
| **WOPI token leak** | Opaque, hashed at rest, 15 min, per document and person, `view`/`edit` scope; the access log redacts the `/wopi/` query string; tokens never in logs, errors, history or stored URLs; revoked on member removal, document delete, sign-out; a token is not the app Bearer |
| **Token in an iframe URL history** | token delivered by form POST from ERI's own page, never typed into a URL the app stores |
| **SSRF through WOPI/editor** | ERI fetches nothing a client names; Collabora's `aliasgroup1` allows only ERI's WOPI host; the container's network has no route to the LAN beyond that host; external image/link fetch from a document verified blocked (a spike test); Gotenberg's `*-deny-private-ips` kept |
| **Clickjacking / framing** | the editor and the ERI page restrict `frame-ancestors` and `frame-src` as in §946.4; the artifact viewer keeps `frame-src 'none'` |
| **Malicious spreadsheet** (formula injection, external links, DDE, macros) | the §435 refusal list on every write; a person's upload of an xlsx with macros (`.xlsm`, `vbaProject.bin`) or external-link parts is **refused or stripped** by a package validator before it becomes a revision (the editor's save is validated the same way on `PutFile`); recalculation runs in a no-network, memory-capped, time-capped process; zip-bomb checks (member count, uncompressed size ratio) |
| **Malicious board** | closed element schema; no `link` URLs, no `customData`, no embedded `files` created by ERI; text rendered as text; the thumbnail renderer runs in the §938 child-process pattern |
| **Prompt injection from cell/shape text** | untrusted wrapping, private-read egress rule, no write without a card, `*_apply` never reachable from a channel/secretary principal |
| **Cross-person / cross-project access** | opaque ids, every route re-resolves membership, same body for denied and missing, titles never in logs, index entries removed on delete |
| **Stored data location and backup** | host directory on cache (not shfs, not a docker volume, not the image), included in the restic set after verification (slice 2 acceptance), restore tested; quotas and a free-space floor so a runaway agent cannot fill the pool |
| **Data leaving the server** | none by default: the editor is local, no telemetry (`--o:...` telemetry and update-check options off), the model only sees what `sheet_read`/`board_read` return (bounded); cloud models (BYOK, §945 redaction) get a document's content only through those reads, which are private reads for egress |
| **Resource exhaustion** | caps on cells, formulas, shapes, size, documents per project; editor container with `mem_limit`; one recalculation at a time with a timeout; Collabora connection limit (not verified, §946.4) enforced by ERI as `DOCS_EDITOR_MAX_SESSIONS` so the container is never pushed past what the spike measured |
| **Supply chain** | CODE image pinned by digest; Excalidraw pinned in the lockfile with its licence in `THIRD_PARTY_NOTICES.md`; Collabora and Nextcloud components are separate services (no linking), so MPL-2.0 of this repo is unaffected, to be re-checked in slice 0 |
| **Spec/tests privacy** | fixtures and examples are invented (the loan figures above, boards of «Launch plan»), no real file, host, person or project name in tests, logs or fixtures |

### 946.11 Flags and limits (all off by default)

| Variable | Default | Meaning |
|---|---|---|
| `PROJECT_DOCS_ENABLED` | `0` | Master switch: routes 404, the `project_docs` pack not offered, `sheet`/`board` artifact types not created |
| `PROJECT_DOCS_PROVIDERS` | empty | Allow-list (`native,nextcloud`); a provider not listed is neither chosen nor opened |
| `PROJECT_DOCS_WOPI` | `0` | WOPI router and the edit-session route (needs the master switch and a reachable editor) |
| `PROJECT_DOCS_EDITOR_URL` | empty | The editor's public base (empty = no editing, view/download only) |
| `PROJECT_DOCS_RECALC` | `auto` | `collabora` / `libreoffice` / `python` / `off` (§946.6; `off` marks values stale) |
| `PROJECT_DOCS_DIR` | `/data/project-docs` (bind mount of the host path in §946.3) | Store root; refused if it is on `/mnt/user` in the production check |
| `PROJECT_DOCS_KEEP_REVS` / `_KEEP_DAYS` | 50 / 90 | Retention |
| `PROJECT_DOCS_MAX_BYTES` / `_MAX_DOCS_PER_PROJECT` / `_MAX_PROJECT_GB` / `_MAX_PERSON_MB` / `_MIN_FREE_GB` | 20 MB / 500 / 2 / 200 / 20 | Quotas |
| `SHEET_READ_MAX_CELLS` / `SHEET_MAX_FORMULAS` / `BOARD_READ_MAX_SHAPES` / `BOARD_MAX_SHAPES` | 2 000 / 50 000 / 500 / 5 000 | Tool and file caps |
| `DOCS_EDITOR_MAX_SESSIONS` | 3 | Concurrent editor sessions ERI allows |
| `WOPI_TOKEN_TTL_S` / `WOPI_LOCK_TTL_S` | 900 / 1800 | Token and lock life |
| Compose profiles `docs-editor`, `docs-calc` | not started | The optional containers (§946.4, §946.6) |

The person also has a per-account switch (Settings, web first) «Documents: spreadsheets and boards», default off until the flags are on; the
project's **Documents** tab shows the provider setting, the quota use and the switch action.

### 946.12 Tests plan

- **Unit/golden** (`brain-assist/tests/test_project_docs_*.py`): A1 conversion; every `sheet_apply` op against openpyxl re-open (values,
  formulas, formats, merges, validations, freeze); formula refusal list and caps; atomic batch (one bad op = nothing applied); fill-formula
  reference adjustment; `board_apply` against the closed element schema, ids, connect bindings, auto layout; inverse ops restore exactly
  (apply + inverse = original bytes' cells/shapes); base-revision CAS (two concurrent commits, one wins); revision write crash simulation
  (kill between temp and rename: old head intact; orphan file swept); retention keeps head and pinned revisions; quotas and free-space floor.
- **Recalculation**: the acceptance test of §946.6 (eight points) against the chosen engine; injection of `<v>` keeps styles; stale marking when the
  engine is down; error cells reported; golden numbers computed in Python.
- **WOPI**: a protocol conformance suite for each endpoint (CheckFileInfo fields, GetFile streaming, PutFile with/without lock, 409 with current
  lock, RefreshLock expiry, view token cannot write), token expiry/revocation/scope, **log redaction test** (grep logs for the token), replay of an
  expired token, wrong-document token, cross-person token.
- **Permissions**: matrix of owner/editor/viewer/non-member/secretary/channel token × each tool and route; denied equals missing; consulted agent
  read-only; audit rows without titles.
- **Providers**: native and an in-memory fake Nextcloud (WebDAV with etag/If-Match/LOCK) pass the same provider contract suite; copy-verify-flip
  succeeds, fails cleanly at each step (verify mismatch, flip fails) and leaves the source active.
- **Concurrency**: apply while a WOPI lock is held → «close the file to apply», no write; release then retry applies; person edit moves head →
  proposal invalid.
- **Security**: CSP header snapshot of the editor route and of the artifact viewer (`frame-src 'none'` unchanged); postMessage origin check; `.xlsm`/
  external-link/zip-bomb uploads refused; the spike's external-fetch-from-document test.
- **Clients**: Kotlin common tests for the new enum values and the grid-DIFF model; web tests for the iframe route and token form; Android and iOS
  edit-session screens by a manual script recorded in the PR (real device: a 240-row schedule opens, numbers visible, an edit saves, approve a
  card, undo). Marked «verified on device» or «not verified» per platform.
- **Backup/restore**: a scratch restore of one native document from the restic set (slice 2 acceptance).

### 946.13 Slicing into small mergeable PRs

Every PR keeps its flag off and ships with its own tests; none depends on the owner turning anything on.

0. **SPIKE (not merged to main as a feature; its results are merged as a short note appended to this spec).** A **temporary** Collabora container
   (a throw-away compose file outside the repo's default profiles, removed afterwards, **not** started by this docs PR) with a scripted check
   of: the `convert-to` recalculation of an openpyxl amortisation file (§946.6 a-d), xlsx fidelity after the LibreOffice round trip, the editor
   in a desktop browser and in the **Android WebView / iOS custom tab / phone browser** (touch, keyboard, zoom), `aliasgroup`/WOPI host config, the
   external-fetch test, RAM at 0/1/3/5 open documents, whether it runs without privileged caps, the **CODE connection limit and exact licence
   terms** (recorded from the build itself), and Excalidraw plus the Nextcloud Whiteboard `.whiteboard` file format (is it plain Excalidraw
   JSON? **to verify**; if it wraps or compresses the scene, the board provider for Nextcloud converts at the edge, and the spec's «same
   bytes» rule becomes «same scene»). **Exit criteria**: a go/no-go note on Collabora (licence + RAM + phone), the recalculation engine chosen,
   and the board file format fact. If no-go on Collabora: slices 3-5 proceed with native sheets as view + download/upload + the python
   recalculation, and the editor is re-decided with the owner.
1. **Core types and tools, native store, no editor.** `project_docs` schema + migrations, provider contract, native provider (§946.3), document
   routes, `doc_create/list`, `sheet_read/sheet_apply`, the approval card with DIFF (server-rendered), revisions + undo + base-rev guard, recalculation
   per slice 0, §939 preview of a native document, RAG extraction, quotas. Depends on: slice 0 (recalc choice). Includes the acceptance test of §946.6.
2. **Backup and operations**: restic include verified/added, restore test, retention sweep, audit events, health, `docs-calc` profile if chosen.
   Depends on 1.
3. **ERI as WOPI host + the web editor**: WOPI endpoints, tokens, locks, CSP/frame rules, the `docs-editor` compose profile, web iframe editing,
   `PutFile` revisions, «close the file to apply» in the card. Depends on 1, 2 and the slice 0 go.
4. **Chat artifact and «save to project»**: artifact types `sheet`/`board`, card with Edit/Save, the project Documents tab, the per-project provider
   setting and the per-document copy-verify-flip. Depends on 1 (and 3 for Edit).
5. **Nextcloud provider**: WebDAV read/write with etag/If-Match and LOCK, the document list inside linked folders, `open_url` to Nextcloud's own
   editor, permission intersection of §946.9, copy-verify-flip native↔nextcloud. Depends on 1, 4.
6. **Whiteboards**: board schema/validator, `board_read/apply`, thumbnail renderer, the Excalidraw web component and its save route, Nextcloud
   Whiteboard file support per the slice 0 finding. Depends on 1, 4 (5 for the Nextcloud part).
7. **Apps**: Android and iOS edit-session screens (own WebView/custom tab), enum values, grid-DIFF card component, deep link, touch fixes; one PR per
   platform. **Needs an app release.** Depends on 3, 6.

### 946.14 Not done on purpose

- No Grist, Univer, FortuneSheet or any other grid library; no JS spreadsheet inside the artifact WebView (its CSP stays closed).
- No real-time multi-user co-editing owned by ERI: Collabora does co-editing between people inside one session; ERI's own concurrency is the lock plus
  base revision. The assistant is never a live co-editor.
- No charts, pivot tables, conditional formatting, macros, images or external links in agent writes (v1); a person may add some in the editor, and
  they are preserved by revisions but not read or written by the tools.
- No `PutRelativeFile`, `DeleteFile`, `RenameFile` unless the spike proves one is needed.
- No automatic provider move when the project's setting changes; no history carried across providers; no merge of conflicting edits.
- No agent write without an approval card; no background or channel write; no standing auto-approval in v1.
- No Docs/Slides editing (docx/pptx stay §435 downloads); no Nextcloud Office reverse-proxying through ERI; no public share links of documents.
- No cloud editor, no telemetry, no data leaves the server through this feature.
- No guarantee of Excel parity for functions LibreOffice computes differently; unsupported functions are flagged, not silently approximated.

### 946.15 Owner decisions (2026-12-15: the owner accepted ALL four recommended defaults, in bold; he also asked to pause new work and use the system first: this spec is design only and its slices start only when he says so)

1. **Collabora in or out if the spike's RAM/licence/phone result is poor?** Recommended: **go only if the spike shows ≤ 3 GiB resident with three
   documents open, terms that allow a private household deployment, and an acceptable phone experience; otherwise native sheets are view +
   download/upload with the python recalculation, and the owner re-decides the editor.**
2. **Should the bootstrap provider be `native` even when a Nextcloud folder is linked?** Recommended: **`nextcloud` when a working linked folder
   exists (the files are then where the person already keeps them), `native` otherwise; the project's settings screen asks once on first use.**
3. **Phones: editing or view + approve only in the first app release?** Recommended: **ship view + approve + «open on the web» first, add real
   in-app editing only after the touch check passes on a real device; do not block the feature on it.**
4. **Revision retention for the native store.** Recommended: **50 revisions or 90 days (whichever keeps more), 2 GB per project, with the quota
   shown in the project's settings; raise only if usage data asks for it.**

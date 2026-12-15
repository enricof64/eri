## 944. Open any file in ERI by reference: a viewer in the chat that reads the source directly (2026-12-15, branch `docs/reference-viewer-spec`)

**Design only, nothing implemented.** Giant PDFs and other files live in Nextcloud, Paperless or another document source. Today the
only way to talk about one in a chat is to download it and attach it again (§13 «Share with ERI», §313 stored copy): minutes of transfer,
a 25 MB copy cap (§313), 5 files and 50 MB per turn (§13.1), and a second copy of a document that already has an owner. The person wants
(a) to **open** such a file inside ERI Chat (Android, iOS, web) without anything being uploaded or re-attached, (b) ERI to **answer about
it by reference**, and (c) to **open any file in ERI Chat from anywhere** through the operating system's share sheet / «Open with».
All flags are off by default (§944.8). Slices in §944.10.

### 944.1 Findings on `origin/main` (2026-12-15) this builds on

- **Connectors with the person's own credentials**: `assist/docstores.py` (`paperless_conf()`, `nextcloud_conf(user_id)`, `_dav`, `_pl`;
  Nextcloud WebDAV with the person's account, `NEXTCLOUD_FALLBACK_ROOTS` for shared accounts §21.2). Ingestion connectors in
  `packages/brain_core/connectors/{nextcloud,paperless,gdrive,…}.py`.
- **Already indexed**: Paperless and Nextcloud files are chunked into `eri_rag` with `page_start`/`page_end` for PDFs (§156) and OCR through
  `ocr-proxy` for scans (`OCR_PROXY_URL`, `attach_ocr.py`). A file the ingestion has seen needs no new extraction to be searched.
- **Attachments**: bytes in memory for `ATTACH_TTL_S`, text cut by `FILE_TEXT_CHARS` with an explicit «cut» mark (§81), stored copy
  ≤ 25 MB (§313), signed one-call link `POST /v1/history/attachments/{id}/link` (§665), thumbnails (§666).
- **Preview**: pypdfium2 in a child process, `RLIMIT_AS`, timeout, result cache (§938); office to PDF through Gotenberg, native sheet
  table (§939). §938 renders **every page inline** because the viewer WebView cannot fetch its own images; that is the limit this spec removes.
- **Gate**: `assist/attachment_gate.py` (quarantine, clamd, sandbox; fails closed; `av_only` = scanned, not opened). Today only inbound
  mail and WhatsApp media go through it (§844); `docs/design/2026-12-06-mail-attachment-sandbox.md`.
- **Share**: Android `ShareActivity` in `androidApp` and in `app-chat` (`ACTION_SEND`/`SEND_MULTIPLE`); iOS `apps/brain-ios/ShareExtension`
  (`ShareViewController.swift`, one `Info-<app>.plist` per app, including chat).
- **Egress rule**: after a private read an interactive turn may not fetch an arbitrary URL (`egress.PRIVATE_READ_TOOLS`). A reference read is a
  private read.
- **Giant-PDF constraint (measured in this project)**: a 300-page PDF in a container with `mem_limit` 768 MB passes only when the file is
  streamed and paged; loading it whole is what kills the container. Every path below pages: no step may hold a whole large file in memory.

### 944.2 The reference model

A **FileRef** is a small record stored in the conversation (history row of the message, `refs` array next to `attachments`). **Never the bytes.**

```
FileRef {
  ref_id    32 hex, opaque, minted by the server (the only handle clients and model ever see)
  source    nextcloud | paperless | gdrive | <registered source kind>   (enum in code, §944.8 allow-list)
  connection  the id of the person's connection row (not a URL, not a credential)
  locator   nextcloud: normalised path ("/Work/Report.pdf", §21.1 rules) + fileid when known
            paperless: document id
            gdrive:    file id
  etag      the source's version tag at the time of the reference (Nextcloud etag, Paperless `modified`+checksum, Drive md5/revision)
  mime, size, title   as the source reported them; display only, never trusted for a decision
  added_by, added_at  the person and time
}
```

Rules:

1. **Minted only by the server, after an authorised stat.** A client never sends a `FileRef`; it sends «this source, this locator» to
   `POST /v1/refs` and the server stats the file with the person's own connector, then stores the row (`refs` table: `ref_id`, `owner`,
   `connection`, `locator`, `etag`, `mime`, `size`, `title`, `created_at`; unique per `(owner, connection, locator)`; ≤ 200 per owner;
   rows die with their conversation like §313 copies, plus an orphan sweep).
2. **Permission = the person's own connector credentials, checked at every open and every read**, not at mint time. A ref is a pointer, not a
   grant: it carries no authority. A shared conversation (§16.6) shows the ref's title and kind to members, but each member's open
   uses **their own** connection; if they have none or the source says 403/404 they see «Not available to you» (the same line for denied
   and missing, so existence is not leaked), and the title is hidden when the stat fails for them (`title` is shown only after an authorised
   stat by the viewer).
3. **Moved or changed files.** `etag` mismatch at open: the viewer shows the current file with a one-line «changed since you shared it
   (date)» note and the answers cite the etag they read (§944.4). A deleted or moved file (Nextcloud fileid lookup is tried first, then the
   path) is «no longer available», never an error screen.
4. **No bytes, no thumbnails at rest.** Page images and text extracts are cached only in memory, keyed by `(ref_id, etag, page, width)`,
   bounded LRU (reuse the §938 cache policy), dropped on restart. The history keeps title, kind, size, never content.

### 944.3 The viewer

**Decision: the server is a streaming proxy; the clients never talk to the source and never hold a source credential.**
Justification:

| Option | Verdict |
|---|---|
| Phone connects directly to Nextcloud/Paperless with the person's token injected in the WebView or URL | **Rejected.** A long-lived source credential would live on the phone and in a URL (history, logs, referrers, crash reports); the WebView policy (§938: token never enters the WebView, `connect-src 'none'`) exists to forbid exactly this; Paperless tokens are full-power API tokens; and it requires the phone to reach every source (Tailscale may be off). |
| A short-lived signed URL **to the source** | Rejected: the sources do not issue per-file, short-lived, read-only URLs in a uniform way (Nextcloud shares are public links, which would be created on the person's behalf: a new exposure). |
| **Server streams from the source, with Range**, authorised by the app's own Bearer session (§666 pattern); a short-lived signed URL **to the server** only where a system app must open the file (§665 pattern) | **Chosen.** |

The phone already trusts and reaches the ERI server (the VPN/Tailscale the person uses is for that hop); the server is the one place that
reaches the sources, already does so with the person's connector credentials and already has the host allow-list below. The owner's
«connects directly» is satisfied in the sense that matters (no upload, no re-attach, no copy at rest, the source is the single source of
truth); a literal phone-to-source socket is **not done on purpose** (§944.12) for the credential reasons above.

**Endpoints** (under `/v1/refs`, Bearer or the dashboard proxy; all resolve the connection of the **caller**):

| Method and path | |
|---|---|
| `POST /v1/refs` `{source, connection?, locator}` | stat and mint; `{ref_id, title, mime, size, etag, kind, pages?}` |
| `GET /v1/refs/{ref_id}` | metadata after an authorised stat (`available: true/false`, the same for denied and missing) |
| `GET /v1/refs/{ref_id}/content` | streams the original with `Range` (206), `ETag`, `Content-Disposition: inline` only for the safe kinds below, `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`; used by system viewers through the link and by «Save/Share» |
| `GET /v1/refs/{ref_id}/pages/{n}?w=` | one rendered page (JPEG), from §938's `pdf_raster_worker` on a **page range of the streamed file**, never the whole file in memory; `kind=pdf` and office-converted |
| `GET /v1/refs/{ref_id}/text?from=&to=` | extracted text of a page range or line range (the viewer's search box and the agent tool of §944.4 share it) |
| `POST /v1/refs/{ref_id}/link` | `{url, expires_at}`: a signed link to `/content`, TTL `REF_LINK_TTL_S` (default 60), single ref, single person, HMAC over `ref_id|owner|exp|nonce`, one use where the proxy can enforce it (best effort, in memory); **never contains a source credential or the source URL** |

**Streaming and giant files.** The proxy copies `Range` to the source (`Range` is supported by Nextcloud WebDAV and Paperless
`/api/documents/{id}/download/`; if the source ignores it the proxy answers 200 and the page route below falls back to spooling to a
bounded temp file `REF_SPOOL_MAX_MB`, default 400, mode 0600, deleted at close; over the cap: «too large to preview», the file stays
openable through the system link). Bodies are streamed in chunks (64 KiB), never `await response.read()`. PDF pages: PDFium opens a file
object and reads the xref + the pages asked for (random access over the spool or Range reads), so a 300-page document costs what its
requested pages cost; the 768 MB container test is the acceptance bar (§944.9).

**Rendering per client** (no new WebView surface):

- **Web**: a viewer pane in the chat; PDF pages are `<img>`s loaded lazily (IntersectionObserver) from `/pages/{n}` with the session
  cookie/Bearer, a page counter, jump-to-page, zoom; text/sheet/image kinds as §939. No third-party script, no `pdf.js` needed.
- **Android / iOS** (shared KMP code, §666 pattern): a full-screen viewer made of native image composables; pages are fetched with the
  app's HTTP client and Bearer (no URL to leak), decoded with the platform decoder, in a per-viewer in-memory LRU, **no WebView, nothing
  written to disk**; pinch/zoom and page jump as §666. Office, sheets and text reuse the §939 HTML in the existing artifact WebView
  (`ArtifactWebViewPolicy` unchanged), fetched by the app and passed as a string. «Open in another app» uses `/link` (§665).
- Page images are rasterised **on demand**, which is what §938 could not do inside a WebView; §938/§939 stay for artifacts the model
  produces.

**CSP and policy.** The route responses carry `Content-Security-Policy: default-src 'none'; img-src 'self'`, `Content-Disposition:
attachment` for every kind not in {pdf, image jpeg/png/webp/gif, text} (HTML, SVG, XML, anything executable is never served inline:
same rule as §867), `nosniff`, no CORS. Hosts: the only outbound hosts are those of the person's **connected sources** (§944.7).

### 944.4 How ERI reads a referenced file

The model never receives the bytes and never a source URL. It gets the ref **as a line in the prompt** (title, kind, size, pages,
`ref_id`, etag short) and tools that take `ref_id`:

| Tool | Does | Limits |
|---|---|---|
| `ref_info` | stat, page count, outline/headings when cheap | cached stat |
| `ref_search` | search **inside the ref** in order of cost: (1) the RAG index if the document is indexed with a matching `content_hash`/etag (Paperless always; Nextcloud files in an indexed folder) through `eri-rag-api` with a `source+doc_id` filter, page numbers from §156; (2) on-demand text extraction of a bounded range | `REF_SEARCH_MAX_HITS` 8 |
| `ref_read` | text of a **page range** or line range, from the text layer; scanned pages through `ocr-proxy` (`attach_ocr` path) | `REF_READ_MAX_PAGES` 20 per call, `REF_READ_MAX_CHARS` 24 000 per call (the §81 file budget, windowed), `REF_TURN_MAX_PAGES` 120 per turn, `REF_OCR_MAX_PAGES` 20 per call (OCR is ~300 pages/hour on CPU, §OCR notes) |
| `ref_view` | one page as an image for the vision model (charts, tables, handwriting), 1 page per call, ≤ 896 px as §666 | 4 per turn |

**Which path.** Indexed and fresh (etag matches the index) → RAG first, cheap, with citations the app already opens at the page (§156).
Not indexed, changed since indexing, or the question needs a specific range («read pages 40-55», «summarise chapter 3») → on-demand
`ref_read`. A file of unknown extent is never read «whole»: the model must name a range or search first. An agent consult (§117) uses the
same tools and the caller's connection, never a different person's.

**The honesty line.** Every `ref_*` result begins with a machine-written header the model cannot omit and the UI shows under the answer
as «What ERI read»: `[read: <title>, pages 12–31 of 412, text layer (pages 20, 22 OCR), etag a1b2, 18 400 chars; not read: the rest]`.
RAG answers say «from the index, passages on pages 7, 88, 201 (indexed 2026-12-02)». Same rule as §81 for cut files: the model is
told it saw only that, must not say it read the whole file, and must not infer content of unread pages. The header is added by the tool,
not by the model, and is stored with the turn so the history shows what was read.

**Treatment of content.** Extracted text is wrapped as untrusted data with provenance (`untrusted.wrap_untrusted`), as mail attachments
are; a document cannot give the agent instructions. A `ref_*` read counts as a private read for `egress` (§944.7).

### 944.5 Share sheet and «Open with» (open any file from anywhere)

A shared item is one of: (1) a **content/file URI from a source app that is itself a source** (Nextcloud app, Paperless app, Drive): a
reference is possible; (2) any other local file/URI: an **upload** as today; (3) a plain `https://` link to a connected source's web UI:
parsed to a ref; any other link: URL text as today.

Decision procedure, in the server (`POST /v1/refs/resolve {uri|url|name+hint}`), so all platforms behave the same:

1. A URL whose host is exactly a connected source host (§944.7) and whose path parses to a file (`/f/<fileid>`, `/index.php/f/<id>`,
   `/documents/<id>/details`, `/s/…` is NOT accepted: a public share link is not the person's own authority) → **reference**.
2. A file whose size exceeds the upload cap (§13.1: 50 MB, §313: 25 MB stored) or that the person marks «keep where it is» → if it came from
   a source app, reference; if it is local and too large: the existing too-large error, with no silent partial upload.
3. Anything else local → upload (§13 path) after the usual caps; the chat gets the §313 stored copy.
4. When both are possible (a small local copy of a source file), the picker shows two lines: «Open from Nextcloud (not uploaded)» and
   «Attach a copy», default **reference**.

Android: the existing `ShareActivity` (both `androidApp` and `app-chat`) already receives `ACTION_SEND/SEND_MULTIPLE`; it gains
`ACTION_VIEW` filters (`application/pdf`, office, text, image; `content://` and `https://` of the person's source hosts only) and the
resolve step above; the intent never lets the app read a URI it was not granted (`FLAG_GRANT_READ_URI_PERMISSION` is used, copied
into a stream, never persisted beyond the upload). iOS: `ShareViewController.swift` (one extension target, `Info-chat.plist` activation
rules) adds `public.url` and `com.adobe.pdf` types; the extension resolves via the app-group Bearer already used for shares and **does
not** open the file's bytes when it is a reference; «Open in…» from Files adds a `CFBundleDocumentTypes` entry for PDF/office/text in the
chat app. Desktop (Tauri/Electron shell if any) and web: drag-and-drop of a file = upload; paste of a source URL = resolve; a PWA share
target (`manifest.json` `share_target`) mirrors Android for the web app. Opening a ref from a notification or a deep link
`eri://ref/<ref_id>` goes straight to the viewer and re-checks permission.

### 944.6 Antivirus and the attachment gate

- A **reference** skips the upload and so the upload-time checks; it does **not** skip scanning when ERI itself fetches bytes for reading. Any
  path that makes the server read content for the model (`ref_read` text/OCR, `ref_view`, the page rasteriser) first obtains a gate
  verdict for `(source, locator, etag)`: `attachment-gate` with `channel=ref`, `trust=owner_source`, `mode=av_only` is enough for
  files the person's own source holds (scanned and clean, then ERI may open them); a `blocked/rejected` verdict makes the ref
  «not readable (security check)» for the model and viewer's inline modes, while «open in another app» stays available only for
  `clean`/`unscanned-by-policy` files per the operator's choice (`REF_GATE_MODE`).
- Verdicts are cached by `(owner, connection, locator, etag)`, so a 300-page PDF is scanned once, streamed to clamd without holding
  it in memory (the gate's existing quarantine path; the proxy's `Range` streaming must not be used for the scan, which reads the whole file once).
- **Gate off or down: fail closed for the model** (`ATTACH_GATE_URL` empty means `enabled()` False: refs are viewable but `ref_read`,
  `ref_view` and the rasteriser are disabled with a line saying why), exactly the rule of `attachment_gate.py`. Never fall back to
  reading unscanned bytes.
- The gate is told nothing about the person beyond the owner id it already takes.

### 944.7 Privacy and security review

| Risk | Control |
|---|---|
| **SSRF through a crafted locator/URL** | The client never supplies a URL to fetch. `locator` is a path/id interpreted **only** against the base URL stored in the person's connection row. `POST /v1/refs/resolve` parses a pasted URL, requires scheme `https` (or `http` only for RFC 1918/Tailscale hosts already in the connection), the host must equal the connection's host (exact, case-folded, no wildcard, no userinfo, no non-default port unless the connection has it), the path must match a known file pattern, and **the fetch uses the connection's base URL plus the extracted id/path**, never the pasted URL. |
| **Host allow-list** | Outbound only to hosts of rows in the person's own connections (`docstores`, §21.2 fallback roots included). A resolved IP check (no loopback, link-local, metadata `169.254.0.0/16`, other connections' internal-only services unless that is the connection itself) at connect time against DNS rebinding: resolve once, connect to that IP with the Host header kept. |
| **Redirects** | `follow_redirects=False`. The only redirect the proxy honours is a same-host relative one (Nextcloud trailing-slash, Paperless `/api/…/download` to the same host), re-checked against the same rules, max 2 hops, never with the `Authorization` header sent to a different host. |
| **Token handling** | Source credentials stay in the connection store and in the proxy's request only. Clients hold the app Bearer (as §666). The signed `/link` is short-lived (60 s), bound to person + ref, carries no credential, is a capability that is **never logged** (the access log strips the query; `link` and `sig` are redacted by the same filter that protects §665 links), never stored, never put in the history. |
| **Logs and audit** | Logs: ref_id, source kind, byte count, status; never title, path, file text or URL (titles can carry names). An **audit row** per `mint`, `open`, `read` (pages), `link`, `denied` in the existing event log (`events.py`), visible to the person in Settings: «ERI opened "<title>" pages 12-31 at <time>». |
| **Cross-person leak** | No ref lookup by title; `ref_id` is random 128 bit; every route re-resolves the caller's connection; denied and missing return the same body; the history shows a shared ref's title only after the viewer's own authorised stat. A shared account's ref (family) uses the project/account connection rules of §21.2, never an inferred one. |
| **Hostile files** | PDFium in the §938 child process (`RLIMIT_AS`, timeout, no JS, no forms); office via Gotenberg (§939); sizes from a streamed count, not from `Content-Length`; page and time ceilings per request; decompression/«zip bomb» ceilings for office/zip (`REF_MAX_UNPACKED_MB`). |
| **Prompt injection from the document** | Untrusted wrapping (§944.4), `ref_*` counted as private reads for `egress`, no write tool is reachable from a read of a ref without the usual approval (§approvals). |
| **Privacy of the owner's data in the spec/tests** | Fixtures are synthetic PDFs (Pillow/reportlab); no real document, host or name in tests or logs. |
| **Tailscale** | The phone needs to reach the ERI server only. Source reachability is the server's problem; the viewer shows «source unreachable» (distinct from «not available to you») and retries, never falling back to a public path. |

### 944.8 Flags and limits (all off by default)

| Variable | Default | Meaning |
|---|---|---|
| `FILE_REFS_ENABLED` | `0` | Master switch: routes 404, tools not offered, share flows keep today's upload behaviour. |
| `FILE_REFS_SOURCES` | empty | Allow-list of source kinds (`nextcloud,paperless`); a kind not listed is neither minted nor opened. |
| `FILE_REF_TOOLS` | `0` | Offers `ref_info/search/read/view` to the model (needs the master switch and the gate, §944.6). |
| `REF_GATE_MODE` | `required` | `required` / `av_only` / `off` (off only for tests; refused in production config check). |
| `REF_LINK_TTL_S` | 60 | Signed link life. |
| `REF_SPOOL_MAX_MB` | 400 | Spool ceiling for sources that ignore `Range`. |
| `REF_READ_MAX_PAGES` / `_CHARS` / `REF_TURN_MAX_PAGES` / `REF_OCR_MAX_PAGES` | 20 / 24000 / 120 / 20 | §944.4. |
| `REF_MAX_PER_OWNER` | 200 | Rows per person. |

The person also has a per-account switch (Settings, web first, §eri-impostazioni-web-first) «Open files by reference» (default off until the
operator flag is on) and per-connection «ERI may read» (read/view only vs also read by the agent): a connection can be viewable but not
readable by the model. Off means the same bytes, routes and prompts as today.

### 944.9 Tests plan

Server (`brain-assist/tests/test_file_refs.py` and friends, synthetic fixtures, Nextcloud and Paperless as `httpx.MockTransport`):
mint with authorised stat and with 403/404 (same answer); permission re-checked at open; another member of a shared chat with and
without a connection; etag change; `Range` pass-through (206 bounds) and a source that ignores `Range` (spool, cap); streaming
never reads the whole body (a 600 MB fake stream with a memory ceiling assertion); a 300-page PDF rendered page 250 in a process
with `RLIMIT_AS` ~768 MB; SSRF matrix (userinfo `@`, decimal/octal IPs, IPv6 literals, `http` downgrade, other host, path traversal,
`file://`, rebinding second resolution, redirect to another host with and without `Authorization`); signed link expiry, tamper, reuse,
other user; logs contain no title/path/URL (caplog); honesty header present and accurate for pages read, OCR pages, and RAG answers;
gate required: blocked, rejected, down and off = no read; egress treats `ref_*` as a private read; flags off = routes 404 and no tool
in the schema, byte-identical prompt. Clients: KMP unit tests for the viewer state machine (pages, jump, failed page, expired session),
share resolver parsing; Android intent-filter tests; iOS extension plist and the klib compile. A device pass listed explicitly as **not
verified by machine**: pinch/zoom feel, memory with a 300-page document on a phone, share sheet from the real Nextcloud and Paperless apps,
VoiceOver/TalkBack.

### 944.10 Slices (small PRs, each flag-off and mergeable alone)

1. **Server core**: `refs` table + `POST /v1/refs`, `GET /v1/refs/{id}`, audit rows, SSRF/host rules, per-connection stat for Nextcloud and Paperless, tests. No clients.
2. **Streaming proxy + pages/text**: `/content` with Range, `/link`, `/pages/{n}`, `/text`, spool, page-range rasteriser, gate hook (depends on 1).
3. **Web viewer** (lazy pages, jump, zoom, §939 kinds) and the «Add a file from a source» picker reusing the §21.3 folder picker (depends on 2).
4. **Agent tools + honesty line**: `ref_info/search/read/view`, RAG-first path, OCR path, egress rules, «What ERI read» in history and UI (depends on 2; the UI line on 3).
5. **Android viewer** (KMP shared + Android screens) (depends on 2; shares code with 6).
6. **iOS viewer** (klib compile + Mac verification as agreed for iOS work) (depends on 5's shared code).
7. **Share flows**: `POST /v1/refs/resolve`, Android `ShareActivity` + `ACTION_VIEW`, iOS share extension + document types, PWA share target, deep link `eri://ref/` (depends on 1; clients on 5/6).
8. **Settings + audit view + operator docs** (per-connection read/view switch, audit list), then flip defaults in the deployment only.

### 944.11 Owner decisions (2026-12-15: the owner accepted ALL four recommended defaults below)

1. **Direct phone-to-source mode later?** Recommended: **no**, server proxy only (§944.3); revisit only if the server becomes the bottleneck.
2. **Local small files from a source app: reference or copy by default?** Recommended: **reference**, with «Attach a copy» one tap away.
3. **Which sources first?** Recommended: **Nextcloud and Paperless** (both have connections, RAG and `Range`); Drive after slice 8.
4. **Gate verdict for the person's own sources:** recommended **`av_only` required** (scan once per etag, then read); `off` never in production.

### 944.12 Not done on purpose

- No phone-to-source connection, no source credential on a device, no token in any URL or WebView.
- No upload or copy of the file at rest; no stored thumbnails or extracts on disk; no full-text mirror of a ref beyond what ingestion already indexes.
- No public share links (`/s/…`) as refs: they are not the person's authority.
- No editing, annotating or writing back to the source from the viewer; saving a result into Nextcloud stays the existing approved tool (§859).
- No reading «the whole file» in one call, and no answer that implies unread pages were read.
- No new WebView surface, no `pdf.js`/third-party viewer script, no change to `ArtifactWebViewPolicy`.
- No ERI Code, Messaggi or Notes integration in this spec; no sources beyond §944.11 question 3.
- §938/§939 artifact previews are unchanged.

# ERI Files: the WOPI host (editing office documents)

`rust/bins/eri-files-server/src/wopi.rs` (and `office_new.rs`). Off unless `ERI_FILES_WOPI=1`. Operator side, settings and the network
layout: [docs/operate/office-editor.md](../operate/office-editor.md). The editor is a separate service (any WOPI client); this code speaks
HTTP to it and nothing else.

## The flow

```
app ──POST /v1/files/{space}/items/{id}/edit-session──> ERI Files ──GET /hosting/discovery──> editor
app <── {editor_url, access_token, access_token_ttl, expires_at, form} ──
app ──open editor_url (page or WebView)──> editor ──WOPI calls with the token (+ proof)──> ERI Files
```

1. **Mint.** `POST /v1/files/{space}/items/{id}/edit-session` with body `{"mode":"edit"|"view"}` (default `edit`). The usual
   authentication and `scope_for`/`item_ok` checks apply: `view` needs read, `edit` needs write on that item (space role or folder
   grant), and a reserved root-level `.eri-*` name needs the owner. Refused with: 404 (not visible), 403 (read only, a delegated
   session, or `ERI_FILES_WOPI_DENY_NOBRAIN` under a `.nobrain` marker), 415 `unsupported_type` (extension not in `docx xlsx pptx odt ods
   odp csv txt`, or the editor lists no action for it), 413 (bigger than `ERI_FILES_WOPI_MAX_MB`), 503 `editor_unavailable` (discovery
   failed: fail closed, no token), 429 (too many open sessions). The answer: `editor_url` (the editor's action URL from discovery,
   `<...>` placeholders removed, origin replaced by `ERI_FILES_WOPI_EDITOR_BROWSER_URL`, then `WOPISrc`, `access_token`,
   `access_token_ttl` appended), `expires_at` (Unix seconds), `access_token`, `access_token_ttl` (**absolute time in milliseconds**, as
   the protocol wants), `wopi_src`, `mode` and `form` (`action` plus the fields, for an app that posts the token instead of putting it
   in the URL, which keeps it out of the editor's access log). **An app uses `form` (POST)**: a real editor (ONLYOFFICE Docs 10.0) answers
   `Cannot GET` to `editor_url`, which is a GET. Each mint writes one ids-only audit row (below).
2. **Renew.** The same call again (the editor asks the app about a minute before the end). Old tokens simply expire.
3. **Calls.** The editor calls `/wopi/files/{uid}` and `/wopi/files/{uid}/contents` with `?access_token=` (or a bearer header).

## The token

Opaque: `wopi_` + 256 random bits from `/dev/urandom`. The server keeps only its SHA-256, mapped to the session (the minting principal,
space, file uid, mode, expiry) in memory; the table is bounded (20 000) and swept. Bound to ONE person, ONE space, ONE file, ONE mode; a
token for another file id in the URL is refused. Constant-time comparison of the digest; the look-up key is a hash, so the token itself
never takes part in a comparison that could leak it. A restart ends all sessions. Default life 10 minutes (60 to 3600).

Every call looks the file and the person's rights up again (`scope_for`, `item_ok`, `write_gate`): a removed or downgraded member is
refused on the next editor call; a revoked device lives at most the token's life. Invalid tokens count against the same per-peer failure
window as bad credentials (429 with `Retry-After`).

`authenticate` (`lib.rs`) lets `/wopi/files/` through without an ERI credential, because the editor has none; nothing else is opened by
that, and a flag-off server answers 404 from the handlers.

## Who may call

* `ERI_FILES_WOPI_ALLOWED_PEERS` (addresses and CIDRs): compared with the TCP peer, never with `X-Forwarded-For`. Empty = no check.
* **Proof** (`ERI_FILES_WOPI_REQUIRE_PROOF`, default on): `X-WOPI-Proof` / `X-WOPI-ProofOld` over `len(token) token len(URL) URL(upper
  case) 8 timestamp(ticks)`, RSA PKCS#1 v1.5 SHA-256, with the key from the editor's discovery (`proof-key`: current and old). Valid when
  the proof verifies with the current key, or with the old key, or when ProofOld verifies with the current key; the timestamp (`X-WOPI-Timestamp`,
  .NET ticks) within 20 minutes. The URL is built from `ERI_FILES_WOPI_PUBLIC_URL` plus the path and query exactly as received, so it
  does not depend on `Host` or on a proxy. A failed check refreshes the discovery once (at most every 30 s) and retries, then 401. No
  discovery, no proof: fail closed. Verification uses `ring` (already in the lock through `rustls`).

## Endpoints

| Call | Behaviour |
|---|---|
| `GET /wopi/files/{id}` CheckFileInfo | `BaseFileName`, `OwnerId` (the space's scope), `Size`, `UserId`, `UserFriendlyName`, `Version` (the item's ETag), `LastModifiedTime` (ISO 8601, microseconds, `Z`), `SupportsUpdate`, `SupportsLocks`, `SupportsGetLock`, `UserCanWrite` / `ReadOnly` (token mode AND live rights), `UserCanNotWriteRelative`, `PostMessageOrigin`; rename, delete and Save As are not offered |
| `GET /wopi/files/{id}/contents` GetFile | the file, `Range` supported (the same streaming code as the content route), `X-WOPI-ItemVersion` |
| `POST /wopi/files/{id}/contents` PutFile | a **commit of the store** with base = the revision and item the editor was shown (`Base::Revs`), actor `wopi:<person>`: the old content becomes a version; a rename or a newer save in between is a conflict, never an overwrite. A body that is not the kind of file it replaces (a zip signature for `docx xlsx pptx odt ods odp`, no NUL byte for `csv txt`) is refused 400. Size and quota are enforced while the body streams |
| `POST /wopi/files/{id}` with `X-WOPI-Override` | `LOCK`, `UNLOCK`, `REFRESH_LOCK`, `GET_LOCK`, `UNLOCK_AND_RELOCK` (or `LOCK` with `X-WOPI-OldLock`); anything else 501 (PutRelativeFile, RenameFile, DeleteFile, user info) |

**Locks** live in memory, per file, one client-chosen string up to 1024 characters, expiring after 30 minutes (`ERI_FILES_WOPI_LOCK_SECS`)
unless refreshed. A refused lock answers 409 with `X-WOPI-Lock` holding the current one (empty when none). They are separate from the
advisory `file_lock` table of the WebDAV bridge (those hand out server tokens; WOPI locks are client strings) and do not touch the schema.

**Conflicts on PutFile**: with a lock on the file, `X-WOPI-Lock` must equal it (else 409 and the holder's lock in `X-WOPI-Lock`). Without
a lock a save over a non-empty file is refused (409, empty `X-WOPI-Lock`) unless the client sends the file's own timestamp
(`X-COOL-WOPI-Timestamp`, or the older `X-LOOL-WOPI-Timestamp`) and it equals the current `LastModifiedTime`. A timestamp that does not match is
409 with `{"COOLStatusCode":1010}`. Read-only tokens get 403 on every write route.

## New blank documents

`POST /v1/files/{space}/office/new` with `{"name":"Report.docx","parent":"<folder id, optional>"}` creates a blank `docx`, `xlsx` or
`pptx` (201, the item as the API shows it; 409 when the name exists, never overwrites; 403 for a reader; 400 for any other
extension). The files are written by `office_new.rs` from the public package format (a few XML parts and one zip writer), not copied from
any template; a unit test checks that every part is well-formed and every relationship target exists. It is gated by the same flag.

## Capability and audit

* `GET /v1/files/me` -> `{"user", "admin", "capabilities": {"edit_office": bool}}` and the same `capabilities` object in
  `GET /v1/files/spaces`. `edit_office` is true when the host is configured (no call to the editor per listing).
* Audit: no schema change (the index migrations are one way). A mint writes a `share_audit` row: id `wopi:<file uid>`, actor = the
  person's scope, operation `edit_session`, detail `space=<numeric id> mode=<edit|view>`. Saves are in the journal under the actor
  `wopi:<person>`. Names, paths and tokens are never written. A dedicated audit table can replace the reuse later.

## Apps

The Android Files app (`core/filesui`, shared by every Android app that embeds Files) and the web Files page use the routes above; iOS does not yet.

* **Offer.** `edit_office` of `GET /v1/files/spaces` becomes the capability `EDIT_OFFICE` (`NativeBackend` keeps the last answer; an older server says
  nothing and the capability stays off). Edit needs write on the space, View (a reader) needs read, "New document" needs write. The extension list
  (`OfficeEditing.EDITABLE`) only hides a button that would fail: the server's 415 `unsupported_type` is the rule.
* **Open.** `OfficeEditController` mints the session, `OfficeEditing.loadFor` builds the load: the server's `form` is POSTed
  (`application/x-www-form-urlencoded`, `WebView.postUrl`), so the token is in a request body and not in the address; an answer without `form`
  loads `editor_url`. Only an http(s) address is accepted.
* **Renew.** `renewDelayMs`: one minute before `expires_at` (half the life for the shortest tokens), the life clamped to the server's 60 s to
  3600 s so a skewed phone clock cannot make a hot loop. A failed renewal is retried every 10 s and the screen says so; 403 and 404 end the
  session with a message.
* **WebView.** One screen, destroyed on close: JavaScript on, no file or content access, no JS bridge, no mixed content, no geolocation, camera or
  microphone, no downloads, no file chooser, no new windows, third-party cookies off, top-level navigation only on the editor's origin, keep-screen-on,
  the page console swallowed, nothing logged. Back asks before leaving; leaving asks the editor to save, waits a moment and compares the item's revision.
* **Not verified against a real editor** (none in CI, none on a device when this was written): the postMessage names used to hand over a renewed
  token (`Action_ResetAccessToken`) and to ask for a save (`Action_Save`), both in `OfficeEditing.tokenScript` / `saveScript`, and whether the editor
  accepts the form POST from a WebView. Check them first against the lab editor.
* **Mac (ERI Files, `apps/eri-desktop-files`).** No maintained WebView exists for Compose Desktop, so the editor opens in the default browser through a
  page the app serves for the length of the screen (`OfficeBrowserSession`): loopback only, an unguessable path, `GET` only, a `Host` check, a CSP
  that allows the editor's origin and nothing else. The page POSTs the session `form` into a frame (the token stays out of every address) and relays
  over a long-poll the same two messages the phones send (`OfficeEditing.tokenMessage` / `saveMessage`), so renewal, save-on-leave and the revision
  check are the shared `OfficeEditController` flow. If the editor refuses a frame, the page offers the editor on its own page (no renewal then).
  Preview: the server's page-for-page PDF (spec 1015) is staged as `<space>_<id>_<etag>.preview.pdf` and drawn by the shared viewer on Apache PDFBox.
  **Not tried on a real Mac or against a real editor**, like the phone ones.
* **Web page.** The preview of the Files page gets Edit / "Open to view" when `edit_office` is on; the session is requested with `fetch` and the form
  is submitted to a new tab, so the token is not in a link either.

## Tests

* Unit (`src/wopi.rs`, `src/office_new.rs`): token expiry, binding and tampering, the session bound, the lock state machine and its
  expiry, proof verification with a generated key (every fault, the 20-minute window, key rotation), discovery parsing in both layouts,
  URL building, the peer list, configuration, times, blank documents.
* Integration (`tests/wopi.rs`): a stub editor that serves only a discovery document with a generated proof key (`tests/wopi_test_key.b64`
  is a **throw-away test key (PKCS#1 DER, base64)**, never used anywhere else): the whole flow with proof, locks, conflicts and versions; the role matrix and
  live revocation; `.nobrain` policy; peer allow-list; editor down = 503; blank documents; flag off = 404. **No real editor runs in CI.**

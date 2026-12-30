# Office documents: the editor service for ERI Files (WOPI)

ERI Files can open and save office documents (`docx`, `xlsx`, `pptx`, `odt`, `ods`, `odp`, `csv`, `txt`) in a **separate editor
service** that speaks WOPI. It is **off by default**. With it off the server answers 404 on every WOPI route, fetches nothing and
the apps do not offer "edit".

Providers: the example below uses ONLYOFFICE Docs (community edition) as the primary editor. Any other WOPI client works with the same
settings, for example Collabora Online; swapping is a change of `ERI_FILES_WOPI_EDITOR_URL` (and the compose service), not of ERI.
The editor is a separate program under its own licence (AGPL): ERI only talks HTTP to it and ships none of its code.

This page is the operator side. The design and the contract are in [docs/dev/eri-files-wopi.md](../dev/eri-files-wopi.md).

## How it works, in words

1. In an app (the web app, later the phones) the person taps "Edit" on a document.
2. The app asks ERI Files for an **edit session** (`POST /v1/files/{space}/items/{id}/edit-session`) with its normal credential.
   ERI Files checks the person's role on that file exactly as for writing it (read-only roles get `view`, not `edit`). It asks the
   editor for its discovery document, and answers with the editor's document address, a **10-minute token** and the token's expiry.
3. The app opens that address in the editor (a page or a WebView). The editor now calls ERI Files back with the token:
   `CheckFileInfo`, `GetFile`, then locks and `PutFile` while the person types.
4. Every `PutFile` is a normal save of ERI Files: the previous content stays as a **version** (trash and version retention apply).
5. About a minute before the token ends the editor asks the app for a new one; the app asks for a new edit session.

The token is bound to one person, one file and one mode. A person who loses access loses it on the very next editor call.

## Network layout

```
 phone / browser ──https──> reverse proxy ──> office-editor        (the editor's own address, "browser URL")
                                                │  ▲
                                   WOPI calls   │  │  discovery
                                                ▼  │
                                              eri-files                (network "eri-office", internal)
```

* A dedicated Docker network **`eri-office`**, `internal: true`: no route to the internet, no NAT. Only the editor, ERI Files and the
  reverse proxy (to publish the editor to browsers) are on it. Give it an explicit /24 inside 172.16.0.0/12.
* The editor reaches **only ERI Files**; ERI Files reaches the editor for discovery. The editor has **no published ports** and no
  other network. Its WOPI door cannot be restricted by the editor itself, so the network is the access control (plus the settings below).
* The browser reaches the editor through the reverse proxy, on its own host name (`ERI_FILES_WOPI_EDITOR_BROWSER_URL`).

## Settings (ERI Files)

| Variable | Default | Meaning |
|---|---|---|
| `ERI_FILES_WOPI` | off | `1` turns the WOPI host on. Everything below is read only when it is on. |
| `ERI_FILES_WOPI_EDITOR_URL` | required | Where ERI Files reaches the editor for discovery, plain `http://` on the office network, no trailing path (`http://office-editor:80`). The internal HTTP client refuses `https://` on purpose. |
| `ERI_FILES_WOPI_PUBLIC_URL` | required | ERI Files **as the editor reaches it** (`http://eri-files:8795`): the base of `WOPISrc` and the URL the editor signs. Not the address of the phones. |
| `ERI_FILES_WOPI_EDITOR_BROWSER_URL` | the discovery URLs as they are | The editor **as the browser reaches it** (`https://office.example.org`). The origin of the editor's own URLs is replaced by it. |
| `ERI_FILES_WOPI_APP_ORIGIN` | none | Origin of the page that embeds the editor; sent as `PostMessageOrigin`. |
| `ERI_FILES_WOPI_ALLOWED_PEERS` | empty (no check) | Addresses or networks (`172.29.10.0/24`) that may call the WOPI routes. Compared with the connection's peer address, never with a forwarded header. Set it. |
| `ERI_FILES_WOPI_REQUIRE_PROOF` | `1` | Every call must carry the editor's `X-WOPI-Proof` signature, checked with the key in the editor's discovery. Turn it off only for an editor that cannot sign. |
| `ERI_FILES_WOPI_TOKEN_TTL_SECS` | 600 | Life of a token, 60 to 3600. |
| `ERI_FILES_WOPI_LOCK_SECS` | 1800 | Life of a lock the editor takes on a file (it refreshes it while the file is open), 60 to 86400. |
| `ERI_FILES_WOPI_MAX_MB` | 256 | Largest file that is opened or saved through the editor (1 to 4096). |
| `ERI_FILES_WOPI_DENY_NOBRAIN` | off | `1` refuses an edit session on a file under a `.nobrain` marker: the content would leave the Files server for another service. |
| `ERI_FILES_WOPI_DISCOVERY_TTL_SECS` | 3600 | How long the editor's discovery (action addresses and proof keys) is cached; it is fetched again at once when a proof does not verify, at most every 30 seconds. |
| `ERI_FILES_OFFICE_PREVIEW` | on (with the WOPI host) | `0` turns off the page-for-page PDF preview of office files (spec 1015). The apps then show the text preview. |
| `ERI_FILES_OFFICE_PREVIEW_MAX_MB` | 25 | Largest file converted for the preview (1 to 512); larger ones keep the text preview. |
| `ERI_FILES_OFFICE_PREVIEW_TIMEOUT_SECS` | 30 | How long one conversion may take (5 to 120). |
| `ERI_FILES_OFFICE_PREVIEW_JWT_SECRET` | none | Only when the editor runs with JWT on: signs the conversion request. Never logged. |

The preview uses the editor's conversion API: the editor downloads the file from `ERI_FILES_WOPI_PUBLIC_URL` (route `/wopi/files/{id}/preview-source`, short-lived read-only token) and ERI Files fetches the PDF from `ERI_FILES_WOPI_EDITOR_URL`. If the editor refuses requests to private addresses, allow the ERI Files address in its request filter; without that the preview falls back to text.

Sessions and locks live in the memory of the server: a **restart ends open editing sessions** (the editor's save fails, the app asks
for a new session; the document itself is intact up to the last save).

When it is on, `GET /v1/files/spaces` and `GET /v1/files/me` carry `capabilities.edit_office: true` for the apps.

## The editor service

The example compose file is [office/compose.office-editor.yml](office/compose.office-editor.yml): **not deployed by anything**. Points
that matter:

* Image pinned by tag and digest (`docs/dev/third-party.md`, row `img-office-editor`); updates are manual, never automatic.
* `WOPI_ENABLED=true`: the editor's WOPI support is off by default.
* `ALLOW_PRIVATE_IP_ADDRESS=true` **and** `IP_FILTER_RULES="allow <ERI Files IP>"`: both are needed (verified). Without the rule the editor
  refuses the WOPI call to a private address and the person sees "Access forbidden" (its log: `wopi egress refuses ...`). The rule takes
  one plain address (no CIDR, no host name), so ERI Files needs a fixed address on the office network.
* **JWT: enabled, with a secret nothing else uses.** The editor's JWT guards its native API (command service, conversion); it does not
  sign WOPI calls (those carry the access token and the proof). Verified: with JWT on (secret from `JWT_SECRET_FILE`) opening,
  editing and saving work, and the command API refuses a caller without the token. JWT is not needed for WOPI to work, and it
  closes that API to everyone else on the office network.
* Readiness: the discovery URL answers a minute before the editor can open a document. Use `/healthcheck` (answers `true` when ready).
  Start-up takes about 1 to 2 minutes.
* No published ports, memory and CPU limits, `no-new-privileges`. Measured with the pinned image: about 0.9 GB right after start, about 1.7 GB with one document open; a 4 GB limit is comfortable for a home install.
* The editor renders untrusted documents. Keep it updated and keep it off every network except `eri-office`.

## What the check on a real editor showed (28/12/2026, ONLYOFFICE Docs 10.0.0.1 community, ERI Files WOPI host)

* Open, type, save: works for `docx` and `xlsx`, in a desktop and in a phone-sized browser, including the Android emulator's Chrome. A save
  is a new version (the old content stays in `/versions`). The proof signature is required by default and verified with the real keys; a call
  without it, or with a bogus one, is 401; a caller outside `ERI_FILES_WOPI_ALLOWED_PEERS` is 403.
* **The app must POST the `form` of the edit-session answer** (`method`, `action`, `fields`), e.g. `WebView.postUrl(action, body)` on Android.
  `editor_url` (the same address with the token in the query) is a GET, and this editor answers `Cannot GET /hosting/wopi/...` to it.
  Some other editors accept the GET; do not rely on it.
* **A conflicting write loses the editor's unsaved changes, not the file.** If something else (a sync client, WebDAV, another save) changes
  the file while an editor session is open, the editor's next save is refused with 409; ERI Files keeps the other change and the editor
  drops its own pending changes ("store forgotten" in its log), and the next open of that file may show a warning that it was opened from a
  server backup copy. Locks of the WOPI host protect editor against editor; a WebDAV or sync write does not take them.
* Locks: LOCK, REFRESH_LOCK, GET_LOCK, UNLOCK, UNLOCK_AND_RELOCK behave as the protocol says (409 with the holder's lock in `X-WOPI-Lock`
  for a different holder or a wrong lock on save). Saving a body that is not a zip for a `docx` is 400.
* Phone WebView: the editor page sets no frame-blocking header and needs no CORS settings when it is the top-level page of a WebView
  (WOPI calls go from the editor to ERI Files, not from the browser). It carries a `viewport` meta tag.
* Licence/limits seen: the community image reports no licence (`hasLicense: false`), no branding limit, and no connection figure other than
  "unlimited"; no watermark or "not for production" banner was shown in the editor. The documented limit of the community edition (a
  small number of simultaneous connections) was **not** tested.

## Turning it on

1. Add the `eri-office` network and the editor service to your compose project; start the editor and wait for its health.
2. Publish the editor on the reverse proxy under its own host name, reachable from the apps (the proxy joins `eri-office`).
3. Set the `ERI_FILES_WOPI_*` variables on ERI Files, join it to `eri-office`, restart it. If the web Files page of the dashboard is used, set `OFFICE_EDITOR_ORIGIN` (the same address as `ERI_FILES_WOPI_EDITOR_BROWSER_URL`) on the dashboard and recreate it: the page opens the editor by posting a form to that origin, and the dashboard's content security policy blocks the post unless the origin is listed in `form-action`. The apps are not affected.
4. Check: `GET /v1/files/me` shows `edit_office: true`; an edit session for a test document returns an `editor_url`; opening it
   shows the document; typing and waiting a minute creates a version (`GET /v1/files/{space}/items/{id}/versions`).
5. If the session answers `503 editor_unavailable`, ERI Files cannot read `ERI_FILES_WOPI_EDITOR_URL/hosting/discovery`: check the
   network and the editor's health. It fails closed: no token is handed out.

## Turning it off

Unset `ERI_FILES_WOPI` (or set it to `0`) and restart ERI Files: the WOPI routes answer 404, open tokens are gone, files and versions
are untouched. Then stop the editor.

## What the audit shows

Each edit session writes an audit row (`share_audit`, id `wopi:<file id>`, operation `edit_session`, detail with the numeric space id
and the mode) and the journal records every save with the actor `wopi:<person>`. Neither holds file names, paths or tokens. Tokens and
proofs are never logged.

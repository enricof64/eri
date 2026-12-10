## 861. Share links on Pingvin Share X (2026-12-10, branch `feat/share-link-tool`)

ERI can create an external download link on the operator's own Pingvin Share X. A link leaves the person's account and works for anyone who holds
it, so it is built in two steps and the person sees what will leave before anything does: a preview card first, the link only after their yes.

### 861.1 Contract

- **Tools** (`tools/share.py`, registered from `main.py`; `CANONICAL` tail; pack `filing`): `share_stage`, `share_create`, `share_list`, `share_revoke`.
  All four are hidden (`allow=`) unless `PINGVIN_URL`, `PINGVIN_USER` and `PINGVIN_PASSWORD_FILE` are set AND the caller is in `SHARE_OWNERS`
  (default: the installation's owner only); and refused in anything but a private conversation of a person profile (`files.allowed`: not the
  secretary, not a couple group, not a `family` token, not a channel token). No attachment gate (`ATTACH_GATE_URL`/`TOKEN`) = `share_stage` answers that
  nothing can be shared and creates no draft.
- **`share_stage`** (`nextcloud`: paths, `attachments`: ids or names or «all», `paperless`: document ids; `expires_days` default 7, at most
  `SHARE_MAX_EXPIRY_DAYS` (30), never «never»; `password`: `true` generates one, or a 3-30 character text; `max_views`; `title`). Read-only: no
  download, no Pingvin call. It resolves each file to a name and a size (Nextcloud: the caller's own account, a folder is refused, a file under a
  `nobrain` tag is refused; chat attachments: `attachments.find`, ten-minute TTL; Paperless: `brain.document(doc_id, caller)` is the access check, never
  a raw id), refuses empty files and anything over `SHARE_MAX_FILE_MB` (100) / `SHARE_MAX_TOTAL_MB` (300) / `SHARE_MAX_FILES` (20), and stores a draft of
  references and sizes (never bytes, never a secret except the generated password, in the process's memory, 10 minutes, one open draft per conversation).
  Staging again replaces the draft.
- **The card.** `confirm` of the turn (`done.confirm`, REST `confirm`) is the usual `{id, tool, text}` plus `kind: "share"` and
  `share: {files: [{name, size, source}], total, expires_days, password (bool), max_views}`. `text` is a complete preview in words (files, sizes, where
  each comes from, expiry, password yes/no, limit, «anyone with the link can download»), so a client that does not know the card still shows the
  same facts. The web chat draws the file list with Approve and Cancel (`mem0-dashboard/js/chat/share-card.js`); both buttons are the ordinary
  yes/no answer of the confirmation card. Expiry, password and limit are displayed, not edited: the person asks in chat and ERI stages a new preview.
  The Android and iOS chat apps do not draw the `confirm` card at all today (the person answers in the conversation); they get the preview as the
  assistant's words. The preview card, password, selection and finished-link card are in SPEC §863; the native card on Android/iOS is not.
- **`share_create`** (`confirm_id`). Runs only in a LATER turn whose user text is a yes (`files._take_draft`: bound to person, token and session,
  single use). For each staged file: fetch it again, re-check (`nobrain`, access, a size that changed since the preview), pass it through
  `attachment_gate.scan(…, channel="share")`; only a `delivered` verdict counts. **Any** file that is missing, changed or not delivered aborts the
  whole share and nothing is uploaded. Then Pingvin: sign in, create the share, upload each file, complete it, and write the ledger row. A failed
  upload or completion deletes the share. The answer carries the link `PINGVIN_PUBLIC_URL/s/<id>`, and the password once (it is not stored).
- **`share_list` / `share_revoke`.** One Pingvin service account owns every share ERI creates, so Pingvin cannot tell people apart. The **ownership
  ledger** (`share_links.py`: id, person, expiry, file names, protected flag; `SHARE_LINKS_STORE`, default `/data/share_links.sqlite`) is the only
  attribution: a person lists and revokes only their own live links, and another person's id looks exactly like an unknown one. Revoke is two-step and
  deletes the share in Pingvin (a share already gone counts as revoked).
- **Pingvin client** (`share_links.py`, Pingvin Share X v2.1.1). Cookie-only authentication (`Cookie: access_token=…` from the JSON `accessToken` of
  `POST /api/auth/signIn`; `Authorization` is ignored by Pingvin); the token is cached and renewed once on a 401 (signIn is throttled to 20 per 5 minutes);
  an account with TOTP is refused. Uploads are raw `application/octet-stream` chunks of exactly the server's `share.chunkSize` (public `GET
  /api/configs`) to `POST /api/shares/{id}/files?id&name&chunkIndex&totalChunks`; the share id is 16 random URL-safe characters (the link's secret);
  `recipients: []` is always sent; completion may answer 202 (several files: the zip is built in the background). Pingvin's error bodies are
  never repeated verbatim (a validation error echoes the request, password included).
- **Registration.** `architect.DENY_DEFAULT` (create, revoke), `ephemeral.CONFIRMED_WRITES` (create, revoke), `egress.PRIVATE_READ_TOOLS` (stage, list),
  `undo_log` (create is compensable by `share_revoke`, revoke is irreversible; stage and list are no-effect), idempotency (KEY: create, revoke; NATURAL: stage, list),
  eval `READ_ONLY` (stage, list). The `filing` pack carries them; the `eri-posta` preset does not.
- **Env** (host, not in the repository): `PINGVIN_URL`, `PINGVIN_PUBLIC_URL`, `PINGVIN_USER`, `PINGVIN_PASSWORD_FILE`, `SHARE_OWNERS`,
  `SHARE_MAX_EXPIRY_DAYS`, `SHARE_MAX_FILE_MB`, `SHARE_MAX_TOTAL_MB`, `SHARE_MAX_FILES`, `SHARE_LINKS_STORE`. Operator guide: `docs/operate/share-links.md`.
- **Not done, on purpose:** permanent links; recipients by e-mail (Pingvin sends nothing); reverse shares (receiving files); sharing a Nextcloud folder
  (files one by one); background-task use; an automatic purge of the ledger (rows expire with the link, the share itself is purged by Pingvin).

### 861.2 Tests and what is verified

`brain-assist/tests/test_share_links.py`: a fake Pingvin that enforces the cookie, exact chunk sizes and indexes, raw bodies, `recipients`, and
«complete» before the share exists; a fake gate; in-memory WebDAV. Covered: the preview creates no draft with bytes and makes no Pingvin call or scan;
defaults and the expiry limits; staging twice; gate or Pingvin off; same-turn and non-yes refusals; exact chunking, password, view limit, token reuse and
one re-login on 401; one infected or changed or vanished file aborts the whole share; `nobrain` at stage and at create; chat attachments and Paperless
sources and an unreadable Paperless document; a failed upload deletes the half share; TOTP refused; the owner list, the secretary, a family token, a
channel token and a group refused; bob neither sees nor revokes erin's link and cannot confirm her draft; expired links are not listed; the error text never
echoes a password. `mem0-dashboard/tests/share-card.test.mjs`: the card model, escaping and the yes/no buttons.
**Verified against a real Pingvin Share X v2.1.1** (a throwaway container on 127.0.0.1 with its own empty database, never the production one, removed afterwards): sign
in as a non-admin service user, `GET /api/configs` chunk size, create a password-protected share with a view limit, upload 23 MB in three exact
chunks plus a second file, complete (HTTP 202), recipient token with the password, byte-identical download, view count, delete, 404 afterwards, and a refused
password leaves no share behind. **Not verified:** the production instance behind Cloudflare and Caddy, the real attachment gate, a real Nextcloud and Paperless,
the web card in a browser, and the phone apps.

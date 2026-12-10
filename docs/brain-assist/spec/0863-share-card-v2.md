## 863. Share card v2: file previews, a typed password, the finished link on a card, «as me» (2026-12-10, branch `feat/share-card-v2`)

Builds on SPEC §861 (share links on Pingvin Share X) and §838 (the secret card). Nothing about WHAT may leave changes: two steps, the person sees
the files first, every file passes the attachment gate, all-or-nothing.

### 863.1 Contract

- **The approval card (web).** `confirm.share` gains per file `{i, kind: image|pdf|other, include}` and `password_typed`, `account` (`eri|me`). The web card
  (`js/chat/share-card.js`, behaviour in `share-card-ui.js`) draws one row per file: tick box, thumbnail (type icon while it loads or when there is none),
  name, size, source; tapping the thumbnail opens the file full screen in the chat (an `<img>` or a PDF in an `<iframe>`). Approve and Cancel send the
  ordinary yes/no turn, but Approve first waits for the selection to be saved on the server and refuses to go on if that failed.
- **Selection.** `POST /v1/share/drafts/{id}/select {include:[indexes]}` (at least one valid index). Unticked files are not shared; `share_create` shares
  exactly the ticked ones, still all-or-nothing (one blocked file aborts). `GET /v1/share/drafts/{id}` returns the draft's state.
- **Previews.** `GET /v1/share/drafts/{id}/files/{i}/{thumb|preview}`: the person who staged the draft, while it is open; 404 for anyone else, for an unknown
  index or variant, and when the file has no preview (`share.no_preview`). Served: JPEG/PNG (images are decoded and re-encoded, bounded to 240 px / 1600
  px, EXIF rotation applied) or the original PDF for `preview`; never HTML, SVG or text. Sources: chat attachments (in memory), Nextcloud (the file, or
  Nextcloud's own preview endpoint for what Pillow cannot decode, such as HEIC, and for a PDF's first page), Paperless (`/thumb/`, the original). No new
  dependency: HEIC attachments and the first page of a PDF attachment have no thumbnail (icon only) unless `pillow_heif` is installed. Rate limited;
  `Cache-Control: private`; nginx allows exactly these paths.
- **Password.** `share_stage` no longer takes password text (a string is refused: the model must not see it). `password: "ask"` stages the draft and
  shows a secret card (`kind: share_password`, the §838 transport: `done.secret_card`, `POST /v1/secret-cards/{id}/save`). The typed value goes from the
  card's Save request straight into the in-memory draft: never the card row (which holds only an outcome), a tool result, the history, a log, the ledger
  or the idempotency record. The next turn's server-built note says only that a password was set; the model then calls `share_stage` with just
  `confirm_id` to draw the approval card again. `password: true` still generates one. Needs `SECRET_CARD=1` and a client that declared `cards: ["secret"]`.
- **The finished link.** For a client that can draw the card, `share_create` returns a constant sentence and sets `ctx.secret_card` of kind `share_result`
  (the turn is not ended by it). The card reads the link and the password ONCE from an in-memory reveal (30 minutes) and shows them with copy buttons; a
  reload shows that they are gone (`share_list` lists the links). The link and password are not in the model's text. A client without the card keeps
  the old text (link and generated password in the answer).
- **Re-staging.** `share_stage(confirm_id, expires_days?, max_views?, title?, password?)` UPDATES the open draft in place (same id, files and ticks kept) and
  states the FINAL values; the approval must come in a later turn, after that preview. A yes given before the final preview never counts. Staging with
  files still replaces the draft. Tool text mentions «the card with Approve/Cancel» only to a client that declared `cards: ["share"]`; every other
  client is told to ask for a plain «yes»/«confermo» and never to mention a button.
- **«As me».** `share_stage(account: "me")` makes the link on the person's OWN Pingvin account (connector `pingvin`, per user: url, optional public url,
  username, password as a sealed secret, entered in Settings → Connected modules or on the §838 card). The credentials are read for the caller only
  (`docstores.pingvin_conf(user)`: only their row), used for the sign-in and never returned to the model, logged or kept in the ledger. An administrator
  account is accepted; ERI keeps its own cap (`SHARE_MAX_EXPIRY_DAYS`, at least one day: no permanent links, enforced in `create_share` too) and refuses a TOTP
  account. Each account has its own cached token. The ledger gains `acct` (`eri|me`, a label, never a credential) so list/revoke use the right account; list
  and revoke remain scoped to the creator. Default stays «as ERI» (the service account of §861). Whoever may create links is still `SHARE_OWNERS`.
- **Not done, on purpose:** the native card in ERI Chat (Android/iOS, `core/chatui`): those apps declare `cards: ["mail"]` only and draw no `confirm`; they
  get the words path above. A general file-list card for `nextcloud_list`/Paperless results. Signed preview URLs for clients that cannot send cookies.

### 863.2 Tests and what is verified

`brain-assist/tests/test_share_card.py` (canary password: reaches only Pingvin; not the tool results, `ctx.confirm`, the sqlite card store, the ledger,
logs, scans; the reveal works once; another person gets nothing; bad passwords are a generic 422), the selection (subset shared, all-or-nothing, index
validation), re-stage then ONE yes, no-card clients get no button wording, previews (re-encoded JPEG, PDF, no text preview, ownership), «as me» (not linked,
own account and token, ledger label, the 30-day cap, an admin-style account), the connector's shape. `mem0-dashboard/tests/share-card.test.mjs`: rows, ticks
surviving a re-render, URLs. **Not verified:** the web card and the previews in a real browser, a real Pingvin with an admin account, Nextcloud's preview
endpoint, the native apps.

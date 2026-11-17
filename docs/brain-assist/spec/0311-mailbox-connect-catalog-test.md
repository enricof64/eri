## 311. Connecting a mailbox: provider catalog, auth strategy, safe connection test (2026-11-17, branch `feat/mailbox-connect`)

Each person connects **their own** mailboxes (Gmail first, app password) in the dashboard; the
design reuses what §32.4 already built (multi-account `email` connector, rows `email:<id>` in
`brain_user_services`, sealed secrets, `mailboxes.for_user` as the one accessor behind the mail
tools and the §263 card's From list) and adds the missing pieces. Standing rules unchanged: the
model never sends from a personal mailbox (the card is prepared, the person presses Send;
`send_policy` `auto` stays refused); the assistant's own mailbox is separate; secrets never in
an API response, log, prompt or history.

**Storage decision: no new table, no migration.** A dedicated table would have to rebuild
per-person scoping, the audit trail, the broker feed and connector-crypto's `status/migrate/
rotate` (which iterate `brain_user_services`). Status fields (`last_test_at/ok/reason`) are
extra keys of the same row, written only by the server (the PATCH rejects unknown keys).

### 311.1 Contract

- **Catalog** (`packages/brain_core/mail_providers.py`, one file): id, name, domains, `auth`
  (`app_password`, `password`, `oauth2`), `available`, IMAP/SMTP host/port/`tls|starttls` (no
  plaintext; `validate()` enforces it), steps it/en with the deep link, `help_url`, failure
  `hints` it/en. Entries: gmail, icloud, yahoo, fastmail, generic (manual), microsoft
  (`oauth2`, `available: false`, see `docs/operate/mailbox-connect.md` for what is needed).
  `GET /v1/mail/providers` (any signed-in person). `email.py` derives its presets from it; a
  stored `provider` beats domain sniffing (Workspace on a custom domain).
- **Auth strategy** (`mail_auth.py`): `resolve_credentials(cfg) -> Credential(kind, login,
  secret, refresh)`; `app_password`/`password` implemented, `oauth2` raises `AuthUnavailable`
  (`refresh()` is the hook for XOAUTH2 later). The brain-assist image carries only
  `brain_core/instance.py` (SPEC §85), so `assist/mailboxes.py` mirrors this switch in one
  place instead of importing it.
- **Connection test** (`mail_check.py`): IMAP login + capability check, SMTP login, logout; no
  SELECT/LIST/FETCH, no MAIL/DATA. TLS verified, STARTTLS required where used (never a login in
  clear), 10 s socket timeouts + 30 s overall. SSRF: resolve once, refuse unless every address
  is global (loopback, link-local/metadata, private, CGNAT, multicast, IPv4-mapped all
  refused; the operator may allow private CIDRs with `MAIL_ALLOW_PRIVATE_CIDRS`, never loopback
  or link-local), connect to the pinned IP with SNI/certificate for the host name, ports from
  the fixed lists. Server text is classified server-side and dropped: only
  `{ok, reason, imap, smtp, hint}` with codes `rejected`, `app_password_required`,
  `imap_disabled`, `tls`, `timeout`, `unreachable`, `blocked`, `incomplete`, `bad_config`.
- **Routes**: `POST /v1/users/<u>/services/email/check` (test BEFORE saving; body read by hand
  so a validation error never echoes the password; nothing stored) and the existing
  `/instances/<id>/test` (now records `last_test_*`). Both owner-only (an admin gets 403
  `mail.owner_only`) and rate limited to 8 per 10 min per (actor, person), 429
  `mail.rate_limited` (in-process; one uvicorn process).
- **Isolation**: the list shows the password as `…` (no leading characters) and the address to its
  owner only. **Creating, editing, replacing the secret of and testing a mailbox is the owner's act, from
  her own signed-in session, through any route**: PATCH of `/instances/<id>` (rename and password-only
  included), `/instances/<id>/test`, `/services/email/check`, and the one-row routes (`PUT`/`PATCH`/`POST
  …/test` on `email` or `email:<id>`, which also refuse the owner with 422 `connector.use_instances`:
  a mailbox is only written at `/instances/<id>`). An administrator acting on somebody else, and an MCP token (a credential given to a client, not the person) get 403 `mail.owner_only` with the plain message «each person connects their
  own mailboxes: ask them to open Settings → Connections → Mail»; nothing is stored, tested or audited as
  an update. An administrator keeps two things: **read** of non-secret metadata (an allowlist: label,
  provider, last-test time/result, and the address as `u…@…`; no servers, login, sender name, folders) and
  **removal** (`DELETE /instances/<id>`, audited as `instance.delete`, visible to the person in her own
  activity log). Removal stays because revoking access is a safety function (a person who left, a leaked
  credential) and it grants nothing; the person is helped by the administrator sitting with her in HER
  session. This supersedes the §32.6 rule that let an administrator create and edit a member's mailbox.
- **Mail tools**: `mailboxes.for_user` (the one accessor, scoped to the caller, behind `mail_*` and the
  §263 card's From list) asks `credential_for` how a mailbox authenticates; an `oauth2` row is skipped
  until built. The model still never sends from a personal mailbox. Tests assert no mailbox secret in
  tool results, card payloads, reprs, logs or the generated himalaya config.

### 311.2 Tests and what is verified

`packages/brain_core/test_mail_check.py` (in-process fake IMAP/SMTP with a self-signed
certificate: success implicit/STARTTLS, wrong password, app-password refusal, untrusted
certificate, host-name mismatch, STARTTLS not offered, timeout, SSRF matrix, nothing beyond
the login handshake received), `test_mail_providers.py` (catalog validity, strategy),
`mem0-api/tests/test_mail_connect_api.py` (isolation matrix, redaction, rate limit, secret
absent from responses/logs, validation errors). **Not verified**: a real Gmail/iCloud/Yahoo/
Fastmail login; the provider host/port values and help-page steps are from their public help
(Google, Apple, Yahoo, Fastmail checked 2026-11-17; Google's page does not mention an IMAP
toggle, unverified). Deploy: nothing to migrate; redeploy mem0-api (and, with the next change,
brain-assist and the dashboard).

### 311.3 Dashboard card

*Settings → Connections → Mail* (`mem0-dashboard/js/tabs/mail-connect.js`, pure helpers and tests
beside it): «Add mailbox» = provider → the provider's steps from the catalog with its deep link →
masked address/password (generic: servers and ports) → «Test connection» (the draft route, nothing
saved) → a name → done. The list shows each mailbox's last test with the catalog's plain-language
hint, «Test again», rename (label only: the id the model uses never changes), replace password
(the password is never shown again; editing means entering a new one) and remove (inline
confirmation, deletes the stored secret, says to revoke the app password at the provider too).
it/en; non-admin persons use it for their own mailboxes only. An administrator looking at somebody
else's modules sees a read-only list (name, provider, last test) with «Remove» only and the note that
each person connects their own mailboxes (`mailAdminCard`; the controls are not drawn). Not verified: a real browser
session against a real provider (the pure logic and routes are tested, the DOM is not).

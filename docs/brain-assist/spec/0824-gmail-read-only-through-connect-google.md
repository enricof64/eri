## 824. Gmail read only through «Connect Google» (2026-12-02, branch `gmail-oauth`)

**Why.** A person who wants ERI to read their Gmail had one route: an app password (§311), which needs 2-Step Verification, a trip to a
Google page and a secret pasted into ERI. ERI already holds a Google OAuth connection for the calendar (§310, §317). This section adds a
**feature on that same connection**: the person presses «Connect with Google», ERI reads their Gmail **read only**, no password. It
delivers the same `Msg` the mailbox triage (§820) consumes and the same mailbox the mail tools (`mail_accounts`, `mail_search`, `mail_read`,
`mail_triage`) already use. Decision of the owner, 2026-12-02. The app-password route stays as the alternative, and as the only route that
can **send** (§263).

### 824.1 Contract

**Feature and scope.** `google_api.FEATURES["gmail_readonly"] = ("https://www.googleapis.com/auth/gmail.readonly",)`. That was, at first, the only
Gmail scope this codebase could request (superseded by §824.9: the write scopes are now consented, off in the server): never `gmail.modify`, `gmail.send`, `gmail.compose`, `gmail.insert`, `gmail.labels`,
`gmail.settings.*` or the full `https://mail.google.com/` scope (the full scope, and only it, has one exception since 2026-12-23: the separate opt-in feature `gmail_imap`, §824.10). A test pins it. If the future composer ever needs to send, that is a
**separate opt-in feature** with its own consent, never an extra scope here.

**Incremental authorization, same account.** `POST /v1/users/{u}/google/connect {features:["gmail_readonly"], account_id?}` (unchanged route).
With `account_id` the authorize URL asks for `openid email gmail.readonly` only (plus `include_granted_scopes=true`, `login_hint`), so an account
linked for the calendar is asked **only for the new scope**; without it, a new account is linked for mail alone and **never sees the calendar
scope** (the callback no longer lists calendars unless `calendar_mirror` is on for the account). «Reconnect» (no `features` in the body) now asks
again for the features the account already had (a Gmail-only account is not sent to a calendar consent screen); `calendar_twoway` is never
re-requested implicitly.

**Granular consent.** If Google returns a grant without `gmail.readonly`: `409 google.gmail_not_granted` with plain wording («tick “View your
email messages and settings”»). Nothing is stored, an existing account keeps working exactly as before and its grant is **not** revoked
(`_drop_unused_grant` only revokes a grant nobody holds); a new account's grant is ended.

**Status and the two ways out.** `GET /v1/users/{u}/google` adds per account `mail: {enabled, granted, allowed}` and `calendar_on`.
`DELETE /v1/users/{u}/google/accounts/{id}/mail` is **«Stop mail access»**: the feature goes off at once (`brain_google_features.enabled=false`, the
per-account kill switch, like §317's «stop changes»), the calendar is untouched, the reply carries `permission_remains_at_google: true`. The
existing `DELETE …/accounts/{id}` is **«Disconnect Google account»** and revokes the whole grant at Google (calendar and mail: Google revokes per
account and client, not per scope); the card says so before. No migration: a feature is a row of `brain_google_features`.

**Where the secret stays.** brain-assist carries no `brain_core` and must never hold a refresh token, so mem0-api keeps renewing it and decides
`needs_reauth` (`gapi.access_token` → `NeedsReauth` → `set_reauth`, the same path the calendar uses, the same single notification). Two internal
routes (service token; `/api/v1/internal/` is also blocked in nginx):
- `GET /v1/internal/google/mail/accounts` → `{users: {user: [{id, email, needs_reauth}]}}`, only accounts with the feature on and the scope
  granted, only known people. No token, no sealed value.
- `POST /v1/internal/google/mail/{user}/{account}/token` → `{access_token, expires_in}` (`Cache-Control: no-store`), memory-only on both sides.
  `403 google.mail_not_enabled` (feature off or stopped), `409 google.needs_reauth`, `429` + `Retry-After`. Scoped by person.
  The refresh asks for `scope=gmail.readonly` (an RFC 6749 §6 subset) and caches that token under its own key, so where Google honours it the mail
  reader never holds the calendar write scope even if the person allowed two-way; if Google answers `invalid_scope` the normal token is used
  (the Gmail client is GET-only either way). With no connector key or no Google client the list route answers `{users: {}}` with 200, and
  brain-assist asks at most once per 30 s even when mem0-api is down.

**The mailbox.** `mailboxes.for_user` returns, next to the IMAP instances, one `himalaya.Account(source="google", ref=<account id>, owner=<person>,
name="gmail-<6 hex of sha256(account id)>")` per account (stable, valid as an instance id, an IMAP instance with the same name wins). It has no
himalaya config and no password. `known_users()` / `offered_to` include people who have only Gmail, so they get the mail tools. A 30 s cache,
like the connector registry.

**`GmailApiBackend` and the thin client** (`assist/gmail_api.py`; the token fetch is in `gmail_token.py` so the Gmail module has no write verb at
all). `GmailReadClient` exposes `profile`, `labels_list`, `messages_list`, `message_metadata`, `message_full`, `history_list` and nothing else: each is a
`GET`, the single `request(...)` call is a literal `"GET"`, and a path must match the allow-list (`/messages`, `/messages/<id>`, `/history`, `/labels`,
`/profile`) and not name an action (`send`, `batchModify`, `trash`, `insert`, …). No modify, trash, untrash, send, drafts, import, insert, watch,
attachments or batch call exists. The backend adds listing with `q`/`labelIds`/`pageToken` (pages of ≤100, stops at the limit), metadata fetched
with bounded concurrency (`GMAIL_API_CONCURRENCY`, default 8), `format=full` **only** in `read()` (an explicit `mail_read`), `changes()` over `history.list` (`messageAdded`,
`messageDeleted`, `labelAdded`, `labelRemoved`; a 404 on a stale `historyId` is `HistoryGone` → full resync), and `labels()`.
**Quota without batching:** Gmail's batch endpoint is a multipart `POST`, which this client must never issue, so quota-friendliness is: concurrency
≤8 (`GMAIL_API_CONCURRENCY`), `maxResults` paging, `fields` masks, `format=metadata` with only the headers triage needs (`himalaya.HEADERS`), and exponential backoff
(4 tries, jittered, honouring `Retry-After`; a throttle pauses every request of that client) on `429` and on `403 rateLimitExceeded|userRateLimitExceeded`. Other 403s are not retried: `accessNotConfigured`
(the Gmail API is not enabled in the operator's project) is `ApiDisabled` with an operator-facing message; `insufficientPermissions` is `ScopeMissing`
(reconnect); `401` renews the token once, then `NeedsReauth`.

**Gmail's verdict as the triage baseline.** `msg_from_gmail` fills §820's `Msg`: `SPAM` → `gm_labels {"\\Spam"}` and `folder="spam"` (categories empty, like
the IMAP junk scan); `CATEGORY_PROMOTIONS|SOCIAL|UPDATES|FORUMS` → `categories {promotions|social|updates|forums}`; `IMPORTANT`/`STARRED` →
`\\Important`/`\\Starred`; `INBOX` → `folder="inbox"`, else `"all"`; `threadId` → `thrid`, message id → `uid`. A test runs `classify()` on the adapted message
and on the IMAP-path `Msg` and requires the same verdict for spam and for each category. The `mail-triage` job accepts a Google mailbox
(`_job_gmail`): Sent for the relationship layer (To/Cc hashes, owner threads), All Mail minus Sent/Drafts then Spam, the snippet from the metadata call for
layer 3, the same review file and aggregates, `mailbox_written: false`.

**Safety rules, unchanged and extended.** Mail text is untrusted data (`wrap_untrusted`). A Google mailbox is **never** a sender: `mail_send` refuses it
with a plain message, `himalaya._authorised` is false for `source="google"` (no `SendAuthority` can be minted for it), `himalaya.run`, `send_raw` and `save_draft` refuse it, the
composer's `person_boxes` leaves it out, and the proactive mail poll and the schedule's «new mail» check skip it (Gmail is read by the triage job and the
tools, not polled through himalaya). `mail_accounts` marks it «READ ONLY».

**UI.** Settings → Connections → Mail gets «Connect with Google» above the app-password flow: it uses the calendar's routes and `sb-google-pending`;
Google returns to the dashboard and the **Google card finishes the sign-in** (one return handler, not two). Per Google account the card shows what is
granted (Calendar, Mail read only), **Allow ERI to read this Gmail** (incremental), **Reconnect**, **Stop mail access**, **Disconnect Google account** (with the
«calendar too» warning). A `google.web_only` answer (LAN port) or an install without Google hides the block and never touches the app-password form. The
Google card shows «linked for mail only» for an account without the calendar feature. Strings: `tab.sistema.mail.google_*`, `tab.sistema.google.mail_only`
(en, it). No Android or iOS screen is changed: the apps have no mail-connection settings screen (settings are web-first).

**Operator.** `docs/operate/google-gmail.md`: enable the Gmail API in the same project, add `gmail.readonly` to the consent screen, publishing status **In
production**. `gmail.readonly` is a Google **restricted** scope; in **Testing** refresh tokens **expire after 7 days**; an unverified production app shows
the «unverified» warning (acceptable for the owner, capped at 100 users); public distribution needs Google's verification and a third-party security
assessment, so **the public release ships no shared Google client**: each self-hoster brings their own OAuth client or uses an app password.

### 824.2 Tests and what is verified

`mem0-api/tests/test_google_gmail.py` (fake Google, in-memory store): the feature asks only `gmail.readonly` and no feature asks any other Gmail or full-mailbox
scope; the incremental URL is exactly `openid email gmail.readonly` with `include_granted_scopes` and `login_hint`; a Gmail-only account never asks for or lists
calendars; incremental consent keeps the calendar; unticked consent says so and changes nothing (no revoke, no feature row); a new account's unticked grant is
ended; reconnect of a mail-only account asks for mail; stop-mail keeps the calendar and says the permission remains; disconnect revokes the whole grant; the
internal list has no token and needs the service token; the token route returns an access token never the refresh token, is scoped by person, flags
`needs_reauth` on `invalid_grant` and stops calling Google while flagged, and answers 429 + `Retry-After`.
`brain-assist/tests/test_gmail_api.py` (fake Gmail through `httpx.MockTransport`, synthetic mail only): an AST scan (no write verb, the one request is a literal GET, no write
scope or write path string); the client refuses 18 write/odd paths before the network; a full workload makes only GETs on read endpoints; `format=full` only on an
explicit read; the metadata call asks the triage headers only; SPAM and each CATEGORY map to the IMAP path's verdict; pagination (including >100); history pages and the
404 → resync; label names; bounded concurrency (peak ≤ the cap); backoff on 429 and `userRateLimitExceeded`, no retry on other 403, `accessNotConfigured` and
`insufficientPermissions` messages, 401 renew-once then reauth; the token fetch (cache, `needs_reauth`, not-enabled); the mailbox next to IMAP ones, a Gmail-only
person gets the tools, name collision; search/read/triage never use himalaya and triage never reads in full; send refused on every path; the triage job over Gmail
writes nothing and its result has no subject or address. `mem0-api/tests/pg_google_check.py` has the new store checks (needs a scratch Postgres, **not run here**).

**Not verified.** Whether Google honours `scope=` on a refresh (the subset token), and what `include_granted_scopes` returns. No real Google account, no real Gmail and no real mail was used or read. Not observed: Google's consent screen and its granular-consent behaviour for
this scope, whether `include_granted_scopes` returns the calendar scope on the incremental grant for a given client, real quota behaviour, the Cloud console menu
names, whether `X-Error-Code` survives the dashboard proxy for the new `google.gmail_not_granted` (the card shows the server text), the SQL of `mail_accounts` against a
real Postgres, and the Android/iOS apps (unchanged). The owner presses «Connect with Google» after the deploy; until then the install behaves as before.


**Throttled bulk scans degrade (2026-12-11).** The triage job reads a year of Sent mail (`relations_from_sent`) plus the incoming window, hundreds
to thousands of `format=metadata` reads. When Google still answers «slow down» after the per-request retries, a bulk read pauses (5 s, 10 s, 20 s,
jittered, within a 120 s budget, `GMAIL_BULK_BUDGET_S`) and then **stops asking and returns what it has** (`metadata_many(partial=True)`); the job
result carries `partial: true`, `notes` (counts only) and a `detail` saying so, instead of failing as `RateLimited`. Search/read tools keep raising.
Sent-relation hashes (recipient hashes + thread id, never addresses) are cached in `sent_relations.json` next to the triage state, so each run reads
only the sent messages it has not seen and a throttled scan makes progress. Read-only guarantees are unchanged.

### 824.9 Write scopes consented now, released later (2026-12-02, owner decision)

The owner decided to ask for the write scopes too, so the OAuth consent is done **once**: one consent screen lists
every Gmail feature: `gmail_readonly` (`gmail.readonly`), `gmail_modify` (`gmail.modify`: labels, archive, read/unread,
trash/untrash, NOT permanent delete), `gmail_compose` (`gmail.compose`: drafts), `gmail_send` (`gmail.send`) and
`gmail_settings` (`gmail.settings.basic`: filters and label settings). This **supersedes** the «never modify/send/compose»
rule of §824.1 for the *consent*; it does **not** change behaviour:

- the full-mailbox scope `https://mail.google.com/` is never part of this consent (permanent delete + IMAP; trash is recoverable
  for 30 days). Since 2026-12-23 it exists in exactly one place, the separate opt-in feature `gmail_imap` (§824.10);
- only `gmail_readonly` is required: write features are in `OPTIONAL_FEATURES` and a person may leave them unticked
  (granular consent); ERI stores exactly the features whose scope Google granted;
- every write capability is OFF in the server until released: `GMAIL_WRITE_FEATURES` (comma list, default empty,
  `google_api.write_enabled(feature)`); the Gmail READ client keeps only read methods; the only write path is ERI Mail's
  organiser (`mailclient/write/gmail.py`: `messages.modify|trash|untrash`, SPEC §941.7); send will always sit behind the
  e-mail confirmation card (`SendAuthority`);
- **(ERI Mail M0, 2026-12-23) the release is enforced where the token is minted.** `POST /v1/internal/google/mail/{user}/{account}/token`
  takes `{"use": "read" | "modify" | "compose" | "send"}` (default `read`). A write token exists only when the operator released the
  feature (`google.write_not_released`), the person's feature is on and Google granted the scope (`google.write_not_granted`); it
  is narrowed to that one scope and cached apart from the read token (in eri-brain-api and in brain-assist). One OAuth client and one
  grant per person serve Calendar, Drive, Gmail read and Gmail organise: no second client. `GET /v1/users/{id}/google` shows
  `mail.write.<feature> = {released, enabled, granted, allowed}`; an incremental consent that leaves every new box unticked answers
  `google.write_not_granted` and changes nothing. Not verified against a real Google: whether Google honours a `scope=` subset on a
  refresh (the code falls back to the normal token on `invalid_scope`);
- tests pin the exact approved scope set, the forbidden ones (full mailbox, insert, labels-only, add-ons), the
  default-off gate and the unticked-write-scope behaviour;
- risk: a leaked refresh token holding modify+send could act on the mailbox. Mitigation unchanged: sealed in mem0-api,
  per-call access tokens requested with the smallest scope set, revocable in ERI and at Google.

### 824.10 Gmail over IMAP (`gmail_imap`), 2026-12-23

The owner decided to read his Gmail over IMAP authenticated with OAuth (XOAUTH2) rather than an app password, because REST calls are persistently rate limited and a revocable, hour-long token is safer than a long-lived secret. Gmail's IMAP needs the
restricted full-mailbox scope, so this **deliberately overrides §824.1** for that one feature and nothing else: `FEATURES["gmail_imap"] = ("https://mail.google.com/",)`, not in `GMAIL_MAIL_FEATURES`, not in the dashboard's Gmail feature list, asked alone on an account
that already has `gmail_readonly`, with an acknowledgement, only when `GMAIL_IMAP_FEATURES` released it, never re-asked by a plain reconnect. A token (`POST /v1/internal/google/mail/{u}/{a}/imap-token`) needs the three gates (operator release, the account's feature,
Google's grant), has exactly that scope, no unscoped fallback, memory only, own cache key, never logged. brain-assist reads over IMAP read-only (`GmailImapAdapter`); the write path stays on REST. Tests: `eri-brain-api/tests/test_google_gmail_imap.py` and the updated
`FORBIDDEN` pin in `test_google_gmail.py` (the full scope is forbidden everywhere except that one feature), `brain-assist/tests/test_mail_gmail_imap.py` (fake IMAP speaker, fake token provider, hostile server). Operator view: `docs/operate/mail-client.md`, `docs/operate/google-gmail.md`.

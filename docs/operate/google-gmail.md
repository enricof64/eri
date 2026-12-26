[Index](README.md)

# Gmail through «Connect Google» (read only)

A person who already linked a Google account for the calendar (or links one now) can let ERI **read their Gmail**
with one click, instead of creating an app password. It is the same connection, the same OAuth client and the
same buttons: one more *feature* (`gmail_readonly`) asked by incremental authorization. SPEC §824.

What it is, and what it is not:

- **One consent, read-only in practice (until you release more).** The consent screen asks ONCE for every Gmail
  capability the owner approved, so the OAuth step is never repeated: `gmail.readonly` (read), `gmail.modify`
  (labels, archive, read/unread, trash and restore), `gmail.compose` (drafts), `gmail.send` (send) and
  `gmail.settings.basic` (filters and label settings). ERI never asks for the full `https://mail.google.com/` scope
  in this consent (it adds permanent delete and IMAP; the Gmail trash is recoverable for 30 days). Since 2026-12-23 that scope
  exists in ONE place only, the separate opt-in feature `gmail_imap` below. **Today only reading is enabled**: the Gmail client in brain-assist can only issue `GET` requests to
  six read endpoints (`messages.list`, `messages.get`, `messages.attachments.get`, `history.list`, `labels.list`, `getProfile`) and refuses
  everything else before the network (the organiser has its own three-endpoint writer); each write capability is OFF in the server until the operator releases it with
  `GMAIL_WRITE_FEATURES` (comma list of `gmail_modify`, `gmail_compose`, `gmail_send`, `gmail_settings`; default empty)
  and the only write path is the ERI Mail organiser (`gmail.modify`: labels, archive, read/unread, trash and restore; no send, no drafts, no settings yet). Sending will always go through the person's own click on the e-mail
  card. Granular consent: the person may untick the write boxes; only «read» is required, ERI records exactly what
  was granted and shows the rest as «not granted».
- **One Google client for everything.** Calendar, Drive and Gmail (read and organise) all use the install's single OAuth client and one grant per person: the consent screen already asks for every Gmail capability the
  owner approved, so a person who linked the calendar later and ticks the Gmail boxes gets them on the same account by incremental authorization (`include_granted_scopes`), with no second client. What a *token* may do is
  decided where it is minted: `POST /v1/internal/google/mail/<user>/<account>/token` takes `{"use": "read"|"modify"|"compose"|"send"}` (default `read`); a write token is minted only when the operator released that
  feature (`GMAIL_WRITE_FEATURES`), the person's feature is on and Google granted the scope, and it is narrowed to that ONE scope and cached apart from the read token. `GET /v1/users/<id>/google` shows per account,
  under `mail.write`, for every write feature: `released`, `enabled`, `granted`, `allowed` (what a «Allow ERI to organise» screen needs). An incremental consent where the person leaves every new box unticked answers
  `google.write_not_granted` and changes nothing.
- **Risk, said plainly.** A leaked refresh token that holds modify and send could act on the mailbox. That is why the
  refresh token is sealed in eri-brain-api and never leaves it (brain-assist only gets short-lived, per-call access
  tokens, requested with the smallest scope set for the call), and why you can revoke at any time: «Stop mail
  access» in ERI, and *Google Account → Security → Third-party access* at Google.
- **Mail text is data.** Messages reach the model as untrusted tool results, exactly like IMAP mail. Triage reads
  headers and Gmail's own labels (`INBOX`, `SPAM`, `CATEGORY_*`, `IMPORTANT`, `STARRED`) plus a snippet; a whole
  message is fetched only when the person asks ERI to read it.
- **Per person.** The token is sealed in eri-brain-api like the calendar's; brain-assist never sees the refresh token,
  only an access token of about an hour per call. Nobody, administrators included, can read someone else's Gmail.
- **Two ways to connect a mailbox, no more.** *Connect with Google* (this guide) is the preferred way for Gmail.
  The *app password* route (Settings → Connections → Mail → Add mailbox, IMAP/SMTP) stays for every other provider, and for Gmail
  when your install has no Google sign-in, you do not want to publish an OAuth app, or you want ERI to **send** from that mailbox.
  If you link the same Gmail both ways ERI shows it as **one** mailbox: read through Google (search, read, attachments), and the
  app password only sends. The installation-level himalaya config (`MAIL_ACCOUNTS_ENABLED`) is the operator's legacy way for the
  owner's mailboxes and the assistant's own mailbox; an address that is also linked through Google is not listed twice.
- **Attachments.** `mail_save_attachments` works on a Google mailbox exactly as on an IMAP one (dry run, your yes, every file through the
  attachment gate, never overwriting). It uses `messages.attachments.get`, which the `gmail.readonly` scope already covers: nothing to
  add on the consent screen and nobody has to reconnect.

## Reading Gmail over IMAP with OAuth (`gmail_imap`, separate opt-in, off by default)

Owner decision of 2026-12-23, overriding the old «never the full scope» rule: Gmail's IMAP accepts OAuth (XOAUTH2) only with `https://mail.google.com/`, and the owner prefers a revocable, hour-long token to an app password while the REST API is rate limited.
The scope is as broad as an app password (read, send, **permanently delete**) and *restricted* in Google's terms, so it is kept apart:

- **Its own feature, asked alone.** `POST /v1/users/{u}/google/connect {"features":["gmail_imap"], "account_id":"...", "acknowledge":true}`. Refused unless: the operator released it (`GMAIL_IMAP_FEATURES=gmail_imap`), the account already has `gmail_readonly`
  (no new account), nothing else is asked with it (`google.imap_alone`) and the body acknowledges the notice (`google.imap_ack`; the text is `imap.notice` in the account view: it says it can read, send and permanently delete). It is incremental
  (`include_granted_scopes=true`), is never part of the five-feature Gmail consent, is never re-asked by a plain *Reconnect*, and is not listed in `GET /v1/google/setup` scopes unless released (so the admin checklist for the Cloud console does not mention it by default).
- **Three gates for a token**, checked at every request: the operator flag, the feature enabled for THIS account, and the scope recorded as granted by Google. `POST /v1/internal/google/mail/{user}/{account}/imap-token` (service token, internal) returns an access token of about an hour,
  requested with exactly that scope, cached in memory under its own key, `Cache-Control: no-store`, never logged, **no fallback** to an unscoped token (`google.scope_missing`). `GET /v1/internal/google/mail/imap-accounts` lists account ids (no address, no token) for which it may be minted now.
  This is the `use=imap` of the design, deliberately a separate route so the REST read and write tokens can never be confused with it.
- **Stop.** `DELETE /v1/users/{u}/google/accounts/{a}/mail/imap` (and «Stop mail access») switch the feature off and drop the cached token at once. Google keeps the permission until the person removes ERI in their Google account; the reply says
  `permission_remains_at_google`. Meanwhile ERI refuses to fall back to an unscoped token for Gmail (an unscoped token would carry the full scope).
- **Cloud console.** Add `https://mail.google.com/` to *Data Access* only if you release this. Restricted scope: for an app other people use, Google requires verification and a security assessment; a household client in *Testing* or internal is your own call.
- **What ERI does with it.** Read-only IMAP, see [mail-client.md](mail-client.md#gmail-over-imap-with-oauth-read-only-off-by-default). Organising and replying stay on the REST API and its own scopes.

## Reading Gmail through Google's MCP server (SPEC §866)

From 2027-02-01 Google wants AI agents to reach Gmail through its remote MCP server rather than the REST API (agent REST calls fall under Standard-tier quotas; paid tiers from 2027-04-01).
`GOOGLE_ACCESS=auto` makes `mail_search` and `mail_read` on a Google-connected mailbox try `https://gmailmcp.googleapis.com/mcp/v1self` first and fall back to REST on a connection, authorization or
«not enabled» failure; `mcp` uses MCP only; the default `rest` changes nothing. Same OAuth token, `gmail.readonly` is enough, and only read tools are ever called. Cloud steps (enable `gmailmcp.googleapis.com`
and `drivemcp.googleapis.com`, keep the product APIs enabled, tick **Use this client for an AI-powered agent** on the OAuth client, scopes `drive.readonly` and `gmail.readonly`, audience *In production*), the diagnostic
`GET /v1/google/access`, what stays on REST (attachments, triage scans) and the quota maths are in [google-drive.md](google-drive.md#googles-mcp-servers-2027-02-01-and-the-quota-spec-866).

## What the operator does in Google Cloud (once)

Prerequisite: «Connect Google» already works for the calendar (`docs/operate/google-calendar-mirror.md`): connector
key, `WEB_PUBLIC_URL`, an OAuth client of type *Web application*. Then, in the **same project**:

1. **APIs & Services → Library → Gmail API → Enable.** If you skip this, Google accepts the sign-in but every mail
   call answers `accessNotConfigured` (HTTP 403); ERI then tells the person that the operator must enable the Gmail API.
2. **Google Auth Platform → Data Access** (older consoles: *OAuth consent screen → Scopes*) → **Add or remove scopes** →
   add these five scopes → Save (keep the calendar scopes already there): `https://www.googleapis.com/auth/gmail.readonly`,
   `https://www.googleapis.com/auth/gmail.modify`, `https://www.googleapis.com/auth/gmail.compose`,
   `https://www.googleapis.com/auth/gmail.send`, `https://www.googleapis.com/auth/gmail.settings.basic`.
   No new client and no new redirect URI.
3. **Google Auth Platform → Audience** (older: *OAuth consent screen → Publishing status*): the status must be
   **In production**, not *Testing* (see the next section; this is the one that bites).
4. Nothing to restart: the next consent screen lists the new scopes. People who linked the calendar earlier are asked
   again **only for the new scopes** (incremental authorization), on the same account.

The exact menu names change between console versions; the three things to find are *Gmail API enabled*, *the
`gmail.readonly` scope on the consent screen* and *publishing status In production*. (Menu names were not re-checked
against Google's own documentation while writing this; the facts below are the ones that matter.)

## A second OAuth client dedicated to ERI Mail (optional, ERI Mail M5)

By default Gmail rides on the same Google client as the calendar. For ERI Mail you can give Gmail **its own client**, so its
consent screen, its user cap and its verification state do not depend on the calendar's. It is off until you set it:

1. In the same Google Cloud project create a second OAuth client of type *Web application*. Register the **same redirect URI**
   as the first one (`GET /v1/google/setup` prints it) and keep the Gmail scopes of the section above on the consent screen.
2. Give eri-brain-api `GOOGLE_MAIL_OAUTH_CLIENT_ID` and `GOOGLE_MAIL_OAUTH_CLIENT_SECRET_FILE` (or `GOOGLE_MAIL_OAUTH_CLIENT_SECRET`).
   Never put them in the repository. `GET /v1/google/setup` then shows `mail_client_available: true` (never a value).
3. Once set, every `gmail_*` consent goes through the mail client and every other feature (calendar, Drive) through the first
   one; asking for both in one consent is refused (`google.mixed_clients`, 422). The two grants of one Google account live in
   the same sealed record (`refresh_token` and `refresh_token_mail`) and end together on disconnect.
4. **Existing Gmail grants are not migrated** (a refresh token cannot change client): an account connected earlier keeps
   working on the first client until the person presses *Allow ERI to read this Gmail* again, which asks the mail client.
   Each use takes the token of the grant that holds its scope: a first mail-client consent for only `gmail.send` leaves reading
   (and IMAP, which is asked alone) on the first client's grant; the mail client's grant records what it holds (`scope_mail`).
5. A refused mail grant flags the account (needs reauth) only when the account has no other working grant; if the calendar
   still works, the mail calls answer 409 `google.needs_reauth` and the calendar sync keeps running.

With the two variables unset nothing changes. Rolling back = unset them: accounts that hold a mail-client token fall back to
the first client's token if they also have one, otherwise they must be connected again.

## The critical gotchas

**`gmail.readonly` is a *restricted* scope** in Google's classification (reading the content of mail), stricter
than the *sensitive* calendar scopes.

**Testing status: refresh tokens expire after 7 days.** An external app left in *Testing* gets refresh tokens that
die after 7 days when it asks for more than name, e-mail and profile. The symptom is exactly «it worked last week»:
the account turns to *needs reconnect* (`invalid_grant`), ERI notifies the person once, and the mailbox disappears from
the tools until they press **Reconnect**. For a personal or family install set the consent screen to **In production**.

**In production, unverified: acceptable for you and your family, with limits.**
- Google shows a «Google hasn't verified this app» warning; the person clicks *Advanced → continue*. Fine for the
  owner and the people they invite.
- Google caps an unverified app at **100 users**. That is the planning figure used here; the calendar guide
  ([google-calendar-mirror.md](google-calendar-mirror.md)) could not confirm it from Google's own documentation, so check the
  current rule before relying on it. A self-hosted family or a small team is far below it either way.
- **Public distribution is different.** Offering this to more than 100 users requires Google's **app verification**
  and, for restricted scopes, a **third-party security assessment** (CASA). Expect cost and weeks of review
  (secondary sources; not verified here); this project does not run that process. **So the public release of ERI does not ship a shared Google client**: each
  self-hoster brings their own OAuth client (this guide), or their people use an app password. State this to anyone
  you onboard.

Other documented reasons a connection stops working: the person removes ERI in their Google account (Security → third-party
access), six months without use, an administrator restriction on the Google Workspace domain, and (Google documents this for
tokens that include Gmail scopes) a **change of the Google password**. In every case ERI marks the account *needs reconnect*,
never crashes, and keeps the calendar mirror's settings.

## What the person does and sees

Settings → Connections → **Mail** → *Connect with Google*:

1. No Google account linked yet: **Connect with Google** opens Google's consent screen asking for mail only.
2. A Google account already linked for the calendar: **Allow ERI to read this Gmail**. Google asks only for the new
   permission, on the same account.
3. Keep **«View your email messages and settings»** ticked. Google lets people untick individual boxes (granular
   consent). If it is unticked ERI says so plainly («Google did not give ERI permission to read your Gmail: tick …»),
   stores nothing new and leaves the existing connection exactly as it was.
4. The card shows, per Google account, which features are on: **Calendar**, **Mail (read only)**.
5. **Stop mail access** turns the mail off at once and leaves the calendar alone. Google keeps the permission listed
   until the person removes ERI in their Google account; the card says so.
6. **Disconnect Google account** revokes the *whole* grant at Google (calendar and mail), because Google revokes per
   account and client, not per scope. The card warns about it before.

The Gmail mailbox then appears in `mail_accounts` next to the IMAP ones, as `gmail-<6 hex>` (the person's address is its label),
marked read only. `mail_search`, `mail_read`, `mail_triage` and `mail_save_attachments` work on it; `mail_send` refuses it unless the same address also has an app password (then the e-mail card sends through that, and the mailbox is still listed once).

## Quota and rate limits

Gmail's per-user limits are generous for this use, and ERI is gentle: at most 5 requests in flight, pages of up to 100
ids, `format=metadata` with only the headers triage needs, and exponential backoff with jitter honouring `Retry-After` (concurrency `GMAIL_API_CONCURRENCY`, default 8; a throttled triage scan returns partial results with a note) on HTTP 429 and on 403
`rateLimitExceeded` / `userRateLimitExceeded`. Gmail's batch endpoint is **not** used on purpose: it is a multipart `POST`, and
this client never issues anything but `GET`. After four tries a rate limit becomes a plain message to the person, not a loop.
Incremental sync uses `history.list` from a stored `historyId`; Google answers **404** for a history id that is too old, and
ERI then does a full resync instead of failing.

## Troubleshooting

| What you see | Cause | Fix |
|---|---|---|
| «the Gmail API is not enabled in the Google Cloud project» | step 1 skipped (`accessNotConfigured`) | enable the Gmail API in the project that owns the OAuth client |
| Google refuses the sign-in with *access blocked / app not configured for this scope* | scope not on the consent screen | step 2 |
| «Google no longer accepts this connection: reconnect» after about a week | project still in *Testing* | step 3, then the person presses Reconnect |
| «Google did not give ERI permission to read your Gmail» | the mail box was unticked | connect again and keep it ticked |
| 403 `insufficientPermissions` | the grant has no mail scope (connected before, never allowed) | **Allow ERI to read this Gmail** |
| the mailbox is missing from `mail_accounts` | the person pressed *Stop mail access*, or eri-brain-api could not be reached | allow it again; check eri-brain-api |

## Rolling back

- One person: **Stop mail access**, then optionally remove ERI in their Google account.
- Everyone: remove `gmail.readonly` from the consent screen, or disable the Gmail API. No migration was added: the feature is a row in
  `brain_google_features` (`feature = 'gmail_readonly'`); `DELETE FROM brain_google_features WHERE feature='gmail_readonly'` forgets all of
  them. The calendar is untouched.

## Not verified

Written and tested against fakes (no Google account, no real mail): the consent screen wording, the exact console menu names, whether an
unverified production app's refresh tokens live indefinitely, and Google's quotas for a real mailbox were **not** observed here.

## 310. Google calendar mirror (2026-11-17, branch `feat/google-calendar-connect`)

What this section decides or specifies, in a few lines: who calls what, what
the server answers, what the apps must do. Say what is NOT done, on purpose.

### 310.1 Contract

### 310.2 Tests and what is verified


### 310.7 The sync worker (`google_worker.py`, `google_sync.py`, `google_ics.py`, `google_dav.py`)

**Where.** Inside mem0-api, one asyncio task, opt-in (Google configured, connector key present, `GOOGLE_SYNC` not `0`), a failure in it never
stops the API. mem0-ingest was the first idea; mem0-api wins because the refresh token stays in the service that holds the key, and the
person's Nextcloud connection (`service_config`) and Postgres are already there. Blocking SQL runs in a thread; a PG lease
(`FOR UPDATE SKIP LOCKED` + `lease_until`) means several processes never sync the same calendar. Cadence `INTERVAL_S` = 15 min per calendar.

**Pull.** `events.list` with `showDeleted=true`, `singleEvents=false`; first run (or after `410`) a full sync, later runs
`syncToken`; all pages are read and applied before the token is saved, so a crash resumes (idempotent). Google's events are stored in
`brain_google_events` because a series is ONE resource: when only an exception changes the whole series is rebuilt.
Rate limits: `429` and `403` with reason `rateLimitExceeded`/`userRateLimitExceeded`/`quotaExceeded` back off exponentially inside the call
and then reschedule the calendar (`google.rate_limited`); any other `403` is `google.forbidden` for THAT calendar only.

**Push, to the person's own Nextcloud** (their `caldav` row, else their `nextcloud` row; the environment account only for `CALDAV_OWNER` when that is a person, not the shared
scope. Refused with `nextcloud.shared_account` when the connection is flagged `shared_account`, the person is in `NC_SHARED_ACCOUNTS`, or it
resolves to the environment account without being its owner: the ingest files that calendar under the shared scope and the events would
become visible to everybody. No connection: `nextcloud.not_linked`).
- The calendar is created by the mirror (`MKCALENDAR`, slug `google-<account>-<hash>`, name «Google – <name>») and recorded; every DAV path is
  built from a slug that matches that shape (`SLUG_RX`), so no other calendar of the person can be written or deleted, including on
  «remove mirrored calendars». An existing calendar can never be the target.
- One `.ics` per series (`g-<hash>.ics`): master + exceptions with `RECURRENCE-ID`, cancelled instances as `EXDATE`, a standalone exception
  when its master is not visible, all-day as `VALUE=DATE`, `TZID` + `VTIMEZONE` for zoned times, explicit reminders as `VALARM DISPLAY`
  (Google's default reminders are not copied). **No `ORGANIZER`/`ATTENDEE`** (Nextcloud scheduling would e-mail real people): organiser and
  attendees are text in `DESCRIPTION`. Output is deterministic (hash), so unchanged events are never rewritten.
- ETags: Nextcloud normalises the text and may omit the ETag on `PUT`, so one `PROPFIND` after the writes records the ETag of the objects
  just written (and only those).
- **Reconcile** (every 6 h, after a full sync, after any failure): objects in the calendar that we did not write are deleted, objects that are
  missing, edited (ETag changed) or failed are written again. This is what makes an edit in the mirror revert. If the person deleted the
  calendar it is created again and refilled.
- Per-event failure does not stop the calendar (`dav.partial`, retried by the next reconcile); per-calendar failure does not stop the others.

**Status.** Per calendar: `last_sync`, `next_sync`, `last_error` (a stable code: `google.forbidden`, `google.rate_limited`,
`google.needs_reauth`, `nextcloud.not_linked`, `dav.partial`, `dav.put`, `internal`…), `event_count`, `fail_count` (backoff 2 min … 1 h).
**Needs reconnect:** `invalid_grant` on a refresh sets the account `needs_reauth`, skips it, and sends ONE notification
(`POST /v1/internal/notify` on brain-assist, internal token, the person's own channel preferences; `reauth_notified` dedupes) with a link to
Settings → Connected modules → Google. Reconnecting clears the flag; the choices and the mirrored calendars stay. Not done on purpose: a row
in the §107 integrations list (brain-assist), and a Prometheus metric: the card and the push are the signals in this version.
**Removal.** `DELETE …/google/accounts/<id>?mirrors=remove` flags the calendars `removing`; the worker deletes the Nextcloud calendar (only a
slug it created) and then the rows. `mirrors=keep` drops the rows and leaves Nextcloud as it is.
Unticking a calendar stops its sync and leaves what was mirrored.

**Logs.** httpx logs every request URL at INFO: lines naming `googleapis.com`, `accounts.google.com` or `/remote.php/dav/` are filtered out
(calendar ids are e-mail addresses). No token appears in any message.

**Tests.** `test_google_sync.py` (fake Google events API with pagination, sync tokens, 410, 429/403; fake Nextcloud that normalises and
changes ETags; full/incremental/idempotent, recurrence+exception, reconcile revert, calendar recreated, partial failures, crash resume,
needs-reauth + one notification + isolation between people, rate limits, removal safety, slug guard, no secret in logs),
`test_google_ics.py`, `brain-assist/tests/test_internal.py` (notify), `pg_google_check.py` (the worker SQL on a real Postgres).
NOT verified: a real Google, a real Nextcloud (the fake imitates Sabre's behaviours we know: one UID per resource, ETag change on write); Nextcloud's
calendar trashbin may block `MKCALENDAR` on a slug the person deleted; Sabre's real handling of the RECURRENCE-ID/EXDATE output.
The worker runs whenever `GOOGLE_SYNC` is not `0` and Google + the connector key are configured (not tied to `BRAIN_WARMUP`). A failed
«reconnect» push is retried hourly (`reauth_notified`); `GET /v1/google/setup` shows `notify_ready`/`sync_enabled`. Reconnecting reschedules the
account's parked calendars at once. Google descriptions that are HTML are reduced to text.
Migration `0016_google_sync_state`: three columns on a 0015 table.

### 310.8 The dashboard card (`js/tabs/google-connect.js`, `google-connect-model.js`, `google-return.js`)

Settings → I miei collegamenti → «Google calendars», for **every** person, about their OWN accounts only (the card is not drawn when an
administrator looks at somebody else; the server would refuse anyway, §310.2). Calls mem0-api through `/api/v1/users/<me>/google…`.

- **Connect / reconnect**: `POST …/connect` → the browser goes to Google; the state is also kept in this tab's `sessionStorage`, so a return whose
  state this tab did not start is refused before any request (a second, client-side binding on top of the server's). The return lands on the
  dashboard root with `?code=&state=gg1.…`; `google-return.js` is the only handler that claims `gg1.` (GitHub's `gh1.` and the MCP sources' `mo1.`
  keep theirs), moves it to `sessionStorage`, removes `code state scope authuser prompt error hd` from the address and the history, opens the section.
- **Per account**: the e-mail (its owner only), a plain-language state (mirroring / first sync pending / pick calendars / some calendars failed /
  «Google no longer lets ERI read this account»), one checkbox per Google calendar (the primary one is on by default; Holidays, Birthdays and the
  like are offered, off), an editable name per calendar (shown in Nextcloud as «Google – <name>»; an existing Nextcloud calendar cannot be picked),
  «Save choices», «Sync now», «Reload calendar list», «Reconnect» (when it needs it), «Disconnect» with the choice to keep or remove the mirrored
  calendars. Each calendar line shows the last sync («3 min ago»), the event count and, when something failed, a sentence for the stable code
  (`google.forbidden`, `nextcloud.shared_account`, `dav.partial`…); an unknown code degrades to a generic sentence, never to the raw code.
- **States of the card itself**: not set up on this server, no connector key, no accounts yet (empty state with the button), and on the LAN admin port
  `google.web_only` explained in words. Administrators get a collapsible «Google setup» note: the exact redirect URI and whether client, secret,
  notifications and sync are all on.
- **A11y / layout**: labels tied to inputs, `role="status"` on every state line, `aria-expanded` on Disconnect, disabled (not hidden) name inputs for
  unticked calendars so rows do not jump; the section reserves its height while loading. it/en strings under `tab.sistema.google.*` and
  `error.google.*` (the `account_limit` / `pending_limit` codes avoid the linter's plural suffixes).
- **Tests**: `mem0-dashboard/tests/google-connect.test.mjs` (return parsing and cleaning, other providers' states not claimed, state/error wording,
  choices body), `assist-allowlist.test.mjs` (the card's calls), `ui-lint` and `i18n-lint` clean. A node smoke render with a fake API was checked for
  escaping (a calendar named `<script>` is shown as text). NOT verified in a real browser against a real Google.

### 310.9 Mobile and the integrations list

Settings are edited on the web only (§107), so the apps need no editor. `GET /v1/integrations` now carries a `google` row («Calendari Google»,
`settings.links`, focus `google`, web link `/?settings=collegamenti&focus=google`, which opens the card): mem0-api's `/v1/internal/integrations` adds
`google: {available, accounts, needs_reauth, errors}` (counts only), brain-assist turns it into `off` / `connected` / `needs_action`
(`needs_reauth`, `sync_errors`); no row at all where Google is not offered. The «needs reconnect» push carries the same link as `deep_link`.
Connecting itself happens in a browser (Google's consent screen, then the dashboard's address); no in-app web view is needed.

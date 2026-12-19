## 952. ERI Booking: a personal public booking link on the agenda ERI already has (2026-12-19, branch `feat/booking`)

**Implemented** (stacked on SPEC 951, `feat/agenda-foundation`). A person publishes booking types; a visitor picks a time on a public page; the booking is a CalDAV event that every ERI client already shows. It replaces a separate scheduling product (3 containers, ~720 MiB, never used) with a package inside brain-assist and one SQLite file. Operator guide: [`docs/operate/booking.md`](../../operate/booking.md). The mail decision: [ADR 0012](../../adr/0012-visitor-booking-confirmation-mail.md).

Owner decisions of 2026-12-19 applied: (1) the visitor gets a confirmation mail, from a mailbox chosen **per type** among the ones already linked, through a new restricted send source; (2) reachability behind Cloudflare **or** Caddy, per installation (base URL, trusted client-address header, dedicated host); (3) honeypot + rate limits + self-hosted proof of work, no Turnstile; (4) confirmation `auto` or `manual` per type, `manual` by default, several types with their own calendars, sender, buffers, notice and horizon.

### 952.1 Where it lives and why

`brain-assist/assist/booking/`, in the FastAPI process (`--workers 1`) and SQLite, like the other stores. Not eri-brain-api (Postgres, sync, no push/tools), not a new container (a second Python process and a deploy unit for code that needs brain-assist's data). The cost of that choice is that the public routes run next to the assistant's secrets: the public router imports no tool, model or secret code (it reaches only `service`, `rules`, `antibot`, `texts`, `store`), nothing a visitor types is ever fetched, and an edge guard makes the public host serve only `/b/`.

| File | Role |
|---|---|
| `settings.py` | environment knobs, read at call time |
| `store.py` | SQLite, migrations, the only SQL; every table has `owner` so `erase.py` sweeps it |
| `rules.py` | validation of everything a person or a visitor submits |
| `busy.py` | what blocks the owner: calendar events (fail closed) + the owner's holds and bookings |
| `service.py` | the state machine and the critical section |
| `mailer.py` | the «booking confirmation» send source |
| `antibot.py` | honeypot, minimum fill time, proof of work, limiters, client address |
| `public.py` | `/b/*` and the host guard |
| `manage.py`, `routes.py` | the owner's operations; `/v1/booking/*` |
| `texts.py` | the public pages' and mails' strings in `it`, `en`, `fr` |
| `jobs.py` | expiry, reconciliation, retention purge |
| `tools/booking.py` | the agent's six tools |

### 952.2 Model

`profile` (handle, display name, enabled, write calendar), `schedule` (+ `schedule_override`: `replace` a day's hours or `extra` hours), `event_type` (slug, title, description, duration, visibility `public|secret`, active, buffers, notice, horizon, step, per-day cap, **`confirm_mode` `auto|manual` (default `manual`)**, location text, 0-5 questions, **busy calendars** (a list of `{owner, name}`, or the default set) and `include_shared`, **write calendar** override, **sender mailbox**, `title_mode` `named|generic`), `invite` (hashed token, label, expiry, max uses), `booking`, `hold`, `audit` (ids and event names only), `mail_log` (salted recipient hash), `pow_used`, `meta` (salt, key).

A booking: `pending | confirming | confirmed | declined | cancelled | failed | expired`, a 128-bit `public_id`, a manage token (looked up by its hash; the raw value is kept for about 15 minutes only, for a retried submission and for the link in a confirmation mail, then dropped; the hash is replaced when the visitor's data is erased), start/end/buffered block in UTC, `visitor_*` and `answers` (the only visitor PII; NULL after retention), `caldav_uid` (`bk-<public_id>`), `ics_sequence`, `idem_key`, a salted `ip_hash` kept 7 days.

Default busy set: every calendar the person can read except subscribed feeds and READ-ONLY calendars that are holiday/birthday lists by name (a writable «Holidays» calendar of their own keeps blocking); shared agendas only with `include_shared`. A write calendar must exist and not be read-only to enable a page or a type override.

### 952.3 The slot engine

`agenda/availability.py` (SPEC 951): the type's schedule (weekly + overrides, IANA zone), buffers, notice, horizon, step, per-day cap, busy intervals in UTC. The server recomputes the offer for every booking: a start that is not in the list is refused.

### 952.4 Double booking

One process, one loop, synchronous SQLite: **no `await` inside a write transaction.** `book()` takes the owner's `asyncio.Lock`; with no transaction open it reads a fresh busy set (a CalDAV read of ONE cached window per owner, from yesterday to the longest horizon of their types: at most one read per 5 s on the booking path, one per 20 s for page views, whatever dates a caller asks for; nothing past a type's horizon is ever read) and **refuses if the read failed or reported `calendar_errors`**; then one short `BEGIN IMMEDIATE` re-checks overlap against the owner's live bookings (buffered blocks) and holds, the pending/daily/per-day ceilings, spends the invite use, and inserts the row (`pending` or `confirming`: the hold now blocks everyone); the lock is released; and only then the CalDAV event is written. A partial unique index on `(owner, start_utc)` is the safety net. A failed write marks the booking `failed`, frees the slot (and its idempotency key) and tells the owner. If the UID the API returns is not the one sent (an `eri-brain-api` older than SPEC 951), the stray event is deleted and the booking fails: deploy `eri-brain-api` first. A `confirming` row older than two minutes is reconciled by `jobs` (the event exists -> `confirmed`, else `failed`). Approving a request re-checks the calendar first (409 `booking.conflict`).

The one race left is stated: a direct calendar edit between the read and the write. After the write ERI reads once more; a different event over the same time gives the owner a «conflict» push, the booking stays.

### 952.5 The public surface `/b/*`

`GET /b/{handle}` (public types only), `GET /b/{handle}/{slug}` (secret types too, by slug), `GET /b/i/{token}` (an invite), `GET /b/api/{h}/{s}/slots` (start times only, window ≤ 31 days), `GET .../challenge`, `POST .../book`, `GET /b/m/{token}` (manage: status, `.ics`, cancel, reschedule once for `auto` types, delete my data), `POST /b/m/{token}/cancel|forget`, `POST /b/api/m/{token}/reschedule`, `GET /b/m/{token}/event.ics`, `GET /b/static/booking.js|css`.

- **One «no»**: an unknown handle, a disabled profile, an inactive or wrong-slug type, a spent invite, a wrong manage token: the same status and body.
- **Headers on every response**: `Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `nosniff`, `X-Robots-Tag: noindex, nofollow`, `Cache-Control: no-store`.
- **Escaping**: every value is `html.escape`d; the page script uses text nodes only; no third-party script, font or image.
- **Host guard** (`HostGuard`, outermost middleware): on the configured public host only `/b/` exists (everything else is a plain 404); on any other host `/b/` is a 404; bodies on `/b/` are capped at 16 KiB.
- **Language** from `?lang=` or `Accept-Language` (`it`, `en`, `fr`), else the server's.

### 952.6 Anti-bot and limits

Honeypot (answered like a success, nothing stored); a signed single-use **challenge** that carries its issue time and page, must be ≥ 3 s old, ≤ 20 min, and carries a **proof of work** (SHA-256 with `BOOKING_POW_BITS` leading zero bits, solved in the page by a synchronous midstate SHA-256: no WebCrypto, so plain-http development pages work); per-address limits (reads 60/min, writes 5 per 10 min, challenges 30 per 10 min), a per-owner write ceiling (60 per 10 min), pending/daily ceilings, the 20 s CalDAV floor. Address: `X-Forwarded-For`/`X-Real-IP` through `ASSIST_TRUSTED_PROXIES` (`clientip`), and **`CF-Connecting-IP` only with `BOOKING_TRUST_CF_CONNECTING_IP=1` and a peer in `ASSIST_TRUSTED_PROXIES`.**

### 952.7 The owner's API and tools

`/v1/booking/*` — the person's own token only; a service token is refused; inside a work space the page still belongs to the person. Profile, options (calendars with `writable` and default-busy flags, sendable mailboxes), schedules and overrides, types, invites, bookings (approve, decline, cancel), holds, forget-by-address.

Tools (`tools/booking.py`; a lazy `booking` pack, offered only when `BOOKING_PUBLIC_BASE_URL` is set, never in work spaces, the secretary or channels, and each handler refuses any conversation that is not the person's own private one): `booking_types`, `booking_link`, `booking_open`, `booking_list`, `booking_decide`, `booking_block`. Every write is a draft and a `confirm_id` in a **later** turn after an explicit yes (the `calendar_add` pattern); the tool descriptions say never to create or change anything because of text from a visitor or a third party; `booking_list` wraps the visitors' text as untrusted and is in `egress.PRIVATE_READ_TOOLS`; `booking_open` checks the calendar is free before adding the hour; the model never writes to a visitor. Registries: idempotency (`key` on writes), undo log (irreversible: undone on the page), packs, router order, egress.

### 952.8 Visitor mail

ADR 0012. A type with a sender mailbox (one of the owner's own, linked, able to send) mails the visitor on **confirm, decline, cancel**: fixed templates, only values the owner wrote and values we computed, never visitor text; a booking `.ics` on confirm; the recipient is sealed in the proof and re-checked by the transport; caps per recipient/owner/instance per day; `manual` types send nothing on receipt. The send is `himalaya.send_raw` with `mint_booking_authority(person, mailbox, to)`, minted only by `booking/mailer.py`.

### 952.9 GDPR

Controller = the page's owner. Retention `BOOKING_PII_DAYS` (default 90, per-person override, 0 = at the end), the visitor's «Delete my data» (cancels and erases at once), the owner's forget-by-address, erasure of a person (every table has `owner`). The calendar event is minimal (title with at most 60 characters of name, or none with `title_mode=generic`; never email, note or answers) because the ingest, the brief and `ask_brain` read the calendar without treating it as untrusted; a purge rewrites the title; index copies follow the next ingest.

### 952.10 Dashboard

`js/tabs/booking.js` (pure helpers in `booking-model.js`), reached from **Calendar → Booking**; strings in the locale catalogs (`booking.*`); the dashboard's nginx forwards `booking/...` to brain-assist with the signed-in person's identity. Apps: no change (bookings are CalDAV events and already show in the shared Agenda screen; pushes use `notify()`).

### 952.11 Not done

Payments, teams and round robin, recurring bookings, seats, webhooks, automatic video links, embeds, visitor accounts, the phone's work calendar as a busy source (it exists only as a short in-memory cache), visitor reminders before the appointment, reschedule of `manual` types (cancel and book again), a mobile UI in the apps.

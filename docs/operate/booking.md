# ERI Booking: a public booking link

A person publishes **booking types** («Intro call, 30 min», «Dinner»); a visitor opens `https://<your-booking-host>/b/<handle>/<slug>`, picks a time and the booking becomes an event in the person's calendar. Contract: [SPEC 952](../brain-assist/spec/0952-booking.md); the foundations in the agenda: [SPEC 951](../brain-assist/spec/0951-agenda-foundation.md); the mail decision: [ADR 0012](../adr/0012-visitor-booking-confirmation-mail.md).

Nothing is public until **you** (the operator) set `BOOKING_PUBLIC_BASE_URL` and the person enables their page. No new container: it runs inside `brain-assist`, with one SQLite file (`/data/booking.sqlite`). The agent's booking tools are offered only when that address is set.

**Deploy order: `eri-brain-api` first** (the agenda foundation, [SPEC 951](../brain-assist/spec/0951-agenda-foundation.md)), then `brain-assist`. An older `eri-brain-api` ignores the event UID and calendar owner the booking sends; brain-assist notices (the UID it gets back differs), removes the stray event and fails the booking rather than keep one it could not find again.

## 1. What the person does

In the dashboard, **Calendar → Booking** (or by asking ERI, which always drafts and waits for a yes):

1. choose a **handle** and a **calendar the bookings are written to** (one that is not read-only), then switch the page on;
2. set the **hours** (weekly windows and a time zone; one-day overrides: day off, other hours, an extra hour);
3. create **types**: title, length, buffers, minimum notice, how far ahead, location text, 0-5 questions, **confirmation `manual` (default) or `auto`**, which calendars make them busy, which calendar the booking goes to, and optionally a **sender mailbox** for the visitor's confirmation mail;
4. copy the link, or make a private **invite** link (one use, expires) for a type;
5. approve or decline requests (a push arrives).

By default the busy set is **every calendar the person can read except** subscribed feeds (holidays, birthdays) and calendars that are plainly holiday or birthday lists by name; **shared agendas are left out** unless the type opts in. A calendar is identified by `(owner, name)`.

## 2. Reaching the page: two options

Both serve **only `/b/*`** on a **dedicated host**. Never publish the dashboard (its nginx injects administrator rights on the LAN port) or the assistant's own host.

Set on `brain-assist`:

```
BOOKING_PUBLIC_BASE_URL=https://book.example.org      # the origin links are built from; never taken from a request
# BOOKING_PUBLIC_HOST=book.example.org                # default: the host of the base URL
```

With a public host set, `brain-assist` answers **404 to everything but `/b/` on that host** and **404 to `/b/` on every other host**: a proxy mistake cannot expose the rest of the API. (`BOOKING_ALLOW_ANY_HOST=1` lifts the host rule for local development only.)

### Option A: Caddy (or another reverse proxy) directly

```caddyfile
book.example.org {
    @booking path /b/*
    handle @booking {
        reverse_proxy brain-assist:8790
    }
    handle {
        respond 404
    }
}
```

Per-address limits need the real client address. Tell `brain-assist` which proxy to believe and make the proxy overwrite the header:

```
ASSIST_TRUSTED_PROXIES=<the proxy's address or network>     # comma separated; empty = believe nobody
```

and in Caddy, `header_up X-Forwarded-For {remote_host}` (Caddy replaces the client's value). Without this every visitor shares one bucket: a spray locks everyone out.

### Option B: a Cloudflare tunnel

Point the tunnel's public hostname at the same service, with an ingress rule that is path-restricted if you can (`path: ^/b/`). Behind the tunnel the socket peer is the tunnel, so the real address is only in `CF-Connecting-IP`. It is believed **only when you say so and only from your tunnel/proxy**:

```
ASSIST_TRUSTED_PROXIES=<the address or network cloudflared connects from>
BOOKING_TRUST_CF_CONNECTING_IP=1
```

If the tunnel ends at Caddy first, let Caddy carry it (`trusted_proxies` with Cloudflare's ranges and `client_ip_headers CF-Connecting-IP`) and use Option A's settings for `brain-assist`. Test it: from outside, `curl -s https://book.example.org/b/<handle>` works, `curl -si https://book.example.org/health` is a 404, and a sixth booking POST from one address in ten minutes is a 429.

A header that is not configured, or comes from an address that is not a trusted proxy, is ignored: it is attacker-controlled.

## 3. Anti-abuse (nothing leaves your server)

| Layer | What | Switch |
|---|---|---|
| Honeypot | a hidden field; filled = a bot, answered like a success, nothing stored | always on |
| Minimum fill time + proof of work | a signed challenge, single use, 20 min life, solved in the browser in a fraction of a second (self-hosted; no Turnstile, no third party) | `BOOKING_POW=0` turns the work off, `BOOKING_POW_BITS` (default 18) sets its cost |
| Rate limits | per address (read 60/min, write 5 per 10 min) and per owner (60 writes per 10 min) | `BOOKING_RATE_READ_PER_MIN`, `BOOKING_RATE_WRITE_PER_10MIN`, `BOOKING_RATE_WRITE_OWNER_PER_10MIN`, `BOOKING_RATE_CHALLENGE_PER_10MIN` |
| Ceilings that need no address | pending requests per owner (default 10), new bookings per owner per day (30), one calendar read per owner per 20 s | `BOOKING_MAX_PENDING`, `BOOKING_MAX_NEW_PER_DAY` |

## 4. Visitor mail

A type with **no sender mailbox never mails** (the default). With one, the visitor gets fixed-template mails on confirm, decline and cancel, from that mailbox, to the address they typed; `manual` types send nothing when a request arrives. Nothing the visitor typed is ever in a mail. Caps per recipient, per owner and per instance, per day. Details and the reasoning: [ADR 0012](../adr/0012-visitor-booking-confirmation-mail.md).

| Variable | Default | Meaning |
|---|---|---|
| `BOOKING_MAIL` | on | instance switch for visitor mail |
| `BOOKING_MAIL_PER_RECIPIENT_DAY` | 3 | mails to one address per day |
| `BOOKING_MAIL_PER_OWNER_DAY` | 30 | mails per owner per day |
| `BOOKING_MAIL_GLOBAL_DAY` | 100 | mails per instance per day |

Mail also needs `BOOKING_PUBLIC_BASE_URL` (the manage link is in the mail).

## 5. Privacy

- The controller is the person who owns the page; ERI is the tool. The form says what is kept, for how long, who sees it and how to delete it.
- Visitor name, email, note and answers live **only** in `/data/booking.sqlite`; they are erased `BOOKING_PII_DAYS` (default 90) after the appointment (a per-person setting overrides), or at once when the visitor presses «Delete my data», or by the owner («forget this address»). The row keeps ids and times.
- The calendar event is **minimal on purpose**: `Booking: <type title> - <first name part, 60 characters>`, the type's location text, a short reference. The calendar is read by the ingest, the brief and `ask_brain`, none of which treats it as untrusted, so the note, email and answers never go there. A type can use `title_mode=generic` (no name at all). Erasing rewrites the event title; copies the document index already took follow at its next cycle.
- The visitor's address is never stored in a log or in the mail log (a salted hash only). Client addresses are stored as a salted hash for 7 days, for abuse review.
- Erasing a person (`/v1/internal/erase`) removes their whole booking setup and bookings: every table carries `owner`.

## 6. Other variables

| Variable | Default | Meaning |
|---|---|---|
| `BOOKING_STORE` | `/data/booking.sqlite` | the store |
| `BOOKING_PENDING_TTL_DAYS` | 7 | a request nobody answers expires |
| `BOOKING_PII_DAYS` | 90 | retention of visitor data after the appointment (0 = at the end) |

## 7. Checks and rollback

- `GET /v1/booking/options` (as the person) lists calendars and sender mailboxes; the page `/b/<handle>` shows the public types only.
- A booking that cannot be written to the calendar is `failed` and its slot is freed; the owner gets a push. A booking left `confirming` by a crash is reconciled within ten minutes.
- One race remains and is stated, not hidden: someone editing the calendar directly between the availability check and the write. After the write ERI reads once more and pushes the owner a «conflict» if a different event overlaps.
- Rollback: unset `BOOKING_PUBLIC_BASE_URL`/`BOOKING_PUBLIC_HOST` (the public routes answer 404 everywhere) or switch the person's page off; the calendar events already written stay as ordinary events. Nothing else changes.

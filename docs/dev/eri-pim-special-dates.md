# ERI PIM: birthdays and special dates as a read-only calendar

State: implemented, flag **off** by default, no deploy. Crates: `rust/crates/eri-pim-dates` (the derivation and its one writer),
the mirror change in `rust/crates/eri-pim-core/src/mirror.rs`, the wiring in `rust/bins/eri-pim/src/main.rs`.

## What a person sees

One calendar per person, **"Birthdays and special dates"** (slug `special-dates`), in the CalDAV home next to the others and in the
plain-file mirror. Its events are all-day and yearly. The phone cannot add, change or delete anything in it (the same read-only
rule as a subscribed feed: `403`), and `MKCALENDAR` cannot create a calendar with that slug.

| Source | Event | UID |
|---|---|---|
| the card's `BDAY` | `Birthday: <name>` | `birthday-<person id>` |
| the card's `ANNIVERSARY` (vCard 4.0) or an Apple `X-ABDATE` labelled as an anniversary | `Anniversary: <name>` | `anniversary-<person id>` |
| a special date of the Brain (`pim.special_date`) | `<label>: <name>` | `special-<special date id>` |

- UIDs and file names (`<uid>.ics`) are made of a kind and a database id, never of a name: a rename changes the title, not the
  identity, and the ids survive `rebuild`.
- A special date with `yearly = false` is one event with no recurrence. A date with an unknown year starts in 2000 (a leap year, so
  29 February exists) and recurs every year; 29 February of a known non-leap year does not exist and is not invented; a series on
  29 February is listed in leap years only.
- A special date that only repeats the card (same month and day, and a label that says birthday or anniversary, or no label) is
  listed once.
- Every object is the same bytes for the same data: a fixed `DTSTAMP`, no clock. The ETag only changes when a date or a name does,
  so a phone is not told to download everything on every poll.

## No invitations, ever

An object has **no** attendee, organiser, alarm or scheduling-method line; it is `TRANSP:TRANSPARENT` (it never blocks time) and
carries `X-ERI-NO-SCHEDULING:TRUE` and `X-ERI-DERIVED:special-dates`. The collection is read-only for every client, so nothing can
add an attendee later. The crate has no mail or network code (the structural test `eri-pim-core/tests/no_send_paths.rs` scans it
like every `eri-pim*` crate). Tests: `rust/crates/eri-pim-dates/tests/special_dates.rs`.

## Who sees what

The calendar belongs to one scope and is never shared (no ACL rows are written): a person sees only the dates of their own contacts.
A retired person (`deleted_at`) has none. A person tagged **`hide-dates`** has none either: the objects leave the calendar and
devices get a normal tombstone through `sync-collection`. Untag them and they come back.

## How it is kept

`eri_pim_dates::reconcile` runs in the service that holds the single-writer lock, every `ERI_PIM_SPECIAL_DATES_INTERVAL` seconds
(default 60, at least 5). It derives the wanted objects from the scope's own `contacts` book, the special dates and the tags,
compares ETags with the stored ones and writes only the difference, in one transaction: one `sync_seq` step and one change-log row
per object. An unchanged calendar costs three reads and no write. It only ever touches the collection with the reserved slug **and**
`source = 'import'`: a calendar a person made with that slug (it exists only if it was created before the slug was reserved) is
left alone.

**Deviation from the P0 text** ("the birthday calendar is derived, read-only, generated per user, never stored"): the objects are
stored as an **index**, like `has_attendees` or `dtstart_utc`: derived, rebuildable, never the truth, never restored from files.
This is what gives CalDAV correct ETags, `calendar-multiget`, `calendar-query` and a real `sync-collection` without a second
code path; the price is a few rows per contact.

With the calendar present, `/v1/calendar` lists the birthdays from it and no longer from the virtual list (they would appear
twice). With the flag off nothing changes: the virtual list stays and the DAV listing has no such calendar.

## Mirror and rebuild

The collection is exported like any calendar: `calendars/<owner>/special-dates/<uid>.ics`, `_all.ics` (importable on a phone or
a desktop in one step) and `manifest.json`. `rebuild` **does not restore it** (`Report.derived_skipped` lists it): cards and special
dates are restored, and the next pass generates the calendar again, with the same UIDs and bytes. The test
`eri-pim-core/tests/derived_calendar.rs` covers export, skip and determinism; `rust/bins/eri-pim/tests/special_dates_pg.rs` covers
the database (it needs `ERI_PIM_TEST_DSN`, as the other service tests).

## Flag

| Variable | Meaning | Default |
|---|---|---|
| `ERI_PIM_SPECIAL_DATES` | run the pass; **off**: the calendar is removed at start (a purge of the derived collection only) | off |
| `ERI_PIM_SPECIAL_DATES_INTERVAL` | seconds between two passes | 60 |

It needs the service itself to be on (`ERI_PIM_ENABLED` and `pim.enabled`).

## Birthday reminders are a per-contact choice

The calendar above shows every birthday as a read-only list. A **reminder** is another thing, and it is the person's choice, contact by
contact: the contact card has the switch **"Remind me of this person's birthday"** (the tag `notifica-compleanno`, set by
`POST /v1/crm/contacts/{id}/birthday-notify`). A contact that has no such switch (every imported contact starts that way) gets **no
reminder anywhere**:

| Place | Rule |
|---|---|
| the daily `compleanni` job (push on the day) | only contacts with the switch |
| the morning briefing (`/v1/today`, `birthdays`) and the app's birthday list (`/birthdays`) | only contacts with the switch (the briefing's "birthdays today" no longer lists everybody) |
| the people proposals (a heads-up some days before) | only contacts with the switch (`/v1/people/signals`: `birthday_in` is null without it) |

The data is the card's `BDAY`; nothing depends on any external CRM.

### A yearly event in the person's own calendar (flag, off by default)

With `BIRTHDAY_CALENDAR_EVENTS=1` on eri-brain-api (and `CRM_BACKEND=pim`, `CALENDAR_BACKEND=pim`), each contact with the switch also
gets **one** yearly all-day event in the person's calendar (`BIRTHDAY_CALENDAR_NAME`, default `Personale`), written through the normal
`/v1/calendar/events` route:

- UID `eri-birthday-<contact id>`: one event per contact, never two; a retry does nothing;
- `Birthday: <name>`, free time (never blocks the day), no alarm: the push of the `compleanni` job is the notification;
- the date changed on the card -> the event is replaced; the switch is turned off (or the birthday is removed) -> the event is deleted;
- only events whose UID starts with `eri-birthday-` are ever touched, so nothing the person wrote is changed;
- it follows the switch at once (the toggle route reconciles that one contact) and the daily `compleanni` job reconciles all of them
  (`POST /v1/crm/birthday-events/sync`, idempotent), so a date edited on a phone shows up the next day at the latest. No new cron line.
- a leap-day birthday gives an event in leap years only (the repeat rule has no "last day of February");
- a missing or read-only calendar is a status in the answer (`calendar.status`), never an error for the switch.

The route `GET /v1/crm/birthdays-today?all=1` (every matching card with a birthday, with `month`, `day`, `year`) is what the reconcile reads, so a
birthday without a year is kept.

If `ERI_PIM_SPECIAL_DATES` is also on, the person sees an opted-in birthday twice (once in the read-only list, once in their calendar):
tag the contact `hide-dates` to leave it out of the list, or keep one of the two flags off.

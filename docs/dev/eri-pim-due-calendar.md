# ERI PIM: task deadlines as a read-only calendar

State: implemented, flag **off** by default, no deploy. Crate `rust/crates/eri-pim-dates` (`due.rs` the pure derivation, `reconcile.rs` the one writer),
the wiring in `rust/bins/eri-pim/src/main.rs`. It is the sibling of the birthday calendar ([eri-pim-special-dates.md](eri-pim-special-dates.md)) and
works the same way.

## What a person sees

One calendar per person, named by `ERI_PIM_DUE_CALENDAR_NAME` (default "Task deadlines"; slug `due-dates`), in the CalDAV home next to the others and in
the plain-file mirror. A phone's calendar app shows a task's due date there, a task app keeps showing the task itself. The phone cannot add, change or
delete anything in it (`403`, the rule of a subscribed feed); `MKCALENDAR` cannot create a calendar with that slug; no sync link can be made on it
(a link needs a writable calendar).

| Task | Event |
|---|---|
| open (no `COMPLETED`, `STATUS` not `COMPLETED`/`CANCELLED`, not 100 %), with a `DUE` | one all-day event on the due day, titled with the task's title |
| done, cancelled, or without a `DUE` | none (the event leaves the calendar with a normal tombstone) |
| repeating (`RRULE` / `RDATE`) | **not listed, and counted** (`skipped_recurring` in the pass statistics). Which occurrence is "the" deadline needs the clock and a rule nobody asked for yet |

- **Day.** A `DUE` that is a date is that date. A UTC date-time is the day in `ERI_PIM_TZ` (the household's zone). A floating or zoned date-time keeps the
  day it was written. All-day events end on the next day (the iCalendar rule).
- **Identity.** The UID and the file name are `due-` plus a hash of (list id, task UID), so a rename of the task changes the title and not the identity, the
  same task UID in two lists is two events, and nothing about the task is readable from the name.
- **Content.** Only the title, `CLASS` (when `PRIVATE` or `CONFIDENTIAL`, so the usual visibility rule applies) and the markers. No notes, no location, no
  alarm, no attendee, no organiser. Always `TRANSP:TRANSPARENT`, `X-ERI-NO-SCHEDULING:TRUE`, `X-ERI-DERIVED:due-dates`, a fixed `DTSTAMP`: the same data
  gives the same bytes, so an ETag changes only when the date or the title does.
- **Never invites.** The crate has no mail or network code (the structural test `eri-pim-core/tests/no_send_paths.rs` scans it like every `eri-pim*`
  crate); an object has no attendee line and the collection is read-only for every client.

## Who sees what

The calendar of a person lists the open dated tasks of the lists they **own** and of the lists **shared with them** (calendar ACL, any role), which is the set their
task app shows. Losing a share removes those events at the next pass. One person never sees a task of a list they cannot read. The collection is owned by
the person and carries no ACL rows of its own.

## Not in the Brain's own calendar API

The calendar is a view for a calendar app on a device. `/v1/calendar` (the assistant, the morning brief, booking, the dashboard) does **not** list it: the
tasks are already their own list there, and showing the deadlines as events would count each one twice and block no time anyway.

## How it is kept

`eri_pim_dates::reconcile_due` runs in the service that holds the single-writer lock, every `ERI_PIM_DUE_CALENDAR_INTERVAL` seconds (default 60, at least 5):
it derives the wanted objects from the person's task lists, compares ETags with the stored ones and writes only the difference, in one transaction (one
`sync_seq` step and one change-log row per object, `changed_by = 'due-dates'`). An unchanged calendar costs the reads and no write. It only ever touches the
collection with the reserved slug **and** `source = 'import'`; a calendar a person made with that slug is left alone. Like the birthday calendar the objects
are stored as an index (derived, rebuildable, never the truth): that gives CalDAV correct ETags, `calendar-multiget` and a real `sync-collection` without a
second code path.

## Mirror and rebuild

Exported like any calendar (`calendars/<owner>/due-dates/<uid>.ics`, `_all.ics`, `manifest.json`); `rebuild` **does not restore it** (`Report.derived_skipped`
lists it); the tasks are restored and the next pass generates it again with the same UIDs and bytes.

## Flags

| Variable | Meaning | Default |
|---|---|---|
| `ERI_PIM_DUE_CALENDAR` | run the pass; **off**: the derived calendars are removed at start (a purge of this collection only; the birthday calendar is not touched) | off |
| `ERI_PIM_DUE_CALENDAR_NAME` | the display name | `Task deadlines` |
| `ERI_PIM_DUE_CALENDAR_INTERVAL` | seconds between two passes | 60 |

It needs the service itself to be on (`ERI_PIM_ENABLED` and `pim.enabled`).

## Tests

`rust/crates/eri-pim-dates/tests/due_dates.rs` (pure: the table above, the day rules, identity, privacy, order) and `rust/bins/eri-pim/tests/due_calendar_pg.rs`
(needs `ERI_PIM_TEST_DSN`: idempotent pass, completion tombstone, shared lists follow the ACL, a person's own collection with the slug is untouched, the purge
removes only this calendar, the mirror carries the files and `rebuild` skips them).

## Not done

Repeating tasks (above); a person's choice to hide a list from the calendar; a per-person on/off (the flag is installation-wide); a deadline calendar for
the owner of a list that nobody else can read is the same calendar, there is no separate "family" one.

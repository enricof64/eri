# ERI PIM: tasks (`VTODO`) over CalDAV

State: tasks are served natively by `eri-pim`. This page says what is guaranteed, what a standard task client does against it, and how to try it for real. Flag-free: tasks need no scheduling and send nothing. Code: `rust/crates/eri-pim-core/src/tasks.rs`, the CalDAV handlers in `rust/bins/eri-pim/src/dav/cal.rs`.

## What is guaranteed

| Area | Behaviour |
|---|---|
| Lists | a list is a calendar whose component set is `VTODO`; a person has `tasks` from the start and makes more with `MKCALENDAR`, renames and recolours with `PROPPATCH`; each is its own collection with its own `sync_seq`, `getctag` and plain-file folder (`calendars/<owner>/<slug>/`) |
| Create, update, complete | `PUT` with `If-None-Match: *` / `If-Match`; `STATUS`, `COMPLETED`, `PERCENT-COMPLETE`, `PRIORITY`, `DTSTART`, `DUE`, `DURATION` are stored exactly as written (the bytes a client sent are the bytes it gets back) |
| Refused on purpose | `DUE` together with `DURATION`; a task that names itself in `RELATED-TO`: `403 valid-calendar-object-resource`. Nothing else about a task is judged (clients disagree about `STATUS` and the order of `DTSTART` and `DUE`) |
| Sub-tasks | `RELATED-TO` (no `RELTYPE` or `PARENT`: the value is the parent's UID; `CHILD`: the value is a child's UID; `SIBLING` is kept and not part of the tree). Stored as written; found with a `prop-filter` on `RELATED-TO`. `eri_pim_core::tasks::tree` builds the tree of a list: a parent outside the list makes a root (nothing is hidden), a cycle is cut once |
| Queries | `calendar-query` with `comp-filter VTODO`, `prop-filter` (`is-not-defined`, `text-match` with `negate-condition`, so "open tasks" is `COMPLETED is-not-defined` or `STATUS` not `COMPLETED`), and the **time-range rule of tasks (RFC 4791 9.9)**, which is not the rule of events: `DUE` alone counts (a task with a due date and no start used to be missing from every range query), `COMPLETED` and `CREATED` count, a task with none of the four is always inside; a task that has only `CREATED` is inside every window after it |
| Recurrence | a weekly task is inside a window when one of its occurrences is (an occurrence is `DTSTART` to `DUE`); doing one occurrence is a `RECURRENCE-ID` override with `STATUS:COMPLETED`, the series and the other occurrences untouched. `eri_pim_core::tasks::complete` builds that object (and completes a plain task); a client that writes its own override is served the same |
| Sync | `sync-collection` per list, with `404` tombstones for deleted tasks and the 403 / 507 behaviour of the other collections; a list's token is not another's |
| Files | one `.ics` per task and a `_all.ics` per list, written through; `rebuild` from the files restores the lists (with their component set), the sub-task links and the recurrence, and the same queries answer the same |

## Not done (said so)

- A time-range **inside a `prop-filter`** (the `COMPLETED` range some clients send) is ignored: the answer is a superset, never fewer tasks.
- Shared task lists use the ACL of the calendar (read / write per person); the sharing and attribution extensions of other servers do not exist here (`DEVIATIONS.md`).
- There is no `/v1` route for tasks: the Brain's task backend is a CalDAV client (`brain-assist/assist/tasks/caldav.py`), replayed by `shared/pim-golden/dav/brain-task-backend.json`.
- `sync-collection` is paged at the service page size (1000): a client that treats a `507` as "start over" restarts on a longer list.

## Tests

- `crates/eri-pim-core/tests/tasks.rs`: the 9.9 table case by case, the tree with dangling links and cycles, completing a task and one occurrence.
- `bins/eri-pim/tests/tasks_dav.rs` (Postgres): a whole session on a list of its own, and the plain files plus a rebuild into a new database.
- `shared/pim-golden/dav/caldav-tasks-client.json` replayed by `tests/dav_interop.rs`: the transcript of a standard tasks client (list discovery, empty first sync, create, sub-task, weekly task, open-task and window queries, complete with `If-Match`, stale `412`, one occurrence done, changes since the token, delete and tombstone, the refusals). **Reconstructed from the documented behaviour of such clients, not recorded from a device.**

## Real-use test plan (a person with a phone, invented tasks)

Preconditions: the PIM service is up, a device token exists (`eri-pim` token command), the DAV listener is reachable from the phone, a throwaway list is used (never the real `tasks` list). Use a standard tasks app on a DAV sync adapter (Android) and a reminders app (iOS or Mac).

1. Add the account; check that both lists appear with their colours and that the throwaway list is task-only (no events offered).
2. Create in the app: a task with a due date; a task with a start and a due date; one with a priority; one with no dates. Check on the server (`GET` of the list's `.ics`, or the plain files) that each is the bytes the app wrote.
3. Create a sub-task in the app; check the child's `.ics` carries `RELATED-TO` with the parent's UID, and that the app shows the nesting after a refresh.
4. Complete the parent: `STATUS:COMPLETED` and `COMPLETED` appear, the task leaves the open list on the other device after one sync.
5. Make a weekly task; complete this week's occurrence only: next week's is still open; the `.ics` has a `RECURRENCE-ID` override.
6. Delete a task on one device; the other loses it at its next sync (the tombstone), the file disappears from the plain files.
7. Edit the same task on two devices before either syncs: the second write gets `412` and the app resolves it (note what it does).
8. Stop the service, delete the database, `rebuild` from the files: lists, tasks, sub-task links and the weekly task are back, devices resync without duplicates.
9. Record anything the app does that the transcript above does not show (a request, a header, a property) and add it to the transcript: that is how it stops being reconstructed.

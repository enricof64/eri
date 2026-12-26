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
- There is no `/v1` route for tasks: the Brain's task backend is a CalDAV client (`brain-assist/assist/tasks/caldav.py`), replayed by `shared/pim-golden/dav/brain-task-backend.json`. With `TASKS_BACKEND=pim` it reaches the DAV listener with its signed actor instead of a device token (next section).
- `sync-collection` is paged at the service page size (1000): a client that treats a `507` as "start over" restarts on a longer list.

## The Brain's task client (signed actor)

`TASKS_BACKEND=pim` (brain-assist) makes eri-pim the task store of **every** person without any per-person connector. The
Brain is not a device, so it does not hold a password or a device token: it signs an actor, per request, as it does for
`/v1/crm` and `/v1/calendar`.

**Choice, and why.** (a) A task surface on the internal API (8800) would have rebuilt in JSON what the CalDAV client already
does (lists, ETags, `If-Match`, `sync-collection`, `multiget`, `MKCALENDAR`), and every task app feature would have had two
implementations. (b) Letting the DAV listener accept the signed actor reuses the store's own rules unchanged: the DAV code
already keys everything on one person (`calendar_at(person, owner, slug)`, `calendars_for(person)`, the ACL roles, the
`owner != me` checks), so isolation and shared lists come from the code phones already rely on. (b) was chosen. The price is
that the DAV code assumed its caller was a device; the points below are where that assumption was removed.

**What the listener accepts.** `Authorization: Basic` with a device token is untouched. A request carrying `X-ERI-Actor*` is
the Brain's task client, and only if all of this holds:

| Rule | Why |
|---|---|
| `ERI_PIM_DAV_ACTOR_ALLOW` is set (empty = off) and the **direct peer** is inside it | a forwarded address cannot claim it; the tailnet range of `ERI_PIM_DAV_ALLOW` does not qualify unless named |
| the signature over method, path as sent, time, request id and actor verifies, inside +-30 s, and is **not seen before** | the verifier of the API (`eri-actorsig`), with its own replay memory; a path or method change breaks it |
| `via` is `brain-tasks`, not an administrator, no impersonator, no `all` scope, and the person may use their own scope | the actor is **only** the person it names: nothing in it widens the reach |
| the person is provisioned | otherwise `403` with `X-Error-Code: pim.person_not_provisioned` on the calendar home: the Brain says so instead of showing "no tasks" |

**Scope of what it can do.** Task lists only: the principal, the address books and every calendar that is not a `VTODO` list
answer `403`; the home listing leaves event calendars out; `MKCALENDAR` is accepted with a `VTODO`-only component set
(plain `MKCALENDAR` would make an event calendar and is refused). Writes are recorded as `brain:<person>` in the change log and use the
scheduling writer `brain-tasks`, which the gate never lets send: tasks imply no message. A person reaches their own lists
and the shared ones their ACL names (a family list shared with write is writable, with read is not); acting as `family`
reaches the family's own lists. Which scopes the Brain may sign for is the Brain's own decision (brain-assist resolves the
caller before it asks for a store), the same trust the adapters of `/v1/crm` place in brain-api.

**On the Brain's side.** `brain-assist/assist/tasks/pimstore.py`: the CalDAV client with `flavor=generic` (no sharing or
activity extensions), the home fixed at `<TASKS_PIM_DAV_URL>/dav/calendars/<person>/`, no discovery, a fresh signature per
request. `resolve.py` consults it first when the flag is on; the cache is keyed by the flag.

Tests: `bins/eri-pim/tests/dav_actor.rs` (Postgres: own lists and nothing else, family ACL write and read-only, no event calendar,
card route or principal, VTODO-only `MKCALENDAR`, replay, stale and future time, path and method binding, tampered actor, a service
or other-purpose actor refused, off unless a range and a secret say so, an unprovisioned person) and
`brain-assist/tests/test_tasks_pim.py` (flag off unchanged, flag on resolves everyone, the external connector ignored and untouched, per-person
isolation, family, a signature per request, the listener's replay and window rules, the `/v1/tasks` routes).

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

# ERI PIM: two-way calendar sync with external calendars

State: **design, adapter interface, engine, CalDAV adapter, Google Calendar API adapter, the change journal, the runner and the TLS transport**
(crate `rust/crates/eri-pim-sync`, pure; the socket side is `eri-connect-http`; the runner is `rust/bins/eri-pim-sync-run`). Operator guide: [operate/pim-calendar-sync.md](../operate/pim-calendar-sync.md). Microsoft
Graph comes next, on top of the interface. Nothing is deployed, every flag defaults to "no writes".

## Decision this implements

Until now an external calendar was a **read-only connector**: ERI pulled it, never changed it (`eri-pim-import`, whose `Method` has
three read verbs). On 2026-12-24 that rule was reversed for calendars: **editing an event in ERI Calendar also edits it on the remote**,
and the other way round. The remote kinds, in order: CalDAV servers, the Google Calendar API, Microsoft Graph.

What does **not** change: contacts stay read-only connectors; the importers (migration, first import, rebuild) still cannot write
anywhere; and ERI never sends an invitation for an event that lives on a remote calendar (see "Invitations").

## Relation to what exists

* `eri-pim-import` (phase 4) is the one-shot **import** path. It keeps `Method = {Get, Propfind, Report}` and its tests; a test now pins
  the three variants (`eri-pim-sync/tests/boundaries.rs`). Sync is a separate crate with its own types; no write verb is added to the
  importers' request type.
* The Python **Google mirror with an opt-in two-way mode** (`eri-brain-api/brain_api/google_twoway.py`, operator guide
  `docs/operate/google-calendar-mirror.md`, SPEC §317) pairs a Google calendar with a calendar of the suite server. It keeps working
  untouched while `CALENDAR_BACKEND=external`. With `CALENDAR_BACKEND=pim` the person's Google link is served by this engine instead,
  against the **native** calendar; the old pairs are not converted and are never handed to the new engine (the old guide already says a
  two-way pair must not go back to a one-way engine). It settled three things this design reuses: the write scope
  (`https://www.googleapis.com/auth/calendar`, second consent, `GOOGLE_WRITE`), the connector-key storage of refresh tokens, and
  `sendUpdates=none` on every write.

## Architecture: Option A, a pure engine

```text
 native calendar (eri-pim API, signed actor)            remote (CalDAV server, Google, Graph)
        ^  |  LocalCalendar port                              ^  |  RemoteCalendar adapter
        |  v                                                  |  v
   +----------------- eri-pim-sync-run (the runner, socket side) -----------------+
   |  loads links, runs the engine per link, owns the transport and the clock       |
   +---------------------------------+---------------------------------------------+
                                     |  calls
                            eri-pim-sync  (this crate: the engine, pure)
```

* **`eri-pim-sync`** (library): types, the adapter trait, the local port, the write grant, and from the next slice the engine itself. It has
  no socket, no HTTP/TLS client, no database driver, no mail crate and does not depend on `eri-pim-store`, `eri-pim-import` or
  `eri-pim-sched`. `tests/boundaries.rs` walks `Cargo.lock` and fails if any of them is reachable.
* **The runner** (`eri-pim-sync-run`, a binary, next slice) is the **one** place that holds both sides: it depends on the engine and on
  `eri-connect-http` (transport), and reaches the native calendar only through the eri-pim HTTP API with the signed actor
  (`eri-actorsig`), never through a database connection. The boundaries tests of `eri-pim-import` keep saying the crates that write the
  database cannot reach a client stack; this design adds no exception to that rule. A new test in the runner's slice asserts that its
  manifest has no database driver.
* **TLS.** The shared transport (`eri-connect-http`) speaks plain `http://` only. Remote calendars are https, so the two-way slice adds a
  TLS transport on the **socket side only** (the rustls + ring stack the workspace already pins, as a feature of `eri-connect-http` or a
  sibling crate). The Google and Graph adapters need it; the CalDAV adapter works behind a TLS-terminating proxy until it exists. It is
  never reachable from the engine or from a crate that writes the database.

## The unit and the link

* **The unit of sync is one iCalendar object**: a UID, its master and every `RECURRENCE-ID` override, with its `VTIMEZONE`s. An adapter
  whose remote stores instances separately groups them on the way in and splits them on the way out; the engine never sees the split.
* **A link** (`LinkConfig`) joins one native calendar to one remote calendar: `enabled` (default off), `direction` `read|write|both`
  (default `read`), `notify` (`suppress`, default, or `remote_schedules`), `invited` (`hold`, default, or `pass_through`),
  `window_back_days` (30), `max_writes_per_run` (200). Enabling a link for write is a per-calendar act of a person, never a default.
* **State** (`LinkState`) per link, kept by the runner: the remote cursor, `first_sync_done`, the local journal position, a per-object
  record (`ObjectLink`: remote id, base version, base hashes per component, echo marker, `outside_window`) and `not_before` for backoff.
  State holds identifiers and hashes, no event text.

## Run algorithm (one link, one run)

1. Refuse to start if the kill switch is set, the link is disabled, or `not_before` is in the future.
2. **Read the remote**: `changes(since cursor, known versions, window)`. An invalid cursor (`SyncTokenInvalid`) becomes a full read. The
   **adapter** reports what changed and what was deleted: `changed` (new or different version) and `removed` (objects of `known` that the
   remote no longer has). The engine reads `removed` only; it never infers a deletion from absence, so an adapter that does a full read
   computes `removed` itself from `known`. `full` is informational.
3. **Read the local journal** after `local_seq`: upserts and tombstones, each with its **origin**.
4. **Classify each object** by comparing the remote version and the local bytes with the base: untouched, remote-only, local-only, both.
5. **Apply remote-only changes locally** (`apply_upsert` / `apply_delete`, origin `Sync`), when the direction reads.
6. **Push local-only changes** (create `If-None-Match`, replace `If-Match`, delete `If-Match`), when a grant can be issued.
7. **Resolve "both"** by the conflict policy below, then apply the outcome on each side that needs it.
8. Persist the new state (cursor, versions, hashes, echo markers, `local_seq`) once, after the run; a run that fails half-way re-runs
   safely because every write is conditional and idempotent by UID.
9. Write one **audit record** (see below).

**First sync never writes.** The first run of a link only reads (and, for a `read`/`both` link, applies locally); it records the base and moves the local journal position to its head, so the events the native calendar already holds are never uploaded by the act of linking (only changes made afterwards are candidates). Where the same UID exists on both sides with different bytes, the remote wins on first contact and the local bytes are kept as a conflict copy. The
grant is not issued until `first_sync_done`. A link switched to write after a long read-only life has already done its first sync; a
**preview** (dry run) is then the required next step before the first real write (the person sees "would create N, update N, delete N").

## The write grant

A write reaches an adapter only with a `WriteGrant`. Every mutating adapter method takes `&WriteGrant`; the only constructor,
`WriteGrant::issue(link, flags, state, mode)`, is checked in this order and returns a stable denial code:

`kill_switch` (the global kill switch is set) > `global_flag_off` (`ERI_PIM_SYNC_WRITE` is not on; default off) > `link_disabled` >
`direction_read` > `first_sync` > `dry_run`.

The type has no `Clone`, `Default` or public field, so an importer, a rebuild, a connector or an agent cannot make one. **The guarantee
text, replacing "no write verbs"**: *write verbs exist only behind a grant issued for a calendar explicitly enabled for write, with the
global flag on; the importers, the first sync and dry runs never receive one.* The importers' `Method` is unchanged; the CalDAV adapter's
`PUT` and `DELETE` live in the sync slice's own request type, buildable only from a grant.

Further limits on writing: `max_writes_per_run`; a **mass-deletion brake** (a run that would delete more than 10 objects or 20 % of the
linked objects, or all of them, is held and reported, never applied: an empty or failed remote listing must not wipe a calendar); and
only calendars the person set up as links are ever touched.

## Invitations: what ERI never does and what it holds

An event with attendees written to a remote calendar can make **the remote server** send invitations or updates. The rules:

1. **ERI sends no invitation for an event on a remote calendar, ever.** `eri-pim-sync` has no mail or scheduling code
   (`eri-pim-core/tests/no_send_paths.rs` scans it like every `eri-pim*` crate). For a remote calendar the remote server schedules; ERI
   moves data.
2. **Imports and data movement never emit invitations**: import, migration, rebuild, restore, replay, conflict resolution and a first sync
   do not write attendee-bearing objects, because they do not write at all (no grant) or carry an origin that cannot (rule 4).
3. **Never write bytes the person did not change.** The engine PUTs the local object as the person left it: no canonicalisation, no
   round trip through a parser, no re-serialisation to "normalise" an echo. A rewrite of an unchanged object on a server that schedules
   automatically is exactly the mass-invitation path.
4. **Only a change of origin `Person` may put an attendee-bearing object on a remote**, and only `Person` and `Agent` (an approved
   proposal) changes are written at all, without attendees for `Agent`. `Import`, `Rebuild` (restore, replay), `Sync` and `Conflict` origins
   **never write to a remote**: data movement does not become a write. Linking a calendar does not upload what the native calendar
   already holds either: only changes journaled after the link are candidates.
5. **Notification is explicit on every write** (`Notify::Suppress | RemoteSchedules`), derived by the engine from the origin and the
   link's `notify` policy; an adapter obeys it and never picks its own default (Google: `sendUpdates=none` for `Suppress`).
6. **When the remote cannot be told to stay quiet** (`Capabilities::can_suppress_notifications == false`, the case of plain CalDAV) and the
   link's policy is not `remote_schedules`, a write of an attendee-bearing object is **held** (`invited = hold`, the default): it is
   listed to the person, and sent only when they confirm that very change (the runner passes the confirmed `(uid, hash of the bytes)` pairs, and `(uid, "delete")` for a deletion, to every run). `invited = pass_through` and `notify = remote_schedules` are
   explicit per-calendar opt-ins that say "this remote may notify the guests"; the decision of 2026-12-24 is that this is allowed (the
   remote schedules and ERI does not duplicate it), and the defaults are the cautious side of it.
7. **A conflict copy is local only** (marked `X-ERI-NO-SYNC:TRUE`, never linked, never pushed); it can never create a second invitation.
8. **A server that already schedules** (a mail-server DAV with automatic scheduling, with hundreds of invited events) is the reason for
   rules 2 and 3 and for "first sync never writes": linking such a calendar for write must show a dry-run before anything moves.
9. The audit record carries **ids only** (below), so no attendee address is ever logged.
10. **Guests written through `/v1/calendar` are held until a person says `send_invitations`** (`SCHEDULE-AGENT=CLIENT` plus the private `X-ERI-HELD`, see the contract, 3.2). They travel as data, with the link's `notify` policy as for every write; a link that lets the remote notify refuses new guests without the flag, and ERI's own gate is never asked on a calendar that writes to a remote one.

## Conflict policy: last writer wins, never silently

Both sides changed the same object since the base (remote version differs from the base, local bytes differ from the base, and they
differ from each other):

* **Three-way merge by component first.** The base keeps a hash per component (the master and each `RECURRENCE-ID` override). If the two
  sides changed *different* components (one edited the master, the other moved one occurrence), the result takes each side's change and
  both are written. Recurrence exceptions are therefore not lost when a phone moves one occurrence while a remote edits the series.
* **Same component on both sides: last writer wins.** The winner is the side with the later `LAST-MODIFIED` (the journal time for the
  local side; the remote's `LAST-MODIFIED`, or the time the run saw the change if it has none). A tie goes to the remote (the person's
  edit will be re-pushed on the next run if they still want it).
* **The loser is kept as a visible conflict copy**: a new local object, title prefixed "Conflict copy: ", with `X-ERI-CONFLICT-OF:<uid>`
  and `X-ERI-NO-SYNC:TRUE`, in the same calendar, origin `Conflict`. It carries no attendees (they are dropped from the copy; the winner
  keeps its own). Nothing is silently discarded; the run's report counts conflicts.
* **A precondition failure** (the remote changed between our read and our write) is a conflict of the same kind: the object is left
  untouched and the cursor is reset, so the next run re-reads it and resolves it with the same rules (a version that moved with no
  change of content just sends the person's bytes again, unchanged).
* **Bytes stay bytes.** Only a three-way merge of two real changes writes a re-serialised object; when one side did not change in
  content, the other side's bytes go out exactly as they are.
* **Delete against edit**: the edit wins. A local delete of an object the remote edited is not pushed and the object comes back locally; a
  remote delete of an object edited locally re-creates it remotely (create `If-None-Match`). Both are counted as `delete_vs_edit`.

## Deletions are tombstones, and they wait

A local delete is a tombstone in the journal until the engine has handled it: the remote object is deleted `If-Match` its base version
(`NotFound` counts as done; a version mismatch is a conflict). A remote deletion (an id in `removed`) deletes
the local object only if the person has not changed it since the base. The mass-deletion brake applies to both directions.

**Grace period** (`LinkConfig.delete_grace_secs`; the runner sets it from `ERI_PIM_SYNC_DELETE_GRACE_SECS`, an hour by default; the engine's own default is 0 =
at once, which is what the older tests pin). A deletion is carried over only once it is old enough:

* a **local** tombstone younger than the period is held: the journal position stays behind it (the mechanism of a held invitation), nothing is sent, the
  report counts `held_grace`. The age is the journal time of the delete (`LocalChange::at`), not the time a run saw it. If the person puts the object back with
  the same bytes, the object compares equal to the base and nothing is ever sent; if the remote edits it meanwhile, the edit wins (delete against edit, above);
* a **remote** deletion is not in the journal, so the state keeps `gone_since[uid]`, the time a run first saw the object missing (ids and times, no text). The
  cursor is reset while an entry is pending, so every run reads the remote in full and sees it again (a delta feed would report a deletion only once). The entry
  is dropped as soon as the object is listed again, is edited here (delete against edit), or the deletion is carried out;
* the brake counts a deletion only when it is due, so an hour of deleting 30 events one at a time does not trip it, and a bulk delete is held by the brake the
  moment it falls due. A dry run reports what is waiting and persists nothing.

**Work calendars** (`LinkConfig.read_only_lock`; the runner sets it for every link whose `remote_ref` is in `ERI_PIM_SYNC_READONLY_REFS`): a hard lock
checked in the write grant (`read_only_lock`, before `direction_read`) and, as a second line, the engine runs the link as `read`. The lock is not a column of the
link on purpose (it would be one more thing a screen could change, and a migration); a per-link role is the clean follow-up.

## Time zones, recurrence, the window

* **Time zones.** Bytes are never rewritten, so an event keeps its `TZID` and its `VTIMEZONE`. Comparison for conflicts is by component
  hash of the bytes, not by instant. When an adapter's remote cannot hold a `VTIMEZONE` (Google, Graph work in IANA names), the adapter
  maps on the way in and out: an unknown name is kept in an `X-ERI-TZID` property so it round-trips; an object whose zone cannot be
  mapped is reported `tz_unmapped` and not written.
* **Recurrence.** The engine does not expand series to sync them: an object is its master plus its overrides. Expansion is only for the
  "in the window" test, with the existing recurrence engine (`eri-pim-core`), the same guards (an unbounded rule is in the window).
* **Window: 30 days back plus everything in the future.** An object whose last occurrence is before `now - 30 days` is `outside_window`:
  remembered, not applied, not written, and its absence from a remote list is never read as a deletion. Older events stay in the archive
  export (`.ics`, read-only), not in the sync.

## Echo suppression

After our own write the remote answers with the new version (or the adapter reads it back). The engine stores `(version, hash of what it
wrote)` in the object's `echo` marker. The next delta that carries exactly that version, or a version whose content hash is the one we
wrote, is **ours** and is not applied back locally, and never pushed again. (A server that normalises our bytes gives a version and a hash we have not seen: it is applied locally once, harmlessly, as a remote change.) Applying a remote
change locally uses origin `Sync`, which the engine never pushes: that is the other half of the loop breaker.

## Rate limits and backoff

`RateLimited { retry_after_secs }` and `Transient` stop the run for that link and set `not_before` (the remote's `Retry-After` when
given, else exponential backoff from 30 s to a cap of 1 h, the runner may add jitter). Within a run requests are paced by the
transport. `Auth` stops the link and raises "reconnect needed" to the person (no retry). Per-link isolation: one link failing never
stops another.

## Switches, dry run, audit

* **Per calendar**: `enabled` and `direction`. Turning a link to `read` stops its writes at once and deletes nothing.
* **Global**: `ERI_PIM_SYNC_WRITE` (off by default) and the **kill switch** `ERI_PIM_SYNC_KILL` (stops reads and writes of every link).
* **Dry run** (`RunMode::DryRun`): computes the whole plan (what would be created, updated, deleted, held, conflicted) and touches nothing,
  locally or remotely; the report is what the person sees before the first write.
* **Audit, ids only**: one record per run with the link id, the mode, the counts (read, applied locally, created, updated, deleted, held,
  conflicts, skipped by reason) and the denial code if any. Per object only the opaque object id and an action code; never a title, a
  place, an address or an attendee.

## Credentials

No new secret storage. CalDAV links reuse the connector secrets already stored for the suite connector (sealed with the connector key, per
person). Google links reuse the **existing OAuth client** and the **sealed refresh tokens** of the Google account link; the write scope
`https://www.googleapis.com/auth/calendar` is the second consent of the existing flow, and a link cannot be set to `write|both` for an
account that has not given it. Microsoft Graph will reuse the connector framework the same way. Tokens reach an adapter as an in-memory
value from the runner; `Debug` never prints them and no error code carries one.

## Adapters

| Adapter | Cursor | Version | Notes |
|---|---|---|---|
| **CalDAV** (done) | sync-token (`sync-collection`) when the server has one, else ctag then an ETag listing | `ETag` | `If-None-Match: *` on create, `If-Match` on replace and delete; `PUT`/`DELETE` only through a grant. Cannot suppress notifications: attendee writes follow rule 6 |
| **Google Calendar API** (done) | `syncToken` (410 -> full read) | event `etag` | instances are separate events: group by `recurringEventId`; `sendUpdates=none` for `Suppress`; `If-Match` on update/patch; reuse the account's OAuth client and sealed tokens |
| **Microsoft Graph** (done) | `calendarView` delta link | `@odata.etag` | same grouping; no suppression switch, so rule 6 applies unless the link opts in; see "The Graph adapter" |

## Slices

1. **Done**: the design, the `eri-pim-sync` crate with the types, `RemoteCalendar`, `LocalCalendar`, `WriteGrant`, a fake adapter in the
   tests, and the boundary tests.
2. **Done**: the engine, the CalDAV adapter, the grant-gated write request, `SyncTransport` for `eri-connect-http`, a fake CalDAV server with
   golden transcripts, and the operator runbook; the "no write verbs" guarantee text and its tests are updated.
3. **Done**: the Google Calendar API adapter (`eri-pim-sync/src/google`), see "The Google adapter" below.
4. **Done**: the eri-pim side of the local port (a change journal with origin on the calendar tables, links, state, audit), the runner, the TLS
   transport. See "The runner and the native side" below.
5. **Done**: the CalDAV connector credentials wired to the runner, with discovery (see "CalDAV in the runner").
6. **Done**: the Microsoft Graph adapter (`eri-pim-sync/src/graph`), see "The Graph adapter" below.
7. **Done**: the web screens for links (Settings > My connections > Calendar sync), see "The web screens" below.
8. **Done**: the deletion grace period and the work-calendar read-only lock (above).
9. **Next, in this order**:
   1. Confirming a held invitation from the web screen (the runner's report holds opaque ids; the screen needs the event, so a route that shows a held change to its
      owner with the hash to confirm).
   2. A per-link `role` (`mirror` | `work`) and a per-link `delete_grace_secs` as columns of `pim.sync_link` (the next free migration number), replacing the
      operator lists of this slice; the web screen shows a work link as locked.
   3. Wiring the Graph adapter into the runner once the Microsoft token route is merged (a link kind and a `TokenSource` over it).
   4. A real first link: a throwaway calendar, a preview read by the owner, then one mirrored calendar two-way with `ERI_PIM_SYNC_WRITE=1`.
   5. Retire the Python Google mirror's two-way pairs for a person whose calendar is served by this engine (it has no `CALENDAR_BACKEND` guard today: see the
      switch readiness report).

## What the owner's rules map to (checked against the code)

| Rule | Where it lives |
|---|---|
| mirrored Gmail calendars sync both ways, only for a calendar the person opted in | one link per calendar (`pim.sync_link`), `enabled` and `direction` default off / `read`; the Google adapter; `GOOGLE_WRITE` and the second consent |
| loop protection by ETag / UID, an echo is never sent back | `ObjectLink.echo` (version + hash of what ERI wrote), `eriUid` / `eriEcho` in the event's private extended properties, `Origin::Sync` for everything applied from the remote (never pushed); `engine.rs` "echo" tests |
| a `mirror_origin` marker | this is the journal `origin` column (`pim.change_log.origin`) plus the echo marker above; no extra property is written into an event |
| conflicts: last writer wins, with a log | `Conflict policy` above; the loser is a visible "Conflict copy:" event; the audit record counts `conflicts` |
| deletions by tombstone with a grace period | "Deletions are tombstones, and they wait" above |
| work calendars one-way, read-only | `read_only_lock` / `ERI_PIM_SYNC_READONLY_REFS` |
| tokens only through the existing Gmail connector | `TokenSource` over the Brain API route; the runner never holds a refresh token (see "Credentials") |
| behind a flag, per-calendar opt-in | `pim.sync`, `ERI_PIM_SYNC_WRITE`, `ERI_PIM_SYNC_KILL`, link `enabled`/`direction`/`dry_run` |

## The Google adapter

`GoogleAdapter` (REST v3, over `SyncTransport`, so it has no socket either) keeps the rules above:

* **Unit and version.** `RemoteId` is the series master's event id. `RemoteVersion` is the sorted JSON of `id -> etag` for the master, its
  exceptions and its cancelled instances, so a write can send each event its own `If-Match` and a change to any of them is a change of the
  object. A group is read by the series' `iCalUID`. A cancelled instance is an `EXDATE`; a moved instance is a `RECURRENCE-ID` override.
* **Cursor.** `sync:<nextSyncToken>`, or `upd:<time>` (`updatedMin`) when Google gives no token. A `410` on a listing is `SyncTokenInvalid`
  (a full read); a `410` on a delete is `NotFound` (done). A full read asks `timeMin = now - 30 days`; an id that is known and not listed
  is asked for with a `GET` (up to 100) before it is called removed, because an event that left the window is not deleted.
* **Notifications.** Every `insert`, `patch` and `delete` carries `sendUpdates`: `none` for `Notify::Suppress`, `all` for
  `Notify::RemoteSchedules`. Google can be told to stay quiet, so an invited event is not held for that reason; ERI never sends an
  invitation itself and never makes Google send one unless the link says `remote_schedules`.
* **What stays untouched.** Writes are `patch`. `conferenceData`, `reminders`, `organizer` are never in a body and `conferenceDataVersion`
  is never sent. The conference link is shown as `X-GOOGLE-CONFERENCE` (read-only).
* **Identity and echo.** A created event gets a deterministic id (`new_id`: `eri` + base32hex of a hash of the uid) and
  `extendedProperties.private.eriUid` (the ERI uid) and `eriEcho` (a short hash of what ERI wrote). A retried insert gets `409`: if the id
  belongs to a deleted event it is revived, if it is live the write is a precondition failure. After a write the adapter reads the group
  back and returns its version, so the next delta is recognised as ours.
* **What Google has no field for** (alarms, `X-ERI-LINKED-PERSON`, categories, ...) is carried in `extendedProperties.private` (8 pieces of
  900 characters) and put back on a pull. More than that is not carried (none of it, not half).
* **Replacing a group.** Only the components whose Google body differs are patched (the master, then each instance by `originalStart`);
  an unchanged object writes nothing. An exception that Google has and the object no longer has cannot be turned back into a plain
  instance through the API: the write stops before anything is sent (`exception_revert_unsupported`).
* **Read-only.** A calendar whose `accessRole` is not `owner|writer` (`read_only_calendar`) and an event whose `eventType` is not `default`
  (`read_only_event`) are never written. A time zone that is not IANA or Windows-mapped is `tz_unmapped`.
* **Credentials.** A `TokenSource` gives short-lived access tokens; one `401` asks for a fresh one, a second is `Auth`. The refresh token
  stays sealed where the Google account link keeps it.

Not verified against Google (a fake server models them): which list parameters are refused together with `syncToken` and whether a
listing cut by `timeMin` still returns `nextSyncToken` (the adapter falls back to `updatedMin` when it does not); whether `insert` accepts
a client-chosen id of that shape and whether a deleted id is reused with `409`; whether a cancelled exception keeps its `iCalUID` in a
listing; the instance id form and the `originalStart` filter for all-day series; the size limits of private extended properties; whether
a `patch` with identical values bumps the `etag`.

## The runner and the native side

* **Journal with origin.** Migration `0038_pim_sync` (additive, with a rollback) adds `origin` and `uid` to `pim.change_log`, which already records
  every calendar change in the transaction that makes it. The origin comes from who wrote (`eri_pim_store::sync::origin_of`) and **fails
  closed**: `api:` and `device:` are a person, `agent:` an agent (an agent token, an impersonation or a service credential calling the calendar
  API), `sync:` and `conflict:` the engine, `rebuild:`; everything else, and every row that existed before the migration, is `import` and is
  never pushed. A delete keeps its UID in the journal row. The store names no sync type: the origin is text.
* **Links, state, audit** are `pim.sync_link`, `pim.sync_state`, `pim.sync_run`, `pim.sync_confirm`: ids, versions, hashes and counts, no event
  text, no secret (`account_ref` only names the Google account link). A new link is disabled, `read`, `suppress`, `hold`, and in preview.
* **Routes** (eri-pim, signed actor, all answer `404 pim.sync_disabled` while `pim.sync` of the Brain settings is off, which is how the
  migration leaves it): `/v1/pim/sync/links...` are PERSON-only (not a service, an agent token or an impersonation; one person never sees
  another's link); `/v1/pim/sync/runner/...` are SERVICE-only and are the `LocalCalendar` port: journal, object, apply (origin `sync`),
  conflict copy (origin `conflict`), state, runs, confirmations. A link can be set to `write|both`, or out of preview, only after a preview
  run exists (`pim.sync.dry_run_first`). Conflict copies are listed with the link's state; they are ordinary local events.
* **The runner** `eri-pim-sync-run` holds both sides and no database: the native side only through those routes (`HttpPim`, signed as a
  service actor), the remote through the adapters over `eri-connect-http`. Per link: schedule (`interval_secs`), the engine's backoff
  (`not_before`), `read|write|both`, preview (a link in preview computes the plan and touches nothing; a `read` link in preview also records
  what `both` would do), the global write flag `ERI_PIM_SYNC_WRITE`, the kill switch `ERI_PIM_SYNC_KILL` / `ERI_PIM_SYNC_KILL_FILE` (a file
  stops it without a restart), per-link isolation. Google access tokens come from the Brain API
  (`POST /v1/internal/google/calendar/{user}/{account}/token`, `use: read|write`: a write token only with the global Google write switch, the
  person's consent and Google's grant); the runner never holds a refresh token. CalDAV links: see "CalDAV in the runner" below.
* **TLS.** `eri-connect-http` speaks `https://` (rustls, `ring`, the Mozilla roots plus `ERI_PIM_SYNC_CA_FILE` for a private authority); a
  certificate that does not verify is the code `tls` and nothing is sent. Only the runner side reaches it: the crates that write the
  database still cannot reach a client stack (tests pin it, and the runner's own test pins that no database driver or store is reachable
  from it).
* **Deploy order.** Apply migration `0038_pim_sync` before the new `eri-pim` (`check_schema` refuses to start without it), then the runner.
  Nothing starts syncing: the `pim.sync` switch is off, and a link is off until a person turns it on.

## CalDAV in the runner

* **Credentials, no new store.** The connector that already holds them (`caldav`, with the Nextcloud connection it reuses; sealed, per
  person) answers a service-only route of the Brain API, `POST /v1/internal/caldav/{user}/{account}/credentials` -> `{url, user, password}`,
  resolved by the same rule as the ingest and `/v1/ask`. `account_ref` of a CalDAV link is `caldav` (empty means the same). The answer is
  `no-store`, is held in memory for one run, and is in no log, report or error code (`Debug` is redacted; tests pin it). A scope that only
  borrows another person's calendar (the shared scope) gets 403 `caldav.borrowed_calendar`: a link never writes with somebody else's password.
  A refusal is the engine's `auth` (a 6 h pause, and a row in the audit).
* **Origin binding.** The password is the connector's, so it goes only to the origin the person gave the connector. The origin of the link's
  `base_url` must be that origin, else the run stops with `origin_mismatch` before any request is sent: a person who can create a link cannot
  aim the connector's password at another host. (`eri-connect-http` has no address guard of its own; this binding, and the connector's own
  validation of its URL, are what keep a link from reaching elsewhere.)
* **Discovery** (`eri_pim_sync::discover`, read verbs only, a call of its own before the adapter exists, so the adapter's transcripts do not
  change): from the connector's URL path, `calendar-home-set`, else `current-user-principal` then its home, then the home at depth 1. Only
  collections that are calendars (not subscriptions) and accept events are listed; hrefs are kept as the server wrote them; every href goes
  through `join`, so a home on another host is refused. The link's `remote_ref` must be one of those calendars (`calendar_not_found`), checked
  once per process and link. The list is what a screen offers when a person adds a link (the screen is the next slice).
* **TLS** is the runner's `HttpTransport` (rustls, `ERI_PIM_SYNC_CA_FILE` for a private authority), the same for CalDAV and Google.

## The Graph adapter

`GraphAdapter` (v1.0, over `SyncTransport`, so no socket either) keeps the rules above. It takes a [`TokenSource`] (the same trait the Google
adapter uses): the access token comes from whoever holds the sealed refresh token, and the adapter holds it in memory only.

* **Calendar and window.** `remote_ref` is the calendar id (`GET /me/calendars` lists them; `canEdit` decides whether a write is allowed at
  all). The read window is the last 30 days to two years ahead, because `calendarView` needs both ends. A delta link keeps its window, so the
  cursor is `delta:<last day of the window>:<deltaLink>`; when that day is less than a year away the next read is a full read with a new
  window. Times are asked in UTC (`Prefer: outlook.timezone="UTC"`); the zone an event was written in travels in a private extended property
  (`eriTz`), else Graph's `originalStartTimeZone` (a Windows name, mapped).
* **Cursor.** The delta query lists occurrences expanded, singles, exceptions and `@removed` ids. The adapter turns them into the groups
  they belong to (the series master, found by `seriesMasterId`), reads each changed group whole (master, its exceptions) and compares its
  version with the one known. A removed id the engine does not know (an occurrence, an exception) does not say which series it came from, so
  that is a full read. `410` (the delta state is gone) is a full read too.
* **Unit and version.** `RemoteId` is the master's event id; `RemoteVersion` is the sorted JSON of `id -> @odata.etag` of the master and its
  exceptions, plus a digest of the cancelled occurrences. A write sends each event its own `If-Match`; `412` (and `409`) is a failed
  precondition and the engine resolves it on the next run.
* **Series.** A recurrence is a pattern in Graph: daily, weekly (days), absolute and relative monthly and yearly, with `noEnd`, `endDate` or
  `numbered`. `RRULE` maps to it and back for those. What the pattern cannot say (an `RDATE`, hourly rules, several weekdays in a monthly
  rule, a `BYSETPOS` outside "n-th weekday", a rule with both `COUNT` and `UNTIL`) is `recurrence_unmappable`: nothing is sent and the object
  stays as it is on both sides. Graph does not list cancelled occurrences, so the adapter expands the series' own rule over the window and
  calls every occurrence Graph no longer has an `EXDATE`, in the zone the rule lives in (`recurrenceTimeZone`, else the zone the event was
  written in; an occurrence keeps its wall time across a clock change). If that zone is not known (Graph's name for a custom zone does not
  resolve) nothing is called cancelled, rather than every occurrence after the change; beyond the window nothing is known and nothing is written. A cancelled occurrence
  is written by deleting that instance; an exception is a `PATCH` of that instance. Turning an exception or a cancellation back into a plain
  occurrence cannot be done through the API: `exception_revert_unsupported` / `exdate_revert_unsupported`, nothing written.
* **All-day and timed.** `isAllDay` events are dates (the end is the exclusive next day, as in iCalendar); timed ones are instants shown in
  the zone they were written in.
* **Untouched what ERI does not own.** A write is a `PATCH` of the top-level fields that differ from what Graph has now (not a replacement).
  `isOnlineMeeting`, `onlineMeeting`, reminders, `organizer`, categories and the guests' answers (`status`) are in no body; the join link is
  shown as `X-GRAPH-CONFERENCE`, read only. What Graph has no field for (alarms, categories, `X-` properties) travels in `eriX`. A plain-text
  description is written; an HTML one is read as its text and left alone unless the person changes it. An event that somebody else organises
  and that has guests is read-only (`read_only_event`).
* **Invitations: the limitation.** Graph has no equivalent of Google's `sendUpdates=none`: it sends the invitations, updates and
  cancellations of an event that has guests as part of the write, and nothing in the request can prevent it. So the adapter declares
  `can_suppress_notifications: false` and the engine's rule 6 applies exactly as for plain CalDAV: an event with guests is written only for
  a change made by a person, and is **held** (`held_invited`) until the person confirms that very change, or the link says
  `remote_schedules` / `pass_through`; deleting an event that had guests is held the same way. Events without guests are written without a
  notification. ERI never asks Graph to notify anybody and never sets a guest's answer.
* **Create.** `POST /me/calendars/{id}/events` with a `transactionId` derived from the UID, so a retried create lands on the event Graph
  already made (Graph chooses the id; the answer gives it). The event carries `eriUid`, so the next read links it to the local object instead
  of pulling a second one.
* **Rate limits.** `429`, `503` and `504` carry `Retry-After` into the engine's pause. A `401` asks the token source for a fresh token once,
  then the link stops (`auth`). A `403` is `forbidden` (no retry). Links the server sends (next page, delta) are followed only on the origin
  of the configured base.
* **Not verified against the real service.** Which of `409`/`412` Graph answers for a failed `If-Match`, whether `$expand` of an extended
  property is honoured on every read, the real shape of `originalStart` on exceptions and the exact limits are modelled by the fake server
  in the tests, not observed. The first real link is the test (dry run, a throwaway calendar).

## The web screens

A "Calendar sync" card in Settings > My connections (`eri-brain-dashboard/js/tabs/calendar-sync*.js`). It is the person's own: it never shows
another person's links, an assistant or a service cannot use the routes behind it, and no credential or event text ever reaches the browser
(a run's report carries counts and opaque ids).

* **Flag off by default.** The card calls `GET /v1/pim/sync/links`; while `PIM_API` (Brain API) or the `pim.sync` switch (eri-pim) is off that
  answers 404 and the card draws nothing at all.
* **Routes.** The Brain API passes `/v1/pim/sync/links...` through to eri-pim with the person's signed actor (a test pins that the
  dashboard's own session arrives as `oidc`, not as a service or an agent token, which eri-pim refuses for these routes); `/v1/pim/sync/runner/...`
  is not reachable from here. A new route, `GET /v1/pim-sync/caldav/calendars`, lists the person's OWN CalDAV calendars (the origin a link
  stores, each calendar's path and whether the server lets them write) from the existing connector; a scope that only borrows another person's
  calendar gets an empty list. Google calendars come from the Google card's own account list.
* **What a person can do.** List links; add one (a CalDAV calendar or a calendar of a Google account, and the ERI calendar it is linked to; a
  new link is off and read only); switch it on; choose the direction `read`, `write` or `both`; **run a preview** that says "would create N,
  update N, delete N" (and what waits for the person: guests, a large deletion) and "conflicts: N"; turn a link set to send or two-way on for
  real, only after a preview exists (the server refuses otherwise, `pim.sync.dry_run_first`); go back to preview; remove a link (nothing is
  deleted on either calendar). **Conflict copies** are counted, and the card says how to find them ("Conflict copy:" in the calendar).
* **What "preview" means, exactly.** A `read` link brings the other calendar's events into ERI and sends nothing, and also records the plan
  of what two-way would do. A link set to `write` or `both` that is still in preview computes the plan and touches nothing on either side.
  Nothing is sent to the other calendar until the link is turned on for real.
* **Kill switch.** The global switches (`ERI_PIM_SYNC_KILL`, `ERI_PIM_SYNC_WRITE`) belong to the runner, not to a person, and while the kill
  switch is set the runner records nothing. The card therefore shows the last reason a run did not write (`write_denied`) and, when a link that
  is on has not run for three intervals, says that the sync may be switched off by the administrator or its service stopped. It cannot say which.
* **Not here yet.** Confirming a held invitation (the runner's report holds opaque ids only, so the confirmation needs the event, which the
  card does not show), and a Microsoft link (the adapter is not wired into the runner yet).

## Known limits of this slice

* A held invited change is confirmed by `(uid, hash of the bytes to be written)`; for a three-way merge those bytes are computed by the
  engine, so the runner must show the held change together with that hash (or key confirmations by journal position) when it builds the
  confirmation screen.
* A held change keeps the journal position behind it, so tombstones are retained until it is confirmed or dropped.
* A write-only link that has remote changes it does not apply reads the whole calendar on every run.
* The remote's own later change to an object (the same bytes, a new version) after our write is handled as a remote change.

## Not verified against real systems

No real calendar was touched. Everything is checked against fakes with invented data. What a fake cannot prove, and the first real link must
check with a dry run and a throwaway calendar: how a given server answers conditional writes, whether it schedules on `PUT`, how it
normalises bytes, and the rate limits of the remote.

## 317. Google calendar two-way sync (2026-11-17, branches `feat/google-calendar-twoway*`)

The second version of SPEC §310. The first one mirrors Google into Nextcloud one way and read-only. This one adds TRUE
two-way sync per mirrored calendar pair (a Google calendar and the Nextcloud calendar ERI created for it), opt-in twice:
the account must **allow changes** (a second consent) and the calendar must be switched to **Two-way**. Everything that
is not switched stays exactly as §310 describes. Not done on purpose: pairing an existing Nextcloud calendar (the pair is
always the `Google – <name>` calendar ERI created, the only one the DAV client can address), Google tasks, sending or
changing invitations, free/busy calendars.

The design answers a failed first attempt with `vdirsyncer`: Nextcloud re-serialises every ICS it stores, so a tool that
compares bytes saw every event as changed and rewrote real Google events (about 8 of them), and it also tried to write
events the person cannot edit (25 refusals: 403 on invitations and events owned by others, 400 on others).

### 317.1 Consent (incremental authorization)

- Feature `calendar_twoway` = scope `https://www.googleapis.com/auth/calendar`. `POST …/google/connect {account_id,
  features:["calendar_twoway"]}` re-runs Google's consent with `include_granted_scopes=true` on an account that is already
  linked (`google.account_required` otherwise). Until the person gives it, the account keeps working read-only.
- `brain_google_features.scopes` records the scope set Google granted for the feature; after EVERY consent each enabled
  feature records what Google says is granted now (a plain reconnect after the person removed the app at Google cannot
  leave a stale «full»). Writing needs: the feature row enabled, the full scope in it, the pair's write flag, an owner or
  writer role, and `GOOGLE_WRITE` not `0`; all five are re-checked on every run.
- A consent with the box unticked (granular consent) answers `google.scope_missing` and changes nothing: the existing
  read-only connection is neither touched nor revoked.
- `DELETE …/accounts/<id>/changes` («Stop allowing changes»): the feature goes off at once (per-account kill switch), every
  two-way pair returns behind a dry run (allowing it again never writes before a preview), and the reply says
  `permission_remains_at_google: true`: ERI cannot narrow a Google grant without revoking all of it; the person removes the
  permission in their Google account or reconnects. Nothing is hidden.
- `GOOGLE_WRITE=0` (install-wide kill switch) closes the consent (`google.write_disabled`), the mode switch and every write.

### 317.2 Data (migration 0017, additive and reversible)

`brain_google_calendars`: `sync_mode` (`readonly` | `twoway`), `write_enabled`, `dry_run`, `review_state`
(`needs_review`), `approve_once`, `last_plan` / `last_stats` (counts only), `cal_tz`.
`brain_google_links` is the identity map, one row per event SERIES (a recurring event and its exceptions are one Nextcloud
object): Google series id, Nextcloud filename and UID, `origin` (`google` | `eri`), Google ETag and `updated`, Nextcloud
ETag, the canonical form both sides last agreed on (`base`) and its digest, a ping-pong counter, a refusal counter and a
quarantine flag. `brain_google_conflicts` holds ids and kinds, the newest 50 per calendar, no text.

### 317.3 Change detection by canonical form (`google_canon.py`)

A change on a side is `canonical(side) != canonical(last agreed)`, never raw bytes. The canonical form holds: summary,
description (the footer ERI appends for organiser, attendees and links, marked by `— Google (ERI) —`, is cut off), location,
start/end (all-day as dates, others as UTC instants, plus the time zone NAME for recurring events), status, transparency,
visibility, reminders (minutes before), RRULE / RDATE / EXDATE (a cancelled Google instance and an EXDATE are the same
thing), and one entry per exception keyed by its recurrence id. Attendees, organiser and links are NOT in it: they flow
Google → Nextcloud as text only, so Nextcloud can never send or re-send an invitation (no ORGANIZER/ATTENDEE is written).
`(no title)`, HTML descriptions, offsets for the same instant, property order, folding, VTIMEZONE, `X-` properties and
re-written timestamps are not changes (`test_google_canon.py`; the fake CalDAV rewrites every object it stores).

### 317.4 The pair's run (`google_twoway.py`)

Pull Google (sync token, as §310), list Nextcloud (ETag and last-modified), fetch only the objects whose ETag moved (an ETag
that moved while the canonical form did not is remembered, not a change), compare each series with its map row and decide:

| Situation | Action |
|---|---|
| Google changed only | rewrite the Nextcloud object (UID of an event born in Nextcloud is kept) |
| Nextcloud changed only, event editable | patch Google, `If-Match`, `sendUpdates=none`, only the changed fields |
| Nextcloud changed only, event NOT editable (other organiser, invitation, `eventType` not default, locked, read-only role, or Google answers 403) | revert Nextcloud from Google, log `not_editable` |
| both changed, different fields | field-level three-way merge, both sides updated |
| both changed, same field | last writer wins by timestamps; closer than 120 s, or a tie: Google. The losing version is not kept as text; the log holds `conflict_google_won` / `conflict_nc_won` with the event id |
| new object in Nextcloud (also ERI Agenda through CalDAV) | create in Google once: deterministic id from the Nextcloud UID, a second insert answers 409 and is adopted, never duplicated |
| deleted in Nextcloud | delete in Google ONLY for events the person owns or ERI created; otherwise restore from Google and log `delete_reverted` |
| deleted in Google | delete in Nextcloud (an edit meanwhile is logged `delete_vs_edit`, delete wins) |
| object in Nextcloud with no map entry that matches a Google event (UID, or the deterministic id) | adopt; if they differ **Google wins** and Nextcloud is rewritten once. A Google write is never made from an unknown base: this is what keeps a one-way mirror switched to two-way from rewriting Google |

Recurrence: exception edits patch the instance (`<master>_<original start>`), EXDATE and RRULE changes patch the master's
`recurrence`, all-day series stay all-day, a time-zone change is a change. An exception removed in Nextcloud cannot be sent:
Nextcloud is rebuilt from Google. Reminders both ways at the level Google supports (popup minutes; Google's default reminders
are not copied, as in §310).

### 317.5 Safety rails

- **Dry run.** The first run of a newly enabled pair is always a dry run: the plan (counts per operation and direction, no
  text) is stored and shown with an **Apply** button; nothing is written. Apply (`POST …/calendars/<id>/apply`) lets the next run
  execute once. «Stop allowing changes» puts every pair back behind a dry run.
- **Mass deletion.** A run that would delete more than `max(10, 20% of the calendar)`, or every known event at once, is not
  executed: the pair shows `needs_review`, one notification is sent, the plan stays visible. It re-plans every cycle (and
  clears itself if the cause went away); Apply («Apply anyway») runs it once. **Apply is bound to what was shown**: it stores the
  number of deletions of the plan on screen (`approved_deletes`); a run that finds more goes back to review and the person
  must Apply the new plan. Switching writing back on, «Stop allowing changes» and Google saying the scope is insufficient all drop
  the old plan and put the pair behind a new preview.
- **Isolation.** One failing event never stops the others; 429 and 403 rate-limit reasons back off and stop the batch; a 403 on a
  write is «not editable» (reverted; a refused create is quarantined, not re-sent); a 400 is retried once and then the event is quarantined until somebody edits it
  again; a 412 (changed meanwhile) is retried next run; an event that flips direction four times in a row is quarantined.
- **Nextcloud side.** Writes are conditional on the ETag the plan saw; an object ERI cannot parse is left alone; a failed fetch is
  never read as «deleted». The calendar is only ever one ERI created (`google-<account>-<hash>`).
- **Pending, not lost.** With writing off (kill switch, scope missing, pair switched to Read-only, read-only role) edits the person
  makes in Nextcloud on editable events stay there and are counted as pending; they are not reverted and not sent. Switching a
  two-way pair to Read-only never deletes anything; the legacy mirror path is never used again for a pair that was two-way
  (it would delete objects it does not know).
- Metrics: in-process counters (`ops.*`, `errors.*`, `refused.*`, `conflicts`, `paused.review`) on the admin setup view; per
  calendar `last_plan`, `last_stats`, `last_error` (`sync.partial` for per-event failures), conflict count; the «needs reconnect»
  state and its single notification work as in §310.

### 317.6 Card (Settings → Connected modules → Google)

Per account: «Changes from ERI» (Allow / Stop, with the plain statement that Google's permission screen will ask to see and
change calendars, and that stopping leaves the permission at Google). Per mirrored calendar: a Read-only / Two-way select
(read-only Google calendars and accounts without permission cannot be set), the state (read-only, preview, waiting for review,
paused with the reason, two-way), the preview («Would change in Google: create 3, update 2, delete 0» and the same for Nextcloud)
with Apply, not-editable and pending counts, and a conflict list (kinds with counts and event ids). it/en, labels, `role=status`.

### 317.7 Tests and what is verified

`test_google_twoway.py` (fake Google Calendar API with ETags, sync tokens, `extendedProperties`, access roles and ownership; fake
CalDAV that re-serialises every ICS): dry run then Apply, no write after normalisation noise (`touch` rewrites bytes and ETags),
NC→Google patch of one event, no loop, new NC event created once (and not duplicated when the map is lost), Google edits and
deletes, delete rules for owned and not owned events, non-editable revert, read-only calendar, mass deletion (pause, one
notification, Apply), wipe guard on a small calendar and on an emptied listing, the three conflict outcomes and the skew margin,
field merge, conflict log without text, recurrence with exception and EXDATE both ways, all-day, time-zone change, attendees as
text, scope not granted, global and per-account kill switch, pair switched to read-only, dry run counts, per-event isolation,
403 / 400 / 412 handling, rate limit, needs-reconnect, ping-pong, isolation between people, no secret or event text in logs,
switching a populated one-way mirror to two-way writes nothing to Google. `test_google_canon.py`, `test_google_connect.py` (consent,
scope downgrade, stop, mode, apply, self-only), `google-connect.test.mjs`, `pg_google_check.py` (all new SQL on a real Postgres,
migration applied twice), the migration round trip.
**NOT verified**: a real Google (response shapes, `If-Match` on events, instance ids `<master>_<start>`, patching a cancelled
instance, a Google 400 for a field we send) and a real Nextcloud (Sabre's behaviour on UID changes, the calendar trashbin). The
card was not looked at in a browser. Run the first pair on a calendar you can afford to lose a day of changes in, read the preview.

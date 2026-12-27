# Two-way calendar sync with external calendars (operator runbook)

Design and guarantees: [eri-pim-twoway-sync.md](../dev/eri-pim-twoway-sync.md). Hosts, names and paths below are invented
(`dav.example.test`).

**State of this release.** The engine, the CalDAV adapter, the Google Calendar API adapter and the runner (with its change journal and a TLS
transport) are built and tested against fake servers (in memory, invented data). CalDAV links now run: the runner takes the credentials
from the CalDAV connector and finds the person's calendars itself. The Microsoft Graph adapter is built (its link kind is not selectable yet: it waits for the Microsoft account route). A person manages their links on a web screen (Settings > My connections > Calendar sync), which stays hidden while the feature is off:
**nothing here is switched on or deployed, and no real calendar was touched.** This page tells you what the switches mean so that the first
real link is made carefully.

## What it does

A *link* joins one native calendar to one calendar on a remote server. With the link on, an event edited in ERI Calendar is edited on the
remote, and the other way round: new events, changes, moves of one occurrence of a series, deletions. It keeps the last 30 days and every
future event; older ones stay in the archive export, not in the sync.

Everything is **off by default**:

| Switch | Default | Effect |
|---|---|---|
| `ERI_PIM_SYNC_WRITE` (global) | off | nothing is ever written to any remote; links still read |
| `ERI_PIM_SYNC_KILL` (global) | off | when set, no link reads or writes, at once |
| link `enabled` | off | a disabled link does nothing |
| link `direction` | `read` | `read` pulls only; `write` pushes ERI's changes only; `both` does both |
| link `notify` | `suppress` | `remote_schedules`: the remote may notify guests of a person's own edit (opt-in) |
| link `invited` | `hold` | `pass_through`: write invited events as they are (opt-in) |

Writing needs **all** of: the global flag on, the kill switch off, the link enabled with direction `write` or `both`, a first sync already
done, and a real (not dry) run. Otherwise the run only reads and the report says why (`write_denied`).

## Switches of the runner

| Switch | Where | Default |
|---|---|---|
| `pim.sync` | Brain settings (eri-pim answers 404 while it is off) | off |
| `ERI_PIM_SYNC_WRITE` | the runner's environment | off: links read, nothing is written |
| `ERI_PIM_SYNC_KILL`, `ERI_PIM_SYNC_KILL_FILE` | the runner | off; a file at that path stops everything at once, no restart |
| `ERI_PIM_SYNC_TICK` | the runner | 30 s between passes |
| `ERI_PIM_SYNC_DELETE_GRACE_SECS` | the runner | 3600: a deletion (yours or the remote's) waits this long before it crosses over; 0 = at once |
| `ERI_PIM_SYNC_READONLY_REFS` | the runner | empty: comma list of remote calendars (the link's remote calendar id) that are **never written**, whatever the link says. Put your work calendars here |
| link `interval_secs` | per link | 900 s between runs of a link |
| link `dry_run` | per link | on: a preview is computed and nothing is written; the first real write needs a preview to have run |

The routes to link a calendar and see its state are in `/v1/pim/sync/links` (a person, for their own calendars): create with the kind
(`google` or `caldav`) and the remote calendar's id, read `GET /v1/pim/sync/links/{id}` for the state, the last runs (counts only) and the
conflict copies, confirm a held change with `POST .../confirm`. Apply migration `0038_pim_sync` before updating `eri-pim`; to undo it, stop
the service and the runner and run `packages/brain_core/db/rollback/0038_pim_sync.sql`.

## The web screen

Settings > My connections > Calendar sync (hidden while `PIM_API` or the `pim.sync` setting is off, which is the default). A person adds a link,
sets it to read, send or two-way, runs a preview, reads "would create N, update N, delete N", and only then turns it on for real; the
server refuses to write before a preview has run. It shows the last reason a run did not write, the conflict copies, and a warning when a
link that is on has not run for a while. That warning is all it can say about the **kill switch**: while it is set the runner records
nothing, so the screen cannot tell the kill switch from a stopped service. Held invitations are not confirmed from this screen yet.

## Set up a link, safely

1. Create the link as **read** and run it: the first run reads the remote, links objects by UID and writes nothing. Compare the result.
2. Run a **dry run** with `direction = both`: the report lists what would be created, updated, deleted, held and conflicted, and changes
   nothing, locally or remotely.
3. Use a **throwaway calendar** on the remote for the first real write. Only then enable the real calendar.
4. Turn `ERI_PIM_SYNC_WRITE` on only when the above looks right. Turning it off again stops all writes at once and deletes nothing.

Never link a calendar of a server that **schedules automatically** (a mail server's own DAV, with invited events on it) for write before
the dry run has been read: a write there can make that server send invitations.

## Invitations

* **ERI never sends an invitation for an event that lives on a remote calendar.** The remote server schedules; ERI moves data.
* Import, migration, rebuild, restore, replay, a first sync and a dry run never write. Linking does not upload the events the native
  calendar already has.
* An event **with guests** is written only for a change made by a person. A plain CalDAV server cannot be told to stay quiet, so with the
  defaults such a write is **held**: the report counts it (`held_invited`) and it waits for the person to confirm that very change.
  `invited = pass_through` or `notify = remote_schedules` say "this remote may notify the guests" for that calendar.
* Deleting an event that had guests is held the same way (a delete can send a cancellation).
* **Microsoft Graph cannot be told to stay quiet** either: unlike Google, it has no "do not notify" switch, and it sends the invitations and
  updates of an event with guests as part of the write. The same rule applies as for a plain CalDAV server: such an event waits for you to
  confirm that change. Events without guests are written without any notification.
* A conflict copy never has guests and is never synced.

## Conflicts, deletions, limits

* Both sides changed the same thing: the **later writer wins**; the other version is kept as a visible copy in the same calendar,
  titled "Conflict copy: ...", marked never-to-sync, without guests. Changes to **different** parts of a series (one occurrence and the
  series) are merged, both kept.
* A deletion against an edit never loses the edit: the edited object comes back.
* **A deletion waits** (`ERI_PIM_SYNC_DELETE_GRACE_SECS`, an hour by default). Delete an event here and the remote still has it until the hour is over; put it
  back (or the other side edits it) and nothing happened. A deletion on the remote has to be seen missing for the whole hour before the event goes here. The
  report counts the waiting ones as `held_grace`. The brake below counts a deletion only once it is due.
* **A work calendar never changes.** A calendar listed in `ERI_PIM_SYNC_READONLY_REFS` is read and nothing is ever sent, even when its link says two-way;
  the report says `write_denied: read_only_lock`. The lock is the operator's, not the link's, so it cannot be lifted from the web screen.
* A run that would delete more than 10 objects, or more than a fifth of the linked ones (3 or more), is **held** (`held_brake`): an empty
  or failed answer from the remote must not wipe a calendar. Review, then run again.
* At most `max_writes_per_run` (200) writes per run; the rest waits (`held_capped`).
* A rate limit or a server error stops that link and sets a pause (the remote's `Retry-After`, else 30 s doubling to 1 h). Refused
  credentials pause the link for 6 hours and ask the person to reconnect. One link failing never stops another.

## What the audit record holds

One record per run: the link id, the mode, counts (read, pulled, created, updated, deleted, merged, conflicts, held, skipped by reason)
and the error code if any. Per object only an opaque id (a hash prefix) and an action code. **No title, place, address or guest is ever
in a report or a log.** The sync state keeps ids, versions and hashes, not text.

## Credentials

No new secret store. A CalDAV link uses the credentials of the existing CalDAV connector (`account_ref` = `caldav`; on Nextcloud, the
connection it reuses): the runner asks the Brain API for them at each run and keeps them in memory only. A Google link uses the existing
OAuth client and the sealed refresh token (the write scope is the second consent that the Google mirror already asks for). Nothing is put in
a URL, a log or an error code.

For a CalDAV link:

* the link's address (`base_url`) must be on the **same origin as the connector's URL**; otherwise the run stops with `origin_mismatch` and
  nothing is sent (the connector's password never goes to another host);
* the calendar (`remote_ref`) must be one of the person's calendars as the server lists them under the calendar home; otherwise
  `calendar_not_found` (tasks-only lists and subscriptions are not calendars for this purpose);
* the shared scope that merely borrows another person's calendar cannot have a link (`caldav.borrowed_calendar`);
* for a server behind a private authority set `ERI_PIM_SYNC_CA_FILE` (PEM) on the runner.

## Roll back

`direction = read` on the link, or `ERI_PIM_SYNC_WRITE` off, or the kill switch. Nothing already written is undone and nothing is deleted
by switching off. Conflict copies are ordinary local events; delete them when you have looked at them.

## Not verified against real systems

How a given server answers conditional writes, whether it schedules on a write, how it normalises bytes and its rate limits are
modelled by the fake server, not observed. The first real link is the test: dry run, throwaway calendar, read the report.

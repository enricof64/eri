# ADR 0001 — Where ERI's tasks live (ERI Task backbone)

- Status: **accepted** (2026-10-13)
- Context: the Vikunja Android app is not good enough for daily use, so the
  question was whether to keep Vikunja, build our own store, or use something
  better. ERI Task (new
  Android app), ERI's agents (`task_*` tools), the ERI Agenda brief and future
  modules (therapy reminders from ERI Health) must share **one** task model,
  for several people in one household, with public-release quality.

## Evidence collected on a typical install

| Fact | Measured |
|---|---|
| Vikunja v2.5.0 (`vikunja` + `postgresql-vikunja`) | one «Inbox» project per user; few live tasks; advanced features (labels, reminders, relations, repeats, attachments, shares) little used. |
| How ERI reaches Vikunja | ONE API token in eri-brain-api (`VIKUNJA_TOKEN`), proxied as `/v1/tasks/*`; `auth.tasks_allowed` therefore gives tasks to the primary user only (audit 2026-10-11, finding 11). The token cannot read labels/views. |
| Nextcloud 34.0.4 (AIO) | Apps `calendar` 6.6.2, **`tasks` 0.18.1**, `dav`. Per-person accounts. |
| VTODO already in use | Calendars that accept VTODO are common, often already holding reminders synced from phone apps. |
| Per-person credentials | `nextcloud`/`caldav` connectors already resolve per person (`brain_core.connectors.caldav.creds_for`, `docstores.nextcloud_conf`). |
| Adapter verified live | `CalDavBackend` (read-only run) listed the VTODO-capable calendars with ctags and read the existing reminders. |

## Options

| | Vikunja (keep) | **CalDAV VTODO on Nextcloud** | Fully custom store in brain-assist | Others |
|---|---|---|---|---|
| Open standard / clients | own REST API; partial CalDAV endpoint | RFC 5545/4791: DAVx5 + **Tasks.org**/jtx Board (Android), **Apple Reminders** (future iOS app), Thunderbird, Nextcloud Tasks web | none: every client is ours | Radicale/Baïkal/Davis = same standard, another service to run; EteSync = own protocol |
| Multi-user | one account in ERI today; per-user tokens possible | **one account per person already exists**; app passwords | to build (users, ACL) | — |
| Sharing between people | project shares (API) | **shared calendars, read or read-write** (Nextcloud `oc:share`) | to build | — |
| Subtasks, labels, reminders, repeat, order | yes | RELATED-TO, CATEGORIES, VALARM, RRULE, X-APPLE-SORT-ORDER | to build | — |
| Data already there | a few live tasks | reminders already synced from phones | none | — |
| Ops cost | one more container + DB | **zero** (Nextcloud is backed up and runs anyway) | DB + migrations + backup | another server |
| Push of changes | webhooks | none for CalDAV (ctag polling; cheap PROPFIND) | trivial | — |
| Offline phone | app's own cache | app's own cache (+ DAVx5 for other apps) | app's own cache | — |

Todoist-like OSS apps were considered as *products*, not stores:
**Super Productivity** is local-first and syncs files (WebDAV/Dropbox), not a
multi-user server API; **Planify** is a GTK desktop client whose backends are
Todoist and **CalDAV/Nextcloud** — both confirm CalDAV as the interoperable
layer. Nextcloud **Deck** is boards (no reminders/recurrence standard, no Apple
client). Todoist/Microsoft To Do are proprietary SaaS (data leaves the house).

## Decision

**Confirmed** (the evidence supports the main session's recommendation):

1. Tasks live in a standard backbone behind a pluggable **`TaskBackend`**
   interface in brain-assist (`brain-assist/assist/tasks/`). The app, the tools,
   the brief and other modules speak only to brain-assist (`/v1/tasks/*`,
   `tasks.service`), never to the store.
2. Primary adapter: **CalDAV VTODO on the person's Nextcloud**
   (`caldav.py`). Secondary: **Vikunja** (`vikunja.py`, direct per-person token
   or the legacy single account) during the transition.
3. Per-person configuration from Second Brain connectors (new `tasks`
   connector; else the `caldav`, else the `nextcloud` connector). No names in
   code; a shared account has no tasks unless it has its own connector.
4. One-shot migration Vikunja → CalDAV (dry-run first, Vikunja never deleted),
   then `TASKS_LEGACY_VIKUNJA=0`. (Done; the legacy path and the variable were removed on
   2026-10-13.)

Adjustments made while building:

- **Lossless round-trip**: our own small iCalendar codec rewrites only the
  properties we map; everything else (X-APPLE-*, Tasks.org X-*, location
  alarms, attachments) survives an edit from ERI.
- **Change detection** by per-list `getctag` (one PROPFIND for all lists);
  the app re-reads only changed lists. No server push exists for CalDAV, so
  «tasks created by agents appear» = the app polls ctags every 30 s while in
  the foreground plus WorkManager in background; agents write through the same
  backend, so ctags move. (A brain-assist push can be added later.)
- **Recurring tasks** are completed by moving DUE to the next occurrence
  (what Tasks.org/Apple do), with timezone-aware DUE (TZID + VTIMEZONE) only
  for recurring timed tasks so 18:00 stays 18:00 across DST; otherwise UTC.
- **No behaviour change on deploy**: the primary user stays on the legacy
  Vikunja account until the migration (`TASKS_LEGACY_VIKUNJA`, default on).
  Everybody else with a Nextcloud connector gets CalDAV at once.

## Consequences

- A second person gets tasks as soon as their Nextcloud connector (app password) is linked
  in *Moduli collegati*; sharing a list needs both people on the same Nextcloud.
- Calendars that accept VTODO but are used for events (e.g. Google imports)
  show up as lists; the app lets the user hide lists.
- Vikunja can be retired after the migration; nothing is deleted automatically.
- iOS later: Apple Reminders syncs the same lists natively (CalDAV account);
  Apple does not sync subtasks/tags over CalDAV — those stay visible in ERI.

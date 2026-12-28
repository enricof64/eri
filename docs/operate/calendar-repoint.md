# Switching the calendar consumers to the native calendar

For an install whose events move from an old calendar server to eri-pim (the native calendar). Flag names are real, hosts and people are
invented. The native service stays optional: the default is the old behaviour and every flag below is read at each call, so a rollback
is a flag, not a rebuild.

## Who reads the old calendar today

| Consumer | How it reaches the calendar | Follows `CALENDAR_BACKEND=pim`? |
|---|---|---|
| Dashboard, apps, MCP tools, the assistant (agenda, free slots, add or move an event), the booking free/busy check | `eri-brain-api` `/v1/calendar/*` | yes, one flag |
| Unified retrieval `/v1/ask` (calendar layer), `/v1/today`, the timeline, proposals | in-process calls of the same module | yes |
| Daily briefs and birthday greetings | `/v1/crm/birthdays-today`, `/v1/crm/birthday-events/sync` | contacts follow `CRM_BACKEND`; the yearly events need `BIRTHDAY_CALENDAR_EVENTS=1` and both flags on `pim` |
| The ingest source `calendar` (events as time-anchored documents) | reads the old server directly (CalDAV), **no native variant** | **no**: switch it off with `INGEST_SOURCES_OFF=calendar` |
| Two-way mirror with a mail provider's calendar (Python engine) | CalDAV on the old server | **no guard today**: do not leave a mirror pair on a calendar that moved; the native engine replaces it (`docs/dev/eri-pim-twoway-sync.md`) |
| A sidecar that copies a phone-cloud calendar into the old server (a sync tool run as a container) | writes to the old server | **no**: stop it, or point it at the native DAV endpoint with a read-only target; otherwise it keeps filling a store nobody reads |
| Assistant "features" panel (calendar row) | reads whether a `caldav` or file-server connection exists | informational: with no old connection the row can read "missing" although the calendar works; check it after the switch |
| Phones and desktop clients | a CalDAV account on the old server | per device: add the native account (`docs/dev/eri-pim-dav-devices.md`), then remove the old one |

## Order

1. Import (read-only toward the old server) and verify: [`pim-migration.md`](pim-migration.md). Run the shadow phase; nobody writes to the old calendars.
2. Make the old calendars read-only (revoke app passwords, stop sync pairs, stop its reminders and mail).
3. Last import with `--mode final`, `verify`, then `eri-pim import cutover --source <id> --area calendar`.
4. Set `CALENDAR_BACKEND=pim` (and `CRM_BACKEND=pim` if the contacts move too) on `eri-brain-api`; start the service with `ERI_PIM_ENABLED=1`.
5. Set `INGEST_SOURCES_OFF=calendar` on the ingest (add to the existing list). Events are then answered by the live layer of `/v1/ask`, not by
   documents; the old `calendar` documents stay in the index until you choose to purge them with [`rag-purge-source`](rag-purge-source.md)
   after a watch period (until then a document search can show an old event).
6. Optional: `BIRTHDAY_CALENDAR_EVENTS=1`.
7. Devices: add the native account, check one event round trip, remove the old account.

## Check

`GET /v1/calendar/calendars?user_id=<person>` answers 200 with the native calendars; the assistant's agenda tool lists today's events;
a new event written from the app appears on a device with the native account and **not** on the old server.

## Rollback

Set `CALENDAR_BACKEND` back to `external` (next request), remove `calendar` from `INGEST_SOURCES_OFF`, and, only after switching off the old
server's own mail sending, export from the native store and load it there (`pim-migration.md`, "Rollback"). A request goes to exactly one
backend and never falls back silently: if eri-pim is down the call says so (502).

# Moving a person's tasks between task servers (CalDAV to CalDAV)

Tasks are VTODO objects in CalDAV lists. A person's task store is chosen by their **Tasks** connector
(`backend`, `url`, `user`, `password`, `flavor`; empty fields fall back to their calendar or Nextcloud
connector). `internal` (a SQLite file, `TASKS_STORE`) is only used by a person who picked it; an install
that never did has no such file. Check before assuming: `GET /v1/tasks/status` says which store a person
resolves to.

## Copy first, switch later

`python -m assist.tasks.migrate_caldav` copies a person's tasks from the store ERI resolves for them (the
source, only read) to another CalDAV account (the target). It copies each VTODO **byte for byte**, so priority,
notes, due and start, repeats, reminders, sub-task links and every `X-` property are kept. It never deletes.

```
python -m assist.tasks.migrate_caldav --user alice \
    --target-url https://pim.example.org/dav/calendars/alice --target-user alice \
    --target-password-file /run/secrets/alice-device-token --target-flavor generic            # dry run
... same command with --apply                                                                  # write
```

- Run it from a throwaway container of the brain-assist image with the same environment; the password
  comes from a file or `$TARGET_CALDAV_PASSWORD`, never from the command line.
- A source list goes to the target list with the same name (accents and case ignored), is created when
  there is none (`MKCALENDAR` is used when the server refuses `MKCOL`, as ERI's own PIM does), or goes where
  `--map "Source=Target"` says. Empty lists are not copied.
- Idempotent: the UID is kept and the object is written as `<uid>.ics` with `If-None-Match: *`. A second
  run adds 0.
- The report is counts only: per list the tasks, open, done and due-dated ones, what was written, and after
  `--apply` the same counts read back from the target (`match`). Exit code 1 on any error or mismatch.
- The target must be reachable by brain-assist: the outbound guard needs the host in
  `OUTBOUND_ALLOWED_HOSTS` (or `MCP_ALLOWED_HOSTS`) when it resolves to a private address, and the PIM's
  `ERI_PIM_DAV_ALLOW` must include the address brain-assist connects from.

## Switching a person

Only after the copy matches. Change the person's **Tasks** connector: `backend = caldav`, `url` = their
calendar home on the target, `user`, `password` = a device token, `flavor = generic`. The setting is cached
for 60 seconds. ERI Task and the assistant's tools then read and write the target; the calendar page lists
the due-dated open tasks from the same store. Phones that sync tasks from the old server must be pointed at
the new one at the same time, or they keep showing the old copies.

**Rollback**: set the connector back (`backend = caldav`, `url`, `user` and `password` empty, which means the
person's calendar or Nextcloud connector). The old server was only read, so its lists are as they were;
anything created on the target in between has to be copied back with the same command the other way.

## The native backend: `TASKS_BACKEND=pim`

Switching person by person (above) needs each person's own identity, because the Tasks connector is a private
service. When ERI's own PIM is the store for everyone, there is a simpler switch for the operator:

1. `eri-pim` accepts the Brain's signed actor on its DAV listener: set `ERI_PIM_DAV_ACTOR_ALLOW` to the range brain-assist
   connects from (it must also be inside `ERI_PIM_DAV_ALLOW`), and restart `eri-pim`. Empty means off.
2. brain-assist holds the same actor secret as `eri-pim` (`ERI_PIM_ACTOR_SECRET` or `_FILE`), may call it (the host
   name is in `OUTBOUND_ALLOWED_HOSTS` or `MCP_ALLOWED_HOSTS`) and has `TASKS_PIM_DAV_URL` if the address is not
   `http://eri-pim:8801`.
3. Copy each person's tasks first (`migrate_caldav`, above) if they have any on another server.
4. Set `TASKS_BACKEND=pim` on brain-assist and recreate it.

From then on **every** person (a shared scope such as `family` included) resolves to their own task lists in the PIM,
whatever connectors they hold: the Tasks connector, and a Nextcloud one under it, are ignored (not deleted, not read).
`GET /v1/tasks/status` reports `backend: caldav` (the public value does not change; the apps read capabilities, not a name).
A person who is not provisioned in the PIM gets `409 tasks.pim_not_provisioned`, never an empty list and never a fallback
to the old server. `503 tasks.pim_refused` means the signature was refused (secret, clocks or `ERI_PIM_DAV_ACTOR_ALLOW`).

**Rollback**: unset `TASKS_BACKEND` and recreate brain-assist. Each person is back on their connector's store, which
was never touched; anything created in the PIM in between has to be copied back with `migrate_caldav` the other way.
Design and security model: [eri-pim-tasks.md](../dev/eri-pim-tasks.md#the-brains-task-client-signed-actor).

## A derived deadlines calendar (built, off by default)

A task app shows VTODO; a phone's system calendar app shows events only. With `ERI_PIM_DUE_CALENDAR=1` eri-pim
generates a read-only calendar per person that shows every open task with a due date as an all-day event (removed
when the task is done, cancelled or loses its date; no write by clients, never written back to a task). Set
`ERI_PIM_DUE_CALENDAR_NAME` to the name people should see (for example the local word for "deadlines"). Design and
limits: [eri-pim-due-calendar.md](../dev/eri-pim-due-calendar.md).

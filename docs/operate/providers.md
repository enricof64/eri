# Choosing what is behind calendar, tasks, notes and contacts

ERI owns the function (the calendar and Today, ERI Task, ERI Note, contacts, a project's note folders); the service behind it is a **provider** you
choose in configuration. Nextcloud is one provider, not a requirement, and an install with none of it works. This page says what to pick, what each
choice turns on or off, and how to move later. The design and the reasons are in SPEC §989 (`docs/brain-assist/spec/0989-*.md`), on top of §784 and §246.

## What can be behind what

| Function | Providers | Where you choose | Default |
|---|---|---|---|
| Calendar and Today | any CalDAV server: Nextcloud, Radicale (the `calendar` install profile), Baikal, SOGo, Stalwart (not verified), iCloud (through the Google/iCloud mirrors) | Settings → Connected modules → **Calendar (CalDAV)** | the person's CalDAV, else their Nextcloud login |
| Tasks | `caldav` (any CalDAV server), **`internal`** (ERI's own store, no server), `vikunja` | **Tasks** → Archivio (`backend`) | `caldav` |
| Notes | **`internal`** (ERI's own store), `nextcloud` (Nextcloud Notes) | **Notes** → Archivio (`backend`) | `auto`: Nextcloud Notes for a person who linked Nextcloud, ERI's store otherwise |
| Contacts | any CardDAV server, kept in step with Monica by `vdirsyncer` (which also syncs Google and iCloud address books as a separate adapter) | **Address book (CardDAV)** | none |
| A project's note folders (ERI Work) | the same providers as notes: the space's own Nextcloud when it has an account, else ERI's own store | automatic, per space | |
| Files («save to my cloud», project folders, indexing) | the file layer, built apart (`FileStore`): not covered here | | |

`webdav-markdown` (notes as `.md` files in a WebDAV folder) is listed by `GET /v1/notes/status` as **not available**, with the reason: a folder that another
program can rewrite would make every phone delete notes (SPEC §784.2b, §989.6). Use the Markdown export (`GET /v1/notes/export`) or the nightly mirror instead.

## The server type (`flavor`)

The `caldav` and `tasks` connectors have a **Server type** field: empty, `nextcloud` or `generic`.

- **Empty** (what everybody has today): ERI reads the address. A plain URL is still assumed to be Nextcloud (`/remote.php/dav/…`) when the server does not
  answer discovery, so nothing that worked stops working.
- **`generic`**: any CalDAV server that is not Nextcloud. The address is used as typed and Nextcloud's path is not guessed (tasks, the calendar index and the
  Google mirror; the dashboard's own calendar endpoints still follow), and the two Nextcloud-only features below are off.
- **`nextcloud`**: force them on (a Nextcloud behind a path ERI does not recognise).

## What only Nextcloud has, and what you see without it

| Feature | With Nextcloud | With Radicale, Baikal, SOGo, internal… |
|---|---|---|
| Shared task lists between two people of the house | yes | **off**: lists stay personal. Trying to share answers *«this task server has no shared lists (that is a Nextcloud extension)»* (HTTP 501), never a generic error |
| «Who changed it» for a to-do edited in another app | yes (Nextcloud's Activity app) | off: such a change reads *«from another app»*; ERI does not even ask the server |
| Notes in Nextcloud's trash | Nextcloud's own trash | ERI's store has its own trash (same behaviour for the apps) |
| Keeping a note out of the Brain | the system tag `nobrain`, or a folder called `nobrain` | a folder called `nobrain` |

`GET /v1/tasks/status` and `GET /v1/notes/status` carry the flags (`capabilities`) so a client can hide a feature. Today the Android task app still draws the Share
menu and shows the server's sentence when it is used.

## Notes: choosing once, moving on purpose

The `notes` connector's **Archivio** is read **once**, the first time a person opens ERI Note. After that the choice is recorded and a change in Settings does **not**
move anything: it shows `migration_to` in the status and waits for you. This is deliberate: the apps treat a note missing from the list as deleted, so a switch
that guessed wrong would empty every phone.

To move a person's notes (dry run first, always reversible, never deletes):

```
docker exec brain-assist python -m assist.notes_migrate --user alice --to internal           # what would happen
docker exec brain-assist python -m assist.notes_migrate --user alice --to internal --apply
docker exec brain-assist python -m assist.notes_migrate --user alice --to nextcloud --apply  # and back
```

Sync every phone first; note ids change, and a phone that still holds the old ids sees those notes leave the list and the copies arrive. Nextcloud's trash is
not copied; the internal copies are kept (archived) after a move to Nextcloud, never deleted.

## Tasks: choosing and moving

Set **Archivio** to `internal` for ERI's own store (a SQLite file, `tasks.sqlite` next to the chat history, moved with `TASKS_STORE`; no other service). It
keeps everything ERI Task knows (subtasks, repeats, reminders, labels) and has no shared lists. An install that never chose it has no such file.
Moving between stores is not automatic. CalDAV → CalDAV (for example the old server to ERI's own PIM) is a byte-for-byte copy:
`python -m assist.tasks.migrate_caldav`, dry run first, see [task-store-move.md](task-store-move.md). Vikunja → CalDAV has
`tasks/migrate.py` (`docs/operate/vikunja-migration.md`). Internal ↔ CalDAV is a copy by `uid` that nobody has needed yet.

## Installing without Nextcloud (an 8 GB machine)

`install.sh --profile essential` is four containers (database, the core, brain-assist, the ingest): the audit of 19/12/2026 measured about 0.75 GiB at rest.
Add `--with-calendar` for Radicale (calendar, tasks and address books, `mem_limit` 256 MB). Then, per person:

- calendar: nothing to do (the installer provisions Radicale for a person who has no CalDAV and no Nextcloud);
- notes: leave **Archivio** on `auto` (ERI's store, since there is no Nextcloud) or set `internal`;
- tasks: `caldav` (Radicale, the default once the calendar is linked) or `internal` if you do not want a server at all;
- contacts: only with Monica; point the **Address book (CardDAV)** connector at Radicale;
- the model: a remote endpoint (the machine does no inference) or `--with-models` on CPU; skip the reranker on 8 GB.

What still needs the file layer: «save to my cloud», project folders, and indexing a Nextcloud/WebDAV drive. Until it lands, `local_folder` (a read-only folder) indexes
your own files. The Brain, chat, agents, memories, journal, search, calendar, tasks and notes all work.

## Checking a provider

- Any CalDAV/CardDAV server: `PYTHONPATH=packages:shared python3 install/carddav_check.py URL USER PASSWORD --vdirsyncer` (discovery, vCards, the outbound guard, the sync plan,
  and that the Nextcloud-only flags are off). CI runs it against a real Radicale (`.github/workflows/providers.yml`).
- Calendar and tasks through ERI's own code: `install/calendar_check.py` (see its header).

Not verified yet: Stalwart, Baikal and SOGo as CalDAV/CardDAV servers, and a real Nextcloud behind the new flags (the test server is recorded from its shapes).

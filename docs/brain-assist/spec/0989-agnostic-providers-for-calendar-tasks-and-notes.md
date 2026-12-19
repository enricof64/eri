## 989. ERI is agnostic about what is behind calendar, tasks and notes (2026-12-19, branch `feat/agnostic-calendar-notes`)

Decision of the owner: the function (calendar, tasks, notes, contacts, a project's note folders) belongs to ERI; the service behind it is a
provider chosen in configuration. Nextcloud is one provider, not a dependency. This section is steps 2 and 3 of the plan in the Nextcloud
dependency audit (19/12/2026), on top of §784 (standard providers) and §246 (ERI's own notes store). The file layer (`FileStore`, step 1) is
built apart and is not touched here.

Nothing changes for an install that sets none of the new fields: Nextcloud as the provider behaves exactly as before.

### 989.1 Capability flags, never a generic error
What only Nextcloud has is a FLAG of the provider, decided per server, read by every route, tool and app, with a plain message where it is off.

| Capability | Where it is a flag | On when | Off means |
|---|---|---|---|
| Shared task lists (`oc:share`, `oc:invite`) | `tasks.backend.Capabilities.sharing` | CalDAV home under `/remote.php/dav/` or connector `flavor = nextcloud` | lists stay personal; `PUT .../shares/...` is `501 tasks.unsupported` with the reason, `GET .../shares` is empty with nobody `shareable`, `can_share` is false; no `created_by`/`assigned_to` attribution is written |
| Who changed a to-do in another app (OCS Activity) | `Capabilities.attribution` (new, additive) | same | `CalDavBackend.activities()` answers «none» without making the request |
| Notes: trash, images, drawings, folders, work-space folders, search, how a note is kept out of the Brain | `notes_providers.NotesCapabilities` in `GET /v1/notes/status` | per provider | the flags are in the status the apps read |
| Task / note provider and what it can do | `GET /v1/tasks/status`, `GET /v1/notes/status` | | |

`brain_core.dav.nextcloud_features(home, flavor)` is the one rule for «is this Nextcloud»: `flavor` `nextcloud`/`generic` wins; otherwise the
layout of the calendar home decides. **No `flavor` keeps the old behaviour**: a plain URL is still assumed to be Nextcloud (the layout
`/remote.php/dav/calendars/<user>/`) when discovery says nothing, because discovery can fail on a LAN address that redirects to another origin.
Only an explicit `flavor = generic` turns the Nextcloud guess off.

`flavor` is a field of the `caldav` and `tasks` connectors (validated: empty, `auto`, `nextcloud`, `generic`) and `generic` is honoured by the task
backend, the calendar index of the ingest (`caldav_home`) and the Google mirror worker (`collections_home(url, user, flavor)`). **Not yet** by the
dashboard's own calendar endpoints (`eri-brain-api/brain_api/calendar.py`, which an open agenda PR is editing): there a plain URL is still guessed as
Nextcloud when discovery says nothing. CalDAV/CardDAV discovery (RFC 6764, §784.8) is unchanged. A real Radicale proves it: `install/carddav_check.py` (CI job `providers.yml`) now also asserts the flags are off for it.

**Apps.** The server side is complete: flags in the status, `501` with words, nothing Nextcloud-only requested. The Android task app does not yet
read `capabilities.sharing`: it still draws the Share menu on a list and shows the server's `501` text when it is used (`can_share` from
`/v1/tasks/people` is false). Hiding the menu is a few lines in `TaskDrawer.kt`/`TaskSettingsContent.kt` (pass `onShare = null` when the status says
`sharing: false`); not done here because it needs a Gradle build (the server has none) and §784 rule «change the apps as little as possible». The notes
flags are new and no app reads them yet.

### 989.2 Tasks: providers `caldav` and `internal`
`tasks.backend` of the person's `tasks` connector: `caldav` (default; any CalDAV server), `internal`, `vikunja`.
- **`internal`** (`assist/tasks/internal_store.py`): ERI's own store in `tasks.sqlite` next to the chat history (`TASKS_STORE` to move it),
  versioned migrations, per person, no other service. Full `model.Task`; strong ETags, `If-Match`, `412` with the current task, retried create with
  the same `uid` is the same task; sharing and attribution off.
- `tests/test_tasks_contract.py` runs every route against four stores: Nextcloud CalDAV, plain CalDAV (the in-memory fake has a `plain` mode: other
  layout, no `oc:`/`nc:` properties, no OCS, no share verb), `internal`, Vikunja. Differences are asserted through `capabilities`, never through a name.
- Moving tasks between stores: `tasks/migrate.py` (Vikunja → CalDAV) exists; internal ↔ CalDAV is a copy by `uid` and is not built (nobody has asked).

### 989.3 Notes: the provider table and the choice
- `assist/notes_providers.py`: `internal` (ERI), `nextcloud` (shown as «Nextcloud Notes», stored slug unchanged, alias `nextcloud-notes`),
  `webdav-markdown` (declared, **not available**, with the reason; see 989.6). `GET /v1/notes/status` gains `provider`, `capabilities`, `providers`,
  `desired`, `migration_to`, `space`, `read_only` (all additive).
- **Choosing**: connector `notes`, field `backend` (`auto` | `internal` | `nextcloud`), per person, from Settings. It decides **only the first
  record** (§246.3). Later it can only point at the migration (`migration_to`): a setting that flipped the store would be the empty-list wipe the
  contract guards against. Asking for Nextcloud Notes with no Nextcloud linked records nothing (`reason: nextcloud_unlinked`). An explicit `internal` is
  not followed onto a connector that appears later (the automatic rule of §246.3 still follows it for `auto`).
- **Moving**: `python -m assist.notes_migrate --user U --to internal|nextcloud` (also `nextcloud-notes`). It was already bidirectional; verified
  symmetric where it matters (copy first, switch only with no errors, never destructive, resumable, there-and-back keeps each note once). Deliberate
  asymmetries, written in the module: Nextcloud's trash is not copied; the internal copies are archived, not deleted; Nextcloud is only read.
- Shared contract: `tests/test_notes_contract.py` (60 tests, every route against Nextcloud Notes and the internal store, plus the flags check).

### 989.4 The `space` dimension: a project's note folders with any provider
This **amends §246.3's «work spaces have none»**: a work space now can have notes, in the store that was recorded for it, and only for a client that asks.
A work space's scope id (`w-xxxxxxxx`, the shape only `scopes.spaces` makes) is an owner of notes in the internal store, **with no new column and no
migration**: the owner already isolates every statement. `eri-brain-api/notes_store.py` accepts it next to a person (a shared group or an agent still gets
`403 notes.personal_only`); its notes never reach the Brain's search (the feed is personal only).
- **Written once, never re-derived** (§246.3, for spaces too): the first use records the space's store (`nextcloud` if the space has its own Nextcloud
  account, else `internal`) with the same `PUT /choice`; afterwards the record rules (`notes_backend.space_store`). Unlinking the space's Nextcloud does not put
  its notes on an empty internal store, linking one later does not hide the notes it has. An unreadable registry or record is a 503, never «no Nextcloud».
- A space **on Nextcloud** keeps its notes there, as before (`reason: work_space`).
- A space **on the internal store** serves `/v1/notes/*` from it under its scope (same contract). Members who may write (`principal.writable`) read and
  write, others read (`403 notes.read_only` on every write, the Markdown import included); a **project-scoped** member gets none (`space_project_scope`): the
  store is space-wide, not filtered by project.
- **Opt-in by the client.** The apps send `X-Brain-Space` on almost every request while a work space is open; a notes client answered with a space's empty list
  would drop its personal notes (a note missing from the list is a deleted note). So `/v1/notes/*` under a space still answers the old `503 work_space`
  unless the request also carries `X-Brain-Notes-Scope: space`. No app sends it today: the dimension serves the project note-folder pickers (`work_hub`)
  and is ready for a space notes screen.
- `work_hub` `links/check` and `links/browse` for `note_folder` read the categories from whichever provider holds the space's notes; before, a space with
  no Nextcloud answered `not_configured` and the picker was disabled. `nextcloud_folder` still needs a file provider (the file layer).
- Not decided here: who may write a space's notes is `principal.writable` (the space's own rule for its scope); a finer role (for example only managers)
  is a product call.

### 989.5 Contacts
Unchanged: ERI speaks CardDAV generically (§784.8); `vdirsyncer` stays a separate adapter for Google/iCloud and for the Monica pair. The historical pair
`nc_monica_<profile>` read from `NEXTCLOUD_URL` is NOT migrated here: its sync state is tied to the name, rehearsal on a copy is required (audit R5).

### 989.6 Decisions and conflicts for the owner
1. **`webdav-markdown` as a live provider.** Asked for, not built, on purpose: §784.2b recommends against it (a re-sync that drops files makes every phone
   delete those notes, §246.3), and it needs `FileStore`. What is safe and exists: Markdown export/import and the one-way mirror. If the owner still wants
   it: an index of ids kept by ERI (not derived from paths), deletion only through ERI (an absent file is «unreachable», never «deleted»), and the contract
   flags `trash`/`drawings` off. Estimate 20–30 h plus the file layer.
2. Who may write a space's notes (989.4, last bullet).
3. The calendar paths in `eri-brain-api/brain_api/calendar.py` still say «Nextcloud CalDAV is not configured» and read `NC_*`; left for after the open
   agenda PR that edits the same lines. Neutral wording and `CALDAV_*` aliases are a four-line follow-up.
4. Previews, deep links and the `nobrain` system tag belong to the file layer (`FileStore.capabilities`): they are already source-conditional
   (`share_card` only asks Nextcloud for a Nextcloud file, `nextcloud_link` is `None` without `PUBLIC_NEXTCLOUD_URL`); the flag lands with `FileStore`.

### 989.7 What is verified
Real Radicale 3.9 (pip, local): CardDAV check, CalDAV discovery, and `CalDavBackend` end to end (list, create, list, delete; flags off, `activities` none, share
`501`). Not verified: a real Nextcloud (the in-memory fake is recorded from its shapes), Stalwart, Baikal, SOGo.

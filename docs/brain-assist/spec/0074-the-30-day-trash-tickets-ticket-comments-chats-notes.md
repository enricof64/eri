## 74. The 30-day trash: tickets, ticket comments, chats, notes (2026-10-15, branch `feat/trash-30d`)

Owner's decision: «put a trash, also for note, and for chat, 30 days then gone forever». Replaces decision 4 of
[the Phase 2 design](../../design/work-phase2.md) §13 («hard delete, no trash»). Migration `0011_trash` (mem0-api, +
rollback) and history migration 11 (brain-assist). Modules: mem0-api `tickets.py`, `ticket_sync.py`; brain-assist
`trash.py` (new), `history/` (store, service, routes), `notes.py`, `spaces_gateway.py`, `artifacts/routes.py`.

### 74.1 One rule for the three

- **Delete = into the trash.** The item gets `deleted_at` / `deleted_by` and is hidden from every list, count,
  search, feed, notification, sync, memory job and ERI context, exactly as if it were gone — but it is kept.
- **Restore** puts it back where it was, with the same visibility rules as before. **Delete forever** and
  **«Svuota cestino»** remove it for good. Both only for **who could delete it**: who trashed it (while they can still
  see it), or whoever holds the delete right there now (the space's owners/admins, a project admin for tickets).
  Anything else — another space, another person, a live item — answers `404` (never `403`: nobody learns that
  someone else's item is in a trash).
- **The purge**: what has been in the trash for `TRASH_RETENTION_DAYS` (default 30, 1–3650) is deleted for good by
  brain-assist's daily worker `trash_purge` (`TRASH_PURGE_S` = 86400, first pass 15 minutes after start;
  `TRASH_PURGE=0` turns it off). Listings show `purge_after`.

### 74.2 Tickets and comments (mem0-api)

| Route | Who | What |
|---|---|---|
| `DELETE /v1/spaces/{sid}/tickets/{ref}` | `tickets.delete` (as §58) | into the trash: `{status: "trashed", id, key, deleted_at, purge_after}`; audit `ticket.trash` (key only); event `trash` |
| `DELETE …/tickets/{ref}/comments/{cid}` | as §58 (own, or any for owner/admin) | into the trash: `{status: "trashed", …}`; event `comment_trash` |
| `GET /v1/spaces/{sid}/trash?project=` | any member | `{retention_days, items}` — what the caller may restore: `kind` `ticket` (`key`, `title`) or `comment` (`ticket_key`, `ticket_title`, `author`, `excerpt`), `deleted_at`, `deleted_by`, `purge_after`; newest deletion first. A trashed ticket's comments are not listed: they go and come back with it |
| `POST /v1/spaces/{sid}/trash/{id}/restore` | the deleter, or `tickets.delete` / `comments.delete` (a comment's author with `comments.delete_own` too) | back, with its comments, links, attachments, history; audit `ticket.restore`; events `restore` / `comment_restore` |
| `DELETE /v1/spaces/{sid}/trash/{id}` | same | delete forever (the old hard delete); audit `ticket.purge` |
| `DELETE /v1/spaces/{sid}/trash?project=` | any member | «Svuota cestino»: everything the caller may delete forever there; `{tickets, comments}` |
| `POST /v1/internal/trash/purge {days?}` | service credential | the daily purge; counts only; `available: false` without 0011 |

The same routes exist under the internal door (`/v1/internal/spaces/…?as_user=`) and, for the apps, in brain-assist as
`/v1/app/spaces/{sid}/trash…` (forwarded with the person's own token, §56.4). All `404 spaces.disabled` with the flag
off; work spaces only (`422 tickets.work_only`). `{id}` is a ticket id (`tk_…`) or a comment id (`tc_…`).

- **Hidden** = `get` by id or key, lists (`q` search too), `/v1/me/work`, the feed and the hub's activity, the
  service-wide events (so no notification), links and parents (a trashed ticket cannot be linked or made a parent).
  A child of a trashed ticket keeps its `parent_id` until the purge (then `ON DELETE SET NULL`).
- **Attachments** stay on disk while their ticket (or comment) is in the trash: they are hidden, but
  `/v1/internal/tickets/attachments/known` still lists them, so the §64 sweep keeps the files. The purge deletes the
  rows (cascade) and the sweep removes the files; the worker runs the sweep right after a purge that deleted anything.
- **A project with tickets in the trash** still cannot be deleted (`409 project.has_tickets`): empty its trash first. A
  workflow status used only by trashed tickets is still «in use».
- **Without 0011** (an older database): deletes stay permanent exactly as before and the trash routes answer `503
  trash.unavailable`. mem0-api applies 0011 at start when missing (read-only probe first, the §49.4 pattern).

### 74.3 Tickets synced with a tracker (GitHub)

- **Deleting a synced ticket never deletes the remote issue** (it never did). While the ticket is in the trash its
  **mapping stays** (`brain_ticket_remote`): the issue is not imported again as a new ticket, and changes made on GitHub
  meanwhile are applied to the trashed ticket silently (no feed, no notification).
- Its **outbox waits**: queued `update_issue` / `create_comment` rows are not claimed while the ticket (or that comment)
  is in the trash, and agents' held comments are not listed nor publishable. A **restore resumes** them.
- **A trashed comment** that we published stays on GitHub; **deleting it forever** deletes it there too, as a delete
  always did (only comments we created, §69).
- **The purge drops the mapping and the queue** (cascade); the issue stays on GitHub, untouched. The issue is then unknown
  to ERI Brain: if it changes later, the next poll imports it again as a new ticket, like any other issue of the
  repository. To keep it out, close or transfer it on GitHub, or set the tracker to `export: none`/unlink it.

### 74.4 Chats (brain-assist history)

| Route | What |
|---|---|
| `DELETE /v1/history/conversations/{id}` | into the trash: `{deleted, trashed: true, deleted_at, purge_after}` (same rights as before: §16.6, a work chat's author or a space admin) |
| `GET /v1/history/trash?scope=&limit=` | `{retention_days, results}` — conversations as in the lists, plus `deleted_at`, `deleted_by`, `purge_after`; in the request's space only |
| `POST /v1/history/trash/{id}/restore` | back (the conversation as in `GET /conversations/{id}`) |
| `DELETE /v1/history/trash/{id}` | delete forever: messages, attachments, artifacts |
| `DELETE /v1/history/trash?scope=` | «Svuota cestino»: `{purged}` |
| `DELETE /v1/history/projects/{id}?delete_conversations=true` | the folder's chats go to the trash (unfiled when restored): `conversations_trashed` |

- A trashed chat is not found by any read, list, count, search, export, turn (`404 history.not_found`), artifact
  (`404`) or condensation. Its pending end-of-conversation **memory episode is dropped** (a trashed chat never feeds the
  memory; after a restore only new turns do), its timers and follow-ups are cancelled, sessions bound to it are
  unbound. A turn still running when its chat is trashed is not recorded.
- Its **artifacts stay** (hidden) until the purge: the §18 sweep now only removes artifacts of conversations that no
  longer exist at all.
- Retention (`CHAT_HISTORY_RETENTION_DAYS`, §16) is unchanged and independent: it may delete old chats directly.

### 74.5 Notes (ERI Note): Nextcloud's own trash bin

ERI Note's notes are files of the person's Nextcloud (Notes app API, §24). Deleting one through the Notes API puts the
file in Nextcloud's trash bin (`files_trashbin`). A second trash of ours would mean copying the notes out of Nextcloud;
instead brain-assist shows **Nextcloud's** trash bin, notes only:

| Route | What |
|---|---|
| `GET /v1/notes/trash` | `{available, retention_days, items: [{id, title, category, deleted_at, purge_after, size}]}` — the trash bin entries that were notes (files under the Notes folder with the note suffix; never `.attachments.*`, never any other file of the account) |
| `POST /v1/notes/trash/{id}/restore` | WebDAV `MOVE …/trashbin/<user>/trash/<id>` → `…/restore/<id>` (Nextcloud renames it if the name is taken); the app sees it at its next pull |
| `DELETE /v1/notes/trash/{id}` | delete forever |
| `DELETE /v1/notes/trash` | «Svuota cestino» of the notes only |

- Owner only, like every note route (a shared account has no notes: `503 notes.not_configured`).
- **Retention**: Nextcloud expires its trash bin by `trashbin_retention_obligation` (config.php; `'30, 30'` = exactly 30
  days; the default `auto` keeps at least 30 days and deletes when space is needed). brain-assist also deletes for good
  the notes older than `TRASH_RETENTION_DAYS` when the trash is listed. Without the trash bin app `available: false`
  (and deletes there were and are permanent).

### 74.6 Migrations and rollback

- mem0-api `0011_trash`: four nullable columns (`brain_tickets`, `brain_ticket_comments`: `deleted_at`,
  `deleted_by`) and two partial indexes on the trashed rows. Rehearsed with `scripts/db-migration-rehearsal.sh
  0011_trash` on a copy of the production schema (apply, no-op re-apply, the previous images' queries, rollback
  identical, apply again) with `mem0-api/tests/pg_trash_check.py`. `rollback/0011_trash.sql` empties the trash first (or,
  edited, restores everything): dropping the columns alone would bring every trashed row back.
- brain-assist history migration 11: two nullable columns on `conversations` and a partial index; older images read a
  trashed chat as live. Tested on an older database copy (`test_history_migration_11_is_additive`).
- An **image rollback** (mem0-api or brain-assist before this PR) shows trashed items as live again until the purge of
  the new image runs: roll the images back together with `rollback/0011_trash.sql` if that matters.

### 74.7 Tests

mem0-api `tests/test_trash_api.py` + `tickets_harness.scenario_trash` (in memory and on real Postgres through
`pg_trash_check.py`): hidden everywhere, restore / forever / empty by the right people only, leaks (another space by id,
a non-member, the server administrator, a bound token, a personal space), the purge with the configured retention,
without 0011 the old behaviour; Postgres only: the mirror, attachments kept then swept, the sync around a trashed
ticket. brain-assist `tests/test_trash.py`: chats (hidden, restore, forever, empty, purge, memory episode, a running
turn, folder delete, migration 11, work space vs Personal both ways), notes (Nextcloud trash bin through a fake, notes
only, expiry, no trash bin), the app routes forwarded as the person, the worker.

### 74.8 The «Cestino» views (branch `feat/trash-30d-ui`)

- **Web dashboard**, chat tab: the account menu has «Cestino» (`js/chat/trash-ui.js`, logic in `js/chat/trash.js`): the
  chats in the trash and, in a work space, its tickets and comments the person may restore (mem0-api
  `/v1/spaces/{sid}/trash`); restore, delete forever, «Svuota cestino». Deleting a chat now says it goes to the trash.
- **ERI Chat** (Android): Recenti → account menu → «Cestino» (`TrashPage`, `HistoryViewModel.trash`).
- **ERI Note** (Android): a «Cestino» row in the drawer (`NotesTrashScreen`): Nextcloud's trash bin; a restore syncs
  at once. The sync engine now fetches a note the list reports as unchanged but the phone does not have (a note restored
  from the trash keeps its old modified time and came back «pruned»).
- Tickets in the apps: the Lavoro shell (§77) can use `/v1/app/spaces/{sid}/trash…` (§74.2).


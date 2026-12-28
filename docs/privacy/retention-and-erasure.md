# Retention, erasure and export

## Retention

Per class, per person, with the default of each, in [`../operate/retention.md`](../operate/retention.md). The mode is `dry_run`
until the host sets `RETENTION_MODE=live` on **both** brain-assist and eri-brain-api.

## Erasing a person, a space or a project (GDPR art. 17)

`POST /v1/admin/erase` on eri-brain-api. Administrators only; never with a service token, never while "configure as"
(impersonation) is active.

```
{"kind": "user" | "space" | "project", "id": "<id>", "scope": "<scope>"   (project only), "confirm": "<the exact id>"}
```

1. **Dry run (no `confirm`).** Nothing changes. The answer lists every layer with the number of rows or files it would
   remove, and `not_erased`.
2. **Deactivate first.** A person must already be deactivated (`DELETE /v1/users/{id}`, which only deactivates) and a space
   must already be deleted; otherwise the live run answers `409 erase.still_active`. The primary user, shared scopes (the
   family scope) and agents are refused: those are handled by hand.
3. **Live run.** `confirm` must equal `id` exactly. Layers run derived copies first and the raw memory rows last:

   | Layer | What goes |
   |---|---|
   | `graph_cache`, `graph_aux`, `graph_files` | extracted entities and relations, alias and exclusion rows, the Kuzu database and the snapshot of the scope |
   | `rag_documents` | every indexed chunk and vector of the scope, queued ingest jobs, distillation candidates and tombstones (eri-rag-api) |
   | `pim_contacts` | everything the person (and the agents they own) hold in eri-pim: people with their notes, timeline, commitments, photo links, special dates, relations, aliases, reminders and tags; address books with their cards; calendars with their events and sync links; device passwords; scheduling rows; the change journal of those collections; the importer's undo traces; photo bytes no other card uses. eri-pim deletes in one transaction and then rewrites its plain-file mirror, so the vCard, iCalendar and JSON files (and their folders) are gone too. The dry run runs the same statements and rolls back. Skipped, and said in `not_erased`, when eri-pim is not configured or is switched off |
   | `assist_stores` | every SQLite and JSON store of brain-assist that has a `user_id`/`owner` column or key (matched exactly, lowercase ids): chats and their attachments (files too), calls with their audio, raw transcripts and after-call notes (the transcripts live in a separate raw file and carry the owner id, filled from the call row before the sweep), notes, push and APNs registrations, reports, preferences. SQLite runs with `secure_delete` and every full-text index is rebuilt afterwards, because an FTS5 index keeps the words of deleted rows until it is merged (brain-assist) |
   | `capture`, `phone_sms`, `insights`, `proposals`, `notes`, `google`, `sync_identities`, `settings` | the matching Postgres rows; Google tokens are deleted with their account |
   | `access` | MCP tokens and "configure as" sessions |
   | `space_content` | the person's personal space and what is in it: projects, tickets with their comments, links and attachments, project documents and decisions, goals, the wiki (pages, versions, links); for a work space, its wiki and documents (its projects must already be gone: `delete_space` refuses while any exist) |
   | `memory_history` | mem0's own change log of the memories (only the rows really deleted are counted; if this mem0 build does not expose the log, the answer says so in `not_erased` instead of reporting it done) |
   | `memories` | the memory rows: facts, journal, diary text, coding sessions, the change-log lines (vectors included) |
   | `registry` | name, e-mail addresses and persona text are scrubbed, memberships and grants removed, a tombstone row stays: the id cannot be created again, and `PATCH /v1/users/{id}` on it answers `409 user.erased`, so a reactivation cannot let the next ingest index the person's sources again |

   The Markdown mirror (owned by the ingest container) is removed at the start of its next cycle, from the list of erased ids.
   A layer in another service that cannot be reached does not stop the others: the memories still go (a deleted space must not
   keep them because a neighbour was down), only the tombstone is held back, and the answer is `status: partial` with the
   failing layers. Repeat the same request: the target is found again through its deactivated registry row. For a space that was
   already deleted, pass its `space_id` (`ws_...`) so its wiki and documents are found; it is checked against the scope.
4. **Audit.** Two rows in `brain_admin_audit` (`erase.begin`, `erase.done` or `erase.partial`) with layer names and counts only.
5. **Space.** Deleting a space (`DELETE /v1/spaces/{id}`) now runs the same erasure for the space scope and its agent scope and
   reports it as `data_purge` in the answer. **Project:** only the memories tagged with the project (and their graph rows and index
   chunks) go, never the whole scope.

### Forgetting one person (a contact), and the trash window

Deleting a contact in the address book only moves it to the trash: the notes, the timeline, the commitments, the photo links and the
special dates stay, in the database and in the plain-file mirror. To remove a person for good:

`POST /v1/people/{id}/forget` on eri-brain-api. **The signed-in person only** (OIDC sign-in, for their own contacts): an agent, a
service credential, a client's MCP token, "configure as", the unauthenticated LAN port and a work space all get `403 forget.person_only`.
Without `confirm` it is a dry run with counts; `confirm` must be the exact person id. The person the account is cannot be forgotten.

| Layer | What goes |
|---|---|
| `rag_documents` | the indexed document of the contact under the new id, and the frozen copy of the old CRM found through the contact's legacy reference (never by the new id) |
| `people_summary` | the short summary of the person |
| `assist_stores` | the assistant's address decisions for them (links, the candidates they came from, the day summaries of those addresses, their id inside other suggestions) and **every copy of the contacts backup** (the folder is emptied; today's copy is written again afterwards) |
| `pim_contacts` | LAST: the person and everything about them in eri-pim: cards (with a delete tombstone so phones and Macs drop them), notes, timeline, commitments, photo links, special dates, relations, aliases, reminders, tags, photo bytes no other card uses, the importer's undo traces; then the plain-file mirror is rewritten |

If a layer fails, the person is still there (the eri-pim rows go last) and the same request repeats. Audit rows `person.forget.*` carry the
scope, the id and counts, never a name or a text.

**The trash window.** With `PIM_TRASH_PURGE=on` the nightly retention run also forgets every contact moved to the trash more than
`PIM_TRASH_RETENTION_DAYS` ago (default 30, `0` = keep for ever), with the same `RETENTION_MODE` safety as the other classes (it counts
until both containers say `live`). It is off by default; its report is the `deleted_contacts` class in the retention report.

What remains: the offsite snapshots and database dumps (older copies), the Markdown mirror of the indexed document (removed by the ingest
container at its next pass), and what the person wrote or said about the contact elsewhere (memories, journal entries, chats, call records).

### Rule for shared scopes

What a person put in a shared scope (the family scope, a project) belongs to that scope and is **not** deleted when the person is
erased. The person (or an administrator) removes those items one by one, or decides to anonymise them. Decision to confirm:
`OWNER-ACTIONS.md`.

### What remains

- **Backups**: database dumps (14 days), the SQLite snapshots of brain-assist and the offsite restic repository keep the data until
  they age out. Rewriting them is the owner's decision; ERI never does it.
- Chats of a work space are keyed by author and space in brain-assist: the person's own stores go with the person, a space's
  chats go when their owner deletes them. Audit-log entries that name the person, and what they wrote in a work space they did not
  own, belong to the log and the space.
- Contact cards **about** the person that sit in somebody else's address book belong to that other person and are kept.
- Files in Nextcloud and Paperless, the photos in Immich, an old CRM that is still installed: the *sources*. The index built from
  them is removed here; the sources are erased in their own application.
- Third parties: whatever a cloud model provider or a public geocoder received (see the table in
  [`../privacy-and-security.md`](../privacy-and-security.md)).
- The change-log line that the *automatic* replacement of a fact (same `fact_key`, a newer value) writes still carries the old
  value: that is the history feature, not a deletion. If the person later deletes the fact, that older line stays until the
  `supersession` class (365 days) expires it, or until the cleanup in `OWNER-ACTIONS.md`.
- A project erase also drops the scope's Kuzu graph files and snapshot (derived: they are rebuilt at the next refresh).
- `delete_space` now waits on the calls to the index and to brain-assist, so it can take longer than before.
- Old change-log lines written **before** 2026-12 still contain the old text of deleted or corrected memories. They expire by the
  `supersession` retention class (365 days); to remove them now see `OWNER-ACTIONS.md`.

## Export (GDPR art. 15 and 20)

`GET /v1/me/export` (OIDC sign-in only: not the unauthenticated LAN port and not a client's MCP token) returns a ZIP of JSON Lines: profile, memories, journal, coding sessions, graph, every indexed document chunk,
notes, SMS, proposals, insights, settings and the assistant's stores (chats, calls, push registrations...), plus `MANIFEST.json`
with the counts and any layer that could not be read, and a `README.txt`. Embeddings and secrets are left out.

An administrator can do the same for a person at `GET /v1/admin/export/user/{id}` (or `space`), as themselves, audited as `export.admin`.
"Configure as" sessions cannot export: the export routes are on the impersonation deny list on purpose.

The export zip now carries a `pim/` folder with the person's contacts and calendars in eri-pim, in the plain-file mirror's own
layout: every card as a vCard (and one combined `_all.vcf` per address book), every event as iCalendar, and
`pim/brain-data/<person>.json` with the people and everything about them (notes, timeline, commitments, photo links, relations,
reminders, special dates). Device passwords are not in it. A gap (eri-pim down) is listed in `MANIFEST.json` under `errors`; a
switched-off or unconfigured eri-pim under `skipped`.

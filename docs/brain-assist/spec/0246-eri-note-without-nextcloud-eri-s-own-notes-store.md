## 246. ERI Note without Nextcloud: ERI's own notes store (2026-11-16, branch `feat/notes-internal-store`)

ERI Note worked only for a person with a Nextcloud connector (§24). Now a person without one gets the same app on
ERI's own store; with a connector everything stays exactly as it was. The apps and the dashboard did not change: they
speak `/v1/notes/*` and nothing else, and both stores answer it alike.

### 246.1 What is where
- **mem0-api** (`mem0-api/notes_store.py`, migration `0014_notes`, rollback beside it): `brain_notes` (id bigint, owner, title,
  content, category, favorite, `modified` as the client says, `updated` as the server clock, `rev` and the strong `etag`,
  `deleted_at` = the trash, `archived_at`/`migrated_to` = migrated away, `source_ref` = `nextcloud:<id>` when copied from
  there), `brain_note_files` (images, drawings and their `.ink.json` strokes, as `bytea`: same backups as the text, no new
  volume) and `brain_notes_backend` (which store a person is on). Routes `/v1/internal/notes/*`, **service credential only**, always
  with `user_id`; every statement names the owner, so another person's note id is a plain 404. One `NoteService` runs over
  `PgNoteStore` and over `MemoryNoteStore`.
- **brain-assist** (`assist/notes_backend.py` the selector, `assist/notes_internal.py` the translation, `assist/notes.py` hands
  over per route when the person is on the internal store, `assist/notes_migrate.py` the migration).
- **mem0-ingest** (`ingest_notes`) feeds the RAG.

### 246.2 Same semantics as Nextcloud Notes (proved, not assumed)
`brain-assist/tests/test_notes_contract.py` drives the public API only, once per backend (`BACKENDS`): `ETag` / `If-Match` / the
`etag` in the body, 412 with the current note and nothing overwritten, `prune_before` (a note unchanged since is `{id}`
only, one not in the list was deleted), the list `ETag` and 304 (every create, change, delete, restore changes it, so a stale
`If-None-Match` is never a 304), `exclude`, `category`, categories, the trash (items `<id>.d<deleted>`, restore under the
**same id**, purge, empty, retention expiry), images for every type a phone sends (real magic bytes, HEIC included),
drawings (PNG + strokes, a new pair per save), `.attachments.<id>/<name>` paths and their traversal refusals, the push to the
other devices, dictation and «Ask ERI». What only Nextcloud does (a read-only note, its own HTTP errors, where its files
land) stays in `test_notes.py`. The tests run the **real** mem0-api router over the in-memory store (`tests/notes_mem0.py`),
not a second implementation; `mem0-api/tests/test_notes_store.py` runs the service over the in-memory store **and** over
`PgNoteStore`'s real SQL on SQLite (`tests/notes_sqlite_pg.py`), `tests/pg_notes_check.py` over real Postgres (migration rehearsal).

Differences kept on purpose: a note title follows the first line of the text when an update gives the text and no title (as
Notes does); `readonly` is always false; the restore and the purge do not push to the other phones (as before).

### 246.3 Which store a person is on: written once, never re-derived
`GET /v1/notes/status` gains `backend` (`nextcloud` | `internal` | null) and `migration_available` (additive). A selector that
re-derived the store from the connector on every request could put a person on an empty list, and the contract says a note
missing from the list was deleted: every phone would throw its notes away. So:
- **first use records it** (`PUT /v1/internal/notes/choice`, first write wins): `nextcloud` for a person with a connector of
  their own, `internal` otherwise; then the record rules;
- recorded `nextcloud` and the connector is gone → `configured: false`, `reason: nextcloud_unlinked`, 503 on the routes: **never**
  an empty internal store;
- recorded `internal` and a connector appears → stays internal, `migration_available: true`, until the migration runs;
- an unreadable connector registry or an unreadable record is **503 `notes.unavailable`**, never «not linked»
  (`docstores.nextcloud_conf_strict`; the old lookup turns a failure into «nobody linked» and caches it). A mem0-api without the
  notes routes (404, deploy order) keeps a person with a connector on Nextcloud;
- a shared account (a group, an agent) has no notes, as before (`shared_account`). Notes are personal; work spaces have none
  (`work_space`);
- Nextcloud people must not depend on the new store being healthy: a good connector or record answer stands in for up to 10 minutes
  while mem0-api restarts (failures are never cached as answers); a mem0-api whose 0014 did not apply answers 404 (`notes.unavailable`),
  which keeps connector holders on Nextcloud; a connector holder whose first record cannot be written is served from Nextcloud and
  recorded next time;
- a person who opened ERI Note before linking Nextcloud and wrote nothing (not even a trashed note) is recorded `internal`; the selector
  switches that record to `nextcloud` on its own as soon as a connector exists and the internal store is still empty (one atomic
  `UPDATE … WHERE NOT EXISTS`), so linking Nextcloud shows their notes as it always did.

### 246.4 Migration, both directions
`python -m assist.notes_migrate --user <id> --to internal|nextcloud [--apply]`: dry run by default, idempotent, resumable, never
destructive, switches the record only at the end of a run with no errors.
- Nextcloud → internal: copies title, text, folder, favourite, modified, images and drawings, keyed `nextcloud:<id>` (a second
  run adds only what is new; an archived copy comes back as the same note), switches the record, waits out the selector's cache,
  then copies again what changed or arrived on Nextcloud meanwhile (an internal copy edited in the meantime is kept and reported
  as a conflict). Nextcloud is only read. Nextcloud's trash is not copied; files that are not images or strokes are reported
  (`files_skipped`) and not copied.
- internal → Nextcloud, in this order so that a phone never sees its notes disappear: (1) for every note, create it, write the
  Nextcloud id on the internal note **before** copying the files (a rerun resumes it, no twin), copy the PNG and the `.ink.json`;
  the internal notes stay listed; (2) with no errors, switch the record; (3) wait longer than the selector's 30 s cache; (4) copy again
  what was edited or created meanwhile, then **archive** the internal notes (kept, out of every list, the RAG and the quota). A run that
  stopped after (2) is finished by running it again.
- Ids change, so `.attachments.<old>/` in the text is rewritten. A phone still holding the old ids sees those notes leave the list and the
  copies arrive: sync every phone first.

### 246.5 Limits, isolation, RAG
- Per person: images ≤ 10 MB, strokes ≤ 2 MB, a storage quota `NOTES_QUOTA_MB` (default 512, the trash counts, a purge frees it,
  507 `notes.storage_full`), at most `NOTES_MAX_PER_USER` notes (default 20000). The bytes decide the image type (a PNG that says
  JPEG is a 415); file names are one segment of `[A-Za-z0-9._-]`.
- RAG: source `notes`, doc_id `notes:<owner>:<id>`, one pass per person like SiYuan (hash skip, stale deletion, Markdown mirror,
  weekly distillation). The feed leaves out the trash, archived notes and any note in a folder called `nobrain` (the internal store
  has no tags; this is its equivalent of the Nextcloud `nobrain` tag, an addition). A note copied from Nextcloud is not indexed
  while the person still has the connector **and** nobody has edited the copy here (the Nextcloud file already is): no double
  ingestion, and no edit left unindexed (`import_rev`, set when an import finishes, tells an edited copy from an untouched one). Nextcloud notes keep reaching the
  RAG as files of the Notes folder, source `nextcloud`.
- **Not verified:** a real Nextcloud, real phones against the new backend, real Postgres (`pg_notes_check.py` must run on the rehearsal DB).


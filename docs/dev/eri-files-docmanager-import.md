# ERI Files: importing a document manager (F3, documents + metadata)

Companion of [eri-files.md](eri-files.md) (cutover, F3), SPEC 991 (identity, external writers) and SPEC 992 (spaces). The WebDAV
import ([files-migration.md](../operate/files-migration.md)) moves a folder tree. A document manager is different: the files sit in a
flat store and the *meaning* (correspondent, type, tags, date, amount, notes) lives in a database. This mode moves both.
Runbook: [files-migration.md](../operate/files-migration.md#importing-a-document-manager). Code: `rust/bins/eri-files-migrate`,
`paperless` subcommand (`src/paperless.rs`). The system read is the one the Second Brain ingest already knows (the `paperless` source).

## Contract

- **Copy, never move.** The source is read with `GET` only (the tests assert that no other method arrives). Nothing is written,
  tagged or deleted there. Use a read-only account.
- **Dry run by default.** Without `--apply` the destination is not contacted, no state is written, and the counts say what would happen.
- **Originals.** The file that was uploaded is downloaded (`/download/?original=true`), never the archive copy. Its MD5 is compared
  with the `original_checksum` of the source before a byte is uploaded; the destination then checks size and BLAKE3.
- **Placement** comes from a config file: owner rules (which person's documents go to which space), a folder template
  (`Archive/{year}/{correspondent}`) and a name template (`{date} {title}`). Names go through the same cleaning as the WebDAV import
  (NFC, no characters Windows and macOS refuse, length, collisions get `name (2).ext`). A missing correspondent or type uses a
  fixed fallback folder; a missing date, `Undated`. A document whose owner no rule covers is **skipped and counted**, never sent to a default space.
- **Metadata** goes into the per-file `doc` record through the existing `PATCH /v1/files/{space}/docs/{uid}`: `correspondent`,
  `doc_type`, `title`, `doc_date` (the first 10 characters of `created`, no time zone conversion, like the ingest), `amount` and
  `currency` (a monetary custom field named in the config), `tags` (lower-cased, at most 20, inbox-like tags dropped through
  `skip_tags`) and notes (see below). The file mtime is the document date.
- **Never moved afterwards.** A document keeps the first path it got; a later change of correspondent or title is re-sent as
  metadata (fingerprint of the source `modified` plus the carried fields) but the file stays where it is.
- **Resumable.** The state file (JSON lines, mode 0600, keyed by `paperless:<id>`) records `uploading` -> `bytes` (item known) -> `done`
  (metadata sent). Stop it anywhere and start it again: finished work is skipped, a half-sent upload continues from the offset the
  server holds, metadata is not re-sent unless the fingerprint of what is carried changed. Losing the state file is safe: the destination answers
  "already there" for identical bytes.
- **Secrets** only through the environment or a `_FILE`: `ERI_MIGRATE_PAPERLESS_URL`, `ERI_MIGRATE_PAPERLESS_TOKEN[_FILE]`, then the
  usual `ERI_MIGRATE_DEST_URL`, `ERI_MIGRATE_DEST_TOKEN[_FILE]`. Output is counts and codes only; names live in the state file and the optional report file.
- **Quiet hours, rate, retries, `--max-files`, `--report-file`** are the options of the WebDAV import, with the same meaning.

## Known effects of the metadata path (accepted)

`doc_patch` is the only metadata path. It marks the record `source=person`, `status=done`, `confidence=1.0`, so the classifier never
overwrites the imported values, writes one `correction` row per field sent (so empty fields are never sent), and the correspondents
and types of the old system become the vocabulary and the few-shot examples of the classifier. There is **no notes column**: notes go into
`summary` (joined, cut at 2000 characters: `notes_truncated` counts the cut ones, `with_notes` the documents that have any). Deadlines are not
created (the source has none). Custom fields other than the amount are not carried (`custom_fields_not_carried`).

## Stable identities: what is and is not promised

The Second Brain index knows these documents as `source=paperless`, `doc_id=paperless:<id>`, `content_hash=md5(text)`, keyed by the
ingest (an unchanged hash is not re-embedded). The import **never writes to that index** and an imported file's bytes cannot produce
that key. What it does:

1. It writes `--identities-out FILE` (mode 0600, JSON lines): `{space, id, source:"paperless", owner, href:"paperless:<id>", content_md5}`
   per imported document, where `owner` is the user the ingest routes the document to (an explicit field of the owner rule, never derived from the space).
2. On the host, `eri-files identity-import --file FILE [--apply]` attaches each as a `doc_identity` row of the item (dry run by default;
   it only touches items that exist in the named space). This table is the model for "an old and a new href coexist during a migration".

The stage-6 indexer (off in F1) does **not yet** consult identities. Until it does: keep stage 6 off during the import (otherwise
every file is indexed again under `/files/...`), and keep the Python ingest authoritative. The F3 cutover step "stage 6 reuses the
`paperless:<id>` doc_id and `content_md5` of an identity" is the part that avoids re-embedding; this change prepares the data for it.

## Not in scope

Archive (OCR) copies, page-level search layers, saved views, share links, workflows, permissions beyond the owner, writing anything
back to the old system, and running against a real installation (a pilot is run by hand, see the runbook).

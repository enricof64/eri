# Relinking indexed documents to a new file store, in place

When the file store changes (an old file server and an old document manager are replaced by ERI Files) the index must keep its
vectors. The text did not change, so embedding it again would only cost days. What changes is the
**key** a document is known under: `source`, `doc_id` (an href or a path) and, when you ask for it, the hash the next writer sends.
`rag-relink-source` rewrites that key on the existing rows. It never touches a vector or a chunk's text.

**What this does and does not save.** It saves the *embedding*. It does **not** by itself save the *reading* (download, text extraction,
OCR of scans): the ingest decides whether to read a file from its own state file and from the Markdown mirror, which are keyed on the old
names (see "What is NOT covered"). Until those are seeded under the new names, the first ingest pass reads every moved file again and only
then finds the document "unchanged". For scans that is the expensive part.

Nothing happens until you confirm with the exact source name. Every run is counted first.

## What you need

1. **A mapping file**, built on the host from a *copy* of the ERI Files database (never the live file):

   ```
   python3 scripts/files-relink-mapping.py --db copy-of-meta.sqlite --writer ingest --compat-file compat.json --out map.jsonl
   python3 scripts/files-relink-mapping.py --db copy-of-meta.sqlite --writer stage6 --out map6.jsonl [--md5-file identities.jsonl]
   ```

   `--writer` says who writes the index afterwards, which decides the new key (see "Which writer" below). The bulk copy does not write
   identity rows, so give the mapper the copy's state file too (`--migrate-state STATE --migrate-account OLD_ACCOUNT`): it records, per
   file, the old path and the new place, and the mapper turns each into the old href. Without it nearly everything is `unmatched`. The file is private (mode
   0600, it holds paths): keep it out of any repository. Put it where the container can read it, for example under the ingest or
   the Brain data volume.
2. **The old source switched off** in the ingest (`INGEST_SOURCES_OFF=<source>`) and its job queue drained: `--apply` refuses while
   ingest jobs of the source are queued or running.

## 1. Look (dry run, changes nothing)

```
docker exec eri-brain-api python -m brain_api.admin_cli rag-relink-source --from nextcloud --to files --mapping /data/kuzu/relink/map6.jsonl [--user nova]
```

Counts only, per person (`user_id`) and in total, plus a private report file (`report_file`, mode 0600: a short digest of each
document, its bucket and the new file id; no title, no path). Buckets:

| Bucket | Meaning |
|---|---|
| `matched_by_hash` | the old content hash is in the mapping and unique (needs `old_md5`, see `--md5-file`) |
| `matched_by_identity` | the exact old href is an identity row of exactly one file |
| `matched_by_path` | the decoded path inside the account equals the path of exactly one file |
| `changed` | the href matched but the file's old hash differs: the file is not what was indexed, left to the next ingest |
| `ambiguous` | several different files fit; never a guess |
| `unmatched` | nothing fits; untouched |
| `scope_mismatch` | the file's place belongs to another person than the document's `user_id`. **A document is never re-owned.** `scope_mismatch_to_<user>` says to whom: read it as the list of re-owns you would be agreeing to (a place shared with the family is owned by the family scope, so documents indexed under one person show up here). `--allow-scope-change` overrides, on purpose, after you read the counts |
| `shared_copy` | with `--allow-scope-change`: the same file seen by two people; the copy of the place's owner moves, the other is counted and left for the purge of the old source |
| `duplicate_target` | two documents want the same new key (one file seen through two namespaces, a copy): both skipped |
| `target_exists` | the new key is already in the index (a writer got there first): skipped |
| `already_linked` | nothing to change |
| `tombstones_to_move` | documents deleted on purpose whose record moves too, so they do not come back under the new source |

Order of matching: hash, then exact old href, then path. A document that matches several different files is `ambiguous`.

## 2. Apply

```
docker exec eri-brain-api python -m brain_api.admin_cli rag-relink-source --from nextcloud --to files --mapping ... --apply --confirm nextcloud [--batch 200]
```

Documents move in batches, **one transaction per batch**. Before a batch the old and the new key of every touched row (row ids and
keys, no text) are appended to `backup_file` (mode 0600, JSON lines). The advisory lock the ingest takes for one document is taken
for both keys, so a relink and an ingest never interleave on the same one. Also moved, in the same transaction: the tombstones and
the distillation candidates of those documents. Run it again: it finds nothing left to move (idempotent), and a run that stopped is
resumed by running it again.

## 3. Revert

```
... rag-relink-source --revert <backup_file>            # counts
... rag-relink-source --revert <backup_file> --apply    # restores
```

A row is restored only while it still carries the key the relink wrote, so a revert never overwrites something changed since.

## Which writer

The new key must be exactly what the NEXT writer sends, otherwise its first pass finds a "different" document, deletes the chunks and
embeds them again, and the relink was for nothing. `/v1/ingest` compares `content_hash` and `pipeline_version`.

| Writer | `--writer` | New key | Hash and version |
|---|---|---|---|
| The Python ingest reading the ERI Files compatibility root (recommended first) | `ingest` | source unchanged, `doc_id` = the compat href of each account that sees the file | **left as indexed** (the ingest computes the same hash from the same text) |
| The native indexer in ERI Files (`ERI_FILES_STAGE6=on`) | `stage6` | source `files`, `doc_id` = `/files/<scope>/<path>` | the entry carries the indexer's hash and `files-v1`, so its first pass says "unchanged" |

Two consequences to accept knowingly: the kept vectors were computed with the old source name in the one-line context before each
chunk (`CONTEXTUAL_EMBED`), and with the old text. Search quality is unchanged in practice; a later full re-embed would refresh both.
The indexer does not consult identities itself yet, and it needs the text of ERI Files' own extraction stages (not the index) plus a
ledger row per document, written only after its own upsert: a document relinked here has no ledger row, so a later delete or a `.nobrain`
in ERI Files does not remove it from the index, and a move would index it again under a new id. For `stage6` the ledger and the text cache
must be seeded too before it is switched on (see "Seeding what decides whether a file is read again").

## The ingest switch (nothing changes by default)

No ingest code or default was changed. After the relink, exactly ONE writer must be active per document:

- **`--writer ingest`**: keep the ingest source on (`INGEST_SOURCES_OFF` does not list it). Point the file-server connection of each
  person (the linked account, or `NEXTCLOUD_URL` / `NEXTCLOUD_USER` for the legacy single account) at the ERI Files compatibility root.
  The source id stays `nextcloud`, the `doc_id` is the compat href, and `rag-relink-source --from nextcloud --to nextcloud` rewrites
  the hrefs when the paths changed. Check first with `eri-files golden-check` that the hrefs the root serves are the ones in the mapping.
- **`--writer stage6`**: add the old sources to `INGEST_SOURCES_OFF` (`nextcloud`, `paperless`) FIRST, then relink, then set
  `ERI_FILES_STAGE6=on` on ERI Files. Put the `.nobrain` markers in place before turning it on.
- Never both at once: two writers for one document is what the `target_exists` bucket and the refusal while jobs are queued guard against.

Rollback: `--revert <backup_file>`, then put the flags back (the old source is only switched off, never purged, during the watch period).

## Seeding what decides whether a file is read again

After the relink, make the ingest and the native indexer recognise the moved documents, so nothing is downloaded or OCRed again.
Each step is a dry run until confirmed, writes a private list (mode 0600) of what it added, and can be undone.

1. **Look first (read-only, counts only).** Inside the ingest container:

   ```
   docker exec eri-brain-ingest python relink_seed.py preflight --mapping /data/markdown/.relink/map.jsonl
   ```

   It reads the mapping, the state file and the NAMES of the mirror folders, and prints how many files the first pass would still
   read, `without_seed_*` (download, extract, OCR) and `with_seed_*`. `entries_never_processed` are files the ingest never kept a
   record of: they are not a relink cost.
2. **Seed the ingest (writer `ingest`).** With the ingest stopped (the state file is rewritten whole):

   ```
   python relink_seed.py seed --backup <relink backup file> --mapping map.jsonl                       # dry run
   python relink_seed.py seed --backup ... --mapping ... --apply --confirm seed --ingest-stopped
   ```

   For each moved document it adds the state record under the new key, with the NEW etag from the mapping (`new_etag`, built from the
   snapshot copy: rebuild the mapping after the last delta, a changed file gets a new etag and is read again, which is right), and
   copies the Markdown mirror file to its new name with the front matter updated. The old state keys and the old mirror files are
   **kept**. `revert <list file> --apply` removes what was added; `prune-old <list file> --apply` deletes the old mirror files after the
   watch period, and only where the new copy exists.
3. **Seed the native indexer (writer `stage6`).** `seed ... --stage6-out FILE` also writes, for each document moved to source `files`,
   one line `{space, id, doc_id, text_file}` (0600; `text_file` is the new mirror file, relative to the mirror folder). On the host:

   ```
   eri-files relink-seed --file FILE --mirror-dir <the markdown folder>            # dry run
   eri-files relink-seed --file FILE --mirror-dir <the markdown folder> --apply
   ```

   It puts the mirror text in the indexer's text cache (so its `extract` stage finds the text and never reads the file or runs OCR;
   it then classifies and writes the same tuple, which the index answers "unchanged") and writes the ledger row the delete, `.nobrain`
   and move handling reads. A line is applied only for an item that exists, is a file and has a hash.

Order: relink, then seed, then switch the writer on. Do not run `--writer ingest` seeding for a document moved to `files`.

## What is NOT covered

Outside the index, and covered only by the seeding above: the ingest state file and the Markdown mirror (an ingest skips extraction only
when the document is known with the same hash **and** the mirror file for the new `doc_id` exists). Not covered at all:

- The **autotag queue** and the queued **ingest jobs** (refused above).
- Backups and offsite snapshots.
- The old rows of the old source are not purged here: wait for a watch period, then use [`rag-purge-source`](rag-purge-source.md).

## Where it runs

`brain_api.rag_relink` reads and writes the index tables through the Brain's own database connection (the same one the overview
page reads `eri_rag` with); it needs write rights on `eri_rag`, `ingest_tombstones` and `distill_candidates`. Files go to
`BRAIN_RELINK_DIR` (default `/data/kuzu/relink`).

## Tests

`eri-brain-ingest/test_relink_seed.py` and the `seed` module tests of `eri-files-core` (the seeding), `eri-brain-api/tests/test_rag_relink.py` (planner and mapping builder, no database) and `tests-realdb/test_rag_relink_real.py` (real
Postgres: dry run changes nothing, vectors and text identical after the move, the next writer's request answers `unchanged` and
stores nothing, idempotence, a failing batch rolls back whole, revert, the refusal while jobs are queued).

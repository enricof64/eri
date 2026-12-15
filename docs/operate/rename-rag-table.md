# Renaming the RAG table: rollout and host checklist

Migration `0026_rename_rag_table` renames the document RAG table to `eri_rag` (and its
indexes, constraint and sequences to the same prefix). What and why:
`docs/history/rename.md` §2. This page is the operator's checklist; it names the old
table because the steps need it (the word guard allows it here, as in `docs/history/rename.md`).

A production database was inspected read-only on 2026-12-02: the table and **11 indexes**
(the primary key, 7 from the baseline, 3 created by `eri-rag-api`), no view, trigger or
function that mentions the old name, and `schema_migrations` holds every migration up to
`0025_wiki`, so `migrate.py` applies **only 0026**.

## Rollout (the order matters)
1. `bash scripts/backup-db.sh` (or the compose `pg_dump`) and keep the dump.
2. Stop the writers: `docker stop eri-brain-ingest eri-rag-api` (and anything that writes
   documents through the API: nothing else touches the table directly).
3. `python3 packages/brain_core/db/migrate.py --dry-run` must list only `0026_rename_rag_table`
   as pending; then run it without `--dry-run`. Nothing applies it at container start:
   a new `eri-rag-api` started before this step **refuses to start** and logs which step is
   missing (a deliberate choice: the alternative is an empty second table hiding every document).
4. Check: `SELECT count(*) FROM eri_rag;` equals the count before; `\d eri_rag` shows
   `eri_rag_*` index names and no old name; `to_regclass('public.jarvis_rag')` is NULL.
5. Start the new images: `eri-rag-api` first, then `eri-brain-ingest`, `eri-brain-api`, `brain-assist`.
6. Apply the host edits below **before** the next cron run of each script.
7. Wake word (separate, no ordering with the table): ship the app with or before `brain-assist`;
   an app that has not updated and pushes the retired wake phrase gets a 422 on that one field.

Rollback: stop the same services, run `rollback/0026_rename_rag_table.sql` with
`psql -v ON_ERROR_STOP=1 --single-transaction -f ...` (or `scripts/migrate-down.sh -n 1
--backup-file <dump>`), start the previous image tags (`sha-<previous main>`), and put
the host scripts back from their `.bak` copies.

## Host-side consumers (not in this repository)

Found by grepping the host's script folders, Grafana (dashboards and alert rules),
Prometheus and exporter queries, the cron files and the compose projects. Nothing else
named the table: no dashboard or alert, no exporter query, no `backup-*.sh` table list
(the backups are whole-database dumps), no n8n flow, no compose file. A separate
stack that has its own database reaches documents only through the RAG API.
Exact host paths are not written here (the repository carries no machine layout);
`$SCRIPTS` below is the folder where the second-brain host scripts live, and `$MIRROR`
is the copy of that folder that a boot-time sync restores from, if the install has one.

For each file: `cp -a FILE FILE.bak-<date>-ragrename`, then the edit, then
`bash -n` / `python3 -m py_compile`.

| File | Lines (of the 2026-12-02 copy) | Edit |
|---|---|---|
| `$SCRIPTS/prune-ingest-jobs.sh` (host-only, not in the repo) | 8, 56, 63, 68, 86, 88 | replace the old table name with `eri_rag` (56 and 68 are SQL, the others comments) |
| `$SCRIPTS/backfill-rag-categories.py` (copy of `scripts/backfill-rag-categories.py`) | 7, 98, 156 | same, or copy the repo version |
| `$SCRIPTS/restore-drill.sh` (copy of `scripts/restore-drill.sh`) | 83 | `for TBL in mem0_memories eri_rag; do`, or copy the repo version |
| the same three files in `$MIRROR` | same | same edit (otherwise a reboot restores the old text) |

One command for all of them, after the backups (`OLD` is the former table name):

```sh
OLD=$(printf 'jar%s' vis_rag)
for f in "$SCRIPTS"/{prune-ingest-jobs.sh,backfill-rag-categories.py,restore-drill.sh} \
         "$MIRROR"/{prune-ingest-jobs.sh,backfill-rag-categories.py,restore-drill.sh}; do
  [ -f "$f" ] && { cp -a "$f" "$f.bak-ragrename"; sed -i "s/$OLD/eri_rag/g" "$f"; }
done
grep -rn "$OLD" "$SCRIPTS" --include=*.sh --include=*.py | grep -v '\.bak'   # must print nothing
```

After the migration, the first `restore-drill.sh` must run against a dump taken **after**
it: a dump from before restores the table under the old name and the drill reports it empty.

Not to change: the dumps themselves, `*.bak-*` files, the graphify caches and the old
notes under `repos/` (they are history, not consumers).

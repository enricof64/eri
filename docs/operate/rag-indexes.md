# RAG indexes on a large database (migration 0031)

`packages/brain_core/db/migrations/0031_rag_lifespan_indexes.sql` moves three `eri_rag` indexes
that only eri-rag-api's startup used to create into the migration runner:

| Index | Serves |
|---|---|
| `eri_rag_doc_prefix_idx` | `doc_id LIKE 'prefix%'`: one folder or project (`doc_id_prefixes`, `doc_id_prefix`) |
| `eri_rag_doc_head_idx` | `POST /v1/documents/query`: one row per document (chunk 0), list and count |
| `eri_rag_doc_date_idx` | the same, filtered or ordered by the document's own date |

Names and definitions are the startup's, byte for byte. On an installation where eri-rag-api has
run, the three exist and the migration is a **catalog read only**: it takes no lock on `eri_rag`.
eri-rag-api's startup keeps creating them too, for a database the runner has not reached yet.

## Before you apply it

Read-only check (`psql`, any role that can read the catalog):

```sql
SELECT c.relname, i.indisvalid, i.indisready, pg_size_pretty(pg_relation_size(c.oid))
  FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
 WHERE i.indrelid = 'eri_rag'::regclass
   AND c.relname IN ('eri_rag_doc_prefix_idx', 'eri_rag_doc_head_idx', 'eri_rag_doc_date_idx');
```

- **Three rows, all `t`:** apply the migration the usual way (`bash install/upgrade.sh`, or
  `python3 packages/brain_core/db/migrate.py --dry-run` then without `--dry-run`). It records itself
  and does nothing else.
- **A row is missing, small table** (up to ~50 000 chunks): the migration builds it, with a 5 s
  `lock_timeout`. If an ingest holds the table it skips with a `WARNING` and eri-rag-api builds it at
  its next start.
- **A row is missing, large table:** the migration does NOT build it (a plain `CREATE INDEX` blocks
  every write to `eri_rag` for the whole build, minutes on a few hundred thousand rows). It prints a
  `WARNING` naming the index and goes on. Build it by hand first, without blocking writers
  (`CONCURRENTLY` cannot run inside the runner's transaction):

  ```sql
  SET statement_timeout = 0;
  CREATE INDEX CONCURRENTLY IF NOT EXISTS eri_rag_doc_prefix_idx
      ON eri_rag ((payload->>'doc_id') text_pattern_ops);
  CREATE INDEX CONCURRENTLY IF NOT EXISTS eri_rag_doc_head_idx
      ON eri_rag ((payload->>'user_id'), (payload->>'source'), created_at)
      WHERE (payload->>'chunk_index') = '0';
  CREATE INDEX CONCURRENTLY IF NOT EXISTS eri_rag_doc_date_idx
      ON eri_rag ((payload->>'user_id'), (payload->>'doc_date'))
      WHERE (payload->>'chunk_index') = '0';
  ```

  One statement at a time, outside any transaction (plain `psql`, no `--single-transaction`).

- **`indisvalid = f`:** a `CONCURRENTLY` build was interrupted. The index exists, is maintained
  on every write and is never used for reads, and `IF NOT EXISTS` will not repair it. Drop it and
  build it again:

  ```sql
  DROP INDEX CONCURRENTLY IF EXISTS eri_rag_doc_head_idx;
  CREATE INDEX CONCURRENTLY eri_rag_doc_head_idx ON eri_rag ((payload->>'user_id'), (payload->>'source'), created_at)
      WHERE (payload->>'chunk_index') = '0';
  ```

## Undo

`rollback/0031_rag_lifespan_indexes.sql` drops the three indexes and the `schema_migrations` row.
On a large table that is rarely what you want: eri-rag-api's next start would rebuild them with a
blocking `CREATE INDEX`. To only forget the migration, run its last statement alone:

```sql
DELETE FROM schema_migrations WHERE version = '0031_rag_lifespan_indexes';
```

## Tests

`tests-realdb/test_rag_indexes_real.py`: a new install gets the three with the startup's
definitions; after the startup the migration adds nothing; with the indexes present it finishes
while another session holds `ACCESS EXCLUSIVE` on `eri_rag`; a missing index on a locked table is
skipped with a warning and built on the next run; the rollback drops exactly the three.

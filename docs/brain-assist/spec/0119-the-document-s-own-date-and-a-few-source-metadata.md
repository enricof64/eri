## 119. The document's own date and a few source metadata (2026-10-29, branch `feat/brain-doc-date`)

§118 can count and list documents, but its only date is the **indexing** date (`created_at`): «the invoices of
2025» or «the latest 10 letters from acme» need the date written on the document and the names the source
already knows. Code: `eri-rag-api/server.py` (`normalize_doc_date`, `normalize_meta`, `apply_doc_meta`,
`PATCH /v1/documents/meta`, the new query fields), `mem0-ingest/ingest.py` (`rag_ingest`, the connectors),
`mem0-ingest/backfill_meta.py`, `brain-assist/assist/tools/brain_tools.py`, `mem0-mcp/server.py`.

### 119.1 What is stored

Two optional keys in every chunk's payload (so a document head answers a filter without a join):

- `doc_date`: `YYYY-MM-DD`, the date part as written (no timezone conversion), years 1900-2100; anything else is
  422 at the server and dropped before sending by mem0-ingest (`_iso_day`). Unknown → absent, never invented.
- `meta`: `{correspondent?, document_type?}`, non-empty strings ≤200, every other key dropped.

| Source | `doc_date` | `meta` |
|---|---|---|
| Paperless | `created` | correspondent and document type **as names** (id→name tables fetched once per cycle; a failure only drops the meta) |
| Nextcloud | `getlastmodified` of the file (modification date, already in the PROPFIND) | — |
| calendar | the event day (DTSTART) | — |
| immich, dawarich, wearables | the day of the document | — |
| monica | contact `updated_at`, activity `happened_at` | — |
| siyuan, affine, hinotes, digest | — (not available at the call site) | — |

`IngestRequest` accepts both. When a document arrives unchanged (same content hash and pipeline: the «unchanged»
branch of `/v1/ingest` and the `already_indexed` answer of `/v1/jobs/ingest`), its date and meta are written on
the existing chunks (`apply_doc_meta`), without re-embedding. `PIPELINE_VERSION` does not change: no mass
re-embedding.

### 119.2 Query fields (extends §118.1)

`date_from` / `date_to` (`YYYY-MM-DD`, document date, from inclusive, to exclusive; undated documents never
match), `correspondent`, `document_type` (case-insensitive equality), `group_by` adds `doc_month`, `doc_year`,
`correspondent`, `document_type`, `order` adds `date` (document date, newest first, undated last). `date_basis` is
`doc_date` when a document-date filter, grouping or order is used, else `indexed_at`; with a date filter the
answer adds `undated_excluded` (documents matching the other filters but without a date). Listed documents carry
`doc_date` and `meta`. Partial index `jarvis_rag_doc_date_idx` on (`user_id`, `doc_date`) of the document heads.

The tools follow: `elenca_documenti` / `conta_documenti` and `list_documents` / `count_documents` gain the four
filters, `order=date` and the new groupings; their descriptions tell the document date («the right choice for
"invoices of 2025"») from the indexing date; lines show «dated …» (or «indexed …») and correspondent/type; the
notes say which date was used and how many undated documents were left out.

### 119.3 Backfill without re-embedding

The normal ingest skips unchanged documents before they reach eri-rag-api (`is_known_unchanged`), so the
documents indexed before this change would never get a date. Two pieces:

- `PATCH /v1/documents/meta` (service credential only; each item's owner must be writable): `{items: [{user_id,
  source, doc_id, doc_date?, meta?}]}`, 1-200 items, one transaction, `UPDATE … SET payload = payload || patch`
  only on the rows that differ (`NOT payload @> patch`): idempotent, a second run writes nothing. Text and
  embeddings are never touched. `meta` replaces the previous meta object.
- `mem0-ingest/backfill_meta.py`: inventory per user and source from `GET /v1/sources`, dates without
  downloading content (day-based sources from the doc_id; calendar from the first chunk's `Date:` line or the
  occurrence suffix; Paperless from its API with the name tables; Nextcloud with one `PROPFIND Depth: 1` per
  parent directory asking only `getlastmodified`), then batches of `PATCH` with a pause. Monica is not backfilled
  (one API call per contact). It only calls `PATCH /v1/documents/meta`, never an ingest route.

Run (owner, after the deploy, at night; **not run by this change**):

    docker exec <mem0-ingest container> python backfill_meta.py --dry-run
    docker exec <mem0-ingest container> python backfill_meta.py --batch 100 --sleep 0.5

The UPDATE rewrites every chunk of a dated document (~490k rows in the worst case): batches and the pause keep
the WAL bounded; check `updated_chunks` in the log, and that a second run reports 0.

### 119.4 Acceptance (after the backfill, to measure on the server)

- `doc_date` coverage ≥ 95% of the documents of paperless, calendar, immich and nextcloud
  (`conta_documenti` with `date_from=1900-01-01` per source against the total of the source).
- «How many invoices from <correspondent> in <year>» (`correspondent` + `date_from/date_to`) equals the count of
  the Paperless API with the same filter.

### 119.5 Tests

`eri-rag-api/test_documents_meta.py`: normalisation, the PATCH route (service only, only rows that differ, no
embedding, validation), the new query fields (parameters, whitelist, `undated_excluded`); against a real Postgres
(`RAG_TEST_PG_DSN`): backfill of every chunk once and idempotent, never across owners, counts by correspondent and
year, order by date with undated last, the «unchanged» ingest that refreshes the date without calling the
embedder. `mem0-ingest/test_ingest.py` (each connector's date and meta, `_iso_day`),
`mem0-ingest/test_backfill_meta.py` (per-source derivation, batching, dry run, one PROPFIND per directory, only
PATCH calls). Tool tests in brain-assist and `tests/test_mcp_documents_query.py`.


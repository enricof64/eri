## 118. Document query: list and count documents, not chunks (2026-10-29, branch `feat/brain-doc-query`)

Semantic search finds what is **relevant**, never **everything**, and it cannot count: «how many invoices from
acme» answered from the 8-10 hits of `ask_brain` / `search_documents` is a guess presented as a number. This
section adds a constrained, server-side document query and the tools that use it. Code:
`eri-rag-api/server.py` (`DocumentQuery`, `build_document_query`, `documents_query`), `brain-assist/assist/brain.py`
(`documents_query`), `brain-assist/assist/tools/brain_tools.py`, `brain-assist/assist/bgtasks.py`,
`mem0-mcp/server.py`.

### 118.1 `POST /v1/documents/query` (eri-rag-api)

One row per **document**: a document is its chunk 0 (`payload->>'chunk_index' = '0'`). `chunk_index` is
`part_index * CHUNK_INDEX_STRIDE + n`, so only the first chunk of part 0 is 0 and a multi-part book is one
document. On a real index of ~15k documents and ~490k chunks every document had exactly one chunk-0 row; a
`GROUP BY doc_id` over every chunk took ≈5 s there (an external sort of the full payloads), the chunk-0 filter
≈0.3 s without an index. The lifespan creates the partial index `jarvis_rag_doc_head_idx` on
(`user_id`, `source`, `created_at`) `WHERE chunk_index = '0'` (about one entry per document).

Body (every field optional, every value a bound parameter; anything else is 422 and no SQL runs):

| Field | Meaning |
|---|---|
| `mode` | `list` (default) or `count` |
| `user_id` / `user_ids` (≤16) | the scopes, each through `norm_user(…, project_filtered=True)` before any work, as `/v1/search` |
| `source`, `file_type` | equality |
| `category` | case-insensitive equality (`category` is the LLM auto-tag of mem0-ingest) |
| `tags_any` (≤10) | any of these tags (lower-cased; also LLM auto-tags) |
| `title_contains` (≤200) | `ILIKE`, with `%`, `_` and `\` escaped (literal) |
| `doc_id_prefixes` (≤10) | folders, as `/v1/search` |
| `indexed_from` / `indexed_to` | `YYYY-MM-DD`, from inclusive, to **exclusive** |
| `group_by` | `source`, `category`, `file_type`, `tag` (a document with N tags is in N groups), `month` |
| `order` | `recent` (indexing date, newest first) or `title` |
| `limit` | 1-50 (list) |

In a work space the project filter applies exactly as in `/v1/search` (`payload->>'project' = ANY(slugs)` for a
project-scoped member); a work scope is unreachable outside its space. The statement runs with
`SET LOCAL statement_timeout` (`DOC_QUERY_TIMEOUT_MS`, default 5000); a timeout is a 504 with
`X-Error-Code: documents.query_timeout`.

Response: `{mode, total, date_basis}` plus, for `list`, `documents` (`doc_id`, `title`, `source`, `file_type`,
`category`, `tags`, `user_id`, `indexed_at`; never the text) and `truncated`; for `count` with `group_by`,
`groups` (`key`, `count`, at most 200, `(none)` for a missing key) and `truncated`. `date_basis` is
`indexed_at`: every date here is when the document **entered the Brain**, not the date written on it (a real
document date comes with the next change, document dates and metadata). Free SQL / NL→SQL was rejected: the repository is public, the scopes are
multi-user (norm_user, project filters) and the payload is JSONB.

### 118.2 brain-assist: `elenca_documenti` and `conta_documenti`

Two read-only tools in `brain_tools.py`, `ability="listing and counting documents"` (one ability clause for
both), registered after `ask_brain`:

- `elenca_documenti` (filters `source`, `category`, `file_type`, `tag`, `title_contains`, `indexed_from`,
  `indexed_to`, `order`, `limit` ≤50, `user_id`): «the latest N documents of X», «list the documents from Y».
  One line per document with its citation number (`ctx.sources`, as `ask_brain`), source, indexing day and
  `doc_id` (for `get_document` / a later read), and «… and N more» when truncated.
- `conta_documenti` (same filters + `group_by`): «how many documents / invoices / files …».
- Scopes: the named `user_id` through `principal.ensure`, otherwise the principal's personal users (as the fast
  lane: no agent scopes), all in ONE query (`user_ids`).
- Bad arguments (date format, `indexed_to` ≤ `indexed_from`, order, group_by) answer the model without any HTTP
  call; a 504 asks for a narrower filter.
- Titles and group keys are written by others: they go inside `wrap_untrusted` (SPEC §39); the head
  («N documents match (filters)») and the notes stay outside. Every answer ends with «These are exact counts
  from the index, not search hits.» and, while `date_basis` is `indexed_at`, «Note: dates are indexing dates
  (when the document entered the Brain), not the document's own date.»
- Hint (Tool notes, only when the tool is active): «For «how many», «list all» or «the latest N» documents use
  conta_documenti / elenca_documenti: exact counts from the index. ask_brain finds by relevance; never count
  or total from its hits.»
- Both are in `BG_TOOLS` (background jobs), `egress.AUTORESUME_TOOLS` and `hub/permissions.BUILTIN_READ`
  (read-only lists), at the tail of `CANONICAL`. Not added to the work-space (`SPACE_TOOLS`) and couple-group
  (`COUPLE_TOOLS`) offerings: a separate decision. The goldens change by the ability clause and the two tool
  schemas.

### 118.3 mem0-mcp: `count_documents`, filters on `list_documents`

- `count_documents(user_id, source, category, tag, title_contains, indexed_from, indexed_to, group_by)`: exact
  count from the index, optionally grouped.
- `list_documents` gains optional `source`, `limit` (default 50, max 50), `order` (`recent`|`title`),
  `title_contains`, `indexed_from`, `indexed_to`, and shows the total that match. `limit=0` keeps the old full
  listing grouped by source (`GET /v1/sources`), so nothing is removed. The caller's user is clamped by
  `effective_user` like every other document tool. The guide (`how_this_brain_works`) now says that search
  finds the most relevant chunks and cannot count.
- Both tools end with the indexing-date note while `date_basis` is `indexed_at`.

### 118.4 Tests

`eri-rag-api/test_documents_query.py`: the builder (every value a parameter, LIKE escaping), the whitelist (422,
no SQL), the shapes, bob cannot list or count alice, the timeout → 504; opt-in against a real Postgres
(`RAG_TEST_PG_DSN`, needs `psycopg` v3): a synthetic index (multi-chunk and multi-part documents, three
scopes) whose counts per source, per tag, per month, with filters, the ordering and the isolation are compared
with the dataset, and the partial index is used. `test_isolation.py` adds the route to the caller × target
matrix, `test_spaces.py` the space and project rules. `tests/test_mcp_documents_query.py` for mem0-mcp,
`brain-assist/tests/test_documents_tools.py` for the tools.

Measured read-only on the production index (counts only): the route's per-source counts equal a direct
`COUNT(DISTINCT doc_id)` per source; the count query took 280 ms without the partial index (vs 5.1 s for the
`COUNT(DISTINCT)`), «the latest 10 of one source» 0.6 ms, the per-tag count 216 ms.

### 118.5 Deploy

Image rebuild of eri-rag-api, brain-assist and mem0-mcp. At the first start eri-rag-api builds
`jarvis_rag_doc_head_idx` (`CREATE INDEX IF NOT EXISTS`, not concurrent: writes to `jarvis_rag` wait the few
seconds of the build). No migration, no re-embedding.

| Variable | Default | Meaning |
|---|---|---|
| `DOC_QUERY_TIMEOUT_MS` | `5000` | statement timeout of `/v1/documents/query` (eri-rag-api) |


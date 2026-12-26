# eri-rag-api

The document index of the Brain: it stores chunked documents with their embeddings in Postgres and answers
searches over them. Port **8771** (`Dockerfile`: `uvicorn server:app --port 8771`), FastAPI, one file of routes
(`server.py`) and a pure-logic module (`ragcore.py`: chunking helpers, rank fusion, page starts).

Callers are the other services (eri-brain-api, brain-assist, the ingest worker); a person never talks to it
directly. For where it sits in the stack see [`docs/ARCHITECTURE.md`](../docs/ARCHITECTURE.md); for the
decision to keep it in Python see [`docs/dev/rag-api-freeze.md`](../docs/dev/rag-api-freeze.md).

## What it does

- **Hybrid search** (`POST /v1/search`): a dense leg (pgvector cosine on a `vector(1024)` column) and a keyword
  leg (Postgres full-text), merged with Reciprocal Rank Fusion (`ragcore.rrf_fuse`). An optional cross-encoder
  rerank runs when `RERANK_URL` is set.
- **Storage** in the table `eri_rag` (the person's id is in `payload->>'user_id'`, the source in `payload->>'source'`).
  Every read filters on the caller's scopes; a list of scopes is checked one by one before any work
  (`norm_user`).
- **Embeddings** come from an OpenAI-compatible endpoint (`EMBED_BASE_URL`, model `EMBED_MODEL`, default alias
  `local-embed`), not from this process.
- **Work queues** for the ingest worker: embedding jobs (`/v1/jobs/*`) and distillation candidates
  (`/v1/distill/candidates*`).

## Main routes

| Route | What |
|---|---|
| `GET /health` | liveness, no token |
| `POST /v1/search` | hybrid search |
| `POST /v1/ingest`, `POST /v1/jobs/ingest` | add a document (direct or queued) |
| `POST /v1/jobs/claim`, `POST /v1/jobs/{id}/complete`, `GET /v1/jobs/stats`, `POST /v1/jobs/prune` | the embedding queue |
| `POST /v1/distill/candidates`, `.../claim`, `.../{id}/complete`, `GET .../stats` | the distillation queue |
| `POST /v1/ingest-status/{source}`, `GET /v1/ingest-status` | what each source last did |
| `GET /v1/sources` | the sources present in the index |
| `GET /v1/document`, `GET /v1/document/{doc_id}` | read one document |
| `POST /v1/documents/query` | list and filter documents |
| `PATCH /v1/documents/meta`, `/tags`, `/pages` | edit metadata, tags, page starts |
| `DELETE /v1/source/{doc_id}` | remove a document |
| `POST /v1/admin/erase-scope`, `POST /v1/admin/export-scope` | erase or export one person's data |

The list is read from the decorators in `server.py`; if it drifts, the code wins.

## Configuration

Read from the environment (grep `os.getenv` in `server.py` for the full set):
`POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `EMBED_BASE_URL`,
`EMBED_API_KEY`, `EMBED_MODEL`, `EMBED_BATCH`, `RERANK_URL`, `RERANK_MODEL`, `RERANK_TOPN`, `BRAIN_REST_TOKEN`,
`BRAIN_SERVICE_TOKEN_NAMES`, `RAG_PG_POOL_MAX`. Every variable is documented in
[`docs/operate/env/`](../docs/operate/env/README.md).

## Tests

```bash
cd eri-rag-api && python -m pytest . -q
```

The suites run offline: they replace the database connection and the embedding call with fakes (see `test_isolation.py`), with invented people.

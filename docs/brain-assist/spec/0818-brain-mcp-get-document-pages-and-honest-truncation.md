## 818. Brain MCP get_document: pages and honest truncation (2026-12-02, branch `mcp-doc-paging`)

What this section decides or specifies, in a few lines: who calls what, what
the server answers, what the apps must do. Say what is NOT done, on purpose.

### 818.1 Contract

### 818.2 Tests and what is verified


Amends the Brain MCP (`mem0-mcp`, :8767). Bug: a Claude chat asking about a long contract got a document cut at 20,000
characters with no sign of it, and answered as if it had read everything.

- **`get_document(doc_id, user_id, offset=0, max_chars=20000)`.** `max_chars` is capped at 60,000. The header always
  carries `[document length: N chars]`. When the document continues, the answer ends with
  `[TRUNCATED: showing chars A-B of N. Call get_document(doc_id="…", offset=B) to continue]`; the last page of a
  paged read ends with `[END OF DOCUMENT: …]`; an offset past the end says so. Default call = first page, as before
  (backward compatible). The docstring tells the model to continue until no TRUNCATED footer remains.
- **`search_documents`** hits are 300-character previews; a longer hit now says «[preview — call get_document(doc_id)
  for the full text]».
- **Not truncated at the source.** `GET /v1/document` returns every chunk (no cap); ingest splits long documents into
  parts of at most 400,000 characters (`RAG_PART_MAX_CHARS`, 2M model ceiling) and indexes all of them.
  `MAX_CHARS` (60,000) only limits the text given to the memory-distillation step, never the RAG index.
- Left as they are, on purpose: `ask` synthesis excerpts (1,200 chars of a retrieved chunk, already one chunk) and
  brain-assist `leggi_documento` (chunk/page/query navigation that states how many chunks the document has).
  The app `files/doc` route (60,000) already returns `truncated: true`.

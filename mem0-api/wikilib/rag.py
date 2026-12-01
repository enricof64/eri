# SPDX-License-Identifier: AGPL-3.0-only
"""The `wiki` source of the document RAG (SPEC §806.5 W2): semantic search over wiki pages with the existing pipeline.

Pages are pushed to eri-rag-api's `/v1/ingest` (bge-m3 embeddings, hybrid search, rerank: nothing new here) as
documents of source `wiki`, `doc_id` = the page id, `content_hash` = the file hash (an unchanged page costs no embedding).
Rules, tested in tests/test_wiki_rag.py:

* **Scope**: RAG filters by `user_id` (a scope). `personal:<u>` pages go to scope `<u>`, `shared:<s>` pages to `<s>`;
  Work spaces are NOT pushed (their per-project access cannot be expressed as one scope), so a work wiki stays on
  full-text search. Being in RAG never grants access: every semantic hit is re-filtered by the wiki's own access check.
* **Graph**: `graph: false` pages (and reference wikis) are indexed for search but carry `meta.graph = false`, so the
  graph builders skip them (SPEC §808).
* **Best effort**: a failing push never fails a page write; the nightly `scan_all` pushes everything again (cheap: unchanged
  hashes are skipped by eri-rag-api).
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional

log = logging.getLogger("wikilib.rag")


def rag_scope(space: str) -> Optional[str]:
    if space.startswith("personal:") or space.startswith("shared:"):
        return space.split(":", 1)[1]
    return None


class RagSync:
    """`request(method, path, json=None, params=None)` → parsed JSON (or None); injected so tests need no network."""

    def __init__(self, request: Callable[..., Any], *, background: bool = True):
        self.request = request
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="wiki-rag") if background else None

    def _run(self, fn, *a):
        if self.pool is not None:
            self.pool.submit(self._safe, fn, *a)
        else:
            self._safe(fn, *a)

    @staticmethod
    def _safe(fn, *a):
        try:
            fn(*a)
        except Exception as e:                                           # noqa: BLE001 — never fails a write
            log.warning("wiki rag: %s", type(e).__name__)

    def push(self, row: Dict[str, Any], wiki: Dict[str, Any], graph_ok: bool) -> None:
        scope = rag_scope(row["space"])
        if not scope or row.get("deleted_at") is not None:
            return
        body = f"{row['title']}\n\n{row['body']}".strip()
        if not body:
            return
        payload = {"text": body[:1_900_000], "source": "wiki", "title": row["title"], "doc_id": row["id"],
                   "file_type": "markdown", "user_id": scope, "content_hash": row["hash"], "tags": row["tags"][:20],
                   "meta": {"wiki": row["wiki"], "space": row["space"], "project_id": row.get("project_id"),
                            "graph": bool(graph_ok)}}
        self._run(lambda: self.request("POST", "/v1/ingest", json=payload))

    def drop(self, row: Dict[str, Any]) -> None:
        scope = rag_scope(row["space"])
        if scope:
            self._run(lambda: self.request("DELETE", f"/v1/source/{row['id']}", params={"user_id": scope}))

    def search(self, scopes: List[str], query: str, limit: int) -> List[str]:
        scopes = [s for s in dict.fromkeys(scopes) if s]
        if not scopes or not query.strip():
            return []
        d = self.request("POST", "/v1/search", json={"query": query[:2000], "user_ids": scopes, "source": "wiki",
                                                     "limit": limit}) or {}
        out: List[str] = []
        for h in d.get("results", []):
            i = str(h.get("doc_id") or "")
            if i and i not in out:
                out.append(i)
        return out

# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §156: /v1/ask passes the PDF pages of a document hit in its `meta`."""
from __future__ import annotations

import pytest

from conftest import CALLERS, patch_server, srv

HIT = {"doc_id": "paperless:7", "title": "Contratto", "source": "paperless", "user_id": "alice",
       "text": "canone mensile di prova", "score": 0.9,
       "chunk_index": 3, "page": 12, "page_start": 12, "page_end": 13}


class _Resp:
    status_code = 200
    headers: dict = {}

    def __init__(self, body):
        self._b = body

    def json(self):
        return self._b

    def raise_for_status(self):
        pass


class _Client:
    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *e):
        return False

    async def post(self, url, *a, **k):
        if url.endswith("/v1/search"):
            return _Resp({"results": [HIT, {**HIT, "doc_id": "paperless:8", "text": "altro testo della ricevuta", "page": "x",
                                            "page_start": None, "page_end": True}]})
        return _Resp({"results": [], "data": {"blocks": []}})

    async def get(self, url, *a, **k):
        return _Resp({"results": [], "sources": []})


@pytest.fixture
def rag(monkeypatch):
    monkeypatch.setattr(srv.httpx, "AsyncClient", _Client)
    patch_server(monkeypatch, "_siyuan_notebook_owner_map", lambda: {})
    patch_server(monkeypatch, "_kuzu", lambda *a, **k: None)
    patch_server(monkeypatch, "_assist_internal_token", lambda: "")


def test_document_hits_carry_their_pages(client, rag):
    r = client.post("/v1/ask", headers=CALLERS["oidc-alice"],
                    json={"query": "canone", "user_id": "alice", "limit": 10})
    assert r.status_code == 200, r.text[:300]
    docs = {it["id"]: it["meta"] for it in r.json()["results"] if it.get("layer") == "document"}
    assert docs["paperless:7"]["page"] == 12
    assert (docs["paperless:7"]["page_start"], docs["paperless:7"]["page_end"]) == (12, 13)
    assert not {"page", "page_start", "page_end"} & set(docs["paperless:8"])

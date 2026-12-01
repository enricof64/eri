# SPDX-License-Identifier: AGPL-3.0-only
"""Ingest suite: _FakePaperlessAPI TestPaperlessDataEMeta"""
from __future__ import annotations

import unittest

from test_support import ING, _async_stub, _FakePaperlessAPI, _FakeResponse, _IngestCase, _run


class TestPaperlessDataEMeta(_IngestCase):
    """SPEC §119.2: `doc_date` comes from Paperless' `created` field, `meta` from the
    NAMES (not the ids) of correspondent/document_type — resolved once per
    cycle, as `tag_names` already does for tags."""

    DOC = {"id": 42, "title": "Fattura acme", "content": "x" * 60,
          "created": "2026-03-15T10:00:00+01:00", "tags": [],
          "owner": 10, "correspondent": 1, "document_type": 1,
          "modified": "2026-03-15T10:00:00Z"}

    def setUp(self):
        super().setUp()
        self.ingested: list = []

        async def _ingest(text, source, title, doc_id="", file_type="text",
                          content_hash="", user="", ocr_metadata=None,
                          doc_date="", meta=None, pages=None):
            self.ingested.append({"doc_id": doc_id, "user": user,
                                  "doc_date": doc_date, "meta": meta})
            return True

        self.patch("rag_ingest", _ingest)
        self.patch("rag_fetch_known", _async_stub(result={}))
        self.patch("rag_delete_known_owners", _async_stub(result=0))
        self.patch("enqueue_weekly_distill", _async_stub())
        self.patch("PAPERLESS_URL", "http://paperless.example")
        self.patch("PAPERLESS_TOKEN", "t0k3n")
        self.errors = self.collect_errors()

    def test_created_diventa_doc_date_e_i_nomi_diventano_meta(self):
        self.patch("httpx", _FakePaperlessAPI([self.DOC]))
        _run(ING.ingest_paperless())
        self.assertEqual(self.errors.messages, [])
        self.assertEqual(len(self.ingested), 1)
        doc = self.ingested[0]
        self.assertEqual(doc["doc_date"], "2026-03-15T10:00:00+01:00")
        self.assertEqual(doc["meta"], {"correspondent": "acme", "document_type": "invoice"})

    def test_correspondent_assente_non_entra_in_meta(self):
        doc = dict(self.DOC, id=43, correspondent=None, document_type=None)
        self.patch("httpx", _FakePaperlessAPI([doc]))
        _run(ING.ingest_paperless())
        self.assertEqual(self.errors.messages, [])
        self.assertEqual(self.ingested[0]["meta"], {})

    def test_tabelle_irraggiungibili_non_bloccano_l_ingest(self):
        """Unlike a failure on users/tokens (which suspends the whole cycle so
        nothing is routed blindly), an unreachable correspondent/document_type
        must leave the document indexed — just without those two fields."""
        class _Rotto(_FakePaperlessAPI):
            async def get(self, url, params=None, headers=None):
                if url.startswith("/api/correspondents/") or url.startswith("/api/document_types/"):
                    return _FakeResponse("", 500)
                return await super().get(url, params, headers)

        self.patch("httpx", _Rotto([self.DOC]))
        _run(ING.ingest_paperless())
        self.assertEqual(len(self.ingested), 1)
        self.assertEqual(self.ingested[0]["meta"], {})
        self.assertEqual(self.ingested[0]["doc_date"], "2026-03-15T10:00:00+01:00")


if __name__ == "__main__":
    unittest.main(verbosity=2)

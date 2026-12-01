# SPDX-License-Identifier: AGPL-3.0-only
"""Ingest suite: _dumps _FakeDawarichAPI TestDawarichDocDate _FakeImmichAPI TestImmichDocDate _FakeWearablesAPI TestWearablesDocDate"""
from __future__ import annotations

import unittest
from datetime import datetime

from test_support import (
    ING,
    _async_stub,
    _FakeDawarichAPI,
    _FakeImmichAPI,
    _FakeWearablesAPI,
    _IngestCase,
    _run,
)


class TestDawarichDocDate(_IngestCase):
    """SPEC §119: one document per day, `doc_date` = that day — not the day
    of the ingest."""

    CFG = {"url": "http://dawarich.example", "token": "t0k3n", "days": "5"}

    def setUp(self):
        super().setUp()
        self.ingested: list = []

        async def _ingest(text, source, title, doc_id="", file_type="text",
                          content_hash="", user="", ocr_metadata=None,
                          doc_date="", meta=None, pages=None):
            self.ingested.append({"doc_id": doc_id, "doc_date": doc_date})
            return True

        self.patch("rag_ingest", _ingest)
        self.patch("rag_fetch_known", _async_stub(result={}))
        self.patch("rag_delete_known_owners", _async_stub(result=0))
        self.errors = self.collect_errors()

    def test_il_giorno_della_visita_e_il_doc_date(self):
        giorno = datetime.now().date().isoformat()
        self.patch("httpx", _FakeDawarichAPI(
            [{"started_at": f"{giorno}T10:00:00Z", "name": "acme HQ", "duration": 30}]))
        _run(ING._ingest_dawarich_one("alice", self.CFG))
        self.assertEqual(self.errors.messages, [])
        self.assertEqual(len(self.ingested), 1)
        self.assertEqual(self.ingested[0]["doc_id"], f"dawarich-{giorno}")
        self.assertEqual(self.ingested[0]["doc_date"], giorno)


class TestImmichDocDate(_IngestCase):
    CFG = {"url": "http://immich.example", "token": "t0k3n", "days": "5"}

    def setUp(self):
        super().setUp()
        self.ingested: list = []

        async def _ingest(text, source, title, doc_id="", file_type="text",
                          content_hash="", user="", ocr_metadata=None,
                          doc_date="", meta=None, pages=None):
            self.ingested.append({"doc_id": doc_id, "doc_date": doc_date})
            return True

        self.patch("rag_ingest", _ingest)
        self.patch("rag_fetch_known", _async_stub(result={}))
        self.patch("rag_delete_known_owners", _async_stub(result=0))
        self.errors = self.collect_errors()

    def test_il_giorno_della_foto_e_il_doc_date(self):
        giorno = datetime.now().date().isoformat()
        self.patch("httpx", _FakeImmichAPI(
            [{"localDateTime": f"{giorno}T10:00:00", "exifInfo": {}, "people": []}]))
        _run(ING._ingest_immich_one("alice", self.CFG))
        self.assertEqual(self.errors.messages, [])
        self.assertEqual(len(self.ingested), 1)
        self.assertEqual(self.ingested[0]["doc_id"], f"immich-{giorno}")
        self.assertEqual(self.ingested[0]["doc_date"], giorno)


class TestWearablesDocDate(_IngestCase):
    CFG = {"url": "http://wearables.example", "token": "t0k3n",
          "user_id": "u1", "days": "5"}

    def setUp(self):
        super().setUp()
        self.ingested: list = []

        async def _ingest(text, source, title, doc_id="", file_type="text",
                          content_hash="", user="", ocr_metadata=None,
                          doc_date="", meta=None, pages=None):
            self.ingested.append({"doc_id": doc_id, "doc_date": doc_date})
            return True

        self.patch("rag_ingest", _ingest)
        self.patch("rag_fetch_known", _async_stub(result={}))
        self.patch("rag_delete_known_owners", _async_stub(result=0))
        self.errors = self.collect_errors()

    def test_il_giorno_del_riepilogo_sonno_e_il_doc_date(self):
        giorno = datetime.now().date().isoformat()
        self.patch("httpx", _FakeWearablesAPI(
            [{"date": giorno, "duration_minutes": 420, "efficiency_percent": 90}]))
        _run(ING._ingest_wearables_one("alice", self.CFG))
        self.assertEqual(self.errors.messages, [])
        self.assertEqual(len(self.ingested), 1)
        self.assertEqual(self.ingested[0]["doc_id"], f"wearables-{giorno}")
        self.assertEqual(self.ingested[0]["doc_date"], giorno)


if __name__ == "__main__":
    unittest.main(verbosity=2)

# SPDX-License-Identifier: MPL-2.0
"""Golden test: the doc_id of the `nextcloud` source is the WebDAV href exactly as the server sent it.

The RAG index holds hundreds of thousands of chunks keyed by that string; one changed character (a
re-quoted `%27`, a decoded `&amp;`, an NFC/NFD swap) makes the next pass delete the old documents as
stale and re-embed everything. This test pins the producer to the committed fixture
(`packages/brain_core/files/testdata/nextcloud_golden.json`). A golden test cannot "fail before": it
is written against the code as it is and must stay green through every refactor of the file layer.
"""
from __future__ import annotations

import json
import os
import unittest
from pathlib import Path

from test_support import ING, _async_stub, _FakeWebDAV, _IngestCase, _run

FIXTURE = Path(__file__).resolve().parent.parent / "packages" / "brain_core" / "files" / "testdata" / "nextcloud_golden.json"


class TestNextcloudDocIdsGolden(_IngestCase):
    def setUp(self):
        super().setUp()
        self.fx = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.tree = {e["href"]: ("dir" if e["dir"] else e["etag"]) for e in self.fx["entries"]}
        self.ingested: list = []

        async def _download(client, url, suffix):
            path = os.path.join(self.dir, "scaricato" + suffix)
            data = b"Contratto di locazione firmato il 12 marzo 2026, canone 900 euro.\n" + b"x" * 600
            with open(path, "wb") as fh:
                fh.write(data)
            return path, len(data), ING._md5(data.decode()), 200

        async def _extract(data, fname):
            return data.decode(errors="ignore")

        async def _ingest(text, source, title, doc_id="", file_type="text", content_hash="", user="",
                          ocr_metadata=None, doc_date="", meta=None, pages=None):
            self.ingested.append({"doc_id": doc_id, "user": user, "source": source})
            return True

        async def _fetch_known(source, only_user=""):
            return {}

        self.patch("httpx", _FakeWebDAV(self.tree))
        self.patch("_download_to_temp", _download)
        self.patch("rag_ingest", _ingest)
        self.patch("rag_fetch_known", _fetch_known)
        self.patch("extract_text", _extract)
        self.patch("enqueue_weekly_distill", _async_stub())
        self.patch("NC_SHARED_ACCOUNTS", frozenset({"alice"}))
        self.patch("NC_RULES", [("bob", frozenset({"bob"}))])

    def test_doc_ids_state_keys_and_owners_are_the_raw_hrefs(self):
        cfg = {"url": "http://nextcloud.example", "user": self.fx["account"], "password": "pw", "path": "/"}
        _run(ING._ingest_nextcloud_one("alice", cfg))
        want = sorted(e["href"] for e in self.fx["entries"] if not e["dir"])
        self.assertEqual(sorted(d["doc_id"] for d in self.ingested), want)
        self.assertEqual({d["source"] for d in self.ingested}, {"nextcloud"})
        state = ING.load_state()
        self.assertEqual(sorted(k for k in state if k.startswith("nc:")), sorted("nc:" + h for h in want))
        owners = {d["doc_id"]: d["user"] for d in self.ingested}
        for href, user in self.fx["owners_with_rules"].items():
            self.assertEqual(owners[href], user, href)
        self.assertEqual(owners[self.fx["base"] + "/nota.md"], "alice")


if __name__ == "__main__":
    unittest.main()

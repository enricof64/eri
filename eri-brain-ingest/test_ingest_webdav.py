# SPDX-License-Identifier: MPL-2.0
"""The generic WebDAV source: documents, pruning, change detection, deletion safety and the double-link refusal."""
from __future__ import annotations


from test_support import _async_stub, _IngestCase, _run     # first: it puts packages/ on the path
from brain_core.files.testing import FakeDav

BODY = b"Contratto di locazione firmato il 12 marzo 2026. Canone mensile 900 euro.\n" + b"x" * 600


class TestWebdavSource(_IngestCase):
    CFG = {"url": "http://files.example/dav/alice", "user": "alice", "password": "pw", "path": "/"}

    def setUp(self):
        super().setUp()
        self.srv = FakeDav("/dav/alice")
        self.srv.put_file("/nota.md", BODY)
        self.srv.put_file("/Sub Dir/Tom & Jerry.md", BODY)
        self.srv.put_file("/Privato/.nobrain", b"")
        self.srv.put_file("/Privato/segreto.md", BODY)
        self.known: dict = {}
        self.ingested: list = []
        self.deleted: list = []

        async def _ingest(text, source, title, doc_id="", file_type="text", content_hash="", user="",
                          ocr_metadata=None, doc_date="", meta=None, pages=None):
            self.ingested.append({"doc_id": doc_id, "user": user, "source": source})
            self.known.setdefault(doc_id, {})[user] = f"{content_hash}\0v1"
            return True

        async def _delete(doc_id, source, user=None):
            self.deleted.append(doc_id)
            return 1

        async def _fetch_known(source, only_user=""):
            return {k: dict(v) for k, v in self.known.items()}

        async def _extract(data, fname):
            return data.decode(errors="ignore")

        from ingest_core.sources import webdav as W
        self.W = W
        W.STORE_CLIENT = self.srv.client
        self.addCleanup(setattr, W, "STORE_CLIENT", None)
        for mod_attr, val in (("rag_ingest", _ingest), ("rag_fetch_known", _fetch_known),
                              ("extract_text", _extract), ("enqueue_weekly_distill", _async_stub())):
            self._set(W, mod_attr, val)
        self._set(W, "connections", lambda service: [("alice", dict(self.CFG))] if service == "webdav" else [])

        async def _rdk(doc_id, source, known):
            self.deleted.append(doc_id)
            return 1
        self._set(W, "rag_delete_known_owners", _rdk)
        self.errors = self.collect_errors()

    def _set(self, mod, name, val):
        old = getattr(mod, name)
        setattr(mod, name, val)
        self.addCleanup(setattr, mod, name, old)

    def _pass(self):
        _run(self.W.ingest_webdav())

    def gets(self):
        return [u for m, u, _h in self.srv.log if m == "GET"]

    def test_first_pass_indexes_with_raw_hrefs_and_honours_nobrain(self):
        self._pass()
        ids = sorted(d["doc_id"] for d in self.ingested)
        assert ids == ["/dav/alice/Sub%20Dir/Tom%20&amp;%20Jerry.md", "/dav/alice/nota.md"], ids
        assert {d["source"] for d in self.ingested} == {"webdav"} and {d["user"] for d in self.ingested} == {"alice"}
        assert not any("Privato" in d["doc_id"] for d in self.ingested)
        assert self.errors.messages == []

    def test_second_pass_downloads_nothing_when_nothing_changed(self):
        self._pass()
        self.srv.log.clear()
        self.ingested.clear()
        self._pass()
        assert self.gets() == [] and self.ingested == []

    def test_a_removed_file_is_deleted_from_the_index(self):
        self._pass()
        del self.srv.files["/nota.md"]
        self._pass()
        assert "/dav/alice/nota.md" in self.deleted

    def test_a_failed_listing_never_deletes_anything(self):
        self._pass()
        self.deleted.clear()
        self.srv.password = "changed"                      # every request now answers 401: the listing fails
        self._pass()
        assert self.deleted == []
        assert any("error" in m.lower() or "rifiutato" in m for m in self.errors.messages)

    def test_a_server_already_linked_as_nextcloud_is_refused(self):
        nc = {"url": "http://files.example", "user": "alice", "password": "pw"}
        cfg_nc = lambda service: ([("alice", dict(nc))] if service == "nextcloud" else [("alice", dict(self.CFG))])
        self._set(self.W, "connections", cfg_nc)
        self._pass()
        assert self.ingested == [] and any("twice" in m for m in self.errors.messages)

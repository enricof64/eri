# SPDX-License-Identifier: AGPL-3.0-only
"""`ingest_gdrive` (SPEC §862): linked Drive folders as a RAG source, per person.

Offline: a fake Drive behind httpx.MockTransport, the RAG and mem0-api are doubles. What matters is what a mistake does
silently: re-reading unchanged files, keeping a trashed file in the index, deleting everything because Google was
momentarily unreachable or the grant needs reconnecting, and mixing two people's documents."""
from __future__ import annotations

import re
import unittest

import httpx

import test_support  # noqa: F401  (puts packages/ on sys.path)
from test_support import _run

from brain_core.connectors import gdrive as gd
from ingest_core import rag as rag_mod
from ingest_core.sources import gdrive as src

DOC = "Quarterly plan for Acme Care. " * 6
FOLDER = "FoLdEr1234567890abc"


class FakeDrive:
    def __init__(self):
        self.files = {}          # id -> meta (+ parents, text)
        self.requests = []
        self.fail = False

    def add(self, fid, name, mime="application/vnd.google-apps.document", parent=FOLDER, text=DOC, ver="v1", **kw):
        self.files[fid] = {"id": fid, "name": name, "mimeType": mime, "parents": [parent], "modifiedTime": "2026-12-01T00:00:00Z",
                           "headRevisionId": ver, "webViewLink": f"https://docs.example/{fid}", "text": text, **kw}

    def handler(self, req: httpx.Request) -> httpx.Response:
        assert req.method == "GET" and req.headers["Authorization"] == "Bearer tok-alice"
        self.requests.append(str(req.url))
        if self.fail:
            return httpx.Response(503)
        path = req.url.path.split("/drive/v3", 1)[1]
        if path == "/files":
            m = re.search(r"'([^']+)' in parents", req.url.params["q"])
            out = [{k: v for k, v in f.items() if k != "text"} for f in self.files.values()
                   if m.group(1) in f["parents"] and not f.get("trashed")]
            return httpx.Response(200, json={"files": out})
        fid = path.split("/")[2]
        f = self.files[fid]
        if path.endswith("/export"):
            return httpx.Response(200, content=f["text"].encode())
        if req.url.params.get("alt") == "media":
            return httpx.Response(200, content=f["text"].encode())
        return httpx.Response(200, json={k: v for k, v in f.items() if k != "text"})


class TestGdriveSource(unittest.TestCase):
    def setUp(self):
        self.drive = FakeDrive()
        self.drive.add("DocA1234567890abc", "Plan")
        self.ingested, self.deleted, self.reports = [], [], []
        self.known, self.state = {}, {}
        self.work = {"accounts": [{"id": "ga", "user_id": "alice", "active": True}],
                     "folders": [{"account_id": "ga", "folder_id": FOLDER, "user_id": "alice", "name": "Acme", "project": "launch",
                                  "active": True}]}
        self.work_error = False
        self._saved = {}

        async def rag_fetch_known(source, only_user=""):
            assert source == "gdrive"
            return {k: dict(v) for k, v in self.known.items()}

        async def rag_ingest(text, source, title, doc_id="", file_type="text", content_hash="", user="", **kw):
            self.ingested.append((doc_id, user, title, kw.get("meta")))
            self.known.setdefault(doc_id, {})[user] = f"{content_hash}\0{rag_mod.RAG_PIPELINE_VERSION}"
            return True

        async def rag_delete(doc_id, source, user=None):
            self.deleted.append((doc_id, user))
            self.known.pop(doc_id, None)
            return 1

        def work_list():
            if self.work_error:
                raise httpx.ConnectError("down")
            return self.work

        def plugin():
            return gd.DrivePlugin(lambda acc: gd.DriveReadClient(
                lambda: "tok-alice", httpx.Client(transport=httpx.MockTransport(self.drive.handler))))

        self.patch("rag_fetch_known", rag_fetch_known)
        self.patch("rag_ingest", rag_ingest)
        self.patch("rag_delete", rag_delete)
        self.patch("_work_list", work_list)
        self.patch("_plugin", plugin)
        self.patch("_report", lambda user, acc, folder, state, error, files, indexed: self.reports.append(
            (user, acc, folder, state, error, files, indexed)))
        self.patch("load_state", lambda: self.state)
        self.patch("save_state", lambda s: None)

    def patch(self, name, value):
        self._saved.setdefault(name, getattr(src, name))
        setattr(src, name, value)
        self.addCleanup(setattr, src, name, self._saved[name])

    def run_it(self):
        _run(src.ingest_gdrive())

    def test_indexes_under_the_person_with_the_project_and_reports_status(self):
        self.run_it()
        (doc_id, user, title, meta), = self.ingested
        self.assertEqual((doc_id, user, title), ("gdrive:ga/DocA1234567890abc", "alice", "Plan"))
        self.assertEqual(meta, {"correspondent": "Google Drive · Acme", "document_type": "project:launch"})
        self.assertEqual(self.reports, [("alice", "ga", FOLDER, "ok", "", 1, 1)])

    def test_an_unchanged_file_is_not_read_again(self):
        self.run_it()
        reads = len(self.drive.requests)
        self.run_it()
        self.assertEqual(len(self.ingested), 1)
        self.assertEqual(len([u for u in self.drive.requests[reads:] if "export" in u]), 0)

    def test_a_changed_file_is_indexed_again_and_a_trashed_one_is_removed(self):
        self.run_it()
        self.drive.add("DocA1234567890abc", "Plan", text=DOC + " Updated section. " * 4, ver="v2")
        self.run_it()
        self.assertEqual(len(self.ingested), 2)
        self.drive.files["DocA1234567890abc"]["trashed"] = True
        self.run_it()
        self.assertEqual(self.deleted, [("gdrive:ga/DocA1234567890abc", "alice")])

    def test_a_file_moved_out_of_the_linked_folder_is_removed(self):
        self.run_it()
        self.drive.files["DocA1234567890abc"]["parents"] = ["SomeOtherFolder12345"]
        self.run_it()
        self.assertEqual([d for d, _u in self.deleted], ["gdrive:ga/DocA1234567890abc"])

    def test_a_drive_that_cannot_be_listed_deletes_nothing(self):
        self.run_it()
        self.drive.fail = True
        self.run_it()
        self.assertEqual(self.deleted, [])
        self.assertEqual(self.reports[-1][3], "error")

    def test_work_list_unavailable_deletes_nothing(self):
        self.run_it()
        self.work_error = True
        self.run_it()
        self.assertEqual(self.deleted, [])

    def test_a_grant_that_needs_reconnecting_keeps_what_it_had(self):
        self.run_it()
        self.work["accounts"][0]["active"] = False
        self.work["folders"][0]["active"] = False
        self.run_it()
        self.assertEqual(self.deleted, [])

    def test_unlinking_the_folder_or_stopping_drive_removes_the_documents(self):
        self.run_it()
        self.work["folders"] = []                                   # folder unlinked, account still on
        self.run_it()
        self.assertEqual([d for d, _u in self.deleted], ["gdrive:ga/DocA1234567890abc"])
        self.ingested.clear(); self.deleted.clear(); self.state.clear()
        self.work["folders"] = [{"account_id": "ga", "folder_id": FOLDER, "user_id": "alice", "name": "Acme", "project": "",
                                 "active": True}]
        self.run_it()
        self.work = {"accounts": [], "folders": []}                 # «Stop Drive access»
        self.run_it()
        self.assertEqual([d for d, _u in self.deleted], ["gdrive:ga/DocA1234567890abc"])

    def test_one_persons_cycle_never_touches_another_persons_documents(self):
        self.known["gdrive:gb/Other1234567890abc"] = {"bob": "h\0v"}
        self.work["accounts"].append({"id": "gb", "user_id": "bob", "active": False})   # bob must reconnect
        self.run_it()
        self.assertNotIn("gdrive:gb/Other1234567890abc", [d for d, _u in self.deleted])
        self.assertEqual({u for _d, u, _t, _m in self.ingested}, {"alice"})

    def test_at_most_a_bounded_number_of_files_is_read_per_folder_per_cycle(self):
        for i in range(src.MAX_NEW_PER_FOLDER + 5):
            self.drive.add(f"Bulk{i:016d}", f"f{i}", text=DOC + str(i))
        self.run_it()
        self.assertEqual(len(self.ingested), src.MAX_NEW_PER_FOLDER)
        self.run_it()                                               # the rest comes with the next cycle
        self.assertEqual(len(self.ingested), src.MAX_NEW_PER_FOLDER + 6)
        self.assertEqual(self.deleted, [])


if __name__ == "__main__":
    unittest.main()

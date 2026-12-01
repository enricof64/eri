# SPDX-License-Identifier: AGPL-3.0-only
"""nodistill suite: TestTag TestPaths TestClaimTime (a document kept OUT of the distiller only; it stays in the RAG)"""
from __future__ import annotations

import asyncio
import types
import unittest
from unittest import mock

import test_distill_v6 as v6
from test_support import ING

from ingest_core import distill, files

TAGGED = ('<d:response><d:href>/remote.php/dav/files/alice/Design/</d:href><d:propstat><d:prop>'
          '<nc:system-tags><nc:system-tag oc:can-assign="true">nodistill</nc:system-tag></nc:system-tags></d:prop>'
          '<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>')
NOBRAIN = TAGGED.replace("nodistill", "nobrain")
PLAIN = '<d:response><d:href>/x/</d:href><d:propstat><d:prop></d:prop><d:status>HTTP/1.1 404 Not Found</d:status></d:propstat></d:response>'


class TestTag(unittest.TestCase):
    def setUp(self):
        files._nodistill.clear()

    def test_the_tag_is_read_and_is_not_the_nobrain_tag(self):
        self.assertTrue(files._has_nodistill_tag(TAGGED))
        self.assertFalse(files._has_nodistill_tag(NOBRAIN))
        self.assertFalse(files._has_nodistill_tag(PLAIN))
        # and nobrain still prunes, nodistill does not
        self.assertTrue(ING._has_excluded_tag(NOBRAIN))
        self.assertFalse(ING._has_excluded_tag(TAGGED))

    def test_a_tagged_folder_covers_its_subtree_a_tagged_file_only_itself(self):
        files.mark_nodistill("/remote.php/dav/files/alice/Design/", True)
        files.mark_nodistill("/remote.php/dav/files/alice/Notes/one%20file.md", False)
        self.assertTrue(files.is_nodistill("/remote.php/dav/files/alice/Design/sub/a.png"))
        self.assertTrue(files.is_nodistill("/remote.php/dav/files/alice/Notes/one file.md"))
        self.assertFalse(files.is_nodistill("/remote.php/dav/files/alice/Notes/other.md"))
        self.assertFalse(files.is_nodistill("/remote.php/dav/files/alice/DesignBackup/a.png"))   # a sibling with the same prefix


class TestPaths(unittest.TestCase):
    def test_substring_of_the_path_and_only_for_nextcloud(self):
        with mock.patch.object(distill, "DISTILL_EXCLUDE_PATHS", ("/downloads/redesign/", "/cours/")):
            self.assertTrue(distill.excluded_from_distill("nextcloud", "/remote.php/dav/files/alice/Downloads/Redesign/a.png"))
            self.assertTrue(distill.excluded_from_distill("nextcloud", "/dav/alice/Univ/Cours/quiz.docx"))
            self.assertFalse(distill.excluded_from_distill("nextcloud", "/dav/alice/Documents/contratto.pdf"))
            self.assertFalse(distill.excluded_from_distill("paperless", "/cours/1"))
        with mock.patch.object(distill, "DISTILL_EXCLUDE_PATHS", ()):
            self.assertFalse(distill.excluded_from_distill("nextcloud", "/dav/alice/Cours/x.docx"))

    def test_enqueue_does_not_even_call_the_queue(self):
        calls = []

        class C:
            def __init__(self, *a, **k):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def post(self, *a, **k):
                calls.append(a)

        old = distill.httpx
        distill.httpx = types.SimpleNamespace(AsyncClient=C)
        try:
            with mock.patch.object(distill, "DISTILL_EXCLUDE_PATHS", ("/cours/",)):
                asyncio.run(distill.enqueue_weekly_distill("nextcloud", "q.docx", "/dav/alice/Cours/q.docx", "h", "alice"))
                self.assertEqual(calls, [])
                asyncio.run(distill.enqueue_weekly_distill("nextcloud", "c.pdf", "/dav/alice/Docs/c.pdf", "h", "alice"))
                self.assertEqual(len(calls), 1)
        finally:
            distill.httpx = old


class TestClaimTime(unittest.TestCase):
    def test_a_candidate_queued_before_the_folder_was_marked_is_closed_unread(self):
        import corpus
        doc = dict(next(d for d in corpus.DOCS if d["id"] == "note-en"))
        doc["path"] = "/dav/alice/Cours/note.md"
        with mock.patch.object(distill, "DISTILL_EXCLUDE_PATHS", ("/cours/",)):
            f = v6._run(doc, [])                      # no model answer is available: any model call would raise
        urls = [u for u, _ in f.log]
        self.assertFalse([u for u in urls if "chat/completions" in u or "/v1/memories/" in u or "memory-proposals" in u])
        done = v6._urls(f, "/complete")[0]
        self.assertTrue(done["success"])
        self.assertEqual((done["classification"]["decision"], done["classification"]["source"]), ("skip", "nodistill"))


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""ERI Note's own store as a RAG source (SPEC §243): `ingest_notes`.

Offline, like test_ingest.py (same loader). What matters here is what a mistake
would do silently: index a note twice, keep a deleted or private one, delete
another person's documents. Fictional people and notes only.
"""
from __future__ import annotations

import tempfile
import types
import unittest

from test_support import _async_stub, _repoint, _run, load_ingest


class _Resp:
    def __init__(self, status, data=None):
        self.status_code, self._d = status, data or {}

    def json(self):
        return self._d

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def _httpx(feeds, seen):
    """A httpx double: GET .../notes/feed answers `feeds[user_id]` (a status or a list of notes)."""
    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, params=None, **k):
            seen.append((url, dict(params or {})))
            feed = feeds[params["user_id"]]
            return _Resp(feed, {}) if isinstance(feed, int) else _Resp(200, {"notes": feed})
    return types.SimpleNamespace(AsyncClient=Client, HTTPError=Exception, Response=_Resp)


def note(i, content="A body long enough to be worth indexing, really.", **kw):
    return {"id": i, "title": kw.pop("title", f"Note {i}"), "category": "", "content": content,
            "modified": 1_790_000_000, "source_ref": "", **kw}


class TestNotesSource(unittest.TestCase):
    def setUp(self):
        self.ing = load_ingest()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        _repoint(self.ing, self.tmp.name)
        self.ingested, self.deleted, self.distilled, self.seen = [], [], [], []
        self.known = {}
        ing = self.ing

        async def rag_ingest(text, source, title, doc_id="", file_type="text", content_hash="", user="", **kw):
            self.ingested.append((source, doc_id, user, title, kw.get("doc_date")))
            return True

        async def rag_fetch_known(source, only_user=""):
            assert source == "notes" and only_user, "a per-person source must only look at that person"
            return self.known.get(only_user, {})

        async def delete_known(doc_id, source, known):
            self.deleted.append((doc_id, source, sorted(known.get(doc_id, {}))))
            return 1

        ing.rag_ingest = rag_ingest
        ing.rag_fetch_known = rag_fetch_known
        ing.rag_delete_known_owners = delete_known
        ing.enqueue_weekly_distill = _async_stub(calls=self.distilled)
        ing.all_users = lambda: ["alice", "bob"]
        ing.connections = lambda service: []
        self.feeds = {"alice": [], "bob": []}

    def run_it(self):
        self.ing.httpx = _httpx(self.feeds, self.seen)
        _run(self.ing.ingest_notes())

    def test_each_person_gets_their_own_notes_under_their_own_doc_ids(self):
        self.feeds = {"alice": [note(1), note(2)], "bob": [note(1, "Bob's note, which is long enough to be indexed.")]}
        self.run_it()
        self.assertEqual(sorted((u, d) for _, d, u, _, _ in self.ingested),
                         [("alice", "notes:alice:1"), ("alice", "notes:alice:2"), ("bob", "notes:bob:1")])
        self.assertEqual({s for s, *_ in self.ingested}, {"notes"})
        self.assertEqual([p["user_id"] for _, p in self.seen], ["alice", "bob"])
        self.assertEqual(len(self.distilled), 3)
        self.assertEqual(self.ingested[0][4], "2026-09-21")                # the note's own date

    def test_unchanged_notes_are_skipped_and_vanished_ones_are_removed_for_their_owner_only(self):
        n = note(1)
        self.feeds = {"alice": [n], "bob": []}
        self.run_it()
        h = self.ing._md5(f"{n['title']}\0{n['content']}")
        self.known = {"alice": {"notes:alice:1": {"alice": f"{h}\0{self.ing.RAG_PIPELINE_VERSION}"},
                                "notes:alice:9": {"alice": "old\0v1"}},
                      "bob": {"notes:bob:4": {"bob": "old\0v1"}}}
        self.ingested.clear(), self.deleted.clear()
        self.run_it()
        self.assertEqual(self.ingested, [])                                   # nothing changed: nothing re-embedded
        self.assertEqual(self.deleted, [("notes:alice:9", "notes", ["alice"]), ("notes:bob:4", "notes", ["bob"])])

    def test_a_changed_note_is_indexed_again(self):
        n = note(1)
        self.feeds = {"alice": [n], "bob": []}
        self.known = {"alice": {"notes:alice:1": {"alice": "stale\0v1"}}}
        self.run_it()
        self.assertEqual([d for _, d, *_ in self.ingested], ["notes:alice:1"])

    def test_tiny_notes_are_not_indexed_and_a_note_that_shrank_leaves_the_rag(self):
        self.feeds = {"alice": [note(1, "buy milk")], "bob": []}
        self.known = {"alice": {"notes:alice:1": {"alice": "old\0v1"}}}
        self.run_it()
        self.assertEqual(self.ingested, [])
        self.assertEqual(self.deleted, [("notes:alice:1", "notes", ["alice"])])

    def test_notes_copied_from_nextcloud_are_not_indexed_twice_while_it_is_linked(self):
        imported = note(1, source_ref="nextcloud:12", edited=False)
        own = note(2)
        self.feeds = {"alice": [imported, own], "bob": [note(3, source_ref="nextcloud:5")]}
        self.ing.connections = lambda service: [("alice", {"url": "http://nc", "user": "a", "password": "p"})]
        self.run_it()
        self.assertEqual([(u, d) for _, d, u, _, _ in self.ingested],
                         [("alice", "notes:alice:2"), ("bob", "notes:bob:3")])   # Bob has no Nextcloud: indexed
        # a copy somebody edited here is the live text now: it is indexed even with the connector linked
        self.ingested.clear()
        self.feeds["alice"] = [dict(imported, edited=True), own]
        self.run_it()
        self.assertEqual(sorted(d for _, d, u, _, _ in self.ingested if u == "alice"),
                         ["notes:alice:1", "notes:alice:2"])
        self.feeds["alice"] = [imported, own]
        # …and once the connector is gone the copies are the only ones left, so they come in
        self.ingested.clear()
        self.ing.connections = lambda service: []
        self.run_it()
        self.assertIn("notes:alice:1", [d for _, d, *_ in self.ingested])

    def test_an_unreadable_feed_deletes_nothing(self):
        self.known = {"alice": {"notes:alice:1": {"alice": "x\0v1"}}}
        self.feeds = {"alice": 500, "bob": []}
        with self.assertRaises(Exception):
            self.run_it()
        self.assertEqual(self.deleted, [])

    def test_an_old_mem0_without_the_routes_is_skipped(self):
        self.known = {"alice": {"notes:alice:1": {"alice": "x\0v1"}}}
        self.feeds = {"alice": 404, "bob": 404}
        self.run_it()
        self.assertEqual((self.ingested, self.deleted), ([], []))


if __name__ == "__main__":
    unittest.main()

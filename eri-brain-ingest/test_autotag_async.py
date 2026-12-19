# SPDX-License-Identifier: MPL-2.0
"""Tagging off the enqueue path: a bounded wait, a breaker, a pending queue and the later pass that writes the tags.

The cycle of 2026-12-19 spent ~8 of its ~15 minutes in eight tagging calls that each waited 60 s for a model that
could not start, and the eight documents came out without tags for good (an unchanged document is never
enqueued again). These tests pin the three changes: the call gives up after AUTOTAG_TIMEOUT_S, two failures in a row
stop the calls for the rest of the cycle, and every document that got no tags is remembered and tagged later."""
from __future__ import annotations

import ast
import json
import os
import types
from pathlib import Path

from test_support import ING, _async_stub, _IngestCase, _NoSleep, _run


class _TimeoutClient:
    calls = 0
    timeouts: list = []

    def __init__(self, *a, **k):
        _TimeoutClient.timeouts.append(k.get("timeout"))

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, *a, **k):
        _TimeoutClient.calls += 1
        raise ING.httpx.TimeoutException("")


class TestBoundedTagging(_IngestCase):

    def setUp(self):
        super().setUp()
        _TimeoutClient.calls, _TimeoutClient.timeouts = 0, []
        at = ING.autotag
        fake = types.SimpleNamespace(AsyncClient=_TimeoutClient, TimeoutException=ING.httpx.TimeoutException)
        for name, value in (("httpx", fake), ("AUTOTAG_ENABLED", True), ("assert_private_model", lambda m: None)):
            old = getattr(at, name)
            setattr(at, name, value)
            self.addCleanup(setattr, at, name, old)
        old_fetch = at.job_models.fetch
        at.job_models.fetch = lambda job: at.job_models.Choice()
        self.addCleanup(setattr, at.job_models, "fetch", old_fetch)
        at.SYNC_BREAKER.reset()
        self.addCleanup(at.SYNC_BREAKER.reset)

    def test_the_wait_is_ten_seconds_not_sixty(self):
        res = _run(ING.autotag.auto_tag("an electricity bill for the flat, december " * 3, "bill"))
        self.assertEqual(res, ([], ""))
        self.assertTrue(res.retry, "a timeout must say 'try later', not 'nothing to tag'")
        self.assertEqual(_TimeoutClient.timeouts, [10.0])

    def test_two_failures_stop_the_calls_for_the_rest_of_the_cycle(self):
        for _ in range(5):
            res = _run(ING.autotag.auto_tag("an electricity bill for the flat, december " * 3, "bill"))
            self.assertTrue(res.retry)
        self.assertEqual(_TimeoutClient.calls, 2, "after the breaker opens no document pays the timeout")
        ING.autotag.SYNC_BREAKER.reset()
        _run(ING.autotag.auto_tag("an electricity bill for the flat, december " * 3, "bill"))
        self.assertEqual(_TimeoutClient.calls, 3, "a new cycle tries the model again")

    def test_too_short_is_nothing_to_tag_not_a_retry(self):
        res = _run(ING.autotag.auto_tag("short", "t"))
        self.assertFalse(getattr(res, "retry", False))
        self.assertEqual(_TimeoutClient.calls, 0)


class TestPendingQueue(_IngestCase):

    def setUp(self):
        super().setUp()
        self.posts = []
        self.status = "queued"

        async def _post(path, **kwargs):
            self.posts.append(kwargs.get("json") or {})
            return types.SimpleNamespace(json=lambda: {"status": self.status})

        self.patch("_rag_post", _post)
        self.patch("asyncio", _NoSleep(ING.asyncio, []))

    def _pending(self):
        return ING.autotag_queue.load_pending()

    def test_a_document_without_tags_is_remembered_by_identity_only(self):
        self.patch("auto_tag", _async_stub(result=ING.autotag.TAG_LATER))
        text = "Invoice for the electricity supply, December, flat on the second floor. " * 3
        self.assertTrue(_run(ING.rag_ingest(text, "nextcloud", "bill.pdf", doc_id="/f/a/bill.pdf",
                                            content_hash="h1", user="alice")))
        self.assertNotIn("tags", self.posts[0])
        items = list(self._pending().values())
        self.assertEqual([(i["user_id"], i["source"], i["doc_id"], i["content_hash"]) for i in items],
                         [("alice", "nextcloud", "/f/a/bill.pdf", "h1")])
        raw = Path(ING.autotag_queue.pending_file()).read_text()
        self.assertNotIn("electricity", raw, "the queue must not keep a second copy of the text")
        self.assertEqual(os.stat(ING.autotag_queue.pending_file()).st_mode & 0o077 & ~0o040, 0)

    def test_already_indexed_creates_no_pending_tagging(self):
        self.status = "already_indexed"
        self.patch("auto_tag", _async_stub(result=ING.autotag.TAG_LATER))
        _run(ING.rag_ingest("x" * 300, "nextcloud", "n", doc_id="d", content_hash="h", user="alice"))
        self.assertEqual(self._pending(), {})

    def test_async_mode_never_calls_the_model_on_the_enqueue_path(self):
        calls = []
        self.patch("auto_tag", _async_stub(result=(["x"], "finance"), calls=calls))
        self.patch("AUTOTAG_ASYNC", True)
        self.patch("AUTOTAG_ENABLED", True)
        _run(ING.rag_ingest("y" * 300, "paperless", "doc", doc_id="paperless:1", content_hash="h", user="bob"))
        self.assertEqual(calls, [])
        self.assertNotIn("tags", self.posts[0])
        self.assertEqual(len(self._pending()), 1)

    def test_tags_change_neither_the_job_identity_nor_the_embedded_text(self):
        """No re-embedding: the payload of a document enqueued without tags and of the same document with tags is
        identical in every field but `tags`/`category`, and eri-rag-api builds the job key and the embedding
        header from neither of them."""
        text = "A contract of employment signed in March with a monthly salary. " * 4
        payloads = []
        for result in ((["contract"], "work"), ING.autotag.TAG_LATER):
            self.posts.clear()
            self.patch("auto_tag", _async_stub(result=result))
            _run(ING.rag_ingest(text, "nextcloud", "c.pdf", doc_id="/f/c.pdf", content_hash="h9", user="alice"))
            payloads.append({k: v for k, v in self.posts[0].items() if k not in ("tags", "category")})
        self.assertEqual(json.dumps(payloads[0], sort_keys=True), json.dumps(payloads[1], sort_keys=True))
        tree = ast.parse((Path(__file__).resolve().parent.parent / "eri-rag-api" / "server.py").read_text())
        funcs = {n.name: ast.unparse(n) for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
        for name in ("_job_key", "_logical_job_key", "embed_header"):
            self.assertIn(name, funcs)
            self.assertNotIn("tags", funcs[name], name)
            self.assertNotIn("category", funcs[name], name)


class _TagsRoute:
    def __init__(self, status=200, matched=1):
        self.status, self.matched, self.sent = status, matched, []

    def AsyncClient(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def patch(self, url, json=None):
        self.sent.append((url, json))
        body = {"results": [{"matched": self.matched, "updated": self.matched} for _ in json["items"]]}
        return types.SimpleNamespace(status_code=self.status, json=lambda: body, raise_for_status=lambda: None)


class TestDrain(_IngestCase):

    def setUp(self):
        super().setUp()
        q = ING.autotag_queue
        self.q = q
        ING.write_markdown("Electricity invoice for December, second floor flat, amount due. " * 3,
                           "nextcloud", "bill.pdf", "/f/bill.pdf", "h1", user="alice")
        q.add("alice", "nextcloud", "/f/bill.pdf", "h1", "bill.pdf")
        self.calls = []
        old = ING.autotag.tag_document
        ING.autotag.tag_document = _async_stub(result=(["electricity", "invoice"], "finance"), calls=self.calls)
        self.addCleanup(setattr, ING.autotag, "tag_document", old)
        self._enabled = ING.autotag.AUTOTAG_ENABLED
        ING.autotag.AUTOTAG_ENABLED = True
        self.addCleanup(setattr, ING.autotag, "AUTOTAG_ENABLED", self._enabled)

    def _route(self, route):
        old = self.q.httpx
        self.q.httpx = route
        self.addCleanup(setattr, self.q, "httpx", old)
        return route

    def test_tags_are_written_with_the_version_guard_and_the_item_leaves(self):
        route = self._route(_TagsRoute(matched=3))
        stats = _run(self.q.drain())
        self.assertEqual(stats["applied"], 1)
        url, body = route.sent[0]
        self.assertTrue(url.endswith("/v1/documents/tags"))
        self.assertEqual(body["items"], [{"user_id": "alice", "source": "nextcloud", "doc_id": "/f/bill.pdf",
                                          "content_hash": "h1", "tags": ["electricity", "invoice"],
                                          "category": "finance"}])
        self.assertIn("Electricity invoice", self.calls[0][0][0], "the excerpt comes from the mirror")
        self.assertEqual(self.q.load_pending(), {})

    def test_not_embedded_yet_stays_for_the_next_pass(self):
        self._route(_TagsRoute(matched=0))
        _run(self.q.drain())
        (item,) = self.q.load_pending().values()
        self.assertEqual(item["attempts"], 1)

    def test_route_missing_keeps_everything(self):
        self._route(_TagsRoute(status=404))
        stats = _run(self.q.drain())
        self.assertEqual(stats["route"], "missing")
        (item,) = self.q.load_pending().values()
        self.assertEqual(item["attempts"], 0, "a missing route is not the document's fault")

    def test_a_dead_model_leaves_the_queue_as_it_was(self):
        route = self._route(_TagsRoute())
        ING.autotag.tag_document = _async_stub(result=ING.autotag.TAG_LATER)
        _run(self.q.drain())
        self.assertEqual(route.sent, [])
        self.assertEqual(len(self.q.load_pending()), 1)

    def test_a_document_whose_mirror_is_gone_is_dropped(self):
        self._route(_TagsRoute())
        os.unlink(ING.md_find_path("nextcloud", "/f/bill.pdf", "alice"))
        stats = _run(self.q.drain())
        self.assertEqual((stats["dropped"], self.q.load_pending()), (1, {}))

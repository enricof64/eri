# SPDX-License-Identifier: MPL-2.0
"""A source that read nothing must not be published as `complete`.

On 2026-12-19 three sources ran nothing and were all green: Paperless answered HTTP 400 to every call, AFFiNE
refused the token, HiNotes refused the login. Each connector caught its own error, logged it and returned, so
`_run_source` saw a normal return. These tests pin the new rule (`ingest_core.outcome`): a recorded failure with no
account that worked is `failed` (with the reason in `last_error`, which the dashboard shows), a failure next to a
working account is `degraded`."""
from __future__ import annotations

import io
import json
import logging
import types

from test_support import ING, _async_stub, _FakeDawarichAPI, _FakePaperlessAPI, _FakeResponse, _IngestCase, _run


class _StatusCase(_IngestCase):

    def setUp(self):
        super().setUp()
        self.published = []

        async def _post(path, **kwargs):
            self.published.append((path, kwargs.get("params"), kwargs.get("json")))
            return types.SimpleNamespace(json=lambda: {"status": "queued"})

        self.patch("_rag_post", _post)

    def status(self, name):
        rows = [(p, j) for path, p, j in self.published if path == f"/v1/ingest-status/{name}"]
        self.assertEqual(len(rows), 1, self.published)
        return rows[0][0]["status"], rows[0][1]


class TestRunSource(_StatusCase):

    def test_a_swallowed_failure_is_failed_with_its_reason(self):
        async def source():
            ING.outcome.failed("Thing error: refused")
        ok = _run(ING._run_source("thing", source))
        status, details = self.status("thing")
        self.assertEqual(status, "failed")
        self.assertFalse(ok, "a failed source fails the cycle (Healthchecks /fail)")
        self.assertIn("refused", details["last_error"])

    def test_one_account_down_one_ok_is_degraded(self):
        async def good():
            return None

        async def bad():
            raise RuntimeError("HTTP 401")

        async def source():
            await ING.outcome.per_account("Feed", "alice", good())
            await ING.outcome.per_account("Feed", "bob", bad())
        self.assertTrue(_run(ING._run_source("feed", source)))
        status, details = self.status("feed")
        self.assertEqual(status, "degraded")
        self.assertIn("Feed[bob]", details["last_error"])

    def test_a_clean_run_is_still_complete(self):
        self.assertTrue(_run(ING._run_source("quiet", _async_stub())))
        self.assertEqual(self.status("quiet")[0], "complete")

    def test_failures_do_not_leak_into_the_next_source(self):
        async def broken():
            ING.outcome.failed("X error: boom")
        _run(ING._run_source("one", broken))
        _run(ING._run_source("two", _async_stub()))
        self.assertEqual(self.status("two")[0], "complete")

    def test_a_job_succeeded_but_missing_from_the_index_is_visible(self):
        """rag-api answers `succeeded` only when the rows are gone (it checks the index first): the document is
        reworked every night and never indexed. It must show, not pass for 'nothing new'."""
        async def post(path, **kwargs):
            self.published.append((path, kwargs.get("params"), kwargs.get("json")))
            return types.SimpleNamespace(json=lambda: {"status": "succeeded"})
        self.patch("_rag_post", post)
        self.patch("auto_tag", _async_stub(result=([], "")))

        async def source():
            await ING.rag_ingest("z" * 300, "nextcloud", "n", doc_id="/f/n", content_hash="h", user="alice")
        self.assertTrue(_run(ING._run_source("nextcloud", source)))
        status, details = self.status("nextcloud")
        self.assertEqual(status, "degraded")
        self.assertEqual(details["indexed_missing"], 1)


class _HtmlBadRequest(_FakePaperlessAPI):
    """Django's DisallowedHost answer: the same HTML page on every route, before authentication."""

    async def get(self, url, params=None, headers=None):
        r = _FakeResponse("<!doctype html><title>Bad Request (400)</title><h1>Bad Request (400)</h1>", 400)
        r.headers = {"content-type": "text/html; charset=utf-8"}
        return r


class TestPaperless(_StatusCase):

    DOC = {"id": 1, "title": "t", "content": "x" * 60, "tags": [7], "owner": 10, "modified": "2026-01-01T00:00:00Z"}

    def setUp(self):
        super().setUp()
        self.ingested = []
        self.patch("rag_ingest", _async_stub(result=True, calls=self.ingested))
        self.patch("rag_fetch_known", _async_stub(result={}))
        self.patch("enqueue_weekly_distill", _async_stub())
        self.patch("PAPERLESS_URL", "http://10.0.0.5:8000")
        self.patch("PAPERLESS_TOKEN", "t0k3n")

    def test_disallowed_host_is_failed_and_says_what_to_fix(self):
        self.patch("httpx", _HtmlBadRequest([]))
        self.assertFalse(_run(ING._run_source("paperless", ING.ingest_paperless)))
        status, details = self.status("paperless")
        self.assertEqual(status, "failed")
        self.assertIn("PAPERLESS_ALLOWED_HOSTS", details["last_error"])
        self.assertIn("10.0.0.5", details["last_error"])

    def test_unreadable_tags_never_route_blind(self):
        """Tag names decide the owner: indexing with an empty tag table would move every tagged document."""
        class _NoTags(_FakePaperlessAPI):
            async def get(self, url, params=None, headers=None):
                if url.startswith("/api/tags/"):
                    return _FakeResponse("", 500)
                return await super().get(url, params, headers)
        self.patch("httpx", _NoTags([self.DOC]))
        self.assertFalse(_run(ING._run_source("paperless", ING.ingest_paperless)))
        self.assertEqual(self.ingested, [])
        self.assertEqual(self.status("paperless")[0], "failed")


class TestRefusedCredentials(_StatusCase):

    def test_hinotes_401_is_failed(self):
        class _Login:
            def AsyncClient(self, *a, **k):
                return self

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def post(self, url, json=None):
                return _FakeResponse("{}", 401)
        self.patch("connections", lambda svc: [("alice", {"url": "http://localhost:1", "email": "e", "password": "p"})]
                   if svc == "hinotes" else [])
        self.patch("rag_fetch_known", _async_stub(result={}))
        self.patch("httpx", _Login())
        self.assertFalse(_run(ING._run_source("hinotes", ING.ingest_hinotes)))
        status, details = self.status("hinotes")
        self.assertEqual(status, "failed")
        self.assertIn("login refused", details["last_error"])

    def test_affine_refused_token_is_failed_with_a_hint(self):
        class _Gql:
            def AsyncClient(self, *a, **k):
                return self

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def post(self, url, headers=None, json=None):
                return _FakeResponse(_dumps({"errors": [{"message": "You must sign in first to access this resource."}],
                                             "data": None}), 200)
        _dumps = json.dumps
        self.patch("AFFINE_URL", "http://affine.test")
        self.patch("AFFINE_TOKEN", "tok")
        self.patch("AFFINE_WS", "ws1")
        self.patch("rag_fetch_known", _async_stub(result={}))
        self.patch("httpx", _Gql())
        self.assertFalse(_run(ING._run_source("affine", ING.ingest_affine)))
        status, details = self.status("affine")
        self.assertEqual(status, "failed")
        self.assertIn("token was refused", details["last_error"])


class TestDawarich(_StatusCase):

    def test_no_empty_host_header_when_the_connection_names_none(self):
        seen = {}

        class _Api(_FakeDawarichAPI):
            def AsyncClient(self, *a, **k):
                seen.update(k.get("headers") or {})
                return self
        self.patch("connections", lambda svc: [("alice", {"url": "https://dw.test", "token": "k"})]
                   if svc == "dawarich" else [])
        self.patch("rag_fetch_known", _async_stub(result={}))
        self.patch("rag_ingest", _async_stub(result=False))
        self.patch("httpx", _Api([]))
        _run(ING._run_source("dawarich", ING.ingest_dawarich))
        self.assertNotIn("Host", seen)
        self.assertEqual(self.status("dawarich")[0], "complete")

    def test_visits_http_error_is_failed(self):
        class _Api(_FakeDawarichAPI):
            async def get(self, url, *a, **k):
                return _FakeResponse("", 400)
        self.patch("connections", lambda svc: [("alice", {"url": "https://dw.test", "token": "k"})]
                   if svc == "dawarich" else [])
        self.patch("rag_fetch_known", _async_stub(result={}))
        self.patch("httpx", _Api([]))
        self.assertFalse(_run(ING._run_source("dawarich", ING.ingest_dawarich)))
        self.assertEqual(self.status("dawarich")[0], "failed")


def test_query_string_credentials_never_reach_the_log():
    import httpx
    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    lg = logging.getLogger("httpx")
    lg.addHandler(handler)
    old = lg.level
    lg.setLevel(logging.INFO)
    try:
        lg.info('HTTP Request: %s %s "%s %d %s"', "GET",
                httpx.URL("https://dw.test/api/v1/areas?api_key=S3CRET&start_at=2026-01-01"), "HTTP/1.1", 400, "Bad")
    finally:
        lg.removeHandler(handler)
        lg.setLevel(old)
    out = buf.getvalue()
    assert "S3CRET" not in out and "api_key=***" in out and "start_at=2026-01-01" in out

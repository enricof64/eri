# SPDX-License-Identifier: MPL-2.0
"""Handing one source to another engine without two writers: the per-source switch, the decision log and the
listing recorder (`ingest_core.parity`). All three are off unless their variable is set."""
from __future__ import annotations

import json
import os
import stat
import types
from tempfile import TemporaryDirectory

from test_support import ING, _async_stub, _FakeWebDAV, _IngestCase, _NoSleep, _run


class _EnvCase(_IngestCase):

    def setenv(self, **env):
        for k, v in env.items():
            old = os.environ.get(k)
            os.environ[k] = v
            self.addCleanup(lambda k=k, old=old: os.environ.pop(k, None) if old is None else os.environ.update({k: old}))


class TestExternalSources(_EnvCase):

    def setUp(self):
        super().setUp()
        self.published = []

        async def _post(path, **kwargs):
            self.published.append((path, (kwargs.get("params") or {}).get("status")))
            return types.SimpleNamespace(json=lambda: {})
        self.patch("_rag_post", _post)

    def test_a_delegated_source_is_not_run_at_all(self):
        self.setenv(INGEST_EXTERNAL_SOURCES="paperless, monica")
        calls = []
        self.assertTrue(_run(ING._run_source("paperless", _async_stub(calls=calls))))
        self.assertEqual(calls, [], "one writer per source: this process must not list, write or prune it")
        self.assertEqual(self.published, [("/v1/ingest-status/paperless", "delegated")])
        self.assertEqual(ING.load_state()["_source_health"]["paperless"]["status"], "delegated")

    def test_the_others_still_run(self):
        self.setenv(INGEST_EXTERNAL_SOURCES="paperless")
        calls = []
        _run(ING._run_source("affine", _async_stub(calls=calls)))
        self.assertEqual(len(calls), 1)

    def test_unset_means_everything_runs(self):
        os.environ.pop("INGEST_EXTERNAL_SOURCES", None)
        self.assertFalse(ING.parity.is_external("paperless"))


class TestDecisionLog(_EnvCase):

    def setUp(self):
        super().setUp()
        self.out = TemporaryDirectory()
        self.addCleanup(self.out.cleanup)
        self.log = os.path.join(self.out.name, "p", "decisions.jsonl")
        self.setenv(INGEST_DECISION_LOG=self.log, INGEST_DECISION_INPUTS="1")
        ING.parity.start_cycle()

        async def _post(path, **kwargs):
            return types.SimpleNamespace(json=lambda: {"status": "queued"})
        self.patch("_rag_post", _post)
        self.patch("asyncio", _NoSleep(ING.asyncio, []))
        self.patch("auto_tag", _async_stub(result=([], "")))
        self.patch("RAG_PART_MAX_CHARS", 1000)

    def records(self):
        with open(self.log) as f:
            return [json.loads(line) for line in f]

    def test_every_part_enqueued_is_one_line_with_the_job_identity(self):
        text = "\n\n".join(f"Paragrafo {i} " + "parola " * 20 for i in range(30))
        _run(ING.rag_ingest(text, "nextcloud", "b.pdf", doc_id="/f/b.pdf", content_hash="h1", user="bob"))
        recs = self.records()
        self.assertGreater(len(recs), 1)
        self.assertEqual({r["action"] for r in recs}, {"enqueue"})
        self.assertEqual([r["part_index"] for r in recs], list(range(len(recs))))
        r = recs[0]
        self.assertEqual((r["user"], r["source"], r["doc_id"], r["content_hash"], r["pipeline_version"]),
                         ("bob", "nextcloud", "/f/b.pdf", "h1", ING.RAG_PIPELINE_VERSION))
        self.assertTrue(r["created"])
        mode = stat.S_IMODE(os.stat(self.log).st_mode)
        self.assertEqual(mode, 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(self.log)).st_mode), 0o700)

    def test_stale_delete_and_owner_eviction_are_logged(self):
        self.patch("rag_delete", _async_stub(result=1))
        self.patch("purge_distilled", _async_stub(result=0))
        _run(ING.rag_delete_known_owners("/f/old.pdf", "nextcloud", {"/f/old.pdf": {"alice": "h\0v1"}}))
        _run(ING.evict_if_owner_changed({"/f/x.pdf": {"alice": "h\0v1"}}, "/f/x.pdf", "bob", "nextcloud"))
        acts = [(r["action"], r["doc_id"], r["user"]) for r in self.records()]
        self.assertEqual(acts, [("delete", "/f/old.pdf", "alice"), ("evict", "/f/x.pdf", "alice")])

    def test_known_inputs_are_saved_for_replay(self):
        class _Sources:
            def AsyncClient(self, *a, **k):
                return self

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def get(self, url, params=None):
                body = {"sources": [{"doc_id": "d1", "content_hash": "h", "pipeline_version": "v1"}]}
                return types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: body)
        self.patch("httpx", _Sources())
        _run(ING.rag_fetch_known("paperless", only_user="alice"))
        d = os.path.join(self.out.name, "p", f"inputs-{ING.parity.cycle_id()}")
        with open(os.path.join(d, "known-paperless-alice.json")) as f:
            self.assertEqual(json.load(f), {"d1": {"alice": "h\u0000v1"}})

    def test_off_by_default(self):
        os.environ.pop("INGEST_DECISION_LOG", None)
        _run(ING.rag_ingest("x" * 300, "nextcloud", "n", doc_id="d", content_hash="h", user="alice"))
        self.assertFalse(os.path.exists(self.log))

    def test_never_inside_a_git_checkout(self):
        repo = os.path.join(self.out.name, "repo")
        os.makedirs(os.path.join(repo, ".git"))
        self.setenv(INGEST_DECISION_LOG=os.path.join(repo, "logs", "d.jsonl"))
        ING.parity.decision("enqueue", source="s", doc_id="d")
        self.assertFalse(os.path.exists(os.path.join(repo, "logs", "d.jsonl")))


class TestPropfindRecorder(_EnvCase):

    def test_raw_bodies_are_recorded_per_cycle(self):
        out = TemporaryDirectory()
        self.addCleanup(out.cleanup)
        self.setenv(INGEST_RECORD_DIR=out.name)
        ING.parity.start_cycle()
        self.patch("rag_fetch_known", _async_stub(result={}))
        self.patch("rag_ingest", _async_stub(result=True))
        self.patch("enqueue_weekly_distill", _async_stub())
        self.patch("_download_to_temp", _async_stub(result=("", 0, "", 404)))
        dav = _FakeWebDAV({"/remote.php/dav/files/alice/": "e0", "/remote.php/dav/files/alice/a.md": "e1"})
        self.patch("httpx", dav)
        _run(ING._ingest_nextcloud_one("alice", {"url": "http://nc.test", "user": "alice", "password": "p"}))
        cyc = os.path.join(out.name, ING.parity.cycle_id())
        (sub,) = os.listdir(cyc)
        with open(os.path.join(cyc, sub, "index.jsonl")) as f:
            idx = [json.loads(line) for line in f]
        self.assertEqual(len(idx), len(dav.propfinds))
        self.assertEqual(idx[0]["method"], "PROPFIND")
        with open(os.path.join(cyc, sub, idx[0]["file"])) as f:
            self.assertIn("a.md", f.read())
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(cyc, sub, idx[0]["file"])).st_mode), 0o600)

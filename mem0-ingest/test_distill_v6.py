# SPDX-License-Identifier: AGPL-3.0-only
"""Distill v6 wiring suite: TestRunWeeklyDistillV6 (fake HTTP, fake model: classifier verdict -> extraction -> gate -> proposals/memories)."""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "eval"))
import corpus  # noqa: E402
from test_support import ING  # noqa: E402,F401

from ingest_core import distill  # noqa: E402


class _Resp:
    def __init__(self, data, status=200):
        self._d, self.status_code = data, status

    def json(self):
        return self._d

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"http {self.status_code}")


class FakeHTTP:
    """Routes by URL; `llm` answers the two model calls in order (classification, then extraction)."""
    def __init__(self, candidate, llm_answers):
        self.candidate, self.answers, self.log, self.claimed = candidate, list(llm_answers), [], False

    def __call__(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url, **k):
        return _Resp({"fact_keys": []})

    async def post(self, url, json=None, **k):
        self.log.append((url, json))
        if url.endswith("/candidates/claim"):
            if self.claimed:
                return _Resp({"candidate": None})
            self.claimed = True
            return _Resp({"candidate": self.candidate})
        if "/chat/completions" in url:
            return _Resp({"choices": [{"message": {"content": self.answers.pop(0)}}]})
        return _Resp({"ok": True})


def _run(doc, answers, **cand):
    candidate = {"id": "c1", "user_id": "alice", "source": doc["source"], "doc_id": doc["path"], "title": doc["title"],
                 "content_hash": "h1", "source_date": "2026-11-01", **cand}
    fake = FakeHTTP(candidate, answers)
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "m.md"
        p.write_text(doc["text"])
        old = (distill.httpx, distill.md_path)
        distill.httpx = types.SimpleNamespace(AsyncClient=fake)
        distill.md_path = lambda *a, **k: str(p)
        try:
            asyncio.run(distill.run_weekly_distill())
        finally:
            distill.httpx, distill.md_path = old
    return fake


def _verdict(doc_type, subject, decision_hint="declarative"):
    return json.dumps({"doc_type": doc_type, "subject": subject, "author": "owner", "mode": decision_hint, "confidence": 0.95, "reason": "t"})


def _urls(fake, frag):
    return [j for u, j in fake.log if frag in u]


class TestRunWeeklyDistillV6(unittest.TestCase):
    def test_a_skipped_document_writes_nothing_and_completes_with_the_verdict(self):
        doc = next(d for d in corpus.DOCS if d["id"] == "note-en")
        f = _run(doc, [_verdict("reference", "none")])
        self.assertEqual(_urls(f, "/v1/memories/"), [])
        self.assertEqual(_urls(f, "/v1/memory-proposals"), [])
        done = _urls(f, "/complete")[0]
        self.assertTrue(done["success"])
        self.assertEqual(done["classification"]["decision"], "skip")

    def test_extract_admits_verified_facts_and_proposes_sensitive_ones(self):
        doc = next(d for d in corpus.DOCS if d["id"] == "note-en")
        items = [
            {"fact": "Alice paga un affitto di 1.150 EUR al mese dal 1 dicembre", "subject": "owner", "speech_act": "asserted",
             "evidence": "I signed the new lease on 3 November: 1,150 EUR a month, starting 1 December, 12 months.",
             "category": "finance", "fact_key": None, "valid_from": "2026-12-01", "confidence": 0.9},
            {"fact": "Alice ha deciso di non bere piu' caffe dopo le 15", "subject": "owner", "speech_act": "asserted",
             "evidence": "I decided to stop drinking coffee after 3 pm", "category": "preference", "confidence": 0.9},
            {"fact": "Alice ha uno yacht di 40 metri", "subject": "owner", "speech_act": "asserted",
             "evidence": "I own a yacht of 40 metres", "category": "asset", "confidence": 0.99},
            {"fact": "La sorella Clara si trasferisce da Alice a gennaio", "subject": "owner", "speech_act": "option",
             "evidence": "My sister Clara is moving in with me in January", "category": "relationship", "confidence": 0.9},
        ]
        f = _run(doc, [_verdict("personal_note", "owner"), json.dumps(items)])
        mems = _urls(f, "/v1/memories/")
        self.assertEqual(len(mems), 1)
        self.assertIn("1.150", mems[0]["messages"][0]["content"])
        self.assertEqual(mems[0]["metadata"]["evidence_verified"], True)
        self.assertEqual(mems[0]["metadata"]["distill_version"], distill.DISTILL_VERSION)
        props = _urls(f, "/v1/memory-proposals")[0]
        self.assertEqual([p["reason"] for p in props["proposals"]], ["sensitive_category"])
        self.assertIn("caffe", props["proposals"][0]["fact"])
        # the invented yacht (evidence not in the text) and the non-assertion never reach either
        blob = json.dumps(f.log)
        self.assertNotIn("yacht", blob.replace(json.dumps(items), ""))

    def test_a_doubtful_document_makes_only_proposals(self):
        doc = next(d for d in corpus.DOCS if d["id"] == "note-en")
        items = [{"fact": "Alice paga un affitto di 1.150 EUR al mese", "subject": "owner", "speech_act": "asserted",
                  "evidence": "1,150 EUR a month, starting 1 December", "category": "finance", "confidence": 0.9}]
        f = _run(doc, [json.dumps({"doc_type": "unknown", "subject": "mixed", "mode": "declarative", "confidence": 0.9}),
                       json.dumps(items)])
        self.assertEqual(_urls(f, "/v1/memories/"), [])
        self.assertEqual(_urls(f, "/v1/memory-proposals")[0]["proposals"][0]["reason"], "propose_document")


if __name__ == "__main__":
    unittest.main()

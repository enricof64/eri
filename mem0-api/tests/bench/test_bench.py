# SPDX-License-Identifier: AGPL-3.0-only
"""Memory benchmark (SPEC §265). CI-light: HashEmbedder, synthetic corpus, the real routes, no network.

Asserts only what must ALWAYS hold (isolation, supersession correctness, determinism, corpus shape): the quality
numbers are a BASELINE recorded in the design doc, not thresholds, so a retrieval change shows up as a diff of the
report rather than as a red CI.

Full mode (a local embedding endpoint, bge-m3 behind the `jarvis-embed` alias), sequential and capped at 300 calls:

    BENCH_EMBED_BASE=http://litellm:8083/v1 BENCH_EMBED_KEY=... BENCH_SLOTS_URL=http://llama-swap:9292/slots \\
    BENCH_OUT=/tmp/bench-full.json python -m pytest tests/bench -q -s -k full

BENCH_OUT writes the JSON report in either mode.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone

import pytest

from conftest import FAKE_DB, patch_server, srv

from . import corpus as C
from . import harness as H
from .embed import HashEmbedder, HttpEmbedder

MAX_EMBED_CALLS = 300


def _bench(client, monkeypatch, embedder):
    now = datetime.now(timezone.utc)
    mem = H.BenchMemory(embedder, now)
    patch_server(monkeypatch, "memory", mem)
    FAKE_DB.handler = H.make_handler(mem)
    corpus = C.build()
    ids = H.load(client, corpus, mem)
    rep = H.run(client, corpus, mem, ids)
    out = os.environ.get("BENCH_OUT")
    if out:
        with open(out, "w") as f:
            json.dump(rep, f, indent=1, sort_keys=True)
    return rep, mem, corpus


def test_corpus_shape_and_determinism():
    a, b = C.build(), C.build()
    assert [m.text for m in a.memories] == [m.text for m in b.memories]
    assert [q.text for q in a.questions] == [q.text for q in b.questions]
    assert a.n_unique_texts == len(a.memories) == 216           # no accidental duplicate text
    assert 55 <= len(a.questions) <= 70
    # the full-mode embedding budget: every memory + every question once, plus a small noise probe
    assert len(a.memories) + len(a.questions) + 18 <= MAX_EMBED_CALLS
    kinds = {q.kind for q in a.questions}
    assert kinds == {"current", "paraphrase", "history", "contradiction", "duplicate", "provenance", "restated", "isolation"}
    keys = [m.key for m in a.memories]
    assert len(keys) == len(set(keys))
    for q in a.questions:
        for k in q.relevant + q.stale + q.worse:
            assert k in keys, (q.qid, k)
    # both people appear and every fact key has three values
    assert {m.user for m in a.memories} == {"alice", "bob", "family"}
    assert all(sum(1 for m in a.memories if m.fact_key == fk and m.user == u) == 3
               for u in ("alice", "bob") for fk in {m.fact_key for m in a.memories if m.fact_key})


def test_offline_bench_is_deterministic(client, monkeypatch):
    r1, _, _ = _bench(client, monkeypatch, HashEmbedder())
    r2, _, _ = _bench(client, monkeypatch, HashEmbedder())
    assert r1 == r2
    print("\n" + H.fmt(r1))


def test_no_cross_person_leak(client, monkeypatch):
    rep, _, _ = _bench(client, monkeypatch, HashEmbedder())
    assert rep["cross_person_leak_results"] == 0, rep["leaking_questions"]
    assert rep["by_kind"]["isolation"]["cross_denied"] == 1.0


def test_fact_key_supersession_is_correct(client, monkeypatch):
    rep, mem, _ = _bench(client, monkeypatch, HashEmbedder())
    s = rep["supersession"]
    assert s["wrong"] == [] and s["correct"] == s["keys"] == 16
    # 16 keys x 3 values -> 32 retired, and one trail entry written per retiring write
    assert s["superseded_rows"] == 32
    assert s["trail_entries_written"] >= 16
    # a late-arriving OLD value is retired at once and never displaces the newest one
    live_employer = [m["memory"] for m in mem.store.values()
                     if m["user_id"] == "alice" and m["metadata"].get("fact_key") == "employer"
                     and "superseded" not in (m["metadata"].get("tags") or [])]
    assert live_employer == ["Alice works at Brightmill."]


def test_search_never_returns_retired_or_trail_rows(client, monkeypatch):
    rep, mem, corpus = _bench(client, monkeypatch, HashEmbedder())
    for q in corpus.questions[:20]:
        for m in H.search(client, q.user, q.text, limit=10):
            tags = set((m.get("metadata") or {}).get("tags") or [])
            assert not tags & {"superseded", "archived", "supersession"}


@pytest.mark.skipif(not os.environ.get("BENCH_EMBED_BASE"), reason="full mode needs BENCH_EMBED_BASE")
def test_full_mode_bge(client, monkeypatch):
    emb = HttpEmbedder(os.environ["BENCH_EMBED_BASE"], os.environ.get("BENCH_EMBED_KEY", ""),
                       os.environ.get("BENCH_EMBED_MODEL", "jarvis-embed"), cap=MAX_EMBED_CALLS,
                       cache_path=os.environ.get("BENCH_EMBED_CACHE", ""),
                       slots_url=os.environ.get("BENCH_SLOTS_URL", ""))
    rep, _, _ = _bench(client, monkeypatch, emb)
    emb.flush()
    print("\n" + H.fmt(rep) + f"\nembedding calls: {emb.calls} (cap {MAX_EMBED_CALLS}), waited {emb.waited_s:.0f}s")
    assert rep["cross_person_leak_results"] == 0
    assert rep["supersession"]["wrong"] == []

#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Freezes how mem0ai 2.2.1 answers the three memory READS (get, get_all, search) on given rows.

eri-brain-api serves those reads with its own SQL (brain_api/memory_sql.py) and must answer the
same: this script runs mem0's real `Memory.get/get_all/search` over a fake vector store that returns
the synthetic rows below, and writes what mem0 returned to mem0-2.2.1.jsonl. It needs mem0ai
installed (run it in the eri-brain-api image, no network):

    docker run --rm --network none -e MEM0_TELEMETRY=False -v "$PWD/shared/memory-golden:/g" \\
        --entrypoint python <eri-brain-api image> /g/gen_from_mem0.py > shared/memory-golden/mem0-2.2.1.jsonl

The file is the oracle; the unit tests replay it without mem0. All data is synthetic.
"""
import json
import os
import sys

os.environ.setdefault("MEM0_TELEMETRY", "False")
import mem0  # noqa: E402
from mem0.memory.main import Memory  # noqa: E402
from mem0.vector_stores.pgvector import OutputData  # noqa: E402


def P(data, user="alice", **extra):
    p = {"data": data, "hash": "h-" + (data or "none")[:8], "created_at": "2026-11-01T10:00:00.000000-08:00",
         "updated_at": None, "user_id": user, "text_lemmatized": (data or "").lower()}
    p.update(extra)
    return p


ROWS = {
    "m1": P("Alice lives in Lyon", tags=["home"], category="personal"),
    "m2": P("Alice likes green tea", agent_id="helper", run_id="r1", role="user", actor_id="a",
            attributed_to="alice", fact_key="drink"),
    "m3": P("Old expired fact", expiration_date="2020-01-01"),
    "m4": P("Future expiry fact", expiration_date="2999-12-31", updated_at="2026-11-02T10:00:00"),
    "m5": P("", note="empty data is skipped by search"),
    "m6": P("Bare memory without extras"),
}


class FakeStore:
    def __init__(self, sem, kw, listing):
        self.sem, self.kw, self.listing = sem, kw, listing

    def search(self, query, vectors, top_k=5, filters=None):
        return [OutputData(id=i, score=s, payload=ROWS[i]) for i, s in self.sem][:top_k]

    def keyword_search(self, query, top_k=5, filters=None):
        if self.kw is None:
            return None
        return [OutputData(id=i, score=s, payload=ROWS[i]) for i, s in self.kw][:top_k]

    def list(self, filters=None, top_k=100):
        return [[OutputData(id=i, score=None, payload=ROWS[i]) for i in self.listing][:top_k]]

    def get(self, vector_id):
        return OutputData(id=vector_id, score=None, payload=ROWS[vector_id]) if vector_id in ROWS else None


class FakeEmbedder:
    def embed(self, text, action=None):
        return [0.0] * 4

    def embed_batch(self, texts, action=None):
        return [[0.0] * 4 for _ in texts]


def memory_with(store):
    m = Memory.__new__(Memory)
    m.vector_store = store
    m.embedding_model = FakeEmbedder()
    m.reranker = None
    m.api_version = "v1.1"
    m.config = type("C", (), {"vector_store": None, "llm": type("L", (), {"config": {}})()})()
    return m


def emit(case):
    print(json.dumps(case, sort_keys=True, ensure_ascii=False))


SEARCHES = [
    ("semantic_only", [("m1", 0.82), ("m2", 0.55), ("m6", 0.31)], None, "where does alice live", {}),
    ("keyword_hits_halve_every_score", [("m1", 0.82), ("m2", 0.55), ("m6", 0.31)], [("m1", 0.6)], "lyon", {}),
    ("keyword_empty_list", [("m1", 0.82)], [], "lyon", {}),
    ("threshold_drops_low", [("m1", 0.82), ("m2", 0.09), ("m6", 0.1)], None, "tea", {}),
    ("expired_and_empty_skipped", [("m3", 0.9), ("m4", 0.8), ("m5", 0.7), ("m1", 0.6)], None, "fact", {}),
    ("keyword_only_row_not_a_candidate", [("m1", 0.5)], [("m2", 3.0), ("m1", 0.0)], "tea", {}),
    ("long_query_bm25_params", [("m1", 0.7), ("m2", 0.6)], [("m2", 7.5), ("m1", 12.0)],
     "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen", {}),
    ("top_k_5", [(i, 0.9 - n / 10) for n, i in enumerate(["m1", "m2", "m4", "m6"])], None, "q", {"top_k": 2}),
    ("limit_kwarg_is_ignored", [(f"m{n}", 0.9) for n in (1, 2, 4, 6)] * 6, None, "q", {"limit": 2}),
    ("explicit_threshold", [("m1", 0.82), ("m2", 0.55)], None, "q", {"threshold": 0.6}),
]

for name, sem, kw, query, extra in SEARCHES:
    m = memory_with(FakeStore(sem, kw, []))
    try:
        out = m.search(query, filters={"user_id": " alice "}, **extra)
        emit({"fn": "search", "name": name, "semantic": sem, "keyword": kw, "query": query, "kwargs": extra,
              "out": out})
    except Exception as e:  # noqa: BLE001
        emit({"fn": "search", "name": name, "semantic": sem, "keyword": kw, "query": query, "kwargs": extra,
              "error": type(e).__name__})

for name, listing, extra in [("all_rows", ["m1", "m2", "m3", "m4", "m5", "m6"], {}),
                             ("top_k_2_skips_expired", ["m3", "m1", "m2", "m4"], {"top_k": 2}),
                             ("show_expired", ["m3", "m1"], {"show_expired": True})]:
    m = memory_with(FakeStore([], None, listing))
    emit({"fn": "get_all", "name": name, "listing": listing, "kwargs": extra,
          "out": m.get_all(filters={"user_id": "alice"}, **extra)})

for mid in ("m1", "m2", "m3", "m6", "missing"):
    m = memory_with(FakeStore([], None, []))
    emit({"fn": "get", "id": mid, "out": m.get(mid)})

for name, call in [("no_entity", lambda m: m.search("q", filters={"category": "x"})),
                   ("blank_query", lambda m: m.search("   ", filters={"user_id": "alice"})),
                   ("top_level_user_id", lambda m: m.search("q", user_id="alice")),
                   ("user_id_with_space", lambda m: m.get_all(filters={"user_id": "al ice"}))]:
    try:
        call(memory_with(FakeStore([], None, [])))
        emit({"fn": "error", "name": name, "error": None})
    except Exception as e:  # noqa: BLE001
        emit({"fn": "error", "name": name, "error": type(e).__name__})

# ── writes: the payload mem0 stores (clock frozen, ids replaced) ────────────────────────────────
import datetime as _dt  # noqa: E402
import mem0.memory.main as _mm  # noqa: E402


class _FixedDT(_dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return _dt.datetime(2026, 12, 19, 12, 0, 0, tzinfo=tz)


_mm.datetime = _FixedDT


class WriteStore(FakeStore):
    def __init__(self, existing=None):
        super().__init__([], None, [])
        self.rows, self.ops = dict(existing or {}), []

    def insert(self, vectors, payloads=None, ids=None):
        for i, p in zip(ids, payloads):
            self.rows[i] = p
            self.ops.append(("insert", p))

    def update(self, vector_id, vector=None, payload=None):
        if payload is not None:
            self.rows[vector_id] = payload
        self.ops.append(("update", payload, vector is not None))

    def delete(self, vector_id):
        self.rows.pop(vector_id, None)
        self.ops.append(("delete", vector_id))

    def get(self, vector_id):
        return OutputData(id=vector_id, score=None, payload=self.rows[vector_id]) if vector_id in self.rows else None


class _NoHistory:
    def add_history(self, *a, **k):
        pass


def writer(existing=None):
    m = memory_with(WriteStore(existing))
    m.db = _NoHistory()
    m._remove_memory_from_entity_store = lambda *a, **k: None
    m._link_entities_for_memory = lambda *a, **k: None
    return m


ADDS = [
    ("journal", [{"role": "user", "content": "[2026-12-01] went to the market"}], {"user_id": "alice"},
     {"type": "journal", "date": "2026-12-01", "tags": ["diary"], "source_ui": "app"}),
    ("identity_keys_in_metadata_dropped", [{"role": "user", "content": "fact"}], {"user_id": "alice"},
     {"user_id": "bob", "agent_id": "x", "actor_id": "y", "project": "atlas"}),
    ("named_and_system", [{"role": "system", "content": "ignored"}, {"role": "assistant", "content": "a", "name": "eri"},
                          {"role": "user", "content": "b"}], {"user_id": "alice", "agent_id": "helper"}, None),
    ("created_at_given", [{"role": "user", "content": "c"}], {"user_id": "alice"}, {"created_at": "2026-01-01T00:00:00"}),
    ("expiration", [{"role": "user", "content": "d"}], {"user_id": "alice", "expiration_date": "2027-01-31"}, {}),
]
for name, msgs, ids, meta in ADDS:
    m = writer()
    out = m.add(msgs, metadata=meta, infer=False, **ids)
    emit({"fn": "write_add", "name": name, "messages": msgs, "ids": ids, "metadata": meta,
          "out": {"results": [dict(r, id="<id>") for r in out["results"]]},
          "payloads": [op[1] for op in m.vector_store.ops]})

OLD = {"u1": P("Alice lives in Lyon", tags=["home"], role="user", agent_id="helper")}
UPDATES = [
    ("text", {"text": "Alice lives in Paris"}),
    ("data_alias", {"data": "Alice lives in Nice"}),
    ("metadata_only", {"metadata": {"tags": ["home", "moved"], "user_id": "bob", "project": "atlas"}}),
    ("text_and_metadata", {"text": "x", "metadata": {"trust": "untrusted"}}),
    ("expiration_only", {"expiration_date": "2027-02-01"}),
]
for name, kw in UPDATES:
    m = writer(json.loads(json.dumps(OLD)))
    out = m.update("u1", **kw)
    emit({"fn": "write_update", "name": name, "old": OLD["u1"], "kwargs": kw, "out": out,
          "payload": m.vector_store.rows["u1"], "reembedded": m.vector_store.ops[0][2]})

emit({"fn": "rows", "rows": ROWS, "mem0": getattr(mem0, "__version__", "")})
print("ok", file=sys.stderr)

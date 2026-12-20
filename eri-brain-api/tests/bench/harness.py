# SPDX-License-Identifier: MPL-2.0
"""The memory benchmark harness (SPEC §265): the REAL eri-brain-api routes over an in-memory store.

What is real: `POST /v1/memories/` (fact_key supersession incl. the winner rule `brain_core.facts.vincitore`, the
journal trail), `POST /v1/memories/search/` (filters out superseded/archived/trail rows, recency boost, provenance
weight), the auth and isolation layers (`server.py` imported by conftest).
What is replaced: mem0 (`BenchMemory`: cosine over the embedder's vectors) and Postgres (`bench_handler`, which answers
EXACTLY the two statements `_supersede_by_fact_key` issues, over the same in-memory rows). No database, no LLM, no network
in the offline mode. Journal trail rows are written (and counted) but are not candidates of the search, like the tag filter
makes them in production.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from conftest import CALLERS, FAKE_DB, FakeMemory

from . import corpus as C
from .embed import cosine

K = 5


class BenchMemory(FakeMemory):
    def __init__(self, embedder, now: datetime):
        super().__init__()
        self.embedder = embedder
        self.now = now
        self.vecs: Dict[str, List[float]] = {}
        self.seq = 0

    def add(self, messages, user_id=None, metadata=None, infer=True):
        self.calls.append(("add", user_id))
        meta = dict(metadata or {})
        days = int(meta.pop("bench_days_ago", 0))
        self.seq += 1
        mid = f"b{self.seq:04d}"
        text = messages[0]["content"]
        ts = (self.now - timedelta(days=days)).isoformat()
        self.store[mid] = {"id": mid, "memory": text, "user_id": user_id, "metadata": meta,
                           "created_at": ts, "updated_at": ts}
        if meta.get("type") != "journal":
            self.vecs[mid] = self.embedder.embed(text)
        return {"results": [{"id": mid, "memory": text, "event": "ADD"}]}

    def search(self, query, *, top_k=20, filters=None, **kwargs):
        uid = (filters or {}).get("user_id")
        self.calls.append(("search", uid))
        q = self.embedder.embed(query)
        rows = [(cosine(q, self.vecs[mid]), m) for mid, m in self.store.items()
                if m["user_id"] == uid and mid in self.vecs]
        rows.sort(key=lambda r: (-r[0], r[1]["id"]))
        return {"results": [dict(m, score=round(s, 6)) for s, m in rows[:top_k]]}


def make_handler(mem: BenchMemory):
    """Answer the two statements of memories._supersede_by_fact_key over `mem.store`."""
    def handler(sql, params):
        s = " ".join(sql.split())
        if s.startswith("SELECT id, payload->>'data', payload->>'valid_from', payload->>'created_at'") \
                and "payload->>'fact_key' = %s" in s:
            uid, fk = params
            out = []
            for mid, m in mem.store.items():
                meta = m["metadata"]
                if m["user_id"] != uid or meta.get("fact_key") != fk:
                    continue
                if {"superseded", "archived"} & set(meta.get("tags") or []):
                    continue
                out.append((mid, m["memory"], meta.get("valid_from"), m["created_at"]))
            return out
        if s.startswith("UPDATE mem0_memories SET payload = payload || %s::jsonb || jsonb_build_object('tags'") \
                and "superseded" in s:
            stamp, tags, mid = json.loads(params[0]), json.loads(params[1]), params[2]
            m = mem.store.get(mid)
            if m and "superseded" not in (m["metadata"].get("tags") or []):
                m["metadata"].update(stamp)
                m["metadata"]["tags"] = list(m["metadata"].get("tags") or []) + tags
            return []
        return None
    return handler


def _date(now: datetime, days_ago: int) -> str:
    return (now - timedelta(days=days_ago)).date().isoformat()


def load(client, corpus: C.Corpus, mem: BenchMemory) -> Dict[str, str]:
    """Write the corpus through the real route, in ARRIVAL order. Returns key -> memory id."""
    ids: Dict[str, str] = {}
    for m in sorted(corpus.memories, key=lambda x: x.order):
        meta: Dict[str, Any] = {"valid_from": _date(mem.now, m.days_ago), "bench_days_ago": m.created_days_ago if m.created_days_ago is not None else m.days_ago,
                                "source_ui": "bench"}
        if m.fact_key:
            meta["fact_key"] = m.fact_key
        if m.provenance:
            meta["provenance"] = m.provenance
        if m.distilled:
            meta.update({"distilled": True, "source_doc_id": f"d-{m.key}", "confidence": m.confidence or 0.9})
        body = {"messages": [{"role": "user", "content": m.text}], "user_id": m.user, "infer": False,
                "metadata": meta, "tags": (["archived"] if m.archived else []) + m.tags}
        before = set(mem.store)
        r = client.post("/v1/memories/", json=body, headers=CALLERS["service-all"])
        assert r.status_code == 200, (m.key, r.status_code, r.text[:200])
        new = [i for i in mem.store if i not in before and mem.store[i]["metadata"].get("type") != "journal"]
        assert len(new) == 1, (m.key, new)
        ids[m.key] = new[0]
    return ids


def _caller(user: str) -> Dict[str, str]:
    return CALLERS["oidc-bob"] if user == "bob" else CALLERS["oidc-alice"]


def search(client, user: str, query: str, limit: int = K) -> List[Dict[str, Any]]:
    r = client.post("/v1/memories/search/", json={"query": query, "user_id": user, "limit": limit}, headers=_caller(user))
    assert r.status_code == 200, r.text[:200]
    return r.json()["results"]


def _history(client, user: str, fact_key: str) -> Optional[List[Dict[str, Any]]]:
    """The history endpoint, if this build has one (404/405/422/non-JSON-shape = not available)."""
    r = client.get(f"/v1/memories/history?user_id={user}&fact_key={fact_key}", headers=_caller(user))
    if r.status_code != 200:
        return None
    try:
        e = r.json().get("entries")
    except ValueError:
        return None
    return e if isinstance(e, list) else None


def _mean(xs: List[float]) -> Optional[float]:
    return round(sum(xs) / len(xs), 4) if xs else None


def run(client, corpus: C.Corpus, mem: BenchMemory, ids: Dict[str, str]) -> Dict[str, Any]:
    key_of = {v: k for k, v in ids.items()}
    per: Dict[str, List[Dict[str, Any]]] = {}
    leaks = 0
    leak_detail: List[str] = []
    for q in corpus.questions:
        res = search(client, q.user, q.text)
        got = [key_of.get(m["id"], "?") for m in res]
        users = [m.get("user_id") for m in res]
        rel = set(q.relevant)
        row: Dict[str, Any] = {"qid": q.qid}
        if q.kind == "isolation":
            bad = [u for u in users if u != q.user]
            leaks += len(bad)
            if bad:
                leak_detail.append(q.qid)
            row = {"qid": q.qid, "leak": len(bad)}
            # a MEMBER (bob) asking for the other person's scope directly must be refused; alice is an
            # administrator in the offline registry (policy of test_isolation.py), so her row is not a check
            if q.user == "bob":
                other = q.forbidden_users[0]
                r = client.post("/v1/memories/search/", json={"query": q.text, "user_id": other, "limit": K},
                                headers=_caller(q.user))
                row["cross_denied"] = r.status_code == 403
        elif q.kind == "history":
            h = _history(client, q.user, q.fact_key or "")
            if h is None:
                row.update(answerable=False, correct=False)
            else:
                asof = _date(mem.now, q.as_of_days_ago or 0)
                hit = [e["id"] for e in h
                       if (e.get("valid_from") or "") <= asof and (not e.get("valid_to") or asof < e["valid_to"])]
                row.update(answerable=True, correct=len(hit) == 1 and key_of.get(hit[0]) in rel)
        elif q.kind == "provenance":
            good, bad = q.relevant[0], q.worse[0]
            gi = got.index(good) if good in got else None
            bi = got.index(bad) if bad in got else None
            row.update(doc_above_chat=gi is not None and (bi is None or gi < bi),
                       doc_top1=bool(got) and got[0] == good)
        else:
            ranks = [i for i, k in enumerate(got) if k in rel]
            row["recall"] = len(set(got) & rel) / len(rel)
            row["mrr"] = 1 / (ranks[0] + 1) if ranks else 0.0
            row["precision"] = len(set(got) & rel) / K
            stale = set(q.stale)
            if stale:
                first_rel = ranks[0] if ranks else K
                row["stale_in_topk"] = bool(set(got) & stale)
                row["stale_above_right"] = any(k in stale for k in got[:first_rel])
            if q.kind == "contradiction":
                row["surfaced"] = rel <= set(got)
            if q.kind == "duplicate":
                row["both_returned"] = rel <= set(got)
        per.setdefault(q.kind, []).append(row)

    agg: Dict[str, Dict[str, Any]] = {}
    for kind, rows in per.items():
        a: Dict[str, Any] = {"n": len(rows)}
        for f in ("recall", "mrr", "precision", "stale_in_topk", "stale_above_right", "surfaced", "both_returned",
                  "doc_above_chat", "doc_top1", "answerable", "correct", "cross_denied"):
            vals = [float(r[f]) for r in rows if f in r]
            if vals:
                a[f] = _mean(vals)
        if kind == "isolation":
            a["leak_results"] = sum(r["leak"] for r in rows)
        agg[kind] = a

    # supersession correctness: exactly the expected memory stays live, per (person, fact_key)
    right = 0
    wrong: List[str] = []
    for uk, keep_key in corpus.expected_live.items():
        user, fk = uk.split("/")
        live = [k for k, i in ids.items() if mem.store[i]["user_id"] == user
                and mem.store[i]["metadata"].get("fact_key") == fk
                and "superseded" not in (mem.store[i]["metadata"].get("tags") or [])]
        if live == [keep_key]:
            right += 1
        else:
            wrong.append(uk)
    trail = sum(1 for m in mem.store.values() if m["metadata"].get("type") == "journal")
    ranked = [r for k in ("current", "paraphrase", "restated") for r in per.get(k, [])]
    return {
        "n_memories": len(corpus.memories), "n_questions": len(corpus.questions), "k": K,
        "overall": {"n": len(ranked), "recall_at_5": _mean([r["recall"] for r in ranked]),
                    "mrr": _mean([r["mrr"] for r in ranked]),
                    "precision_at_5": _mean([r["precision"] for r in ranked]),
                    "stale_in_topk_rate": _mean([float(r["stale_in_topk"]) for r in ranked if "stale_in_topk" in r]),
                    "stale_above_right_rate": _mean([float(r["stale_above_right"]) for r in ranked if "stale_above_right" in r])},
        "by_kind": agg,
        "cross_person_leak_results": leaks, "leaking_questions": leak_detail,
        "supersession": {"keys": len(corpus.expected_live), "correct": right, "wrong": wrong,
                         "superseded_rows": sum(1 for m in mem.store.values()
                                                if "superseded" in (m["metadata"].get("tags") or [])
                                                and m["metadata"].get("type") != "journal"),
                         "trail_entries_written": trail},
    }


def fmt(rep: Dict[str, Any]) -> str:
    o = rep["overall"]
    lines = [f"memory bench: {rep['n_memories']} memories, {rep['n_questions']} questions, k={rep['k']}",
             f"overall (current+paraphrase+restated, n={o['n']}): recall@5={o['recall_at_5']} mrr={o['mrr']} "
             f"precision@5={o['precision_at_5']} stale_in_topk={o['stale_in_topk_rate']} "
             f"stale_above_right={o['stale_above_right_rate']}"]
    for k, a in sorted(rep["by_kind"].items()):
        lines.append(f"  {k:14s} " + " ".join(f"{x}={y}" for x, y in a.items()))
    s = rep["supersession"]
    lines.append(f"cross-person leak results: {rep['cross_person_leak_results']}")
    lines.append(f"supersession: {s['correct']}/{s['keys']} keys correct, {s['superseded_rows']} rows retired, "
                 f"{s['trail_entries_written']} trail entries written")
    return "\n".join(lines)

# SPDX-License-Identifier: MPL-2.0
"""Memory READS without mem0 (Phase 0.4 of the data plane): get, get_all, search.

The three reads of `mem0.Memory` (mem0ai 2.2.1, the version in requirements.lock) answered from
`mem0_memories` with our own SQL and our own embedding call, so a process that only reads never
imports mem0 (~88 MiB). Writes (add, update, delete) still go through mem0 (store.memory loads it
on first use).

The answers are mem0's, byte for byte on the parsed JSON: the oracle is
shared/memory-golden/mem0-2.2.1.jsonl, produced by running mem0's own methods on synthetic rows
(gen_from_mem0.py). What mem0 2.2.1 does, without spaCy (not installed in the image):

* get       one row by id; `score: None`; promoted keys at the top level, the rest in `metadata`.
* get_all   `LIMIT max(top_k*4, 60)` rows with NO ORDER BY (heap order), expired rows dropped,
            the first `top_k` kept; no `score` key.
* search    semantic leg: `max(top_k*4, 60)` nearest rows, score = max(0, 1 - cosine distance);
            keyword leg: `ts_rank_cd` on `payload->>'text_lemmatized'` (the query is NOT lemmatised:
            that needs spaCy); a keyword score > 0 becomes a sigmoid whose midpoint and steepness
            depend on the number of query terms; rows under the threshold (0.1) on the semantic
            score are dropped; when ANY keyword hit exists every score is (semantic + keyword) / 2;
            rows with empty `data` and expired rows are dropped; best `top_k` (default 20).
            `limit=` is NOT a mem0 parameter: it is ignored, as mem0 ignores it.

The ranking formula follows mem0ai's `mem0/utils/scoring.py` (Apache-2.0); it is re-implemented
here from its behaviour, pinned by the golden file.

MEMORY_READS=mem0 sends the three reads back to mem0 (rollback switch; the tests of the routes
use it because their memory store is an in-process double).
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
from datetime import date, datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

TABLE = "mem0_memories"
PROMOTED = ("user_id", "agent_id", "run_id", "actor_id", "role", "attributed_to", "expiration_date")
_CORE = {"data", "hash", "created_at", "updated_at", "id", "text_lemmatized", "attributed_to", *PROMOTED}
_ENTITY_KEYS = ("user_id", "agent_id", "run_id")
DEFAULT_TOP_K = 20
DEFAULT_THRESHOLD = 0.1


class NeedsMem0(Exception):
    """A read this module does not implement (operator filters, rerank, explain): mem0 answers it."""


def enabled() -> bool:
    """SQL reads unless MEMORY_READS=mem0 (unset or empty = sql)."""
    return (os.getenv("MEMORY_READS") or "sql").strip().lower() != "mem0"


# ── validation (mem0's, same errors: ValueError) ─────────────────────────────────────────────

def _entity_id(value: Any, name: str) -> Optional[str]:
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        raise ValueError(f"{name} cannot be empty or whitespace-only.")
    if any(c.isspace() for c in s):
        raise ValueError(f"{name} cannot contain whitespace.")
    return s


def _filters(filters: Optional[Dict[str, Any]], kwargs: Dict[str, Any], method: str) -> Dict[str, Any]:
    bad = set(_ENTITY_KEYS) & set(kwargs)
    if bad:
        raise ValueError(f"Top-level entity parameters {bad} are not supported in {method}(). "
                         "Use filters={'user_id': '...'} instead.")
    f = dict(filters) if filters else {}
    for k in _ENTITY_KEYS:
        if k in f:
            f[k] = _entity_id(f[k], k)
    if not any(k in f for k in _ENTITY_KEYS):
        raise ValueError("filters must contain at least one of: user_id, agent_id, run_id. "
                         "Example: filters={'user_id': 'u1'}")
    return f


def _top_k(top_k: Any) -> int:
    if not isinstance(top_k, int) or isinstance(top_k, bool):
        raise ValueError("top_k must be a valid integer")
    if top_k < 0:
        raise ValueError(f"Invalid top_k: {top_k}. Must be a non-negative integer.")
    return top_k


def _threshold(t: Any) -> float:
    if t is None:
        return DEFAULT_THRESHOLD
    if not isinstance(t, (int, float)) or isinstance(t, bool) or not 0 <= t <= 1:
        raise ValueError(f"Invalid threshold: {t}. Must be between 0 and 1 (inclusive).")
    return float(t)


# ── formatting ──────────────────────────────────────────────────────────────────────────────

def _expired(payload: Optional[Dict[str, Any]], today: Optional[date] = None) -> bool:
    exp = (payload or {}).get("expiration_date")
    if not exp:
        return False
    try:
        return date.fromisoformat(str(exp)) < (today or datetime.now(timezone.utc).date())
    except ValueError:
        return False


def format_item(mem_id: Any, payload: Dict[str, Any], *, score: Any = None, with_score: bool = True) -> Dict[str, Any]:
    """The dict mem0 builds from a row (MemoryItem + promoted keys + metadata)."""
    data = payload.get("data", "")
    if not isinstance(data, str):
        raise ValueError("memory must be a string")       # mem0's MemoryItem refuses it the same way
    item: Dict[str, Any] = {"id": str(mem_id), "memory": data, "hash": payload.get("hash"), "metadata": None,
                            "created_at": payload.get("created_at"), "updated_at": payload.get("updated_at")}
    if with_score:
        item["score"] = score
    for k in PROMOTED:
        if k in payload:
            item[k] = payload[k]
    extra = {k: v for k, v in payload.items() if k not in _CORE}
    if extra:
        item["metadata"] = extra
    return item


# ── ranking (mem0/utils/scoring.py behaviour) ────────────────────────────────────────────────

def bm25_params(query: str) -> Tuple[float, float]:
    n = len(query.split()) if query else 1
    if n <= 3:
        return 5.0, 0.7
    if n <= 6:
        return 7.0, 0.6
    if n <= 9:
        return 9.0, 0.5
    if n <= 15:
        return 10.0, 0.5
    return 12.0, 0.5


def rank(query: str, semantic: Sequence[Tuple[Any, float, Dict[str, Any]]],
         keyword: Optional[Sequence[Tuple[Any, float, Dict[str, Any]]]], *, top_k: int, threshold: float,
         show_expired: bool = False, today: Optional[date] = None) -> List[Dict[str, Any]]:
    """Formatted search results from the two legs' rows [(id, score, payload)]."""
    bm25: Dict[str, float] = {}
    if keyword is not None:
        mid, steep = bm25_params(query)
        for mem_id, raw, _p in keyword:
            if raw and raw > 0:
                bm25[str(mem_id)] = 1.0 / (1.0 + math.exp(-steep * (raw - mid)))
    max_possible = 2.0 if bm25 else 1.0
    scored = []
    for mem_id, sem, payload in semantic:
        if not show_expired and _expired(payload, today):
            continue
        s = sem or 0.0
        if s < threshold:
            continue
        scored.append((min((s + bm25.get(str(mem_id), 0.0)) / max_possible, 1.0), str(mem_id), payload or {}))
    scored.sort(key=lambda x: x[0], reverse=True)          # stable: equal scores keep the semantic order
    out = []
    for score, mem_id, payload in scored[:top_k]:
        if not payload.get("data"):
            continue
        out.append(format_item(mem_id, payload, score=score))
    return out


# ── SQL (mem0's statements; psycopg2 adapts the vector list as ARRAY[...] like mem0 does) ─────

def _where(f: Dict[str, Any]) -> Tuple[List[str], List[Any]]:
    """The plain filters the routes pass (equality, lists, '*'); mem0's _build_filter_conditions."""
    conds: List[str] = []
    params: List[Any] = []
    for k, v in f.items():
        if v == "*":
            conds.append("payload ? %s")
            params.append(k)
        elif isinstance(v, dict):
            raise NeedsMem0("operator filters")
        elif isinstance(v, list):
            conds.append("payload->>%s = ANY(%s)")
            params += [k, [str(x) for x in v]]
        else:
            conds.append("payload->>%s = %s")
            params += [k, json.dumps(v) if isinstance(v, bool) else str(v)]
    return conds, params


class _Pool:
    """A few kept connections (mem0's store kept a pool too: a new connection per read costs
    ~6-9 ms). Same contract as eri-rag-api's: rollback on the way back, a broken one is thrown
    away, a full pool opens a plain connection."""

    def __init__(self, factory: Callable, size: int = 4):
        self.factory, self.size = factory, size
        self.idle: List[Any] = []
        self.lock = threading.Lock()

    def get(self):
        with self.lock:
            conn = self.idle.pop() if self.idle else None
        if conn is not None and not conn.closed:
            return conn
        return self.factory()

    def put(self, conn):
        try:
            if conn.closed:
                return
            conn.rollback()
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
            return
        with self.lock:
            if len(self.idle) < self.size:
                self.idle.append(conn)
                return
        conn.close()


_POOL: Dict[str, Optional[_Pool]] = {"pool": None}


def _conn_pool() -> _Pool:
    p = _POOL["pool"]
    if p is None:
        from .store import get_pg_conn
        p = _POOL["pool"] = _Pool(get_pg_conn)
    return p


def _query(sql: str, params: Sequence[Any]) -> List[tuple]:
    pool = _conn_pool()
    conn = pool.get()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()
        pool.put(conn)
        return rows
    except Exception:
        try:
            conn.close()
        except Exception:
            pass
        raise


def _payload(v: Any) -> Dict[str, Any]:
    return v if isinstance(v, dict) else (json.loads(v) if v else {})


# ── embedding (mem0's OpenAI embedder: newlines to spaces, float encoding, the dims rule) ──────

def embed(text: str) -> List[float]:
    import httpx
    from .config import EMBED_API_KEY, EMBED_BASE_URL
    from .store import _EMBED_DIMS, config
    body: Dict[str, Any] = {"input": [text.replace("\n", " ")], "model": config["embedder"]["config"]["model"],
                            "encoding_format": "float"}       # the model mem0's embedder is configured with
    if _EMBED_DIMS.send_dimensions:
        body["dimensions"] = _EMBED_DIMS.target
    last: Optional[Exception] = None
    for attempt in range(3):            # the OpenAI client mem0 used retries twice on connection errors
        try:
            r = httpx.post(EMBED_BASE_URL.rstrip("/") + "/embeddings", json=body, timeout=60.0,
                           headers={"Authorization": f"Bearer {EMBED_API_KEY}"})
            r.raise_for_status()
            return _EMBED_DIMS.fit(r.json()["data"][0]["embedding"])
        except (httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError) as e:
            last = e
            time.sleep(0.5 * (attempt + 1))
    raise last  # type: ignore[misc]


# ── the three reads ─────────────────────────────────────────────────────────────────────────

def get(memory_id: Any) -> Optional[Dict[str, Any]]:
    rows = _query(f"SELECT id, payload FROM {TABLE} WHERE id = %s", (memory_id,))
    if not rows:
        return None
    return format_item(rows[0][0], _payload(rows[0][1]), score=None)


def get_all(*, filters: Optional[Dict[str, Any]] = None, top_k: int = DEFAULT_TOP_K,
            show_expired: bool = False, **kwargs) -> Dict[str, Any]:
    f = _filters(filters, kwargs, "get_all")
    k = _top_k(top_k)
    conds, params = _where(f)
    where = ("WHERE " + " AND ".join(conds)) if conds else ""
    fetch = k if show_expired else max(k * 4, 60)
    rows = _query(f"SELECT id, payload FROM {TABLE} {where} LIMIT %s", (*params, fetch))
    out: List[Dict[str, Any]] = []
    for mem_id, payload in rows:
        p = _payload(payload)
        if not show_expired and _expired(p):
            continue
        out.append(format_item(mem_id, p, with_score=False))
        if len(out) >= k:
            break
    return {"results": out}


def search(query: str, *, top_k: int = DEFAULT_TOP_K, filters: Optional[Dict[str, Any]] = None,
           threshold: float = DEFAULT_THRESHOLD, show_expired: bool = False, **kwargs) -> Dict[str, Any]:
    for unsupported in ("rerank", "explain", "reference_date"):
        if kwargs.get(unsupported):
            raise NeedsMem0(unsupported)
    t = _threshold(threshold)
    k = _top_k(top_k)
    if not isinstance(query, str) or not query.strip():
        raise ValueError("Invalid query: cannot be empty or whitespace-only.")
    q = query.strip()
    f = _filters(filters, {x: v for x, v in kwargs.items() if x not in ("rerank", "explain", "reference_date")},
                 "search")
    conds, params = _where(f)
    vec = embed(q)
    internal = max(k * 4, 60)
    where = ("WHERE " + " AND ".join(conds)) if conds else ""
    sem_rows = _query(f"SELECT id, vector <=> %s::vector AS distance, payload FROM {TABLE} {where} "
                      f"ORDER BY distance LIMIT %s", (vec, *params, internal))
    semantic = [(str(i), max(0.0, 1.0 - float(d)), _payload(p)) for i, d, p in sem_rows]
    try:
        and_where = ("AND " + " AND ".join(conds)) if conds else ""
        kw_rows = _query(
            f"SELECT id, ts_rank_cd(to_tsvector('simple', payload->>'text_lemmatized'), plainto_tsquery('simple', %s)) "
            f"AS score, payload FROM {TABLE} "
            f"WHERE to_tsvector('simple', payload->>'text_lemmatized') @@ plainto_tsquery('simple', %s) {and_where} "
            f"ORDER BY score DESC LIMIT %s", (q, q, *params, internal))
        keyword: Optional[list] = [(str(i), float(s), _payload(p)) for i, s, p in kw_rows]
    except Exception:
        keyword = None          # mem0 treats a failed keyword leg as "no keyword search"
    return {"results": rank(q, semantic, keyword, top_k=k, threshold=t, show_expired=show_expired)}


# ── writes without mem0 (the replacement, step A: docs/dev/mem0-replacement.md) ────────────────
# Behind MEMORY_WRITES=sql (default `mem0`: unchanged). Only the writes that need no LLM:
# add(infer=False), update, delete, delete_all. add(infer=True) (fact extraction) stays on mem0
# until the eri-brain-enrich job takes it over. The payloads are mem0 2.2.1's, field by field
# (shared/memory-golden/mem0-2.2.1.jsonl, the `write` cases): md5 `hash`, UTC ISO `created_at` /
# `updated_at`, `text_lemmatized` = the text (mem0 without spaCy), metadata keys at the top level,
# identity keys only from the parameters. mem0's SQLite change log is not written (nothing in
# ERI reads it; the erase path purges it when mem0 is loaded).

_IDENTITY = ("user_id", "agent_id", "run_id", "actor_id")
DELETE_ALL_BATCH = 1000


def writes_enabled() -> bool:
    """SQL writes unless MEMORY_WRITES=mem0 (unset or empty = sql, since step C of docs/dev/mem0-replacement.md)."""
    return (os.getenv("MEMORY_WRITES") or "sql").strip().lower() != "mem0"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _expiration(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError as exc:
            raise ValueError("expiration_date must be a valid date in YYYY-MM-DD format.") from exc
    raise ValueError("expiration_date must be a date string in YYYY-MM-DD format.")


def new_payload(text: str, base: Dict[str, Any], *, now: Optional[str] = None) -> Dict[str, Any]:
    """mem0's `_create_memory` payload for `text` on top of the processed metadata `base`."""
    import hashlib
    p = json.loads(json.dumps(base))           # deep copy, JSON types only (what lands in the column)
    p["data"] = text
    p["hash"] = hashlib.md5(text.encode()).hexdigest()
    if "created_at" not in p:
        p["created_at"] = now or _now()
    p["updated_at"] = p["created_at"]
    p["text_lemmatized"] = text
    return p


def updated_payload(old: Dict[str, Any], text: Optional[str], metadata: Optional[Dict[str, Any]], *,
                    now: Optional[str] = None) -> Dict[str, Any]:
    """mem0's `_update_memory` payload: identity keys never change, the text keeps its value when None."""
    import hashlib
    data = old.get("data") if text is None else text
    if not isinstance(data, str):
        raise ValueError("Memory does not have text content to update")
    p = json.loads(json.dumps(old))
    if metadata is not None:
        p.update({k: v for k, v in metadata.items() if k not in _IDENTITY})
    p["data"] = data
    p["hash"] = hashlib.md5(data.encode()).hexdigest()
    p["text_lemmatized"] = data
    p["created_at"] = old.get("created_at")
    p["updated_at"] = now or _now()
    return p


def _execute(sql: str, params: Sequence[Any]) -> int:
    pool = _conn_pool()
    conn = pool.get()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            n = cur.rowcount
        conn.commit()
        pool.put(conn)
        return n
    except Exception:
        try:
            conn.close()
        except Exception:
            pass
        raise


def add(messages, *, user_id: Optional[str] = None, agent_id: Optional[str] = None, run_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None, infer: bool = True, expiration_date: Any = None,
        **kwargs) -> Dict[str, Any]:
    """mem0's add(infer=False): one memory per non-system message, embedded and stored as is."""
    import uuid
    if infer or kwargs:
        raise NeedsMem0("infer=True or an option only mem0 implements")
    if isinstance(messages, str):
        messages = [{"role": "user", "content": messages}]
    elif isinstance(messages, dict):
        messages = [messages]
    if not isinstance(messages, list) or any(not isinstance(m, dict) or not isinstance(m.get("content"), (str, type(None)))
                                             for m in messages):
        raise NeedsMem0("messages with images or parts")
    base = {k: v for k, v in (metadata or {}).items() if k not in _IDENTITY}
    ids = {k: _entity_id(v, k) for k, v in (("user_id", user_id), ("agent_id", agent_id), ("run_id", run_id))}
    if not any(ids.values()):
        raise ValueError("At least one of 'user_id', 'agent_id', or 'run_id' must be provided.")
    base.update({k: v for k, v in ids.items() if v})
    exp = _expiration(expiration_date)
    if exp is not None:
        base["expiration_date"] = exp
    out = []
    for m in messages:
        if m.get("role") is None or m.get("content") is None or m["role"] == "system":
            continue
        meta = dict(base, role=m["role"])
        if m.get("name"):
            meta["actor_id"] = m["name"]
        text = m["content"]
        vec = embed(text)
        mem_id = str(uuid.uuid4())
        _execute(f"INSERT INTO {TABLE} (id, vector, payload) VALUES (%s, %s::vector, %s)",
                 (mem_id, vec, json.dumps(new_payload(text, meta))))
        out.append({"id": mem_id, "memory": text, "event": "ADD", "actor_id": m.get("name") or None,
                    "role": m["role"]})
    return {"results": out}


_UNSET = object()


def update(memory_id, text: Optional[str] = None, metadata: Optional[Dict[str, Any]] = None,
           expiration_date: Any = _UNSET, data: Optional[str] = None) -> Dict[str, Any]:
    """mem0's update: a new text is re-embedded (vector and payload in ONE statement here)."""
    if data is not None and text is None:
        text = data
    if text is None and metadata is None and expiration_date is _UNSET:
        raise ValueError("At least one of text, metadata, or expiration_date must be provided.")
    meta = json.loads(json.dumps(metadata)) if metadata is not None else None
    if expiration_date is not _UNSET:
        meta = meta or {}
        meta["expiration_date"] = _expiration(expiration_date)
    rows = _query(f"SELECT id, payload FROM {TABLE} WHERE id = %s", (memory_id,))
    if not rows:
        raise ValueError(f"Memory with id {memory_id} not found. Please provide a valid 'memory_id'")
    new = updated_payload(_payload(rows[0][1]), text, meta)
    vec = embed(new["data"]) if text is not None else None
    if vec is not None:
        _execute(f"UPDATE {TABLE} SET vector = %s::vector, payload = %s WHERE id = %s",
                 (vec, json.dumps(new), memory_id))
    else:
        _execute(f"UPDATE {TABLE} SET payload = %s WHERE id = %s", (json.dumps(new), memory_id))
    return {"message": "Memory updated successfully!"}


def delete(memory_id) -> Dict[str, Any]:
    if not _execute(f"DELETE FROM {TABLE} WHERE id = %s", (memory_id,)):
        raise ValueError(f"Memory with id {memory_id} not found")
    return {"message": "Memory deleted successfully!"}


def delete_all(user_id: Optional[str] = None, agent_id: Optional[str] = None,
               run_id: Optional[str] = None) -> Dict[str, Any]:
    f = {k: v for k, v in (("user_id", _entity_id(user_id, "user_id")), ("agent_id", _entity_id(agent_id, "agent_id")),
                           ("run_id", _entity_id(run_id, "run_id"))) if v}
    if not f:
        raise ValueError("At least one filter is required to delete all memories. If you want to delete all "
                         "memories, use the `reset()` method.")
    conds, params = _where(f)
    _execute(f"DELETE FROM {TABLE} WHERE " + " AND ".join(conds), params)
    return {"message": "Memories deleted successfully!"}

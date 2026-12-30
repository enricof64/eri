# SPDX-License-Identifier: MPL-2.0
"""Semantic knowledge graph: extraction cache, Kuzu, aliases, snapshot and queries (/v1/graph)."""

import asyncio
import hashlib
import httpx
import json
import os
import re
import time
import traceback
from brain_core.auth.deps import require_admin as admin_only, require_scope as require_scope_dep
from brain_core.scopes import labels as _labels
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import Any, Dict, List, Optional
from .safelog import safe_trace
from .config import DEFAULT_USER, SIYUAN_OWNER, SIYUAN_TOKEN, SIYUAN_URL, _siyuan_headers
from .store import get_pg_conn, memory
from . import agent_notes as _agent_notes
from .identity import _lc, default_user, clamp_in_request, merge_scopes, norm_user, registry
from . import graph_extract as _ge
from .llm import _extract_json, assert_private_ok, job_choice, llm_conf
from .models import extract_entities
from . import graph_exclusions as _gx
from . import graph_wiki as _gw
from brain_core import llm_guard
from brain_core.llm_text import completion_text

router = APIRouter()

# SPEC §728: a memory that was superseded or archived is no longer a fact about the
# person: it must not feed the graph (it kept nodes alive after the memory was retired).
_NOT_RETIRED = " AND NOT COALESCE(payload->'tags' ?| array['superseded','archived'], false)"
# SPEC 807 M4: a belief is an inference, never evidence for the graph
_NOT_BELIEF = " AND COALESCE(payload->>'kind', '') <> 'belief'"


@router.get("/v1/graph/")
def get_graph(user_id: str = ""):
    user_id = norm_user(user_id)
    try:
        conn = get_pg_conn()
        cur = conn.cursor()
        cur.execute("SELECT id, payload FROM mem0_memories WHERE payload->>'user_id' = %s"
                    + _NOT_RETIRED + _agent_notes.sql_not_note(), (norm_user(user_id),))
        rows = cur.fetchall()
        cur.close(); conn.close()

        nodes: Dict[str, dict] = {}
        links = []

        for row_id, payload in rows:
            if isinstance(payload, str):
                payload = json.loads(payload)
            text = payload.get("data") or payload.get("text") or ""
            source = payload.get("metadata", {}).get("source", "manual") if isinstance(payload.get("metadata"), dict) else "manual"
            entities = extract_entities(text)

            # Aggiungi nodi
            for ent in entities:
                if ent not in nodes:
                    nodes[ent] = {"id": ent, "label": ent, "type": "Entity", "source": source, "count": 0}
                nodes[ent]["count"] += 1

            # Links entities that co-occur in the same memory
            for i, e1 in enumerate(entities):
                for e2 in entities[i+1:]:
                    links.append({"source": e1, "target": e2, "label": "co-occurs", "memory": str(row_id)[:8]})

        # Dedup links
        seen = set()
        unique_links = []
        for l in links:
            key = tuple(sorted([l["source"], l["target"]]))
            if key not in seen:
                seen.add(key)
                unique_links.append(l)

        return {"nodes": list(nodes.values()), "links": unique_links}
    except Exception as e:
        return {"nodes": [], "links": [], "error": str(e)}
# One graph per person. It used to be a single shared one: and since _kuzu_load()
# starts with DETACH DELETE of all nodes, rebuilding someone's graph
# deleted everyone else's — the database only held the last
# rebuilt user. The JSON snapshots were already per user: it was the
# materialization that had collapsed, not the intention.
# Each graph contains its owner's memories plus those of the shared
# scopes they belong to (merge_scopes), which is the link via 'family'.
KUZU_BASE  = "/data/kuzu/graphs"
KUZU_DIR   = "/data/kuzu/graph"          # percorso storico, migrato ad avvio
SNAP_DIR   = "/data/kuzu/snapshots"
# node types the dashboard has colours for; anything else collapses to 'Entity'
GRAPH_TYPES = {"Person","Organization","Place","Project","Technology","Product","Event"}

# The prompt, its closed relation vocabulary and the validation of the answer live in graph_extract.py
# (SPEC 827); `GRAPH_PROMPT_VERSION=g1` is the rollback to the original prompt and parser.
_GRAPH_SYS = _ge.SYSTEM_G1


def _owner_label(uid: str) -> str:
    """Display name of the author of a note for the prompt: the person's id, title-cased; a shared scope has none."""
    u = (uid or "").strip()
    return "" if not u or u.lower() in ("family", "shared", "household") else u.title()


def _llm_extract_graph(text: str, owner: str = "") -> dict:
    """One LLM call → {'entities':[...], 'relations':[...]}; an empty graph when the call failed."""
    return _llm_extract_graph_or_none(text, owner) or {"entities": [], "relations": []}


def _llm_extract_graph_or_none(text: str, owner: str = "") -> Optional[dict]:
    """The same, but None when the call FAILED (so a caller can tell «nothing to keep» from «the model was down» and
    never overwrite a good cached row with an empty one). Handles reasoning models where 'content' may be null
    (falls back to reasoning_content)."""
    LLM_BASE, LLM_KEY, LLM_MODEL_ = llm_conf()
    if not LLM_BASE or not text.strip():
        return {"entities": [], "relations": []}
    choice = job_choice("graph_refresh")              # the owner's model/thinking for this job, if any (SPEC 840)
    LLM_MODEL_ = choice.model or LLM_MODEL_
    try:
        assert_private_ok(LLM_MODEL_, choice)         # memories are private data (SPEC 826.7)
    except PermissionError as e:
        print(f"graph extract skipped: {e}")
        return None
    version = _ge.active_version()
    system = _GRAPH_SYS if version == _ge.LEGACY_VERSION else _ge.system_prompt(owner)
    try:
        r = httpx.post(f"{LLM_BASE}/chat/completions",
            headers={"Authorization": f"Bearer {LLM_KEY}"},
            json=choice.body({"model": LLM_MODEL_, "temperature": 0, "max_tokens": 2000,
                  # disable Qwen "thinking": extraction needs no reasoning and it
                  # cut per-call latency from ~46s to a few seconds.
                  "metadata": llm_guard.service_tag("graph"), "chat_template_kwargs": {"enable_thinking": False},
                  "messages": [{"role": "system", "content": system},
                               {"role": "user", "content": _ge.user_message(text, version)}]}),
            timeout=300 if choice.max_tokens_floor else 90)
        r.raise_for_status()
        msg = r.json()["choices"][0]["message"]
        data = _extract_json(completion_text(msg))
    except Exception as e:
        print(f"graph extract failed: {type(e).__name__}: {e}")
        return None
    return _ge.parse(data, version)

def _ensure_graph_cache():
    conn = get_pg_conn()
    with conn, conn.cursor() as cur:
        cur.execute("""CREATE TABLE IF NOT EXISTS mem_graph_cache (
            memory_id TEXT PRIMARY KEY, user_id TEXT, content_hash TEXT,
            entities JSONB, relations JSONB, updated_at TIMESTAMPTZ DEFAULT now())""")
        # Prompt version that produced the row (SPEC 827); NULL = g1, the original prompt. Migration 0027 adds it too;
        # this keeps a database that has not run it yet working. It is NEVER part of the hit test.
        cur.execute("ALTER TABLE mem_graph_cache ADD COLUMN IF NOT EXISTS prompt_version TEXT")
        # SiYuan wiki docs as a second extraction source (Part 1: wiki-in-graph).
        # Same shape as mem_graph_cache; keyed by SiYuan doc id, plus title/hpath
        # so the Document node keeps a human name + a link back to the note.
        cur.execute("""CREATE TABLE IF NOT EXISTS doc_graph_cache (
            doc_id TEXT PRIMARY KEY, user_id TEXT, title TEXT, hpath TEXT,
            content_hash TEXT, entities JSONB, relations JSONB,
            updated_at TIMESTAMPTZ DEFAULT now())""")
        cur.execute("ALTER TABLE doc_graph_cache ADD COLUMN IF NOT EXISTS prompt_version TEXT")
        # Node-level "last evidence" tracking for pruning/decay (Part 2). Records
        # when each canonical node was last seen in an extraction so singletons
        # mentioned once and never again can be soft-excluded from the snapshot
        # after N days without deleting them from Kuzu.
        # Reference material kept out of the graph (SPEC 808 G1): additive table, read at snapshot time.
        cur.execute(_gx.CREATE_SQL)
        cur.execute("""CREATE TABLE IF NOT EXISTS graph_node_seen (
            name TEXT PRIMARY KEY, user_id TEXT,
            first_seen TIMESTAMPTZ DEFAULT now(),
            last_seen TIMESTAMPTZ DEFAULT now())""")
    conn.close()

# ── Pruning / decay tuning (Part 2) ──────────────────────────────────────────
# Singleton nodes (cnt<=1) untouched for longer than this are soft-hidden from
# the snapshot (still queryable in Kuzu / via /v1/graph/related). Relation weights
# decay on a half-life so old, never-reinforced links fade in ranking.
GRAPH_PRUNE_DAYS = int(os.getenv("GRAPH_PRUNE_DAYS", "45"))
GRAPH_DECAY_HALFLIFE_DAYS = float(os.getenv("GRAPH_DECAY_HALFLIFE_DAYS", "120"))

# SiYuan document listing/text for wiki-in-graph. Uses the SQL query API (fast,
# no per-block round trips): the doc block carries the title, its descendant
# text blocks carry the body.
def _siyuan_sql(stmt: str) -> list:
    if not SIYUAN_TOKEN:
        return []
    try:
        r = httpx.post(f"{SIYUAN_URL}/api/query/sql",
                       json={"stmt": stmt}, headers=_siyuan_headers(), timeout=30)
        r.raise_for_status()
        return r.json().get("data") or []
    except Exception as e:
        print(f"siyuan sql failed: {type(e).__name__}: {e}")
        return []

def _siyuan_doc_attrs(doc_ids: List[str]) -> Dict[str, Dict[str, str]]:
    """{doc_id: {custom attribute: value}} for the attributes SPEC 808 reads. Best-effort: {} on failure
    (then no page flag is seen; the collection, importer and source rules still apply)."""
    out: Dict[str, Dict[str, str]] = {}
    ids = [i for i in doc_ids if re.fullmatch(r"[0-9A-Za-z-]{6,40}", i or "")]
    names = ",".join(f"'{n}'" for n in _gx.ATTR_NAMES)
    for i in range(0, len(ids), 200):
        chunk = ",".join(f"'{d}'" for d in ids[i:i + 200])
        for r in _siyuan_sql(f"SELECT block_id, name, value FROM attributes WHERE name IN ({names}) "
                             f"AND block_id IN ({chunk})"):
            out.setdefault(r.get("block_id"), {})[(r.get("name") or "").lower()] = r.get("value") or ""
    return out

def _siyuan_docs_for_graph(limit: int = 300, excluded_out: Optional[list] = None, scan: int = 3600) -> list:
    """List SiYuan documents with a concatenated text body for extraction.
    Returns [{doc_id, title, hpath, text}]. Best-effort; empty on any failure.

    Reference material (SPEC 808, `graph_exclusions.decide`) is dropped BEFORE any body is read, so its text never
    reaches entity extraction and it cannot crowd real notes out of `limit`; its metadata (no text) is appended to
    `excluded_out` when given: [{doc_id, title, box, hpath, reason}]. `scan` is how many pages are looked at to decide
    (the size of an import is counted over them); `limit` only caps the bodies that are read."""
    docs = _siyuan_sql(
        "SELECT id, content, hpath, box FROM blocks WHERE type='d' "
        f"ORDER BY updated DESC LIMIT {int(max(scan, limit, 1))}")
    metas = [{"doc_id": d.get("id"), "box": d.get("box") or "", "hpath": d.get("hpath") or ""}
             for d in docs if d.get("id")]
    counts = _gx.root_counts(metas)
    try:
        conn = get_pg_conn()
        try:
            with conn.cursor() as cur:
                exclusions = _gx.load(cur)
        finally:
            conn.close()
    except Exception as e:
        print(f"graph exclusions unreadable, only flags and heuristics apply: {type(e).__name__}: {e}")
        exclusions = set()
    attrs = _siyuan_doc_attrs([m["doc_id"] for m in metas])
    sources = _gx.excluded_sources()
    out = []
    for d in docs:
        did = d.get("id")
        if not did:
            continue
        title = (d.get("content") or "").strip() or (d.get("hpath") or "").strip("/")
        meta = {"doc_id": did, "box": d.get("box") or "", "hpath": d.get("hpath") or ""}
        why = _gx.decide(meta, attrs.get(did) or {}, exclusions, counts, sources)
        if why:
            if excluded_out is not None:
                excluded_out.append({**meta, "title": title, "reason": why})
            continue
        if len(out) >= limit:
            continue
        # pull descendant text-bearing blocks in one query per doc
        blocks = _siyuan_sql(
            "SELECT content FROM blocks WHERE root_id='" + did.replace("'", "") + "' "
            "AND type IN ('p','h','l','i','t','q','c') LIMIT 60")
        body = " ".join((b.get("content") or "").strip() for b in blocks if b.get("content"))
        text = (title + ". " + body).strip()
        out.append({"doc_id": did, "title": title, "box": d.get("box") or "",
                    "hpath": d.get("hpath") or "", "text": text})
    return out

_NB_OWNERS: Dict[str, Any] = {"exp": 0.0, "map": {}}

def _siyuan_notebook_owner_map() -> Dict[str, str]:
    """{notebook_id: owner} from siyuan_notebook_owners, 60 s cache.

    Raises if the table cannot be read: whoever uses it to FILTER must fail
    closed. With an empty map every notebook would fall back to SIYUAN_OWNER and a
    notebook mapped to another user would appear to the primary owner."""
    if time.time() < _NB_OWNERS["exp"]:
        return _NB_OWNERS["map"]
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT notebook_id, owner_id FROM siyuan_notebook_owners")
            m = {r[0]: (r[1] or "").strip().lower() for r in cur.fetchall()}
    finally:
        conn.close()
    _NB_OWNERS.update({"exp": time.time() + 60, "map": m})
    return m

def _siyuan_doc_owners(doc_ids: List[str], readable: List[str]) -> Dict[str, str]:
    """{doc_id: owner} for the SiYuan documents readable by `readable`.

    An id that SiYuan does not know (or an error) does not appear: whoever filters with
    this dictionary excludes what it cannot attribute."""
    ids = sorted({d for d in doc_ids if d and re.fullmatch(r"[0-9A-Za-z-]{6,40}", d)})
    if not ids:
        return {}
    try:
        nb_map = _siyuan_notebook_owner_map()
    except Exception as e:
        print(f"siyuan owner map unavailable: {type(e).__name__}: {e}")
        return {}
    rows = _siyuan_sql("SELECT id, box FROM blocks WHERE id IN ("
                       + ",".join(f"'{i}'" for i in ids) + ")")
    out = {}
    for r in rows:
        owner = _labels.visible_notebook(r.get("box") or "", readable, nb_map, SIYUAN_OWNER)
        if owner:
            out[r.get("id")] = owner
    return out

_kuzu_conns: Dict[str, Any] = {}
def _kuzu(user_id: str = ""):
    """Lazy per-user Kuzu connection; best-effort (never fatal).
    `user_id` must already be authorised by the caller (routes: norm_user)."""
    user = _lc(user_id) or default_user()
    if user in _kuzu_conns: return _kuzu_conns[user]
    try:
        import kuzu, pathlib, shutil
        pathlib.Path(KUZU_BASE).mkdir(parents=True, exist_ok=True)
        path = f"{KUZU_BASE}/{user}"
        # Migration from the single graph: it in fact contained only the user
        # rebuilt last, so it becomes the primary user's graph.
        if not os.path.exists(path) and os.path.exists(KUZU_DIR) \
           and user == registry()["primary"]:
            try:
                shutil.move(KUZU_DIR, path)
                for suffix in (".wal", ".lock"):
                    if os.path.exists(KUZU_DIR + suffix):
                        os.remove(KUZU_DIR + suffix)
                print(f"kuzu: grafo storico migrato a {path}")
            except Exception as e:
                print(f"kuzu: migrazione non riuscita ({e}), parto da vuoto")
        db = kuzu.Database(path)
        c = kuzu.Connection(db)
        c.execute("CREATE NODE TABLE IF NOT EXISTS Entity(name STRING, type STRING, user_id STRING, cnt INT64, PRIMARY KEY(name))")
        c.execute("CREATE REL TABLE IF NOT EXISTS RELATES(FROM Entity TO Entity, relation STRING, weight INT64)")
        # wiki-in-graph: Document nodes carry a link back to the SiYuan note.
        # ADD is idempotent-ish; ignore "already exists" on pre-existing DBs.
        for col in ("doc_id STRING", "hpath STRING"):
            try: c.execute(f"ALTER TABLE Entity ADD {col}")
            except Exception: pass
        _kuzu_conns[user] = c
    except Exception as e:
        print(f"kuzu unavailable for '{user}': {type(e).__name__}: {e}")
        _kuzu_conns[user] = None
    return _kuzu_conns[user]

def _kuzu_load(nodes: list, links: list, user_id: str = ""):
    c = _kuzu(user_id)
    if not c: return
    try:
        c.execute("MATCH (n:Entity) DETACH DELETE n")
        for n in nodes:
            c.execute("CREATE (:Entity {name:$n, type:$t, user_id:$u, cnt:$c, doc_id:$d, hpath:$h})",
                      {"n": n["id"], "t": n["type"], "u": n.get("user_id", DEFAULT_USER),
                       "c": int(n.get("count",1)),
                       "d": n.get("doc_id",""), "h": n.get("hpath","")})
        for l in links:
            c.execute("""MATCH (a:Entity {name:$s}),(b:Entity {name:$t})
                         CREATE (a)-[:RELATES {relation:$r, weight:$w}]->(b)""",
                      {"s": l["source"], "t": l["target"], "r": l.get("label","related"), "w": int(l.get("weight",1))})
    except Exception as e:
        print(f"kuzu load skipped: {type(e).__name__}: {e}")

# ── Entity aliasing (graph dedup: "Maria" ≡ "Maria Rossi") ──────────────
_alias_ready = False

def _ensure_graph_alias():
    global _alias_ready
    if _alias_ready: return
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("CREATE TABLE IF NOT EXISTS graph_alias ("
                        "alias TEXT PRIMARY KEY, canonical TEXT NOT NULL, "
                        "created_at TIMESTAMPTZ DEFAULT now())")
        _alias_ready = True
    finally:
        conn.close()

def _load_aliases() -> Dict[str, str]:
    _ensure_graph_alias()
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT alias, canonical FROM graph_alias")
            return dict(cur.fetchall())
    finally:
        conn.close()

def _alias_candidates(names: List[str], known: Dict[str, str]) -> List[tuple]:
    """Pairs (short, long) where the short name's tokens prefix the long one —
    the classic 'Maria' vs 'Maria Rossi' duplication."""
    out, seen = [], set()
    low = {n: n.lower() for n in names}
    def junky(n):
        # OCR-ish artefacts make terrible canonicals ("Maria ROSSI&BIANCHI")
        return bool(re.search(r"[&@#_/\\]|\d", n)) or (n.isupper() and len(n) > 6)
    for a in names:
        if a in known or junky(a):
            continue
        # prefer clean, specific long forms as canonical candidates
        longs = [b for b in names if b != a and not junky(b)
                 and (low[b].startswith(low[a] + " ") or low[b].endswith(" " + low[a]))]
        for b in sorted(longs, key=len)[:1]:
            if (a, b) not in seen and len(out) < 20:
                out.append((a, b)); seen.add((a, b))
    return out

def _confirm_aliases_llm(pairs: List[tuple]) -> List[tuple]:
    """One batched LLM call: keep only pairs that are truly the same entity."""
    if not pairs:
        return []
    numbered = "\n".join(f"{i+1}. \"{a}\" vs \"{b}\"" for i, (a, b) in enumerate(pairs))
    LLM_BASE, LLM_KEY, LLM_MODEL_ = llm_conf()
    choice = job_choice("graph_refresh")
    LLM_MODEL_ = choice.model or LLM_MODEL_
    try:
        r = httpx.post(f"{LLM_BASE}/chat/completions",
            headers={"Authorization": f"Bearer {LLM_KEY}"},
            json=choice.body({"model": LLM_MODEL_, "temperature": 0, "max_tokens": 20 * len(pairs) + 150,
                  "metadata": llm_guard.service_tag("graph-alias"), "chat_template_kwargs": {"enable_thinking": False},
                  "messages": [{"role": "user", "content":
                      "These entity names come from ONE household's personal knowledge "
                      "graph (a single family and their tools). For each numbered pair, "
                      "answer SAME if the two names refer to the same entity, DIFFERENT "
                      "otherwise. In this personal graph a bare first name and a full "
                      "name starting with that first name are the SAME person "
                      '("Maria" = "Maria Rossi"). A product line vs a specific '
                      'product, a company vs its product, or a place vs an address are '
                      "DIFFERENT.\nExamples:\n"
                      '- "Luca" vs "Luca Bianchi" -> SAME\n'
                      '- "Acme" vs "Acme Bank" -> SAME\n'
                      '- "Docker" vs "Docker Compose" -> DIFFERENT\n'
                      '- "Parigi" vs "12 Rue X, Parigi" -> DIFFERENT\n'
                      'One line per item: "<number>: SAME" or "<number>: DIFFERENT".\n\n'
                      + numbered}]}),
            timeout=300 if choice.max_tokens_floor else 120)
        r.raise_for_status()
        msg = r.json()["choices"][0]["message"]
        # with thinking on, `reasoning_content` is the thought (it says SAME and DIFFERENT while it deliberates): never an answer
        text = completion_text(msg)
    except Exception as e:
        print(f"alias LLM gate failed ({e}); no merges this run")
        return []
    confirmed = []
    for m in re.finditer(r"(\d+)\s*[:.\)]\s*(SAME|DIFFERENT)", text, re.I):
        i = int(m.group(1)) - 1
        if 0 <= i < len(pairs) and m.group(2).upper() == "SAME":
            confirmed.append(pairs[i])   # (alias=short, canonical=long)
    return confirmed

def _resolve_aliases(nodes: Dict[str, dict]) -> Dict[str, str]:
    """Known aliases + newly LLM-confirmed ones for this node set; persisted."""
    known = _load_aliases()
    new = _confirm_aliases_llm(_alias_candidates(list(nodes.keys()), known))
    if new:
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                for alias, canonical in new:
                    cur.execute("INSERT INTO graph_alias(alias, canonical) VALUES(%s,%s) "
                                "ON CONFLICT(alias) DO NOTHING", (alias, canonical))
        finally:
            conn.close()
        known.update(dict(new))
        print(f"graph alias: {len(new)} new merges confirmed ({', '.join(a + '→' + c for a, c in new)})")
    # follow chains (a→b→c) defensively, max 3 hops
    def resolve(n):
        for _ in range(3):
            if n not in known: break
            n = known[n]
        return n
    return {n: resolve(n) for n in nodes if resolve(n) != n}

def _components(node_ids: list, links: list) -> dict:
    """Connected-component id per node (pure-python, drives cluster colouring/seed)."""
    parent = {n: n for n in node_ids}
    def find(x):
        while parent[x] != x: parent[x] = parent[parent[x]]; x = parent[x]
        return x
    for l in links:
        a, b = l["source"], l["target"]
        if a in parent and b in parent: parent[find(a)] = find(b)
    roots, cid, out = {}, 0, {}
    for n in node_ids:
        r = find(n)
        if r not in roots: roots[r] = cid; cid += 1
        out[n] = roots[r]
    return out

def _communities(node_ids: list, links: list, iters: int = 10) -> dict:
    """Weighted label-propagation community detection — DETERMINISTIC.

    On a dense graph almost everything collapses into one connected component,
    so _components() gives useless 'clusters'. Label propagation instead finds
    thematically dense neighbourhoods (people-around-a-project, a tech stack…).
    Determinism matters: a random result would change every rebuild and keep
    invalidating the dashboard's cached layout — so we iterate nodes in a fixed
    sorted order and break ties on the smallest label id. Communities are NOT
    part of the snapshot hash for the same reason."""
    adj: Dict[str, list] = {n: [] for n in node_ids}
    deg: Dict[str, int] = {n: 0 for n in node_ids}
    for l in links:
        a, b = l["source"], l["target"]
        if a in adj and b in adj:
            w = int(l.get("weight_raw", l.get("weight", 1)) or 1)
            adj[a].append((b, w)); adj[b].append((a, w))
            deg[a] += w; deg[b] += w
    # a neighbour's vote is damped by its own degree (w / sqrt(deg)): mega-hubs
    # connected to everything (the owner, Docker…) stop dragging the whole graph
    # into one giant community, so thematic groups actually separate.
    import math
    order = sorted(node_ids)
    label = {n: i for i, n in enumerate(order)}
    for _ in range(iters):
        changed = False
        for n in order:
            if not adj[n]:
                continue
            tally: Dict[int, float] = {}
            for m, w in adj[n]:
                tally[label[m]] = tally.get(label[m], 0.0) + w / math.sqrt(deg[m] or 1)
            best = min(tally.items(), key=lambda kv: (-kv[1], kv[0]))[0]
            if label[n] != best:
                label[n] = best; changed = True
        if not changed:
            break
    from collections import Counter
    rank = {lab: i for i, (lab, _) in enumerate(Counter(label.values()).most_common())}
    return {n: rank[label[n]] for n in node_ids}

def _build_graph(user_id: str) -> dict:
    """Extract (cached) → aggregate → Kuzu + snapshot JSON on disk. Returns snapshot.
    `user_id` must already be authorised by the caller (routes: norm_user)."""
    import pathlib
    user = _lc(user_id) or default_user()
    _ensure_graph_cache()
    conn = get_pg_conn(); cur = conn.cursor()
    # include the user's own + shared-scope memories in one graph
    cur.execute("SELECT id, payload FROM mem0_memories WHERE payload->>'user_id' = ANY(%s)"
                + _NOT_RETIRED + _NOT_BELIEF + _agent_notes.sql_not_note(), (clamp_in_request(merge_scopes(user)),))
    rows = cur.fetchall()
    # drop the extraction cache of the retired ones: no orphan entities, and the
    # Brain View resolver stops naming them (a restored memory is simply re-extracted)
    cur.execute("DELETE FROM mem_graph_cache WHERE memory_id IN (SELECT id::text FROM mem0_memories "
                "WHERE payload->>'user_id' = ANY(%s) AND COALESCE(payload->'tags' ?| "
                "array['superseded','archived'], false)" + _agent_notes.sql_not_note() + ")",
                (clamp_in_request(merge_scopes(user)),))
    # ...and the rows whose memory no longer exists at all (a hard delete that missed the cache, a retention purge,
    # an erasure): names and relations extracted from a deleted memory must not outlive it (audit P-3).
    cur.execute("DELETE FROM mem_graph_cache c WHERE c.user_id = ANY(%s) AND NOT EXISTS "
                "(SELECT 1 FROM mem0_memories m WHERE m.id::text = c.memory_id)", (clamp_in_request(merge_scopes(user)),))
    conn.commit()
    cur.execute("SELECT memory_id, content_hash, entities, relations FROM mem_graph_cache")
    cache = {str(r[0]): (r[1], r[2], r[3]) for r in cur.fetchall()}
    cur.close(); conn.close()

    # 1) resolve extraction for every memory (cache hit, or fresh LLM extract).
    #    Misses run concurrently (small pool) against the shared vLLM to keep the
    #    one-time backfill and cron refresh fast without hammering the GPU.
    resolved: Dict[str, tuple] = {}   # mid -> (ents, rels)
    row_uid: Dict[str, str] = {}
    todo = []                          # (mid, text, hash, uid) needing extraction
    for row_id, payload in rows:
        if isinstance(payload, str): payload = json.loads(payload)
        text = (payload.get("data") or payload.get("text") or "").strip()
        if not text: continue
        mid = str(row_id); uid = payload.get("user_id", user)
        row_uid[mid] = uid
        h = hashlib.md5(text.encode()).hexdigest()
        cached = cache.get(mid)
        if cached and cached[0] == h:
            resolved[mid] = (cached[1], cached[2])
        else:
            todo.append((mid, text, h, uid))

    misses = len(todo)
    if todo:
        from concurrent.futures import ThreadPoolExecutor, as_completed
        def _work(item):
            mid, text, h, uid = item
            g = _llm_extract_graph(text, _owner_label(uid))
            return mid, h, uid, g["entities"], g["relations"]
        # write each result as it completes so a long backfill is crash-safe
        # (progress persists) rather than all-or-nothing at the end.
        wconn = get_pg_conn(); wconn.autocommit = True
        with ThreadPoolExecutor(max_workers=4) as ex:
            futs = [ex.submit(_work, it) for it in todo]
            for fut in as_completed(futs):
                mid, h, uid, ents, rels = fut.result()
                resolved[mid] = (ents, rels)
                with wconn.cursor() as wc:
                    wc.execute("""INSERT INTO mem_graph_cache(memory_id,user_id,content_hash,entities,relations,updated_at,prompt_version)
                        VALUES(%s,%s,%s,%s,%s,now(),%s)
                        ON CONFLICT(memory_id) DO UPDATE SET content_hash=EXCLUDED.content_hash,
                        entities=EXCLUDED.entities, relations=EXCLUDED.relations, updated_at=now(),
                        prompt_version=EXCLUDED.prompt_version""",
                        (mid, uid, h, json.dumps(ents), json.dumps(rels), _ge.active_version()))
        wconn.close()

    # 2) aggregate into typed nodes + weighted links
    nodes: Dict[str, dict] = {}
    link_agg: Dict[tuple, dict] = {}
    for mid, (ents, rels) in resolved.items():
        uid = row_uid.get(mid, user)
        for e in (ents or []):
            nm = e.get("name")
            if not nm: continue
            if nm not in nodes:
                nodes[nm] = {"id": nm, "label": nm, "type": e.get("type","Entity"),
                             "user_id": uid, "count": 0}
            nodes[nm]["count"] += 1
        for rel in (rels or []):
            s, t = rel.get("source"), rel.get("target")
            if not s or not t: continue
            key = tuple(sorted([s, t]))
            if key[0] not in nodes or key[1] not in nodes: continue
            if key not in link_agg:
                link_agg[key] = {"source": s, "target": t,
                                 "label": rel.get("relation","related"), "weight": 0}
            link_agg[key]["weight"] += 1

    # 2b) SiYuan wiki docs as a second source (Part 1: wiki-in-graph).
    # Each doc becomes a `Document` node (title = name); entities extracted from
    # its body are added to the shared node set and linked to the Document with a
    # "mentions" relation. Extraction is cached per-doc by content hash, mirroring
    # the memory path, so this only calls the LLM for new/changed notes. The
    # graph spans the whole household, so docs are attributed to the shared scope.
    # Solo i taccuini leggibili da `user`, ognuno col suo proprietario: il
    # grafo e' per-utente e prima conteneva TUTTE le note come `family`
    # (audit 2026-10-11, finding 8/13). Mappa illeggibile → niente note.
    ref_excluded: list = []
    if _gw.source_on():
        # GRAPH_WIKI_SOURCE=on: the native wiki replaces SiYuan as the document source (same Document nodes, keyed by page id)
        try:
            from . import knowledge_wiki as _kw
            _svc, _act = _kw.ctx()
            _skipped = []
            siy_docs = _gw.docs_for_graph(_svc, _act, clamp_in_request(merge_scopes(user)), excluded_out=_skipped)
            ref_excluded = _skipped
        except Exception as e:
            print(f"wiki doc listing skipped: {type(e).__name__}: {e}")
            siy_docs = []
    else:
        try:
            _nb_map = _siyuan_notebook_owner_map()
            _readable = clamp_in_request(merge_scopes(user))
            siy_docs = []
            _skipped: list = []
            for _d in _siyuan_docs_for_graph(excluded_out=_skipped):
                _o = _labels.visible_notebook(_d.get("box") or "", _readable, _nb_map, SIYUAN_OWNER)
                if _o:
                    siy_docs.append({**_d, "owner": _o})
            # only what this person may read is counted: the number must not reveal another notebook
            ref_excluded = [x for x in _skipped
                            if _labels.visible_notebook(x.get("box") or "", _readable, _nb_map, SIYUAN_OWNER)]
        except Exception as e:
            print(f"siyuan doc listing skipped: {type(e).__name__}: {e}")
            siy_docs = []
    if siy_docs:
        dconn = get_pg_conn(); dcur = dconn.cursor()
        dcur.execute("SELECT doc_id, content_hash, entities, relations FROM doc_graph_cache")
        dcache = {str(r[0]): (r[1], r[2], r[3]) for r in dcur.fetchall()}
        dcur.close()
        doc_todo, doc_resolved = [], {}   # doc_id -> (ents, rels)
        for d in siy_docs:
            txt = (d.get("text") or "").strip()
            if not txt:
                continue
            dh = hashlib.md5(txt.encode()).hexdigest()
            cached = dcache.get(d["doc_id"])
            if cached and cached[0] == dh:
                doc_resolved[d["doc_id"]] = (cached[1], cached[2])
            else:
                doc_todo.append((d, dh))
        if doc_todo:
            from concurrent.futures import ThreadPoolExecutor, as_completed
            def _dwork(item):
                d, dh = item
                g = _llm_extract_graph(d["text"], _owner_label(d.get("owner") or ""))
                return d, dh, g["entities"], g["relations"]
            dwconn = get_pg_conn(); dwconn.autocommit = True
            with ThreadPoolExecutor(max_workers=4) as ex:
                futs = [ex.submit(_dwork, it) for it in doc_todo]
                for fut in as_completed(futs):
                    d, dh, ents, rels = fut.result()
                    doc_resolved[d["doc_id"]] = (ents, rels)
                    with dwconn.cursor() as wc:
                        wc.execute("""INSERT INTO doc_graph_cache(doc_id,user_id,title,hpath,content_hash,entities,relations,updated_at,prompt_version)
                            VALUES(%s,%s,%s,%s,%s,%s,%s,now(),%s)
                            ON CONFLICT(doc_id) DO UPDATE SET title=EXCLUDED.title,
                            hpath=EXCLUDED.hpath, content_hash=EXCLUDED.content_hash,
                            entities=EXCLUDED.entities, relations=EXCLUDED.relations, updated_at=now(),
                            prompt_version=EXCLUDED.prompt_version""",
                            (d["doc_id"], d.get("owner") or SIYUAN_OWNER, d["title"], d["hpath"], dh,
                             json.dumps(ents), json.dumps(rels), _ge.active_version()))
            dwconn.close()
        misses += len(doc_todo)
        doc_meta = {d["doc_id"]: d for d in siy_docs}
        for did, (ents, rels) in doc_resolved.items():
            meta = doc_meta.get(did) or {}
            dname = (meta.get("title") or did).strip()[:120]
            if not dname:
                continue
            if dname not in nodes:
                nodes[dname] = {"id": dname, "label": dname, "type": "Document",
                                "user_id": meta.get("owner") or SIYUAN_OWNER, "count": 0,
                                "doc_id": did, "hpath": meta.get("hpath", ""), "box": meta.get("box", ""),
                                **({"wiki_link": meta["wiki_link"], "source": "wiki"} if meta.get("wiki_link") else {})}
            elif nodes[dname].get("type") != "Document":
                # a plain entity and a doc share a title → keep entity, but tag the
                # doc id so the panel can still link out
                nodes[dname].setdefault("doc_id", did)
            nodes[dname]["count"] += 1
            # entities the doc mentions → nodes + Document→entity links
            for e in (ents or []):
                nm = (e.get("name") or "").strip()
                if not nm or nm == dname:
                    continue
                if nm not in nodes:
                    nodes[nm] = {"id": nm, "label": nm, "type": e.get("type","Entity"),
                                 "user_id": meta.get("owner") or SIYUAN_OWNER, "count": 0}
                nodes[nm]["count"] += 1
                key = tuple(sorted([dname, nm]))
                if key not in link_agg:
                    link_agg[key] = {"source": dname, "target": nm,
                                     "label": "mentions", "weight": 0}
                link_agg[key]["weight"] += 1
            # intra-doc entity relations still count toward the shared graph
            for rel in (rels or []):
                s, t = (rel.get("source") or "").strip(), (rel.get("target") or "").strip()
                if not s or not t or s not in nodes or t not in nodes:
                    continue
                key = tuple(sorted([s, t]))
                if key not in link_agg:
                    link_agg[key] = {"source": s, "target": t,
                                     "label": rel.get("relation","related"), "weight": 0}
                link_agg[key]["weight"] += 1

    # entity resolution: merge duplicate nodes ("Maria" ≡ "Maria Rossi")
    try:
        amap = _resolve_aliases(nodes)
    except Exception as e:
        print(f"alias resolution skipped: {type(e).__name__}: {e}")
        amap = {}
    if amap:
        for old, canon in amap.items():
            src = nodes.pop(old)
            if canon in nodes:
                nodes[canon]["count"] += src["count"]
            else:
                nodes[canon] = {**src, "id": canon, "label": canon}
        merged_links: Dict[tuple, dict] = {}
        for l in link_agg.values():
            s = amap.get(l["source"], l["source"])
            t = amap.get(l["target"], l["target"])
            if s == t or s not in nodes or t not in nodes:
                continue
            key = tuple(sorted([s, t]))
            if key in merged_links:
                merged_links[key]["weight"] += l["weight"]
            else:
                merged_links[key] = {**l, "source": s, "target": t}
        link_agg = merged_links

    links = list(link_agg.values())

    # ── Part 2: pruning + decay ──────────────────────────────────────────────
    # (a) Track last-seen per node this run, read back the prior first/last_seen,
    #     then soft-exclude singletons (count<=1) whose last evidence is older
    #     than GRAPH_PRUNE_DAYS. They stay in Kuzu (full graph) but drop out of
    #     the snapshot the dashboard renders and /v1/graph/related surfaces.
    # (b) Decay each relation's weight by the age of its freshest endpoint, on a
    #     half-life, so old links that were never reinforced rank lower.
    now = datetime.now(timezone.utc)
    node_last_seen: Dict[str, datetime] = {}
    try:
        sconn = get_pg_conn(); sconn.autocommit = True
        with sconn.cursor() as sc:
            names = list(nodes.keys())
            if names:
                # bump last_seen for everything seen this run; seed first_seen
                from psycopg2.extras import execute_values
                execute_values(sc,
                    "INSERT INTO graph_node_seen(name,user_id,last_seen) VALUES %s "
                    "ON CONFLICT(name) DO UPDATE SET last_seen=now()",
                    [(nm, nodes[nm].get("user_id", DEFAULT_USER)) for nm in names],
                    template="(%s,%s,now())")
                sc.execute("SELECT name, first_seen, last_seen FROM graph_node_seen "
                           "WHERE name = ANY(%s)", (names,))
                for nm, fs, ls in sc.fetchall():
                    node_last_seen[nm] = ls or now
        sconn.close()
    except Exception as e:
        print(f"graph node-seen tracking skipped: {type(e).__name__}: {e}")

    def _age_days(nm: str) -> float:
        ls = node_last_seen.get(nm)
        if not ls:
            return 0.0
        if ls.tzinfo is None:
            ls = ls.replace(tzinfo=timezone.utc)
        return max(0.0, (now - ls).total_seconds() / 86400.0)

    # (a) soft-prune stale singletons (Document nodes are never pruned: a wiki
    #     note is deliberate content, not extraction noise)
    hidden = set()
    for nm, n in nodes.items():
        if (n.get("type") != "Document" and int(n.get("count", 0)) <= 1
                and _age_days(nm) > GRAPH_PRUNE_DAYS):
            hidden.add(nm)
    kept_nodes = {nm: n for nm, n in nodes.items() if nm not in hidden}
    links = [l for l in links
             if l["source"] in kept_nodes and l["target"] in kept_nodes]

    # (b) decay relation weight by freshest-endpoint age (kept for ranking as
    #     'weight'; the raw co-occurrence count is preserved as 'weight_raw')
    hl = max(1.0, GRAPH_DECAY_HALFLIFE_DAYS)
    for l in links:
        age = min(_age_days(l["source"]), _age_days(l["target"]))
        factor = 0.5 ** (age / hl)
        raw = int(l.get("weight", 1))
        l["weight_raw"] = raw
        l["weight"] = max(1, round(raw * factor))

    comp = _components(list(kept_nodes.keys()), links)
    communities = _communities(list(kept_nodes.keys()), links)
    for nm, n in kept_nodes.items():
        n["cluster"] = comp.get(nm, 0)
        n["community"] = communities.get(nm, 0)
        n["kind"] = _gx.node_kind(n.get("type", ""))
    node_list = sorted(kept_nodes.values(),
                       key=lambda x: (x.get("type") == "Document", x["count"]),
                       reverse=True)

    # hash on structural identity only (ids/types/counts, raw co-occurrence) —
    # NOT on decayed weight, which drifts every day purely from node age and
    # would invalidate the dashboard's cached D3 layout on every nightly rebuild
    payload_hash = hashlib.md5(json.dumps(
        [[n["id"], n["type"], n["count"], n["cluster"]] for n in node_list] +
        [[l["source"], l["target"], l["weight_raw"]] for l in links], sort_keys=True).encode()).hexdigest()[:16]
    snapshot = {"nodes": node_list, "links": links, "hash": payload_hash,
                "user_id": user, "generated_at": datetime.now(timezone.utc).isoformat(),
                "extracted_new": misses, "hidden_singletons": len(hidden),
                "communities": (max((n.get("community", 0) for n in node_list), default=-1) + 1),
                "doc_nodes": sum(1 for n in node_list if n.get("type") == "Document"),
                "reference_excluded": len(ref_excluded)}

    pathlib.Path(SNAP_DIR).mkdir(parents=True, exist_ok=True)
    with open(f"{SNAP_DIR}/{user}.json", "w") as f: json.dump(snapshot, f)
    # Kuzu keeps the FULL graph (including soft-hidden singletons) so nothing is
    # lost and /v1/graph/query can still reach pruned nodes.
    all_nodes = sorted(nodes.values(), key=lambda x: x["count"], reverse=True)
    all_links = [{**l, "weight": l.get("weight_raw", l.get("weight", 1))}
                 for l in link_agg.values()
                 if l["source"] in nodes and l["target"] in nodes]
    _kuzu_load(all_nodes, all_links, user)
    return snapshot

@router.get("/v1/graph/snapshot")
async def graph_snapshot(user_id: str = "", refresh: bool = False):
    """Precomputed typed knowledge graph. Reads cached snapshot from disk unless
    refresh=true (which re-extracts only new/changed memories). The dashboard
    persists node positions client-side keyed by the returned 'hash'."""
    user = norm_user(user_id)
    path = f"{SNAP_DIR}/{user}.json"
    if not refresh and os.path.exists(path):
        try:
            with open(path) as f: return json.load(f)
        except Exception: pass
    return await asyncio.to_thread(_build_graph, user)

@router.get("/v1/graph/reference")
def graph_reference(user_id: str = "", act=Depends(require_scope_dep())):
    """Pages kept out of the graph as reference material (SPEC 808 G1) and why, for «Show reference material».
    Titles and paths only (no text), and only notebooks this person may read. Never persisted client-side."""
    user = norm_user(user_id)
    skipped: list = []
    if _gw.source_on():
        from . import knowledge_wiki as _kw
        svc, act0 = _kw.ctx()
        _gw.docs_for_graph(svc, act0, clamp_in_request(merge_scopes(user)), limit=0, excluded_out=skipped)
        return {"items": [{"id": x["title"][:120], "label": x["title"][:120], "doc_id": x["doc_id"], "box": x["box"],
                           "hpath": x["hpath"], "reason": x["reason"], "kind": "document", "reference": True,
                           "wiki_link": _gw.link_for(x["doc_id"])} for x in skipped][:500], "count": len(skipped)}
    _siyuan_docs_for_graph(limit=0, excluded_out=skipped, scan=20000)
    try:
        nb_map = _siyuan_notebook_owner_map()
    except Exception:
        return {"items": [], "count": 0}
    readable = clamp_in_request(merge_scopes(user))
    items = []
    for x in skipped:
        o = _labels.visible_notebook(x.get("box") or "", readable, nb_map, SIYUAN_OWNER)
        if o:
            items.append({"id": x["title"][:120], "label": x["title"][:120], "doc_id": x["doc_id"], "box": x["box"],
                          "hpath": x["hpath"], "reason": x["reason"], "kind": "document", "reference": True})
    return {"items": items[:500], "count": len(items)}

class ExclusionReq(BaseModel):
    source: str
    ref: str
    reason: str = "manual"

@router.get("/v1/graph/exclusions")
def graph_exclusions_list(admin=Depends(admin_only)):
    _ensure_graph_cache()
    return {"items": _gx.list_rows(get_pg_conn)}

@router.put("/v1/graph/exclusions")
def graph_exclusions_put(req: ExclusionReq, admin=Depends(admin_only)):
    """Keep a SiYuan notebook (`siyuan_notebook`) or page (`siyuan_page`) out of the graph; it stays searchable."""
    if req.source not in _gx.SOURCES:
        raise HTTPException(400, f"source must be one of {sorted(_gx.SOURCES)}")
    if not re.fullmatch(r"[0-9A-Za-z-]{6,40}", req.ref):
        raise HTTPException(400, "invalid ref")
    _ensure_graph_cache()
    _gx.put(get_pg_conn, "family", req.source, req.ref, req.reason[:80], getattr(admin, "user_id", "") or "admin")
    return {"ok": True}

@router.delete("/v1/graph/exclusions")
def graph_exclusions_delete(source: str, ref: str, admin=Depends(admin_only)):
    if source not in _gx.SOURCES:
        raise HTTPException(400, f"source must be one of {sorted(_gx.SOURCES)}")
    _gx.remove(get_pg_conn, source, ref)
    return {"ok": True}

class MemoryEntitiesReq(BaseModel):
    memory_ids: List[str]

_MEMID = re.compile(r"^[0-9A-Fa-f-]{8,40}$")

@router.post("/v1/graph/memory-entities")
def graph_memory_entities(req: MemoryEntitiesReq, user_id: str = "",
                          act=Depends(require_scope_dep())):
    """Live Brain View resolver: memory id -> entity names (graph node ids), from
    the extraction cache (`mem_graph_cache`). Only rows of the caller's own scope
    answer; an id outside it (or unknown) is simply absent. Ids and names only."""
    user = norm_user(user_id)
    ids = [i for i in dict.fromkeys(req.memory_ids) if _MEMID.match(i)][:12]
    if not ids:
        return {"memories": {}}
    try:
        _ensure_graph_cache()
        conn = get_pg_conn(); cur = conn.cursor()
        cur.execute("SELECT memory_id, entities FROM mem_graph_cache "
                    "WHERE memory_id = ANY(%s) AND user_id = ANY(%s)", (ids, clamp_in_request(merge_scopes(user))))
        rows = cur.fetchall()
        cur.close(); conn.close()
    except Exception:
        print(safe_trace()); raise HTTPException(500, "internal server error")
    # the snapshot's node ids are the CANONICAL names (`_build_graph` merges aliases:
    # "Maria" -> "Maria Rossi"), the cache keeps the extracted ones: same mapping here
    try:
        amap = _load_aliases()
    except Exception:
        amap = {}
    out: Dict[str, List[str]] = {}
    for mid, ents in rows:
        if isinstance(ents, str):
            try: ents = json.loads(ents)
            except Exception: ents = []
        names = [amap.get(e["name"], e["name"]) for e in (ents or []) if isinstance(e, dict) and e.get("name")]
        out[str(mid)] = list(dict.fromkeys(names))[:8]
    return {"memories": out}

@router.post("/v1/graph/rebuild")
async def graph_rebuild(user_id: str = ""):
    """Force a full re-extract + snapshot (used by cron after ingest, and backfill)."""
    return await asyncio.to_thread(_build_graph, norm_user(user_id))

@router.post("/v1/graph/backfill")
def graph_backfill(dry_run: bool = False, admin=Depends(admin_only)):
    """Optional: re-extract OLD cache rows with the current prompt, worst first, inside a nightly window and a call
    budget (SPEC 827, graph_backfill.py). OFF unless GRAPH_BACKFILL=on. `dry_run` counts and prices, writes nothing."""
    from . import graph_backfill as gb
    cur_v = _ge.active_version()
    _ensure_graph_cache()
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT memory_id, user_id, entities, relations FROM mem_graph_cache "
                        "WHERE prompt_version IS DISTINCT FROM %s", (cur_v,))
            rows = [(str(m), u, (json.loads(e) if isinstance(e, str) else e) or [], (json.loads(r) if isinstance(r, str) else r) or [])
                    for m, u, e, r in cur.fetchall()]
        worst = gb.pick(rows, len(rows))
        out = {"prompt_version": cur_v, "old_rows": len(rows), "rows_worth_redoing": len(worst), "enabled": gb.enabled(),
               "window": gb.in_window(), "budget": gb.budget(), **gb.estimate(len(worst))}
        if dry_run or not gb.enabled() or not gb.in_window():
            out["ran"] = 0
            return out
        done = 0
        for _score, mid, uid in worst[:gb.budget()]:
            if not gb.in_window():
                break
            with conn.cursor() as cur:
                cur.execute("SELECT payload FROM mem0_memories WHERE id::text = %s", (mid,))
                r = cur.fetchone()
            payload = (json.loads(r[0]) if r and isinstance(r[0], str) else (r[0] if r else None)) or {}
            text = (payload.get("data") or payload.get("text") or "").strip()
            if not text:
                continue
            g = _llm_extract_graph_or_none(text, _owner_label(uid))
            if g is None:
                continue                      # the model was down: keep the old row, try again another night
            with conn.cursor() as cur:
                cur.execute("UPDATE mem_graph_cache SET entities=%s, relations=%s, content_hash=%s, prompt_version=%s, updated_at=now() "
                            "WHERE memory_id=%s", (json.dumps(g["entities"]), json.dumps(g["relations"]),
                                                   hashlib.md5(text.encode()).hexdigest(), cur_v, mid))
            conn.commit()
            done += 1
        out["ran"] = done
        return out
    finally:
        conn.close()

def _rows(qr):
    """Kuzu QueryResult → list of tuples (handles both single result and list)."""
    if isinstance(qr, list): qr = qr[0]
    out = []
    while qr.has_next(): out.append(tuple(qr.get_next()))
    return out

@router.get("/v1/graph/entity/{name}")
def graph_entity(name: str, user_id: str = "", limit: int = 25,
                 act = Depends(require_scope_dep())):
    """Explore one entity in the semantic graph: fuzzy match, neighbours with
    typed relations, plus the memories that mention it (graph → evidence)."""
    user_id = norm_user(user_id)
    c = _kuzu(user_id)
    if not c:
        raise HTTPException(503, "kuzu graph unavailable")
    try:
        cands = _rows(c.execute(
            "MATCH (n:Entity) WHERE lower(n.name) CONTAINS $q "
            "RETURN n.name, n.type, n.cnt ORDER BY n.cnt DESC LIMIT 5",
            {"q": name.strip().lower()}))
        if not cands:
            return {"entity": None, "matches": [], "neighbors": [], "memories": []}
        ename, etype, ecnt = cands[0]
        neigh = _rows(c.execute(
            "MATCH (a:Entity {name:$n})-[r:RELATES]-(b:Entity) "
            "RETURN b.name, b.type, r.relation, r.weight ORDER BY r.weight DESC LIMIT $l",
            {"n": ename, "l": int(limit)}))
        mems = []
        try:
            res = memory.search(ename, filters={"user_id": norm_user(user_id)}, top_k=5)
            mems = [{"id": m.get("id"), "text": m.get("memory", ""), "score": m.get("score")}
                    for m in _agent_notes.exclude(res.get("results", []))]
        except Exception:
            pass
        return {"entity": {"name": ename, "type": etype, "mentions": ecnt},
                "matches": [{"name": n, "type": t, "mentions": ct} for n, t, ct in cands[1:]],
                "neighbors": [{"name": n, "type": t, "relation": r, "weight": w}
                              for n, t, r, w in neigh],
                "memories": mems}
    except HTTPException: raise
    except Exception:
        print(safe_trace()); raise HTTPException(500, "internal server error")

def _resolve_entity_node(c, name: str) -> Optional[tuple]:
    """Fuzzy-resolve a query string to a canonical Entity node, following
    aliases ("maria" → "Maria Rossi"). Returns (name, type) or None."""
    q = name.strip()
    if not q:
        return None
    # alias table first (exact, cheap)
    try:
        canon = _load_aliases().get(q) or _load_aliases().get(q.lower())
        if canon:
            row = _rows(c.execute("MATCH (n:Entity {name:$n}) RETURN n.name, n.type",
                                  {"n": canon}))
            if row: return row[0]
    except Exception:
        pass
    # exact (case-insensitive), then substring, ranked by mentions
    for cy in ("MATCH (n:Entity) WHERE lower(n.name) = $q RETURN n.name, n.type ORDER BY n.cnt DESC LIMIT 1",
               "MATCH (n:Entity) WHERE lower(n.name) CONTAINS $q RETURN n.name, n.type ORDER BY n.cnt DESC LIMIT 1"):
        r = _rows(c.execute(cy, {"q": q.lower()}))
        if r: return r[0]
    return None

def _graph_related(entity_name: str, limit: int = 20, user_id: str = "") -> dict:
    """Entities + documents linked to an entity, ranked by decayed weight (and,
    for documents, wiki recency). Powers /v1/graph/related and the ask_brain
    boost. Kuzu holds the full graph; weights here are the raw co-occurrence
    counts, re-decayed against node-seen recency so ranking stays fresh."""
    c = _kuzu(user_id)
    if not c:
        return {"entity": None, "related_entities": [], "related_documents": []}
    node = _resolve_entity_node(c, entity_name)
    if not node:
        return {"entity": None, "related_entities": [], "related_documents": []}
    ename, etype = node
    # two queries so low-weight Document links aren't starved by high-weight
    # entity relations (docs mention an entity once → weight 1, but are relevant)
    neigh = _rows(c.execute(
        "MATCH (a:Entity {name:$n})-[r:RELATES]-(b:Entity) WHERE b.type <> 'Document' "
        "RETURN b.name, b.type, r.relation, r.weight, b.doc_id, b.hpath "
        "ORDER BY r.weight DESC LIMIT $l", {"n": ename, "l": int(limit) * 2}))
    neigh += _rows(c.execute(
        "MATCH (a:Entity {name:$n})-[r:RELATES]-(b:Entity {type:'Document'}) "
        "RETURN b.name, b.type, r.relation, r.weight, b.doc_id, b.hpath "
        "ORDER BY r.weight DESC LIMIT $l", {"n": ename, "l": int(limit) * 2}))
    # recency of last evidence per neighbour (for decay + display)
    names = [n for n, *_ in neigh]
    last_seen: Dict[str, Any] = {}
    if names:
        try:
            conn = get_pg_conn()
            with conn, conn.cursor() as cur:
                cur.execute("SELECT name, last_seen FROM graph_node_seen WHERE name = ANY(%s)", (names,))
                last_seen = {n: ls for n, ls in cur.fetchall()}
            conn.close()
        except Exception:
            pass
    now = datetime.now(timezone.utc)
    hl = max(1.0, GRAPH_DECAY_HALFLIFE_DAYS)
    def _score(nm, w):
        ls = last_seen.get(nm)
        age = 0.0
        if ls:
            if ls.tzinfo is None: ls = ls.replace(tzinfo=timezone.utc)
            age = max(0.0, (now - ls).total_seconds() / 86400.0)
        return float(w) * (0.5 ** (age / hl))
    ents, docs = [], []
    for nm, typ, rel, w, doc_id, hpath in neigh:
        item = {"name": nm, "type": typ, "relation": rel,
                "weight": int(w), "score": round(_score(nm, w), 3)}
        if typ == "Document":
            item["doc_id"] = doc_id or ""
            item["hpath"] = hpath or ""
            docs.append(item)
        else:
            ents.append(item)
    ents.sort(key=lambda x: x["score"], reverse=True)
    docs.sort(key=lambda x: x["score"], reverse=True)
    return {"entity": {"name": ename, "type": etype},
            "related_entities": ents[:limit],
            "related_documents": docs[:limit]}

@router.get("/v1/graph/related/{entity_name}")
def graph_related(entity_name: str, user_id: str = "", limit: int = 20,
                  act = Depends(require_scope_dep())):
    """Correlati: entities + SiYuan documents linked to an entity, ranked by
    decayed relation weight and recency. Feeds the dashboard 'Entità correlate'
    side panel and the ask_brain retrieval boost."""
    user_id = norm_user(user_id)
    c = _kuzu(user_id)
    if not c:
        raise HTTPException(503, "kuzu graph unavailable")
    try:
        return _graph_related(entity_name, limit, user_id)
    except HTTPException: raise
    except Exception:
        print(safe_trace()); raise HTTPException(500, "internal server error")

class CypherRequest(BaseModel):
    cypher: str

_CYPHER_FORBIDDEN = re.compile(
    r"\b(create|delete|detach|set|merge|drop|copy|alter|load|import|export|call)\b", re.I)

@router.post("/v1/graph/query")
def graph_query(req: CypherRequest, act = Depends(admin_only)):
    """Read-only Cypher against the Kuzu mirror (Entity/RELATES schema).
    Mutating clauses are rejected.

    Reserved to the administrator: the Cypher is arbitrary and runs on the whole
    graph, so there is no reliable way to restrict it to the caller's scope — the
    only honest choice is not to give it to whoever does not already see everything."""
    if _CYPHER_FORBIDDEN.search(req.cypher):
        raise HTTPException(400, "read-only: mutating Cypher clauses are not allowed")
    c = _kuzu(act.user_id)
    if not c:
        raise HTTPException(503, "kuzu graph unavailable")
    try:
        qr = c.execute(req.cypher)
        if isinstance(qr, list): qr = qr[0]
        cols = qr.get_column_names()
        rows = []
        while qr.has_next() and len(rows) < 200:
            rows.append([str(v) for v in qr.get_next()])
        return {"columns": cols, "rows": rows, "truncated": len(rows) >= 200}
    except HTTPException: raise
    except Exception as e:
        raise HTTPException(400, f"cypher error: {type(e).__name__}: {e}")

# SPDX-License-Identifier: MPL-2.0
"""Memory CRUD and search (/v1/memories), with fact-key supersession."""

import json
import os
import threading
import traceback
from brain_core.auth.deps import require_actor as any_actor, require_scope as require_scope_dep
from brain_core.facts import lineage as _lineage
from brain_core.facts import classes as _classes
from brain_core.facts import policy as _policy
from brain_core.facts import vincitore as _vincitore
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from typing import Any, Dict, List, Optional
from .safelog import safe_trace
from .config import DEFAULT_USER
from .store import _extract_error, _extract_reset, get_pg_conn, memory
from .identity import (
    _actor,
    _guard_memory,
    _lc,
    _project_visible,
    _require_project_tag,
    default_user,
    norm_user,
    require_known_user,
    require_writable_user,
)
from . import agent_notes as _notes
from . import provenance as _prov
from . import memory_queue as _memory_queue
from brain_core.facts import beliefs as _beliefs
from .models import AddRequest, PatchRequest, SearchRequest, _build_metadata, _match_meta

router = APIRouter()


def _exclude_agent_notes(rows):
    """SPEC §422: an agent's scratchpad notes never come out of a general read. Identity (the same list)
    while AGENT_NOTES_ENABLED is off."""
    return _notes.exclude(rows)

def _fence_untrusted_rows(rows):
    """SPEC §810: rows written by capture (sessions and lessons, `trust: untrusted`) leave a general read as fenced DATA,
    so every client (MCP, apps, scripts) gets the same protection. Other rows are returned as they are."""
    from .capture import fence
    out = []
    for m in rows:
        meta = (m.get("metadata") or {}) if isinstance(m, dict) else {}
        if meta.get("trust") == "untrusted" or meta.get("type") in ("coding_lesson", "coding_session"):
            m = {**m, "memory": fence(m.get("memory") or ""), "metadata": {**meta, "trust": "untrusted"}}
        out.append(m)
    return out


# ── Supersession trail (Graphiti-inspired): facts are invalidated, not lost.
# Whenever mem0's ADD/UPDATE logic rewrites or deletes an existing memory, the
# previous text is recorded as a #supersession journal entry — a permanent,
# searchable audit trail ("what did the brain believe before?").
_HIER_TAGS = {"l2-scenario", "l3-persona"}   # weekly upserts — trail would be noise

def _journal_write(user: str, text: str, tags: List[str], source_ui: str = "system"):
    day = datetime.now().date().isoformat()
    memory.add([{"role": "user", "content": f"[{day}] {text}"}],
               user_id=_lc(user) or default_user(),
               metadata={"type": "journal", "date": day, "tags": tags,
                         "source_ui": source_ui}, infer=False)

def _snapshot_memories(user: str) -> Dict[str, tuple]:
    snap = {}
    try:
        for m in memory.get_all(filters={"user_id": _lc(user)}, top_k=1000).get("results", []):
            meta = m.get("metadata") or {}
            vf = meta.get("valid_from") or (m.get("created_at") or "")[:10]
            snap[m["id"]] = (m.get("memory", ""), set(meta.get("tags") or []), vf)
    except Exception:
        pass
    return snap

def _validity(vf: str) -> str:
    today = datetime.now(timezone.utc).date().isoformat()
    return f" (era valido {vf or '?'} → {today})"

def _reset_valid_from(memory_id: str):
    """After mem0 rewrites a fact (UPDATE event), its validity window restarts."""
    try:
        conn = get_pg_conn()
        with conn, conn.cursor() as cur:
            cur.execute("UPDATE mem0_memories SET payload = payload || %s::jsonb WHERE id = %s",
                        (json.dumps({"valid_from": datetime.now(timezone.utc).date().isoformat()}),
                         memory_id))
        conn.close()
    except Exception:
        print(safe_trace())

def _person_ids(items) -> set:
    """Rows the PERSON stated or confirmed (SPEC §166): they beat the consensus rule of fact-dated classes."""
    out = set()
    for i, p in items:
        try:
            kind = _prov.of({"metadata": p, "created_at": p.get("created_at")}).get("kind")
        except Exception:
            kind = None
        if kind == "stated" or p.get("confirmed_at"):
            out.add(str(i))
    return out


def _from_document(p: Dict[str, Any]) -> bool:
    """A row a document produced (distilled by the ingest, or promoted from a proposal), not something the person said."""
    if p.get("distilled") or p.get("source_doc_id"):
        return True
    try:
        return _prov.of({"metadata": p, "created_at": p.get("created_at")}).get("kind") == "document"
    except Exception:
        return False


def _shielded(items, retire) -> set:
    """Ids of the losers a document-derived winner may NOT retire: rows the person stated or confirmed (audit 2026-11-29).
    Without it a hostile document («the IBAN changed», with a later valid_from) retires the confirmed value by fact_key.
    `items` = [(id, payload)] of the key's live rows, `retire` = [(loser_id, winner_id)]. The two rows then stay live side by side,
    which the review queue shows as a conflict; the person decides."""
    person = _person_ids(items)
    pay = {str(i): p for i, p in items}
    return {str(lo) for lo, win in retire
            if str(lo) in person and str(win) not in person and _from_document(pay.get(str(win)) or {})}


def _supersede_policy(user_id: str, fact_key: str, sweep: bool) -> List[str]:
    """`FACT_KEY_SUPERSEDE_MODE=policy`: retire only inside ONE bucket of a competing policy (brain_core.facts.policy).

    A write touches only the bucket of the row it just wrote (the newest candidate); the sweep touches all of them.
    Rows that coexist under the key without a bucket (unknown key, entity not identifiable) are never retired; the newest
    of them records `fact_key_related`."""
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute(
                "SELECT id, payload FROM mem0_memories "
                "WHERE payload->>'user_id' = %s AND payload->>'fact_key' = ANY(%s) "
                "AND NOT COALESCE(payload->'tags' ?| array['superseded','archived'], false)",
                (user_id, _policy.variants(fact_key)))
            items = [(str(i), p if isinstance(p, dict) else {}) for i, p in cur.fetchall()]
            if len(items) < 2:
                return []
            pl = _policy.plan(items, _person_ids(items), None if sweep else _policy.newest_buckets(items))
            keep_live = _shielded(items, [(r[0], r[1]) for r in pl.retire])
            pl.retire = [r for r in pl.retire if r[0] not in keep_live]
            pay = dict(items)
            if pl.unlinked:
                newest = max(pl.unlinked, key=lambda i: ((pay[i].get("created_at") or ""), i))
                others = [i for i, _ in sorted(items, key=lambda x: (x[1].get("created_at") or ""), reverse=True)
                          if i != newest][:_lineage.RELATED_CAP]
                rel = json.dumps(others)
                cur.execute("UPDATE mem0_memories SET payload = payload || jsonb_build_object('fact_key_related', %s::jsonb) "
                            "WHERE id = %s AND payload->'fact_key_related' IS DISTINCT FROM %s::jsonb", (rel, newest, rel))
            lines = []
            for lo, win, pol, rule in pl.retire:
                stamp = json.dumps({"superseded_by": win, "superseded_rule": "fact_key", "superseded_policy": pol,
                                    "superseded_at": datetime.now(timezone.utc).date().isoformat()})
                cur.execute(
                    "UPDATE mem0_memories SET payload = payload || %s::jsonb "
                    "|| jsonb_build_object('tags', COALESCE(payload->'tags','[]'::jsonb) || %s::jsonb) "
                    "WHERE id = %s "
                    "AND NOT COALESCE(payload->'tags' ?| array['superseded'], false)",
                    (stamp, json.dumps(["superseded"]), lo))
                a, b = pay[lo], pay[win]
                ca = _policy.resolve_payload(a).cls
                kc = _classes.lookup(ca) if ca else None
                secret = kc is not None and kc.disc in ("iban", "id")
                # a class whose entity is an identifier (IBAN, plate...) never has its text in the trail: ids only
                ta, tb = ((f"id {lo}", f"id {win}") if secret
                          else (f'"{(a.get("data") or "")[:70]}"', f'"{(b.get("data") or "")[:70]}"'))
                lines.append(f'fact_key={_policy.canonicalize(fact_key)}: {ta} [{a.get("valid_from") or "no date"}]'
                             f' → superseded by {tb} [{b.get("valid_from") or "no date"}]'
                             f' (policy: {pol}, regola: {rule})')
        return lines
    finally:
        conn.close()


def _supersede_by_fact_key(user_id: str, fact_key: str, new_lineage=None, sweep: bool = False) -> List[str]:
    """Single-valued facts keep exactly one live value.

    Before this, every monthly payslip distilled from Paperless produced its own
    timeless "the salary is X" memory: dozens of them could end up live and
    mutually contradictory, because the weekly full-consolidation only
    collapses near-identical duplicates and these are genuinely *different*
    values of the *same* fact. A fact_key ("salary_net", "address", "employer"…)
    declares that class explicitly, so a new value retires the old one.

    The winner is the largest valid_from, NOT the most recently ingested: documents
    arrive out of order, and a payslip scanned today may be older than one scanned
    last week. Losers are soft-marked (tags += 'superseded' + superseded_by/at),
    never deleted — the same convention full-consolidation.py uses, and search
    already filters that tag out.

    That is the `legacy` mode (default). FACT_KEY_SUPERSEDE_MODE=policy replaces it with the per-class rules of
    brain_core.facts.classes / policy (SPEC §287): `_supersede_policy`. `sweep=True` processes every bucket of the key.

    Returns the human-readable supersession lines for the journal trail.
    """
    if not fact_key:
        return []
    if _lineage.mode() == _lineage.MODE_POLICY:
        try:
            return _supersede_policy(user_id, fact_key, sweep)
        except Exception:
            print(safe_trace())
            return []
    try:
        conn = get_pg_conn()
        with conn, conn.cursor() as cur:
            cur.execute(
                "SELECT id, payload->>'data', payload->>'valid_from', payload->>'created_at', "
                "payload->>'source', payload->>'source_doc_id' "
                "FROM mem0_memories "
                "WHERE payload->>'user_id' = %s AND payload->>'fact_key' = %s "
                "AND NOT COALESCE(payload->'tags' ?| array['superseded','archived'], false)",
                (user_id, fact_key))
            rows = cur.fetchall()
            if len(rows) < 2:
                return []
            # sort key: valid_from first (empty sorts oldest), created_at breaks ties
            rows.sort(key=lambda r: ((r[2] or ""), (r[3] or "")))
            keep, regola = _vincitore(rows)
            losers = [r for r in rows if r[0] != keep[0]]
            cur.execute("SELECT id::text, payload->>'user_id', payload FROM mem0_memories WHERE id::text = ANY(%s)",
                        ([str(r[0]) for r in rows],))
            live = [(str(i), pl if isinstance(pl, dict) else {}) for i, _u, pl in cur.fetchall()]
            keep_live = _shielded(live, [(r[0], keep[0]) for r in losers])
            losers = [r for r in losers if str(r[0]) not in keep_live]
            stamp = json.dumps({"superseded_by": str(keep[0]), "superseded_rule": "fact_key",
                                "superseded_at": datetime.now(timezone.utc).date().isoformat()})
            for lo in losers:
                cur.execute(
                    "UPDATE mem0_memories SET payload = payload || %s::jsonb "
                    "|| jsonb_build_object('tags', COALESCE(payload->'tags','[]'::jsonb) || %s::jsonb) "
                    "WHERE id = %s "
                    "AND NOT COALESCE(payload->'tags' ?| array['superseded'], false)",
                    (stamp, json.dumps(["superseded"]), lo[0]))
        conn.close()
        # The rule used ends up in the trace: between "recency" and "consensus" the
        # difference is exactly what made a wrong birth date win, and afterwards
        # it must be readable
        # which of the two decided, without rereading the code.
        return [f'fact_key={fact_key}: "{(lo[1] or "")[:70]}" [{lo[2] or "no date"}]'
                f' → superseded by "{(keep[1] or "")[:70]}" [{keep[2] or "no date"}]'
                f' (regola: {regola})'
                for lo in losers]
    except Exception:
        print(safe_trace())
        return []

def _canonical_key(req: AddRequest) -> None:
    """Identifiers never stay in a key: the discriminator of a secret entity becomes a salted hash, verified against the text.
    Legacy mode only touches keys that already carry a discriminator (`:`), so its behaviour is unchanged."""
    md = req.metadata or {}
    raw = md.get("fact_key")
    if not isinstance(raw, str) or not raw.strip():
        return
    policy_mode = _lineage.mode() == _lineage.MODE_POLICY
    if not policy_mode and ":" not in raw:
        return
    text = " ".join((m.get("content") or "") for m in req.messages if isinstance(m, dict))
    new = _policy.canonicalize(raw, text, str(md.get("valid_from") or ""),
                               bool(md.get("source") and md.get("source_doc_id")), rewrite_aliases=policy_mode)
    if new and new != raw:
        req.metadata = {**md, "fact_key": new}


def _short_id(memory_id: str) -> str:
    return str(memory_id or "")[:8]


def _purge_derived(memory_ids: List[str]) -> None:
    """Remove what was DERIVED from these memories: the graph extraction cache rows (entities, relations, names).
    Best effort and idempotent: the nightly orphan sweep in graph.py catches whatever a failure here leaves."""
    ids = [str(m) for m in memory_ids if m]
    if not ids:
        return
    _purge_mem0_history(ids)
    try:
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("DELETE FROM mem_graph_cache WHERE memory_id = ANY(%s)", (ids,))
        finally:
            conn.close()
    except Exception:
        print(f"[delete] graph cache cleanup failed for {len(ids)} memory id(s)")   # ids only, never text


def _mem0_history_file() -> str:
    """Where mem0ai 2.x keeps its change log: `$MEM0_DIR/history.db`, default `~/.mem0/history.db`."""
    return os.path.join(os.environ.get("MEM0_DIR") or os.path.join(os.path.expanduser("~"), ".mem0"), "history.db")


_HISTORY_FILE_LOCK = threading.Lock()


def _mem0_history_handle():
    """(connection, lock) of mem0's own change log, or None when it cannot be reached.

    mem0ai 2.x keeps it in `Memory.db` (a SQLiteManager with `connection` and `_lock`). When mem0 is not loaded in
    this process (store.memory builds it only when needed, docs/dev/mem0-replacement.md), the log is opened as the
    file it is, if it exists: purging it must never be the reason mem0 is loaded, and the erase path must keep
    reporting a log it cannot reach instead of skipping it silently."""
    if callable(getattr(memory, "loaded", None)) and not memory.loaded():
        path = _mem0_history_file()
        if not os.path.isfile(path):
            return None
        try:
            import sqlite3
            return sqlite3.connect(path, timeout=5, check_same_thread=False), _HISTORY_FILE_LOCK
        except Exception:
            return None
    db = getattr(memory, "db", None)
    conn = getattr(db, "connection", None)
    return (conn, getattr(db, "_lock", None)) if conn is not None else None


def _purge_mem0_history(ids: List[str]) -> Optional[int]:
    """mem0 keeps its own change log (`history`: the old and new text of every add/update/delete) in a SQLite
    file next to the process. Deleting a memory without clearing it keeps the text in that log.
    Returns how many log rows were really deleted, or None when the log cannot be reached (the caller must SAY so:
    it is never reported as done)."""
    h = _mem0_history_handle()
    if h is None:
        return None
    conn, lock = h
    n = 0

    def run():
        nonlocal n
        for i in ids:
            n += conn.execute("DELETE FROM history WHERE memory_id = ?", (i,)).rowcount or 0
        conn.commit()
    try:
        if lock is not None:
            with lock:
                run()
        else:
            run()
    except Exception:
        print(f"[delete] mem0 history cleanup failed for {len(ids)} id(s)")
        return None
    return n


def _purge_graph_cache_of(user: str) -> None:
    try:
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("DELETE FROM mem_graph_cache WHERE user_id = %s", (user,))
        finally:
            conn.close()
    except Exception:
        print("[delete_all] graph cache cleanup failed")


def _log_supersession(user: str, lines: List[str]):
    if not lines:
        return
    try:
        _journal_write(user, "Supersession trail:\n" + "\n".join(f"- {l}" for l in lines),
                       ["supersession"])
    except Exception:
        print(safe_trace())

def _with_extraction_error(res, err):
    """Attach `extraction_error` when the LLM extraction failed and nothing was
    written. mem0 then returns results=[] with HTTP 200, indistinguishable from
    "no fact to extract"; this keeps the difference visible to clients (the
    MCP add_memory tool reports it). A non-empty result is left untouched."""
    if not err:
        return res
    if isinstance(res, dict):
        if not res.get("results"):
            res["extraction_error"] = err
        return res
    return res if res else {"results": [], "extraction_error": err}

@router.post("/v1/memories/")
def add_memory(req: AddRequest):
    _require_project_tag(req.project or (req.metadata or {}).get("project"))
    _notes.refuse_forged(req.metadata, req.tags)
    req.user_id = require_writable_user(req.user_id, project_filtered=True)
    try:
        # infer=True lets mem0 UPDATE/DELETE existing memories — snapshot first
        # so the superseded text can be preserved (mem0 events omit the old text)
        snap = _snapshot_memories(req.user_id) if req.infer else {}
        _canonical_key(req)
        _extract_reset()
        res = memory.add(req.messages,
                         user_id=require_known_user(req.user_id, project_filtered=True),
                         metadata=_build_metadata(req), infer=req.infer)
        err = _extract_error()
        res = _with_extraction_error(res, err)
        if err and req.infer and not (res or {}).get("results"):
            _memory_queue.enqueue(require_known_user(req.user_id, project_filtered=True), req.messages, _build_metadata(req), err)     # parked for the retry job (ours only)
        if snap:
            lines = []
            for ev in (res or {}).get("results", []):
                e, mid = ev.get("event"), ev.get("id")
                if e not in ("UPDATE", "DELETE"):
                    continue
                old, tags, vf = snap.get(mid, ("", set(), ""))
                if not old or tags & _HIER_TAGS:
                    continue
                new = (ev.get("memory") or "").strip()
                if e == "UPDATE" and old.strip() == new:
                    continue
                # Audit P-2: the trail records THAT a fact changed, never what it said (a rewritten value is often "this was
                # wrong"). Until now this line copied both texts; with mem0 2.2.1 (ADD-only) it never fired.
                lines.append(f'{e}: memory {_short_id(mid)} {"rewritten" if e == "UPDATE" else "removed"}{_validity(vf)} (text not kept)')
                if e == "UPDATE":
                    _reset_valid_from(mid)
            _log_supersession(req.user_id, lines)
        # ids only: the old row is KEPT as history, so the trail needs no copy of either text (audit P-2)
        _log_supersession(req.user_id, [f'SUPERSEDE: memory {_short_id(ev["supersedes"])} replaced by {_short_id(ev["id"])} (kept as history)'
                                        for ev in (res or {}).get("results", []) if ev.get("supersedes") and ev.get("superseded")])
        # single-valued facts: a new value retires the previous one (see
        # _supersede_by_fact_key). Runs after the write so the new memory is
        # already a candidate to win.
        fk = (_build_metadata(req).get("fact_key") or "").strip().lower()
        if fk:
            _md = _build_metadata(req)
            _log_supersession(req.user_id, _supersede_by_fact_key(
                require_known_user(req.user_id, project_filtered=True), fk,
                _lineage.lineage_of(_md.get("source"), _md.get("source_doc_id"))))
        return res
    except HTTPException: raise
    except Exception as e: print(safe_trace()); raise HTTPException(500, "internal server error")

def _recency_boost(results: List[Dict]) -> List[Dict]:
    """Mild freshness signal: adds age_days + score_boosted (raw score + up to
    0.06, half-life 180 days) and re-sorts. The original 'score' is untouched
    so clients can still see pure similarity."""
    now = datetime.now(timezone.utc)
    for m in results:
        ts = m.get("updated_at") or m.get("created_at")
        age = None
        if ts:
            try: age = max(0.0, (now - datetime.fromisoformat(ts)).total_seconds() / 86400)
            except (ValueError, TypeError): pass
        m["age_days"] = round(age) if age is not None else None
        boost = 0.06 * (0.5 ** (age / 180)) if age is not None else 0.0
        # SPEC §166: confirmed facts rise, unconfirmed chat-derived and
        # conflicting ones sink (the provenance is attached here)
        w = _prov.weight(_prov.attach(m)["provenance"])
        m["score_boosted"] = round(((m.get("score") or 0) + boost) * w, 6)
    results.sort(key=lambda m: m["score_boosted"], reverse=True)
    return results

# Candidates one search asks the store for: enough for limit=100 with filters to see past the post-filter,
# not the 500 that `limit*5` would be (the SQL path reads 4x of it).
_SEARCH_FETCH_MAX = 300

@router.post("/v1/memories/search/")
def search_memories(req: SearchRequest):
    try:
        has_filters = bool(req.tags or req.category or req.project or req.type)
        # over-fetch: for metadata post-filtering, and so the recency re-sort
        # has candidates beyond the first 'limit' similarity hits
        # (mem0's cap is `top_k`: `limit=` was swallowed by its **kwargs, so every search fetched exactly 20)
        fetch = min(req.limit * 5 if has_filters else max(req.limit * 2, 15), _SEARCH_FETCH_MAX)
        res = memory.search(req.query, filters={"user_id": norm_user(req.user_id, project_filtered=True)},
                            top_k=fetch)
        results = _fence_untrusted_rows(_exclude_agent_notes(_project_visible(res.get("results", []))))
        # Retired ones out, and with them the supersession traces: they say "X has
        # been replaced by Y", so they contain the text of both and
        # resemble the question more than the answer does. Measured on 2026-08-01
        # on "data di nascita": three of the first four results were traces,
        # and the real fact did not make the first three.
        _SCARTA = {"superseded", "archived", "supersession", "full-consolidation"}
        results = [m for m in results
                   if not (_SCARTA & set((m.get("metadata") or {}).get("tags") or []))]
        # SPEC 807 M4: a belief is an inference. Flag off: invisible to search (MCP search_memories, prefetch);
        # flag on: shown, and labelled so no client presents it as a fact.
        if _beliefs.enabled():
            for m in results:
                md = m.get("metadata") or {}
                if md.get("kind") == "belief":
                    m["label"] = _beliefs.label(md)
        else:
            results = [m for m in results if (m.get("metadata") or {}).get("kind") != "belief"]
        if has_filters:
            results = [m for m in results
                       if _match_meta(m.get("metadata"), req.tags, req.category, req.project, req.type)]
        results = _recency_boost(results)[:req.limit]
        return {**res, "results": results}
    except HTTPException: raise
    except Exception: print(safe_trace()); raise HTTPException(500, "internal server error")

@router.get("/v1/memories/fact-keys")
def list_fact_keys(user_id: str = "", limit: int = 300):
    """The fact_keys currently in use, with how many live memories each has.

    It serves the distiller: without this list the model reinvents a key at
    every document and supersession no longer collapses anything. Measured on
    2026-07-28 on a real pass: `favorite_nutrition_brand`,
    `favorite_sport_nutrition` and `favorite_protein_brand` created for the very same
    fact (the supplements brand), three memories that all stay alive
    because the keys do not coincide.

    Sorted by frequency: the most used are the ones worth converging on,
    and they end up at the top of the prompt where the model reads them better.
    """
    try:
        conn = get_pg_conn()
        with conn, conn.cursor() as cur:
            q = ("SELECT payload->>'fact_key' AS k, count(*) AS n FROM mem0_memories "
                 "WHERE payload ? 'fact_key' AND payload->>'fact_key' <> '' "
                 "AND NOT COALESCE(payload->'tags' ?| array['superseded','archived'], false) ")
            args = []
            # Without user_id the list covers all users: only for those who already see
            # everything (services, scope 'all'). The others see their own.
            if user_id or not _actor().unrestricted:
                q += "AND payload->>'user_id' = %s "
                args.append(require_known_user(user_id))
            q += "GROUP BY 1 ORDER BY n DESC, k LIMIT %s"
            args.append(max(1, min(int(limit), 1000)))
            cur.execute(q, tuple(args))
            rows = cur.fetchall()
        conn.close()
        return {"fact_keys": [{"key": r[0], "count": r[1]} for r in rows]}
    except HTTPException: raise
    except Exception:
        print(safe_trace())
        raise HTTPException(500, "internal server error")

@router.get("/v1/memories/")
def get_all(user_id: str = "", category: Optional[str] = None,
                  project: Optional[str] = None, type: Optional[str] = None,
                  limit: int = 1000):
    try:
        # mem0's get_all caps at top_k=20 by default — pass it explicitly
        res = memory.get_all(filters={"user_id": norm_user(user_id, project_filtered=True)}, top_k=limit)
        res = {**res, "results": [_prov.attach(m) for m in _fence_untrusted_rows(_exclude_agent_notes(_project_visible(res.get("results", []))))
                                   if not ({"superseded", "archived"} & set((m.get("metadata") or {}).get("tags") or []))]}
        if category or project or type:
            results = [m for m in res.get("results", [])
                       if _match_meta(m.get("metadata"), None, category, project, type)]
            res = {**res, "results": results}
        return res
    except HTTPException: raise
    except Exception: raise HTTPException(500, "internal server error")

@router.get("/v1/memories/{memory_id}")
def get_memory(memory_id: str, act = Depends(any_actor)):
    try:
        m = memory.get(memory_id)
        if not m: raise HTTPException(404, "memory not found")
        _guard_memory(act, m)
        return _prov.attach(_fence_untrusted_rows([m])[0])
    except HTTPException: raise
    except Exception: raise HTTPException(500, "internal server error")

@router.patch("/v1/memories/{memory_id}")
def update_memory(memory_id: str, req: PatchRequest, act = Depends(any_actor)):
    try:
        old = memory.get(memory_id)
        if not old:
            raise HTTPException(404, "memory not found")
        _guard_memory(act, old, write=True)
        memory.update(memory_id, data=req.memory)
        old_text = (old.get("memory") or "").strip()
        old_meta = old.get("metadata") or {}
        old_tags = set(old_meta.get("tags") or [])
        if old_text and old_text != req.memory.strip() and not (old_tags & _HIER_TAGS):
            vf = old_meta.get("valid_from") or (old.get("created_at") or "")[:10]
            # The trail records THAT a fact was corrected and when, never what it said: a correction is often
            # "this was wrong / about someone else", and copying the old (or the new) text into the diary would
            # keep the very value the person asked to change (art. 16/17). Audit P-2.
            _log_supersession(old.get("user_id") or DEFAULT_USER,
                              [f'UPDATE: memory {_short_id(memory_id)} corrected{_validity(vf)} (text not kept)'])
            _reset_valid_from(memory_id)
        if req.confirm:
            from .memory_review import mark_corrected
            mark_corrected(memory_id, old)
        return {"status":"updated","id":memory_id}
    # The authorisation refusal must come out as it is: caught by the generic
    # handler it would become a 500, i.e. a transient error to retry.
    except HTTPException: raise
    except Exception: raise HTTPException(500, "internal server error")

@router.delete("/v1/memories/{memory_id}")
def delete_memory(memory_id: str, skip_trail: bool = False, act = Depends(any_actor)):
    try:
        # It must be fetched even with skip_trail: without the owner it cannot be
        # decided whether the caller has the right to delete it.
        old = memory.get(memory_id)
        if not old:
            raise HTTPException(404, "memory not found")
        _guard_memory(act, old, write=True)
        memory.delete(memory_id)
        # Derived and shadow copies go with it (audit P-3): the graph extraction cache holds the entities and
        # relations read out of this text, and mem0's own history log holds the old text of every change.
        _purge_derived([memory_id])
        old_text = (old.get("memory") or "").strip()
        old_meta = old.get("metadata") or {}
        # Two conditions that were missing, and the second was a recursion.
        #
        # `skip_trail` existed only in the signature and in a comment that took it as
        # active: the guard below did not read it, so `?skip_trail=true`
        # did nothing. A parameter that the API accepts, documents and ignores is
        # worse than a missing one — whoever uses it believes they have turned off
        # something.
        #
        # And the supersession trace must be written only when deleting a FACT. A
        # journal entry or a coding session are not facts that get
        # replaced: without this, deleting a trace generated another one,
        # endlessly. It is not theory — it happened on 30/07 during the CRUD
        # verification, and left two entries that cannot be deleted via API.
        is_fact = (old_meta.get("type") or "memory") == "memory"
        if (not skip_trail and is_fact and old_text
                and not (set(old_meta.get("tags") or []) & _HIER_TAGS)):
            vf = old_meta.get("valid_from") or (old.get("created_at") or "")[:10]
            # Audit P-2: the trail of a deletion carries NO text. It used to write `DELETE: "<the fact>"` into the
            # journal, so deleting "has diabetes" left the sentence in plain sight, tagged and searchable.
            _log_supersession(old.get("user_id") or DEFAULT_USER,
                              [f'DELETE: memory {_short_id(memory_id)} removed{_validity(vf)} (text not kept)'])
        return {"status":"deleted","id":memory_id}
    except HTTPException: raise
    except Exception: raise HTTPException(500, "internal server error")

@router.delete("/v1/memories/")
def delete_all(user_id: str, act = Depends(require_scope_dep())):
    try:
        uid = norm_user(user_id); act.ensure_write(uid)
        memory.delete_all(user_id=uid)
        _purge_graph_cache_of(uid)
        return {"status":"all deleted","user_id":uid}
    except HTTPException: raise
    except Exception: raise HTTPException(500, "internal server error")

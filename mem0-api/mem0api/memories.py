"""Memory CRUD and search (/v1/memories), with fact-key supersession."""

import json
import traceback
from brain_core.auth.deps import require_actor as any_actor, require_scope as require_scope_dep
from brain_core.facts import lineage as _lineage
from brain_core.facts import classes as _classes
from brain_core.facts import policy as _policy
from brain_core.facts import vincitore as _vincitore
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from typing import Dict, List, Optional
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
from .models import AddRequest, PatchRequest, SearchRequest, _build_metadata, _match_meta

router = APIRouter()


def _exclude_agent_notes(rows):
    """SPEC §422: an agent's scratchpad notes never come out of a general read. Identity (the same list)
    while AGENT_NOTES_ENABLED is off."""
    return _notes.exclude(rows)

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
        print(traceback.format_exc())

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
            print(traceback.format_exc())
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
        # La regola usata finisce nella traccia: fra "recenza" e "consenso" la
        # differenza e' esattamente cio' che ha fatto vincere una data di
        # nascita sbagliata, e a posteriori dev'essere leggibile quale delle due
        # ha deciso, senza rileggere il codice.
        return [f'fact_key={fact_key}: "{(lo[1] or "")[:70]}" [{lo[2] or "no date"}]'
                f' → superseded by "{(keep[1] or "")[:70]}" [{keep[2] or "no date"}]'
                f' (regola: {regola})'
                for lo in losers]
    except Exception:
        print(traceback.format_exc())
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


def _log_supersession(user: str, lines: List[str]):
    if not lines:
        return
    try:
        _journal_write(user, "Supersession trail:\n" + "\n".join(f"- {l}" for l in lines),
                       ["supersession"])
    except Exception:
        print(traceback.format_exc())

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
        res = _with_extraction_error(res, _extract_error())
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
                lines.append(f'{e}: "{old}"{_validity(vf)} → "{new if e == "UPDATE" else "(removed)"}"')
                if e == "UPDATE":
                    _reset_valid_from(mid)
            _log_supersession(req.user_id, lines)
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
    except Exception as e: print(traceback.format_exc()); raise HTTPException(500, "internal server error")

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

@router.post("/v1/memories/search/")
def search_memories(req: SearchRequest):
    try:
        has_filters = bool(req.tags or req.category or req.project or req.type)
        # over-fetch: for metadata post-filtering, and so the recency re-sort
        # has candidates beyond the first 'limit' similarity hits
        fetch = req.limit * 5 if has_filters else max(req.limit * 2, 15)
        res = memory.search(req.query, filters={"user_id": norm_user(req.user_id, project_filtered=True)},
                            limit=fetch)
        results = _exclude_agent_notes(_project_visible(res.get("results", [])))
        # Ritirate fuori, e con loro le tracce di supersessione: dicono "X e'
        # stato sostituito da Y", quindi contengono il testo di entrambi e
        # somigliano alla domanda piu' della risposta. Misurato il 2026-08-01
        # su "data di nascita": tre dei primi quattro risultati erano tracce,
        # e il fatto vero non entrava nei primi tre.
        _SCARTA = {"superseded", "archived", "supersession", "full-consolidation"}
        results = [m for m in results
                   if not (_SCARTA & set((m.get("metadata") or {}).get("tags") or []))]
        if has_filters:
            results = [m for m in results
                       if _match_meta(m.get("metadata"), req.tags, req.category, req.project, req.type)]
        results = _recency_boost(results)[:req.limit]
        return {**res, "results": results}
    except HTTPException: raise
    except Exception: print(traceback.format_exc()); raise HTTPException(500, "internal server error")

@router.get("/v1/memories/fact-keys")
def list_fact_keys(user_id: str = "", limit: int = 300):
    """Le fact_key attualmente in uso, con quante memorie vive ciascuna.

    Serve al distillatore: senza questa lista il modello reinventa una chiave a
    ogni documento e la supersessione non collassa piu' nulla. Misurato il
    2026-07-28 su una passata reale: `favorite_nutrition_brand`,
    `favorite_sport_nutrition` e `favorite_protein_brand` create per lo stesso
    identico fatto (la marca di integratori), tre memorie che restano tutte vive
    perche' le chiavi non coincidono.

    Ordinate per frequenza: le piu' usate sono quelle su cui vale la pena
    convergere, e finiscono in cima al prompt dove il modello le legge meglio.
    """
    try:
        conn = get_pg_conn()
        with conn, conn.cursor() as cur:
            q = ("SELECT payload->>'fact_key' AS k, count(*) AS n FROM mem0_memories "
                 "WHERE payload ? 'fact_key' AND payload->>'fact_key' <> '' "
                 "AND NOT COALESCE(payload->'tags' ?| array['superseded','archived'], false) ")
            args = []
            # Senza user_id l'elenco copre tutti gli utenti: solo per chi vede
            # già tutto (servizi, scope 'all'). Gli altri vedono i propri.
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
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")

@router.get("/v1/memories/")
def get_all(user_id: str = "", category: Optional[str] = None,
                  project: Optional[str] = None, type: Optional[str] = None,
                  limit: int = 1000):
    try:
        # mem0's get_all caps at top_k=20 by default — pass it explicitly
        res = memory.get_all(filters={"user_id": norm_user(user_id, project_filtered=True)}, top_k=limit)
        res = {**res, "results": [_prov.attach(m) for m in _exclude_agent_notes(_project_visible(res.get("results", [])))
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
        return _prov.attach(m)
    except HTTPException: raise
    except Exception: raise HTTPException(500, "internal server error")

@router.patch("/v1/memories/{memory_id}")
def update_memory(memory_id: str, req: PatchRequest, act = Depends(any_actor)):
    try:
        old = memory.get(memory_id) or {}
        _guard_memory(act, old, write=True)
        memory.update(memory_id, data=req.memory)
        old_text = (old.get("memory") or "").strip()
        old_meta = old.get("metadata") or {}
        old_tags = set(old_meta.get("tags") or [])
        if old_text and old_text != req.memory.strip() and not (old_tags & _HIER_TAGS):
            vf = old_meta.get("valid_from") or (old.get("created_at") or "")[:10]
            _log_supersession(old.get("user_id") or DEFAULT_USER,
                              [f'UPDATE: "{old_text}"{_validity(vf)} → "{req.memory.strip()}"'])
            _reset_valid_from(memory_id)
        if req.confirm:
            from .memory_review import mark_corrected
            mark_corrected(memory_id, old)
        return {"status":"updated","id":memory_id}
    # Il rifiuto di autorizzazione deve uscire com'è: catturato dal gestore
    # generico diventerebbe un 500, cioè un errore transitorio da riprovare.
    except HTTPException: raise
    except Exception: raise HTTPException(500, "internal server error")

@router.delete("/v1/memories/{memory_id}")
def delete_memory(memory_id: str, skip_trail: bool = False, act = Depends(any_actor)):
    try:
        # Anche con skip_trail va recuperata: senza il proprietario non si può
        # decidere se chi chiama abbia il diritto di cancellarla.
        old = memory.get(memory_id) or {}
        _guard_memory(act, old, write=True)
        memory.delete(memory_id)
        old_text = (old.get("memory") or "").strip()
        old_meta = old.get("metadata") or {}
        # Due condizioni che mancavano, e la seconda era una ricorsione.
        #
        # `skip_trail` esisteva solo nella firma e in un commento che lo dava per
        # attivo: il guard qui sotto non lo leggeva, quindi `?skip_trail=true`
        # non faceva nulla. Un parametro che l'API accetta, documenta e ignora è
        # peggio di un parametro assente — chi lo usa crede di aver disattivato
        # qualcosa.
        #
        # E la traccia di supersessione va scritta solo cancellando un FATTO. Una
        # voce di journal o una sessione di coding non sono fatti che vengono
        # sostituiti: senza questo, cancellare una traccia ne generava un'altra,
        # all'infinito. Non è teoria — è successo il 30/07 durante la verifica
        # del CRUD, e ha lasciato due voci non cancellabili via API.
        is_fact = (old_meta.get("type") or "memory") == "memory"
        if (not skip_trail and is_fact and old_text
                and not (set(old_meta.get("tags") or []) & _HIER_TAGS)):
            vf = old_meta.get("valid_from") or (old.get("created_at") or "")[:10]
            _log_supersession(old.get("user_id") or DEFAULT_USER,
                              [f'DELETE: "{old_text}"{_validity(vf)}'])
        return {"status":"deleted","id":memory_id}
    except HTTPException: raise
    except Exception: raise HTTPException(500, "internal server error")

@router.delete("/v1/memories/")
def delete_all(user_id: str, act = Depends(require_scope_dep())):
    try:
        uid = norm_user(user_id); act.ensure_write(uid)
        memory.delete_all(user_id=uid); return {"status":"all deleted","user_id":uid}
    except HTTPException: raise
    except Exception: raise HTTPException(500, "internal server error")

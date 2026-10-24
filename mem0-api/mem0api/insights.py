"""Nightly insights (/v1/insights)."""

import os
import spaces as _spaces_api
from brain_core.auth.deps import require_scope as require_scope_dep
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from typing import Optional
from .store import get_pg_conn
from .identity import _actor, merge_scopes, require_known_user
from .overview import _SUPPORT_CACHE, _cached

router = APIRouter()

# ── Insight del brain ────────────────────────────────────────────────────────
# La card in home che il piano di refactoring (§8.1) consigliava di NON
# costruire, e il motivo del consiglio è ancora valido: «una "contraddizione"
# falsa positiva mostrata in home ogni mattina erode la fiducia nell'intero
# prodotto più di quanto la card valga». Quello che segue è quel consiglio preso
# sul serio invece che ignorato, e si vede in tre punti:
#
#   1. SPENTO DI DEFAULT. `BRAIN_INSIGHTS_ENABLED=0` è il valore di fabbrica.
#      Chi aggiorna senza chiedere niente non vede comparire niente di nuovo:
#      la rotta risponde 200 con una lista vuota e `status: "disabled"`, e la
#      card in home mostra lo stato vuoto che mostrava già. Un 404 o un 503
#      sarebbero stati sbagliati: la rotta esiste e funziona, è la funzione a
#      essere spenta, e l'interfaccia deve poter distinguere le due cose senza
#      leggere il testo di un errore.
#   2. NIENTE PROVE, NIENTE INSIGHT. Ogni insight porta i suoi `evidence_ids` e
#      questa rotta li risolve in lettura, non solo alla generazione: se una
#      memoria è stata cancellata nel frattempo, l'insight sparisce invece di
#      restare in home a citare qualcosa che non c'è più. È l'unico modo che ha
#      chi guarda di verificare una segnalazione, quindi è un requisito e non
#      una rifinitura.
#   3. «IGNORA» DEVE DURARE. Vedi la migrazione 0004 e
#      `brain_core.facts.insights`: l'id è derivato dal contenuto, il dismissal
#      sopravvive alla rigenerazione della riga.
#
# Ciò che questa rotta NON fa: non genera niente. La generazione è un job
# notturno (`scripts/insights.py`), fuori dal percorso di richiesta — un LLM
# locale davanti a una card della home avrebbe messo otto secondi di
# ragionamento fra l'utente e la sua giornata.
INSIGHTS_ENABLED = (os.getenv("BRAIN_INSIGHTS_ENABLED") or "0").strip().lower() \
                   not in ("", "0", "false", "no", "off")

def _ensure_insights_tables():
    """Le due tabelle di §4.3, con lo stesso `CREATE TABLE IF NOT EXISTS`
    all'avvio che usano `_ensure_users_tables` e `_ensure_projects_table`.

    Duplica la migrazione `0004_brain_insights.sql`, ed è deliberato finché il
    progetto è nello stato che `packages/brain_core/db/README.md` descrive in
    fondo: le `_ensure_*` non sono ancora state rimosse, `migrate.py` non gira
    ancora all'avvio dei container, e le due dicono la stessa cosa. Chi toglierà
    le `_ensure_*` toglierà anche questa.
    """
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS brain_insights (
                    id             TEXT PRIMARY KEY,
                    user_id        TEXT NOT NULL,
                    type           TEXT NOT NULL,
                    insight_key    TEXT NOT NULL,
                    text           TEXT NOT NULL,
                    action_kind    TEXT,
                    action_payload JSONB NOT NULL DEFAULT '{}',
                    evidence_ids   TEXT[] NOT NULL DEFAULT '{}',
                    generated_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
                    model          TEXT);
                CREATE UNIQUE INDEX IF NOT EXISTS brain_insights_user_key
                    ON brain_insights (user_id, insight_key);
                CREATE INDEX IF NOT EXISTS brain_insights_user_generated
                    ON brain_insights (user_id, generated_at DESC);
                CREATE TABLE IF NOT EXISTS insight_dismissals (
                    insight_id TEXT NOT NULL,
                    user_id    TEXT NOT NULL,
                    at         TIMESTAMPTZ NOT NULL DEFAULT now(),
                    reason     TEXT,
                    PRIMARY KEY (insight_id, user_id));
            """)
    finally:
        conn.close()

@router.get("/v1/insights")
def list_insights(user_id: str = "", limit: int = 5,
                  act = Depends(require_scope_dep())):
    """Gli insight vivi per questo utente, prove risolte, dismissal esclusi.

    `status` dice sempre in che stato è la funzione — `disabled`, `empty` o
    `ok` — e la lista è vuota nei primi due casi. Una lista vuota e una funzione
    spenta non sono la stessa cosa per chi guarda la home («non ho niente da
    segnalarti» contro «non sto guardando»), e distinguerle nel payload evita
    che l'interfaccia debba indovinarlo.
    """
    # SPEC §60: in a work space the insights are the space's (its scope), shown
    # to each member whose projects cover ALL their evidence (a project-scoped
    # member sees only those), and dismissed per person.
    user = require_known_user(user_id, project_filtered=True)
    act = _actor()
    viewer = act.user_id if act.space is not None else user
    scopes = [user] if act.space is not None else merge_scopes(user)
    pfilter = act.space if act.space is not None and act.space.project_filter is not None else None
    limit = max(1, min(limit, 20))
    if not INSIGHTS_ENABLED:
        return {"user_id": user, "status": "disabled", "insights": [],
                "generated_at": None}

    def _produce():
        _ensure_insights_tables()
        conn = get_pg_conn()
        try:
            with conn.cursor() as cur:
                # Il dismissal filtrato è quello di CHI GUARDA (`user`), non
                # quello del proprietario dello scope: su `family` due persone
                # vedono la stessa segnalazione e ognuna la scarta per sé.
                cur.execute("""SELECT i.id, i.user_id, i.type, i.insight_key, i.text,
                                      i.action_kind, i.action_payload, i.evidence_ids,
                                      i.generated_at, i.model
                                 FROM brain_insights i
                                WHERE i.user_id = ANY(%s)
                                  AND NOT EXISTS (SELECT 1 FROM insight_dismissals d
                                                   WHERE d.insight_id = i.id
                                                     AND d.user_id = %s)
                                ORDER BY i.generated_at DESC
                                LIMIT %s""", (scopes, viewer, limit * 4))
                rows = cur.fetchall()
                if not rows:
                    return {"user_id": user, "status": "empty", "insights": [],
                            "generated_at": None}
                # Le prove, risolte in un colpo solo contro le memorie visibili
                # a questo utente. Un insight le cui memorie sono state
                # cancellate — o che appartengono a uno scope che questo utente
                # non legge — non si mostra: sarebbe una segnalazione che chi
                # guarda non può né controllare né smentire.
                wanted = sorted({e for r in rows for e in (r[7] or [])})
                alive = set()
                if wanted and pfilter is None:
                    cur.execute("SELECT id::text FROM mem0_memories "
                                "WHERE id::text = ANY(%s) AND payload->>'user_id' = ANY(%s)",
                                (wanted, scopes))
                    alive = {r[0] for r in cur.fetchall()}
                elif wanted:
                    # a project-scoped member: only evidence tagged with one of
                    # their projects is «alive» for them (spaces.project_visible)
                    cur.execute("SELECT id::text, payload->>'project', "
                                "payload->'metadata'->>'project' FROM mem0_memories "
                                "WHERE id::text = ANY(%s) AND payload->>'user_id' = ANY(%s)",
                                (wanted, scopes))
                    alive = {r[0] for r in cur.fetchall()
                             if _spaces_api.sp.project_visible(
                                 {"project": r[1], "metadata": {"project": r[2]}}, pfilter)}
        finally:
            conn.close()

        out, dropped = [], 0
        for r in rows:
            ev = list(r[7] or [])
            if not ev or not all(e in alive for e in ev):
                dropped += 1
                continue
            out.append({"id": r[0], "user_id": r[1], "type": r[2], "key": r[3],
                        "text": r[4],
                        "action": {"kind": r[5], "payload": r[6] or {}} if r[5] else None,
                        "evidence_ids": ev,
                        "generated_at": r[8].isoformat() if r[8] else None,
                        "model": r[9]})
            if len(out) >= limit:
                break
        return {"user_id": user, "status": "ok" if out else "empty",
                "insights": out,
                # Onesto e non decorativo: dice a chi legge i log che il
                # generatore ha prodotto qualcosa che non regge più.
                "unresolved": dropped,
                "generated_at": out[0]["generated_at"] if out else None}

    pkey = ",".join(sorted(pfilter.project_slugs or ())) if pfilter is not None else "*"
    return _cached(f"insights:{user}:{viewer}:{pkey}:{limit}", 60.0, _produce)

class InsightDismissRequest(BaseModel):
    user_id: str = Field(default="", max_length=80)
    reason: Optional[str] = Field(default=None, max_length=200)

@router.post("/v1/insights/{insight_id}/dismiss")
def dismiss_insight(insight_id: str, req: InsightDismissRequest,
                    act = Depends(require_scope_dep())):
    """«Ignora»: nasconde una segnalazione per questo utente, per sempre.

    Idempotente (`ON CONFLICT DO NOTHING`): premere due volte non è un errore,
    e la data del primo «Ignora» è quella che conta.
    """
    user = require_known_user(req.user_id, project_filtered=True)
    act = _actor()
    viewer = act.user_id if act.space is not None else user      # SPEC §60: per person
    scopes = [user] if act.space is not None else merge_scopes(user)
    if not INSIGHTS_ENABLED:
        raise HTTPException(409, "insights are disabled on this deployment",
                            headers={"X-Error-Code": "insight.disabled"})
    _ensure_insights_tables()
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            # Esiste E ricade in uno scope che questo utente legge: senza il
            # secondo controllo un id basterebbe a scartare l'insight di
            # chiunque altro. Stessa regola dell'UPDATE in /v1/memories/fact-key.
            cur.execute("SELECT 1 FROM brain_insights WHERE id=%s AND user_id = ANY(%s)",
                        (insight_id, scopes))
            if not cur.fetchone():
                raise HTTPException(404, "insight not found for this user",
                                    headers={"X-Error-Code": "insight.not_found"})
            cur.execute("INSERT INTO insight_dismissals (insight_id, user_id, reason) "
                        "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                        (insight_id, viewer, (req.reason or "")[:200] or None))
    finally:
        conn.close()
    # La home rilegge subito dopo il click: senza questo vedrebbe per un minuto
    # la lista di prima, cioè l'insight appena scartato ancora al suo posto.
    for k in [k for k in _SUPPORT_CACHE if k.startswith(f"insights:{user}:{viewer}:")]:
        _SUPPORT_CACHE.pop(k, None)
    return {"status": "dismissed", "insight_id": insight_id, "user_id": user}

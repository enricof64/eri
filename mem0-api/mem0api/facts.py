"""Fact-key reassignment and the supersession sweep (/v1/memories/fact-key, /v1/memories/supersede-sweep)."""

import re
from brain_core.auth.deps import require_scope as require_scope_dep
from brain_core.facts import lineage as _lineage
from brain_core.facts import policy as _policy
from brain_core.facts import vincitore as _vincitore
from fastapi import APIRouter, Depends, HTTPException
from typing import Optional
from .store import get_pg_conn
from .identity import require_known_user, require_writable_user
from .models import RiassegnaRequest
from .memories import _log_supersession, _person_ids, _supersede_by_fact_key

router = APIRouter()

@router.post("/v1/memories/fact-key")
def riassegna_fact_key(req: RiassegnaRequest, user_id: str,
                       act = Depends(require_scope_dep())):
    """Sposta memorie sotto chiavi di fatto diverse, per separarle.

    E' la meta' mancante della disambiguazione. La supersessione risponde a
    «questi sono lo stesso fatto, tienine uno»; qui si risponde a «questi non
    sono lo stesso fatto», che al 2026-08-01 riguarda cinque gruppi su dieci:
    `bank_iban` copriva tre conti distinti (QONTO business, pagamenti a un
    fornitore, conto della co-proprieta') e `payment_day_of_month` due pagamenti
    diversi. Collassarli avrebbe cancellato informazione vera.

    Solo metadata: il testo non cambia, quindi non si tocca l'embedding. E si
    toglie il marchio di ritirata, perche' una memoria separata sotto una chiave
    propria e' di nuovo l'unico valore vivo della sua classe — lasciarla
    `superseded` la renderebbe invisibile alla ricerca, che e' il contrario di
    quello che si vuole separandola.
    """
    # `user_id` e' un parametro di query e non un campo del corpo perche' e'
    # cio' su cui require_scope_dep decide l'autorizzazione: senza, la rotta
    # rispondeva 422 «parametro user_id mancante» e non era chiamabile affatto.
    # Ma soprattutto vincola l'UPDATE al proprietario: senza quel vincolo
    # bastava un id per riassegnare la memoria di chiunque altro.
    utente = require_writable_user(user_id)
    slug = re.compile(r"[a-z0-9][a-z0-9._:-]{0,63}")
    for a in req.assegnazioni:
        if not slug.fullmatch(a.fact_key):
            raise HTTPException(422, f"fact_key '{a.fact_key}': lowercase slug (letters/digits/._:-)",
                                headers={"X-Error-Code": "fact_key.invalid"})
    fatte = []
    conn = get_pg_conn()
    try:
        conn.autocommit = True
        with conn.cursor() as cur:
            for a in req.assegnazioni:
                cur.execute(
                    "UPDATE mem0_memories SET payload = "
                    "  (payload || jsonb_build_object('fact_key', %s::text)) "
                    "  - 'superseded_by' - 'superseded_at' "
                    "  || jsonb_build_object('tags', COALESCE(("
                    "       SELECT jsonb_agg(t) FROM jsonb_array_elements(COALESCE(payload->'tags','[]'::jsonb)) t "
                    "       WHERE t <> '\"superseded\"'::jsonb), '[]'::jsonb)) "
                    "WHERE id::text = %s AND payload->>'user_id' = %s RETURNING id",
                    (a.fact_key, a.id, utente))
                riga = cur.fetchone()
                if not riga:
                    raise HTTPException(404, f"memory {a.id} not found for user {utente}",
                                        headers={"X-Error-Code": "memory.not_found_for_user"})
                fatte.append({"id": a.id, "fact_key": a.fact_key})
    finally:
        conn.close()
    return {"riassegnate": len(fatte), "dettaglio": fatte}

@router.post("/v1/memories/supersede-sweep")
def supersede_sweep(user_id: Optional[str] = None, dry_run: bool = True,
                    fact_key: Optional[str] = None, act = Depends(require_scope_dep())):
    """Collassa i fatti a valore singolo che hanno piu' di un valore vivo.

    PERCHE' serve: `_supersede_by_fact_key` viene invocata SOLO in scrittura.
    I fatti che hanno ricevuto il loro fact_key da un backfill non sono mai
    passati da una scrittura, quindi non sono mai stati collassati: possono
    restare piu' valori vivi per la stessa chiave (per esempio piu' stipendi
    in contraddizione fra loro). E' esattamente il problema che il fact_key doveva
    chiudere, ancora aperto perche' mancava la passata.

    PERCHE' `dry_run=True` per default, ed e' la parte importante: la regola di
    vittoria e' il `valid_from` massimo, giusta per le buste paga che arrivano
    fuori ordine e **sbagliata** quando `valid_from` e' la data del fatto invece
    che quella del documento. E' cosi' che una data di nascita con giorno e mese
    invertiti (2000-02-01 invece di 2000-01-02) puo' battere molte memorie
    corrette. Su valori numerici mal estratti succede lo stesso: fra due
    importi di ordini di grandezza diversi vince chi ha la data piu' alta, non
    chi ha ragione.

    Quindi si guarda prima. La passata dice cosa terrebbe e cosa ritirerebbe, e
    la si applica solo dopo che una persona ha letto l'elenco.
    """
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            q = ("SELECT payload->>'user_id', payload->>'fact_key', count(*) "
                 "FROM mem0_memories "
                 "WHERE payload ? 'fact_key' AND payload->>'fact_key' <> '' "
                 "AND NOT COALESCE(payload->'tags' ?| array['superseded','archived'], false) ")
            args: list = []
            if user_id:
                q += "AND payload->>'user_id' = %s "
                args.append(require_known_user(user_id) if dry_run
                            else require_writable_user(user_id))
            if fact_key:
                q += "AND payload->>'fact_key' = %s "; args.append(fact_key)
            q += "GROUP BY 1,2 HAVING count(*) > 1 ORDER BY 3 DESC"
            cur.execute(q, args)
            gruppi = cur.fetchall()

            esito = []
            for uid, fk, n in gruppi:
                if _lineage.mode() == _lineage.MODE_POLICY:
                    # modalita' policy: si ritira solo dentro lo stesso bucket di una classe che compete (SPEC §287)
                    cur.execute("SELECT id, payload FROM mem0_memories WHERE payload->>'user_id' = %s "
                                "AND payload->>'fact_key' = ANY(%s) "
                                "AND NOT COALESCE(payload->'tags' ?| array['superseded','archived'], false)",
                                (uid, _policy.variants(fk)))
                    its = [(str(i), pl if isinstance(pl, dict) else {}) for i, pl in cur.fetchall()]
                    pl_ = _policy.plan(its, _person_ids(its))
                    if not pl_.retire:
                        continue
                    pay = dict(its)
                    esito.append({
                        "user_id": uid, "fact_key": fk, "vivi": n, "policy": sorted({r[2] for r in pl_.retire}),
                        "regola": sorted({r[3] for r in pl_.retire}),
                        "ritirerebbe": [{"id": r[0], "testo": (pay[r[0]].get("data") or "")[:300],
                                         "valid_from": pay[r[0]].get("valid_from"), "sopravvive": r[1]} for r in pl_.retire],
                    })
                    continue
                # L'id serve a chi vuole SEPARARE invece di collassare: e' quello
                # che si passa a /v1/memories/fact-key. Senza, l'interfaccia
                # potrebbe solo dire di si' alla supersessione, cioe' offrire
                # una sola delle due risposte possibili.
                cur.execute(
                    "SELECT id, payload->>'data', payload->>'valid_from', payload->>'created_at' "
                    "FROM mem0_memories "
                    "WHERE payload->>'user_id' = %s AND payload->>'fact_key' = %s "
                    "AND NOT COALESCE(payload->'tags' ?| array['superseded','archived'], false)",
                    (uid, fk))
                righe = cur.fetchall()
                righe.sort(key=lambda r: ((r[2] or ""), (r[3] or "")))
                keep, regola = _vincitore(righe)
                def _voce(r):
                    return {"id": str(r[0]), "testo": (r[1] or "")[:300], "valid_from": r[2]}
                esito.append({
                    "user_id": uid, "fact_key": fk, "vivi": n,
                    "regola": regola,
                    "terrebbe": _voce(keep),
                    "ritirerebbe": [_voce(r) for r in righe if r[0] != keep[0]],
                })
    finally:
        conn.close()

    if dry_run:
        return {"dry_run": True, "gruppi": len(esito), "dettaglio": esito,
                "nota": "nessuna modifica applicata — rilancia con dry_run=false"}

    applicati = []
    for g in esito:
        righe = _supersede_by_fact_key(g["user_id"], g["fact_key"], sweep=True)
        if righe:
            _log_supersession(g["user_id"], righe)
            applicati.append({"user_id": g["user_id"], "fact_key": g["fact_key"],
                              "ritirate": len(righe)})
    return {"dry_run": False, "gruppi": len(applicati), "applicati": applicati}

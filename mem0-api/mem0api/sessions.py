"""Coding sessions journal (/v1/sessions)."""

import hashlib
import re
import traceback
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional
from .store import get_pg_conn, memory
from .identity import _actor, _project_visible, norm_user, require_writable_user
from .models import SessionRequest

router = APIRouter()

# ── Coding sessions: verbatim journal of agent/dev sessions per project ─────

def _existing_session_row(cur, session_id: str, user_id: str) -> Optional[str]:
    """L'id della coding_session già registrata per questo session_id, se c'è.

    Stessa convenzione di list_sessions: mem0 v2 appiattisce le chiavi di
    metadata al livello superiore del payload, quindi si filtra su
    `payload->>'session_id'` e non su una colonna.
    """
    cur.execute("""SELECT id FROM mem0_memories
                   WHERE payload->>'type' = 'coding_session'
                     AND payload->>'session_id' = %s
                     AND payload->>'user_id' = %s
                   ORDER BY payload->>'created_at' DESC LIMIT 1""",
                (session_id, user_id))
    row = cur.fetchone()
    return str(row[0]) if row else None

# Finestra entro cui due sessioni con lo STESSO identico testo sono un rinvio e
# non due sessioni vere. I tre doppioni del 21/06 distavano 20s e 96s.
_SESSION_RETRY_WINDOW_SECS = 600

def _recent_identical_session(cur, content: str, user_id: str) -> Optional[str]:
    """Ripiego per i client che non mandano un session_id.

    PERCHE': il session_id lo manda solo una parte dei client. Censite il
    2026-08-01 su 145 sessioni in archivio: `hermes` 4 su 4, `claude-code` 89 su
    126, `pi-cli` 0 su 8. Per tutti gli altri la deduplica per chiave non ha
    nulla su cui lavorare, ed è esattamente da lì che venivano i tre doppioni
    del 21/06 — un client `pi` che ha rimandato tre volte la stessa sessione
    vuota a 20s e 96s di distanza.

    Due sessioni diverse non producono un log byte-identico: se il testo
    coincide fino all'ultimo carattere ed è arrivato pochi minuti prima dallo
    stesso utente, è un rinvio. La finestra tiene il criterio stretto: due
    sessioni davvero identiche a giorni di distanza restano due righe.

    L'md5 si ricalcola dal vivo invece di leggere `payload->>'hash'`: quel campo
    è disallineato su 1 riga su 145, perché la PATCH di retag riscrive `data` in
    SQL senza rigenerarlo. Fidarsi di un hash che qualcun altro può lasciare
    stantio è il modo di non accorgersi mai di un doppione.
    """
    cur.execute("""SELECT id FROM mem0_memories
                   WHERE payload->>'type' = 'coding_session'
                     AND payload->>'user_id' = %s
                     AND payload->>'session_id' IS NULL
                     AND md5(payload->>'data') = md5(%s)
                     AND (payload->>'created_at')::timestamptz
                         > now() - (%s || ' seconds')::interval
                   ORDER BY payload->>'created_at' DESC LIMIT 1""",
                (user_id, content, _SESSION_RETRY_WINDOW_SECS))
    row = cur.fetchone()
    return str(row[0]) if row else None

@router.post("/v1/sessions/")
def add_session(req: SessionRequest):
    """Registra una sessione, senza duplicarla se arriva due volte.

    Due chiavi, in ordine: il `session_id` quando il client lo manda, altrimenti
    il ripiego per testo identico recente di `_recent_identical_session()`.

    PERCHE' (misurato 2026-07-31, due doppioni veri in archivio): chi chiude una
    sessione la chiude più di una volta. Il plugin second-brain di Hermes gira
    con `session_reset: mode: both`, quindi il confine di sessione scatta sia
    per inattività sia all'ora fissa, accoda due `pending_session` nello spool e
    scrive due volte la stessa conversazione — a 20 secondi di distanza, da due
    thread. I *fatti* non si duplicavano già prima, perché add_memory ha la
    supersessione via `fact_key`; era solo questa rotta a non avere una chiave.
    Il risultato erano due memorie identiche che si prendevano due posti nel
    ranking di ogni ricerca.

    La chiave esisteva già ed era solo inutilizzata: `session_id` finisce nei
    metadata fin dalla prima scrittura. Qui viene finalmente letta.

    Si aggiorna invece di scartare perché la seconda chiusura porta in genere la
    conversazione più completa. E si passa da `memory.update()` invece di
    riscrivere il payload in SQL: l'update rifà l'embedding del nuovo testo,
    una UPDATE a mano lascerebbe il vecchio vettore sotto il nuovo testo — cioè
    una riga che nella ricerca semantica continua a rispondere al contenuto che
    non ha più.

    Il lock consultivo serializza le due chiusure concorrenti: senza, la
    finestra fra la SELECT e la scrittura è stretta (20s misurati) ma reale, e
    il difetto che stiamo chiudendo nasce proprio da due thread paralleli.
    """
    try:
        parts = [f"[Coding session — {req.project}] {req.summary}"]
        if req.decisions:     parts.append("Decisions: " + "; ".join(req.decisions))
        if req.files_changed: parts.append("Files: " + ", ".join(req.files_changed))
        if req.next_steps:    parts.append("Next steps: " + "; ".join(req.next_steps))
        content = "\n".join(parts)
        meta = {
            "type": "coding_session",
            "project": req.project.strip().lower(),
            "source_ui": req.source_ui,
            "tags": sorted(set((req.tags or []) + ["coding"])),
        }
        # `type` resta "coding_session" per tutte: e' la chiave su cui filtrano
        # list_sessions e mezzo sistema, cambiarla romperebbe i consumatori.
        # `session_type` e' l'informazione piu' fine, accanto e non al posto.
        if req.session_type and req.session_type != "coding_session":
            meta["session_type"] = req.session_type
        user = require_writable_user(req.user_id)
        if req.session_id:
            meta["session_id"] = req.session_id
            lock_key = f"coding_session:{user}:{req.session_id}"
        else:
            lock_key = f"coding_session:{user}:" + hashlib.md5(content.encode()).hexdigest()
        conn = get_pg_conn()
        try:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_lock(hashtext(%s))", (lock_key,))
                try:
                    if req.session_id:
                        existing = _existing_session_row(cur, req.session_id, user)
                        if existing:
                            # Il testo può essere cambiato (la seconda chiusura
                            # porta la conversazione più completa): si aggiorna,
                            # e update() rifà l'embedding.
                            memory.update(existing, text=content)
                            return {"results": [{"id": existing, "memory": content,
                                                 "event": "UPDATE"}]}
                    else:
                        existing = _recent_identical_session(cur, content, user)
                        if existing:
                            # Qui il testo è identico per definizione del match:
                            # non c'è nulla da riscrivere e nulla da riembeddare.
                            return {"results": [{"id": existing, "memory": content,
                                                 "event": "NOOP"}]}
                    return memory.add([{"role":"user","content":content}],
                                      user_id=user, metadata=meta, infer=False)
                finally:
                    cur.execute("SELECT pg_advisory_unlock(hashtext(%s))", (lock_key,))
        finally:
            conn.close()
    except HTTPException: raise
    except Exception: print(traceback.format_exc()); raise HTTPException(500, "internal server error")

@router.get("/v1/sessions/")
def list_sessions(user_id: str = "", project: Optional[str] = None, limit: int = 20):
    try:
        conn = get_pg_conn(); cur = conn.cursor()
        # mem0 v2 flattens metadata keys to the top level of payload
        where = "payload->>'type' = 'coding_session' AND payload->>'user_id' = %s"
        params: list = [norm_user(user_id, project_filtered=True)]
        if project:
            where += " AND payload->>'project' = %s"; params.append(project.strip().lower())
        cur.execute(f"""SELECT id, payload->>'data',
                payload->>'project', payload->'tags', payload->>'source_ui', payload->>'created_at',
                payload->>'session_id'
            FROM mem0_memories WHERE {where}
            ORDER BY payload->>'created_at' DESC LIMIT %s""", params + [limit])
        rows = cur.fetchall(); cur.close(); conn.close()
        return {"results": _project_visible([
            {"id": str(r[0]), "memory": r[1],
             "metadata": {"project": r[2], "tags": r[3], "source_ui": r[4],
                          "session_id": r[6]},
             "created_at": r[5]} for r in rows])}
    except HTTPException: raise
    except Exception: raise HTTPException(500, "internal server error")

class SessionPatch(BaseModel):
    project: str

_SESSION_PREFIX_RE = re.compile(r"^\[Coding session — [^\]]*\]")

@router.patch("/v1/sessions/{session_id}")
def update_session_project(session_id: str, req: SessionPatch):
    """Re-tag a coding session to another project (also fixes the
    '[Coding session — X]' prefix inside the stored text).

    Il testo si riscrive con memory.update(), non con una UPDATE in SQL.

    PERCHE' (misurato 2026-08-01): la versione in SQL cambiava `data` dentro il
    payload e basta. Il vettore restava quello del testo vecchio e
    `payload->>'hash'` pure — su 145 sessioni in archivio una aveva gia' l'hash
    disallineato, ed e' passata da qui. Un hash stantio non e' cosmetico: e' il
    campo su cui verrebbe naturale deduplicare, e mente in silenzio. Il vettore
    stantio e' peggio: la riga continua a rispondere nella ricerca semantica al
    prefisso di progetto che non ha piu'.

    La riscrittura del prefisso si fa in Python invece che con regexp_replace
    perche' ora serve comunque il testo nuovo da passare a update(): farlo due
    volte, una in SQL e una qui, e' il modo in cui le due versioni divergono.
    """
    proj = req.project.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", proj):
        raise HTTPException(422, "project: lowercase slug (letters/digits/._-)")
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("""SELECT payload->>'data', payload->>'user_id' FROM mem0_memories
                           WHERE id::text = %s AND payload->>'type' = 'coding_session'""",
                        (session_id,))
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        raise HTTPException(404, "session not found")
    _actor().ensure_write(norm_user(row[1] or ""))
    nuovo = _SESSION_PREFIX_RE.sub(f"[Coding session — {proj}]", row[0] or "")
    try:
        # update() rigenera embedding e hash, e fonde i metadata: il progetto
        # nuovo e il testo nuovo restano coerenti fra loro e col vettore.
        memory.update(session_id, text=nuovo, metadata={"project": proj})
    except Exception:
        print(traceback.format_exc()); raise HTTPException(500, "internal server error")
    return {"status": "updated", "id": session_id, "project": proj}

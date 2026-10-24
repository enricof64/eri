"""Ingest schedule and internal routes for the other services (/v1/settings/ingest, /v1/internal)."""

import json
import re
from brain_core.auth.deps import require_admin as admin_only
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from .config import conn_catalog
from .store import get_pg_conn
from .identity import known_users, registry, require_service
from .services import _with_env

router = APIRouter()

# ── Impostazioni di impianto ────────────────────────────────────────────────
# L'orario dell'ingest stava cablato nel codice (`interval, hours=6`), poi in una
# variabile d'ambiente. Nessuna delle due si cambia senza toccare il server:
# la prima vuole una ricostruzione dell'immagine, la seconda una modifica al
# compose e la ricreazione del container. Per un orario e' troppo.

INGEST_HOUR_DEFAULT = "1"
_ORE_VALIDE = re.compile(r"^(?:[01]?\d|2[0-3])(?:,(?:[01]?\d|2[0-3]))*$")


def _ingest_settings() -> dict:
    """Impostazioni dell'ingest, con i default se non e' mai stato configurato."""
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT value FROM brain_settings WHERE key='ingest'")
            row = cur.fetchone()
    finally:
        conn.close()
    cfg = (row[0] if row else None) or {}
    return {"hour": str(cfg.get("hour") or INGEST_HOUR_DEFAULT)}


class IngestSettings(BaseModel):
    hour: str


@router.get("/v1/settings/ingest")
def get_ingest_settings(act = Depends(admin_only)):
    return _ingest_settings()


@router.patch("/v1/settings/ingest")
def patch_ingest_settings(req: IngestSettings, act = Depends(admin_only)):
    """L'ora dell'ingest notturno. Accetta anche "1,13" per piu' cicli.

    La validazione e' qui e non solo nell'interfaccia: un valore storto
    scritto via API farebbe morire lo scheduler di mem0-ingest all'avvio, e il
    guasto si vedrebbe solo il giorno dopo quando l'ingest non e' partito.
    Rifiutare subito con 422 costa un errore leggibile invece di una giornata
    senza indicizzazione.
    """
    ore = (req.hour or "").strip().replace(" ", "")
    if not _ORE_VALIDE.match(ore):
        raise HTTPException(422, "hour: interi 0-23 separati da virgola, es. \"1\" o \"1,13\"")
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("INSERT INTO brain_settings(key,value) VALUES('ingest',%s) "
                        "ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()",
                        (json.dumps({"hour": ore}),))
        conn.commit()
    finally:
        conn.close()
    return {"status": "saved", "hour": ore}


@router.get("/v1/internal/settings/ingest")
def internal_ingest_settings(act = Depends(require_service)):
    """Come sopra, ma per mem0-ingest, che non e' un amministratore.

    Stessa protezione di /v1/internal/connections: il token di servizio nel
    middleware, piu' il blocco in nginx su tutto /api/v1/internal/.
    """
    return _ingest_settings()


@router.get("/v1/internal/connections/{service}")
def internal_connections(service: str, act = Depends(require_service)):
    """Credenziali **in chiaro** di un connettore, per ogni utente che lo ha
    configurato. Serve a mem0-ingest, che deve poterle usare davvero.

    Protetto dal token di servizio (REST_AUTH, middleware) e **bloccato in
    nginx**: la dashboard proxya tutto /api/ iniettando quel token, quindi senza
    un `location /api/v1/internal/ { return 404; }` un browser sulla LAN
    leggerebbe qui ogni segreto in chiaro.
    """
    if service not in conn_catalog.CONNECTORS:
        raise HTTPException(404, f"unknown connector: {service}")
    reg = registry(force=True)
    scope = conn_catalog.CONNECTORS[service]["scope"]
    if scope == conn_catalog.SCOPE_SHARED:
        return {"service": service, "scope": scope,
                "config": _with_env(service, reg["shared"].get(service, {}))}
    out = {}
    if conn_catalog.is_multi(service):
        # Più account per persona: {user: {"instances": {id: config efficace}}}.
        # Nessun ripiego d'ambiente: un connettore multi nasce nel registro.
        for (uid, key), cfg in reg["services"].items():
            base, iid = conn_catalog.split_key(key)
            if base == service and iid and cfg and uid in known_users():
                out.setdefault(uid, {"instances": {}})["instances"][iid] = \
                    conn_catalog.resolve(service, cfg)
        return {"service": service, "scope": scope, "multi": True, "users": out}
    for (uid, svc), cfg in reg["services"].items():
        if svc == service and uid in known_users() and cfg:
            out[uid] = dict(cfg)
    # L'utente primario eredita quanto era finora nelle variabili d'ambiente, così
    # un'installazione esistente continua a funzionare senza riconfigurare nulla.
    primary = reg["primary"]
    env_cfg = _with_env(service, reg["services"].get((primary, service), {}))
    if env_cfg and primary not in out:
        out[primary] = env_cfg
    return {"service": service, "scope": scope, "users": out}

class DistilledPurgeRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=64)
    source: str = Field(min_length=1, max_length=40)
    doc_id: str = Field(min_length=1, max_length=2048)

@router.post("/v1/internal/distilled/purge")
def internal_purge_distilled(req: DistilledPurgeRequest, act = Depends(require_service)):
    """Cancella le memorie DISTILLATE da un documento per un (ex) proprietario.

    La chiama mem0-ingest quando un documento cambia proprietario (o finisce in
    quarantena): la copia RAG del proprietario precedente si cancellava gia', i
    fatti che il distillatore ne aveva estratto no — restavano nel suo scope,
    leggibili da chi lo condivide (audit 2026-10-11, finding 26). Tocca solo
    righe `distilled` di quella sorgente e di quel documento: mai una memoria
    scritta a mano. Rotta interna: solo token di servizio (`require_service`)
    e blocco nginx su /api/v1/internal/.
    """
    user = (req.user_id or "").strip().lower()
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("DELETE FROM mem0_memories WHERE payload->>'user_id' = %s "
                        "AND payload->>'source' = %s AND payload->>'source_doc_id' = %s "
                        "AND payload->>'distilled' = 'true' RETURNING id",
                        (user, req.source, req.doc_id))
            deleted = cur.rowcount
    finally:
        conn.close()
    return {"deleted": deleted, "user_id": user, "source": req.source, "doc_id": req.doc_id}

"""Ingest schedule and internal routes for the other services (/v1/settings/ingest, /v1/internal)."""

import json
import re
from typing import Optional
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


# ── Limiti dell'estrazione dai documenti (brain-assist, SPEC §120) ─────────
# L'owner li cambia nella dashboard «Sistema»; brain-assist li legge da
# /v1/internal/settings/extract con una cache di 60s (assist/extract_limits.py)
# e, se la chiave non e' impostata o mem0-api non risponde, usa l'ambiente
# (EXTRACT_MAX_DOCS, EXTRACT_MAX_TOKENS_DOC) poi i default incorporati.

EXTRACT_DEFAULTS = {"max_docs": 200, "max_tokens_doc": 24_000}
EXTRACT_CLAMP = {"max_docs": (1, 500), "max_tokens_doc": (1_000, 100_000)}


def _extract_settings_raw() -> dict:
    """Solo le chiavi effettivamente impostate (assenti = usa env/default)."""
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT value FROM brain_settings WHERE key='extract'")
            row = cur.fetchone()
    finally:
        conn.close()
    cfg = (row[0] if row else None) or {}
    out = {}
    for k in EXTRACT_DEFAULTS:
        v = cfg.get(k)
        if v is not None:
            out[k] = int(v)
    return out


def _save_extract_settings(doc: dict) -> None:
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("INSERT INTO brain_settings(key,value) VALUES('extract',%s) "
                        "ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()",
                        (json.dumps(doc),))
        conn.commit()
    finally:
        conn.close()


class ExtractSettings(BaseModel):
    max_docs: Optional[int] = None
    max_tokens_doc: Optional[int] = None


@router.get("/v1/settings/extract")
def get_extract_settings(act = Depends(admin_only)):
    cfg = _extract_settings_raw()
    return {"max_docs": cfg.get("max_docs"), "max_tokens_doc": cfg.get("max_tokens_doc"),
            "defaults": EXTRACT_DEFAULTS}


@router.patch("/v1/settings/extract")
def patch_extract_settings(req: ExtractSettings, act = Depends(admin_only)):
    """Limiti del job di estrazione dai documenti.

    Ogni campo e' indipendente: assente nel body = resta com'e', `null` =
    cancella (torna a env/default), un intero fuori range = 422 subito — un
    valore storto scritto via API sbloccherebbe (o bloccherebbe) il job in
    silenzio finche' qualcuno non se ne accorgesse.
    """
    doc = _extract_settings_raw()
    for k in ("max_docs", "max_tokens_doc"):
        if k not in req.model_fields_set:
            continue
        v = getattr(req, k)
        if v is None:
            doc.pop(k, None)
            continue
        lo, hi = EXTRACT_CLAMP[k]
        if not (lo <= v <= hi):
            raise HTTPException(422, f"{k}: intero tra {lo} e {hi}")
        doc[k] = v
    _save_extract_settings(doc)
    return {"status": "saved", "max_docs": doc.get("max_docs"), "max_tokens_doc": doc.get("max_tokens_doc"),
            "defaults": EXTRACT_DEFAULTS}


@router.get("/v1/internal/settings/extract")
def internal_extract_settings(act = Depends(require_service)):
    """Come /v1/internal/settings/ingest, ma per i limiti dell'estrazione:
    solo le chiavi impostate, consumato da brain-assist (assist/extract_limits.py)."""
    return _extract_settings_raw()


# ── Finestra di contesto della chat (brain-assist, SPEC §34) ─────────────
# L'owner la regola in «Sistema > Modelli»; brain-assist la legge da
# /v1/internal/settings/context ogni minuto (assist/context.py: refresh_settings).
# Una chiave assente = vale l'ambiente (CONTEXT_MAX_TOKENS, ...), poi i default.
# Il margine e la soglia sono in percentuale intera.

CONTEXT_DEFAULTS = {"max_tokens": 131072, "max_tokens_cloud": 262144, "margin_pct": 15,
                    "margin_cloud_pct": 0, "condense_at_pct": 80}
CONTEXT_CLAMP = {"max_tokens": (1024, 1_000_000), "max_tokens_cloud": (1024, 1_000_000),
                 "margin_pct": (0, 50), "margin_cloud_pct": (0, 50), "condense_at_pct": (30, 95)}


def _context_settings_raw() -> dict:
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT value FROM brain_settings WHERE key='context'")
            row = cur.fetchone()
    finally:
        conn.close()
    cfg = (row[0] if row else None) or {}
    return {k: int(cfg[k]) for k in CONTEXT_DEFAULTS if cfg.get(k) is not None}


class ContextSettings(BaseModel):
    max_tokens: Optional[int] = None
    max_tokens_cloud: Optional[int] = None
    margin_pct: Optional[int] = None
    margin_cloud_pct: Optional[int] = None
    condense_at_pct: Optional[int] = None


def _context_view(doc: dict) -> dict:
    return {**{k: doc.get(k) for k in CONTEXT_DEFAULTS}, "defaults": CONTEXT_DEFAULTS,
            "limits": {k: list(v) for k, v in CONTEXT_CLAMP.items()}}


@router.get("/v1/settings/context")
def get_context_settings(act = Depends(admin_only)):
    return _context_view(_context_settings_raw())


@router.patch("/v1/settings/context")
def patch_context_settings(req: ContextSettings, act = Depends(admin_only)):
    """Come /v1/settings/extract: ogni campo e' indipendente, assente = invariato,
    `null` = torna all'ambiente/default, fuori range = 422."""
    doc = _context_settings_raw()
    for k in CONTEXT_DEFAULTS:
        if k not in req.model_fields_set:
            continue
        v = getattr(req, k)
        if v is None:
            doc.pop(k, None)
            continue
        lo, hi = CONTEXT_CLAMP[k]
        if not (lo <= v <= hi):
            raise HTTPException(422, f"{k}: intero tra {lo} e {hi}")
        doc[k] = v
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("INSERT INTO brain_settings(key,value) VALUES('context',%s) "
                        "ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()",
                        (json.dumps(doc),))
        conn.commit()
    finally:
        conn.close()
    return {"status": "saved", **_context_view(doc)}


@router.get("/v1/internal/settings/context")
def internal_context_settings(act = Depends(require_service)):
    """Solo le chiavi impostate, per brain-assist (assist/context.py)."""
    return _context_settings_raw()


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

def _missing_now(key: str, eff: dict) -> list:
    """Required fields with no value AND no default: a field with a default
    (embeddings `dims` = 1024) is what the consumer uses when it is unset."""
    return [f["label"] for f in conn_catalog.CONNECTORS.get(key, {}).get("fields", [])
            if f["required"] and not (eff or {}).get(f["key"]) and not f.get("default")]


@router.get("/v1/internal/integrations")
def internal_integrations(user_id: str, act = Depends(require_service)):
    """Stato della configurazione di un utente: connessioni, credenziali mancanti, sorgenti d'ingest.

    Per brain-assist /v1/integrations che lo aggrega: solo booleani, nessun valore
    di configurazione. Rotta interna: token di servizio + blocco nginx su /api/v1/internal/.
    """
    uid = (user_id or "").strip().lower()
    if uid not in known_users():
        raise HTTPException(404, f"user '{uid}' not found")

    reg = registry(force=True)
    catalog = conn_catalog.catalog()

    # Leggi lo stato dell'ingest
    ingest_rows = {}
    conn = None
    try:
        conn = get_pg_conn()
        with conn, conn.cursor() as cur:
            cur.execute("SELECT source, status, details FROM ingest_source_status")
            for source, status, details in cur.fetchall():
                try:
                    details_dict = json.loads(details) if isinstance(details, str) else (details or {})
                except (json.JSONDecodeError, TypeError):
                    details_dict = {}
                ingest_rows[source] = {"status": status, "details": details_dict}
    except Exception:
        ingest_rows = {}
    finally:
        if conn is not None:
            conn.close()

    connectors = []
    for key, meta in catalog.items():
        scope = meta["scope"]

        # Determina se c'è una riga e che campi mancano
        row = False
        missing = []
        env = False

        if scope == conn_catalog.SCOPE_SHARED:
            # Connettore condiviso
            cfg = reg["shared"].get(key, {})
            row = any(v not in ("", None) for v in cfg.values())
            eff = _with_env(key, cfg)
            env = any(k not in cfg or cfg.get(k) in ("", None) for k in eff)
            missing = _missing_now(key, eff) if eff else []
        elif conn_catalog.is_multi(key):
            # Multi-account per utente
            instances = []
            for (u, k), cfg in reg["services"].items():
                base, iid = conn_catalog.split_key(k)
                if base == key and iid and cfg and u == uid:
                    instances.append(cfg)
            row = bool(instances)
            if instances:
                missing_sets = [set(_missing_now(key, cfg)) for cfg in instances]
                missing = sorted(set().union(*missing_sets)) if missing_sets else []
            env = False
        else:
            # Single-account per utente
            cfg = reg["services"].get((uid, key), {})
            row = any(v not in ("", None) for v in cfg.values())
            primary = uid == reg["primary"]
            if primary:
                eff = _with_env(key, cfg)
                env = any(k not in cfg or cfg.get(k) in ("", None) for k in eff)
                missing = _missing_now(key, eff) if eff else []
            else:
                eff = {k: v for k, v in cfg.items() if v not in ("", None)}
                env = False
                missing = _missing_now(key, eff) if eff else []

        # Ingest status
        source = conn_catalog.source_name(key)
        ingest = None
        if source in ingest_rows:
            st = ingest_rows[source]
            details_dict = st.get("details", {})
            ingest = {
                "status": st.get("status"),
                "last_completed_at": details_dict.get("last_completed_at"),
                "error": bool(details_dict.get("last_error"))
            }

        connectors.append({
            "key": key,
            "label": meta.get("label"),
            "icon": meta.get("icon"),
            "scope": scope,
            "category": meta.get("category"),
            "consumers": meta.get("consumers", []),
            "provided_by": meta.get("provided_by", ""),
            "reuses": meta.get("reuses", ""),
            "source": source,
            "row": row,
            "missing": missing,
            "env": env,
            "ingest": ingest
        })

    # «Connect Google» (SPEC §310): counts only, never an account, e-mail or token
    google = {"available": False, "accounts": 0, "needs_reauth": 0, "errors": 0}
    try:
        from . import google_api, google_store
        google["available"] = google_api.available()
        ov = google_store.sync_overview(uid)
        google.update(accounts=ov["accounts"], needs_reauth=ov["needs_reauth"], errors=ov.get("errors", 0))
    except Exception:
        pass
    return {"user_id": uid, "primary": reg["primary"], "connectors": connectors, "google": google}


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

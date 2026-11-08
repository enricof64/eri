"""Connector catalog and shared (server-wide) connectors (/v1/connectors, /v1/services)."""

import json
import os
from brain_core import connector_crypto as _cc
from brain_core.auth.deps import require_actor as any_actor, require_admin as admin_only
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import Any, Dict
from .config import conn_catalog
from .store import get_pg_conn
from .identity import _actor_dict, _refuse_if_locked, _seal_row, registry
from .services import _with_env

router = APIRouter()

@router.get("/v1/connectors")
def list_connectors(act = Depends(any_actor)):
    """Catalogo dei connettori disponibili. La UI si disegna da qui: aggiungere
    un servizio al progetto non richiede di toccare il frontend."""
    out = {}
    for key, c in conn_catalog.CONNECTORS.items():
        entry = {k: v for k, v in c.items() if k != "env"}
        entry["key"] = key
        # Quali campi arrivano oggi dall'ambiente: la UI lo dice all'utente,
        # invece di mostrare un campo vuoto per un connettore che funziona.
        entry["env_fallback"] = sorted(k for k, var in (c.get("env") or {}).items()
                                       if conn_catalog.getenv(var))
        out[key] = entry
    return {"connectors": out, "actor": _actor_dict(act),
            "derived_sources": sorted(conn_catalog.DERIVED_SOURCES)}

class SharedServicePut(BaseModel):
    config: Dict[str, Any]

@router.get("/v1/services/{service}")
def get_shared_service(service: str, act = Depends(admin_only)):
    """Configurazione di un connettore condiviso (una istanza per tutti)."""
    c = conn_catalog.CONNECTORS.get(service)
    if not c or c["scope"] != conn_catalog.SCOPE_SHARED:
        raise HTTPException(404, f"'{service}' is not a shared connector")
    cfg = registry(force=True)["shared"].get(service, {})
    return {"service": service, "config": conn_catalog.mask(service, cfg),
            "missing": conn_catalog.missing_required(service, _with_env(service, cfg))}

@router.patch("/v1/services/{service}")
def patch_shared_service(service: str, req: SharedServicePut, act = Depends(admin_only)):
    c = conn_catalog.CONNECTORS.get(service)
    if not c or c["scope"] != conn_catalog.SCOPE_SHARED:
        raise HTTPException(404, f"'{service}' is not a shared connector")
    problems = conn_catalog.validate(service, req.config)
    if problems:
        raise HTTPException(422, "; ".join(problems))
    current = dict(registry(force=True)["shared"].get(service, {}))
    _refuse_if_locked([service], shared=True)
    for k, v in req.config.items():
        if v == "" or v is None:
            current.pop(k, None)
        else:
            current[k] = v
    sealed = _seal_row(_cc.SHARED_OWNER, service, current)
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            if not current:
                cur.execute("DELETE FROM brain_service_config WHERE service=%s", (service,))
            else:
                cur.execute("INSERT INTO brain_service_config(service,config) VALUES(%s,%s) "
                            "ON CONFLICT(service) DO UPDATE SET config=EXCLUDED.config, updated_at=now()",
                            (service, json.dumps(sealed)))
        conn.commit()
    finally:
        conn.close()
    registry(force=True)
    return {"status": "saved", "service": service, "keys": sorted(current)}

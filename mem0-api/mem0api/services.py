"""Per-person connector configuration and instances (/v1/users/{user_id}/services)."""

import asyncio
import httpx
import json
import os
from brain_core.auth.deps import self_or_admin as self_or_admin_dep
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import Any, Dict, Optional
from .config import conn_catalog
from .store import get_pg_conn
from .identity import (
    _actor_dict,
    _lc,
    _refuse_if_locked,
    _seal_row,
    known_users,
    norm_user,
    registry,
)
from .audit import _audit, _audit_view

router = APIRouter()

class ServicePut(BaseModel):
    config: Dict[str, Any]

@router.get("/v1/users/{user_id}/services")
def list_user_services(user_id: str, act = Depends(self_or_admin_dep())):
    """Collegamenti personali di un utente. Ogni persona vede e modifica i propri;
    l'amministratore quelli di chiunque. I segreti escono sempre mascherati, anche
    per l'amministratore: la UI non ha mai bisogno del valore in chiaro."""
    uid = norm_user(user_id)
    reg = registry(force=True)
    # mem0-api vede solo il proprio ambiente: le credenziali di Immich, Wearables
    # e HiNotes vivono in mem0-ingest, quindi _with_env() da qui non le trova e
    # un connettore perfettamente funzionante risulterebbe "non configurato".
    # L'unica prova affidabile è che la sorgente abbia davvero girato.
    running = _sources_that_ran()
    out = {}
    for key, c in conn_catalog.catalog(conn_catalog.SCOPE_PER_USER).items():
        if c.get("multi"):
            out[key] = _instances_view(reg, uid, key)
            continue
        cfg = reg["services"].get((uid, key), {})
        primary = uid == reg["primary"]
        effective = _with_env(key, cfg) if primary else dict(cfg)
        # Server environment and a source that ran describe the instance's own
        # (primary) account only: for anyone else a per-user connector without
        # a registry row of their own is simply not configured.
        env_only = primary and not cfg and conn_catalog.source_name(key) in running
        # Si espone la configurazione *efficace*, non solo la riga di registro:
        # altrimenti un campo che arriva dall'ambiente appare vuoto nella UI e
        # sembra da riempire, quando in realtà è già attivo.
        out[key] = {"config": conn_catalog.mask(key, effective),
                    "locked": list(reg.get("locked", {}).get((uid, key), [])),
                    "configured": bool(effective) or env_only,
                    "from_env": sorted(k for k in effective if k not in (cfg or {})),
                    "elsewhere": env_only,
                    "missing": [] if env_only else conn_catalog.missing_required(key, effective)}
    # Righe salvate per servizi non più nel catalogo: mostrarle invece di
    # nasconderle, altrimenti restano credenziali orfane invisibili.
    for (u, svc), cfg in reg["services"].items():
        if u == uid and svc not in out and not conn_catalog.split_key(svc)[1]:
            out[svc] = {"config": conn_catalog.mask(svc, cfg), "configured": True,
                        "from_env": [], "missing": [], "unknown": True}
    _audit_view(act, uid, "services")
    return {"user_id": uid, "services": out, "actor": _actor_dict(act)}

@router.put("/v1/users/{user_id}/services/{service}")
def put_user_service(user_id: str, service: str, req: ServicePut,
                     act = Depends(self_or_admin_dep())):
    """Sostituzione integrale — nella UI serve solo a scollegare (config vuota).
    Per aggiornare usare PATCH: qui un campo omesso viene cancellato."""
    uid = norm_user(user_id)
    if uid not in known_users():
        raise HTTPException(404, f"user '{uid}' not found")
    problems = conn_catalog.validate(service, req.config) if req.config else []
    if problems:
        raise HTTPException(422, "; ".join(problems))
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            if not req.config:
                cur.execute("DELETE FROM brain_user_services WHERE user_id=%s AND service=%s", (uid, service))
            else:
                cur.execute("INSERT INTO brain_user_services VALUES(%s,%s,%s) "
                            "ON CONFLICT(user_id,service) DO UPDATE SET config=EXCLUDED.config",
                            (uid, service, json.dumps(_seal_row(uid, service, req.config))))
        conn.commit()
    finally:
        conn.close()
    registry(force=True)
    _audit(act, uid, "service.unlink" if not req.config else "service.replace", service=service,
           keys=sorted(req.config or {}))
    return {"status": "saved", "user_id": uid, "service": service}

@router.patch("/v1/users/{user_id}/services/{service}")
def patch_user_service(user_id: str, service: str, req: ServicePut,
                       act = Depends(self_or_admin_dep())):
    """Merge-update. PUT cannot be used by the dashboard for anything holding a
    secret: GET masks tokens, so a round-trip would write the mask back and
    destroy the credential. Here only the keys present in the body are touched,
    and an empty string means 'remove this key'."""
    uid = norm_user(user_id)
    if uid not in known_users():
        raise HTTPException(404, f"user '{uid}' not found")
    problems = conn_catalog.validate(service, req.config)
    if problems:
        raise HTTPException(422, "; ".join(problems))
    current = dict(registry(force=True)["services"].get((uid, service), {}))
    _refuse_if_locked([(uid, service)])
    for k, v in req.config.items():
        if v == "" or v is None:
            current.pop(k, None)
        else:
            current[k] = v
    sealed = _seal_row(uid, service, current)
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            if not current:
                cur.execute("DELETE FROM brain_user_services WHERE user_id=%s AND service=%s", (uid, service))
            else:
                cur.execute("INSERT INTO brain_user_services VALUES(%s,%s,%s) "
                            "ON CONFLICT(user_id,service) DO UPDATE SET config=EXCLUDED.config",
                            (uid, service, json.dumps(sealed)))
        conn.commit()
    finally:
        conn.close()
    registry(force=True)
    _audit(act, uid, "service.update", service=service, keys=sorted(req.config))
    return {"status": "saved", "user_id": uid, "service": service, "keys": sorted(current)}

@router.post("/v1/users/{user_id}/services/{service}/test")
async def test_user_service(user_id: str, service: str, act = Depends(self_or_admin_dep())):
    """Pulsante «Prova» dei moduli collegati: UNA richiesta autenticata, quella
    che il connettore dichiara (`probe`, brain_core), con la configurazione
    salvata. Risponde solo esito e codice HTTP, mai il corpo: il pulsante serve
    a sapere se URL e chiave funzionano, non a leggere il servizio da qui.
    Nessun redirect seguito. URL vuoto = istanza del server, che conosce solo
    il servizio che la usa (brain-assist, media-agent): non si prova da qui."""
    uid = norm_user(user_id)
    c = conn_catalog.CONNECTORS.get(service)
    if not c or c["scope"] != conn_catalog.SCOPE_PER_USER:
        raise HTTPException(404, f"'{service}' is not a per-user connector")
    _audit(act, uid, "service.test", service=service)
    inst = conn_catalog.instance(service) if hasattr(conn_catalog, "instance") else None
    if inst is None or not c.get("testable"):
        raise HTTPException(422, f"'{service}' cannot be tested", headers={"X-Error-Code": "connector.not_testable"})
    reg = registry()       # a save refreshes it (PATCH forces the reload)
    cfg = reg["services"].get((uid, service), {})
    effective = _with_env(service, cfg) if uid == reg["primary"] else dict(cfg)
    req = inst.probe(effective)
    if not req:
        return {"ok": False, "status": None, "reason": "incomplete"}
    if not str(req.get("url", "")).startswith(("http://", "https://")):
        return {"ok": False, "status": None, "reason": "bad_url"}
    try:
        async with httpx.AsyncClient(timeout=8, follow_redirects=False) as cl:
            r = await cl.request(req.get("method", "GET"), req["url"], headers=req.get("headers"),
                                 params=req.get("params"), json=req.get("json"))
    except httpx.HTTPError as e:
        return {"ok": False, "status": None, "reason": "unreachable", "error": type(e).__name__}
    try:
        body = r.json()
    except ValueError:
        body = r.text[:2000]
    ok = bool(inst.probe_ok(r.status_code, body))
    reason = "ok" if ok else ("rejected" if r.status_code in (401, 403) or 200 <= r.status_code < 300
                               else "failed")
    return {"ok": ok, "status": r.status_code, "reason": reason}

# ── Connettori a più istanze (es. più caselle email per persona) ───────────
# Una riga di brain_user_services per istanza, chiave `<service>:<id>` (id
# scelto dalla persona: `personale`, `lavoro`). Rotte separate da quelle a una
# riga: il PATCH storico resta identico per tutti gli altri connettori.

def _instances_of(reg: Dict[str, Any], uid: str, service: str) -> Dict[str, Dict[str, Any]]:
    out = {}
    for (u, key), cfg in reg["services"].items():
        if u != uid:
            continue
        base, iid = conn_catalog.split_key(key)
        if base == service and iid and cfg:
            out[iid] = dict(cfg)
    return dict(sorted(out.items()))

def _instances_view(reg: Dict[str, Any], uid: str, service: str) -> Dict[str, Any]:
    inst = _instances_of(reg, uid, service)
    return {"multi": True, "configured": bool(inst), "from_env": [], "missing": [],
            "config": {},
            "instances": {iid: {"config": conn_catalog.mask(service, cfg),
                                "missing": conn_catalog.missing_required(service, cfg)}
                          for iid, cfg in inst.items()}}

def _multi_or_404(service: str) -> None:
    c = conn_catalog.CONNECTORS.get(service)
    if not c or c["scope"] != conn_catalog.SCOPE_PER_USER or not c.get("multi"):
        raise HTTPException(404, f"'{service}' is not a multi-account connector")

def _instance_or_422(iid: str) -> str:
    iid = _lc(iid)
    if not conn_catalog.instance_id_ok(iid):
        raise HTTPException(422, "instance id: 1-32 lowercase letters, digits, '-' or '_'")
    return iid

def _write_service_rows(uid: str, rows: Dict[str, Optional[Dict[str, Any]]]) -> None:
    """{row key: config, or None to delete} in one transaction."""
    _refuse_if_locked([(uid, key) for key, cfg in rows.items() if cfg])
    rows = {key: (_seal_row(uid, key, cfg) if cfg else cfg) for key, cfg in rows.items()}
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            for key, cfg in rows.items():
                if not cfg:
                    cur.execute("DELETE FROM brain_user_services WHERE user_id=%s AND service=%s",
                                (uid, key))
                else:
                    cur.execute("INSERT INTO brain_user_services VALUES(%s,%s,%s) "
                                "ON CONFLICT(user_id,service) DO UPDATE SET config=EXCLUDED.config",
                                (uid, key, json.dumps(cfg)))
        conn.commit()
    finally:
        conn.close()
    registry(force=True)

@router.get("/v1/users/{user_id}/services/{service}/instances")
def list_service_instances(user_id: str, service: str, act = Depends(self_or_admin_dep())):
    """Le istanze di un connettore multi-account di una persona (segreti mascherati)."""
    uid = norm_user(user_id)
    _multi_or_404(service)
    _audit_view(act, uid, f"services/{service}")
    return {"user_id": uid, "service": service, **_instances_view(registry(force=True), uid, service)}

@router.patch("/v1/users/{user_id}/services/{service}/instances/{instance}")
def patch_service_instance(user_id: str, service: str, instance: str, req: ServicePut,
                           act = Depends(self_or_admin_dep())):
    """Crea o aggiorna UNA istanza (merge come il PATCH dei connettori: chiave
    omessa = invariata, stringa vuota = rimossa). Un campo `exclusive` (es.
    `default`) messo a vero si spegne nelle altre istanze della persona."""
    uid = norm_user(user_id)
    if uid not in known_users():
        raise HTTPException(404, f"user '{uid}' not found")
    _multi_or_404(service)
    iid = _instance_or_422(instance)
    problems = conn_catalog.validate(service, req.config)
    if problems:
        raise HTTPException(422, "; ".join(problems))
    reg = registry(force=True)
    existing = _instances_of(reg, uid, service)
    meta = conn_catalog.CONNECTORS[service]
    if iid not in existing and len(existing) >= int(meta.get("max_instances") or 10):
        raise HTTPException(422, f"at most {meta.get('max_instances')} {service} accounts per person",
                            headers={"X-Error-Code": "connector.too_many"})
    current = dict(existing.get(iid, {}))
    for k, v in req.config.items():
        if v == "" or v is None:
            current.pop(k, None)
        else:
            current[k] = v
    rows: Dict[str, Optional[Dict[str, Any]]] = {conn_catalog.instance_key(service, iid): current or None}
    for f in meta.get("exclusive") or []:
        if str(current.get(f, "")).strip().lower() in ("1", "true", "si", "yes"):
            for other, cfg in existing.items():
                if other != iid and str(cfg.get(f, "")).strip().lower() in ("1", "true", "si", "yes"):
                    rows[conn_catalog.instance_key(service, other)] = {**cfg, f: "false"}
    _write_service_rows(uid, rows)
    _audit(act, uid, "instance.update", service=service, instance=iid, keys=sorted(req.config))
    return {"status": "saved", "user_id": uid, "service": service, "instance": iid,
            "keys": sorted(current)}

@router.delete("/v1/users/{user_id}/services/{service}/instances/{instance}")
def delete_service_instance(user_id: str, service: str, instance: str,
                            act = Depends(self_or_admin_dep())):
    uid = norm_user(user_id)
    _multi_or_404(service)
    iid = _instance_or_422(instance)
    if iid not in _instances_of(registry(force=True), uid, service):
        raise HTTPException(404, f"no {service} account '{iid}'")
    _write_service_rows(uid, {conn_catalog.instance_key(service, iid): None})
    _audit(act, uid, "instance.delete", service=service, instance=iid)
    return {"status": "deleted", "user_id": uid, "service": service, "instance": iid}

@router.post("/v1/users/{user_id}/services/{service}/instances/{instance}/test")
async def test_service_instance(user_id: str, service: str, instance: str,
                                act = Depends(self_or_admin_dep())):
    """Pulsante «Prova» di un'istanza: il connettore verifica le credenziali
    SALVATE con il proprio protocollo (`check`, es. login IMAP e SMTP e
    logout). Solo esito, mai testo del server né segreti."""
    uid = norm_user(user_id)
    _multi_or_404(service)
    iid = _instance_or_422(instance)
    cfg = _instances_of(registry(), uid, service).get(iid)
    if cfg is None:
        raise HTTPException(404, f"no {service} account '{iid}'")
    inst = conn_catalog.instance(service)
    try:
        res = await asyncio.wait_for(inst.check(cfg), timeout=30) if inst else None
    except asyncio.TimeoutError:
        res = {"ok": False, "reason": "unreachable"}
    if res is None:
        raise HTTPException(422, f"'{service}' cannot be tested",
                            headers={"X-Error-Code": "connector.not_testable"})
    allowed = {"ok", "reason", "imap", "smtp", "missing", "status"}
    out = {k: v for k, v in dict(res).items() if k in allowed}
    _audit(act, uid, "instance.test", service=service, instance=iid, ok=bool(out.get("ok")))
    return out

def _sources_that_ran() -> set:
    """Sorgenti che hanno scritto almeno uno stato di ingest: la prova che il
    connettore è configurato da qualche parte, ovunque stiano le credenziali."""
    try:
        conn = get_pg_conn()
        with conn.cursor() as cur:
            cur.execute("SELECT source FROM ingest_source_status")
            return {r[0] for r in cur.fetchall()}
    except Exception:
        return set()
    finally:
        try: conn.close()
        except Exception: pass

def _with_env(service: str, cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Vista effettiva: registro davanti, ambiente dietro. È l'ordine che rende
    indolore la migrazione — un deployment esistente continua a funzionare e si
    sposta sulla UI un connettore alla volta."""
    merged = {}
    for k, var in (conn_catalog.CONNECTORS.get(service, {}).get("env") or {}).items():
        v = conn_catalog.getenv(var)
        if v:
            merged[k] = v
    merged.update({k: v for k, v in (cfg or {}).items() if v not in ("", None)})
    return merged

# SPDX-License-Identifier: AGPL-3.0-only
"""Save-and-verify for the secret card (docs/design/2026-11-17-conversational-setup.md §9-§10).

`POST /v1/users/{user_id}/services/{service}/connect` and the administrator's
`POST /v1/services/{service}/connect` take the values a person typed into a card,
check the connection with the connector's own probe, save them sealed ONLY if the
check passes, and answer with a CLOSED outcome: `{status, count?}`.

Why a new route: `/check` (test before saving) covers mailboxes only, `/test` needs the
row already saved, and the shared PATCH has no test at all.

Rules that make it safe to put a model in front of it:
- the body is read by hand: a FastAPI 422 would send the input back, secrets included;
- a blank value means «keep what is stored», never «remove» (the card cannot erase a secret);
- the answer is built from an enum and one whitelisted integer, never from server text,
  an exception or the request;
- nothing is written unless the check says `connected`, or the connector cannot be tested
  (`saved_unverified`, said honestly);
- the URL is the one in THIS request, vetted by the connector SSRF guard.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

import httpx
from brain_core.auth.deps import require_actor, require_admin
from fastapi import APIRouter, Depends, HTTPException, Request

from . import connector_guard as _cg
from .audit import _audit
from .config import conn_catalog
from .identity import known_users, norm_user, registry
from . import services as _svc
from . import shared_services as _shared

router = APIRouter()

STATUSES = ("connected", "auth_failed", "unreachable", "wrong_url", "blocked", "timeout",
            "failed", "saved_unverified")
_COUNT_MAX = 10 ** 9
_MAX_FIELDS = 40
_MAX_VALUE = 4000


async def _read(request: Request) -> Dict[str, Any]:
    """{config: {...}, instance?: str}, checked by hand (no 422 echo of the input)."""
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = None
    cfg = body.get("config") if isinstance(body, dict) else None
    if not isinstance(cfg, dict) or not cfg or len(cfg) > _MAX_FIELDS:
        raise HTTPException(422, 'expected {"config": {...}}')
    clean: Dict[str, str] = {}
    for k, v in cfg.items():
        if not isinstance(k, str) or not isinstance(v, (str, int, float, bool)) or len(str(v)) > _MAX_VALUE:
            raise HTTPException(422, "invalid field value")
        if str(v) != "":              # blank = keep what is stored
            clean[k] = str(v)
    inst = body.get("instance") if isinstance(body.get("instance"), str) else ""
    return {"config": clean, "instance": inst}


def _outcome(status: str, count: Optional[int] = None) -> Dict[str, Any]:
    out: Dict[str, Any] = {"status": status if status in STATUSES else "failed"}
    if isinstance(count, int) and not isinstance(count, bool) and 0 <= count <= _COUNT_MAX:
        out["count"] = count
    return out


def _from_check(res: Dict[str, Any]) -> Dict[str, Any]:
    reason = str(res.get("reason") or "")
    if res.get("ok"):
        return _outcome("connected", res.get("count"))
    return _outcome({"rejected": "auth_failed", "app_password_required": "auth_failed",
                     "unreachable": "unreachable", "blocked": "blocked", "timeout": "timeout",
                     "bad_config": "wrong_url", "incomplete": "failed"}.get(reason, "failed"))


async def _verify(service: str, cfg: Dict[str, Any], who: str) -> Dict[str, Any]:
    """One probe with the merged configuration. `saved_unverified` when the connector has no test."""
    meta = conn_catalog.CONNECTORS.get(service) or {}
    inst = conn_catalog.instance(service)
    if inst is None or not meta.get("testable"):
        return _outcome("saved_unverified")
    if type(inst).check is not conn_catalog.Connector.check:
        return _from_check(await _svc._run_check(inst, cfg))
    req = inst.probe(cfg)
    if not req:
        return _outcome("failed")
    if not str(req.get("url", "")).startswith(("http://", "https://")):
        return _outcome("wrong_url")
    try:
        async with _cg.client(who, timeout=8) as cl:
            r = await cl.request(req.get("method", "GET"), req["url"], headers=req.get("headers"),
                                 params=req.get("params"), json=req.get("json"))
    except _cg.ConnectorURLBlocked:
        return _outcome("blocked")
    except httpx.TimeoutException:
        return _outcome("timeout")
    except httpx.HTTPError:
        return _outcome("unreachable")
    try:
        body = r.json()
    except ValueError:
        body = r.text[:2000]
    if r.status_code in (401, 403):
        return _outcome("auth_failed")
    if not inst.probe_ok(r.status_code, body):
        return _outcome("auth_failed" if 200 <= r.status_code < 300 else "failed")
    count = None
    try:
        summ = inst.probe_summary(r.status_code, body)
        count = summ.get("count") if isinstance(summ, dict) else None
    except Exception:  # noqa: BLE001 - a summary bug never blocks a save
        count = None
    return _outcome("connected", count)


def _save_ok(o: Dict[str, Any]) -> bool:
    return o["status"] in ("connected", "saved_unverified")


@router.post("/v1/users/{user_id}/services/{service}/connect")
async def connect_user_service(user_id: str, service: str, request: Request,
                               act=Depends(_svc.self_or_admin_dep())):
    uid = norm_user(user_id)
    body = await _read(request)
    meta = conn_catalog.CONNECTORS.get(service.partition(":")[0])
    if not meta or meta["scope"] != conn_catalog.SCOPE_PER_USER:
        raise HTTPException(404, f"'{service}' is not a per-user connector")
    if uid not in known_users():
        raise HTTPException(404, f"user '{uid}' not found")
    _svc._owner_only_for_private(act, uid, service)
    problems = conn_catalog.validate(service, body["config"])
    if problems:
        raise HTTPException(422, "; ".join(problems))
    reg = registry(force=True)
    multi = bool(meta.get("multi"))
    if multi:
        iid = _svc._instance_or_422(body["instance"])
        current = dict(_svc._instances_of(reg, uid, service).get(iid, {}))
    else:
        current = dict(reg["services"].get((uid, service), {}))
    merged = {**current, **body["config"]}
    effective = _svc._with_env(service, merged) if (not multi and uid == reg["primary"]) else merged
    _svc._rate_limit_tests(act, uid)
    out = await _verify(service, effective, uid)
    if _save_ok(out):
        if multi:
            _svc.patch_service_instance(uid, service, iid, _svc.ServicePut(config=body["config"]), act)
        else:
            _svc.patch_user_service(uid, service, _svc.ServicePut(config=body["config"]), act)
    _audit(act, uid, "service.connect", service=service, status=out["status"], keys=sorted(body["config"]))
    return out


@router.post("/v1/services/{service}/connect")
async def connect_shared_service(service: str, request: Request, act=Depends(require_admin)):
    body = await _read(request)
    meta = conn_catalog.CONNECTORS.get(service)
    if not meta or meta["scope"] != conn_catalog.SCOPE_SHARED:
        raise HTTPException(404, f"'{service}' is not a shared connector")
    problems = conn_catalog.validate(service, body["config"])
    if problems:
        raise HTTPException(422, "; ".join(problems))
    current = dict(registry(force=True)["shared"].get(service, {}))
    merged = _svc._with_env(service, {**current, **body["config"]})
    _svc._rate_limit_tests(act, "shared")
    out = await _verify(service, merged, act.user_id)
    if _save_ok(out):
        _shared.patch_shared_service(service, _shared.SharedServicePut(config=body["config"]), act)
    _audit(act, "shared", "service.connect", service=service, status=out["status"],
           keys=sorted(body["config"]))
    return out

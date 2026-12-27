# SPDX-License-Identifier: MPL-2.0
"""`/v1/pim/{...}`: a direct pass-through to eri-pim (relations, interactions, heatmap, commitments, scheduling).

`/v1/crm` and `/v1/calendar` are adapters with their own contract; the routes of the newer phases (the family tree, aliases,
interactions and their heatmap, commitments, the scheduling ledger) have no Python twin, so the Brain does not translate
them: it authenticates the caller, resolves the person the call is about, signs the actor (`pim_client`, secret
`ERI_PIM_ACTOR_SECRET`) and hands the request over. The service answers (JSON, status, `X-Error-Code`) and the answer
goes back untouched.

* **Flag, off by default:** `PIM_API=on` (read at every call, so the rollback is the flag). Off, the routes answer 404
  `pim.api_off` and nothing leaves the process. The service has its own switches on top (`pim.enabled`, `pim.relations`,
  `pim.interactions`): a feature the service has not enabled answers what the service says.
* **Auth exactly like `/v1/crm`:** the same `require_actor` dependency (the global REST middleware, `REST_AUTH_MODE`, runs
  first) and the same `_guard_service` for the `user_id` the call is about (empty = the caller). The resolved `user_id` is
  what the service gets, in the query and, if the body names one, in the body.
* **Sync links:** `sync/links...` (a person's own links between a native calendar and an external one) is proxied; `sync/runner/...` is
  the runner's service port and is not (404 here, 403 at the service for anything but a service credential).
* **Only the documented surface:** the first segment must be one of `PREFIXES`. `export.zip` (a whole-mirror download for
  service callers) is not proxied; an unknown prefix is a 404 here and never reaches the service.
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict

from brain_core.auth.deps import require_actor as any_actor
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from . import pim_client as _pim
from .identity import _guard_service as _guard_scope

router = APIRouter()

PREFIXES = frozenset({"people", "relations", "aliases", "interactions", "commitments", "sched", "sync", "note-review", "import-review"})
METHODS = ["GET", "POST", "PATCH", "DELETE"]


def enabled() -> bool:
    """`PIM_API=on` (also 1/true/yes). Read at every call."""
    return os.getenv("PIM_API", "off").strip().lower() in ("on", "1", "true", "yes")


def _path(rest: str) -> str:
    parts = rest.split("/")
    if not parts[0] or parts[0] not in PREFIXES or any(p in ("", ".", "..") for p in parts):
        raise HTTPException(404, "unknown pim route")
    # `sync/runner/...` is the port of the sync runner (a service, with its own credential): never through a person's session
    if parts[0] == "sync" and (len(parts) < 2 or parts[1] != "links"):
        raise HTTPException(404, "unknown pim route")
    # `sched/inbound` is the mail service's hand-off (a service credential): a person's session never carries it
    if parts[0] == "sched" and len(parts) >= 2 and parts[1] == "inbound":
        raise HTTPException(404, "unknown pim route")
    return "/v1/pim/" + "/".join(_pim.seg(p) for p in parts)


@router.api_route("/v1/pim/{rest:path}", methods=METHODS)
async def pim_passthrough(rest: str, request: Request, act=Depends(any_actor)):
    if not enabled():
        raise HTTPException(404, "pim.api_off")
    path = _path(rest)
    params: Dict[str, Any] = {k: v for k, v in request.query_params.items()}
    body: Any = None
    raw = await request.body()
    if raw.strip():
        try:
            body = json.loads(raw)
        except ValueError:
            raise HTTPException(400, "the body is not JSON") from None
    named = params.get("user_id") or (body.get("user_id") if isinstance(body, dict) else "") or ""
    user = _guard_scope(act, str(named))
    params["user_id"] = user
    if isinstance(body, dict) and "user_id" in body:
        body["user_id"] = user
    out = await _pim.call(act, request.method, path, params=params, body=body)
    return Response(status_code=204) if out is None else JSONResponse(out)

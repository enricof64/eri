# SPDX-License-Identifier: MPL-2.0
"""G5: the person's own read audit. `GET /app/view/v1/audit/reads`: who/what/when of THEIR reads, newest first. Only their own records
(the person comes from the verified identity, there is no parameter to name somebody else). Hidden from the OpenAPI document, gated by
the view flag like §919. Records hold route templates and parameter NAMES, never values (see readaudit.py)."""
from __future__ import annotations

from datetime import timezone
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from .. import readaudit
from ..identity import Caller
from ..native.store import StoreError
from . import routes as R

router = APIRouter(prefix="/app/view/v1/audit", include_in_schema=False)


async def _caller(request: Request) -> Caller:
    return R._A().identity.identify(request)


@router.get("/reads", dependencies=[Depends(R._on)])
async def my_reads(request: Request, who: Caller = Depends(_caller), limit: int = Query(50, ge=1, le=200),
                   before: Optional[int] = Query(None, ge=1)) -> Dict[str, Any]:
    store = readaudit.store_for(request.app)
    if store is None:
        raise HTTPException(503, "the read audit is not available (no store configured)")
    try:
        rows = await store.list(who.user.lower(), limit, before)
    except StoreError:
        raise HTTPException(503, "the read audit is not available right now") from None
    reads = [{"id": r["id"], "at": r["at"].astimezone(timezone.utc).isoformat(), "route": r["route"], "method": r["method"],
              "params": list(r["params"]), "unknown_params": int(r["unknown"]), "status": int(r["status"]), "rows": r["rows_bucket"],
              "duration_ms": int(r["duration_ms"])} for r in rows]
    return {"reads": reads, "next_before": reads[-1]["id"] if len(reads) == limit else None}

# SPDX-License-Identifier: MPL-2.0
"""`GET /.well-known/eri-addon.json`: what this service says about itself (SPEC «Add-on manifest»).

Not secret (names and versions, no data), so it needs no key, like `/health`. The core API, brain-assist and the
dashboard read it to learn the capability this service provides and the dashboard pages that go with it. The
tool list is the OpenAPI document's operation ids, read when asked.
"""
from __future__ import annotations

from typing import Any, Dict, List

from fastapi import APIRouter, Request

router = APIRouter()

ID = "finance"
NAME = "ERI Finance"
CAPABILITIES: List[str] = ["finance"]
NEEDS: List[str] = ["assist"]
PAGES: List[Dict[str, str]] = [{"id": "finanza", "module": "finance"}]


def manifest(app: Any) -> Dict[str, Any]:
    tools: List[Dict[str, str]] = []
    try:
        for path, item in (app.openapi().get("paths") or {}).items():
            for method, op in item.items():
                if isinstance(op, dict) and op.get("operationId"):
                    tools.append({"name": str(op["operationId"])[:80], "description": str(op.get("summary") or "")[:200]})
    except Exception:  # noqa: BLE001 - a broken schema must not take the manifest (and discovery) down
        tools = []
    return {"schema": 1, "id": ID, "name": NAME, "version": str(getattr(app, "version", "") or "0"), "kind": "agent",
            "transport": {"type": "openapi", "path": "/openapi.json"}, "tools": tools[:400],
            "capabilities": CAPABILITIES, "needs": NEEDS, "pages": PAGES, "hooks": {"health": "/health"}}


@router.get("/.well-known/eri-addon.json", include_in_schema=False)
async def well_known(request: Request) -> Dict[str, Any]:
    return manifest(request.app)

# SPDX-License-Identifier: AGPL-3.0-only
"""Owners of SiYuan notebooks (/v1/siyuan/notebooks)."""

import httpx
from brain_core.auth.deps import require_admin as admin_only
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from .config import SIYUAN_TOKEN, SIYUAN_URL, _siyuan_headers
from .store import get_pg_conn
from .identity import require_known_user, require_owner

router = APIRouter()

class SiYuanNotebookOwnerRequest(BaseModel):
    owner_id: str = Field(min_length=2, max_length=31)
    distill_to_memory: bool = False

@router.get("/v1/siyuan/notebooks")
def list_siyuan_notebooks():
    require_owner()
    if not SIYUAN_TOKEN:
        raise HTTPException(503, "SiYuan is not configured")
    try:
        r = httpx.post(f"{SIYUAN_URL}/api/notebook/lsNotebooks", json={}, headers=_siyuan_headers(), timeout=15)
        r.raise_for_status()
        notebooks = (r.json().get("data") or {}).get("notebooks") or []
    except Exception:
        raise HTTPException(502, "SiYuan is unreachable")
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT notebook_id,owner_id,distill_to_memory,updated_at FROM siyuan_notebook_owners")
            mapped = {r[0]: {"owner_id": r[1], "distill_to_memory": r[2], "updated_at": r[3].isoformat()} for r in cur.fetchall()}
    finally: conn.close()
    return {"notebooks": [{"id": n.get("id"), "name": n.get("name") or n.get("id"),
                           "owner_id": mapped.get(n.get("id"), {}).get("owner_id"),
                           "distill_to_memory": mapped.get(n.get("id"), {}).get("distill_to_memory", False)}
                          for n in notebooks]}

@router.put("/v1/siyuan/notebooks/{notebook_id}")
def set_siyuan_notebook_owner(notebook_id: str, req: SiYuanNotebookOwnerRequest,
                              act = Depends(admin_only)):
    owner = require_known_user(req.owner_id)
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("""INSERT INTO siyuan_notebook_owners(notebook_id,owner_id,distill_to_memory)
                VALUES(%s,%s,%s) ON CONFLICT(notebook_id) DO UPDATE SET owner_id=EXCLUDED.owner_id,
                distill_to_memory=EXCLUDED.distill_to_memory,updated_at=now()""",
                (notebook_id, owner, req.distill_to_memory))
    finally: conn.close()
    return {"status": "updated", "notebook_id": notebook_id, "owner_id": owner,
            "distill_to_memory": req.distill_to_memory}

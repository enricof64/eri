# SPDX-License-Identifier: AGPL-3.0-only
"""Device tokens for a sign-in with an identity provider (SPEC §94.4, ADR 0007).

brain-assist verifies the provider's id_token and maps it to ONE user; this
module only mints (or revokes) the device token, for brain-assist alone
(service credential). The token is the one «Collega l'app» gives: minted by
server.py's ``create_mcp_token`` with ``user_scope "@me"`` *as that user*, so
the same rules decide the scope and ``created_by`` puts it in the person's
«Telefoni collegati». Only a registered, active, human user gets one: never an
agent, a shared account, or a name the registry does not know.

Kept apart from server.py (like app_pairing.py): small and testable.
"""
from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any, Callable, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

MAX_TOKEN_DAYS = 365
NAME_RE = re.compile(r"^app-[a-z0-9._-]{1,60}$")
PROVIDER_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


class MintIn(BaseModel):
    user_id: str
    name: str
    provider: str
    expires_days: Optional[int] = MAX_TOKEN_DAYS
    label: Optional[str] = None


class RevokeIn(BaseModel):
    token_hash: str


def make_router(*, get_pg_conn: Callable[[], Any], require_service: Callable[..., Any],
                create_token: Callable[[Any, Any], dict], token_request: Callable[..., Any],
                ensure_tokens_table: Callable[[], None], get_registry: Callable[[], Dict[str, Any]],
                make_actor: Callable[[str], Any], audit: Callable[..., None]) -> APIRouter:
    router = APIRouter()

    @router.post("/v1/app-login/mint")
    def mint(req: MintIn, _svc=Depends(require_service)):
        uid = (req.user_id or "").strip().lower()
        provider = (req.provider or "").strip().lower()
        name = (req.name or "").strip()
        prefix = f"app-{uid}-"
        if (not NAME_RE.match(name) or not name.startswith(prefix) or len(name) <= len(prefix)
                or not PROVIDER_RE.match(provider)):
            raise HTTPException(422, "name must be app-<user>-<device>",
                                headers={"X-Error-Code": "login.bad_name"})
        u = ((get_registry() or {}).get("users") or {}).get(uid) or {}
        if not u or u.get("active") is False or (u.get("kind") or "human") != "human":
            # fail closed: unknown, deactivated, an agent or a shared account
            raise HTTPException(403, "not a registered, active person",
                                headers={"X-Error-Code": "login.user_unknown"})
        days = min(int(req.expires_days or MAX_TOKEN_DAYS), MAX_TOKEN_DAYS)
        days = days if days > 0 else MAX_TOKEN_DAYS
        act = make_actor(uid)
        minted = None
        for i in range(1, 21):
            candidate = name if i == 1 else f"{name[:60 - len(str(i)) - 1]}-{i}"
            try:
                minted = create_token(token_request(name=candidate, user_scope="@me", expires_days=days), act)
                break
            except HTTPException as e:
                if e.status_code != 409:
                    raise
        if minted is None:
            raise HTTPException(409, "too many devices with this name: revoke some first",
                                headers={"X-Error-Code": "login.name_taken"})
        audit(SimpleNamespace(user_id=f"login:{provider}", via="app-login"), uid,
              "token.login_mint", name=minted["name"], token_id=minted["id"])
        return JSONResponse({"token": minted["token"], "id": minted["id"], "name": minted["name"],
                             "user_scope": minted["user_scope"], "expires_at": minted.get("expires_at")},
                            headers={"Cache-Control": "no-store"})

    @router.post("/v1/app-login/revoke")
    def revoke(req: RevokeIn, _svc=Depends(require_service)):
        h = (req.token_hash or "").strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", h):
            raise HTTPException(422, "token_hash: sha256 hex")
        ensure_tokens_table()
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("DELETE FROM mcp_tokens WHERE token_hash=%s RETURNING name, created_by", (h,))
                row = cur.fetchone()
        finally:
            conn.close()
        if not row:
            raise HTTPException(404, "token not found")
        audit(SimpleNamespace(user_id="logout", via="app-login"), row[1] or "", "token.logout", name=row[0])
        return {"revoked": row[0]}

    return router

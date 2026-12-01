# SPDX-License-Identifier: AGPL-3.0-only
"""One-time pairing codes for the phone apps (multi-user audit, finding 21).

«Collega l'app» used to put the phone token itself in the QR: valid a year,
reusable, so a photo of the screen was a year of access. Now the QR carries a
pairing code instead:

  1. the dashboard (OIDC identity) calls ``POST /v1/app-pairing/``: the token
     is minted with exactly the rules of ``POST /v1/mcp-tokens/`` (scope
     ``@me``: the person and their shared groups), but its plaintext is NOT
     returned — only a code ``sbpair_…`` valid 5 minutes;
  2. the phone sends the code to brain-assist ``POST /v1/app/pair``, which
     calls ``POST /v1/app-pairing/redeem`` here with the service token;
  3. the first redeem gets the token and burns the code (an atomic UPDATE:
     two phones racing, one wins). A code never redeemed expires and its
     token is REVOKED at the next sweep: it never reached a phone.

At rest the token is sealed with a keystream derived from the code (SHAKE-256
over 192 random bits), and the row stores only a hash of the code: a database
dump during those 5 minutes does not reveal the token without the QR.

Kept apart from server.py on purpose (small, reviewable, testable without a
database): server.py only mounts ``make_router(...)`` with its own helpers.
"""
from __future__ import annotations

import hashlib
import secrets
from typing import Any, Callable, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

CODE_PREFIX = "sbpair_"
PAIRING_TTL_S = 300
MAX_TOKEN_DAYS = 365
VIA_SERVICE_TOKEN = "service-token"


def new_code() -> str:
    """192 random bits, URL-safe: fits a QR, never typed by hand."""
    return CODE_PREFIX + secrets.token_urlsafe(24)


def code_hash(code: str) -> str:
    return hashlib.sha256(("sb-pair-id:" + code).encode()).hexdigest()


def _stream(code: str, n: int) -> bytes:
    return hashlib.shake_256(("sb-pair-key:" + code).encode()).digest(n)


def seal(token: str, code: str) -> str:
    """The token XOR a keystream of the (single-use, random) code, hex."""
    b = token.encode()
    return bytes(x ^ y for x, y in zip(b, _stream(code, len(b)))).hex()


def unseal(sealed: str, code: str) -> str:
    b = bytes.fromhex(sealed)
    return bytes(x ^ y for x, y in zip(b, _stream(code, len(b)))).decode()


def valid_code(code: str) -> bool:
    c = code or ""
    return (c.startswith(CODE_PREFIX) and 16 <= len(c) - len(CODE_PREFIX) <= 128
            and all(ch.isalnum() or ch in "-_" for ch in c[len(CODE_PREFIX):]))


class PairingCreate(BaseModel):
    name: str
    expires_days: Optional[int] = MAX_TOKEN_DAYS
    # Suggested profile name on the phone («Alice · Pixel»); not a secret.
    label: Optional[str] = None


class PairingRedeem(BaseModel):
    code: str


_INVALID = {"X-Error-Code": "pairing.invalid"}


def make_router(*, get_pg_conn: Callable[[], Any], any_actor: Callable[..., Any],
                create_token: Callable[[Any, Any], dict], token_request: Callable[..., Any],
                ensure_tokens_table: Callable[[], None],
                require_service: Optional[Callable[..., Any]] = None) -> APIRouter:
    """``create_token(token_request(...), actor)`` is server.py's
    ``create_mcp_token``: one place decides who may mint what.

    ``require_service`` is server.py's dependency of the same name: it also
    accepts the ``internal-services`` MCP token brain-assist really carries
    (via ``mcp-token``), not only the bare BRAIN_REST_TOKEN (via
    ``service-token``). Without it, only the latter may redeem."""
    router = APIRouter()

    def _gateway_only(act=Depends(any_actor)):
        if getattr(act, "via", "") != VIA_SERVICE_TOKEN:
            raise HTTPException(403, "only the gateway can redeem a pairing code",
                                headers={"X-Error-Code": "pairing.forbidden"})
        return act

    gateway = require_service or _gateway_only
    ready = {"ok": False}

    def _ensure() -> None:
        if ready["ok"]:
            return
        ensure_tokens_table()
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS app_pairing (
                        code_hash  TEXT PRIMARY KEY,
                        token_id   INTEGER NOT NULL,
                        sealed     TEXT,
                        name       TEXT NOT NULL,
                        label      TEXT,
                        created_by TEXT NOT NULL DEFAULT '',
                        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                        expires_at TIMESTAMPTZ NOT NULL,
                        used_at    TIMESTAMPTZ
                    )""")
            ready["ok"] = True
        finally:
            conn.close()

    def _sweep(cur) -> None:
        # Never redeemed and expired: the token never reached a phone — revoke it.
        cur.execute("DELETE FROM app_pairing WHERE used_at IS NULL AND expires_at < now() "
                    "RETURNING token_id")
        ids = [r[0] for r in cur.fetchall()]
        if ids:
            cur.execute("DELETE FROM mcp_tokens WHERE id = ANY(%s)", (ids,))
        cur.execute("DELETE FROM app_pairing WHERE used_at IS NOT NULL "
                    "AND used_at < now() - interval '1 day'")

    @router.post("/v1/app-pairing/")
    def create_pairing(req: PairingCreate, act=Depends(any_actor)):
        _ensure()
        days = req.expires_days if req.expires_days and req.expires_days > 0 else MAX_TOKEN_DAYS
        days = min(int(days), MAX_TOKEN_DAYS)
        # Same name/scope/ownership rules (and 409 on a duplicate name) as /v1/mcp-tokens/.
        minted = create_token(token_request(name=req.name, user_scope="@me", expires_days=days), act)
        code = new_code()
        label = (req.label or "").strip()[:60] or None
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                _sweep(cur)
                cur.execute(
                    "INSERT INTO app_pairing (code_hash, token_id, sealed, name, label, created_by, expires_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s, now() + (%s || ' seconds')::interval) RETURNING expires_at",
                    (code_hash(code), minted["id"], seal(minted["token"], code), minted["name"], label,
                     getattr(act, "user_id", "") or "", str(PAIRING_TTL_S)))
                expires_at = cur.fetchone()[0]
        except Exception:
            # No pairing row = nobody can ever get this token: do not leave it valid.
            _revoke(minted["id"])
            raise
        finally:
            conn.close()
        body = {"code": code, "expires_in": PAIRING_TTL_S, "expires_at": expires_at.isoformat(),
                "id": minted["id"], "name": minted["name"], "user_scope": minted["user_scope"],
                "token_expires_at": minted.get("expires_at"), "token_prefix": minted.get("token_prefix")}
        return JSONResponse(body, headers={"Cache-Control": "no-store"})

    def _revoke(token_id: int) -> None:
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("DELETE FROM mcp_tokens WHERE id=%s", (token_id,))
        finally:
            conn.close()

    @router.post("/v1/app-pairing/redeem")
    def redeem_pairing(req: PairingRedeem, act=Depends(gateway)):
        # Only brain-assist (a service credential) redeems, on behalf of the phone.
        code = (req.code or "").strip()
        if not valid_code(code):
            raise HTTPException(404, "pairing code unknown, used or expired", headers=_INVALID)
        _ensure()
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                # Single use: the row is locked, read and burnt in one statement;
                # a second redeem racing this one finds used_at set and gets nothing.
                cur.execute(
                    "WITH hit AS (SELECT code_hash, sealed, name, label FROM app_pairing "
                    "  WHERE code_hash=%s AND used_at IS NULL AND expires_at > now() FOR UPDATE) "
                    "UPDATE app_pairing p SET used_at=now(), sealed=NULL FROM hit "
                    "WHERE p.code_hash = hit.code_hash RETURNING hit.sealed, hit.name, hit.label",
                    (code_hash(code),))
                row = cur.fetchone()
        finally:
            conn.close()
        if not row or not row[0]:
            raise HTTPException(404, "pairing code unknown, used or expired", headers=_INVALID)
        return JSONResponse({"token": unseal(row[0], code), "name": row[1], "label": row[2]},
                            headers={"Cache-Control": "no-store"})

    return router

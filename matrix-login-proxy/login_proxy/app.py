# SPDX-License-Identifier: MPL-2.0
"""matrix-login-proxy: ONE read-only route, nothing else.

Why this exists (full story in commit `fix(messaggi): stop guessing which WA
account a shared group is sending from`, #268): a WhatsApp group bridged on
more than one of the owner's WhatsApp numbers (a shared group) has a bridge-internal
notion of which number is currently sending — mautrix-whatsapp's own
`!wa set-preferred-login` sets `user_portal.preferred` — but never publishes
it anywhere a Matrix client can read (verified live: neither the portal's
`m.bridge` state nor `m.space.child` changes when it is switched, and the
bridge's provisioning API has no per-portal route for it). ERI Messaggi
(#268) therefore shows an honest "could be either" instead of guessing. This
proxy is the real fix: it is the only piece of this whole feature that is
allowed to touch the bridge's Postgres directly, over a dedicated read-only
role (sql/readonly-role.sql) — never the bridge's own full-access role, and
never a write path back into bridge state. brain-assist calls it over
`eri-bus` (ERI APIs between stacks — the Matrix stack's own Postgres stays
off every shared network, matrix_default's only peer here is this proxy) and
exposes the answer to the app at `GET /v1/messaging/preferred-login`.

Auth: a single shared bearer token (`MATRIX_LOGIN_PROXY_TOKEN`), checked on
every request — belt and suspenders on top of the network isolation (this
service is not reachable from anywhere but `eri-bus`), the same reasoning
`code-docker-proxy` applies to its own allowlist: the network boundary is
real but a second, independent check is cheap and catches a misconfigured
network before it catches a person.
"""
from __future__ import annotations

import hmac
import os
from typing import Dict

from fastapi import FastAPI, Header, HTTPException, Query, Request

from .pgsource import PgSource, SourceError, dsn_from_env

app = FastAPI(title="matrix-login-proxy", version="1.0.0",
              description="Read-only: which WhatsApp login is preferred for a bridged portal.",
              docs_url=None, redoc_url=None)


def _token() -> str:
    t = (os.environ.get("MATRIX_LOGIN_PROXY_TOKEN") or "").strip()
    if t:
        return t
    path = (os.environ.get("MATRIX_LOGIN_PROXY_TOKEN_FILE") or "").strip()
    if not path:
        return ""
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def owner_mxid() -> str:
    return (os.environ.get("OWNER_MXID") or "").strip()


def _check_auth(authorization: str) -> None:
    expected = _token()
    if not expected:
        # Fail closed: a service with no configured secret must not be
        # mistaken for one that allows anonymous reads (code-docker-proxy's
        # own `Config.problems()` philosophy — refuse rather than fall back
        # to permissive).
        raise HTTPException(503, "MATRIX_LOGIN_PROXY_TOKEN(_FILE) is not set")
    got = authorization[7:] if authorization.startswith("Bearer ") else ""
    if not got or not hmac.compare_digest(got.encode(), expected.encode()):
        raise HTTPException(401, "missing or wrong bearer token")


@app.get("/health", include_in_schema=False)
async def health() -> Dict[str, str]:
    return {"ok": "yes"}


def _source(request: Request) -> PgSource:
    src = getattr(request.app.state, "pg_source", None)
    if src is None:
        src = PgSource(dsn_from_env())
        request.app.state.pg_source = src
    return src


@app.get("/v1/whatsapp/preferred-login")
async def preferred_login(request: Request, room_id: str = Query(..., min_length=1, max_length=255),
                          authorization: str = Header(default="")) -> Dict[str, object]:
    _check_auth(authorization)
    owner = owner_mxid()
    if not owner:
        raise HTTPException(503, "OWNER_MXID is not set")
    try:
        result = await _source(request).preferred_login(room_id, owner)
    except SourceError as e:
        raise HTTPException(502, str(e)) from None
    return {"room_id": room_id, **result}

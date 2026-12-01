# SPDX-License-Identifier: AGPL-3.0-only
"""Minimal tool server built for Second Brain's connector broker (SPEC §32).

It declares, in its OpenAPI document, that it works on the caller's e-mail
(`x-second-brain: {"connectors": ["email"]}`), verifies the signed identity
brain-assist puts on every call, and answers with what it may see: who is
calling and the caller's own mailboxes (addresses and labels only — a real
e-mail agent would log in with `password`, here it is never echoed).

    pip install fastapi uvicorn cryptography
    PYTHONPATH=../../packages BROKER_AUDIENCE=http://broker-example:8000 \\
      BRAIN_BROKER_JWKS=http://brain-assist:8000/v1/broker/jwks \\
      uvicorn server:app --host 0.0.0.0 --port 8000

Register it in brain-assist as an OpenAPI tool server with base URL
`http://broker-example:8000` and trust it for what it declares:
`MCP_BROKER_TRUSTED=http://broker-example:8000`. Without that line it still
gets the caller's identity (`whoami` works), never their credentials.
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict

from fastapi import FastAPI, HTTPException, Request

from brain_core.broker import BrokerError, Jwks, ReplayGuard, verify

app = FastAPI(title="Broker example", version="1.0.0",
              description="Shows the caller's identity and mailboxes, as the broker hands them over.")

_KEYS: Dict[str, Any] = {}
_REPLAY = ReplayGuard()


def _keys() -> Jwks:
    if "k" not in _KEYS:
        raw = os.getenv("BRAIN_BROKER_JWKS_JSON", "").strip()
        _KEYS["k"] = Jwks(json.loads(raw)) if raw else Jwks(
            os.getenv("BRAIN_BROKER_JWKS", "http://brain-assist:8000/v1/broker/jwks"))
    return _KEYS["k"]


def caller(request: Request):
    try:
        return verify(request.headers, audience=os.getenv("BROKER_AUDIENCE", ""), keys=_keys(),
                      replay=_REPLAY)
    except BrokerError as e:
        raise HTTPException(401, e.code)


def _openapi():
    if app.openapi_schema:
        return app.openapi_schema
    from fastapi.openapi.utils import get_openapi
    doc = get_openapi(title=app.title, version=app.version, description=app.description,
                      routes=app.routes)
    doc["x-second-brain"] = {"connectors": ["email"]}
    app.openapi_schema = doc
    return doc


app.openapi = _openapi


@app.get("/whoami", operation_id="whoami", summary="Who is calling, as verified")
def whoami(request: Request):
    c = caller(request)
    return {"user": c.user, "connectors": sorted(c.connectors)}


@app.get("/mailboxes", operation_id="mailboxes", summary="The caller's own mailboxes")
def mailboxes(request: Request):
    c = caller(request)
    boxes = c.instances("email")
    if not boxes:
        return {"user": c.user, "mailboxes": [],
                "hint": "No mailbox received: link one in Settings → Connected modules → Email "
                        "(and the operator must trust this server)."}
    return {"user": c.user,
            "mailboxes": [{"id": k, "address": v.get("address"), "label": v.get("label"),
                           "imap": v.get("imap_host"), "has_password": bool(v.get("password"))}
                          for k, v in sorted(boxes.items())]}

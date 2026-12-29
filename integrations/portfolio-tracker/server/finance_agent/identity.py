# SPDX-License-Identifier: MPL-2.0
"""Who is calling, and with which Wealthfolio (SPEC §32 broker).

brain-assist calls this server on behalf of ONE person. On every call:
- `Authorization: Bearer <FINANCE_API_KEY>` — the service key (stored
  encrypted in ERI's tool-server record). Required when the key is set;
- `X-Brain-User` — the person; `X-Brain-Connectors` — base64url JSON of THAT
  person's connectors this server may receive (here: `wealthfolio`, with the
  `url` and `password` fields of brain_core's Wealthfolio connector). The
  operator grants it with `MCP_BROKER_TRUSTED=http://finance-agent:8000` on
  brain-assist; the server declares `x-second-brain: {"connectors":
  ["wealthfolio"]}` in its OpenAPI document (declared ∩ granted);
- `X-Brain-Identity` — the same, signed (Ed25519). When `FINANCE_BROKER_JWKS`
  is set (URL of brain-assist's /v1/broker/jwks, or the JWKS JSON) the
  signature is REQUIRED and the user and the credentials come only from the
  verified token (brain_core.broker.verify: audience, expiry, binding of the
  credentials header). Without FINANCE_BROKER_JWKS the service refuses every
  request (503) unless FINANCE_ALLOW_UNSIGNED_IDENTITY=1, intended only for
  local development and tests.

Fallback for the PRIMARY user only (`FINANCE_PRIMARY_USER`, the owner of the
legacy single-account deployment): `WEALTHFOLIO_URL` + `WEALTHFOLIO_PASSWORD`
(or `_FILE`) when their connector is not linked yet. Nobody else ever gets the
environment's Wealthfolio. The URL of a connector must be WEALTHFOLIO_URL or
one of WEALTHFOLIO_ALLOWED_URLS: a connector cannot turn this service into a
proxy to arbitrary hosts.
"""
from __future__ import annotations

import base64
import hmac
import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from fastapi import HTTPException, Request

from . import wfswitch

USER_RX = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
_KEYS: Dict[str, Any] = {}
_REPLAY: Any = None


def _secret(name: str) -> str:
    path = os.environ.get(name + "_FILE", "").strip()
    if path:
        try:
            with open(path, encoding="utf-8") as fh:
                return fh.read().strip()
        except OSError:
            return ""
    return os.environ.get(name, "").strip()


def _norm(u: str) -> str:
    return (u or "").strip().rstrip("/")


def allowed_wf() -> Dict[str, bool]:
    out: Dict[str, bool] = {}
    if not wfswitch.enabled():                  # FINANCE_WEALTHFOLIO_ENABLED=0: no URL is allowed, so nothing can be opened
        return out
    d = _norm(os.environ.get("WEALTHFOLIO_URL", ""))
    if d:
        out[d] = True
    for u in os.environ.get("WEALTHFOLIO_ALLOWED_URLS", "").split(","):
        u = _norm(u)
        if u.startswith(("http://", "https://")):
            out[u] = True
    return out


@dataclass
class Caller:
    user: str
    connectors: Dict[str, Any] = field(default_factory=dict, repr=False)

    def wealthfolio(self) -> Optional[Dict[str, str]]:
        """{url, password} of this person's Wealthfolio, or None (also when the source is switched off:
        `FINANCE_WEALTHFOLIO_ENABLED=0`, see `wfswitch`)."""
        if not wfswitch.enabled():
            return None
        c = self.connectors.get("wealthfolio")
        if isinstance(c, dict) and c.get("password"):
            url = _norm(str(c.get("url") or "")) or _norm(os.environ.get("WEALTHFOLIO_URL", ""))
            return {"url": url, "password": str(c["password"])}
        primary = os.environ.get("FINANCE_PRIMARY_USER", "").strip().lower()
        pw = _secret("WEALTHFOLIO_PASSWORD")
        if primary and self.user == primary and pw and os.environ.get("WEALTHFOLIO_URL"):
            return {"url": _norm(os.environ["WEALTHFOLIO_URL"]), "password": pw}
        return None


def check_key(request: Request) -> None:
    key = _secret("FINANCE_API_KEY")
    if not key:
        if os.environ.get("FINANCE_API_KEY_FILE", "").strip():      # a key file is configured but unreadable/empty: fail closed
            raise HTTPException(503, "chiave di servizio non leggibile")
        return
    got = request.headers.get("authorization", "")
    if not hmac.compare_digest(got.encode(), f"Bearer {key}".encode()):
        raise HTTPException(401, "chiave mancante o errata")


def _decode_bundle(value: str) -> Dict[str, Any]:
    if not value:
        return {}
    try:
        d = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
    except (ValueError, TypeError):
        raise HTTPException(400, "intestazione delle credenziali non valida") from None
    return d if isinstance(d, dict) else {}


def _jwks():
    src = os.environ.get("FINANCE_BROKER_JWKS", "").strip()
    if not src:
        return None
    if src not in _KEYS:
        from brain_core.broker import Jwks
        _KEYS.clear()
        _KEYS[src] = Jwks(json.loads(src)) if src.startswith("{") else Jwks(src)
    return _KEYS[src]


def _replay():
    """One guard per process: an identity token (`jti`) is good for ONE request,
    so a captured `X-Brain-Identity` cannot be replayed within its TTL."""
    global _REPLAY
    if _REPLAY is None:
        from brain_core.broker import ReplayGuard
        _REPLAY = ReplayGuard()
    return _REPLAY


def reset() -> None:
    global _REPLAY
    _KEYS.clear()
    _REPLAY = None


def identify(request: Request) -> Caller:
    caller = _identify(request)
    from . import readaudit
    readaudit.note_person(request, caller.user.lower())      # G5: the read audit's person is the VERIFIED one
    return caller


def _identify(request: Request) -> Caller:
    check_key(request)
    keys = _jwks()
    if keys is not None:
        from brain_core.broker import BrokerError, verify
        aud = os.environ.get("FINANCE_BROKER_AUDIENCE", "http://finance-agent:8000")
        try:
            c = verify(request.headers, audience=[a.strip() for a in aud.split(",") if a.strip()], keys=keys,
                       replay=_replay())
        except BrokerError as e:
            raise HTTPException(401, f"identità del broker non valida ({e.code})") from None
        return Caller(c.user, dict(c.connectors or {}))
    if os.environ.get("FINANCE_ALLOW_UNSIGNED_IDENTITY", "").strip().lower() not in ("1", "true", "yes"):
        # Fail closed: without a broker to verify, nobody is identified.
        raise HTTPException(503, "FINANCE_BROKER_JWKS is not set: signed identity is required "
                                 "(FINANCE_ALLOW_UNSIGNED_IDENTITY=1 only for local development)")
    user = request.headers.get("x-brain-user", "").strip().lower()
    if not USER_RX.match(user):
        raise HTTPException(401, "manca l'utente: ERI Finance risponde solo a una persona identificata da ERI")
    return Caller(user, _decode_bundle(request.headers.get("x-brain-connectors", "").strip()))

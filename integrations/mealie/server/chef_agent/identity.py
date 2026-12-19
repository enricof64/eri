# SPDX-License-Identifier: MPL-2.0
"""Who is calling ERI Chef (SPEC §32 broker), and with which Mealie.

brain-assist calls this server on behalf of ONE person. On every call:
- `Authorization: Bearer <CHEF_API_KEY>` when the key is set (stored encrypted
  in ERI's tool-server record);
- `X-Brain-Identity`: the person, signed (Ed25519, brain_core.broker.verify:
  audience, expiry, one-time `jti`, binding of the credentials header). When
  `CHEF_BROKER_JWKS` is set (URL of brain-assist's /v1/broker/jwks, or the
  JWKS JSON) the signature is REQUIRED and the user comes ONLY from the
  verified token: `X-Brain-User` alone proves nothing, anyone on the Docker
  network can send it. Without `CHEF_BROKER_JWKS` the service refuses every
  request (503) unless `CHEF_ALLOW_UNSIGNED_IDENTITY=1` (a loud, temporary
  migration switch and local development: never a steady state);
- the person's Mealie: from the signed `X-Brain-Connectors` bundle
  (`mealie`: `url`, `token`) when brain-assist grants it (MCP_BROKER_TRUSTED),
  else from the legacy §30.6 headers `X-Connector-Token` / `X-Connector-Url`
  (MCP_USER_CONNECTORS=mealie=...). The token is itself the authority over
  Mealie, so it is not part of the identity proof; but the PERSON (quotas, the
  owner's yt-dlp cookies, STT/vision budget) is never taken from a header.
"""
from __future__ import annotations

import base64
import hmac
import json
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from fastapi import HTTPException, Request

log = logging.getLogger("chef-agent")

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


@dataclass
class Caller:
    user: str
    connectors: Dict[str, Any] = field(default_factory=dict, repr=False)
    legacy_token: str = field(default="", repr=False)
    legacy_url: str = ""

    def mealie(self) -> Optional[Dict[str, str]]:
        """{url, token} of this person's Mealie ('' url = the default), or None."""
        c = self.connectors.get("mealie")
        if isinstance(c, dict) and str(c.get("token") or "").strip():
            return {"url": _norm(str(c.get("url") or "")), "token": str(c["token"]).strip()}
        if self.legacy_token:
            return {"url": _norm(self.legacy_url), "token": self.legacy_token}
        return None


def check_key(request: Request) -> None:
    key = _secret("CHEF_API_KEY")
    if not key:
        if os.environ.get("CHEF_API_KEY_FILE", "").strip():      # a key file is configured but unreadable/empty: fail closed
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
    src = os.environ.get("CHEF_BROKER_JWKS", "").strip()
    if not src:
        return None
    if src not in _KEYS:
        from brain_core.broker import Jwks
        _KEYS.clear()
        _KEYS[src] = Jwks(json.loads(src)) if src.startswith("{") else Jwks(src)
    return _KEYS[src]


def _replay():
    """One guard per process: an identity token (`jti`) is good for ONE request."""
    global _REPLAY
    if _REPLAY is None:
        from brain_core.broker import ReplayGuard
        _REPLAY = ReplayGuard()
    return _REPLAY


def reset() -> None:
    global _REPLAY
    _KEYS.clear()
    _REPLAY = None


def unsigned_allowed() -> bool:
    return os.environ.get("CHEF_ALLOW_UNSIGNED_IDENTITY", "").strip().lower() in ("1", "true", "yes")


def startup_check() -> None:
    """Said once at start-up: /health stays open, so a missing JWKS would
    otherwise look like a healthy container whose every tool answers 503."""
    if os.environ.get("CHEF_BROKER_JWKS", "").strip():
        return
    if unsigned_allowed():
        log.warning("CHEF_ALLOW_UNSIGNED_IDENTITY is on and CHEF_BROKER_JWKS is not set: X-Brain-User is "
                    "trusted as sent. Temporary: set CHEF_BROKER_JWKS and remove the switch.")
    else:
        log.error("CHEF_BROKER_JWKS is not set: every operation answers 503 (signed identity is required)")


def identify(request: Request) -> Caller:
    """The verified caller. Once per request: the one-time `jti` would make a
    second verification of the same request look like a replay."""
    cached = getattr(request.state, "chef_caller", None)
    if cached is not None:
        return cached
    check_key(request)
    keys = _jwks()
    legacy_token = request.headers.get("x-connector-token", "").strip()
    legacy_url = request.headers.get("x-connector-url", "").strip()
    if keys is not None:
        from brain_core.broker import BrokerError, verify
        aud = os.environ.get("CHEF_BROKER_AUDIENCE", "http://chef-agent:8000")
        try:
            c = verify(request.headers, audience=[a.strip() for a in aud.split(",") if a.strip()], keys=keys,
                       replay=_replay())
        except BrokerError as e:
            raise HTTPException(401, f"identità del broker non valida ({e.code})") from None
        if not USER_RX.match(c.user or ""):
            raise HTTPException(401, "utente non valido")
        who = Caller(c.user, dict(c.connectors or {}), legacy_token, legacy_url)
    else:
        if not unsigned_allowed():
            # Fail closed: without a broker to verify, nobody is identified.
            raise HTTPException(503, "CHEF_BROKER_JWKS is not set: signed identity is required "
                                     "(CHEF_ALLOW_UNSIGNED_IDENTITY=1 only for local development or a "
                                     "temporary migration)")
        user = request.headers.get("x-brain-user", "").strip().lower()
        if not USER_RX.match(user):
            raise HTTPException(401, "manca l'utente: ERI Chef risponde solo a una persona identificata da ERI")
        who = Caller(user, _decode_bundle(request.headers.get("x-brain-connectors", "").strip()),
                     legacy_token, legacy_url)
    request.state.chef_caller = who
    return who

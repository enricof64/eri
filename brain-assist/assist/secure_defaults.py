# SPDX-License-Identifier: AGPL-3.0-only
"""Secure defaults of the HTTP surface (SPEC §788).

* The interactive API docs (`/docs`, `/redoc`, `/openapi.json`) are a map of ~700 routes and
  need no login: off unless the operator sets `ERI_API_DOCS=1`.
* `nosniff` and a no-referrer policy on every HTTP response, when the route did not choose
  its own. A pure ASGI middleware: SSE and WebSocket traffic goes through untouched.
  Not added on purpose: `X-Frame-Options` (artifacts render in frames) and
  `Cross-Origin-Resource-Policy` (signed attachment URLs are read by native players).
* A start-up warning when the compose file publishes this port beyond loopback
  (`ERI_PUBLISHED` carries the publish spec, e.g. `127.0.0.1:8790`; a process inside a
  container cannot see the host's bind address by itself).
"""
from __future__ import annotations

import logging
import os
from typing import Dict

log = logging.getLogger("brain-assist.secure")
_TRUTHY = ("1", "true", "yes", "on")


def docs_enabled() -> bool:
    return (os.getenv("ERI_API_DOCS") or "").strip().lower() in _TRUTHY


def docs_kwargs() -> Dict[str, None]:
    return {} if docs_enabled() else {"docs_url": None, "redoc_url": None, "openapi_url": None}


class SecurityHeaders:
    _DEFAULTS = ((b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"no-referrer"))

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def _send(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                have = {k.lower() for k, _ in headers}
                headers += [(k, v) for k, v in self._DEFAULTS if k not in have]
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, _send)


def is_loopback_publish(spec: str) -> bool:
    """`127.0.0.1:8790`, `localhost:8790`, `[::1]:8790` -> True. `8790`, `:8790`, `0.0.0.0:8790`,
    a LAN address -> False (a bare port is published on every interface)."""
    s = (spec or "").strip()
    if s.startswith("["):
        host = s[1:].split("]", 1)[0]
    else:
        host = s.rsplit(":", 1)[0] if ":" in s else ""
    return host == "localhost" or host == "::1" or host.startswith("127.")


def warn_at_startup() -> None:
    spec = (os.getenv("ERI_PUBLISHED") or "").strip()
    if spec and not is_loopback_publish(spec):
        log.warning("brain-assist is published on a non-loopback address (%s). Every route needs a "
                    "token, but put TLS in front and read docs/operate/hardening.md before "
                    "exposing it beyond a network you trust.", spec)
    if docs_enabled():
        log.warning("ERI_API_DOCS=1: /docs and /openapi.json are served without a login.")

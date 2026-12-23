# SPDX-License-Identifier: MPL-2.0
"""Access log without the query string and without bodies.

Finance requests carry amounts, search terms and account ids in the query (`?q=...&amount=...`), and uvicorn's own access line prints the
whole request target. This module (1) drops uvicorn's access records and (2) logs ONE line per request itself: method, route template (never the
query, never a path value), status and duration. Bodies are never read here. Applied when `finance_agent.app` is imported, whatever the uvicorn command line.
"""
from __future__ import annotations

import logging
import sys
import time

ACCESS = "finance_agent.access"
_log = logging.getLogger(ACCESS)


class _DropUvicornAccess(logging.Filter):
    """uvicorn formats `client - "GET /path?query HTTP/1.1" 200`: the query is already in it, so the record goes, not the part of it."""

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: A003
        return False


def install() -> None:
    """Idempotent: silence uvicorn's access records and make sure our own line has a handler."""
    uv = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, _DropUvicornAccess) for f in uv.filters):
        uv.addFilter(_DropUvicornAccess())
    if not _log.handlers:
        h = logging.StreamHandler(sys.stderr)
        h.setFormatter(logging.Formatter("%(levelname)s:     %(message)s"))
        _log.addHandler(h)
        _log.setLevel(logging.INFO)
        _log.propagate = False


def _route_of(scope) -> str:
    """The route TEMPLATE (`/accounts/{account_id}/bank`), never the concrete path: a path segment can be an account id. A request no
    route matched (404) has no template, so it is logged as `(no route)`, not as whatever the caller typed."""
    route = scope.get("route")
    return getattr(route, "path", None) or "(no route)"


class AccessLogMiddleware:
    """Pure ASGI (no response buffering, streams untouched): one line per HTTP request, `METHOD /route/{template} STATUS 12.3ms`."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        t0 = time.perf_counter()
        status = {"v": 0}

        async def _send(message):
            if message.get("type") == "http.response.start":
                status["v"] = message.get("status", 0)
            await send(message)

        try:
            await self.app(scope, receive, _send)
        finally:
            ms = (time.perf_counter() - t0) * 1000
            _log.info("%s %s %s %.1fms", scope.get("method", "-"), _route_of(scope), status["v"] or 500, ms)

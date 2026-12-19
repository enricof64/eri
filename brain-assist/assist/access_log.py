# SPDX-License-Identifier: MPL-2.0
"""One JSON line per HTTP request: route template, status, duration.

Why: the gateway's p99 tail (hundreds of ms on routes whose p50 is a few ms)
could not be attributed, because brain-assist wrote no access log at all. This
middleware is the measurement; it changes nothing in the responses.

What a line holds (logger `brain-assist.access`, INFO):

    {"event": "http", "method": "GET", "route": "/v1/history/conversations/{cid}",
     "status": 200, "ms": 3.4, "ttfb_ms": 3.1}

- `route` is the TEMPLATE the router matched, never the request path: no ids,
  no query string, no host. A request no route matched is `<unmatched>` (a
  scanner must not be able to write arbitrary strings into the log).
- never the identity, a header or a token;
- `ttfb_ms`: until the response headers left. For a stream (SSE) `ms` is the
  length of the stream, `ttfb_ms` is what the client waited for the first byte;
- `status` 500 when the app raised before answering, 499 when the request was
  cancelled before answering (the client went away).

The requests in flight are also kept in a small registry, so the event-loop
lag warning (`lifecycle`) can say which routes were running when the loop was
blocked.

Switches: `ACCESS_LOG=0` turns the lines off (the in-flight registry stays);
`ACCESS_LOG_SKIP` (default `/health,/health/deep`): route templates never
logged (the container healthcheck polls them).
"""
from __future__ import annotations

import asyncio
import itertools
import json
import logging
import os
import time
from typing import Any, Dict, List, MutableMapping, Optional, Tuple

log = logging.getLogger("brain-assist.access")

UNMATCHED = "<unmatched>"
_DEFAULT_SKIP = "/health,/health/deep"

# request number -> (scope, start). The scope is the one the router mutates when it
# matches, so the template is read when it is needed, not when the request arrives.
_INFLIGHT: Dict[int, Tuple[MutableMapping[str, Any], float]] = {}
_ids = itertools.count(1)


def enabled() -> bool:
    return os.getenv("ACCESS_LOG", "1").strip().lower() not in ("0", "false", "no", "off")


def _skipped() -> frozenset:
    raw = os.getenv("ACCESS_LOG_SKIP", _DEFAULT_SKIP)
    return frozenset(x.strip() for x in raw.split(",") if x.strip())


def route_of(scope: MutableMapping[str, Any]) -> str:
    """The template of the route that matched (`/v1/x/{id}`), else `<unmatched>`."""
    r = scope.get("route")
    p = getattr(r, "path_format", None) or getattr(r, "path", None)
    return p if isinstance(p, str) and p.startswith("/") else UNMATCHED


def inflight(limit: int = 10) -> List[Dict[str, Any]]:
    """The requests running now, oldest first: method, template, age. No path,
    no identity (this goes into a warning)."""
    now = time.perf_counter()
    rows = sorted(list(_INFLIGHT.values()), key=lambda x: x[1])[:limit]
    return [{"method": str(s.get("method") or "?"), "route": route_of(s),
             "age_ms": round((now - t0) * 1000, 1)} for s, t0 in rows]


class AccessLog:
    """Pure ASGI middleware, http only. Add it LAST (outermost) so it also
    times what the other middlewares answer (the per-address 429)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        rid = next(_ids)
        t0 = time.perf_counter()
        _INFLIGHT[rid] = (scope, t0)
        state: Dict[str, Optional[float]] = {"status": None, "ttfb": None}

        async def _send(message):
            if message["type"] == "http.response.start" and state["status"] is None:
                state["status"] = message.get("status")
                state["ttfb"] = time.perf_counter()
            await send(message)

        try:
            await self.app(scope, receive, _send)
        except asyncio.CancelledError:
            if state["status"] is None:
                state["status"] = 499
            raise
        except BaseException:
            if state["status"] is None:
                state["status"] = 500
            raise
        finally:
            _INFLIGHT.pop(rid, None)
            _emit(scope, t0, state)


def _emit(scope: MutableMapping[str, Any], t0: float, state: Dict[str, Optional[float]]) -> None:
    try:
        if not enabled():
            return
        route = route_of(scope)
        if route in _skipped():
            return
        end = time.perf_counter()
        line: Dict[str, Any] = {"event": "http", "method": str(scope.get("method") or "?"), "route": route,
                                "status": int(state["status"] or 0), "ms": round((end - t0) * 1000, 2)}
        if state["ttfb"] is not None:
            line["ttfb_ms"] = round((state["ttfb"] - t0) * 1000, 2)
        log.info(json.dumps(line, separators=(",", ":")))
    except Exception:  # noqa: BLE001 — the log must never fail a request
        pass


def reset() -> None:
    """Tests only."""
    _INFLIGHT.clear()

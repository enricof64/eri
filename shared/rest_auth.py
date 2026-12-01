# SPDX-License-Identifier: AGPL-3.0-only
"""Bearer-token auth middleware for the Second Brain REST APIs.

Reuses the mcp_tokens table (show-once sbmcp_* tokens managed from the
dashboard Sistema tab) so REST and MCP share one revocation point.

Modes via REST_AUTH_MODE env:
  off     — no checks (pre-2026-07 behavior)
  log     — verify and log a warning on missing/invalid token, but allow
  enforce — 401 on missing/invalid token

Verdicts are cached 60s per token hash so request bursts don't hammer
Postgres; a revoked token keeps working for at most 60s.
"""
import hashlib
import logging
import os
import time
from contextvars import ContextVar
from typing import Callable, Iterable, Optional

log = logging.getLogger("rest_auth")

# SPEC §788: `enforce` unless the operator says otherwise. An EXPLICIT value (`.env`, compose) always wins,
# so an installation that wrote `log` or `enforce` itself keeps what it wrote. Unset or empty = enforce.
MODE = (os.getenv("REST_AUTH_MODE") or "enforce").strip().lower()
CACHE_TTL = 60
_cache: dict[str, tuple[float, str | None]] = {}
# Request-local scope, set only after a valid bearer token.
#
# Default VUOTO, cioè nessun permesso (fail-closed). Fino al 2026-10-11 il
# default era "all": qualunque codice che girasse fuori dal middleware — o una
# rotta raggiunta senza token in modalità non-enforce — vedeva tutti gli
# utenti. In modalità `off`/`log` (dev, migrazione) l'assenza di token resta
# tollerata per scelta esplicita del deployment, non per un default.
_current_scope: ContextVar[str] = ContextVar("rest_auth_scope", default="")

def allowed_user(user_id: str) -> bool:
    scope = _current_scope.get()
    user = (user_id or "").strip().lower()
    if not scope:
        return MODE != "enforce"
    return scope == "all" or (bool(user) and user in {part for part in scope.split("+") if part})

def current_scope() -> str:
    return _current_scope.get()


# SPEC §810: a token narrowed to `code.capture` (mcp_tokens.capabilities) may
# reach ONLY these paths. Checked here, at the front door, because the actor
# resolver only runs on routes that ask who is calling: a route that never
# does would be open to any capture token with a valid scope.
CAPTURE_ONLY_PREFIXES = ("/v1/capture/",)          # prefixes, ending in "/"
CAPTURE_ONLY_EXACT = ("/v1/me", "/v1/me/", "/health", "/health/")
_CAPTURE_CAP = "code.capture"
_caps: dict[str, bool] = {}     # token hash -> "capture-only"; filled by _verify_hash


def capture_only_allows(path: str) -> bool:
    """On a SEGMENT boundary: `/v1/me` is not a prefix of `/v1/memories`, `/health` not of `/healthz`."""
    p = path or ""
    return p in CAPTURE_ONLY_EXACT or any(p.startswith(x) for x in CAPTURE_ONLY_PREFIXES)


_UNDEFINED_COLUMN = "42703"      # PostgreSQL SQLSTATE: the `capabilities` column (0009) does not exist


def _verify_hash(conn_factory: Callable, token_hash: str) -> Optional[str]:
    conn = conn_factory()
    try:
        with conn, conn.cursor() as cur:
            try:
                cur.execute(
                    "UPDATE mcp_tokens SET last_used_at=now() "
                    "WHERE token_hash=%s AND (expires_at IS NULL OR expires_at > now()) "
                    "RETURNING user_scope, capabilities", (token_hash,))
                row = cur.fetchone()
            except Exception as e:
                if getattr(e, "pgcode", None) != _UNDEFINED_COLUMN:
                    raise           # ANY other failure denies (fail closed); only a missing column falls back
                conn.rollback()     # schema without the capabilities column (0009)
                cur.execute(
                    "UPDATE mcp_tokens SET last_used_at=now() "
                    "WHERE token_hash=%s AND (expires_at IS NULL OR expires_at > now()) "
                    "RETURNING user_scope", (token_hash,))
                row = cur.fetchone()
            if not row:
                _caps.pop(token_hash, None)
                return None
            caps = row[1] if len(row) > 1 else None
            # Any capability set that includes capture is capture-ONLY here: the
            # minting route never mixes it with another one.
            if isinstance(caps, (list, tuple)) and _CAPTURE_CAP in caps:
                _caps[token_hash] = True
            else:
                _caps.pop(token_hash, None)
            # Uno scope NULL/vuoto non è una concessione ma un dato malformato:
            # niente ripiego su "all" (era `row[0] or "all"`).
            scope = (row[0] or "").strip().lower()
            return scope or None
    finally:
        conn.close()


# ── Secure defaults (SPEC §788) ──────────────────────────────────────────────
# The interactive API docs are a map of every route: off unless the operator
# asks (ERI_API_DOCS=1). They used to be public even in `enforce` mode.
_TRUTHY = ("1", "true", "yes", "on")


def docs_enabled() -> bool:
    return (os.getenv("ERI_API_DOCS") or "").strip().lower() in _TRUTHY


def docs_kwargs() -> dict:
    """`FastAPI(**rest_auth.docs_kwargs())`: no /docs, /redoc, /openapi.json by default."""
    return {} if docs_enabled() else {"docs_url": None, "redoc_url": None, "openapi_url": None}


class SecurityHeaders:
    """Pure ASGI middleware (SSE and WebSocket safe): `nosniff` and a no-referrer
    policy on every HTTP response, only when the route did not set them itself.
    Deliberately NOT here: X-Frame-Options (artifacts render in frames) and
    Cross-Origin-Resource-Policy (signed attachment URLs are read by native players)."""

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


def warn_if_not_enforced(service: str) -> None:
    """One loud line at start-up when requests without a token are let through."""
    if MODE != "enforce":
        log.warning("%s: REST_AUTH_MODE=%s: requests WITHOUT a valid token are %s. Fine on a "
                    "single-user machine reachable only from itself; do not expose this stack "
                    "until it is `enforce` (./install.sh --harden, docs/operate/hardening.md).",
                    service, MODE, "allowed" if MODE == "log" else "NOT checked at all")


def install(app, conn_factory: Callable, public_paths: Iterable[str] = ()):
    """Attach the auth middleware to a FastAPI app.

    conn_factory: returns a psycopg2 connection to the DB holding mcp_tokens.
    public_paths: exact request paths that never require a token.
    """
    public = {"/health", *public_paths}
    if docs_enabled():
        public |= {"/docs", "/openapi.json"}
    warn_if_not_enforced(getattr(app, "title", "api"))

    @app.middleware("http")
    async def _rest_auth(request, call_next):
        if MODE == "off" or request.method == "OPTIONS" or request.url.path in public:
            return await call_next(request)

        if len(request.headers.getlist("authorization")) > 1:
            from fastapi.responses import JSONResponse     # two credentials: which one is meant? neither
            return JSONResponse({"detail": "more than one Authorization header"}, status_code=400)
        auth = request.headers.get("authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        scope = None
        failed = False
        if token:
            h = hashlib.sha256(token.encode()).hexdigest()
            now = time.time()
            cached = _cache.get(h)
            if cached and cached[0] > now:
                scope = cached[1]
            else:
                try:
                    scope = _verify_hash(conn_factory, h)
                except Exception as e:
                    log.warning(f"token verify error: {e}")
                    scope, failed = None, True      # fail closed in enforce, noisy in log mode
                if not failed:                       # a failure is never remembered, as a grant or as a denial
                    if len(_cache) > 1000:
                        _cache.clear()
                    _cache[h] = (now + CACHE_TTL, scope)

        if scope and token and _caps.get(h) and not capture_only_allows(request.url.path):
            from fastapi.responses import JSONResponse
            log.warning(f"REST auth: capture-only token refused on {request.method} {request.url.path}")
            return JSONResponse({"detail": "this token is not allowed to do that"}, status_code=403,
                                headers={"X-Error-Code": "token.capability"})
        if failed and MODE != "enforce" and _caps.get(h) and not capture_only_allows(request.url.path):
            # log mode lets requests through (also while the database is still being created: first start), but a
            # token KNOWN to be capture-only whose lookup failed is still held to the capture routes
            from fastapi.responses import JSONResponse
            return JSONResponse({"detail": "token could not be verified"}, status_code=401)
        if scope:
            scope_token = _current_scope.set(scope)
            try:
                return await call_next(request)
            finally:
                _current_scope.reset(scope_token)
        client = request.client.host if request.client else "?"
        if MODE == "enforce":
            from fastapi.responses import JSONResponse
            log.warning(f"REST auth DENIED {request.method} {request.url.path} from {client}")
            return JSONResponse({"detail": "missing or invalid bearer token"}, status_code=401)
        log.warning(f"REST auth missing/invalid token (mode=log, allowed): "
                    f"{request.method} {request.url.path} from {client}")
        return await call_next(request)

    # Added LAST so it is the outermost layer: the 401 of the middleware above carries the headers too.
    app.add_middleware(SecurityHeaders)

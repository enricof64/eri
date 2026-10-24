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

MODE = os.getenv("REST_AUTH_MODE", "log").strip().lower()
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


def _verify_hash(conn_factory: Callable, token_hash: str) -> Optional[str]:
    conn = conn_factory()
    try:
        with conn, conn.cursor() as cur:
            cur.execute(
                "UPDATE mcp_tokens SET last_used_at=now() "
                "WHERE token_hash=%s AND (expires_at IS NULL OR expires_at > now()) "
                "RETURNING user_scope", (token_hash,))
            row = cur.fetchone()
            if not row:
                return None
            # Uno scope NULL/vuoto non è una concessione ma un dato malformato:
            # niente ripiego su "all" (era `row[0] or "all"`).
            scope = (row[0] or "").strip().lower()
            return scope or None
    finally:
        conn.close()


def install(app, conn_factory: Callable, public_paths: Iterable[str] = ()):
    """Attach the auth middleware to a FastAPI app.

    conn_factory: returns a psycopg2 connection to the DB holding mcp_tokens.
    public_paths: exact request paths that never require a token.
    """
    public = {"/health", "/docs", "/openapi.json", *public_paths}

    @app.middleware("http")
    async def _rest_auth(request, call_next):
        if MODE == "off" or request.method == "OPTIONS" or request.url.path in public:
            return await call_next(request)

        auth = request.headers.get("authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        scope = None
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
                    scope = None  # fail closed in enforce, noisy in log mode
                if len(_cache) > 1000:
                    _cache.clear()
                _cache[h] = (now + CACHE_TTL, scope)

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

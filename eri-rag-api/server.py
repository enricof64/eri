# SPDX-License-Identifier: MPL-2.0
import os, re, sys, time, uuid, json, logging, traceback, hashlib, secrets, threading
from pathlib import Path
from typing import Optional, List
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Depends, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, field_validator
import psycopg2, psycopg2.extras
from pgvector.psycopg2 import register_vector
import requests
import rest_auth

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("rag-api")

# LiteLLM alias, not the raw model name: routing GPU -> CPU fallback is the
# router's job (see router_settings.fallbacks in litellm/config.yaml).
EMBED_MODEL = os.getenv("EMBED_MODEL", "eri-embed")
EMBED_BATCH = int(os.getenv("EMBED_BATCH", "4"))
RERANK_URL  = os.getenv("RERANK_URL", "").rstrip("/")  # optional cross-encoder endpoint

DB = {
    "host":     os.getenv("POSTGRES_HOST"),
    "port":     os.getenv("POSTGRES_PORT", "5432"),
    "user":     os.getenv("POSTGRES_USER"),
    "password": os.getenv("POSTGRES_PASSWORD"),
    "dbname":   os.getenv("POSTGRES_DB"),
}

# Reliability audit 2026-12-04 (R12): without these, a Postgres that is in recovery or
# stalled leaves every request hanging until the TCP timeout. `statement_timeout` is
# the default for request-time queries; the startup DDL (HNSW build), prune and
# migrations ask for none (`long_running=True`) or run elsewhere.
PG_CONNECT_TIMEOUT_S = int(os.getenv("PG_CONNECT_TIMEOUT_S", "5"))
PG_STATEMENT_TIMEOUT_MS = int(os.getenv("PG_STATEMENT_TIMEOUT_MS", "60000"))


def _open_conn(long_running: bool = False):
    """A new connection with the request-time timeouts and the vector type registered."""
    opts = {"connect_timeout": PG_CONNECT_TIMEOUT_S}
    if not long_running and PG_STATEMENT_TIMEOUT_MS > 0:
        opts["options"] = f"-c statement_timeout={PG_STATEMENT_TIMEOUT_MS}"
    conn = psycopg2.connect(**DB, **opts)
    register_vector(conn)
    return conn


# ── Connection pool (D0 of the data plane) ───────────────────────────────────
# A new connection per request cost ~9-10 ms (TCP + auth + register_vector's type lookup), on
# every search, every registry refresh and every token verdict. Now request-time connections
# come from a psycopg2 ThreadedConnectionPool and go back to it on `close()`.
#
# * Sized for the sync routes (anyio's thread pool, ~40 threads): RAG_PG_POOL_MAX connections
#   are kept (default 8; the database allows 100). When all are busy a request waits at most
#   RAG_PG_POOL_WAIT_S and then opens a plain connection, closed after use: exactly today's
#   behaviour, so a burst never fails on the pool.
# * Reset: `close()` rolls back whatever the route left open (a read-only route never commits),
#   so a connection never goes back "idle in transaction"; a broken one is discarded.
# * Health: a connection idle for more than RAG_PG_POOL_PING_S is checked with `SELECT 1`
#   before use (a Postgres restart or an idle-session timeout kills it silently).
# * Long-running work (startup DDL, prune) never uses the pool: it has no statement_timeout.
# * RAG_PG_POOL_MAX=0 turns the pool off (a new connection per request, as before).
PG_POOL_MAX = max(0, int(os.getenv("RAG_PG_POOL_MAX", "8") or 0))
PG_POOL_WAIT_S = float(os.getenv("RAG_PG_POOL_WAIT_S", "0.25") or 0)
PG_POOL_PING_S = float(os.getenv("RAG_PG_POOL_PING_S", "30") or 0)


class _PooledConn:
    """The pool's connection as the routes see it: everything is the real connection's, except
    `close()`, which hands it back to the pool (rolled back) instead of closing it."""

    __slots__ = ("_conn", "_owner", "_returned")

    def __init__(self, conn, owner):
        object.__setattr__(self, "_conn", conn)
        object.__setattr__(self, "_owner", owner)
        object.__setattr__(self, "_returned", False)

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def __setattr__(self, name, value):
        setattr(self._conn, name, value)

    def __enter__(self):
        self._conn.__enter__()
        return self

    def __exit__(self, *exc):
        return self._conn.__exit__(*exc)

    @property
    def closed(self):
        return 1 if self._returned else self._conn.closed

    def close(self):
        if not self._returned:
            object.__setattr__(self, "_returned", True)
            self._owner.release(self._conn)


class _RagPool:
    """A ThreadedConnectionPool behind a semaphore (it raises PoolError when exhausted, it
    never waits), with a ping after a long idle and a reset on the way back."""

    def __init__(self, size: int):
        import psycopg2.pool as _pgpool      # here, not at import: the unit tests' psycopg2 double has no pool

        class _Pool(_pgpool.ThreadedConnectionPool):
            def _connect(self, key=None):      # psycopg2's own, plus timeouts and register_vector
                conn = _open_conn()
                if key is not None:
                    self._used[key] = conn
                    self._rused[id(conn)] = key
                else:
                    self._pool.append(conn)
                return conn

        self.size = size
        self._pool = _Pool(0, size)          # nothing opened before the first request...
        self._pool.minconn = size            # ...and up to `size` idle connections kept afterwards
        self._slots = threading.BoundedSemaphore(size)
        self._idle_since: dict = {}
        self.stats = {"hits": 0, "opened": 0, "overflow": 0, "discarded": 0}

    def acquire(self):
        if not self._slots.acquire(timeout=PG_POOL_WAIT_S):
            self.stats["overflow"] += 1
            return _open_conn()             # all busy: a plain connection, as before the pool
        try:
            for _ in range(self.size + 1):
                conn = self._pool.getconn()
                since = self._idle_since.pop(id(conn), None)
                if since is None:
                    self.stats["opened"] += 1
                    return _PooledConn(conn, self)
                if not conn.closed and (PG_POOL_PING_S <= 0 or time.monotonic() - since < PG_POOL_PING_S
                                        or self._alive(conn)):
                    self.stats["hits"] += 1
                    return _PooledConn(conn, self)
                self.stats["discarded"] += 1
                self._pool.putconn(conn, close=True)
            raise RuntimeError("no usable pooled connection")
        except BaseException:
            self._slots.release()
            raise

    @staticmethod
    def _alive(conn) -> bool:
        try:
            cur = conn.cursor()
            cur.execute("SELECT 1")
            cur.fetchone()
            cur.close()
            conn.rollback()
            return True
        except Exception:
            return False

    def release(self, conn):
        try:
            broken = bool(conn.closed)
            if not broken:
                try:
                    conn.rollback()      # what a read-only route left open; a no-op when idle
                    broken = conn.info.transaction_status != _TX_IDLE
                except Exception:
                    broken = True
            if broken:
                self.stats["discarded"] += 1
            else:
                self._idle_since[id(conn)] = time.monotonic()
            try:
                self._pool.putconn(conn, close=broken)
            except Exception:       # the pool was closed meanwhile (shutdown): just close it
                try:
                    conn.close()
                except Exception:
                    pass
        finally:
            self._slots.release()

    def close(self):
        try:
            self._pool.closeall()
        except Exception:
            pass


_TX_IDLE = getattr(getattr(psycopg2, "extensions", None), "TRANSACTION_STATUS_IDLE", 0)
_POOL = {"pool": None}
_POOL_LOCK = threading.Lock()


def _pool():
    if PG_POOL_MAX <= 0:
        return None
    p = _POOL["pool"]
    if p is None:
        with _POOL_LOCK:
            p = _POOL["pool"]
            if p is None:
                try:
                    p = _POOL["pool"] = _RagPool(PG_POOL_MAX)
                except ImportError:
                    return None
    return p


def _reset_pool() -> None:
    """Close every idle pooled connection and start afresh (shutdown; a test aiming at another database)."""
    with _POOL_LOCK:
        p, _POOL["pool"] = _POOL["pool"], None
    if p is not None:
        p.close()


def get_conn(long_running: bool = False):
    """A connection for one request: from the pool, or new for long-running work. Callers
    `close()` it as before; for a pooled one that is a rollback and a return to the pool."""
    pool = None if long_running else _pool()
    if pool is None:
        return _open_conn(long_running)
    return pool.acquire()


def ensure_vector_extension():
    """Create the pgvector extension on a plain connection, BEFORE get_conn().

    register_vector() needs the `vector` type to exist already. On a fresh
    database (a new install, #377) the lifespan used to call get_conn() first
    and crash with "vector type not found in the database", then crash-loop
    until eri-brain-api happened to create the extension: `docker compose up`
    reported the service unhealthy on every first start."""
    conn = psycopg2.connect(**DB, connect_timeout=PG_CONNECT_TIMEOUT_S)
    try:
        conn.autocommit = True
        conn.cursor().execute("CREATE EXTENSION IF NOT EXISTS vector")
    finally:
        conn.close()


# ── Chi chiama (audit multi-utente 2026-10-11, #2 e #16) ────────────────────
# Fino a qui l'unica autorizzazione era lo scope del bearer, e `user_id`
# valeva "alice" se mancava. Dietro la dashboard il bearer è il token di
# servizio ('all') per CHIUNQUE abbia fatto login: /rag/sources?user_id=alice
# restituiva l'archivio di Alice a ogni persona autenticata, e
# DELETE /rag/source/... cancellava. Ora decide l'attore — lo stesso
# risolutore di eri-brain-api (brain_core.auth): identità OIDC dalla porta interna
# della dashboard, token MCP con il suo scope, token di servizio.
#
# Il registro e i token si leggono dallo stesso Postgres (le tabelle sono di
# eri-brain-api), con una cache di 60 s come registry() e rest_auth.
for _p in ("/app/packages", str(Path(__file__).resolve().parent.parent / "packages")):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)
from brain_core.auth import deps as auth_deps  # noqa: E402
from brain_core.auth.actor import (ActorResolver, AuthConfig,  # noqa: E402
                                   VIA_LAN, VIA_MCP_TOKEN, VIA_SERVICE_TOKEN)
from brain_core.auth.headers import H_FORWARDED_EMAIL, bearer as _bearer  # noqa: E402
from brain_core.scopes.resolver import ScopeResolver  # noqa: E402
from brain_core.scopes import ownership as _own  # noqa: E402
from brain_core.scopes import spaces as _spaces  # noqa: E402

_REG: dict = {"exp": 0.0, "users": {}, "groups": {}, "grants": [], "primary": "",
              "spaces": {}, "space_members": {}, "projects": {}}


def registry(force: bool = False) -> dict:
    """Snapshot of the user registry (same shape as eri-brain-api.registry())."""
    if not force and time.time() < _REG["exp"]:
        return _REG
    conn = None
    try:
        conn = get_conn()
        cur = conn.cursor()
        try:
            # owner_id: serve a riconoscere la scope agente di uno spazio di
            # lavoro (ownership.is_space_scope), che non va mai servita fuori
            # dal suo spazio (SPEC §50).
            cur.execute("SELECT user_id, kind, emails, is_primary, active, is_admin, owner_id "
                        "FROM brain_users")
            rows = cur.fetchall()
        except Exception:
            conn.rollback()      # colonna owner_id non ancora creata
            cur.execute("SELECT user_id, kind, emails, is_primary, active, is_admin, NULL "
                        "FROM brain_users")
            rows = cur.fetchall()
        users = {r[0]: {"user_id": r[0], "kind": r[1], "emails": r[2] or [],
                        "is_primary": r[3], "active": r[4], "is_admin": r[5],
                        "owner_id": r[6] if len(r) > 6 else None}
                 for r in rows}
        cur.execute("SELECT user_id, shared_id FROM brain_user_groups")
        groups: dict = {}
        for uid, sid in cur.fetchall():
            groups.setdefault(uid, []).append(sid)
        try:
            cur.execute("SELECT subject, object, mode, granted_by "
                        "FROM brain_scope_grants ORDER BY subject, mode, object")
            grants = [tuple(r) for r in cur.fetchall()]
        except Exception:
            conn.rollback()
            grants = [(u, g, "member", "legacy") for u, gs in groups.items() for g in gs]
        try:
            spaces = _spaces.load_snapshot(cur)
        except Exception:
            conn.rollback()      # tabelle degli spazi assenti (0006 non applicata)
            spaces = dict(_spaces.EMPTY_SNAPSHOT)
        cur.close()
        _REG.update(spaces)
        primary = (next((u for u, d in users.items() if d["is_primary"] and d["active"]), None)
                   or next((u for u, d in users.items()
                            if d["kind"] == "human" and d["active"]), ""))
        _REG.update({"exp": time.time() + 60, "users": users, "groups": groups,
                     "grants": grants, "primary": primary})
    except Exception as e:
        # Registro illeggibile: si tiene la fotografia precedente. Se non ce
        # n'è mai stata una, nessuna identità risolve (fail-closed).
        log.warning(f"registry read failed: {e}")
    finally:
        if conn is not None:
            conn.close()
    return _REG


_scope_resolver = ScopeResolver(registry, lambda: registry().get("grants") or [])


def _token_scopes(part: str) -> List[str]:
    """Same expansion as eri-brain-api's: the scope itself + its member groups +
    its reader grants. Never the administrator shortcut (a token carries a
    person's data, not their powers)."""
    out: List[str] = []
    for s in _scope_resolver.merge_scopes(part):
        if s and s not in out:
            out.append(s)
    for g in _scope_resolver.outgoing(part):
        if g.object not in out and _scope_resolver.is_active(g.object):
            out.append(g.object)
    return out


_MCP_VERDICTS: dict = {}


def _verify_mcp(token: str) -> Optional[dict]:
    """sbmcp_ token → {"name", "user_scope", "allowed_scopes", "primary"} or
    None. Cached 60 s per hash (same window as rest_auth)."""
    h = hashlib.sha256((token or "").encode()).hexdigest()
    now = time.time()
    hit = _MCP_VERDICTS.get(h)
    if hit and hit[0] > now:
        return hit[1]
    conn = get_conn()
    try:
        cur = conn.cursor()
        live = "WHERE token_hash=%s AND (expires_at IS NULL OR expires_at > now())"
        try:
            cur.execute("SELECT name, user_scope, space_id, created_by, project_id, capabilities "
                        "FROM mcp_tokens " + live, (h,))
        except Exception:
            conn.rollback()     # schema without 0009: no project/capabilities
            try:
                cur.execute("SELECT name, user_scope, space_id, created_by FROM mcp_tokens " + live, (h,))
            except Exception:
                conn.rollback()     # schema without 0006: no space column
                cur.execute("SELECT name, user_scope FROM mcp_tokens " + live, (h,))
        row = cur.fetchone()
        cur.close()
    finally:
        conn.close()
    verdict = None
    scope = ((row[1] if row else "") or "").strip().lower()
    space_id = ((row[2] if row and len(row) > 2 else "") or "").strip()
    if row and scope and space_id:
        # Token legato a uno spazio: scope dall'appartenenza attuale di chi
        # l'ha emesso, come eri-brain-api (SPEC §50).
        owner = ((row[3] if len(row) > 3 else "") or "").strip().lower()
        # SPEC §65: a space token may be narrowed to one project and to some
        # capabilities — same verdict as eri-brain-api's /v1/mcp-tokens/verify.
        project_id = ((row[4] if len(row) > 4 else "") or "").strip()
        caps = list(row[5]) if len(row) > 5 and row[5] is not None else None
        try:
            active = _spaces.resolve_active_space(
                registry(), person=owner, bound=space_id,
                enabled=_spaces.spaces_enabled(os.environ), bound_project=project_id)
        except _spaces.SpaceError:
            active = None
        if active is not None and active.readable and _own.is_active(registry(), owner):
            verdict = {"valid": True, "name": row[0], "user_scope": scope,
                       **({"project_id": project_id} if project_id else {}),
                       **({"capabilities": sorted(caps)} if caps is not None else {}),
                       "space_id": space_id, "created_by": owner,
                       "allowed_scopes": list(active.readable),
                       "writable_scopes": [w for w in active.writable if w in active.readable],
                       "primary": owner, "person": owner}
    elif row and scope and "code.capture" in (list(row[5]) if len(row) > 5 and row[5] is not None else []):
        # SPEC §810: a personal capture token is its own person and nothing else (same verdict as eri-brain-api's verify);
        # the capabilities travel with it so every consumer of this verdict can confine it
        one = [x.strip() for x in scope.split("+") if x.strip()][:1]
        if one and scope != "all" and _own.is_active(registry(), one[0]):     # a deactivated person has no token
            verdict = {"valid": True, "name": row[0], "user_scope": one[0], "allowed_scopes": one,
                       "writable_scopes": one, "primary": one[0], "person": one[0],
                       "capabilities": sorted(row[5])}
    elif row and scope and scope != "all" and not _own.token_person(
            registry(), next((x.strip() for x in scope.split("+") if x.strip()), "")):
        verdict = None      # the person the token speaks for is gone: so is the token (audit 2026-12, H1)
    elif row and scope:
        allowed: List[str] = ["all"] if scope == "all" else []
        writable: List[str] = []
        if scope != "all":
            for part in scope.split("+"):
                for x in _token_scopes(part.strip()):
                    if x and x not in allowed:
                        allowed.append(x)
                # where it may WRITE: never through a `reader` grant
                for x in _scope_resolver.writable_of(part.strip()):
                    if x and x not in writable:
                        writable.append(x)
        verdict = {"valid": True, "name": row[0], "user_scope": scope,
                   "allowed_scopes": allowed, "primary": registry().get("primary") or ""}
        if scope != "all":
            # who the token IS, not the installation owner (eri-brain-api's verify says the same)
            verdict["primary"] = verdict["person"] = _own.token_person(
                registry(), next((x.strip() for x in scope.split("+") if x.strip()), ""))
            verdict["writable_scopes"] = [w for w in writable if w in allowed]
        if len(row) > 5 and row[5] is not None:
            verdict["capabilities"] = sorted(row[5])        # defence in depth: the verdict never hides a narrowing
    if len(_MCP_VERDICTS) > 1000:
        _MCP_VERDICTS.clear()
    _MCP_VERDICTS[h] = (now + 60, verdict)
    return verdict


def _verify_imp(token: str, admin: str):
    """«Configura come» session of `admin` (table owned by eri-brain-api, read here)."""
    from brain_core.auth.impersonation import verify_session
    conn = get_conn()
    try:
        return verify_session(conn, token, admin)
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        return None     # no table / DB trouble: fail closed (a 403 upstream)
    finally:
        conn.close()


class _RagActorResolver(ActorResolver):
    """An identity header this service does not trust is a configuration
    error, not "no identity": it only arrives through the dashboard's
    authenticated port, and ignoring it would fall back to the service token
    the proxy injects — i.e. 'all' for whoever signed in. Refuse instead."""

    def resolve_headers(self, headers, path: str = ""):
        if not self.config.trust_identity_header:
            h = {str(k).lower(): v for k, v in dict(headers).items()}
            if (h.get(H_FORWARDED_EMAIL) or "").strip():
                raise HTTPException(403, "identity header present but not trusted "
                                         "(set BRAIN_TRUST_IDENTITY_HEADER=1)")
        return super().resolve_headers(headers, path)


auth_deps.set_resolver(_RagActorResolver(registry, AuthConfig.from_env(), _verify_mcp, _verify_imp))


def _actor():
    return auth_deps.current_actor()


def norm_user(user_id: str, *, project_filtered: bool = False) -> str:
    """Authorise and normalise a user_id from a request.

    Empty = the caller (never a hard-coded person). It must fall inside the
    actor's data scope (administrators pass) AND the bearer scope."""
    act = _actor()
    # Senza user_id: la persona, o in uno spazio di lavoro la sua scope.
    user = (user_id or "").strip().lower() or act.data_user
    if act.space is not None and act.space.project_filter is not None and not project_filtered:
        # Membri a progetti selezionati: solo /v1/search, che filtra per
        # progetto nella query (SPEC §51); le altre rotte restano chiuse.
        raise HTTPException(403, "project-scoped members cannot use this route",
                            headers={"X-Error-Code": "space.project_scoped"})
    act.ensure_scope(user)
    # Same rule as eri-brain-api's norm_user: with an MCP token the actor IS the bearer, already
    # expanded by the verifier (groups, owned agents, `reader` grants, a later membership);
    # the raw check on the token's user_scope parts alone would deny precisely that
    # expansion, so a grant that works on eri-brain-api failed here.
    if act.via != "mcp-token" and not rest_auth.allowed_user(user):
        raise HTTPException(403, "token is not authorized for this user")
    return user


def _explicit_user(user_id: str) -> str:
    """Write paths: the owner of what is written must be stated, and the
    caller must be allowed to WRITE there — a `reader` grant only reads."""
    if not (user_id or "").strip():
        raise HTTPException(422, "user_id is required")
    user = norm_user(user_id)
    return _actor().ensure_write(user)


_SERVICE_TOKEN_NAMES = {n.strip().lower() for n in
                        (os.getenv("BRAIN_SERVICE_TOKEN_NAMES") or "internal-services").split(",")
                        if n.strip()}


def require_service(request: Request):
    """Dependency: container-to-container credential only.

    The job and distillation queues hand out full document text of every
    user, and the status routes describe the whole pipeline: no person —
    not even an administrator at the dashboard — and no personal token with
    scope 'all' reaches them."""
    act = _actor()
    if act.via == VIA_SERVICE_TOKEN:
        return act
    if act.via == VIA_MCP_TOKEN and act.unrestricted:
        tok = _bearer(request.headers)
        rest = os.getenv("BRAIN_REST_TOKEN", "")
        if rest and tok and secrets.compare_digest(tok.encode(), rest.encode()):
            return act
        name = ((_verify_mcp(tok) or {}).get("name") or "").strip().lower()
        if name in _SERVICE_TOKEN_NAMES:
            return act
    raise HTTPException(403, "service credential required",
                        headers={"X-Error-Code": "auth.service_only"})

# bge-m3 now lives behind LiteLLM (OpenAI /v1/embeddings), served on-demand by
# llama-swap: GPU with a 30s TTL, so it frees VRAM as soon as the burst is over
# instead of squatting on it. If the GPU is full (a deep coding session holds
# it) LiteLLM's router falls back to the CPU copy, which sits in a persistent
# llama-swap group and is never evicted — retrieval never hard-fails.
#
# Vectors verified identical to the previous ollama-bge-gpu output
# (cosine 1.00000): ollama IS llama.cpp underneath, so the 43k-chunk pgvector
# corpus stays valid and needed no re-embedding.
EMBED_URL   = os.getenv("EMBED_BASE_URL", "http://litellm:4000/v1")
EMBED_KEY   = os.getenv("EMBED_API_KEY", "none")
# Cold-loading bge-m3 on the GPU costs a couple of seconds after a TTL expiry,
# and the CPU fallback is slower still, so keep the old generous timeout.
EMBED_TIMEOUT = int(os.getenv("EMBED_TIMEOUT", "240"))
# SPEC §830.1: the column is vector(1024). `dimensions` is sent only to models that
# accept it, a vector of another width is refused with the fix (never stored).
from brain_core import embed_dims as _embed_dims  # noqa: E402
EMBED_DIMS = _embed_dims.load(model=EMBED_MODEL)

def embed(text: str) -> list:
    return embed_batch([text])[0]

# Total time budget of one embed_batch call: the batch attempt plus the one-by-one fallback.
EMBED_TOTAL_DEADLINE_S = float(os.getenv("EMBED_TOTAL_DEADLINE_S", "300"))


def _embedder_unreachable(e: Exception) -> bool:
    """The embedder is DOWN or too slow (not "this text is bad"): one-by-one cannot help."""
    kinds = tuple(k for k in (getattr(requests, "ConnectionError", None), getattr(requests, "Timeout", None)) if k)
    return bool(kinds) and isinstance(e, kinds)


def embed_batch(texts: list) -> list:
    """Embed many texts in one OpenAI /v1/embeddings call. If the batch is REJECTED (a content
    problem) it falls back to one-by-one, which lets a partially healthy backend make progress.
    If the embedder is unreachable or times out it fails at once: retrying text by text with
    240 s each (audit R13) blocked a thread for up to 64 x 240 s. The whole call is bounded
    by EMBED_TOTAL_DEADLINE_S."""
    texts = [t[:8000] for t in texts]
    headers = {"Authorization": f"Bearer {EMBED_KEY}"}
    started = time.monotonic()

    def _post(payload_input, timeout=EMBED_TIMEOUT):
        r = requests.post(f"{EMBED_URL}/embeddings",
            json=EMBED_DIMS.apply({"model": EMBED_MODEL, "input": payload_input}),
            headers=headers, timeout=timeout)
        r.raise_for_status()
        # OpenAI does not promise ordered output: sort by index before use.
        data = sorted(r.json()["data"], key=lambda d: d.get("index", 0))
        return [EMBED_DIMS.fit(d["embedding"]) for d in data]

    try:
        embs = _post(texts, min(EMBED_TIMEOUT, EMBED_TOTAL_DEADLINE_S))
        if len(embs) == len(texts):
            return embs
        raise ValueError("batch embed returned wrong count")
    except _embed_dims.EmbedDimensionError:
        raise   # the model is wrong, not the batch: one-by-one would fail the same way
    except Exception as e:
        if _embedder_unreachable(e):
            log.warning(f"batch embed failed, embedder unreachable ({type(e).__name__}): not retrying one by one")
            raise
        log.warning(f"batch embed failed ({e}), falling back to sequential")
        out = []
        for t in texts:
            remaining = EMBED_TOTAL_DEADLINE_S - (time.monotonic() - started)
            if remaining <= 0:
                raise RuntimeError(f"embed fallback deadline of {EMBED_TOTAL_DEADLINE_S:.0f}s exceeded "
                                   f"after {len(out)}/{len(texts)} texts")
            out.append(_post([t], min(EMBED_TIMEOUT, remaining))[0])
        return out

CHUNK_SIZE, CHUNK_OVER, CHUNK_MIN = 800, 100, 40

# N9 (contextual retrieval): a chunk from «the fourth paragraph of a contract» does not say WHICH contract, so the
# paraphrase queries (recall@10 .44, docs/benchmarks/rag-fts-relaxed.md) do not find it. With RAG_CONTEXTUAL_EMBED=1 the
# text that is EMBEDDED starts with a one-line header (title, source, date); the stored text, the FTS and the
# citations stay the raw chunk. Off by default: it applies to documents ingested from now on and leaves the old chunks
# as they are (same vector space, so the corpus can be mixed); re-embedding the whole corpus is a separate decision.
CONTEXTUAL_EMBED = os.getenv("RAG_CONTEXTUAL_EMBED", "0").strip().lower() in ("1", "true", "yes", "on")


def embed_header(title, source, doc_date) -> str:
    """The one-line context in front of an embedded chunk, '' when the feature is off or there is nothing to say."""
    if not CONTEXTUAL_EMBED:
        return ""
    bits = [str(x).strip()[:120] for x in (title, source, doc_date) if x and str(x).strip()]
    return (" | ".join(bits) + "\n") if bits else ""
# Spazio riservato agli indici di chunk di una singola parte. Una parte e'
# limitata da RAG_PART_MAX_CHARS in eri-brain-ingest (400k) e dal tetto di 2M
# caratteri del modello qui sotto: 2M / CHUNK_MIN = 50.000 chunk nel caso
# assurdo, quindi 100.000 non puo' essere superato e le parti non si
# accavallano mai negli indici.
CHUNK_INDEX_STRIDE = 100_000

def chunk_text(text: str):
    """Split into ~CHUNK_SIZE chunks, preferring paragraph then sentence
    boundaries so chunks stay semantically coherent for embedding."""
    return [c for c, _a, _b in chunk_spans(text)]

def chunk_spans(text: str):
    """`chunk_text` with where each chunk is: [(chunk, start, end), …], with
    `text[start:end].strip() == chunk` (SPEC §156: the pages of a chunk)."""
    chunks, start, n = [], 0, len(text)
    while start < n:
        end = min(start + CHUNK_SIZE, n)
        if end < n:
            window = text[start:end]
            cut = window.rfind("\n\n")
            if cut < CHUNK_SIZE // 2:
                cut = max(window.rfind(". "), window.rfind("! "), window.rfind("? "), window.rfind("\n"))
            if cut >= CHUNK_SIZE // 2:
                end = start + cut + 1
        raw = text[start:end]
        c = raw.strip()
        if len(c) > CHUNK_MIN:
            lead = len(raw) - len(raw.lstrip())
            chunks.append((c, start + lead, start + lead + len(c)))
        if end >= n:
            break
        start = max(end - CHUNK_OVER, start + 1)
    return chunks

# The table used to have another name (renamed by migration 0026). The service never
# creates it and refuses to start while it exists: a second, empty table next to the
# full one would silently hide every document.
LEGACY_TABLE = "jarvis_rag"


def guard_legacy_table(cur) -> None:
    """Fail loudly, before any CREATE, when the pre-0026 table is still there."""
    cur.execute("SELECT to_regclass(%s) IS NOT NULL, to_regclass('public.eri_rag') IS NOT NULL",
                (f"public.{LEGACY_TABLE}",))
    legacy, current = cur.fetchone()
    if legacy and current:
        raise RuntimeError(
            f"both {LEGACY_TABLE} and eri_rag exist: refusing to start. Keep the one that holds "
            "the documents and drop the other, or run migration 0026 "
            "(packages/brain_core/db/migrate.py), which does it when one of them is empty")
    if legacy:
        raise RuntimeError(
            f"{LEGACY_TABLE} still exists: run packages/brain_core/db/migrate.py "
            "(migration 0026_rename_rag_table) with the writers stopped, then start this service")


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_vector_extension()
    conn = get_conn(long_running=True)     # the HNSW build below can take minutes
    cur = conn.cursor()
    cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
    guard_legacy_table(cur)
    cur.execute("""CREATE TABLE IF NOT EXISTS eri_rag (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        embedding vector(1024), payload JSONB,
        created_at TIMESTAMPTZ DEFAULT NOW())""")
    cur.execute("""CREATE INDEX IF NOT EXISTS eri_rag_hnsw
        ON eri_rag USING hnsw (embedding vector_cosine_ops)""")
    cur.execute("CREATE INDEX IF NOT EXISTS eri_rag_user_idx ON eri_rag ((payload->>'user_id'))")
    cur.execute("CREATE INDEX IF NOT EXISTS eri_rag_doc_idx ON eri_rag ((payload->>'doc_id'))")
    cur.execute("CREATE INDEX IF NOT EXISTS eri_rag_source_idx ON eri_rag ((payload->>'source'))")
    # The next three are also migration 0031 (same names, same definitions: a different name
    # would build a second index): migrations are not applied at every start, so a database
    # the runner has not reached yet still gets them here (docs/operate/rag-indexes.md).
    # Prefix search on doc_id (SPEC §21.6, a project's folders): the plain
    # btree above cannot serve `LIKE 'prefix%'` outside the C collation.
    cur.execute("""CREATE INDEX IF NOT EXISTS eri_rag_doc_prefix_idx
        ON eri_rag ((payload->>'doc_id') text_pattern_ops)""")
    # One row per DOCUMENT (its chunk 0) for POST /v1/documents/query: list
    # and count read only these rows, never every chunk. Partial, so it holds
    # ~one entry per document and the planner uses it whenever the query
    # carries the same predicate (DOC_HEAD).
    cur.execute("""CREATE INDEX IF NOT EXISTS eri_rag_doc_head_idx
        ON eri_rag ((payload->>'user_id'), (payload->>'source'), created_at)
        WHERE (payload->>'chunk_index') = '0'""")
    cur.execute("""CREATE INDEX IF NOT EXISTS eri_rag_doc_date_idx
        ON eri_rag ((payload->>'user_id'), (payload->>'doc_date'))
        WHERE (payload->>'chunk_index') = '0'""")
    # 'simple' config: language-agnostic (content is mixed IT/FR/EN);
    # 'italian' adds stemming so 'contratti' matches 'contratto'
    cur.execute("""CREATE INDEX IF NOT EXISTS eri_rag_fts
        ON eri_rag USING gin (to_tsvector('simple', payload->>'text'))""")
    cur.execute("""CREATE INDEX IF NOT EXISTS eri_rag_fts_it
        ON eri_rag USING gin (to_tsvector('italian', payload->>'text'))""")
    cur.execute("""CREATE TABLE IF NOT EXISTS ingest_jobs (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        job_key TEXT NOT NULL UNIQUE,
        kind TEXT NOT NULL,
        payload JSONB NOT NULL,
        status TEXT NOT NULL DEFAULT 'queued',
        attempts INTEGER NOT NULL DEFAULT 0,
        run_after TIMESTAMPTZ NOT NULL DEFAULT now(),
        lease_until TIMESTAMPTZ,
        last_error TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        completed_at TIMESTAMPTZ,
        logical_key TEXT,
        priority INTEGER NOT NULL DEFAULT 100
    )""")
    cur.execute("ALTER TABLE ingest_jobs ADD COLUMN IF NOT EXISTS logical_key TEXT")
    cur.execute("ALTER TABLE ingest_jobs ADD COLUMN IF NOT EXISTS priority INTEGER NOT NULL DEFAULT 100")
    cur.execute("""CREATE TABLE IF NOT EXISTS ingest_tombstones (
        user_id TEXT NOT NULL, source TEXT NOT NULL, doc_id TEXT NOT NULL,
        reason TEXT NOT NULL DEFAULT 'stale', deleted_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (user_id, source, doc_id)
    )""")
    cur.execute("""CREATE TABLE IF NOT EXISTS ingest_source_status (
        source TEXT PRIMARY KEY, status TEXT NOT NULL, details JSONB NOT NULL DEFAULT '{}'::jsonb,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )""")
    cur.execute("""CREATE INDEX IF NOT EXISTS ingest_jobs_ready_idx
        ON ingest_jobs (status, run_after) WHERE status IN ('queued','running')""")
    cur.execute("""CREATE TABLE IF NOT EXISTS distill_candidates (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        candidate_key TEXT NOT NULL UNIQUE,
        logical_key TEXT NOT NULL,
        user_id TEXT NOT NULL,
        source TEXT NOT NULL,
        doc_id TEXT NOT NULL,
        title TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        source_date TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'queued',
        attempts INTEGER NOT NULL DEFAULT 0,
        lease_until TIMESTAMPTZ,
        last_error TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        completed_at TIMESTAMPTZ
    )""")
    cur.execute("""CREATE INDEX IF NOT EXISTS distill_candidates_ready_idx
        ON distill_candidates (status, created_at) WHERE status IN ('queued','running')""")
    # document classifier verdict (migration 0020_distill_classification; the same columns for a DB the migrator did not touch)
    for col, typ in (("doc_type", "text"), ("doc_subject", "text"), ("doc_author", "text"), ("doc_mode", "text"),
                     ("decision", "text"), ("classification", "jsonb"), ("classified_at", "timestamptz")):
        cur.execute(f"ALTER TABLE distill_candidates ADD COLUMN IF NOT EXISTS {col} {typ}")
    conn.commit(); cur.close(); conn.close()
    log.info("DB ready")
    try:
        log.info("Pre-warming BGE-M3...")
        embed("warmup")
        log.info("BGE-M3 ready")
    except Exception as e:
        log.warning(f"warmup failed: {e}")
    yield
    _reset_pool()

app = FastAPI(title="ERI RAG API", lifespan=lifespan, **rest_auth.docs_kwargs())
CORS_ORIGINS = [o.strip() for o in os.getenv(
    "CORS_ORIGINS", "http://localhost:8769"
).split(",") if o.strip()]
app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS,
                   allow_methods=["GET", "POST", "DELETE"], allow_headers=["Authorization", "Content-Type"])

# ── Document date and metadata (SPEC §119) ──────────────────────────────────
# `created_at` is when a chunk was WRITTEN, not the date of the document. The
# connectors know the real one (Paperless `created`, the WebDAV mtime, the day
# of a calendar event or of a photo day) and send it as `doc_date`; `meta`
# carries a few names the source knows (Paperless correspondent and document
# type). Both live in every chunk's payload, so a document head (chunk 0)
# answers a filter without a join. Unknown → absent, never invented.
DOC_META_KEYS = ("correspondent", "document_type")
DOC_META_MAX = 200


def normalize_doc_date(v) -> Optional[str]:
    """'YYYY-MM-DD' from a date or an ISO date-time (the date part as written:
    no timezone conversion, a Paperless `created` of 2026-01-31T23:30+01:00 is
    the 31st). Years outside 1900-2100 are rejected as garbage."""
    if v is None:
        return None
    s = str(v).strip()
    if not s:
        return None
    from datetime import date as _date
    try:
        d = _date.fromisoformat(s[:10])
    except ValueError:
        raise ValueError("doc_date must be an ISO date (YYYY-MM-DD…)")
    if not 1900 <= d.year <= 2100:
        raise ValueError("doc_date year out of range")
    return d.isoformat()


def normalize_meta(v) -> Optional[dict]:
    """Only the whitelisted keys, non-empty strings, clipped. None if empty."""
    if not v:
        return None
    if not isinstance(v, dict):
        raise ValueError("meta must be an object")
    out = {}
    for k in DOC_META_KEYS:
        x = v.get(k)
        if isinstance(x, str) and x.strip():
            out[k] = x.strip()[:DOC_META_MAX]
    return out or None


class IngestRequest(BaseModel):
    # Il tetto resta 2M ed e' voluto: da qui in avanti e' il tetto di una PARTE,
    # non di un documento. Alzarlo non avrebbe risolto niente, avrebbe solo
    # spostato il muro e sostituito un 422 pulito con un guasto peggiore — il
    # worker di eri-brain-ingest chiama /v1/ingest con timeout 180 s, e l'embedding
    # misurato costa ~38 s ogni 2M caratteri (2856 chunk), quindi oltre ~9M
    # caratteri il client stacca mentre il server sta ancora lavorando: job
    # marcato fallito, ritentato otto volte, GPU sprecata e nessun errore
    # comprensibile. eri-brain-ingest spezza a monte (RAG_PART_MAX_CHARS).
    text: str = Field(min_length=1, max_length=2_000_000)
    source: str = Field(min_length=1, max_length=80)
    title: str = Field(default="", max_length=500)
    doc_id: str = Field(default="", max_length=1000)
    file_type: str = Field(default="text", max_length=80)
    user_id: str = Field(default="", max_length=80)
    content_hash: str = Field(default="", max_length=128)
    pipeline_version: str = Field(default="v1", max_length=80)
    priority: int = Field(default=100, ge=1, le=1000)
    tags: Optional[list[str]] = Field(default=None, max_length=50)
    category: Optional[str] = Field(default=None, max_length=100)
    ocr_metadata: Optional[dict] = None
    # Un libro da 800 pagine non entra in una richiesta sola: eri-brain-ingest lo
    # spezza e ogni parte diventa un job indipendente, ritentabile da solo.
    # Tutte le parti conservano pero' lo STESSO doc_id, perche' quello e' la
    # chiave su cui poggiano quattro cose che nessuno tocca qui: lo spazzino
    # degli obsoleti in eri-brain-ingest (`stale = set(known) - live_ids`), il
    # mirror markdown, GET /v1/document e la coda di distillazione. Un doc_id
    # con suffisso (#p2, #p3) le avrebbe rotte tutte e quattro — la prima in
    # modo silenzioso e distruttivo, perche' il listato WebDAV non contiene i
    # suffissi e al giro successivo le parti 2..N sarebbero state cancellate
    # come obsolete subito dopo essere state indicizzate.
    part_index: int = Field(default=0, ge=0, le=999)
    part_total: int = Field(default=1, ge=1, le=1000)
    doc_date: Optional[str] = Field(default=None, max_length=40)
    meta: Optional[dict] = None
    # SPEC §156: where each PDF page starts in `text`, [[offset, page], …].
    # Not part of the content: it changes no hash and no job key.
    page_starts: Optional[List[List[int]]] = Field(default=None, max_length=20_000)

    @field_validator("doc_date")
    @classmethod
    def _doc_date(cls, v):
        return normalize_doc_date(v)

    @field_validator("meta")
    @classmethod
    def _meta(cls, v):
        return normalize_meta(v)

    @field_validator("page_starts")
    @classmethod
    def _page_starts(cls, v):
        return normalize_page_starts(v)


def normalize_page_starts(v) -> Optional[List[List[int]]]:
    """Well-formed pairs only (offset >= 0, page >= 1), offsets increasing;
    anything else is dropped, never repaired into a page that is not there."""
    out: List[List[int]] = []
    for pair in v or []:
        if (not isinstance(pair, (list, tuple)) or len(pair) != 2
                or any(isinstance(x, bool) or not isinstance(x, int) for x in pair)):
            continue
        off, page = pair
        if off < 0 or not 1 <= page <= 100_000 or (out and off <= out[-1][0]):
            continue
        out.append([off, page])
    return out or None


def chunk_pages(page_starts: Optional[List[List[int]]], start: int, end: int):
    """(page_start, page_end) of the chars [start, end), or None."""
    if not page_starts:
        return None
    first = last = None
    for off, page in page_starts:
        if off <= start:
            first = page
        if off < end:
            last = page
        else:
            break
    if first is None:
        return None
    return first, max(first, last or first)

class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=8_000)
    source: Optional[str] = Field(default=None, max_length=80)
    user_id: str = Field(default="", max_length=80)
    # Tutti gli scope leggibili dal chiamante, quando sono più di uno. /v1/ask
    # faceva una chiamata per scope e poi fondeva le liste: sbagliato due volte.
    # Primo, pagava un rerank CPU per scope, e il cross-encoder costa ~250 ms
    # per documento (misurato: 12 doc = 3,44 s) — il doppio del necessario.
    # Secondo, e peggio, i punteggi delle due liste non sono confrontabili: il
    # campo `score` qui sotto è la cosine quando il chunk arriva dalla gamba
    # vettoriale, ma `rrf*K` (0,90-0,98) quando arriva solo dalla gamba FTS,
    # quindi ordinare due liste per `score` faceva vincere gli hit puramente
    # lessicali e buttava via l'ordinamento del reranker, appena pagato.
    # Una sola query su tutti gli scope dà UN ranking, coerente per costruzione.
    user_ids: Optional[List[str]] = Field(default=None, max_length=16)
    limit: int = Field(default=10, ge=1, le=100)
    # Restrict to documents whose doc_id starts with one of these prefixes
    # (OR-ed). Used by brain-assist to search one project's folders: the
    # Nextcloud doc_id is the WebDAV href, so a folder is a prefix.
    doc_id_prefixes: Optional[List[str]] = Field(default=None, max_length=10)

    @field_validator("doc_id_prefixes")
    @classmethod
    def _prefixes(cls, v):
        if v is None:
            return None
        out = [p for p in v if isinstance(p, str) and p.strip()]
        if any(len(p) > 1000 for p in out):
            raise ValueError("doc_id prefix too long")
        return out or None


def like_prefix(prefix: str) -> str:
    """A LIKE pattern matching `prefix` literally at the start. Backslash is
    LIKE's default escape; no explicit ESCAPE clause, so the planner can turn
    the constant prefix into an index range."""
    return prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"

@app.get("/health")
def health(): return {"status": "ok"}

_SOURCES_TTL = 300.0
_sources_cache: dict = {"at": 0.0, "rows": None}


def _distinct_sources():
    """Sources actually present in the index (not a hardcoded list). Cached for a few minutes: the scan reads the
    whole table, and the route that serves it is reachable without a token (V5-M1)."""
    now = time.monotonic()
    if _sources_cache["rows"] is not None and now - _sources_cache["at"] < _SOURCES_TTL:
        return list(_sources_cache["rows"])
    try:
        conn = get_conn()
        try:
            cur = conn.cursor()
            cur.execute("""SELECT DISTINCT payload->>'source' FROM eri_rag
                WHERE payload->>'source' IS NOT NULL ORDER BY 1""")
            rows = [r[0] for r in cur.fetchall() if r[0]]
            cur.close()
            _sources_cache.update(at=now, rows=rows)
            return list(rows)
        finally:
            conn.close()
    except Exception as e:
        log.warning(f"_distinct_sources failed: {e}")
        return ["paperless", "nextcloud", "affine"]


def _caller_proved_identity() -> bool:
    """True only for a caller that PRESENTED a credential. /v1/about is a public route: the anonymous LAN fallback
    does not count (same rule as eri-brain-api's /v1/about, SPEC 788)."""
    try:
        return _actor().via != VIA_LAN
    except Exception:  # noqa: BLE001 - no actor context / refused: anonymous
        return False


@app.get("/v1/about")
def about():
    return {
        "name": "ERI RAG API",
        "license": "MPL-2.0",
        "source": (os.getenv("ERI_SOURCE_URL") or "https://github.com/enricof64/eri").strip(),
        "description": (
            "Document knowledge base for ERI. Documents from "
            "Paperless (scanned/archived docs), Nextcloud (personal files), AFFiNE "
            "(notes), SiYuan and the native ERI wiki, HiNotes (transcripts), Monica (CRM) and other "
            "ingested sources are chunked (~800 chars, paragraph-aware), embedded "
            "with bge-m3 and stored in pgvector. Search is cosine similarity, "
            "filtered per user_id and optionally per source."
        ),
        # the table scan and the names of what is indexed are for callers that proved who they are
        "sources": _distinct_sources() if _caller_proved_identity() else [],
        "endpoints": {
            "POST /v1/search": "{query, user_id, source?, limit} → top chunks with scores",
            "GET /v1/sources": "list indexed documents (user_id, source?)",
            "POST /v1/documents/query": "list or count DOCUMENTS (not chunks) with "
                                        "whitelisted filters and group_by; no semantic search",
            "GET /v1/document?doc_id=": "full document chunks in order",
            "POST /v1/ingest": "add/refresh a document (service only)",
            "DELETE /v1/source/{doc_id}": "remove a document (service only)",
            "PATCH /v1/documents/meta": "backfill doc_date/meta of indexed documents (service only)",
            "PATCH /v1/documents/pages": "backfill page_start/page_end of indexed PDF chunks (service only)",
        },
    }

@app.post("/v1/ingest")
def ingest(req: IngestRequest, act = Depends(require_service)):
    # service-only (V5-M1): the only caller is the eri-brain-ingest queue worker. A person's token could otherwise push 2 MB blocks
    # straight to the embedder and write arbitrary source/meta/ocr_metadata or clear tombstones.
    user = _explicit_user(req.user_id)
    part = f" parte {req.part_index + 1}/{req.part_total}" if req.part_total > 1 else ""
    log.info(f"INGEST: {req.source}{part} ({len(req.text)} chars)")     # no title, no user: both name a person (audit P-8)
    spans = chunk_spans(req.text)
    chunks = [c for c, _a, _b in spans]
    if not chunks:
        return {"stored": 0, "total_chunks": 0, "status": "empty"}
    conn = get_conn()
    stored = 0
    try:
        cur = conn.cursor()
        # Serialize updates to one logical document. The database unique index
        # below remains the final integrity guard if multiple workers race.
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))",
                    (f"{user}\x1f{req.source}\x1f{req.doc_id}",))
        if req.doc_id and req.content_hash:
            # Si cancella per VERSIONE, non "tutto cio' che porta questo doc_id".
            # La differenza conta solo con i documenti spezzati, ma li' e'
            # decisiva: un DELETE per doc_id fatto dalla parte 3 cancellerebbe
            # le parti 1 e 2 appena indicizzate. Cosi' invece l'operazione e'
            # idempotente e indipendente dall'ordine di arrivo delle parti —
            # qualunque parte della versione nuova sfratta l'intera versione
            # vecchia, e nessuna parte tocca le sorelle.
            cur.execute("""DELETE FROM eri_rag
                WHERE payload->>'doc_id' = %s AND payload->>'user_id' = %s
                  AND payload->>'source' = %s
                  AND (payload->>'content_hash' IS DISTINCT FROM %s
                       OR COALESCE(payload->>'pipeline_version','v1') <> %s)""",
                (req.doc_id, user, req.source, req.content_hash, req.pipeline_version))
            if cur.rowcount:
                log.info(f"INGEST: content changed for doc_id={req.doc_id}, "
                         f"replacing {cur.rowcount} stale chunks")
            # "Gia' indicizzato" e' una domanda sulla PARTE, non sul documento:
            # con il controllo per documento la presenza della parte 1 avrebbe
            # dichiarato invariato un libro di cui mancano le parti 2..N.
            cur.execute("""SELECT 1 FROM eri_rag
                WHERE payload->>'doc_id' = %s AND payload->>'user_id' = %s
                  AND payload->>'source' = %s AND payload->>'content_hash' = %s
                  AND COALESCE(payload->>'pipeline_version','v1') = %s
                  AND COALESCE(payload->>'part_index','0') = %s LIMIT 1""",
                (req.doc_id, user, req.source, req.content_hash,
                 req.pipeline_version, str(req.part_index)))
            if cur.fetchone():
                # Same text, same pipeline: no re-embedding, but a date or a
                # metadata the connector now knows is written on the chunks.
                apply_doc_meta(cur, user, req.source, req.doc_id, req.doc_date, req.meta)
                # Il commit serve: lo sfratto della versione vecchia qui sopra
                # e' lavoro vero anche quando questa parte non va riscritta.
                conn.commit(); cur.close()
                return {"stored": 0, "total_chunks": len(chunks), "status": "unchanged"}
        cur.execute("DELETE FROM ingest_tombstones WHERE user_id=%s AND source=%s AND doc_id=%s",
                    (user, req.source, req.doc_id))
        for i0 in range(0, len(chunks), EMBED_BATCH):
            batch = chunks[i0:i0 + EMBED_BATCH]
            head = embed_header(req.title, req.source, req.doc_date)
            embs = embed_batch([head + c for c in batch])
            for j, (chunk, emb) in enumerate(zip(batch, embs)):
                payload = {
                    "text": chunk, "source": req.source, "title": req.title,
                    "doc_id": req.doc_id,
                    # Lo scarto per parte tiene ORDER BY chunk_index coerente
                    # sull'intero documento: GET /v1/document ricompone il libro
                    # nell'ordine giusto senza sapere nulla delle parti. Gli
                    # indici non sono contigui fra una parte e l'altra, e non
                    # devono esserlo: nessuno li conta, si usano per ordinare.
                    "chunk_index": req.part_index * CHUNK_INDEX_STRIDE + i0 + j,
                    "part_index": req.part_index, "part_total": req.part_total,
                    "file_type": req.file_type, "user_id": user,
                    "content_hash": req.content_hash, "pipeline_version": req.pipeline_version,
                    "status": "active"}
                if req.tags:
                    payload["tags"] = req.tags
                if req.category:
                    payload["category"] = req.category
                if req.ocr_metadata:
                    payload["ocr"] = req.ocr_metadata
                if req.doc_date:
                    payload["doc_date"] = req.doc_date
                if req.meta:
                    payload["meta"] = req.meta
                pages = chunk_pages(req.page_starts, spans[i0 + j][1], spans[i0 + j][2])
                if pages:
                    payload["page_start"], payload["page_end"] = pages
                cur.execute("INSERT INTO eri_rag (id, embedding, payload) VALUES (%s,%s,%s)",
                    (str(uuid.uuid4()), emb, json.dumps(payload)))
                stored += 1
        conn.commit(); cur.close()
    except Exception:
        conn.rollback()
        log.error(_safe_trace())
        raise HTTPException(500, "internal server error")
    finally:
        conn.close()
    log.info(f"INGEST DONE: {req.source} {stored}/{len(chunks)} chunks")
    return {"stored": stored, "total_chunks": len(chunks), "status": "ingested"}

class JobCompleteRequest(BaseModel):
    success: bool
    error: str = Field(default="", max_length=1000)
    # verdict of the document classifier (ingest_core/classify.py); None when the classifier is off
    classification: Optional[dict] = None

class JobClaimRequest(BaseModel):
    worker_id: str = Field(min_length=1, max_length=120)
    lease_seconds: int = Field(default=900, ge=30, le=3600)

class DistillCandidateRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=80)
    source: str = Field(min_length=1, max_length=80)
    doc_id: str = Field(min_length=1, max_length=500)
    title: str = Field(min_length=1, max_length=500)
    content_hash: str = Field(min_length=1, max_length=128)
    source_date: str = Field(default="", max_length=80)

class DistillCandidateClaimRequest(BaseModel):
    worker_id: str = Field(min_length=1, max_length=120)
    lease_seconds: int = Field(default=3600, ge=60, le=14400)

class DistillCandidateCompleteRequest(BaseModel):
    success: bool
    error: str = Field(default="", max_length=1000)
    # verdict of the document classifier (ingest_core/classify.py, migration 0020): None when the classifier is off.
    # `complete_distill_candidate` reads it; without the field a successful completion raised AttributeError (HTTP 500).
    classification: Optional[dict] = None

def _logical_job_key(req: IngestRequest) -> str:
    # La parte entra nella chiave logica: senza, accodare la parte 2 marcherebbe
    # 'superseded' il job ancora in coda della parte 1 dello stesso documento —
    # che e' esattamente il modo in cui meta' libro sparisce senza un errore.
    return hashlib.sha256("\0".join([norm_user(req.user_id), req.source, req.doc_id,
                                     str(req.part_index)]).encode()).hexdigest()

def _job_key(req: IngestRequest) -> str:
    # Same logical version must be queued only once, including after a restart.
    raw = "\0".join([norm_user(req.user_id), req.source, req.doc_id, req.pipeline_version,
                     req.content_hash or hashlib.sha256(req.text.encode()).hexdigest(),
                     str(req.part_index)])
    return hashlib.sha256(raw.encode()).hexdigest()

@app.post("/v1/jobs/ingest")
def enqueue_ingest(req: IngestRequest, act = Depends(require_service)):
    user = _explicit_user(req.user_id)
    req.user_id = user
    key, logical_key = _job_key(req), _logical_job_key(req)
    conn = get_conn()
    try:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        # Repairing a missing Markdown mirror must not create a new embedding
        # job or repeat distill_to_memory when this exact RAG version exists.
        cur.execute("""SELECT 1 FROM eri_rag WHERE payload->>'doc_id'=%s
            AND payload->>'source'=%s AND payload->>'user_id'=%s
            AND payload->>'content_hash'=%s
            AND COALESCE(payload->>'pipeline_version','v1')=%s
            AND COALESCE(payload->>'part_index','0')=%s LIMIT 1""",
            (req.doc_id, req.source, user, req.content_hash, req.pipeline_version,
             str(req.part_index)))
        if cur.fetchone():
            touched = apply_doc_meta(cur, user, req.source, req.doc_id, req.doc_date, req.meta)
            conn.commit(); cur.close()
            return {"job_id": None, "status": "already_indexed", "attempts": 0, "job_key": key,
                    "meta_updated": touched}
        # Reaching here means no RAG row exists for this exact version. A same-key job that already
        # `succeeded`/was `superseded` is therefore stale (A -> B -> A revert, or a delete + restore): the ON
        # CONFLICT below re-queues it, otherwise RAG would keep the old version forever.
        # A newer content version supersedes queued older versions of this document.
        cur.execute("""UPDATE ingest_jobs SET status='superseded', updated_at=now()
            WHERE logical_key=%s AND job_key<>%s AND status='queued'""", (logical_key, key))
        cur.execute("""INSERT INTO ingest_jobs(job_key, logical_key, kind, payload, priority)
            VALUES (%s, %s, 'rag_ingest', %s::jsonb, %s)
            ON CONFLICT (job_key) DO UPDATE SET
              payload=EXCLUDED.payload,
              status=CASE WHEN ingest_jobs.status IN ('failed','succeeded','superseded') THEN 'queued' ELSE ingest_jobs.status END,
              attempts=CASE WHEN ingest_jobs.status IN ('failed','succeeded','superseded') THEN 0 ELSE ingest_jobs.attempts END,
              run_after=CASE WHEN ingest_jobs.status IN ('failed','succeeded','superseded') THEN now() ELSE ingest_jobs.run_after END,
              updated_at=now()
            RETURNING id, status, attempts""", (key, logical_key, json.dumps(req.model_dump()), req.priority))
        row = cur.fetchone(); conn.commit(); cur.close()
        return {"job_id": str(row["id"]), "status": row["status"], "attempts": row["attempts"], "job_key": key}
    finally: conn.close()

# A job is tried at most this many times, whether it fails cleanly (`complete(success=false)`)
# or dies holding its lease (OOM kill, crash: `complete` is never called).
INGEST_JOB_MAX_ATTEMPTS = int(os.getenv("INGEST_JOB_MAX_ATTEMPTS", "8"))
# Exponential backoff in minutes for a retry: 2^attempts, capped at 6 h.
_BACKOFF_MIN = "LEAST(360, 2 ^ LEAST(attempts, 8))"


@app.post("/v1/jobs/claim")
def claim_ingest_job(req: JobClaimRequest, act = Depends(require_service)):
    conn = get_conn()
    try:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        # Reliability audit 2026-12-04 (R6): a poison pill that kills the worker never calls
        # `complete`, so its expired lease used to be re-claimed on every poll, forever. Now an
        # expired lease with the attempts exhausted is dead-lettered (`failed`), and a retry of
        # an expired lease waits the same exponential backoff as a clean failure, counted from
        # the moment the lease expired.
        cur.execute("""UPDATE ingest_jobs SET status='failed', lease_until=NULL, updated_at=now(),
              last_error=COALESCE(last_error, 'lease expired repeatedly: the worker died while processing this job')
            WHERE status='running' AND lease_until < now() AND attempts >= %s""",
            (INGEST_JOB_MAX_ATTEMPTS,))
        cur.execute("""WITH candidate AS (
              SELECT id FROM ingest_jobs
              WHERE (status='queued' AND run_after <= now())
                 OR (status='running' AND attempts < %s
                     AND lease_until + (""" + _BACKOFF_MIN + """ || ' minutes')::interval < now())
              ORDER BY priority ASC, run_after, created_at FOR UPDATE SKIP LOCKED LIMIT 1
            )
            UPDATE ingest_jobs j SET status='running', attempts=j.attempts+1,
              lease_until=now() + (%s || ' seconds')::interval, updated_at=now(),
              last_error=NULL
            FROM candidate WHERE j.id=candidate.id
            RETURNING j.id, j.kind, j.payload, j.attempts, j.lease_until""",
            (INGEST_JOB_MAX_ATTEMPTS, str(req.lease_seconds)))
        row = cur.fetchone(); conn.commit(); cur.close()
        return {"job": row} if row else {"job": None}
    finally: conn.close()

@app.post("/v1/jobs/{job_id}/complete")
def complete_ingest_job(job_id: str, req: JobCompleteRequest, act = Depends(require_service)):
    conn = get_conn()
    try:
        cur = conn.cursor()
        if req.success:
            cur.execute("""UPDATE ingest_jobs SET status='succeeded', completed_at=now(),
                lease_until=NULL, last_error=NULL, updated_at=now() WHERE id=%s AND status='running'""", (job_id,))
        else:
            # Exponential backoff: 1m, 2m, 4m… capped at 6h; terminal after 8 tries.
            cur.execute("""UPDATE ingest_jobs SET status=CASE WHEN attempts >= %s THEN 'failed' ELSE 'queued' END,
                run_after=now() + (""" + _BACKOFF_MIN + """ || ' minutes')::interval,
                lease_until=NULL, last_error=%s, updated_at=now() WHERE id=%s AND status='running'""",
                (INGEST_JOB_MAX_ATTEMPTS, req.error, job_id))
        changed = cur.rowcount; conn.commit(); cur.close()
        if not changed: raise HTTPException(409, "job is not leased")
        return {"ok": True}
    finally: conn.close()

@app.get("/v1/jobs/stats")
def ingest_job_stats(act = Depends(require_service)):
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT status, count(*) FROM ingest_jobs GROUP BY status")
        rows = dict(cur.fetchall()); cur.close()
        return {"queued": rows.get("queued", 0), "running": rows.get("running", 0),
                "succeeded": rows.get("succeeded", 0), "failed": rows.get("failed", 0)}
    finally: conn.close()

@app.post("/v1/jobs/prune")
def prune_ingest_jobs(days: int = 14, act = Depends(require_service)):
    """Pota i job conclusi, che altrimenti trattengono il testo per sempre.

    PERCHE': il payload di un job porta il testo integrale del documento, e
    finisce nel TOAST. Misurato il 2026-08-01: 4204 job `succeeded` in sette
    giorni pesano 59 MB, cioe' circa 3 GB l'anno per dati gia' indicizzati
    altrove. Nessuna potatura esisteva.

    PERCHE' e' sicuro: l'idempotenza di `enqueue_ingest` passa da `eri_rag`
    (content_hash + pipeline_version), non da qui — la riga del job viene
    consultata solo dai due endpoint di conteggio. L'unica eccezione sono i job
    riusciti la cui riga RAG non esiste piu': per quelli il job e' davvero
    l'ultima guardia contro un re-ingest, quindi la condizione EXISTS li
    conserva. Erano 13 su 4204 al momento della misura, e anche perderli
    costerebbe un ri-embedding, non una corruzione.

    Non restituisce spazio al filesystem (serve il vacuum), ma libera le pagine
    TOAST perche' l'autovacuum le riusi.
    """
    conn = get_conn(long_running=True)
    try:
        cur = conn.cursor()
        cur.execute("""DELETE FROM ingest_jobs j
            WHERE j.status IN ('succeeded','superseded')
              AND j.completed_at < now() - (%s || ' days')::interval
              AND EXISTS (SELECT 1 FROM eri_rag r
                          WHERE r.payload->>'doc_id'       = j.payload->>'doc_id'
                            AND r.payload->>'source'       = j.payload->>'source'
                            AND r.payload->>'content_hash' = j.payload->>'content_hash')""",
            (str(days),))
        n = cur.rowcount
        conn.commit(); cur.close()
        return {"pruned": n, "days": days}
    finally:
        conn.close()

@app.post("/v1/distill/candidates")
def enqueue_distill_candidate(req: DistillCandidateRequest, act = Depends(require_service)):
    user = norm_user(req.user_id)
    logical = hashlib.sha256("\0".join([user, req.source, req.doc_id]).encode()).hexdigest()
    key = hashlib.sha256("\0".join([user, req.source, req.doc_id, req.content_hash]).encode()).hexdigest()
    conn = get_conn()
    try:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute("""UPDATE distill_candidates SET status='superseded', updated_at=now()
            WHERE logical_key=%s AND candidate_key<>%s AND status='queued'""", (logical, key))
        cur.execute("""INSERT INTO distill_candidates(candidate_key,logical_key,user_id,source,doc_id,title,content_hash,source_date)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT(candidate_key) DO UPDATE SET updated_at=now()
            RETURNING id,status,attempts""", (key,logical,user,req.source,req.doc_id,req.title,req.content_hash,req.source_date))
        row=cur.fetchone(); conn.commit(); cur.close()
        return {"candidate_id": str(row["id"]), "status": row["status"], "attempts": row["attempts"]}
    finally: conn.close()

@app.post("/v1/distill/candidates/claim")
def claim_distill_candidate(req: DistillCandidateClaimRequest, act = Depends(require_service)):
    conn=get_conn()
    try:
        cur=conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute("""WITH candidate AS (
            SELECT id FROM distill_candidates
            WHERE status='queued' OR (status='running' AND lease_until < now())
            ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1
        ) UPDATE distill_candidates d SET status='running',attempts=d.attempts+1,
          lease_until=now() + (%s || ' seconds')::interval,updated_at=now(),last_error=NULL
          FROM candidate WHERE d.id=candidate.id
          RETURNING d.id,d.user_id,d.source,d.doc_id,d.title,d.content_hash,d.source_date,d.attempts""", (str(req.lease_seconds),))
        row=cur.fetchone(); conn.commit(); cur.close()
        return {"candidate": row} if row else {"candidate": None}
    finally: conn.close()

@app.post("/v1/distill/candidates/{candidate_id}/complete")
def complete_distill_candidate(candidate_id: str, req: DistillCandidateCompleteRequest, act = Depends(require_service)):
    conn=get_conn()
    try:
        cur=conn.cursor()
        if req.success:
            c = req.classification if isinstance(req.classification, dict) else None
            cur.execute("""UPDATE distill_candidates SET status='succeeded',completed_at=now(),lease_until=NULL,last_error=NULL,updated_at=now(),
                doc_type=%s,doc_subject=%s,doc_author=%s,doc_mode=%s,decision=%s,classification=%s,
                classified_at=CASE WHEN %s THEN now() ELSE NULL END
                WHERE id=%s AND status='running'""",
                (c and str(c.get("doc_type") or "")[:40] or None, c and str(c.get("subject") or "")[:20] or None,
                 c and str(c.get("author") or "")[:20] or None, c and str(c.get("mode") or "")[:20] or None,
                 c and str(c.get("decision") or "")[:20] or None, psycopg2.extras.Json(c) if c else None, bool(c), candidate_id))
        else:
            cur.execute("""UPDATE distill_candidates SET status=CASE WHEN attempts >= 5 THEN 'failed' ELSE 'queued' END,
              lease_until=NULL,last_error=%s,updated_at=now() WHERE id=%s AND status='running'""", (req.error,candidate_id))
        changed=cur.rowcount; conn.commit(); cur.close()
        if not changed: raise HTTPException(409,"candidate is not leased")
        return {"ok":True}
    finally: conn.close()

@app.get("/v1/distill/candidates/stats")
def distill_candidate_stats(act = Depends(require_service)):
    conn=get_conn()
    try:
        cur=conn.cursor(); cur.execute("SELECT status,count(*) FROM distill_candidates GROUP BY status")
        rows=dict(cur.fetchall()); cur.close()
        cur=conn.cursor(); cur.execute("SELECT decision,count(*) FROM distill_candidates WHERE decision IS NOT NULL GROUP BY decision")
        decisions=dict(cur.fetchall()); cur.close()
        return {**{k: rows.get(k,0) for k in ("queued","running","succeeded","failed","superseded")}, "decisions": decisions}
    finally: conn.close()

@app.post("/v1/ingest-status/{source}")
def set_ingest_status(source: str, status: str, details: dict = {}, act = Depends(require_service)):
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("""INSERT INTO ingest_source_status(source,status,details) VALUES(%s,%s,%s::jsonb)
            ON CONFLICT(source) DO UPDATE SET status=EXCLUDED.status, details=EXCLUDED.details, updated_at=now()""",
            (source[:80], status[:30], json.dumps(details)))
        conn.commit(); cur.close(); return {"ok": True}
    finally: conn.close()

@app.get("/v1/ingest-status")
def get_ingest_status(act = Depends(require_service)):
    conn = get_conn()
    try:
        cur=conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute("SELECT source,status,details,updated_at FROM ingest_source_status ORDER BY source")
        rows=cur.fetchall(); cur.close(); return {"sources": rows}
    finally: conn.close()

@app.post("/v1/search")
def search(req: SearchRequest):
    """Hybrid retrieval: dense (pgvector cosine) + keyword (Postgres FTS),
    merged with Reciprocal Rank Fusion. Keyword leg catches exact tokens the
    embedding misses (invoice numbers, IBANs, proper names)."""
    # norm_user su OGNI scope, PRIMA di qualunque lavoro: passare una lista
    # non deve diventare un modo per leggere scope non autorizzati.
    scopes = [norm_user(u, project_filtered=True) for u in (req.user_ids or [req.user_id])]
    act = _actor()
    emb = embed(req.query)
    conn = get_conn()
    try:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        where = "payload->>'user_id' = ANY(%s)"
        params = [scopes]
        if act.space is not None and act.space.project_filter is not None:
            # Solo documenti etichettati con uno dei progetti invitati: quelli
            # senza progetto restano invisibili (design §3.4).
            where += " AND payload->>'project' = ANY(%s)"
            params.append(sorted(act.space.project_slugs or ()))
        if req.source:
            where += " AND payload->>'source' = %s"; params.append(req.source)
        if req.doc_id_prefixes:
            where += " AND (" + " OR ".join(
                ["payload->>'doc_id' LIKE %s"] * len(req.doc_id_prefixes)) + ")"
            params.extend(like_prefix(p) for p in req.doc_id_prefixes)

        if req.doc_id_prefixes:
            # Exact scan of the filtered rows. Through the HNSW index Postgres
            # would take the ef_search nearest rows of the WHOLE table and
            # filter them afterwards: a small folder would come back empty.
            # OFFSET 0 is the fence that keeps the planner off the index.
            cur.execute(f"""SELECT id, payload, 1-(embedding <=> %s::vector) AS score
                FROM (SELECT id, payload, embedding FROM eri_rag WHERE {where} OFFSET 0) AS f
                ORDER BY embedding <=> %s::vector LIMIT %s""",
                [emb]+params+[emb, req.limit])
        else:
            cur.execute(f"""SELECT id, payload, 1-(embedding <=> %s::vector) AS score
                FROM eri_rag WHERE {where}
                ORDER BY embedding <=> %s::vector LIMIT %s""",
                [emb]+params+[emb, req.limit])
        vec_rows = cur.fetchall()

        fts_rows = []
        try:
            # both configs: 'simple' catches exact tokens in any language,
            # 'italian' adds stemming (contratti ~ contratto)
            cur.execute(f"""SELECT id, payload,
                    GREATEST(
                      ts_rank(to_tsvector('simple', payload->>'text'),
                              websearch_to_tsquery('simple', %s)),
                      ts_rank(to_tsvector('italian', payload->>'text'),
                              websearch_to_tsquery('italian', %s))) AS score
                FROM eri_rag
                WHERE {where}
                  AND (to_tsvector('simple', payload->>'text') @@ websearch_to_tsquery('simple', %s)
                    OR to_tsvector('italian', payload->>'text') @@ websearch_to_tsquery('italian', %s))
                ORDER BY score DESC LIMIT %s""",
                [req.query, req.query]+params+[req.query, req.query, req.limit])
            fts_rows = cur.fetchall()
        except Exception as e:
            log.warning(f"FTS leg failed ({type(e).__name__}; query not logged)")
            conn.rollback()
        cur.close()

        # Reciprocal Rank Fusion (k=60), keep the vector score for display
        K = 60
        fused: dict = {}
        for rank, r in enumerate(vec_rows):
            fused[r["id"]] = {"row": r, "rrf": 1/(K+rank+1), "vec_score": float(r["score"])}
        for rank, r in enumerate(fts_rows):
            if r["id"] in fused:
                fused[r["id"]]["rrf"] += 1/(K+rank+1)
            else:
                fused[r["id"]] = {"row": r, "rrf": 1/(K+rank+1), "vec_score": None}
        merged = sorted(fused.values(), key=lambda x: x["rrf"], reverse=True)

        # optional cross-encoder rerank of the top candidates (llama.cpp /v1/rerank
        # style endpoint); off unless RERANK_URL is set. Falls back silently.
        if RERANK_URL and len(merged) > 1:
            try:
                # rerank the top candidates only; docs truncated to keep CPU
                # cross-encoder latency low (~1-2s for 12 docs on the 14700K).
                topn = int(os.getenv("RERANK_TOPN", "12"))
                path = os.getenv("RERANK_PATH", "/rerank")   # Infinity=/rerank, some=/v1/rerank
                docs = [m["row"]["payload"]["text"][:800] for m in merged[:topn]]
                rr = requests.post(f"{RERANK_URL}{path}", timeout=30,
                                   json={"model": os.getenv("RERANK_MODEL", "reranker"),
                                         "query": req.query, "documents": docs,
                                         "top_n": len(docs)})
                rr.raise_for_status()
                order = sorted(rr.json().get("results", []),
                               key=lambda x: x.get("relevance_score", 0), reverse=True)
                if order:
                    merged = [merged[o["index"]] for o in order if o.get("index") is not None] \
                             + merged[topn:]
            except Exception as e:
                log.warning(f"rerank skipped: {e}")
        merged = merged[:req.limit]

        # `user_id` per hit: con più scope in una sola query il chiamante non può
        # più dedurre la provenienza dal parametro che ha passato.
        return {"results": [{"text": m["row"]["payload"]["text"],
            "source": m["row"]["payload"].get("source"),
            "title": m["row"]["payload"].get("title"),
            "doc_id": m["row"]["payload"].get("doc_id"),
            "user_id": m["row"]["payload"].get("user_id"),
            # where in the document the hit is (SPEC §153.3): a cited source
            # opens at this chunk, not at the top of the document
            **_hit_position(m["row"]["payload"]),
            "score": m["vec_score"] if m["vec_score"] is not None else round(m["rrf"]*K, 4)}
            for m in merged]}
    finally: conn.close()

def _hit_position(payload: dict) -> dict:
    """`chunk_index` (the index `GET /v1/document` returns with each chunk),
    `part_index`/`part_total` and the PDF pages when the payload has them:
    additive keys of a search hit, absent on old rows. `page_start`/`page_end`
    are stored at ingestion (SPEC §156); `page` is `page_start`, the key the
    clients of §153.3 already read."""
    out = {}
    for k in ("chunk_index", "part_index", "part_total", "page", "page_start", "page_end"):
        v = payload.get(k)
        if isinstance(v, bool):
            continue
        try:
            if v is not None:
                out[k] = int(v)
        except (TypeError, ValueError):
            pass
    if "page" not in out and out.get("page_start", 0) >= 1:
        out["page"] = out["page_start"]
    return out


def _chunk_out(payload: dict, i: int) -> dict:
    """A chunk of `GET /v1/document`: its index, text and (SPEC §156) pages."""
    out = {"index": int(payload.get("chunk_index", i)), "text": payload["text"]}
    for k in ("page_start", "page_end"):
        v = payload.get(k)
        if isinstance(v, int) and not isinstance(v, bool) and v >= 1:
            out[k] = v
    return out


@app.get("/v1/sources")
def list_sources(user_id: str = "", source: Optional[str] = None,
                 doc_id_prefix: Optional[str] = None):
    """Indexed documents of one user. `doc_id_prefix` restricts them to one
    folder (a Nextcloud doc_id is the WebDAV href) or, given a whole doc_id,
    to one document; `indexed_at` is when its current chunks were written —
    brain-assist compares it with the file's modification time (SPEC §21.9)."""
    if doc_id_prefix is not None and len(doc_id_prefix) > 1000:
        raise HTTPException(422, "doc_id_prefix too long")
    user = norm_user(user_id)
    conn = get_conn()
    try:
        cur = conn.cursor()
        where = "payload->>'user_id' = %s"
        params = [user]
        if source:
            where += " AND payload->>'source' = %s"; params.append(source)
        if doc_id_prefix:
            where += " AND payload->>'doc_id' LIKE %s"; params.append(like_prefix(doc_id_prefix))
        cur.execute(f"""SELECT payload->>'source', payload->>'title', payload->>'doc_id',
                COUNT(*), MAX(payload->>'content_hash'), MAX(COALESCE(payload->>'pipeline_version','v1')),
                MAX(created_at)
            FROM eri_rag WHERE {where}
            GROUP BY 1,2,3 ORDER BY 1,2""", params)
        rows = cur.fetchall(); cur.close()
        return {"sources": [{"source": r[0], "title": r[1], "doc_id": r[2],
                             "chunks": r[3], "content_hash": r[4], "pipeline_version": r[5],
                             "indexed_at": _iso(r[6]) if len(r) > 6 else None} for r in rows]}
    finally: conn.close()


def doc_meta_patch(doc_date: Optional[str], meta: Optional[dict]) -> dict:
    patch: dict = {}
    if doc_date:
        patch["doc_date"] = doc_date
    if meta:
        patch["meta"] = meta
    return patch


def apply_doc_meta(cur, user: str, source: str, doc_id: str,
                   doc_date: Optional[str], meta: Optional[dict]) -> int:
    """Merge doc_date/meta into every chunk of ONE document; no re-embedding.

    Only rows that differ are written (`NOT payload @> patch`), so repeating
    it is free and the WAL sees nothing when nothing changed. `meta` replaces
    the previous meta object as a whole (it is small and fully known to the
    connector). Returns the number of chunks rewritten."""
    patch = doc_meta_patch(doc_date, meta)
    if not patch or not doc_id:
        return 0
    cur.execute("""UPDATE eri_rag SET payload = payload || %s::jsonb
        WHERE payload->>'user_id' = %s AND payload->>'source' = %s
          AND payload->>'doc_id' = %s AND NOT (payload @> %s::jsonb)""",
                (json.dumps(patch), user, source, doc_id, json.dumps(patch)))
    return max(int(cur.rowcount or 0), 0)


class DocMetaItem(BaseModel):
    user_id: str = Field(min_length=1, max_length=80)
    source: str = Field(min_length=1, max_length=80)
    doc_id: str = Field(min_length=1, max_length=1000)
    doc_date: Optional[str] = Field(default=None, max_length=40)
    meta: Optional[dict] = None

    @field_validator("doc_date")
    @classmethod
    def _doc_date(cls, v):
        return normalize_doc_date(v)

    @field_validator("meta")
    @classmethod
    def _meta(cls, v):
        return normalize_meta(v)


class DocMetaRequest(BaseModel):
    items: List[DocMetaItem] = Field(min_length=1, max_length=200)


@app.patch("/v1/documents/meta")
def patch_documents_meta(req: DocMetaRequest, act = Depends(require_service)):
    """Backfill of doc_date/meta on documents already indexed (SPEC §119.3).

    The normal ingest skips unchanged documents before they reach this
    service (`is_known_unchanged` in eri-brain-ingest), so they would never get a
    date: this route writes it without touching text or embeddings. Service
    credential only (it is a pipeline route); each item's owner must still be
    writable by the caller. One transaction per call: at most 200 documents,
    each an UPDATE through the (user_id, source, doc_id, chunk_index) index."""
    users = [_explicit_user(it.user_id) for it in req.items]
    conn = get_conn()
    try:
        cur = conn.cursor()
        updated_docs = updated_chunks = 0
        for it, user in zip(req.items, users):
            n = apply_doc_meta(cur, user, it.source, it.doc_id, it.doc_date, it.meta)
            updated_chunks += n
            updated_docs += 1 if n else 0
        conn.commit(); cur.close()
        return {"items": len(req.items), "updated_documents": updated_docs,
                "updated_chunks": updated_chunks}
    except HTTPException:
        raise
    except Exception:
        conn.rollback()
        log.error(_safe_trace())
        raise HTTPException(500, "internal server error")
    finally:
        conn.close()


class ChunkPages(BaseModel):
    chunk_index: int = Field(ge=0)
    page_start: int = Field(ge=1, le=100_000)
    page_end: int = Field(ge=1, le=100_000)


class DocPagesItem(BaseModel):
    user_id: str = Field(min_length=1, max_length=80)
    source: str = Field(min_length=1, max_length=80)
    doc_id: str = Field(min_length=1, max_length=1000)
    # the version the pages were computed on: a document re-indexed meanwhile
    # keeps its new chunks untouched
    content_hash: str = Field(min_length=1, max_length=128)
    chunks: List[ChunkPages] = Field(min_length=1, max_length=50_000)


class DocPagesRequest(BaseModel):
    items: List[DocPagesItem] = Field(min_length=1, max_length=20)


@app.patch("/v1/documents/pages")
def patch_documents_pages(req: DocPagesRequest, act = Depends(require_service)):
    """Backfill of `page_start`/`page_end` on chunks already indexed (SPEC
    §156). No re-embedding: one UPDATE per chunk, only where the value differs
    and the content_hash is the one the pages were computed on."""
    users = [_explicit_user(it.user_id) for it in req.items]
    conn = get_conn()
    try:
        cur = conn.cursor()
        updated_docs = updated_chunks = 0
        for it, user in zip(req.items, users):
            rows = json.dumps([{"chunk_index": ch.chunk_index, "page_start": ch.page_start,
                                "page_end": max(ch.page_start, ch.page_end)} for ch in it.chunks])
            # one statement per document: the chunks of a doc_id through its index
            cur.execute("""UPDATE eri_rag AS r
                SET payload = r.payload || jsonb_build_object('page_start', v.page_start,
                                                              'page_end', v.page_end)
                FROM jsonb_to_recordset(%s::jsonb) AS v(chunk_index int, page_start int, page_end int)
                WHERE r.payload->>'user_id' = %s AND r.payload->>'source' = %s
                  AND r.payload->>'doc_id' = %s AND r.payload->>'content_hash' = %s
                  AND (r.payload->>'chunk_index')::int = v.chunk_index
                  AND (r.payload->'page_start' IS DISTINCT FROM to_jsonb(v.page_start)
                       OR r.payload->'page_end' IS DISTINCT FROM to_jsonb(v.page_end))""",
                        (rows, user, it.source, it.doc_id, it.content_hash))
            n = max(int(cur.rowcount or 0), 0)
            updated_chunks += n
            updated_docs += 1 if n else 0
        conn.commit(); cur.close()
        return {"items": len(req.items), "updated_documents": updated_docs,
                "updated_chunks": updated_chunks}
    except HTTPException:
        raise
    except Exception:
        conn.rollback()
        log.error(_safe_trace())
        raise HTTPException(500, "internal server error")
    finally:
        conn.close()


# ── Document query: list and count documents, not chunks ────────────────────
# Semantic search finds what is RELEVANT, not EVERYTHING, and it cannot count:
# "how many invoices from acme" answered from 10 search hits is a guess. This
# route answers it from the index itself, one row per DOCUMENT.
#
# A document is its chunk 0. Every document has exactly one (`chunk_index` is
# `part_index * CHUNK_INDEX_STRIDE + n`, so only the first chunk of part 0 is
# 0; on a real index of ~15k documents and ~490k chunks every document had
# exactly one chunk-0 row). Reading only chunk 0 turns a GROUP BY over every
# chunk (≈5 s there: an external sort of the full payloads) into a filter
# over one row per document (≈0.3 s without an index, milliseconds with the
# partial index created in the lifespan).
#
# No free SQL, no NL→SQL: the filters, the groupings and the orderings are a
# whitelist, every value is a bound parameter, the scopes go through
# norm_user like /v1/search, and the statement has a 5 s timeout.
DOC_HEAD = "payload->>'chunk_index' = '0'"
DOC_QUERY_TIMEOUT_MS = int(os.getenv("DOC_QUERY_TIMEOUT_MS", "5000"))
DOC_QUERY_MAX_GROUPS = 200
# Two dates. `indexed_at` (created_at of the current version) is when the
# document entered the Brain, and every document has one. `doc_date` (SPEC
# §119) is the document's own date as its source knows it, and may be absent.
# The response says which one the filters/grouping/order used (`date_basis`),
# and how many documents a document-date filter left out for having none.
DOC_DATE = "payload->>'doc_date'"

_GROUP_EXPR = {
    "source": "payload->>'source'",
    "category": "lower(payload->>'category')",
    "file_type": "payload->>'file_type'",
    "month": "to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM')",
    # the document's own date ('YYYY-MM-DD' text, so a prefix is the period)
    "doc_month": f"substr({DOC_DATE}, 1, 7)",
    "doc_year": f"substr({DOC_DATE}, 1, 4)",
    "correspondent": "payload->'meta'->>'correspondent'",
    "document_type": "payload->'meta'->>'document_type'",
    # one row per tag (LATERAL below): a document with two tags is in two groups
    "tag": "t.tag",
}
_ORDER_SQL = {
    "recent": "created_at DESC, payload->>'doc_id'",
    "title": "lower(payload->>'title'), payload->>'doc_id'",
    "date": f"{DOC_DATE} DESC NULLS LAST, created_at DESC, payload->>'doc_id'",
}
_DOC_DATE_GROUPS = ("doc_month", "doc_year")


class DocumentQuery(BaseModel):
    mode: str = Field(default="list", pattern="^(list|count)$")
    user_id: str = Field(default="", max_length=80)
    # several readable scopes in ONE query, as in /v1/search (each one is
    # authorised by norm_user before any work)
    user_ids: Optional[List[str]] = Field(default=None, max_length=16)
    source: Optional[str] = Field(default=None, max_length=80)
    category: Optional[str] = Field(default=None, max_length=100)
    tags_any: Optional[List[str]] = Field(default=None, max_length=10)
    file_type: Optional[str] = Field(default=None, max_length=80)
    title_contains: Optional[str] = Field(default=None, max_length=200)
    doc_id_prefixes: Optional[List[str]] = Field(default=None, max_length=10)
    # ISO dates (YYYY-MM-DD), inclusive from, EXCLUSIVE to — like calendar_list
    indexed_from: Optional[str] = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    indexed_to: Optional[str] = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    # the document's own date (SPEC §119): same convention, from inclusive,
    # to exclusive; documents without a date never match a date filter
    date_from: Optional[str] = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    date_to: Optional[str] = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    correspondent: Optional[str] = Field(default=None, max_length=200)
    document_type: Optional[str] = Field(default=None, max_length=200)
    group_by: Optional[str] = Field(
        default=None,
        pattern="^(source|category|file_type|tag|month|doc_month|doc_year|correspondent|document_type)$")
    order: str = Field(default="recent", pattern="^(recent|title|date)$")
    limit: int = Field(default=20, ge=1, le=50)
    # paging of a list (SPEC §120: the extraction job selects up to a few
    # hundred documents 50 at a time); stable with order=recent|title|date
    offset: int = Field(default=0, ge=0, le=10_000)

    @field_validator("doc_id_prefixes")
    @classmethod
    def _prefixes(cls, v):
        if v is None:
            return None
        out = [p for p in v if isinstance(p, str) and p.strip()]
        if any(len(p) > 1000 for p in out):
            raise ValueError("doc_id prefix too long")
        return out or None

    @field_validator("tags_any")
    @classmethod
    def _tags(cls, v):
        if v is None:
            return None
        out = [t.strip().lower() for t in v if isinstance(t, str) and t.strip()]
        if any(len(t) > 100 for t in out):
            raise ValueError("tag too long")
        return out or None


def _like_contains(s: str) -> str:
    return "%" + s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def build_document_query(req: DocumentQuery, scopes: List[str],
                         project_slugs: Optional[List[str]] = None, *,
                         skip_doc_date: bool = False):
    """(where, params) over the document heads (chunk 0) of `scopes`.

    `scopes` must already be authorised (norm_user). `project_slugs`, when not
    None, is the active space's project filter: documents outside those
    projects are invisible, as in /v1/search. `skip_doc_date` drops the
    document-date filters (to count what they left out). Pure: tested alone."""
    where = [DOC_HEAD, "payload->>'user_id' = ANY(%s)"]
    params: list = [list(scopes)]
    if project_slugs is not None:
        where.append("payload->>'project' = ANY(%s)")
        params.append(sorted(project_slugs))
    if req.source:
        where.append("payload->>'source' = %s")
        params.append(req.source)
    if req.category:
        where.append("lower(payload->>'category') = lower(%s)")
        params.append(req.category)
    if req.file_type:
        where.append("payload->>'file_type' = %s")
        params.append(req.file_type)
    if req.tags_any:
        where.append("(jsonb_typeof(payload->'tags') = 'array' AND payload->'tags' ?| %s)")
        params.append(list(req.tags_any))
    if req.title_contains and req.title_contains.strip():
        where.append("payload->>'title' ILIKE %s")
        params.append(_like_contains(req.title_contains.strip()))
    if req.doc_id_prefixes:
        where.append("(" + " OR ".join(["payload->>'doc_id' LIKE %s"] * len(req.doc_id_prefixes)) + ")")
        params.extend(like_prefix(p) for p in req.doc_id_prefixes)
    if req.indexed_from:
        where.append("created_at >= %s::date")
        params.append(req.indexed_from)
    if req.indexed_to:
        where.append("created_at < %s::date")
        params.append(req.indexed_to)
    if req.correspondent and req.correspondent.strip():
        where.append("lower(payload->'meta'->>'correspondent') = lower(%s)")
        params.append(req.correspondent.strip())
    if req.document_type and req.document_type.strip():
        where.append("lower(payload->'meta'->>'document_type') = lower(%s)")
        params.append(req.document_type.strip())
    if not skip_doc_date:
        if req.date_from:
            where.append(f"{DOC_DATE} >= %s")
            params.append(req.date_from)
        if req.date_to:
            where.append(f"{DOC_DATE} < %s")
            params.append(req.date_to)
    return " AND ".join(where), params


def uses_doc_date(req: "DocumentQuery") -> bool:
    return bool(req.date_from or req.date_to or req.order == "date"
                or req.group_by in _DOC_DATE_GROUPS)


def _doc_row(p: dict, created) -> dict:
    tags = p.get("tags") if isinstance(p.get("tags"), list) else []
    return {"doc_id": p.get("doc_id"), "title": p.get("title") or "",
            "source": p.get("source"), "file_type": p.get("file_type"),
            "category": p.get("category"), "tags": tags[:10],
            "user_id": p.get("user_id"), "indexed_at": _iso(created),
            "doc_date": p.get("doc_date"),
            "meta": p.get("meta") if isinstance(p.get("meta"), dict) else {}}


@app.post("/v1/documents/query")
def documents_query(req: DocumentQuery):
    """List or count documents with whitelisted filters, no semantic search.

    mode=list  → {total, documents[≤limit], truncated} ordered by `order`
    mode=count → {total} and, with group_by, {groups[{key, count}], truncated}
    `date_basis` says which date the filters and the order use; with a
    document-date filter `undated_excluded` counts the documents left out
    because their source gave no date."""
    if req.indexed_from and req.indexed_to and req.indexed_to <= req.indexed_from:
        raise HTTPException(422, "indexed_to must be after indexed_from (it is exclusive)")
    if req.date_from and req.date_to and req.date_to <= req.date_from:
        raise HTTPException(422, "date_to must be after date_from (it is exclusive)")
    scopes = [norm_user(u, project_filtered=True) for u in (req.user_ids or [req.user_id])]
    act = _actor()
    slugs = None
    if act.space is not None and act.space.project_filter is not None:
        slugs = sorted(act.space.project_slugs or ())
    where, params = build_document_query(req, scopes, slugs)
    conn = get_conn()
    try:
        cur = conn.cursor()
        try:
            cur.execute(f"SET LOCAL statement_timeout = {int(DOC_QUERY_TIMEOUT_MS)}")
            cur.execute(f"SELECT COUNT(*) FROM eri_rag WHERE {where}", params)
            row = cur.fetchone()
            total = int(row[0]) if row else 0
            by_doc_date = uses_doc_date(req)
            out: dict = {"mode": req.mode, "total": total,
                         "date_basis": "doc_date" if by_doc_date else "indexed_at"}
            if req.date_from or req.date_to:
                # what the date filter could not judge: same filters, no date
                w2, p2 = build_document_query(req, scopes, slugs, skip_doc_date=True)
                cur.execute(f"SELECT COUNT(*) FROM eri_rag WHERE {w2} AND {DOC_DATE} IS NULL", p2)
                r2 = cur.fetchone()
                out["undated_excluded"] = int(r2[0]) if r2 else 0
            if req.mode == "list":
                cur.execute(f"""SELECT payload - 'text', created_at FROM eri_rag
                    WHERE {where} ORDER BY {_ORDER_SQL[req.order]} LIMIT %s OFFSET %s""",
                            params + [req.limit, req.offset])
                out["documents"] = [_doc_row(r[0] or {}, r[1]) for r in cur.fetchall()]
                out["truncated"] = total > req.offset + len(out["documents"])
            elif req.group_by:
                key = _GROUP_EXPR[req.group_by]
                lateral = ""
                if req.group_by == "tag":
                    lateral = (" CROSS JOIN LATERAL jsonb_array_elements_text("
                               "CASE WHEN jsonb_typeof(payload->'tags') = 'array' "
                               "THEN payload->'tags' ELSE '[]'::jsonb END) AS t(tag)")
                order = "1" if req.group_by == "month" else "2 DESC, 1"
                cur.execute(f"""SELECT COALESCE({key}, ''), COUNT(*) FROM eri_rag{lateral}
                    WHERE {where} GROUP BY 1 ORDER BY {order} LIMIT %s""",
                            params + [DOC_QUERY_MAX_GROUPS + 1])
                groups = [{"key": r[0] or "(none)", "count": int(r[1])} for r in cur.fetchall()]
                out["groups"] = groups[:DOC_QUERY_MAX_GROUPS]
                out["truncated"] = len(groups) > DOC_QUERY_MAX_GROUPS
            cur.close()
        except Exception as e:
            conn.rollback()
            if getattr(e, "pgcode", "") == "57014":      # query_canceled: the timeout
                raise HTTPException(504, "document query too slow: add a filter",
                                    headers={"X-Error-Code": "documents.query_timeout"})
            log.error(_safe_trace())
            raise HTTPException(500, "internal server error")
        return out
    finally:
        conn.close()


def _iso(v) -> Optional[str]:
    if v is None:
        return None
    return v.isoformat() if hasattr(v, "isoformat") else str(v)

def _fetch_document_chunks(doc_id: str, user_id: str, source: Optional[str] = None):
    # `project_filtered=True` like /v1/search: a member limited to selected projects reads the
    # documents their own search returns, and only those (the project filter is in the query).
    user_id = norm_user(user_id, project_filtered=True)
    act = _actor()
    conn = get_conn()
    try:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        where = "payload->>'doc_id' = %s AND payload->>'user_id' = %s"
        params = [doc_id, user_id]
        if act.space is not None and act.space.project_filter is not None:
            where += " AND payload->>'project' = ANY(%s)"
            params.append(sorted(act.space.project_slugs or ()))
        if source:
            where += " AND payload->>'source' = %s"; params.append(source)
        cur.execute(f"SELECT payload FROM eri_rag WHERE {where} ORDER BY (payload->>'chunk_index')::int", params)
        rows = cur.fetchall()
        lookup_doc_id = doc_id
        if not rows and doc_id and not doc_id.startswith("/"):
            lookup_doc_id = f"/{doc_id}"; params[0] = lookup_doc_id
            cur.execute(f"SELECT payload FROM eri_rag WHERE {where} ORDER BY (payload->>'chunk_index')::int", params)
            rows = cur.fetchall()
        cur.close()
        if not rows:
            raise HTTPException(404, "Document not found")
        sources = {r["payload"].get("source", "") for r in rows}
        if len(sources) > 1:
            raise HTTPException(409, "doc_id exists in multiple sources; specify source")
        p0 = rows[0]["payload"]
        return {"doc_id": lookup_doc_id, "title": p0.get("title", ""),
                "source": p0.get("source", ""), "file_type": p0.get("file_type", ""),
                "content_hash": p0.get("content_hash", ""),
                "chunks": [_chunk_out(r["payload"], i) for i, r in enumerate(rows)]}
    finally: conn.close()

@app.get("/v1/document")
def get_document_by_query(doc_id: str, user_id: str = "", source: Optional[str] = None):
    return _fetch_document_chunks(doc_id, user_id, source)

@app.get("/v1/document/{doc_id:path}")
def get_document(doc_id: str, user_id: str = "", source: Optional[str] = None):
    return _fetch_document_chunks(doc_id, user_id, source)

@app.delete("/v1/source/{doc_id:path}")
def delete_doc(doc_id: str, source: str, user_id: str, reason: str = "stale", act = Depends(require_service)):
    """Remove one user's source document; cross-user deletes are forbidden. Service-only (V5-M1): it also writes the
    tombstone that stops the document coming back."""
    user = _explicit_user(user_id)
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("""DELETE FROM eri_rag WHERE payload->>'doc_id' = %s
            AND payload->>'source' = %s AND payload->>'user_id' = %s""",
            (doc_id, source, user))
        deleted = cur.rowcount
        if deleted:
            cur.execute("""INSERT INTO ingest_tombstones(user_id,source,doc_id,reason)
                VALUES (%s,%s,%s,%s) ON CONFLICT (user_id,source,doc_id)
                DO UPDATE SET reason=EXCLUDED.reason, deleted_at=now()""",
                (user, source, doc_id, reason[:80]))
        conn.commit(); cur.close()
        return {"deleted": deleted}
    finally: conn.close()

def _safe_trace() -> str:
    """Where it failed and the exception class, never its message: a database error repeats the values it choked on."""
    et, _ev, tb = sys.exc_info()
    if et is None:
        return "(no exception)"
    frames = "".join(f"  {f.filename}:{f.lineno} in {f.name}\n" for f in traceback.extract_tb(tb))
    return f"Traceback (frames only, message withheld):\n{frames}{et.__name__}"


class EraseScopeRequest(BaseModel):
    user_id: str
    dry_run: bool = True
    project: str = ""


@app.post("/v1/admin/erase-scope")
def erase_scope(req: EraseScopeRequest, act = Depends(require_service)):
    """Remove EVERYTHING indexed for one scope: chunks, vectors, the full text of queued ingest jobs, distillation
    candidates and the tombstones (GDPR art. 17; called by eri-brain-api's `/v1/admin/erase`, never by a person).
    `dry_run` (the default) only counts. With `project`, only that project's chunks of the scope go.
    Idempotent. The response carries counts, never a title or an id."""
    user = (req.user_id or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,63}", user):
        raise HTTPException(422, "user_id is not a plain identifier")
    project = (req.project or "").strip()
    conn = get_conn()
    try:
        cur = conn.cursor()
        where, args = "payload->>'user_id' = %s", [user]
        if project:
            where += " AND payload->>'project' = %s"
            args.append(project)
        cur.execute(f"SELECT count(*) FROM eri_rag WHERE {where}", args)
        n_chunks = int(cur.fetchone()[0])
        counts = {"chunks": n_chunks}
        stmts = [("chunks", f"DELETE FROM eri_rag WHERE {where}", args)]
        if not project:
            for name, sql_where, a in (
                    ("ingest_jobs", "payload->>'user_id' = %s", [user]),
                    ("distill_candidates", "user_id = %s", [user]),
                    ("tombstones", "user_id = %s", [user])):
                table = {"ingest_jobs": "ingest_jobs", "distill_candidates": "distill_candidates",
                         "tombstones": "ingest_tombstones"}[name]
                cur.execute(f"SELECT count(*) FROM {table} WHERE {sql_where}", a)
                counts[name] = int(cur.fetchone()[0])
                stmts.append((name, f"DELETE FROM {table} WHERE {sql_where}", a))
        if not req.dry_run:
            for _name, sql, a in stmts:
                cur.execute(sql, a)
        conn.commit(); cur.close()
        return {"user_id": user, "dry_run": bool(req.dry_run), "counts": counts, "removed": sum(counts.values())}
    finally: conn.close()

class ExportScopeRequest(BaseModel):
    user_id: str
    offset: int = Field(0, ge=0)
    limit: int = Field(500, ge=1, le=2000)


@app.post("/v1/admin/export-scope")
def export_scope(req: ExportScopeRequest, act = Depends(require_service)):
    """One page of the chunks indexed for a scope, payload only (the embedding is derived data and is left out),
    for a person's data export (GDPR art. 15/20; called by eri-brain-api's export, never by a person). Stable order."""
    user = (req.user_id or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,63}", user):
        raise HTTPException(422, "user_id is not a plain identifier")
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("""SELECT payload FROM eri_rag WHERE payload->>'user_id' = %s
            ORDER BY payload->>'source', payload->>'doc_id', (payload->>'chunk_index')::int NULLS FIRST, id
            LIMIT %s OFFSET %s""", (user, req.limit, req.offset))
        rows = [r[0] if isinstance(r[0], dict) else json.loads(r[0]) for r in cur.fetchall()]
        cur.close()
        return {"rows": rows, "next": req.offset + len(rows) if len(rows) == req.limit else None}
    finally: conn.close()

# REST bearer auth — same sbmcp_* tokens as the MCP layer, verified against the
# shared mcp_tokens table in this same Postgres. Mode via REST_AUTH_MODE.
auth_deps.install_actor_context(app)
rest_auth.install(app, get_conn, public_paths=("/v1/about",))

# SPDX-License-Identifier: MPL-2.0
"""Offline harness for eri-brain-api: no Postgres, no mem0, no LLM, no network.

`server.py` is imported for real (all routes, the real rest_auth middleware
and the real brain_core.auth resolver); only the outside world is replaced:

  * `mem0.Memory`  -> FakeMemory, an in-memory store keyed by memory id;
  * `psycopg2`     -> FakeConn, whose cursor answers through FAKE_DB.handler
                      (default: no rows), and records every statement;
  * the user registry -> a literal snapshot (alice admin, bob member,
                      family shared, helper agent), the shape registry() has;
  * mcp_tokens     -> TOKENS below, served both to rest_auth (its 60 s cache
                      is pre-filled) and to the actor resolver.

The identities mirror production: the dashboard reaches eri-brain-api with the
service token (`all`) AND the X-Forwarded-Email of whoever signed in.
"""
from __future__ import annotations

import hashlib
import importlib.util
import os
import sys
import time
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
API = HERE.parent
ROOT = API.parent
for p in (API, ROOT / "shared", ROOT / "packages"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

# ── no real name resolution ──────────────────────────────────────────────────
# Some routes (/v1/ask fan-out, SiYuan, the RAG layers) call hosts nobody doubles (`siyuan`,
# `eri-rag-api`, ...). On a runner each of those used to reach the real resolver: a flaky network
# turned into 5 s stalls (the resolver timeout), spread at random over the whole suite. Same outcome as
# a host that does not exist (the layer fails and the route degrades), without leaving the process.
# Literal IPs and localhost still resolve (fake servers on loopback).
import ipaddress  # noqa: E402
import socket  # noqa: E402

_real_getaddrinfo = socket.getaddrinfo
_real_gethostbyname = socket.gethostbyname


def _is_local(host) -> bool:
    if isinstance(host, bytes):
        host = host.decode("ascii", "ignore")
    if host in (None, "", "localhost"):
        return True
    try:
        ipaddress.ip_address(str(host).strip("[]"))
        return True
    except ValueError:
        return False


def _no_dns_getaddrinfo(host, *args, **kwargs):
    if not _is_local(host):
        raise socket.gaierror(socket.EAI_NONAME, "name resolution is disabled in tests")
    return _real_getaddrinfo(host, *args, **kwargs)


def _no_dns_gethostbyname(host):
    if not _is_local(host):
        raise socket.gaierror(socket.EAI_NONAME, "name resolution is disabled in tests")
    return _real_gethostbyname(host)


socket.getaddrinfo = _no_dns_getaddrinfo
socket.gethostbyname = _no_dns_gethostbyname

# ── credentials ───────────────────────────────────────────────────────────────
T_SERVICE = "sbmcp_test_internal_services"      # == BRAIN_REST_TOKEN, scope all  # gitleaks:allow
T_ALL_PERSONAL = "sbmcp_test_claude_code_all"   # a personal client with scope all
T_ALICE = "sbmcp_test_alice"                  # alice+family (re-issued finding 19)
T_BOB = "sbmcp_test_bob"                  # bob+family (phone app, @me)
T_EMPTY = "sbmcp_test_empty_scope"              # malformed row: empty scope
ADMIN_TOKEN = "test-admin-token"

TOKENS = {
    T_SERVICE: ("internal-services", "all"),
    T_ALL_PERSONAL: ("claude-code-laptop", "all"),
    T_ALICE: ("app-alice-fold", "alice+family"),
    T_BOB: ("app-bob-phone", "bob+family"),
    T_EMPTY: ("broken", ""),
}
HASHES = {hashlib.sha256(t.encode()).hexdigest(): v for t, v in TOKENS.items()}

os.environ.update({
    "DAV_DISCOVERY": "off", "OUTBOUND_GUARD_MODE": "off",   # no network in tests
    "BRAIN_PG_POOL_MAX": "0",        # every test gets its own FakeConn; the pool has its own tests (test_pgpool.py)
    "REST_AUTH_MODE": "enforce",
    "BRAIN_REST_TOKEN": T_SERVICE,
    "BRAIN_ADMIN_TOKEN": ADMIN_TOKEN,
    "BRAIN_TRUST_IDENTITY_HEADER": "1",
    "BRAIN_ALLOW_UNSIGNED_IDENTITY": "1",   # test rig has no proxy in front
    "BRAIN_DEFAULT_USER": "alice",
    "INSIGHTS_ENABLED": "0",
    "BRAIN_WARMUP": "0",
    "GOOGLE_SYNC": "0",           # the Google mirror worker never runs in the offline suite
})

ALICE_MAIL = "alice@example.test"
BOB_MAIL = "bob@example.test"

REGISTRY = {
    "exp": float("inf"),
    "users": {
        "alice": {"user_id": "alice", "display_name": "Alice", "kind": "human",
                   "emails": [ALICE_MAIL], "is_primary": True, "persona_prompt": None,
                   "active": True, "is_admin": True},
        "bob": {"user_id": "bob", "display_name": "Bob", "kind": "human",
                   "emails": [BOB_MAIL], "is_primary": False, "persona_prompt": None,
                   "active": True, "is_admin": False},
        "family": {"user_id": "family", "display_name": "Family", "kind": "shared",
                   "emails": [], "is_primary": False, "persona_prompt": None,
                   "active": True, "is_admin": False},
        "helper": {"user_id": "helper", "display_name": "Helper", "kind": "agent",
                   "emails": [], "is_primary": False, "persona_prompt": None,
                   "active": True, "is_admin": False},
    },
    "groups": {"alice": ["family"], "bob": ["family"]},
    "grants": [("alice", "family", "member", "test"), ("bob", "family", "member", "test"),
               ("alice", "helper", "reader", "test")],
    "services": {}, "shared": {}, "primary": "alice",
}


# ── fake psycopg2 ─────────────────────────────────────────────────────────────
class FakeDB:
    def __init__(self):
        self.handler = None
        self.executed: list = []
        self.rowcount = None        # a handler may set it: the cursor's rowcount after the statement

    def rows(self, sql, params):
        self.executed.append((sql, params))
        if self.handler is not None:
            r = self.handler(sql, params)
            if r is not None:
                return r
        return default_rows(sql, params)


def default_rows(sql, params):
    s = " ".join(sql.split())
    if "UPDATE mcp_tokens SET last_used_at" in s:
        hit = HASHES.get(params[0])
        return [hit] if hit else []
    if "INSERT INTO mcp_tokens" in s:
        return [(1, datetime.now(timezone.utc), None)]
    if "payload->>'data', payload->>'user_id' FROM mem0_memories" in s:
        sid = params[0]                       # "sess-<owner>"
        return [("[Coding session — demo] text", sid.split("-", 1)[1])]
    if s.startswith("SELECT count(*)") or s.startswith("SELECT COUNT(*)"):
        return [(1,)]
    return []


FAKE_DB = FakeDB()


class FakeCursor:
    def __init__(self):
        self._rows: list = []
        self.rowcount = 1

    def execute(self, sql, params=None):
        FAKE_DB.rowcount = None
        self._rows = list(FAKE_DB.rows(sql, params))
        self.rowcount = 1 if FAKE_DB.rowcount is None else FAKE_DB.rowcount

    def executemany(self, sql, seq):
        for p in seq:
            self.execute(sql, p)

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        return iter(self._rows)


class FakeConn:
    autocommit = False

    def cursor(self, *a, **k):
        return FakeCursor()

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


psycopg2 = types.ModuleType("psycopg2")
psycopg2.connect = lambda *a, **k: FakeConn()
psycopg2_extras = types.ModuleType("psycopg2.extras")
psycopg2_extras.RealDictCursor = object
psycopg2_extras.Json = lambda x: x
psycopg2.extras = psycopg2_extras
psycopg2.Error = Exception
sys.modules["psycopg2"] = psycopg2
sys.modules["psycopg2.extras"] = psycopg2_extras


# ── fake mem0 ─────────────────────────────────────────────────────────────────
class FakeMemory:
    def __init__(self):
        self.store: dict = {}
        self.calls: list = []
        self.search_args: list = []
        self.llm = types.SimpleNamespace(client=types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=types.SimpleNamespace(
                create=lambda **kw: None))))
        self.embedding_model = types.SimpleNamespace(embed=lambda t: [0.0])

    @classmethod
    def from_config(cls, config):
        return cls()

    def seed(self, mid, user, text="fact"):
        self.store[mid] = {"id": mid, "memory": text, "user_id": user, "metadata": {},
                           "created_at": "2026-10-01T00:00:00+00:00"}

    def _of(self, user):
        return [dict(m) for m in self.store.values() if m["user_id"] == user]

    def add(self, messages, user_id=None, metadata=None, infer=True):
        self.calls.append(("add", user_id))
        mid = f"m{len(self.store) + 1}"
        self.seed(mid, user_id, messages[0]["content"])
        self.store[mid]["metadata"] = dict(metadata or {})
        return {"results": [{"id": mid, "memory": messages[0]["content"], "event": "ADD"}]}

    def search(self, query, *, top_k=20, filters=None, **kwargs):
        # mem0 2.x: the cap is `top_k`; a stray `limit=` lands in **kwargs and is silently ignored. Keep that shape
        # so a call site that passes the wrong name is visible in `search_args` instead of passing unnoticed.
        self.calls.append(("search", (filters or {}).get("user_id")))
        self.search_args.append({"top_k": top_k, **kwargs})
        return {"results": [dict(m, score=0.5) for m in self._of((filters or {}).get("user_id"))][:top_k]}

    def get_all(self, filters=None, top_k=100):
        self.calls.append(("get_all", (filters or {}).get("user_id")))
        return {"results": self._of((filters or {}).get("user_id"))}

    def get(self, mid):
        m = self.store.get(mid)
        return dict(m) if m else None

    def update(self, mid, data=None, text=None, metadata=None):
        self.calls.append(("update", mid))

    def delete(self, mid):
        self.calls.append(("delete", mid))
        self.store.pop(mid, None)

    def delete_all(self, user_id=None):
        self.calls.append(("delete_all", user_id))


class _OpenAILLM:
    def _parse_response(self, *a, **k):
        return None


mem0 = types.ModuleType("mem0")
mem0.Memory = FakeMemory
mem0_llms = types.ModuleType("mem0.llms")
mem0_llms_openai = types.ModuleType("mem0.llms.openai")
mem0_llms_openai.OpenAILLM = _OpenAILLM
sys.modules.update({"mem0": mem0, "mem0.llms": mem0_llms, "mem0.llms.openai": mem0_llms_openai})


# ── import the real server ────────────────────────────────────────────────────
# The memory store of these tests is FakeMemory (above): the three reads go to it too, not to the
# SQL reads of brain_api.memory_sql (tested on their own in test_memory_sql.py and tests-realdb).
os.environ["MEMORY_READS"] = "mem0"
# Same for writes and extraction: the production defaults are sql / ours (step C), the double here is mem0's.
os.environ["MEMORY_WRITES"] = "mem0"
os.environ["MEMORY_EXTRACT"] = "mem0"
_spec = importlib.util.spec_from_file_location("_mem0_server_under_test", API / "server.py")
srv = importlib.util.module_from_spec(_spec)
sys.modules["_mem0_server_under_test"] = srv
_spec.loader.exec_module(srv)



def server_modules():
    """server.py and the brain_api modules it is built from. Until the split they
    were one namespace, so a name patched on `server` reached every route."""
    return [srv] + [m for n, m in sorted(sys.modules.items())
                    if n == "brain_api" or n.startswith("brain_api.")]


def patch_server(monkeypatch, name, value, raising=True):
    """`monkeypatch.setattr(srv, name, value)` with single-file semantics: the
    name is rebound in every module that binds it (each module imports the names
    it uses, so the definer alone is not enough)."""
    hits = [m for m in server_modules() if name in vars(m)]
    if not hits:
        if raising:
            raise AttributeError(f"no eri-brain-api module binds {name!r}")
        hits = [srv]
    for m in hits:
        monkeypatch.setattr(m, name, value, raising=False)


def set_server(name, value):
    """`srv.<name> = value` (not undone after the test), in every module that binds it."""
    for m in server_modules():
        if name in vars(m):
            setattr(m, name, value)


import rest_auth  # noqa: E402
from brain_core.auth import deps as auth_deps  # noqa: E402
from brain_core.auth.actor import ActorResolver, AuthConfig  # noqa: E402


def _verify(token: str):
    hit = TOKENS.get(token)
    if not hit:
        return None
    return srv.verify_mcp_token(srv.TokenVerifyRequest(
        token_hash=hashlib.sha256(token.encode()).hexdigest()))


@pytest.fixture(autouse=True)
def _world(monkeypatch, tmp_path):
    from brain_api import swr as _swr
    _swr.clear()        # the home aggregates are cached per process: one test must not feed the next
    from brain_api import services as _services
    _services._test_log.clear()   # mailbox-test rate limit is per process: one test must not exhaust it for the next
    srv._REG_CACHE.clear()
    srv._REG_CACHE.update({k: (v.copy() if isinstance(v, (dict, list)) else v)
                           for k, v in REGISTRY.items()})
    srv._scope_resolver.invalidate() if hasattr(srv._scope_resolver, "invalidate") else None
    rest_auth._cache.clear()
    rest_auth._names.clear()
    rest_auth._neg_cache.clear()
    rest_auth._fail_window._d.clear()
    now = time.time()
    for h, (_name, scope) in HASHES.items():
        rest_auth._cache[h] = (now + 3600, scope or None)
        rest_auth._names[h] = _name
    auth_deps.set_resolver(ActorResolver(
        srv.registry,
        AuthConfig(admin_token=ADMIN_TOKEN, rest_token="",
                   trust_identity_header=True, allow_anonymous=False),
        mcp_verifier=_verify))
    patch_server(monkeypatch, "_verify_mcp_local", _verify)
    patch_server(monkeypatch, "SNAP_DIR", str(tmp_path))
    set_server("_mcp_tokens_ready", True)
    FAKE_DB.handler = None
    FAKE_DB.executed.clear()
    srv.memory.store.clear()
    srv.memory.calls.clear()
    yield
    _swr.clear()


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    with TestClient(srv.app, raise_server_exceptions=False) as c:
        FAKE_DB.executed.clear()     # the start-up hook registers the service token (SPEC §788): not a test's statements
        yield c


# ── who is calling ────────────────────────────────────────────────────────────
def bearer(tok):
    return {"Authorization": f"Bearer {tok}"}


CALLERS = {
    "bob-token": bearer(T_BOB),
    "alice-token": bearer(T_ALICE),
    "service-all": bearer(T_SERVICE),
    "personal-all": bearer(T_ALL_PERSONAL),
    "admin-token": {**bearer(T_SERVICE), "X-Admin-Token": ADMIN_TOKEN},
    "oidc-bob": {**bearer(T_SERVICE), "X-Forwarded-Email": BOB_MAIL},
    "oidc-alice": {**bearer(T_SERVICE), "X-Forwarded-Email": ALICE_MAIL},
    "oidc-unknown": {**bearer(T_SERVICE), "X-Forwarded-Email": "stranger@example.test"},
    "no-token": {},
    "empty-scope": bearer(T_EMPTY),
}

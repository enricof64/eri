# SPDX-License-Identifier: MPL-2.0
"""eri-rag-api's real `server.py` on a real, migrated Postgres.

Nothing of the data path is replaced: psycopg2, pgvector, the token middleware
(`rest_auth`), the registry read from `brain_users`, the actor resolver, the queue SQL.
Only the outside world is: `embed` / `embed_batch` return a constant-width vector,
the cross-encoder is off.

People, groups and tokens are real rows (`brain_users`, `brain_scope_grants`, `mcp_tokens`),
and a test calls the API with real `Authorization: Bearer` headers.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import time
import uuid
from pathlib import Path

import psycopg2

from conftest import ROOT, dsn_env

DIM = 1024
SERVER_PY = ROOT / "eri-rag-api" / "server.py"

# bearer tokens used by the tests (fake, test-only)
T_SERVICE = "sbmcp_realdb_service"  # gitleaks:allow
T_PERSONAL_ALL = "sbmcp_realdb_personal_all"  # gitleaks:allow
T_ALICE = "sbmcp_realdb_alice"  # gitleaks:allow
T_BOB = "sbmcp_realdb_bob"  # gitleaks:allow


def bearer(t: str) -> dict:
    return {"Authorization": f"Bearer {t}"}


def vec(x: float = 0.1, hot: int = 0) -> str:
    """A pgvector literal of the column's width; `hot` makes vectors distinguishable."""
    v = [x] * DIM
    v[hot % DIM] = 1.0
    return "[" + ",".join(str(f) for f in v) + "]"


def load_server():
    """Import server.py once, for real (the unit suites install doubles; this process has none)."""
    if "_rag_server_realdb" in sys.modules:
        return sys.modules["_rag_server_realdb"]
    shared = str(ROOT / "shared")
    if shared not in sys.path:
        sys.path.insert(0, shared)
    spec = importlib.util.spec_from_file_location("_rag_server_realdb", SERVER_PY)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_rag_server_realdb"] = mod
    spec.loader.exec_module(mod)
    return mod


def connect(dsn):
    return psycopg2.connect(dsn)


def run(dsn, sql, args=(), fetch=False):
    c = connect(dsn)
    try:
        with c, c.cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchall() if fetch else None
    finally:
        c.close()


def th(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def seed_world(dsn):
    """alice (admin, primary) and bob (member) in the shared scope `family`; a stranger
    carol who shares nothing. Four tokens: the service token, a personal `all`, alice's, bob's."""
    c = connect(dsn)
    try:
        with c, c.cursor() as cur:
            for uid, kind, mail, primary, admin in (
                    ("alice", "human", "alice@example.test", True, True),
                    ("bob", "human", "bob@example.test", False, False),
                    ("carol", "human", "carol@example.test", False, False),
                    ("family", "shared", None, False, False)):
                cur.execute("INSERT INTO brain_users(user_id, display_name, kind, emails, is_primary, is_admin) "
                            "VALUES (%s,%s,%s,%s,%s,%s)",
                            (uid, uid.title(), kind, [mail] if mail else [], primary, admin))
            for uid in ("alice", "bob"):
                cur.execute("INSERT INTO brain_user_groups(user_id, shared_id) VALUES (%s,'family')", (uid,))
                cur.execute("INSERT INTO brain_scope_grants(subject, object, mode, granted_by) "
                            "VALUES (%s,'family','member','test')", (uid,))
            for name, tok, scope, by in (
                    ("internal-services", T_SERVICE, "all", ""),
                    ("claude-code-laptop", T_PERSONAL_ALL, "all", "alice"),
                    ("app-alice", T_ALICE, "alice+family", "alice"),
                    ("app-bob", T_BOB, "bob+family", "bob")):
                cur.execute("INSERT INTO mcp_tokens(name, token_hash, token_prefix, user_scope, created_by) "
                            "VALUES (%s,%s,%s,%s,%s)", (name, th(tok), tok[:12], scope, by))
    finally:
        c.close()


def add_doc(dsn, user, doc_id, text, *, source="nextcloud", title="", chunk=0, project=None, hot=0, extra=None):
    payload = {"user_id": user, "doc_id": doc_id, "source": source, "title": title or doc_id,
               "text": text, "chunk_index": chunk, "content_hash": "h-" + doc_id,
               "pipeline_version": "v1", "part_index": 0}
    if project:
        payload["project"] = project
    payload.update(extra or {})
    run(dsn, "INSERT INTO eri_rag(embedding, payload) VALUES (%s::vector, %s::jsonb)",
        (vec(hot=hot), json.dumps(payload)))


def forget_caches(srv):
    """The 60 s caches that sit between a database change and a verdict."""
    srv.rest_auth._cache.clear()
    srv.rest_auth._neg_cache.clear()
    srv._MCP_VERDICTS.clear()
    srv._REG["exp"] = 0.0
    srv._scope_resolver.invalidate()


def point_at(srv, monkeypatch, dsn):
    """Aim the loaded server at this test's database and cut the network."""
    for k, v in dsn_env(dsn).items():
        key = {"POSTGRES_HOST": "host", "POSTGRES_PORT": "port", "POSTGRES_USER": "user",
               "POSTGRES_PASSWORD": "password", "POSTGRES_DB": "dbname"}[k]
        monkeypatch.setitem(srv.DB, key, v or None)
    monkeypatch.setattr(srv, "embed", lambda text: [0.1] * DIM)
    monkeypatch.setattr(srv, "embed_batch", lambda texts: [[0.1] * DIM for _ in texts])
    monkeypatch.setattr(srv, "RERANK_URL", "")
    monkeypatch.setattr(srv.rest_auth, "MODE", "enforce")
    srv._reset_pool()          # pooled connections still point at the previous test's database
    forget_caches(srv)

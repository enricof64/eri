# SPDX-License-Identifier: MPL-2.0
"""eri-rag-api on a real, migrated Postgres, in-process or as a running server.

Nothing of the data path is replaced: psycopg2, pgvector, the token middleware
(`rest_auth`), the registry read from `brain_users`, the actor resolver, the queue SQL.
Only the outside world is: embeddings are a constant-width vector, the cross-encoder is off.

People, groups and tokens are real rows (`brain_users`, `brain_scope_grants`, `mcp_tokens`),
and a test calls the API with real `Authorization: Bearer` headers.

`RAG_TARGET` picks WHAT answers the HTTP calls (D0 (e) of the data plane: the same tests are the
oracle of a second implementation):

* `py` (default): the real `server.py` in this process (FastAPI TestClient). Internals can be
  patched; the 60 s caches are cleared by `forget_caches`.
* `spawn`: a server process started for each test on the test's database. The command is
  `RAG_TARGET_CMD` (`{port}` is replaced; default: uvicorn on eri-rag-api/server.py), with
  POSTGRES_*, EMBED_BASE_URL (a fake embedder on loopback), RERANK_URL='' and
  ERI_AUTH_CACHE_TTL_S=0 in its environment. A Rust binary is tested the same way.
* `http://host:port`: a server someone already started, on the database `RAG_TARGET_DSN` (already
  migrated; its tables are emptied before each test), with ERI_AUTH_CACHE_TTL_S=0.

Tests that read the internals of the Python module (its caches, its pool) are marked `py_only`.
"""
from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import json
import os
import shlex
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

import psycopg2
import pytest

from conftest import ROOT, dsn_env

TARGET = (os.environ.get("RAG_TARGET") or "py").strip()
IN_PROCESS = TARGET == "py"
py_only = pytest.mark.skipif(not IN_PROCESS, reason=f"reads the Python module's internals (RAG_TARGET={TARGET})")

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
    """The 60 s caches that sit between a database change and a verdict. A target that is not
    in-process runs with ERI_AUTH_CACHE_TTL_S=0: nothing to forget."""
    if not IN_PROCESS:
        return
    srv.rest_auth._cache.clear()
    srv.rest_auth._neg_cache.clear()
    srv._TOKEN_VERDICTS.clear()
    srv._REG["exp"] = 0.0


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


# ── the target ─────────────────────────────────────────────────────────────────────────────

# what a test may leave behind on a shared external database (RAG_TARGET=http://…)
_TABLES = ("eri_rag", "ingest_jobs", "ingest_tombstones", "ingest_source_status", "distill_candidates",
           "mcp_tokens", "brain_scope_grants", "brain_user_groups", "brain_users")


def target_db(migrated_db):
    """The database the target answers from: this test's own, or the external one emptied."""
    if not TARGET.startswith("http"):
        return migrated_db
    dsn = os.environ.get("RAG_TARGET_DSN", "").strip()
    if not dsn:
        pytest.skip("RAG_TARGET=http://… needs RAG_TARGET_DSN (the database that server uses)")
    run(dsn, "TRUNCATE " + ", ".join(_TABLES) + " CASCADE")
    return dsn


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_healthy(base: str, proc=None, timeout: float = 30.0) -> None:
    import httpx
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            raise RuntimeError(f"the target exited with {proc.returncode} before answering /health")
        try:
            if httpx.get(base + "/health", timeout=1.0).status_code == 200:
                return
        except Exception:
            pass
        time.sleep(0.1)
    raise RuntimeError(f"the target did not answer {base}/health within {timeout:.0f} s")


@contextlib.contextmanager
def _spawned(dsn: str, embed_url: str):
    port = _free_port()
    cmd = os.environ.get("RAG_TARGET_CMD", "").strip()
    argv = (shlex.split(cmd.replace("{port}", str(port))) if cmd else
            [sys.executable, "-m", "uvicorn", "server:app", "--app-dir", str(SERVER_PY.parent),
             "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"])
    env = {**os.environ, **dsn_env(dsn), "EMBED_BASE_URL": embed_url, "EMBED_API_KEY": "none",
           "RERANK_URL": "", "ERI_AUTH_CACHE_TTL_S": "0", "REST_AUTH_MODE": "enforce",
           "PYTHONPATH": os.pathsep.join([str(ROOT / "shared"), str(ROOT / "packages"),
                                          os.environ.get("PYTHONPATH", "")])}
    proc = subprocess.Popen(argv, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    base = f"http://127.0.0.1:{port}"
    try:
        try:
            _wait_healthy(base, proc)
        except RuntimeError as e:
            proc.kill()
            err = (proc.communicate(timeout=5)[1] or b"").decode(errors="replace")[-2000:]
            raise RuntimeError(f"{e}\n{err}") from None
        yield base
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


@contextlib.contextmanager
def client_for(srv, monkeypatch, dsn: str, embed_url: str = ""):
    """An HTTP client on the chosen target, aimed at `dsn`. In-process it is a TestClient (whose
    lifespan runs), otherwise an httpx client on the running server."""
    if IN_PROCESS:
        from fastapi.testclient import TestClient
        point_at(srv, monkeypatch, dsn)
        with TestClient(srv.app, raise_server_exceptions=False) as client:
            yield client
        return
    import httpx
    if TARGET == "spawn":
        with _spawned(dsn, embed_url) as base, httpx.Client(base_url=base, timeout=30.0) as client:
            yield client
        return
    if not TARGET.startswith("http"):
        raise RuntimeError(f"RAG_TARGET must be py, spawn or http://host:port, not {TARGET!r}")
    _wait_healthy(TARGET.rstrip("/"), timeout=5.0)
    with httpx.Client(base_url=TARGET.rstrip("/"), timeout=30.0) as client:
        yield client

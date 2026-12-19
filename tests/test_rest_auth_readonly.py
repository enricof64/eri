# SPDX-License-Identifier: MPL-2.0
"""Read-only service token (docs/dev/service-token-narrowing.md, stage 1).

`BRAIN_REST_TOKEN_RO` names a second, read-only credential. The REST front door (shared/rest_auth.py, used by
eri-brain-api and eri-rag-api) refuses every write made with it (403 `token.read_only`) and lets reads through,
including the POST routes that only search. Unset = nothing changes."""
import hashlib
import importlib
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared"))
import rest_auth  # noqa: E402

RW = "rw" * 20
RO = "ro" * 20


class _Cur:
    def __init__(self, valid):
        self.valid = valid

    def __enter__(self): return self
    def __exit__(self, *a): return False

    def execute(self, sql, params):
        self.h = params[0]

    def fetchone(self):
        return ("all", None) if self.h in self.valid else None


class _Conn:
    def __init__(self, valid):
        self.valid = valid

    def __enter__(self): return self
    def __exit__(self, *a): return False
    def cursor(self): return _Cur(self.valid)
    def rollback(self): pass
    def close(self): pass


def _sha(t):
    return hashlib.sha256(t.encode()).hexdigest()


@pytest.fixture
def client(monkeypatch):
    def make(ro=RO, mode="enforce"):
        monkeypatch.setenv("REST_AUTH_MODE", mode)
        if ro is None:
            monkeypatch.delenv("BRAIN_REST_TOKEN_RO", raising=False)
        else:
            monkeypatch.setenv("BRAIN_REST_TOKEN_RO", ro)
        importlib.reload(rest_auth)
        app = FastAPI()
        valid = {_sha(RW), _sha(RO)}
        rest_auth.install(app, lambda: _Conn(valid))

        @app.get("/v1/memories/")
        async def lst(): return {"ok": True}

        @app.post("/v1/memories/")
        async def add(): return {"ok": True}

        @app.post("/v1/memories/search/")
        async def search(): return {"ok": True}

        @app.post("/v1/ask")
        async def ask(): return {"ok": True}

        @app.post("/v1/search")
        async def rag_search(): return {"ok": True}

        @app.post("/v1/documents/query")
        async def docs_query(): return {"ok": True}

        @app.post("/v1/jobs/ingest")
        async def ingest(): return {"ok": True}

        @app.delete("/v1/memories/{mid}")
        async def rm(mid: str): return {"ok": True}

        return TestClient(app)
    yield make
    importlib.reload(rest_auth)


def _b(t):
    return {"Authorization": f"Bearer {t}"}


def test_read_only_token_cannot_write(client):
    c = client()
    for r in (c.post("/v1/memories/", headers=_b(RO), json={}),
              c.delete("/v1/memories/1", headers=_b(RO)),
              c.post("/v1/jobs/ingest", headers=_b(RO), json={})):
        assert r.status_code == 403
        assert r.headers.get("X-Error-Code") == "token.read_only"


def test_read_only_token_can_read_and_search(client):
    c = client()
    assert rest_auth.read_only_allows("POST", "/v1/memories/search")   # trailing slash optional
    assert c.get("/v1/memories/", headers=_b(RO)).status_code == 200
    for p in ("/v1/memories/search/", "/v1/ask", "/v1/search", "/v1/documents/query"):
        assert c.post(p, headers=_b(RO), json={}).status_code == 200, p


def test_read_post_allowlist_is_exact(client):
    c = client()
    assert c.post("/v1/memories/search/extra", headers=_b(RO), json={}).status_code == 403


def test_the_full_token_is_unchanged(client):
    c = client()
    assert c.post("/v1/memories/", headers=_b(RW), json={}).status_code == 200
    assert c.delete("/v1/memories/1", headers=_b(RW)).status_code == 200


def test_unset_means_no_read_only_token_exists(client):
    c = client(ro=None)
    # the same bytes as the read-only value are just another valid token now
    assert c.post("/v1/memories/", headers=_b(RO), json={}).status_code == 200


def test_enforced_also_in_log_mode_and_for_an_unregistered_value(client):
    c = client(mode="log")
    assert c.post("/v1/memories/", headers=_b(RO), json={}).status_code == 403
    assert c.post("/v1/memories/", headers=_b("unknown-token"), json={}).status_code == 200   # log mode, as before


def test_a_short_or_blank_value_is_ignored(client):
    c = client(ro="   ")
    assert c.post("/v1/memories/", headers=_b(RW), json={}).status_code == 200


def test_a_read_only_value_equal_to_the_full_token_is_ignored(client, monkeypatch):
    # misconfiguration must not turn the writers away
    monkeypatch.setenv("BRAIN_REST_TOKEN", RO)
    c = client(ro=RO)
    assert c.post("/v1/memories/", headers=_b(RO), json={}).status_code == 200

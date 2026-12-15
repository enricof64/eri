# SPDX-License-Identifier: MPL-2.0
"""eri-brain-api/app_pairing.py: the «Collega l'app» QR carries a one-time code,
never the token (audit 2026-10-11, finding 21).

Imported directly (it needs only FastAPI), with a fake database cursor: the
SQL itself runs in production, here we check what the module decides —
the token never in the response of create, redeem only for the gateway,
the code single-use by construction (one UPDATE … WHERE used_at IS NULL).
"""
import os
import sys
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "eri-brain-api"))
import app_pairing as ap  # noqa: E402

TOKEN = "sbmcp_" + "0123456789abcdef" * 3


class FakeCursor:
    def __init__(self, db):
        self.db = db
        self._row = None
        self._rows = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=()):
        self.db.sql.append(sql)
        s = " ".join(sql.split())
        self._row, self._rows = None, []
        if s.startswith("INSERT INTO app_pairing"):
            code_hash, token_id, sealed, name, label, by, _ttl = params
            self.db.rows[code_hash] = {"token_id": token_id, "sealed": sealed, "name": name,
                                       "label": label, "used": False}
            self._row = (datetime(2026, 10, 11, 12, 5, tzinfo=timezone.utc),)
        elif s.startswith("WITH hit AS"):
            r = self.db.rows.get(params[0])
            if r and not r["used"]:
                self._row = (r["sealed"], r["name"], r["label"])
                r["used"], r["sealed"] = True, None
        elif s.startswith("DELETE FROM app_pairing WHERE used_at IS NULL"):
            self._rows = []

    def fetchone(self):
        return self._row

    def fetchall(self):
        return self._rows


class FakeConn:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def cursor(self):
        return FakeCursor(self.db)

    def close(self):
        pass


@pytest.fixture
def env():
    db = SimpleNamespace(sql=[], rows={}, minted=[])
    actor = {"act": SimpleNamespace(user_id="bob", is_admin=False, via="oidc")}

    def create_token(req, act):
        db.minted.append((req.name, req.user_scope, req.expires_days, act.user_id))
        return {"id": 7, "name": req.name, "token": TOKEN, "token_prefix": TOKEN[:14],
                "user_scope": "bob+family", "expires_at": "2027-10-11T00:00:00+00:00"}

    app = FastAPI()
    app.include_router(ap.make_router(
        get_pg_conn=lambda: FakeConn(db), any_actor=lambda: actor["act"], create_token=create_token,
        token_request=lambda **kw: SimpleNamespace(**kw), ensure_tokens_table=lambda: None))
    return SimpleNamespace(db=db, actor=actor, client=TestClient(app))


def test_seal_round_trips_and_depends_on_the_code():
    code = ap.new_code()
    assert ap.valid_code(code)
    sealed = ap.seal(TOKEN, code)
    assert TOKEN not in sealed and ap.unseal(sealed, code) == TOKEN
    try:
        wrong = ap.unseal(sealed, ap.new_code())
    except UnicodeDecodeError:
        wrong = None
    assert wrong != TOKEN


def test_create_returns_a_code_never_the_token(env):
    r = env.client.post("/v1/app-pairing/", json={"name": "app-bob-pixel", "expires_days": 9999,
                                                  "label": "Bob · Pixel"})
    assert r.status_code == 200
    body = r.json()
    assert TOKEN not in r.text
    assert ap.valid_code(body["code"]) and body["expires_in"] == 300
    assert r.headers["cache-control"] == "no-store"
    # minted with the same rules as /v1/mcp-tokens/: @me scope, at most a year
    assert env.db.minted == [("app-bob-pixel", "@me", 365, "bob")]
    # stored sealed, keyed by a hash of the code (never the code itself)
    (h, row), = env.db.rows.items()
    assert h == ap.code_hash(body["code"]) and body["code"] not in h
    assert TOKEN not in row["sealed"]


def test_redeem_is_single_use_and_gateway_only(env):
    code = env.client.post("/v1/app-pairing/", json={"name": "app-bob-pixel"}).json()["code"]
    # a person (even the owner) cannot redeem directly: only brain-assist's service token
    assert env.client.post("/v1/app-pairing/redeem", json={"code": code}).status_code == 403
    env.actor["act"] = SimpleNamespace(user_id="alice", is_admin=False, via="service-token")
    r = env.client.post("/v1/app-pairing/redeem", json={"code": code})
    assert r.status_code == 200 and r.json()["token"] == TOKEN and r.json()["label"] is None
    again = env.client.post("/v1/app-pairing/redeem", json={"code": code})
    assert again.status_code == 404
    assert env.client.post("/v1/app-pairing/redeem", json={"code": "sbpair_nope"}).status_code == 404


def test_redeem_accepts_the_internal_services_mcp_token():
    """Regression (2026-10-20): brain-assist authenticates with an
    `internal-services` MCP token (via ``mcp-token``), which server.py's
    ``require_service`` accepts. The redeem used to demand via
    ``service-token`` only, so every phone pairing failed with 403 -> 502."""
    from fastapi import Depends, HTTPException
    db = SimpleNamespace(sql=[], rows={}, minted=[])
    actor = {"act": SimpleNamespace(user_id="bob", is_admin=False, via="oidc")}

    def create_token(req, act):
        return {"id": 7, "name": req.name, "token": TOKEN, "token_prefix": TOKEN[:14],
                "user_scope": "bob", "expires_at": None}

    any_actor = lambda: actor["act"]  # noqa: E731

    def require_service(act=Depends(any_actor)):
        if act.via == "service-token" or (act.via == "mcp-token" and getattr(act, "svc", False)):
            return act
        raise HTTPException(403, "service credential required")

    app = FastAPI()
    app.include_router(ap.make_router(
        get_pg_conn=lambda: FakeConn(db), any_actor=any_actor, create_token=create_token,
        token_request=lambda **kw: SimpleNamespace(**kw), ensure_tokens_table=lambda: None,
        require_service=require_service))
    client = TestClient(app)
    code = client.post("/v1/app-pairing/", json={"name": "app-bob-pixel"}).json()["code"]
    assert client.post("/v1/app-pairing/redeem", json={"code": code}).status_code == 403
    actor["act"] = SimpleNamespace(user_id="owner", is_admin=False, via="mcp-token", svc=True)
    r = client.post("/v1/app-pairing/redeem", json={"code": code})
    assert r.status_code == 200 and r.json()["token"] == TOKEN


def test_server_wires_require_service_into_pairing():
    import mem0_api_source as m0src
    src = m0src.source()
    block = src[src.index("app_pairing.make_router("):]
    block = block[:block.index("))") + 2]
    assert "require_service=require_service" in block

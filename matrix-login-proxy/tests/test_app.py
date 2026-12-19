# SPDX-License-Identifier: MPL-2.0
"""HTTP surface: auth, the one route, and nothing else exposed."""
import pytest
from fastapi.testclient import TestClient

from login_proxy import app as appmod
from login_proxy.pgsource import SourceError


class StubSource:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = []

    async def preferred_login(self, room_id, owner_mxid):
        self.calls.append((room_id, owner_mxid))
        if self.error:
            raise self.error
        return self.result


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("MATRIX_LOGIN_PROXY_TOKEN", "test-secret")
    monkeypatch.setenv("OWNER_MXID", "@ellis:matrix")
    appmod.app.state.pg_source = StubSource(result={"status": "set", "login_id": "wa-fr"})
    with TestClient(appmod.app) as c:
        yield c
    appmod.app.state.pg_source = None


def auth(tok="test-secret"):
    return {"Authorization": f"Bearer {tok}"}


def test_health_needs_no_auth(client):
    r = client.get("/health")
    assert r.status_code == 200


def test_missing_token_is_401(client):
    r = client.get("/v1/whatsapp/preferred-login", params={"room_id": "!r:matrix"})
    assert r.status_code == 401


def test_wrong_token_is_401(client):
    r = client.get("/v1/whatsapp/preferred-login", params={"room_id": "!r:matrix"}, headers=auth("nope"))
    assert r.status_code == 401


def test_unconfigured_token_is_503(client, monkeypatch):
    monkeypatch.delenv("MATRIX_LOGIN_PROXY_TOKEN", raising=False)
    r = client.get("/v1/whatsapp/preferred-login", params={"room_id": "!r:matrix"}, headers=auth())
    assert r.status_code == 503


def test_unconfigured_owner_is_503(client, monkeypatch):
    monkeypatch.delenv("OWNER_MXID", raising=False)
    r = client.get("/v1/whatsapp/preferred-login", params={"room_id": "!r:matrix"}, headers=auth())
    assert r.status_code == 503


def test_correct_token_returns_the_result(client):
    r = client.get("/v1/whatsapp/preferred-login", params={"room_id": "!r:matrix"}, headers=auth())
    assert r.status_code == 200
    assert r.json() == {"room_id": "!r:matrix", "status": "set", "login_id": "wa-fr"}
    assert client.app.state.pg_source.calls == [("!r:matrix", "@ellis:matrix")]


def test_room_id_is_required(client):
    r = client.get("/v1/whatsapp/preferred-login", headers=auth())
    assert r.status_code == 422


def test_source_error_is_a_502_not_a_crash(client, monkeypatch):
    client.app.state.pg_source = StubSource(error=SourceError("database del bridge non raggiungibile"))
    r = client.get("/v1/whatsapp/preferred-login", params={"room_id": "!r:matrix"}, headers=auth())
    assert r.status_code == 502


def test_only_the_documented_route_and_health_exist():
    # docs_url/redoc_url are disabled (app.py); openapi.json stays (FastAPI
    # always serves it unless explicitly turned off, and it is harmless here:
    # no secrets, just the shape of the one route).
    paths = {route.path for route in appmod.app.routes}
    assert paths == {"/health", "/v1/whatsapp/preferred-login", "/openapi.json"}


def test_non_ascii_token_is_401_not_500(client):
    r = client.get("/v1/whatsapp/preferred-login", params={"room_id": "!r:matrix"},
                   headers={"Authorization": "Bearer café".encode("utf-8")})
    assert r.status_code == 401

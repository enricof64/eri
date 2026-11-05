"""The API's auth and owner isolation, with a fake manager (no Chromium)."""
import pytest
from fastapi.testclient import TestClient

from browser_agent import app as appmod
from browser_agent.profiles import Store
from browser_agent.sessions import Error


class FakeSession:
    def __init__(self, sid, owner):
        self.id, self.owner, self.holder = sid, owner, "agent"


class FakeManager:
    ready = True

    def __init__(self):
        self.sessions = {"s1": FakeSession("s1", "alice")}

    async def create(self, owner):
        s = FakeSession("s2", owner)
        self.sessions["s2"] = s
        return s

    def get(self, sid, owner):
        s = self.sessions.get(sid)
        if s is None or s.owner != owner:
            raise Error(404, "not_found", "browser session not found")
        return s

    async def state(self, s, status=None):
        return {"url": "about:blank", "title": "", "events": [], "holder": s.holder}

    async def navigate(self, s, url, by="agent"):
        return {"url": url, "title": "", "events": [], "holder": s.holder}

    def list(self, owner):
        return [{"id": s.id} for s in self.sessions.values() if s.owner == owner]


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("BROWSER_AGENT_TOKEN", "t0k")
    appmod.STATE.clear()
    appmod.STATE.update(manager=FakeManager(), proxy=None, profiles=Store(str(tmp_path), None))
    return TestClient(appmod.app)     # no `with`: the lifespan (Chromium) does not run


H = {"Authorization": "Bearer t0k"}


def test_auth_required(client):
    assert client.post("/sessions", json={"owner": "alice"}).status_code == 401
    assert client.post("/sessions", json={"owner": "alice"}, headers={"Authorization": "Bearer no"}).status_code == 401
    assert client.post("/sessions", json={"owner": "alice"}, headers=H).status_code == 200
    assert client.get("/health").json()["ok"] is True


def test_no_token_configured(client, monkeypatch):
    monkeypatch.delenv("BROWSER_AGENT_TOKEN")
    assert client.post("/sessions", json={"owner": "alice"}, headers=H).status_code == 503


def test_second_owner_sees_nothing(client):
    r = client.post("/sessions/s1/navigate", json={"owner": "bob", "url": "https://example.com"}, headers=H)
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    assert client.get("/sessions?owner=bob", headers=H).json()["results"] == []
    assert client.get("/sessions?owner=alice", headers=H).json()["results"] == [{"id": "s1"}]


def test_saved_logins_off_without_key(client):
    assert client.get("/logins?owner=alice", headers=H).json() == {"enabled": False, "results": []}
    r = client.post("/sessions/s1/login/save", json={"owner": "alice", "site": "example.com"}, headers=H)
    assert r.status_code == 503

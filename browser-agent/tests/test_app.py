# SPDX-License-Identifier: AGPL-3.0-only
"""The API's auth and owner isolation, with a fake manager (no Chromium)."""
import pytest
from fastapi.testclient import TestClient

from browser_agent import app as appmod
from browser_agent.profiles import Store
from browser_agent.sessions import Error


class FakeSession:
    def __init__(self, sid, owner):
        self.id, self.owner, self.holder = sid, owner, "agent"
        self.last_view = {}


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

    async def screenshot(self, s, ref=None, quality=70, cross=None, audience="model"):
        self.last = {"ref": ref, "quality": quality, "cross": cross}
        s.last_view = {"vw": 1280, "vh": 800, "dpr": 1, "sx": 0, "sy": 120}
        return b"\xff\xd8\xff\xe0JPEG"

    async def point(self, s, x, y, convention, view, image_w=0, image_h=0):
        self.pointed = (x, y, convention, view, image_w, image_h)
        return {"resolved": False, "client": [1, 2], "page": {}}

    async def act(self, s, action, **kw):
        self.acted = (action, kw)
        return {"url": "about:blank", "title": "", "events": [], "navigated": False, "changed": True}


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


# ── the visual fallback's contract with brain-assist (SPEC §223) ─────────────

def test_screenshot_says_what_the_page_was(client):
    import json
    r = client.post("/sessions/s1/screenshot", json={"owner": "alice", "quality": 60, "cross": [10.5, 20]}, headers=H)
    assert r.status_code == 200 and r.content.startswith(b"\xff\xd8\xff")
    assert json.loads(r.headers["x-view"]) == {"vw": 1280, "vh": 800, "dpr": 1, "sx": 0, "sy": 120}
    assert appmod.STATE["manager"].last == {"ref": None, "quality": 60, "cross": [10.5, 20.0]}
    assert client.post("/sessions/s1/screenshot", json={"owner": "alice", "cross": [1]}, headers=H).status_code == 422


def test_point_takes_exactly_what_brain_assist_sends(client):
    body = {"owner": "alice", "x": 500, "y": 250, "convention": "rel1000", "image_w": 896, "image_h": 560,
            "view": {"vw": 1280, "vh": 800, "dpr": 2, "sx": 0, "sy": 300}}
    r = client.post("/sessions/s1/point", json=body, headers=H)
    assert r.status_code == 200 and r.json()["resolved"] is False
    assert appmod.STATE["manager"].pointed == (500, 250, "rel1000", body["view"] | {}, 896, 560)
    # another owner's session does not exist
    assert client.post("/sessions/s1/point", json=body | {"owner": "bob"}, headers=H).status_code == 404
    # no token, no point
    assert client.post("/sessions/s1/point", json=body).status_code == 401


@pytest.mark.parametrize("bad", [
    {"view": {}}, {"view": None}, {"convention": "metres"}, {"x": -1}, {"y": 99999},
    {"view": {"vw": 0, "vh": 800}}, {"view": {"vw": "wide", "vh": 800}},
])
def test_a_bad_point_is_a_422_never_a_500(client, bad):
    body = {"owner": "alice", "x": 1, "y": 1, "convention": "rel1000",
            "view": {"vw": 1280, "vh": 800, "dpr": 1, "sx": 0, "sy": 0}} | bad
    assert client.post("/sessions/s1/point", json=body, headers=H).status_code == 422


def test_act_accepts_a_position_inside_the_element(client):
    r = client.post("/sessions/s1/act", json={"owner": "alice", "action": "click", "ref": 90001,
                                              "expect": "fp", "position": [7, 8.5], "approved": True}, headers=H)
    assert r.status_code == 200 and r.json()["changed"] is True
    assert appmod.STATE["manager"].acted[1]["position"] == [7.0, 8.5]
    for bad in ([1], [1, 2, 3], "x,y"):
        assert client.post("/sessions/s1/act", json={"owner": "alice", "action": "click", "ref": 1,
                                                     "position": bad}, headers=H).status_code == 422


def test_v4h1_redaction_is_scoped_to_the_requests_own_session(client):
    """Alice's live secret must not alter (or withhold) Bob's response: that would be an oracle."""
    from browser_agent import credentials as cr
    appmod.STATE["manager"].sessions["s9"] = FakeSession("s9", "bob")
    cr.SECRETS.add("s1", ["alice-secret-value"])
    try:
        mine = client.post("/sessions/s1/navigate", headers=H,
                           json={"owner": "alice", "url": "https://x.example/?q=alice-secret-value"})
        assert "alice-secret-value" not in mine.text and "[redacted]" in mine.text
        bobs = client.post("/sessions/s9/navigate", headers=H,
                           json={"owner": "bob", "url": "https://x.example/?q=alice-secret-value"})
        assert bobs.status_code == 200 and "alice-secret-value" in bobs.text and "[redacted]" not in bobs.text
        # the listing speaks only about the caller's own sessions
        assert client.get("/sessions", headers=H, params={"owner": "bob"}).status_code == 200
        # the global registry still scrubs logs
        assert cr.SECRETS.scrub("x alice-secret-value") == "x [redacted]"
    finally:
        cr.SECRETS.drop("s1")

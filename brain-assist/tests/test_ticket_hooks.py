# SPDX-License-Identifier: AGPL-3.0-only
"""Tracker webhooks, optional (SPEC §70, design work-phase2 §6.3).

* off unless the install turns them on with an https base URL: the public
  path answers 404;
* setup by owners/admins: installed through the API when the token may,
  else the URL and the secret once (never again; stored encrypted);
* a delivery is a trigger only: HMAC over the raw body, size bound, the
  tracker's repository only, deduplicated, rate-limited, then the tracker is
  due at once and its polling becomes a reconcile;
* the self-test calls the public URL and explains a proxy in the way;
* removal deletes the hook on GitHub too.
Fictional people and repositories only."""
import asyncio
import json
import sqlite3
import time

import httpx
import pytest

from test_ticket_sync import API, PID, REPO, WS, make_world

from assist.tickets.sync import engine, hooks

HA = {"Authorization": "Bearer sbmcp_alice", "X-Brain-Space": WS}
HB = {"Authorization": "Bearer sbmcp_bob", "X-Brain-Space": WS}
URL = f"/v1/app/spaces/{WS}/projects/{PID}/tracker/webhook"


@pytest.fixture
def world(fake, monkeypatch, tmp_path):
    w = make_world(fake, monkeypatch, tmp_path)
    monkeypatch.setenv("TICKETS_WEBHOOKS_ENABLED", "1")
    monkeypatch.setenv("TICKETS_WEBHOOK_BASE_URL", "https://brain.example.com/")
    monkeypatch.setenv("TICKET_HOOKS_STORE", str(tmp_path / "hooks.sqlite"))
    hooks.reset()
    seen = set()
    w["deliveries"] = []

    def delivery(req):
        d = json.loads(req.content)
        w["deliveries"].append(d["delivery_id"])
        new = d["delivery_id"] not in seen
        seen.add(d["delivery_id"])
        return httpx.Response(200, json={"new": new})
    fake.routes["POST mem0/v1/internal/tickets/sync/deliveries"] = delivery
    w["hook_calls"] = []

    def install(req):
        w["hook_calls"].append(("POST", json.loads(req.content)))
        return w.get("install_resp") or httpx.Response(201, json={"id": 55})
    w["gh_routes"](f"POST {API}/hooks", install)
    w["gh_routes"](f"DELETE {API}/hooks/55", lambda r: (w["hook_calls"].append(("DELETE", None)),
                                                        httpx.Response(204))[1])
    return w


def _deliver(_client, hook_id, secret, *, event="issues", delivery="d-1", repo="acme-care/app", body=None,
             sig=None):
    raw = body if body is not None else json.dumps(
        {"action": "edited", "issue": {"number": 3}, "repository": {"full_name": repo}}).encode()
    from fastapi.testclient import TestClient
    return TestClient(hooks.hooks_app).post(f"/hooks/github/{hook_id}", content=raw, headers={
        "Content-Type": "application/json", "X-GitHub-Event": event, "X-GitHub-Delivery": delivery,
        "X-Hub-Signature-256": sig if sig is not None else hooks.sign(secret.encode(), raw)})


def _manual_hook(client, world):
    world["install_resp"] = httpx.Response(403, json={"message": "Resource not accessible"})
    d = client.post(URL, headers=HA, json={}).json()
    assert d["manual"] is True and d["installed"] is False
    return d["url"].rsplit("/", 1)[-1], d["secret"]


def test_off_without_the_install_switch(client, world, monkeypatch):
    hid, secret = _manual_hook(client, world)
    monkeypatch.setenv("TICKETS_WEBHOOK_BASE_URL", "http://brain.example.com")     # not https: off
    assert _deliver(client, hid, secret).status_code == 404
    r = client.post(URL, headers=HA, json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "tracker.webhooks_disabled"
    monkeypatch.setenv("TICKETS_WEBHOOK_BASE_URL", "https://brain.example.com")
    monkeypatch.setenv("TICKETS_WEBHOOKS_ENABLED", "0")
    assert _deliver(client, hid, secret).status_code == 404


def test_setup_installed_or_manual_and_secret_shown_once(client, world, tmp_path):
    assert client.post(URL, headers=HB, json={}).status_code == 403
    d = client.post(URL, headers=HA, json={}).json()
    assert d["installed"] is True and "secret" not in d
    assert d["url"].startswith("https://brain.example.com/hooks/github/")
    _m, body = world["hook_calls"][0]
    assert body["config"]["url"] == d["url"] and body["config"]["content_type"] == "json"
    assert len(body["config"]["secret"]) == 64 and body["events"] == list(hooks.EVENTS)
    # a manual one replaces it (removing the old hook from GitHub)
    hid, secret = _manual_hook(client, world)
    assert ("DELETE", None) in world["hook_calls"]
    st = client.get(URL, headers=HA).json()
    assert st["configured"] is True and st["installed"] is False and secret not in json.dumps(st)
    raw = sqlite3.connect(str(tmp_path / "hooks.sqlite")).execute("SELECT secret_enc FROM hooks").fetchall()
    assert len(raw) == 1 and secret not in raw[0][0]                          # encrypted at rest


def test_delivery_is_a_verified_trigger(client, world):
    hid, secret = _manual_hook(client, world)
    tid = f"{PID}|{REPO}"
    engine._NEXT[tid] = time.time() + 999
    assert _deliver(client, hid, secret).status_code == 204
    assert tid not in engine._NEXT and world["deliveries"] == ["d-1"]
    assert client.get(URL, headers=HA).json()["deliveries"] == 1
    # replayed delivery: accepted, nothing done
    engine._NEXT[tid] = time.time() + 999
    assert _deliver(client, hid, secret).status_code == 204
    assert tid in engine._NEXT and client.get(URL, headers=HA).json()["deliveries"] == 1
    # refused before anything is recorded
    n = len(world["deliveries"])
    assert _deliver(client, hid, secret, delivery="d-2", sig="sha256=" + "0" * 64).status_code == 401
    assert _deliver(client, hid, "wrong-secret", delivery="d-2").status_code == 401
    assert _deliver(client, hid, secret, delivery="d-2", sig="").status_code == 401
    assert _deliver(client, "x" * 20, secret).status_code == 404                 # unknown hook
    assert _deliver(client, "short", secret).status_code == 404
    big = b"{" + b" " * (hooks.MAX_BODY + 1) + b"}"
    assert _deliver(client, hid, secret, body=big, delivery="d-3").status_code == 413
    assert len(world["deliveries"]) == n
    # another repository, an event we do not use, a ping: no trigger
    assert _deliver(client, hid, secret, delivery="d-4", repo="someone/else").status_code == 204
    assert _deliver(client, hid, secret, delivery="d-5", event="push").status_code == 204
    assert tid in engine._NEXT
    assert _deliver(client, hid, secret, event="ping", delivery="d-6").status_code == 204
    assert client.get(URL, headers=HA).json()["last_event"] == "ping"


def test_rate_limited_per_hook(client, world, monkeypatch):
    hid, secret = _manual_hook(client, world)
    monkeypatch.setattr(hooks, "RATE_PER_MIN", 3)
    codes = [_deliver(client, hid, secret, event="ping", delivery=f"p{i}").status_code for i in range(4)]
    assert codes == [204, 204, 204, 429]


def test_polling_becomes_a_reconcile(client, world):
    hid, secret = _manual_hook(client, world)
    world["trackers"][0]["state"] = {"cursors": {"issues_since": "2026-10-10T00:00:00Z"}, "etags": {},
                                     "imported_at": "2026-10-10T09:00:00Z"}
    world["gh_routes"](f"GET {API}/issues", lambda r: httpx.Response(200, json=[]))
    world["gh_routes"](f"GET {API}/issues/comments", lambda r: httpx.Response(200, json=[]))
    t = time.time()
    asyncio.run(engine.run_tracker(world["trackers"][0], now=t))
    assert engine._NEXT[f"{PID}|{REPO}"] == pytest.approx(t + engine.poll_seconds())
    _deliver(client, hid, secret, event="ping", delivery="p1")
    asyncio.run(engine.run_tracker(world["trackers"][0], now=t, force=True))
    assert engine._NEXT[f"{PID}|{REPO}"] == pytest.approx(t + hooks.RECONCILE_S)


def test_self_test_explains_the_proxy(client, world, fake):
    hid, _secret = _manual_hook(client, world)
    fake.routes[f"POST brain.example.com/hooks/github/{hid}"] = lambda r: httpx.Response(204)
    assert client.post(URL + "/test", headers=HA, json={}).json() == {"reachable": True, "status": 204}
    fake.routes[f"POST brain.example.com/hooks/github/{hid}"] = lambda r: httpx.Response(302)
    d = client.post(URL + "/test", headers=HA, json={}).json()
    assert d["reachable"] is False and "login proxy" in d["hint"]
    assert client.post(URL + "/test", headers=HB, json={}).status_code == 403


def test_the_listener_serves_the_hook_and_nothing_else(client, world):
    from fastapi.testclient import TestClient
    hid, secret = _manual_hook(client, world)
    pub = TestClient(hooks.hooks_app)
    for path in ("/health", "/docs", "/openapi.json", "/v1/app/spaces", f"/hooks/github/{hid}/x"):
        assert pub.get(path).status_code == 404 and pub.post(path).status_code in (404, 405)
    assert pub.get(f"/hooks/github/{hid}").status_code == 405
    assert _deliver(None, hid, secret, event="ping", delivery="p1").status_code == 204
    # and the API port does not serve the hook
    assert client.post(f"/hooks/github/{hid}", content=b"{}").status_code == 404


def test_listener_starts_only_when_on(world, monkeypatch):
    started = []

    class FakeServer:
        def __init__(self, cfg):
            started.append(cfg.port)
            self.should_exit = False

        async def serve(self):
            while not self.should_exit:
                await asyncio.sleep(0.01)
    import uvicorn
    monkeypatch.setattr(uvicorn, "Server", FakeServer)
    monkeypatch.setenv("TICKETS_WEBHOOK_PORT", "8123")

    async def go():
        monkeypatch.setenv("TICKETS_WEBHOOKS_ENABLED", "0")
        await hooks.start_listener()
        assert started == []
        monkeypatch.setenv("TICKETS_WEBHOOKS_ENABLED", "1")
        await hooks.start_listener()
        await asyncio.sleep(0.02)
        await hooks.stop_listener()
    asyncio.run(go())
    assert started == [8123]


def test_delete_removes_it_from_github(client, world):
    client.post(URL, headers=HA, json={})
    d = client.delete(URL, headers=HA).json()
    assert d == {"ref": REPO, "configured": False, "removed_from_tracker": True}
    assert ("DELETE", None) in world["hook_calls"]
    assert client.get(URL, headers=HA).json()["configured"] is False
    assert client.delete(URL, headers=HA).status_code == 404

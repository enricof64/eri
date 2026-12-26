# SPDX-License-Identifier: MPL-2.0
"""Approvals from the web chat (SPEC §26.3).

The owner's web chat after a REAL login (trusted-proxy identity `web:<owner>`,
source `oidc`) can approve ops/mcp/code requests like an approver token does,
and the phone's pending card/push is updated (approval_update / outcome push).
Never: the LAN break-glass identity (source `lan`, no login at all), a `web:`
name without the `oidc` source (fail-closed), owner tokens that are not
registered approvers (Hermes, Open WebUI), or the web of another user.

Fictional users only: alice (owner), bob (another user).
"""
import asyncio
import json
import os
import time

import httpx
import pytest

from assist import approvals, notify, push, turns
from assist.auth import Principal

ALICE = Principal("alice", ("alice",), "app-alice", "alice", display_name="Alice")
BOB = Principal("bob", ("bob",), "app-bob", "bob", display_name="Bob")
KEY = bytes(range(32))
SECRET = "s" * 40
EMAILS = {
    "alice@example.org": {"user_id": "alice", "scopes": ["alice"], "kind": "human"},
    "bob@example.org": {"user_id": "bob", "scopes": ["bob"], "kind": "human"},
}


def web_principal(uid, source="oidc"):
    """The trusted-proxy principal the dashboard's nginx produces for `uid`."""
    return Principal(uid, (uid,), f"web:{uid}", uid,
                     display_name=uid.capitalize(), identity_source=source)


def proxy_headers(email=None, source=None, secret=SECRET):
    h = {"X-Brain-Proxy-Secret": secret}
    if email is not None:
        h["X-Forwarded-Email"] = email
    if source is not None:
        h["X-Brain-Identity-Source"] = source
    return h


# ── helpers ─────────────────────────────────────────────────────────────────

class FakeNotify:
    def __init__(self):
        self.sent = []

    async def __call__(self, user_id, payload, channel=None, *, category=None, source=None, app=None):
        self.sent.append({"user": user_id, "payload": payload, "category": category,
                          "source": source, "app": app})
        return notify.DeliveryResult(user_id=user_id, category=category or "job", requested="push",
                                     delivered=True, notification_id="n1", app=app or "brain")


class FakeConn:
    """A WebSocket client as approvals.py sees it (ws.Conn duck type)."""

    def __init__(self, p, conversation_id=None, session_id="s-1"):
        self.p = p
        self.conversation_id = conversation_id
        self.run = None
        self.sess = type("S", (), {"id": session_id, "conversation_id": conversation_id})()
        self.viewing = True
        self.shown_approvals = set()
        self.sent = []

    async def send(self, obj):
        self.sent.append(obj)


def regs(tmp_path, *items):
    (tmp_path / "push.json").write_text(json.dumps({"version": 1, "registrations": list(items)}))
    push.reset()


def reg(app=None, device="phone-1", ep="upAlice1", token="app-alice"):
    r = {"user_id": "alice", "device_id": device, "instance": "", "updated": 1, "created": 1,
         "failures": 0, "endpoint": f"https://ntfy.example.com/{ep}?up=1", "token_name": token}
    if app:
        r["app"] = app
    return r


async def _demo_executor(row):
    return True, "Fatto: prova", json.dumps({"ok": True})


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def env(tmp_path, monkeypatch):
    kf = tmp_path / "approval.key"
    kf.write_text(KEY.hex())
    os.chmod(kf, 0o600)
    monkeypatch.setenv("OPS_APPROVAL_KEY_FILE", str(kf))
    monkeypatch.setenv("OPS_APPROVALS_STORE", str(tmp_path / "approvals.sqlite"))
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-alice")
    monkeypatch.setenv("OPS_OWNERS", "alice")
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    monkeypatch.setenv("ASSIST_PROXY_SECRET", SECRET)
    monkeypatch.delenv("OPS_TOKENS", raising=False)
    monkeypatch.delenv("ASSIST_LAN_IDENTITY", raising=False)
    push.reset()
    turns.reset()
    fn = FakeNotify()
    monkeypatch.setattr(notify, "notify", fn)
    yield {"notify": fn, "tmp": tmp_path}
    turns.reset()
    push.reset()


@pytest.fixture
def proxied(fake):
    """The registry answers the e-mail lookup, as on a real instance."""
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human", "memberships": []},
        {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": []},
    ]

    def by_email(req: httpx.Request) -> httpx.Response:
        from urllib.parse import unquote
        email = req.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json=EMAILS.get(unquote(email), {"user_id": None, "scopes": []}))

    for e in list(EMAILS) + ["eve@example.org"]:
        fake.routes[f"GET mem0/v1/users/by-email/{e}"] = by_email
    return fake


def _create(env_, cid):
    res = run(approvals.create_custom(ALICE, {"client": "chat", "conversation_id": cid}, "s-1",
                                      "demo", "demo", "x", "fare una prova", {"n": 1},
                                      "ERI vuole fare una prova", "Scade fra 2 min.", "mcp"))
    assert res["status"] == "created", res
    return res["row"]["id"]


# ── the owner's web chat (real login) approves ─────────────────────────────

def test_web_oidc_owner_approves_and_the_phone_card_updates(client, fake, env, proxied):
    fake.add_token("sbmcp_app", "alice", ["alice"], name="app-alice")
    approvals.register_executor("demo", _demo_executor)
    phone = FakeConn(ALICE, "c-10")              # the phone shows the card
    web = FakeConn(web_principal("alice"), "c-10")  # the logged-in web chat
    turns.add_conn(phone)
    turns.add_conn(web)
    aid = _create(env, "c-10")
    assert env["notify"].sent == []              # an approving viewer is here: no push
    w = [e for e in web.sent if e["type"] == "approval_request"][-1]["approval"]
    assert w["can_approve"] is True and len(w["nonce"]) == 32
    p = approvals.get(aid)
    assert approvals.viewer_can_approve(p, web.p) is True
    # the web decides through the app endpoint with the OIDC proxy identity
    r = client.post(f"/v1/app/approvals/{aid}",
                    headers=proxy_headers("alice@example.org", "oidc"),
                    json={"decision": "approve", "nonce": w["nonce"]})
    assert r.status_code == 200, r.text
    # the executor runs in the TestClient's own loop (older anyio) or ours: wait on the status, not the tasks
    for _ in range(200):
        if approvals.get(aid)["status"] == "executed":
            break
        time.sleep(0.02)
    # the phone's pending card is updated (approval_update), not only the web
    up = [e for e in phone.sent if e["type"] == "approval_update"][-1]["approval"]
    assert up["status"] == "executed" and up["id"] == aid
    assert approvals.get(aid)["decided_by"] == "web:alice"
    turns.drop_conn(phone)
    turns.drop_conn(web)


def test_web_denial_updates_the_phone_push(client, fake, env, proxied):
    fake.add_token("sbmcp_app", "alice", ["alice"], name="app-alice")
    approvals.register_executor("demo", _demo_executor)
    regs(env["tmp"], reg(None, ep="upB"))
    aid = _create(env, "c-11")
    assert env["notify"].sent[-1]["payload"]["type"] == "approval"  # phone: pending card
    r = client.post(f"/v1/app/approvals/{aid}",
                    headers=proxy_headers("alice@example.org", "oidc"),
                    json={"decision": "deny", "nonce": approvals.get(aid)["nonce"]})
    assert r.status_code == 200, r.text
    out = env["notify"].sent[-1]
    # the pending push is replaced by the outcome (same id, decided)
    assert out["payload"]["type"] == "approval_result"
    assert out["payload"]["approval"] == {"id": aid, "status": "denied"}
    assert approvals.get(aid)["decided_by"] == "web:alice"


# ── negatives: who must NOT approve ────────────────────────────────────────

@pytest.mark.parametrize("name", ["hermes-alice", "open-webui-alice"])
def test_owner_token_that_is_not_an_approver_cannot(client, fake, env, name):
    """A bearer token of the owner (Hermes, Open WebUI) that is not a
    registered approver: the card has no nonce and the decision is refused."""
    fake.add_token("sbmcp_app", "alice", ["alice"], name="app-alice")
    fake.add_token(f"sbmcp_{name[:8]}", "alice", ["alice"], name=name)
    approvals.register_executor("demo", _demo_executor)
    aid = _create(env, "c-12")
    h = {"Authorization": f"Bearer sbmcp_{name[:8]}"}
    cards = client.get("/v1/history/conversations/c-12/approvals", headers=h).json()["results"]
    assert cards and cards[0]["can_approve"] is False and "nonce" not in cards[0]
    r = client.post(f"/v1/app/approvals/{aid}", headers=h,
                    json={"decision": "approve", "nonce": approvals.get(aid)["nonce"]})
    assert r.status_code == 403
    assert approvals.get(aid)["status"] == "pending"


def test_web_of_another_user_cannot_approve(client, fake, env, proxied):
    fake.add_token("sbmcp_app", "alice", ["alice"], name="app-alice")
    approvals.register_executor("demo", _demo_executor)
    aid = _create(env, "c-13")
    bob_headers = proxy_headers("bob@example.org", "oidc")
    # not his request: he sees nothing at all
    assert client.get("/v1/history/conversations/c-13/approvals",
                      headers=bob_headers).json()["results"] == []
    r = client.post(f"/v1/app/approvals/{aid}", headers=bob_headers,
                    json={"decision": "approve", "nonce": approvals.get(aid)["nonce"]})
    assert r.status_code == 403                   # the guard refuses it (it is not his anyway)
    # and directly: the card for his web principal carries no rights
    assert approvals.viewer_can_approve(approvals.get(aid), web_principal("bob")) is False


def test_web_name_without_oidc_source_cannot_approve(client, fake, env, proxied):
    """Fail-closed: a `web:` identity whose source is not exactly `oidc`
    (missing header, or `lan`) has no approval rights. This test fails if
    the source constraint is removed."""
    fake.add_token("sbmcp_app", "alice", ["alice"], name="app-alice")
    approvals.register_executor("demo", _demo_executor)
    aid = _create(env, "c-14")
    nonce = approvals.get(aid)["nonce"]
    # the proxy vouched (secret ok) but there is no source header at all
    r = client.post(f"/v1/app/approvals/{aid}", headers=proxy_headers("alice@example.org"),
                    json={"decision": "approve", "nonce": nonce})
    assert r.status_code == 403
    assert approvals.get(aid)["status"] == "pending"
    # and at the function level: a `web:` name with a `lan` source refuses
    assert approvals.web_approver(web_principal("alice", "lan")) is False
    assert approvals.web_approver(web_principal("alice", "")) is False
    assert approvals.can_approve(web_principal("alice", "lan")) is False
    # the real login still approves
    assert approvals.can_approve(web_principal("alice", "oidc")) is True


def test_lan_break_glass_identity_cannot_approve(client, fake, env, proxied, monkeypatch):
    """The LAN port (8769) identity: no login at all, never an approver."""
    monkeypatch.setenv("ASSIST_LAN_IDENTITY", "1")
    fake.add_token("sbmcp_app", "alice", ["alice"], name="app-alice")
    approvals.register_executor("demo", _demo_executor)
    aid = _create(env, "c-15")
    r = client.post(f"/v1/app/approvals/{aid}",
                    headers=proxy_headers("alice@example.org", "lan"),
                    json={"decision": "approve", "nonce": approvals.get(aid)["nonce"]})
    assert r.status_code == 403
    assert approvals.get(aid)["status"] == "pending"


# ── Android Auto: a spoken yes never approves most kinds (SPEC §170.3) ─────

class CarConn(FakeConn):
    def __init__(self, p, conversation_id=None, mode="car"):
        super().__init__(p, conversation_id)
        self.context = {"mode": mode} if mode else {}


def test_car_connection_gets_no_nonce_for_risky_kinds(env):
    approvals.register_executor("demo", _demo_executor)
    phone = FakeConn(ALICE, "c-20")
    car = CarConn(ALICE, "c-20")
    turns.add_conn(phone)
    turns.add_conn(car)
    aid = _create(env, "c-20")
    row = approvals.get(aid)
    c = [e for e in car.sent if e["type"] == "approval_request"][-1]["approval"]
    assert c["can_approve"] is False and "nonce" not in c
    p = [e for e in phone.sent if e["type"] == "approval_request"][-1]["approval"]
    assert p["can_approve"] is True and len(p["nonce"]) == 32
    assert approvals.conn_can_approve(row, car) is False
    assert approvals.conn_can_approve(row, phone) is True
    turns.drop_conn(phone)
    turns.drop_conn(car)


def test_only_the_car_in_the_chat_means_a_push(env):
    approvals.register_executor("demo", _demo_executor)
    regs(env["tmp"], reg(None, ep="upCar"))
    car = CarConn(ALICE, "c-21")
    turns.add_conn(car)
    _create(env, "c-21")
    assert env["notify"].sent and env["notify"].sent[-1]["payload"]["type"] == "approval"
    turns.drop_conn(car)


def test_car_replay_has_no_nonce_and_outcome_card_too(env):
    approvals.register_executor("demo", _demo_executor)
    car = CarConn(ALICE, "c-22")
    turns.add_conn(car)
    aid = _create(env, "c-22")
    car.sent.clear()
    run(approvals.replay_pending(car, "c-22"))
    assert car.sent and all(not e["approval"]["can_approve"] and "nonce" not in e["approval"] for e in car.sent)
    assert aid == car.sent[-1]["approval"]["id"]
    turns.drop_conn(car)


def test_car_voice_kinds_are_read_only_and_exclude_the_risky_ones():
    for k in ("ops", "credential", "mcp", "finance_write", "mail_intake_tx", "code", "browser"):
        assert k not in approvals.CAR_VOICE_KINDS
    assert approvals.conn_is_car(CarConn(ALICE)) is True
    assert approvals.conn_is_car(CarConn(ALICE, mode="app")) is False
    assert approvals.conn_is_car(FakeConn(ALICE)) is False

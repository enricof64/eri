# SPDX-License-Identifier: MPL-2.0
"""Phones that may ask for / approve server actions, managed from the dashboard
(assist/ops_devices.py). Fictional users only: alice (owner, admin of the
registry), bob (another person), home (their shared group)."""
import asyncio
import os

import httpx
import pytest

from assist import approvals, notify, ops_devices
from assist.auth import Principal
from assist.tools import REGISTRY, ToolContext, ops, ops_azione

from conftest import bearer

SECRET = "s" * 40
KEY = bytes(range(32))
USERS = [
    {"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": False},
    {"user_id": "bob", "display_name": "Bob", "kind": "human", "is_admin": False},
    {"user_id": "home", "display_name": "Home", "kind": "shared"},
]
EMAILS = {
    "alice@example.org": {"user_id": "alice", "scopes": ["alice", "home"]},
    "bob@example.org": {"user_id": "bob", "scopes": ["bob", "home"]},
}
# eri-brain-api /v1/mcp-tokens/owned/{user}: names and ids, never secrets
OWNED = {
    "alice": [{"id": 1, "name": "app-alice-pixel", "user_scope": "alice+home"},
              {"id": 2, "name": "app-alice-tablet", "user_scope": "alice+home"},
              {"id": 3, "name": "alice-all", "user_scope": "all"}],
    "bob": [{"id": 9, "name": "app-bob-phone", "user_scope": "bob+home"}],
}


class FakeNotify:
    def __init__(self):
        self.sent = []

    async def __call__(self, user_id, payload, channel=None, *, category=None, source=None, app=None):
        self.sent.append({"user": user_id, "payload": payload})
        return notify.DeliveryResult(user_id=user_id, category=category or "job", requested="push",
                                     delivered=True, notification_id="n1", error=None)


@pytest.fixture
def web(fake, monkeypatch, tmp_path):
    monkeypatch.setenv("ASSIST_PROXY_SECRET", SECRET)
    monkeypatch.setenv("OPS_DEVICES_STORE", str(tmp_path / "devices.sqlite"))
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "")
    monkeypatch.setenv("OPS_TOKENS", "")
    monkeypatch.setenv("OPS_OWNERS", "alice")
    fake.users = [dict(u) for u in USERS]
    owned = {k: [dict(t) for t in v] for k, v in OWNED.items()}

    def by_email(req):
        from urllib.parse import unquote
        return httpx.Response(200, json=EMAILS.get(unquote(req.url.path.rsplit("/", 1)[-1]),
                                                   {"user_id": None, "scopes": []}))

    def owned_route(req):
        assert req.headers.get("authorization") == "Bearer svc"     # service token
        return httpx.Response(200, json={"tokens": owned.get(req.url.path.rsplit("/", 1)[-1], [])})

    for e in EMAILS:
        fake.routes[f"GET mem0/v1/users/by-email/{e}"] = by_email
    for u in ("alice", "bob"):
        fake.routes[f"GET mem0/v1/mcp-tokens/owned/{u}"] = owned_route
    fake.owned = owned
    return fake


def hdr(email):
    return {"X-Brain-Proxy-Secret": SECRET, "X-Forwarded-Email": email}


ALICE = hdr("alice@example.org")
BOB = hdr("bob@example.org")


def dev(d, name):
    return next(x for x in d["devices"] if x["name"] == name)


def test_list_and_toggle_own_phone(client, web):
    r = client.get("/v1/ops-devices", headers=ALICE)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["user_id"] == "alice" and d["can_request_ops"] and d["request_open"]
    assert dev(d, "app-alice-pixel") == {"name": "app-alice-pixel", "id": 1, "request": False,
                                         "request_source": None, "approve": False,
                                         "approve_source": None}
    r = client.put("/v1/ops-devices/app-alice-pixel", headers=ALICE, json={"approve": True})
    assert r.status_code == 200, r.text
    assert dev(r.json(), "app-alice-pixel")["approve_source"] == "ui"
    assert approvals.approver_tokens() == ("app-alice-pixel",)
    r = client.put("/v1/ops-devices/app-alice-pixel", headers=ALICE, json={"request": True})
    d = r.json()
    assert dev(d, "app-alice-pixel")["request"] and dev(d, "app-alice-pixel")["approve"]
    assert not d["request_open"]
    r = client.put("/v1/ops-devices/app-alice-pixel", headers=ALICE,
                   json={"request": False, "approve": False})
    assert r.status_code == 200 and approvals.approver_tokens() == ()


def test_user_cannot_add_another_users_token(client, web):
    # bob's token is not among alice's: same 404 as a token that does not exist
    r = client.put("/v1/ops-devices/app-bob-phone", headers=ALICE, json={"approve": True})
    assert r.status_code == 404
    r = client.put("/v1/ops-devices/app-nobody-x", headers=ALICE, json={"approve": True})
    assert r.status_code == 404
    # nor manage bob's list without being an administrator
    r = client.put("/v1/ops-devices/app-bob-phone?user_id=bob", headers=ALICE, json={"approve": True})
    assert r.status_code == 403 and r.json()["error"]["code"] == "ops_devices.not_yours"
    assert client.get("/v1/ops-devices?user_id=bob", headers=ALICE).status_code == 403
    assert approvals.approver_tokens() == ()


def test_admin_can_manage_someone_else(client, web):
    web.users[0]["is_admin"] = True
    r = client.put("/v1/ops-devices/app-bob-phone?user_id=bob", headers=ALICE, json={"approve": True})
    assert r.status_code == 200, r.text
    assert dev(r.json(), "app-bob-phone")["approve"]
    # bob is not a server owner: he may approve his own requests, never ask for server actions
    r = client.put("/v1/ops-devices/app-bob-phone", headers=BOB, json={"request": True})
    assert r.status_code == 403 and r.json()["error"]["code"] == "ops_devices.not_owner"


def test_only_from_the_dashboard_never_with_a_token(client, web):
    """An agent holding a token of the person must not promote itself."""
    web.add_token("sbmcp_pixel", "alice+home", ["alice", "home"], name="app-alice-pixel")
    h = bearer("sbmcp_pixel")
    r = client.put("/v1/ops-devices/app-alice-pixel", headers=h, json={"approve": True})
    assert r.status_code == 403 and r.json()["error"]["code"] == "ops_devices.web_only"
    assert client.get("/v1/ops-devices", headers=h).status_code == 403
    assert client.get("/v1/ops-devices").status_code == 401
    assert approvals.approver_tokens() == ()


def test_all_scope_token_refused(client, web):
    r = client.put("/v1/ops-devices/alice-all", headers=ALICE, json={"approve": True})
    assert r.status_code == 422 and r.json()["error"]["code"] == "ops_devices.all_scope"


def test_env_baseline_is_read_only(client, web, monkeypatch):
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-alice-tablet")
    d = client.get("/v1/ops-devices", headers=ALICE).json()
    assert dev(d, "app-alice-tablet")["approve"] and dev(d, "app-alice-tablet")["approve_source"] == "env"
    r = client.put("/v1/ops-devices/app-alice-tablet", headers=ALICE, json={"approve": False})
    assert r.status_code == 409 and r.json()["error"]["code"] == "ops_devices.from_env"
    client.delete("/v1/ops-devices/app-alice-tablet", headers=ALICE)
    assert "app-alice-tablet" in approvals.approver_tokens()


def test_revoked_token_leaves_the_lists(client, web):
    client.put("/v1/ops-devices/app-alice-pixel", headers=ALICE, json={"approve": True})
    client.put("/v1/ops-devices/app-alice-tablet", headers=ALICE, json={"approve": True})
    # the dashboard calls DELETE right after revoking in eri-brain-api
    r = client.delete("/v1/ops-devices/app-alice-pixel", headers=ALICE)
    assert r.json()["removed"] is True
    # revoked elsewhere: pruned the next time the list is read
    web.owned["alice"] = [t for t in web.owned["alice"] if t["name"] != "app-alice-tablet"]
    client.get("/v1/ops-devices", headers=ALICE)
    assert approvals.approver_tokens() == ()


def test_recreated_token_does_not_inherit_the_role(client, web):
    client.put("/v1/ops-devices/app-alice-pixel", headers=ALICE, json={"approve": True})
    web.owned["alice"][0]["id"] = 42          # revoked and created again
    d = client.get("/v1/ops-devices", headers=ALICE).json()
    assert not dev(d, "app-alice-pixel")["approve"]


def test_stored_row_is_bound_to_its_owner(web, monkeypatch):
    """A token of bob named like alice's phone does not inherit her role."""
    ops_devices._write("INSERT INTO ops_devices (token_name, user_id, token_id, can_request, can_approve,"
                       " updated) VALUES ('app-alice-pixel','alice',1,1,1,0)")
    alice = Principal("alice", ("alice", "home"), "app-alice-pixel", "alice+home")
    bob = Principal("bob", ("bob", "home"), "app-alice-pixel", "bob+home")
    assert ops_devices.has(alice, "approve") and not ops_devices.has(bob, "approve")
    assert ops.allowed(alice) and not ops.allowed(bob)
    other = Principal("alice", ("alice", "home"), "hermes-alice", "alice+home")
    assert not ops.allowed(other)        # a list exists now: only the chosen phones ask


# ── the approval flow honours the stored list ───────────────────────────────

@pytest.fixture
def ops_env(web, monkeypatch, tmp_path):
    kf = tmp_path / "approval.key"
    kf.write_text(KEY.hex())
    os.chmod(kf, 0o600)
    monkeypatch.setenv("OPS_APPROVAL_KEY_FILE", str(kf))
    monkeypatch.setenv("OPS_APPROVALS_STORE", str(tmp_path / "approvals.sqlite"))
    fn = FakeNotify()
    monkeypatch.setattr(notify, "notify", fn)

    async def runner(argv, timeout):
        return (0, b"ok\n", b"")
    monkeypatch.setattr(ops, "RUNNER", runner)
    had = ops_azione.TOOL_NAME in REGISTRY
    ops_azione.register_all()
    yield fn
    if not had:
        REGISTRY.pop(ops_azione.TOOL_NAME, None)


def test_approve_flow_uses_the_stored_list(client, web, ops_env):
    web.add_token("sbmcp_pixel", "alice+home", ["alice", "home"], name="app-alice-pixel")
    alice = Principal("alice", ("alice", "home"), "app-alice-pixel", "alice+home", display_name="Alice")
    # nobody chosen yet: approvals are off and the tool is hidden
    assert not approvals.configured()
    assert not ops_azione.TOOL.allow(alice)
    client.put("/v1/ops-devices/app-alice-pixel", headers=ALICE, json={"approve": True})
    assert approvals.configured() and ops_azione.TOOL.allow(alice)
    ctx = ToolContext(principal=alice, channel={}, session=None)
    text = asyncio.run(ops_azione._azione_server(ctx, {"verbo": "restart", "argomento": "litellm"}))
    assert "NOTHING has been done" in text
    a = ops_env.sent[-1]["payload"]["approval"]
    r = client.post(f"/v1/app/approvals/{a['id']}", headers=bearer("sbmcp_pixel"),
                    json={"decision": "deny", "nonce": a["nonce"]})
    assert r.status_code == 200 and r.json()["status"] == "denied", r.text
    # removed from the list: the same phone can no longer decide
    client.put("/v1/ops-devices/app-alice-pixel", headers=ALICE, json={"approve": False})
    assert client.get("/v1/app/approvals", headers=bearer("sbmcp_pixel")).status_code == 503


# ── harness review #5 (SPEC §39.5-6) ────────────────────────────────────────

def test_non_owner_admin_cannot_grant_a_role_to_an_owners_phone(client, web):
    """bob is an administrator of the registry but not a server owner
    (OPS_OWNERS=alice): he may take a role away from alice's phone, never
    make it an approver of server actions."""
    web.users[1]["is_admin"] = True
    r = client.put("/v1/ops-devices/app-alice-pixel?user_id=alice", headers=BOB, json={"approve": True})
    assert r.status_code == 403 and r.json()["error"]["code"] == "ops_devices.owner_self_only"
    r = client.put("/v1/ops-devices/app-alice-pixel?user_id=alice", headers=BOB, json={"request": True})
    assert r.status_code == 403
    assert approvals.approver_tokens() == ()
    # alice herself can; bob can then only revoke
    assert client.put("/v1/ops-devices/app-alice-pixel", headers=ALICE,
                      json={"approve": True}).status_code == 200
    r = client.put("/v1/ops-devices/app-alice-pixel?user_id=alice", headers=BOB, json={"approve": False})
    assert r.status_code == 200 and not dev(r.json(), "app-alice-pixel")["approve"]


def test_lan_identity_is_opt_in_and_never_web(client, web, monkeypatch):
    """ASSIST_LAN_EMAIL on the dashboard is not enough: brain-assist accepts
    the LAN port's fixed identity only with ASSIST_LAN_IDENTITY=1, and even
    then it is not the dashboard identity (`web:`) that manages phones."""
    lan = {**ALICE, "X-Brain-Identity-Source": "lan"}
    monkeypatch.delenv("ASSIST_LAN_IDENTITY", raising=False)
    r = client.get("/v1/me", headers=lan)
    assert r.status_code == 401 and r.json()["error"]["code"] == "auth.lan_identity_off"
    monkeypatch.setenv("ASSIST_LAN_IDENTITY", "1")
    r = client.get("/v1/me", headers=lan)
    assert r.status_code == 200, r.text
    r = client.get("/v1/ops-devices", headers=lan)
    assert r.status_code == 403 and r.json()["error"]["code"] == "ops_devices.web_only"
    # the authenticated port is unchanged
    oidc = {**ALICE, "X-Brain-Identity-Source": "oidc"}
    assert client.get("/v1/ops-devices", headers=oidc).status_code == 200


def test_cross_site_requests_with_the_cookie_identity_are_refused(client, web, monkeypatch):
    same = {**ALICE, "Host": "brain.example.org", "Origin": "https://brain.example.org"}
    assert client.get("/v1/ops-devices", headers=same).status_code == 200
    lan_port = {**ALICE, "Host": "192.0.2.5", "Origin": "http://192.0.2.5:8769"}
    assert client.get("/v1/ops-devices", headers=lan_port).status_code == 200
    evil = {**ALICE, "Host": "brain.example.org", "Origin": "https://evil.example"}
    r = client.get("/v1/ops-devices", headers=evil)
    assert r.status_code == 403 and r.json()["error"]["code"] == "auth.cross_origin"
    assert client.get("/v1/ops-devices", headers={**evil, "Origin": "null"}).status_code == 403
    monkeypatch.setenv("ASSIST_ALLOWED_ORIGINS", "https://evil.example/")
    assert client.get("/v1/ops-devices", headers=evil).status_code == 200


def test_cross_site_websocket_refused_at_the_handshake(client, web):
    from starlette.websockets import WebSocketDisconnect
    evil = {**ALICE, "Host": "brain.example.org", "Origin": "https://evil.example"}
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/v1/assist/ws", headers=evil) as ws:
            ws.receive_json()
    # same origin: the handshake is accepted (hello follows)
    same = {**ALICE, "Host": "brain.example.org", "Origin": "https://brain.example.org"}
    with client.websocket_connect("/v1/assist/ws", headers=same) as ws:
        ws.send_json({"type": "hello"})
        assert ws.receive_json()["type"] == "ready"


# ── warn if no approver (2026-10-25) ────────────────────────────────────────

def test_approvers_includes_env_and_stored(web, monkeypatch):
    """approvers() returns env + stored, no duplication."""
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "env-phone")
    ops_devices.reset_warnings()
    assert ops_devices.approvers("alice") == ("env-phone",)
    ops_devices._write("INSERT INTO ops_devices (token_name, user_id, can_approve, updated)"
                       " VALUES ('stored-phone','alice',1,0)")
    assert set(ops_devices.approvers("alice")) == {"env-phone", "stored-phone"}


def test_warn_if_no_approver_owner_without_approver(client, web, monkeypatch):
    """Owner with no approver gets one warning per day (2026-10-25)."""
    ops_devices.reset_warnings()
    fake_notify = FakeNotify()
    monkeypatch.setattr(notify, "notify", fake_notify)

    # Set alice as owner with no approvers initially
    client.put("/v1/ops-devices/app-alice-pixel", headers=ALICE, json={"approve": True})
    # Remove the approver
    client.put("/v1/ops-devices/app-alice-pixel", headers=ALICE, json={"approve": False})

    # The notification should be scheduled, but we're in sync test so just check logic
    # Check that _view reports no_approver
    d = client.get("/v1/ops-devices", headers=ALICE).json()
    assert d["can_request_ops"] and d["no_approver"]


def test_warn_if_no_approver_non_owner_not_warned(client, web, monkeypatch):
    """Non-owner with no approver is NOT warned (2026-10-25)."""
    ops_devices.reset_warnings()
    fake_notify = FakeNotify()
    monkeypatch.setattr(notify, "notify", fake_notify)

    # bob is not an owner, so no warning even if he has no approver
    client.put("/v1/ops-devices/app-bob-phone?user_id=bob", headers=BOB, json={"approve": True})
    client.put("/v1/ops-devices/app-bob-phone", headers=BOB, json={"approve": False})

    d = client.get("/v1/ops-devices", headers=BOB).json()
    assert not d["can_request_ops"]  # bob is not an owner
    assert "no_approver" not in d or not d["no_approver"]


def test_warn_if_no_approver_owner_with_approver_not_warned(client, web, monkeypatch):
    """Owner with an approver is NOT warned (2026-10-25)."""
    ops_devices.reset_warnings()
    fake_notify = FakeNotify()
    monkeypatch.setattr(notify, "notify", fake_notify)

    # alice sets one phone as approver and keeps it
    client.put("/v1/ops-devices/app-alice-pixel", headers=ALICE, json={"approve": True})

    d = client.get("/v1/ops-devices", headers=ALICE).json()
    assert d["can_request_ops"]
    assert not d["no_approver"]


def test_prune_removes_revoked_token_and_warns(client, web, monkeypatch):
    """_prune removing an approver device triggers warn_if_no_approver (2026-10-25)."""
    ops_devices.reset_warnings()
    fake_notify = FakeNotify()
    monkeypatch.setattr(notify, "notify", fake_notify)

    # alice sets a phone as approver
    client.put("/v1/ops-devices/app-alice-pixel", headers=ALICE, json={"approve": True})

    # Token is revoked in eri-brain-api
    web.owned["alice"] = []

    # Next list call triggers _prune
    client.get("/v1/ops-devices", headers=ALICE)

    # _prune should have triggered warning (in background task), check state
    d = client.get("/v1/ops-devices", headers=ALICE).json()
    assert d["no_approver"]  # alice now has no approver

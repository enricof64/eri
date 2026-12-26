# SPDX-License-Identifier: MPL-2.0
"""ERI Finance cards are approved on the phone app only; the finance routes refuse an unrestricted token.

Fictional users only: alice (owner, has an approver phone), bob (another person). No network."""
import asyncio
import json
import os

import pytest

from assist import approvals, notify, push, turns
from assist.auth import Principal
from conftest import bearer
from test_web_approvals import FakeConn, FakeNotify, web_principal, SECRET, KEY, proxy_headers  # noqa: F401

ALICE = Principal("alice", ("alice",), "app-alice", "alice", display_name="Alice")
ALICE_ALL = Principal("alice", ("alice", "bob"), "all-alice", "all", unrestricted=True)
KINDS = ("finance_write", "finance_source_switch", "finance_portfolio_switch")


def run(coro):
    return asyncio.run(coro)


async def _executor(row):
    return True, "Done: demo", json.dumps({"ok": True})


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
    push.reset()
    turns.reset()
    monkeypatch.setattr(notify, "notify", FakeNotify())
    for k in KINDS + ("demo",):
        approvals.register_executor(k, _executor)
    yield
    turns.reset()
    push.reset()


def _create(kind):
    res = run(approvals.create_custom(ALICE, {"client": "chat", "conversation_id": "c-1"}, "s-1", kind, "link", "x", "link a bank",
                                      {"n": 1}, "Link a bank", "Expires in 2 min.", "finance"))
    assert res["status"] == "created", res
    return res["row"]["id"]


@pytest.mark.parametrize("kind", KINDS)
def test_only_the_phone_app_can_approve_a_finance_card(env, kind):
    row = approvals.get(_create(kind))
    web = web_principal("alice")
    assert approvals.phone_only_kind(kind)
    assert approvals.viewer_can_approve(row, ALICE) is True
    assert approvals.viewer_can_approve(row, web) is False
    assert approvals.viewer_can_approve(row, ALICE_ALL) is False
    assert approvals.viewer_can_approve(row, Principal("alice", ("alice",), "web:alice", "alice", identity_source="lan")) is False


def test_other_kinds_keep_the_web_rule(env):
    row = approvals.get(_create("demo"))
    assert approvals.viewer_can_approve(row, web_principal("alice")) is True
    assert approvals.phone_only_kind("demo") is False and approvals.phone_only_kind("ops") is False


def test_the_web_card_says_approve_on_phone_and_has_no_nonce(env):
    row = approvals.get(_create("finance_write"))
    c = approvals.card(row, web_principal("alice"))
    assert c["can_approve"] is False and c["approve_on_phone"] is True
    assert "nonce" not in c and "fingerprint" not in c
    p = approvals.card(row, ALICE)
    assert p["can_approve"] is True and len(p["nonce"]) == 32 and "approve_on_phone" not in p


def test_a_web_chat_connection_gets_no_nonce_and_the_phone_does(env):
    phone = FakeConn(ALICE, "c-1")
    web = FakeConn(web_principal("alice"), "c-1")
    turns.add_conn(phone)
    turns.add_conn(web)
    _create("finance_write")
    w = [e for e in web.sent if e["type"] == "approval_request"][-1]["approval"]
    p = [e for e in phone.sent if e["type"] == "approval_request"][-1]["approval"]
    assert w["can_approve"] is False and "nonce" not in w
    assert p["can_approve"] is True and len(p["nonce"]) == 32
    turns.drop_conn(phone)
    turns.drop_conn(web)


def _decide(client, aid, nonce, headers):
    return client.post(f"/v1/app/approvals/{aid}", headers=headers, json={"decision": "approve", "nonce": nonce})


def test_the_web_login_cannot_approve_even_with_the_nonce(client, fake, env):
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "memberships": []}]
    fake.routes["GET mem0/v1/users/by-email/alice@example.org"] = lambda r: __import__("httpx").Response(
        200, json={"user_id": "alice", "scopes": ["alice"], "kind": "human"})
    fake.add_token("sbmcp_app", "alice", ["alice"], name="app-alice")
    aid = _create("finance_write")
    nonce = approvals.get(aid)["nonce"]
    r = _decide(client, aid, nonce, proxy_headers("alice@example.org", "oidc"))
    assert r.status_code == 403 and r.json()["error"]["code"] == "approvals.phone_only"
    assert approvals.get(aid)["status"] == "pending"
    # the same login does not get the nonce from the list or the single read either
    h = proxy_headers("alice@example.org", "oidc")
    lst = client.get("/v1/app/approvals?status=pending", headers=h).json()["results"]
    assert lst and all("nonce" not in x for x in lst) and lst[0]["approve_on_phone"] is True
    assert "nonce" not in client.get(f"/v1/app/approvals/{aid}", headers=h).json()
    # the phone app's token does
    r = _decide(client, aid, nonce, bearer("sbmcp_app"))
    assert r.status_code == 200, r.text


# ── the finance routes refuse an unrestricted token ─────────────────────────

def test_finance_routes_refuse_an_unrestricted_token(client, fake, monkeypatch):
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_WRITES_ENABLED", "1")
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human"}]
    fake.add_token("sbmcp_all", "all", ["all"], name="any-agent")
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    h = bearer("sbmcp_all")
    for method, path in (("GET", "/v1/finance/view/net-worth"), ("GET", "/v1/finance/view/status"),
                         ("POST", "/v1/finance/view/sync"), ("POST", "/v1/finance/view/connections/remove"),
                         ("GET", "/v1/finance/source"), ("POST", "/v1/finance/source"),
                         ("POST", "/v1/finance/portfolio/source")):
        r = client.request(method, path, headers=h, json={} if method == "POST" else None)
        assert r.status_code == 403 and r.json()["error"]["code"] == "finance.token_unrestricted", (path, r.status_code)
    r = client.get("/v1/finance/view/status", headers=bearer("sbmcp_alice"))
    assert r.status_code == 200          # the person's own token is not refused by the guard

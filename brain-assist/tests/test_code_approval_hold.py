# SPDX-License-Identifier: MPL-2.0
"""A Code approval asked from the computer shows there first (19/12).

Before: a Full-auto session started from the web (or the desktop app, the same web login) asked its approval
inside `POST /v1/code/sessions`, before any screen of that session existed: no viewer, so the push went to the
phone at once and the computer only said «approve on the phone». Now the request waits a little for the
screen that asked (`CODE_APPROVAL_HOLD_S`); nobody shows it → one push, as for a viewer who leaves."""
import asyncio
import json
import time

import httpx
import pytest

from assist import approvals
from assist.auth import Principal
from assist.code import service as svc
from test_code import APP, code_env  # noqa: F401 (fixture)

SECRET = "s" * 40
WEB = {"X-Brain-Proxy-Secret": SECRET, "X-Forwarded-Email": "erin@example.org", "X-Brain-Identity-Source": "oidc"}


@pytest.fixture
def web_env(code_env, fake, monkeypatch):  # noqa: F811
    for k, v in {"ASSIST_PROXY_SECRET": SECRET, "ASSIST_LAN_IDENTITY": "1", "OPS_OWNERS": "erin",
                 "CODE_APPROVAL_HOLD_S": "30"}.items():
        monkeypatch.setenv(k, v)

    def by_email(req):
        return httpx.Response(200, json={"user_id": "erin", "scopes": ["erin", "family"]})
    fake.routes["GET mem0/v1/users/by-email/erin@example.org"] = by_email

    def mode(req):
        return httpx.Response(200, json={"code_mode": "semi_auto", "changed": True})
    orig = code_env["runner"].handle

    def handle(req):
        r = orig(req)
        if req.method == "POST" and req.url.path == "/sessions":
            fake.routes[f"POST runner/sessions/{json.loads(req.content)['id']}/mode"] = mode
        return r
    fake.routes["POST runner/sessions"] = handle
    yield code_env
    svc.VIEWERS.clear()


def _full_auto(client, headers):
    r = client.post("/v1/code/sessions", headers=headers,
                    json={"mode": "worktree", "path": "second-brain", "task": "x", "code_mode": "full_auto",
                          "auto_confirmed": True})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["full_auto"]["status"] == "approval_pending", d
    return d["id"], d["full_auto"]["approval_id"]


def _pushes(env):
    return [n for n in env["notify"].sent if n["payload"].get("type") == "approval"]


def test_full_auto_from_the_computer_is_not_pushed_at_once(client, web_env):
    sid, aid = _full_auto(client, WEB)
    assert _pushes(web_env) == []
    row = approvals.get(aid)
    assert row["inline"] == 1 and not row["pushed"]
    # the computer reads the card with the nonce (it can approve): the conversation's pending cards
    cid = svc.row(sid)["conversation_id"]
    cards = client.get(f"/v1/history/conversations/{cid}/approvals", headers=WEB).json()["results"]
    card = next(c for c in cards if c["id"] == aid)
    assert card["can_approve"] is True and card["nonce"]


def test_the_screen_that_asked_shows_it_no_push_at_all(client, web_env):
    sid, aid = _full_auto(client, WEB)
    p = Principal("erin", ("erin", "family"), "web:erin", "erin", identity_source="oidc")
    svc.add_viewer(sid, p)                         # the session opened on the computer (SSE view=1)
    asyncio.run(approvals.sweep(time.time() + 60))  # past the hold, inside the computer's time
    assert _pushes(web_env) == []


def test_nobody_shows_it_one_push_after_the_hold(client, web_env):
    sid, aid = _full_auto(client, WEB)
    asyncio.run(approvals.sweep(time.time() + 5))  # still inside the hold
    assert _pushes(web_env) == []
    asyncio.run(approvals.sweep(time.time() + 60))
    asyncio.run(approvals.sweep(time.time() + 61))
    sent = _pushes(web_env)
    assert len(sent) == 1 and sent[0]["source"] == "approval_deferred"
    assert approvals.get(aid)["pushed"] == 1


def test_from_the_phone_or_without_a_real_login_the_push_goes_out_as_before(client, web_env):
    _full_auto(client, APP)                        # the phone app: its own notification, at once
    assert len(_pushes(web_env)) == 1


def test_hold_off(client, web_env, monkeypatch):
    monkeypatch.setenv("CODE_APPROVAL_HOLD_S", "0")
    _full_auto(client, WEB)
    assert len(_pushes(web_env)) == 1


def _tool_approval(env, sid):
    rid = "f" * 32
    env["runner"].allow_approval(sid, rid)
    asyncio.run(svc.handle(sid, {"seq": 7, "type": "approval_pending", "request_id": rid, "reason": "package install",
                                 "tool": "bash", "args": "pip install requests"}))
    return json.loads(svc.row(sid)["approvals"])[rid]


def test_a_tab_left_open_on_the_computer_still_reaches_the_phone(client, web_env):
    """The PC shows the session (visible tab, view=1) but nobody is there: after the fallback, one push."""
    d = client.post("/v1/code/sessions", headers=WEB, json={"mode": "worktree", "path": "second-brain", "task": "x"}).json()
    sid = d["id"]
    svc.add_viewer(sid, Principal("erin", ("erin", "family"), "web:erin", "erin", identity_source="oidc"))
    aid = _tool_approval(web_env, sid)
    assert _pushes(web_env) == [] and approvals.get(aid)["inline"] == 1
    asyncio.run(approvals.sweep(time.time() + 30))
    assert _pushes(web_env) == []
    # a tool call's request lives 2 minutes: the computer gets half of it, then the phone
    asyncio.run(approvals.sweep(time.time() + 70))
    asyncio.run(approvals.sweep(time.time() + 71))
    sent = _pushes(web_env)
    assert len(sent) == 1 and sent[0]["source"] == "approval_deferred"
    assert approvals.get(aid)["pushed"] == 1


def test_the_phone_app_showing_it_is_never_pushed(client, web_env):
    d = client.post("/v1/code/sessions", headers=APP, json={"mode": "worktree", "path": "second-brain", "task": "x"}).json()
    sid = d["id"]
    svc.add_viewer(sid, Principal("erin", ("erin", "family"), "app-erin", "erin+family"))
    _tool_approval(web_env, sid)
    asyncio.run(approvals.sweep(time.time() + 600))
    assert _pushes(web_env) == []

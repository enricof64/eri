# SPDX-License-Identifier: AGPL-3.0-only
"""Host access approval for ERI Code sessions (SPEC §27: host-access).

Enable/disable server access per session with phone approval.
"""
import asyncio
import json

import httpx
import pytest

from assist import approvals
from assist.code import service as svc

from conftest import bearer
from test_code import APP, _create, code_env  # noqa: F401  (fixture)


def _wait(check, timeout=2):
    """Wait for a condition with a timeout."""
    import time
    end = time.time() + timeout
    while time.time() < end:
        if check():
            return True
        time.sleep(0.01)
    return False


def test_host_access_enable_creates_approval(client, code_env, monkeypatch):  # noqa: F811
    """Enabling host access creates a phone approval after dry run."""
    d = _create(client).json()
    sid = d["id"]

    # Track host-access calls
    calls = []

    def handle_host_access(req: httpx.Request):
        body = json.loads(req.content or "{}")
        calls.append({"method": req.method, "path": req.url.path, "body": body})
        return httpx.Response(200, json={
            "host_access": {"state": "off", "by": body.get("by")}
        })

    code_env["runner"].route("POST", f"/sessions/{sid}/host-access")
    monkeypatch.setitem(code_env["runner"].fake.routes, f"POST runner/sessions/{sid}/host-access", handle_host_access)

    r = client.post(f"/v1/code/sessions/{sid}/host-access",
                   json={"enable": True, "reason": "need to read config"},
                   headers=APP).json()

    assert r["status"] == "approval_pending"
    assert "approval_id" in r

    # Verify dry run was called first
    assert len(calls) == 1
    assert calls[0]["body"].get("dry_run") is True
    assert calls[0]["body"].get("enable") is True

    # Verify approval was created
    a = approvals.get(r["approval_id"])
    assert a is not None
    assert json.loads(a["payload"])["action"] == "host_access"
    # the Code screen shows its card from this answer and decides it by the key `host_access`
    assert json.loads(svc.row(sid)["approvals"])["host_access"] == r["approval_id"]
    assert client.post(f"/v1/code/sessions/{sid}/approvals/host_access", headers=APP,
                       json={"decision": "deny", "nonce": "0" * 32}).status_code != 404


def test_host_access_revoke_no_approval(client, code_env, monkeypatch):  # noqa: F811
    """Revoking host access (enable=False) needs no approval."""
    d = _create(client).json()
    sid = d["id"]

    calls = []

    def handle_host_access(req: httpx.Request):
        body = json.loads(req.content or "{}")
        calls.append({"method": req.method, "path": req.url.path, "body": body})
        return httpx.Response(200, json={
            "host_access": {"state": "off", "by": body.get("by")}
        })

    code_env["runner"].route("POST", f"/sessions/{sid}/host-access")
    monkeypatch.setitem(code_env["runner"].fake.routes, f"POST runner/sessions/{sid}/host-access", handle_host_access)

    r = client.post(f"/v1/code/sessions/{sid}/host-access",
                   json={"enable": False},
                   headers=APP).json()

    # Should go directly to runner without approval
    assert "approval_id" not in r
    assert "host_access" in r

    # Verify runner was called with enable=False
    assert len(calls) == 1
    assert calls[0]["body"].get("enable") is False


def test_host_access_forbidden_status_403(client, code_env, monkeypatch):  # noqa: F811
    """When runner returns 403 host.forbidden, client gets 403 code.host_forbidden."""
    d = _create(client).json()
    sid = d["id"]

    def handle_host_access(req: httpx.Request):
        return httpx.Response(403, json={
            "error": {"code": "host.forbidden", "message": "server owner only in work spaces"}
        })

    code_env["runner"].route("POST", f"/sessions/{sid}/host-access")
    monkeypatch.setitem(code_env["runner"].fake.routes, f"POST runner/sessions/{sid}/host-access", handle_host_access)

    r = client.post(f"/v1/code/sessions/{sid}/host-access",
                   json={"enable": True, "reason": "need to write"},
                   headers=APP)

    assert r.status_code == 403
    assert r.json()["error"]["code"] == "code.host_forbidden"


def test_host_access_already_on_no_approval(client, code_env, monkeypatch):  # noqa: F811
    """If host access is already on, no approval is needed."""
    d = _create(client).json()
    sid = d["id"]

    calls = []

    def handle_host_access(req: httpx.Request):
        body = json.loads(req.content or "{}")
        calls.append({"method": req.method, "path": req.url.path, "body": body})
        return httpx.Response(200, json={
            "host_access": {"state": "on"}  # Already on!
        })

    code_env["runner"].route("POST", f"/sessions/{sid}/host-access")
    monkeypatch.setitem(code_env["runner"].fake.routes, f"POST runner/sessions/{sid}/host-access", handle_host_access)

    r = client.post(f"/v1/code/sessions/{sid}/host-access",
                   json={"enable": True, "reason": "need to read config"},
                   headers=APP).json()

    assert r["status"] == "already_on"
    assert "approval_id" not in r
    assert r.get("host_access", {}).get("state") == "on"


def test_host_access_execute_approved(client, code_env, monkeypatch):  # noqa: F811
    """When approved on the phone, execute_approved sends enable=True to runner."""
    d = _create(client).json()
    sid = d["id"]

    calls = []

    def handle_host_access(req: httpx.Request):
        body = json.loads(req.content or "{}")
        calls.append({"method": req.method, "path": req.url.path, "body": body})
        # Dry run returns state "off"
        if body.get("dry_run"):
            return httpx.Response(200, json={"host_access": {"state": "off"}})
        # Real call enables it
        return httpx.Response(200, json={"host_access": {"state": "on"}})

    code_env["runner"].route("POST", f"/sessions/{sid}/host-access")
    monkeypatch.setitem(code_env["runner"].fake.routes, f"POST runner/sessions/{sid}/host-access", handle_host_access)

    # Create approval through request_host_access
    r = asyncio.run(svc.request_host_access(
        svc.principal_of(svc.row(sid)),
        svc.row(sid),
        "need to read config"
    ))

    assert r["status"] == "approval_pending"
    aid = r["approval_id"]

    # Get the approval and execute it
    a = approvals.get(aid)
    ok, msg, detail = asyncio.run(svc.execute_approved(a))

    assert ok
    assert msg == svc.t("host_access_on")

    # Verify final call had enable=True with approval_id
    final_call = [c for c in calls if "/host-access" in c["path"]][-1]
    assert final_call["body"].get("enable") is True
    assert final_call["body"].get("approval_id") is not None


def test_host_access_closed_session_409(client, code_env):  # noqa: F811
    """Host access on closed sessions returns 409."""
    d = _create(client).json()
    sid = d["id"]
    svc.update(sid, status="finished")

    r = client.post(f"/v1/code/sessions/{sid}/host-access",
                   json={"enable": True, "reason": "test"},
                   headers=APP)

    assert r.status_code == 409
    assert r.json()["error"]["code"] == "code.state"


def test_host_access_wrong_owner_403(client, code_env):  # noqa: F811
    """Only the session owner can change host access (gets 403 code.forbidden or code.client_forbidden)."""
    d = _create(client).json()
    sid = d["id"]

    r = client.post(f"/v1/code/sessions/{sid}/host-access",
                   json={"enable": True, "reason": "test"},
                   headers=bearer("sbmcp_cleo"))

    # require_code checks if the person is allowed to use Code; cleo is not in CODE_OWNERS
    assert r.status_code == 403


def test_host_access_in_session_approvals(client, code_env, monkeypatch):  # noqa: F811
    """host_access approvals survive run end (in SESSION_APPROVALS)."""
    d = _create(client).json()
    sid = d["id"]

    calls = []

    def handle_host_access(req: httpx.Request):
        body = json.loads(req.content or "{}")
        calls.append({"method": req.method, "path": req.url.path, "body": body})
        return httpx.Response(200, json={
            "host_access": {"state": "off"}
        })

    code_env["runner"].route("POST", f"/sessions/{sid}/host-access")
    monkeypatch.setitem(code_env["runner"].fake.routes, f"POST runner/sessions/{sid}/host-access", handle_host_access)

    # Create a host_access approval
    r = asyncio.run(svc.request_host_access(
        svc.principal_of(svc.row(sid)),
        svc.row(sid),
        "test"
    ))
    aid = r["approval_id"]

    # Verify it's in the session's approvals
    got = client.get(f"/v1/code/sessions/{sid}", headers=APP).json()
    assert got["approvals"].get("host_access") == aid

    # Simulate a run ending
    cancelled = []
    monkeypatch.setattr(svc.approvals, "cancel", lambda aid_, reason: cancelled.append(aid_) or True)

    asyncio.run(svc.handle(sid, {"seq": 1, "type": "done", "status": "ok", "text": "done"}))

    # host_access approval should not be cancelled
    assert aid not in cancelled


def test_host_access_reason_in_approval(client, code_env, monkeypatch):  # noqa: F811
    """The reason provided is included in the approval payload."""
    d = _create(client).json()
    sid = d["id"]

    calls = []

    def handle_host_access(req: httpx.Request):
        body = json.loads(req.content or "{}")
        calls.append({"method": req.method, "path": req.url.path, "body": body})
        return httpx.Response(200, json={
            "host_access": {"state": "off"}
        })

    code_env["runner"].route("POST", f"/sessions/{sid}/host-access")
    monkeypatch.setitem(code_env["runner"].fake.routes, f"POST runner/sessions/{sid}/host-access", handle_host_access)

    r = client.post(f"/v1/code/sessions/{sid}/host-access",
                   json={"enable": True, "reason": "need to read /etc/config"},
                   headers=APP).json()

    a = approvals.get(r["approval_id"])
    payload = json.loads(a["payload"])

    assert payload["reason"] == "need to read /etc/config"
    assert payload["session_id"] == sid
    assert payload["action"] == "host_access"

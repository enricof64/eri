# SPDX-License-Identifier: AGPL-3.0-only
"""ERI Code session modes in brain-assist (SPEC §25.16) with a fake code-runner:
creation rules (Auto confirmation, git workspace), the plan/review/mode
endpoints, plan-aware history and notifications, the Auto cap push."""
import asyncio
import json

import httpx
import pytest

from assist import steps
from assist.code import service as svc
from assist.history import service as history

from conftest import bearer
from test_code import APP, _create, code_env  # noqa: F401 - fixture

PLAN = {"state": "proposed", "change": "add-clamp", "revision": 0, "done": 0, "total": 3, "tasks": []}


def _messages(cid):
    return history.store().execute("SELECT role, content, meta FROM messages WHERE conversation_id=? "
                                   "ORDER BY seq", (cid,))


def test_create_modes_rules(client, code_env):  # noqa: F811
    # Test legacy session_mode with auto
    r = _create(client, session_mode="auto")
    assert r.status_code == 422 and r.json()["error"]["code"] == "code.auto_confirm"
    r = _create(client, session_mode="plan", mode="direct")
    assert r.status_code == 422 and r.json()["error"]["code"] == "code.mode_workspace"
    assert _create(client, session_mode="yolo").status_code == 422
    r = _create(client, session_mode="auto", auto_confirmed=True)
    assert r.status_code == 200, r.text
    body = code_env["runner"].calls[-1][2]
    assert body["code_mode"] == "semi_auto" and body["plan_tasks"] is False and body["openspec_init"] is False
    assert r.json()["code_mode"] == "semi_auto"

    # Test code_mode plan with tasks
    r = _create(client, code_mode="plan", plan_tasks=True)
    assert r.status_code == 200, r.text
    body = code_env["runner"].calls[-1][2]
    assert body["code_mode"] == "plan" and body["plan_tasks"] is True
    assert r.json()["code_mode"] == "plan"

    # Test code_mode="plan" on direct is allowed (runner makes it read-only)
    r = _create(client, code_mode="plan", mode="direct")
    assert r.status_code == 200, r.text
    body = code_env["runner"].calls[-1][2]
    assert body["code_mode"] == "plan"

    # classic stays the default
    _create(client)
    assert code_env["runner"].calls[-1][2]["code_mode"] == "classic"


def test_runner_mode_errors_are_mapped(client, code_env, fake):  # noqa: F811
    def refuse(req):
        return httpx.Response(422, json={"error": {"code": "openspec.consent", "message": "no openspec/"}})

    fake.routes["POST runner/sessions"] = refuse
    r = _create(client, code_mode="plan")
    assert r.status_code == 422 and r.json()["error"]["code"] == "code.openspec_consent"


def test_plan_review_and_mode_endpoints(client, code_env, fake):  # noqa: F811
    d = _create(client, code_mode="plan", openspec_init=True).json()
    sid = d["id"]
    run = code_env["runner"]
    seen = []

    def plan(req):
        seen.append((req.method, req.url.path, json.loads(req.content) if req.content else None))
        if req.url.path.endswith("/plan"):
            return httpx.Response(200, json={"plan": PLAN, "docs": {"proposal": "## Why\nx", "design": None,
                                                                   "tasks": "- [ ] 1.1 x", "specs": []}})
        if req.url.path.endswith("/review"):
            body = json.loads(req.content)
            if body["action"] == "approve":
                return httpx.Response(200, json={"plan": {**PLAN, "state": "approved"}, "started": True})
            return httpx.Response(409, json={"error": {"code": "plan.state", "message": "not proposed"}})
        return httpx.Response(200, json={"code_mode": "plan", "from": "classic", "changed": True})

    for suffix in ("/plan", "/plan/review", "/mode"):
        fake.routes[f"{'GET' if suffix == '/plan' else 'POST'} runner/sessions/{sid}{suffix}"] = plan
    g = client.get(f"/v1/code/sessions/{sid}/plan", headers=APP).json()
    assert g["docs"]["proposal"].startswith("## Why") and g["plan"]["state"] == "proposed"
    r = client.post(f"/v1/code/sessions/{sid}/plan/review", headers=APP, json={"action": "approve"})
    assert r.status_code == 200 and r.json()["started"] is True
    assert svc.row(sid)["status"] == "running"
    r = client.post(f"/v1/code/sessions/{sid}/plan/review", headers=APP, json={"action": "reject"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "code.plan_state"
    assert client.post(f"/v1/code/sessions/{sid}/plan/review", headers=APP,
                       json={"action": "maybe"}).status_code == 422
    r = client.post(f"/v1/code/sessions/{sid}/mode", headers=APP, json={"code_mode": "plan"})
    assert r.status_code == 200 and svc.row(sid)["code_mode"] == "plan"
    msgs = _messages(d["conversation_id"])
    assert any(m["content"] == "Plan approved" for m in msgs)
    # only the owner
    assert client.get(f"/v1/code/sessions/{sid}/plan", headers=bearer("sbmcp_cleo")).status_code == 403
    assert run.calls  # the fake runner saw the creation


def test_plan_ready_goes_to_history_and_phone(client, code_env):  # noqa: F811
    d = _create(client, code_mode="plan", openspec_init=True).json()
    sid = d["id"]
    asyncio.run(svc.handle(sid, {"seq": 1, "type": "plan", "plan": PLAN}))
    assert svc.row(sid)["plan_state"] == "proposed"
    asyncio.run(svc.handle(sid, {"seq": 2, "type": "done", "status": "ok", "text": "Plan: 3 tasks.",
                                 "plan": PLAN}))
    n = code_env["notify"].sent[-1]["payload"]
    assert "plan ready" in n["title"].lower() and "add-clamp" in n["body"] and "3" in n["body"]
    msgs = _messages(d["conversation_id"])
    assert "add-clamp" in msgs[-2]["content"]
    meta = msgs[-1]["meta"] if isinstance(msgs[-1]["meta"], dict) else json.loads(msgs[-1]["meta"])
    assert meta["code"]["plan"]["state"] == "proposed"


@pytest.mark.parametrize("state,words", [("blocked", "task 1.2"), ("archived", "completed"),
                                         ("failed", "verifica")])
def test_plan_end_notifications(client, code_env, state, words):  # noqa: F811
    d = _create(client, code_mode="plan", plan_tasks=True, openspec_init=True).json()
    plan = {**PLAN, "state": state, "done": 1, "error": {"task": "1.2", "message": "BLOCKED: no key"}
            if state != "archived" else None}
    asyncio.run(svc.handle(d["id"], {"seq": 1, "type": "done", "status": "ok", "text": "x", "plan": plan}))
    n = code_env["notify"].sent[-1]["payload"]
    assert words in n["title"].lower() and "1/3" in n["body"]
    if state != "archived":
        assert "no key" in n["body"]


def test_auto_cap_is_pushed_even_when_attached(client, code_env):  # noqa: F811
    d = _create(client, code_mode="semi_auto", auto_confirmed=True).json()
    svc.ATTACHED[d["id"]] = 1
    try:
        asyncio.run(svc.handle(d["id"], {"seq": 1, "type": "done", "status": "cap", "text": "",
                                         "error_code": "auto.cap_calls",
                                         "error": "Auto mode: 200 LLM calls used up"}))
        n = code_env["notify"].sent[-1]["payload"]
        assert "cap" in n["title"].lower() and "200 LLM calls" in n["body"]
    finally:
        svc.ATTACHED.clear()


def test_steps_keep_task_and_auto_kinds():
    out = steps.sanitize([{"id": "task-1.1", "kind": "task", "name": "1.1", "text": "Add clamp", "status": "ok"},
                          {"id": "auto-1", "kind": "auto_approved", "name": "bash", "args": "pip install x",
                           "text": "package install", "status": "ok"}, {"kind": "weird"}])
    assert [s["kind"] for s in out] == ["task", "auto_approved"]


def test_permission_mode_create_and_switch(client, code_env, fake):  # noqa: F811
    """Legacy permission modes are mapped to code_mode; the switch goes to the
    runner's /mode endpoint with code_mode and the chat timeline gets
    «Modalità: …»."""
    r = _create(client, permission_mode="auto")
    assert r.status_code == 422 and r.json()["error"]["code"] == "code.auto_confirm"
    # permission_mode="plan" → code_mode="plan"
    r = _create(client, permission_mode="plan")
    assert r.status_code == 200 and code_env["runner"].calls[-1][2]["code_mode"] == "plan"
    _create(client)
    assert "permission_mode" not in code_env["runner"].calls[-1][2]
    # session_mode="auto" + auto_confirmed → code_mode="semi_auto"
    d = _create(client, session_mode="auto", auto_confirmed=True).json()
    sid = d["id"]
    seen = []

    def mode(req):
        body = json.loads(req.content)
        seen.append(body)
        if body["code_mode"] == "full_auto":
            return httpx.Response(409, json={"error": {"code": "mode.full_auto", "message": "not available"}})
        if body["code_mode"] == "semi_auto" and not body.get("confirmed"):
            return httpx.Response(422, json={"error": {"code": "mode.confirm", "message": "confirm"}})
        return httpx.Response(200, json={"code_mode": body["code_mode"], "from": "semi_auto",
                                         "changed": True, "code_modes": ["classic", "plan", "semi_auto"]})

    fake.routes[f"POST runner/sessions/{sid}/mode"] = mode
    # legacy permission_mode="plan" → code_mode="plan"
    r = client.post(f"/v1/code/sessions/{sid}/mode", headers=APP, json={"permission_mode": "plan"})
    assert r.status_code == 200 and r.json()["code_mode"] == "plan"
    assert seen[-1]["code_mode"] == "plan" and seen[-1].get("confirmed") is False
    msgs = _messages(d["conversation_id"])
    assert msgs[-1]["content"] == "Mode: Plan" and msgs[-1]["role"] == "user"
    # legacy permission_mode="auto" → code_mode="semi_auto" (needs confirmation)
    r = client.post(f"/v1/code/sessions/{sid}/mode", headers=APP, json={"permission_mode": "auto"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "code.mode_confirm"
    r = client.post(f"/v1/code/sessions/{sid}/mode", headers=APP,
                    json={"permission_mode": "auto", "confirmed": True})
    assert r.status_code == 200 and seen[-1].get("confirmed") is True
    assert _messages(d["conversation_id"])[-1]["content"] == "Mode: Semi-auto"
    # legacy permission_mode="bypass" → code_mode="full_auto" (not available)
    r = client.post(f"/v1/code/sessions/{sid}/mode", headers=APP, json={"permission_mode": "bypass",
                                                                         "confirmed": True})
    assert r.status_code == 409 and r.json()["error"]["code"] == "code.mode_full_auto"
    # one field at a time
    r = client.post(f"/v1/code/sessions/{sid}/mode", headers=APP,
                    json={"permission_mode": "plan", "session_mode": "plan"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "code.mode_field"
    assert client.post(f"/v1/code/sessions/{sid}/mode", headers=APP, json={}).status_code == 422
    assert client.post(f"/v1/code/sessions/{sid}/mode", headers=APP,
                       json={"permission_mode": "yolo"}).status_code == 422
    # someone else's token: refused before the runner is called
    n = len(seen)
    r = client.post(f"/v1/code/sessions/{sid}/mode", headers=bearer("sbmcp_cleo"), json={"permission_mode": "ask"})
    assert r.status_code == 403 and len(seen) == n

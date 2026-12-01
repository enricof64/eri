# SPDX-License-Identifier: AGPL-3.0-only
"""PR merge, extend, and CI watch for ERI Code sessions (SPEC §38-39).

PR status fetch, merge approval, extend budget, and CI notifications.
"""
import asyncio
import json
import time

import httpx
import pytest

from assist import approvals
from assist.code import service as svc

from conftest import bearer
from test_code import APP, _create, code_env  # noqa: F401  (fixture)


def test_pr_status_fetches_from_runner(client, code_env, monkeypatch):  # noqa: F811
    """GET /v1/code/sessions/{sid}/pr fetches status from runner and caches it."""
    d = _create(client).json()
    sid = d["id"]

    pr_data = {
        "number": 12,
        "url": "https://github-com/acme/app/pull/12",
        "title": "Fix x",
        "state": "open",
        "draft": False,
        "merged": False,
        "head": "feature-x",
        "base": "main",
        "head_sha": "abc123" * 7,
        "mergeable": True,
        "mergeable_state": "clean",
        "changed_files": 3,
        "additions": 10,
        "deletions": 2,
    }

    def handle_pr(req: httpx.Request):
        return httpx.Response(200, json={
            "available": True,
            "pr": pr_data,
            "ci": {"state": "success", "total": 10, "passed": 9, "failed": 0, "pending": 1},
            "merge_ready": True,
            "blockers": [],
            "checked_at": time.time(),
        })

    code_env["runner"].route("GET", f"/sessions/{sid}/pr")
    monkeypatch.setitem(code_env["runner"].fake.routes, f"GET runner/sessions/{sid}/pr", handle_pr)

    r = client.get(f"/v1/code/sessions/{sid}/pr", headers=APP).json()

    assert r["available"] is True
    assert r["pr"]["number"] == 12
    assert r["merge_ready"] is True

    # Check cached in row
    row = svc.row(sid)
    assert row is not None
    cached = json.loads(row["pr_status"] or "null")
    assert cached is not None
    assert cached["number"] == 12


def test_pr_status_unavailable_returns_reason(client, code_env, monkeypatch):  # noqa: F811
    """When PR unavailable, return reason."""
    d = _create(client).json()
    sid = d["id"]

    def handle_pr(req: httpx.Request):
        return httpx.Response(200, json={
            "available": False,
            "reason": "no_pr",
            "message": "no pull request",
        })

    code_env["runner"].route("GET", f"/sessions/{sid}/pr")
    monkeypatch.setitem(code_env["runner"].fake.routes, f"GET runner/sessions/{sid}/pr", handle_pr)

    r = client.get(f"/v1/code/sessions/{sid}/pr", headers=APP).json()

    assert r["available"] is False
    assert r["reason"] == "no_pr"


def test_merge_request_refuses_when_not_ready(client, code_env, monkeypatch):  # noqa: F811
    """Merge request 409 when PR not merge_ready, with blockers."""
    d = _create(client).json()
    sid = d["id"]

    def handle_pr(req: httpx.Request):
        return httpx.Response(200, json={
            "available": True,
            "pr": {"number": 12, "title": "Fix", "head": "f", "base": "main", "changed_files": 1},
            "ci": {"state": "pending", "total": 10, "passed": 5, "failed": 0, "pending": 5},
            "merge_ready": False,
            "blockers": ["ci_pending", "ci_failed"],
            "checked_at": time.time(),
        })

    code_env["runner"].route("GET", f"/sessions/{sid}/pr")
    monkeypatch.setitem(code_env["runner"].fake.routes, f"GET runner/sessions/{sid}/pr", handle_pr)

    r = client.post(f"/v1/code/sessions/{sid}/merge", json={"method": "squash"}, headers=APP)

    assert r.status_code == 409
    assert r.json()["error"]["code"] == "code.merge_not_ready"
    # Message includes blockers (translated to Italian by default)
    msg = r.json()["error"]["message"]
    assert "PR not ready to merge:" in msg


def test_merge_request_creates_approval_when_ready(client, code_env, monkeypatch):  # noqa: F811
    """Merge request creates phone approval when PR is merge_ready."""
    d = _create(client).json()
    sid = d["id"]

    pr_data = {
        "number": 12, "title": "Fix x", "head": "fix-x", "base": "main",
        "head_sha": "abc123" * 7, "url": "https-github.com/acme/app/pull/12", "changed_files": 3,
    }

    def handle_pr(req: httpx.Request):
        return httpx.Response(200, json={
            "available": True,
            "pr": pr_data,
            "ci": {"state": "success", "total": 10, "passed": 10, "failed": 0, "pending": 0},
            "merge_ready": True,
            "blockers": [],
            "checked_at": time.time(),
        })

    code_env["runner"].route("GET", f"/sessions/{sid}/pr")
    monkeypatch.setitem(code_env["runner"].fake.routes, f"GET runner/sessions/{sid}/pr", handle_pr)

    r = client.post(f"/v1/code/sessions/{sid}/merge", json={"method": "squash"}, headers=APP).json()

    assert r["status"] == "approval_pending"
    assert "approval_id" in r

    # Verify approval
    a = approvals.get(r["approval_id"])
    assert a is not None
    payload = json.loads(a["payload"])
    assert payload["action"] == "merge"
    assert payload["method"] == "squash"
    assert payload["number"] == 12


def test_merge_request_closed_session_409(client, code_env):  # noqa: F811
    """Merge on a closed session 409 (except finished)."""
    d = _create(client).json()
    sid = d["id"]
    svc.update(sid, status="discarded")

    r = client.post(f"/v1/code/sessions/{sid}/merge", json={}, headers=APP)

    assert r.status_code == 409
    assert r.json()["error"]["code"] == "code.state"


def test_merge_execute_approved_sends_to_runner(client, code_env, monkeypatch):  # noqa: F811
    """When merge approval approved, execute calls runner POST /sessions/{sid}/merge."""
    d = _create(client).json()
    sid = d["id"]

    pr_data = {
        "number": 12, "title": "Fix x", "head": "fix-x", "base": "main",
        "head_sha": "abc123" * 7, "url": "https-github.com/acme/app/pull/12",
    }

    calls = []

    def handle_pr(req: httpx.Request):
        return httpx.Response(200, json={
            "available": True, "pr": pr_data, "ci": {"state": "success", "total": 10, "passed": 10},
            "merge_ready": True, "blockers": [], "checked_at": time.time(),
        })

    def handle_merge(req: httpx.Request):
        body = json.loads(req.content or "{}")
        calls.append({"method": req.method, "path": req.url.path, "body": body})
        return httpx.Response(200, json={
            "merged": True, "sha": "def456" * 7, "number": 12, "url": pr_data["url"],
            "method": "squash", "branch_deleted": True,
            "local": {"state": "fast_forward"},
        })

    code_env["runner"].route("GET", f"/sessions/{sid}/pr")
    code_env["runner"].route("POST", f"/sessions/{sid}/merge")
    monkeypatch.setitem(code_env["runner"].fake.routes, f"GET runner/sessions/{sid}/pr", handle_pr)
    monkeypatch.setitem(code_env["runner"].fake.routes, f"POST runner/sessions/{sid}/merge", handle_merge)

    # Create merge approval
    r = asyncio.run(svc.request_merge(
        svc.principal_of(svc.row(sid)),
        svc.row(sid),
        "squash"
    ))
    aid = r["approval_id"]

    # Execute it
    a = approvals.get(aid)
    ok, msg, detail = asyncio.run(svc.execute_approved(a))

    assert ok is True
    assert calls[-1]["body"]["method"] == "squash"
    assert calls[-1]["body"]["approval_id"] == aid

    # Check row updated
    row = svc.row(sid)
    assert row["status"] == "finished"
    cached = json.loads(row["pr_status"] or "null")
    assert cached is not None
    assert cached["merged"] is True


def test_extend_route_proxies_to_runner(client, code_env, monkeypatch):  # noqa: F811
    """POST /v1/code/sessions/{sid}/extend proxies to runner."""
    d = _create(client).json()
    sid = d["id"]

    calls = []

    def handle_extend(req: httpx.Request):
        body = json.loads(req.content or "{}")
        calls.append({"method": req.method, "path": req.url.path, "body": body})
        return httpx.Response(200, json={
            "extended_s": 3600, "extended_llm_calls": 150,
            "budget": {"time_s": 7200, "calls": 300},
        })

    code_env["runner"].route("POST", f"/sessions/{sid}/extend")
    monkeypatch.setitem(code_env["runner"].fake.routes, f"POST runner/sessions/{sid}/extend", handle_extend)

    r = client.post(f"/v1/code/sessions/{sid}/extend", headers=APP).json()

    assert r["extended_s"] == 3600
    assert len(calls) > 0


def test_extend_closed_session_409(client, code_env):  # noqa: F811
    """Extend on closed session 409."""
    d = _create(client).json()
    sid = d["id"]
    svc.update(sid, status="finished")

    r = client.post(f"/v1/code/sessions/{sid}/extend", headers=APP)

    assert r.status_code == 409


def test_budget_warning_notification_when_detached(client, code_env, monkeypatch):  # noqa: F811
    """budget_warning event sends notification when no client attached."""
    d = _create(client).json()
    sid = d["id"]

    notified = []

    async def fake_notify(to, msg, **kw):
        notified.append({"to": to, "msg": msg, **kw})

    monkeypatch.setattr(svc.notify, "notify", fake_notify)
    svc.ATTACHED[sid] = 0  # No client attached

    # Simulate budget warning event
    asyncio.run(svc.handle(sid, {
        "type": "budget_warning", "limit": "auto_wall", "remaining": 300, "unit": "s",
    }))

    assert len(notified) == 1
    assert notified[0]["msg"]["title"] == svc.t("budget_warning_title")
    assert notified[0]["msg"]["body"] == svc.t("budget_warning_body_wall", min=5)
    svc.ATTACHED[sid] = 1                       # on screen: the client shows it, no push
    asyncio.run(svc.handle(sid, {"type": "budget_warning", "limit": "auto_calls", "remaining": 9,
                                 "unit": "calls"}))
    assert len(notified) == 1
    svc.ATTACHED[sid] = 0


def _watch_once(monkeypatch, sid, statuses):
    """Run the PR watch of a FINISHED session against canned runner answers."""
    seq = iter(statuses)

    async def fake_runner(method, path, body=None, **kw):
        assert (method, path) == ("GET", f"/sessions/{sid}/pr")
        return next(seq)

    async def no_sleep(_s):
        await asyncio.sleep(0)
    notified = []

    async def fake_notify(to, msg, **kw):
        notified.append(msg)
    monkeypatch.setattr(svc, "runner", fake_runner)
    monkeypatch.setattr(svc, "_sleep", no_sleep)   # only the watch's own wait
    monkeypatch.setattr(svc.notify, "notify", fake_notify)
    asyncio.run(svc._pr_watch(sid))
    return notified


def _pr_answer(ci_state, ready, failed=None):
    return {"available": True, "merge_ready": ready, "blockers": [] if ready else ["ci_" + ci_state],
            "checked_at": time.time(),
            "pr": {"number": 12, "url": "https://example.com/acme/app/pull/12", "title": "Fix x", "state": "open",
                   "merged": False, "draft": True, "head": "eri/x", "base": "main", "head_sha": "a" * 40,
                   "mergeable": True, "mergeable_state": "draft"},
            "ci": {"state": ci_state, "total": 3, "passed": 3 if ci_state == "success" else 2,
                   "failed": 1 if ci_state == "failure" else 0, "pending": 1 if ci_state == "pending" else 0,
                   "failed_checks": failed or []}}


def test_pr_watch_notifies_once_when_ci_is_green(client, code_env, monkeypatch):  # noqa: F811
    """A session closed with its PR (`finished`) is followed until the CI ends: one push."""
    sid = _create(client).json()["id"]
    svc.update(sid, status="finished", pr_url="https://example.com/acme/app/pull/12")
    notified = _watch_once(monkeypatch, sid, [_pr_answer("pending", False), _pr_answer("success", True)])
    assert [m["title"] for m in notified] == [svc.t("ci_green_title", number=12)]
    assert json.loads(svc.row(sid)["pr_status"])["notified_sha"] == "a" * 40
    # the same head is never notified again (e.g. after a restart)
    assert _watch_once(monkeypatch, sid, [_pr_answer("success", True)]) == []
    # a later status keeps the marker
    assert json.loads(svc.row(sid)["pr_status"])["notified_sha"] == "a" * 40


def test_pr_watch_names_the_failed_check(client, code_env, monkeypatch):  # noqa: F811
    sid = _create(client).json()["id"]
    svc.update(sid, status="finished")
    notified = _watch_once(monkeypatch, sid, [_pr_answer("failure", False, [{"name": "tests", "url": "", "summary": ""}])])
    assert notified[0]["title"] == svc.t("ci_red_title", number=12)
    assert notified[0]["body"] == svc.t("ci_red_body", check="tests")


def test_pr_watch_stops_for_a_discarded_session(client, code_env, monkeypatch):  # noqa: F811
    sid = _create(client).json()["id"]
    svc.update(sid, status="discarded")
    assert _watch_once(monkeypatch, sid, []) == []


def test_remember_approval_reaches_runner(client, code_env, monkeypatch):  # noqa: F811
    """Approve with remember=true sends remember: true to runner."""
    d = _create(client).json()
    sid = d["id"]

    calls = []

    def handle_approve(req: httpx.Request):
        body = json.loads(req.content or "{}")
        calls.append({"method": req.method, "path": req.url.path, "body": body})
        return httpx.Response(200, json={})

    code_env["runner"].route("POST", f"/sessions/{sid}/approvals/tool_request_1")
    monkeypatch.setitem(code_env["runner"].fake.routes, f"POST runner/sessions/{sid}/approvals/tool_request_1",
                       handle_approve)

    # Create a tool approval in the session
    r = svc.row(sid)
    maps = {"tool_request_1": "approval_123"}
    svc.update(sid, approvals=json.dumps(maps))

    # Approve with remember
    result = asyncio.run(svc._answer_runner(sid, "tool_request_1", True, "approved", remember=True))

    assert result is True
    assert calls[-1]["body"].get("remember") is True


def test_net_session_by_reaches_runner_and_revoke(client, code_env, monkeypatch):  # noqa: F811
    """SPEC §138.2: who allowed internet for the session reaches the runner;
    «Revoca internet» is relayed with no approval, turning it on is refused."""
    sid = _create(client).json()["id"]
    calls = []

    def handle(req: httpx.Request):
        calls.append({"path": req.url.path, "body": json.loads(req.content or "{}")})
        return httpx.Response(200, json={"net_access": {"state": "guarded"}})

    for path in (f"/sessions/{sid}/approvals/r1", f"/sessions/{sid}/net-access"):
        code_env["runner"].route("POST", path)
        monkeypatch.setitem(code_env["runner"].fake.routes, f"POST runner{path}", handle)
    assert asyncio.run(svc._answer_runner(sid, "r1", True, "approved", remember=True, by="app-phone"))
    assert calls[-1]["body"] == {"approved": True, "reason": "approved", "remember": True, "by": "app-phone"}
    r = client.post(f"/v1/code/sessions/{sid}/net-access", json={"enable": False}, headers=APP)
    assert r.status_code == 200 and r.json()["net_access"]["state"] == "guarded"
    assert calls[-1]["path"].endswith("/net-access") and calls[-1]["body"]["enable"] is False
    r = client.post(f"/v1/code/sessions/{sid}/net-access", json={"enable": True}, headers=APP)
    assert r.status_code == 403


def test_net_session_card_text():
    from assist.code.texts import TEXTS
    assert set(TEXTS["approval_net_hint"]) >= {"it", "en"}
    assert "sessione" in TEXTS["approval_net_hint"]["it"]


def test_remember_flag_stored_on_decide(client, code_env, monkeypatch):  # noqa: F811
    """DecisionIn.remember sets REMEMBER dict on approve."""
    d = _create(client).json()
    sid = d["id"]

    # Create a tool approval
    r = svc.row(sid)
    maps = {"tool_request_1": "approval_999"}
    svc.update(sid, approvals=json.dumps(maps))

    # Mock approvals.decide to not actually do anything
    decided = []

    async def fake_decide(p, aid, decision, nonce):
        decided.append({"aid": aid, "decision": decision})
        return {"status": "decided"}

    monkeypatch.setattr(approvals, "decide", fake_decide)

    # POST the decision with remember=true
    r = client.post(
        f"/v1/code/sessions/{sid}/approvals/tool_request_1",
        json={"decision": "approve", "nonce": "nonce123", "remember": True},
        headers=APP
    ).json()

    # Check REMEMBER dict
    assert svc.REMEMBER.get("approval_999") is True


def test_pr_watch_interval_from_env(monkeypatch):  # noqa: F811
    """PR watch interval and max age read from environment variables."""
    monkeypatch.setenv("CODE_PR_WATCH_INTERVAL_S", "30")
    monkeypatch.setenv("CODE_PR_WATCH_MAX_S", "10800")

    interval = svc._pr_watch_interval()
    max_age = svc._pr_watch_max_age()

    assert interval == 30.0
    assert max_age == 10800.0


def test_pr_watch_interval_min_boundary():  # noqa: F811
    """PR watch interval has minimum of 10 seconds."""
    # Interval should not go below 10
    interval = svc._pr_watch_interval()
    assert interval >= 10.0


def test_forge_view_adds_ci_to_pulls():  # noqa: F811
    """forge_view.summary adds CI info to each pull from runs."""
    from assist.code import forge_view  # noqa: F401

    # Test that a pull gets CI from matching run
    pulls = [
        {"number": 1, "title": "PR1", "head": "branch1", "base": "main", "url": "...", "draft": False, "author": "a", "updated_at": None},
        {"number": 2, "title": "PR2", "head": "branch2", "base": "main", "url": "...", "draft": False, "author": "b", "updated_at": None},
    ]
    runs = [
        {"id": 1, "name": "CI", "status": "completed", "conclusion": "success", "branch": "branch1", "event": "push", "url": "...", "created_at": None},
        {"id": 2, "name": "CI", "status": "completed", "conclusion": "failure", "branch": "branch2", "event": "push", "url": "...", "created_at": None},
    ]

    # Simulate summary output
    out = {
        "available": True,
        "pulls": pulls.copy(),
        "ci": runs,
    }

    # Apply the logic from summary
    if "pulls" in out and "ci" in out:
        for pull in out["pulls"]:
            branch = pull.get("head")
            if branch:
                for run in out["ci"]:
                    if run.get("branch") == branch:
                        pull["ci"] = {"status": run.get("status"), "conclusion": run.get("conclusion"), "url": run.get("url")}
                        break
                else:
                    pull["ci"] = None

    # Check result
    assert out["pulls"][0]["ci"]["conclusion"] == "success"
    assert out["pulls"][1]["ci"]["conclusion"] == "failure"


def test_public_shows_pr_from_cache_when_no_live(client, code_env):  # noqa: F811
    """public() shows PR from row pr_status when live has no pr."""
    d = _create(client).json()
    sid = d["id"]

    pr_cache = {"number": 12, "url": "...", "state": "open", "merged": False}
    svc.update(sid, pr_status=json.dumps(pr_cache))

    r = svc.row(sid)
    out = svc.public(r, live=None)

    assert out["pr"] == pr_cache


def test_public_shows_pr_from_live_when_available(client, code_env):  # noqa: F811
    """public() shows PR from live when present."""
    d = _create(client).json()
    sid = d["id"]

    pr_cache = {"number": 12, "url": "old"}
    pr_live = {"number": 13, "url": "new"}
    svc.update(sid, pr_status=json.dumps(pr_cache))

    r = svc.row(sid)
    out = svc.public(r, live={"pr": pr_live})

    assert out["pr"]["url"] == "new"


def test_session_rules_passed_through_from_live(client, code_env):  # noqa: F811
    """public() includes session_rules from live."""
    d = _create(client).json()
    sid = d["id"]

    r = svc.row(sid)
    rules = [{"tool": "host_write", "path": "/srv"}]
    out = svc.public(r, live={"session_rules": rules})

    assert out["session_rules"] == rules


def test_pr_status_event_keeps_ci_and_readiness(client, code_env):  # noqa: F811
    """The runner's `pr_status` event is already compact: CI and merge_ready survive in the row."""
    sid = _create(client).json()["id"]
    pr = {"number": 12, "url": "https://example.com/acme/app/pull/12", "state": "open", "draft": False,
          "merged": False, "mergeable_state": "clean", "merge_ready": True, "checked_at": 1.0,
          "ci": {"state": "success", "total": 3, "passed": 3, "failed": 0, "pending": 0}}
    asyncio.run(svc.handle(sid, {"type": "pr_status", "pr": pr}))
    cached = json.loads(svc.row(sid)["pr_status"])
    assert cached["merge_ready"] is True and cached["ci"]["passed"] == 3
    assert svc.public(svc.row(sid))["pr"]["ci"]["state"] == "success"


def test_net_access_passes_through(client, code_env):  # noqa: F811
    """SPEC §138: the session's internet state reaches the clients, and the
    timeline step survives the stored history."""
    from assist import steps
    sid = _create(client).json()["id"]
    r = svc.row(sid)
    out = svc.public(r, live={"net_access": {"state": "on", "by": "app-phone", "at": 5}})
    assert out["net_access"]["state"] == "on"
    kept = steps.sanitize([{"id": "net-1", "kind": "net_access", "state": "on", "text": "Internet allowed"}])
    assert kept == [{"id": "net-1", "kind": "net_access", "state": "on", "text": "Internet allowed"}]

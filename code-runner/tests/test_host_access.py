# SPDX-License-Identifier: MPL-2.0
"""Host access control (SPEC §27.9): on-request host tools, approvals, grants, revokes.

The session owns host tools in two ways:
1. Always: projects in CODE_HOST_PROJECTS (default: "server")
2. On request: phone approval for other projects, with time-limited grants and audit logging

Tests: ordinary projects, approval flow, denial limits, permission modes, expiry,
work spaces, owners, bypass, forbidden commands, API, audit fail-closed."""
import asyncio
import json
import os
import time
import types

import pytest

from code_runner import config, engine, hostops
from code_runner.sessions import Manager, ModeError, host_access_public, host_grant

from conftest import requires_git
from test_hostops import host  # noqa: F401  (fixture)
from test_permissions import _recording_manager, _answer


def _sess(project="some-repo", sid="s1", space=None, owner="alice", admin=True):
    """A session with basic attributes for host access tests. The server's tools are for administrators (the admin bit brain-assist
    puts in `meta.approval_policy`) or the people of CODE_HOST_OWNERS: the default person here is an administrator."""
    sess = types.SimpleNamespace(
        id=sid, status="running", owner=owner, meta={"approval_policy": {"overrides": {}, "admin": admin}}, pending={}, pending_info={},
        session_mode="classic", permission_mode="ask", cond=None, seq=0, events=[],
        ws=types.SimpleNamespace(path=f"/projects/{project}", repo=None, mode="direct")
    )
    if space:
        sess.meta["space_id"] = space
    return sess


def _manager(env_extra, monkeypatch):
    """Build a Manager with recorded emit/set_status for testing. The §27.9
    on-request flow (CODE_HOST_DEFAULT_ON=0) unless a test says otherwise."""
    env_extra = {"CODE_HOST_DEFAULT_ON": "0", **env_extra}
    for k, v in env_extra.items():
        monkeypatch.setenv(k, v)
    config.reset()
    m = Manager()
    events = []

    async def emit(sess, ev):
        events.append(ev)

    async def set_status(sess, status, **extra):
        sess.status = status

    m.emit, m.set_status = emit, set_status
    # Mock save() to avoid requiring full Session objects
    m.save = lambda s: None
    return m, events


# ── SPEC §25.22: on from the start, revocable ──────────────────────────────
def test_host_on_from_the_start_by_default(env, monkeypatch):
    m, _ = _manager({"CODE_HOST_DEFAULT_ON": "1"}, monkeypatch)
    sess = _sess("some-repo")
    assert m.host_allowed(sess)
    assert not m.host_allowed(_sess("some-repo", space="ws_1"))          # never in a work space
    m2, _ = _manager({"CODE_HOST_DEFAULT_ON": "1", "CODE_HOST_OWNERS": "bob"}, monkeypatch)
    assert not m2.host_allowed(_sess("some-repo"))                         # not a host owner
    asyncio.run(m.revoke_host(sess, "alice"))
    assert not m.host_allowed(sess) and sess.meta["host_off"] is True      # «Revoca» still turns them off


# ── Test 1: Ordinary repo without grant ────────────────────────────────────
def test_host_off_without_grant(env, monkeypatch):
    """An ordinary repo (some-repo): host_allowed False; public state "off"."""
    m, _ = _manager({}, monkeypatch)
    sess = _sess("some-repo")
    assert not m.host_allowed(sess)
    public = host_access_public(sess)
    assert public["state"] == "off"


def test_host_tools_absent_in_engine_command_for_ordinary_repo(env, monkeypatch):
    """Engine command for ordinary repo: no host tools, enable_host_tools present."""
    m, _ = _manager({}, monkeypatch)
    cmd_off = engine.PiEngine.command("m", "a" * 32, host_tools=False, host_request=True)
    tools_off = cmd_off[cmd_off.index("--tools") + 1].split(",")
    assert engine.HOST_ENABLE_TOOL in tools_off
    assert not set(engine.HOST_TOOLS) & set(tools_off)

    cmd_full = engine.PiEngine.command("m", "a" * 32, host_tools=True, host_request=False)
    tools_full = cmd_full[cmd_full.index("--tools") + 1].split(",")
    assert set(engine.HOST_TOOLS) <= set(tools_full)
    assert engine.HOST_ENABLE_TOOL not in tools_full


# ── Test 2: Host read before grant returns error mentioning enable_host_tools ──
def test_host_read_before_grant_mentions_enable_host_tools(env, monkeypatch, host):  # noqa: F811
    """_host(sess, {op: read}) on some-repo before grant → error mentions enable_host_tools."""
    m, _ = _manager({}, monkeypatch)
    sess = _sess("some-repo")
    res = asyncio.run(m._host(sess, {"req": {"op": "read", "path": "/etc/hosts"}}))
    assert not res["ok"]
    assert "enable_host_tools" in res["error"]


# ── Test 3: Approval grant, emit events, audit, tool access works ─────────────
def test_enable_with_approval_grant_via_agent(env, monkeypatch, host):  # noqa: F811
    """_host_enable with approval → grant works; events emitted; audit logged; host read works."""
    m, events = _manager({}, monkeypatch)
    sess = _sess("some-repo")

    async def go():
        res = await _answer(sess, True, m._host_enable(sess, "read the logs"))
        assert res["ok"]
        assert "activate" in res and set(res["activate"]) == set(engine.HOST_TOOLS)
        assert sess.meta.get("host_grant", {}).get("via") == "agent"
        assert m.host_allowed(sess)
        # Check events
        approval_events = [e for e in events if e.get("type") == "approval_pending" and e.get("tool") == engine.HOST_ENABLE_TOOL]
        assert approval_events, "approval_pending event not emitted"
        access_events = [e for e in events if e.get("type") == "host_access" and e.get("state") == "on"]
        assert access_events, "host_access 'on' event not emitted"
        # Check audit
        audit_file = os.path.join(m.s.state_dir, "host-access.jsonl")
        assert os.path.exists(audit_file)
        with open(audit_file) as f:
            lines = [json.loads(x) for x in f if x.strip()]
        grant_lines = [l for l in lines if l.get("event") == "grant"]
        assert grant_lines
        # Now a host read should work
        res_read = await m._host(sess, {"req": {"op": "read", "path": "/etc/hosts"}})
        assert res_read["ok"]
        return res

    asyncio.run(go())


# ── Test 4: Denial tracking and max denials ────────────────────────────────
def test_host_denial_tracking_and_max_denials(env, monkeypatch, host):  # noqa: F811
    """Denied approval → meta[host_denied]=1; after 2 denials, third enable returns error without approval."""
    m, events = _manager({}, monkeypatch)
    sess = _sess("some-repo")

    async def go():
        # First denial
        res1 = await _answer(sess, False, m._host_enable(sess, "reason1"))
        assert not res1["ok"]
        assert sess.meta.get("host_denied") == 1
        approval_count_1 = len([e for e in events if e.get("type") == "approval_pending"])

        # Second denial
        res2 = await _answer(sess, False, m._host_enable(sess, "reason2"))
        assert not res2["ok"]
        assert sess.meta.get("host_denied") == 2
        approval_count_2 = len([e for e in events if e.get("type") == "approval_pending"])
        assert approval_count_2 == approval_count_1 + 1

        # Third attempt: should return error WITHOUT asking
        res3 = await m._host_enable(sess, "reason3")
        assert not res3["ok"]
        assert "already refused" in res3["error"]
        approval_count_3 = len([e for e in events if e.get("type") == "approval_pending"])
        assert approval_count_3 == approval_count_2  # No new approval pending
        return True

    asyncio.run(go())


# ── Test 5: Auto permission mode still asks for host writes ────────────────
def test_auto_mode_still_asks_for_host_writes(env, monkeypatch, host):  # noqa: F811
    """Auto permission mode with host grant: writing host_exec still emits approval_pending."""
    m, events = _manager({}, monkeypatch)
    sess = _sess("some-repo")
    sess.permission_mode = "auto"

    async def go():
        # First grant the host tools with approval
        res_grant = await _answer(sess, True, m._host_enable(sess, "need access"))
        assert res_grant["ok"]
        assert m.host_allowed(sess)

        # Now try a writing command in auto mode - should still ask
        res_write = await _answer(sess, False, m._host(sess, {"req": {"op": "exec", "command": "rm -f /etc/x"}}))
        assert not res_write["ok"]
        # Check that approval_pending was asked (after the grant approval)
        approval_events = [e for e in events if e.get("type") == "approval_pending"]
        assert len(approval_events) >= 2  # grant approval + write approval
        return True

    asyncio.run(go())


# ── Test 6: Model cannot self-approve ──────────────────────────────────────
def test_model_cannot_self_approve_host_access(env, monkeypatch):
    """grant_host with empty request_id raises ModeError code host.approval."""
    m, _ = _manager({}, monkeypatch)
    sess = _sess("some-repo")

    with pytest.raises(ModeError) as exc:
        asyncio.run(m.grant_host(sess, "alice", "app", ""))  # Empty request_id
    assert exc.value.code == "host.approval"
    assert exc.value.status == 403


# ── Test 7: Revoke host access ────────────────────────────────────────────
def test_revoke_host_access(env, monkeypatch, host):  # noqa: F811
    """After grant, revoke → state "off"; later host read refused; host_allowed False."""
    m, events = _manager({}, monkeypatch)
    sess = _sess("some-repo")

    async def go():
        # Grant first
        res_grant = await _answer(sess, True, m._host_enable(sess, "read logs"))
        assert res_grant["ok"]
        assert m.host_allowed(sess)

        # Revoke
        res_revoke = await m.revoke_host(sess, "alice")
        assert res_revoke["state"] == "off"
        assert not m.host_allowed(sess)

        # Try to read - should be refused
        res_read = await m._host(sess, {"req": {"op": "read", "path": "/etc/hosts"}})
        assert not res_read["ok"]

        # Check audit
        audit_file = os.path.join(m.s.state_dir, "host-access.jsonl")
        with open(audit_file) as f:
            lines = [json.loads(x) for x in f if x.strip()]
        revoke_lines = [l for l in lines if l.get("event") == "revoke"]
        assert revoke_lines
        return True

    asyncio.run(go())


# ── Test 8: Grant expiry ───────────────────────────────────────────────────
def test_grant_expiry(env, monkeypatch):
    """Set grant until to past time → host_allowed False; public state "off"."""
    m, _ = _manager({}, monkeypatch)
    sess = _sess("some-repo")

    # Create an expired grant
    sess.meta["host_grant"] = {
        "until": time.time() - 1,  # 1 second in the past
        "by": "alice",
        "via": "agent",
        "request_id": "r1"
    }

    assert not m.host_allowed(sess)
    public = host_access_public(sess)
    assert public["state"] == "off"


# ── Test 9: Work space with owners restriction ─────────────────────────────
def test_work_space_owner_restriction(env, monkeypatch):
    """Work space: without CODE_HOST_OWNERS → problem non-empty; with owner=alice → allowed."""
    m, _ = _manager({}, monkeypatch)
    sess = _sess("some-repo", space="sp1")
    sess.meta["viewer"] = "bob"

    # Without CODE_HOST_OWNERS: bob cannot request
    problem = m.host_request_problem(sess)
    assert problem, "Should have problem without owners set"

    # With CODE_HOST_OWNERS=alice: bob still cannot request
    m2, _ = _manager({"CODE_HOST_OWNERS": "alice"}, monkeypatch)
    sess2 = _sess("some-repo", space="sp1")
    sess2.meta["viewer"] = "bob"
    problem2 = m2.host_request_problem(sess2)
    assert "owner" in problem2.lower()

    # With viewer=alice, an owner/admin of the space (SPEC §143): allowed to ask
    sess3 = _sess("some-repo", space="sp1")
    sess3.meta["viewer"] = "alice"
    sess3.meta["space_manager"] = True
    problem3 = m2.host_request_problem(sess3)
    assert not problem3


# ── Test 10: Personal space owner restriction ─────────────────────────────
def test_personal_space_owner_restriction(env, monkeypatch):
    """Personal space with CODE_HOST_OWNERS=alice, owner=bob → refused; unset → allowed."""
    m, _ = _manager({"CODE_HOST_OWNERS": "alice"}, monkeypatch)
    sess = _sess("some-repo", owner="bob")

    # bob cannot request (must be alice)
    problem = m.host_request_problem(_sess("some-repo"), "bob")
    assert "owner" in problem.lower()

    # alice can request
    problem_alice = m.host_request_problem(_sess("some-repo"), "alice")
    assert not problem_alice


# ── Test 11: CODE_HOST_ON_REQUEST disabled ────────────────────────────────
def test_host_on_request_disabled(env, monkeypatch):
    """CODE_HOST_ON_REQUEST=0 → problem non-empty; public state "unavailable"."""
    m, _ = _manager({"CODE_HOST_ON_REQUEST": "0"}, monkeypatch)
    sess = _sess("some-repo")

    problem = m.host_request_problem(sess)
    assert problem
    assert "disabled" in problem

    m._refresh_host(sess)
    public = host_access_public(sess)
    assert public["state"] == "unavailable"


# ── Test 12: Bypass permission mode prevents host grant ─────────────────────
def test_full_auto_allowed_with_host_tools(env, monkeypatch):
    """SPEC §25.22 reverses §25.17: Full-auto (the old Bypass) is available with
    the server tools; its ask list (and code-hostd's re-check) guards them."""
    m, _ = _manager({"CODE_PERMISSION_BYPASS": "1"}, monkeypatch)
    sess = _sess("server")
    sess.ws.mode = "worktree"
    assert m.host_always(sess) and m.full_auto_problem(sess) == ""
    assert m.full_auto_problem(_sess("some-repo")).startswith("Full-auto is never available on a direct")
    config.reset()


# ── Test 13: Audit fail-closed ────────────────────────────────────────────
def test_audit_fail_closed(env, monkeypatch, host):  # noqa: F811
    """If audit raises OSError → _host_enable returns error; host_allowed stays False."""
    m, events = _manager({}, monkeypatch)
    sess = _sess("some-repo")

    # Monkeypatch _host_audit to raise OSError
    original_audit = m._host_audit
    def failing_audit(sess, rec):
        raise OSError("audit disk full")
    m._host_audit = failing_audit

    async def go():
        res = await _answer(sess, True, m._host_enable(sess, "need access"))
        assert not res["ok"]
        assert "audit" in res["error"]
        assert not m.host_allowed(sess)
        return True

    asyncio.run(go())
    m._host_audit = original_audit


# ── Test 14: Server project has host_always ───────────────────────────────
def test_server_project_host_always(env, monkeypatch, host):  # noqa: F811
    """Server project: public state "always"; _host_enable returns ok "already on" without approval."""
    m, events = _manager({}, monkeypatch)
    sess = _sess("server")  # default CODE_HOST_PROJECTS

    assert m.host_always(sess)
    m._refresh_host(sess)
    public = host_access_public(sess)
    assert public["state"] == "always"

    async def go():
        res = await m._host_enable(sess, "reason")
        assert res["ok"]
        assert "already on" in res["output"].lower()
        # No approval should have been asked
        approval_events = [e for e in events if e.get("type") == "approval_pending"]
        assert not approval_events
        return True

    asyncio.run(go())


# ── Test 15: Forbidden command is refused ──────────────────────────────────
def test_forbidden_command_refused(env, monkeypatch, host):  # noqa: F811
    """Granted session: docker system prune -af is refused; no approval_pending emitted."""
    m, events = _manager({}, monkeypatch)
    sess = _sess("server")

    async def go():
        res = await m._host(sess, {"req": {
            "op": "exec", "command": "docker system prune -af"
        }})
        assert not res["ok"]
        assert "refused" in res["error"]
        # No approval should have been asked (it was refused before reaching that)
        approval_events = [e for e in events if e.get("type") == "approval_pending"]
        assert not approval_events
        return True

    asyncio.run(go())


# ── Test 16: API host-access endpoint ──────────────────────────────────────
@requires_git
def test_api_host_access_endpoint(env, monkeypatch):
    """POST /sessions/{sid}/host-access: approve/deny/dry_run; revoke."""
    from fastapi.testclient import TestClient
    from code_runner import api

    monkeypatch.setenv("CODE_HOST_DEFAULT_ON", "0")     # the §27.9 on-request flow
    config.reset()
    m = Manager()
    m.save = lambda s: None  # Mock save for SimpleNamespace

    # Create a minimal session through the manager
    sess = _sess("some-repo")
    m.sessions[sess.id] = sess

    with TestClient(api.app) as client:
        api.MANAGER = m
        H = {"Authorization": "Bearer runner-token"}

        # Test: enable without approval_id -> 403 host.approval
        r = client.post(f"/sessions/{sess.id}/host-access", headers=H,
                       json={"enable": True, "by": "alice"})
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "host.approval"

        # Test: dry_run on a work-space session with no owners -> 403 host.forbidden
        sess_ws = _sess("some-repo", sid="s2", space="sp1")
        sess_ws.meta["viewer"] = "bob"
        m.sessions[sess_ws.id] = sess_ws
        r = client.post(f"/sessions/{sess_ws.id}/host-access", headers=H,
                       json={"enable": True, "by": "bob", "dry_run": True})
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "host.forbidden"

        # enable with the phone approval's id -> on
        r = client.post(f"/sessions/{sess.id}/host-access", headers=H,
                        json={"enable": True, "by": "alice", "approval_id": "ap1"})
        assert r.status_code == 200, r.text
        assert r.json()["host_access"]["state"] == "on"
        assert m.host_allowed(sess)

        r = client.post(f"/sessions/{sess.id}/host-access", headers=H,
                       json={"enable": False, "by": "alice"})
        assert r.status_code == 200
        result = r.json()
        assert result["host_access"]["state"] == "off"
        assert not m.host_allowed(sess)

        api.MANAGER = None


# ── SPEC §124.3: the session's git/PR work never goes through the server ────
def test_git_plumbing_through_the_server_refused(env, monkeypatch, host):  # noqa: F811
    m, events = _manager({}, monkeypatch)
    sess = _sess("server")

    async def go():
        for cmd in ("docker cp eri-code-sbx:/work/.git/objects /tmp/o",
                    "gh api -X DELETE repos/acme/app/git/refs/heads/eri/code/x",
                    "git -C /projects/server commit-tree abc -m x"):
            res = await m._host(sess, {"req": {"op": "exec", "command": cmd}})
            assert not res["ok"] and "git_publish" in res["error"], cmd
        assert not [e for e in events if e.get("type") == "approval_pending"]

    asyncio.run(go())

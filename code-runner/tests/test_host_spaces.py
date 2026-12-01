# SPDX-License-Identifier: AGPL-3.0-only
"""Server tools on request in work spaces (SPEC §143).

A project lives in a work space (ADR 0008): its sessions may turn the server
tools on through the §27.9 phone approval when the person driving it is an
owner/admin of the space AND the server's owner. Never on by default there,
never for another member; the `server` project is unchanged."""
import asyncio
import types

from code_runner import config, engine
from code_runner.sessions import Manager, ModeError, host_access_public

from conftest import requires_git
from test_hostops import host  # noqa: F401  (fixture)
from test_permissions import _answer


def _sess(project="webapp", sid="w1", viewer="alice", manager=True, actor=""):
    meta = {"space_id": "sp1", "project_id": "p1"}
    if viewer is not None:
        meta["viewer"] = viewer
    if manager is not None:
        meta["space_manager"] = manager
    return types.SimpleNamespace(
        id=sid, status="running", owner="space-scope", actor=actor, meta=meta, pending={}, pending_info={},
        session_mode="classic", permission_mode="ask", cond=None, seq=0, events=[], perm_options=None,
        host_always=False, host_tools=False, host_request_why="",
        ws=types.SimpleNamespace(path=f"/projects/{project}", repo=None, mode="direct"))


def _manager(monkeypatch, **env):
    env = {"CODE_HOST_OWNERS": "alice", **env}
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    config.reset()
    m = Manager()
    events = []

    async def emit(sess, ev):
        events.append(ev)

    async def set_status(sess, status, **extra):
        sess.status = status

    m.emit, m.set_status = emit, set_status
    m.save = lambda s: None
    m.permission_options = lambda s: ["classic"]
    return m, events


def test_default_off_in_a_space(env, monkeypatch):
    m, _ = _manager(monkeypatch, CODE_HOST_DEFAULT_ON="1")
    sess = _sess()
    assert not m.host_allowed(sess)                     # no §25.22 «on from the start» in a space
    assert not m.host_request_problem(sess)             # but it may be asked
    assert host_access_public(sess)["state"] == "off"


def test_space_owner_can_ask_member_cannot(env, monkeypatch):
    m, _ = _manager(monkeypatch)
    assert not m.host_request_problem(_sess())
    # the server's owner, but only a member of this space
    assert "owner or admin" in m.host_request_problem(_sess(manager=False))
    # an admin of the space who is not the server's owner
    assert "CODE_HOST_OWNERS" in m.host_request_problem(_sess(viewer="bob"))
    # no driver known: fall back to the person who opened it, still needs the role
    assert not m.host_request_problem(_sess(viewer=None, actor="alice"))
    assert m.host_request_problem(_sess(viewer=None, manager=None, actor="alice"))
    # an explicit person/role (the app's request) is checked as given
    assert m.host_request_problem(_sess(), "alice", False)
    assert not m.host_request_problem(_sess(manager=False), "alice", True)
    # someone else than the driver, without a role from brain-assist: refused
    assert m.host_request_problem(_sess(viewer="bob"), "alice")


def test_full_access_owner_is_the_fallback(env, monkeypatch):
    m, _ = _manager(monkeypatch, CODE_HOST_OWNERS="", CODE_FULL_ACCESS="1", CODE_FULL_ACCESS_OWNER="alice")
    assert not m.host_request_problem(_sess())
    assert m.host_request_problem(_sess(viewer="bob"))
    m2, _ = _manager(monkeypatch, CODE_HOST_OWNERS="", CODE_FULL_ACCESS="0")
    assert m2.host_request_problem(_sess())             # nobody configured = nobody


def test_agent_asks_and_grant_enables_tools(env, monkeypatch, host):  # noqa: F811
    m, events = _manager(monkeypatch)
    sess = _sess()

    async def go():
        res = await _answer(sess, True, m._host_enable(sess, "deploy: git pull && docker compose up -d"))
        assert res["ok"], res
        assert set(res["activate"]) == set(engine.HOST_TOOLS)
        assert sess.meta["host_grant"]["by"] == "alice"
        assert m.host_allowed(sess)
        assert [e for e in events if e.get("type") == "approval_pending"
                and e.get("tool") == engine.HOST_ENABLE_TOOL]
        assert (await m._host(sess, {"req": {"op": "read", "path": "/etc/hosts"}}))["ok"]

    asyncio.run(go())


def test_member_agent_request_refused_without_a_card(env, monkeypatch):
    m, events = _manager(monkeypatch)
    sess = _sess(viewer="bob", manager=False)
    res = asyncio.run(m._host_enable(sess, "deploy"))
    assert not res["ok"] and "cannot turn the server tools on" in res["error"]
    assert not [e for e in events if e.get("type") == "approval_pending"]


def test_grant_stops_when_another_member_drives(env, monkeypatch, host):  # noqa: F811
    m, _ = _manager(monkeypatch)
    sess = _sess()
    asyncio.run(m.grant_host(sess, "alice", "app", "ap1", "deploy", True))
    assert m.host_allowed(sess) and host_access_public(sess)["state"] == "on"
    m.set_driver(sess, "bob", False)
    assert not m.host_allowed(sess)
    assert host_access_public(sess)["state"] == "unavailable"
    res = asyncio.run(m._host(sess, {"req": {"op": "read", "path": "/etc/hosts"}}))
    assert not res["ok"]
    m.set_driver(sess, "alice", True)                   # back to the owner, grant still valid
    assert m.host_allowed(sess)


def test_app_grant_checks_the_role_given(env, monkeypatch):
    m, _ = _manager(monkeypatch)
    sess = _sess(viewer="bob", manager=False)

    async def go():
        try:
            await m.grant_host(sess, "alice", "app", "ap1", "", False)
            raise AssertionError("granted to a plain member")
        except ModeError as e:
            assert e.code == "host.forbidden"
        out = await m.grant_host(sess, "alice", "app", "ap1", "", True)
        assert out["state"] == "on"
        assert sess.meta["viewer"] == "alice" and sess.meta["space_manager"] is True

    asyncio.run(go())


def test_server_project_unchanged(env, monkeypatch):
    m, _ = _manager(monkeypatch)
    personal = types.SimpleNamespace(id="s", status="running", owner="alice", meta={},
                                     ws=types.SimpleNamespace(path="/projects/server", repo=None, mode="direct"))
    assert m.host_always(personal) and m.host_allowed(personal)
    assert not m.host_always(_sess(project="server"))   # a space's session never gets them «always»


def test_engine_note_only_when_it_may_ask():
    on = engine.PiEngine.command("m", "a" * 32, host_tools=False, host_request=True)
    assert engine.HOST_REQUEST_NOTE in on
    for kw in ({"host_tools": True}, {"host_tools": False, "host_request": False}):
        assert engine.HOST_REQUEST_NOTE not in engine.PiEngine.command("m", "a" * 32, **kw)
    assert "enable_host_tools" in engine.HOST_REQUEST_NOTE and "another session" in engine.HOST_REQUEST_NOTE


@requires_git
def test_api_passes_the_role(env, monkeypatch):
    from fastapi.testclient import TestClient
    from code_runner import api

    m, _ = _manager(monkeypatch, CODE_HOST_DEFAULT_ON="0")
    sess = _sess(viewer="bob", manager=False)
    m.sessions[sess.id] = sess
    with TestClient(api.app) as client:
        api.MANAGER = m
        H = {"Authorization": "Bearer runner-token"}
        body = {"enable": True, "by": "alice", "dry_run": True}
        r = client.post(f"/sessions/{sess.id}/host-access", headers=H, json={**body, "manager": False})
        assert r.status_code == 403 and r.json()["error"]["code"] == "host.forbidden"
        r = client.post(f"/sessions/{sess.id}/host-access", headers=H, json={**body, "manager": True})
        assert r.status_code == 200 and r.json()["ok"], r.text
        r = client.post(f"/sessions/{sess.id}/host-access", headers=H,
                        json={"enable": True, "by": "alice", "approval_id": "ap1", "manager": True})
        assert r.status_code == 200 and r.json()["host_access"]["state"] == "on", r.text
        api.MANAGER = None

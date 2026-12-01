# SPDX-License-Identifier: AGPL-3.0-only
"""`!<command>` owner-direct exec (SPEC §27.10): the owner's own composer
keystroke skips ONLY the phone-approval wait that host_exec's `_host`
dispatch normally blocks on (`_ask_owner`) — nothing else. This is a
security boundary (an approval bypass, even a narrowly scoped one), so the
negative tests here matter as much as the happy path:

- never for anyone but this exact session's own owner (`by` mismatch);
- never in a work space, even for the right owner (constraint from the
  owner, 2026-11-12: the bypass is personal-space only, full stop);
- never when the session's host tools are off (no new capability: the same
  `host_allowed` gate `host_exec` itself needs);
- never past the hard refusals (`hostops.forbidden_reason`) that are
  sandboxing, not approval, and that `!` is explicitly not a way around.

Each negative test also asserts NOTHING ran: no `approval_resolved` event,
and (where it matters) no process spawned — a bypass that merely answered
with an error after already running the command would defeat the point.
"""
import asyncio

import pytest

from code_runner.sessions import ModeError

from test_host_access import _manager, _sess
from test_hostops import host  # noqa: F401  (fixture: HOST_ROOT in a tmp dir)


def test_direct_exec_refuses_a_by_that_is_not_the_owner(env, monkeypatch):
    m, events = _manager({}, monkeypatch)
    sess = _sess("server", owner="alice")           # host_always: "server" is in CODE_HOST_PROJECTS
    m.sessions[sess.id] = sess
    with pytest.raises(ModeError) as exc:
        asyncio.run(m.direct_exec(sess.id, "echo hi", "mallory"))
    assert exc.value.code == "code.direct_exec_owner"
    assert exc.value.status == 403
    assert not [e for e in events if e.get("type") == "approval_resolved"]


def test_direct_exec_refuses_a_work_space_session_even_for_its_own_owner(env, monkeypatch):
    m, events = _manager({}, monkeypatch)
    sess = _sess("server", owner="alice", space="ws_1")
    m.sessions[sess.id] = sess
    with pytest.raises(ModeError) as exc:
        asyncio.run(m.direct_exec(sess.id, "echo hi", "alice"))
    assert exc.value.code == "code.direct_exec_space"
    assert exc.value.status == 403
    assert not [e for e in events if e.get("type") == "approval_resolved"]


def test_direct_exec_refuses_when_host_tools_are_off(env, monkeypatch):
    m, events = _manager({}, monkeypatch)
    sess = _sess("some-repo", owner="alice")         # not host_always, no grant: host_allowed() is False
    m.sessions[sess.id] = sess
    with pytest.raises(ModeError) as exc:
        asyncio.run(m.direct_exec(sess.id, "echo hi", "alice"))
    assert exc.value.code == "code.direct_exec_host_off"
    assert not [e for e in events if e.get("type") == "approval_resolved"]


def test_direct_exec_still_refuses_the_hard_forbidden_commands(env, monkeypatch, host):  # noqa: F811
    m, events = _manager({}, monkeypatch)
    sess = _sess("server", owner="alice")
    m.sessions[sess.id] = sess
    with pytest.raises(ModeError) as exc:
        asyncio.run(m.direct_exec(sess.id, "docker system prune -f", "alice"))
    assert exc.value.code == "code.direct_exec_forbidden"
    assert "prune" in exc.value.args[0]
    assert not [e for e in events if e.get("type") == "approval_resolved"]


def test_direct_exec_unknown_session(env, monkeypatch):
    m, _ = _manager({}, monkeypatch)
    with pytest.raises(KeyError):
        asyncio.run(m.direct_exec("no-such-session", "echo hi", "alice"))


def test_direct_exec_happy_path_runs_at_once_and_is_audited(env, monkeypatch, host):  # noqa: F811
    """The owner, in their own session, with host tools on and a benign
    command: it runs immediately (no approval_pending, ever) and is audited
    as `owner_direct` so it can never be mistaken for a read-only
    auto-approval or a real phone tap."""
    m, events = _manager({}, monkeypatch)
    sess = _sess("server", owner="alice")
    m.sessions[sess.id] = sess
    res = asyncio.run(m.direct_exec(sess.id, "echo hi", "alice"))
    assert res["ok"] is True
    assert "hi" in res["output"]
    assert not [e for e in events if e.get("type") == "approval_pending"]
    resolved = [e for e in events if e.get("type") == "approval_resolved"]
    assert len(resolved) == 1 and resolved[0]["approved"] is True and resolved[0]["auto"] is True
    steps = [e["step"] for e in events if e.get("type") == "step"]
    assert len(steps) == 1 and steps[0]["note"] == "owner_direct" and steps[0]["name"] == "host_exec"


def test_direct_exec_owner_match_is_case_insensitive(env, monkeypatch, host):  # noqa: F811
    m, _ = _manager({}, monkeypatch)
    sess = _sess("server", owner="Alice")
    m.sessions[sess.id] = sess
    res = asyncio.run(m.direct_exec(sess.id, "echo hi", "alice"))
    assert res["ok"] is True

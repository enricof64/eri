# SPDX-License-Identifier: AGPL-3.0-only
"""Privacy tests for «a personal tool runs as the person, and taints the turn» (fence-removal plan, step 4).

Written before the gate is flipped: `tool_allowed` still refuses personal tools in every work-space turn, and
`SPACE_PERSONAL_TOOLS` is off by default, so this machinery is unreachable in production until step 5.
Fictional people only (alice, bob)."""
import asyncio
import json

import pytest

from assist import orchestrator  # noqa: F401  (import order: the orchestration package needs the facade first)
from assist import spaces
from assist.auth import Principal
from assist.orchestration import tooling
from assist.tools import REGISTRY, ServerTool, ToolContext

WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
SC, AG = "w-7k2m9q4z", "w-7k2m9q4z-agents"


def _p(shared):
    spaces.reset_cache()
    base = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice")
    return spaces.space_principal(base, {
        "personal": False, "role": "owner", "project_scope": "all", "projects": [], "project_ids": [],
        "space": {"id": WS, "kind": "work", "scope_id": SC, "agent_scope": AG, "name": "Orto", "instructions": "",
                  "status": "active"}, "readable": [SC, AG], "writable": [SC, AG], "shared": shared})


def _call(name):
    args = '{"fact": "x", "evidence": "x y"}' if name == "remember" else "{}"
    return {"id": "c1", "function": {"name": name, "arguments": args}}


def _run(ctx, name):
    return asyncio.run(tooling._exec_tool(ctx, _call(name)))


@pytest.fixture
def probes(monkeypatch):
    """Two fake tools: a personal read (`calendar_list`) that reports whose principal it saw, and a writer."""
    seen = {}

    async def cal(ctx, args):
        seen["user"], seen["space"] = ctx.principal.user_id, ctx.principal.space
        ctx.image_hint = "set by the handler"
        return "no events"

    async def rem(ctx, args):
        seen["remember"] = ctx.principal.user_id
        return "saved"
    for name, fn in (("calendar_list", cal), ("remember", rem)):
        old = REGISTRY[name]
        monkeypatch.setitem(REGISTRY, name, ServerTool(name, old.description, old.parameters, fn))
    monkeypatch.setattr(tooling, "_make_private", _noop)
    monkeypatch.setattr(spaces, "fresh_unshared", _fresh(True))
    return seen


def _fresh(answer):
    async def fresh(p):
        return answer
    return fresh


async def _noop(ctx):
    ctx.conversation = ctx.conversation


def test_person_view_is_the_person_and_not_the_space():
    pv = spaces.person_view(_p(False))
    assert (pv.user_id, pv.scopes, pv.space, pv.speaker) == ("alice", ("alice",), None, "")
    assert spaces.person_view(pv) is pv


def test_flag_off_nothing_runs_as_the_person(probes):
    ctx = ToolContext(principal=_p(False), session=object())
    out = _run(ctx, "calendar_list")
    assert "user" not in probes and out[3] is False and ctx.tainted is False      # refused, never run as the space


def test_unshared_project_with_the_flag_runs_as_the_person_and_taints(probes, monkeypatch):
    monkeypatch.setenv("SPACE_PERSONAL_TOOLS", "read")
    ctx = ToolContext(principal=_p(False), session=object())
    out = _run(ctx, "calendar_list")
    assert probes["user"] == "alice" and probes["space"] is None
    assert ctx.tainted is True and ctx.principal.user_id == SC           # the turn itself is still the space's
    assert ctx.image_hint == "set by the handler"                       # what the handler set on its copy comes back
    assert out[3] is True


@pytest.mark.parametrize("shared", [True, None])
def test_shared_or_unknown_never_runs_as_the_person(probes, monkeypatch, shared):
    monkeypatch.setenv("SPACE_PERSONAL_TOOLS", "read")
    ctx = ToolContext(principal=_p(shared) if shared is not None else _p(True), session=object())
    out = _run(ctx, "calendar_list")
    assert "user" not in probes and out[3] is False and ctx.tainted is False


def test_only_read_tools_run_as_the_person(monkeypatch):
    monkeypatch.setenv("SPACE_PERSONAL_TOOLS", "read")
    p = _p(False)
    for name in ("mail_send", "home_control", "camera_look", "calendar_add", "task_add", "whatsapp_trust"):
        assert spaces.runs_as_person(p, name) is False, name
    for name in ("calendar_list", "mail_search", "contact_info", "home_state", "location"):
        assert spaces.runs_as_person(p, name) is True, name
    monkeypatch.setenv("SPACE_PERSONAL_TOOLS", "bogus")
    assert spaces.runs_as_person(p, "calendar_list") is False


def test_after_personal_data_nothing_persists_into_the_project(probes, monkeypatch):
    monkeypatch.setenv("SPACE_PERSONAL_TOOLS", "read")
    ctx = ToolContext(principal=_p(False), session=object())
    _run(ctx, "calendar_list")
    out = _run(ctx, "remember")
    assert out[3] is False and "remember" not in probes and "private data" in out[2]
    # a clean turn of the same space may still remember
    clean = ToolContext(principal=_p(False), session=object())
    assert _run(clean, "remember")[3] is True and probes["remember"] == SC


def test_a_tainted_personal_space_turn_is_not_blocked(probes):
    """The personal space has no project to leak into: the taint rule is for work-space principals only."""
    ctx = ToolContext(principal=Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice"))
    ctx.tainted = True
    assert _run(ctx, "remember")[3] is True


def test_taint_list_covers_every_persisting_tool():
    assert {"remember", "journal_note", "artifact", "create_office_file", "ticket_create", "ticket_comment",
            "save_skill", "delegate_task", "follow_up"} <= spaces.TAINT_DENIED
    assert not (spaces.PERSONAL_READ_TOOLS & spaces.TAINT_DENIED)
    assert {n for n in spaces.PERSONAL_READ_TOOLS if not n.startswith("mail_")} <= set(REGISTRY)   # mail is optional


def test_a_member_invited_since_the_cache_closes_the_gate_at_execution(probes, monkeypatch):
    """The 60 s context cache said «alone»; mem0-api now says otherwise: the personal tool does not run."""
    monkeypatch.setenv("SPACE_PERSONAL_TOOLS", "read")
    monkeypatch.setattr(spaces, "fresh_unshared", _fresh(False))
    ctx = ToolContext(principal=_p(False), session=object())
    out = _run(ctx, "calendar_list")
    assert "user" not in probes and out[3] is False and ctx.tainted is False

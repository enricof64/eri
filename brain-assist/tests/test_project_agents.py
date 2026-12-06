# SPDX-License-Identifier: AGPL-3.0-only
"""Project agents (design 2026-12-05-business-projects, section 11): the memory rule is
structural. Fictional members alice and bob; offline, no model, no network."""
from __future__ import annotations

import asyncio

import pytest

from assist import spaces
from assist.auth import Principal
from assist.errors import ApiError
from assist.project_agents import mail, policy, virtual

PID = "pr_01J0000000000000000000000A"


def person(uid: str, source: str = "oidc") -> Principal:
    return Principal(user_id=uid, scopes=(uid, "family", "club"), token_name=f"web:{uid}",
                     declared_scope=uid, identity_source=source, writable=(uid, "family", "club"))


def turn(uid="alice", *, source="oidc", channel="web", private=True, role="member", inst="caller"):
    p = person(uid, source)
    pol = policy.decide(PID, identity_source=p.identity_source, channel=channel,
                        conversation_private=private, role=role, speaker=uid, installation=inst)
    return pol, policy.project_principal(p, pol)


def test_alice_private_interactive_turn_resolves_her_scope_and_family_only():
    pol, p = turn("alice")
    assert pol.memory and p.scopes == ("alice", "family")        # not "club", not bob
    assert p.allows("alice") and p.allows("family") and not p.allows("bob") and not p.allows("club")
    assert p.writable == ("alice",) and not p.unrestricted
    assert {"ask_brain", "remember"} <= pol.tools


def test_bob_never_resolves_alices_memories():
    pol, p = turn("bob")
    assert p.scopes == ("bob", "family")
    with pytest.raises(ApiError) as e:
        p.ensure("alice")                                         # what a memory tool calls
    assert e.value.status_code == 403


def test_conversation_other_members_can_read_gets_no_memories_not_even_family():
    pol, p = turn("alice", private=False)
    assert not pol.memory and p.scopes == () and "ask_brain" not in pol.tools
    with pytest.raises(ApiError):
        p.ensure("family")
    with pytest.raises(ApiError):
        p.ensure("alice")


@pytest.mark.parametrize("channel", ["email", "whatsapp", "webhook", "mcp", "routine", "job", "digest", "briefing",
                                     "", "unknown"])
def test_external_and_automatic_channels_resolve_no_scope_even_for_a_matching_member(channel):
    pol, p = turn("alice", channel=channel)                       # claims to be alice, authenticated or not
    assert not pol.memory and p.scopes == ()
    assert not (policy.MEMORY_TOOLS & pol.tools)
    assert not spaces.tool_allowed(p, "ask_brain") and not spaces.tool_allowed(p, "remember")


@pytest.mark.parametrize("source", ["", "lan", "bearer", "mcp"])
def test_unauthenticated_or_break_glass_identity_is_not_interactive(source):
    pol, p = turn("alice", source=source)
    assert not pol.memory and p.scopes == ()


def test_unknown_sender_has_no_member_role():
    pol, p = turn("carol", role=None)
    assert not pol.memory and p.scopes == ()


def test_guest_readonly_never_gets_personal_memories():
    pol, _p = turn("alice", role="guest_readonly")
    assert not pol.memory


def test_team_default_is_project_data_only_and_a_typo_fails_closed():
    assert not turn("alice", inst="project_only")[0].memory
    assert policy.installation_policy({}) == "caller"             # ERI Brain default
    assert policy.installation_policy({"PROJECT_AGENT_MEMORY": "project_only"}) == "project_only"
    assert policy.installation_policy({"PROJECT_AGENT_MEMORY": "calller"}) == "project_only"
    # enabled per installation for rule 1: the caller's own memories, still not another member's
    pol, p = turn("bob", inst="caller")
    assert p.allows("bob") and not p.allows("alice")


def test_scope_the_person_cannot_read_is_never_added():
    p = Principal(user_id="alice", scopes=("alice",), token_name="web:alice", declared_scope="alice",
                  identity_source="oidc")
    pol = policy.decide(PID, identity_source="oidc", channel="web", conversation_private=True,
                        role="owner", speaker="alice")
    assert policy.project_principal(p, pol).scopes == ("alice",)  # no `family` grant -> not invented


def test_with_memories_nothing_is_declared_that_persists_into_the_project():
    pol, _ = turn("alice")
    assert not (policy.PROJECT_VISIBLE_WRITES & pol.tools)
    ext, _ = turn("alice", channel="email")
    assert "ticket_create" in ext.tools                           # project writes stay possible without memories


def test_closed_list_refuses_personal_tools_and_extra_servers():
    _pol, p = turn("alice")
    for name in ("mail_send", "mail_read", "calendar_list", "contact_info", "home_control", "location"):
        assert not spaces.tool_allowed(p, name)
    assert not spaces.tool_allowed(p, "web_search", extra=True)
    assert not spaces.tool_allowed(p, "web_search", device=True)
    assert spaces.tool_allowed(p, "web_search") and spaces.tool_allowed(p, "ask_brain")


def test_external_turn_prompt_and_tools_carry_no_memory_text():
    pol, _p = turn("alice", channel="email")
    prompt = virtual.compose_prompt({"name": "Acme Launch", "instructions": "Be brief."}, ["launch"])
    assert "Acme Launch" in prompt and "Be brief." in prompt
    assert not (policy.MEMORY_TOOLS & pol.tools)


# ── identity, authorisation, prompt ──────────────────────────────────────────

def test_agent_id_roundtrip_and_foreign_ids():
    aid = virtual.agent_id(PID)
    assert aid == f"project:{PID}:default" and virtual.parse(aid) == PID
    for bad in ("", "ag_01J", "project:x:default", f"project:{PID}", f"project:{PID}:", "projects:pr_1:default"):
        assert virtual.parse(bad) is None


def test_resolve_rechecks_read_on_every_use_and_answers_404():
    members = {"bob": {PID: {"id": PID, "name": "Acme"}}}
    calls = []

    async def can_read(pid, caller):
        calls.append((pid, caller))
        return members.get(caller, {}).get(pid)

    aid = virtual.agent_id(PID)
    assert asyncio.run(virtual.resolve(aid, "bob", can_read))["name"] == "Acme"
    with pytest.raises(ApiError) as e:
        asyncio.run(virtual.resolve(aid, "alice", can_read))     # not a member: 404, not 403
    assert e.value.status_code == 404
    members["bob"].clear()                                         # membership revoked after a roster was built
    with pytest.raises(ApiError):
        asyncio.run(virtual.resolve(aid, "bob", can_read))
    with pytest.raises(ApiError):
        asyncio.run(virtual.resolve("ag_01J", "bob", can_read))   # not a project agent id at all
    assert len(calls) == 3                                         # the third never reached the checker


def test_prompt_composition_order_and_face_part_only_changes():
    proj = {"name": "Acme", "instructions": "Use plain words."}
    a = virtual.compose_prompt(proj, ["launch", "code"], extra="Answer in short lists.")
    assert a.index("Use plain words.") < a.index(virtual.FACE_GUIDANCE["code"]) \
        < a.index(virtual.FACE_GUIDANCE["launch"]) < a.index("Answer in short lists.")   # canonical face order
    b = virtual.compose_prompt(proj, ["launch"], extra="Answer in short lists.")
    head = b.split("\n\nThis project is a launch")[0]          # base, name, instructions: shared prefix
    assert a.startswith(head)
    with pytest.raises(ValueError):
        virtual.compose_prompt(proj, ["wizard"])


def test_face_vocabulary_matches_the_templates():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "packages"))
    from brain_core.scopes import project_templates as pt
    assert tuple(virtual.FACE_GUIDANCE) == pt.FACES


def test_no_agent_row_exists_for_a_virtual_agent():
    from assist.agents import consult
    # the virtual agent has no store row, so no roster or selector built from the store can list it
    assert virtual.is_project_agent(virtual.agent_id(PID))
    assert consult.consultable(None) == []


def test_mail_interface_default_maps_nothing():
    assert mail.NoProjectAddresses().resolve("support@project.example") is None
    a = mail.ProjectAddress("support@project.example", PID)
    assert a.reply_mode == "draft" and a.agent_id == ""

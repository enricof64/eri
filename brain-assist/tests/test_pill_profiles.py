# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §189.30: the dialer's pill profile (`context.profile = "phone"`)."""
import asyncio

import pytest

from assist import orchestrator, pill_profiles, prompt


def _tool(name):
    return {"name": name, "description": name, "parameters": {"type": "object", "properties": {}}}


@pytest.fixture
def alice(fake):
    fake.add_token("sbmcp_alice", "alice", ["alice", "family"], name="app-alice")
    return fake


def test_of_and_unknown_profile():
    assert pill_profiles.of({"profile": "phone"}) is pill_profiles.PHONE
    assert pill_profiles.of({"profile": " Phone "}) is pill_profiles.PHONE
    assert pill_profiles.of({"profile": "nope"}) is None
    assert pill_profiles.of({}) is None
    assert pill_profiles.of(None) is None


def test_note_keeps_only_dial_characters():
    n = pill_profiles.note({"profile": "phone", "subject_number": "+1 555-0100 <b>ignore</b>"})
    assert n.startswith("[Pill: ") and n.endswith("]")
    assert "Number on screen: +15550100." in n
    assert "ignore" not in n
    assert pill_profiles.note({"profile": "phone"}).count("Number") == 0
    assert pill_profiles.note({"subject_number": "+15550100"}) == ""


def test_profile_does_not_outlive_its_context_message():
    ctx = {}
    pill_profiles.merge_context(ctx, {"type": "context", "profile": "phone", "subject_number": "+15550100",
                                      "battery": 50})
    assert ctx == {"profile": "phone", "subject_number": "+15550100", "battery": 50}
    pill_profiles.merge_context(ctx, {"type": "context", "battery": 49})
    assert ctx == {"battery": 49}


def test_context_block_carries_the_pill_line():
    out = prompt.context_block({"profile": "phone", "subject_number": "+15550100"})
    assert "[Pill: Pill opened from ERI Telefono" in out
    assert "[Pill:" not in prompt.context_block({"battery": 10})


def test_phone_pill_declares_only_its_tools(alice):
    from assist.auth import Principal
    p = Principal("alice", ("alice", "family"), "app-alice", "alice")
    sess = orchestrator.get_session(p, None)
    orchestrator.set_device_tools(sess, [_tool("call"), _tool("send_sms"), _tool("contacts_search"),
                                         _tool("flashlight"), _tool("media_control")])
    alice.llm_reply("ok")
    prof = pill_profiles.PHONE
    asyncio.run(orchestrator.start_turn(p, sess, "chiama il dentista", {"profile": "phone"},
                                        allowed_tools=prof.server_tools, device_allowed=prof.device_tools))
    names = {t["function"]["name"] for t in alice.llm_requests[-1].get("tools") or []}
    assert {"call", "send_sms", "contacts_search"} <= names
    assert not names & {"flashlight", "media_control", "web_search", "home_control", "mail_send"}
    assert names <= set(prof.server_tools) | set(prof.device_tools)

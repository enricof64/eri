# SPDX-License-Identifier: MPL-2.0
"""SPEC §850.5: the lock-screen ask is a closed, read-only turn."""
from __future__ import annotations

from conftest import bearer
from assist import locked_ask
from assist.eval import policy as eval_policy

WRITE_TOOLS = ("calendar_add", "calendar_move", "task_add", "task_update", "remember", "journal_note",
               "home_control", "mail_send", "mail_reply", "send_sms", "call", "ops")


class _Res:
    def __init__(self, text):
        self.text = text
        self.device_actions = []


def _tok(fake, uid="erin"):
    fake.add_token("sbmcp_l", uid, [uid, "family"])
    return bearer("sbmcp_l")


def test_every_offered_tool_is_in_the_authoritative_read_only_list():
    for cat, tools in locked_ask.CATEGORY_TOOLS.items():
        for t in tools:
            assert t in eval_policy.READ_ONLY, (cat, t)


def test_no_write_tool_in_any_category():
    for tools in locked_ask.CATEGORY_TOOLS.values():
        for w in WRITE_TOOLS:
            assert w not in tools


def test_unknown_and_sensitive_categories_offer_nothing():
    assert locked_ask.tools_for(["acts", "security", "payments", "ALL", ""]) == ()
    assert locked_ask.tools_for(["low_risk"]) == locked_ask.CATEGORY_TOOLS["low_risk"]
    assert "ask_brain" not in locked_ask.tools_for(["low_risk"])
    assert "ask_brain" in locked_ask.tools_for(["low_risk", "personal"])


def test_requires_auth(client):
    assert client.post("/v1/app/locked-ask", json={"question": "who won?"}).status_code == 401


def test_no_allowed_category_is_needs_unlock_and_runs_no_turn(client, fake, monkeypatch):
    async def boom(*a, **k):
        raise AssertionError("no turn must run")
    monkeypatch.setattr(locked_ask.orchestrator, "start_turn", boom)
    r = client.post("/v1/app/locked-ask", json={"question": "my mail?", "categories": ["acts"]}, headers=_tok(fake))
    assert r.status_code == 200 and r.json() == {"answer": "", "needs_unlock": True}


def test_turn_is_read_only_closed_and_local(client, fake, monkeypatch):
    seen = {}

    async def fake_start_turn(p, sess, text, *a, **k):
        seen["text"], seen["k"] = text, k
        return _Res("Parigi.")
    monkeypatch.setattr(locked_ask.orchestrator, "start_turn", fake_start_turn)
    r = client.post("/v1/app/locked-ask", json={"question": "capitale della Francia?"}, headers=_tok(fake))
    assert r.json() == {"answer": "Parigi.", "needs_unlock": False}
    k = seen["k"]
    assert tuple(k["allowed_tools"]) == locked_ask.CATEGORY_TOOLS["low_risk"]
    assert k["device_allowed"] == () and k["channel"] == {"eval": True}
    assert k.get("model") is None and k.get("agent_id") is None and not k.get("deep")
    assert locked_ask.NEEDS_UNLOCK in k["context"]["channel_note"]


def test_marker_means_unlock_and_never_reaches_the_phone_as_text(client, fake, monkeypatch):
    async def fake_start_turn(p, sess, text, *a, **k):
        return _Res("[[NEEDS_UNLOCK]]")
    monkeypatch.setattr(locked_ask.orchestrator, "start_turn", fake_start_turn)
    r = client.post("/v1/app/locked-ask", json={"question": "manda un messaggio a Casey"}, headers=_tok(fake))
    assert r.json() == {"answer": "", "needs_unlock": True}


def test_session_is_not_kept(client, fake, monkeypatch):
    async def fake_start_turn(p, sess, text, *a, **k):
        return _Res("ok")
    monkeypatch.setattr(locked_ask.orchestrator, "start_turn", fake_start_turn)
    before = len(locked_ask.orchestrator.SESSIONS)
    client.post("/v1/app/locked-ask", json={"question": "ciao"}, headers=_tok(fake))
    assert len(locked_ask.orchestrator.SESSIONS) == before


def test_general_requires_auth(client):
    assert client.post("/v1/app/locked-general", json={"question": "who won?"}).status_code == 401


def test_general_is_closed_read_only_and_uses_the_locked_prompt(client, fake, monkeypatch):
    seen = {}

    async def fake_start_turn(p, sess, text, *a, **k):
        seen["k"] = k
        return _Res("Parigi.")
    monkeypatch.setattr(locked_ask.orchestrator, "start_turn", fake_start_turn)
    r = client.post("/v1/app/locked-general", json={"question": "capitale della Francia?", "categories": ["personal"]},
                    headers=_tok(fake))
    assert r.json() == {"answer": "Parigi.", "needs_unlock": False}
    k = seen["k"]
    # the caller cannot widen the set: the body has no categories and the server fixes low_risk
    assert tuple(k["allowed_tools"]) == locked_ask.CATEGORY_TOOLS["low_risk"]
    assert "ask_brain" not in k["allowed_tools"]
    assert k["prompt_variant"] == "locked"
    assert k["device_allowed"] == () and k["channel"] == {"eval": True}


def test_general_marker_means_unlock(client, fake, monkeypatch):
    async def fake_start_turn(p, sess, text, *a, **k):
        return _Res("[[NEEDS_UNLOCK]]")
    monkeypatch.setattr(locked_ask.orchestrator, "start_turn", fake_start_turn)
    r = client.post("/v1/app/locked-general", json={"question": "cosa ho in agenda"}, headers=_tok(fake))
    assert r.json() == {"answer": "", "needs_unlock": True}


def test_locked_prompt_is_registered_and_has_no_owner_slot():
    from assist import prompt
    assert "locked" in prompt.VARIANTS
    text = prompt.LOCKED.format(assistant="Nova")
    assert "Nova" in text and locked_ask.NEEDS_UNLOCK in text
    assert "{owner}" not in prompt.LOCKED and "user_id" not in prompt.LOCKED

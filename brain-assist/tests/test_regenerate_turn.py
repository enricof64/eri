# SPDX-License-Identifier: AGPL-3.0-only
"""Regenerate turn registration tests (SPEC §16.8)."""
import pytest

from conftest import bearer

from assist.errors import ApiError
from assist import turns

A = bearer("sbmcp_alice")


@pytest.fixture
def users(fake):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    return fake


def _new_conversation(client, fake):
    fake.llm_reply("Ok.")
    r = client.post("/v1/assist", json={"text": "domanda"}, headers=A)
    assert r.status_code == 200, r.text
    return r.json()["conversation_id"]


def test_regenerate_llm_timeout_ends_the_turn(client, fake, users, monkeypatch):
    """Regenerate with llm.timeout: turn registered, error status written."""
    cid = _new_conversation(client, fake)
    from assist import llm

    async def boom_chat(*a, **k):
        raise ApiError(504, "llm.timeout", "the model did not answer in time")

    monkeypatch.setattr(llm, "chat", boom_chat)
    async def boom_stream(*a, **k):
        raise ApiError(504, "llm.timeout", "the model did not answer in time")
        yield  # pragma: no cover

    monkeypatch.setattr(llm, "chat_stream", boom_stream)

    r = client.post(f"/v1/history/conversations/{cid}/regenerate", headers=A, json={})
    assert r.status_code >= 500, r.text

    # GET …/turn should return status "error" with turn_id starting with "regen-"
    r = client.get(f"/v1/history/conversations/{cid}/turn", headers=A)
    assert r.status_code == 200, r.text
    turn_data = r.json()
    assert turn_data["status"] == "error", f"Expected error status, got {turn_data}"
    assert turn_data["error"] == "llm.timeout", f"Expected llm.timeout error, got {turn_data['error']}"
    assert turn_data["turn_id"].startswith("regen-"), f"turn_id should start with regen-, got {turn_data['turn_id']}"

    # turns.running should be None
    assert turns.running(cid) is None


def test_regenerate_is_registered_while_running(client, fake, users, monkeypatch):
    """Regenerate turn is registered, visible via turns.running() and GET …/turn."""
    cid = _new_conversation(client, fake)
    from assist import orchestrator

    captured = {"run": None}

    async def gate_step(st, tools, on_delta):
        # Capture the running turn before returning
        captured["run"] = turns.running(cid)
        await on_delta("New answer.")
        return {"message": {"role": "assistant", "content": "New answer."},
                "ms": 1, "usage": {}, "first_token_ms": 1}

    monkeypatch.setattr(orchestrator, "_llm_step", gate_step)

    r = client.post(f"/v1/history/conversations/{cid}/regenerate", headers=A, json={})
    assert r.status_code == 200, r.text

    # The captured run should not be None
    assert captured["run"] is not None, "Turn should be registered while running"
    assert captured["run"].turn_id.startswith("regen-"), f"turn_id should start with regen-, got {captured['run'].turn_id}"

    # After the turn, turns.running should be None
    assert turns.running(cid) is None

    # GET …/turn should return status "done"
    r = client.get(f"/v1/history/conversations/{cid}/turn", headers=A)
    assert r.status_code == 200, r.text
    turn_data = r.json()
    assert turn_data["status"] == "done", f"Expected done status, got {turn_data}"

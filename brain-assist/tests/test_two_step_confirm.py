# SPDX-License-Identifier: AGPL-3.0-only
"""Two-step tools: the approval IS the confirmation (SPEC §47, 2026-10-14).

An agent with a propose/confirm pair asked «dimmi sì» in chat after the
preview, printed the confirmation token, then — the token gone from the next
turn — ran the preview again and asked again; only then the confirm step
reached the phone. Its approval card did not show in ERI Chat either, which
opens a chat with REST only. Generic: two servers, fictional people.
"""
import asyncio

import pytest

import fake_openapi
from conftest import bearer
from test_agent_resume import AGENTS, _approve, _messages, _setup, _wait_answer, phone  # noqa: F401
from test_openapi import ALICE, add_api, api_url, env  # noqa: F401 - fixtures

from assist import approvals, turns
from assist.mcp_client import registry
from assist.tools import ToolContext

H = bearer("sbmcp_alice")


@pytest.fixture(autouse=True)
def _no_sentence_model(monkeypatch):
    monkeypatch.setenv("APPROVAL_TEXT_TIMEOUT_S", "0")


def _tools():
    return {x.name: x for x in registry.tools_for(ALICE)}


def _run(tool, args, channel=None):
    return asyncio.run(_tools()[tool].handler(ToolContext(principal=ALICE, channel=channel or {}), args))


# ── what the model reads ────────────────────────────────────────────────────

def test_descriptions_say_the_approval_is_the_confirmation(client, fake, env, phone):  # noqa: F811
    add_api(client, env["url"] + "/twostep", name="Queue")
    t = _tools()
    assert t["oapi__queue__conferma_rimozione"].description.endswith(registry.APPROVAL_NOTE)
    assert t["oapi__queue__resume_download"].description.endswith(registry.APPROVAL_NOTE)
    assert t["oapi__queue__proponi_rimozione"].description.endswith(registry.PREVIEW_NOTE)
    assert "«yes»" not in t["oapi__queue__queue_status"].description


def test_preview_result_says_call_the_confirm_step_now(client, fake, env, phone):  # noqa: F811
    add_api(client, env["url"] + "/twostep", name="Queue")
    out = _run("oapi__queue__proponi_rimozione", {"item_id": "7"})
    data, note = out.rsplit("\n", 1)
    assert "tok-7" in data and "tok-7" not in note          # the token stays in the data block
    assert note.startswith("[Preview only") and "oapi__queue__conferma_rimozione" in note
    assert "IS the user's confirmation" in note and "never write the token" in note
    assert not phone.sent                                     # the preview asks nothing


def test_trusted_confirm_step_is_asked_in_chat(client, fake, env, phone):  # noqa: F811
    sid = add_api(client, env["url"] + "/twostep", name="Queue")
    r = client.patch(f"/v1/mcp/servers/{sid}/tools/conferma_rimozione", headers=H, json={"trusted": True})
    assert r.status_code == 200, r.text
    note = _run("oapi__queue__proponi_rimozione", {"item_id": "7"}).rsplit("\n", 1)[1]
    assert "WITHOUT an approval" in note and "after the user agrees" in note
    # in the continuation after an approval even a trusted write asks (§45.2)
    note = _run("oapi__queue__proponi_rimozione", {"item_id": "8"}, {"auto_resume": True}).rsplit("\n", 1)[1]
    assert "IS the user's confirmation" in note


def test_preview_without_a_known_confirm_step_gets_the_generic_line(client, fake, env, phone):  # noqa: F811
    add_api(client, env["url"] + "/twostep", name="Queue")
    note = _run("oapi__queue__remove_suspicious", {"item_id": "3"}).rsplit("\n", 1)[1]
    assert note.startswith("[Preview only") and "If the confirm step needs" in note


@pytest.mark.parametrize("spec", AGENTS[:1])
def test_preview_then_confirm_in_one_turn_asks_the_phone_once(client, fake, env, phone, spec):  # noqa: F811
    aid, *_ = _setup(client, env, spec)
    fake.llm_reply("", [("oapi__queue__proponi_rimozione", {"item_id": "7"})])
    fake.llm_reply("", [("oapi__queue__conferma_rimozione", {"token": "tok-7"})])
    fake.llm_reply("Removing «Some Film»: approve it on the phone.")
    d = client.post("/v1/assist", headers=H, json={"text": "remove the stalled one", "agent_id": aid,
                                                   "client": "chat"}).json()
    tool_msgs = [m["content"] for m in fake.llm_requests[-2]["messages"] if m["role"] == "tool"]
    assert "IS the user's confirmation" in tool_msgs[-1]
    assert len([s for s in phone.sent if (s["payload"] or {}).get("approval")]) == 1
    assert [c["op"] for c in fake_openapi.STATE.calls] == ["proponi_rimozione"]
    fake.llm_reply("Removed.")
    _approve(client, phone)
    _wait_answer(client, d["conversation_id"], "Removed.")
    assert fake_openapi.STATE.calls[-1]["op"] == "conferma_rimozione"


# ── the card in a chat opened without a socket ──────────────────────────────

@pytest.mark.parametrize("spec", AGENTS)
def test_pending_cards_of_a_conversation_over_rest(client, fake, env, phone, spec):  # noqa: F811
    aid, read, write, wargs = _setup(client, env, spec)
    fake.llm_reply("", [(write, wargs)])
    fake.llm_reply("Asked on the phone.")
    cid = client.post("/v1/assist", headers=H, json={"text": "do it", "agent_id": aid,
                                                     "client": "chat"}).json()["conversation_id"]
    r = client.get(f"/v1/history/conversations/{cid}/approvals", headers=H)
    assert r.status_code == 200, r.text
    cards = r.json()["results"]
    req = phone.sent[-1]["payload"]["approval"]
    assert [c["id"] for c in cards] == [req["id"]]
    c = cards[0]
    assert c["status"] == "pending" and c["agent"] == spec[2] and c["conversation_id"] == cid
    assert c["open_link"] == f"brain://chat/{cid}"
    assert c["can_approve"] is True and c["nonce"] == req["nonce"]       # approver token
    # another person sees nothing of it, even with the conversation id
    other = client.get(f"/v1/history/conversations/{cid}/approvals", headers=bearer("sbmcp_bob"))
    assert other.status_code == 200 and other.json()["results"] == []
    # a token of alice that cannot approve sees the card without the nonce
    fake.add_token("sbmcp_web", "alice", ["alice"], name="web-alice")
    web = client.get(f"/v1/history/conversations/{cid}/approvals", headers=bearer("sbmcp_web")).json()
    assert web["results"][0]["can_approve"] is False and "nonce" not in web["results"][0]
    # decided: gone
    fake.llm_reply("Done.")
    _approve(client, phone)
    _wait_answer(client, cid, "Done.")
    assert client.get(f"/v1/history/conversations/{cid}/approvals", headers=H).json()["results"] == []


# ── approved while the turn that asked is still writing ─────────────────────

def test_result_note_waits_for_the_running_turn(client, fake, env, phone):  # noqa: F811
    aid, read, write, wargs = _setup(client, env, AGENTS[0].values[0])
    fake.llm_reply("", [(write, wargs)])
    fake.llm_reply("Asked on the phone.")
    cid = client.post("/v1/assist", headers=H, json={"text": "do it", "agent_id": aid,
                                                     "client": "chat"}).json()["conversation_id"]
    aid_req = phone.sent[-1]["payload"]["approval"]["id"]
    run = turns.TurnRun("t-busy", "alice", "chat", "busy")
    run.conversation_id = cid
    run.background = True
    turns._RUNS[cid] = run
    before = len(_messages(client, cid))
    row = approvals.get(aid_req)

    async def scenario():
        ok, _, _ = await registry.execute_approved(row)
        assert ok
        assert len(_messages(client, cid)) == before        # not in the middle of the turn
        await turns.finish(run, "done")
        for _ in range(200):
            await asyncio.sleep(0.02)
            if len(_messages(client, cid)) > before:
                return
    asyncio.run(scenario())
    notes = [m for m in _messages(client, cid) if m["kind"] == "mcp_approval"]
    assert len(notes) == 1 and notes[0]["content"].startswith("Done")


def test_owner_risk_read_on_a_preview_keeps_the_next_step_line(client, fake, env, phone):  # noqa: F811
    sid = add_api(client, env["url"] + "/twostep", name="Queue")
    r = client.patch(f"/v1/mcp/servers/{sid}/tools/proponi_rimozione", headers=H, json={"risk": "read"})
    assert r.status_code == 200, r.text
    tools = {t["name"]: t for t in client.get(f"/v1/mcp/servers/{sid}/tools", headers=H).json()["tools"]}
    assert tools["proponi_rimozione"]["risk_source"] == "owner" and tools["proponi_rimozione"]["preview"]
    assert not tools["queue_status"]["preview"] and not tools["conferma_rimozione"]["preview"]
    note = _run("oapi__queue__proponi_rimozione", {"item_id": "7"}).rsplit("\n", 1)[1]
    assert "IS the user's confirmation" in note
    # set to write by the owner: it asks the phone itself, no preview line
    client.patch(f"/v1/mcp/servers/{sid}/tools/proponi_rimozione", headers=H, json={"risk": "write"})
    assert "NOTHING has been executed" in _run("oapi__queue__proponi_rimozione", {"item_id": "9"})

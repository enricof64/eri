# SPDX-License-Identifier: AGPL-3.0-only
"""Interactive question cards (SPEC §22), the project's default agent and the
cross-conversation artifact list used by the chat apps' side panel.

Fictional users only: `alice` and `bob` (separate tokens, no shared scope).
"""
import json

import pytest

from conftest import bearer

from assist import ask_user, orchestrator
from assist.agents import service as agents
from assist.artifacts.store import store as art_store

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")

QUESTIONS = [
    {"title": "Format", "question": "Which format should the report use?",
     "options": [{"label": "PDF", "description": "fixed layout"}, {"label": "Markdown"}],
     "allow_other": False},
    {"title": "Sections", "question": "Which sections do you want?",
     "options": [{"label": "Summary"}, {"label": "Charts"}, {"label": "Tables"}],
     "multi": True},
]


@pytest.fixture
def users(fake):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    agents.store()._rows("DELETE FROM agents")
    art_store()._conn().execute("DELETE FROM artifacts").connection.commit()
    return fake


def offered(fake, i=-1):
    return [t["function"]["name"] for t in fake.llm_requests[i].get("tools") or []]


def ask_turn(client, fake, questions=None, text="prepare the quarterly report", **body):
    fake.llm_reply("Two quick questions first.",
                   tool_calls=[("ask_user", {"questions": questions or QUESTIONS})])
    r = client.post("/v1/assist", json={"text": text, "client": "chat", **body}, headers=A)
    assert r.status_code == 200, r.text
    return r.json()


def test_text_before_the_question_card_is_not_also_an_interim_step(users, client):
    """2026-12-10: the paragraph written with `ask_user` was stored as an interim `text` step AND as the final
    text, so ERI Chat showed it twice. It is the final text only."""
    body = ask_turn(client, users)
    assert body["text"] == "Two quick questions first."
    assert not [s for s in body.get("steps") or [] if s.get("kind") == "text"]


# ── pure helpers ────────────────────────────────────────────────────────────

def test_normalise_cleans_and_limits():
    ask = ask_user.normalise({"questions": [{"question": "  Pick   one ", "options": [
        "Red", {"label": "Red"}, {"label": "Blue", "description": "x" * 500}, {"nope": 1}]}]})
    assert ask["id"].startswith("ask_")
    [q] = ask["questions"]
    assert q["question"] == "Pick one" and q["title"] == "1"
    assert [o["label"] for o in q["options"]] == ["Red", "Blue"]      # duplicates dropped
    assert len(q["options"][1]["description"]) == ask_user.DESCRIPTION_CHARS
    assert q["allow_other"] is True and q["multi"] is False
    with pytest.raises(ask_user.AskInvalid):
        ask_user.normalise({"questions": []})
    with pytest.raises(ask_user.AskInvalid):
        ask_user.normalise({"questions": [{"question": "q", "options": ["one"], "allow_other": False}]})
    with pytest.raises(ask_user.AskInvalid):
        ask_user.normalise({"questions": [{"question": "q", "options": ["a", "b"]}] * 9})
    eight = ask_user.normalise({"questions": [{"question": "q", "options": ["a", "b"]}] * 8})
    assert len(eight["questions"]) == 8 and all(q["allow_other"] for q in eight["questions"])


def test_answer_text_is_one_line_per_question():
    a = ask_user.parse_answer({"ask_id": "ask_1", "answers": [
        {"title": "Format", "selected": ["PDF"]},
        {"title": "Sections", "selected": ["Summary", "Charts"], "other": "an appendix"},
        {"title": "Tone", "selected": []}]})
    assert ask_user.answer_text(a) == "Format: PDF\nSections: Summary, Charts, an appendix\nTone: —"
    assert ask_user.answer_text({"ask_id": "x", "answers": [], "cancelled": True}).startswith("(")
    assert ask_user.parse_answer({"answers": [{"title": "x"}]}) is None    # no ask id
    assert ask_user.parse_answer("nope") is None


def test_tool_description_is_short_and_stable():
    # the tool block is part of the cached prompt prefix: keep it small
    assert len(ask_user.DESCRIPTION) < 300
    assert json.dumps(ask_user.TOOL.schema()) == json.dumps(ask_user.TOOL.schema())


# ── the turn ────────────────────────────────────────────────────────────────

def test_ask_ends_the_turn_and_is_stored(client, users):
    res = ask_turn(client, users)
    assert len(users.llm_requests) == 1                 # no second model step
    assert offered(users)[-5:] == ["create_office_file", "send_file", "ask_user", "timer",
                                  "follow_up"]
    ask = res["ask"]
    assert ask["id"].startswith("ask_") and [q["title"] for q in ask["questions"]] == ["Format", "Sections"]
    assert res["text"] == "Two quick questions first."
    cid = res["conversation_id"]
    msgs = client.get(f"/v1/history/conversations/{cid}", headers=A).json()["messages"]
    assert msgs[-1]["role"] == "assistant" and msgs[-1]["ask"] == ask
    assert msgs[-1]["id"] == res["message_id"]


def test_answer_continues_the_turn_with_structured_text(client, users):
    res = ask_turn(client, users)
    cid, ask = res["conversation_id"], res["ask"]
    users.llm_reply("Great: a PDF with summary and charts.")
    r = client.post("/v1/assist", json={
        "text": "whatever the client wrote", "client": "chat", "conversation_id": cid,
        "session_id": res["session_id"],
        "ask_answer": {"ask_id": ask["id"], "answers": [
            {"title": "Format", "selected": ["PDF"]},
            {"title": "Sections", "selected": ["Summary", "Charts"], "other": ""}]}}, headers=A)
    assert r.status_code == 200, r.text
    # the model sees the server's text, built from the structured answer
    last_user = [m for m in users.llm_requests[-1]["messages"] if m["role"] == "user"][-1]
    assert last_user["content"].endswith("Format: PDF\nSections: Summary, Charts")
    # and the earlier ask_user call with its result is still in the context
    calls = [c["function"]["name"] for m in users.llm_requests[-1]["messages"]
             for c in (m.get("tool_calls") or [])]
    assert "ask_user" in calls
    msgs = client.get(f"/v1/history/conversations/{cid}", headers=A).json()["messages"]
    user_msg = msgs[-2]
    assert user_msg["content"] == "Format: PDF\nSections: Summary, Charts"
    assert user_msg["ask_answer"]["ask_id"] == ask["id"]
    assert "ask" not in msgs[-1]


def test_card_answered_after_the_app_was_closed(client, users):
    """A new session (app restarted): the context is rebuilt from the archive,
    and the archived card reaches the model as text."""
    res = ask_turn(client, users)
    cid, ask = res["conversation_id"], res["ask"]
    orchestrator.SESSIONS.clear()
    users.llm_reply("Noted.")
    r = client.post("/v1/assist", json={
        "text": "", "client": "chat", "conversation_id": cid,
        "ask_answer": {"ask_id": ask["id"], "answers": [{"title": "Format", "selected": ["Markdown"]}]}},
        headers=A)
    assert r.status_code == 200, r.text
    sent = users.llm_requests[-1]["messages"]
    assistant = [m for m in sent if m["role"] == "assistant"]
    assert any("Which format should the report use?" in (m.get("content") or "") for m in assistant)
    assert sent[-1]["content"].endswith("Format: Markdown")


def test_invalid_questions_go_back_to_the_model(client, users):
    users.llm_reply("", tool_calls=[("ask_user", {"questions": [{"question": "", "options": []}]})])
    users.llm_reply("Let me just do it.")
    r = client.post("/v1/assist", json={"text": "go", "client": "chat"}, headers=A)
    res = r.json()
    assert "ask" not in res and res["text"] == "Let me just do it."
    tool_msg = [m for m in users.llm_requests[-1]["messages"] if m["role"] == "tool"][-1]
    assert tool_msg["content"].startswith("Questions NOT shown")


def test_only_chat_clients_get_the_tool(client, users):
    users.llm_reply("hi")
    client.post("/v1/assist", json={"text": "hello", "client": "quick"}, headers=A)
    assert "ask_user" not in offered(users)
    users.llm_reply("hi")
    client.post("/v1/assist", json={"text": "hello", "client": "chat"}, headers=A)
    assert offered(users)[-3:] == ["ask_user", "timer", "follow_up"]


def test_ws_done_carries_the_ask_and_the_answer_goes_over_ws(client, users):
    with client.websocket_connect("/v1/assist/ws", headers=A) as ws:
        ws.send_json({"type": "hello", "tts": False, "client": "chat"})
        assert ws.receive_json()["type"] == "ready"
        users.llm_reply("", tool_calls=[("ask_user", {"questions": QUESTIONS[:1]})])
        ws.send_json({"type": "text", "turn_id": "t1", "text": "report please"})
        while (m := ws.receive_json())["type"] != "done":
            pass
        assert m["ask"]["questions"][0]["title"] == "Format" and m["expect_followup"] is True
        cid = m["conversation_id"]
        users.llm_reply("PDF it is.")
        ws.send_json({"type": "text", "turn_id": "t2", "text": "Format: PDF", "conversation_id": cid,
                      "ask_answer": {"ask_id": m["ask"]["id"],
                                     "answers": [{"title": "Format", "selected": ["PDF"]}]}})
        while (m2 := ws.receive_json())["type"] != "done":
            pass
        assert "ask" not in m2
    msgs = client.get(f"/v1/history/conversations/{cid}", headers=A).json()["messages"]
    assert msgs[-2]["ask_answer"]["answers"][0]["selected"] == ["PDF"]


# ── project default agent ───────────────────────────────────────────────────

def test_project_default_agent_starts_new_chats(client, users):
    ag = client.post("/v1/agents", json={"name": "Planner", "instructions": "Plan trips."}, headers=A).json()
    pr = client.post("/v1/history/projects", json={"name": "Trip", "default_agent_id": ag["id"]},
                     headers=A).json()
    assert pr["default_agent_id"] == ag["id"]
    conv = client.post("/v1/history/conversations", json={"project_id": pr["id"]}, headers=A).json()
    assert conv["agent_id"] == ag["id"]
    # an explicit "none" keeps the plain assistant
    plain = client.post("/v1/history/conversations", json={"project_id": pr["id"], "agent_id": "none"},
                        headers=A).json()
    assert plain["agent_id"] is None
    # cleared
    pr2 = client.patch(f"/v1/history/projects/{pr['id']}", json={"default_agent_id": None}, headers=A).json()
    assert pr2["default_agent_id"] is None
    assert client.post("/v1/history/conversations", json={"project_id": pr["id"]},
                       headers=A).json()["agent_id"] is None
    # someone else's agent cannot be set
    other = client.post("/v1/agents", json={"name": "Bob's", "instructions": "x"}, headers=B).json()
    r = client.patch(f"/v1/history/projects/{pr['id']}", json={"default_agent_id": other["id"]}, headers=A)
    assert r.status_code == 404


def test_deleted_default_agent_is_ignored(client, users):
    ag = client.post("/v1/agents", json={"name": "Temp", "instructions": "x"}, headers=A).json()
    pr = client.post("/v1/history/projects", json={"name": "P", "default_agent_id": ag["id"]}, headers=A).json()
    assert client.delete(f"/v1/agents/{ag['id']}", headers=A).status_code in (200, 204)
    conv = client.post("/v1/history/conversations", json={"project_id": pr["id"]}, headers=A)
    assert conv.status_code == 201 and conv.json()["agent_id"] is None


# ── list: running flag, artifacts across conversations ──────────────────────

def test_conversation_rows_say_whether_a_turn_is_running(client, users):
    res = ask_turn(client, users)
    rows = client.get("/v1/history/conversations", headers=A).json()["results"]
    row = next(r for r in rows if r["id"] == res["conversation_id"])
    assert row["running"] is False


def test_artifacts_listed_across_conversations(client, users):
    made = []
    for title in ("First", "Second"):
        users.llm_reply("", tool_calls=[("artifact", {"action": "create", "type": "markdown",
                                                      "title": title, "content": f"# {title}"})])
        users.llm_reply("ok")
        made.append(client.post("/v1/assist", json={"text": title, "client": "chat"}, headers=A).json())
    users.llm_reply("", tool_calls=[("artifact", {"action": "create", "type": "markdown",
                                                  "title": "Bob's", "content": "# hidden"})])
    users.llm_reply("ok")
    client.post("/v1/assist", json={"text": "x", "client": "chat"}, headers=B)
    d = client.get("/v1/artifacts", headers=A).json()
    assert [a["title"] for a in d["results"]] == ["Second", "First"]       # newest first, only mine
    assert d["results"][0]["conversation_id"] == made[1]["conversation_id"]
    assert "conversation_title" in d["results"][0] and d["next_before"] is None
    page = client.get("/v1/artifacts?limit=1", headers=A).json()
    assert len(page["results"]) == 1 and page["next_before"] is not None
    rest = client.get(f"/v1/artifacts?limit=1&before={page['next_before']}", headers=A).json()
    assert [a["title"] for a in rest["results"]] == ["First"]
    # a deleted conversation hides its artifacts
    client.delete(f"/v1/history/conversations/{made[0]['conversation_id']}", headers=A)
    assert [a["title"] for a in client.get("/v1/artifacts", headers=A).json()["results"]] == ["Second"]


def test_history_context_includes_the_card_text():
    text = ask_user.as_text({"questions": [{"question": "Which one?", "options": [{"label": "A"}]}]})
    assert "Which one? [A]" in text


# ── agent chats (regression 2026-10-13) ─────────────────────────────────────
# ERI Chat (client "chat") with an agent whose tool list does not name
# `ask_user` (e.g. imported from Open WebUI: ask_brain, web_search,
# oapi__media__*): the card was OFFERED (client rule) but REFUSED at execution
# (agent allowlist), `tool.not_offered`, and the model fell back to text.

MEDIA_TOOLS = ["ask_brain", "remember", "journal_note", "web_search", "read_url", "oapi__media__*"]


def _agent(client, tools=MEDIA_TOOLS):
    r = client.post("/v1/agents", json={"name": "ERI media", "instructions": "Media library.",
                                        "tools": tools}, headers=A)
    assert r.status_code == 201, r.text
    return r.json()


def test_agent_chat_from_eri_chat_shows_the_card(client, users):
    a = _agent(client)
    with client.websocket_connect("/v1/assist/ws", headers=A) as ws:
        ws.send_json({"type": "hello", "tts": False, "client": "chat"})
        assert ws.receive_json()["type"] == "ready"
        users.llm_reply("", tool_calls=[("ask_user", {"questions": QUESTIONS[:1]})])
        ws.send_json({"type": "text", "turn_id": "t1", "text": "scarica un film",
                      "agent_id": a["id"]})
        while (m := ws.receive_json())["type"] != "done":
            pass
    assert "ask_user" in offered(users)
    assert m.get("ask") and m["ask"]["questions"][0]["title"] == "Format"
    assert m["expect_followup"] is True
    tools = m.get("timings", {}).get("tools") or []
    assert not any(t.get("err") == "tool.not_offered" for t in tools), tools
    # the agent's tool note names the card, so the model is not told to avoid it
    note = [x for x in users.llm_requests[-1]["messages"] if x["role"] == "user"][-1]["content"]
    assert "ask_user" in note and "question cards" in note


def test_agent_chat_rest_shows_the_card(client, users):
    a = _agent(client, tools=["web_search"])
    res = ask_turn(client, users, agent_id=a["id"])
    assert res["ask"]["questions"][0]["title"] == "Format"
    assert "ask_user" in offered(users)


def test_agent_chat_on_a_client_without_cards_never_mentions_it(client, users):
    a = _agent(client)
    users.llm_reply("ok")
    r = client.post("/v1/assist", json={"text": "hello", "client": "quick", "agent_id": a["id"]},
                    headers=A)
    assert r.status_code == 200, r.text
    assert "ask_user" not in offered(users)
    sent = json.dumps(users.llm_requests[-1]["messages"])
    assert "ask_user" not in sent


def test_agents_may_still_list_ask_user_literally(client, users):
    a = _agent(client, tools=["web_search", "ask_user"])
    assert a["tools"] == ["web_search", "ask_user"]
    cat = client.get("/v1/agents/tools", headers=A).json()["tools"]
    assert "ask_user" not in [t["name"] for t in cat]      # an output channel, not a toggle


# ── busy offer: local lane full → «API model?» card (busy_offer.py) ─────────

@pytest.fixture
def busy(monkeypatch, users):
    from assist import busy_offer, llm
    from assist.errors import ApiError

    async def admit(priority):
        if llm.BUSY_OFFER.get():
            raise ApiError(503, "llm.busy_offer", "busy")
        return False
    monkeypatch.setattr(llm, "_admit", admit)
    monkeypatch.setattr(busy_offer, "fallback_model", lambda: "fb-model")
    monkeypatch.setattr(busy_offer, "permitted", lambda who, scope: True)
    monkeypatch.setattr(busy_offer, "eligible", lambda who, scope, cards, model: cards and model != "fb-model")
    return users


def _busy_answer(client, res, label):
    return client.post("/v1/assist", json={
        "text": "ignored", "client": "chat", "conversation_id": res["conversation_id"],
        "session_id": res["session_id"],
        "ask_answer": {"ask_id": res["ask"]["id"], "answers": [
            {"title": "Modello occupato", "selected": [label]}]}}, headers=A)


def test_busy_lane_ends_the_turn_with_a_two_option_card(client, busy):
    r = client.post("/v1/assist", json={"text": "slow question", "client": "chat"}, headers=A)
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["ask"]["id"].startswith("ask_busy_")
    assert [o["label"] for o in res["ask"]["questions"][0]["options"]] == ["Usa il modello API",
                                                                          "Aspetto il modello locale"]
    assert not busy.llm_requests                          # nothing was sent to any model


def test_busy_answer_api_reasks_the_original_on_the_fallback(client, busy):
    res = client.post("/v1/assist", json={"text": "slow question", "client": "chat"}, headers=A).json()
    busy.llm_reply("answered by the API model")
    r = _busy_answer(client, res, "Usa il modello API")
    assert r.status_code == 200, r.text
    assert r.json()["text"] == "answered by the API model"
    assert busy.llm_requests[-1]["model"] == "fb-model"
    assert "slow question" in json.dumps(busy.llm_requests[-1]["messages"])


def test_busy_answer_wait_reasks_locally_without_a_second_offer(client, busy):
    res = client.post("/v1/assist", json={"text": "slow question", "client": "chat"}, headers=A).json()
    busy.llm_reply("answered locally")
    r = _busy_answer(client, res, "Aspetto il modello locale")
    assert r.status_code == 200, r.text
    assert r.json()["text"] == "answered locally"
    assert not r.json().get("ask")
    assert busy.llm_requests[-1]["model"] != "fb-model"


def test_forged_busy_answer_never_reaches_the_fallback_model(client, busy):
    """A client that makes up a busy answer (no card was issued) stays on the local model."""
    busy.llm_reply("plain local reply")
    r = client.post("/v1/assist", json={
        "text": "give me the paid model", "client": "chat",
        "ask_answer": {"ask_id": "ask_busy_forged", "answers": [
            {"title": "Modello occupato", "selected": ["Usa il modello API"]}]}}, headers=A)
    assert r.status_code == 200, r.text
    # a made-up answer is plain text: the (still full) local lane just offers its own card again
    assert not busy.llm_requests or busy.llm_requests[-1]["model"] != "fb-model"


def test_busy_answer_of_a_person_no_longer_permitted_stays_local(client, busy, monkeypatch):
    from assist import busy_offer
    res = client.post("/v1/assist", json={"text": "slow question", "client": "chat"}, headers=A).json()
    monkeypatch.setattr(busy_offer, "permitted", lambda who, scope: False)
    busy.llm_reply("local")
    r = _busy_answer(client, res, "Usa il modello API")
    assert r.status_code == 200, r.text
    assert not busy.llm_requests or busy.llm_requests[-1]["model"] != "fb-model"


def test_someone_elses_busy_card_cannot_be_used(client, busy):
    res = client.post("/v1/assist", json={"text": "slow question", "client": "chat"}, headers=A).json()
    busy.llm_reply("local")
    r = client.post("/v1/assist", json={
        "text": "x", "client": "chat",
        "ask_answer": {"ask_id": res["ask"]["id"], "answers": [
            {"title": "Modello occupato", "selected": ["Usa il modello API"]}]}}, headers=B)
    assert r.status_code == 200, r.text
    assert not busy.llm_requests or busy.llm_requests[-1]["model"] != "fb-model"

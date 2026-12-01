# SPDX-License-Identifier: AGPL-3.0-only
"""A second opinion inside ERI Chat (SPEC §193.2): another model — an API model of the person's — gives an
independent opinion on the conversation; the answer joins the chat labelled with the model's name, the
conversation's own model is untouched, the cost is recorded, nothing happens until the person asks.
Fictional data only (owner `erin`)."""
import json

import pytest

from assist import paid_models
from assist.history import service as history
from conftest import bearer
from test_code import APP, code_env  # noqa: F401 (fixture)
from test_code_p3 import _add_model, _add_provider, paid_env  # noqa: F401 (fixtures)


@pytest.fixture
def chat(client, code_env, paid_env, fake):  # noqa: F811
    pid = _add_provider(client).json()["id"]
    assert _add_model(client, pid).status_code == 200
    mid = f"{pid}/claude-test-1"
    return {"pid": pid, "mid": mid}


def _conversation(client):
    """A conversation of erin with one exchange, through the store."""
    st = history.store()
    conv = st.create_conversation("erin", "chat", title="Piano vacanze")
    cid = conv["id"]
    u = st.add_message(cid, "user", "Dove vado a maggio, al mare o in montagna?", None, channel="chat")
    st.add_message(cid, "assistant", "Al mare: maggio è tranquillo e l'acqua inizia a scaldarsi.", u["id"], channel="chat")
    return cid


def _llm(fake, answer="Concordo, ma controllerei il meteo.", usage=(1200, 80)):
    fake.llm_queue.append({"choices": [{"message": {"role": "assistant", "content": answer},
                                        "finish_reason": "stop"}],
                           "usage": {"prompt_tokens": usage[0], "completion_tokens": usage[1]}})


def test_the_answer_joins_the_chat_labelled_and_costed(client, chat, fake):
    cid = _conversation(client)
    _llm(fake)
    r = client.post(f"/v1/history/conversations/{cid}/second-opinion", headers=APP,
                    json={"model": chat["mid"], "question": "Sei d'accordo?"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["model"] == chat["mid"] and out["label"] == "claude-test-1"
    assert out["text"].startswith("**Second opinion · ") and "Concordo, ma controllerei il meteo." in out["text"]
    # what the other model was shown: the conversation and the question, nothing else of the person
    sent = fake.llm_requests[-1]
    assert sent["model"] == chat["mid"]
    blob = json.dumps(sent["messages"])
    assert "Dove vado a maggio" in blob and "Sei d'accordo?" in blob
    # the message is in the conversation, with the model recorded
    msgs = history.store().branch(cid, history.store().get_conversation(cid)["current_leaf_id"])
    last = msgs[-1]
    assert last["role"] == "assistant" and "Second opinion" in last["content"]
    meta = json.loads(last["meta"]) if isinstance(last["meta"], str) else last["meta"]
    assert meta["kind"] == "second_opinion" and meta["model"] == chat["mid"]
    # the cost is the conversation's paid usage: 1200 in * 3/M + 80 out * 15/M
    u = client.get(f"/v1/models/paid/usage?ref={cid}", headers=APP).json()
    assert u["by_model"][0]["model"] == chat["mid"] and abs(u["total"]["amount"] - 0.0048) < 1e-6


def test_the_conversations_own_model_is_untouched(client, chat, fake):
    cid = _conversation(client)
    before = history.store().get_conversation(cid)
    _llm(fake)
    assert client.post(f"/v1/history/conversations/{cid}/second-opinion", headers=APP,
                       json={"model": chat["mid"]}).status_code == 200
    after = history.store().get_conversation(cid)
    assert after.get("model") == before.get("model")


def test_only_an_api_model_of_yours(client, chat, fake):
    cid = _conversation(client)
    _llm(fake)
    for bad in ("eri-nothink", "no-such-model", "locale-1-high"):
        r = client.post(f"/v1/history/conversations/{cid}/second-opinion", headers=APP, json={"model": bad})
        assert r.status_code == 422 and r.json()["error"]["code"] == "advisor.model", (bad, r.text)


def test_someone_elses_conversation_is_a_404_and_costs_nothing(client, chat, fake):
    cid = _conversation(client)
    _llm(fake)
    r = client.post(f"/v1/history/conversations/{cid}/second-opinion", headers=bearer("sbmcp_cleo"),
                    json={"model": chat["mid"]})
    assert r.status_code == 404
    assert fake.llm_requests == [] and len(fake.llm_queue) == 1          # the model was never asked


def test_a_used_up_budget_stops_it_before_the_model(client, chat, fake):
    cid = _conversation(client)
    _llm(fake)
    paid_models._q("INSERT INTO paid_usage (ts, user_id, model, provider_id, source, ref, input, output, amount, "
                   "currency) VALUES (strftime('%s','now'),'erin',?,?,?,?,0,0,999,'USD')",
                   (chat["mid"], chat["pid"], "test", "x"))
    r = client.post(f"/v1/history/conversations/{cid}/second-opinion", headers=APP, json={"model": chat["mid"]})
    assert r.status_code == 402 and r.json()["error"]["code"] == "models.budget_exceeded"
    assert fake.llm_requests == []


def test_an_empty_conversation_has_nothing_to_judge(client, chat, fake):
    conv = history.store().create_conversation("erin", "chat", title="vuota")
    _llm(fake)
    r = client.post(f"/v1/history/conversations/{conv['id']}/second-opinion", headers=APP, json={"model": chat["mid"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "advisor.empty"


def test_a_model_failure_adds_nothing_and_costs_nothing(client, chat, fake, monkeypatch):
    from assist import llm
    from assist.errors import ApiError

    async def boom(*a, **kw):
        raise ApiError(502, "llm.error", "LiteLLM HTTP 500")

    monkeypatch.setattr(llm, "chat", boom)
    cid = _conversation(client)
    r = client.post(f"/v1/history/conversations/{cid}/second-opinion", headers=APP, json={"model": chat["mid"]})
    assert r.status_code == 502
    leaf = history.store().get_conversation(cid)["current_leaf_id"]
    assert "Second opinion" not in history.store().get_message(leaf)["content"]
    assert client.get(f"/v1/models/paid/usage?ref={cid}", headers=APP).json()["total"]["amount"] == 0


def test_the_whole_chat_is_seen_not_only_the_last_turns(client, chat, fake):
    """A long chat: every message of the branch is shown (numbered), none cut at 3500 characters."""
    st = history.store()
    conv = st.create_conversation("erin", "chat", title="Lunga")
    cid, parent = conv["id"], None
    for i in range(30):
        u = st.add_message(cid, "user", f"domanda numero {i} " + "x" * 5000 if i == 0 else f"domanda numero {i}", parent, channel="chat")
        a = st.add_message(cid, "assistant", f"risposta numero {i}", u["id"], channel="chat")
        parent = a["id"]
    _llm(fake)
    r = client.post(f"/v1/history/conversations/{cid}/second-opinion", headers=APP, json={"model": chat["mid"]})
    assert r.status_code == 200, r.text
    blob = json.dumps(fake.llm_requests[-1]["messages"])
    assert "domanda numero 0 " in blob and "risposta numero 29" in blob and "[#60]" in blob
    assert "x" * 5000 in blob                                        # one long message is not cut at 3500


def test_attachment_text_is_shown_and_tools_read_the_chat(client, chat, fake):
    """A stored text attachment's extracted text joins the context; the model can look things up with its tools."""
    from assist import attachment_files
    cid = _conversation(client)
    st = history.store()
    aid = attachment_files.new_id()
    assert attachment_files.put(aid, b"Preventivo idraulico: totale 1.234 euro, IVA esclusa.")
    u = st.add_message(cid, "user", "Ecco il preventivo", st.get_conversation(cid)["current_leaf_id"], channel="chat")
    st.add_attachments(u["id"], cid, [{"att_id": aid, "name": "preventivo.txt", "mime": "text/plain", "size": 50,
                                       "kind": "text", "stored": True}], trusted=True)
    st.add_message(cid, "assistant", "Ricevuto.", u["id"], channel="chat")
    fake.llm_queue.append({"choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "search_chat", "arguments": json.dumps({"query": "maggio"})}}]},
        "finish_reason": "tool_calls"}], "usage": {"prompt_tokens": 500, "completion_tokens": 20}})
    _llm(fake, "Il preventivo è alto.", usage=(700, 40))
    r = client.post(f"/v1/history/conversations/{cid}/second-opinion", headers=APP, json={"model": chat["mid"]})
    assert r.status_code == 200, r.text
    first, second = fake.llm_requests[-2], fake.llm_requests[-1]
    assert "totale 1.234 euro" in json.dumps(first["messages"])        # the extracted text, not the file name only
    tool_msg = [m for m in second["messages"] if m.get("role") == "tool"][0]
    seen = json.dumps(tool_msg["content"])
    assert "maggio" in seen and "[#1]" in seen
    assert "Il preventivo è alto." in r.json()["text"]
    # both rounds are costed: 1200 in, 60 out
    u = client.get(f"/v1/models/paid/usage?ref={cid}", headers=APP).json()
    assert abs(u["total"]["amount"] - (1200 * 3 + 60 * 15) / 1e6) < 1e-6


def test_the_model_is_told_today_s_date(client, chat, fake):
    import datetime
    cid = _conversation(client)
    _llm(fake)
    assert client.post(f"/v1/history/conversations/{cid}/second-opinion", headers=APP,
                       json={"model": chat["mid"]}).status_code == 200
    assert f"Today is {datetime.date.today().isoformat()}" in json.dumps(fake.llm_requests[-1]["messages"])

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
    assert out["model"] == chat["mid"] and out["label"].endswith(" - API")
    assert out["text"].startswith("**Secondo parere · ") and "Concordo, ma controllerei il meteo." in out["text"]
    # what the other model was shown: the conversation and the question, nothing else of the person
    sent = fake.llm_requests[-1]
    assert sent["model"] == chat["mid"]
    blob = json.dumps(sent["messages"])
    assert "Dove vado a maggio" in blob and "Sei d'accordo?" in blob
    # the message is in the conversation, with the model recorded
    msgs = history.store().branch(cid, history.store().get_conversation(cid)["current_leaf_id"])
    last = msgs[-1]
    assert last["role"] == "assistant" and "Secondo parere" in last["content"]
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
    assert "Secondo parere" not in history.store().get_message(leaf)["content"]
    assert client.get(f"/v1/models/paid/usage?ref={cid}", headers=APP).json()["total"]["amount"] == 0

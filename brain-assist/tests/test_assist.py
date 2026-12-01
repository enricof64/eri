# SPDX-License-Identifier: AGPL-3.0-only
import json


from conftest import bearer

TIMER = {"name": "set_timer", "description": "timer",
         "parameters": {"type": "object", "properties": {"seconds": {"type": "integer"}}},
         "risk": "low"}


def _tok(fake):
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    return bearer("sbmcp_e")


def test_plain_answer_one_llm_call(client, fake):
    h = _tok(fake)
    fake.llm_reply("Ciao Erin.")
    d = client.post("/v1/assist", json={"text": "ciao"}, headers=h).json()
    assert d["text"] == "Ciao Erin." and d["device_actions"] == []
    assert len(fake.llm_requests) == 1
    assert d["timings"]["steps"] == 1 and "total" in d["timings"]
    req = fake.llm_requests[0]
    assert req["model"] == "eri-tastiera"
    assert req["messages"][0]["role"] == "system"
    # niente ora nel prompt di sistema (prefisso stabile per la cache)
    assert "ore " not in req["messages"][0]["content"].split("You are ERI")[0]


def test_server_tool_is_executed_and_fed_back(client, fake, mem_tasks):
    h = _tok(fake)
    mem_tasks([{"id": 7, "title": "Pagare la bolletta", "priority": 1}])
    fake.llm_reply("", [("task_list", {})])
    fake.llm_reply("Hai un task: pagare la bolletta.")
    d = client.post("/v1/assist", json={"text": "dimmi qualcosa"}, headers=h).json()
    assert d["text"].startswith("Hai un task")
    tool_msgs = [m for m in fake.llm_requests[1]["messages"] if m["role"] == "tool"]
    assert "Pagare la bolletta" in tool_msgs[0]["content"]
    assert d["timings"]["tools"][0]["name"] == "task_list"


def test_device_action_passthrough_and_resume(client, fake):
    h = _tok(fake)
    fake.llm_reply("", [("set_timer", {"seconds": 180})])
    d = client.post("/v1/assist", json={"text": "timer di 3 minuti", "device_tools": [TIMER]},
                    headers=h).json()
    assert d["device_actions"][0]["name"] == "set_timer"
    assert d["device_actions"][0]["args"] == {"seconds": 180}
    assert d["device_actions"][0]["risk"] == "low"
    assert d["awaiting"] == [d["device_actions"][0]["id"]]
    # il telefono non e' stato "eseguito" dal server: nessuna chiamata HTTP a terzi
    assert not [c for c in fake.calls if c.url.host not in ("mem0", "llm")]
    fake.llm_reply("Timer avviato.")
    d2 = client.post("/v1/assist/action_result", headers=h, json={
        "session_id": d["session_id"], "id": d["device_actions"][0]["id"], "ok": True,
        "result": {"started": True}}).json()
    assert d2["text"] == "Timer avviato."
    tool_msg = [m for m in fake.llm_requests[-1]["messages"] if m["role"] == "tool"][-1]
    # SPEC §39: what the phone returns is external data, in one block
    assert tool_msg["content"].startswith('<dati_esterni fonte="telefono · set_timer"')
    assert json.loads(tool_msg["content"].split("\n", 1)[1].rsplit("\n", 1)[0])["ok"] is True
    dbg = client.get(f"/v1/assist/debug/{d['session_id']}", headers=h).json()
    assert dbg["turns_in_history"] == 1 and dbg["pending_actions"] == []


def test_unexpected_action_result_409(client, fake):
    h = _tok(fake)
    fake.llm_reply("ok")
    sid = client.post("/v1/assist", json={"text": "ciao"}, headers=h).json()["session_id"]
    r = client.post("/v1/assist/action_result", headers=h,
                    json={"session_id": sid, "id": "nope", "ok": True})
    assert r.status_code == 409


def test_device_tool_cannot_shadow_server_tool(client, fake):
    h = _tok(fake)
    fake.llm_reply("ok")
    bad = dict(TIMER, name="home_control")
    d = client.post("/v1/assist", json={"text": "ciao", "device_tools": [bad]}, headers=h).json()
    dbg = client.get(f"/v1/assist/debug/{d['session_id']}", headers=h).json()
    assert "home_control" not in dbg["device_tools"]


def test_escalation_to_deep_model(client, fake):
    h = _tok(fake)
    fake.llm_reply("risposta ponderata")
    client.post("/v1/assist", json={"text": "pensaci bene: che ne dici?"}, headers=h)
    assert fake.llm_requests[0]["model"] == "eri-high"


def test_max_steps_forces_final_answer(client, fake):
    h = _tok(fake)
    for _ in range(5):
        fake.llm_reply("", [("weather_unknown_tool", {})])
    fake.llm_reply("basta strumenti")
    d = client.post("/v1/assist", json={"text": "ciao"}, headers=h).json()
    assert d["text"] == "basta strumenti"
    assert "tools" not in fake.llm_requests[-1]


def test_unknown_model_falls_back_to_default(client, fake):
    h = _tok(fake)
    fake.llm_reply("ok")
    client.post("/v1/assist", json={"text": "ciao", "model": "not-allowed-model"}, headers=h)
    assert fake.llm_requests[0]["model"] == "eri-tastiera"

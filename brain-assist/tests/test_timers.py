# SPDX-License-Identifier: AGPL-3.0-only
"""In-chat timers (SPEC §33): the `timer` tool, the phone's Clock timer behind
it (one alarm only), the REST API and the end notification.

Fictional users only: `alice` and `bob` (separate tokens, no shared scope).
"""
import json

import pytest

from conftest import bearer

from assist import timers
from assist.agents import service as agents

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")

SET_TIMER = {"name": "set_timer", "description": "Avvia un timer sul telefono.",
             "parameters": {"type": "object", "properties": {
                 "seconds": {"type": "integer"}, "label": {"type": "string"}}},
             "risk": "low"}


@pytest.fixture
def users(fake, monkeypatch):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    agents.store()._rows("DELETE FROM agents")
    c = timers.store()._conn()
    c.execute("DELETE FROM timers")
    c.commit()
    sent = []

    async def fake_notify(user_id, payload, channel=None, **kw):
        sent.append({"user": user_id, "payload": payload, "channel": channel, **kw})
    from assist import notify
    monkeypatch.setattr(notify, "notify", fake_notify)
    fake.notified = sent
    return fake


def offered(fake, i=-1):
    return [t["function"]["name"] for t in fake.llm_requests[i].get("tools") or []]


def start(client, fake, label="Pasta", seconds=540, headers=A, **body):
    fake.llm_reply("", tool_calls=[("timer", {"action": "start", "label": label, "seconds": seconds})])
    fake.llm_reply(f"Timer {label} avviato.")
    r = client.post("/v1/assist", json={"text": f"timer {label}", "client": "chat", **body},
                    headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def tool_msgs(fake, i=-1):
    return [m for m in fake.llm_requests[i]["messages"] if m["role"] == "tool"]


# ── offer ───────────────────────────────────────────────────────────────────

def test_offered_last_to_chat_and_whatsapp_not_to_voice(client, users):
    users.llm_reply("ciao")
    client.post("/v1/assist", json={"text": "ciao", "client": "chat"}, headers=A)
    assert offered(users)[-5:] == ["create_office_file", "send_file", "ask_user", "timer",
                                  "follow_up"]
    users.llm_reply("ciao")
    client.post("/v1/assist", json={"text": "ciao", "client": "assist", "device_tools": [SET_TIMER]},
                headers=A)
    names = offered(users)
    assert "timer" not in names and "set_timer" in names          # voice: the phone timer as before
    assert len(timers.DESCRIPTION) < 400


def test_set_timer_hidden_where_the_card_sets_it(client, users):
    users.llm_reply("ciao")
    client.post("/v1/assist", json={"text": "ciao", "client": "chat", "device_tools": [SET_TIMER]},
                headers=A)
    names = offered(users)
    assert "timer" in names and "set_timer" not in names


# ── web chat: no phone in the loop, the card is the timer ───────────────────

def test_start_without_phone_card_history_and_one_notification(client, users):
    res = start(client, users)
    [t] = res["timers"]
    assert t["label"] == "Pasta" and t["duration_s"] == 540 and t["state"] == "running"
    assert t["phone"] is None and 538 <= t["remaining_s"] <= 540
    assert abs(t["ends_at"] - t["started_at"] - 540) < 1
    assert res["device_actions"] == []
    assert "countdown card" in tool_msgs(users)[-1]["content"]
    cid = res["conversation_id"]
    msgs = client.get(f"/v1/history/conversations/{cid}", headers=A).json()["messages"]
    assert msgs[-1]["timers"][0]["id"] == t["id"] and msgs[-1]["timers"][0]["state"] == "running"
    assert msgs[-1]["timers"][0]["message_id"] == res["message_id"]
    # not due yet
    assert __import__("asyncio").run(timers.sweep(t["started_at"] + 100)) == 0
    # the end: ONE notification, to the person, linking the conversation
    assert __import__("asyncio").run(timers.sweep(t["ends_at"] + 1)) == 1
    assert __import__("asyncio").run(timers.sweep(t["ends_at"] + 2)) == 0      # never twice
    [n] = users.notified
    assert n["user"] == "alice" and n["category"] == "reminder" and n["source"] == "timer"
    assert n["payload"]["deep_link"] == f"brain://chat/{cid}" and "Pasta" in n["payload"]["title"]
    msgs = client.get(f"/v1/history/conversations/{cid}", headers=A).json()["messages"]
    assert msgs[-1]["timers"][0]["state"] == "done" and msgs[-1]["timers"][0]["remaining_s"] == 0


def test_invalid_length_goes_back_to_the_model(client, users):
    users.llm_reply("", tool_calls=[("timer", {"action": "start", "label": "x", "seconds": 0})])
    users.llm_reply("Quanto?")
    res = client.post("/v1/assist", json={"text": "timer", "client": "chat"}, headers=A).json()
    assert "timers" not in res
    assert tool_msgs(users)[-1]["content"].startswith("Timer NOT started")


def test_list_cancel_and_add_from_the_model(client, users):
    res = start(client, users)
    cid, sid = res["conversation_id"], res["session_id"]
    start(client, users, label="Riposo carne", seconds=300, conversation_id=cid, session_id=sid)
    users.llm_reply("", tool_calls=[("timer", {"action": "list"})])
    users.llm_reply("Due timer.")
    client.post("/v1/assist", json={"text": "che timer ho?", "client": "chat", "conversation_id": cid,
                                    "session_id": sid}, headers=A)
    out = tool_msgs(users)[-1]["content"]
    assert "«Pasta»" in out and "«Riposo carne»" in out
    users.llm_reply("", tool_calls=[("timer", {"action": "add", "label": "pasta", "seconds": 60})])
    users.llm_reply("Fatto.")
    r = client.post("/v1/assist", json={"text": "+1 min alla pasta", "client": "chat",
                                        "conversation_id": cid, "session_id": sid}, headers=A).json()
    assert r["timers"][0]["duration_s"] == 600
    users.llm_reply("", tool_calls=[("timer", {"action": "cancel", "label": "Riposo"})])
    users.llm_reply("Annullato.")
    r = client.post("/v1/assist", json={"text": "annulla il riposo", "client": "chat",
                                        "conversation_id": cid, "session_id": sid}, headers=A).json()
    assert r["timers"][0]["label"] == "Riposo carne" and r["timers"][0]["state"] == "cancelled"
    active = client.get(f"/v1/timers?conversation_id={cid}", headers=A).json()["timers"]
    assert [t["label"] for t in active] == ["Pasta"]


# ── phone in the loop: the Clock app rings, the card is a view ──────────────

def test_phone_sets_the_clock_timer_and_nothing_else_rings(client, users):
    users.llm_reply("", tool_calls=[("timer", {"action": "start", "label": "Pasta", "seconds": 540})])
    d = client.post("/v1/assist", json={"text": "timer pasta 9 minuti", "client": "chat",
                                        "device_tools": [SET_TIMER]}, headers=A).json()
    [a] = d["device_actions"]
    assert a["name"] == "set_timer"
    assert {k: a["args"][k] for k in ("seconds", "label")} == {"seconds": 540, "label": "Pasta"}
    # what an app in the background needs to start the Clock later for the time left
    assert a["args"]["timer_id"].startswith("tmr_") and a["args"]["ends_at"] > a["args"]["server_now"]
    assert d["awaiting"] == [a["id"]]
    users.llm_reply("Timer Pasta avviato, suona l'orologio.")
    d2 = client.post("/v1/assist/action_result", headers=A, json={
        "session_id": d["session_id"], "id": a["id"], "ok": True, "result": "ok"}).json()
    assert d2["text"].startswith("Timer Pasta")
    [t] = d2["timers"]
    assert t["phone"] is True and t["message_id"] == d2["message_id"]
    # the model's own tool message got the outcome; no orphan tool message
    msgs = tool_msgs(users)
    assert len(msgs) == 1 and "Clock app timer is set" in msgs[0]["content"]
    assert __import__("asyncio").run(timers.sweep(t["ends_at"] + 1)) == 1
    assert users.notified == []                                       # one alarm only
    # the card cannot pause/extend the Clock timer, only close itself
    assert client.post(f"/v1/timers/{t['id']}/pause", headers=A).status_code == 409


def test_phone_refuses_then_the_server_notifies(client, users):
    users.llm_reply("", tool_calls=[("timer", {"action": "start", "label": "Uova", "seconds": 360})])
    d = client.post("/v1/assist", json={"text": "timer uova", "client": "chat",
                                        "device_tools": [SET_TIMER]}, headers=A).json()
    users.llm_reply("Timer avviato nella chat.")
    d2 = client.post("/v1/assist/action_result", headers=A, json={
        "session_id": d["session_id"], "id": d["device_actions"][0]["id"], "ok": False,
        "error": "nessuna app gestisce SET_TIMER"}).json()
    [t] = d2["timers"]
    assert t["phone"] is False
    assert "did NOT set" in tool_msgs(users)[0]["content"]
    __import__("asyncio").run(timers.sweep(t["ends_at"] + 1))
    assert len(users.notified) == 1


# ── the app in the background: honest answer, deferred start (one alert) ───

def phone_turn(client, fake, label="Pasta", seconds=540, answer=None):
    """A phone-backed timer; `answer` = the action_result body (None = never answered)."""
    fake.llm_reply("", tool_calls=[("timer", {"action": "start", "label": label, "seconds": seconds})])
    d = client.post("/v1/assist", json={"text": f"timer {label}", "client": "chat",
                                        "device_tools": [SET_TIMER]}, headers=A).json()
    [a] = d["device_actions"]
    if answer is None:
        return timers.public(timers.store().get(a["args"]["timer_id"]))
    fake.llm_reply("Ok.")
    d2 = client.post("/v1/assist/action_result", headers=A, json={
        "session_id": d["session_id"], "id": a["id"], **answer}).json()
    return d2["timers"][0]


DEFERRED = {"ok": False, "error": "app in background", "result": {"deferred": True}}


def ends(t, extra=1):
    return __import__("asyncio").run(timers.sweep(t["ends_at"] + extra))


def test_deferred_and_never_started_gets_the_push(client, users):
    t = phone_turn(client, users, answer=DEFERRED)
    assert t["phone"] is False and t["phone_state"] == "deferred"
    assert "background" in tool_msgs(users)[0]["content"]
    assert "Clock app timer is set" not in tool_msgs(users)[0]["content"]
    assert ends(t) == 1
    assert len(users.notified) == 1
    assert ends(t, 100) == 0 and len(users.notified) == 1                 # exactly once


def test_deferred_then_confirmed_by_the_app_rings_only_on_the_phone(client, users):
    t = phone_turn(client, users, answer=DEFERRED)
    url = f"/v1/timers/{t['id']}/phone"
    assert client.post(url, json={"state": "set"}, headers=B).status_code == 404   # not bob's
    assert client.post(url, json={"state": "maybe"}, headers=A).status_code == 422
    r = client.post(url, json={"state": "set"}, headers=A)
    assert r.status_code == 200, r.text
    c = r.json()
    assert c["phone"] is True and c["phone_state"] == "set"
    assert c["ends_at"] == t["ends_at"] and c["server_now"] < c["ends_at"]
    assert client.post(url, json={"state": "set"}, headers=A).status_code == 200    # retry
    assert client.post(url, json={"state": "deferred"}, headers=A).status_code == 409
    assert ends(t) == 1
    assert users.notified == []                                         # the Clock rings


def test_confirm_refused_too_close_to_the_end_or_after_it(client, users):
    t = phone_turn(client, users, seconds=5, answer=DEFERRED)
    r = client.post(f"/v1/timers/{t['id']}/phone", json={"state": "set"}, headers=A)
    assert r.status_code == 409 and "timer.too_late" in r.text
    assert ends(t) == 1 and len(users.notified) == 1
    # after the end: still refused, still one push
    assert client.post(f"/v1/timers/{t['id']}/phone", json={"state": "set"},
                       headers=A).status_code == 409
    assert len(users.notified) == 1


def test_confirm_refused_on_a_paused_card(client, users):
    t = phone_turn(client, users, answer=DEFERRED)
    assert client.post(f"/v1/timers/{t['id']}/pause", headers=A).status_code == 200
    assert client.post(f"/v1/timers/{t['id']}/phone", json={"state": "set"},
                       headers=A).status_code == 409


def test_confirmed_then_failed_gets_the_push_back(client, users):
    t = phone_turn(client, users, answer=DEFERRED)
    url = f"/v1/timers/{t['id']}/phone"
    assert client.post(url, json={"state": "set"}, headers=A).status_code == 200
    f = client.post(url, json={"state": "failed"}, headers=A).json()
    assert f["phone"] is False and f["phone_state"] == "failed"
    ends(t)
    assert len(users.notified) == 1


def test_failed_and_never_answered_get_the_push(client, users):
    t = phone_turn(client, users, answer={"ok": False, "error": "no Clock app"})
    assert t["phone_state"] == "failed"
    ends(t)
    assert len(users.notified) == 1
    t2 = phone_turn(client, users, label="Uova")                         # no answer at all
    assert t2["phone"] is None and t2["phone_state"] is None
    ends(t2)
    assert len(users.notified) == 2


def test_late_in_turn_ok_after_the_end_does_not_silence_the_push(client, users):
    users.llm_reply("", tool_calls=[("timer", {"action": "start", "label": "Tè", "seconds": 60})])
    d = client.post("/v1/assist", json={"text": "timer", "client": "chat",
                                        "device_tools": [SET_TIMER]}, headers=A).json()
    [a] = d["device_actions"]
    t = timers.public(timers.store().get(a["args"]["timer_id"]))
    ends(t)                                                              # ended, push sent
    users.llm_reply("Ok.")
    client.post("/v1/assist/action_result", headers=A, json={
        "session_id": d["session_id"], "id": a["id"], "ok": True})
    assert timers.store().get(t["id"])["phone"] is None
    assert len(users.notified) == 1


def test_two_timers_in_one_step_each_outcome_on_its_call(client, users):
    users.llm_reply("", tool_calls=[("timer", {"action": "start", "label": "Pasta", "seconds": 540}),
                                    ("timer", {"action": "start", "label": "Sugo", "seconds": 900})])
    d = client.post("/v1/assist", json={"text": "due timer", "client": "chat",
                                        "device_tools": [SET_TIMER]}, headers=A).json()
    acts = {a["args"]["label"]: a["id"] for a in d["device_actions"]}
    assert set(acts) == {"Pasta", "Sugo"}
    r = client.post("/v1/assist/action_result", headers=A, json={
        "session_id": d["session_id"], "id": acts["Pasta"], "ok": True}).json()
    assert r["awaiting"] == [acts["Sugo"]]
    users.llm_reply("Due timer avviati.")
    r = client.post("/v1/assist/action_result", headers=A, json={
        "session_id": d["session_id"], "id": acts["Sugo"], "ok": False, "error": "no"}).json()
    by = {t["label"]: t["phone"] for t in r["timers"]}
    assert by == {"Pasta": True, "Sugo": False}
    msgs = tool_msgs(users)
    assert "Pasta" in msgs[0]["content"] and "Clock app timer is set" in msgs[0]["content"]
    assert "Sugo" in msgs[1]["content"] and "did NOT set" in msgs[1]["content"]


def test_ws_done_carries_the_timers(client, users):
    with client.websocket_connect("/v1/assist/ws", headers=A) as ws:
        ws.send_json({"type": "hello", "tts": False, "client": "chat"})
        assert ws.receive_json()["type"] == "ready"
        users.llm_reply("", tool_calls=[("timer", {"action": "start", "label": "Tè", "seconds": 180})])
        users.llm_reply("Tè in infusione.")
        ws.send_json({"type": "text", "turn_id": "t1", "text": "timer tè 3 minuti"})
        events = []
        while (m := ws.receive_json())["type"] != "done":
            events.append(m)
        assert m["timers"][0]["label"] == "Tè"
        assert any(e["type"] == "timer" and e["timer"]["label"] == "Tè" for e in events)


# ── agents ──────────────────────────────────────────────────────────────────

def test_every_agent_may_use_the_card():
    """SPEC §48: `timer` is in agents.ALWAYS — an agent without it told the
    person to set the timer on the phone themselves (2026-10-14)."""
    a = agents.AgentTurn("ag", "Chef", tools=["device:set_timer"])
    assert a.allows("timer")
    assert agents.AgentTurn("ag", "X", tools=["web_search"]).allows("timer")
    assert agents.AgentTurn("ag", "Quiet", tools=[]).allows("timer")


# ── REST ────────────────────────────────────────────────────────────────────

def test_rest_pause_resume_add_cancel_and_ownership(client, users):
    t = start(client, users)["timers"][0]
    tid = t["id"]
    assert client.get(f"/v1/timers/{tid}", headers=B).status_code == 404
    assert client.post(f"/v1/timers/{tid}/cancel", headers=B).status_code == 404
    assert [x["id"] for x in client.get("/v1/timers", headers=A).json()["timers"]] == [tid]
    assert client.get("/v1/timers", headers=B).json()["timers"] == []
    p = client.post(f"/v1/timers/{tid}/pause", headers=A).json()
    assert p["state"] == "paused" and p["ends_at"] is None and p["remaining_s"] > 500
    assert client.post(f"/v1/timers/{tid}/pause", headers=A).status_code == 409
    p2 = client.post(f"/v1/timers/{tid}/add", json={"seconds": 60}, headers=A).json()
    assert p2["duration_s"] == 600 and p2["remaining_s"] > 560
    r = client.post(f"/v1/timers/{tid}/resume", headers=A).json()
    assert r["state"] == "running" and r["remaining_s"] > 560
    assert client.post(f"/v1/timers/{tid}/add", json={"seconds": 10 ** 6}, headers=A).status_code == 422
    c = client.post(f"/v1/timers/{tid}/cancel", headers=A).json()
    assert c["state"] == "cancelled"
    assert client.post(f"/v1/timers/{tid}/cancel", headers=A).status_code == 409
    assert client.post(f"/v1/timers/{tid}/explode", headers=A).status_code in (404, 409)
    __import__("asyncio").run(timers.sweep(t["ends_at"] + 1000))
    assert users.notified == []                               # cancelled: silent


def test_timers_go_with_their_conversation(client, users):
    res = start(client, users)
    cid = res["conversation_id"]
    assert client.delete(f"/v1/history/conversations/{cid}", headers=A).status_code in (200, 204)
    assert timers.store().get(res["timers"][0]["id"]) is None


def test_whatsapp_timer_ends_on_whatsapp():
    t = timers.store().create(owner="alice", person="alice", conversation_id=None, turn_id="x",
                              channel="whatsapp", label="Forno", note="", duration_s=60,
                              started_at=0, ends_at=60, state="running")
    sent = []

    async def fake(user_id, payload, channel=None, **kw):
        sent.append(channel)
    import assist.notify as n
    old = n.notify
    n.notify = fake
    try:
        __import__("asyncio").run(timers.fire(t))
    finally:
        n.notify = old
    assert sent == ["whatsapp"]


def test_public_view_never_shows_a_late_running_timer():
    t = {"id": "tmr_x", "label": "x", "duration_s": 10, "started_at": 0.0, "ends_at": 10.0,
         "state": "running", "phone": None}
    assert timers.public(t, now=5)["remaining_s"] == 5
    v = timers.public(t, now=11)
    assert v["state"] == "done" and v["remaining_s"] == 0
    assert json.dumps(v)

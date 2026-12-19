# SPDX-License-Identifier: MPL-2.0
"""Live Brain View routes (SPEC §221): off by default, the caller's own events
only, the resolver stays inside the caller's scope, and a real turn feeds the bus."""
import asyncio
import json

import httpx
import pytest

from assist.voice import livebus
from assist.errors import ApiError
from conftest import bearer

ERIN, BOB = bearer("sbmcp_erin"), bearer("sbmcp_bob")


@pytest.fixture
def on(fake, monkeypatch):
    monkeypatch.setenv("BRAIN_LIVE", "on")
    fake.add_token("sbmcp_erin", "erin+family", ["erin", "family"])
    fake.add_token("sbmcp_bob", "bob", ["bob"])
    for d in (livebus._SUBS, livebus._TURNS, livebus._VOICE, livebus._LAST_PREFIX):
        d.clear()
    yield fake
    for d in (livebus._SUBS, livebus._TURNS, livebus._VOICE, livebus._LAST_PREFIX):
        d.clear()


def test_disabled_by_default_everything_404_status_says_off(client, fake, monkeypatch):
    monkeypatch.delenv("BRAIN_LIVE", raising=False)
    fake.add_token("sbmcp_erin", "erin+family", ["erin", "family"])
    assert client.get("/v1/brain/live", headers=ERIN).status_code == 404
    assert client.post("/v1/brain/resolve", headers=ERIN, json={"memory_ids": ["aaaaaaaa"]}).status_code == 404
    assert client.get("/v1/brain/live/status", headers=ERIN).json()["enabled"] is False
    assert livebus.subscriber_count() == 0


def test_auth_is_the_chats(client, on):
    assert client.get("/v1/brain/live").status_code == 401
    assert client.get("/v1/brain/live/status").status_code == 401
    assert client.post("/v1/brain/resolve", json={"memory_ids": []}).status_code == 401
    assert client.get("/v1/brain/live/status", headers=ERIN).json() == {"enabled": True, "v": 1}


def test_too_many_streams_429(client, on):
    for _ in range(livebus.MAX_SUBS_PER_PERSON):
        livebus.subscribe("erin")
    r = client.get("/v1/brain/live", headers=ERIN)
    assert r.status_code == 429 and r.json()["error"]["code"] == "live.too_many"
    assert client.get("/v1/brain/live/status", headers=ERIN).status_code == 200


def _stream_first(headers, publish):
    """Open the endpoint's generator in-process, publish, read what arrives."""
    from assist.voice import live_routes
    from assist.auth import principal_from_headers

    async def go():
        p = await principal_from_headers({k.lower(): v for k, v in headers.items()})
        resp = await live_routes.live(p)
        it = resp.body_iterator
        out = [await it.__anext__()]           # retry: 3000
        publish()
        out.append(await asyncio.wait_for(it.__anext__(), 2))
        await it.aclose()
        return resp, out
    return asyncio.run(go())


def test_stream_framing_headers_and_cleanup(on):
    resp, out = _stream_first(ERIN, lambda: livebus.publish("erin", "t1", "voice", state="listening"))
    assert resp.media_type == "text/event-stream"
    assert resp.headers["cache-control"] == "no-store" and resp.headers["x-accel-buffering"] == "no"
    assert out[0] == b"retry: 3000\n\n"
    head, data = out[1].decode().split("\n", 1)
    assert head == "event: brain"
    ev = json.loads(data[len("data: "):])
    assert ev["v"] == 1 and ev["seq"] == 1 and ev["k"] == "voice" and ev["state"] == "listening"
    assert livebus.subscriber_count() == 0        # the generator's finally ran


def test_a_person_sees_only_their_own_turns(on):
    seen = {}

    def publish():
        livebus.publish("bob", "tb", "tool", id="c1", name="calendar_search", phase="start")
        livebus.publish("erin", "te", "voice", state="thinking")
    _resp, out = _stream_first(ERIN, publish)
    ev = json.loads(out[1].decode().split("data: ", 1)[1])
    assert ev["k"] == "voice" and ev["turn"] == livebus._turn_key("te")
    assert "calendar_search" not in out[1].decode()


def test_work_space_member_gets_nothing_of_anothers_turn(on):
    """The subscription key is `spaces.person` (the `turns.watching()` rule): a
    work-space principal is keyed by its speaker, not by the shared work scope."""
    from types import SimpleNamespace
    from assist import spaces
    work_bob = SimpleNamespace(user_id="ws_team", space=object(), speaker="bob")
    work_erin = SimpleNamespace(user_id="ws_team", space=object(), speaker="erin")
    assert spaces.person(work_bob) == "bob" and spaces.person(work_erin) == "erin"
    s_bob = livebus.subscribe(spaces.person(work_bob))
    livebus.publish(spaces.person(work_erin), "t1", "tool", id="c1", name="ticket_search", phase="start")
    assert s_bob.q.qsize() == 0


def test_a_response_that_never_starts_leaks_no_subscriber(on):
    from assist.voice import live_routes
    from assist.auth import principal_from_headers

    async def go():
        p = await principal_from_headers({k.lower(): v for k, v in ERIN.items()})
        for _ in range(livebus.MAX_SUBS_PER_PERSON + 3):
            await live_routes.live(p)           # built, never iterated
    asyncio.run(go())
    assert livebus.subscriber_count() == 0


def test_heartbeat_is_a_comment(on, monkeypatch):
    monkeypatch.setattr(livebus, "HEARTBEAT_S", 0.01)
    from assist.voice import live_routes
    from assist.auth import principal_from_headers

    async def go():
        p = await principal_from_headers({k.lower(): v for k, v in ERIN.items()})
        it = (await live_routes.live(p)).body_iterator
        await it.__anext__()
        hb = await asyncio.wait_for(it.__anext__(), 2)
        await it.aclose()
        return hb
    assert asyncio.run(go()) == b": hb\n\n"


# ── resolver ────────────────────────────────────────────────────────────────
def test_resolver_goes_through_brain_assist_with_the_callers_scope(client, on):
    seen = {}

    def handler(req):
        seen["q"] = dict(req.url.params)
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"memories": {"aaaaaaaa-1": ["Alex", "Acme"], "dddddddd-9": ["Leak"]}})
    on.routes["POST mem0/v1/graph/memory-entities"] = handler
    r = client.post("/v1/brain/resolve", headers=ERIN, json={
        "memory_ids": ["aaaaaaaa-1", "not a uuid", "aaaaaaaa-1"]})
    assert r.status_code == 200
    assert r.json() == {"memories": {"aaaaaaaa-1": ["Alex", "Acme"]}}      # unasked ids are dropped
    assert seen["q"]["user_id"] == "erin" and seen["body"] == {"memory_ids": ["aaaaaaaa-1"]}


def test_resolver_refuses_a_foreign_user_and_caps_the_batch(client, on):
    assert client.post("/v1/brain/resolve", headers=BOB,
                       json={"memory_ids": ["aaaaaaaa"], "user_id": "erin"}).status_code == 403
    assert client.post("/v1/brain/resolve", headers=ERIN,
                       json={"memory_ids": [f"{i:08x}" for i in range(13)]}).status_code == 422
    assert client.post("/v1/brain/resolve", headers=ERIN, json={"memory_ids": []}).json() == {"memories": {}}


# ── a real turn feeds the bus, and a slow tab does not slow it ───────────────
def _ws_turn(client, text):
    with client.websocket_connect("/v1/assist/ws", headers=ERIN) as ws:
        ws.send_text(json.dumps({"type": "hello", "device_id": "t", "tts": False,
                                 "audio_format": "pcm16_16k", "client": "chat"}))
        assert json.loads(ws.receive_text())["type"] == "ready"
        ws.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": text}))
        while json.loads(ws.receive_text())["type"] != "done":
            pass


def _drain(sub):
    out = []
    while not sub.q.empty():
        out.append(sub.q.get_nowait())
    return out


def _script(monkeypatch, steps):
    """Model steps without the network: each is (content, tool_calls, usage)."""
    from assist import orchestrator
    queue = list(steps)

    async def step(st, tools, on_delta):
        content, calls, usage = queue.pop(0)
        if content and on_delta is not None:
            await on_delta(content)
        msg = {"role": "assistant", "content": content}
        if calls:
            msg["tool_calls"] = [{"id": f"call_{i}_9f8e7d", "type": "function",
                                  "function": {"name": n, "arguments": json.dumps(a)}}
                                 for i, (n, a) in enumerate(calls)]
        return {"message": msg, "ms": 3, "usage": usage, "first_token_ms": 2}
    monkeypatch.setattr(orchestrator, "_llm_step", step)


def test_a_real_turn_feeds_start_tool_cache_and_end(client, on, mem_tasks, monkeypatch):
    on.task_store = mem_tasks([{"id": 7, "title": "Water the plants", "priority": 1}])
    _script(monkeypatch, [
        ("", [("task_list", {})], {"prompt_tokens": 4000, "completion_tokens": 5,
                                   "prompt_tokens_details": {"cached_tokens": 3500}}),
        ("Fatto.", None, {"prompt_tokens": 4100, "completion_tokens": 5})])     # this backend reports no cache
    sub = livebus.subscribe("erin")
    _ws_turn(client, "dimmi i task")
    import time
    deadline = time.time() + 5
    evs = []
    while time.time() < deadline and "turn.end" not in [e["k"] for e in evs]:
        evs += _drain(sub)
        time.sleep(0.02)
    ks = [e["k"] for e in evs]
    assert ks[0] == "turn.start" and ks[-1] == "turn.end" and evs[-1]["status"] == "ok"
    assert evs[0]["surface"] == "chat"
    tools = [e for e in evs if e["k"] == "tool"]
    assert [t["phase"] for t in tools] == ["start", "end"] and tools[0]["name"] == "task_list"
    assert tools[1]["ok"] is True and tools[0]["id"] == tools[1]["id"] == "c1"     # opaque counter, not call_0_9f8e7d
    caches = [e for e in evs if e["k"] == "cache"]
    assert [c["step"] for c in caches] == [1, 2]
    assert caches[0]["cached_tokens"] == 3500 and caches[0]["prompt_tokens"] == 4000
    assert "cached_tokens" not in caches[1]                 # absent stays absent: never a made-up number
    assert caches[1]["prefix_stable"] is True
    assert [e["k"] for e in evs if e["k"] == "voice"] == ["voice"]
    blob = json.dumps(evs)
    assert "dimmi i task" not in blob and "Fatto" not in blob and "9f8e7d" not in blob


def test_a_stalled_subscriber_does_not_block_the_turn(client, on):
    sub = livebus.subscribe("erin")
    for _ in range(livebus.MAX_QUEUE):         # a full queue nobody drains
        sub.push({"k": "voice", "state": "idle", "t": 0, "turn": "x"})
    on.llm_reply("Ok.")
    _ws_turn(client, "ciao")
    assert sub.lost > 0
    assert sub.q.qsize() == livebus.MAX_QUEUE


def test_nobody_watching_a_real_turn_leaves_no_state(client, on):
    on.llm_reply("Ok.")
    _ws_turn(client, "ciao")
    assert not livebus._TURNS and not livebus._SUBS and not livebus._VOICE and not livebus._LAST_PREFIX

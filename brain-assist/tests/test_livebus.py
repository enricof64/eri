# SPDX-License-Identifier: MPL-2.0
"""Live Brain View bus (SPEC §221): drop-oldest, never blocking, zero cost when
nobody watches, owner-only, and nothing but ids and short labels in the stream."""
import asyncio
import json
import types

import pytest

from assist.voice import livebus


@pytest.fixture(autouse=True)
def _clean():
    livebus._SUBS.clear()
    livebus._TURNS.clear()
    livebus._VOICE.clear()
    livebus._LAST_PREFIX.clear()
    yield
    livebus._SUBS.clear()
    livebus._TURNS.clear()
    livebus._VOICE.clear()
    livebus._LAST_PREFIX.clear()


def drain(sub):
    out = []
    while True:
        try:
            out.append(sub.q.get_nowait())
        except asyncio.QueueEmpty:
            return out


def kinds(evs):
    return [e["k"] for e in evs]


# ── switch ──────────────────────────────────────────────────────────────────
def test_off_by_default_and_needs_one_worker(monkeypatch):
    monkeypatch.delenv("BRAIN_LIVE", raising=False)
    assert livebus.enabled() is False
    monkeypatch.setenv("BRAIN_LIVE", "on")
    monkeypatch.setenv("WEB_CONCURRENCY", "1")
    assert livebus.enabled() is True
    monkeypatch.setenv("WEB_CONCURRENCY", "4")
    assert livebus.enabled() is False


# ── bus ─────────────────────────────────────────────────────────────────────
def test_no_subscriber_no_work(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("projection ran with nobody watching")
    monkeypatch.setattr(livebus, "project", boom)
    monkeypatch.setattr(livebus, "_turn_state", boom)
    run = types.SimpleNamespace(person="erin", turn_id="t1", client="chat", space=None)
    livebus.publish("erin", "t1", "tool", id="a", name="x", phase="start")
    livebus.on_emit(run, {"type": "step", "step": {"kind": "tool", "id": "a", "name": "x", "status": "running"}})
    livebus.turn_end(run, "done")
    ctx = types.SimpleNamespace(principal=types.SimpleNamespace(user_id="erin", space=None), turn_id="t1")
    livebus.cache(ctx, {"step": 1, "prompt_tokens": 5})
    livebus.mem_hit(ctx, [{"id": "abcdef12", "score": 0.5, "_user": "erin"}])
    livebus.route(ctx, {"agenda": "router"}, "chat", None, "eri-nothink")
    assert not livebus._TURNS and not livebus._SUBS
    # somebody ELSE watching: still no work for this person
    s = livebus.subscribe("other")
    livebus.publish("erin", "t1", "voice", state="idle")
    assert drain(s) == []


def test_drop_oldest_and_gap_without_blocking():
    s = livebus.subscribe("erin")
    n = livebus.MAX_QUEUE + 50
    for i in range(n):                     # a stalled tab: nobody reads
        livebus.publish("erin", "t1", "tool", id=f"c{i}", name="calendar_search", phase="start")
    assert s.q.qsize() == livebus.MAX_QUEUE
    assert s.lost == 50

    async def read():
        first = await s.next(1)
        second = await s.next(1)
        return first, second
    first, second = asyncio.run(read())
    assert first["k"] == "gap" and first["lost"] == 50 and first["seq"] == 1
    assert second["k"] == "tool" and second["id"] == "c50"      # the 50 OLDEST are gone
    assert second["seq"] == 2


def test_heartbeat_timeout_returns_none():
    s = livebus.subscribe("erin")
    assert asyncio.run(s.next(0.01)) is None


def test_publish_is_synchronous_and_cheap_for_many_events():
    s = livebus.subscribe("erin")
    for i in range(5000):
        livebus.publish("erin", "t1", "cache", step=i, prompt_tokens=1000, cached_tokens=900)
    assert s.q.qsize() == livebus.MAX_QUEUE


def test_subscriber_cap_per_person_and_cleanup():
    subs = [livebus.subscribe("erin") for _ in range(livebus.MAX_SUBS_PER_PERSON)]
    with pytest.raises(livebus.TooMany):
        livebus.subscribe("erin")
    livebus.subscribe("anna")                 # another person is not capped by erin's tabs
    for s in subs:
        livebus.unsubscribe(s)
    assert "erin" not in livebus._SUBS


# ── owner only ──────────────────────────────────────────────────────────────
def test_events_reach_only_the_owner():
    mine, other = livebus.subscribe("erin"), livebus.subscribe("anna")
    livebus.publish("erin", "t1", "tool", id="a", name="calendar_search", phase="start")
    assert kinds(drain(mine)) == ["tool"]
    assert drain(other) == []


def test_work_space_turn_never_publishes_memory_hits():
    s = livebus.subscribe("erin")
    work = types.SimpleNamespace(user_id="ws_team", space=object())
    ctx = types.SimpleNamespace(principal=work, turn_id="t1")
    # spaces.person(work principal) = speaker or user_id; make it erin
    work.speaker = "erin"
    livebus.mem_hit(ctx, [{"id": "abcdef12", "score": 0.9, "_user": "ws_team"}])
    assert drain(s) == []


def test_other_users_memories_are_only_counted():
    s = livebus.subscribe("erin")
    ctx = types.SimpleNamespace(principal=types.SimpleNamespace(user_id="erin", space=None), turn_id="t1")
    livebus.mem_hit(ctx, [{"id": "aaaaaaaa-1", "score": 0.9, "_user": "erin"},
                          {"id": "bbbbbbbb-2", "score": 0.8, "_user": "anna"},
                          {"id": "cccccccc-3", "score": 0.7, "_user": "anna"}])
    (ev,) = drain(s)
    assert ev["k"] == "mem.hit" and ev["n"] == 3 and ev["elsewhere"] == 2
    assert ev["items"] == [{"m": "aaaaaaaa-1", "s": 0.9, "u": "own"}]
    assert "bbbbbbbb-2" not in json.dumps(ev)


def test_memory_hits_are_capped_and_scores_clamped():
    s = livebus.subscribe("erin")
    ctx = types.SimpleNamespace(principal=types.SimpleNamespace(user_id="erin", space=None), turn_id="t1")
    livebus.mem_hit(ctx, [{"id": f"{i:08x}", "score": 7, "_user": "erin"} for i in range(30)])
    (ev,) = drain(s)
    assert len(ev["items"]) == livebus.MAX_ITEMS and ev["n"] == 30
    assert all(0 <= i["s"] <= 1 for i in ev["items"])


# ── step -> events ──────────────────────────────────────────────────────────
def _run(person="erin", turn="t1", client="chat"):
    return types.SimpleNamespace(person=person, turn_id=turn, client=client, space=None,
                                 started_at=0.0, events=[], finished=False)


def test_steps_become_tool_and_agent_events_once():
    s = livebus.subscribe("erin")
    run = _run()
    run_step = lambda **k: livebus.on_emit(run, {"type": "step", "turn_id": "t1", "step": k})
    run_step(id="s1-a", kind="tool", name="calendar_search", status="running")
    run_step(id="s1-a", kind="tool", name="calendar_search", status="running")      # a re-send
    run_step(id="s1-a", kind="tool", name="calendar_search", status="ok", ms=610, results=2)
    run_step(id="s1-b", kind="tool", name="consult_agent", status="running", agent="Planner", sub=[])
    run_step(id="s1-b", kind="tool", name="consult_agent", status="running", agent="Planner",
             sub=[{"id": "x", "kind": "tool", "name": "agenda_list"}])
    run_step(id="s1-b", kind="tool", name="consult_agent", status="ok", agent="Planner",
             sub=[{"id": "x"}, {"id": "y"}])
    run_step(id="r1", kind="reasoning", status="running", text="private thought")
    evs = drain(s)
    assert kinds(evs) == ["turn.start", "tool", "tool", "agent", "agent"]
    assert evs[1]["phase"] == "start" and evs[2] == {**evs[2], "phase": "end", "ok": True, "ms": 610, "results": 2}
    assert evs[3]["phase"] == "start" and evs[4]["phase"] == "end" and evs[4]["sub_tools"] == 2
    assert evs[0]["surface"] == "chat" and evs[0]["space"] == "personal"
    assert all(e["turn"] == livebus._turn_key("t1") and e["t"] >= 0 for e in evs)


def test_voice_states_follow_the_turn_messages():
    s = livebus.subscribe("erin")
    run = _run(client="assist")
    for m in ({"type": "transcript", "final": True, "text": "private words"}, {"type": "audio_start"},
              {"type": "audio_end"}, {"type": "error", "message": "boom private"}):
        livebus.on_emit(run, m)
    voice = [e["state"] for e in drain(s) if e["k"] == "voice"]
    assert voice == ["thinking", "speaking", "idle", "error"]


def test_cache_numbers_and_honest_missing_cached_tokens():
    s = livebus.subscribe("erin")
    ctx = types.SimpleNamespace(principal=types.SimpleNamespace(user_id="erin", space=None), turn_id="t1")
    livebus.cache(ctx, {"step": 1, "prompt_tokens": 4388, "cached_tokens": 4120, "first_token_ms": 210,
                        "prefix_fp": "tools:aaa111 sys:bbb222 hist:ccc333"})
    livebus.cache(ctx, {"step": 2, "prompt_tokens": 4500,
                        "prefix_fp": "tools:aaa111 sys:bbb222 hist:ddd444"})
    livebus.cache(ctx, {"step": 3, "prompt_tokens": 4600, "prefix_fp": "tools:zzz999 sys:bbb222 hist:eee"})
    a, b, c = drain(s)
    assert a["cached_tokens"] == 4120 and "prefix_stable" not in a      # nothing to compare yet
    assert "cached_tokens" not in b and b["prefix_stable"] is True      # absent, never faked
    assert c["prefix_stable"] is False


def test_reasoning_effort_change_is_not_called_stable():
    """The known invalidator: `reasoning_effort` is rendered before the tools block and is not
    in `prefix_fp`; the chip must not say «stable» when only it changed."""
    s = livebus.subscribe("erin")
    ctx = types.SimpleNamespace(principal=types.SimpleNamespace(user_id="erin", space=None), turn_id="t1")
    fp = {"step": 1, "prompt_tokens": 100, "prefix_fp": "tools:aaa111 sys:bbb222 hist:ccc333"}
    livebus.cache(ctx, fp, ("eri-nothink", {"enable_thinking": False}))
    livebus.cache(ctx, fp, ("eri-nothink", {"enable_thinking": False}))
    livebus.cache(ctx, fp, ("eri-nothink", {"enable_thinking": False, "reasoning_effort": "low"}))
    livebus.cache(ctx, fp, ("eri-high", {"enable_thinking": False, "reasoning_effort": "low"}))
    drain(s)
    livebus._LAST_PREFIX.clear()
    out = []
    for shape in (("m", {"a": 1}), ("m", {"a": 1}), ("m", {"a": 1, "reasoning_effort": "low"}), ("m2", {"a": 1})):
        livebus.cache(ctx, fp, shape)
    out = [e.get("prefix_stable") for e in drain(s)]
    assert out == [None, True, False, False]


def test_route_publishes_packs_and_lane():
    s = livebus.subscribe("erin")
    ctx = types.SimpleNamespace(principal=types.SimpleNamespace(user_id="erin", space=None), turn_id="t1")
    livebus.route(ctx, {"agenda": "router", "places": "router"}, "chat", "Planner", "eri-nothink", 812)
    evs = drain(s)
    assert kinds(evs) == ["route", "pack", "pack"]
    assert evs[0]["packs"] == ["agenda", "places"] and evs[0]["lane"] == "local"
    assert evs[0]["model_label"] == "eri-nothink" and evs[1]["by"] == "router" and evs[1]["tools_tokens"] == 812


def test_turn_end_status_mapping():
    s = livebus.subscribe("erin")
    for status, err, want in (("done", None, "ok"), ("error", "boom", "error"), ("error", "cancelled", "cancelled")):
        run = _run(turn="t-" + want)
        livebus.on_emit(run, {"type": "text_delta", "delta": "x"})
        livebus.turn_end(run, status, err)
    ends = [e for e in drain(s) if e["k"] == "turn.end"]
    assert [e["status"] for e in ends] == ["ok", "error", "cancelled"]


# ── redaction ───────────────────────────────────────────────────────────────
SECRETS = ["SENTINEL-tok_9f8e7d6c5b4a39281706f5e4d3c2b1a0aa", "SENTINEL private memory text",
           "SENTINEL Alex Entity Name", "SENTINEL\nnewline secret", "<script>SENTINEL</script>",
           "SENTINEL_with_a_very_long_identifier_" + "x" * 80]


def test_sentinel_secrets_never_reach_the_stream():
    """Every free-text channel of every emitter carries a sentinel; none may come out."""
    s = livebus.subscribe("erin")
    ctx = types.SimpleNamespace(principal=types.SimpleNamespace(user_id="erin", space=None), turn_id="t1")
    run = _run()
    for sec in SECRETS:
        for status in ("running", "ok", "error"):
            livebus.on_emit(run, {"type": "step", "step": {
                "id": "s1-" + sec, "kind": "tool", "name": "calendar_search", "status": status, "args": sec,
                "detail": sec, "text": sec, "error": sec, "reasoning": sec, "query": sec,
                "sub": [{"name": sec, "args": sec, "text": sec}]}})
            livebus.on_emit(run, {"type": "step", "step": {
                "id": "s2-" + sec, "kind": "tool", "name": "consult_agent", "status": status, "agent": "Planner",
                "sub": [{"name": sec, "args": sec}], "args": sec, "detail": sec}})
        for typ in ("text_delta", "text_done", "transcript", "status", "done", "error", "device_action"):
            livebus.on_emit(run, {"type": typ, "delta": sec, "text": sec, "final": True, "message": sec,
                                  "timings": {"x": sec}, "code": sec})
        livebus.mem_hit(ctx, [{"id": "aaaaaaaa", "memory": sec, "text": sec, "score": 0.5, "_user": "erin",
                               "entities": [sec], "name": sec, "metadata": {"x": sec}}])
        livebus.cache(ctx, {"step": 1, "prefix_fp": "tools:a sys:b hist:" + sec, "prompt_tokens": 10,
                            "cached_tokens": 5, "reasoning": sec, "text": sec})
        livebus.route(ctx, {"agenda": "router"}, "chat", "Planner", "eri-nothink")
        livebus.pack(ctx, "places", True, "model")
        livebus.publish("erin", "t1", "tool", id="c9", name="x", phase="start", args=sec, result=sec,
                        text=sec, memory=sec, entity=sec)
        livebus.publish("erin", "t1", "agent", id="c9", name="Planner", phase="end", sub=[sec], text=sec)
        livebus.publish("erin", "t1", "voice", state="idle", text=sec)
        livebus.publish("erin", "t1", "turn.end", ms=1, status="ok", text=sec)
        livebus.publish("erin", "t1", "nonsense-kind", text=sec)
        livebus.publish("erin", sec, "voice", state="idle")          # a hostile turn id is hashed
    livebus.turn_end(run, "error", SECRETS[0])
    evs = drain(s)
    assert len(evs) > 20
    blob = json.dumps(evs)
    assert "SENTINEL" not in blob and "tok_9f8e" not in blob and "private" not in blob, blob[:400]


def test_name_channels_reject_free_text():
    """Tool, pack, agent and model names, and the ids, only pass as short identifiers."""
    for bad in SECRETS[:1] + SECRETS[3:]:
        assert livebus.project("tool", {"name": bad, "id": bad}) == {"k": "tool"}
        assert livebus.project("agent", {"name": bad, "id": bad}) == {"k": "agent"}
        assert livebus.project("pack", {"id": bad}) == {"k": "pack"}
        assert livebus.project("route", {"packs": [bad], "agent": bad, "model_label": bad}) == {
            "k": "route", "packs": []}
        assert livebus.project("mem.hit", {"items": [{"m": bad}]}) == {"k": "mem.hit", "items": []}


def test_tool_and_agent_ids_are_opaque_counters():
    s = livebus.subscribe("erin")
    run = _run()
    livebus.on_emit(run, {"type": "step", "step": {"id": "s1-call_9f8e7d6c", "kind": "tool",
                                                   "name": "web_search", "status": "running"}})
    evs = drain(s)
    assert [e["id"] for e in evs if e["k"] == "tool"] == ["c1"]


def test_every_string_field_is_a_short_identifier_or_label():
    s = livebus.subscribe("erin")
    livebus.publish("erin", "t1", "tool", id="s1-call_abc", name="calendar_search", phase="start")
    livebus.publish("erin", "t1", "agent", id="s1-xyz", name="Trip planner", phase="start")
    for ev in drain(s):
        for k, v in ev.items():
            if isinstance(v, str):
                assert len(v) <= 64, (k, v)


def test_schema_is_closed_over_kinds():
    assert set(livebus.SCHEMA) == {"turn.start", "voice", "route", "pack", "mem.hit", "tool", "agent",
                                   "cache", "turn.end", "gap"}
    assert livebus.project("tool", {"id": "c1", "name": "x", "phase": "start", "args": "no"}) == {
        "k": "tool", "id": "c1", "name": "x", "phase": "start"}
    assert livebus.project("unknown", {"a": 1}) is None

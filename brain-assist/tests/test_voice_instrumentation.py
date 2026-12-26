# SPDX-License-Identifier: MPL-2.0
"""SPEC §224: voice timeline (numbers only), shadow counters on partials, the
warm calendar cache and the shorter «one moment» cue hint."""
import array
import asyncio
import json
import time
from types import SimpleNamespace

import httpx
import pytest

from assist import warmcache
from assist.voice import cue as voice_cue, metrics as voice_metrics
from assist.history import service as history

from test_ws import _hello, _open, _until_done


def _pcm(*levels):
    a = array.array("h")
    for lv in levels:
        a.extend([lv if i % 2 else -lv for i in range(512)])
    return a.tobytes()


# ── timeline recorder ───────────────────────────────────────────────────────
def test_record_marks_are_monotonic_and_numbers_only():
    t = {"stt": 210, "stt_early": 230, "route": 5, "prefetch": 70, "llm_first_token": 520, "total": 2000,
         "tools": [{"tool": "weather", "ms": 73, "prefetch": True}, {"tool": "timer", "ms": 40}]}
    v = voice_metrics.record(t, first_delta_ms=900, first_piece_ms=950, first_audio_ms=1300,
                             vad_tail_ms=640, client_first_audio_ms=1500)
    marks = [v[k] for k in voice_metrics.MARK_ORDER if k in v]
    assert marks == sorted(marks) and len(marks) == 5
    assert v["prefetch_tools"] == {"weather": 73}           # only prefetched tools
    assert v["client_first_audio_ms"] == 1500 and v["vad_tail_ms"] == 640
    assert all(isinstance(x, (int, dict)) for x in v.values())


def test_record_tolerates_missing_and_backwards_fields():
    assert voice_metrics.record({}) == {}
    v = voice_metrics.record({"stt": 300, "total": 100}, first_audio_ms=None, first_delta_ms=-5)
    assert v == {"stt_ms": 300, "stt_end_ms": 300}          # `total` went backwards: dropped, not invented
    v = voice_metrics.record({"stt": "x", "route": None, "tools": [{"prefetch": True}, "junk"]})
    assert v == {}


def test_record_stores_no_text():
    t = {"stt": 1, "total": 5, "text": "secret words", "tools": [{"tool": "weather", "ms": 3, "prefetch": True,
                                                                 "out": "private"}]}
    assert "secret" not in json.dumps(voice_metrics.record(t)) and "private" not in json.dumps(
        voice_metrics.record(t))


def test_trailing_silence():
    pcm = _pcm(6000, 6000, 20, 20, 20)
    assert voice_metrics.trailing_silence_ms(pcm) == 96
    assert voice_metrics.trailing_silence_ms(_pcm(20, 20)) is None


# ── shadow counters ─────────────────────────────────────────────────────────
@pytest.fixture(autouse=True)
def _clean():
    voice_metrics.COUNTERS.reset()
    warmcache.reset()
    yield
    warmcache.reset()


def test_shadow_counts_equal_routes_and_stable_words():
    sh = voice_metrics.Shadow()
    sh.observe("quali luci sono")
    sh.observe("quali luci sono accese in casa")
    res = sh.finish("Quali luci sono accese in casa?")
    assert res["route_equal"] == 1 and res["partials"] == 2 and res["stable_prefix_equal"] == 1
    assert res["stable_words"] == 3 and res["lead_ms"] >= 0
    assert res["tools"]["home_state"]["args_equal"] == 1
    c = voice_metrics.COUNTERS.snapshot()
    assert c["turns_with_partials"] == 1 and c["route_equal"] == 1 and c["with_prefetch"] == 1
    assert c["tools"]["home_state"]["n"] == 1 and c["tools"]["home_state"]["tool_equal"] == 1


def test_shadow_lead_is_measured_from_the_end_of_the_audio():
    sh = voice_metrics.Shadow()
    sh.observe("quali luci sono accese in casa")
    t_end = time.perf_counter() + 0.5
    res = sh.finish("Quali luci sono accese in casa?", t_end)
    assert 450 <= res["lead_ms"] <= 600 and 450 <= res["tools"]["home_state"]["lead_ms"] <= 600


def test_shadow_tool_equal_but_args_differ():
    sh = voice_metrics.Shadow()
    sh.observe("cosa ho in calendario")
    sh.observe("cosa ho in calendario domani")
    sh2 = voice_metrics.Shadow()
    sh2.observe("cosa ho in calendario")
    res = sh2.finish("cosa ho in calendario domani")
    assert res["tools"]["calendar_list"] == {"tool_equal": 1, "args_equal": 0, "lead_ms": 0}


def test_shadow_counts_a_differing_route_and_no_text_is_kept():
    sh = voice_metrics.Shadow()
    sh.observe("che tempo fa")
    sh.observe("che tempo fa a")
    res = sh.finish("Che tempo fa a Parigi?")
    assert res["route_equal"] == 0 and res["final_prefetch"] == 1
    assert "Parigi" not in json.dumps(res) and "tempo" not in json.dumps(res)
    c = voice_metrics.COUNTERS.snapshot()
    assert c["with_prefetch"] == 1 and c["with_prefetch_route_equal"] == 0


def test_shadow_without_partials_counts_only_the_turn():
    assert voice_metrics.Shadow().finish("ciao") == {}
    c = voice_metrics.COUNTERS.snapshot()
    assert c["turns"] == 1 and c["turns_with_partials"] == 0


# ── warm cache ──────────────────────────────────────────────────────────────
def _p(user="erin", speaker=None, space=None):
    return SimpleNamespace(user_id=user, speaker=speaker or user, space=space)


def _call(name="calendar_list", args=None):
    return {"id": "pre0", "function": {"name": name, "arguments": json.dumps(args or {"start": "2026-11-15"})}}


class Runner:
    def __init__(self, ok=True, delay=0.0):
        self.n, self.ok, self.delay = 0, ok, delay

    async def __call__(self, ctx, call):
        self.n += 1
        await asyncio.sleep(self.delay)
        name = call["function"]["name"]
        return (call["id"], name, f"{ctx.principal.user_id}:{self.n}", self.ok, 5,
                {"tool": name, "ok": self.ok, **({} if self.ok else {"err": "boom"})})


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("VOICE_WARM_CALENDAR", "1")


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_warm_cache_is_off_by_default():
    r = Runner()
    ctx = SimpleNamespace(principal=_p())
    _run(warmcache.exec_cached(ctx, _call(), r))
    _run(warmcache.exec_cached(ctx, _call(), r))
    assert r.n == 2 and not warmcache._CACHE


def test_hit_within_ttl_then_expiry(on, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(warmcache, "_clock", lambda: clock[0])
    r, ctx = Runner(), SimpleNamespace(principal=_p())

    async def go():
        a = await warmcache.exec_cached(ctx, _call(), r)
        # miss: nothing warmed yet -> the real call, not cached unless warmed
        return a

    _run(go())
    assert r.n == 1
    key = warmcache._key(ctx.principal, "calendar_list", {"start": "2026-11-15"})

    async def go2():
        warmcache._start(key, r(ctx, _call()))
        await asyncio.sleep(0.01)
        b = await warmcache.exec_cached(ctx, _call(), r)
        c = await warmcache.exec_cached(ctx, _call(), r)
        clock[0] += warmcache.ttl_s() + 1
        d = await warmcache.exec_cached(ctx, _call(), r)
        return b, c, d

    b, c, d = _run(go2())
    assert r.n == 3                         # warm + the call after expiry
    assert b[2] == c[2] and b[5]["warm"] and d[2] != b[2]


def test_person_and_space_isolation(on):
    r = Runner()
    erin, ana = SimpleNamespace(principal=_p("erin")), SimpleNamespace(principal=_p("ana"))
    work = SimpleNamespace(principal=_p("space-1", speaker="erin", space=SimpleNamespace(id="s1")))

    async def go():
        for ctx in (erin, ana, work):
            warmcache._start(warmcache._key(ctx.principal, "calendar_list", {"start": "2026-11-15"}),
                             r(ctx, _call()))
        await asyncio.sleep(0.01)
        return [await warmcache.exec_cached(c, _call(), r) for c in (erin, ana, work)]

    outs = _run(go())
    assert [o[2].split(":")[0] for o in outs] == ["erin", "ana", "space-1"]
    assert r.n == 3                         # each served from its own entry, none shared


def test_write_invalidates(on):
    r, ctx = Runner(), SimpleNamespace(principal=_p())

    async def go():
        warmcache._start(warmcache._key(ctx.principal, "calendar_list", {"start": "2026-11-15"}),
                         r(ctx, _call()))
        await asyncio.sleep(0.01)
        warmcache.invalidate()
        return await warmcache.exec_cached(ctx, _call(), r)

    _run(go())
    assert r.n == 2


def test_failure_is_not_cached_and_falls_back(on):
    bad, good = Runner(ok=False), Runner()
    ctx = SimpleNamespace(principal=_p())

    async def go():
        warmcache._start(warmcache._key(ctx.principal, "calendar_list", {"start": "2026-11-15"}),
                         bad(ctx, _call()))
        await asyncio.sleep(0.01)
        return await warmcache.exec_cached(ctx, _call(), good)

    out = _run(go())
    assert good.n == 1 and out[3] is True and not warmcache._CACHE


def test_inflight_warm_is_awaited_not_duplicated(on):
    r, ctx = Runner(delay=0.05), SimpleNamespace(principal=_p())

    async def go():
        warmcache._start(warmcache._key(ctx.principal, "calendar_list", {"start": "2026-11-15"}),
                         r(ctx, _call()))
        return await warmcache.exec_cached(ctx, _call(), r)

    out = _run(go())
    assert r.n == 1 and out[5]["warm"] and warmcache.STATS["inflight_hits"] == 1


def test_other_tools_bypass_the_cache(on):
    r, ctx = Runner(), SimpleNamespace(principal=_p())
    _run(warmcache.exec_cached(ctx, _call("weather", {}), r))
    _run(warmcache.exec_cached(ctx, _call("weather", {}), r))
    assert r.n == 2 and not warmcache._CACHE


def test_work_space_principal_warms_nothing(on):
    r = _p("space-1", speaker="erin", space=SimpleNamespace(id="s1"))
    assert warmcache.warm(r, None, lambda: Runner()) == 0 and not warmcache._CACHE


def test_end_to_end_voice_socket_warms_and_first_turn_reuses(client, fake, monkeypatch):
    monkeypatch.setenv("VOICE_WARM_CALENDAR", "1")
    cal = {"events": [{"summary": "Dentista", "start": "2026-11-16T10:00:00+01:00",
                       "end": "2026-11-16T11:00:00+01:00", "owner": "erin"}]}
    fake.routes["GET mem0/v1/calendar/events"] = lambda req: httpx.Response(200, json=cal)
    with _open(client, fake) as ws:
        _hello(ws, tts=True)
        time.sleep(0.3)                                     # the warm-up runs in the background
        fake.llm_reply("Hai il dentista.")
        ws.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": "cosa c'è in agenda"}))
        _until_done(ws)
    cal_calls = [c for c in fake.calls if c.url.path.endswith("/v1/calendar/events")]
    assert len(cal_calls) == 1                              # warmed once, reused by the prefetch
    assert warmcache.STATS["hits"] + warmcache.STATS["inflight_hits"] >= 1


# ── ack cue ─────────────────────────────────────────────────────────────────
def test_cue_flags_default_off_and_surface_override(monkeypatch):
    monkeypatch.delenv("VOICE_ACK_HINT", raising=False)
    assert voice_cue.enabled() is False and voice_cue.after_ms("assist") == 1200
    monkeypatch.setenv("VOICE_ACK_AFTER_MS", "1000")
    monkeypatch.setenv("VOICE_ACK_AFTER_MS_CAR", "700")
    monkeypatch.setenv("VOICE_ACK_AFTER_MS_CHAT", "bad")
    assert voice_cue.after_ms("assist") == 1000 and voice_cue.after_ms("car") == 700
    assert voice_cue.after_ms("chat") == 1000
    monkeypatch.setenv("VOICE_ACK_AFTER_MS", "10")
    assert voice_cue.after_ms("assist") == voice_cue.MIN_AFTER_MS


def test_cue_is_only_for_predicted_slow_tools():
    dev = ["set_timer"]
    assert voice_cue.predicted_slow_tool("cosa ho domani in calendario", dev) == "calendar_list"
    assert voice_cue.predicted_slow_tool("cerca su internet il prezzo del gasolio", dev) == "web_search"
    assert voice_cue.predicted_slow_tool("metti un timer di cinque minuti", dev) == "set_timer"
    assert voice_cue.predicted_slow_tool("ciao come stai", dev) is None
    assert voice_cue.predicted_slow_tool("che tempo fa", dev) is None            # prefetched, quick
    assert voice_cue.predicted_slow_tool("aggiungi una riunione in agenda", dev) is None   # a write
    # a tool the pill profile does not offer does not count
    assert voice_cue.predicted_slow_tool("cosa ho in calendario", dev, server_allowed=["ask_brain"]) is None


def _voice_turn(ws, turn_id, text, fake):
    fake.stt_text = text
    ws.send_text(json.dumps({"type": "audio_start", "turn_id": turn_id}))
    ws.send_bytes(_pcm(6000, 6000, 6000, 6000, 20, 20))
    ws.send_text(json.dumps({"type": "audio_end", "turn_id": turn_id}))
    return _until_done(ws)[0]


def test_ack_hint_default_off_and_once_when_on(client, fake, monkeypatch):
    with _open(client, fake) as ws:
        _hello(ws, tts=False)
        fake.llm_reply("Hai il dentista.")
        msgs = _voice_turn(ws, "v1", "cosa ho domani in calendario", fake)
    assert not [m for m in msgs if m["type"] == "ack_hint"]            # default off
    monkeypatch.setenv("VOICE_ACK_HINT", "1")
    with _open(client, fake) as ws:
        _hello(ws, tts=False)
        fake.llm_reply("Hai il dentista.")
        msgs = _voice_turn(ws, "v2", "cosa ho domani in calendario", fake)
        hints = [m for m in msgs if m["type"] == "ack_hint"]
        assert len(hints) == 1 and hints[0]["after_ms"] == 1200 and hints[0]["turn_id"] == "v2"
        fake.llm_reply("Ciao a te.")
        msgs = _voice_turn(ws, "v3", "ciao come stai", fake)
        assert not [m for m in msgs if m["type"] == "ack_hint"]         # quick turn: no cue


# ── ws: recording, shadow, first_audio ──────────────────────────────────────
def _voice_meta(mid):
    return (history.store().get_message(mid)["meta"] or {}).get("voice")


def test_voice_turn_stores_the_timeline_only(client, fake):
    with _open(client, fake) as ws:
        _hello(ws, tts=True)
        fake.llm_reply("Nessuna luce accesa.")
        msgs = _voice_turn(ws, "v1", "quali luci sono accese", fake)
    mid = msgs[-1]["message_id"]
    v = _voice_meta(mid)
    assert v and v["stt_ms"] >= 0 and v["vad_tail_ms"] == 64 and "first_delta_ms" in v
    marks = [v[k] for k in voice_metrics.MARK_ORDER if k in v]
    assert marks == sorted(marks)
    assert "luci" not in json.dumps(v)
    pub = history.public_message(history.store().get_message(mid))
    assert "voice" not in pub and "voice" not in json.dumps(pub)


def test_text_turn_has_no_voice_record(client, fake):
    with _open(client, fake) as ws:
        _hello(ws, tts=False)
        fake.llm_reply("Ok.")
        ws.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": "ciao"}))
        msgs, _ = _until_done(ws)
    assert _voice_meta(msgs[-1]["message_id"]) is None


def test_ready_announces_first_audio(client, fake):
    with _open(client, fake) as ws:
        ws.send_text(json.dumps({"type": "hello", "device_id": "t", "tts": False}))
        assert "first_audio" in json.loads(ws.receive_text())["features"]


def test_first_audio_after_done_patches_the_stored_answer(client, fake):
    with _open(client, fake) as ws:
        _hello(ws, tts=False)
        fake.llm_reply("Nessuna.")
        msgs = _voice_turn(ws, "v1", "quali luci sono accese", fake)
        mid = msgs[-1]["message_id"]
        ws.send_text(json.dumps({"type": "first_audio", "turn_id": "v1",
                                 "speech_end_to_first_sample_ms": 1750}))
        ws.send_text(json.dumps({"type": "first_audio", "turn_id": "nope",
                                 "speech_end_to_first_sample_ms": 5}))      # unknown turn: ignored
        ws.send_text(json.dumps({"type": "first_audio", "turn_id": "v1",
                                 "speech_end_to_first_sample_ms": "bad"}))  # bad number: ignored
        ws.send_text(json.dumps({"type": "ping"}))
        assert json.loads(ws.receive_text())["type"] == "pong"              # no error for any of them
    assert _voice_meta(mid)["client_first_audio_ms"] == 1750


def test_non_finite_numbers_from_the_client_never_break_the_socket(client, fake):
    """`1e999` parses to Infinity: `round`/`int` raise OverflowError, which must not kill the connection."""
    with _open(client, fake) as ws:
        _hello(ws, tts=False)
        fake.llm_reply("Nessuna.")
        msgs = _voice_turn(ws, "v1", "quali luci sono accese", fake)
        mid = msgs[-1]["message_id"]
        ws.send_text('{"type":"first_audio","turn_id":"v1","speech_end_to_first_sample_ms":1e999}')
        ws.send_text('{"type":"first_audio","turn_id":"v1","speech_end_to_first_sample_ms":-1e999}')
        ws.send_text('{"type":"played","turn_id":"v1","played_ms":1e999}')
        ws.send_text(json.dumps({"type": "ping"}))
        assert json.loads(ws.receive_text())["type"] == "pong"
    assert "client_first_audio_ms" not in (_voice_meta(mid) or {})


def test_first_audio_right_after_audio_end_before_done(client, fake):
    with _open(client, fake) as ws:
        _hello(ws, tts=False)
        fake.stt_text = "quali luci sono accese"
        fake.llm_reply("Nessuna.")
        ws.send_text(json.dumps({"type": "audio_start", "turn_id": "v1"}))
        ws.send_bytes(_pcm(6000, 6000, 6000, 6000, 20, 20))
        ws.send_text(json.dumps({"type": "audio_end", "turn_id": "v1"}))
        ws.send_text(json.dumps({"type": "first_audio", "turn_id": "v1",
                                 "speech_end_to_first_sample_ms": 1600}))
        msgs, _ = _until_done(ws)
    assert _voice_meta(msgs[-1]["message_id"])["client_first_audio_ms"] == 1600


def test_old_client_never_sends_first_audio(client, fake):
    with _open(client, fake) as ws:
        _hello(ws, tts=False)
        fake.llm_reply("Nessuna.")
        msgs = _voice_turn(ws, "v1", "quali luci sono accese", fake)
    assert "client_first_audio_ms" not in _voice_meta(msgs[-1]["message_id"])


def test_health_deep_shows_counters_without_changing_status(client, fake):
    voice_metrics.COUNTERS.add({"partials": 2, "route_equal": True})
    r = client.get("/health/deep")
    body = r.json()
    assert body["voice"]["shadow_partials"]["turns_with_partials"] == 1
    assert "warm_calendar" in body["voice"] and body["status"] in ("ok", "degraded", "fail")


def test_warm_uses_the_home_timezone_day(on, monkeypatch):
    """Near midnight the system day and the home-timezone day differ: the warm
    window must be the one the router will ask for."""
    import datetime as dt
    monkeypatch.setattr(warmcache, "_today", lambda: dt.date(2026, 11, 16))
    seen = []

    class R(Runner):
        async def __call__(self, ctx, call):
            seen.append(call["function"]["arguments"])
            return await super().__call__(ctx, call)

    async def go():
        warmcache.warm(_p(), None, lambda: R())
        await asyncio.sleep(0.01)
    _run(go())
    assert any('"start": "2026-11-16"' in a and '"end": "2026-11-18"' in a for a in seen)


# ── ws: who the phone's speaker check said spoke (read by the end-of-conversation memory) ──

def _speaker_of_user_message(answer_id):
    st = history.store()
    return (st.get_message(st.get_message(answer_id)["parent_id"])["meta"] or {}).get("speaker")


def _turn_with_speaker(client, fake, tid, speaker):
    with _open(client, fake) as ws:
        _hello(ws, tts=False)
        fake.stt_text = "quali luci sono accese"
        fake.llm_reply("Nessuna.")
        ws.send_text(json.dumps({"type": "audio_start", "turn_id": tid}))
        ws.send_bytes(_pcm(6000, 6000, 6000, 6000, 20, 20))
        msg = {"type": "audio_end", "turn_id": tid}
        if speaker is not None:
            msg["speaker"] = speaker
        ws.send_text(json.dumps(msg))
        msgs, _ = _until_done(ws)
    return msgs[-1]["message_id"]


@pytest.mark.parametrize("sent,stored", [("user", "user"), ("other", "other"), ("USER", "user"),
                                         ("unknown", "unknown"), (None, "unknown"), ("root", "unknown")])
def test_speaker_verdict_is_stored_on_the_user_message(client, fake, sent, stored):
    assert _speaker_of_user_message(_turn_with_speaker(client, fake, "v1", sent)) == stored

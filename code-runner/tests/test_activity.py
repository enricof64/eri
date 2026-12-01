# SPDX-License-Identifier: AGPL-3.0-only
"""Live activity (SPEC §90): the egress proxy's view of each model call, the
llama-swap probe, and the runner's ephemeral `activity` events."""
import asyncio
import json
import os

import httpx
import pytest
from fastapi.testclient import TestClient

from code_runner import activity as act
from code_runner import egress, tokens
from code_runner.engine import PiEngine

from conftest import EGRESS_KEY, requires_git
from test_sessions import MODELS, SETTLED, ScriptPipe, finished_run, manager_with, policy, text, \
    tool_end, tool_start, until


def sse(*objs):
    return b"".join(b"data: " + json.dumps(o).encode() + b"\n\n" for o in objs) + b"data: [DONE]\n\n"


def delta(**d):
    return {"choices": [{"index": 0, "delta": d}]}


USAGE = {"choices": [], "usage": {"prompt_tokens": 1200, "completion_tokens": 3,
                                  "prompt_tokens_details": {"cached_tokens": 1000}}}


# ── the stream meter ────────────────────────────────────────────────────────

def test_stream_meter_counts_without_keeping_text():
    m = act.StreamMeter()
    raw = sse(delta(role="assistant"), delta(reasoning_content="hmm"), delta(content="Ciao"),
              delta(tool_calls=[{"index": 0}]), USAGE)
    out = []
    for i in range(0, len(raw), 7):            # chunks split anywhere, mid-line included
        out += m.feed(raw[i:i + 7])
    kinds = [k for k, _ in out]
    # SPEC §195: the reasoning delta also goes out as a `thought` (for the headlines); the answer never does
    assert kinds == ["thinking", "thought", "generating", "generating", "usage"]
    assert dict(out)["thought"] == "hmm"
    assert out[-1][1]["completion_tokens"] == 3
    assert "Ciao" not in repr(m.__dict__) and "hmm" not in repr(m.__dict__)      # the meter keeps no text
    assert m.feed(b'data: {"error": {"code": "rate_limit"}}\n') == [("error", "rate_limit")]
    assert m.feed(b"not sse\n: ping\n") == []


def test_tracker_phases_tps_and_last_call():
    async def go():
        tr = act.Tracker()
        await tr.begin("eri-high", 3500)
        assert tr.snapshot()["phase"] == act.REQUESTING
        v0 = tr.v
        tr._t0 -= 2.0                                   # the call started 2 s ago
        await tr.token(act.THINKING)
        snap = tr.snapshot()
        assert snap["phase"] == act.THINKING and snap["ttft_ms"] >= 1900 and tr.v > v0
        tr._first -= 1.0                                # first token 1 s ago
        for _ in range(9):
            await tr.token(act.GENERATING)
        snap = tr.snapshot()
        assert snap["phase"] == act.GENERATING and snap["tokens"] == 9 and snap["think_tokens"] == 1
        assert 5 <= snap["tps"] <= 10.5
        # counters do not bump the version more than once a second
        v1 = tr.v
        await tr.token(act.GENERATING)
        assert tr.v == v1
        tr.usage(USAGE["usage"])
        await tr.end()
        last = tr.snapshot()["last"]
        assert tr.snapshot()["phase"] == act.DONE
        assert last["prompt"] == 1200 and last["cached"] == 1000 and last["completion"] == 3
        assert last["ttft_ms"] >= 1900 and "tps" in last
        # a new call keeps the last one's numbers until it ends
        await tr.begin("eri-high", 10)
        assert tr.snapshot()["last"]["prompt"] == 1200 and tr.snapshot()["tokens"] == 0

    asyncio.run(go())


def test_tracker_long_poll_wakes_on_change():
    async def go():
        tr = act.Tracker()
        waiter = asyncio.create_task(tr.wait(0, 5))
        await asyncio.sleep(0.01)
        assert not waiter.done()
        await tr.begin("m", 0)
        snap = await asyncio.wait_for(waiter, 1)
        assert snap["phase"] == act.REQUESTING and snap["v"] >= 1
        assert (await tr.wait(tr.v, 0.05))["v"] == tr.v       # nothing new: answers at the timeout

    asyncio.run(go())


def test_read_slots_tells_ours_from_another_request():
    def slot(i, task, proc, n, cached=0):
        # as measured: while reading, n_prompt_tokens grows with the processed count
        return {"id": i, "id_task": task, "is_processing": proc, "n_prompt_tokens": n,
                "n_prompt_tokens_processed": n, "n_prompt_tokens_cache": cached, "next_token": [{"n_decoded": 193}]}

    seen = {}
    first = act.read_slots([slot(0, 7, True, 2000, 300), slot(1, 8, False, 0)], 10000, seen, now=10.0)
    assert first == {"busy": 1, "total": 2}                    # one look: nothing grows yet
    ours = act.read_slots([slot(0, 7, True, 6000, 300), slot(1, 8, False, 0)], 10000, seen, now=11.0)
    assert ours == {"busy": 1, "total": 2, "prefill": {"done": 6000, "rate": 4000, "total": 10000,
                                                       "estimated": True, "cached": 300}}
    # every slot busy with other work: a slot generating (count still) and a bigger prompt growing
    seen = {}
    other = [slot(0, 1, True, 500), slot(1, 2, True, 30000)]
    act.read_slots(other, 10000, seen, now=1.0)
    busy = act.read_slots([slot(0, 1, True, 500), slot(1, 2, True, 40000)], 10000, seen, now=2.0)
    assert busy == {"busy": 2, "total": 2}
    assert act.read_slots({"error": "not supported"}, 100) == {}


def test_upstream_only_for_the_configured_llama_swap():
    h = {"x-litellm-model-name": "openai/qwen-27b", "x-litellm-model-api-base": "http://llama-swap.test:8080/v1"}
    assert act.upstream_of(h, "http://llama-swap.test:8080") == "qwen-27b"
    assert act.upstream_of(h, "") is None
    cloud = {"x-litellm-model-name": "anthropic/claude", "x-litellm-model-api-base": "https://api.example"}
    assert act.upstream_of(cloud, "http://llama-swap.test:8080") is None


def test_prompt_estimate_learns_the_sessions_ratio():
    small = act.prompt_chars({"messages": [{"role": "user", "content": "x"}]})
    big = act.prompt_chars({"messages": [{"role": "user", "content": "x" * 3500}], "tools": [{"a": 1}]})
    assert small < 60 and 3500 < big < 3600

    async def go():
        tr = act.Tracker()
        await tr.begin("m", 7000)
        assert tr.st["prompt_est"] == 2000                      # 3.5 characters per token by default
        tr.usage({"prompt_tokens": 1000})
        await tr.end()
        await tr.begin("m", 14000)
        assert tr.st["prompt_est"] == 2000                      # this session: 7 characters per token

    asyncio.run(go())


# ── the llama-swap probe ────────────────────────────────────────────────────

class Swap:
    def __init__(self, state="ready", slots=None):
        self.state, self.slots, self.paths = state, slots or [], []

    def __call__(self, req):
        self.paths.append(req.url.path)
        if req.url.path == "/running":
            rows = [] if self.state is None else [{"model": "qwen-27b", "state": self.state}]
            return httpx.Response(200, json={"running": rows})
        n = sum(1 for p in self.paths if p.endswith("/slots"))
        return httpx.Response(200, json=self.slots(n) if callable(self.slots) else self.slots)


@pytest.fixture
def fast_probe(monkeypatch):
    monkeypatch.setattr(act, "PROBE_EVERY_S", 0.001)


def _probe_once(swap, upstream="qwen-27b", est=10000, until=None):
    async def go():
        tr = act.Tracker()
        await tr.begin("eri-high", round(est * act.DEFAULT_CHARS_PER_TOKEN))
        tr.st["upstream"] = upstream
        async with httpx.AsyncClient(transport=httpx.MockTransport(swap)) as c:
            task = asyncio.create_task(act.probe(c, "http://llama-swap.test:8080", tr, "eri-high"))
            for _ in range(500):
                await asyncio.sleep(0.002)
                if tr.st["phase"] != act.REQUESTING and (until is None or until(tr.st)):
                    break
            task.cancel()
        return tr.snapshot()
    return asyncio.run(go())


def test_probe_loading_never_touches_an_unloaded_model(fast_probe):
    for state in ("starting", None):            # swapping in, or not loaded at all
        swap = Swap(state=state)
        snap = _probe_once(swap)
        assert snap["phase"] == act.LOADING_MODEL and snap["loading"] == "qwen-27b"
        assert all(not p.startswith("/upstream/") for p in swap.paths)


def test_probe_prefill_and_busy(fast_probe):
    def reading(n):            # our prompt being read: +3000 tokens per probe
        return [{"id": 0, "id_task": 5, "is_processing": True, "n_prompt_tokens_processed": 3000 * n},
                {"id": 1, "is_processing": False}]

    snap = _probe_once(Swap(slots=reading), until=lambda st: (st.get("prefill") or {}).get("done", 0) >= 6000)
    assert snap["phase"] == act.PREFILL and snap["prefill"]["total"] == 10000 and snap["slots"]["total"] == 2
    still = [{"id": 0, "id_task": 1, "is_processing": True, "n_prompt_tokens_processed": 300}] * 2
    snap = _probe_once(Swap(slots=still))
    assert snap["phase"] == act.MODEL_BUSY and snap["slots"] == {"busy": 2, "total": 2}


# ── through the egress proxy ────────────────────────────────────────────────

class Upstream:
    def __init__(self):
        self.requests = []

    def __call__(self, req: httpx.Request):
        self.requests.append(req.url.path)
        if req.url.path.endswith("/priority"):
            return httpx.Response(200, json={"interactive": 0})
        return httpx.Response(200, content=sse(delta(reasoning_content="r"), delta(content="ok"), USAGE),
                              headers={"content-type": "text/event-stream",
                                       "x-litellm-model-name": "openai/qwen-27b",
                                       "x-litellm-model-api-base": "http://llama-swap.test:8080/v1"})


@pytest.fixture
def egress_client(monkeypatch):
    monkeypatch.setenv("CODE_EGRESS_KEY", EGRESS_KEY)
    monkeypatch.setenv("CODE_LLM_KEY", "real-litellm-key")
    monkeypatch.setenv("CODE_PRIORITY_URL", "")
    monkeypatch.setenv("CODE_LLAMA_SWAP_URL", "")
    act.STORE.clear()
    act.UPSTREAM.clear()
    up = Upstream()
    egress.TRANSPORT = httpx.MockTransport(up)
    with TestClient(egress.app) as c:
        yield c, up
    egress.TRANSPORT = None
    act.STORE.clear()


def _h(sid):
    return {"Authorization": "Bearer " + tokens.mint(EGRESS_KEY, sid, ["eri-high"], 60)}


def test_egress_activity_of_a_call_and_only_for_its_session(egress_client):
    c, up = egress_client
    r = c.post("/v1/chat/completions", headers=_h("s1"),
               json={"model": "eri-high", "stream": True, "messages": [{"role": "user", "content": "secret prompt"}]})
    assert r.status_code == 200 and b"[DONE]" in r.content
    snap = c.get("/activity/s1", headers=_h("s1")).json()
    assert snap["phase"] == act.DONE and snap["calls"] == 1 and snap["v"] > 0
    assert snap["last"]["prompt"] == 1200 and snap["last"]["cached"] == 1000 and snap["last"]["completion"] == 3
    assert "secret" not in json.dumps(snap) and "ok" not in json.dumps(snap.get("last"))
    # another session's token reads nothing of s1; no token, nothing at all
    assert c.get("/activity/s1", headers=_h("s2")).status_code == 401
    assert c.get("/activity/s1").status_code == 401
    # llama-swap is not configured: never probed, the alias is not learned
    assert act.UPSTREAM == {} and all(not p.startswith("/running") for p in up.requests)


def test_egress_learns_the_llama_swap_model(egress_client, monkeypatch):
    c, up = egress_client
    monkeypatch.setenv("CODE_LLAMA_SWAP_URL", "http://llama-swap.test:8080")
    c.post("/v1/chat/completions", headers=_h("s1"), json={"model": "eri-high", "stream": True, "messages": []})
    assert act.UPSTREAM == {"eri-high": "qwen-27b"}
    assert c.get("/activity/s1", headers=_h("s1")).json()["last"]["upstream"] == "qwen-27b"


def test_egress_waiting_turn_is_reported(monkeypatch):
    seen = []

    async def go():
        calls = []

        def handler(req):
            calls.append(1)
            return httpx.Response(200, json={"interactive": 2 if len(calls) < 2 else 0})

        async def fast_sleep(_):
            return None

        monkeypatch.setattr(egress.asyncio, "sleep", fast_sleep)
        tr = act.Tracker()
        await tr.begin("m", 0)

        async def on_wait(n):
            await tr.phase(act.WAITING_TURN, interactive=n)
            seen.append(tr.snapshot())

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            conf = {"priority_url": "http://assist.test/p", "priority_token": "pt", "priority_wait": 30}
            await egress.yield_to_interactive(c, conf, on_wait)

    asyncio.run(go())
    assert seen and seen[0]["phase"] == act.WAITING_TURN and seen[0]["interactive"] == 2


# ── the runner's activity events ────────────────────────────────────────────

def _activity(sess):
    return [e for e in sess.events if e["type"] == "activity"]


@requires_git
def test_runner_activity_is_ephemeral_and_follows_the_run(env):
    seen = []
    pipe = ScriptPipe([[text("Leggo."), tool_start("c1", "bash", {"command": "ls"}), policy("q1", "bash", {"command": "ls"})],
                       [tool_end("c1", "bash"), {"type": "auto_retry_start", "attempt": 1, "maxAttempts": 3,
                                                  "delayMs": 2000, "errorMessage": "502 Bad Gateway"},
                        text("Fatto."), SETTLED]])
    m = manager_with([pipe])
    gate = asyncio.Event()

    async def feed(sess):
        await gate.wait()
        yield {"v": 1, "phase": "generating", "tokens": 40, "tps": 21.5, "elapsed_ms": 1500, "upstream": "qwen-27b"}

    m.llm_feed = feed
    orig = m.set_activity

    async def spy(sess, phase, since=None, **d):
        await orig(sess, phase, since=since, **d)
        seen.append(dict(sess.activity))
        if phase == "retrying":
            gate.set()
            await asyncio.sleep(0.05)

    m.set_activity = spy

    async def go():
        sess = await m.create("alice", "new", "Elenca", "eri-nothink", MODELS, slug="demo")
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    phases = [a["phase"] for a in seen]
    assert phases[:3] == ["starting", "requesting", "tool"]
    assert "retrying" in phases and phases[-1] == "idle"
    tool = next(a for a in seen if a["phase"] == "tool")
    assert tool["tool"] == "bash" and tool["args"] == "ls"
    retry = next(a for a in seen if a["phase"] == "retrying")
    assert retry["attempt"] == 1 and retry["max"] == 3 and retry["delay_ms"] == 2000
    # the egress snapshot after the retry becomes the phase, with its numbers
    gen = next(a for a in seen if a["phase"] == "generating")
    assert gen["llm"]["tps"] == 21.5 and gen["llm"]["upstream"] == "qwen-27b"
    # one activity event in memory, none in the log; the session tells it only while active
    assert len(_activity(sess)) == 1 and _activity(sess)[0]["phase"] == "idle"
    with open(os.path.join(env["state"], "sessions", sess.id, "events.jsonl")) as f:
        assert "activity" not in f.read()
    assert sess.public()["activity"] is None and sess.public()["full_access"] is False
    # a late reader gets the phase's time as of now, not as of the emission
    sess.activity["since"] -= 30
    late = asyncio.run(m.wait_events(sess, 0, timeout=0))
    assert [e for e in late if e["type"] == "activity"][0]["elapsed_ms"] >= 30000


@requires_git
def test_runner_queue_ahead_hides_another_persons_session(env):
    p1 = ScriptPipe([[text("a")]])
    p2 = ScriptPipe([[text("b"), SETTLED]])
    p3 = ScriptPipe([[text("c"), SETTLED]])
    m = manager_with([p1, p2, p3])
    m.llm_feed = None

    async def go():
        s1 = await m.create("bob", "new", "Bob's secret refactor", "eri-nothink", MODELS, slug="one")
        await until(s1, "text_delta")
        s2 = await m.create("alice", "new", "Alice task", "eri-nothink", MODELS, slug="two")
        await until(s2, "status", status="queued")
        s3 = await m.create("alice", "new", "Alice second", "eri-nothink", MODELS, slug="three")
        await until(s3, "status", status="queued")
        a3 = s3.public()["activity"]
        p1.q.put_nowait(json.dumps(SETTLED).encode() + b"\n")
        for s in (s1, s2, s3):
            await finished_run(s)
        return a3

    a3 = asyncio.run(go())
    assert a3["phase"] == "queued" and a3["position"] == 2
    bob, alice = a3["ahead"]
    assert bob == {"kind": "code", "own": False, "state": "running"}
    assert alice["own"] is True and alice["title"] and alice["state"] == "queued"
    assert "secret" not in json.dumps(a3)


def test_on_llm_keeps_the_runner_phase_while_a_tool_runs():
    from code_runner.sessions import Manager, Session

    async def go():
        m = Manager.__new__(Manager)
        sess = Session.__new__(Session)
        sess.status, sess.activity, sess.seq, sess.events, sess.cond = "running", {}, 0, [], None
        await Manager.set_activity(m, sess, "tool", tool="bash", args="pytest")
        await Manager._on_llm(m, sess, {"v": 3, "phase": "prefill", "elapsed_ms": 10})
        assert sess.activity["phase"] == "tool" and sess.activity["llm"] == {}
        await Manager.set_activity(m, sess, "requesting")
        await Manager._on_llm(m, sess, {"v": 4, "phase": "done", "last": {"tps": 30.0}})
        assert sess.activity["phase"] == "processing" and sess.activity["llm"]["last"]["tps"] == 30.0

    asyncio.run(go())


def test_pi_retry_event_is_normalized():
    ev = {"type": "auto_retry_start", "attempt": 2, "maxAttempts": 3, "delayMs": 4000, "errorMessage": "overloaded"}
    assert PiEngine(None).normalize(ev) == [{"kind": "retry", "attempt": 2, "max": 3, "delay_ms": 4000,
                                             "error": "overloaded"}]


def test_wait_events_waits_inside_the_restart_seq_gap(env):
    """After a restart seq jumps past the log (ACTIVITY_SEQ_GAP): a client whose
    last seq falls in that gap must WAIT, not get [] at once (the SSE loop then
    spun forever and froze the runner)."""
    m = manager_with([])
    m.llm_feed = None

    async def go():
        sess = await m.create("alice", "new", "", "eri-nothink", MODELS, slug="gap", start=False)
        last = sess.events[-1]["seq"]
        sess.seq = last + 1000                  # as load_all leaves it
        loop = asyncio.get_running_loop()
        t0 = loop.time()
        assert await m.wait_events(sess, last + 1, timeout=0.2) == []
        assert loop.time() - t0 >= 0.15         # it waited (the old code returned at once)
        # a new event wakes it with that event only
        waiter = asyncio.create_task(m.wait_events(sess, last + 1, timeout=5))
        await asyncio.sleep(0.05)
        await m.emit(sess, {"type": "status", "status": "idle"})
        got = await asyncio.wait_for(waiter, 2)
        assert [e["seq"] for e in got] == [sess.seq]
        # events already there come back at once
        assert await m.wait_events(sess, 0, timeout=5)

    asyncio.run(go())

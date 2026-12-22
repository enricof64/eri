# SPDX-License-Identifier: MPL-2.0
"""SPEC 943.8.4 and 943.12: resolution order, the privacy test on the RECORDED outgoing request, sources, TTL, cap, stale on outage."""
from datetime import datetime, timedelta, timezone

from plan_b34_support import run

from finance_agent.plan.lookup import Lookup
from finance_agent.plan.store_subs import MemorySubsStore

T0 = datetime(2026, 3, 1, 12, tzinfo=timezone.utc)


class Clock:
    now = T0

    def __call__(self):
        return self.now


def make(results=None, claims=None, boom=False, cap=50):
    st, clk = MemorySubsStore(), Clock()
    calls = []

    async def search(q):
        calls.append(q)
        if boom:
            raise RuntimeError("down")
        return results if results is not None else [{"title": "About ExampleFlix", "url": "https://example.com/about", "snippet": "x"}]

    async def summarise(name, res):
        return claims if claims is not None else {"kind": "subscription", "service_group": "video streaming",
                                                   "claims": [{"text": "ExampleFlix is a video streaming service.", "source_url": "https://example.com/about"}]}
    return Lookup(st, search, summarise, cap=cap, clock=clk), st, clk, calls


def test_the_only_thing_sent_is_the_name_and_the_generic_word():
    lk, st, clk, calls = make()
    r = run(lk.resolve("alice", "EXAMPLEF", "ExampleFlix", True))
    assert r["status"] == "web" and r["sources"][0]["url"] == "https://example.com/about" and r["sources"][0]["fetched_at"]
    assert lk.sent == calls == ["ExampleFlix subscription"]
    run(lk.resolve("alice", "EXAMPLEF", "ExampleFlix", True, word="company"))     # cached now: nothing more is sent
    assert len(lk.sent) == 1
    cached = run(st.cache_get("exampleflix"))
    assert "alice" not in str(cached) and set(cached) == {"result", "sources", "fetched_at", "expires_at"}      # global: no person data


def test_resolution_order_person_then_cache_then_web_then_unknown():
    lk, st, clk, calls = make()
    pid = run(st.add_profile("alice", {"name": "My Streamer", "kind": "subscription", "what_it_is": "what I said"}))
    run(st.add_alias("alice", "EXAMPLEF", {}, pid))
    r = run(lk.resolve("alice", "EXAMPLEF", "ExampleFlix", True))
    assert r["status"] == "person" and r["what_it_is"] == "what I said" and calls == []
    assert run(lk.resolve("bob", "EXAMPLEF", "ExampleFlix", False))["status"] == "unknown"      # bob does not see alice's definition; web off
    assert calls == []


def test_never_looked_up():
    lk, st, clk, calls = make()
    for name in ("VIR SEPA INST EMIS /MOTIF dinner", "12", "ab", "1234567"):
        assert run(lk.resolve("alice", "K", name, True))["status"] == "never_looked_up"
    assert calls == []


def test_a_claim_without_a_source_is_not_stored_and_ambiguity_is_unknown():
    lk, st, clk, calls = make(claims={"kind": "other", "claims": [{"text": "A fine company", "source_url": "https://nowhere.test/x"}]})
    r = run(lk.resolve("alice", "K", "ExampleFlix", True))
    assert r["status"] == "unknown" and run(st.cache_get("exampleflix")) is None
    lk2, st2, *_ = make(claims={"ambiguous": True, "claims": []})
    assert run(lk2.resolve("alice", "K", "ExampleFlix", True))["status"] == "unknown"
    lk3, st3, *_ = make(results=[])
    assert run(lk3.resolve("alice", "K", "ExampleFlix", True))["reason"] == "nothing found"


def test_ttl_cap_and_stale_cache_on_outage():
    lk, st, clk, calls = make()
    run(lk.resolve("alice", "K", "ExampleFlix", True))
    clk.now = T0 + timedelta(days=89)
    run(lk.resolve("alice", "K", "ExampleFlix", True))
    assert len(calls) == 1                                                            # still fresh at 89 days
    clk.now = T0 + timedelta(days=91)
    run(lk.resolve("alice", "K", "ExampleFlix", True))
    assert len(calls) == 2                                                            # expired: looked up again
    lk.search = _boom
    clk.now = T0 + timedelta(days=300)
    r = run(lk.resolve("alice", "K", "ExampleFlix", True))
    assert r["status"] == "cache" and r["stale"] is True                              # outage: the stale answer, flagged
    capped, st2, *_ = make(cap=1)
    run(capped.resolve("alice", "K", "ExampleFlix", True))
    r2 = run(capped.resolve("alice", "K", "OtherName", True))
    assert r2["status"] == "unknown" and "limit" in r2["reason"] and len(capped.sent) == 1


async def _boom(q):
    raise RuntimeError("down")


def test_web_off_never_calls_out():
    lk, st, clk, calls = make()
    r = run(lk.resolve("alice", "K", "ExampleFlix", False))
    assert r["status"] == "unknown" and calls == [] and lk.sent == []

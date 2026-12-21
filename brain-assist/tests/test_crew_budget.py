# SPDX-License-Identifier: MPL-2.0
"""Phase 7 of the unified schedules: cost control of a scheduled crew run (`crews/budget.py`).

A schedule targeting a crew may carry a `budget` (`max_steps`, `token_cap`); the run is metered member by member
and stopped before the next member starts. Consult sub-turns are faked: no model, no network."""
import asyncio
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from assist.agents import consult
from assist.crews import budget
from assist.errors import ApiError

from test_crews import A, B, body, ids, mk_agent, mk_crew, world  # noqa: F401  (fixtures)


def test_clean_accepts_known_keys_and_refuses_the_rest():
    assert budget.clean(None) is None and budget.clean({}) is None
    assert budget.clean({"token_cap": 5000, "max_steps": 10}) == {"token_cap": 5000, "max_steps": 10}
    for bad in ({"token_cap": 10}, {"max_steps": 0}, {"token_cap": "many"}, {"nope": 1}, {"token_cap": True}, [1]):
        with pytest.raises(ApiError) as e:
            budget.clean(bad)
        assert e.value.code == "schedule.budget" if hasattr(e.value, "code") else True


def test_meter_stops_at_the_cap_and_sums_the_members():
    m = budget.Meter(token_cap=1000, max_steps=0)
    res = SimpleNamespace(timings={"llm": [{"prompt_tokens": 300, "completion_tokens": 100}]})
    m.add("a", res, 1)
    m.check()                                    # 400 < 1000
    m.add("b", res, 1)
    m.add("c", res, 1)                           # 1200 >= 1000
    with pytest.raises(ApiError):
        m.check()
    usage = {}
    m.into(usage)
    assert usage["prompt_tokens"] == 900 and usage["completion_tokens"] == 300 and usage["steps"] == 3


def test_no_budget_means_no_cap():
    m = budget.Meter()
    m.add("a", SimpleNamespace(timings={"llm": [{"prompt_tokens": 10**7}]}), 5)
    m.check()


def metered_turns(monkeypatch, tokens=600):
    calls = []

    async def sub(p, a, text, **kw):
        calls.append(a["name"])
        out = "APPROVED" if a["name"] == "Reviewer" else "ok " + a["name"]
        return SimpleNamespace(text=out, steps=[{"kind": "tool"}], sources=[],
                               timings={"llm": [{"prompt_tokens": tokens, "completion_tokens": 0}]})
    monkeypatch.setattr(consult, "_sub_turn", sub)
    return calls


def test_budget_is_refused_for_a_target_that_is_not_a_crew(world, client, ids):  # noqa: F811
    sch = {"name": "x", "prompt": "p", "schedule": {"kind": "daily", "time": "08:00"}, "budget": {"token_cap": 5000}}
    r = client.post("/v1/schedules", json=sch, headers=A)
    assert r.status_code == 422, r.text


def test_a_crew_schedule_stops_at_its_token_cap_and_records_the_tokens(world, client, ids, monkeypatch, tmp_path):  # noqa: F811
    from assist import notify
    from assist.schedules import runner as sched, store as sstore
    monkeypatch.setenv("SCHEDULES_STORE", str(tmp_path / "schedules.sqlite"))
    monkeypatch.setenv("SCHEDULES_TZ", "Europe/Paris")
    monkeypatch.setenv("MCP_STORE", str(tmp_path / "mcp.sqlite"))

    async def nn(*a, **k):
        return notify.DeliveryResult(user_id="alice", category="job", requested="push", delivered=True, notification_id="n")
    monkeypatch.setattr(notify, "notify", nn)
    calls = metered_turns(monkeypatch, tokens=600)
    cid = mk_crew(client, ids)["id"]
    sch = {"name": "Nightly", "prompt": "check the build", "schedule": {"kind": "daily", "time": "08:00"},
           "agent_id": f"crew:{cid}"}
    r = client.post("/v1/schedules", json={**sch, "budget": {"token_cap": 1000}}, headers=A)
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["budget"] == {"token_cap": 1000}
    assert client.post("/v1/schedules", json={**sch, "budget": {"token_cap": 5}}, headers=A).status_code == 422
    t = datetime(2026, 10, 12, 8, 0, tzinfo=ZoneInfo("Europe/Paris")).timestamp()
    sstore.update(d["id"], {"next_run": t})
    sched.tick(t)
    asyncio.run(sched.run_pending(t))
    run = sstore.runs_for(d["id"], 1)[0]
    assert run["status"] == "failed" and "crews.budget_exceeded" in (run["error"] or ""), run
    assert calls == ["Planner", "Writer"]        # 600 + 600 >= 1000: Reviewer and Lead never started
    assert run["tokens"] == 1200
    # removing the budget (null) lets the same crew finish
    assert client.patch(f"/v1/schedules/{d['id']}", json={"budget": None}, headers=A).status_code == 200
    assert "budget" not in client.get(f"/v1/schedules/{d['id']}", headers=A).json()
    calls.clear()
    client.post(f"/v1/schedules/{d['id']}/run", headers=A)
    asyncio.run(sched.run_pending())
    run = sstore.runs_for(d["id"], 1)[0]
    assert run["status"] == "ok" and calls == ["Planner", "Writer", "Reviewer", "Lead"], run

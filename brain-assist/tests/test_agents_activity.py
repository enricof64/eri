# SPDX-License-Identifier: MPL-2.0
# ruff: noqa: F811
"""The «who is doing what» list: pure merge/ordering/degraded with fake sources, plus the route (404 while off, not
shadowed by the agent id route, real roster and background-job sources, one person never sees another's rows).
Fictional people only (alice, carol)."""
import asyncio

import pytest

from assist import bgtasks
from assist.agents import activity
from test_agent_autonomy import HA, HC, connect, env, new_agent  # noqa: F401
from test_agent_caps import _clean_flags  # noqa: F401


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("AGENTS_ACTIVITY", "1")
    monkeypatch.setenv("AGENT_ROSTER_ENABLED", "1")


def _src(*rows):
    async def f(p):
        return list(rows)
    return f


async def _boom(p):
    raise RuntimeError("down")


async def _slow(p):
    await asyncio.sleep(5)
    return []


def test_order_and_counts_with_fake_sources():
    r = activity.row
    got = asyncio.run(activity.collect(None, {
        "a": _src(r("agent", "1", "Nova", "idle", since=1), r("agent", "2", "Luna", "waiting", since=2)),
        "b": _src(r("code", "3", "build", "working", since=9), r("crew", "4", "run", "failed", since=5)),
    }))
    assert [x["id"] for x in got["rows"]] == ["2", "3", "4", "1"]
    assert got["counts"] == {"working": 1, "waiting": 1, "idle": 1, "failed": 1, "paused": 0}
    assert got["degraded"] == []
    assert got["rows"][0]["open"] == {"route": ""}


def test_a_broken_or_slow_source_is_named_and_the_rest_answers(monkeypatch):
    monkeypatch.setattr(activity, "SOURCE_BUDGET_S", 0.05)
    got = asyncio.run(activity.collect(None, {"ok": _src(activity.row("agent", "1", "Nova", "idle")),
                                              "bad": _boom, "slow": _slow}))
    assert [x["id"] for x in got["rows"]] == ["1"]
    assert got["degraded"] == ["bad", "slow"]


def test_row_text_is_clipped():
    assert len(activity.row("agent", "1", "x" * 500, "idle", detail="y" * 500)["name"]) == 120


def test_off_by_default(client, env):
    r = client.get("/v1/agents/activity", headers=HA)
    assert r.status_code == 404


def test_route_not_shadowed_and_lists_the_roster(client, env, on):
    a = new_agent(client, name="Nova")
    r = client.get("/v1/agents/activity", headers=HA)
    assert r.status_code == 200
    j = r.json()
    assert j["degraded"] == []
    assert [(x["kind"], x["id"], x["name"]) for x in j["rows"]] == [("agent", a["id"], "Nova")]
    assert j["rows"][0]["state"] in activity.STATES


def test_roster_off_degrades_only_the_roster(client, env, monkeypatch):
    monkeypatch.setenv("AGENTS_ACTIVITY", "1")
    monkeypatch.delenv("AGENT_ROSTER_ENABLED", raising=False)
    j = client.get("/v1/agents/activity", headers=HA).json()
    assert j["degraded"] == ["roster"] and j["rows"] == []


def test_running_crew_and_consult_jobs_are_listed_per_person(client, env, on):
    from assist.auth import Principal
    alice = Principal("alice", ("alice",), "t", "alice")
    carol = Principal("carol", ("carol",), "t", "carol")
    c = bgtasks.enqueue(alice, "weekly review", origin=bgtasks.ORIGIN_CREW)
    k = bgtasks.enqueue(alice, "Nova: check the invoice", origin=bgtasks.ORIGIN_CONSULT)
    bgtasks.enqueue(carol, "carol's job", origin=bgtasks.ORIGIN_CONSULT)
    bgtasks.enqueue(alice, "not an agent job", origin="assist")
    got = {x["id"]: x for x in asyncio.run(activity.collect(alice, {"c": activity._crews, "k": activity._consults}))["rows"]}
    tid = lambda row: row["id"] if isinstance(row, dict) else row   # noqa: E731
    assert set(got) == {tid(c), tid(k)}
    assert got[tid(c)]["kind"] == "crew" and got[tid(c)]["open"]["route"] == f"/v1/crews/runs/{tid(c)}"
    assert got[tid(k)]["kind"] == "consult" and got[tid(k)]["detail"] == "queued"

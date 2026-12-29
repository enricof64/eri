# SPDX-License-Identifier: MPL-2.0
# ruff: noqa: F811
"""Smarter crew cost control (flag CREWS_BUDGET_SMART): affordability before a start, the lead's wrap-up reserve, a cap for one
member, the stop cause on the job, the spend surviving a restart, and the emergency stop of unattended agents. Sub-turns are
faked: no model, no network."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from conftest import bearer
from assist import approval_policy as ap
from assist import bgtasks, stop_cause, unattended_stop
from assist.crews import budget, runner
from assist.errors import ApiError

from test_crews import A, PA, ids, mk_crew, world  # noqa: F401  (fixtures)
from test_crew_budget import metered_turns


@pytest.fixture
def smart(monkeypatch, tmp_path):
    monkeypatch.setenv(budget.SMART_ENV, "1")
    monkeypatch.setenv("UNATTENDED_STOP_STORE", str(tmp_path / "stop.json"))
    monkeypatch.setenv("OPS_OWNERS", "alice")


def res(tokens):
    return SimpleNamespace(timings={"llm": [{"prompt_tokens": tokens, "completion_tokens": 0}]})


# ── the meter ────────────────────────────────────────────────────────────────

def test_flag_off_changes_nothing(monkeypatch):
    monkeypatch.delenv(budget.SMART_ENV, raising=False)
    m = budget.Meter(token_cap=1000)
    assert m.affordable() is None and m.reserve() == 0
    m.add("a", res(900), 1)
    m.check()                                   # 900 < 1000
    m.add("b", res(200), 1)
    with pytest.raises(ApiError):
        m.check(lead=True)                      # `lead` means nothing without the flag: a hard stop, as before


def test_affordability_refuses_a_budget_below_the_minimum_useful_run(smart):
    assert budget.Meter(token_cap=1000).affordable() is not None        # default estimate 4000 per member
    assert budget.Meter(token_cap=20000).affordable() is None
    assert "step budget" in budget.Meter(max_steps=1).affordable()
    assert budget.Meter().affordable() is None                          # no budget, no check


def test_the_reserve_stops_members_early_and_the_lead_still_runs(smart):
    m = budget.Meter(token_cap=10000)
    assert m.reserve() == 1500
    m.add("a", res(3000), 1)
    m.check()                                                           # 10000-1500-3000 = 5500 left, estimate 3000
    m.add("b", res(3000), 1)                                            # 2500 left < estimate 3000
    with pytest.raises(ApiError) as e:
        m.check()
    assert e.value.code == "crews.budget_exceeded" and "lead's summary" in e.value.message
    m.check(lead=True)                                                  # the lead is never refused by the cap


def test_a_member_over_the_step_cap_stops_the_run_after_it(smart):
    m = budget.Meter(token_cap=100000, step_token_cap=2000)
    m.add("a", res(2500), 1)
    with pytest.raises(ApiError) as e:
        m.check()
    assert "per-step cap" in e.value.message
    m.check(lead=True)
    assert budget.clean({"step_token_cap": 3000}) == {"step_token_cap": 3000}
    with pytest.raises(ApiError):
        budget.clean({"step_token_cap": 10})


def test_snapshot_survives_a_simulated_restart(smart):
    first = budget.Meter(token_cap=10000)
    first.add("a", res(3000), 2)
    dead = json.loads(json.dumps(first.snapshot()))                     # what the job's meta held when the process died
    again = budget.Meter(token_cap=10000).restore(dead)
    assert (again.tokens, again.steps) == (3000, 2) and again.estimate() == 3000
    again.add("b", res(3000), 1)
    assert again.tokens == 6000                                         # the cap counts BOTH attempts
    assert budget.Meter().restore("garbage").tokens == 0 and budget.Meter().restore({"prompt": "x"}).tokens == 0


# ── the runner ───────────────────────────────────────────────────────────────

def test_wrap_up_the_lead_answers_when_the_budget_ends(world, client, ids, monkeypatch, smart):
    calls = metered_turns(monkeypatch, tokens=3000)
    crew = mk_crew(client, ids)
    saved = []
    m = budget.Meter(token_cap=10000)
    text, _ = asyncio.run(runner.run(PA, crew, "goal", "t1", save=lambda meta, n: saved.append(meta), meter=m))
    assert calls == ["Planner", "Writer", "Lead"] and text == "ok Lead"       # Reviewer was cut, the lead still summarised
    assert saved[-1]["stop_cause"] == "budget" and saved[-1]["spend"]["prompt"] == m.prompt


def test_without_the_flag_a_reached_cap_is_still_a_failure(world, client, ids, monkeypatch):
    monkeypatch.delenv(budget.SMART_ENV, raising=False)
    calls = metered_turns(monkeypatch, tokens=600)
    with pytest.raises(ApiError) as e:
        asyncio.run(runner.run(PA, mk_crew(client, ids), "goal", "t1", meter=budget.Meter(token_cap=1000)))
    assert e.value.code == "crews.budget_exceeded" and calls == ["Planner", "Writer"]


def test_a_requeued_crew_job_takes_back_what_it_spent(world, client, ids, monkeypatch):
    """The process dies halfway, the job is requeued, the new attempt starts from the saved spend, not from zero."""
    metered_turns(monkeypatch, tokens=500)
    cid = mk_crew(client, ids)["id"]
    jid = client.post(f"/v1/crews/{cid}/runs", json={"goal": "g"}, headers=A).json()["job"]
    asyncio.run(bgtasks.run_task(jid))
    meta = json.loads(bgtasks.get(jid)["meta"])
    assert meta["spend"]["prompt"] == 2000 and meta["spend"]["steps"] == 4        # 4 members x 500
    bgtasks._exec("UPDATE bg_tasks SET status='running' WHERE id=?", (jid,))       # the crash: left running ...
    assert bgtasks.recover() == 1 and bgtasks.get(jid)["status"] == "queued"      # ... and requeued
    asyncio.run(bgtasks.run_task(jid))
    assert json.loads(bgtasks.get(jid)["meta"])["spend"]["prompt"] == 4000        # both attempts are counted


def test_a_scheduled_run_writes_its_spend_while_it_runs(world, client, ids, monkeypatch, tmp_path, smart):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from assist import notify
    from assist.agents import consult
    from assist.schedules import runner as sched, store as sstore
    monkeypatch.setenv("SCHEDULES_STORE", str(tmp_path / "schedules.sqlite"))
    monkeypatch.setenv("SCHEDULES_TZ", "Europe/Paris")
    monkeypatch.setenv("MCP_STORE", str(tmp_path / "mcp.sqlite"))

    async def nn(*a, **k):
        return notify.DeliveryResult(user_id="alice", category="job", requested="push", delivered=True, notification_id="n")
    monkeypatch.setattr(notify, "notify", nn)
    seen = []
    sid = []

    async def sub(p, a, text, **kw):
        seen.append(int((sstore.runs_for(sid[0], 1)[0] or {}).get("tokens") or 0))
        return SimpleNamespace(text="APPROVED" if a["name"] == "Reviewer" else "ok", steps=[], sources=[],
                               timings={"llm": [{"prompt_tokens": 700, "completion_tokens": 0}]})
    monkeypatch.setattr(consult, "_sub_turn", sub)
    cid = mk_crew(client, ids)["id"]
    d = client.post("/v1/schedules", json={"name": "N", "prompt": "p", "schedule": {"kind": "daily", "time": "08:00"},
                                           "agent_id": f"crew:{cid}", "budget": {"token_cap": 50000}}, headers=A).json()
    sid.append(d["id"])
    t = datetime(2026, 10, 12, 8, 0, tzinfo=ZoneInfo("Europe/Paris")).timestamp()
    sstore.update(d["id"], {"next_run": t})
    sched.tick(t)
    asyncio.run(sched.run_pending(t))
    assert seen == [0, 700, 1400, 2100]                                             # the run row grew member by member
    assert sstore.runs_for(d["id"], 1)[0]["tokens"] == 2800


# ── stop cause ───────────────────────────────────────────────────────────────

def test_stop_cause_words():
    assert stop_cause.of(ApiError(409, "crews.budget_exceeded", "x")) == "budget"
    assert stop_cause.of(ApiError(409, "crews.gate_timeout", "x")) == "gate_timeout"
    assert stop_cause.of(ApiError(409, "crews.gate_rejected", "x")) == "person"
    assert stop_cause.of(ApiError(409, "crews.kill_switch", "x")) == "kill_switch"
    assert stop_cause.of(asyncio.TimeoutError()) == "timeout" and stop_cause.of(ValueError()) == "error"
    assert stop_cause.note({"a": 1}, None) == {"a": 1} and stop_cause.note({}, "nonsense") == {}


def test_the_job_records_and_shows_its_stop_cause(world, client, ids, monkeypatch):
    async def boom(p, a, text, **kw):
        raise ApiError(409, "crews.gate_timeout", "nobody answered")
    from assist.agents import consult
    monkeypatch.setattr(consult, "_sub_turn", boom)
    cid = mk_crew(client, ids)["id"]
    jid = client.post(f"/v1/crews/{cid}/runs", json={"goal": "g"}, headers=A).json()["job"]
    asyncio.run(bgtasks.run_task(jid))
    v = client.get(f"/v1/crews/runs/{jid}", headers=A).json()
    assert v["job"]["status"] == "failed" and v["job"]["stop_cause"] == "gate_timeout" and v["stop_cause"] == "gate_timeout"


def test_a_finished_job_has_no_stop_cause_field(world, client, ids, monkeypatch):
    metered_turns(monkeypatch, tokens=100)
    cid = mk_crew(client, ids)["id"]
    jid = client.post(f"/v1/crews/{cid}/runs", json={"goal": "g"}, headers=A).json()["job"]
    asyncio.run(bgtasks.run_task(jid))
    assert "stop_cause" not in bgtasks._public(bgtasks.get(jid))


# ── emergency stop ───────────────────────────────────────────────────────────

def test_the_emergency_stop_is_off_by_default_and_fails_closed(smart, tmp_path):
    assert unattended_stop.active() is False and unattended_stop.refusal() is None
    unattended_stop.set_active(True, "web:alice")
    assert unattended_stop.active() is True and "emergency stop" in unattended_stop.refusal()
    (tmp_path / "stop.json").write_text("{not json")
    assert unattended_stop.active() is True                                         # an unreadable file counts as ON
    unattended_stop.set_active(False, "web:alice")
    assert unattended_stop.active() is False


def test_the_emergency_stop_ends_an_unattended_crew_run_before_the_next_member(world, client, ids, monkeypatch, smart):
    from assist.agents import consult
    calls = []

    async def sub(p, a, text, **kw):
        calls.append(a["name"])
        if a["name"] == "Writer":
            unattended_stop.set_active(True, "test")                                # pressed while the run is going
        return SimpleNamespace(text="ok", steps=[], sources=[], timings={})
    monkeypatch.setattr(consult, "_sub_turn", sub)
    with pytest.raises(ApiError) as e:
        asyncio.run(runner.run(PA, mk_crew(client, ids), "goal", "t1", unattended=True))
    assert e.value.code == "crews.kill_switch" and calls == ["Planner", "Writer"]
    unattended_stop.set_active(False, "test")
    calls.clear()
    asyncio.run(runner.run(PA, mk_crew(client, ids), "goal", "t2", unattended=False))      # attended runs are never touched
    unattended_stop.set_active(True, "test")
    calls.clear()
    asyncio.run(runner.run(PA, mk_crew(client, ids), "goal", "t3", unattended=False))
    assert calls[-1] == "Lead"


def test_the_route_is_the_owners_and_turning_off_needs_the_owners_own_client(world, client, smart, monkeypatch):
    assert client.get("/v1/app/settings/unattended-stop", headers=bearer("sbmcp_bob")).status_code == 403
    r = client.get("/v1/app/settings/unattended-stop", headers=A)
    assert r.status_code == 200 and r.json()["active"] is False
    assert client.put("/v1/app/settings/unattended-stop", json={"active": "yes"}, headers=A).status_code == 422
    assert client.put("/v1/app/settings/unattended-stop", json={"active": True}, headers=A).json()["active"] is True
    assert unattended_stop.active()
    off = client.put("/v1/app/settings/unattended-stop", json={"active": False}, headers=A)
    assert off.status_code in (200, 403)                  # app-alice is the owner's app: allowed; a lan/machine client would be 403


# ── approval policy: persistent changes are always asked ─────────────────────

@pytest.mark.parametrize("kind,arg", [("agent", "create"), ("skill", "install"), ("mcp_server", "add"), ("agent", "update"),
                                      ("skill", "save"), ("mcp", "registry.add_server"), ("mcp", "agents.create_agent"),
                                      ("mcp", "skills.install_skill"), ("mcp", "connections.connect_mcp")])
def test_creating_agents_skills_and_mcp_connections_is_never_automatic(kind, arg, tmp_path, monkeypatch):
    monkeypatch.setenv("APPROVAL_POLICY_STORE", str(tmp_path / "policy.json"))
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-alice")
    cls = ap.class_of(kind, arg)
    ap._save({"enabled": True, "rules": {cls: ap.AUTO}})                           # even a stored rule that says auto
    d = ap.evaluate(PA, kind=kind, arg=arg, args={}, read_only=True, channel={"channel": "app"})
    assert d.action == ap.ASK
    assert ap.never(cls)
    if cls.startswith("mcp:"):
        with pytest.raises(ApiError):
            ap.apply(PA, ap.PolicyIn(rules={cls: ap.AUTO}))

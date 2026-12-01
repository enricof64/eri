# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811
"""SPEC §425: per-agent caps with `stops: unattended`. A person's message always runs, a turn is never cut mid-way,
the warning at 80 % and the stop at 100 % are told once per period, a manual «Run now» is never blocked, caps count
only their own agent, and with every flag off an autonomous run is exactly what it was. Fictional people only."""
import asyncio
import pathlib

import pytest

from assist.agents import caps
from assist.agents import service as agents_svc
from assist.history import service as history
from assist.schedules import runner, store as sstore
from test_agent_autonomy import HA, HC, env, new_agent  # noqa: F401
from test_schedules import at, create

T0 = at(2026, 10, 12, 8, 0)
FLAGS = ("AGENT_ROSTER_ENABLED", "AGENT_HOME_CHANNEL", "AGENT_CAPS_UNATTENDED", "AGENT_CAPS_WARN_PCT")


@pytest.fixture(autouse=True)
def _clean_flags(monkeypatch):
    for k in FLAGS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ASSIST_LANG", "en")


@pytest.fixture
def enforce(monkeypatch):
    monkeypatch.setenv("AGENT_CAPS_UNATTENDED", "1")


def auto_agent(client, level="read", **caps_):
    a = new_agent(client)
    body = {"autonomy": level}
    if caps_:
        body["caps"] = caps_
    r = client.patch(f"/v1/agents/{a['id']}", headers=HA, json=body)
    assert r.status_code == 200, r.text
    return r.json()


def new_schedule(client, aid):
    return create(client, agent_id=aid)


def unattended(sid, fake, reply="done"):
    """One cron tick and its run (the slot is forced due)."""
    sstore.update(sid, {"next_run": T0})
    ids = runner.tick(T0)
    if ids:
        fake.llm_reply(reply)
    asyncio.run(runner.run_pending(T0))
    return sstore.runs_for(sid, 1)[0]


def messages(aid):
    conv = history.store().latest_by_key("alice", f"agent:{aid}:auto")
    return history.store().all_messages(conv["id"]) if conv else []


def llm_calls(fake):
    return len([c for c in fake.calls if c.url.path.endswith("/chat/completions")])


# ── validation and flags ────────────────────────────────────────────────────

def test_flags_off_caps_are_not_a_thing(client, env):
    a = new_agent(client)
    r = client.patch(f"/v1/agents/{a['id']}", headers=HA, json={"caps": {"daily_runs": 3}})
    assert r.status_code == 404 and r.json()["error"]["code"] == "agents.caps_off"
    assert "caps" not in client.get(f"/v1/agents/{a['id']}", headers=HA).json()
    aut = client.get("/v1/agents/tools", headers=HA).json()["autonomy"]
    assert not ({"roster", "home_channel", "caps", "caps_enforced"} & set(aut))
    assert client.get("/v1/agents/roster", headers=HA).status_code == 404
    assert client.post(f"/v1/agents/{a['id']}/home", headers=HA).status_code == 404


def test_validation_and_public_shape(client, env, monkeypatch):
    monkeypatch.setenv("AGENT_ROSTER_ENABLED", "1")          # any W5 flag accepts the field
    a = new_agent(client)
    url = f"/v1/agents/{a['id']}"
    for bad in ({"daily_runs": 0}, {"daily_runs": "x"}, {"daily_runs": True}, {"daily_runs": 1.5},
                {"monthly_tokens": -3}, {"stops": "always"}, {"whatever": 1}, "nope"):
        assert client.patch(url, headers=HA, json={"caps": bad}).status_code == 422, bad
    r = client.patch(url, headers=HA, json={"caps": {"daily_runs": 6, "monthly_tokens": 500000, "monthly_amount": 4}})
    assert r.status_code == 200
    assert r.json()["caps"] == {"daily_runs": 6, "monthly_tokens": 500000, "monthly_amount": 4.0, "stops": "unattended"}
    assert r.json()["budget"] == {"monthly": 4.0}                     # one money cap, not two
    # a partial patch keeps what is not named; null clears
    r = client.patch(url, headers=HA, json={"caps": {"daily_runs": None}})
    assert r.json()["caps"] == {"monthly_tokens": 500000, "monthly_amount": 4.0, "stops": "unattended"}
    r = client.patch(url, headers=HA, json={"caps": {"monthly_tokens": None, "monthly_amount": None}})
    assert "caps" not in r.json() and r.json()["budget"] is None
    # only an editor may set them
    assert client.patch(url, headers=HC, json={"caps": {"daily_runs": 1}}).status_code in (403, 404)
    aut = client.get("/v1/agents/tools", headers=HA).json()["autonomy"]
    assert aut["roster"] is True and aut["caps"] is True and "caps_enforced" not in aut


def test_exports_and_duplicates_do_not_carry_caps_or_usage(client, env, monkeypatch):
    monkeypatch.setenv("AGENT_ROSTER_ENABLED", "1")
    a = auto_agent(client, "read", daily_runs=2)
    agents_svc.store().update(a["id"], {"meta": {**agents_svc.store().get(a["id"])["meta"],
                                                 "usage": {"day": "2026-01-01", "runs": 9}}})
    exp = client.get(f"/v1/agents/{a['id']}/export", headers=HA).json()
    assert "caps" not in str(exp) and "usage" not in str(exp)


# ── semantics ───────────────────────────────────────────────────────────────

def test_daily_cap_stops_unattended_runs_and_tells_it_once(client, fake, env, enforce):
    a = auto_agent(client, "read", daily_runs=2)
    s = new_schedule(client, a["id"])
    assert unattended(s["id"], fake)["status"] == "ok" and unattended(s["id"], fake)["status"] == "ok"
    before = llm_calls(fake)
    n_msgs, n_push = len(messages(a["id"])), len(env["notify"].sent)
    third = unattended(s["id"], fake)
    assert third["status"] == "skipped" and "daily limit of 2" in third["error"]
    assert llm_calls(fake) == before                                   # no model call
    msgs = messages(a["id"])
    assert len(msgs) == n_msgs + 1 and "daily limit of 2" in msgs[-1]["content"]
    assert msgs[-1]["role"] == "assistant"                             # one line, no repeated prompt
    assert len(env["notify"].sent) == n_push + 1
    fourth = unattended(s["id"], fake)                                 # the same period: silent
    assert fourth["status"] == "skipped" and len(messages(a["id"])) == n_msgs + 1
    assert len(env["notify"].sent) == n_push + 1 and llm_calls(fake) == before


def test_manual_run_is_a_persons_request_and_never_blocked(client, fake, env, enforce):
    a = auto_agent(client, "read", daily_runs=1)
    s = new_schedule(client, a["id"])
    assert unattended(s["id"], fake)["status"] == "ok"
    assert unattended(s["id"], fake)["status"] == "skipped"
    fake.llm_reply("by hand")
    r = client.post(f"/v1/schedules/{s['id']}/run", headers=HA)
    assert r.status_code == 202
    asyncio.run(runner.run_pending(T0))
    run = sstore.runs_for(s["id"], 1)[0]
    assert run["trigger"] == "manual" and run["status"] == "ok"


def test_warning_once_at_the_threshold_in_the_agents_channel(client, fake, env, enforce):
    a = auto_agent(client, "read", daily_runs=5)
    s = new_schedule(client, a["id"])
    for _ in range(3):
        unattended(s["id"], fake)
    assert not [m for m in messages(a["id"]) if (m.get("meta") or {}).get("kind") == "agent_caps_warning"]
    unattended(s["id"], fake)                                           # 4 of 5 = 80 %
    warns = [m for m in messages(a["id"]) if (m.get("meta") or {}).get("kind") == "agent_caps_warning"]
    assert len(warns) == 1 and "80%" in warns[0]["content"]
    unattended(s["id"], fake)                                           # 5 of 5: the stop is for the NEXT run
    assert len([m for m in messages(a["id"]) if (m.get("meta") or {}).get("kind") == "agent_caps_warning"]) == 1
    assert unattended(s["id"], fake)["status"] == "skipped"


def test_a_run_that_crosses_the_cap_is_never_cut(client, fake, env, enforce):
    a = auto_agent(client, "read", monthly_tokens=150)                  # each fake run spends 110 tokens
    s = new_schedule(client, a["id"])
    assert unattended(s["id"], fake)["status"] == "ok"                   # 110 < 150: starts
    second = unattended(s["id"], fake)                                  # starts at 110 < 150, ends at 220: still ok
    assert second["status"] == "ok" and second["tokens"] == 110
    third = unattended(s["id"], fake)
    assert third["status"] == "skipped" and "monthly limit of 150 tokens" in third["error"]


def test_caps_count_only_their_own_agent(client, fake, env, enforce):
    a = auto_agent(client, "read", daily_runs=1)
    b = auto_agent(client, "read")
    sa, sb = new_schedule(client, a["id"]), new_schedule(client, b["id"])
    assert unattended(sa["id"], fake)["status"] == "ok"
    assert unattended(sa["id"], fake)["status"] == "skipped"
    for _ in range(3):
        assert unattended(sb["id"], fake)["status"] == "ok"             # B has no cap and was not counted for A
    assert agents_svc.store().get(b["id"])["meta"]["usage"]["runs"] == 3


def test_a_run_skipped_by_the_money_budget_does_not_count_as_a_run(client, fake, env, enforce, monkeypatch):
    from assist.agents import autonomy
    a = auto_agent(client, "read", daily_runs=5)
    s = new_schedule(client, a["id"])
    with monkeypatch.context() as m:
        m.setattr(autonomy, "budget_block", lambda *x: "monthly budget of this agent used up")
        assert unattended(s["id"], fake)["status"] == "skipped"
    assert caps.usage_of(agents_svc.store().get(a["id"])["meta"], __import__("time").time())["runs_today"] == 0
    assert unattended(s["id"], fake)["status"] == "ok"
    assert caps.usage_of(agents_svc.store().get(a["id"])["meta"], __import__("time").time())["runs_today"] == 1


def test_caps_stored_but_not_enforced_without_the_enforce_flag(client, fake, env, monkeypatch):
    monkeypatch.setenv("AGENT_ROSTER_ENABLED", "1")
    a = auto_agent(client, "read", daily_runs=1)
    s = new_schedule(client, a["id"])
    assert unattended(s["id"], fake)["status"] == "ok" and unattended(s["id"], fake)["status"] == "ok"
    m = agents_svc.store().get(a["id"])["meta"]
    assert m["usage"]["runs"] == 2 and "caps_state" not in m          # counted and shown, not enforced, nothing told
    assert not [x for x in messages(a["id"]) if (x.get("meta") or {}).get("kind") == "agent_caps_warning"]


def test_off_agent_without_autonomy_is_not_capped(client, fake, env, enforce):
    a = new_agent(client)                                               # autonomy off: today's schedule flow
    s = new_schedule(client, a["id"])
    assert unattended(s["id"], fake)["status"] == "ok"
    assert "usage" not in agents_svc.store().get(a["id"])["meta"]


def test_periods_roll_over():
    import time
    now = time.time()
    meta = {"usage": {"day": caps.day_key(now), "runs": 4, "month": caps.month_key(now), "tokens": 900}}
    assert caps.usage_of(meta, now) == {"runs_today": 4, "month_tokens": 900}
    assert caps.usage_of(meta, now + 86400 * 40) == {"runs_today": 0, "month_tokens": 0}


def test_meter_flags_warn_and_blocked(monkeypatch):
    import time
    now = time.time()
    a = {"id": "x", "meta": {"caps": {"daily_runs": 5, "stops": "unattended"},
                             "usage": {"day": caps.day_key(now), "runs": 4}}}
    m = caps.meter(a, now)
    assert m["warn"] is True and m["blocked"] is False and m["cap_runs"] == 5 and m["runs_today"] == 4
    a["meta"]["usage"]["runs"] = 5
    assert caps.meter(a, now)["blocked"] is True and caps.meter(a, now)["warn"] is False
    monkeypatch.setenv("AGENT_CAPS_WARN_PCT", "90")
    a["meta"]["usage"]["runs"] = 4
    assert caps.meter(a, now)["warn"] is False and caps.warn_pct() == 90
    monkeypatch.setenv("AGENT_CAPS_WARN_PCT", "250")
    assert caps.warn_pct() == 80


# ── flag off = what it was; canaries ────────────────────────────────────────

def test_flags_off_an_autonomous_run_is_unchanged(client, fake, env):
    a = auto_agent(client, "read")
    s = new_schedule(client, a["id"])
    run = unattended(s["id"], fake)
    assert run["status"] == "ok" and run["tokens"] is None           # tokens are written only with checks (W4) or W5
    conv = history.store().latest_by_key("alice", f"agent:{a['id']}:auto")
    assert conv["meta"] == {"agent_id": a["id"]} and not conv.get("pinned")
    m = agents_svc.store().get(a["id"])["meta"]
    assert "usage" not in m and "caps_state" not in m and "home" not in m and "caps" not in m
    kinds = [(x.get("meta") or {}).get("kind") for x in messages(a["id"])]
    assert kinds == ["scheduled_prompt", "scheduled_result"]


def test_nothing_in_the_chat_path_or_the_tools_can_reach_the_caps():
    """A person's message always runs and a model can never change a cap: nothing outside agents/ and the
    scheduler's runner imports the caps, the home or the roster."""
    root = pathlib.Path(__file__).resolve().parent.parent / "assist"
    offenders = []
    for f in root.rglob("*.py"):
        rel = f.relative_to(root).as_posix()
        if rel.startswith(("agents/", "schedules/")) or rel == "main.py":
            continue
        src = f.read_text()
        if any(x in src for x in ("agents import caps", "agents.caps", "agents import home", "agents.home",
                                  "agents import roster", "agents.roster")):
            offenders.append(rel)
    assert offenders == []
    for f in (root / "agents").glob("*.py"):
        if f.name in ("caps.py", "home.py", "roster.py", "roster_routes.py", "routes.py", "autonomy.py"):
            continue
        assert "caps.check_unattended" not in f.read_text(), f.name
    assert "check_unattended" not in (root / "agents" / "consult.py").read_text()


def test_approval_policy_still_asks_on_the_schedule_channel(monkeypatch, tmp_path):
    from assist import approval_policy as ap
    from test_approval_policy import CLS, ev, turn_on
    monkeypatch.setenv("APPROVAL_POLICY_STORE", str(tmp_path / "policy.json"))     # never the real store
    monkeypatch.setenv("OPS_OWNERS", "alice")
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-alice")
    monkeypatch.setenv("OPS_APPROVALS_STORE", str(tmp_path / "ap.sqlite"))
    for k in ("AGENT_ROSTER_ENABLED", "AGENT_HOME_CHANNEL", "AGENT_CAPS_UNATTENDED"):
        monkeypatch.setenv(k, "1")
    turn_on({CLS: ap.AUTO})
    assert ev(channel={"channel": "app"}).auto                      # the policy is really on for an interactive turn
    assert ev(channel={"channel": "schedule"}).action == ap.ASK

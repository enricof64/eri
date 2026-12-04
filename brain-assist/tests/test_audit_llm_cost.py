# SPDX-License-Identifier: AGPL-3.0-only
"""LLM-quality audit 2026-12-04, N8: a paid model's usage is recorded when the turn is cancelled or fails, and a turn
has a spend ceiling; the cloud context cap is 100k by default."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from assist import model_registry, paid_models
from assist import context as budget
from assist.errors import ApiError
from assist.orchestration import loop


def _st(model="paid-x"):
    pr = SimpleNamespace(speaker="alice", user_id="alice")
    return SimpleNamespace(model=model, timings={"llm": []}, ctx=SimpleNamespace(principal=pr, conversation={"id": "c1"}),
                           spend_stop=False, turn_id="t1")


@pytest.fixture
def ledger(monkeypatch):
    rows = []
    monkeypatch.setattr(model_registry, "is_paid", lambda m: m == "paid-x")

    def record(who, model, source, conv, tin, tout, crd=0, cwr=0):
        rows.append((who, model, tin, tout))
        return {"cost": 0.01 * (tin + tout) / 1000, "currency": "EUR", "cache_read": crd, "cache_write": cwr}
    monkeypatch.setattr(paid_models, "record", record)
    monkeypatch.setattr(paid_models, "ensure_budget", lambda m, p: None)
    return rows


def _step(st, tin, tout):
    st.timings["llm"].append({"prompt_tokens": tin, "completion_tokens": tout})


def test_usage_is_written_without_a_normal_finish(ledger):
    st = _st()
    _step(st, 1000, 200)
    loop._record_paid(st)                      # what the `finally` of _run now does for a cancelled or failed turn
    assert ledger == [("alice", "paid-x", 1000, 200)]
    loop._record_paid(st)                      # and a later normal finish does not count it twice
    assert len(ledger) == 1
    _step(st, 1500, 100)
    loop._record_paid(st)
    assert ledger[-1] == ("alice", "paid-x", 1500, 100) and st.timings["paid"]["input"] == 2500


def test_the_turn_ceiling_stops_the_loop_after_the_step_that_crossed_it(ledger, monkeypatch):
    monkeypatch.setenv("PAID_TURN_MAX_COST", "0.05")
    st = _st()
    _step(st, 2000, 500)
    loop._spend_check(st)
    assert st.spend_stop is False              # 0.025 so far
    _step(st, 3000, 500)
    loop._spend_check(st)
    assert st.spend_stop is True and st.timings["spend_stop"] >= 0.05


def test_ceiling_can_be_turned_off_and_local_models_are_never_checked(ledger, monkeypatch):
    monkeypatch.setenv("PAID_TURN_MAX_COST", "0")
    st = _st()
    _step(st, 900000, 9000)
    loop._spend_check(st)
    assert st.spend_stop is False
    local = _st("local-model")
    _step(local, 900000, 9000)
    loop._spend_check(local)
    assert ledger and all(r[1] == "paid-x" for r in ledger)


def test_monthly_budget_is_checked_after_each_paid_step(ledger, monkeypatch):
    def over(m, p):
        raise ApiError(402, "models.budget_exceeded", "used up")
    monkeypatch.setattr(paid_models, "ensure_budget", over)
    st = _st()
    _step(st, 10, 10)
    with pytest.raises(ApiError):
        loop._spend_check(st)
    assert ledger                              # the tokens already spent were written before refusing


def test_cloud_context_cap_defaults_to_100k(monkeypatch):
    monkeypatch.delenv("CONTEXT_MAX_TOKENS_CLOUD", raising=False)
    assert budget.cfg()["max_tokens_cloud"] == 100000


# ── whole turns through the real loop with a paid model ──────────────────────────────────────────────────
@pytest.fixture
def paid_turn(fake, monkeypatch, mem_tasks):
    from conftest import bearer
    from assist import config
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human"}]
    fake.task_store = mem_tasks([{"id": 7, "title": "Water the plants", "priority": 1}])
    monkeypatch.setenv("MAX_STEPS", "8")
    config.reset()
    rows = []
    monkeypatch.setattr(model_registry, "is_paid", lambda m: True)
    monkeypatch.setattr(paid_models, "record", lambda who, model, src, conv, tin, tout, crd=0, cwr=0: (
        rows.append((who, tin, tout)) or {"cost": 1.0, "currency": "EUR", "cache_read": 0, "cache_write": 0}))
    monkeypatch.setattr(paid_models, "ensure_budget", lambda m, p: None)
    yield fake, rows, bearer("sbmcp_alice")
    config.reset()


def test_a_failing_second_step_still_records_the_first(paid_turn, monkeypatch):
    fake, rows, h = paid_turn
    fake.llm_reply("", tool_calls=[("task_list", {})])

    def over(m, p):
        raise ApiError(402, "models.budget_exceeded", "used up")
    monkeypatch.setattr(paid_models, "ensure_budget", over)       # refused after the first paid step
    from fastapi.testclient import TestClient
    from assist.main import app
    client = TestClient(app)
    client.post("/v1/assist", json={"text": "what is on my list"}, headers=h)
    assert rows, "the usage of the step that ran was recorded although the turn failed"


def test_a_turn_over_its_ceiling_makes_one_last_step_without_tools(paid_turn, monkeypatch):
    fake, rows, h = paid_turn
    monkeypatch.setenv("PAID_TURN_MAX_COST", "0.5")          # each recorded step costs 1.0
    fake.llm_reply("", tool_calls=[("task_list", {})])
    fake.llm_reply("Here is what I found.")
    from fastapi.testclient import TestClient
    from assist.main import app
    d = TestClient(app).post("/v1/assist", json={"text": "what is on my list"}, headers=h).json()
    last = fake.llm_requests[-1]
    assert not last.get("tools") and "cost limit of this turn" in json.dumps(last["messages"])
    assert d["timings"]["spend_stop"] >= 0.5 and d["text"] == "Here is what I found."

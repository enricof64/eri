# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer slice CF0 (docs/dev/eri-finance-cashflow.md 14): flags OFF by default, the person's switch and knobs validated, the status route
gated like every plan route, the status of the service byte-identical while the layer is off. Invented data."""
import re
from pathlib import Path

import pytest

from finance_agent import app as appmod
from finance_agent.native import store as nstore
from finance_agent.plan import flags, settings
from finance_agent.plan.settings import MemorySettings

P = "/app/view/v1"
NATIVE = Path(nstore.__file__).parent
ALL = {"FINANCE_PLAN_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1", "FINANCE_VIEW_ENABLED": "1", "FINANCE_PLAN_CASHFLOW": "1"}


def test_every_part_is_off_by_default_and_needs_the_cashflow_feature():
    assert not any(flags.cashflow_part(p, {}) for p in flags.CASHFLOW_PARTS)
    only_part = {**{k: v for k, v in ALL.items() if k != "FINANCE_PLAN_CASHFLOW"}, "FINANCE_PLAN_CASHFLOW_TAX": "1"}
    assert flags.cashflow_part("TAX", only_part) is False                       # the part without its feature stays off
    assert flags.cashflow_part("TAX", {**ALL, "FINANCE_PLAN_CASHFLOW_TAX": "1"}) is True
    assert flags.cashflow_part("ROLES", {**ALL, "FINANCE_PLAN_CASHFLOW_TAX": "1"}) is False
    with pytest.raises(ValueError):
        flags.cashflow_part("NOPE", ALL)
    assert "CASHFLOW" in flags.FEATURES


def test_settings_knobs_are_validated_and_default_to_the_decided_values():
    d = settings.PlanSetting()
    assert (d.cashflow_enabled, d.notify_trend, d.period_mode, d.quiet_from, d.quiet_to) == (False, False, "auto", "21:00", "08:00")
    assert settings.clean({"period_mode": "manual_day", "quiet_from": "22:30", "notify_trend": True, "cashflow_enabled": True})["quiet_from"] == "22:30"
    for bad in ({"period_mode": "weekly"}, {"quiet_from": "25:00"}, {"quiet_to": "8"}, {"notify_trend": "yes"}, {"cashflow_enabled": 1}):
        with pytest.raises(ValueError):
            settings.clean(bad)


def test_the_cf0_file_is_additive_idempotent_and_has_a_rollback():
    up = re.sub(r"--[^\n]*", "", (NATIVE / "schema_plan_cf0.sql").read_text())
    down = re.sub(r"--[^\n]*", "", (NATIVE / "schema_plan_cf0_rollback.sql").read_text())
    assert up.count("CREATE TABLE") == up.count("CREATE TABLE IF NOT EXISTS") == 3
    assert up.count("ADD COLUMN") == up.count("ADD COLUMN IF NOT EXISTS")
    assert not re.search(r"\bDROP\b|\bTRUNCATE\b|\bDELETE FROM\b|\bUPDATE finance\.", up)
    assert "liquidity_role" not in up.replace("NEVER written", "")               # the role is resolved at read time, never written back
    assert "DROP TABLE IF EXISTS finance.account_role" in down and "DROP COLUMN IF EXISTS cashflow_enabled" in down
    assert "UNIQUE (person, account_id)" in up                                    # one role per account per person
    assert "quiet_from text" in up and "time NOT NULL" not in up                  # no time cast in the statements
    assert "schema_plan_cf0.sql" in (NATIVE / "store.py").read_text()


@pytest.fixture
def cf(client, monkeypatch):
    for k, v in ALL.items():
        monkeypatch.setenv(k, v)
    st = appmod.app.state
    from finance_agent.native.store import MemoryStore
    st.native_store = MemoryStore()
    st.plan_settings = MemorySettings()
    st.plan_settings_ready = True
    yield client, st
    for k in ("native_store", "plan_settings", "plan_settings_ready"):
        setattr(st, k, None)


def test_the_status_route_is_hidden_and_404_while_off(client, monkeypatch):
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    assert not [p for p in client.get("/openapi.json").json()["paths"] if "cashflow" in p]
    assert client.get(P + "/cashflow/status").status_code == 404
    assert "cashflow" not in client.get(P + "/status").json()["capabilities"]      # byte-identical status while the plan is off


def test_the_status_route_needs_the_person_switch_and_reports_the_parts(cf):
    c, st = cf
    assert c.get(P + "/cashflow/status").status_code == 404                          # flags on, the person's plan switch off
    c.put(P + "/native/plan/setting", json={"enabled": True})
    assert c.get(P + "/status").json()["capabilities"]["cashflow"] is False         # plan on, the cash-flow switch off: no capability, and the route says 404
    assert c.get(P + "/cashflow/status").status_code == 404
    c.put(P + "/native/plan/setting", json={"cashflow_enabled": True, "quiet_from": "22:00"})
    assert c.get(P + "/status").json()["capabilities"]["cashflow"] is True
    d = c.get(P + "/cashflow/status").json()
    assert d["capability"] == "cashflow" and "estimate" not in d
    assert set(d["parts"]) == {p.lower() for p in flags.CASHFLOW_PARTS} and not any(d["parts"].values())
    assert d["setting"] == {"period_mode": "auto", "notify_trend": False, "quiet_from": "22:00", "quiet_to": "08:00"}
    assert c.put(P + "/native/plan/setting", json={"quiet_to": "late"}).status_code == 422


import asyncio
import os

DSN = os.environ.get("FINANCE_PLAN_PG_TEST_DSN", "")


@pytest.mark.skipif(not DSN, reason="FINANCE_PLAN_PG_TEST_DSN (a throw-away Postgres) is not set")
def test_live_the_settings_statements_run_and_the_new_knobs_round_trip():
    """The statements of `PgSettings` read and write the new columns: a failure here would silently switch every plan route off
    (`runtime.person_setting` turns a store error into «off»), so it is checked against a real server."""
    async def go():
        s = settings.PgSettings(DSN)
        await s.ensure_schema()
        before = await s.get("alice")
        assert before.cashflow_enabled is False and before.quiet_from == "21:00" and before.period_mode == "auto"
        await s.put("alice", {"enabled": True, "cashflow_enabled": True, "notify_trend": True, "period_mode": "calendar_month", "quiet_from": "22:15", "quiet_to": "07:30"})
        got = await s.get("alice")
        assert (got.enabled, got.cashflow_enabled, got.notify_trend, got.period_mode, got.quiet_from, got.quiet_to) == (True, True, True, "calendar_month", "22:15", "07:30")
        assert await s.enabled_persons() == ["alice"]
        other = await s.get("bob")
        assert other.cashflow_enabled is False                                           # per person
    asyncio.run(go())

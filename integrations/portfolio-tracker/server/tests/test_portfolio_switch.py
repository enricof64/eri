# SPDX-License-Identifier: MPL-2.0
"""SPEC 942.11, slice P6: the per-person switch between the wrapper's investments and the native portfolio, the probation gate, the
audited override, the gate on the read path, the schema wiring and the status. Synthetic data only."""
import json
import logging
import sys
import types
from datetime import date

import pytest
from portfolio_store_support import FakePg, make_backend
from portfolio_switch_support import ACC, CAROL, DAVE, TODAY, SwitchPg, on, probation, run, seed

from finance_agent.native import store as NS
from finance_agent.native.portfolio import parity
from finance_agent.native.portfolio import switch as SW
from finance_agent.native.portfolio import wf_import
from finance_agent.native.portfolio.recompute import recompute_account
from finance_agent.native.portfolio.source import InMemoryPortfolioSource, PortfolioData, source_from
from finance_agent.native.portfolio.types import CostMethod


@pytest.fixture(params=["memory", "pg"])
def sstore(request, monkeypatch):
    """The switch store on both backends: the memory twin and Postgres through a fake driver."""
    if request.param == "memory":
        return SW.MemorySwitchStore()
    SwitchPg().install(monkeypatch)
    return SW.PgSwitchStore("postgresql://fake")


@pytest.fixture
def world(monkeypatch, tmp_path):
    """A flag-on server with Carol's seeded portfolio, a boundary recorded for her account and a probation file."""
    on(monkeypatch)
    be = make_backend("memory", monkeypatch)
    run(seed(be))
    env = {"FINANCE_NATIVE_ENABLED": "1", "FINANCE_PORTFOLIO_ENABLED": "1",
           wf_import.ENV_BOUNDARIES: str(tmp_path / "boundaries.json"),
           parity.ENV_STATE: str(tmp_path / "parity.json")}
    return types.SimpleNamespace(be=be, env=env, tmp=tmp_path)


def finish(w, person=CAROL, **kw):
    """A passed probation recorded for `person` and the history boundary recorded for her account."""
    wf_import.record_boundary(ACC, date(2026, 6, 1), w.env)
    (w.tmp / "parity.json").write_text(json.dumps({"people": {person: probation(**kw)}}))


def sw(w, store, target="native", person=CAROL, **kw):
    return run(SW.switch(store, w.be.store, person, target, TODAY, env=w.env, **kw))


# ── eligibility and the flip ──────────────────────────────────────────────────

def test_the_default_is_the_wrapper_and_the_native_source_needs_the_probation(world, sstore):
    assert run(SW.source_of(sstore, CAROL)) == "wrapper"
    el = run(SW.eligibility(world.be.store, CAROL, TODAY, world.env))
    assert not el.ok and el.flag and not el.history and "history" in el.reason
    wf_import.record_boundary(ACC, date(2026, 6, 1), world.env)
    (world.tmp / "parity.json").write_text(json.dumps({"people": {CAROL: probation(days=12)}}))
    with pytest.raises(SW.SwitchRefused) as e:
        sw(world, sstore)
    assert e.value.code == "not_ready" and "12 of 30" in e.value.message and "override" in e.value.message
    assert run(SW.source_of(sstore, CAROL)) == "wrapper" and run(sstore.get(CAROL)) is None        # nothing was written


@pytest.mark.parametrize("kw,why", [
    ({"days": 29}, "29 of 30"), ({"month_end": False}, "probation is not over"), ({"dividend": False}, "probation is not over"),
    ({"split": False}, "probation is not over"), ({"result": "fail"}, "failed"), ({"last": "2026-12-05"}, "older than seven days")])
def test_each_probation_rule_blocks_the_switch(world, sstore, kw, why):
    finish(world, **kw)
    with pytest.raises(SW.SwitchRefused) as e:
        sw(world, sstore)
    assert why in e.value.message


def test_a_clean_probation_allows_the_switch_and_it_is_one_row_with_a_trail(world, sstore):
    finish(world)
    assert run(SW.eligibility(world.be.store, CAROL, TODAY, world.env)).ok
    r = sw(world, sstore)
    assert r == {"source": "native", "previous_source": "wrapper", "changed": True, "override": False}
    assert run(SW.source_of(sstore, CAROL)) == "native" and run(sstore.get(CAROL))["override"] is False
    assert [a["kind"] for a in run(sstore.audit(CAROL))] == ["switch"]
    assert sw(world, sstore)["changed"] is False                                   # idempotent
    assert run(world.be.store.activities(CAROL)) and run(world.be.store.accounts(CAROL))   # nothing copied, nothing deleted


def test_back_to_the_wrapper_at_any_time_even_with_the_flag_off_and_the_portfolio_stays(world, sstore, monkeypatch):
    finish(world)
    sw(world, sstore)
    n = len(run(world.be.store.activities(CAROL)))
    monkeypatch.delenv("FINANCE_PORTFOLIO_ENABLED")
    env_off = {k: v for k, v in world.env.items() if k != "FINANCE_PORTFOLIO_ENABLED"}
    r = run(SW.switch(sstore, world.be.store, CAROL, "wrapper", TODAY, env=env_off))
    assert r["source"] == "wrapper" and r["previous_source"] == "native" and r["changed"]
    assert run(SW.source_of(sstore, CAROL)) == "wrapper"
    assert len(run(world.be.store.activities(CAROL))) == n                           # the native portfolio tables stay
    assert [a["kind"] for a in run(sstore.audit(CAROL))] == ["revert", "switch"]
    finish(world)                                                                     # and a later switch is possible again
    assert sw(world, sstore)["source"] == "native"


def test_the_flag_is_never_overridable(world, sstore, monkeypatch):
    finish(world)
    monkeypatch.delenv("FINANCE_PORTFOLIO_ENABLED")
    env_off = {k: v for k, v in world.env.items() if k != "FINANCE_PORTFOLIO_ENABLED"}
    with pytest.raises(SW.SwitchRefused) as e:
        run(SW.switch(sstore, world.be.store, CAROL, "native", TODAY, override_reason="I really want it, please", env=env_off))
    assert e.value.code == "flag_off"


def test_an_override_needs_a_reason_leaves_an_audit_row_and_is_loud(world, sstore, caplog):
    wf_import.record_boundary(ACC, date(2026, 6, 1), world.env)
    (world.tmp / "parity.json").write_text(json.dumps({"people": {CAROL: probation(days=5)}}))
    with pytest.raises(SW.SwitchRefused) as e:
        sw(world, sstore, override_reason="short")
    assert e.value.code == "override_needs_reason"
    with caplog.at_level(logging.WARNING, logger="finance-agent.portfolio.switch"):
        r = sw(world, sstore, override_reason="I checked the figures by hand on my own statements")
    assert r["override"] is True and r["source"] == "native"
    row = run(sstore.get(CAROL))
    assert row["override"] is True and "by hand" in row["note"]
    tr = run(sstore.audit(CAROL))
    assert tr[0]["kind"] == "override" and tr[0]["from_source"] == "wrapper" and tr[0]["to_source"] == "native"
    warn = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert warn and "WITHOUT passing the probation" in warn[0].getMessage() and "carol" not in warn[0].getMessage()
    st = run(SW.status(sstore, world.be.store, CAROL, TODAY, world.env))
    assert st["override"] is True and st["source"] == "native"
    run(SW.switch(sstore, world.be.store, CAROL, "wrapper", TODAY, env=world.env))
    assert run(SW.status(sstore, world.be.store, CAROL, TODAY, world.env))["override"] is False


def test_the_override_also_covers_a_missing_history_but_the_person_still_needs_a_reason(world, sstore):
    with pytest.raises(SW.SwitchRefused) as e:
        sw(world, sstore)
    assert e.value.code == "not_ready"
    assert sw(world, sstore, override_reason="starting fresh, there is no wrapper history to import")["override"] is True


def test_people_are_independent(world, sstore):
    finish(world)
    sw(world, sstore)
    assert run(SW.source_of(sstore, CAROL)) == "native" and run(SW.source_of(sstore, DAVE)) == "wrapper"
    assert run(SW.source_of(sstore, " Carol ")) == "native"                          # identity is lower-cased
    with pytest.raises(SW.SwitchRefused):                                              # Dave has neither history nor probation
        sw(world, sstore, person=DAVE)
    run(SW.switch(sstore, world.be.store, DAVE, "wrapper", TODAY, env=world.env))      # already there: nothing changes for anybody
    assert run(SW.source_of(sstore, CAROL)) == "native"
    assert run(sstore.audit(DAVE)) == []


def test_an_unknown_target_a_store_that_is_down_and_a_failed_write_keep_the_old_source(world):
    st = SW.MemorySwitchStore()
    with pytest.raises(SW.SwitchRefused) as e:
        sw(world, st, "sideways")
    assert e.value.code == "invalid"
    finish(world)
    st.down = True
    assert run(SW.source_of(st, CAROL)) == "wrapper"                                  # a store that is down is the wrapper, never an error
    with pytest.raises(SW.SwitchRefused) as e:
        sw(world, st)
    st.down = False
    assert e.value.code == "failed" and run(SW.source_of(st, CAROL)) == "wrapper"


def test_a_switch_that_is_not_active_never_reads_as_native(world):
    st = SW.MemorySwitchStore()
    run(st.put(CAROL, "native", "wrapper", "preparing", False, "", ("switch", "wrapper", "native")))
    assert run(SW.source_of(st, CAROL)) == "wrapper"
    run(st.put(CAROL, "native", "wrapper", "failed", False, "", ("switch", "wrapper", "native")))
    assert run(SW.source_of(st, CAROL)) == "wrapper"
    run(st.put(CAROL, "bogus", None, "active", False, "", ("switch", "", "")))
    assert run(SW.source_of(st, CAROL)) == "wrapper"


def test_the_pg_switch_writes_the_row_and_its_audit_row_in_one_transaction(monkeypatch, world):
    pg = SwitchPg()
    pg.install(monkeypatch)
    st = SW.PgSwitchStore("postgresql://fake")
    finish(world)
    sw(world, st)
    assert pg.settings["carol"]["source"] == "native" and len(pg.trail) == 1
    sqls = [e[0] for e in pg.executed]
    i = sqls.index(SW.SQL_PUT)
    assert sqls[i + 1] == SW.SQL_AUDIT_ADD and pg.commits >= 1          # the put and its audit row went in the same call
    pg.fail_audit = True
    with pytest.raises(SW.SwitchRefused) as e:
        run(SW.switch(st, world.be.store, CAROL, "wrapper", TODAY, env=world.env))
    assert e.value.code == "failed" and pg.settings["carol"]["source"] == "native"      # no flip without its trail


def test_only_vetted_statements_with_bound_parameters_and_an_append_only_trail():
    for s in SW.STATEMENTS:
        assert "%(" in s and "{" not in s and "%s" not in s and "finance." in s
    assert not any(s.startswith(("UPDATE finance.portfolio_audit", "DELETE")) for s in SW.STATEMENTS)
    with pytest.raises(NS.StoreError, match="not allowed"):
        run(SW.PgSwitchStore("postgresql://fake")._run([("DROP TABLE finance.portfolio_setting", {})]))


# ── the read path ─────────────────────────────────────────────────────────────

def test_the_gate_serves_the_native_portfolio_only_to_people_switched_to_it(world, sstore):
    from finance_agent.native.portfolio.lots import EngineConfig
    from finance_agent.native.portfolio.valuation import InMemoryPrices
    data = PortfolioData(activities=[], config=EngineConfig(base_currency="EUR", cost_method=CostMethod.FIFO), prices=InMemoryPrices([]))
    inner = InMemoryPortfolioSource({CAROL: data, DAVE: data})
    gate = SW.GatedPortfolioSource(inner, sstore)
    assert run(gate.load(CAROL, TODAY)) is None and run(gate.load(DAVE, TODAY)) is None and inner.calls == 0
    finish(world)
    sw(world, sstore)
    assert run(gate.load(CAROL, TODAY)) is data and run(gate.load(DAVE, TODAY)) is None
    run(SW.switch(sstore, world.be.store, CAROL, "wrapper", TODAY, env=world.env))
    assert run(gate.load(CAROL, TODAY)) is None


def test_source_from_gates_only_when_a_switch_is_installed_and_the_flag_off_gives_nothing(monkeypatch):
    app = types.SimpleNamespace(state=types.SimpleNamespace(portfolio_source=InMemoryPortfolioSource({})))
    req = types.SimpleNamespace(app=app)
    on(monkeypatch)
    assert source_from(req) is app.state.portfolio_source                              # no switch installed: P4's behaviour
    app.state.portfolio_switch = SW.MemorySwitchStore()
    assert isinstance(source_from(req), SW.GatedPortfolioSource)
    monkeypatch.delenv("FINANCE_PORTFOLIO_ENABLED")
    assert source_from(req) is None


def test_install_wires_the_source_and_its_gate_together_and_only_with_the_flag(monkeypatch):
    app = types.SimpleNamespace(state=types.SimpleNamespace())
    assert SW.install(app, InMemoryPortfolioSource({}), SW.MemorySwitchStore(), {}) is None and not hasattr(app.state, "portfolio_source")
    sw_ = SW.MemorySwitchStore()
    on(monkeypatch)
    assert SW.install(app, InMemoryPortfolioSource({}), sw_) is sw_
    assert app.state.portfolio_switch is sw_ and app.state.portfolio_source is not None


# ── status ────────────────────────────────────────────────────────────────────

def test_the_status_reports_flag_source_probation_last_recompute_and_price_coverage(world, sstore):
    off = run(SW.status(sstore, world.be.store, CAROL, TODAY, {}))
    assert off == {"enabled": False, "source": "wrapper", "portfolio": "wrapper"}
    run(recompute_account(world.be.store, CAROL, ACC, TODAY, full=True))
    finish(world, days=14)
    st = run(SW.status(sstore, world.be.store, CAROL, TODAY, world.env))
    assert st["enabled"] and st["source"] == "wrapper" and st["portfolio"] == "wrapper" and st["override"] is False
    assert st["probation"]["streak"] == 14 and st["probation"]["required"] == 30 and st["probation"]["last_pass"] == "2026-12-14"
    assert st["last_recompute"] == "2026-12-15" and st["accounts"] == 1 and st["accounts_waiting"] == 0
    cov = st["price_coverage"]
    assert cov["positions"] == 2 and cov["priced"] + cov["carried"] + cov["stale"] + cov["missing"] == 2
    assert st["can_switch"]["native"]["ok"] is False and st["can_switch"]["native"]["overridable"] is True
    assert st["can_switch"]["wrapper"]["ok"] is True
    text = json.dumps(st)
    assert "Atlas" not in text and "ATLW" not in text and "ins-" not in text and ACC not in text    # counts only


def test_status_counts_an_account_waiting_for_a_recompute_and_a_preparing_switch(world, sstore):
    st = run(SW.status(sstore, world.be.store, CAROL, TODAY, world.env))
    assert st["accounts_waiting"] == 1 and st["last_recompute"] is None
    run(sstore.put(CAROL, "native", "wrapper", "preparing", False, "", ("switch", "wrapper", "native")))
    st = run(SW.status(sstore, world.be.store, CAROL, TODAY, world.env))
    assert st["portfolio"] == "preparing" and st["source"] == "wrapper"


def test_an_unreadable_probation_file_fails_closed(world, sstore):
    wf_import.record_boundary(ACC, date(2026, 6, 1), world.env)
    (world.tmp / "parity.json").write_text("{not json")
    with pytest.raises(SW.SwitchRefused):
        sw(world, sstore)


# ── the schema ────────────────────────────────────────────────────────────────

def test_the_switch_schema_is_idempotent_append_only_and_has_a_rollback():
    up = SW.SCHEMA_SWITCH_FILE.read_text(encoding="utf-8")
    down = SW.ROLLBACK_SWITCH_FILE.read_text(encoding="utf-8")
    code = "\n".join(l for l in up.splitlines() if not l.lstrip().startswith("--"))
    assert code.count("CREATE TABLE") == code.count("CREATE TABLE IF NOT EXISTS") == 2
    assert code.count("CREATE INDEX") == code.count("CREATE INDEX IF NOT EXISTS")
    assert "ALTER TABLE" not in code and "DROP" not in code and "DELETE" not in code
    assert "portfolio_setting" in down and "portfolio_audit" in down and "DROP TABLE IF EXISTS" in down
    assert "finance.portfolio_setting (person" not in down
    assert "source IN ('wrapper', 'native')" in code and "person          text PRIMARY KEY" in code


class _Rec:
    """A psycopg stand-in that records the statements `PgStore.ensure_schema` runs."""

    def __init__(self):
        self.sql = []

    def install(self, monkeypatch):
        rec = self

        class Cur:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def execute(self, sql, params=None):
                rec.sql.append(sql)

        class Conn:
            def cursor(self):
                return Cur()

            async def commit(self): ...
            async def rollback(self): ...
            async def close(self): ...

        mod = types.ModuleType("psycopg")

        class AC:
            @staticmethod
            async def connect(dsn, **kw):
                return Conn()
        mod.AsyncConnection = AC
        rows = types.ModuleType("psycopg.rows")
        rows.dict_row = object()
        monkeypatch.setitem(sys.modules, "psycopg", mod)
        monkeypatch.setitem(sys.modules, "psycopg.rows", rows)


def test_ensure_schema_applies_the_portfolio_schema_only_with_the_flag_and_flag_off_runs_what_it_always_ran(monkeypatch):
    from finance_agent.native.portfolio.store import SCHEMA_PORTFOLIO_FILE, SCHEMA_SCALE_FILE
    base = NS.SCHEMA_FILE.read_text(encoding="utf-8")
    for k in ("FINANCE_NATIVE_ENABLED", "FINANCE_PORTFOLIO_ENABLED"):
        monkeypatch.delenv(k, raising=False)
    rec = _Rec()
    rec.install(monkeypatch)
    run(NS.PgStore("postgresql://fake").ensure_schema())
    assert rec.sql == [base]                                                           # flag off: byte-identical to before
    monkeypatch.setenv("FINANCE_PORTFOLIO_ENABLED", "1")                               # needs FINANCE_NATIVE_ENABLED too
    rec.sql.clear()
    run(NS.PgStore("postgresql://fake").ensure_schema())
    assert rec.sql == [base]
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    rec.sql.clear()
    run(NS.PgStore("postgresql://fake").ensure_schema())
    run(NS.PgStore("postgresql://fake").ensure_schema())                               # twice: the same statements, each IF NOT EXISTS
    one = [base, SCHEMA_PORTFOLIO_FILE.read_text(encoding="utf-8"), SCHEMA_SCALE_FILE.read_text(encoding="utf-8"), SW.SCHEMA_SWITCH_FILE.read_text(encoding="utf-8")]
    assert rec.sql == one + one                                                        # the base schema first: the portfolio one references it


def test_the_switch_store_ensures_its_own_schema(monkeypatch):
    pg = SwitchPg()
    pg.install(monkeypatch)
    run(SW.PgSwitchStore("postgresql://fake").ensure_schema())
    run(SW.PgSwitchStore("postgresql://fake").ensure_schema())
    assert pg.schema_runs == 2

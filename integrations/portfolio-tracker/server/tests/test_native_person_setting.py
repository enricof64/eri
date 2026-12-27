# SPDX-License-Identifier: MPL-2.0
"""SPEC §937 (§924 R6): the per-person source store, its cache and the vetted SQL. People are invented."""
import asyncio
import re

import pytest

from finance_agent.native import person_setting as ps
from finance_agent.native import wiring
from finance_agent.native.person_setting import MemorySettingStore, SwitchRefused
from finance_agent.native.store import StoreError


def run(c):
    return asyncio.run(c)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    ps.reset_cache()
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.delenv("FINANCE_NATIVE_USERS", raising=False)
    yield
    ps.reset_cache()


def test_bootstrap_is_todays_rule_until_a_row_exists_then_the_row_wins():
    assert wiring.mode_for("dina", True) == "wrapper" and wiring.mode_for("dina", False) == "native"
    s = MemorySettingStore()
    res = run(ps.switch(s, "Dina", "native", "wrapper", ready=(True, "")))
    assert res == {"source": "native", "previous_source": "wrapper", "changed": True}
    assert wiring.mode_for("dina", True) == "native"                      # the row beats «has a Wealthfolio»
    assert wiring.mode_for("dina", True, {"FINANCE_NATIVE_ENABLED": ""}) == "wrapper"        # the master flag still wins over all
    assert wiring.mode_for("erin", True) == "wrapper"                     # somebody else is untouched


def test_the_cache_expires_at_the_ttl_and_a_write_refreshes_it_at_once(monkeypatch):
    t = [100.0]
    monkeypatch.setattr(ps, "_clock", lambda: t[0])
    s = MemorySettingStore()
    run(ps.warm(s))
    s.rows["dina"] = {"source": "native", "previous_source": None, "state": "active", "note": ""}      # written by another worker
    t[0] += 5
    run(ps.warm(s))
    assert ps.peek("dina") is None                                       # still inside the TTL
    t[0] += 6
    run(ps.warm(s))
    assert ps.peek("dina") == "native"
    run(ps.switch(s, "dina", "wrapper", "native", ready=(True, "")))
    assert ps.peek("dina") == "wrapper"                                  # the writer invalidates at once


def test_a_store_that_is_down_keeps_the_last_rows_then_the_bootstrap(monkeypatch):
    t = [0.0]
    monkeypatch.setattr(ps, "_clock", lambda: t[0])
    s = MemorySettingStore()
    run(ps.switch(s, "dina", "native", "wrapper", ready=(True, "")))
    s.down = True
    t[0] += 60
    run(ps.warm(s))                                                      # does not raise
    assert ps.peek("dina") == "native"
    ps.reset_cache()
    run(ps.warm(s))
    assert ps.peek("dina") is None and wiring.mode_for("dina", True) == "wrapper"


def test_a_refused_or_failed_switch_changes_nothing_and_is_idempotent():
    s = MemorySettingStore()
    with pytest.raises(SwitchRefused) as e:
        run(ps.switch(s, "dina", "native", "wrapper", ready=(False, "no native account yet")))
    assert e.value.code == "not_ready" and not s.rows
    with pytest.raises(SwitchRefused) as e:
        run(ps.switch(s, "dina", "both", "wrapper", ready=(True, "")))
    assert e.value.code == "invalid"
    assert run(ps.switch(s, "dina", "wrapper", "wrapper", ready=(False, "x"))) == {"source": "wrapper", "changed": False}
    s.down = True
    with pytest.raises(SwitchRefused) as e:
        run(ps.switch(s, "dina", "native", "wrapper", ready=(True, "")))
    assert e.value.code == "failed" and not s.rows


def test_a_row_that_is_not_active_is_ignored():
    s = MemorySettingStore()
    s.rows["dina"] = {"source": "native", "previous_source": "wrapper", "state": "failed", "note": ""}
    run(ps.warm(s, force=True))
    assert ps.peek("dina") is None and ps.stored("dina")["state"] == "failed"


def test_the_sql_is_vetted_idempotent_and_holds_nothing_private():
    schema = ps.SCHEMA_FILE.read_text(encoding="utf-8")
    code = "\n".join(l for l in schema.splitlines() if not l.strip().startswith("--"))
    for st in re.findall(r"^(?:CREATE|ALTER|DROP)\b.*", schema, re.M):
        assert "IF NOT EXISTS" in st or st.startswith("CREATE SCHEMA IF"), st
    assert not re.search(r"amount|iban|name|secret|token", code, re.I)             # a person id and two words, nothing private
    assert "DROP TABLE IF EXISTS finance.person_setting" in ps.SCHEMA_FILE.with_name("schema_setting_rollback.sql").read_text(encoding="utf-8")
    assert all(s in ps.STATEMENTS for s in (ps.SQL_ALL, ps.SQL_PUT))
    pg = ps.PgSettingStore("postgresql://x")
    with pytest.raises(StoreError):
        run(pg._run("DROP TABLE finance.person_setting", {}, False))                   # only the vetted statements run
    with pytest.raises(StoreError):
        run(ps.PgSettingStore("").all())


def test_pg_setting_store_creates_schema_once_and_a_missing_table_reads_as_no_rows():
    import asyncio
    from finance_agent.native import person_setting as ps

    class Fake(ps.PgSettingStore):
        def __init__(self):
            super().__init__("dsn")
            self.ensured = 0
            self.reads = 0

        async def ensure_schema(self):
            self.ensured += 1
            raise ps.StoreError("not allowed to create")      # a role without CREATE

        async def _run(self, sql, params, fetch):
            self.reads += 1
            raise ps.MissingRelation("missing")

    st = Fake()
    assert asyncio.run(st.all()) == {} and asyncio.run(st.all()) == {}
    assert (st.ensured, st.reads) == (1, 2)

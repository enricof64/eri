# SPDX-License-Identifier: MPL-2.0
"""B2 store: person scoping, the memory twin, the vetted statements and the additive schema file."""
import asyncio
import re

import pytest

from finance_agent.native.store import StoreError
from finance_agent.plan import registry, store_env
from finance_agent.plan.envelopes import EnvDef
from finance_agent.plan.pg import SQL_DIR, _ALLOWED


def run(c):
    return asyncio.run(c)


def test_every_person_sees_only_their_own_limits():
    s = store_env.MemoryEnvelopeStore()
    a = run(s.save("alice", EnvDef("", "Food", ("food",), 100)))
    assert [e.name for e in run(s.list("alice"))] == ["Food"] and run(s.list("bob")) == []
    with pytest.raises(StoreError):
        run(s.save("bob", EnvDef(a.id, "Mine now", ("x",), 1)))
    with pytest.raises(StoreError):
        run(s.set_override("bob", a.id, "2026-01", 5))
    run(s.set_override("alice", a.id, "2026-01", 5))
    assert run(s.overrides("alice")) == {a.id: {"2026-01": 5}} and run(s.overrides("bob")) == {}
    run(s.set_override("alice", a.id, "2026-01", None))
    assert run(s.overrides("alice")) == {a.id: {}}


def test_archived_hidden_by_default():
    s = store_env.MemoryEnvelopeStore()
    a = run(s.save("alice", EnvDef("", "Old", ("o",), 1, archived=True)))
    assert run(s.list("alice")) == [] and [e.id for e in run(s.list("alice", True))] == [a.id]


def test_registered_and_statements_are_bound_parameters_only():
    assert registry.FACTORIES["env"] is store_env.PgEnvelopeStore
    for sql in (store_env.SQL_LIST, store_env.SQL_INSERT, store_env.SQL_UPDATE, store_env.SQL_OV, store_env.SQL_OV_PUT, store_env.SQL_OV_DEL, store_env.SQL_CACHE):
        assert sql in _ALLOWED and "person = %(p)s" in sql.replace("e.person", "person") or "%(p)s" in sql
        assert not re.search(r"\{|\bf\"", sql)


def test_an_unvetted_statement_is_refused():
    with pytest.raises(StoreError):
        run(store_env.PgEnvelopeStore("dsn")._run([("DROP TABLE finance.envelope", {})]))


def test_schema_is_additive_and_idempotent_with_a_rollback():
    sql = (SQL_DIR / "schema_plan_b2.sql").read_text()
    for line in sql.splitlines():
        if line.startswith("ALTER") or line.startswith("CREATE"):
            assert "IF NOT EXISTS" in line, line
    assert "DROP TABLE" not in sql and "DROP COLUMN" not in sql
    rb = (SQL_DIR / "schema_plan_b2_rollback.sql").read_text()
    for col in ("person", "kind", "cap_amount", "protect", "position", "override"):
        assert f"DROP COLUMN IF EXISTS {col}" in rb

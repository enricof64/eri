# SPDX-License-Identifier: MPL-2.0
"""Store of slice B3: memory twin behaviour, person scoping, and the SQL text (no database)."""
import re
from datetime import date, datetime, timezone
from pathlib import Path

from plan_b34_support import run

from finance_agent.plan import registry, store_rules as SR
from finance_agent.plan.categoriser import Suggestion
from finance_agent.plan.pg import _ALLOWED, schema_file

UP = schema_file("schema_plan_b3.sql").read_text(encoding="utf-8")
DOWN = schema_file("schema_plan_b3_rollback.sql").read_text(encoding="utf-8")


def code(s):
    return "\n".join(ln for ln in s.splitlines() if not ln.lstrip().startswith("--"))


def test_memory_store_is_scoped_per_person():
    st = SR.MemoryRuleStore()
    i = run(st.add_rule("alice", "Food", {"merchant": "X"}, 100, "person", "apply"))
    run(st.set_override("alice", "t1", "Fun"))
    run(st.add_correction("alice", "X", "Fun", datetime.now(timezone.utc)))
    run(st.put_suggestion("alice", "t1", Suggestion("X", "Food", 0.8, "why"), "m"))
    assert run(st.rules("bob")) == [] and run(st.overrides("bob")) == {} and run(st.corrections("bob")) == [] and run(st.suggestions("bob")) == []
    assert run(st.update_rule("bob", i, {"category": "Hack"})) is False and run(st.delete_rule("bob", i)) is False
    assert run(st.update_rule("alice", i, {"enabled": False})) and run(st.rules("alice"))[0].enabled is False
    run(st.bump("alice", i, 3, date(2026, 3, 1)))
    assert run(st.rules("alice"))[0].hits == 3
    run(st.set_suggestion_state("alice", "t1", "accepted"))
    assert run(st.suggestions("alice")) == [] and len(run(st.suggestions("alice", "accepted"))) == 1
    run(st.set_override("alice", "t1", None))
    assert run(st.overrides("alice")) == {}


def test_schema_is_additive_idempotent_and_rolls_back():
    c = code(UP)
    assert c.count("CREATE TABLE") == c.count("CREATE TABLE IF NOT EXISTS")
    assert c.count("ADD COLUMN") == c.count("ADD COLUMN IF NOT EXISTS")
    assert not re.search(r"\bDROP\b|\bDELETE FROM\b|\bUPDATE finance\.", c)
    assert "DROP COLUMN IF EXISTS conditions" in DOWN and "DROP TABLE IF EXISTS finance.category_override" in DOWN
    for col in ("person", "conditions", "origin", "enabled", "hits", "last_hit"):
        assert f"ADD COLUMN IF NOT EXISTS {col}" in c
    assert "rationale" in c and "char_length(rationale) <= 200" in c
    assert "DROP COLUMN IF EXISTS pattern" not in DOWN                       # the old column stays


def test_statements_are_vetted_bound_and_person_filtered():
    mine = [s for s in (SR.SQL_RULES, SR.SQL_ADD, SR.SQL_UPD, SR.SQL_DEL, SR.SQL_BUMP, SR.SQL_OVER, SR.SQL_OVER_SET, SR.SQL_OVER_DEL, SR.SQL_CORR,
                        SR.SQL_CORR_ADD, SR.SQL_SUGG, SR.SQL_SUGG_PUT, SR.SQL_SUGG_STATE)]
    for s in mine:
        assert s in _ALLOWED and "%s" not in s and "{" not in s
        assert not re.search(r"\b(DROP|TRUNCATE|ALTER|GRANT)\b", s.upper())
        assert "person" in s
    assert registry.FACTORIES["rules"] is SR.PgRuleStore

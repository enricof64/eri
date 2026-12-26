# SPDX-License-Identifier: MPL-2.0
"""Store of slice B4: memory twin, person scoping, the global cache, SQL text and schema shape (no database)."""
import re
from datetime import date, datetime, timedelta, timezone

from plan_b34_support import run

from finance_agent.plan import registry, store_subs as SS
from finance_agent.plan.pg import _ALLOWED, schema_file

UP = schema_file("schema_plan_b4.sql").read_text(encoding="utf-8")
DOWN = schema_file("schema_plan_b4_rollback.sql").read_text(encoding="utf-8")


def test_memory_store_scoping_items_and_cache():
    st = SS.MemorySubsStore()
    pid = run(st.add_profile("alice", {"name": "X", "kind": "subscription"}))
    aid = run(st.add_alias("alice", "K", {"account": "a1"}, pid))
    assert run(st.profiles("bob")) == [] and run(st.aliases("bob")) == []
    assert run(st.delete_alias("bob", aid)) is False and run(st.delete_alias("alice", aid)) is True
    assert run(st.update_profile("bob", pid, {"name": "Y"})) is False and run(st.update_profile("alice", pid, {"name": "Y"}))
    run(st.put_item("alice", SS.Item("s1", "alice", "K", "a1", "monthly", state="paused")))
    assert [i.state for i in run(st.items("alice"))] == ["paused"] and run(st.items("bob")) == []
    now = datetime.now(timezone.utc)
    run(st.cache_put("k", {"name": "X"}, [{"url": "u"}], now, now + timedelta(days=1)))
    assert run(st.cache_get("k"))["result"] == {"name": "X"}
    run(st.lookups_bump(date(2026, 3, 1)))
    run(st.lookups_bump(date(2026, 3, 1)))
    assert run(st.lookups_today(date(2026, 3, 1))) == 2 and run(st.lookups_today(date(2026, 3, 2))) == 0


def test_schema_is_additive_idempotent_and_keeps_the_old_columns():
    c = "\n".join(ln for ln in UP.splitlines() if not ln.lstrip().startswith("--"))
    assert c.count("CREATE TABLE") == c.count("CREATE TABLE IF NOT EXISTS") and c.count("ADD COLUMN") == c.count("ADD COLUMN IF NOT EXISTS")
    assert not re.search(r"\bDROP\b|\bDELETE FROM\b|\bUPDATE finance\.", c)
    for col in ("person", "merchant_id", "account_id", "last_amount", "last_seen", "first_seen", "state", "price_history", "trial_until", "origin",
                "user_label", "flags", "direction", "updated_at"):
        assert f"ADD COLUMN IF NOT EXISTS {col}" in c, col
    cache = re.search(r"CREATE TABLE IF NOT EXISTS finance\.merchant_lookup_cache \((.*?)\n\);", c, re.S).group(1)
    assert "person" not in cache and "amount" not in cache and "account" not in cache                 # GLOBAL, only the name
    for old in ("scope", "merchant_key", "cadence", "expected_amount"):
        assert f"DROP COLUMN IF EXISTS {old}" not in DOWN
    assert "DELETE FROM finance.recurring_item WHERE person IS NOT NULL" in DOWN


def test_statements_are_vetted_and_person_scoped():
    owned = (SS.SQL_PROF, SS.SQL_PROF_ADD, SS.SQL_PROF_UPD, SS.SQL_AL, SS.SQL_AL_ADD, SS.SQL_AL_DEL, SS.SQL_IT, SS.SQL_IT_PUT)
    for s in owned:
        assert s in _ALLOWED and "person" in s and "%s" not in s and "{" not in s
    for s in (SS.SQL_C_GET, SS.SQL_C_PUT, SS.SQL_D_GET, SS.SQL_D_BUMP):
        assert s in _ALLOWED and "person" not in s
    assert registry.FACTORIES["subs"] is SS.PgSubsStore

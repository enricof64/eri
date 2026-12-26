# SPDX-License-Identifier: MPL-2.0
"""The per-connection policy CLI (SPEC §932): list, set, reset. Memory stores, invented data, no network."""
import asyncio
from datetime import datetime, timedelta, timezone

from finance_agent.native import adopt, budget, policy
from finance_agent.native.model import Connection, StoredAccount
from finance_agent.native.store import MemoryStore

NOW = datetime(2026, 10, 12, 8, 0, tzinfo=timezone.utc)
SECRET_MASK, SECRET_NAME = "7777", "Nova private account"


def run(c):
    return asyncio.run(c)


async def world(restricted=False):
    st, led = MemoryStore(), budget.MemoryLedger()
    for cid, person, inst in (("conn-nova", "nova", "Example Bank"), ("conn-luna", "luna", "Other Example Bank")):
        await st.save_connection(Connection(id=cid, provider="fake", institution_id="XX:" + inst, institution_name=inst, person=person,
                                            consent_expires_at=NOW + timedelta(days=30)))
        for i in (1, 2):
            await st.save_account(StoredAccount(id=f"{cid}-{i}", person=person, name=SECRET_NAME, titolari=(person,), connection_id=cid,
                                                source_uid=f"{cid}-uid{i}", mask=SECRET_MASK))
        await led.save_policy(cid, adopt.shadow_policy(restricted))
    return st, led


def cli(argv, st, led):
    lines = []
    code = run(policy.run_cli(argv, st, led, NOW, "tester", lines.append))
    return code, "\n".join(lines)


def test_list_shows_counts_policy_allowance_and_use_but_no_account_data():
    async def case():
        st, led = await world()
        await led.reserve("conn-nova", "conn-nova-uid1", NOW.date(), "transactions", 4, NOW)
        return st, led
    st, led = run(case())
    code, text = cli(["list", "--person", "nova"], st, led)
    assert code == 0 and "connection conn-nova:" in text and "accounts=2" in text and "institution=Example Bank" in text
    assert "max_calls_per_day=4 external_reserved_per_day=4" in text and "external_consumer=True" in text
    assert "eri_allowance_per_account=0" in text and "used_today_max_per_account=1" in text and "used_today_total=1" in text
    assert "consent_until=2026-11-11" in text and "connections=1" in text
    assert "conn-luna" not in text and SECRET_MASK not in text and SECRET_NAME not in text


def test_set_is_a_dry_run_by_default_and_reports_allowance_before_and_after():
    st, led = run(world())
    code, text = cli(["set", "--person", "nova", "--connection", "conn-nova", "--max-calls", "2", "--reserved", "1"], st, led)
    assert code == 0 and "eri_allowance_per_account=0" in text.split("\n")[0] and "eri_allowance_per_account=1" in text.split("\n")[1]
    assert "dry-run" in text
    assert run(led.policy("conn-nova")).max_calls_per_day == 4 and led.audits == []


def test_set_apply_writes_policy_and_one_audit_row_and_is_idempotent():
    st, led = run(world())
    argv = ["set", "--person", "nova", "--connection", "conn-nova", "--max-calls", "2", "--reserved", "1", "--apply"]
    code, text = cli(argv, st, led)
    p = run(led.policy("conn-nova"))
    assert code == 0 and "applied" in text and (p.max_calls_per_day, p.external_reserved_per_day, p.allowance()) == (2, 1, 1)
    assert p.external_consumer is True
    assert len(led.audits) == 1
    actor, scope, action = led.audits[0]
    assert actor == "tester" and scope == "person:nova" and "max 4->2" in action and "reserved 4->1" in action and "allowance 0->1" in action
    assert SECRET_MASK not in action
    code, text = cli(argv, st, led)
    assert code == 0 and "unchanged" in text and len(led.audits) == 1


def test_validation_refuses_bad_numbers_and_one_fetch_over_one():
    st, led = run(world())
    base = ["set", "--person", "nova", "--connection", "conn-nova", "--apply"]
    for mx, rs in (("9", "1"), ("2", "3"), ("2", "-1"), ("-1", "0")):
        code, text = cli(base + ["--max-calls", mx, "--reserved", rs], st, led)
        assert code == 2 and "bad_numbers" in text
    code, text = cli(base + ["--max-calls", "2", "--reserved", "1", "--one-fetch"], st, led)
    assert code == 2 and "one_fetch_limit" in text
    assert run(led.policy("conn-nova")).max_calls_per_day == 4 and led.audits == []


def test_one_fetch_bank_keeps_allowance_zero_while_external_and_leaving_restores_endpoints():
    st, led = run(world(restricted=True))
    code, text = cli(["set", "--person", "nova", "--connection", "conn-nova", "--max-calls", "1", "--reserved", "0", "--apply"], st, led)
    assert code == 0 and run(led.policy("conn-nova")).allowance() == 0
    code, _ = cli(["set", "--person", "nova", "--connection", "conn-nova", "--max-calls", "3", "--reserved", "1", "--no-one-fetch", "--apply"], st, led)
    p = run(led.policy("conn-nova"))
    assert code == 0 and not p.one_fetch_per_day and p.allowance() == 2 and "balances" in p.endpoints


def test_other_persons_and_unknown_connections_are_refused_alike():
    st, led = run(world())
    for cid in ("conn-luna", "conn-nowhere"):
        code, text = cli(["set", "--person", "nova", "--connection", cid, "--max-calls", "2", "--reserved", "1", "--apply"], st, led)
        assert code == 2 and "connection_not_found" in text
        code, text = cli(["reset", "--person", "nova", "--connection", cid, "--apply"], st, led)
        assert code == 2 and "connection_not_found" in text
    assert run(led.policy("conn-luna")).max_calls_per_day == 4 and led.audits == []


def test_reset_restores_adoption_defaults_dry_run_then_apply():
    st, led = run(world())
    cli(["set", "--person", "nova", "--connection", "conn-nova", "--max-calls", "2", "--reserved", "1", "--apply"], st, led)
    code, text = cli(["reset", "--person", "nova", "--connection", "conn-nova"], st, led)
    assert code == 0 and "dry-run" in text and run(led.policy("conn-nova")).allowance() == 1
    code, text = cli(["reset", "--person", "nova", "--connection", "conn-nova", "--apply"], st, led)
    p = run(led.policy("conn-nova"))
    assert code == 0 and (p.max_calls_per_day, p.external_reserved_per_day, p.external_consumer, p.allowance()) == (4, 4, True, 0)
    assert len(led.audits) == 2 and "policy.reset" in led.audits[1][2]
    code, text = cli(["reset", "--person", "nova", "--connection", "conn-nova", "--apply"], st, led)
    assert "unchanged" in text and len(led.audits) == 2


def test_pg_ledger_audit_uses_a_vetted_statement():
    log = []

    class Cur:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def execute(self, sql, params=None): log.append((sql, params))

    class Conn:
        def cursor(self): return Cur()
        async def commit(self): pass
        async def rollback(self): pass
        async def close(self): pass

    async def case():
        led = budget.PgLedger("postgres://unused")

        async def connect():
            return Conn()
        led._pg._connect = connect
        await led.audit("tester", "person:nova", "policy.set connection=conn-nova")
    run(case())
    assert log[0][0] == budget.SQL_AUDIT and log[0][1]["actor"] == "tester"

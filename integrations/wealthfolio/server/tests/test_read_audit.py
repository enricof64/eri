# SPDX-License-Identifier: MPL-2.0
"""G5: the per-person read audit. A record says who/what/when and how much, never a value: canary strings in query values, undeclared
parameter names, path values and the response must not reach the store, the log or the person's own audit view. Invented people."""
import json
import logging

import pytest
from conftest import ALICE, BOB

from finance_agent import readaudit
from finance_agent.readaudit import MemoryReadAudit

PREFIX = "/app/view/v1"
CANARY = "ZZ-CANARY-7731"


@pytest.fixture
def audit(client, monkeypatch):
    from finance_agent import app as appmod
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.delenv("FINANCE_READ_AUDIT", raising=False)
    store = MemoryReadAudit()
    appmod.app.state.read_audit = store
    yield client, store
    appmod.app.state.read_audit = None


def test_a_read_leaves_one_record_with_names_only(audit):
    c, store = audit
    r = c.get(PREFIX + f"/cashflow?dal=2026-01&al=2026-09&conto=acc-alice")
    assert r.status_code == 200
    (rec,) = [x for x in store.rows if x["route"] == PREFIX + "/cashflow"]
    assert rec["person"] == "alice" and rec["status"] == 200 and rec["method"] == "GET"
    assert rec["params"] == ["al", "conto", "dal"] and rec["unknown"] == 0
    assert rec["rows_bucket"] in ("0", "1-9", "10-99", "100-999", "1000+") and rec["duration_ms"] >= 0


def test_no_value_no_path_value_and_no_undeclared_name_is_ever_stored(audit, caplog):
    c, store = audit
    caplog.set_level(logging.DEBUG)
    c.get(PREFIX + f"/cashflow?dal={CANARY}&{CANARY}=1&q-{CANARY}=x")
    c.get(PREFIX + f"/accounts/{CANARY}/bank")
    c.get(PREFIX + f"/categories?dal=2026-09-01&conto=acc-{CANARY}")
    blob = json.dumps(store.rows, default=str) + "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("finance"))
    assert CANARY not in blob
    cf = next(x for x in store.rows if x["route"] == PREFIX + "/cashflow")
    assert cf["params"] == ["dal"] and cf["unknown"] == 2                # the two made-up names are only counted
    assert any(x["route"] == PREFIX + "/accounts/{account_id}/bank" for x in store.rows)      # the template, never the id
    own = c.get(PREFIX + "/audit/reads").text
    assert CANARY not in own


def test_the_person_sees_only_their_own_reads(audit):
    c, store = audit
    c.get(PREFIX + "/net-worth", headers=ALICE)
    c.get(PREFIX + "/cashflow?dal=2026-01", headers=BOB)
    a = c.get(PREFIX + "/audit/reads", headers=ALICE).json()["reads"]
    b = c.get(PREFIX + "/audit/reads", headers=BOB).json()["reads"]
    assert {r["route"] for r in a} >= {PREFIX + "/net-worth"} and not any(r["route"].endswith("/cashflow") for r in a)
    assert any(r["route"].endswith("/cashflow") for r in b) and not any(r["route"].endswith("/net-worth") for r in b)
    assert {r["person"] for r in store.rows} == {"alice", "bob"}
    assert all(set(r) == {"id", "at", "route", "method", "params", "unknown_params", "status", "rows", "duration_ms"} for r in a + b)


def test_there_is_no_way_to_ask_for_somebody_elses_audit(audit):
    c, _ = audit
    c.get(PREFIX + "/net-worth", headers=BOB)
    r = c.get(PREFIX + "/audit/reads?person=bob&user=bob", headers=ALICE).json()
    assert not any(x["route"].endswith("/net-worth") for x in r["reads"])
    assert r["reads"] == [] or all("bob" not in json.dumps(x) for x in r["reads"])


def test_errors_are_audited_with_their_status_and_unidentified_calls_are_not(audit, monkeypatch):
    c, store = audit
    assert c.get(PREFIX + "/accounts/nope/bank").status_code in (403, 404)
    assert any(x["status"] in (403, 404) for x in store.rows)
    n = len(store.rows)
    monkeypatch.delenv("FINANCE_ALLOW_UNSIGNED_IDENTITY")
    assert c.get(PREFIX + "/net-worth").status_code == 503              # nobody identified: nobody to audit
    assert len(store.rows) == n


def test_writes_health_and_a_dead_store_never_break_a_read(audit):
    c, store = audit

    class Dead(MemoryReadAudit):
        async def add(self, rec):
            raise RuntimeError("down " + CANARY)
    from finance_agent import app as appmod
    appmod.app.state.read_audit = Dead()
    r = c.get(PREFIX + "/net-worth")
    assert r.status_code == 200
    appmod.app.state.read_audit = store
    n = len(store.rows)
    assert c.get("/health").status_code == 200 and len(store.rows) == n


def test_the_switch_and_the_retention(audit, monkeypatch):
    import asyncio
    from datetime import datetime, timedelta, timezone
    c, store = audit
    monkeypatch.setenv("FINANCE_READ_AUDIT", "0")
    c.get(PREFIX + "/net-worth")
    assert store.rows == []
    now = datetime.now(timezone.utc)
    asyncio.run(store.add(readaudit.ReadRecord("alice", "/x", at=now - timedelta(days=400), status=200)))
    asyncio.run(store.add(readaudit.ReadRecord("alice", "/y", at=now, status=200)))
    assert asyncio.run(store.purge(now - timedelta(days=readaudit.retention_days()))) == 1
    assert [r["route"] for r in store.rows] == ["/y"]
    monkeypatch.setenv("FINANCE_READ_AUDIT_RETENTION_DAYS", "30")
    assert readaudit.retention_days() == 30


def test_row_buckets():
    b = readaudit.bucket
    assert [b(n) for n in (0, 1, 9, 10, 99, 100, 999, 1000)] == ["0", "1-9", "1-9", "10-99", "10-99", "100-999", "100-999", "1000+"]
    assert readaudit.count_rows(b'{"a": [1,2,3], "b": [4]}', "application/json") == "1-9"
    assert readaudit.count_rows(b"l1\nl2\nl3", "text/plain") == "1-9"
    assert readaudit.count_rows(b"", "application/json") == "0"

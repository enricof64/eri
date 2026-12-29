# SPDX-License-Identifier: MPL-2.0
"""The agent ledger (brain_core.agent_ledger, migration 0047) on a real Postgres.

The unit suites answer every statement with a double, so only here can the claims be PROVEN: a project or a
person never reads another's entries (the scope is in the SQL, before the ranking), a duplicate adds evidence
and not a row, a replayed proof does not inflate support, and the counters move as documented.
Fictional projects and people only."""
from __future__ import annotations

import sys

import pytest

from conftest import ROOT

for _p in (ROOT / "packages",):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

psycopg2 = pytest.importorskip("psycopg2")

from brain_core import agent_ledger as L  # noqa: E402


@pytest.fixture
def conn(migrated_db):
    c = psycopg2.connect(migrated_db)
    try:
        yield c
    finally:
        c.close()


def rec(conn, owner="alice", scope="nova", subject="file:src/app/db.py", outcome="failed", approach="run the migration twice",
        reason="locks the table", evidence=("commit:abc1234",), **kw):
    return L.record(conn, owner=owner, scope=scope, subject=subject, outcome=outcome, approach=approach,
                    reason=reason, evidence=list(evidence), **kw)


def test_record_needs_evidence_and_a_reason_for_a_failure(conn):
    with pytest.raises(L.LedgerError) as e:
        rec(conn, evidence=())
    assert e.value.code == "ledger.evidence_required"
    with pytest.raises(L.LedgerError) as e:
        rec(conn, reason="")
    assert e.value.code == "ledger.reason_required"
    with pytest.raises(L.LedgerError):
        rec(conn, evidence=("this is a sentence, not a reference",))


def test_agent_reports_start_low_and_never_pass_the_cap(conn):
    r = rec(conn)
    assert r["created"] and r["trust"] == "agent_reported" and r["confidence"] == 0.4
    for i in range(6):                       # many independent proofs: still an agent's own report
        r = rec(conn, evidence=(f"commit:def{i}000",))
    assert r["confidence"] <= L.AGENT_CAP
    m = rec(conn, subject="file:src/app/api.py", trust="machine_verified")
    assert m["confidence"] == 0.7


def test_duplicate_adds_evidence_not_a_row_and_replay_does_not_inflate(conn):
    a = rec(conn)
    b = rec(conn, approach="Run the migration TWICE!", evidence=("commit:abc1234", "pr:12"))
    assert b["id"] == a["id"] and not b["created"] and b["repeat_count"] == 2 and b["support"] == 2
    c = rec(conn, evidence=("pr:12",))                       # the same proof again
    assert c["support"] == 2 and c["repeat_count"] == 3
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM agent_ledger_entry")
        assert cur.fetchone()[0] == 1


def test_method_target_args_decide_identity_not_the_wording(conn):
    a = rec(conn, approach="pytest the db module", method="pytest", target="tests/test_db.py", args="-x -q")
    b = rec(conn, approach="ran tests for the database", method="PyTest", target="./tests/test_db.py", args="-q -x")
    assert a["id"] == b["id"]
    c = rec(conn, approach="pytest the db module", method="pytest", target="tests/test_other.py", args="-x -q")
    assert c["id"] != a["id"]


def test_same_failure_again_counter_counts_repeats_after_the_warning(conn):
    rec(conn)
    L.preflight(conn, owner="alice", scope="nova", subject="file:src/app/db.py")        # shows it
    rec(conn)                                                                            # fails again
    s = L.stats(conn, owner="alice", scope="nova")
    assert s["failed_entries"] == 1 and s["same_failure_again"] == 1 and s["same_failure_again_after_warning"] == 1
    other = rec(conn, subject="file:src/app/other.py")
    rec(conn, subject="file:src/app/other.py")              # repeated, never shown
    s = L.stats(conn, owner="alice", scope="nova")
    assert s["same_failure_again"] == 2 and s["same_failure_again_after_warning"] == 1 and other["created"]


def test_opposite_outcomes_lower_both_but_a_fix_at_newer_code_withdraws_the_failure(conn):
    f = rec(conn, approach="retry with backoff", fingerprint="aaa")
    w = rec(conn, outcome="worked", approach="retry with backoff", reason="", fingerprint="aaa")
    pre = L.preflight(conn, owner="alice", scope="nova", subject="file:src/app/db.py", mark_shown=False)
    assert {e["id"] for e in pre["entries"]} == {f["id"], w["id"]} and all(e["contradicted"] for e in pre["entries"])
    f2 = rec(conn, subject="file:src/app/net.py", approach="retry with backoff", fingerprint="old")
    rec(conn, subject="file:src/app/net.py", outcome="worked", approach="retry with backoff", reason="", fingerprint="new")
    pre = L.preflight(conn, owner="alice", scope="nova", subject="file:src/app/net.py", mark_shown=False)
    assert [e["outcome"] for e in pre["entries"]] == ["worked"] and f2["id"] not in {e["id"] for e in pre["entries"]}


def test_preflight_order_ancestors_stale_and_cap(conn):
    rec(conn, subject="file:src/app", outcome="worked", approach="split the module", reason="", fingerprint="v1")
    rec(conn, subject="file:src/app/db.py", approach="add an index on the hot column", reason="no gain")
    rec(conn, subject="file:src/other/x.py", approach="unrelated attempt", reason="nope")
    pre = L.preflight(conn, owner="alice", scope="nova", subject="src/app/db.py", fingerprint="v2")
    assert [e["outcome"] for e in pre["entries"]] == ["failed", "worked"]              # failed first, ancestors included
    assert pre["entries"][1]["stale"] is True and pre["entries"][0]["stale"] is False  # no fingerprint stored: not stale
    assert "unrelated" not in L.render(pre)
    for i in range(20):
        rec(conn, subject="file:src/app/db.py", approach=f"attempt number {i} " + "word " * 40, reason="r" * 150,
            evidence=(f"commit:aa{i:05d}",), method=f"m{i}")
    big = L.preflight(conn, owner="alice", scope="nova", subject="file:src/app/db.py", limit=20, mark_shown=False)
    assert len(L.render(big)) <= L.PREFLIGHT_CHARS + 40


def test_feedback_withdraws_after_two_contradictions(conn):
    e = rec(conn)
    L.feedback(conn, owner="alice", scope="nova", entry_id=e["id"], helped=True)
    assert L.feedback(conn, owner="alice", scope="nova", entry_id=e["id"], helped=False)["withdrawn"] is False
    assert L.feedback(conn, owner="alice", scope="nova", entry_id=e["id"], helped=False)["withdrawn"] is True
    assert L.preflight(conn, owner="alice", scope="nova", subject="file:src/app/db.py")["entries"] == []
    again = rec(conn)                                         # the approach can be recorded afresh
    assert again["created"] and again["id"] != e["id"]


def test_search_is_scoped_and_ranked(conn):
    rec(conn, approach="vacuum the table at night", reason="blocked readers")
    assert [r["approach"] for r in L.search(conn, owner="alice", scope="nova", query="vacuum")] == ["vacuum the table at night"]
    assert L.search(conn, owner="alice", scope="nova", query="nothing like it") == []


# ── privacy: a project or a person never sees another's entries ─────────────────────────────────

def test_other_owner_same_project_slug_sees_nothing(conn):
    e = rec(conn, owner="alice", scope="nova")
    assert L.preflight(conn, owner="bob", scope="nova", subject="file:src/app/db.py")["entries"] == []
    assert L.search(conn, owner="bob", scope="nova", query="migration") == []
    assert L.stats(conn, owner="bob", scope="nova")["entries"] == 0
    with pytest.raises(L.LedgerError) as err:
        L.feedback(conn, owner="bob", scope="nova", entry_id=e["id"], helped=False)
    assert err.value.status == 404
    b = rec(conn, owner="bob", scope="nova")                 # his own row with the same key is a different row
    assert b["id"] != e["id"] and b["created"]
    assert L.preflight(conn, owner="alice", scope="nova", subject="file:src/app/db.py", mark_shown=False)["entries"][0]["times"] == 1


def test_other_project_of_the_same_owner_sees_nothing(conn):
    rec(conn, scope="nova")
    assert L.preflight(conn, owner="alice", scope="luna", subject="file:src/app/db.py")["entries"] == []
    assert L.search(conn, owner="alice", scope="luna", query="migration") == []
    with pytest.raises(L.LedgerError):
        L.feedback(conn, owner="alice", scope="luna", entry_id=1, helped=True)


def test_person_scope_rows_never_appear_in_a_project_and_vice_versa(conn):
    L.record(conn, owner="alice", scope_kind="person", scope="alice", subject="topic:sleep", outcome="worked",
             approach="earlier bedtime", evidence=["session:s1"])
    rec(conn, scope="alice", subject="topic:sleep", outcome="worked", approach="project attempt", reason="")
    pre = L.preflight(conn, owner="alice", scope="alice", subject="topic:sleep", mark_shown=False)
    assert [e["approach"] for e in pre["entries"]] == ["project attempt"]
    pre = L.preflight(conn, owner="alice", scope_kind="person", scope="alice", subject="topic:sleep", mark_shown=False)
    assert [e["approach"] for e in pre["entries"]] == ["earlier bedtime"]
    assert L.search(conn, owner="alice", scope="alice", query="bedtime") == []


def test_every_read_statement_filters_the_scope_before_ranking():
    """The SQL text itself: owner, scope kind and scope key sit in the WHERE of each read, before ORDER BY/LIMIT."""
    import inspect
    for fn in (L.preflight, L.search, L.stats):
        body = inspect.getsource(fn)
        assert "e.owner = %s AND e.scope_kind = %s AND e.scope_key = %s" in body, fn.__name__
        assert body.index("e.owner = %s") < (body.index("ORDER BY") if "ORDER BY" in body else 10**9)

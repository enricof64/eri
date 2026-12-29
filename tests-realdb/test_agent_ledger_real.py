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
from brain_core import agent_ledger_claims as CL  # noqa: E402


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
    c = rec(conn, evidence=("pr:12",))                       # the same proof again: a replay, counts for nothing
    assert c["support"] == 2 and c["repeat_count"] == 2 and c["counted"] is False
    d = rec(conn, evidence=("pr:13",))                       # a new proof: a real repeat
    assert d["support"] == 3 and d["repeat_count"] == 3 and d["counted"] is True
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
    rec(conn, evidence=("commit:abc1235",))                                              # fails again
    s = L.stats(conn, owner="alice", scope="nova")
    assert s["failed_entries"] == 1 and s["same_failure_again"] == 1 and s["same_failure_again_after_warning"] == 1
    other = rec(conn, subject="file:src/app/other.py")
    rec(conn, subject="file:src/app/other.py", evidence=("commit:abc1235",))              # repeated, never shown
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


# ── automatic recording: machine signals (phase 2) ─────────────────────────────────────────────

def mrec(conn, **kw):
    base = dict(owner="alice", scope="nova", subject="file:src/app/db.py", outcome="failed", approach="check: pytest",
                reason="the check exited with code 1", evidence=["run:s1-4"], method="check", target="pytest",
                trust="machine_verified")
    return L.record(conn, **{**base, **kw})


def test_a_replayed_machine_event_changes_no_counter(conn):
    a = mrec(conn)
    assert a["created"] and a["trust"] == "machine_verified" and a["confidence"] == 0.7
    L.preflight(conn, owner="alice", scope="nova", subject="file:src/app/db.py")        # shown once
    for _ in range(3):                                       # the watcher fires again, the poll loop runs again, a retry
        r = mrec(conn)
        assert r["id"] == a["id"] and r["counted"] is False and r["repeat_count"] == 1
    s = L.stats(conn, owner="alice", scope="nova")
    assert s["same_failure_again"] == 0 and s["same_failure_again_after_warning"] == 0
    r = mrec(conn, evidence=["run:s2-9"])    # a NEW run that fails the same way is a real repeat
    assert r["counted"] is True and r["repeat_count"] == 2
    s = L.stats(conn, owner="alice", scope="nova")
    assert s["same_failure_again"] == 1 and s["same_failure_again_after_warning"] == 1


def test_a_machine_signal_upgrades_an_agents_own_report(conn):
    a = rec(conn, approach="check: pytest", method="check", target="pytest")
    assert a["trust"] == "agent_reported" and a["confidence"] == 0.4
    m = mrec(conn, evidence=["run:s7-1"])
    assert m["id"] == a["id"] and m["trust"] == "machine_verified"
    pre = L.preflight(conn, owner="alice", scope="nova", subject="file:src/app/db.py", mark_shown=False)
    assert pre["entries"][0]["trust"] == "machine_verified" and pre["entries"][0]["confidence"] >= 0.7


def test_code_changes_mark_older_entries_stale_without_being_told(conn):
    mrec(conn, approach="check: pytest", fingerprint="aaaa1111")
    mrec(conn, subject="file:src/app/db.py", method="check", target="ruff", approach="check: ruff", evidence=["run:s3-1"],
         fingerprint="bbbb2222")
    pre = L.preflight(conn, owner="alice", scope="nova", subject="file:src/app/db.py", mark_shown=False)
    by = {e["approach"]: e for e in pre["entries"]}
    assert by["check: pytest"]["stale"] is True and by["check: ruff"]["stale"] is False
    pre = L.preflight(conn, owner="alice", scope="nova", subject="file:src/app/db.py", fingerprint="bbbb2222", mark_shown=False)
    assert {e["approach"]: e["stale"] for e in pre["entries"]} == {"check: pytest": True, "check: ruff": False}


def test_a_check_that_later_passes_at_new_code_withdraws_the_failure(conn):
    f = mrec(conn, fingerprint="aaaa1111")
    w = mrec(conn, outcome="worked", reason="", evidence=["run:s8-2"], fingerprint="cccc3333")
    pre = L.preflight(conn, owner="alice", scope="nova", subject="file:src/app/db.py", mark_shown=False)
    assert [e["outcome"] for e in pre["entries"]] == ["worked"] and w["id"] != f["id"]


# ── advisory claims (migration 0048) ───────────────────────────────────────────────────────────

def clm(conn, subject="file:src/app/db.py", agent="writer", run_id="r1", **kw):
    return CL.claim(conn, **{**dict(owner="alice", scope="nova", subject=subject, agent=agent, run_id=run_id), **kw})


def test_a_second_agent_is_told_but_never_blocked(conn):
    a = clm(conn)
    assert not a["conflict"] and not a["renewed"]
    b = clm(conn, agent="tester", run_id="r2")
    assert b["conflict"] and b["id"] != a["id"] and [o["agent"] for o in b["overlaps"]] == ["writer"]
    assert len(CL.live(conn, owner="alice", scope="nova")) == 2          # both claims exist: advisory only


def test_the_same_holder_renews_and_does_not_conflict_with_itself(conn):
    a = clm(conn, minutes=1)
    b = clm(conn, minutes=30)
    assert b["id"] == a["id"] and b["renewed"] and not b["conflict"] and b["expires_in_s"] > 600
    assert len(CL.live(conn, owner="alice", scope="nova")) == 1


def test_overlap_follows_file_and_directory_not_neighbours(conn):
    clm(conn, subject="file:src/app")                                     # a directory
    assert clm(conn, subject="file:src/app/db.py", agent="b", run_id="2")["conflict"]          # a file inside it
    assert not clm(conn, subject="file:src/other/x.py", agent="d", run_id="4")["conflict"]     # a different branch
    assert not clm(conn, subject="file:src/application/x.py", agent="e", run_id="5")["conflict"]  # shares only a name prefix
    assert not clm(conn, subject="ticket:KEY-1", agent="f", run_id="6")["conflict"]            # another kind
    assert [c["subject"] for c in CL.live(conn, owner="alice", scope="nova", subject="file:src/app/db.py")][-1] == "file:src/app"
    assert clm(conn, subject="file:src", agent="c", run_id="3")["conflict"]                    # a parent of all of them


def test_a_claim_ends_by_release_and_by_expiry(conn):
    a = clm(conn)
    CL.release(conn, owner="alice", scope="nova", claim_id=a["id"])
    assert CL.live(conn, owner="alice", scope="nova") == []
    b = clm(conn, agent="x", run_id="9")
    with conn, conn.cursor() as cur:
        cur.execute("UPDATE agent_ledger_claim SET expires_at = now() - interval '1 minute' WHERE id = %s", (b["id"],))
    assert not clm(conn, agent="y", run_id="10")["conflict"]             # nobody cleans up: the lease simply ran out


def test_claims_are_scoped_by_owner_and_project(conn):
    a = clm(conn)
    assert CL.live(conn, owner="bob", scope="nova") == [] and CL.live(conn, owner="alice", scope="luna") == []
    assert not clm(conn, owner="bob", agent="z", run_id="r9")["conflict"]
    assert not clm(conn, scope="luna", agent="z", run_id="r9")["conflict"]
    with pytest.raises(L.LedgerError) as e:
        CL.release(conn, owner="bob", scope="nova", claim_id=a["id"])
    assert e.value.status == 404
    assert len(CL.live(conn, owner="alice", scope="nova")) == 1


def test_lease_and_quota_are_clamped(conn):
    assert clm(conn, minutes=10_000)["expires_in_s"] <= 60 * 60
    for i in range(CL.MAX_LIVE - 1):
        clm(conn, subject=f"topic:t{i}", agent=f"a{i}", run_id=str(i))
    with pytest.raises(L.LedgerError) as e:
        clm(conn, subject="topic:one-too-many", agent="q", run_id="q")
    assert e.value.status == 429


def test_claim_statements_filter_scope_in_the_where():
    import inspect
    for fn in (CL._overlapping, CL.live, CL.release):
        assert "owner = %s AND scope_kind = %s AND scope_key = %s" in " ".join(inspect.getsource(fn).split()), fn.__name__


# ── a person's view: list, confirm, correct, archive ───────────────────────────────────────────

def test_list_shows_proofs_expiry_repeats_and_hides_other_scopes(conn):
    a = rec(conn)
    rec(conn, evidence=("pr:12",))
    rec(conn, subject="file:src/app/api.py", outcome="worked", approach="split it", reason="")
    rec(conn, owner="bob")                                                   # another person, same project slug
    rec(conn, scope="luna")                                                  # the same person, another project
    out = L.list_entries(conn, owner="alice", scope="nova")
    assert [e["outcome"] for e in out["entries"]] == ["failed", "worked"] and out["more"] is False
    f = out["entries"][0]
    assert f["id"] == a["id"] and f["times"] == 2 and sorted(f["evidence"]) == ["commit:abc1234", "pr:12"]
    assert f["status"] == "live" and len(f["expires"]) == 10 and f["trust"] == "agent_reported"
    assert [e["outcome"] for e in L.list_entries(conn, owner="alice", scope="nova", outcome="worked")["entries"]] == ["worked"]
    assert L.list_entries(conn, owner="alice", scope="nowhere")["entries"] == []
    projects = {p["project"]: p for p in L.list_projects(conn, owner="alice")}
    assert set(projects) == {"nova", "luna"} and projects["nova"]["entries"] == 2 and projects["nova"]["same_failure_again"] == 1
    assert {p["project"] for p in L.list_projects(conn, owner="bob")} == {"nova"}


def test_a_person_confirms_corrects_and_archives(conn):
    e = rec(conn)
    c = L.review(conn, owner="alice", scope="nova", entry_id=e["id"], action="confirm")
    assert c["status"] == "confirmed" and c["confidence"] == 0.8
    first = L.list_entries(conn, owner="alice", scope="nova")["entries"][0]
    assert first["trust"] == "person_confirmed"
    fixed = L.review(conn, owner="alice", scope="nova", entry_id=e["id"], action="correct", reason="it only fails under load")
    assert fixed["status"] == "confirmed"
    assert L.list_entries(conn, owner="alice", scope="nova")["entries"][0]["reason"] == "it only fails under load"
    w = rec(conn, subject="file:src/app/api.py", outcome="worked", approach="split it", reason="")
    with pytest.raises(L.LedgerError) as err:                                # worked -> failed needs a reason
        L.review(conn, owner="alice", scope="nova", entry_id=w["id"], action="correct", outcome="failed")
    assert err.value.code == "ledger.reason_required"
    L.review(conn, owner="alice", scope="nova", entry_id=e["id"], action="correct", outcome="partial")
    assert {x["outcome"] for x in L.list_entries(conn, owner="alice", scope="nova")["entries"]} == {"partial", "worked"}
    L.review(conn, owner="alice", scope="nova", entry_id=e["id"], action="archive")
    L.review(conn, owner="alice", scope="nova", entry_id=w["id"], action="archive")
    assert L.list_entries(conn, owner="alice", scope="nova")["entries"] == []
    gone = L.list_entries(conn, owner="alice", scope="nova", include_inactive=True)["entries"]
    assert gone[0]["status"] == "archived" and gone[0]["withdrawn_reason"] == "archived by a person"
    assert rec(conn)["created"]                                              # the same attempt can be recorded afresh


def test_correcting_into_an_existing_outcome_is_a_conflict(conn):
    f = rec(conn)
    rec(conn, outcome="worked", reason="")
    with pytest.raises(L.LedgerError) as err:
        L.review(conn, owner="alice", scope="nova", entry_id=f["id"], action="correct", outcome="worked")
    assert err.value.status == 409


def test_review_never_reaches_another_owner_or_project(conn):
    e = rec(conn)
    for kw in (dict(owner="bob", scope="nova"), dict(owner="alice", scope="luna")):
        for action in ("confirm", "archive", "correct"):
            with pytest.raises(L.LedgerError) as err:
                L.review(conn, entry_id=e["id"], action=action, **kw)
            assert err.value.status == 404
    assert L.list_entries(conn, owner="alice", scope="nova")["entries"][0]["trust"] == "agent_reported"
    with pytest.raises(L.LedgerError):
        L.review(conn, owner="alice", scope="nova", entry_id=e["id"], action="delete")

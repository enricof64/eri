# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §218: the idempotency store. Fictional data only."""
import sqlite3
import threading
import time

import pytest

from assist import idempotency as idem


def _key(**kw):
    a = dict(person="alice", scope="t:turn-1", tool="mail_send",
             args={"to": "bob@example.org", "subject": "Hello"})
    a.update(kw)
    return idem.derive(**a)


# ── key derivation ──────────────────────────────────────────────────────────

def test_key_is_deterministic_and_normalised():
    a = _key(args={"to": "Bob@Example.org ", "subject": "Hello   there", "body": "x"},
             fields=("to", "subject"))
    b = _key(args={"subject": "hello there", "to": "bob@example.org", "body": "other wording"},
             fields=("to", "subject"))
    assert a == b and len(a) == 64


def test_fields_pick_the_identity_and_empty_values_do_not_count():
    assert _key(args={"to": "b", "cc": ""}) == _key(args={"to": "b"})
    assert _key(args={"to": "b", "body": "one"}) != _key(args={"to": "b", "body": "two"})
    assert _key(args={"to": "b", "body": "one"}, fields=("to",)) == \
        _key(args={"to": "b", "body": "two"}, fields=("to",))


@pytest.mark.parametrize("change", [
    dict(person="bob"), dict(scope="t:turn-2"), dict(tool="calendar_add"),
    dict(args={"to": "carol@example.org", "subject": "Hello"}),
    dict(space="work-1"), dict(conversation="c-9"),
])
def test_any_identity_change_is_another_key(change):
    assert _key(**change) != _key()


def test_scope_without_turn_id_uses_text_and_time_bucket():
    s1 = idem.scope_of("", "send it", now=1000.0)
    assert s1 == idem.scope_of("", "  SEND   it ", now=1010.0)        # same bucket, same text
    assert s1 != idem.scope_of("", "send it", now=1000.0 + 2 * idem.bucket_s())
    assert s1 != idem.scope_of("", "send another", now=1000.0)
    assert idem.scope_of("abc") == "t:abc"


# ── claim / settle ──────────────────────────────────────────────────────────

def test_first_claims_then_replays_without_running():
    k = _key()
    assert idem.claim(k, "mail_send").action == "run"
    assert idem.claim(k, "mail_send").action == "in_progress"       # still running
    idem.settle(k, idem.DONE)
    got = idem.claim(k, "mail_send")
    assert got.action == "replay" and got.status == idem.DONE
    assert "NOT repeated" in idem.text_for(got, "mail_send")


def test_failed_call_may_be_retried_and_counts_attempts():
    k = _key()
    idem.claim(k, "mail_send")
    idem.settle(k, idem.FAILED, "mail.refused")
    got = idem.claim(k, "mail_send")
    assert got.action == "run" and got.attempts == 2
    idem.settle(k, idem.DONE)
    assert idem.claim(k, "mail_send").action == "replay"


def test_crash_between_claim_and_done_is_unknown_never_run_again(monkeypatch):
    k = _key()
    assert idem.claim(k, "mail_send").action == "run"
    # the process dies here: nothing settles the row; the next boot has another id
    monkeypatch.setattr(idem, "BOOT_ID", "another-boot")
    got = idem.claim(k, "mail_send")
    assert got.action == "unknown"
    assert idem.claim(k, "mail_send").action == "unknown"        # stays unknown, never `run`
    assert "unknown" in idem.text_for(got, "mail_send") and "NOT repeated" in idem.text_for(got, "mail_send")
    assert idem.row(k)["status"] == idem.UNKNOWN


def test_lease_expiry_of_a_leaked_running_claim_is_unknown():
    k = _key()
    t = time.time()
    assert idem.claim(k, "x", lease_s=10, now=t).action == "run"
    assert idem.claim(k, "x", lease_s=10, now=t + 5).action == "in_progress"
    assert idem.claim(k, "x", lease_s=10, now=t + 60).action == "unknown"


def test_ttl_expires_the_key(monkeypatch):
    monkeypatch.setenv("IDEMPOTENCY_TTL_H", "1")
    k = _key()
    t = time.time()
    idem.claim(k, "x", now=t)
    idem.settle(k, idem.DONE, now=t)
    assert idem.claim(k, "x", now=t + 1800).action == "replay"
    assert idem.claim(k, "x", now=t + 3601).action == "run"        # retention is over: a new life
    assert idem.purge(now=t + 10 * 3600) == 1


def test_concurrent_claims_exactly_one_runs():
    k = _key()
    results, barrier = [], threading.Barrier(8)

    def go():
        barrier.wait()
        results.append(idem.claim(k, "mail_send").action)
    ts = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert results.count("run") == 1 and results.count("in_progress") == 7


def test_release_forgets_a_running_claim_only():
    k = _key()
    idem.claim(k, "x")
    idem.release(k)
    assert idem.row(k) is None
    idem.claim(k, "x")
    idem.settle(k, idem.DONE)
    idem.release(k)                                  # a done effect is never forgotten
    assert idem.row(k)["status"] == idem.DONE


def test_settle_rejects_running_and_does_not_reopen_done():
    k = _key()
    idem.claim(k, "x")
    with pytest.raises(ValueError):
        idem.settle(k, idem.RUNNING)
    idem.settle(k, idem.DONE)
    idem.settle(k, idem.FAILED)                      # late, ignored: done stays done
    assert idem.row(k)["status"] == idem.DONE


# ── what is stored ──────────────────────────────────────────────────────────

def test_nothing_personal_is_stored(tmp_path):
    k = idem.derive("alice", "t:1", "mail_send", {"to": "bob@example.org", "subject": "Dentist"})
    idem.claim(k, "mail_send")
    idem.settle(k, idem.FAILED, "mail.refused")
    c = sqlite3.connect(str(tmp_path / "idempotency.sqlite"))
    blob = " ".join(str(v) for r in c.execute("SELECT * FROM idem_keys") for v in r).lower()
    assert "bob" not in blob and "dentist" not in blob and "alice" not in blob
    assert [r[0] for r in c.execute("SELECT name FROM pragma_table_info('idem_keys')")] == [
        "key_hash", "tool", "status", "boot_id", "attempts", "created", "finished", "expires",
        "err_code", "inverse"]                       # `inverse` is reserved for a future undo log


def test_migrations_are_idempotent_and_the_secret_is_stable(tmp_path):
    idem.claim(_key(), "x")
    first = idem._secret()
    idem._SECRET.clear()
    assert idem._secret() == first                    # persisted, not regenerated
    c = idem._db()
    try:
        assert c.execute("PRAGMA user_version").fetchone()[0] == len(idem.MIGRATIONS)
        assert c.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    finally:
        c.close()

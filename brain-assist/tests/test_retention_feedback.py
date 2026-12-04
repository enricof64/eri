# SPDX-License-Identifier: AGPL-3.0-only
"""Audit P-6/P-15: the words of a «Non va» report expire once the diagnosis is done; verdict and ticket stay."""
import time

from brain_core import retention as R

from assist import retention_calls
from assist.feedback import store

D = 86400


def _fb(person, status, verdict, age_days, trace='{"q":"invented question"}', note="invented note"):
    fid = f"fb_{person}_{status}_{age_days}"
    c = store._db()
    try:
        c.execute("INSERT INTO feedback (id, person, owner, space_id, conversation_id, message_id, note, principal, "
                  "status, trace, verdict, created, updated) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (fid, person, person, None, "c", fid, note, "p", status, trace, verdict,
                   time.time() - age_days * D, time.time()))
    finally:
        c.close()
    return fid


def test_old_diagnosed_reports_lose_the_conversation_and_keep_the_verdict(tmp_path, monkeypatch):
    monkeypatch.setenv("CHAT_FEEDBACK_STORE", str(tmp_path / "fb.sqlite"))
    store._READY.clear()
    old = _fb("erin", "done", '{"cause":"x"}', 400)
    young = _fb("erin", "done", '{"cause":"x"}', 5)
    pending = _fb("erin", "queued", None, 400)
    rep = R.run_class(retention_calls.ADAPTERS[1], {}, "live", retry=False)
    assert (rep.purged, rep.undistilled) == (1, 1)
    row = store.get(old)
    assert row["trace"] is None and row["note"] == "" and row["verdict"] == {"cause": "x"}
    assert store.get(young)["trace"] is not None and store.get(pending)["trace"] is not None
    dry = R.run_class(retention_calls.ADAPTERS[1], {}, "dry_run")
    assert dry.purged == 0

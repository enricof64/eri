# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §171: the approval rate limit is never silent.

ERI Code asks the phone for each tool approval (`approval_pending`); when the
window is full the runner hears why (with the time until the next one), the
person gets ONE push per window with the session's link, and the end of that
run adds no push of its own. Requests the person approved within seconds do
not count toward the limit (they are not spam), up to a hard ceiling.

Fictional data only (owner `erin`); the runner and the phone are fakes."""
import asyncio
import time

import pytest

from assist import approvals
from assist.code import service as svc

from test_code import _create, code_env  # noqa: F401  (fixture)


@pytest.fixture(autouse=True)
def _fresh_limits():
    svc._LIMIT_NOTIFIED.clear()
    svc._LIMIT_PUSHED.clear()
    yield
    svc._LIMIT_NOTIFIED.clear()
    svc._LIMIT_PUSHED.clear()


def _ask(sid, rid):
    asyncio.run(svc.handle(sid, {"seq": 2, "type": "approval_pending", "request_id": rid,
                                 "reason": "run a command on the server", "tool": "host_exec",
                                 "args": f"docker restart app-{rid}"}))


def _answers(code_env, sid):  # noqa: F811
    return [b for m, p, b in code_env["runner"].calls if m == "POST" and f"/sessions/{sid}/approvals/" in p]


def _pushes(code_env, category):  # noqa: F811
    return [x["payload"] for x in code_env["notify"].sent if x["category"] == category]


def _settle_all(status="denied", after=None):
    """Answer every pending request (`after` s after its creation)."""
    for r in approvals._rows("SELECT id, created FROM approvals WHERE status='pending'"):
        at = float(r["created"]) + (after if after is not None else approvals.FAST_APPROVAL_S + 5)
        approvals._write("UPDATE approvals SET status=?, decided_at=? WHERE id=?", (status, at, r["id"]))


def _fill_window(client, code_env, status="denied", after=None):  # noqa: F811
    sid = _create(client).json()["id"]
    for i in range(approvals.MAX_PER_WINDOW):
        code_env["runner"].allow_approval(sid, f"r{i}")
        _ask(sid, f"r{i}")
        _settle_all(status, after)
    return sid


def test_limit_tells_the_runner_and_pushes_once(client, code_env):  # noqa: F811
    sid = _fill_window(client, code_env)
    cards = len(_pushes(code_env, "approval"))
    assert cards == approvals.MAX_PER_WINDOW
    for rid in ("r6", "r7"):
        code_env["runner"].allow_approval(sid, rid)
        _ask(sid, rid)
    assert len(_pushes(code_env, "approval")) == cards              # no new card
    ans = _answers(code_env, sid)[-2:]
    for a in ans:
        assert a["approved"] is False
        assert a["reason"].startswith("approval not possible (too_many: the approval rate limit of "
                                      f"{approvals.MAX_PER_WINDOW} requests per 10 min was reached")
        assert 0 < a["retry_after_s"] <= approvals.WINDOW_S
    lim = [p for p in _pushes(code_env, "job") if "limite di approvazioni" in p["title"]
           or "approval limit" in p["title"]]
    assert len(lim) == 1                                              # ONE push per window
    assert lim[0]["deep_link"] == f"brain://code/{sid}"
    assert f"({approvals.MAX_PER_WINDOW} in 10 min)" in lim[0]["title"]


def test_run_end_after_the_limit_adds_no_push(client, code_env):  # noqa: F811
    sid = _fill_window(client, code_env)
    code_env["runner"].allow_approval(sid, "r6")
    _ask(sid, "r6")
    before = len(code_env["notify"].sent)
    asyncio.run(svc.handle(sid, {"seq": 9, "type": "done", "status": "approval_limit", "text": "",
                                 "files": [], "usage": {}}))
    assert len(code_env["notify"].sent) == before
    # a later run is pushed as usual
    asyncio.run(svc.handle(sid, {"seq": 12, "type": "done", "status": "ok", "text": "Done.",
                                 "files": [], "usage": {}}))
    assert len(code_env["notify"].sent) == before + 1


def test_fast_approvals_do_not_count(client, code_env):  # noqa: F811
    """The person approving each request within seconds from the open Code
    screen is not spam: the window does not fill."""
    sid = _fill_window(client, code_env, status="executed", after=3)
    code_env["runner"].allow_approval(sid, "r6")
    _ask(sid, "r6")
    assert len(_pushes(code_env, "approval")) == approvals.MAX_PER_WINDOW + 1
    assert not any("too_many" in a["reason"] for a in _answers(code_env, sid))


def test_slow_approvals_count():
    rows = [{"created": 0.0, "status": "executed", "decided_at": approvals.FAST_APPROVAL_S + 1},
            {"created": 0.0, "status": "executed", "decided_at": 2.0},
            {"created": 0.0, "status": "denied", "decided_at": 1.0},
            {"created": 0.0, "status": "expired", "decided_at": None}]
    assert [approvals._fast_approved(r) for r in rows] == [False, True, False, False]


def test_hard_ceiling_counts_everything(code_env, monkeypatch):  # noqa: F811
    now = time.time()
    rows = [{"created": now - 500 + i, "status": "executed", "decided_at": now - 499 + i}
            for i in range(approvals.HARD_MAX_PER_WINDOW)]
    monkeypatch.setattr(approvals, "_rows", lambda sql, args=(): rows)
    lim = approvals.window_limit("1=1", (), now)
    assert lim["status"] == "too_many" and lim["limit"] == "window"
    assert lim["retry_after_s"] == pytest.approx(100, abs=1)          # the oldest leaves in 100 s
    monkeypatch.setattr(approvals, "_rows", lambda sql, args=(): rows[:-1])
    assert approvals.window_limit("1=1", (), now) is None


def test_pending_limit_is_explained_without_a_push(client, code_env):  # noqa: F811
    sid = _create(client).json()["id"]
    for i in range(approvals.MAX_PENDING + 1):
        code_env["runner"].allow_approval(sid, f"p{i}")
        _ask(sid, f"p{i}")
    a = _answers(code_env, sid)[-1]
    assert a["reason"] == (f"approval not possible (too_many: {approvals.MAX_PENDING} approval requests are "
                           "already waiting for the person)")
    assert "retry_after_s" not in a
    assert not [p for p in _pushes(code_env, "job") if "limite" in p["title"]]

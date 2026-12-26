# SPDX-License-Identifier: MPL-2.0
"""The backfill job table and its state machine (SPEC §941.4.4): one row per job in the mailbox's own `meta.db`.

States: `queued | running | throttled | paused | canceling | canceled | failed | done | done_with_gaps`.
The table IS the contract between the chat process and the worker: whoever holds the lease (`lease_until`, renewed by a
heartbeat) runs the job, a `running` job whose lease expired is taken over, a job the person paused is never taken.
At most ONE live job per mailbox (`mail.job_exists`). Nothing here talks to a provider or reads mail text.
"""
from __future__ import annotations

import json
import secrets
import time
from typing import Any, Dict, List, Optional

from . import backend as B
from . import store as S

STATES = ("queued", "running", "throttled", "paused", "canceling", "canceled", "failed", "done", "done_with_gaps")
LIVE = ("queued", "running", "throttled", "paused", "canceling")
RUNNABLE = ("queued", "running", "throttled")
LEASE_S = 45.0
ERROR_CODES_PAUSE = ("disk_low", "quota_reached", "needs_reauth", "daily_cap", "rate_limited")
# A pause the provider caused and time can cure: taken again by the worker sweep after `RETRY_AFTER_S` with nobody pressing a
# button (an unattended overnight backfill must not stall at the first throttle). `user`, `disk_low`, `quota_reached`,
# `needs_reauth` and `daily_cap` stay paused until the person acts.
AUTO_RETRY_REASONS = ("provider_error", "rate_limited")
RETRY_AFTER_S = 900.0
_FAIL_WINDOW_S, _FAIL_MAX = 600, 3


class JobError(Exception):
    def __init__(self, code: str, message: str = "", **extra: Any):
        super().__init__(message or code)
        self.code, self.extra = code, extra


def _now() -> float:
    return time.time()


def _row(st: S.MailStore, jid: str) -> Optional[Any]:
    return st.meta.execute("SELECT * FROM job WHERE id=?", (jid,)).fetchone()


def view(st: S.MailStore, jid: str) -> Dict[str, Any]:
    r = _row(st, jid)
    if r is None:
        raise JobError("mail.job_not_found", "no such job")
    prog = json.loads(r["progress"] or "{}")
    params = json.loads(r["params"] or "{}")
    errors = st.meta.execute("SELECT COUNT(*) FROM job_error WHERE job=?", (jid,)).fetchone()[0]
    rate = float(prog.get("rate_per_s") or 0)
    left = max(0, int(prog.get("total_est") or 0) - int(prog.get("done") or 0) - int(prog.get("skipped") or 0))
    return {"id": r["id"], "kind": r["kind"], "state": r["state"], "reason": r["reason"] or None,
            "phase": prog.get("phase", ""), "total_est": int(prog.get("total_est") or 0), "done": int(prog.get("done") or 0),
            "failed": int(errors), "skipped": int(prog.get("skipped") or 0), "bytes": int(prog.get("bytes") or 0),
            "rate_per_s": rate, "eta_s": int(left / rate) if rate > 0 and left else None,
            "throttle": prog.get("throttle"), "container": prog.get("container"), "started_at": r["started"] or None,
            "updated_at": r["updated"], "last_error_code": r["last_error"] or None, "params": params, "mode": params.get("mode", "index")}


def live_job(st: S.MailStore) -> Optional[str]:
    r = st.meta.execute(f"SELECT id FROM job WHERE state IN ({','.join('?' * len(LIVE))}) ORDER BY created DESC LIMIT 1", LIVE).fetchone()
    return r["id"] if r else None


def latest(st: S.MailStore) -> Optional[Dict[str, Any]]:
    r = st.meta.execute("SELECT id FROM job ORDER BY created DESC, rowid DESC LIMIT 1").fetchone()
    return view(st, r["id"]) if r else None


def create(st: S.MailStore, *, mode: str, limits: Dict[str, Any], estimate: Optional[Dict[str, Any]] = None, start: bool = False) -> str:
    """A backfill job in `paused` (a mode change or a click never starts a download by itself), or `queued` with `start`."""
    existing = live_job(st)
    if existing:
        raise JobError("mail.job_exists", "a backfill is already set up for this mailbox", job_id=existing)
    jid = "j" + secrets.token_hex(8)
    now = int(_now())
    prog = {"phase": "waiting", "total_est": int((estimate or {}).get("messages") or 0), "done": 0, "skipped": 0, "bytes": 0}
    st.meta.execute("INSERT INTO job(id, kind, state, params, progress, created, updated) VALUES (?,?,?,?,?,?,?)",
                    (jid, "backfill", "queued" if start else "paused", json.dumps({"mode": mode, "limits": limits}), json.dumps(prog), now, now))
    st.meta.commit()
    st.audit("job.created", 0)
    return jid


def _set(st: S.MailStore, jid: str, **kv: Any) -> None:
    kv["updated"] = int(_now())
    st.meta.execute(f"UPDATE job SET {', '.join(k + '=?' for k in kv)} WHERE id=?", list(kv.values()) + [jid])
    st.meta.commit()


def progress(st: S.MailStore, jid: str, **kv: Any) -> Dict[str, Any]:
    r = _row(st, jid)
    prog = json.loads(r["progress"] or "{}")
    prog.update(kv)
    _set(st, jid, progress=json.dumps(prog, separators=(",", ":")))
    return prog


def start(st: S.MailStore, jid: str) -> None:
    r = _row(st, jid)
    if r is None:
        raise JobError("mail.job_not_found", "no such job")
    if r["state"] != "paused" or r["started"]:
        raise JobError("mail.job_state", f"the job is {r['state']}")
    _set(st, jid, state="queued", want_pause=0, started=int(_now()), reason="")


def pause(st: S.MailStore, jid: str) -> str:
    """Finish the in-flight batch, then stop: the runner checks `want_pause` between batches."""
    r = _row(st, jid)
    if r is None:
        raise JobError("mail.job_not_found", "no such job")
    if r["state"] in ("queued", "throttled"):
        _set(st, jid, state="paused", want_pause=0, reason="user", lease_until=0)
        return "paused"
    if r["state"] == "running":
        _set(st, jid, want_pause=1)
        return "pausing"
    if r["state"] == "paused":
        return "paused"
    raise JobError("mail.job_state", f"the job is {r['state']}")


def resume(st: S.MailStore, jid: str) -> None:
    r = _row(st, jid)
    if r is None:
        raise JobError("mail.job_not_found", "no such job")
    if r["state"] != "paused":
        raise JobError("mail.job_state", f"the job is {r['state']}")
    _set(st, jid, state="queued", want_pause=0, reason="", lease_until=0, started=r["started"] or int(_now()))


def cancel(st: S.MailStore, jid: str, *, purge: bool = False) -> Dict[str, Any]:
    """Stop; keep what was downloaded, or (`purge`) delete the blobs the job brought. A running job ends `canceling` then
    `canceled` at its next batch boundary."""
    r = _row(st, jid)
    if r is None:
        raise JobError("mail.job_not_found", "no such job")
    if r["state"] in ("canceled", "done", "done_with_gaps", "failed"):
        raise JobError("mail.job_state", f"the job is {r['state']}")
    params = json.loads(r["params"] or "{}")
    params["purge"] = bool(purge)
    if r["state"] == "running":
        _set(st, jid, state="canceling", params=json.dumps(params))
        return {"state": "canceling"}
    _set(st, jid, state="canceled", params=json.dumps(params), lease_until=0)
    if purge:
        st.drop_all_blobs()
    return {"state": "canceled"}


def patch(st: S.MailStore, jid: str, limits: Dict[str, Any]) -> Dict[str, Any]:
    """Throttle (or widen) at any time: the runner re-reads the limits between batches."""
    r = _row(st, jid)
    if r is None:
        raise JobError("mail.job_not_found", "no such job")
    params = json.loads(r["params"] or "{}")
    params["limits"] = dict(params.get("limits") or {}, **limits)
    _set(st, jid, params=json.dumps(params))
    return view(st, jid)


def retry_failed(st: S.MailStore, jid: str) -> int:
    """Re-queue exactly the messages that failed: the job runs again over them only."""
    r = _row(st, jid)
    if r is None:
        raise JobError("mail.job_not_found", "no such job")
    if r["state"] not in ("done_with_gaps", "failed"):
        raise JobError("mail.job_state", f"the job is {r['state']}")
    n = st.meta.execute("SELECT COUNT(*) FROM job_error WHERE job=?", (jid,)).fetchone()[0]
    params = json.loads(r["params"] or "{}")
    params["retry_mids"] = errors_of(st, jid)
    st.meta.execute("DELETE FROM job_error WHERE job=?", (jid,))
    st.meta.commit()
    progress(st, jid, done_containers=[], until={}, phase="waiting")       # list again from the top, fetching only the failed ones
    _set(st, jid, state="queued", params=json.dumps(params), reason="", lease_until=0)
    return int(n)


# ── the lease ──────────────────────────────────────────────────────────────

def due(st: S.MailStore) -> Optional[str]:
    """A job a worker may run now: `queued`, or `running`/`throttled` whose lease expired (the worker died). A job the
    person paused is never returned."""
    r = st.meta.execute("SELECT id FROM job WHERE ((state IN ('queued','running','throttled','canceling') AND lease_until < ?) "
                        "OR (state='paused' AND want_pause=0 AND reason IN (?,?) AND updated < ?)) ORDER BY created LIMIT 1",
                        (_now(), *AUTO_RETRY_REASONS, int(_now() - RETRY_AFTER_S))).fetchone()
    return r["id"] if r else None


def acquire(st: S.MailStore, jid: str) -> bool:
    """Take the lease with a compare-and-swap, so two workers never run one job."""
    now = _now()
    cur = st.meta.execute("UPDATE job SET lease_until=?, state=CASE WHEN state IN ('queued','paused') THEN 'running' ELSE state END, "
                          "reason=CASE WHEN state='paused' THEN '' ELSE reason END, updated=? "
                          "WHERE id=? AND lease_until < ? AND (state IN ('queued','running','throttled','canceling') "
                          "OR (state='paused' AND reason IN (?,?)))", (now + LEASE_S, int(now), jid, now, *AUTO_RETRY_REASONS))
    st.meta.commit()
    return cur.rowcount == 1


def heartbeat(st: S.MailStore, jid: str) -> None:
    st.meta.execute("UPDATE job SET lease_until=?, updated=? WHERE id=?", (_now() + LEASE_S, int(_now()), jid))
    st.meta.commit()


def release(st: S.MailStore, jid: str, state: str, reason: str = "", error: str = "") -> None:
    _set(st, jid, state=state, reason=reason, lease_until=0, last_error=error, want_pause=0)


def wants_pause(st: S.MailStore, jid: str) -> bool:
    r = _row(st, jid)
    return bool(r and r["want_pause"])


def state_of(st: S.MailStore, jid: str) -> str:
    r = _row(st, jid)
    return r["state"] if r else ""


def params_of(st: S.MailStore, jid: str) -> Dict[str, Any]:
    r = _row(st, jid)
    return json.loads(r["params"] or "{}") if r else {}


def note_error(st: S.MailStore, jid: str, mid: str, code: str) -> None:
    """One `job_error` row: the message id and a stable code, never its content."""
    st.meta.execute("INSERT OR REPLACE INTO job_error(job, mid, code, ts) VALUES (?,?,?,?)", (jid, mid[:300], code[:40], int(_now())))
    st.meta.commit()


def errors_of(st: S.MailStore, jid: str) -> List[str]:
    return [r["mid"] for r in st.meta.execute("SELECT mid FROM job_error WHERE job=?", (jid,))]


def crashed_too_often(st: S.MailStore) -> bool:
    """3 failures within 10 minutes park the job `failed` (never an endless retry loop)."""
    n = st.meta.execute("SELECT COUNT(*) FROM audit WHERE event='job.crash' AND ts > ?", (int(_now()) - _FAIL_WINDOW_S,)).fetchone()[0]
    return n >= _FAIL_MAX

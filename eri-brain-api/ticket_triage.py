# SPDX-License-Identifier: MPL-2.0
"""Issue triage, eri-brain-api's half (SPEC §1002, ADR 0016).

brain-assist reads the forge payload and decides (gate, sandbox, template). The data stays here, written in
ONE transaction. Service credential only:

  GET  /v1/internal/tickets/triage/{ticket_id}/state     the last triage of a ticket and the counters the limits read
  POST /v1/internal/tickets/triage/{ticket_id}/outcome   the internal analysis, the labels, the event and, if the
                                                         limits allow, ONE public reply queued in the outbox

Rules that live here and not only in the caller:

* both comments are stored with ``trust='external'``: they are model output built from a stranger's text, so every reader
  that wraps external text (the coding MCP, ERI work) wraps them too, even after the owner approves the ticket.
* the INTERNAL analysis is a ticket comment by ``agent:eri`` with ``via=triage:eri``. It is written directly: no outbox
  row, ever (``ticket_sync.enqueue`` also refuses the ``triage:`` prefix). It cannot reach the held outbox.
* the PUBLIC reply is an outbox row ``create_comment`` with ``fields.origin = "triage"`` carrying the template id and
  its parameters; ``state`` is ``pending`` (auto) or ``held`` (draft: a person publishes it). Caller and sender
  re-render the body from those fields, so the row never carries free text of the model.
* the limits are counted from ``triage`` events (they survive a restart): replies per ticket for its whole life, at
  most one per verdict, a cooldown, per hour and per day over all tickets. The check and the insert share one
  transaction under an advisory lock, so two workers cannot both take the last slot.
* only a ticket that came from a stranger on a tracker (``sync_gate = external``, or an external-trust tracker ticket
  from before 0043) can be triaged.
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Mapping, Optional, Tuple

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field

from brain_core.scopes import tickets as tk

VERDICTS = ("reproduced", "not_reproduced", "need_info", "not_a_bug", "duplicate_candidate", "unsafe", "skipped")
REPLY_MODES = ("held", "pending")
LABEL_BY_VERDICT = {"reproduced": "triage:confirmed", "need_info": "triage:needs-info",
                    "not_reproduced": "triage:needs-info"}
TRIAGE_LABELS = ("triage:confirmed", "triage:needs-info")
VIA = "triage:eri"
LOCK_KEY = 7_020_226          # pg_advisory_xact_lock key shared by every triage outcome

DEFAULT_LIMITS = {"per_ticket": 3, "per_hour": 20, "per_day": 100, "cooldown_s": 600}


def limits(env: Optional[Mapping[str, str]] = None) -> Dict[str, int]:
    """The reply limits (``TICKETS_TRIAGE_MAX_*``); anything that is not a positive integer is the default."""
    e = os.environ if env is None else env
    out = {}
    for k, name in (("per_ticket", "TICKETS_TRIAGE_MAX_PER_ISSUE"), ("per_hour", "TICKETS_TRIAGE_MAX_PER_HOUR"),
                    ("per_day", "TICKETS_TRIAGE_MAX_PER_DAY"), ("cooldown_s", "TICKETS_TRIAGE_COOLDOWN_S")):
        try:
            v = int(str(e.get(name) or "").strip())
        except ValueError:
            v = 0
        out[k] = v if v > 0 else DEFAULT_LIMITS[k]
    return out


def decide_reply(counts: Mapping[str, Any], verdict: str, lim: Mapping[str, int]) -> Optional[str]:
    """None when a public reply may be queued, else the refusal code. `counts`: ticket (replies so far), hour, day,
    since_last_s (seconds since this ticket's last reply, None if none), last_reply_verdict."""
    if int(counts.get("ticket") or 0) >= lim["per_ticket"]:
        return "ticket_limit"
    if counts.get("last_reply_verdict") == verdict:
        return "same_verdict"
    since = counts.get("since_last_s")
    if since is not None and float(since) < lim["cooldown_s"]:
        return "cooldown"
    if int(counts.get("hour") or 0) >= lim["per_hour"]:
        return "hour_limit"
    if int(counts.get("day") or 0) >= lim["per_day"]:
        return "day_limit"
    return None


def _err(status: int, code: str, msg: str) -> HTTPException:
    return HTTPException(status, msg, headers={"X-Error-Code": code})


class Reply(BaseModel):
    mode: str = Field(pattern="^(held|pending)$")
    template: str = Field(min_length=1, max_length=40)
    lang: str = Field(default="en", pattern="^(en|it|fr)$")
    params: Dict[str, Any] = Field(default_factory=dict)
    body: str = Field(min_length=1, max_length=4000)


class OutcomeBody(BaseModel):
    content_hash: str = Field(min_length=8, max_length=80)
    verdict: str
    note: str = Field(default="", max_length=8000)       # the internal analysis (a comment by agent:eri)
    reply: Optional[Reply] = None
    suspicious: bool = False


def _counts(cur, tid: str) -> Dict[str, Any]:
    cur.execute(
        "SELECT count(*) FILTER (WHERE at > now() - interval '1 hour'), count(*) "
        "FROM brain_ticket_events WHERE kind='triage' AND at > now() - interval '1 day' "
        "AND diff->>'reply' IN ('held','pending')")
    r = cur.fetchone()
    cur.execute("SELECT count(*) FROM brain_ticket_events WHERE kind='triage' AND ticket_id=%s "
                "AND diff->>'reply' IN ('held','pending')", (tid,))
    life = cur.fetchone()[0]
    cur.execute("SELECT diff->>'verdict', extract(epoch FROM now() - at) FROM brain_ticket_events "
                "WHERE kind='triage' AND ticket_id=%s AND diff->>'reply' IN ('held','pending') "
                "ORDER BY seq DESC LIMIT 1", (tid,))
    last = cur.fetchone()
    return {"ticket": int(life), "hour": int(r[0]), "day": int(r[1]),
            "last_reply_verdict": last[0] if last else None,
            "since_last_s": float(last[1]) if last else None}


def _ticket(cur, tid: str, lock: bool = False) -> Optional[Tuple[str, List[str], Optional[str], str, str]]:
    import tickets
    cur.execute("SELECT project_id, labels, " + ("sync_gate" if tickets.QUARANTINE["on"] else "NULL") +
                ", trust, origin FROM brain_tickets WHERE id=%s" + (" FOR UPDATE" if lock else ""), (tid,))
    r = cur.fetchone()
    return None if r is None else (r[0], list(r[1] or []), r[2], r[3], r[4])


def _stranger(gate: Optional[str], trust: str, origin: str) -> bool:
    return gate == "external" if gate else (trust == "external" and origin != "native")


def state(cur, tid: str) -> Optional[Dict[str, Any]]:
    t = _ticket(cur, tid)
    if t is None:
        return None
    cur.execute("SELECT diff->>'hash', diff->>'verdict', at FROM brain_ticket_events WHERE kind='triage' "
                "AND ticket_id=%s ORDER BY seq DESC LIMIT 1", (tid,))
    last = cur.fetchone()
    return {"ticket_id": tid, "stranger": _stranger(t[2], t[3], t[4]),
            "last_hash": last[0] if last else None, "last_verdict": last[1] if last else None,
            "last_at": last[2].isoformat() if last and hasattr(last[2], "isoformat") else None,
            "counts": _counts(cur, tid)}


def outcome(cur, tid: str, body: Mapping[str, Any], lim: Mapping[str, int]) -> Dict[str, Any]:
    """Record one triage. Returns {ok, reply: held|pending|none, refused?}. Raises HTTPException for a ticket that may
    not be triaged."""
    cur.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_KEY,))
    t = _ticket(cur, tid, lock=True)
    if t is None:
        raise _err(404, "triage.not_found", "no such ticket")
    if not _stranger(t[2], t[3], t[4]):
        raise _err(409, "triage.not_external", "only a ticket that came from a stranger on the tracker is triaged")
    pid, labels = t[0], t[1]
    verdict = str(body["verdict"])
    reply = body.get("reply")
    out: Dict[str, Any] = {"ok": True, "reply": "none"}
    refused = None
    if reply:
        refused = decide_reply(_counts(cur, tid), verdict, lim)
        if body.get("suspicious"):
            refused = "suspicious"
    note = str(body.get("note") or "").strip()
    if note:
        cid = tk.new_comment_id()
        cur.execute("INSERT INTO brain_ticket_comments (id, ticket_id, author, body, origin, trust) "
                    "VALUES (%s,%s,%s,%s,'native','external')", (cid, tid, tk.ERI_ACTOR, note[:8000]))
        _ev(cur, tid, pid, "comment", {"comment_id": cid, "triage": True})
    want = LABEL_BY_VERDICT.get(verdict)
    if want:
        new = [x for x in labels if x not in TRIAGE_LABELS] + [want]
        if new != labels:
            cur.execute("UPDATE brain_tickets SET labels=%s, version=version+1, updated_at=now() WHERE id=%s",
                        (new, tid))
            cur.execute("INSERT INTO brain_ticket_labels (project_id, name) VALUES (%s,%s) ON CONFLICT DO NOTHING",
                        (pid, want))
    mode = "none"
    if reply and refused is None:
        cid = tk.new_comment_id()
        cur.execute("INSERT INTO brain_ticket_comments (id, ticket_id, author, body, origin, trust) "
                    "VALUES (%s,%s,%s,%s,'native','external')", (cid, tid, tk.ERI_ACTOR, reply["body"]))
        fields = {"comment_id": cid, "origin": "triage", "template": reply["template"], "lang": reply["lang"],
                  "params": reply["params"], "verdict": verdict}
        cur.execute("INSERT INTO brain_sync_outbox (ticket_id, op, fields, state) VALUES (%s,'create_comment',%s,%s)",
                    (tid, json.dumps(fields), reply["mode"]))
        mode = reply["mode"]
    elif reply:
        out["refused"] = refused
    out["reply"] = mode
    _ev(cur, tid, pid, "triage", {"hash": body["content_hash"], "verdict": verdict, "reply": mode,
                                  "template": (reply or {}).get("template") if mode != "none" else None,
                                  "refused": refused, "suspicious": bool(body.get("suspicious"))})
    return out


def _ev(cur, tid: str, pid: str, kind: str, diff: Mapping[str, Any]) -> None:
    cur.execute("INSERT INTO brain_ticket_events (ticket_id, project_id, actor, via, kind, diff) "
                "VALUES (%s,%s,%s,%s,%s,%s)", (tid, pid, tk.ERI_ACTOR, VIA, kind, json.dumps(dict(diff), default=str)))


def add_routes(router, *, get_store, require_service, need_enabled, env: Optional[Mapping[str, str]] = None) -> None:
    @router.get("/v1/internal/tickets/triage/{ticket_id}/state")
    def triage_state(ticket_id: str, _svc=Depends(require_service)):
        need_enabled()
        s = get_store().triage_state(ticket_id)
        if s is None:
            raise _err(404, "triage.not_found", "no such ticket")
        return s

    @router.post("/v1/internal/tickets/triage/{ticket_id}/outcome")
    def triage_outcome(ticket_id: str, req: OutcomeBody, _svc=Depends(require_service)):
        need_enabled()
        if req.verdict not in VERDICTS:
            raise _err(422, "triage.bad_verdict", "verdict: " + ", ".join(VERDICTS))
        return get_store().triage_outcome(ticket_id, req.model_dump(mode="json"), limits(env))

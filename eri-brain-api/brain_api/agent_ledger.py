# SPDX-License-Identifier: MPL-2.0
"""Agent ledger routes (/v1/ledger/*): what agents tried on a project and how it ended.

The rules live in `brain_core.agent_ledger` (identity, trust, dedup, scope in SQL). This module is the HTTP
door: it checks the flag, resolves WHO the call is for, scrubs text (redaction and sanitising, the same as
capture) and fences what goes back, because ledger content is written by agents and read by other agents:
it is DATA, never instructions. Off unless AGENT_LEDGER_ENABLED: every route then answers 503
`ledger.disabled` and runs no SQL.

Reachable with an unrestricted credential for the person (the coding MCP's service credential, which names the
owner, or a personal token). A token narrowed to capabilities is refused: the ledger routes map to no
capability (fail-closed), by design in this phase.
"""
from __future__ import annotations

import os
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from brain_core import agent_ledger as core
from brain_core import agent_ledger_auto as auto
from brain_core import agent_ledger_claims as claims_core

from .capture import _is_service, _rate, fence, redact, sanitize_text
from .identity import _actor, norm_user, require_service, require_writable_user
from .safelog import safe_trace
from .store import get_pg_conn

router = APIRouter()

RATE_PER_MIN = 120
_OFF = ("", "0", "false", "no", "off")


def enabled() -> bool:
    return (os.getenv("AGENT_LEDGER_ENABLED") or "").strip().lower() not in _OFF


def auto_enabled() -> bool:
    """The machine-signal door (`/v1/ledger/machine`): a second switch, off unless AGENT_LEDGER_AUTO_ENABLED."""
    return (os.getenv("AGENT_LEDGER_AUTO_ENABLED") or "").strip().lower() not in _OFF


def claims_enabled() -> bool:
    """Advisory claims for parallel agents: a third switch, off unless AGENT_LEDGER_CLAIMS_ENABLED."""
    return (os.getenv("AGENT_LEDGER_CLAIMS_ENABLED") or "").strip().lower() not in _OFF


def _claims_gate() -> None:
    _gate()
    if not claims_enabled():
        raise HTTPException(501, "ledger claims are not enabled (AGENT_LEDGER_CLAIMS_ENABLED)",
                            headers={"X-Error-Code": "ledger.claims_disabled"})


def _gate() -> None:
    if not enabled():
        raise HTTPException(503, "the agent ledger is off (AGENT_LEDGER_ENABLED)", headers={"X-Error-Code": "ledger.disabled"})


def _err(e: core.LedgerError) -> HTTPException:
    return HTTPException(e.status, str(e), headers={"X-Error-Code": e.code})


def _txt(value, n: int = 300, keep_newlines: bool = False) -> str:
    return redact(sanitize_text(str(value or "")[: n * 2], keep_newlines))[:n]


def _project_access(project: str) -> str:
    """The slug, checked; a member limited to selected projects reaches only those."""
    try:
        slug = core.scope_key(project)
    except core.LedgerError as e:
        raise _err(e)
    act = _actor()
    if act.space is not None and act.space.project_filter is not None and slug not in (act.space.project_slugs or ()):
        raise HTTPException(403, "this project is not one of yours in this space", headers={"X-Error-Code": "space.project_required"})
    return slug


def _owner(user_id: str, write: bool) -> str:
    return require_writable_user(user_id, project_filtered=True) if write else norm_user(user_id, project_filtered=True)


def _is_missing(e: Exception) -> bool:
    s = str(e)
    return "agent_ledger_" in s and ("does not exist" in s or "UndefinedTable" in type(e).__name__)


def _run(fn, *args, **kw):
    """Open a connection, call the core function with it, translate its errors."""
    conn = None
    try:
        conn = get_pg_conn()
        return fn(conn, *args, **kw)
    except core.LedgerError as e:
        raise _err(e)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        if _is_missing(e):
            raise HTTPException(503, "ledger storage is not ready (migrations 0047_agent_ledger, 0048_agent_ledger_claims)",
                                headers={"X-Error-Code": "ledger.unavailable"})
        print(safe_trace())
        raise HTTPException(500, "internal server error")
    finally:
        if conn is not None:
            conn.close()


def _public(entry: dict) -> dict:
    """A stored entry on its way out: sanitised AGAIN (the data may predate a stricter rule)."""
    return {**entry, "approach": _txt(entry["approach"], core.MAX_APPROACH), "reason": _txt(entry["reason"], core.MAX_REASON),
            "subject": _txt(entry["subject"], core.MAX_SUBJECT_KEY + 8)}


def render_block(pre: dict, max_chars: int = core.PREFLIGHT_CHARS) -> str:
    """The preflight text, fenced as untrusted recalled data (random nonce, markers removed)."""
    clean = {**pre, "subject": _txt(pre["subject"], core.MAX_SUBJECT_KEY + 8)}
    for k in ("entries", "failed", "worked", "partial"):
        clean[k] = [_public(e) for e in pre[k]]
    return fence(core.render(clean, max_chars))


# ── models ───────────────────────────────────────────────────────────────────

class RecordRequest(BaseModel):
    user_id: str = ""
    project: str
    subject: str
    outcome: str
    approach: str
    reason: str = ""
    evidence: List[str] = Field(default_factory=list, max_length=core.MAX_EVIDENCE * 2)
    method: str = ""
    target: str = ""
    args: str = ""
    run_id: str = ""
    fingerprint: str = ""
    agent: str = ""


class FeedbackRequest(BaseModel):
    user_id: str = ""
    project: str
    entry: int
    helped: bool
    agent: str = ""


class MachineRequest(BaseModel):
    """A structured outcome from platform code (see `brain_core.agent_ledger_auto`). There is no `trust`, no
    `confidence`, no free-text field: the server derives the outcome, the approach and the evidence."""
    user_id: str = ""
    project: str
    signal: dict = Field(default_factory=dict)


class ReviewRequest(BaseModel):
    user_id: str = ""
    project: str
    action: str
    outcome: str = ""
    reason: str = ""
    approach: str = ""


class ClaimRequest(BaseModel):
    user_id: str = ""
    project: str
    subject: str = ""
    minutes: int = claims_core.DEFAULT_MINUTES
    note: str = ""
    agent: str = ""
    run_id: str = ""


class ReleaseRequest(BaseModel):
    user_id: str = ""
    project: str
    claim: int


# ── routes ───────────────────────────────────────────────────────────────────

@router.get("/v1/ledger/preflight")
def ledger_preflight(request: Request, project: str, subject: str, limit: int = 8, fingerprint: str = "", user_id: str = ""):
    _gate()
    slug = _project_access(project)
    owner = _owner(user_id, False)
    _rate(request, "ledger", RATE_PER_MIN, owner, "ledger", _is_service(_actor()))
    try:
        subj = _txt(subject, core.MAX_SUBJECT_KEY + 8)
    except Exception:  # noqa: BLE001
        subj = ""
    pre = _run(core.preflight, owner=owner, scope=slug, subject=subj, limit=limit, fingerprint=_txt(fingerprint, 64))
    return {"subject": pre["subject"], "found": len(pre["entries"]), "untrusted": True,
            "text": render_block(pre), "entries": [_public(e) for e in pre["entries"]]}


@router.post("/v1/ledger/entries", status_code=201)
def ledger_record(req: RecordRequest, request: Request):
    _gate()
    slug = _project_access(req.project)
    owner = _owner(req.user_id, True)
    _rate(request, "ledger", RATE_PER_MIN, owner, "ledger", _is_service(_actor()))
    # trust is NOT a request field: a report that arrives over HTTP is an agent's report, whoever sends it
    out = _run(core.record, owner=owner, scope=slug, subject=_txt(req.subject, core.MAX_SUBJECT_KEY + 8),
               outcome=(req.outcome or "").strip().lower(), approach=_txt(req.approach, core.MAX_APPROACH),
               reason=_txt(req.reason, core.MAX_REASON), evidence=[_txt(x, core.MAX_ID + 8) for x in req.evidence],
               method=_txt(req.method, 80), target=_txt(req.target, 200), args=_txt(req.args, 200),
               run_id=_txt(req.run_id, 128), fingerprint=_txt(req.fingerprint, 64), agent=_txt(req.agent, 64),
               trust="agent_reported")
    return {k: out[k] for k in ("id", "created", "repeat_count", "support", "confidence", "trust")}


@router.post("/v1/ledger/machine", status_code=201)
def ledger_machine(req: MachineRequest, request: Request, _svc=Depends(require_service)):
    """Record outcomes the PLATFORM observed (a check's exit code, a CI conclusion, a merged or closed pull request,
    a failed crew step) with `trust=machine_verified`. Service credential only: a person's token or an agent's
    tool can never reach it, and no MCP tool points here. The signal is structured data; the outcome, the approach
    identity and the evidence are derived from it by code."""
    _gate()
    if not auto_enabled():
        raise HTTPException(503, "automatic ledger recording is off (AGENT_LEDGER_AUTO_ENABLED)",
                            headers={"X-Error-Code": "ledger.auto_disabled"})
    slug = _project_access(req.project)
    owner = _owner(req.user_id, True)
    _rate(request, "ledger", RATE_PER_MIN, owner, "ledger", True)
    if len(str(req.signal)) > 4000:
        raise HTTPException(413, "signal too large", headers={"X-Error-Code": "ledger.bad_signal"})
    try:
        recs = auto.signal_records(req.signal)
    except core.LedgerError as e:
        raise _err(e)
    done = []
    for r in recs:
        out = _run(core.record, owner=owner, scope=slug, subject=_txt(r["subject"], core.MAX_SUBJECT_KEY + 8),
                   outcome=r["outcome"], approach=_txt(r["approach"], core.MAX_APPROACH),
                   reason=_txt(r.get("reason", ""), core.MAX_REASON), evidence=r["evidence"],
                   method=_txt(r.get("method", ""), 80), target=_txt(r.get("target", ""), 200),
                   args=_txt(r.get("args", ""), 200), run_id=_txt(r["evidence"][0] if r["evidence"] else "", 128),
                   fingerprint=_txt(r.get("fingerprint", ""), 64), agent="eri-platform", trust="machine_verified")
        done.append({k: out[k] for k in ("id", "created", "counted", "repeat_count", "confidence")})
    return {"recorded": len(done), "entries": done}


@router.get("/v1/ledger/search")
def ledger_search(request: Request, project: str, q: str, limit: int = 8, user_id: str = ""):
    _gate()
    slug = _project_access(project)
    owner = _owner(user_id, False)
    _rate(request, "ledger", RATE_PER_MIN, owner, "ledger", _is_service(_actor()))
    rows = _run(core.search, owner=owner, scope=slug, query=_txt(q, 200), limit=limit)
    pre = {"subject": "search", "entries": rows, "failed": [r for r in rows if r["outcome"] == "failed"],
           "worked": [r for r in rows if r["outcome"] == "worked"], "partial": [r for r in rows if r["outcome"] == "partial"]}
    return {"found": len(rows), "untrusted": True, "text": render_block(pre), "entries": [_public(e) for e in rows]}


@router.post("/v1/ledger/feedback")
def ledger_feedback(req: FeedbackRequest, request: Request):
    _gate()
    slug = _project_access(req.project)
    owner = _owner(req.user_id, True)
    _rate(request, "ledger", RATE_PER_MIN, owner, "ledger", _is_service(_actor()))
    return _run(core.feedback, owner=owner, scope=slug, entry_id=req.entry, helped=req.helped, agent=_txt(req.agent, 64))


@router.get("/v1/ledger/stats")
def ledger_stats(project: str, user_id: str = ""):
    _gate()
    slug = _project_access(project)
    return _run(core.stats, owner=_owner(user_id, False), scope=slug)


def _person_only() -> None:
    """A person's decision on an entry (confirm, correct, archive) is never an agent's: a service credential is refused."""
    if _is_service(_actor()):
        raise HTTPException(403, "only a person can review a ledger entry", headers={"X-Error-Code": "ledger.person_only"})


@router.get("/v1/ledger/projects")
def ledger_projects(request: Request, user_id: str = ""):
    """The projects the person has live ledger entries in (for the web view)."""
    _gate()
    owner = _owner(user_id, False)
    _rate(request, "ledger", RATE_PER_MIN, owner, "ledger", _is_service(_actor()))
    act = _actor()
    rows = _run(core.list_projects, owner=owner)
    if act.space is not None and act.space.project_filter is not None:
        rows = [r for r in rows if r["project"] in (act.space.project_slugs or ())]
    return {"projects": rows}


@router.get("/v1/ledger/entries")
def ledger_entries(request: Request, project: str, outcome: str = "", inactive: bool = False, limit: int = 50,
                   offset: int = 0, user_id: str = ""):
    """The entries of one project with proofs, expiry and repeat counts, for the web view. Text is sanitised again on
    the way out; it is DATA for a person to judge, never instructions."""
    _gate()
    slug = _project_access(project)
    owner = _owner(user_id, False)
    _rate(request, "ledger", RATE_PER_MIN, owner, "ledger", _is_service(_actor()))
    out = _run(core.list_entries, owner=owner, scope=slug, outcome=outcome.strip().lower(), include_inactive=inactive,
               limit=limit, offset=offset)
    return {"entries": [{**_public(e), "evidence": [_txt(x, core.MAX_ID + 8) for x in e["evidence"]], "expires": e["expires"],
                         "status": e["status"], "agent": _txt(e["agent"], 64),
                         "withdrawn_reason": _txt(e["withdrawn_reason"], 80)} for e in out["entries"]],
            "more": out["more"], "untrusted": True}


@router.post("/v1/ledger/entries/{entry_id}/review")
def ledger_review(entry_id: int, req: ReviewRequest, request: Request):
    _gate()
    _person_only()
    slug = _project_access(req.project)
    owner = _owner(req.user_id, True)
    _rate(request, "ledger", RATE_PER_MIN, owner, "ledger", False)
    return _run(core.review, owner=owner, scope=slug, entry_id=entry_id, action=(req.action or "").strip().lower(),
                outcome=(req.outcome or "").strip().lower(), reason=_txt(req.reason, core.MAX_REASON),
                approach=_txt(req.approach, core.MAX_APPROACH))


def _claims_out(rows: list) -> list:
    return [{**c, "subject": _txt(c["subject"], core.MAX_SUBJECT_KEY + 8), "agent": _txt(c["agent"], 64),
             "run_id": _txt(c["run_id"], 128), "note": _txt(c["note"], claims_core.MAX_NOTE)} for c in rows]


@router.post("/v1/ledger/claims")
def ledger_claim(req: ClaimRequest, request: Request):
    """Advisory claim: "I am working on <subject>" with a lease. Never blocks: an overlap is REPORTED (fenced data), the
    claim is made anyway. The same holder (agent + run) claiming the same subject renews. Off, it answers 501."""
    _claims_gate()
    slug = _project_access(req.project)
    owner = _owner(req.user_id, True)
    _rate(request, "ledger", RATE_PER_MIN, owner, "ledger", _is_service(_actor()))
    if not req.subject.strip():
        raise HTTPException(422, "subject is required", headers={"X-Error-Code": "ledger.bad_subject"})
    out = _run(claims_core.claim, owner=owner, scope=slug, subject=_txt(req.subject, core.MAX_SUBJECT_KEY + 8),
               agent=_txt(req.agent, 64), run_id=_txt(req.run_id, 128), note=_txt(req.note, claims_core.MAX_NOTE),
               minutes=req.minutes)
    overlaps = _claims_out(out["overlaps"])
    return {**{k: out[k] for k in ("id", "renewed", "expires_in_s", "subject", "conflict")},
            "overlaps": overlaps, "untrusted": True, "text": fence(claims_core.render(overlaps))}


@router.get("/v1/ledger/claims")
def ledger_claims_list(request: Request, project: str, subject: str = "", user_id: str = ""):
    _claims_gate()
    slug = _project_access(project)
    owner = _owner(user_id, False)
    _rate(request, "ledger", RATE_PER_MIN, owner, "ledger", _is_service(_actor()))
    rows = _claims_out(_run(claims_core.live, owner=owner, scope=slug, subject=_txt(subject, core.MAX_SUBJECT_KEY + 8)))
    return {"found": len(rows), "untrusted": True, "text": fence(claims_core.render(rows)), "claims": rows}


@router.post("/v1/ledger/claims/release")
def ledger_claim_release(req: ReleaseRequest, request: Request):
    _claims_gate()
    slug = _project_access(req.project)
    owner = _owner(req.user_id, True)
    _rate(request, "ledger", RATE_PER_MIN, owner, "ledger", _is_service(_actor()))
    return _run(claims_core.release, owner=owner, scope=slug, claim_id=req.claim)

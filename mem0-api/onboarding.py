# SPDX-License-Identifier: AGPL-3.0-only
"""Cold start of a person (SPEC §220): where they are in the onboarding.

Routes (any signed-in caller, always about the caller):
  GET /v1/me/onboarding   {"status": "new"|"dismissed"|"done", "first_run": bool,
                           "known": bool, "updated_at": iso | null, "version": 1}
  PUT /v1/me/onboarding   body {"status": "new"|"dismissed"|"done"} -> the same shape

`first_run` = the person has NO live memory at all (superseded ones do not
count; one `EXISTS`, not a count): an empty brain, the case the import and the (future) interview serve.
`known` is false when that could not be read: the answer is then
`first_run: false`, because claiming an empty brain without having looked
would show the cold-start card to someone who has years of memories.

  The first-run flow of the dashboard keeps its OWN state in the same row, `flow` = {"status", "step"}, because
  `status` above is also written by the interview (brain-assist: «done») and by the welcome card («dismissed»),
  and neither of those means «the person finished or skipped the flow». Absent `flow` = new = due.
  PUT body `{"flow": {"status": "running"|"done"|"dismissed", "step": "intro"|"memories"|"connect"}}`
  (`dismissed` = skipped, `done` = finished; both hide the flow for good; `step` is where to resume).
  An administrator ACTING AS a person (impersonation) is refused on PUT: they must never fill it in for them.
  POST /v1/users/{user_id}/onboarding/reset   ADMIN ONLY. Removes `flow`: the person sees the flow again at their
  next sign-in. It only resets (nothing here writes answers or memories; the interview state is untouched), and a
  member asking for anyone, themselves included, gets 403.

Storage: brain_settings row `onboarding:<user_id>` = {"version", "status",
"updated_at"}, the same pattern as welcome.py (`welcome:<user_id>`). A
database error on read answers status `new`.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

VERSION = 1
STATUSES = ("new", "dismissed", "done", "running", "paused")
STATE_TTL_DAYS = 14                      # an interview not touched for this long is gone (summary included)
STATE_MAX_BYTES = 64 * 1024
STATE_KINDS = ("interview",)
INTERVIEW_PHASES = ("idle", "asking", "reading_back", "paused", "done")
INTERVIEW_MAX_INT = 100
STEPS = ("intro", "memories", "connect")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class InterviewIn(BaseModel):
    """The interview's summary (SPEC §233): where it stands, nothing the person said. The answers and the
    pending facts stay in brain-assist's own store until they are confirmed and written as memories."""
    phase: str = Field(pattern=r"^(idle|asking|reading_back|paused|done)$")
    asked: int = Field(ge=0, le=INTERVIEW_MAX_INT)
    total: int = Field(ge=0, le=INTERVIEW_MAX_INT)
    block: int = Field(default=0, ge=0, le=INTERVIEW_MAX_INT)


class FlowIn(BaseModel):
    status: str = Field(pattern=r"^(running|done|dismissed)$")
    step: Optional[str] = Field(default=None, pattern=r"^(intro|memories|connect)$")


class OnboardingIn(BaseModel):
    status: Optional[str] = Field(default=None, pattern=r"^(new|dismissed|done|running|paused)$")
    interview: Optional[InterviewIn] = None
    flow: Optional[FlowIn] = None


def _doc(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def _expired(doc: Dict[str, Any], now: Optional[datetime] = None) -> bool:
    """A running or paused interview nobody touched for STATE_TTL_DAYS: brain-assist drops its working
    state at the same age, so the summary must not keep claiming it."""
    iv = doc.get("interview")
    if not isinstance(iv, dict) or iv.get("phase") in ("done", "idle") or doc.get("status") not in ("running", "paused"):
        return False
    try:
        at = datetime.fromisoformat(str(doc.get("updated_at")))
    except ValueError:
        return False
    return ((now or datetime.now(timezone.utc)) - at).days >= STATE_TTL_DAYS


def shape(doc: Dict[str, Any], has_memory: Optional[bool]) -> Dict[str, Any]:
    if _expired(doc):
        doc = {k: v for k, v in doc.items() if k != "interview"}
        doc["status"] = "new"
    status = doc.get("status") if doc.get("status") in STATUSES else "new"
    out = {"version": VERSION, "status": status, "updated_at": doc.get("updated_at") or None,
           "known": has_memory is not None, "first_run": has_memory is False}
    fl = doc.get("flow") if isinstance(doc.get("flow"), dict) else {}
    fstatus = fl.get("status") if fl.get("status") in ("running", "done", "dismissed") else "new"
    out["flow"] = {"status": fstatus}
    if fstatus == "running" and fl.get("step") in STEPS:
        out["flow"]["step"] = fl["step"]
    iv = doc.get("interview")
    if isinstance(iv, dict) and iv.get("phase") in INTERVIEW_PHASES:
        out["interview"] = {"phase": iv["phase"], "asked": _small(iv.get("asked")),
                            "total": _small(iv.get("total")), "block": _small(iv.get("block"))}
    return out


def _small(v: Any) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= INTERVIEW_MAX_INT else 0


class StateIn(BaseModel):
    """What brain-assist keeps between two turns of the interview (SPEC §233) and the summary of it."""
    state: Dict[str, Any]
    status: str = Field(pattern=r"^(running|paused|done)$")
    interview: InterviewIn


_UID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")


def make_router(*, get_pg_conn: Callable, any_actor, require_service: Optional[Callable] = None,
                admin_only: Optional[Callable] = None) -> APIRouter:
    router = APIRouter()

    def read(key: str, user_id: str):
        """(stored doc, whether the person has any live memory, or None when unreadable)."""
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("SELECT value FROM brain_settings WHERE key=%s", (key,))
                row = cur.fetchone()
                doc = _doc(row[0]) if row else {}
                has: Optional[bool]
                try:
                    cur.execute(
                        "SELECT EXISTS(SELECT 1 FROM mem0_memories "
                        "WHERE payload->>'user_id' = %s AND COALESCE(payload->>'type', 'memory') = 'memory' "
                        "AND NOT COALESCE(payload->'tags' ?| array['superseded'], false))", (user_id,))
                    got = cur.fetchone()
                    has = bool(got[0]) if got else None
                except Exception:  # noqa: BLE001 — «has memories» is a hint, the status is not
                    has = None
        finally:
            conn.close()
        return doc, has

    def write(key: str, status: Optional[str], interview: Optional[Dict[str, Any]] = None,
              raw_value: Optional[Dict[str, Any]] = None, flow: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """MERGES into the row: a dismissal must not erase a paused interview, nor the other way round.
        `raw_value` REPLACES the row (the working state of an interview is one document)."""
        if raw_value is not None:
            conn = get_pg_conn()
            try:
                with conn, conn.cursor() as cur:
                    cur.execute("INSERT INTO brain_settings(key,value) VALUES(%s,%s) "
                                "ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()",
                                (key, json.dumps(raw_value)))
                conn.commit()
            finally:
                conn.close()
            return raw_value
        patch: Dict[str, Any] = {"version": VERSION, "updated_at": _now()}
        if status:
            patch["status"] = status
        if interview is not None:
            patch["interview"] = interview
        if flow is not None:
            patch["flow"] = flow
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("INSERT INTO brain_settings(key,value) VALUES(%s,%s) "
                            "ON CONFLICT(key) DO UPDATE SET value=COALESCE(brain_settings.value,'{}'::jsonb) || EXCLUDED.value, "
                            "updated_at=now()",
                            (key, json.dumps(patch)))
                cur.execute("SELECT value FROM brain_settings WHERE key=%s", (key,))
                row = cur.fetchone()
                doc = _doc(row[0]) if row else patch
            conn.commit()
        finally:
            conn.close()
        return doc

    @router.get("/v1/me/onboarding")
    def get_onboarding(act=Depends(any_actor)):
        try:
            doc, has = read(f"onboarding:{act.user_id}", act.user_id)
            return shape(doc, has)
        except Exception as e:  # noqa: BLE001 — DB hiccup: say nothing, claim nothing
            print(f"onboarding read skipped: {type(e).__name__}")
            return shape({}, None)

    @router.put("/v1/me/onboarding")
    def put_onboarding(req: OnboardingIn, act=Depends(any_actor)):
        if getattr(act, "impersonator", ""):
            # «Configure as»: the administrator never answers for the person
            raise HTTPException(403, "not while acting as another person")
        if req.status is None and req.interview is None and req.flow is None:
            raise HTTPException(422, "status, flow or interview required")
        iv = req.interview.model_dump() if req.interview else None
        fl = {"status": req.flow.status, **({"step": req.flow.step} if req.flow.step else {})} if req.flow else None
        doc = write(f"onboarding:{act.user_id}", req.status, iv, flow=fl)
        return shape(doc, None)

    if admin_only is not None:
        @router.post("/v1/users/{user_id}/onboarding/reset")
        def reset_onboarding(user_id: str, act=Depends(admin_only)):
            """Admin: the person sees the first-run flow again. Only resets; never fills anything in."""
            uid = (user_id or "").strip().lower()
            if not _UID.match(uid):
                raise HTTPException(422, "user_id required")
            conn = get_pg_conn()
            try:
                with conn, conn.cursor() as cur:
                    cur.execute("SELECT 1 FROM brain_users WHERE user_id=%s", (uid,))
                    if not cur.fetchone():
                        raise HTTPException(404, "unknown person")
                    # only the flow goes: the interview summary and the welcome card are other writers' state
                    cur.execute("UPDATE brain_settings SET value = COALESCE(value, '{}'::jsonb) - 'flow', updated_at=now() "
                                "WHERE key=%s", (f"onboarding:{uid}",))
                conn.commit()
            finally:
                conn.close()
            return {"user_id": uid, "flow": {"status": "new"}}

    if require_service is None:
        return router

    def _uid(user_id: str) -> str:
        u = (user_id or "").strip().lower()
        if not _UID.match(u):
            raise HTTPException(422, "user_id required")
        return u

    def _kind(kind: str) -> str:
        if kind not in STATE_KINDS:
            raise HTTPException(404, "unknown kind")
        return kind

    @router.get("/v1/internal/onboarding/{kind}")
    def get_state(kind: str, user_id: str = "", act=Depends(require_service)):
        """The working state of `kind` for a person (brain-assist only: a person's own token is refused, so
        nobody can plant a pending fact that skipped the validator)."""
        key = f"onboarding-{_kind(kind)}:{_uid(user_id)}"
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("SELECT value FROM brain_settings WHERE key=%s", (key,))
                row = cur.fetchone()
        finally:
            conn.close()
        return {"state": _doc(row[0]) if row else None}

    @router.put("/v1/internal/onboarding/{kind}")
    def put_state(kind: str, req: StateIn, user_id: str = "", act=Depends(require_service)):
        uid, kind = _uid(user_id), _kind(kind)
        raw = json.dumps(req.state)
        if len(raw.encode()) > STATE_MAX_BYTES:
            raise HTTPException(422, "state too large")
        write(f"onboarding-{kind}:{uid}", None, None, raw_value=req.state)
        doc = write(f"onboarding:{uid}", req.status, req.interview.model_dump())
        return shape(doc, None)

    @router.delete("/v1/internal/onboarding/{kind}")
    def delete_state(kind: str, user_id: str = "", act=Depends(require_service)):
        """Reset: the state is deleted and the summary goes back to «new / idle»."""
        uid, kind = _uid(user_id), _kind(kind)
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("DELETE FROM brain_settings WHERE key=%s", (f"onboarding-{kind}:{uid}",))
            conn.commit()
        finally:
            conn.close()
        doc = write(f"onboarding:{uid}", "new", {"phase": "idle", "asked": 0, "total": 0, "block": 0})
        return shape(doc, None)

    return router

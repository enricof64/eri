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

Storage: brain_settings row `onboarding:<user_id>` = {"version", "status",
"updated_at"}, the same pattern as welcome.py (`welcome:<user_id>`). A
database error on read answers status `new`.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

VERSION = 1
STATUSES = ("new", "dismissed", "done")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class OnboardingIn(BaseModel):
    status: str = Field(pattern=r"^(new|dismissed|done)$")


def _doc(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def shape(doc: Dict[str, Any], has_memory: Optional[bool]) -> Dict[str, Any]:
    status = doc.get("status") if doc.get("status") in STATUSES else "new"
    return {"version": VERSION, "status": status, "updated_at": doc.get("updated_at") or None,
            "known": has_memory is not None, "first_run": has_memory is False}


def make_router(*, get_pg_conn: Callable, any_actor) -> APIRouter:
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

    def write(key: str, status: str) -> Dict[str, Any]:
        doc = {"version": VERSION, "status": status, "updated_at": _now()}
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("INSERT INTO brain_settings(key,value) VALUES(%s,%s) "
                            "ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()",
                            (key, json.dumps(doc)))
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
        doc = write(f"onboarding:{act.user_id}", req.status)
        return shape(doc, None)

    return router

# SPDX-License-Identifier: AGPL-3.0-only
"""First-run welcome of the dashboard (#381): has this person dismissed it?

Routes (any signed-in caller, always about the caller):
  GET /v1/me/welcome   {"dismissed": bool, "dismissed_at": iso | null}
  PUT /v1/me/welcome   body {"dismissed": bool} -> the same shape

Storage: brain_settings row `welcome:<user_id>` = {"dismissed_at": iso}.
Undismissing deletes the row. A database error on read answers
{"dismissed": false, "dismissed_at": null}: showing the welcome once too
often is harmless, hiding it from a new person is not.

Kept out of server.py like instance_settings.py: server.py mounts make_router().
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class WelcomeIn(BaseModel):
    dismissed: bool


def _shape(dismissed_at: Optional[str]) -> Dict[str, Any]:
    return {"dismissed": bool(dismissed_at), "dismissed_at": dismissed_at or None}


def make_router(*, get_pg_conn: Callable, any_actor) -> APIRouter:
    router = APIRouter()

    def read_dismissed_at(key: str) -> Optional[str]:
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("SELECT value FROM brain_settings WHERE key=%s", (key,))
                row = cur.fetchone()
        finally:
            conn.close()
        doc = (row[0] if row else None) or {}
        if isinstance(doc, str):
            try:
                doc = json.loads(doc)
            except ValueError:
                doc = {}
        if not isinstance(doc, dict):
            return None
        return doc.get("dismissed_at") or None

    def write_dismissed(key: str, stamp: str) -> None:
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("INSERT INTO brain_settings(key,value) VALUES(%s,%s) "
                            "ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()",
                            (key, json.dumps({"dismissed_at": stamp})))
            conn.commit()
        finally:
            conn.close()

    def forget(key: str) -> None:
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("DELETE FROM brain_settings WHERE key=%s", (key,))
            conn.commit()
        finally:
            conn.close()

    @router.get("/v1/me/welcome")
    def get_welcome(act=Depends(any_actor)):
        try:
            return _shape(read_dismissed_at(f"welcome:{act.user_id}"))
        except Exception as e:  # noqa: BLE001 — DB hiccup: show the welcome again
            print(f"welcome read skipped: {type(e).__name__}")
            return _shape(None)

    @router.put("/v1/me/welcome")
    def put_welcome(req: WelcomeIn, act=Depends(any_actor)):
        key = f"welcome:{act.user_id}"
        if not req.dismissed:
            forget(key)
            return _shape(None)
        # Keep the first dismissal time; a second dismiss changes nothing.
        stamp = read_dismissed_at(key) or _now()
        write_dismissed(key, stamp)
        return _shape(stamp)

    return router

# SPDX-License-Identifier: AGPL-3.0-only
"""Audit trail of administrative actions (brain_admin_audit)."""

import json
import time
import traceback
from typing import Any, Dict, List, Tuple
from .store import get_pg_conn
from .identity import _lc

# ── Log of actions done ON BEHALF OF another user ──────────────────────────
# An administrator can open another person's configuration (their linked
# modules, the profile, the visibilities) to help them. Every read and
# every change made on a user other than oneself ends up here, and the person
# concerned sees it (GET /v1/users/<u>/audit), like the administrator
# (GET /v1/admin/audit). Never values: only WHICH keys, never the secrets.
_audit_ready = False
_AUDIT_VIEW_TTL_S = 600.0
_audit_views: Dict[Tuple[str, str, str], float] = {}

def _ensure_audit_table():
    global _audit_ready
    if _audit_ready:
        return
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS brain_admin_audit (
                    id      BIGSERIAL PRIMARY KEY,
                    at      TIMESTAMPTZ NOT NULL DEFAULT now(),
                    actor   TEXT NOT NULL,
                    via     TEXT NOT NULL DEFAULT '',
                    target  TEXT NOT NULL,
                    action  TEXT NOT NULL,
                    detail  JSONB NOT NULL DEFAULT '{}');
                CREATE INDEX IF NOT EXISTS brain_admin_audit_target_at
                    ON brain_admin_audit(target, at DESC);""")
        conn.commit()
    finally:
        conn.close()
    _audit_ready = True

def _audit(act, target: str, action: str, **detail) -> None:
    """Record `action` by `act` on `target`'s configuration, only when the
    actor is somebody else. Never fails the request (the change is already
    made); never stores values — callers pass key NAMES."""
    target = _lc(target)
    # Under «configura come» the actor IS the person: the one who acts is the
    # administrator, and that is who the log (and the person) must see.
    who = _lc(getattr(act, "impersonator", "")) or _lc(getattr(act, "user_id", ""))
    if not target or target == who:
        return
    try:
        _ensure_audit_table()
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("INSERT INTO brain_admin_audit(actor,via,target,action,detail) "
                            "VALUES(%s,%s,%s,%s,%s)",
                            (who or "?", act.via or "", target, action,
                             json.dumps(detail, default=str)))
            conn.commit()
        finally:
            conn.close()
    except Exception:
        print("admin audit: write failed\n" + traceback.format_exc())

def _audit_raw(actor: str, target: str, action: str, detail: Dict[str, Any]) -> None:
    """Row written on behalf of a session (actor = the administrator)."""
    try:
        _ensure_audit_table()
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("INSERT INTO brain_admin_audit(actor,via,target,action,detail) "
                            "VALUES(%s,%s,%s,%s,%s)",
                            (_lc(actor) or "?", "impersonation", _lc(target), action,
                             json.dumps(detail, default=str)))
            conn.commit()
        finally:
            conn.close()
    except Exception:
        print("admin audit: write failed\n" + traceback.format_exc())

def _audit_view(act, target: str, what: str) -> None:
    """A read of someone else's configuration, at most once per 10 minutes per
    (actor, target, what): enough to know it happened, not a log flood."""
    key = (_lc(getattr(act, "impersonator", "")) or _lc(act.user_id), _lc(target), what)
    if key[0] == key[1]:
        return
    now = time.time()
    if _audit_views.get(key, 0) > now:
        return
    _audit_views[key] = now + _AUDIT_VIEW_TTL_S
    _audit(act, target, "view", what=what)

def _audit_rows(where: str, args: tuple, limit: int) -> List[Dict[str, Any]]:
    _ensure_audit_table()
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, at, actor, via, target, action, detail FROM brain_admin_audit "
                        f"{where} ORDER BY at DESC, id DESC LIMIT %s", (*args, limit))
            rows = cur.fetchall()
    finally:
        conn.close()
    return [{"id": r[0], "at": r[1].isoformat() if hasattr(r[1], "isoformat") else r[1],
             "actor": r[2], "via": r[3], "target": r[4], "action": r[5], "detail": r[6] or {}}
            for r in rows]

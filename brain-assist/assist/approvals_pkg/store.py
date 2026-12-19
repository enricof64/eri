# SPDX-License-Identifier: MPL-2.0
"""The approvals store: sqlite schema and access, row ownership (`mine`, spaces) and the public row shape."""
from __future__ import annotations

import json
import os
import sqlite3
import time
from dataclasses import replace
from typing import Any, Dict, List, Optional, Tuple

from brain_core import sqlite_migrate as _sqlite_migrate
from ..lazy_facade import lazy_module

_ap = lazy_module("assist.approvals")  # facade, read at call time: tests patch seams there (see lazy_facade.py)
from ..auth import Principal


# ── store ───────────────────────────────────────────────────────────────────

_SCHEMA = """CREATE TABLE IF NOT EXISTS approvals (
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, token_name TEXT, requester TEXT NOT NULL,
  channel TEXT NOT NULL, session_id TEXT, verb TEXT NOT NULL, arg TEXT NOT NULL,
  nonce TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL, status TEXT NOT NULL,
  decided_at REAL, decided_by TEXT, bad_nonce INTEGER NOT NULL DEFAULT 0,
  finished REAL, rc INTEGER, result TEXT, notification_id TEXT)"""


# One row per item of a batch decision (counts-only: no argument, no result text).
_AUDIT_SCHEMA = """CREATE TABLE IF NOT EXISTS approval_audit (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, batch_id TEXT NOT NULL, group_id TEXT,
  approval_id TEXT NOT NULL, person TEXT NOT NULL, token_name TEXT, decision TEXT NOT NULL,
  result TEXT NOT NULL, code TEXT, kind TEXT, class TEXT)"""


def _store() -> str:
    return os.getenv("OPS_APPROVALS_STORE", "/data/ops_approvals.sqlite")


_MIGRATIONS = [
    _sqlite_migrate.Migration(1, "base", sql=_SCHEMA + ";\n" + _AUDIT_SCHEMA),
    # Approvals of other kinds (MCP write tools, SPEC §19): `kind`, the human-readable `label` and the JSON
    # `payload` the executor needs. Routing and in-chat display (2026-10-08): the app it belongs to, where it
    # was asked (conversation), who asked (agent), the parameters to show, the push texts (sent later if the
    # in-chat viewer leaves), and whether it was shown in the chat (`inline`) / pushed (`pushed`).
    _sqlite_migrate.Migration(2, "routing_columns", fn=lambda c: [
        _sqlite_migrate.add_column(c, "approvals", col, ddl) for col, ddl in (
            ("kind", "TEXT NOT NULL DEFAULT 'ops'"), ("label", "TEXT"), ("payload", "TEXT"),
            ("app", "TEXT"), ("conversation_id", "TEXT"), ("agent", "TEXT"),
            ("params", "TEXT"), ("title", "TEXT"), ("body", "TEXT"), ("summary", "TEXT"),
            ("inline", "INTEGER NOT NULL DEFAULT 0"), ("pushed", "INTEGER NOT NULL DEFAULT 0"))]),
    # 2026-10-10: the outcome was dispatched (cards, conversation, auto-resume) — at most once. Rows older
    # than the column count as dispatched (DEFAULT 1); new rows are inserted with 0.
    _sqlite_migrate.Migration(3, "settled", fn=lambda c: _sqlite_migrate.add_column(
        c, "approvals", "settled", "INTEGER NOT NULL DEFAULT 1")),
    # SPEC §54.5: the WORK space of a request (NULL = personal) and the member who asked (its `owner` is the
    # work scope)
    _sqlite_migrate.Migration(4, "space", fn=lambda c: [
        _sqlite_migrate.add_column(c, "approvals", col, "TEXT") for col in ("space_id", "requested_by")]),
    # batch approvals: the group a request belongs to (NULL = never grouped), the key it was grouped under,
    # its risk flag, the short fingerprint of the frozen action, and the client's batch decision id
    _sqlite_migrate.Migration(5, "batch", fn=lambda c: [
        _sqlite_migrate.add_column(c, "approvals", col, "TEXT")
        for col in ("group_id", "batch_key", "risk", "fp", "batch_id")]),
]
_EXPECT = {"approvals": ("id", "owner", "status", "notification_id", "kind", "label", "payload", "app",
                         "conversation_id", "agent", "params", "title", "body", "summary", "inline", "pushed",
                         "settled", "space_id", "requested_by", "group_id", "batch_key", "risk", "fp", "batch_id"),
           "approval_audit": ("seq", "ts", "batch_id", "approval_id", "person", "decision", "result")}


def _db() -> sqlite3.Connection:
    path = _store()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    c = sqlite3.connect(path, timeout=5)
    c.row_factory = sqlite3.Row
    _sqlite_migrate.migrate(c, _MIGRATIONS, expect=_EXPECT)
    return c


def _rows(sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    with _ap._db() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def _write(sql: str, args: tuple = ()) -> int:
    with _ap._db() as c:
        return c.execute(sql, args).rowcount


def get(aid: str) -> Optional[Dict[str, Any]]:
    if not _ap.ID_RX.match(aid or ""):
        return None
    r = _ap._rows("SELECT * FROM approvals WHERE id=?", (aid,))
    return r[0] if r else None


def expire_old(now: Optional[float] = None) -> int:
    return _ap._write("UPDATE approvals SET status='expired' WHERE status='pending' AND expires<?",
                  (now if now is not None else time.time(),))


def _text(r: Dict[str, Any]) -> str:
    return r.get("label") or _ap.describe(r["verb"], r["arg"])


# ── spaces (SPEC §54.5) ─────────────────────────────────────────────────────

def _as_person(p: Optional[Principal]) -> Optional[Principal]:
    """The person behind a work-space principal, for the per-token checks
    (approver devices are registered by the person, not by the work scope)."""
    if p is None or getattr(p, "space", None) is None:
        return p
    from .. import spaces
    who = spaces.person(p)
    return replace(p, user_id=who, scopes=(who,), declared_scope=who, writable=None, speaker="",
                   space=None)


def target(row: Dict[str, Any]) -> str:
    """Whose phone a request (and its outcome) goes to: the owner, or the
    member who asked in a work space."""
    return (row.get("requested_by") or row["owner"]) if row.get("space_id") else row["owner"]


def _sp_kw(row: Dict[str, Any]) -> Dict[str, Any]:
    """`notify(..., **_sp_kw(row))`: the space of a work request (nothing for a
    personal one, so the call is exactly as before)."""
    return {"space": {"id": row["space_id"]}} if row.get("space_id") else {}


def mine(row: Optional[Dict[str, Any]], p: Optional[Principal]) -> bool:
    """`p` asked for this request. A work request belongs to the member who
    asked — from that space, or from their personal profile (the phone that
    gets the push) — never to the other members of the space."""
    if row is None or p is None:
        return False
    from .. import spaces
    if row.get("space_id"):
        sid = spaces.space_id(p)
        return sid in (None, row["space_id"]) and spaces.person(p) == row.get("requested_by")
    return p.user_id == row.get("owner") and spaces.space_id(p) is None


def _mine_sql(p: Principal, all_spaces: bool = False) -> Tuple[str, tuple]:
    from .. import spaces
    sid = spaces.space_id(p)
    if sid is not None:
        return "owner=? AND space_id=? AND requested_by=?", (p.user_id, sid, spaces.person(p))
    if all_spaces:
        return ("((owner=? AND space_id IS NULL) OR (space_id IS NOT NULL AND requested_by=?))",
                (p.user_id, p.user_id))
    return "owner=? AND space_id IS NULL", (p.user_id,)


def public(r: Dict[str, Any], with_nonce: bool = False) -> Dict[str, Any]:
    now = time.time()
    d = {"id": r["id"], "kind": r.get("kind") or "ops", "verb": r["verb"], "arg": r["arg"],
         "text": _text(r),
         "requester": r["requester"], "channel": r["channel"], "status": r["status"],
         "created": r["created"], "expires": r["expires"],
         "expires_in": max(0, int(r["expires"] - now)) if r["status"] == "pending" else 0,
         "decided_at": r.get("decided_at"), "finished": r.get("finished"),
         "rc": r.get("rc"), "result": r.get("result")}
    if r.get("result"):
        # human outcome; the raw `result` stays for «Dettagli tecnici»
        d["summary"] = r.get("summary") or _ap.summarize(r.get("result"))
        if r["status"] in ("executed", "failed"):
            # compact outcome row (SPEC «batch approvals»): status, one sentence, readable fields
            from .. import approval_batch
            d["display"] = approval_batch.display_of(r.get("result"), r["status"] == "executed", d["summary"])
    if r.get("group_id"):
        d["group_id"] = r["group_id"]
        d["risk"] = r.get("risk") or "normal"
    if str(r.get("decided_by") or "").startswith("policy:"):
        d["auto_rule"] = str(r["decided_by"])[7:]      # SPEC §225: approved by the policy, not by a person
    if with_nonce and r["status"] == "pending":
        d["nonce"] = r["nonce"]
        if r.get("fp"):
            d["fingerprint"] = r["fp"]
    return d


def _fp(kind: str, verb: str, arg: str, payload: Optional[str], label: Optional[str]) -> str:
    from .. import approval_batch
    return approval_batch.fingerprint(kind, verb, arg, payload, label or "")


def _payload_dict(payload: Optional[str]) -> Dict[str, Any]:
    try:
        d = json.loads(payload or "{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def _meta(r: Dict[str, Any]) -> Dict[str, Any]:
    try:
        d = json.loads(r.get("params") or "{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}

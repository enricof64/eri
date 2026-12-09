# SPDX-License-Identifier: AGPL-3.0-only
"""Crews store (SPEC §854.2): its own SQLite file, opened lazily and only when `CREWS` is on."""
from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from typing import Any, Dict, List, Optional

from ..history import migrations as _runner

MIGRATIONS: List[_runner.Migration] = [
    (1, "crews", """
CREATE TABLE crews (
  id TEXT PRIMARY KEY,
  owner TEXT NOT NULL,
  space_id TEXT,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  project_id TEXT,
  lead TEXT NOT NULL,
  slots TEXT NOT NULL,
  flow TEXT NOT NULL,
  max_parallel INTEGER NOT NULL DEFAULT 2,
  archived INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE INDEX ix_crews_owner ON crews(owner, space_id, archived, updated_at DESC);
"""),
    (2, "crews_autonomy", """
ALTER TABLE crews ADD COLUMN autonomy TEXT NOT NULL DEFAULT 'classic';
ALTER TABLE crews ADD COLUMN auto_confirmed TEXT;
"""),
    (3, "crews_notify", """
ALTER TABLE crews ADD COLUMN notify TEXT NOT NULL DEFAULT 'push';
"""),
]
_JSON = ("lead", "slots", "flow")


def path() -> str:
    return os.getenv("CREWS_STORE", "/data/crews.sqlite")


def _conn() -> sqlite3.Connection:
    p = path()
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    c = sqlite3.connect(p, timeout=5)
    c.row_factory = sqlite3.Row
    _runner.migrate(c, MIGRATIONS)
    return c


def _row(r: sqlite3.Row) -> Dict[str, Any]:
    d = dict(r)
    for k in _JSON:
        d[k] = json.loads(d[k])
    d["archived"] = bool(d["archived"])
    d["auto_confirmed"] = json.loads(d["auto_confirmed"]) if d.get("auto_confirmed") else None
    return d


def create(owner: str, space_id: Optional[str], f: Dict[str, Any]) -> Dict[str, Any]:
    cid, now = "cr_" + uuid.uuid4().hex[:12], time.time()
    c = _conn()
    try:
        with c:
            c.execute("INSERT INTO crews (id,owner,space_id,name,description,project_id,lead,slots,flow,max_parallel,"
                      "autonomy,notify,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (cid, owner, space_id, f["name"], f["description"], f["project_id"],
                       json.dumps(f["lead"]), json.dumps(f["slots"]), json.dumps(f["flow"]), f["max_parallel"],
                       f["autonomy"], f["notify"], now, now))
    finally:
        c.close()
    return get(owner, space_id, cid) or {}


def get(owner: str, space_id: Optional[str], cid: str) -> Optional[Dict[str, Any]]:
    """Only the owner's, in the same space (None for a stranger: the route answers 404)."""
    c = _conn()
    try:
        r = c.execute("SELECT * FROM crews WHERE id=? AND owner=? AND space_id IS ?", (cid, owner, space_id)).fetchone()
    finally:
        c.close()
    return _row(r) if r else None


def list_for(owner: str, space_id: Optional[str], project_id: Optional[str] = None) -> List[Dict[str, Any]]:
    c = _conn()
    try:
        rows = c.execute("SELECT * FROM crews WHERE owner=? AND space_id IS ? AND archived=0 "
                         "AND (? IS NULL OR project_id=?) ORDER BY updated_at DESC",
                         (owner, space_id, project_id, project_id)).fetchall()
    finally:
        c.close()
    return [_row(r) for r in rows]


def update(owner: str, space_id: Optional[str], cid: str, f: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    c = _conn()
    try:
        with c:
            n = c.execute("UPDATE crews SET name=?,description=?,project_id=?,lead=?,slots=?,flow=?,max_parallel=?,autonomy=?,notify=?,"
                          "updated_at=? WHERE id=? AND owner=? AND space_id IS ? AND archived=0",
                          (f["name"], f["description"], f["project_id"], json.dumps(f["lead"]), json.dumps(f["slots"]),
                           json.dumps(f["flow"]), f["max_parallel"], f["autonomy"], f["notify"], time.time(), cid, owner, space_id)).rowcount
    finally:
        c.close()
    return get(owner, space_id, cid) if n else None


def archive(owner: str, space_id: Optional[str], cid: str) -> bool:
    c = _conn()
    try:
        with c:
            return c.execute("UPDATE crews SET archived=1, updated_at=? WHERE id=? AND owner=? AND space_id IS ?",
                             (time.time(), cid, owner, space_id)).rowcount > 0
    finally:
        c.close()


def confirm(owner: str, space_id: Optional[str], cid: str, who: str, fp: str) -> bool:
    """Record the one-time full_auto confirmation of a crew: who, when, and the fingerprint it covers."""
    c = _conn()
    try:
        with c:
            return c.execute("UPDATE crews SET auto_confirmed=? WHERE id=? AND owner=? AND space_id IS ? AND archived=0",
                             (json.dumps({"by": who, "at": time.time(), "fp": fp}), cid, owner, space_id)).rowcount > 0
    finally:
        c.close()

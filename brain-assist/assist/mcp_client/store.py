"""SQLite store of the connected MCP servers (`MCP_STORE`, default
`/data/mcp.sqlite`). One row per server, with the last discovered tool list
(already sanitised) so that tools are available right after a restart without
contacting every server first."""
from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from typing import Any, Dict, List, Optional

JSON_COLS = ("tool_allow", "tool_deny", "tool_settings", "tools_cache", "server_info")

_SCHEMA = """CREATE TABLE IF NOT EXISTS mcp_servers (
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, slug TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
  url TEXT NOT NULL, transport TEXT NOT NULL DEFAULT 'auto', detected_transport TEXT,
  auth_header TEXT, auth_enc TEXT, enabled INTEGER NOT NULL DEFAULT 1,
  offer_to_eri INTEGER NOT NULL DEFAULT 1, tool_allow TEXT NOT NULL DEFAULT '[]',
  tool_deny TEXT NOT NULL DEFAULT '[]', tool_settings TEXT NOT NULL DEFAULT '{}',
  timeout_s REAL NOT NULL DEFAULT 15, tools_cache TEXT NOT NULL DEFAULT '[]',
  tools_fetched_at REAL, server_info TEXT NOT NULL DEFAULT '{}', last_error TEXT,
  last_ok_at REAL, created_by TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL,
  kind TEXT NOT NULL DEFAULT 'mcp', spec_url TEXT)"""
# Columns added after the first release (SPEC §19.7): added in place on open.
_ADDED = (("kind", "TEXT NOT NULL DEFAULT 'mcp'"), ("spec_url", "TEXT"),
          # the template it was added from (Agent Studio «Tool sources», §19.8)
          ("template", "TEXT"),
          # SPEC §54.5: the WORK space that owns it (NULL = personal); its
          # `owner` is then the work scope. The slug stays unique install-wide
          # (it names the tools: `mcp__<slug>__…`).
          ("space_id", "TEXT"))
_MIGRATED: set = set()
KINDS = ("mcp", "openapi")


def path() -> str:
    return os.getenv("MCP_STORE", "/data/mcp.sqlite")


def _db() -> sqlite3.Connection:
    p = path()
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    c = sqlite3.connect(p, timeout=5)
    c.row_factory = sqlite3.Row
    c.execute(_SCHEMA)
    if p not in _MIGRATED:
        have = {r[1] for r in c.execute("PRAGMA table_info(mcp_servers)").fetchall()}
        for col, decl in _ADDED:
            if col not in have:
                c.execute(f"ALTER TABLE mcp_servers ADD COLUMN {col} {decl}")
        c.commit()
        _MIGRATED.add(p)
    return c


def _decode(r: sqlite3.Row) -> Dict[str, Any]:
    d = dict(r)
    for k in JSON_COLS:
        try:
            d[k] = json.loads(d.get(k) or ("{}" if k in ("tool_settings", "server_info") else "[]"))
        except ValueError:
            d[k] = {} if k in ("tool_settings", "server_info") else []
    d["enabled"] = bool(d.get("enabled"))
    d["offer_to_eri"] = bool(d.get("offer_to_eri"))
    d["kind"] = d.get("kind") if d.get("kind") in KINDS else "mcp"
    return d


def _enc(fields: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(fields)
    for k in JSON_COLS:
        if k in out and not isinstance(out[k], str):
            out[k] = json.dumps(out[k], ensure_ascii=False)
    for k in ("enabled", "offer_to_eri"):
        if k in out:
            out[k] = 1 if out[k] else 0
    return out


def rows(sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    c = _db()
    try:
        with c:
            return [_decode(r) for r in c.execute(sql, args).fetchall()]
    finally:
        c.close()


def get(sid: str) -> Optional[Dict[str, Any]]:
    r = rows("SELECT * FROM mcp_servers WHERE id=?", (sid,))
    return r[0] if r else None


def by_slug(slug: str) -> Optional[Dict[str, Any]]:
    r = rows("SELECT * FROM mcp_servers WHERE slug=?", (slug,))
    return r[0] if r else None


def for_owners(owners: List[str], space_id: Any = "*") -> List[Dict[str, Any]]:
    """Servers of `owners`; `space_id` None = only personal ones, a work space
    id = only that space's, "*" = no filter (SPEC §54.5)."""
    if not owners:
        return []
    q = ",".join("?" * len(owners))
    if space_id is None:
        return rows(f"SELECT * FROM mcp_servers WHERE owner IN ({q}) AND space_id IS NULL ORDER BY slug",
                    tuple(owners))
    if space_id != "*":
        return rows(f"SELECT * FROM mcp_servers WHERE owner IN ({q}) AND (space_id=? OR space_id IS NULL) "
                    "ORDER BY slug", (*owners, space_id))
    return rows(f"SELECT * FROM mcp_servers WHERE owner IN ({q}) ORDER BY slug", tuple(owners))


def all_enabled() -> List[Dict[str, Any]]:
    return rows("SELECT * FROM mcp_servers WHERE enabled=1 ORDER BY slug")


def count(owner: str) -> int:
    c = _db()
    try:
        return int(c.execute("SELECT COUNT(*) FROM mcp_servers WHERE owner=?", (owner,)).fetchone()[0])
    finally:
        c.close()


def insert(fields: Dict[str, Any]) -> Dict[str, Any]:
    now = time.time()
    f = _enc({**fields, "id": uuid.uuid4().hex[:16], "created_at": now, "updated_at": now})
    cols = ",".join(f)
    c = _db()
    try:
        with c:
            c.execute(f"INSERT INTO mcp_servers ({cols}) VALUES ({','.join('?' * len(f))})",
                      tuple(f.values()))
    finally:
        c.close()
    return get(f["id"])  # type: ignore[return-value]


def update(sid: str, fields: Dict[str, Any], touch: bool = True) -> None:
    if not fields:
        return
    f = _enc(fields)
    if touch:
        f["updated_at"] = time.time()
    c = _db()
    try:
        with c:
            c.execute(f"UPDATE mcp_servers SET {', '.join(f'{k}=?' for k in f)} WHERE id=?",
                      (*f.values(), sid))
    finally:
        c.close()


def delete(sid: str) -> bool:
    c = _db()
    try:
        with c:
            return c.execute("DELETE FROM mcp_servers WHERE id=?", (sid,)).rowcount == 1
    finally:
        c.close()


def backfill_templates() -> List[tuple]:
    """Startup, idempotent, additive: fills the NULL `template` of the
    servers of ERI's own agents (fixed slug + kind, `templates.of_server`).
    Returns the (slug, template) written."""
    from . import templates
    done = []
    for s in rows("SELECT * FROM mcp_servers WHERE template IS NULL"):
        tid = templates.of_server(s)
        if tid:
            rows("UPDATE mcp_servers SET template=? WHERE id=? AND template IS NULL", (tid, s["id"]))
            done.append((s["slug"], tid))
    return done

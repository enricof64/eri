"""Agents store (SPEC §17): SQLite, its own file and its own migration list.

A separate database file (`AGENTS_STORE`, default `/data/agents.sqlite`) keeps
the agents' migrations independent of the conversation history's: the two
lists evolve on their own and never compete for a version number. The
conversation -> agent link lives in the conversation's `meta.agent_id`, so the
history schema does not change either.

Ownership filtering is NOT done here: `service.py` applies it.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Sequence

from ..history import migrations as _runner

JSON_FIELDS = ("tools", "knowledge", "starters", "meta")

MIGRATIONS: List[_runner.Migration] = [
    (1, "agents", """
CREATE TABLE agents (
  id TEXT PRIMARY KEY,
  owner TEXT NOT NULL,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  emoji TEXT,
  color TEXT,
  instructions TEXT NOT NULL DEFAULT '',
  model TEXT,
  tools TEXT,                       -- JSON list of names/patterns; NULL = every tool of the role
  knowledge TEXT NOT NULL DEFAULT '[]',
  starters TEXT NOT NULL DEFAULT '[]',
  visibility TEXT NOT NULL DEFAULT 'private',
  source_key TEXT,                  -- e.g. 'openwebui:<model id>': idempotent imports
  meta TEXT NOT NULL DEFAULT '{}',
  archived INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE INDEX ix_agents_owner ON agents(owner, archived, updated_at DESC);
CREATE INDEX ix_agents_visibility ON agents(visibility);
CREATE UNIQUE INDEX ux_agents_source ON agents(owner, source_key) WHERE source_key IS NOT NULL;
"""),
    # Per-person view of the agents (the chat's agent gallery): hidden from
    # the gallery, last used, last conversation. One row per (person, agent):
    # a shared or public agent is hidden/recent for each person separately.
    (2, "agent_prefs", """
CREATE TABLE agent_prefs (
  user_id TEXT NOT NULL,
  agent_id TEXT NOT NULL,
  hidden INTEGER NOT NULL DEFAULT 0,
  last_used_at REAL,
  last_conversation_id TEXT,
  PRIMARY KEY (user_id, agent_id)
);
CREATE INDEX ix_agent_prefs_agent ON agent_prefs(agent_id);
"""),
    # Agent Studio (SPEC §17.7): every saved change keeps the previous state,
    # so an edit can be undone («Versioni»). A snapshot is the agent's
    # portable preset (the same keys as the packaged presets, e.g.
    # chef-agent/agent/eri-chef.json), never its owner or id.
    (3, "agent_versions", """
CREATE TABLE agent_versions (
  agent_id TEXT NOT NULL,
  n INTEGER NOT NULL,
  snapshot TEXT NOT NULL,
  created_by TEXT,
  created_at REAL NOT NULL,
  note TEXT,
  PRIMARY KEY (agent_id, n)
);
"""),
    # Spaces, Phase 1 PR 7 (SPEC §54.5): the WORK space an agent belongs to
    # (NULL = the personal space of its owner, as before) and the member who
    # created it (in a work space its owner is the work scope). Visibility
    # `everyone` of a work agent = every member of that space, never the
    # install's gallery.
    (4, "agent_spaces", """
ALTER TABLE agents ADD COLUMN space_id TEXT;
ALTER TABLE agents ADD COLUMN created_by TEXT;
"""),
    # Hub (SPEC §42.12): where an installed hub/bundled agent came from and its base,
    # for updates that keep local edits (a later PR). Additive only.
    (5, "agent_hub", """
ALTER TABLE agents ADD COLUMN hub_ref TEXT;      -- '<owner>/<repo>/<id>@<commit>' | '<host>/<id>' | 'bundled/<id>'
ALTER TABLE agents ADD COLUMN hub_version TEXT;
ALTER TABLE agents ADD COLUMN hub_sha256 TEXT;   -- sha256 of the installed base (hub: agent.json bytes; bundled: preset JSON)
ALTER TABLE agents ADD COLUMN hub_base INTEGER;  -- agent_versions.n holding the base snapshot
"""),
]

MAX_VERSIONS = 30

UPDATABLE = ("name", "description", "emoji", "color", "instructions", "model", "tools",
             "knowledge", "starters", "visibility", "meta", "archived", "owner")


def _enc(v: Any) -> Optional[str]:
    return None if v is None else json.dumps(v, ensure_ascii=False)


def _decode(row: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
    if row is None:
        return None
    d = dict(row)
    for k in JSON_FIELDS:
        if isinstance(d.get(k), str):
            try:
                d[k] = json.loads(d[k])
            except ValueError:
                d[k] = None
    return d


class AgentStore:
    _migrated: Dict[str, bool] = {}
    _lock = threading.Lock()

    def __init__(self, path: str):
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        if not self._migrated.get(self.path):
            with self._lock:
                if not self._migrated.get(self.path):
                    c.execute("PRAGMA journal_mode=WAL")
                    _runner.migrate(c, MIGRATIONS)
                    self._migrated[self.path] = True
        return c

    def _rows(self, sql: str, args: Sequence[Any] = ()) -> List[Dict[str, Any]]:
        c = self._connect()
        try:
            with c:
                return [_decode(r) for r in c.execute(sql, tuple(args)).fetchall()]  # type: ignore[misc]
        finally:
            c.close()

    def get(self, aid: str) -> Optional[Dict[str, Any]]:
        rows = self._rows("SELECT * FROM agents WHERE id=?", (aid,))
        return rows[0] if rows else None

    def by_source(self, owner: str, source_key: str) -> Optional[Dict[str, Any]]:
        rows = self._rows("SELECT * FROM agents WHERE owner=? AND source_key=?", (owner, source_key))
        return rows[0] if rows else None

    def list(self, owners: Sequence[str], include_public: bool = True,
             archived: Optional[bool] = False, space_id: Any = "*") -> List[Dict[str, Any]]:
        """Agents of `owners`, plus (if `include_public`) every agent with
        visibility `everyone`. `space_id` (SPEC §54.5): None = only agents of
        the personal space, a work space id = only that space's, "*" = no
        filter (internal callers)."""
        owners = list(owners)
        cond = [f"owner IN ({','.join('?' * len(owners))})"] if owners else []
        if include_public:
            cond.append("visibility='everyone'")
        if not cond:
            return []
        where = "(" + " OR ".join(cond) + ")"
        args: List[Any] = list(owners)
        if space_id is None:
            where += " AND space_id IS NULL"
        elif space_id != "*":
            where += (" AND (space_id=? OR (space_id IS NULL AND owner IN "
                      f"({','.join('?' * len(owners)) or 'NULL'})))")
            args += [space_id, *owners]
        if archived is not None:
            where += " AND archived=?"
            args.append(1 if archived else 0)
        return self._rows(f"SELECT * FROM agents WHERE {where} ORDER BY name COLLATE NOCASE, id", args)

    def create(self, owner: str, fields: Dict[str, Any], source_key: Optional[str] = None,
               space_id: Optional[str] = None, created_by: Optional[str] = None) -> Dict[str, Any]:
        aid, now = uuid.uuid4().hex, time.time()
        f = {k: fields.get(k) for k in UPDATABLE if k != "owner"}
        self._rows(
            "INSERT INTO agents (id, owner, name, description, emoji, color, instructions, model, "
            "tools, knowledge, starters, visibility, source_key, meta, archived, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (aid, owner, f["name"] or "", f["description"] or "", f["emoji"], f["color"],
             f["instructions"] or "", f["model"], _enc(f["tools"]), _enc(f["knowledge"] or []),
             _enc(f["starters"] or []), f["visibility"] or "private", source_key,
             _enc(f["meta"] or {}), 1 if f["archived"] else 0, now, now))
        if space_id:            # SPEC §54.5: a work space's agent
            self._rows("UPDATE agents SET space_id=?, created_by=? WHERE id=?",
                       (space_id, created_by, aid))
        return self.get(aid)  # type: ignore[return-value]

    def update(self, aid: str, fields: Dict[str, Any]) -> None:
        sets = {}
        for k, v in fields.items():
            if k not in UPDATABLE:
                continue
            if k in JSON_FIELDS:
                v = _enc(v)
            elif k == "archived":
                v = 1 if v else 0
            sets[k] = v
        if not sets:
            return
        sets["updated_at"] = time.time()
        self._rows(f"UPDATE agents SET {', '.join(f'{k}=?' for k in sets)} WHERE id=?",
                   (*sets.values(), aid))

    def delete(self, aid: str) -> None:
        self._rows("DELETE FROM agents WHERE id=?", (aid,))
        self._rows("DELETE FROM agent_prefs WHERE agent_id=?", (aid,))
        self._rows("DELETE FROM agent_versions WHERE agent_id=?", (aid,))

    # ── versions (Agent Studio) ─────────────────────────────────────────────

    def add_version(self, aid: str, snapshot: Dict[str, Any], by: Optional[str] = None,
                    note: Optional[str] = None) -> int:
        """Stores a snapshot as the next version; keeps the last MAX_VERSIONS."""
        c = self._connect()
        try:
            with c:
                n = int(c.execute("SELECT COALESCE(MAX(n), 0) FROM agent_versions WHERE agent_id=?",
                                  (aid,)).fetchone()[0]) + 1
                c.execute("INSERT INTO agent_versions (agent_id, n, snapshot, created_by, created_at, note) "
                          "VALUES (?,?,?,?,?,?)",
                          (aid, n, json.dumps(snapshot, ensure_ascii=False), by, time.time(), note))
                c.execute("DELETE FROM agent_versions WHERE agent_id=? AND n<=?", (aid, n - MAX_VERSIONS))
            return n
        finally:
            c.close()

    def versions(self, aid: str) -> List[Dict[str, Any]]:
        """Newest first, with the snapshot decoded."""
        out = []
        for r in self._rows("SELECT * FROM agent_versions WHERE agent_id=? ORDER BY n DESC", (aid,)):
            try:
                r["snapshot"] = json.loads(r["snapshot"])
            except (TypeError, ValueError):
                r["snapshot"] = {}
            out.append(r)
        return out

    def version(self, aid: str, n: int) -> Optional[Dict[str, Any]]:
        return next((v for v in self.versions(aid) if v["n"] == n), None)

    # ── per-person prefs (gallery) ──────────────────────────────────────────

    def prefs(self, user_id: str) -> Dict[str, Dict[str, Any]]:
        """agent id -> {hidden, last_used_at, last_conversation_id} of one person."""
        rows = self._rows("SELECT agent_id, hidden, last_used_at, last_conversation_id "
                          "FROM agent_prefs WHERE user_id=?", (user_id,))
        return {r["agent_id"]: {"hidden": bool(r["hidden"]), "last_used_at": r["last_used_at"],
                                "last_conversation_id": r["last_conversation_id"]} for r in rows}

    def set_hidden(self, user_id: str, aid: str, hidden: bool) -> None:
        self._rows("INSERT INTO agent_prefs (user_id, agent_id, hidden) VALUES (?,?,?) "
                   "ON CONFLICT(user_id, agent_id) DO UPDATE SET hidden=excluded.hidden",
                   (user_id, aid, 1 if hidden else 0))

    def touch(self, user_id: str, aid: str, conversation_id: Optional[str] = None,
              at: Optional[float] = None) -> None:
        """Records that `user_id` talked to the agent (gallery «Recent»)."""
        self._rows("INSERT INTO agent_prefs (user_id, agent_id, last_used_at, last_conversation_id) "
                   "VALUES (?,?,?,?) ON CONFLICT(user_id, agent_id) DO UPDATE SET "
                   "last_used_at=excluded.last_used_at, "
                   "last_conversation_id=COALESCE(excluded.last_conversation_id, last_conversation_id)",
                   (user_id, aid, at if at is not None else time.time(), conversation_id))

    def set_hub(self, aid: str, ref: Optional[str], version: Optional[str],
                sha256: Optional[str], base: Optional[int]) -> None:
        """Sets hub metadata for an agent (not in UPDATABLE, only via this method)."""
        self._rows(
            "UPDATE agents SET hub_ref=?, hub_version=?, hub_sha256=?, hub_base=? WHERE id=?",
            (ref, version, sha256, base, aid))

    def personal_active(self) -> List[Dict[str, Any]]:
        """Every non-archived agent of a personal space (the preset link's
        candidates, `studio.reconcile_presets`)."""
        return self._rows("SELECT * FROM agents WHERE archived=0 AND space_id IS NULL ORDER BY created_at, id")

    def fill_source(self, aid: str, source_key: str, hub_ref: str) -> None:
        """Sets `source_key` / `hub_ref` only where they are NULL: additive,
        never overwrites a link, never touches `updated_at`."""
        self._rows("UPDATE agents SET source_key=COALESCE(source_key, ?), hub_ref=COALESCE(hub_ref, ?) "
                   "WHERE id=?", (source_key, hub_ref, aid))


def open_store(path: str) -> AgentStore:
    if path.startswith("sqlite:///"):
        path = path[len("sqlite://"):]
    return AgentStore(path)

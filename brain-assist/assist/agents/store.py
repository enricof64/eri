# SPDX-License-Identifier: AGPL-3.0-only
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
    # integrations/mealie/agent/eri-chef.json), never its owner or id.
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
    # Backups (SPEC §186): a deleted agent goes to the trash (its row, its
    # versions kept) and can be brought back with the same id; the per-person
    # automatic export to their own Nextcloud.
    (6, "agent_backup", """
CREATE TABLE agent_trash (
  id TEXT PRIMARY KEY,
  owner TEXT NOT NULL,
  space_id TEXT,
  name TEXT NOT NULL DEFAULT '',
  row TEXT NOT NULL,                -- the agents row as JSON
  deleted_at REAL NOT NULL,
  deleted_by TEXT
);
CREATE INDEX ix_agent_trash_owner ON agent_trash(owner, deleted_at DESC);
CREATE TABLE agent_backup_prefs (
  user_id TEXT PRIMARY KEY,
  enabled INTEGER NOT NULL DEFAULT 0,
  folder TEXT NOT NULL DEFAULT '',
  last_at REAL,
  last_sha TEXT,
  last_status TEXT,
  last_path TEXT
);
"""),
    # Autonomy (SPEC §264): writes an unattended agent run wants to do. Never executed by the run: a person
    # approves or rejects each one (status pending -> approved|rejected -> executed|failed).
    (7, "agent_proposals", """
CREATE TABLE agent_proposals (
  id TEXT PRIMARY KEY,
  agent_id TEXT NOT NULL,
  owner TEXT NOT NULL,
  space_id TEXT,
  person TEXT NOT NULL DEFAULT '',     -- the member the run acts for
  server_id TEXT NOT NULL,
  tool TEXT NOT NULL,
  args TEXT NOT NULL DEFAULT '{}',     -- frozen JSON: approving cannot change it
  label TEXT NOT NULL DEFAULT '',
  run_id TEXT,
  status TEXT NOT NULL DEFAULT 'pending',
  created REAL NOT NULL,
  decided_at REAL,
  decided_by TEXT,
  result TEXT
);
CREATE INDEX ix_agent_proposals_agent ON agent_proposals(agent_id, status, created);
CREATE INDEX ix_agent_proposals_owner ON agent_proposals(owner, status, created);
"""),
    # Triggers (SPEC §426): a webhook, an event source or a mail address that may wake ONE agent. Additive: a new
    # table; an older code version never reads it. `secret_ref` holds the CIPHERTEXT of the HMAC secret (Fernet, bound
    # to the hook id): the server needs the key itself to verify a signature, so «hashed» cannot work; the clear secret
    # is shown once at creation or rotation and never stored. `prev_secret_ref` + `prev_until` keep the old secret
    # valid for a short window after a rotation. `trigger_schedule` is the hidden schedule row (`kind='trigger'`)
    # that the existing run machinery executes. `agent_hook_seen` holds the digests of the signatures already
    # accepted (replay guard, pruned after 10 minutes).
    (8, "agent_hooks", """
CREATE TABLE agent_hooks (
  id TEXT PRIMARY KEY,
  agent_id TEXT NOT NULL,
  owner TEXT NOT NULL,
  space_id TEXT,
  kind TEXT NOT NULL,                 -- webhook | event | mail
  name TEXT NOT NULL DEFAULT '',
  secret_ref TEXT,                    -- ciphertext, NEVER the secret
  prev_secret_ref TEXT,
  prev_until REAL,
  allow TEXT NOT NULL DEFAULT '[]',   -- mail: allowed senders (me, @domain, address); event: source filter
  fields TEXT NOT NULL DEFAULT '[]',  -- webhook: the only payload keys that reach the prompt
  address TEXT,                       -- mail: the agent's own address, as computed when the hook was made
  rate_per_min INTEGER NOT NULL DEFAULT 6,
  enabled INTEGER NOT NULL DEFAULT 0,
  last_fired REAL,
  trigger_schedule TEXT,
  created REAL NOT NULL
);
CREATE INDEX ix_agent_hooks_agent ON agent_hooks(agent_id, kind);
CREATE TABLE agent_hook_seen (
  hook_id TEXT NOT NULL,
  digest TEXT NOT NULL,
  ts REAL NOT NULL,
  PRIMARY KEY (hook_id, digest)
);
CREATE INDEX ix_agent_hook_seen_ts ON agent_hook_seen(ts);
"""),
    # Catalogue (SPEC §444): an agent published by the administrator is in a person's roster only once they
    # added it (`added`); nothing appears by itself. Additive.
    (9, "agent_prefs_added", """
ALTER TABLE agent_prefs ADD COLUMN added INTEGER NOT NULL DEFAULT 0;
"""),
    # Tool authorisation (SPEC §891): per person, per agent, per tool server tool, one of allow | ask | deny, and the
    # history of every change. Keyed by the server's id (a rename of its slug must never lose a `deny`). Additive.
    (10, "agent_tool_modes", """
CREATE TABLE agent_tool_modes (
  agent_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  server_id TEXT NOT NULL,
  tool TEXT NOT NULL,
  mode TEXT NOT NULL,
  set_by TEXT,
  at REAL NOT NULL,
  PRIMARY KEY (agent_id, user_id, server_id, tool)
);
CREATE TABLE agent_tool_mode_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  agent_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  server_id TEXT NOT NULL,
  tool TEXT NOT NULL,
  before TEXT,
  after TEXT,
  by TEXT,
  via TEXT,
  at REAL NOT NULL
);
CREATE INDEX ix_agent_tool_mode_log ON agent_tool_mode_log(agent_id, user_id, id DESC);
"""),
]

MAX_VERSIONS = 30
TRASH_DAYS = 30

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
             archived: Optional[bool] = False, space_id: Any = "*",
             viewer: Optional[str] = None) -> List[Dict[str, Any]]:
        """Agents of `owners`, plus (if `include_public`) every agent with
        visibility `everyone`. `space_id` (SPEC §54.5): None = only agents of
        the personal space, a work space id = only that space's, "*" = no
        filter (internal callers). `viewer` (SPEC §447): also the `people` agents shared with that person."""
        owners = list(owners)
        cond = [f"owner IN ({','.join('?' * len(owners))})"] if owners else []
        args: List[Any] = list(owners)
        if include_public:
            cond.append("visibility='everyone'")
            if viewer:
                cond.append("(visibility='people' AND meta LIKE ? ESCAPE '\\')")
                args.append('%"' + viewer.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + '"%')
        if not cond:
            return []
        where = "(" + " OR ".join(cond) + ")"
        if space_id is None:
            where += " AND space_id IS NULL"
        elif space_id != "*":
            where += (" AND (space_id=? OR (space_id IS NULL AND owner IN "
                      f"({','.join('?' * len(owners)) or 'NULL'})))")
            args += [space_id, *owners]
        if archived is not None:
            where += " AND archived=?"
            args.append(1 if archived else 0)
        rows = self._rows(f"SELECT * FROM agents WHERE {where} ORDER BY name COLLATE NOCASE, id", args)
        if viewer and include_public:       # the LIKE is a prefilter: the exact list decides
            rows = [a for a in rows if a.get("visibility") != "people" or a["owner"] in owners
                    or viewer in ((a.get("meta") or {}).get("shared_with") or [])]
        return rows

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
        """Gone for good: the agent, its per-person rows and its versions."""
        self._rows("DELETE FROM agents WHERE id=?", (aid,))
        self._rows("DELETE FROM agent_prefs WHERE agent_id=?", (aid,))
        self._rows("DELETE FROM agent_versions WHERE agent_id=?", (aid,))
        self._rows("DELETE FROM agent_trash WHERE id=?", (aid,))
        self._rows("DELETE FROM agent_proposals WHERE agent_id=?", (aid,))
        # SPEC §428: its triggers (and the replay digests of their signatures) go with it, none are left orphaned
        self._rows("DELETE FROM agent_hook_seen WHERE hook_id IN (SELECT id FROM agent_hooks WHERE agent_id=?)", (aid,))
        self._rows("DELETE FROM agent_hooks WHERE agent_id=?", (aid,))
        # SPEC §891: its tool modes and their history
        self._rows("DELETE FROM agent_tool_modes WHERE agent_id=?", (aid,))
        self._rows("DELETE FROM agent_tool_mode_log WHERE agent_id=?", (aid,))

    # ── proposals (SPEC §264) ───────────────────────────────────────────────

    def add_proposal(self, f: Dict[str, Any]) -> Dict[str, Any]:
        pid = uuid.uuid4().hex
        self._rows("INSERT INTO agent_proposals (id, agent_id, owner, space_id, person, server_id, tool, args, "
                   "label, run_id, status, created) VALUES (?,?,?,?,?,?,?,?,?,?,'pending',?)",
                   (pid, f["agent_id"], f["owner"], f.get("space_id"), f.get("person") or "", f["server_id"],
                    f["tool"], f["args"], f.get("label") or "", f.get("run_id"), f["created"]))
        return self.proposal(pid)  # type: ignore[return-value]

    def proposal(self, pid: str) -> Optional[Dict[str, Any]]:
        rows = self._rows("SELECT * FROM agent_proposals WHERE id=?", (pid,))
        return rows[0] if rows else None

    def proposals(self, agent_id: Optional[str] = None, owner: Optional[str] = None,
                  status: Optional[str] = None, limit: int = 100,
                  owners: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
        cond, args = [], []
        if owners is not None:
            if not owners:
                return []
            cond.append(f"owner IN ({','.join('?' * len(owners))})")
            args += list(owners)
        for col, v in (("agent_id", agent_id), ("owner", owner), ("status", status)):
            if v is not None:
                cond.append(f"{col}=?")
                args.append(v)
        where = (" WHERE " + " AND ".join(cond)) if cond else ""
        return self._rows(f"SELECT * FROM agent_proposals{where} ORDER BY created DESC LIMIT ?", (*args, limit))

    def claim_proposal(self, pid: str, to: str, by: str) -> bool:
        """pending -> `to` ('approved' | 'rejected'), exactly once: the loser of a double click gets False."""
        c = self._connect()
        try:
            with c:
                n = c.execute("UPDATE agent_proposals SET status=?, decided_at=?, decided_by=? "
                              "WHERE id=? AND status='pending'", (to, time.time(), by, pid)).rowcount
            return n == 1
        finally:
            c.close()

    def finish_proposal(self, pid: str, status: str, result: str) -> None:
        self._rows("UPDATE agent_proposals SET status=?, result=? WHERE id=?", (status, result[:2000], pid))

    # ── trash (SPEC §186) ───────────────────────────────────────────────────

    def trash(self, aid: str, by: Optional[str] = None) -> None:
        """Moves an agent to the trash: its row is kept as JSON, its versions
        stay; the per-person rows (gallery) go. `untrash` brings it back."""
        c = self._connect()
        try:
            with c:
                row = c.execute("SELECT * FROM agents WHERE id=?", (aid,)).fetchone()
                if row is None:
                    return
                d = dict(row)
                c.execute("INSERT OR REPLACE INTO agent_trash (id, owner, space_id, name, row, deleted_at, "
                          "deleted_by) VALUES (?,?,?,?,?,?,?)",
                          (aid, d["owner"], d.get("space_id"), d.get("name") or "",
                           json.dumps(d, ensure_ascii=False), time.time(), by))
                c.execute("DELETE FROM agents WHERE id=?", (aid,))
                c.execute("DELETE FROM agent_prefs WHERE agent_id=?", (aid,))
        finally:
            c.close()

    def trashed(self, owners: Sequence[str]) -> List[Dict[str, Any]]:
        """The trash of `owners`, newest first; each entry is the decoded
        agent row plus `deleted_at` / `deleted_by`."""
        owners = list(owners)
        if not owners:
            return []
        out = []
        for r in self._rows(f"SELECT * FROM agent_trash WHERE owner IN ({','.join('?' * len(owners))}) "
                            "ORDER BY deleted_at DESC", owners):
            try:
                row = json.loads(r["row"])
            except (TypeError, ValueError):
                continue
            for k in JSON_FIELDS:
                if isinstance(row.get(k), str):
                    try:
                        row[k] = json.loads(row[k])
                    except ValueError:
                        row[k] = None
            row["deleted_at"], row["deleted_by"] = r["deleted_at"], r["deleted_by"]
            out.append(row)
        return out

    def trashed_one(self, aid: str) -> Optional[Dict[str, Any]]:
        r = self._rows("SELECT owner FROM agent_trash WHERE id=?", (aid,))
        if not r:
            return None
        return next((x for x in self.trashed([r[0]["owner"]]) if x["id"] == aid), None)

    def untrash(self, aid: str) -> Optional[Dict[str, Any]]:
        """Puts a trashed agent back with its id (bound conversations find it
        again). None when it is not in the trash or the id is taken."""
        c = self._connect()
        try:
            with c:
                t = c.execute("SELECT row FROM agent_trash WHERE id=?", (aid,)).fetchone()
                if t is None or c.execute("SELECT 1 FROM agents WHERE id=?", (aid,)).fetchone():
                    return None
                d = json.loads(t["row"])
                cols = [k for k in d if k in {r[1] for r in c.execute("PRAGMA table_info(agents)")}]
                if d.get("source_key") and c.execute(
                        "SELECT 1 FROM agents WHERE owner=? AND source_key=?",
                        (d["owner"], d["source_key"])).fetchone():
                    d["source_key"] = None          # installed again meanwhile: keep both
                d["updated_at"] = time.time()
                c.execute(f"INSERT INTO agents ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                          [d[k] for k in cols])
                c.execute("DELETE FROM agent_trash WHERE id=?", (aid,))
        finally:
            c.close()
        return self.get(aid)

    def expire_trash(self, days: float = TRASH_DAYS) -> int:
        """Deletes for good what has been in the trash longer than `days`."""
        old = self._rows("SELECT id FROM agent_trash WHERE deleted_at<?", (time.time() - days * 86400,))
        for r in old:
            self.delete(r["id"])
        return len(old)

    # ── automatic backup (SPEC §186) ────────────────────────────────────────

    def backup_prefs(self, user_id: str) -> Dict[str, Any]:
        rows = self._rows("SELECT * FROM agent_backup_prefs WHERE user_id=?", (user_id,))
        if rows:
            d = rows[0]
            d["enabled"] = bool(d["enabled"])
            return d
        return {"user_id": user_id, "enabled": False, "folder": "", "last_at": None, "last_sha": None,
                "last_status": None, "last_path": None}

    def set_backup_prefs(self, user_id: str, **kw: Any) -> Dict[str, Any]:
        cur = self.backup_prefs(user_id)
        cur.update({k: v for k, v in kw.items() if k in cur and k != "user_id"})
        self._rows("INSERT OR REPLACE INTO agent_backup_prefs (user_id, enabled, folder, last_at, last_sha, "
                   "last_status, last_path) VALUES (?,?,?,?,?,?,?)",
                   (user_id, 1 if cur["enabled"] else 0, cur["folder"] or "", cur["last_at"], cur["last_sha"],
                    cur["last_status"], cur["last_path"]))
        return self.backup_prefs(user_id)

    def backup_users(self) -> List[str]:
        return [r["user_id"] for r in self._rows("SELECT user_id FROM agent_backup_prefs WHERE enabled=1 "
                                                 "ORDER BY user_id")]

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
                # the hub base (SPEC §186.4) is the merge's ancestor: never pruned
                base = c.execute("SELECT hub_base FROM agents WHERE id=?", (aid,)).fetchone()
                c.execute("DELETE FROM agent_versions WHERE agent_id=? AND n<=? AND n IS NOT ?",
                          (aid, n - MAX_VERSIONS, base[0] if base else None))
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
        rows = self._rows("SELECT agent_id, hidden, added, last_used_at, last_conversation_id "
                          "FROM agent_prefs WHERE user_id=?", (user_id,))
        return {r["agent_id"]: {"hidden": bool(r["hidden"]), "added": bool(r["added"]), "last_used_at": r["last_used_at"],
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

    def set_added(self, user_id: str, aid: str, added: bool) -> None:
        """The person's own «add to my agents» of a published agent (SPEC §444)."""
        self._rows("INSERT INTO agent_prefs (user_id, agent_id, hidden, added) VALUES (?,?,0,?) "
                   "ON CONFLICT(user_id, agent_id) DO UPDATE SET added=excluded.added, hidden=0",
                   (user_id, aid, 1 if added else 0))

    def personal_active(self) -> List[Dict[str, Any]]:
        """Every non-archived agent of a personal space (the preset link's
        candidates, `studio.reconcile_presets`)."""
        return self._rows("SELECT * FROM agents WHERE archived=0 AND space_id IS NULL ORDER BY created_at, id")

    def fill_source(self, aid: str, source_key: str, hub_ref: str) -> None:
        """Sets `source_key` / `hub_ref` only where they are NULL: additive,
        never overwrites a link, never touches `updated_at`."""
        self._rows("UPDATE agents SET source_key=COALESCE(source_key, ?), hub_ref=COALESCE(hub_ref, ?) "
                   "WHERE id=?", (source_key, hub_ref, aid))


    # ── tool authorisation (SPEC §891) ──────────────────────────────────────

    def tool_mode_rows(self, aid: str, user_id: str) -> Dict[tuple, str]:
        """{(server_id, tool): mode} one person set on one agent."""
        rows = self._rows("SELECT server_id, tool, mode FROM agent_tool_modes WHERE agent_id=? AND user_id=?",
                          (aid, user_id))
        return {(r["server_id"], r["tool"]): r["mode"] for r in rows}

    def set_tool_modes(self, aid: str, user_id: str, changes: Sequence[tuple], by: str, via: str = "api") -> int:
        """`changes` = (server_id, tool, mode|None); None removes the row (back to the default). One transaction;
        only real changes are written and logged. Returns how many."""
        now = time.time()
        n = 0
        c = self._connect()
        try:
            with c:
                for sid, tool, mode in changes:
                    cur = c.execute("SELECT mode FROM agent_tool_modes WHERE agent_id=? AND user_id=? AND server_id=? "
                                    "AND tool=?", (aid, user_id, sid, tool)).fetchone()
                    before = cur["mode"] if cur else None
                    if before == mode:
                        continue
                    if mode is None:
                        c.execute("DELETE FROM agent_tool_modes WHERE agent_id=? AND user_id=? AND server_id=? AND tool=?",
                                  (aid, user_id, sid, tool))
                    else:
                        c.execute("INSERT OR REPLACE INTO agent_tool_modes (agent_id, user_id, server_id, tool, mode, "
                                  "set_by, at) VALUES (?,?,?,?,?,?,?)", (aid, user_id, sid, tool, mode, by, now))
                    c.execute("INSERT INTO agent_tool_mode_log (agent_id, user_id, server_id, tool, before, after, by, "
                              "via, at) VALUES (?,?,?,?,?,?,?,?,?)", (aid, user_id, sid, tool, before, mode, by, via, now))
                    n += 1
        finally:
            c.close()
        return n

    def tool_mode_log(self, aid: str, user_id: str, limit: int = 100) -> List[Dict[str, Any]]:
        return self._rows("SELECT server_id, tool, before, after, by, via, at FROM agent_tool_mode_log "
                          "WHERE agent_id=? AND user_id=? ORDER BY id DESC LIMIT ?", (aid, user_id, int(limit)))


def open_store(path: str) -> AgentStore:
    if path.startswith("sqlite:///"):
        path = path[len("sqlite://"):]
    return AgentStore(path)

# SPDX-License-Identifier: MPL-2.0
"""Versioned migrations for the conversation history store.

A minimal runner: a `schema_migrations(version, name, applied_at)` table and an
ORDERED list of `(version, name, sql)` migrations. On open, only migrations
newer than the last recorded version are applied, each in its own transaction
together with its `schema_migrations` row: a migration is either fully applied
or not at all. Running the runner twice is a no-op the second time (test
`test_migrations_are_idempotent`).

Rules for adding a migration:
- NEVER edit a released migration: add a new one with the next version;
- SQL must work on SQLite >= 3.35 (python:3.12-slim ships 3.46);
- a future Postgres backend gets a twin list in its own dialect with the SAME
  version numbers (the version is the contract, not the SQL).
"""
from __future__ import annotations

import sqlite3
import time
from typing import List, Tuple

Migration = Tuple[int, str, str]

MIGRATIONS: List[Migration] = [
    (1, "conversations", """
CREATE TABLE projects (
  id TEXT PRIMARY KEY,
  owner TEXT NOT NULL,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  instructions TEXT NOT NULL DEFAULT '',
  icon TEXT,
  color TEXT,
  kind TEXT NOT NULL DEFAULT 'user',
  archived INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE INDEX ix_projects_owner ON projects(owner, archived, updated_at DESC);
CREATE UNIQUE INDEX ux_projects_system ON projects(owner, kind) WHERE kind <> 'user';

CREATE TABLE conversations (
  id TEXT PRIMARY KEY,
  owner TEXT NOT NULL,
  project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,
  title TEXT NOT NULL DEFAULT '',
  title_source TEXT NOT NULL DEFAULT 'none',
  channel TEXT NOT NULL,
  channel_key TEXT,
  read_only INTEGER NOT NULL DEFAULT 0,
  pinned INTEGER NOT NULL DEFAULT 0,
  archived INTEGER NOT NULL DEFAULT 0,
  model TEXT,
  summary TEXT NOT NULL DEFAULT '',
  summary_seq INTEGER NOT NULL DEFAULT 0,
  current_leaf_id TEXT,
  message_count INTEGER NOT NULL DEFAULT 0,
  next_seq INTEGER NOT NULL DEFAULT 1,
  preview TEXT NOT NULL DEFAULT '',
  meta TEXT NOT NULL DEFAULT '{}',
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE INDEX ix_conv_owner ON conversations(owner, archived, updated_at DESC);
CREATE INDEX ix_conv_key ON conversations(owner, channel_key, updated_at DESC);
CREATE INDEX ix_conv_project ON conversations(project_id);

CREATE TABLE messages (
  pk INTEGER PRIMARY KEY,
  id TEXT NOT NULL UNIQUE,
  conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  seq INTEGER NOT NULL,
  parent_id TEXT,
  role TEXT NOT NULL,
  content TEXT NOT NULL DEFAULT '',
  channel TEXT,
  model TEXT,
  sender TEXT,
  meta TEXT NOT NULL DEFAULT '{}',
  created_at REAL NOT NULL,
  UNIQUE (conversation_id, seq)
);
CREATE INDEX ix_msg_parent ON messages(conversation_id, parent_id);

CREATE TABLE attachments (
  id TEXT PRIMARY KEY,
  message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
  conversation_id TEXT NOT NULL,
  name TEXT NOT NULL DEFAULT '',
  mime TEXT NOT NULL DEFAULT '',
  size INTEGER,
  kind TEXT NOT NULL DEFAULT 'file',
  created_at REAL NOT NULL
);
CREATE INDEX ix_att_msg ON attachments(message_id);

CREATE TABLE settings (
  owner TEXT NOT NULL,
  key TEXT NOT NULL,
  value TEXT NOT NULL,
  PRIMARY KEY (owner, key)
);

-- Search: external-content FTS5 over message text. `pk` is a stable rowid
-- alias (an implicit rowid may change on VACUUM).
CREATE VIRTUAL TABLE messages_fts USING fts5(
  content, content='messages', content_rowid='pk',
  tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER messages_ai AFTER INSERT ON messages BEGIN
  INSERT INTO messages_fts(rowid, content) VALUES (new.pk, new.content);
END;
CREATE TRIGGER messages_ad AFTER DELETE ON messages BEGIN
  INSERT INTO messages_fts(messages_fts, rowid, content) VALUES ('delete', old.pk, old.content);
END;
CREATE TRIGGER messages_au AFTER UPDATE OF content ON messages BEGIN
  INSERT INTO messages_fts(messages_fts, rowid, content) VALUES ('delete', old.pk, old.content);
  INSERT INTO messages_fts(rowid, content) VALUES (new.pk, new.content);
END;
"""),
    (2, "memory_episodes", """
-- End-of-conversation memory (SPEC §14): the slice of a conversation still to
-- be distilled. The transcript is NOT here: it is the messages table.
CREATE TABLE memory_episodes (
  id TEXT PRIMARY KEY,
  conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  session_id TEXT,
  user_id TEXT NOT NULL,
  token_name TEXT,
  role TEXT,
  channel TEXT NOT NULL,
  from_seq INTEGER NOT NULL,
  to_seq INTEGER,
  created REAL NOT NULL,
  last REAL NOT NULL,
  status TEXT NOT NULL,
  ended_by TEXT,
  attempts INTEGER NOT NULL DEFAULT 0,
  result TEXT,
  error TEXT,
  finished REAL
);
CREATE INDEX ix_ep_status ON memory_episodes(status, last);
CREATE INDEX ix_ep_conv ON memory_episodes(conversation_id, status);
CREATE INDEX ix_ep_session ON memory_episodes(session_id, status);
"""),
    (3, "shared_groups_and_categories", """
-- Origin of a conversation (SPEC §16.5), derived from its channel: chat |
-- assistant | whatsapp | secretary | api. Existing rows are backfilled.
ALTER TABLE conversations ADD COLUMN category TEXT NOT NULL DEFAULT 'chat';
UPDATE conversations SET category = CASE
  WHEN project_id IN (SELECT id FROM projects WHERE kind = 'secretary') THEN 'secretary'
  WHEN channel = 'whatsapp' THEN 'whatsapp'
  WHEN channel = 'api' THEN 'api'
  WHEN channel IN ('app', 'chat', 'web', 'import') THEN 'chat'
  ELSE 'assistant' END;
CREATE INDEX ix_conv_category ON conversations(owner, category, updated_at DESC);

-- Per-member state of a conversation owned by a SHARED account (SPEC §16.6):
-- one member's pin/archive does not move the conversation for the others.
-- The owner's own state stays on the conversations row.
CREATE TABLE conversation_user_state (
  conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL,
  pinned INTEGER NOT NULL DEFAULT 0,
  archived INTEGER NOT NULL DEFAULT 0,
  updated_at REAL NOT NULL,
  PRIMARY KEY (conversation_id, user_id)
);
CREATE INDEX ix_cus_user ON conversation_user_state(user_id, pinned);
"""),
    (4, "turn_runs", """
-- Lifecycle of the last turn of a conversation (SPEC §16.8): a chat turn keeps
-- running when its client disconnects. No foreign key: a new conversation's
-- row is created only when its first turn is recorded, after it started.
CREATE TABLE turn_runs (
  conversation_id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  turn_id TEXT NOT NULL,
  status TEXT NOT NULL,
  error TEXT,
  started_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
"""),
    (5, "project_knowledge_folders", """
-- Knowledge folders of a project (SPEC §21): JSON list
-- [{"provider": "nextcloud", "path": "/Work/ClientX"}], NULL = none.
ALTER TABLE projects ADD COLUMN knowledge_folders TEXT;
"""),
    (6, "project_default_agent", """
-- Default agent of a project (SPEC §17, §16.4): new chats filed in the
-- project start with it. NULL = plain assistant. No foreign key: agents live
-- in their own store; a deleted agent is simply ignored when read.
ALTER TABLE projects ADD COLUMN default_agent_id TEXT;
"""),
    (7, "conversation_knowledge_folders", """
-- Knowledge folders linked to ONE conversation (SPEC §21.11), same JSON shape
-- as projects.knowledge_folders; merged with the project's folders in a turn.
ALTER TABLE conversations ADD COLUMN knowledge_folders TEXT;
"""),
    (8, "conversation_context", """
-- Condensed context of a conversation (SPEC §34): the rolling summary of the
-- turns no longer sent verbatim, the last message it covers (`upto_id`: the
-- summary applies only to branches that contain it) and the last context
-- usage measured (JSON: used/window tokens, model...). One row per
-- conversation, deleted with it.
CREATE TABLE conversation_context (
  conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
  summary TEXT NOT NULL DEFAULT '',
  upto_id TEXT,
  condensations INTEGER NOT NULL DEFAULT 0,
  condensed_at REAL,
  usage TEXT,
  updated_at REAL NOT NULL
);
"""),
    (9, "conversation_context_backoff", """
-- Backoff of the automatic condensation (harness review 2026-10-13, #7):
-- consecutive failures and the time before which no new attempt is made, so
-- a cheap model that is down is not called again on every turn.
ALTER TABLE conversation_context ADD COLUMN condense_failures INTEGER NOT NULL DEFAULT 0;
ALTER TABLE conversation_context ADD COLUMN condense_retry_at REAL;
"""),
    (10, "spaces", """
-- Spaces, Phase 1 PR 7 (SPEC §54; design spaces-and-work §2.5). Nullable
-- columns only: NULL = the personal space of the row's owner, exactly as
-- before, so an older image keeps working on this schema.
--   projects.space_id / brain_project_id: a chat folder of a WORK space is
--   the chat folder of one first-class project (eri-brain-api `brain_projects`);
--   a personal folder may be linked to a project of the personal space.
--   conversations.space_id: the work space; `author`: the person who started
--   it (the owner stays the work scope, like a shared account's chat);
--   `visibility`: 'project' (every member of the project reads and
--   continues it) or 'private' (its author only). NULL = as before.
ALTER TABLE projects ADD COLUMN space_id TEXT;
ALTER TABLE projects ADD COLUMN brain_project_id TEXT;
ALTER TABLE conversations ADD COLUMN space_id TEXT;
ALTER TABLE conversations ADD COLUMN author TEXT;
ALTER TABLE conversations ADD COLUMN visibility TEXT;
CREATE INDEX ix_conversations_space ON conversations(space_id, updated_at)
  WHERE space_id IS NOT NULL;
CREATE UNIQUE INDEX ux_projects_brain ON projects(owner, brain_project_id)
  WHERE brain_project_id IS NOT NULL;
"""),
    (11, "trash", """
-- The 30-day trash (SPEC §74). Deleting a conversation sets these: it is
-- hidden from every listing, search, turn and context, and comes back with a
-- restore; the daily purge (or «Svuota cestino») deletes it for good, with
-- the cascades it always had. Nullable, no default: NULL = not in the trash,
-- so an older image reads every row as before (a trashed one as live).
ALTER TABLE conversations ADD COLUMN deleted_at REAL;
ALTER TABLE conversations ADD COLUMN deleted_by TEXT;
CREATE INDEX ix_conversations_trash ON conversations(deleted_at)
  WHERE deleted_at IS NOT NULL;
"""),
    (12, "voice_marker", """
-- SPEC §78.4: a chat with a spoken turn carries `meta.voice` (the «Voce»
-- filter and the row's marker). Set from now on when a voice turn is stored;
-- here, once, for the chats that already have one. Only `meta` changes.
UPDATE conversations
   SET meta = json_set(CASE WHEN json_valid(meta) THEN meta ELSE '{}' END, '$.voice', json('true'))
 WHERE id IN (SELECT DISTINCT conversation_id FROM messages
               WHERE json_valid(meta) AND json_extract(meta, '$.input') = 'voice');
"""),
    (13, "attachment_files", """
-- Attachment viewer: the bytes are kept now (`attachment_files.py`). Old rows
-- keep `stored = 0` and are shown without an open action.
ALTER TABLE attachments ADD COLUMN stored INTEGER NOT NULL DEFAULT 0;
ALTER TABLE attachments ADD COLUMN width INTEGER;
ALTER TABLE attachments ADD COLUMN height INTEGER;
ALTER TABLE attachments ADD COLUMN thumb INTEGER NOT NULL DEFAULT 0;
"""),
    (14, "shared_folders", """
-- Shared chat folders (SPEC §805). Two NEW tables, no existing column is
-- touched: an older image ignores them and a folder with no row is private,
-- exactly as before. The owner is `projects.owner`, never a row.
CREATE TABLE shared_folder_members (
  folder_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL,
  role TEXT NOT NULL,
  status TEXT NOT NULL,
  scope TEXT NOT NULL,
  invited_by TEXT NOT NULL,
  invited_at REAL NOT NULL,
  answered_at REAL,
  updated_at REAL NOT NULL,
  PRIMARY KEY (folder_id, user_id)
);
CREATE INDEX ix_sfm_user ON shared_folder_members(user_id, status);
CREATE TABLE shared_folder_audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  folder_id TEXT NOT NULL,
  at REAL NOT NULL,
  actor TEXT NOT NULL,
  action TEXT NOT NULL,
  target TEXT NOT NULL DEFAULT '',
  detail TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX ix_sfa_folder ON shared_folder_audit(folder_id, at);
"""),
    (15, "project_user_state", """
-- A person pins the projects they use often: per user, so it never moves a
-- project for the other members of a shared account.
CREATE TABLE project_user_state (
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL,
  pinned INTEGER NOT NULL DEFAULT 0,
  updated_at REAL NOT NULL,
  PRIMARY KEY (project_id, user_id)
);
"""),
    (16, "work_project_invites", """
-- Invitations to share ONE work project (the project members themselves live in
-- eri-brain-api: a row here is only the pending step). Kept apart from
-- `shared_folder_members` on purpose: a pending work invitation must not make the
-- owner's folder count as a shared folder (tool allow-list, visibility).
-- status: invited | accepted | declined | revoked
CREATE TABLE work_project_invites (
  folder_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL,
  role TEXT NOT NULL,
  status TEXT NOT NULL,
  invited_by TEXT NOT NULL,
  invited_at REAL NOT NULL,
  answered_at REAL,
  updated_at REAL NOT NULL,
  PRIMARY KEY (folder_id, user_id)
);
CREATE INDEX ix_wpi_user ON work_project_invites(user_id, status);
"""),
    # SPEC §190.4: one Monica note per fact. `state`: active | manual (the owner
    # edited it: the sync never overwrites it) | tombstone (the owner deleted it:
    # the sync never writes that fact_id again). Never holds the fact's text.
    (17, "crm_fact_state", """
CREATE TABLE crm_fact_state (
  user_id TEXT NOT NULL,
  contact_id TEXT NOT NULL,
  fact_id TEXT NOT NULL,
  note_id INTEGER,
  state TEXT NOT NULL DEFAULT 'active',
  body_hash TEXT NOT NULL DEFAULT '',
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL,
  PRIMARY KEY (user_id, contact_id, fact_id)
);
CREATE INDEX ix_crm_fact_note ON crm_fact_state(user_id, note_id);
"""),
    (18, "project_default_style", """
-- SPEC §842: the «Style» stop (-2..+2) new chats of the project start at. NULL = none (stop 0, or the model's).
ALTER TABLE projects ADD COLUMN default_style INTEGER;
"""),
    (19, "conversation_blocks", """
-- SPEC §851 (evolved context compression): the blocks of a conversation's summary. A block is a
-- small summary (level 0) of a range of turns, or the merge of the oldest ones (level 1). The summary
-- text the model sees carries the block ids; this table says WHICH messages each block stands for
-- (`first_id`/`last_id`, NULL first = from the start), so `expand_history` can return them verbatim.
-- The messages themselves are never deleted: compression here is reversible.
CREATE TABLE conversation_blocks (
  conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  block_id TEXT NOT NULL,
  level INTEGER NOT NULL,
  first_id TEXT,
  last_id TEXT,
  merged_into TEXT,
  created_at REAL NOT NULL,
  PRIMARY KEY (conversation_id, block_id)
);
"""),
    (20, "conversation_seen", """
-- SPEC §16.10: when a person last looked at a conversation, shared by all their devices (monotonic:
-- the cursor only moves forward). A table of its own, not a column of `conversation_user_state`:
-- that table also decides which conversations the retention purge keeps, and a read cursor must not.
CREATE TABLE conversation_seen (
  conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL,
  seen_at REAL NOT NULL,
  PRIMARY KEY (conversation_id, user_id)
);
"""),
    (21, "usage_index", """
-- SPEC §1007: the Usage page folds the assistant's answers of the last days; an index on their time keeps it a range scan.
CREATE INDEX ix_msg_assistant_created ON messages(created_at) WHERE role = 'assistant';
"""),
]


def current_version(conn: sqlite3.Connection) -> int:
    conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations ("
                 "version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at REAL NOT NULL)")
    row = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
    return int(row[0] or 0)


def migrate(conn: sqlite3.Connection, migrations: List[Migration] = MIGRATIONS) -> List[int]:
    """Apply missing migrations; return the versions applied."""
    versions = [v for v, _, _ in migrations]
    if versions != sorted(set(versions)):
        raise ValueError("migrations must have strictly increasing versions")
    done = current_version(conn)
    conn.commit()
    applied = []
    for version, name, sql in migrations:
        if version <= done:
            continue
        # executescript COMMITs before running: we open and close the
        # transaction ourselves, inside the same script.
        script = (f"BEGIN;\n{sql}\nINSERT INTO schema_migrations (version, name, applied_at) "
                  f"VALUES ({int(version)}, '{name.replace(chr(39), '')}', {time.time()});\nCOMMIT;")
        try:
            conn.executescript(script)
        except Exception:
            if conn.in_transaction:
                conn.rollback()
            raise
        applied.append(version)
    return applied

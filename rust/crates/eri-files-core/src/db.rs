// SPDX-License-Identifier: MPL-2.0
//! The SQLite index. It holds NO file content: the tree on disk is the truth for bytes and
//! `eri-files rebuild` recreates every table that is not document metadata from the tree.
//! (Rust never runs DDL on the shared Postgres; this is the service's own private file.)

pub const SCHEMA_VERSION: i64 = 1;

pub const PRAGMAS: &str = "
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA cache_size=-16384;
PRAGMA mmap_size=0;
PRAGMA temp_store=FILE;
PRAGMA busy_timeout=5000;
";

pub const SCHEMA: &str = "
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS space(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, scope TEXT NOT NULL,
  volume TEXT NOT NULL, quota_bytes INTEGER, epoch INTEGER NOT NULL DEFAULT 1,
  journal_floor INTEGER NOT NULL DEFAULT 0, root_item INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL,
  root_path TEXT);

CREATE TABLE IF NOT EXISTS item(
  id INTEGER PRIMARY KEY AUTOINCREMENT, uid BLOB NOT NULL UNIQUE, space INTEGER NOT NULL,
  parent INTEGER NOT NULL, name TEXT NOT NULL, name_key TEXT NOT NULL, is_dir INTEGER NOT NULL,
  size INTEGER NOT NULL DEFAULT 0, mtime_ns INTEGER NOT NULL DEFAULT 0, hash BLOB,
  content_rev INTEGER NOT NULL DEFAULT 1, place_rev INTEGER NOT NULL DEFAULT 1, dir_rev INTEGER NOT NULL DEFAULT 0,
  dev INTEGER NOT NULL DEFAULT 0, ino INTEGER NOT NULL DEFAULT 0,
  deleted INTEGER NOT NULL DEFAULT 0, legacy_doc_id TEXT,
  index_policy TEXT NOT NULL DEFAULT 'index', conflict_of INTEGER);
CREATE UNIQUE INDEX IF NOT EXISTS item_live_key ON item(space, parent, name_key) WHERE deleted=0;
CREATE INDEX IF NOT EXISTS item_space_live ON item(space) WHERE deleted=0;
CREATE INDEX IF NOT EXISTS item_hash ON item(hash) WHERE deleted=0 AND hash IS NOT NULL;

CREATE TABLE IF NOT EXISTS journal(
  space INTEGER NOT NULL, seq INTEGER NOT NULL, item INTEGER NOT NULL, op TEXT NOT NULL,
  content_rev INTEGER, place_rev INTEGER, parent INTEGER, name TEXT, ts INTEGER NOT NULL,
  actor TEXT NOT NULL, PRIMARY KEY(space, seq)) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS version(
  id INTEGER PRIMARY KEY, space INTEGER NOT NULL, item INTEGER NOT NULL, rev INTEGER NOT NULL,
  hash BLOB, rel TEXT NOT NULL, size INTEGER NOT NULL, ts INTEGER NOT NULL, actor TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS version_item ON version(item, ts);

CREATE TABLE IF NOT EXISTS trash(
  id INTEGER PRIMARY KEY, space INTEGER NOT NULL, item INTEGER NOT NULL, orig_path TEXT NOT NULL,
  rel TEXT NOT NULL, size INTEGER NOT NULL, is_dir INTEGER NOT NULL, ts INTEGER NOT NULL);

CREATE TABLE IF NOT EXISTS pending(
  id INTEGER PRIMARY KEY, space INTEGER NOT NULL, op TEXT NOT NULL, p1 TEXT NOT NULL,
  p2 TEXT, staged TEXT, ts INTEGER NOT NULL);

CREATE TABLE IF NOT EXISTS doc(
  item INTEGER PRIMARY KEY, doc_type TEXT, correspondent TEXT, title TEXT, doc_date TEXT, lang TEXT,
  amount TEXT, currency TEXT, status TEXT NOT NULL DEFAULT 'new', confidence REAL,
  duplicate_of INTEGER, text_hash BLOB, summary TEXT, source TEXT NOT NULL DEFAULT 'auto', updated INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS doc_status ON doc(status);
CREATE INDEX IF NOT EXISTS doc_type_idx ON doc(doc_type);
CREATE INDEX IF NOT EXISTS doc_corr ON doc(correspondent);
CREATE TABLE IF NOT EXISTS item_tag(item INTEGER NOT NULL, tag TEXT NOT NULL, PRIMARY KEY(item, tag)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS item_tag_tag ON item_tag(tag);
CREATE TABLE IF NOT EXISTS deadline(
  id INTEGER PRIMARY KEY, item INTEGER NOT NULL, due TEXT NOT NULL, kind TEXT NOT NULL DEFAULT '',
  description TEXT NOT NULL DEFAULT '', done INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS deadline_due ON deadline(due) WHERE done=0;
CREATE TABLE IF NOT EXISTS term(kind TEXT NOT NULL, name TEXT NOT NULL, PRIMARY KEY(kind, name)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS correction(
  id INTEGER PRIMARY KEY, item INTEGER NOT NULL, field TEXT NOT NULL, was TEXT, now TEXT, ts INTEGER NOT NULL);

CREATE TABLE IF NOT EXISTS text_cache(
  hash BLOB PRIMARY KEY, engine TEXT NOT NULL, ocr_conf REAL, chars INTEGER NOT NULL, ts INTEGER NOT NULL);

CREATE TABLE IF NOT EXISTS job(
  id INTEGER PRIMARY KEY, item INTEGER NOT NULL, stage TEXT NOT NULL, hash BLOB NOT NULL,
  state TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
  not_before INTEGER NOT NULL DEFAULT 0, error TEXT, created INTEGER NOT NULL, updated INTEGER NOT NULL,
  UNIQUE(item, stage, hash));
CREATE INDEX IF NOT EXISTS job_ready ON job(state, not_before);

CREATE TABLE IF NOT EXISTS device(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, scope TEXT NOT NULL, token_hash BLOB NOT NULL UNIQUE,
  created INTEGER NOT NULL, last_used INTEGER, revoked INTEGER NOT NULL DEFAULT 0);

CREATE TABLE IF NOT EXISTS dead_prop(
  item INTEGER NOT NULL, ns TEXT NOT NULL, name TEXT NOT NULL, xml TEXT NOT NULL,
  PRIMARY KEY(item, ns, name)) WITHOUT ROWID;
";

// SPDX-License-Identifier: MPL-2.0
//! The DDL of the per-mailbox stores and their versioned, ONE-WAY migrations. This is the exception to "Rust never runs DDL"
//! approved for the per-mailbox ERI Mail SQLite stores only (docs/dev/eri-mail.md); nothing else in the workspace may do it.
//!
//! The SQL is that of `brain-assist/assist/mailclient/store.py` (migration 1 base, migration 2 conversations) and the runner follows
//! `brain_core/sqlite_migrate.py`: all missing migrations in ONE `BEGIN IMMEDIATE` transaction together with the `user_version`
//! bump, the expected-columns check before the commit, idempotent statements (`IF NOT EXISTS`, add-column-if-missing).
//!
//! Guards, enforced in code and not only in prose:
//! - `serve` never migrates: the read side refuses a store below `LATEST`.
//! - `migrate_store` (the only path from a directory) REFUSES a store that does not carry the marker file `INVENTED-COPY`, which
//!   only fixtures and tests create. A real store never has it, so a real store cannot be migrated by this code until that
//!   guard is removed on purpose, in a reviewed change.
//! - before the first migration it takes a backup with `VACUUM INTO` (a WAL database copied as a file would miss the `-wal`
//!   content) and copies `keys.json`; no backup, no migration.

use rusqlite::{Connection, OpenFlags};
use std::path::{Path, PathBuf};

pub const LATEST: i64 = 2;
pub const INVENTED_MARKER: &str = "INVENTED-COPY";

const SCHEMA_1: &str = "
CREATE TABLE IF NOT EXISTS message (
  row INTEGER PRIMARY KEY,
  mid TEXT NOT NULL UNIQUE,
  thread TEXT NOT NULL DEFAULT '',
  date INTEGER NOT NULL DEFAULT 0,
  seen INTEGER NOT NULL DEFAULT 0,
  flagged INTEGER NOT NULL DEFAULT 0,
  has_att INTEGER NOT NULL DEFAULT 0,
  size INTEGER NOT NULL DEFAULT 0,
  own INTEGER NOT NULL DEFAULT 0,
  label TEXT NOT NULL DEFAULT 'unknown',
  conf REAL NOT NULL DEFAULT 0,
  reason TEXT NOT NULL DEFAULT '',
  layer INTEGER NOT NULL DEFAULT 1,
  sender_hash TEXT NOT NULL DEFAULT '',
  match_key TEXT NOT NULL DEFAULT '',
  enc BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS message_date ON message(date DESC, row DESC);
CREATE INDEX IF NOT EXISTS message_thread ON message(thread, date);
CREATE INDEX IF NOT EXISTS message_match ON message(match_key);
CREATE TABLE IF NOT EXISTS membership (row INTEGER NOT NULL, container TEXT NOT NULL, PRIMARY KEY(row, container));
CREATE INDEX IF NOT EXISTS membership_c ON membership(container, row);
CREATE TABLE IF NOT EXISTS state (k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit (ts INTEGER NOT NULL, event TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS blob (mid TEXT PRIMARY KEY, name TEXT NOT NULL, size INTEGER NOT NULL DEFAULT 0, stub INTEGER NOT NULL DEFAULT 0, job TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS job (
  id TEXT PRIMARY KEY, kind TEXT NOT NULL DEFAULT 'backfill', state TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',
  params TEXT NOT NULL DEFAULT '{}', progress TEXT NOT NULL DEFAULT '{}', lease_until REAL NOT NULL DEFAULT 0,
  created INTEGER NOT NULL, updated INTEGER NOT NULL, started INTEGER NOT NULL DEFAULT 0, last_error TEXT NOT NULL DEFAULT '',
  want_pause INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS job_error (job TEXT NOT NULL, mid TEXT NOT NULL, code TEXT NOT NULL, ts INTEGER NOT NULL, PRIMARY KEY(job, mid));
CREATE TABLE IF NOT EXISTS undo (id TEXT PRIMARY KEY, ts INTEGER NOT NULL, ops TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS rule (id TEXT PRIMARY KEY, ord INTEGER NOT NULL DEFAULT 0, doc TEXT NOT NULL, ran INTEGER NOT NULL DEFAULT 0,
  touched INTEGER NOT NULL DEFAULT 0, previewed INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS local_tag (row INTEGER NOT NULL, tag TEXT NOT NULL, PRIMARY KEY(row, tag));
";

const SCHEMA_2: &str = "
CREATE TABLE IF NOT EXISTS conv (
  crow INTEGER PRIMARY KEY,
  ckey TEXT NOT NULL UNIQUE,
  last_date INTEGER NOT NULL DEFAULT 0,
  first_date INTEGER NOT NULL DEFAULT 0,
  last_row INTEGER NOT NULL DEFAULT 0,
  n INTEGER NOT NULL DEFAULT 0,
  unread INTEGER NOT NULL DEFAULT 0,
  flagged INTEGER NOT NULL DEFAULT 0,
  att INTEGER NOT NULL DEFAULT 0,
  last_label TEXT NOT NULL DEFAULT 'unknown',
  last_sender_hash TEXT NOT NULL DEFAULT '',
  own_last INTEGER NOT NULL DEFAULT 0,
  snooze_until INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS conv_date ON conv(last_date DESC, crow DESC);
CREATE INDEX IF NOT EXISTS conv_unread ON conv(last_date DESC, crow DESC) WHERE unread > 0;
CREATE INDEX IF NOT EXISTS conv_flagged ON conv(last_date DESC, crow DESC) WHERE flagged > 0;
CREATE INDEX IF NOT EXISTS conv_snoozed ON conv(snooze_until) WHERE snooze_until > 0;
CREATE TABLE IF NOT EXISTS conv_ctr (crow INTEGER NOT NULL, container TEXT NOT NULL, last_date INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(crow, container));
CREATE INDEX IF NOT EXISTS conv_ctr_date ON conv_ctr(container, last_date DESC, crow DESC);
CREATE TABLE IF NOT EXISTS mref (row INTEGER NOT NULL, h TEXT NOT NULL, PRIMARY KEY(row, h));
CREATE INDEX IF NOT EXISTS mref_h ON mref(h);
CREATE TABLE IF NOT EXISTS part (row INTEGER NOT NULL, h TEXT NOT NULL, PRIMARY KEY(row, h));
CREATE INDEX IF NOT EXISTS part_h ON part(h, row);
CREATE TABLE IF NOT EXISTS sender_pref (sender_hash TEXT PRIMARY KEY, category TEXT NOT NULL, enc BLOB NOT NULL, ts INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS embedding (row INTEGER PRIMARY KEY, model TEXT NOT NULL, dim INTEGER NOT NULL, vec BLOB NOT NULL);
";

/// The index file: byte for byte the oracle's definition (contentless, `rcpt` column).
pub const FTS_DDL: &str = "CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(subject, sender, snippet, atts, rcpt, content='', contentless_delete=1, tokenize='unicode61 remove_diacritics 2')";

const EXPECT: [(&str, &[&str]); 16] = [
    ("message", &["row", "date", "thread", "match_key"]),
    ("membership", &["row", "container"]),
    ("state", &["k", "v"]),
    ("audit", &["ts", "event", "n"]),
    ("blob", &["mid", "name", "size", "stub", "job"]),
    ("job", &["id", "kind", "state", "want_pause"]),
    ("job_error", &["job", "mid", "code", "ts"]),
    ("undo", &["id", "ts", "ops", "done"]),
    ("rule", &["id", "ord", "doc", "ran", "touched", "previewed"]),
    ("local_tag", &["row", "tag"]),
    ("conv", &["crow", "ckey", "last_date", "snooze_until"]),
    ("conv_ctr", &["crow", "container", "last_date"]),
    ("mref", &["row", "h"]),
    ("part", &["row", "h"]),
    ("sender_pref", &["sender_hash", "category", "enc"]),
    ("embedding", &["row", "model", "dim", "vec"]),
];

#[derive(Debug)]
pub enum MigrateError {
    Sql(rusqlite::Error),
    SchemaMismatch(String),
    NotInvented,
    Backup(String),
}

impl From<rusqlite::Error> for MigrateError {
    fn from(e: rusqlite::Error) -> Self {
        MigrateError::Sql(e)
    }
}

impl std::fmt::Display for MigrateError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            MigrateError::Sql(e) => write!(f, "sql: {e}"),
            MigrateError::SchemaMismatch(s) => write!(f, "schema mismatch: {s}"),
            MigrateError::NotInvented => write!(
                f,
                "refused: the store has no {INVENTED_MARKER} marker (real stores are never migrated by this code)"
            ),
            MigrateError::Backup(s) => write!(f, "backup failed: {s}"),
        }
    }
}

fn columns(conn: &Connection, table: &str) -> rusqlite::Result<Vec<String>> {
    let mut st = conn.prepare(&format!("PRAGMA table_info(\"{table}\")"))?;
    st.query_map([], |r| r.get::<_, String>(1))?.collect()
}

fn add_column(conn: &Connection, table: &str, column: &str, decl: &str) -> rusqlite::Result<()> {
    if !columns(conn, table)?.iter().any(|c| c == column) {
        conn.execute_batch(&format!(
            "ALTER TABLE \"{table}\" ADD COLUMN \"{column}\" {decl}"
        ))?;
    }
    Ok(())
}

/// Every conversation row from the message rows (migration 2, and a rebuild). Keeps the snooze state of the keys that survive.
fn rebuild_conv(conn: &Connection) -> rusqlite::Result<()> {
    let snooze: Vec<(String, i64)> = conn
        .prepare("SELECT ckey, snooze_until FROM conv WHERE snooze_until > 0")?
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))?
        .collect::<Result<_, _>>()?;
    conn.execute_batch(
        "DELETE FROM conv_ctr; DELETE FROM conv;
         INSERT INTO conv(ckey, last_date, first_date, last_row, n, unread, flagged, att, last_label, last_sender_hash, own_last)
         SELECT ckey, date, fdate, row, n, unread, flagged, att, label, sender_hash, own FROM (
           SELECT ckey, date, row, label, sender_hash, own,
             ROW_NUMBER() OVER (PARTITION BY ckey ORDER BY date DESC, row DESC) AS rn,
             COUNT(*) OVER (PARTITION BY ckey) AS n, SUM(seen = 0) OVER (PARTITION BY ckey) AS unread,
             SUM(flagged) OVER (PARTITION BY ckey) AS flagged, SUM(has_att) OVER (PARTITION BY ckey) AS att,
             MIN(date) OVER (PARTITION BY ckey) AS fdate FROM message) WHERE rn = 1;
         INSERT OR IGNORE INTO conv_ctr(crow, container, last_date)
         SELECT DISTINCT c.crow, ms.container, c.last_date FROM conv c JOIN message m ON m.ckey = c.ckey JOIN membership ms ON ms.row = m.row;",
    )?;
    for (k, until) in snooze {
        conn.execute(
            "UPDATE conv SET snooze_until=? WHERE ckey=?",
            rusqlite::params![until, k],
        )?;
    }
    Ok(())
}

fn migrate_2(conn: &Connection) -> rusqlite::Result<()> {
    add_column(conn, "message", "ckey", "TEXT NOT NULL DEFAULT ''")?;
    add_column(conn, "message", "mhash", "TEXT NOT NULL DEFAULT ''")?;
    add_column(conn, "message", "shash", "TEXT NOT NULL DEFAULT ''")?;
    conn.execute_batch(SCHEMA_2)?;
    conn.execute_batch(
        "UPDATE message SET ckey = CASE WHEN thread <> '' THEN 'p:' || thread ELSE 'i:' || mid END WHERE ckey = '';
         CREATE INDEX IF NOT EXISTS message_ckey ON message(ckey, date);
         CREATE INDEX IF NOT EXISTS message_mhash ON message(mhash) WHERE mhash <> '';
         CREATE INDEX IF NOT EXISTS message_shash ON message(shash, date) WHERE shash <> '';",
    )?;
    rebuild_conv(conn)
}

pub fn version(conn: &Connection) -> rusqlite::Result<i64> {
    conn.query_row("PRAGMA user_version", [], |r| r.get(0))
}

/// Apply the missing migrations, all in ONE transaction with the version bump. Returns the versions applied.
/// `upto` lets a test build a store at an older version; production code passes `LATEST`.
pub fn migrate_to(conn: &Connection, upto: i64) -> Result<Vec<i64>, MigrateError> {
    if version(conn)? >= upto {
        return Ok(vec![]);
    }
    conn.execute_batch("BEGIN IMMEDIATE")?;
    let run = || -> Result<Vec<i64>, MigrateError> {
        let ver = version(conn)?; // another process may have migrated while we waited
        let mut applied = vec![];
        if ver < 1 && upto >= 1 {
            conn.execute_batch(SCHEMA_1)?;
            applied.push(1);
        }
        if ver < 2 && upto >= 2 {
            migrate_2(conn)?;
            applied.push(2);
        }
        if !applied.is_empty() {
            for (table, cols) in EXPECT.iter().filter(|(t, _)| {
                upto >= 2
                    || ![
                        "conv",
                        "conv_ctr",
                        "mref",
                        "part",
                        "sender_pref",
                        "embedding",
                    ]
                    .contains(t)
            }) {
                let have = columns(conn, table)?;
                if have.is_empty() {
                    return Err(MigrateError::SchemaMismatch(format!(
                        "table '{table}' is missing"
                    )));
                }
                if let Some(c) = cols.iter().find(|c| !have.iter().any(|h| h == *c)) {
                    return Err(MigrateError::SchemaMismatch(format!(
                        "table '{table}' lacks column {c}"
                    )));
                }
            }
            conn.execute_batch(&format!("PRAGMA user_version = {upto}"))?;
        }
        Ok(applied)
    };
    match run() {
        Ok(a) => {
            conn.execute_batch("COMMIT")?;
            Ok(a)
        }
        Err(e) => {
            let _ = conn.execute_batch("ROLLBACK");
            Err(e)
        }
    }
}

pub fn migrate(conn: &Connection) -> Result<Vec<i64>, MigrateError> {
    migrate_to(conn, LATEST)
}

/// The backup of a store about to be migrated: `VACUUM INTO` of both databases and a copy of `keys.json` (which lives in the
/// parent directory). Returns the backup directory.
pub fn backup_store(dir: &Path, now: i64) -> Result<PathBuf, MigrateError> {
    let bad = |e: &dyn std::fmt::Display| MigrateError::Backup(e.to_string());
    let to = dir.join(format!("backup-{now}"));
    std::fs::create_dir_all(&to).map_err(|e| bad(&e))?;
    for name in ["meta.db", "fts.db"] {
        let src = dir.join(name);
        if !src.is_file() {
            continue;
        }
        let c = Connection::open_with_flags(&src, OpenFlags::SQLITE_OPEN_READ_WRITE)
            .map_err(|e| bad(&e))?;
        c.execute("VACUUM INTO ?", [to.join(name).to_string_lossy().as_ref()])
            .map_err(|e| bad(&e))?;
    }
    if let Some(keys) = dir
        .parent()
        .map(|p| p.join("keys.json"))
        .filter(|p| p.is_file())
    {
        std::fs::copy(keys, to.join("keys.json")).map_err(|e| bad(&e))?;
    }
    Ok(to)
}

/// Migrate the store in `dir` (holding `meta.db`) to `LATEST`: invented copies only (marker file), backup first.
/// Returns the backup directory when a migration was needed.
pub fn migrate_store(dir: &Path, now: i64) -> Result<Option<PathBuf>, MigrateError> {
    if !dir.join(INVENTED_MARKER).is_file() {
        return Err(MigrateError::NotInvented);
    }
    let conn = Connection::open_with_flags(dir.join("meta.db"), OpenFlags::SQLITE_OPEN_READ_WRITE)?;
    conn.busy_timeout(std::time::Duration::from_secs(10))?;
    if version(&conn)? >= LATEST {
        return Ok(None);
    }
    let bak = backup_store(dir, now)?;
    migrate(&conn)?;
    Ok(Some(bak))
}

/// Opt-in maintenance: convert the databases of a store created before `auto_vacuum=INCREMENTAL` to it. SQLite can only
/// change the mode with a full `VACUUM`, which rewrites the file (needs about the file size again in free disk space and
/// an exclusive lock), so nothing calls this by itself. Invented copies only (marker file), like `migrate_store`; a real
/// store is converted with the Python command documented in `docs/dev/eri-mail.md` after a backup. Returns the files converted.
pub fn enable_incremental_vacuum(dir: &Path) -> Result<Vec<&'static str>, MigrateError> {
    if !dir.join(INVENTED_MARKER).is_file() {
        return Err(MigrateError::NotInvented);
    }
    let mut done = vec![];
    for name in ["meta.db", "fts.db"] {
        let path = dir.join(name);
        if !path.is_file() {
            continue;
        }
        let conn = Connection::open_with_flags(&path, OpenFlags::SQLITE_OPEN_READ_WRITE)?;
        conn.busy_timeout(std::time::Duration::from_secs(10))?;
        let mode: i64 = conn.query_row("PRAGMA auto_vacuum", [], |r| r.get(0))?;
        if mode == 2 {
            continue;
        }
        conn.execute_batch("PRAGMA auto_vacuum=INCREMENTAL; VACUUM;")?;
        done.push(name);
    }
    Ok(done)
}

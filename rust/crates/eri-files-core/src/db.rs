// SPDX-License-Identifier: MPL-2.0
//! The SQLite index. It holds NO file content: the tree on disk is the truth for bytes and
//! `eri-files rebuild` recreates every table that is not document metadata from the tree.
//! (Rust never runs DDL on the shared Postgres; this is the service's own private file.)

/// The schema version this build creates and understands. A database with a HIGHER version was
/// written by a newer build: opening it is refused (migrations are forward-only).
pub const SCHEMA_VERSION: i64 = 12;

pub const PRAGMAS: &str = "
PRAGMA journal_mode=WAL;
PRAGMA synchronous=FULL;
PRAGMA cache_size=-16384;
PRAGMA mmap_size=0;
PRAGMA temp_store=FILE;
PRAGMA busy_timeout=5000;
";

/// The version-1 schema, FROZEN: never edit it, add a numbered step to `MIGRATIONS` instead
/// (`CREATE TABLE IF NOT EXISTS` never adds a column to a table that already exists, and an index
/// on a new column would fail on a v1 database). A test pins its hash.
pub const SCHEMA_V1: &str = "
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

/// Forward-only migrations: `(version it brings the database to, statements)`. Every step runs
/// together with its version bump in ONE transaction, so a crash leaves the old or the new schema,
/// never a mix. Fresh databases run `SCHEMA_V1` and then every step.
pub const MIGRATIONS: &[(i64, &str)] = &[
    (2, MIGRATE_V2),
    (3, MIGRATE_V3),
    (4, MIGRATE_V4),
    (5, MIGRATE_V5),
    (6, MIGRATE_V6),
    (7, MIGRATE_V7),
    (8, MIGRATE_V8),
    (9, MIGRATE_V9),
    (10, MIGRATE_V10),
    (11, MIGRATE_V11),
    (12, MIGRATE_V12),
];

/// v2 (F1b): durable commit intents, the one-to-many RAG identity table, idempotent operation
/// results, out-of-band change reports.
const MIGRATE_V2: &str = "
-- the intent of a commit (spec 0991): everything recovery needs to decide old-or-new
ALTER TABLE pending ADD COLUMN item INTEGER;
ALTER TABLE pending ADD COLUMN item2 INTEGER;
ALTER TABLE pending ADD COLUMN old_hash BLOB;
ALTER TABLE pending ADD COLUMN new_hash BLOB;
ALTER TABLE pending ADD COLUMN new_size INTEGER;
ALTER TABLE pending ADD COLUMN version_rel TEXT;
ALTER TABLE pending ADD COLUMN trash_rel TEXT;
ALTER TABLE pending ADD COLUMN actor TEXT;
ALTER TABLE pending ADD COLUMN op_id TEXT;
ALTER TABLE pending ADD COLUMN op_fp TEXT;

-- one physical item can be indexed under several identities (owner namespaces, old and new hrefs)
CREATE TABLE doc_identity(
  id INTEGER PRIMARY KEY, item INTEGER NOT NULL, source TEXT NOT NULL, owner TEXT NOT NULL,
  href TEXT NOT NULL, scope TEXT NOT NULL DEFAULT '', state TEXT NOT NULL DEFAULT 'indexed',
  created INTEGER NOT NULL, updated INTEGER NOT NULL,
  UNIQUE(source, owner, href));
CREATE INDEX doc_identity_item ON doc_identity(item);
CREATE INDEX doc_identity_state ON doc_identity(source, state);
-- the old single column becomes one identity per item (source nextcloud, owner read from the href)
INSERT OR IGNORE INTO doc_identity(item,source,owner,href,scope,state,created,updated)
  SELECT i.id, 'nextcloud',
         CASE WHEN i.legacy_doc_id LIKE '/remote.php/dav/files/%'
              THEN substr(substr(i.legacy_doc_id,23), 1, instr(substr(i.legacy_doc_id,23)||'/','/')-1) ELSE '' END,
         i.legacy_doc_id, COALESCE((SELECT s.scope FROM space s WHERE s.id=i.space),''), 'indexed',
         CAST(strftime('%s','now') AS INTEGER), CAST(strftime('%s','now') AS INTEGER)
  FROM item i WHERE i.legacy_doc_id IS NOT NULL AND i.legacy_doc_id<>'';

-- retry of a mutation with the same operation id returns the stored result
CREATE TABLE op_result(
  space INTEGER NOT NULL, op_id TEXT NOT NULL, fingerprint TEXT NOT NULL, kind TEXT NOT NULL,
  item INTEGER, result TEXT NOT NULL, ts INTEGER NOT NULL, PRIMARY KEY(space, op_id)) WITHOUT ROWID;
CREATE INDEX op_result_ts ON op_result(ts);

-- something the index did not do itself: an out-of-band change, an intent recovery refused to guess
CREATE TABLE anomaly(
  id INTEGER PRIMARY KEY, space INTEGER NOT NULL, kind TEXT NOT NULL, path TEXT NOT NULL,
  item INTEGER, expected_hash BLOB, found_hash BLOB, detail TEXT NOT NULL DEFAULT '',
  ts INTEGER NOT NULL, resolved INTEGER NOT NULL DEFAULT 0);
CREATE INDEX anomaly_open ON anomaly(space, resolved);
";

/// v3 (F2): the key of the instant filename search. Filled by every statement that writes `name_key`
/// (same transaction as the journal row, so it cannot drift) and, for rows that predate it, by
/// `Store::reindex_names` right after the migration. The index is `(space, search_key)`, ordered, so a
/// search stops at its LIMIT instead of sorting every hit.
const MIGRATE_V3: &str = "
ALTER TABLE item ADD COLUMN search_key TEXT;
CREATE INDEX item_search ON item(space, search_key) WHERE deleted=0 AND search_key IS NOT NULL;
";

/// v4 (F4): who besides the owning scope may use a space, and advisory locks (spec 992.13, 992.16).
/// `space_member` is read on EVERY request (never cached), so removing a row revokes at once.
const MIGRATE_V4: &str = "
CREATE TABLE space_member(
  space INTEGER NOT NULL, member TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('read','write')),
  granted_by TEXT NOT NULL, ts INTEGER NOT NULL, PRIMARY KEY(space, member)) WITHOUT ROWID;
CREATE INDEX space_member_member ON space_member(member);
CREATE TABLE file_lock(
  id INTEGER PRIMARY KEY, space INTEGER NOT NULL, item INTEGER NOT NULL, owner TEXT NOT NULL,
  token TEXT NOT NULL UNIQUE, ts INTEGER NOT NULL, expires INTEGER NOT NULL);
CREATE UNIQUE INDEX file_lock_item ON file_lock(item);
CREATE INDEX file_lock_expires ON file_lock(expires);
";

/// v5 (sync): the deletion evidence that outlives the index. What proves a file was deleted on purpose (so a stale client
/// cannot bring it back) is its hash in a deleted item row or a replaced version; a rebuilt index starts with live items only,
/// so the rebuild copies those hashes from the index it replaces into this table (`Store::carry_over`), and `reconcile` reads it
/// next to the rows. Content hashes only: no name, no path, nothing to leak.
const MIGRATE_V5: &str = "
CREATE TABLE deleted_evidence(
  space INTEGER NOT NULL, hash BLOB NOT NULL, ts INTEGER NOT NULL, PRIMARY KEY(space, hash)) WITHOUT ROWID;
INSERT OR IGNORE INTO deleted_evidence(space,hash,ts)
  SELECT space, hash, 0 FROM item WHERE deleted<>0 AND hash IS NOT NULL;
INSERT OR IGNORE INTO deleted_evidence(space,hash,ts)
  SELECT space, hash, ts FROM version WHERE hash IS NOT NULL;
";

/// v6 (folder sharing, docs/dev/eri-files-folder-sharing.md): who may use ONE folder of a space, keyed by the folder's uid (so a
/// rename or a move keeps the grant). Read on every request, never cached. `journal.from_parent` is where a moved item came from: the
/// feed of a person who sees only a subtree needs it to tell "moved out of my folder" (a delete for them) from "moved elsewhere
/// outside". The index makes "the previous places of this item" a lookup. One-way: an older build refuses this database.
const MIGRATE_V6: &str = "
CREATE TABLE folder_member(
  space INTEGER NOT NULL, item_uid BLOB NOT NULL, member TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('read','write')), granted_by TEXT NOT NULL, ts INTEGER NOT NULL,
  PRIMARY KEY(space, item_uid, member)) WITHOUT ROWID;
CREATE INDEX folder_member_member ON folder_member(member);
ALTER TABLE journal ADD COLUMN from_parent INTEGER;
CREATE INDEX journal_item ON journal(item, seq);
";

/// v7 (folder admin): a folder grant can also carry the right to manage who else has the folder. One additive column, so the CHECK on
/// `role` stays as it is: an admin grant is `role='write'` with `admin=1` (the invariant is kept by `set_folder_member`). One-way, like
/// v6: an older build refuses this database.
const MIGRATE_V7: &str = "
ALTER TABLE folder_member ADD COLUMN admin INTEGER NOT NULL DEFAULT 0;
";

/// v8 (public links, docs/dev/eri-files-share-links.md): the index of the bundles published for people outside, and their
/// audit trail. The password hash lives only in the bundle's manifest, never here; the items are not listed (a snapshot is a copy).
/// One-way: an older build refuses this database.
const MIGRATE_V8: &str = "
CREATE TABLE share_link(
  id TEXT PRIMARY KEY, producer TEXT NOT NULL, owner TEXT NOT NULL, space INTEGER, title TEXT NOT NULL,
  created INTEGER NOT NULL, expires INTEGER NOT NULL,
  state TEXT NOT NULL CHECK(state IN ('active','revoked','expired')),
  bytes INTEGER NOT NULL, entries INTEGER NOT NULL, max_downloads INTEGER, mode TEXT NOT NULL, ended INTEGER,
  scan TEXT NOT NULL DEFAULT 'unscanned') WITHOUT ROWID;
CREATE INDEX share_link_owner ON share_link(owner, state);
CREATE INDEX share_link_expiry ON share_link(state, expires);
CREATE TABLE share_audit(ts INTEGER NOT NULL, id TEXT NOT NULL, actor TEXT NOT NULL, op TEXT NOT NULL, detail TEXT NOT NULL);
CREATE INDEX share_audit_id ON share_audit(id, ts);
";

/// v9 (invitations): who OWNS a device (so a person lists and revokes their own devices and nobody else's), whether it is read-only,
/// and `share_invite`: an OFFER of a space or a folder to a person, waiting for an answer. An offer gives NO access: it is not a grant.
/// Accepting it claims the offer with one UPDATE and then writes the ordinary `space_member` / `folder_member` row, so no access query ever
/// has to know about "pending". `basis` says what authority the offer was made on: `owner` (the space), or `folder` (an admin grant that can be
/// lost, so it is checked again when the offer is accepted). Additive; one-way, like v6 and v7: an older build refuses this database. Legacy devices get the first scope as
/// owner, which is what `Principal::subject` already is for them.
const MIGRATE_V9: &str = "
ALTER TABLE device ADD COLUMN owner TEXT;
ALTER TABLE device ADD COLUMN readonly INTEGER NOT NULL DEFAULT 0;
UPDATE device SET owner = CASE WHEN instr(scope,'+')>0 THEN substr(scope,1,instr(scope,'+')-1) ELSE scope END;
CREATE TABLE share_invite(
  id INTEGER PRIMARY KEY, space INTEGER NOT NULL, item_uid BLOB, member TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('read','write')), admin INTEGER NOT NULL DEFAULT 0,
  invited_by TEXT NOT NULL, basis TEXT NOT NULL DEFAULT 'owner', created INTEGER NOT NULL, expires INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','accepted','declined','revoked')),
  answered INTEGER);
CREATE INDEX share_invite_member ON share_invite(member, status);
CREATE UNIQUE INDEX share_invite_open ON share_invite(space, COALESCE(item_uid, x''), member) WHERE status='pending';
";

/// v10 (device expiry): a device credential stops working at `expires` (unix seconds; NULL = never, only for a row an older build wrote and
/// this one has not seen). Additive, one-way like v6..v9. Existing devices get the default lifetime counted from their creation (1 year,
/// 30 days for scope `all`), but never LESS than 30 days from the moment of the migration: the migration itself must not lock anybody out
/// (an old `all` device is already past its 30 days). `Store::devices_expiring` is the report of what runs out soon.
const MIGRATE_V10: &str = "
ALTER TABLE device ADD COLUMN expires INTEGER;
UPDATE device SET expires = max(
  created + CASE WHEN ('+'||scope||'+') LIKE '%+all+%' THEN 2592000 ELSE 31536000 END,
  CAST(strftime('%s','now') AS INTEGER) + 2592000);
";

/// v11 (public links): which items a link was made from, by the item's uid (so a rename or a move keeps it). A link is a COPY, so the
/// index never needed this; it is what lets a delete say "this file is also on N active public links". Links made before this version
/// have no rows and are not listed. Additive; one-way like v6..v10.
const MIGRATE_V11: &str = "
CREATE TABLE share_link_item(
  id TEXT NOT NULL, item_uid BLOB NOT NULL, PRIMARY KEY(id, item_uid)) WITHOUT ROWID;
CREATE INDEX share_link_item_uid ON share_link_item(item_uid);
";

/// v12 (SPEC 1011, the Projects space): which folder is a project's, links from a project folder to folders that live elsewhere, and a
/// person's favourites. None of it is a tree entry: a link names its target by `(space, item uid)` and grants nothing, and no table here is
/// read by the access checks. Additive; one-way like v6..v11. `eri-files rebuild` carries the rows over by space name (`Store::carry_over`).
const MIGRATE_V12: &str = "
CREATE TABLE project_folder(
  project_id TEXT PRIMARY KEY, space INTEGER NOT NULL, item_uid BLOB NOT NULL, created INTEGER NOT NULL) WITHOUT ROWID;
CREATE TABLE folder_link(
  id INTEGER PRIMARY KEY, space INTEGER NOT NULL, folder_uid BLOB NOT NULL,
  target_space INTEGER NOT NULL, target_uid BLOB NOT NULL, label TEXT NOT NULL, created_by TEXT NOT NULL, ts INTEGER NOT NULL,
  UNIQUE(space, folder_uid, target_space, target_uid));
CREATE INDEX folder_link_target ON folder_link(target_space, target_uid);
CREATE TABLE favourite(
  id INTEGER PRIMARY KEY, owner TEXT NOT NULL, target_space INTEGER NOT NULL, target_uid BLOB NOT NULL,
  label TEXT NOT NULL, ts INTEGER NOT NULL, UNIQUE(owner, target_space, target_uid));
";

/// Bring `conn` to `SCHEMA_VERSION`: creates a fresh database, upgrades an older one, refuses a newer
/// one. Idempotent: a second call does nothing.
pub fn migrate(conn: &mut rusqlite::Connection) -> crate::model::Result<i64> {
    use rusqlite::OptionalExtension;
    let has_meta: bool = conn.query_row(
        "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='meta'",
        [],
        |r| r.get::<_, i64>(0).map(|n| n > 0),
    )?;
    let mut cur: i64 = if has_meta {
        conn.query_row("SELECT v FROM meta WHERE k='schema_version'", [], |r| {
            r.get::<_, String>(0)
        })
        .optional()?
        .and_then(|v| v.parse().ok())
        .unwrap_or(1)
    } else {
        0
    };
    if cur > SCHEMA_VERSION {
        return Err(crate::model::Error::Other(format!(
            "the index was written by a newer ERI Files (schema {cur}, this build knows {SCHEMA_VERSION}): refusing to open it"
        )));
    }
    if cur == 0 {
        let tx = conn.transaction()?;
        tx.execute_batch(SCHEMA_V1)?;
        tx.execute(
            "INSERT OR REPLACE INTO meta(k,v) VALUES('schema_version','1')",
            [],
        )?;
        tx.commit()?;
        cur = 1;
    }
    for (v, sql) in MIGRATIONS {
        if *v > cur {
            let tx = conn.transaction()?;
            tx.execute_batch(sql)?;
            tx.execute(
                "INSERT OR REPLACE INTO meta(k,v) VALUES('schema_version',?1)",
                [v.to_string()],
            )?;
            tx.commit()?;
            cur = *v;
        }
    }
    Ok(cur)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// `SCHEMA_V1` is frozen: if this fails somebody edited it. Add a migration instead.
    #[test]
    fn schema_v1_is_frozen() {
        assert_eq!(
            blake3::hash(SCHEMA_V1.as_bytes()).to_hex().as_str(),
            "93606b1694b48558ad38351adf201a326f3e608ba67172dff01f9ab8e7bb9b74"
        );
    }

    fn v1_db() -> rusqlite::Connection {
        let c = rusqlite::Connection::open_in_memory().unwrap();
        c.execute_batch(SCHEMA_V1).unwrap();
        c.execute("INSERT INTO meta(k,v) VALUES('schema_version','1')", [])
            .unwrap();
        // a populated F1 database: a space, folders and files, one with a legacy RAG id, an F1 pending row
        c.execute_batch(
            "INSERT INTO space(id,name,kind,scope,volume,created,root_item) VALUES(1,'personal-alice','personal','alice','main',1,1);
             INSERT INTO item(id,uid,space,parent,name,name_key,is_dir) VALUES(1,x'00000000000000000000000000000001',1,0,'','',1);
             INSERT INTO item(id,uid,space,parent,name,name_key,is_dir,size,hash,legacy_doc_id)
               VALUES(2,x'00000000000000000000000000000002',1,1,'a.pdf','a.pdf',0,3,x'aa','/remote.php/dav/files/alice/Docs/a.pdf');
             INSERT INTO item(id,uid,space,parent,name,name_key,is_dir,size,hash,legacy_doc_id)
               VALUES(3,x'00000000000000000000000000000003',1,1,'b.pdf','b.pdf',0,3,x'bb','/remote.php/dav/files/bob/b.pdf');
             INSERT INTO item(id,uid,space,parent,name,name_key,is_dir,size,hash)
               VALUES(4,x'00000000000000000000000000000004',1,1,'c.txt','c.txt',0,1,x'cc');
             INSERT INTO journal(space,seq,item,op,ts,actor) VALUES(1,1,2,'create',1,'t');
             INSERT INTO pending(space,op,p1,ts) VALUES(1,'put','a.pdf',0);",
        )
        .unwrap();
        c
    }

    #[test]
    fn a_populated_v1_database_migrates_forward_and_keeps_its_data() {
        let mut c = v1_db();
        assert_eq!(migrate(&mut c).unwrap(), SCHEMA_VERSION);
        fn n(c: &rusqlite::Connection, sql: &str) -> i64 {
            c.query_row(sql, [], |r| r.get(0)).unwrap()
        }
        assert_eq!(n(&c, "SELECT count(*) FROM item"), 4);
        assert_eq!(n(&c, "SELECT count(*) FROM journal"), 1);
        assert_eq!(
            n(&c, "SELECT count(*) FROM pending"),
            1,
            "the F1 intent survives"
        );
        // the legacy column became one identity per item, owner read from the href
        assert_eq!(n(&c, "SELECT count(*) FROM doc_identity"), 2);
        let o: String = c
            .query_row("SELECT owner FROM doc_identity WHERE item=3", [], |r| {
                r.get(0)
            })
            .unwrap();
        assert_eq!(o, "bob");
        // the column stays (rollback of the binary keeps working)
        assert_eq!(
            n(
                &c,
                "SELECT count(*) FROM item WHERE legacy_doc_id IS NOT NULL"
            ),
            2
        );
        // new intent columns exist and are NULL on the old row
        assert_eq!(
            n(
                &c,
                "SELECT count(*) FROM pending WHERE new_hash IS NULL AND actor IS NULL"
            ),
            1
        );
        // reopening is a no-op
        assert_eq!(migrate(&mut c).unwrap(), SCHEMA_VERSION);
        assert_eq!(n(&c, "SELECT count(*) FROM doc_identity"), 2);
        let v: String = c
            .query_row("SELECT v FROM meta WHERE k='schema_version'", [], |r| {
                r.get(0)
            })
            .unwrap();
        assert_eq!(v, SCHEMA_VERSION.to_string());
    }

    #[test]
    fn v7_adds_the_admin_column_and_keeps_every_v6_grant_as_it_was() {
        let mut c = rusqlite::Connection::open_in_memory().unwrap();
        migrate(&mut c).unwrap();
        // build a v6 database by hand: drop the column and the v8/v9 tables the way an older build never had them
        c.execute_batch(
            "ALTER TABLE folder_member DROP COLUMN admin;
             DROP TABLE share_audit;
             DROP TABLE share_link;
             DROP TABLE share_invite; ALTER TABLE device DROP COLUMN owner; ALTER TABLE device DROP COLUMN readonly; ALTER TABLE device DROP COLUMN expires; DROP TABLE share_link_item; DROP TABLE project_folder; DROP TABLE folder_link; DROP TABLE favourite;
             INSERT INTO folder_member(space,item_uid,member,role,granted_by,ts) VALUES(1,x'00','bob','write','alice',5);
             UPDATE meta SET v='6' WHERE k='schema_version';",
        )
        .unwrap();
        assert_eq!(migrate(&mut c).unwrap(), SCHEMA_VERSION);
        let (role, admin): (String, i64) = c
            .query_row("SELECT role,admin FROM folder_member", [], |r| {
                Ok((r.get(0)?, r.get(1)?))
            })
            .unwrap();
        assert_eq!((role.as_str(), admin), ("write", 0));
        // the CHECK of v6 still refuses an unknown role: admin is stored as write + the flag
        assert!(
            c.execute(
                "INSERT INTO folder_member(space,item_uid,member,role,granted_by,ts) VALUES(1,x'01','bob','admin','a',1)",
                []
            )
            .is_err()
        );
    }

    #[test]
    fn a_fresh_database_reaches_the_same_schema_as_a_migrated_one() {
        let mut fresh = rusqlite::Connection::open_in_memory().unwrap();
        migrate(&mut fresh).unwrap();
        let mut old = v1_db();
        migrate(&mut old).unwrap();
        let cols = |c: &rusqlite::Connection| -> Vec<String> {
            let mut st = c
                .prepare("SELECT m.name||'.'||p.name FROM sqlite_master m, pragma_table_info(m.name) p WHERE m.type='table' ORDER BY 1")
                .unwrap();
            st.query_map([], |r| r.get(0))
                .unwrap()
                .map(Result::unwrap)
                .collect()
        };
        assert_eq!(cols(&fresh), cols(&old));
    }

    #[test]
    fn a_newer_database_is_refused_not_downgraded() {
        let mut c = v1_db();
        c.execute("UPDATE meta SET v='99' WHERE k='schema_version'", [])
            .unwrap();
        assert!(migrate(&mut c).is_err());
    }

    #[test]
    fn a_failing_step_rolls_back_whole() {
        let mut c = v1_db();
        // sabotage: a table the step wants to create already exists
        c.execute_batch("CREATE TABLE anomaly(x)").unwrap();
        assert!(migrate(&mut c).is_err());
        let v: String = c
            .query_row("SELECT v FROM meta WHERE k='schema_version'", [], |r| {
                r.get(0)
            })
            .unwrap();
        assert_eq!(v, "1");
        let cols: i64 = c
            .query_row(
                "SELECT count(*) FROM pragma_table_info('pending') WHERE name='new_hash'",
                [],
                |r| r.get(0),
            )
            .unwrap();
        assert_eq!(cols, 0, "ALTERs rolled back with the failed step");
    }

    #[test]
    fn v9_gives_old_devices_their_first_scope_as_owner_and_adds_the_offers_table() {
        let mut c = rusqlite::Connection::open_in_memory().unwrap();
        migrate(&mut c).unwrap();
        c.execute_batch(
            "DROP TABLE share_invite; ALTER TABLE device DROP COLUMN owner; ALTER TABLE device DROP COLUMN readonly; ALTER TABLE device DROP COLUMN expires; DROP TABLE share_link_item; DROP TABLE project_folder; DROP TABLE folder_link; DROP TABLE favourite;
             INSERT INTO device(name,scope,token_hash,created) VALUES('a','alice+family',x'01',1),('b','bob',x'02',1),('c','all',x'03',1);
             UPDATE meta SET v='8' WHERE k='schema_version';",
        )
        .unwrap();
        assert_eq!(migrate(&mut c).unwrap(), SCHEMA_VERSION);
        let owners: Vec<(String, i64)> = c
            .prepare("SELECT owner,readonly FROM device ORDER BY id")
            .unwrap()
            .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))
            .unwrap()
            .map(Result::unwrap)
            .collect();
        assert_eq!(
            owners,
            vec![("alice".into(), 0), ("bob".into(), 0), ("all".into(), 0)]
        );
        c.execute("INSERT INTO share_invite(space,member,role,invited_by,created,expires) VALUES(1,'bob','read','alice',1,2)", []).unwrap();
        // one open offer per (space, folder, person)
        assert!(c.execute("INSERT INTO share_invite(space,member,role,invited_by,created,expires) VALUES(1,'bob','write','alice',1,2)", []).is_err());
        assert!(c.execute("INSERT INTO share_invite(space,item_uid,member,role,invited_by,created,expires) VALUES(1,x'05','bob','write','alice',1,2)", []).is_ok());
    }

    #[test]
    fn v10_gives_old_devices_an_expiry_without_expiring_any_of_them() {
        let mut c = rusqlite::Connection::open_in_memory().unwrap();
        migrate(&mut c).unwrap();
        c.execute_batch(
            "ALTER TABLE device DROP COLUMN expires; DROP TABLE share_link_item; DROP TABLE project_folder; DROP TABLE folder_link; DROP TABLE favourite;
             INSERT INTO device(name,scope,token_hash,created) VALUES('a','alice',x'01',1),('b','bob+all',x'02',1),('c','alice',x'03',strftime('%s','now'));
             UPDATE meta SET v='9' WHERE k='schema_version';",
        )
        .unwrap();
        assert_eq!(migrate(&mut c).unwrap(), SCHEMA_VERSION);
        let now: i64 = c
            .query_row("SELECT CAST(strftime('%s','now') AS INTEGER)", [], |r| {
                r.get(0)
            })
            .unwrap();
        let exp: Vec<i64> = c
            .prepare("SELECT expires FROM device ORDER BY id")
            .unwrap()
            .query_map([], |r| r.get(0))
            .unwrap()
            .map(Result::unwrap)
            .collect();
        // a device from the distant past is NOT expired by the migration: it has at least 30 days
        assert!(exp[0] >= now + 2_592_000 - 5 && exp[1] >= now + 2_592_000 - 5);
        // a fresh one gets the full year
        assert!(exp[2] >= now + 31_536_000 - 5);
    }
}

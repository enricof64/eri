// SPDX-License-Identifier: MPL-2.0
//! The writer of a per-mailbox store: creation, `upsert` with conversation grouping (`threads`), the conversation index
//! (`conv`, `conv_ctr`) and the search index. A port of `MailStore.__init__`/`upsert`/`_refresh_conv`/`_index` of the oracle, with the
//! same statements in the same order (so conversation rows get the same `crow`). Schema creation is DDL under the approved exception
//! (see `schema`): in this slice it is reachable from tests and fixtures only, never from `serve`.

use crate::crypto::{self, MasterKey};
use crate::schema;
use crate::threads::{self, Lookup, PlaceIn};
use rusqlite::{Connection, OptionalExtension, params, params_from_iter, types::Value as Sql};
use serde_json::json;
use std::collections::BTreeSet;
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
use std::path::{Path, PathBuf};

#[derive(Debug, Clone, Default)]
pub struct Attachment {
    pub id: String,
    pub name: String,
    pub size: i64,
    pub mime: String,
}

/// What a store row needs (the oracle's `Envelope`, dates already in Unix seconds).
#[derive(Debug, Clone, Default)]
pub struct Envelope {
    pub id: String,
    pub thread_id: String,
    pub from_name: String,
    pub from_addr: String,
    pub to: Vec<String>,
    pub cc: Vec<String>,
    pub subject: String,
    pub snippet: String,
    pub date: i64,
    pub seen: bool,
    pub flagged: bool,
    pub has_attachment: bool,
    pub attachments: Vec<Attachment>,
    pub containers: Vec<String>,
    pub size: i64,
    pub message_id: String,
    pub in_reply_to: String,
    pub list_id: String,
    pub references: Vec<String>,
}

/// `(label, confidence, reason, layer)`.
pub type Verdict = (String, f64, String, i64);

pub struct Writer {
    pub meta: Connection,
    pub fts: Connection,
    key: Vec<u8>,
    mailbox: String,
    own: BTreeSet<String>,
    pub dir: PathBuf,
}

fn private_dir(p: &Path) -> std::io::Result<()> {
    std::fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(p)
}

fn write_private(p: &Path, bytes: &[u8]) -> std::io::Result<()> {
    use std::io::Write;
    let tmp = p.with_extension("tmp");
    let mut f = std::fs::OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(true)
        .mode(0o600)
        .open(&tmp)?;
    f.write_all(bytes)?;
    std::fs::rename(tmp, p)
}

fn err<E: std::fmt::Display>(e: E) -> String {
    e.to_string()
}

impl Writer {
    /// Create (or open) the store of `person`/`mailbox` under `base`, migrated to the latest schema. `own` are the mailbox's own
    /// addresses (they are left out of the correspondents and mark a message as the owner's).
    pub fn create(
        base: &Path,
        master: &MasterKey,
        person: &str,
        mailbox: &str,
        own: &[String],
    ) -> Result<Writer, String> {
        // An EXISTING store is never created or migrated here: below the latest schema it goes through
        // `schema::migrate_store` (marker + backup), and a mailbox without a data key is not given one behind its back.
        if let Some(dir) =
            crate::store::mailbox_dir(base, person, mailbox).filter(|d| d.join("meta.db").is_file())
        {
            let c = Connection::open_with_flags(
                dir.join("meta.db"),
                rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY,
            )
            .map_err(err)?;
            if schema::version(&c).map_err(err)? < schema::LATEST {
                return Err("the store is below the latest schema: migrate it with schema::migrate_store (invented copies only)".into());
            }
            let has_key = dir
                .parent()
                .map(|p| p.join("keys.json"))
                .and_then(|p| std::fs::read_to_string(p).ok())
                .and_then(|t| serde_json::from_str::<serde_json::Value>(&t).ok())
                .is_some_and(|d| d["mailboxes"][mailbox].is_string());
            if !has_key {
                return Err("the store has no data key for this mailbox".into());
            }
        }
        private_dir(base).map_err(err)?;
        let salt_path = base.join("store.salt");
        let salt = match std::fs::read(&salt_path) {
            Ok(s) if s.len() >= 16 => s,
            _ => {
                let s = crypto::random_bytes(32).map_err(|_| "no randomness")?;
                write_private(&salt_path, &s).map_err(err)?;
                s
            }
        };
        let pdir = base.join(crypto::opaque_name(&salt, "person", person));
        let dir = pdir.join(crypto::opaque_name(
            &salt,
            "mailbox",
            &format!("{person}|{mailbox}"),
        ));
        private_dir(&dir).map_err(err)?;
        // the data key of the mailbox, created on first use
        let keys_path = pdir.join("keys.json");
        let mut doc: serde_json::Value = std::fs::read_to_string(&keys_path)
            .ok()
            .and_then(|t| serde_json::from_str(&t).ok())
            .unwrap_or_else(|| json!({"key_id": master.key_id, "mailboxes": {}}));
        if doc["key_id"].as_str() != Some(master.key_id.as_str()) {
            return Err("the key file is not the one that protected this store".into());
        }
        let key = match doc["mailboxes"][mailbox].as_str() {
            Some(w) => {
                let w = base64::Engine::decode(&base64::engine::general_purpose::STANDARD, w)
                    .map_err(err)?;
                master
                    .unwrap(mailbox, &w)
                    .map_err(|_| "the stored data key cannot be opened")?
            }
            None => {
                let (wrapped, plain) = master.new_data_key(mailbox).map_err(|_| "no randomness")?;
                doc["mailboxes"][mailbox] = json!(base64::Engine::encode(
                    &base64::engine::general_purpose::STANDARD,
                    wrapped
                ));
                write_private(&keys_path, doc.to_string().as_bytes()).map_err(err)?;
                plain
            }
        };
        let meta = Connection::open(dir.join("meta.db")).map_err(err)?;
        meta.busy_timeout(std::time::Duration::from_secs(10))
            .map_err(err)?;
        // before anything is created: free pages are given back by `PRAGMA incremental_vacuum`, instead of the file only
        // ever growing. A no-op on an existing database (see `schema::enable_incremental_vacuum` for the opt-in conversion).
        meta.execute_batch("PRAGMA auto_vacuum=INCREMENTAL")
            .map_err(err)?;
        let _: String = meta
            .query_row("PRAGMA journal_mode=WAL", [], |r| r.get(0))
            .map_err(err)?;
        schema::migrate(&meta).map_err(err)?;
        let fts = Connection::open(dir.join("fts.db")).map_err(err)?;
        fts.execute_batch("PRAGMA auto_vacuum=INCREMENTAL")
            .map_err(err)?;
        let _: String = fts
            .query_row("PRAGMA journal_mode=WAL", [], |r| r.get(0))
            .map_err(err)?;
        let old_cols: Vec<String> = fts
            .prepare("PRAGMA table_info(fts)")
            .and_then(|mut s| s.query_map([], |r| r.get::<_, String>(1))?.collect())
            .map_err(err)?;
        // An index from before the recipients column is derived data: drop it, like the Python oracle does, and say so in the
        // state (`fts_rcpt` = 0: `to:` is answered by the provider, the status shows `rebuilding`) until `reindex` fills it.
        let predates_rcpt = !old_cols.is_empty() && !old_cols.iter().any(|c| c == "rcpt");
        if predates_rcpt {
            fts.execute_batch("DROP TABLE fts").map_err(err)?;
        }
        let fresh = fts
            .prepare("PRAGMA table_info(fts)")
            .and_then(|mut s| {
                s.query_map([], |r| r.get::<_, String>(1))?
                    .collect::<Result<Vec<_>, _>>()
            })
            .map_err(err)?
            .is_empty();
        fts.execute_batch(schema::FTS_DDL).map_err(err)?;
        let w = Writer {
            meta,
            fts,
            own: own
                .iter()
                .filter(|a| !a.is_empty())
                .map(|a| crypto::mac(&key, a))
                .collect(),
            key,
            mailbox: mailbox.to_string(),
            dir,
        };
        if predates_rcpt {
            w.set_state("fts_rcpt", "0").map_err(err)?;
        } else if fresh && w.state("fts_rcpt").is_empty() {
            let n: i64 = w
                .meta
                .query_row("SELECT COUNT(*) FROM message", [], |r| r.get(0))
                .map_err(err)?;
            w.set_state("fts_rcpt", if n == 0 { "1" } else { "0" })
                .map_err(err)?;
        }
        Ok(w)
    }

    pub fn state(&self, k: &str) -> String {
        self.meta
            .query_row("SELECT v FROM state WHERE k=?", [k], |r| r.get(0))
            .unwrap_or_default()
    }

    pub fn set_state(&self, k: &str, v: &str) -> rusqlite::Result<()> {
        self.meta.execute(
            "INSERT INTO state(k, v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
            [k, v],
        )?;
        Ok(())
    }

    fn people(&self, e: &Envelope) -> Vec<String> {
        let mut out: Vec<String> = vec![];
        for a in std::iter::once(&e.from_addr)
            .chain(e.to.iter().take(30))
            .chain(e.cc.iter().take(30))
        {
            if !a.is_empty() {
                let h = crypto::mac(&self.key, a);
                if !self.own.contains(&h) && !out.contains(&h) {
                    out.push(h);
                }
            }
        }
        out
    }

    /// Insert or refresh one message and return its row. Same two commits as the oracle (rows, then the index).
    pub fn upsert(&self, e: &Envelope, verdict: Option<&Verdict>) -> Result<i64, String> {
        let (label, conf, reason, layer) =
            verdict
                .cloned()
                .unwrap_or(("unknown".into(), 0.0, "no_signal".into(), 1));
        let ts = e.date;
        let sender = crypto::mac(&self.key, &e.from_addr);
        let match_key = if e.message_id.is_empty() {
            String::new()
        } else {
            crypto::mac(&self.key, &format!("{}|{}|{}", e.message_id, e.size, ts))
        };
        let enc = json!({"fn": e.from_name, "fa": e.from_addr, "to": e.to.iter().take(30).collect::<Vec<_>>(),
            "cc": e.cc.iter().take(30).collect::<Vec<_>>(), "s": e.subject, "sn": e.snippet, "mi": e.message_id, "ir": e.in_reply_to,
            "li": e.list_id, "at": e.attachments.iter().take(50).map(|a| json!({"id": a.id, "n": a.name, "z": a.size, "m": a.mime})).collect::<Vec<_>>()});
        let own = i64::from(self.own.contains(&sender));
        let c = &self.meta;
        let mut row: Option<(i64, String)> = c
            .query_row("SELECT row, ckey FROM message WHERE mid=?", [&e.id], |r| {
                Ok((r.get(0)?, r.get(1)?))
            })
            .optional()
            .map_err(err)?;
        if row.is_none() && !match_key.is_empty() {
            let old: Option<(i64, String, String)> = c
                .query_row(
                    "SELECT row, mid, ckey FROM message WHERE match_key=?",
                    [&match_key],
                    |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
                )
                .optional()
                .map_err(err)?;
            if let Some((r, mid, ck)) = old
                && mid.split('.').next() == e.id.split('.').next()
            {
                row = Some((r, ck));
            }
        }
        let gmail = e.id.starts_with("g:");
        let mh = if e.message_id.is_empty() {
            String::new()
        } else {
            crypto::mac(&self.key, &e.message_id)
        };
        let ns = threads::norm_subject(&e.subject);
        let sh = if ns.is_empty() {
            String::new()
        } else {
            crypto::mac(&self.key, &ns)
        };
        let refs_src = e.references.join(" ");
        let refs: Vec<String> = threads::message_ids(&[&e.in_reply_to, &refs_src])
            .iter()
            .map(|r| crypto::mac(&self.key, r))
            .collect();
        let people = self.people(e);
        let old_key = row.as_ref().map(|r| r.1.clone()).unwrap_or_default();
        let pl = if row.is_some() && !old_key.is_empty() && !gmail {
            threads::Placement {
                key: old_key.clone(),
                merge: vec![],
            }
        } else {
            let fallback = crypto::mac(&self.key, &e.id);
            threads::place(
                &PlaceIn {
                    provider_thread: &e.thread_id,
                    is_gmail: gmail,
                    own_hash: &mh,
                    ref_hashes: &refs,
                    subject: &e.subject,
                    ts,
                    people: &people,
                    fallback_id_hash: &fallback,
                    subject_hash: &sh,
                },
                &StoreLookup(c),
            )
        };
        let ckey = pl.key.clone();
        let sealed = crypto::seal(&self.key, &self.mailbox, &e.id, enc.to_string().as_bytes())
            .map_err(|_| "seal")?;
        let tx = c.unchecked_transaction().map_err(err)?;
        let rid = if let Some((rid, _)) = row {
            c.execute(
                "UPDATE message SET mid=?, thread=?, date=?, seen=?, flagged=?, has_att=?, size=?, own=?, label=?, conf=?, reason=?, layer=?, sender_hash=?, match_key=?, enc=?, ckey=?, mhash=?, shash=? WHERE row=?",
                params![e.id, e.thread_id, ts, e.seen, e.flagged, e.has_attachment, e.size, own, label, conf, reason, layer, sender, match_key, sealed, ckey, mh, sh, rid],
            )
            .map_err(err)?;
            rid
        } else {
            c.execute(
                "INSERT INTO message(mid, thread, date, seen, flagged, has_att, size, own, label, conf, reason, layer, sender_hash, match_key, enc, ckey, mhash, shash) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                params![e.id, e.thread_id, ts, e.seen, e.flagged, e.has_attachment, e.size, own, label, conf, reason, layer, sender, match_key, sealed, ckey, mh, sh],
            )
            .map_err(err)?;
            c.last_insert_rowid()
        };
        c.execute("DELETE FROM membership WHERE row=?", [rid])
            .map_err(err)?;
        for x in e.containers.iter().take(50) {
            c.execute(
                "INSERT OR IGNORE INTO membership(row, container) VALUES (?,?)",
                params![rid, x],
            )
            .map_err(err)?;
        }
        c.execute("DELETE FROM mref WHERE row=?", [rid])
            .map_err(err)?;
        c.execute("DELETE FROM part WHERE row=?", [rid])
            .map_err(err)?;
        for h in &refs {
            c.execute(
                "INSERT OR IGNORE INTO mref(row, h) VALUES (?,?)",
                params![rid, h],
            )
            .map_err(err)?;
        }
        for h in &people {
            c.execute(
                "INSERT OR IGNORE INTO part(row, h) VALUES (?,?)",
                params![rid, h],
            )
            .map_err(err)?;
        }
        let mut touched: Vec<String> = vec![ckey.clone()];
        if !old_key.is_empty() && old_key != ckey {
            touched.push(old_key);
        }
        for k in &pl.merge {
            c.execute("UPDATE message SET ckey=? WHERE ckey=?", params![ckey, k])
                .map_err(err)?;
            c.execute(
                "DELETE FROM conv_ctr WHERE crow IN (SELECT crow FROM conv WHERE ckey=?)",
                [k],
            )
            .map_err(err)?;
            c.execute("DELETE FROM conv WHERE ckey=?", [k])
                .map_err(err)?;
        }
        for k in &touched {
            self.refresh_conv(k).map_err(err)?;
        }
        tx.commit().map_err(err)?;
        self.index(rid, e).map_err(err)?;
        Ok(rid)
    }

    fn index(&self, rid: i64, e: &Envelope) -> rusqlite::Result<()> {
        let tx = self.fts.unchecked_transaction()?;
        self.fts.execute("DELETE FROM fts WHERE rowid=?", [rid])?;
        let atts = e
            .attachments
            .iter()
            .map(|a| a.name.as_str())
            .collect::<Vec<_>>()
            .join(" ");
        let rcpt =
            e.to.iter()
                .take(30)
                .chain(e.cc.iter().take(30))
                .cloned()
                .collect::<Vec<_>>()
                .join(" ");
        self.fts.execute(
            "INSERT INTO fts(rowid, subject, sender, snippet, atts, rcpt) VALUES (?,?,?,?,?,?)",
            params![
                rid,
                e.subject,
                format!("{} {}", e.from_name, e.from_addr),
                e.snippet,
                atts,
                rcpt
            ],
        )?;
        tx.commit()
    }

    /// Recompute one conversation row (and its containers) from its messages; delete it when none are left. Keeps the snooze state.
    fn refresh_conv(&self, ckey: &str) -> rusqlite::Result<()> {
        let c = &self.meta;
        type R = (i64, i64, i64, i64, i64, i64, String, String);
        let rows: Vec<R> = c
            .prepare("SELECT row, date, seen, flagged, has_att, own, label, sender_hash FROM message WHERE ckey=? ORDER BY date, row")?
            .query_map([ckey], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?, r.get(5)?, r.get(6)?, r.get(7)?)))?
            .collect::<Result<_, _>>()?;
        let old: Option<i64> = c
            .query_row("SELECT crow FROM conv WHERE ckey=?", [ckey], |r| r.get(0))
            .optional()?;
        let (Some(first), Some(last)) = (rows.first(), rows.last()) else {
            if let Some(o) = old {
                c.execute("DELETE FROM conv_ctr WHERE crow=?", [o])?;
                c.execute("DELETE FROM conv WHERE crow=?", [o])?;
            }
            return Ok(());
        };
        let n = rows.len() as i64;
        let unread = rows.iter().filter(|r| r.2 == 0).count() as i64;
        let flagged: i64 = rows.iter().map(|r| r.3).sum();
        let att: i64 = rows.iter().map(|r| r.4).sum();
        let crow = match old {
            None => {
                c.execute(
                    "INSERT INTO conv(ckey, last_date, first_date, last_row, n, unread, flagged, att, last_label, last_sender_hash, own_last) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    params![ckey, last.1, first.1, last.0, n, unread, flagged, att, last.6, last.7, last.5],
                )?;
                c.last_insert_rowid()
            }
            Some(o) => {
                c.execute(
                    "UPDATE conv SET last_date=?, first_date=?, last_row=?, n=?, unread=?, flagged=?, att=?, last_label=?, last_sender_hash=?, own_last=? WHERE crow=?",
                    params![last.1, first.1, last.0, n, unread, flagged, att, last.6, last.7, last.5, o],
                )?;
                o
            }
        };
        c.execute("DELETE FROM conv_ctr WHERE crow=?", [crow])?;
        c.execute(
            "INSERT OR IGNORE INTO conv_ctr(crow, container, last_date) SELECT DISTINCT ?, ms.container, ? FROM membership ms JOIN message m ON m.row=ms.row WHERE m.ckey=?",
            params![crow, last.1, ckey],
        )?;
        Ok(())
    }

    /// `ckey` of every message, by mid (tests: the partition into conversations).
    pub fn partition(&self) -> Vec<(String, String)> {
        let Ok(mut st) = self
            .meta
            .prepare("SELECT mid, ckey FROM message ORDER BY row")
        else {
            return vec![];
        };
        st.query_map([], |r| Ok((r.get(0)?, r.get(1)?)))
            .map(|it| it.filter_map(Result::ok).collect())
            .unwrap_or_default()
    }
}

struct StoreLookup<'a>(&'a Connection);

fn marks(n: usize) -> String {
    vec!["?"; n].join(",")
}

impl Lookup for StoreLookup<'_> {
    fn keys_of_msgids(&self, hashes: &[String]) -> BTreeSet<String> {
        if hashes.is_empty() {
            return BTreeSet::new();
        }
        let sql = format!(
            "SELECT DISTINCT ckey FROM message WHERE mhash IN ({}) AND ckey<>''",
            marks(hashes.len())
        );
        self.0
            .prepare(&sql)
            .and_then(|mut s| {
                s.query_map(params_from_iter(hashes.iter()), |r| r.get(0))?
                    .collect()
            })
            .unwrap_or_default()
    }

    fn keys_citing(&self, own_hash: &str) -> BTreeSet<String> {
        self.0
            .prepare("SELECT DISTINCT m.ckey FROM mref r JOIN message m ON m.row=r.row WHERE r.h=? AND m.ckey<>''")
            .and_then(|mut s| s.query_map([own_hash], |r| r.get(0))?.collect())
            .unwrap_or_default()
    }

    fn keys_by_subject(
        &self,
        subject_hash: &str,
        ts: i64,
        window_s: i64,
        people: &[String],
    ) -> BTreeSet<String> {
        if people.is_empty() {
            return BTreeSet::new();
        }
        let sql = format!(
            "SELECT DISTINCT m.ckey FROM message m WHERE m.shash=? AND m.date BETWEEN ? AND ? AND m.ckey<>'' AND EXISTS (SELECT 1 FROM part p WHERE p.row=m.row AND p.h IN ({})) LIMIT 8",
            marks(people.len())
        );
        let mut args: Vec<Sql> = vec![
            Sql::Text(subject_hash.into()),
            Sql::Integer(ts - window_s),
            Sql::Integer(ts + window_s),
        ];
        args.extend(people.iter().map(|p| Sql::Text(p.clone())));
        self.0
            .prepare(&sql)
            .and_then(|mut s| {
                s.query_map(params_from_iter(args.iter()), |r| r.get(0))?
                    .collect()
            })
            .unwrap_or_default()
    }
}

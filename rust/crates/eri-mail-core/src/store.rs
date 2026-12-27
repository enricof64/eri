// SPDX-License-Identifier: MPL-2.0
//! One mailbox's store, opened READ-ONLY. The file format is that of `brain-assist/assist/mailclient/store.py` at schema v2
//! (`PRAGMA user_version = 2`: base + conversations). A store below v2 is refused (`OpenError::TooOld`): the migration belongs to
//! the writer slice, and only on invented copies until the real stores are cleared (docs/dev/eri-mail.md).
//! Every SQL string below is the oracle's, copied 1:1. No statement here writes.

use crate::crypto::{self, MasterKey};
use crate::time::ts_iso;
use rusqlite::types::Value as Sql;
use rusqlite::{Connection, OpenFlags, params_from_iter};
use serde_json::{Value, json};
use std::path::{Path, PathBuf};

pub const SCHEMA_VERSION: i64 = 2;
pub const VIEWS: [&str; 10] = [
    "people",
    "needs_reply",
    "transactional",
    "notification",
    "newsletter",
    "promo",
    "spam",
    "unknown",
    "attachments",
    "unread",
];
const LABEL_VIEWS: [&str; 7] = [
    "people",
    "transactional",
    "notification",
    "newsletter",
    "promo",
    "spam",
    "unknown",
];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum OpenError {
    /// No `meta.db` for this mailbox: reason `no_store`.
    NoStore,
    /// Key file, key table or database cannot be read: reason `store_unavailable`.
    Unavailable,
    /// `user_version` below 2: reason `store_unavailable` (the reader never migrates).
    TooOld,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Snooze {
    Hide,
    Only,
    Include,
}

#[derive(Debug, Clone)]
pub struct ListFilter {
    pub container: Option<String>,
    pub labels: Vec<String>,
    pub unread: bool,
    pub starred: bool,
    pub has_att: bool,
    pub after: Option<i64>,
    pub before: Option<i64>,
    pub view: Option<String>,
    pub snoozed: Snooze,
    pub now: i64,
}

#[derive(Debug, Clone)]
pub struct ConvRow {
    pub crow: i64,
    pub ckey: String,
    pub last_date: i64,
    pub first_date: i64,
    pub last_row: i64,
    pub n: i64,
    pub unread: i64,
    pub flagged: i64,
    pub att: i64,
    pub last_label: String,
    pub last_sender_hash: String,
    pub own_last: i64,
    pub snooze_until: i64,
}

struct MsgRow {
    row: i64,
    mid: String,
    thread: String,
    date: i64,
    seen: i64,
    flagged: i64,
    has_att: i64,
    size: i64,
    label: String,
    reason: String,
    layer: i64,
    enc: Vec<u8>,
}

pub struct ReadStore {
    meta: Connection,
    dir: PathBuf,
    /// `fts.db` is attached read-only to `meta` as `f` (the oracle does the same, so one statement can join both).
    fts_present: bool,
    key: Vec<u8>,
    mailbox: String,
}

/// `<base>/<opaque person>/<opaque person|mailbox>`; `None` when the store has no salt yet.
pub fn mailbox_dir(base: &Path, person: &str, mailbox: &str) -> Option<PathBuf> {
    let salt = std::fs::read(base.join("store.salt"))
        .ok()
        .filter(|s| s.len() >= 16)?;
    Some(
        base.join(crypto::opaque_name(&salt, "person", person))
            .join(crypto::opaque_name(
                &salt,
                "mailbox",
                &format!("{person}|{mailbox}"),
            )),
    )
}

fn ro() -> OpenFlags {
    OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX | OpenFlags::SQLITE_OPEN_URI
}

impl ReadStore {
    pub fn open(
        base: &Path,
        master: &MasterKey,
        person: &str,
        mailbox: &str,
    ) -> Result<ReadStore, OpenError> {
        let dir = mailbox_dir(base, person, mailbox).ok_or(OpenError::NoStore)?;
        if !dir.join("meta.db").is_file() {
            return Err(OpenError::NoStore);
        }
        let keys_path = dir
            .parent()
            .ok_or(OpenError::Unavailable)?
            .join("keys.json");
        let keys: Value = std::fs::read_to_string(keys_path)
            .ok()
            .and_then(|t| serde_json::from_str(&t).ok())
            .ok_or(OpenError::Unavailable)?;
        if keys["key_id"].as_str() != Some(master.key_id.as_str()) {
            return Err(OpenError::Unavailable);
        }
        let wrapped = keys["mailboxes"][mailbox]
            .as_str()
            .ok_or(OpenError::Unavailable)?;
        let wrapped = base64::Engine::decode(&base64::engine::general_purpose::STANDARD, wrapped)
            .map_err(|_| OpenError::Unavailable)?;
        let key = master
            .unwrap(mailbox, &wrapped)
            .map_err(|_| OpenError::Unavailable)?;
        let meta = Connection::open_with_flags(dir.join("meta.db"), ro())
            .map_err(|_| OpenError::Unavailable)?;
        let version: i64 = meta
            .query_row("PRAGMA user_version", [], |r| r.get(0))
            .map_err(|_| OpenError::Unavailable)?;
        if version < SCHEMA_VERSION {
            return Err(OpenError::TooOld);
        }
        let fts_path = dir.join("fts.db");
        let fts_present = fts_path.is_file()
            && meta
                .execute(
                    "ATTACH DATABASE ? AS f",
                    [format!("file:{}?mode=ro", fts_path.display())],
                )
                .is_ok()
            && meta
                .query_row("SELECT count(*) FROM f.sqlite_master", [], |r| {
                    r.get::<_, i64>(0)
                })
                .is_ok();
        Ok(ReadStore {
            meta,
            dir,
            fts_present,
            key,
            mailbox: mailbox.to_string(),
        })
    }

    fn state(&self, k: &str) -> String {
        self.meta
            .query_row("SELECT v FROM state WHERE k=?", [k], |r| {
                r.get::<_, String>(0)
            })
            .unwrap_or_default()
    }

    /// `to:` can be answered by the index (state `fts_rcpt` = 1).
    pub fn to_indexed(&self) -> bool {
        self.fts_present && self.state("fts_rcpt") == "1"
    }

    pub fn has_fts(&self) -> bool {
        self.fts_present
    }

    /// `{complete, stored, oldest, gaps, sync_gaps, sync_gap_reasons}` (service.coverage_of).
    pub fn coverage(&self) -> Value {
        let (n, lo): (i64, Option<i64>) = self
            .meta
            .query_row(
                "SELECT COUNT(*), MIN(NULLIF(date,0)) FROM message",
                [],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )
            .unwrap_or((0, None));
        let gaps = self.state("archive_gaps").parse::<i64>().unwrap_or(0);
        let sync_gaps = self.state("sync_gaps").parse::<i64>().unwrap_or(0);
        // `gap_reasons` is a JSON object kept by the sync (Gmail 403 isolation); anything else reads as no reasons, as the oracle's `_json`
        let reasons = serde_json::from_str::<Value>(&self.state("gap_reasons"))
            .ok()
            .filter(Value::is_object)
            .unwrap_or_else(|| json!({}));
        json!({"complete": self.state("archive_done") == "1", "stored": n, "oldest": lo.map(ts_iso), "gaps": gaps,
               "sync_gaps": sync_gaps, "sync_gap_reasons": reasons})
    }

    fn open_row(&self, mid: &str, enc: &[u8]) -> Value {
        crypto::open_sealed(&self.key, &self.mailbox, mid, enc)
            .ok()
            .and_then(|p| serde_json::from_slice(&p).ok())
            .unwrap_or(Value::Null)
    }

    fn conv_where(c: &str, f: &ListFilter, w: &mut Vec<String>, a: &mut Vec<Sql>) {
        if f.unread {
            w.push(format!("{c}.unread > 0"));
        }
        if f.starred {
            w.push(format!("{c}.flagged > 0"));
        }
        if f.has_att {
            w.push(format!("{c}.att > 0"));
        }
        if let Some(t) = f.after {
            w.push(format!("{c}.last_date >= ?"));
            a.push(Sql::Integer(t));
        }
        if let Some(t) = f.before {
            w.push(format!("{c}.last_date < ?"));
            a.push(Sql::Integer(t));
        }
        for lab in &f.labels {
            w.push(format!(
                "EXISTS (SELECT 1 FROM conv_ctr y WHERE y.crow = {c}.crow AND y.container = ?)"
            ));
            a.push(Sql::Text(lab.clone()));
        }
        let eff = format!("COALESCE(sp.category, {c}.last_label)");
        match f.view.as_deref() {
            Some(v) if LABEL_VIEWS.contains(&v) => {
                w.push(format!("{eff} = ?"));
                a.push(Sql::Text(v.to_string()));
            }
            Some("needs_reply") => w.push(format!("{eff} = 'people' AND {c}.own_last = 0")),
            Some("attachments") => w.push(format!("{c}.att > 0")),
            Some("unread") => w.push(format!("{c}.unread > 0")),
            _ => {}
        }
        match f.snoozed {
            Snooze::Only => {
                w.push(format!("{c}.snooze_until > ?"));
                a.push(Sql::Integer(f.now));
            }
            Snooze::Hide => {
                w.push(format!("{c}.snooze_until <= ?"));
                a.push(Sql::Integer(f.now));
            }
            Snooze::Include => {}
        }
    }

    /// Up to `limit` conversations newest first, strictly after `cursor` = `(last_date, crow)`.
    pub fn list_threads(
        &self,
        f: &ListFilter,
        cursor: Option<(i64, i64)>,
        limit: usize,
    ) -> Vec<ConvRow> {
        let (mut w, mut a) = (vec![], vec![]);
        Self::conv_where("c", f, &mut w, &mut a);
        let (mut src, dcol, rcol) = match &f.container {
            Some(c) => {
                w.insert(0, "x.container = ?".into());
                a.insert(0, Sql::Text(c.clone()));
                (
                    "conv_ctr x JOIN conv c ON c.crow = x.crow".to_string(),
                    "x.last_date",
                    "x.crow",
                )
            }
            None => ("conv c".to_string(), "c.last_date", "c.crow"),
        };
        if f.view
            .as_deref()
            .is_some_and(|v| LABEL_VIEWS.contains(&v) || v == "needs_reply")
        {
            src.push_str(" LEFT JOIN sender_pref sp ON sp.sender_hash = c.last_sender_hash");
        }
        if let Some((d, r)) = cursor {
            w.push(format!("({dcol} < ? OR ({dcol} = ? AND {rcol} < ?))"));
            a.extend([Sql::Integer(d), Sql::Integer(d), Sql::Integer(r)]);
        }
        let wh = if w.is_empty() {
            "1=1".to_string()
        } else {
            w.join(" AND ")
        };
        let sql = format!(
            "SELECT c.crow, c.ckey, c.last_date, c.first_date, c.last_row, c.n, c.unread, c.flagged, c.att, c.last_label, \
             c.last_sender_hash, c.own_last, c.snooze_until FROM {src} WHERE {wh} ORDER BY {dcol} DESC, {rcol} DESC LIMIT ?"
        );
        a.push(Sql::Integer(limit.clamp(1, 101) as i64));
        let Ok(mut st) = self.meta.prepare(&sql) else {
            return vec![];
        };
        let rows = st.query_map(params_from_iter(a.iter()), |r| {
            Ok(ConvRow {
                crow: r.get(0)?,
                ckey: r.get(1)?,
                last_date: r.get(2)?,
                first_date: r.get(3)?,
                last_row: r.get(4)?,
                n: r.get(5)?,
                unread: r.get(6)?,
                flagged: r.get(7)?,
                att: r.get(8)?,
                last_label: r.get(9)?,
                last_sender_hash: r.get(10)?,
                own_last: r.get(11)?,
                snooze_until: r.get(12)?,
            })
        });
        rows.map(|it| it.filter_map(Result::ok).collect())
            .unwrap_or_default()
    }

    /// The conversation rows with their text (decrypts at most 3 messages each). Order is that of `rows`.
    pub fn hydrate_threads(&self, rows: &[ConvRow]) -> Vec<Value> {
        let mut out = vec![];
        for r in rows {
            let Ok(mut st) = self.meta.prepare("SELECT mid, thread, enc FROM message WHERE ckey=? ORDER BY date DESC, row DESC LIMIT 3") else { continue };
            let msgs: Vec<(String, String, Vec<u8>)> = st
                .query_map([&r.ckey], |x| Ok((x.get(0)?, x.get(1)?, x.get(2)?)))
                .map(|it| it.filter_map(Result::ok).collect())
                .unwrap_or_default();
            let Some(first) = msgs.first() else { continue };
            let e0 = self.open_row(&first.0, &first.2);
            let mut who: Vec<String> = vec![];
            for (i, m) in msgs.iter().enumerate() {
                let e = if i == 0 {
                    e0.clone()
                } else {
                    self.open_row(&m.0, &m.2)
                };
                let nm = e["fn"]
                    .as_str()
                    .filter(|s| !s.is_empty())
                    .or_else(|| e["fa"].as_str())
                    .unwrap_or("")
                    .to_string();
                if !nm.is_empty() && !who.contains(&nm) {
                    who.push(nm);
                }
            }
            let pinned: Option<String> = self
                .meta
                .query_row(
                    "SELECT category FROM sender_pref WHERE sender_hash=?",
                    [&r.last_sender_hash],
                    |x| x.get(0),
                )
                .ok();
            let category = pinned.clone().unwrap_or_else(|| r.last_label.clone());
            let ctr: Vec<String> = self
                .meta
                .prepare("SELECT container FROM conv_ctr WHERE crow=? ORDER BY container")
                .and_then(|mut s| {
                    s.query_map([r.crow], |x| x.get(0))
                        .map(|it| it.filter_map(Result::ok).collect())
                })
                .unwrap_or_default();
            who.truncate(3);
            out.push(json!({
                "cid": r.ckey, "last_id": first.0, "thread_id": first.1,
                "subject": e0["s"].as_str().unwrap_or(""), "snippet": e0["sn"].as_str().unwrap_or(""),
                "from": {"name": e0["fn"].as_str().unwrap_or(""), "addr": e0["fa"].as_str().unwrap_or("")},
                "participants": who, "date": ts_iso(r.last_date), "first_date": ts_iso(r.first_date),
                "count": r.n, "unread": r.unread, "starred": r.flagged > 0, "has_att": r.att > 0, "labels": ctr,
                "category": category, "pinned_category": pinned.is_some(),
                "needs_reply": category == "people" && r.own_last == 0,
                "snoozed_until": if r.snooze_until != 0 { Value::String(ts_iso(r.snooze_until)) } else { Value::Null },
            }));
        }
        out
    }

    fn count(
        &self,
        container: Option<&str>,
        now: i64,
        extra: &str,
        args: &[&str],
        join: &str,
    ) -> i64 {
        let src = format!(
            "conv c{}{join}",
            if container.is_some() {
                " JOIN conv_ctr x ON x.crow = c.crow AND x.container = ?"
            } else {
                ""
            }
        );
        let mut a: Vec<Sql> = container.map(|c| Sql::Text(c.into())).into_iter().collect();
        a.push(Sql::Integer(now));
        a.extend(args.iter().map(|s| Sql::Text((*s).into())));
        self.meta
            .query_row(
                &format!("SELECT COUNT(*) FROM {src} WHERE c.snooze_until <= ? {extra}"),
                params_from_iter(a.iter()),
                |r| r.get(0),
            )
            .unwrap_or(0)
    }

    /// Conversation counts: total, unread, starred, snoozed and each smart view (snoozed ones only in `snoozed`).
    pub fn thread_counts(&self, container: Option<&str>, now: i64) -> Value {
        let sp = " LEFT JOIN sender_pref sp ON sp.sender_hash = c.last_sender_hash";
        let mut views = serde_json::Map::new();
        for v in LABEL_VIEWS {
            views.insert(
                v.into(),
                json!(self.count(
                    container,
                    now,
                    " AND COALESCE(sp.category, c.last_label) = ?",
                    &[v],
                    sp
                )),
            );
        }
        views.insert(
            "needs_reply".into(),
            json!(self.count(
                container,
                now,
                " AND COALESCE(sp.category, c.last_label) = 'people' AND c.own_last = 0",
                &[],
                sp
            )),
        );
        views.insert(
            "attachments".into(),
            json!(self.count(container, now, " AND c.att > 0", &[], "")),
        );
        views.insert(
            "unread".into(),
            json!(self.count(container, now, " AND c.unread > 0", &[], "")),
        );
        let src = format!(
            "conv c{}",
            if container.is_some() {
                " JOIN conv_ctr x ON x.crow = c.crow AND x.container = ?"
            } else {
                ""
            }
        );
        let mut a: Vec<Sql> = container.map(|c| Sql::Text(c.into())).into_iter().collect();
        a.push(Sql::Integer(now));
        let snoozed: i64 = self
            .meta
            .query_row(
                &format!("SELECT COUNT(*) FROM {src} WHERE c.snooze_until > ?"),
                params_from_iter(a.iter()),
                |r| r.get(0),
            )
            .unwrap_or(0);
        json!({"conversations": self.count(container, now, "", &[], ""), "unread": self.count(container, now, " AND c.unread > 0", &[], ""),
               "starred": self.count(container, now, " AND c.flagged > 0", &[], ""), "snoozed": snoozed, "views": Value::Object(views)})
    }

    /// The messages of one conversation, oldest first, at most 200.
    pub fn conversation(&self, ckey: &str) -> Vec<Value> {
        let Ok(mut st) = self.meta.prepare(
            "SELECT row, mid, thread, date, seen, flagged, has_att, size, label, reason, layer, enc FROM message WHERE ckey=? ORDER BY date, row LIMIT 200",
        ) else {
            return vec![];
        };
        let rows: Vec<MsgRow> = st
            .query_map([ckey], |r| {
                Ok(MsgRow {
                    row: r.get(0)?,
                    mid: r.get(1)?,
                    thread: r.get(2)?,
                    date: r.get(3)?,
                    seen: r.get(4)?,
                    flagged: r.get(5)?,
                    has_att: r.get(6)?,
                    size: r.get(7)?,
                    label: r.get(8)?,
                    reason: r.get(9)?,
                    layer: r.get(10)?,
                    enc: r.get(11)?,
                })
            })
            .map(|it| it.filter_map(Result::ok).collect())
            .unwrap_or_default();
        rows.into_iter()
            .map(|MsgRow { row, mid, thread, date, seen, flagged, has_att, size, label, reason, layer, enc }| {
                let e = self.open_row(&mid, &enc);
                let flags: Vec<&str> = [(seen != 0, "seen"), (flagged != 0, "flagged")].iter().filter(|x| x.0).map(|x| x.1).collect();
                let atts: Vec<Value> = e["at"].as_array().map(|a| a.iter().map(|x| json!({"id": x["id"], "name": x["n"], "size": x["z"], "mime": x["m"]})).collect()).unwrap_or_default();
                let list = |sql: &str| -> Vec<String> {
                    self.meta.prepare(sql).and_then(|mut s| s.query_map([row], |x| x.get(0)).map(|it| it.filter_map(Result::ok).collect())).unwrap_or_default()
                };
                json!({"id": mid, "thread_id": thread,
                       "from": {"name": e["fn"].as_str().unwrap_or(""), "addr": e["fa"].as_str().unwrap_or("")},
                       "to": e.get("to").cloned().unwrap_or(json!([])), "cc": e.get("cc").cloned().unwrap_or(json!([])),
                       "subject": e["s"].as_str().unwrap_or(""), "snippet": e["sn"].as_str().unwrap_or(""), "date": ts_iso(date),
                       "flags": flags, "has_att": has_att != 0, "size": size, "attachments": atts,
                       "containers": list("SELECT container FROM membership WHERE row=? ORDER BY container"),
                       "triage": {"label": label, "reason": reason, "layer": layer},
                       "message_id": e["mi"].as_str().unwrap_or(""), "in_reply_to": e["ir"].as_str().unwrap_or(""),
                       "list_id": e["li"].as_str().unwrap_or(""), "tags": list("SELECT tag FROM local_tag WHERE row=?")})
            })
            .collect()
    }

    /// Every sender pin of this mailbox (`GET /senders/categories`).
    pub fn pinned_senders(&self) -> Vec<(String, String)> {
        let Ok(mut st) = self
            .meta
            .prepare("SELECT sender_hash, category, enc FROM sender_pref ORDER BY ts DESC")
        else {
            return vec![];
        };
        st.query_map([], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, Vec<u8>>(2)?,
            ))
        })
        .map(|it| {
            it.filter_map(Result::ok)
                .map(|(h, c, enc)| {
                    (
                        self.open_row(&h, &enc)["a"]
                            .as_str()
                            .unwrap_or("")
                            .to_string(),
                        c,
                    )
                })
                .collect()
        })
        .unwrap_or_default()
    }

    fn conv_by_ckey(&self, ckey: &str) -> Option<ConvRow> {
        self.meta
            .query_row(
                "SELECT crow, ckey, last_date, first_date, last_row, n, unread, flagged, att, last_label, last_sender_hash, own_last, snooze_until FROM conv WHERE ckey=?",
                [ckey],
                |r| {
                    Ok(ConvRow {
                        crow: r.get(0)?, ckey: r.get(1)?, last_date: r.get(2)?, first_date: r.get(3)?, last_row: r.get(4)?, n: r.get(5)?,
                        unread: r.get(6)?, flagged: r.get(7)?, att: r.get(8)?, last_label: r.get(9)?, last_sender_hash: r.get(10)?,
                        own_last: r.get(11)?, snooze_until: r.get(12)?,
                    })
                },
            )
            .ok()
    }

    /// One hit per CONVERSATION (its newest matching message), see `search_threads` of the oracle. `None` when the index cannot
    /// answer (no index, no term, `to:` before the index has recipients); an FTS syntax problem answers no hits.
    pub fn search_threads(
        &self,
        s: &SearchFilter,
        sort_relevance: bool,
        cursor: Option<(i64, i64)>,
        limit: usize,
        pool: usize,
    ) -> Result<Option<Vec<Hit>>, rusqlite::Error> {
        if !self.fts_present || (!s.to.is_empty() && !self.to_indexed()) {
            return Ok(None);
        }
        let fold = |v: &str| v.replace('"', " ").trim().to_string();
        let mut parts: Vec<String> = vec![];
        parts.extend(
            s.words
                .iter()
                .map(|w| fold(w))
                .filter(|w| !w.is_empty())
                .map(|w| format!("\"{w}\"*")),
        );
        parts.extend(
            s.sender
                .iter()
                .map(|w| fold(w))
                .filter(|w| !w.is_empty())
                .map(|w| format!("sender : \"{w}\"*")),
        );
        parts.extend(
            s.subject
                .iter()
                .map(|w| fold(w))
                .filter(|w| !w.is_empty())
                .map(|w| format!("subject : \"{w}\"*")),
        );
        parts.extend(
            s.to.iter()
                .map(|w| fold(w))
                .filter(|w| !w.is_empty())
                .map(|w| format!("rcpt : \"{w}\"*")),
        );
        if parts.is_empty() {
            return Ok(None);
        }
        let matchq = parts.join(" AND ");
        let (mut w, mut a) = (vec![], vec![]);
        Self::msg_where("m", s, &mut w, &mut a);
        let extra = |w: &[String]| w.iter().map(|x| format!(" AND {x}")).collect::<String>();
        let mut run = || -> rusqlite::Result<Vec<Hit>> {
            if sort_relevance {
                let sql = format!(
                    "SELECT m.row, m.date, m.ckey, bm25(fts, 10.0, 5.0, 1.0, 2.0, 1.0) AS s FROM f.fts JOIN message m ON m.row = fts.rowid WHERE fts MATCH ?{} ORDER BY s LIMIT ?",
                    extra(&w)
                );
                let mut args: Vec<Sql> = vec![Sql::Text(matchq.clone())];
                args.extend(a.iter().cloned());
                args.push(Sql::Integer((pool * 3).clamp(1, 2000) as i64));
                let mut st = self.meta.prepare(&sql)?;
                let rows = st.query_map(params_from_iter(args.iter()), |r| {
                    Ok((
                        r.get::<_, i64>(0)?,
                        r.get::<_, i64>(1)?,
                        r.get::<_, String>(2)?,
                        r.get::<_, f64>(3)?,
                    ))
                })?;
                let mut best: std::collections::HashMap<String, Hit> = Default::default();
                for r in rows {
                    let (row, date, ckey, bm) = r?;
                    let age = ((s.now - date) as f64 / 86400.0).max(0.0);
                    let score = -bm * (0.6 + 0.4 * 0.5f64.powf(age / 180.0));
                    let better = best
                        .get(&ckey)
                        .is_none_or(|c| (score, row) > (c.score.unwrap_or(0.0), c.row));
                    if better {
                        best.insert(
                            ckey.clone(),
                            Hit {
                                row,
                                date,
                                ckey,
                                score: Some(score),
                            },
                        );
                    }
                }
                let mut v: Vec<Hit> = best.into_values().collect();
                v.sort_by(|x, y| {
                    y.score
                        .partial_cmp(&x.score)
                        .unwrap_or(std::cmp::Ordering::Equal)
                        .then(y.row.cmp(&x.row))
                });
                v.truncate(pool);
                return Ok(v);
            }
            let (mut wx, mut ax) = (vec![], vec![]);
            Self::msg_where("x", s, &mut wx, &mut ax);
            if let Some((d, r)) = cursor {
                w.push("(m.date < ? OR (m.date = ? AND m.row < ?))".into());
                a.extend([Sql::Integer(d), Sql::Integer(d), Sql::Integer(r)]);
            }
            let newest = format!(
                "NOT EXISTS (SELECT 1 FROM message x WHERE x.ckey = m.ckey AND (x.date > m.date OR (x.date = m.date AND x.row > m.row)) AND x.row IN (SELECT rowid FROM f.fts WHERE fts MATCH ?){})",
                extra(&wx)
            );
            let sql = format!(
                "SELECT m.row, m.date, m.ckey FROM message m INDEXED BY message_date WHERE m.row IN (SELECT rowid FROM f.fts WHERE fts MATCH ?){} AND {newest} ORDER BY m.date DESC, m.row DESC LIMIT ?",
                extra(&w)
            );
            let mut args: Vec<Sql> = vec![Sql::Text(matchq.clone())];
            args.extend(a.iter().cloned());
            args.push(Sql::Text(matchq.clone()));
            args.extend(ax.iter().cloned());
            args.push(Sql::Integer(limit.clamp(1, 101) as i64));
            let mut st = self.meta.prepare(&sql)?;
            let rows = st.query_map(params_from_iter(args.iter()), |r| {
                Ok(Hit {
                    row: r.get(0)?,
                    date: r.get(1)?,
                    ckey: r.get(2)?,
                    score: None,
                })
            })?;
            rows.collect()
        };
        // only an FTS syntax problem answers no hits (the oracle's rule); a locked or broken database is an error, never "no results"
        match run() {
            Ok(v) => Ok(Some(v)),
            Err(e) => {
                let m = e.to_string().to_lowercase();
                if ["fts5", "syntax", "no such column"]
                    .iter()
                    .any(|k| m.contains(k))
                {
                    Ok(Some(vec![]))
                } else {
                    Err(e)
                }
            }
        }
    }

    fn msg_where(a: &str, s: &SearchFilter, w: &mut Vec<String>, args: &mut Vec<Sql>) {
        let labels = s
            .container
            .iter()
            .cloned()
            .chain(s.important.then(|| "IMPORTANT".to_string()));
        for lab in labels {
            w.push(format!(
                "{a}.row IN (SELECT row FROM membership WHERE container=?)"
            ));
            args.push(Sql::Text(lab));
        }
        if s.unread {
            w.push(format!("{a}.seen=0"));
        }
        if s.starred {
            w.push(format!("{a}.flagged=1"));
        }
        if s.has_att {
            w.push(format!("{a}.has_att=1"));
        }
        if let Some(t) = s.after {
            w.push(format!("{a}.date >= ?"));
            args.push(Sql::Integer(t));
        }
        if let Some(t) = s.before {
            w.push(format!("{a}.date < ?"));
            args.push(Sql::Integer(t));
        }
        if let Some(c) = &s.category {
            w.push(format!("COALESCE((SELECT category FROM sender_pref WHERE sender_hash={a}.sender_hash), {a}.label)=?"));
            args.push(Sql::Text(c.clone()));
        }
    }

    /// Each hit as a conversation item plus the matching message's own subject, snippet and sender (`hydrate_hits` of the oracle).
    /// The result is parallel to `hits` minus the hits whose rows vanished.
    pub fn hydrate_hits(&self, hits: &[Hit]) -> Vec<(usize, Value)> {
        let mut out = vec![];
        for (i, h) in hits.iter().enumerate() {
            let Some(cr) = self.conv_by_ckey(&h.ckey) else {
                continue;
            };
            let Ok((mid, enc, date)) = self.meta.query_row(
                "SELECT mid, enc, date FROM message WHERE row=?",
                [h.row],
                |r| {
                    Ok((
                        r.get::<_, String>(0)?,
                        r.get::<_, Vec<u8>>(1)?,
                        r.get::<_, i64>(2)?,
                    ))
                },
            ) else {
                continue;
            };
            let Some(mut it) = self
                .hydrate_threads(std::slice::from_ref(&cr))
                .into_iter()
                .next()
            else {
                continue;
            };
            let e = self.open_row(&mid, &enc);
            it["match"] = json!({"id": mid, "subject": e["s"].as_str().unwrap_or(""), "snippet": e["sn"].as_str().unwrap_or(""),
                "from": {"name": e["fn"].as_str().unwrap_or(""), "addr": e["fa"].as_str().unwrap_or("")}, "date": ts_iso(date)});
            if let Some(sc) = h.score {
                it["score"] = json!((sc * 1e12).round() / 1e12);
            }
            out.push((i, it));
        }
        out
    }

    /// Pin (or with `None` unpin) a sender's category in this mailbox: one transaction on its own.
    pub fn pin_sender(&self, address: &str, category: Option<&str>) -> Result<(), rusqlite::Error> {
        let mut p = self.pin_begin()?;
        p.apply(address, category)?;
        p.commit()
    }

    /// Open the write half of a pin: a separate read-write connection with a `BEGIN IMMEDIATE` transaction already holding the
    /// writer lock (so a Python writer on the same store waits, or this call fails after the busy timeout, never interleaves).
    /// DML on the existing `sender_pref` table only: no DDL.
    pub fn pin_begin(&self) -> Result<PinTx, rusqlite::Error> {
        let conn = Connection::open_with_flags(
            self.dir.join("meta.db"),
            OpenFlags::SQLITE_OPEN_READ_WRITE | OpenFlags::SQLITE_OPEN_NO_MUTEX,
        )?;
        conn.busy_timeout(std::time::Duration::from_secs(5))?;
        conn.execute_batch("BEGIN IMMEDIATE")?;
        Ok(PinTx {
            conn,
            key: self.key.clone(),
            mailbox: self.mailbox.clone(),
            done: false,
        })
    }
}

/// An open `BEGIN IMMEDIATE` transaction for sender pins on one mailbox. Dropping it without `commit` rolls back.
pub struct PinTx {
    conn: Connection,
    key: Vec<u8>,
    mailbox: String,
    done: bool,
}

impl PinTx {
    pub fn apply(&mut self, address: &str, category: Option<&str>) -> Result<(), rusqlite::Error> {
        let h = crypto::mac(&self.key, address);
        match category {
            None => {
                self.conn
                    .execute("DELETE FROM sender_pref WHERE sender_hash=?", [&h])?;
            }
            Some(c) => {
                let plain = json!({"a": address.trim().to_lowercase()}).to_string();
                let sealed = crypto::seal(&self.key, &self.mailbox, &h, plain.as_bytes())
                    .map_err(|_| rusqlite::Error::InvalidQuery)?;
                let ts = std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .map_or(0, |d| d.as_secs() as i64);
                self.conn.execute(
                    "INSERT INTO sender_pref(sender_hash, category, enc, ts) VALUES (?,?,?,?) ON CONFLICT(sender_hash) DO UPDATE SET category=excluded.category, ts=excluded.ts",
                    rusqlite::params![h, c, sealed, ts],
                )?;
            }
        }
        Ok(())
    }

    pub fn commit(mut self) -> Result<(), rusqlite::Error> {
        self.conn.execute_batch("COMMIT")?;
        self.done = true;
        Ok(())
    }
}

impl Drop for PinTx {
    fn drop(&mut self) {
        if !self.done {
            let _ = self.conn.execute_batch("ROLLBACK");
        }
    }
}

/// What a search asks of one mailbox: words (anywhere, from, subject, to) and the message filters.
#[derive(Debug, Clone, Default)]
pub struct SearchFilter {
    pub words: Vec<String>,
    pub sender: Vec<String>,
    pub subject: Vec<String>,
    pub to: Vec<String>,
    pub container: Option<String>,
    pub unread: bool,
    pub starred: bool,
    pub has_att: bool,
    pub after: Option<i64>,
    pub before: Option<i64>,
    pub important: bool,
    pub category: Option<String>,
    pub now: i64,
}

#[derive(Debug, Clone)]
pub struct Hit {
    pub row: i64,
    pub date: i64,
    pub ckey: String,
    pub score: Option<f64>,
}

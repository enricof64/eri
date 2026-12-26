// SPDX-License-Identifier: MPL-2.0
//! The index of published bundles (public links) and their audit trail (docs/dev/eri-files-share-links.md, section 4.4).

use crate::model::Result;
use crate::store::Store;
use crate::time::now_secs;
use rusqlite::{OptionalExtension, params};

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ShareRow {
    pub id: String,
    pub producer: String,
    pub owner: String,
    pub space: Option<i64>,
    pub title: String,
    pub created: i64,
    pub expires: i64,
    pub state: String,
    pub bytes: u64,
    pub entries: u32,
    pub max_downloads: Option<u32>,
    pub mode: String,
    pub ended: Option<i64>,
    /// `clean` or `unscanned`.
    pub scan: String,
}

const COLS: &str = "id,producer,owner,space,title,created,expires,state,bytes,entries,max_downloads,mode,ended,scan";

fn row(r: &rusqlite::Row<'_>) -> rusqlite::Result<ShareRow> {
    Ok(ShareRow {
        id: r.get(0)?,
        producer: r.get(1)?,
        owner: r.get(2)?,
        space: r.get(3)?,
        title: r.get(4)?,
        created: r.get(5)?,
        expires: r.get(6)?,
        state: r.get(7)?,
        bytes: u64::try_from(r.get::<_, i64>(8)?).unwrap_or(0),
        entries: u32::try_from(r.get::<_, i64>(9)?).unwrap_or(0),
        max_downloads: r
            .get::<_, Option<i64>>(10)?
            .and_then(|n| u32::try_from(n).ok()),
        mode: r.get(11)?,
        ended: r.get(12)?,
        scan: r.get(13)?,
    })
}

impl Store {
    pub fn share_insert(&self, s: &ShareRow, actor: &str) -> Result<()> {
        let mut c = self.writer()?;
        let tx = c.transaction()?;
        tx.execute(
            "INSERT INTO share_link(id,producer,owner,space,title,created,expires,state,bytes,entries,max_downloads,mode,ended,scan)
             VALUES(?1,?2,?3,?4,?5,?6,?7,'active',?8,?9,?10,?11,NULL,?12)",
            params![
                s.id,
                s.producer,
                s.owner,
                s.space,
                s.title,
                s.created,
                s.expires,
                i64::try_from(s.bytes).unwrap_or(i64::MAX),
                s.entries,
                s.max_downloads,
                s.mode,
                s.scan
            ],
        )?;
        tx.execute(
            "INSERT INTO share_audit(ts,id,actor,op,detail) VALUES(?1,?2,?3,'create',?4)",
            params![
                now_secs(),
                s.id,
                actor,
                format!(
                    "producer={} entries={} bytes={} expires={}",
                    s.producer, s.entries, s.bytes, s.expires
                )
            ],
        )?;
        tx.commit()?;
        Ok(())
    }

    /// Remember which items a link was made from (their uids), so a later delete can say the file is on a public link.
    pub fn share_items_set(&self, id: &str, uids: &[[u8; 16]]) -> Result<()> {
        let mut c = self.writer()?;
        let tx = c.transaction()?;
        for u in uids {
            tx.execute(
                "INSERT OR IGNORE INTO share_link_item(id,item_uid) VALUES(?1,?2)",
                params![id, u.as_slice()],
            )?;
        }
        tx.commit()?;
        Ok(())
    }

    /// The ACTIVE public links (not past their time) made from this item or from a folder above it, newest first.
    pub fn share_links_holding(&self, item: i64) -> Result<Vec<ShareRow>> {
        let now = now_secs();
        self.read(|c| {
            let mut uids: Vec<Vec<u8>> = Vec::new();
            {
                let mut st = c.prepare_cached("SELECT uid FROM item WHERE id=?1")?;
                for id in crate::folder::chain_in(c, item)? {
                    if let Some(u) = st.query_row([id], |r| r.get::<_, Vec<u8>>(0)).optional()? {
                        uids.push(u);
                    }
                }
            }
            let mut out: Vec<ShareRow> = Vec::new();
            let mut st = c.prepare_cached(&format!(
                "SELECT {COLS} FROM share_link WHERE state='active' AND expires>?2 AND id IN (SELECT id FROM share_link_item WHERE item_uid=?1)"
            ))?;
            for u in uids {
                for r in st.query_map(params![u, now], row)? {
                    let r = r?;
                    if !out.iter().any(|o| o.id == r.id) {
                        out.push(r);
                    }
                }
            }
            out.sort_by_key(|r| std::cmp::Reverse(r.created));
            Ok(out)
        })
    }

    pub fn share_get(&self, id: &str) -> Result<Option<ShareRow>> {
        self.read(|c| {
            Ok(c.query_row(
                &format!("SELECT {COLS} FROM share_link WHERE id=?1"),
                [id],
                row,
            )
            .optional()?)
        })
    }

    /// The bundles of one owner (newest first), or of everybody when `owner` is `None`.
    pub fn share_list(&self, owner: Option<&str>, limit: i64) -> Result<Vec<ShareRow>> {
        self.read(|c| {
            let mut st = c.prepare(&format!(
                "SELECT {COLS} FROM share_link WHERE (?1 IS NULL OR owner=?1) ORDER BY created DESC LIMIT ?2"
            ))?;
            let v = st
                .query_map(params![owner, limit], row)?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            Ok(v)
        })
    }

    /// `(active bundles, their bytes)` of an owner: the quota check.
    pub fn share_usage(&self, owner: &str, producer: &str) -> Result<(u64, u64)> {
        self.read(|c| {
            let (n, b): (i64, i64) = c.query_row(
                "SELECT count(*), coalesce(sum(bytes),0) FROM share_link WHERE owner=?1 AND producer=?2 AND state='active'",
                params![owner, producer],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )?;
            Ok((u64::try_from(n).unwrap_or(0), u64::try_from(b).unwrap_or(0)))
        })
    }

    /// Active bundles whose time is up.
    pub fn share_due(&self, now: i64) -> Result<Vec<String>> {
        self.read(|c| {
            let mut st = c.prepare(
                "SELECT id FROM share_link WHERE state='active' AND expires<=?1 LIMIT 500",
            )?;
            let v = st
                .query_map([now], |r| r.get::<_, String>(0))?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            Ok(v)
        })
    }

    /// Leave `active` for `revoked` or `expired`. Returns whether a row changed (a second revoke is a no-op).
    pub fn share_end(&self, id: &str, state: &str, actor: &str) -> Result<bool> {
        debug_assert!(matches!(state, "revoked" | "expired"));
        let mut c = self.writer()?;
        let tx = c.transaction()?;
        let n = tx.execute(
            "UPDATE share_link SET state=?2, ended=?3 WHERE id=?1 AND state='active'",
            params![id, state, now_secs()],
        )?;
        if n > 0 {
            tx.execute(
                "INSERT INTO share_audit(ts,id,actor,op,detail) VALUES(?1,?2,?3,?4,'')",
                params![now_secs(), id, actor, state],
            )?;
        }
        tx.commit()?;
        Ok(n > 0)
    }

    pub fn share_update(
        &self,
        id: &str,
        expires: i64,
        max_downloads: Option<u32>,
        actor: &str,
        what: &str,
    ) -> Result<bool> {
        let mut c = self.writer()?;
        let tx = c.transaction()?;
        let n = tx.execute(
            "UPDATE share_link SET expires=?2, max_downloads=?3 WHERE id=?1 AND state='active'",
            params![id, expires, max_downloads],
        )?;
        if n > 0 {
            tx.execute(
                "INSERT INTO share_audit(ts,id,actor,op,detail) VALUES(?1,?2,?3,'update',?4)",
                params![now_secs(), id, actor, what],
            )?;
        }
        tx.commit()?;
        Ok(n > 0)
    }

    /// Links one person created since `since` (any state, revoked ones included, so create-and-revoke in a loop still counts).
    pub fn share_created_since(&self, owner: &str, since: i64) -> Result<u64> {
        self.read(|c| {
            let n: i64 = c.query_row(
                "SELECT count(*) FROM share_link WHERE owner=?1 AND created>=?2",
                params![owner, since],
                |r| r.get(0),
            )?;
            Ok(u64::try_from(n).unwrap_or(0))
        })
    }

    /// One line of the audit trail that is not a state change (a report taken, a release).
    pub fn share_audit_add(&self, id: &str, actor: &str, op: &str, detail: &str) -> Result<()> {
        let c = self.writer()?;
        c.execute(
            "INSERT INTO share_audit(ts,id,actor,op,detail) VALUES(?1,?2,?3,?4,?5)",
            params![now_secs(), id, actor, op, detail],
        )?;
        Ok(())
    }

    pub fn share_audit(&self, id: &str) -> Result<Vec<(i64, String, String, String)>> {
        self.read(|c| {
            let mut st = c.prepare(
                "SELECT ts,actor,op,detail FROM share_audit WHERE id=?1 ORDER BY ts, rowid",
            )?;
            let v = st
                .query_map([id], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)))?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            Ok(v)
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::commit::tests::mk;

    fn row(id: &str) -> ShareRow {
        ShareRow {
            id: id.into(),
            producer: "files".into(),
            owner: "alice".into(),
            space: None,
            title: "Nova docs".into(),
            created: 1,
            expires: now_secs() + 1000,
            state: "active".into(),
            bytes: 1,
            entries: 1,
            max_downloads: None,
            mode: "download".into(),
            ended: None,
            scan: "clean".into(),
        }
    }

    #[test]
    fn the_held_count_follows_the_last_report_or_release_of_each_active_link() {
        let (_b, s, _sp) = mk();
        let held = |s: &Store| s.stats().unwrap()["share_links_held"];
        for id in ["a", "b", "c"] {
            s.share_insert(&row(id), "alice").unwrap();
        }
        assert_eq!(held(&s), 0);
        s.share_audit_add("a", "gateway", "reported", "at=1")
            .unwrap();
        s.share_audit_add("b", "gateway", "reported", "at=1")
            .unwrap();
        assert_eq!(held(&s), 2);
        // released by the owner: no longer held; reported AGAIN after that: held again
        s.share_audit_add("a", "alice", "released", "").unwrap();
        assert_eq!(held(&s), 1);
        s.share_audit_add("a", "gateway", "reported", "at=2")
            .unwrap();
        assert_eq!(held(&s), 2);
        // a revoked link is not a held one
        s.share_end("b", "revoked", "alice").unwrap();
        assert_eq!(held(&s), 1);
    }
}

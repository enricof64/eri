// SPDX-License-Identifier: MPL-2.0
//! RAG identities: the strings under which the index of the Second Brain knows a file.
//!
//! One physical item can be indexed under SEVERAL identities: the same Nextcloud file seen
//! through six shares has one `doc_id` per recipient namespace (1,902 of them in the F0 inventory),
//! and an old and a new href can coexist during a migration. A single `legacy_doc_id` column per
//! item cannot say that, so the identity is its own table: item, source, owner, the EXACT href,
//! the access scope and the indexing state. An identity belongs to the item, not to a path: a
//! move leaves it alone (the href is what the index holds, whatever the file is called now).
//!
//! Deleting from the index because "the file is not there" is the one irreversible mistake of the
//! bridge, so it is planned by a pure function (`plan_stale`) that refuses unless the traversal is
//! demonstrably complete and the disappearance is not anomalous.

use crate::model::{Error, Result};
use crate::store::Store;
use crate::time::now_secs;
use rusqlite::{OptionalExtension, params};
use std::collections::HashSet;

/// The indexing states of an identity.
pub const INDEXED: &str = "indexed";
/// The item is gone (trash, deleted): the index entry is a candidate for removal by the RAG writer.
pub const STALE: &str = "stale";

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Identity {
    pub id: i64,
    pub item: i64,
    pub source: String,
    pub owner: String,
    pub href: String,
    pub scope: String,
    pub state: String,
}

/// The owner namespace of a Nextcloud href (`/remote.php/dav/files/<owner>/...`), else empty.
pub fn owner_of_href(href: &str) -> String {
    href.strip_prefix("/remote.php/dav/files/")
        .and_then(|r| r.split('/').next())
        .unwrap_or("")
        .to_owned()
}

/// Was the listing the stale decision rests on complete?
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Traversal {
    /// Every folder was listed and every listing succeeded.
    Complete,
    /// Something was not listed (an error, a limit, a folder that vanished mid-walk).
    Incomplete(String),
}

/// When to refuse a mass disappearance: more than `max_count` AND more than `max_ratio` of what is
/// known. Both must be exceeded, so a few removals, or a small archive emptied on purpose, pass.
#[derive(Clone, Copy, Debug)]
pub struct StalePolicy {
    pub max_count: u64,
    pub max_ratio: f64,
}

impl Default for StalePolicy {
    fn default() -> Self {
        StalePolicy {
            max_count: 50,
            max_ratio: 0.2,
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum StalePlan {
    /// Nothing disappeared.
    Nothing,
    /// These identity ids are stale.
    Mark(Vec<i64>),
    /// Refused: nothing is touched, a person looks.
    Refuse(String),
}

/// `known`: (identity id, href) the index holds; `live`: the hrefs the traversal saw.
pub fn plan_stale(
    known: &[(i64, String)],
    live: &HashSet<String>,
    traversal: &Traversal,
    policy: StalePolicy,
) -> StalePlan {
    let stale: Vec<i64> = known
        .iter()
        .filter(|(_, h)| !live.contains(h))
        .map(|(i, _)| *i)
        .collect();
    if stale.is_empty() {
        return StalePlan::Nothing;
    }
    if let Traversal::Incomplete(why) = traversal {
        return StalePlan::Refuse(format!("the traversal was not complete ({why})"));
    }
    let (n, k) = (stale.len() as u64, known.len() as f64);
    if n > policy.max_count && (n as f64) > policy.max_ratio * k {
        return StalePlan::Refuse(format!(
            "{n} of {} identities disappeared at once (limit: more than {} and more than {:.0}%)",
            known.len(),
            policy.max_count,
            policy.max_ratio * 100.0
        ));
    }
    StalePlan::Mark(stale)
}

impl Store {
    /// Attach an identity to an item. The same (source, owner, href) is one identity: attaching it
    /// again re-points it (a file recreated under the same name) and revives it.
    pub fn identity_add(
        &self,
        item: i64,
        source: &str,
        owner: &str,
        href: &str,
        scope: &str,
    ) -> Result<i64> {
        if source.is_empty() || href.is_empty() {
            return Err(Error::InvalidName);
        }
        let c = self.writer()?;
        let now = now_secs();
        c.execute(
            "INSERT INTO doc_identity(item,source,owner,href,scope,state,created,updated) VALUES(?1,?2,?3,?4,?5,'indexed',?6,?6)
             ON CONFLICT(source,owner,href) DO UPDATE SET item=excluded.item, scope=excluded.scope, state='indexed', updated=excluded.updated",
            params![item, source, owner, href, scope, now],
        )?;
        Ok(c.query_row(
            "SELECT id FROM doc_identity WHERE source=?1 AND owner=?2 AND href=?3",
            params![source, owner, href],
            |r| r.get(0),
        )?)
    }

    pub fn identities(&self, item: i64) -> Result<Vec<Identity>> {
        self.read(|c| {
            let mut st = c.prepare(
                "SELECT id,item,source,owner,href,scope,state FROM doc_identity WHERE item=?1 ORDER BY id",
            )?;
            let v = st
                .query_map([item], row_identity)?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            Ok(v)
        })
    }

    pub fn identity_find(&self, source: &str, owner: &str, href: &str) -> Result<Option<Identity>> {
        self.read(|c| {
            Ok(c.query_row(
                "SELECT id,item,source,owner,href,scope,state FROM doc_identity WHERE source=?1 AND owner=?2 AND href=?3",
                params![source, owner, href],
                row_identity,
            )
            .optional()?)
        })
    }

    /// The scope of an identity follows the item's space when that changes (a share revoked, a file
    /// moved between spaces): the index must not keep serving it under the old scope.
    pub fn identity_set_scope(&self, id: i64, scope: &str) -> Result<()> {
        let c = self.writer()?;
        c.execute(
            "UPDATE doc_identity SET scope=?1, updated=?2 WHERE id=?3",
            params![scope, now_secs(), id],
        )?;
        Ok(())
    }

    /// Reconcile the identities of `source` (optionally one owner) with the items: an identity whose
    /// item is back among the living is revived, one whose item is gone becomes a stale candidate,
    /// unless the plan refuses. Returns the plan that was applied or refused. Nothing is ever
    /// deleted here: the RAG writer (stage 6) acts on `stale` identities, when it is on.
    pub fn sweep_identities(
        &self,
        source: &str,
        owner: Option<&str>,
        traversal: &Traversal,
        policy: StalePolicy,
    ) -> Result<StalePlan> {
        let mut c = self.writer()?;
        let tx = c.transaction()?;
        let own = owner.unwrap_or("");
        let filter = if owner.is_some() {
            "AND d.owner=?2"
        } else {
            "AND ?2=''"
        };
        // revive: the item is live again (restored from the trash)
        tx.execute(
            &format!(
                "UPDATE doc_identity AS d SET state='indexed', updated=?3 WHERE d.source=?1 {filter} AND d.state='stale'
                 AND EXISTS(SELECT 1 FROM item i WHERE i.id=d.item AND i.deleted=0)"
            ),
            params![source, own, now_secs()],
        )?;
        let known: Vec<(i64, String)> = {
            let mut st = tx.prepare(&format!(
                "SELECT d.id,d.href FROM doc_identity d WHERE d.source=?1 {filter} AND d.state='indexed'"
            ))?;
            st.query_map(params![source, own], |r| Ok((r.get(0)?, r.get(1)?)))?
                .collect::<std::result::Result<Vec<_>, _>>()?
        };
        let live: HashSet<String> = {
            let mut st = tx.prepare(&format!(
                "SELECT d.href FROM doc_identity d JOIN item i ON i.id=d.item WHERE d.source=?1 {filter} AND d.state='indexed' AND i.deleted=0"
            ))?;
            st.query_map(params![source, own], |r| r.get(0))?
                .collect::<std::result::Result<HashSet<_>, _>>()?
        };
        let plan = plan_stale(&known, &live, traversal, policy);
        if let StalePlan::Mark(ids) = &plan {
            for id in ids {
                tx.execute(
                    "UPDATE doc_identity SET state='stale', updated=?1 WHERE id=?2",
                    params![now_secs(), id],
                )?;
            }
        }
        tx.commit()?;
        Ok(plan)
    }
}

fn row_identity(r: &rusqlite::Row<'_>) -> rusqlite::Result<Identity> {
    Ok(Identity {
        id: r.get(0)?,
        item: r.get(1)?,
        source: r.get(2)?,
        owner: r.get(3)?,
        href: r.get(4)?,
        scope: r.get(5)?,
        state: r.get(6)?,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::commit::tests::{mk, put};
    use crate::model::{Actor, Base};

    fn rel(p: &str) -> Vec<String> {
        p.split('/').map(str::to_owned).collect()
    }

    #[test]
    fn one_file_carries_several_identities_and_keeps_them_across_a_move() {
        let (_b, s, sp) = mk();
        s.commit_mkdir(&sp, &rel("Docs"), &Actor::new("t")).unwrap();
        s.commit_mkdir(&sp, &rel("Archive"), &Actor::new("t"))
            .unwrap();
        let m = put(&s, &sp, "Docs/a.pdf", b"x", &Base::Any).unwrap();
        // the same physical file seen under three owner namespaces (shares)
        for o in ["alice", "bob", "carol"] {
            s.identity_add(
                m.id,
                "nextcloud",
                o,
                &format!("/remote.php/dav/files/{o}/Docs/a.pdf"),
                "family",
            )
            .unwrap();
        }
        assert_eq!(s.identities(m.id).unwrap().len(), 3);
        // the exact href is the key: the same href under another owner is another identity
        assert!(
            s.identity_find("nextcloud", "bob", "/remote.php/dav/files/bob/Docs/a.pdf")
                .unwrap()
                .is_some()
        );
        assert!(
            s.identity_find("nextcloud", "alice", "/remote.php/dav/files/bob/Docs/a.pdf")
                .unwrap()
                .is_none()
        );
        // a move changes the path, never the identities (the index still holds the old hrefs)
        let before = s.identities(m.id).unwrap();
        s.commit_move(
            &sp,
            &rel("Docs/a.pdf"),
            &rel("Archive/b.pdf"),
            false,
            &Base::Any,
            &Actor::new("t"),
        )
        .unwrap();
        assert_eq!(s.identities(m.id).unwrap(), before);
        // re-adding an href re-points it, it does not duplicate
        let n = s
            .identity_add(
                m.id,
                "nextcloud",
                "bob",
                "/remote.php/dav/files/bob/Docs/a.pdf",
                "bob",
            )
            .unwrap();
        assert_eq!(s.identities(m.id).unwrap().len(), 3);
        assert_eq!(
            s.identities(m.id)
                .unwrap()
                .iter()
                .find(|i| i.id == n)
                .unwrap()
                .scope,
            "bob"
        );
    }

    #[test]
    fn a_deleted_item_makes_its_identities_stale_and_a_restore_revives_them() {
        let (_b, s, sp) = mk();
        let m = put(&s, &sp, "a.pdf", b"x", &Base::Any).unwrap();
        put(&s, &sp, "b.pdf", b"y", &Base::Any).unwrap();
        let n = s.get(m.id).unwrap().unwrap();
        s.identity_add(
            n.id,
            "nextcloud",
            "alice",
            "/remote.php/dav/files/alice/a.pdf",
            "alice",
        )
        .unwrap();
        s.commit_delete(&sp, &rel("a.pdf"), &Base::Any, &Actor::new("t"))
            .unwrap();
        let plan = s
            .sweep_identities(
                "nextcloud",
                None,
                &Traversal::Complete,
                StalePolicy::default(),
            )
            .unwrap();
        assert!(
            matches!(plan, StalePlan::Mark(ref v) if v.len() == 1),
            "{plan:?}"
        );
        assert_eq!(s.identities(m.id).unwrap()[0].state, STALE);
        // restored from the trash: the next sweep revives it
        let t = s.trash_list(sp.id).unwrap()[0].0;
        s.restore_trash(&sp, t, &Actor::new("t")).unwrap();
        s.sweep_identities(
            "nextcloud",
            None,
            &Traversal::Complete,
            StalePolicy::default(),
        )
        .unwrap();
        assert_eq!(s.identities(m.id).unwrap()[0].state, INDEXED);
    }

    #[test]
    fn stale_planning_refuses_an_incomplete_traversal_and_a_mass_disappearance() {
        let known: Vec<(i64, String)> = (0..100).map(|i| (i, format!("/h/{i}"))).collect();
        let all: HashSet<String> = known.iter().map(|(_, h)| h.clone()).collect();
        let p = StalePolicy {
            max_count: 10,
            max_ratio: 0.3,
        };
        assert_eq!(
            plan_stale(&known, &all, &Traversal::Complete, p),
            StalePlan::Nothing
        );
        // nothing disappeared: an incomplete traversal changes nothing
        assert_eq!(
            plan_stale(&known, &all, &Traversal::Incomplete("x".into()), p),
            StalePlan::Nothing
        );
        // five disappeared: fine
        let mut live = all.clone();
        for i in 0..5 {
            live.remove(&format!("/h/{i}"));
        }
        assert!(
            matches!(plan_stale(&known, &live, &Traversal::Complete, p), StalePlan::Mark(v) if v.len() == 5)
        );
        // ... unless the traversal was not complete
        assert!(matches!(
            plan_stale(&known, &live, &Traversal::Incomplete("PROPFIND 502".into()), p),
            StalePlan::Refuse(m) if m.contains("not complete")
        ));
        // 20 of 100: above the count, below the ratio: fine; 40 of 100: refused; an EMPTY listing: refused
        for i in 5..20 {
            live.remove(&format!("/h/{i}"));
        }
        assert!(matches!(
            plan_stale(&known, &live, &Traversal::Complete, p),
            StalePlan::Mark(_)
        ));
        for i in 20..40 {
            live.remove(&format!("/h/{i}"));
        }
        assert!(matches!(
            plan_stale(&known, &live, &Traversal::Complete, p),
            StalePlan::Refuse(_)
        ));
        assert!(matches!(
            plan_stale(&known, &HashSet::new(), &Traversal::Complete, p),
            StalePlan::Refuse(_)
        ));
        // a small archive may be emptied on purpose
        let small = &known[..5];
        assert!(
            matches!(plan_stale(small, &HashSet::new(), &Traversal::Complete, p), StalePlan::Mark(v) if v.len() == 5)
        );
    }

    #[test]
    fn owner_of_href_reads_the_namespace() {
        assert_eq!(
            owner_of_href("/remote.php/dav/files/alice/a/b.pdf"),
            "alice"
        );
        assert_eq!(owner_of_href("/somewhere/else"), "");
    }

    #[test]
    fn identities_survive_a_rebuild_of_the_index() {
        let (base, s, sp) = mk();
        let m = put(&s, &sp, "a.pdf", b"x", &Base::Any).unwrap();
        s.identity_add(
            m.id,
            "nextcloud",
            "alice",
            "/remote.php/dav/files/alice/a.pdf",
            "alice",
        )
        .unwrap();
        s.identity_add(
            m.id,
            "nextcloud",
            "bob",
            "/remote.php/dav/files/bob/a.pdf",
            "alice",
        )
        .unwrap();
        let uid = m.uid;
        drop(s);
        let (s2, _rep) = crate::maint::rebuild(
            vec![("main".into(), base)],
            crate::store::StoreConfig::default(),
        )
        .unwrap();
        let sp2 = s2.space("personal-alice").unwrap();
        let m2 = s2.lookup(sp2.id, &rel("a.pdf")).unwrap().unwrap();
        assert_eq!(m2.uid, uid);
        let ids = s2.identities(m2.id).unwrap();
        assert_eq!(ids.len(), 2, "both identities were carried over");
        assert!(ids.iter().all(|i| i.state == INDEXED));
    }
}

// SPDX-License-Identifier: MPL-2.0
//! Folder sharing: access to ONE folder of a space (docs/dev/eri-files-folder-sharing.md).
//!
//! * `folder_member` is keyed by the folder's uid, so a rename or a move of the folder (or of a parent) keeps the grant.
//!   It is read from SQLite on every request, never cached.
//! * The rights of a principal on an item are a PAIR, `(read, write)`, built like `member_access` does for a space:
//!   `read` when any READABLE scope of the principal holds a grant on the item or on any ancestor of it, `write` only when
//!   a WRITABLE scope holds a `write` grant there. It is the maximum over the whole ancestor chain and the space role,
//!   not the nearest grant, and a read-only token never gains write through a `write` grant.
//! * The switch (`Store::set_folder_sharing`) is off by default: the rows can be written and listed, but
//!   `Store::grants_for` returns nothing, so no request is ever allowed by them.
//! * A deleted folder takes its grants with it (same transaction as the delete), so a restore from the trash cannot
//!   bring back what the owner removed.

use crate::members::{Member, Role, valid_member};
use crate::model::{Error, Result};
use crate::store::Store;
use crate::time::now_secs;
use rusqlite::{Connection, OptionalExtension, params};
use std::sync::atomic::Ordering;

/// What one principal holds on one folder (merged over all of its scopes).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Grant {
    pub item: i64,
    pub uid: [u8; 16],
    pub read: bool,
    pub write: bool,
    /// May manage who else has this folder (and the ones below it). Implies `write`.
    pub admin: bool,
    /// A fingerprint of the rows behind this grant (who, role, when): a change of grants changes it.
    pub stamp: u64,
}

/// A grant as stored, for the owner's sheet.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct FolderMember {
    pub item: i64,
    pub uid: [u8; 16],
    pub name: String,
    pub member: Member,
}

fn arr16(v: &[u8]) -> [u8; 16] {
    let mut u = [0_u8; 16];
    if v.len() == 16 {
        u.copy_from_slice(v);
    }
    u
}

/// The ancestors of `id` (itself first, the space root last), with no `deleted` filter: a deleted item keeps its parent pointer.
pub(crate) fn chain_in(c: &Connection, id: i64) -> Result<Vec<i64>> {
    let mut out = Vec::new();
    let mut cur = id;
    let mut st = c.prepare_cached("SELECT parent FROM item WHERE id=?1")?;
    while cur > 0 && out.len() < 4096 {
        out.push(cur);
        cur = st.query_row([cur], |r| r.get(0)).optional()?.unwrap_or(0);
    }
    Ok(out)
}

/// The ancestors of `id` (itself first), for a caller outside the crate (SPEC 1012 move preview).
pub fn chain_ids(st: &Store, id: i64) -> Result<Vec<i64>> {
    st.read(|c| chain_in(c, id))
}

/// Is `id` one of `roots` or below one of them?
pub(crate) fn inside_in(c: &Connection, id: i64, roots: &[i64]) -> Result<bool> {
    if roots.is_empty() {
        return Ok(false);
    }
    Ok(chain_in(c, id)?.iter().any(|a| roots.contains(a)))
}

/// A service tag in `granted_by`: `kind:id` (`project:pr_1`). Never a bare scope name, so a derived grant cannot be mistaken for a person's.
pub fn valid_service_tag(t: &str) -> bool {
    let Some((k, id)) = t.split_once(':') else {
        return false;
    };
    (2..=24).contains(&k.len())
        && k.bytes()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'_' || c == b'-')
        && k.as_bytes()[0].is_ascii_lowercase()
        && (1..=64).contains(&id.len())
        && id
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'.' | b'_' | b'-'))
}

impl Store {
    // ---- the switch -------------------------------------------------------------------------------

    pub fn set_folder_sharing(&self, on: bool) {
        self.folder_sharing.store(on, Ordering::Relaxed);
    }

    pub fn folder_sharing(&self) -> bool {
        self.folder_sharing.load(Ordering::Relaxed)
    }

    // ---- grants -----------------------------------------------------------------------------------

    /// Grant (or change) `member`'s role on a folder, or on ONE FILE (SPEC 1001, F1: sharing a single note). The item must be a live
    /// item of the space and not its root; a file takes `read` or `write`, never `admin` (nothing below it to manage); the owning
    /// scope itself is refused (it has everything already).
    pub fn set_folder_member(
        &self,
        space: i64,
        owner_scope: &str,
        item_uid: &[u8; 16],
        member: &str,
        role: Role,
        by: &str,
    ) -> Result<()> {
        self.put_folder_member(space, owner_scope, item_uid, member, role, by, false)
            .map(|_| ())
    }

    /// SPEC 1001 F2, the service path: write a grant tagged `by` (e.g. `project:<id>`) but NEVER replace a row that carries another tag.
    /// A person's manual grant (tagged with their subject) is therefore never overwritten by a derived one. `false` = the row belongs to
    /// somebody else and was left alone.
    pub fn set_service_grant(
        &self,
        space: i64,
        owner_scope: &str,
        item_uid: &[u8; 16],
        member: &str,
        role: Role,
        by: &str,
    ) -> Result<bool> {
        if !valid_service_tag(by) {
            return Err(Error::InvalidName);
        }
        self.put_folder_member(space, owner_scope, item_uid, member, role, by, true)
    }

    #[allow(clippy::too_many_arguments)]
    fn put_folder_member(
        &self,
        space: i64,
        owner_scope: &str,
        item_uid: &[u8; 16],
        member: &str,
        role: Role,
        by: &str,
        only_own: bool,
    ) -> Result<bool> {
        if !valid_member(member) || member == owner_scope {
            return Err(Error::InvalidName);
        }
        let c = self.writer()?;
        let ok: Option<i64> = c
            .query_row(
                "SELECT is_dir FROM item WHERE uid=?1 AND space=?2 AND deleted=0 AND parent<>0",
                params![item_uid.as_slice(), space],
                |r| r.get(0),
            )
            .optional()?;
        match ok {
            None => return Err(Error::NotFound),
            Some(0) if role == Role::Admin => return Err(Error::InvalidName),
            _ => {}
        }
        // `admin` is stored as write + a flag, so the CHECK on `role` of v6 never has to change
        let (stored, admin) = match role {
            Role::Admin => ("write", 1),
            other => (other.as_str(), 0),
        };
        let n = c.execute(
            "INSERT INTO folder_member(space,item_uid,member,role,granted_by,ts,admin) VALUES(?1,?2,?3,?4,?5,?6,?7)
             ON CONFLICT(space,item_uid,member) DO UPDATE SET role=excluded.role, admin=excluded.admin, granted_by=excluded.granted_by, ts=excluded.ts
             WHERE ?8=0 OR folder_member.granted_by=excluded.granted_by",
            params![
                space,
                item_uid.as_slice(),
                member,
                stored,
                by,
                now_secs(),
                admin,
                i64::from(only_own)
            ],
        )?;
        Ok(n > 0)
    }

    /// Remove a folder grant. The next request of that member is the first one refused.
    pub fn remove_folder_member(
        &self,
        space: i64,
        item_uid: &[u8; 16],
        member: &str,
    ) -> Result<bool> {
        let c = self.writer()?;
        Ok(c.execute(
            "DELETE FROM folder_member WHERE space=?1 AND item_uid=?2 AND member=?3",
            params![space, item_uid.as_slice(), member],
        )? > 0)
    }

    /// SPEC 1001 F2: remove the grant only if it carries the tag `by`. `Some(false)`: a row exists but belongs to somebody else
    /// (left alone); `None`: no row at all.
    pub fn remove_service_grant(
        &self,
        space: i64,
        item_uid: &[u8; 16],
        member: &str,
        by: &str,
    ) -> Result<Option<bool>> {
        if !valid_service_tag(by) {
            return Err(Error::InvalidName);
        }
        let c = self.writer()?;
        let n = c.execute(
            "DELETE FROM folder_member WHERE space=?1 AND item_uid=?2 AND member=?3 AND granted_by=?4",
            params![space, item_uid.as_slice(), member, by],
        )?;
        if n > 0 {
            return Ok(Some(true));
        }
        let any: Option<i64> = c
            .query_row(
                "SELECT 1 FROM folder_member WHERE space=?1 AND item_uid=?2 AND member=?3",
                params![space, item_uid.as_slice(), member],
                |r| r.get(0),
            )
            .optional()?;
        Ok(any.map(|_| false))
    }

    /// Every grant of the space carrying the tag `by`: `(item uid, member, role)`, so a reconciler can find the rows it wrote anywhere.
    pub fn service_grants(&self, space: i64, by: &str) -> Result<Vec<([u8; 16], String, Role)>> {
        self.read(|c| {
            let mut st = c.prepare_cached(
                "SELECT f.item_uid,f.member,CASE WHEN f.admin=1 THEN 'admin' ELSE f.role END FROM folder_member f
                 JOIN item i ON i.uid=f.item_uid AND i.space=f.space
                 WHERE f.space=?1 AND f.granted_by=?2 AND i.deleted=0 ORDER BY i.id,f.member",
            )?;
            let rows = st
                .query_map(params![space, by], |r| {
                    Ok((r.get::<_, Vec<u8>>(0)?, r.get::<_, String>(1)?, r.get::<_, String>(2)?))
                })?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            Ok(rows
                .into_iter()
                .filter_map(|(u, m, r)| Some((arr16(&u), m, Role::parse_folder(&r)?)))
                .collect())
        })
    }

    fn members_of(rows: Vec<(Vec<u8>, String, String, String, i64)>) -> Vec<(Vec<u8>, Member)> {
        rows.into_iter()
            .filter_map(|(u, m, role, by, ts)| {
                Some((
                    u,
                    Member {
                        member: m,
                        role: Role::parse_folder(&role)?,
                        granted_by: by,
                        ts,
                    },
                ))
            })
            .collect()
    }

    /// The grants written directly on a folder.
    /// Who can reach what sits in this folder BECAUSE OF folder grants: (member, role) over the folder and every folder above it. Two places
    /// with the same set have the same audience for a file inside; a file moved between places with different sets changes who sees it.
    pub fn audience_of(&self, item: i64) -> Result<std::collections::BTreeSet<(String, String)>> {
        self.read(|c| {
            let chain = chain_in(c, item)?;
            let mut out = std::collections::BTreeSet::new();
            let mut st = c.prepare_cached(
                "SELECT f.member, CASE WHEN f.admin=1 THEN 'admin' ELSE f.role END FROM folder_member f
                 JOIN item i ON i.uid=f.item_uid AND i.space=f.space WHERE i.id=?1",
            )?;
            for id in chain {
                for r in st.query_map([id], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))? {
                    out.insert(r?);
                }
            }
            Ok(out)
        })
    }

    pub fn folder_members_on(&self, space: i64, uid: &[u8; 16]) -> Result<Vec<Member>> {
        self.read(|c| {
            let mut st = c.prepare_cached(
                "SELECT item_uid,member,CASE WHEN admin=1 THEN 'admin' ELSE role END,granted_by,ts FROM folder_member WHERE space=?1 AND item_uid=?2 ORDER BY member",
            )?;
            let rows = st
                .query_map(params![space, uid.as_slice()], |r| {
                    Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?))
                })?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            Ok(Self::members_of(rows).into_iter().map(|(_, m)| m).collect())
        })
    }

    /// The grants on the STRICT ancestors of a folder, nearest first, with the ancestor's uid and name.
    pub fn folder_members_above(
        &self,
        space: i64,
        item: i64,
    ) -> Result<Vec<([u8; 16], String, Member)>> {
        self.read(|c| {
            let mut out = Vec::new();
            for a in chain_in(c, item)?.into_iter().skip(1) {
                let (uid, name): (Vec<u8>, String) = c.query_row(
                    "SELECT uid,name FROM item WHERE id=?1",
                    [a],
                    |r| Ok((r.get(0)?, r.get(1)?)),
                )?;
                let mut st = c.prepare_cached(
                    "SELECT item_uid,member,CASE WHEN admin=1 THEN 'admin' ELSE role END,granted_by,ts FROM folder_member WHERE space=?1 AND item_uid=?2 ORDER BY member",
                )?;
                let rows = st
                    .query_map(params![space, uid], |r| {
                        Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?))
                    })?
                    .collect::<std::result::Result<Vec<_>, _>>()?;
                for (_, m) in Self::members_of(rows) {
                    out.push((arr16(&uid), name.clone(), m));
                }
            }
            Ok(out)
        })
    }

    /// Every folder grant of a space, with the folder it is on (the owner's "shared by me"). Folders that are gone are not listed.
    pub fn folder_shares(&self, space: i64) -> Result<Vec<FolderMember>> {
        self.read(|c| {
            let mut st = c.prepare_cached(
                "SELECT i.id,f.item_uid,i.name,f.member,CASE WHEN f.admin=1 THEN 'admin' ELSE f.role END,f.granted_by,f.ts
                 FROM folder_member f JOIN item i ON i.uid=f.item_uid AND i.space=f.space
                 WHERE f.space=?1 AND i.deleted=0 AND i.parent<>0 ORDER BY i.id,f.member",
            )?;
            let v = st
                .query_map([space], |r| {
                    Ok((
                        r.get::<_, i64>(0)?,
                        r.get::<_, Vec<u8>>(1)?,
                        r.get::<_, String>(2)?,
                        r.get::<_, String>(3)?,
                        r.get::<_, String>(4)?,
                        r.get::<_, String>(5)?,
                        r.get::<_, i64>(6)?,
                    ))
                })?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            Ok(v.into_iter()
                .filter_map(|(item, uid, name, m, role, by, ts)| {
                    Some(FolderMember {
                        item,
                        uid: arr16(&uid),
                        name,
                        member: Member {
                            member: m,
                            role: Role::parse_folder(&role)?,
                            granted_by: by,
                            ts,
                        },
                    })
                })
                .collect())
        })
    }

    // ---- what a principal holds -------------------------------------------------------------------

    /// The folder grants a principal holds in a space, from the database right now. Empty while the switch is off.
    /// `read`: one of its READABLE scopes is the member; `write`: the role is `write` AND a WRITABLE scope is the member.
    pub fn grants_for(
        &self,
        space: i64,
        readable: &[String],
        writable: &[String],
    ) -> Result<Vec<Grant>> {
        if !self.folder_sharing() || readable.is_empty() {
            return Ok(Vec::new());
        }
        self.read(|c| Self::grants_in(c, Some(space), readable, writable))
            .map(|v| v.into_iter().map(|(_, g)| g).collect())
    }

    /// Every grant a principal holds in any space: `(space, grant)`. Empty while the switch is off.
    pub fn all_grants_for(
        &self,
        readable: &[String],
        writable: &[String],
    ) -> Result<Vec<(i64, Grant)>> {
        if !self.folder_sharing() || readable.is_empty() {
            return Ok(Vec::new());
        }
        self.read(|c| Self::grants_in(c, None, readable, writable))
    }

    fn grants_in(
        c: &Connection,
        space: Option<i64>,
        readable: &[String],
        writable: &[String],
    ) -> Result<Vec<(i64, Grant)>> {
        let mut st = c.prepare_cached(
            "SELECT f.space,i.id,f.item_uid,f.member,CASE WHEN f.admin=1 THEN 'admin' ELSE f.role END,f.ts FROM folder_member f
             JOIN item i ON i.uid=f.item_uid AND i.space=f.space
             WHERE (?1 IS NULL OR f.space=?1) AND i.deleted=0 AND i.parent<>0 ORDER BY f.space,i.id",
        )?;
        let rows = st
            .query_map([space], |r| {
                Ok((
                    r.get::<_, i64>(0)?,
                    r.get::<_, i64>(1)?,
                    r.get::<_, Vec<u8>>(2)?,
                    r.get::<_, String>(3)?,
                    r.get::<_, String>(4)?,
                    r.get::<_, i64>(5)?,
                ))
            })?
            .collect::<std::result::Result<Vec<_>, _>>()?;
        let mut out: Vec<(i64, Grant)> = Vec::new();
        for (sp, item, uid, member, role, ts) in rows {
            let stamp = {
                let mut h = blake3::Hasher::new();
                h.update(&uid);
                h.update(member.as_bytes());
                h.update(role.as_bytes());
                h.update(&ts.to_le_bytes());
                u64::from_le_bytes(h.finalize().as_bytes()[..8].try_into().unwrap_or([0; 8]))
            };
            let read = readable.contains(&member);
            let admin = role == "admin" && writable.contains(&member);
            let write = (role == "write" || role == "admin") && writable.contains(&member);
            if !read && !write {
                continue;
            }
            match out.iter_mut().find(|(s, g)| *s == sp && g.item == item) {
                Some((_, g)) => {
                    g.read |= read;
                    g.write |= write;
                    g.admin |= admin;
                    g.stamp ^= stamp;
                }
                None => out.push((
                    sp,
                    Grant {
                        item,
                        uid: arr16(&uid),
                        read: read || write,
                        write,
                        admin,
                        stamp,
                    },
                )),
            }
        }
        Ok(out)
    }

    /// The rights of a principal on an item: the maximum of `base` (what the space gives it, `(read, write)`) and every grant on the
    /// item or one of its ancestors. Not "the nearest grant": `write` on `A` and `read` on `A/B` is still `write` in `B`.
    pub fn rights(&self, base: (bool, bool), grants: &[Grant], item: i64) -> Result<(bool, bool)> {
        if (base.0 && base.1) || grants.is_empty() {
            return Ok(base);
        }
        self.read(|c| Self::rights_in(c, base, grants, item))
    }

    pub(crate) fn rights_in(
        c: &Connection,
        base: (bool, bool),
        grants: &[Grant],
        item: i64,
    ) -> Result<(bool, bool)> {
        let (mut read, mut write) = base;
        for a in chain_in(c, item)? {
            if let Some(g) = grants.iter().find(|g| g.item == a) {
                read |= g.read;
                write |= g.write;
            }
        }
        Ok((read, write))
    }

    /// May the principal manage who has `item` (a folder)? The owner of the space always may (`owner`); otherwise an admin grant on
    /// the folder or on ANY ancestor does: the maximum over the whole chain, like the rights.
    pub fn can_manage_folder(&self, owner: bool, grants: &[Grant], item: i64) -> Result<bool> {
        if owner {
            return Ok(true);
        }
        if !grants.iter().any(|g| g.admin) {
            return Ok(false);
        }
        self.read(|c| {
            Ok(chain_in(c, item)?
                .iter()
                .any(|a| grants.iter().any(|g| g.admin && g.item == *a)))
        })
    }

    /// The topmost grants: a grant under another grant of the same principal is not a root of its own.
    pub fn top_roots(&self, grants: &[Grant]) -> Result<Vec<Grant>> {
        if grants.len() < 2 {
            return Ok(grants.to_vec());
        }
        self.read(|c| {
            let mut out = Vec::new();
            for g in grants {
                let above = chain_in(c, g.item)?;
                if !above
                    .iter()
                    .skip(1)
                    .any(|a| grants.iter().any(|o| o.item == *a))
                {
                    out.push(g.clone());
                }
            }
            Ok(out)
        })
    }

    /// Is `item` inside (or one of) the folders `roots`?
    pub fn is_inside(&self, item: i64, roots: &[i64]) -> Result<bool> {
        self.read(|c| inside_in(c, item, roots))
    }

    // ---- housekeeping inside a delete transaction ---------------------------------------------------

    /// Drop the grants on `root` and on every live folder below it. Call it BEFORE the subtree is marked deleted.
    pub(crate) fn drop_folder_grants_under(tx: &Connection, root: i64) -> Result<()> {
        tx.execute(
            "DELETE FROM folder_member WHERE item_uid IN (SELECT uid FROM item WHERE id IN
               (WITH RECURSIVE sub(id) AS (SELECT ?1 UNION ALL SELECT item.id FROM item JOIN sub ON item.parent=sub.id WHERE item.deleted=0)
                SELECT id FROM sub))",
            [root],
        )?;
        Ok(())
    }

    /// Drop the grants on one item.
    pub(crate) fn drop_folder_grants_of(tx: &Connection, id: i64) -> Result<()> {
        tx.execute(
            "DELETE FROM folder_member WHERE item_uid IN (SELECT uid FROM item WHERE id=?1)",
            [id],
        )?;
        Ok(())
    }
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use crate::commit::Put;
    use crate::model::{Actor, Base, Meta, SpaceInfo};
    use crate::store::StoreConfig;
    use crate::testutil::tmpdir;

    pub(crate) fn rel(p: &str) -> Vec<String> {
        p.split('/')
            .filter(|c| !c.is_empty())
            .map(str::to_owned)
            .collect()
    }

    pub(crate) fn mk() -> (Store, SpaceInfo) {
        let d = tmpdir("folder");
        let s = Store::open(vec![("main".into(), d)], StoreConfig::default()).unwrap();
        let sp = s
            .add_space("personal-alice", "personal", "alice", "main", None)
            .unwrap();
        s.set_folder_sharing(true);
        (s, sp)
    }

    pub(crate) fn dir(s: &Store, sp: &SpaceInfo, p: &str) -> Meta {
        s.commit_mkdir(sp, &rel(p), &Actor::new("t")).unwrap()
    }

    pub(crate) fn file(s: &Store, sp: &SpaceInfo, p: &str, data: &[u8]) -> Meta {
        let st = s.stage_path(sp);
        std::fs::write(&st, data).unwrap();
        let a = Actor::new("t");
        s.commit_put(sp, &rel(p), &st, &Put::new(&Base::Any, &a))
            .unwrap()
    }

    pub(crate) fn mv(s: &Store, sp: &SpaceInfo, from: &str, to: &str) -> Meta {
        s.commit_move(
            sp,
            &rel(from),
            &rel(to),
            false,
            &Base::Any,
            &Actor::new("t"),
        )
        .unwrap()
    }

    pub(crate) fn rm(s: &Store, sp: &SpaceInfo, p: &str) -> Meta {
        s.commit_delete(sp, &rel(p), &Base::Any, &Actor::new("t"))
            .unwrap()
    }

    fn sc(v: &[&str]) -> Vec<String> {
        v.iter().map(|s| (*s).to_owned()).collect()
    }

    /// The fixed tree of the matrix: `/A`, `/A/B`, `/A/B/f.txt`, `/A/g.txt`, `/C`, `/C/h.txt`.
    fn tree(s: &Store, sp: &SpaceInfo) -> Vec<(&'static str, Meta)> {
        let a = dir(s, sp, "A");
        let b = dir(s, sp, "A/B");
        let f = file(s, sp, "A/B/f.txt", b"f");
        let g = file(s, sp, "A/g.txt", b"g");
        let c = dir(s, sp, "C");
        let h = file(s, sp, "C/h.txt", b"h");
        vec![
            ("A", a),
            ("A/B", b),
            ("A/B/f.txt", f),
            ("A/g.txt", g),
            ("C", c),
            ("C/h.txt", h),
        ]
    }

    fn uid_of<'a>(t: &'a [(&str, Meta)], p: &str) -> &'a Meta {
        &t.iter().find(|(n, _)| *n == p).unwrap().1
    }

    fn grant(s: &Store, sp: &SpaceInfo, t: &[(&str, Meta)], p: &str, who: &str, role: Role) {
        s.set_folder_member(sp.id, "alice", &uid_of(t, p).uid, who, role, "alice")
            .unwrap();
    }

    /// The independent oracle of the matrix: prefix logic over paths, nothing shared with the implementation.
    fn oracle(grants: &[(&str, Role)], pos: &str, rw_token: bool) -> (bool, bool) {
        let under = |root: &str| pos == root || pos.starts_with(&format!("{root}/"));
        let mut read = false;
        let mut write = false;
        for (root, role) in grants {
            if under(root) {
                read = true;
                if *role == Role::Write && rw_token {
                    write = true;
                }
            }
        }
        (read, write)
    }

    #[test]
    fn the_rights_are_the_maximum_over_every_grant_on_the_chain_and_match_the_golden_file() {
        let positions = ["", "A", "A/B", "A/B/f.txt", "A/g.txt", "C", "C/h.txt"];
        let cases: Vec<(&str, Vec<(&str, Role)>)> = vec![
            ("none", vec![]),
            ("read@A", vec![("A", Role::Read)]),
            ("write@A", vec![("A", Role::Write)]),
            (
                "write@A+read@A/B",
                vec![("A", Role::Write), ("A/B", Role::Read)],
            ),
            (
                "read@A+write@A/B",
                vec![("A", Role::Read), ("A/B", Role::Write)],
            ),
            ("read@A/B", vec![("A/B", Role::Read)]),
            (
                "write@A/B+read@C",
                vec![("A/B", Role::Write), ("C", Role::Read)],
            ),
        ];
        let mut lines = Vec::new();
        for (label, grants) in &cases {
            for rw_token in [true, false] {
                let (s, sp) = mk();
                let t = tree(&s, &sp);
                for (p, role) in grants {
                    grant(&s, &sp, &t, p, "bob", *role);
                }
                let readable = sc(&["bob"]);
                let writable = if rw_token { sc(&["bob"]) } else { vec![] };
                let gs = s.grants_for(sp.id, &readable, &writable).unwrap();
                for pos in positions {
                    let id = if pos.is_empty() {
                        sp.root_item
                    } else {
                        uid_of(&t, pos).id
                    };
                    let got = s.rights((false, false), &gs, id).unwrap();
                    assert_eq!(
                        got,
                        oracle(grants, pos, rw_token),
                        "{label} rw={rw_token} at {pos:?}"
                    );
                    lines.push(
                        serde_json::json!({"grants": label, "token": if rw_token {"rw"} else {"ro"},
                            "space_role": "none", "pos": pos, "read": got.0, "write": got.1})
                            .to_string(),
                    );
                }
            }
        }
        // a member of the space itself: the space role is a floor, a grant can only raise it
        for (label, base) in [("space-read", (true, false)), ("space-write", (true, true))] {
            let (s, sp) = mk();
            let t = tree(&s, &sp);
            grant(&s, &sp, &t, "A/B", "bob", Role::Write);
            let gs = s.grants_for(sp.id, &sc(&["bob"]), &sc(&["bob"])).unwrap();
            for pos in positions {
                let id = if pos.is_empty() {
                    sp.root_item
                } else {
                    uid_of(&t, pos).id
                };
                let got = s.rights(base, &gs, id).unwrap();
                let inside = pos == "A/B" || pos.starts_with("A/B/");
                assert_eq!(got, (true, base.1 || inside), "{label} at {pos:?}");
                lines.push(
                    serde_json::json!({"grants": "write@A/B", "token": "rw", "space_role": label,
                        "pos": pos, "read": got.0, "write": got.1})
                    .to_string(),
                );
            }
        }
        let text = lines.join("\n") + "\n";
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../../shared/authz-golden/files-folder-rights.jsonl");
        if std::env::var_os("ERI_FILES_GOLDEN_WRITE").is_some() {
            std::fs::write(&path, &text).unwrap();
        }
        let want = std::fs::read_to_string(&path).unwrap_or_default();
        assert_eq!(
            want, text,
            "shared/authz-golden/files-folder-rights.jsonl is stale: ERI_FILES_GOLDEN_WRITE=1 cargo test -p eri-files-core folder"
        );
    }

    /// Who may manage a folder: the owner, or an admin grant on the folder or any ancestor (never a lower one, never a read-only token).
    #[test]
    fn the_right_to_manage_is_the_maximum_over_the_chain_and_matches_the_golden_file() {
        let positions = ["", "A", "A/B", "A/B/f.txt", "A/g.txt", "C", "C/h.txt"];
        let cases: Vec<(&str, Vec<(&str, Role)>)> = vec![
            ("none", vec![]),
            ("write@A", vec![("A", Role::Write)]),
            ("admin@A", vec![("A", Role::Admin)]),
            ("admin@A/B", vec![("A/B", Role::Admin)]),
            (
                "admin@A+read@A/B",
                vec![("A", Role::Admin), ("A/B", Role::Read)],
            ),
            (
                "read@A+admin@A/B",
                vec![("A", Role::Read), ("A/B", Role::Admin)],
            ),
            (
                "admin@A/B+write@C",
                vec![("A/B", Role::Admin), ("C", Role::Write)],
            ),
        ];
        let mut lines = Vec::new();
        for (label, grants) in &cases {
            for rw_token in [true, false] {
                for owner in [false, true] {
                    let (s, sp) = mk();
                    let t = tree(&s, &sp);
                    for (p, role) in grants {
                        grant(&s, &sp, &t, p, "bob", *role);
                    }
                    let readable = sc(&["bob"]);
                    let writable = if rw_token { sc(&["bob"]) } else { vec![] };
                    let gs = s.grants_for(sp.id, &readable, &writable).unwrap();
                    for pos in positions {
                        let id = if pos.is_empty() {
                            sp.root_item
                        } else {
                            uid_of(&t, pos).id
                        };
                        let got = s.can_manage_folder(owner, &gs, id).unwrap();
                        let under = |r: &str| pos == r || pos.starts_with(&format!("{r}/"));
                        let want = owner
                            || (rw_token
                                && grants
                                    .iter()
                                    .any(|(r, role)| *role == Role::Admin && under(r)));
                        assert_eq!(got, want, "{label} rw={rw_token} owner={owner} at {pos:?}");
                        // admin is write: the pair says so too
                        let rw = s.rights((false, false), &gs, id).unwrap();
                        if got && !owner {
                            assert_eq!(rw, (true, true), "{label} at {pos:?}");
                        }
                        lines.push(
                            serde_json::json!({"grants": label, "token": if rw_token {"rw"} else {"ro"},
                                "owner": owner, "pos": pos, "manage": got})
                            .to_string(),
                        );
                    }
                }
            }
        }
        let text = lines.join("\n") + "\n";
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../../shared/authz-golden/files-folder-manage.jsonl");
        if std::env::var_os("ERI_FILES_GOLDEN_WRITE").is_some() {
            std::fs::write(&path, &text).unwrap();
        }
        let want = std::fs::read_to_string(&path).unwrap_or_default();
        assert_eq!(
            want, text,
            "shared/authz-golden/files-folder-manage.jsonl is stale: ERI_FILES_GOLDEN_WRITE=1 cargo test -p eri-files-core folder"
        );
    }

    #[test]
    fn an_admin_grant_is_stored_as_write_with_a_flag_and_reads_back_as_admin() {
        let (s, sp) = mk();
        let t = tree(&s, &sp);
        grant(&s, &sp, &t, "A", "bob", Role::Admin);
        let on = s.folder_members_on(sp.id, &uid_of(&t, "A").uid).unwrap();
        assert_eq!(on[0].role, Role::Admin);
        let c = s.reader().unwrap();
        let (role, admin): (String, i64) = c
            .query_row("SELECT role,admin FROM folder_member", [], |r| {
                Ok((r.get(0)?, r.get(1)?))
            })
            .unwrap();
        assert_eq!((role.as_str(), admin), ("write", 1));
        // the same member back to write drops the flag; the space table never takes admin
        grant(&s, &sp, &t, "A", "bob", Role::Write);
        assert_eq!(
            s.folder_members_on(sp.id, &uid_of(&t, "A").uid).unwrap()[0].role,
            Role::Write
        );
        assert!(
            s.set_member(sp.id, "alice", "bob", Role::Admin, "alice")
                .is_err()
        );
    }

    #[test]
    fn inheritance_is_a_maximum_not_the_nearest_grant() {
        let (s, sp) = mk();
        let t = tree(&s, &sp);
        grant(&s, &sp, &t, "A", "bob", Role::Write);
        grant(&s, &sp, &t, "A/B", "bob", Role::Read);
        let gs = s.grants_for(sp.id, &sc(&["bob"]), &sc(&["bob"])).unwrap();
        let f = uid_of(&t, "A/B/f.txt").id;
        assert_eq!(s.rights((false, false), &gs, f).unwrap(), (true, true));
        // and the lower grant is a root only when nothing above it is granted
        let roots = s.top_roots(&gs).unwrap();
        assert_eq!(roots.len(), 1);
        assert_eq!(roots[0].item, uid_of(&t, "A").id);
    }

    #[test]
    fn two_scopes_of_one_principal_merge_and_a_read_only_scope_never_writes() {
        let (s, sp) = mk();
        let t = tree(&s, &sp);
        grant(&s, &sp, &t, "A", "bob", Role::Write);
        grant(&s, &sp, &t, "A/B", "family", Role::Read);
        let f = uid_of(&t, "A/B/f.txt").id;
        // bob can read and write, family only read: a token with both readable and only family writable cannot write
        let gs = s
            .grants_for(sp.id, &sc(&["bob", "family"]), &sc(&["family"]))
            .unwrap();
        assert_eq!(s.rights((false, false), &gs, f).unwrap(), (true, false));
        let gs = s
            .grants_for(sp.id, &sc(&["bob", "family"]), &sc(&["bob"]))
            .unwrap();
        assert_eq!(s.rights((false, false), &gs, f).unwrap(), (true, true));
        // somebody else holds nothing
        assert!(
            s.grants_for(sp.id, &sc(&["carol"]), &sc(&["carol"]))
                .unwrap()
                .is_empty()
        );
    }

    #[test]
    fn rename_and_move_of_the_folder_or_of_a_parent_keep_the_grant() {
        let (s, sp) = mk();
        let t = tree(&s, &sp);
        grant(&s, &sp, &t, "A/B", "bob", Role::Write);
        let b = uid_of(&t, "A/B");
        let f = uid_of(&t, "A/B/f.txt").id;
        let check = |s: &Store| {
            let gs = s.grants_for(sp.id, &sc(&["bob"]), &sc(&["bob"])).unwrap();
            assert_eq!(gs.len(), 1, "the grant is still there");
            assert_eq!(gs[0].uid, b.uid);
            assert_eq!(s.rights((false, false), &gs, f).unwrap(), (true, true));
            let g = uid_of(&t, "A/g.txt").id;
            assert_eq!(
                s.rights((false, false), &gs, g).unwrap(),
                (false, false),
                "a sibling is still outside"
            );
        };
        mv(&s, &sp, "A/B", "A/B2");
        check(&s);
        mv(&s, &sp, "A", "A9");
        check(&s);
        mv(&s, &sp, "A9/B2", "C/B3");
        check(&s);
    }

    #[test]
    fn deleting_the_folder_or_a_parent_removes_the_grants_and_a_restore_does_not_bring_them_back() {
        let (s, sp) = mk();
        let t = tree(&s, &sp);
        grant(&s, &sp, &t, "A/B", "bob", Role::Read);
        grant(&s, &sp, &t, "A", "carol", Role::Read);
        rm(&s, &sp, "A");
        let n: i64 = s
            .read(|c| Ok(c.query_row("SELECT count(*) FROM folder_member", [], |r| r.get(0))?))
            .unwrap();
        assert_eq!(n, 0, "both grants went with the delete");
        let (tid, ..) = s.trash_list(sp.id).unwrap().remove(0);
        s.restore_trash(&sp, tid, &Actor::new("t")).unwrap();
        assert!(
            s.grants_for(sp.id, &sc(&["bob", "carol"]), &sc(&[]))
                .unwrap()
                .is_empty()
        );
        // an external delete seen by the scanner does the same
        let (s2, sp2) = mk();
        let t2 = tree(&s2, &sp2);
        grant(&s2, &sp2, &t2, "C", "bob", Role::Read);
        std::fs::remove_dir_all(sp2.root.join("C")).unwrap();
        s2.scan_space(&sp2, &crate::scan::ScanOpts::default())
            .unwrap();
        let n: i64 = s2
            .read(|c| Ok(c.query_row("SELECT count(*) FROM folder_member", [], |r| r.get(0))?))
            .unwrap();
        assert_eq!(
            n, 0,
            "a folder deleted behind our back loses its grants too"
        );
    }

    #[test]
    fn the_switch_off_grants_nothing_even_with_a_row_written_straight_into_the_table() {
        let (s, sp) = mk();
        let t = tree(&s, &sp);
        s.set_folder_sharing(false);
        s.writer()
            .unwrap()
            .execute(
                "INSERT INTO folder_member(space,item_uid,member,role,granted_by,ts) VALUES(?1,?2,'bob','write','alice',1)",
                params![sp.id, uid_of(&t, "A").uid.as_slice()],
            )
            .unwrap();
        assert!(
            s.grants_for(sp.id, &sc(&["bob"]), &sc(&["bob"]))
                .unwrap()
                .is_empty()
        );
        assert!(
            s.all_grants_for(&sc(&["bob"]), &sc(&["bob"]))
                .unwrap()
                .is_empty()
        );
        s.set_folder_sharing(true);
        assert_eq!(
            s.grants_for(sp.id, &sc(&["bob"]), &sc(&["bob"]))
                .unwrap()
                .len(),
            1
        );
    }

    #[test]
    fn a_grant_is_refused_on_the_root_the_owner_or_nonsense_and_admin_on_a_file() {
        let (s, sp) = mk();
        let t = tree(&s, &sp);
        let root = s.get(sp.root_item).unwrap().unwrap();
        let on = |uid: &[u8; 16], who: &str| {
            s.set_folder_member(sp.id, "alice", uid, who, Role::Read, "alice")
        };
        assert!(
            on(&root.uid, "bob").is_err(),
            "the space root is a space grant"
        );
        // SPEC 1001 F1: a file takes read or write, never admin
        assert!(on(&uid_of(&t, "A/g.txt").uid, "bob").is_ok(), "a file");
        assert!(
            s.set_folder_member(
                sp.id,
                "alice",
                &uid_of(&t, "A/g.txt").uid,
                "bob",
                Role::Admin,
                "alice"
            )
            .is_err(),
            "no admin on a file"
        );
        assert!(on(&uid_of(&t, "A").uid, "alice").is_err(), "the owner");
        for who in ["", "all", "Bob", "a b", "bob/../x"] {
            assert!(on(&uid_of(&t, "A").uid, who).is_err(), "{who:?}");
        }
        assert!(on(&[7_u8; 16], "bob").is_err(), "unknown uid");
        // a folder of another space is not a folder of this one
        let other = s
            .add_space("personal-carol", "personal", "carol", "main", None)
            .unwrap();
        assert!(
            s.set_folder_member(
                other.id,
                "carol",
                &uid_of(&t, "A").uid,
                "bob",
                Role::Read,
                "carol"
            )
            .is_err()
        );
        // idempotent, and the role can be changed
        on(&uid_of(&t, "A").uid, "bob").unwrap();
        on(&uid_of(&t, "A").uid, "bob").unwrap();
        s.set_folder_member(
            sp.id,
            "alice",
            &uid_of(&t, "A").uid,
            "bob",
            Role::Write,
            "alice",
        )
        .unwrap();
        let m = s.folder_members_on(sp.id, &uid_of(&t, "A").uid).unwrap();
        assert_eq!(m.len(), 1);
        assert_eq!(m[0].role, Role::Write);
        assert!(
            s.remove_folder_member(sp.id, &uid_of(&t, "A").uid, "bob")
                .unwrap()
        );
        assert!(
            !s.remove_folder_member(sp.id, &uid_of(&t, "A").uid, "bob")
                .unwrap()
        );
    }

    #[test]
    fn the_sheet_lists_inherited_grants_and_the_owner_view_lists_every_share() {
        let (s, sp) = mk();
        let t = tree(&s, &sp);
        grant(&s, &sp, &t, "A", "bob", Role::Write);
        grant(&s, &sp, &t, "A/B", "carol", Role::Read);
        let above = s.folder_members_above(sp.id, uid_of(&t, "A/B").id).unwrap();
        assert_eq!(above.len(), 1);
        assert_eq!(
            (above[0].1.as_str(), above[0].2.member.as_str()),
            ("A", "bob")
        );
        let all = s.folder_shares(sp.id).unwrap();
        assert_eq!(all.len(), 2);
        // a deleted folder is not listed
        rm(&s, &sp, "C");
        assert_eq!(s.folder_shares(sp.id).unwrap().len(), 2);
    }
}

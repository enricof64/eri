// SPDX-License-Identifier: MPL-2.0
//! Space membership and advisory locks (F4, spec 992.13 to 992.16).
//!
//! * `space_member`: besides the scope that owns a space, other authenticated scopes (`alice`, `family`, ...) can be
//!   given `read` or `write`. There are no anonymous grants. The table is read on every request by the server, so a
//!   removed row ends access at once; nothing in this file caches.
//! * `file_lock`: advisory locks with a TTL. They are information for clients; no commit consults them.

use crate::model::{Error, Result};
use crate::store::Store;
use crate::time::now_secs;
use rusqlite::{OptionalExtension, params};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Role {
    Read,
    Write,
    /// A FOLDER grant only: write, plus the right to manage who else has the folder. Never a space role.
    Admin,
}

impl Role {
    pub fn parse(s: &str) -> Option<Role> {
        match s {
            "read" => Some(Role::Read),
            "write" => Some(Role::Write),
            _ => None,
        }
    }
    /// The roles a folder grant can carry (`admin` too).
    pub fn parse_folder(s: &str) -> Option<Role> {
        match s {
            "admin" => Some(Role::Admin),
            other => Role::parse(other),
        }
    }
    pub fn as_str(self) -> &'static str {
        match self {
            Role::Read => "read",
            Role::Write => "write",
            Role::Admin => "admin",
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Member {
    pub member: String,
    pub role: Role,
    pub granted_by: String,
    pub ts: i64,
}

/// A scope name: what `allowed_scopes` can carry (`alice`, `family`, `ws_01h...`, `personal:alice`).
pub fn valid_member(s: &str) -> bool {
    !s.is_empty()
        && s.len() <= 128
        && s != "all"
        && s.bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b"-_.:+".contains(&b))
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Lock {
    pub id: i64,
    pub item: i64,
    pub owner: String,
    pub token: String,
    pub ts: i64,
    pub expires: i64,
}

pub const LOCK_MIN_TTL: i64 = 60;
pub const LOCK_MAX_TTL: i64 = 24 * 3600;
pub const LOCK_DEFAULT_TTL: i64 = 3600;

fn new_token_hex() -> Result<String> {
    use std::io::Read;
    let mut b = [0_u8; 16];
    std::fs::File::open("/dev/urandom")?.read_exact(&mut b)?;
    Ok(crate::model::hex(&b))
}

pub enum LockOutcome {
    Taken(Lock),
    /// Somebody else holds it.
    Held(Lock),
}

impl Store {
    // ---- membership -------------------------------------------------------------------------------

    /// Grant (or change) `member`'s role in a space. The owning scope itself is refused: it already has everything.
    pub fn set_member(
        &self,
        space: i64,
        owner_scope: &str,
        member: &str,
        role: Role,
        by: &str,
    ) -> Result<()> {
        if !valid_member(member) || member == owner_scope || role == Role::Admin {
            return Err(Error::InvalidName);
        }
        let c = self.writer()?;
        c.execute(
            "INSERT INTO space_member(space,member,role,granted_by,ts) VALUES(?1,?2,?3,?4,?5)
             ON CONFLICT(space,member) DO UPDATE SET role=excluded.role, granted_by=excluded.granted_by, ts=excluded.ts",
            params![space, member, role.as_str(), by, now_secs()],
        )?;
        Ok(())
    }

    /// Remove a grant. The next request of that member is the first one refused (no cache to wait out).
    pub fn remove_member(&self, space: i64, member: &str) -> Result<bool> {
        let c = self.writer()?;
        Ok(c.execute(
            "DELETE FROM space_member WHERE space=?1 AND member=?2",
            params![space, member],
        )? > 0)
    }

    pub fn members(&self, space: i64) -> Result<Vec<Member>> {
        self.read(|c| {
            let mut st = c.prepare_cached(
                "SELECT member,role,granted_by,ts FROM space_member WHERE space=?1 ORDER BY member",
            )?;
            let v = st
                .query_map([space], |r| {
                    Ok((
                        r.get::<_, String>(0)?,
                        r.get::<_, String>(1)?,
                        r.get(2)?,
                        r.get(3)?,
                    ))
                })?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            Ok(v.into_iter()
                .filter_map(|(m, role, granted_by, ts)| {
                    Some(Member {
                        member: m,
                        role: Role::parse(&role)?,
                        granted_by,
                        ts,
                    })
                })
                .collect())
        })
    }

    /// The best role any of `scopes` has in the space through membership, from the database right now.
    pub fn member_role(&self, space: i64, scopes: &[String]) -> Result<Option<Role>> {
        if scopes.is_empty() {
            return Ok(None);
        }
        self.read(|c| {
            let mut st = c.prepare_cached("SELECT member,role FROM space_member WHERE space=?1")?;
            let rows = st
                .query_map([space], |r| {
                    Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))
                })?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            let mut best = None;
            for (m, role) in rows {
                if scopes.contains(&m) {
                    match Role::parse(&role) {
                        Some(Role::Write) => return Ok(Some(Role::Write)),
                        Some(Role::Read) => best = Some(Role::Read),
                        // a space role is never admin (the table cannot hold it)
                        Some(Role::Admin) | None => {}
                    }
                }
            }
            Ok(best)
        })
    }

    /// Read and write rights that membership gives to a principal: `read` when any of its READABLE scopes is a member, `write`
    /// only when a member scope it can WRITE holds the `write` role (a read-only token never gains write through a grant).
    pub fn member_access(
        &self,
        space: i64,
        readable: &[String],
        writable: &[String],
    ) -> Result<(bool, bool)> {
        if readable.is_empty() {
            return Ok((false, false));
        }
        self.read(|c| {
            let mut st = c.prepare_cached("SELECT member,role FROM space_member WHERE space=?1")?;
            let rows = st
                .query_map([space], |r| {
                    Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))
                })?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            let read = rows.iter().any(|(m, _)| readable.iter().any(|s| s == m));
            let write = rows
                .iter()
                .any(|(m, role)| role == "write" && writable.iter().any(|s| s == m));
            Ok((read, write))
        })
    }

    // ---- advisory locks ---------------------------------------------------------------------------

    fn purge_locks(c: &rusqlite::Connection) -> Result<()> {
        c.execute("DELETE FROM file_lock WHERE expires<=?1", [now_secs()])?;
        Ok(())
    }

    /// Take (or refresh, when `owner` already holds it) the lock of an item. It never refuses anything but another
    /// holder's second lock: it is advice for clients, and no commit looks at it.
    pub fn lock_take(&self, space: i64, item: i64, owner: &str, ttl_s: i64) -> Result<LockOutcome> {
        let ttl = ttl_s.clamp(LOCK_MIN_TTL, LOCK_MAX_TTL);
        let c = self.writer()?;
        Self::purge_locks(&c)?;
        let now = now_secs();
        if let Some(l) = Self::lock_of(&c, item)? {
            if l.owner != owner {
                return Ok(LockOutcome::Held(l));
            }
            c.execute(
                "UPDATE file_lock SET expires=?2, ts=?3 WHERE id=?1",
                params![l.id, now + ttl, now],
            )?;
            return Ok(LockOutcome::Taken(Lock {
                expires: now + ttl,
                ts: now,
                ..l
            }));
        }
        let token = format!("lk_{}", new_token_hex()?);
        c.execute(
            "INSERT INTO file_lock(space,item,owner,token,ts,expires) VALUES(?1,?2,?3,?4,?5,?6)",
            params![space, item, owner, token, now, now + ttl],
        )?;
        Ok(LockOutcome::Taken(Lock {
            id: c.last_insert_rowid(),
            item,
            owner: owner.to_owned(),
            token,
            ts: now,
            expires: now + ttl,
        }))
    }

    fn lock_of(c: &rusqlite::Connection, item: i64) -> Result<Option<Lock>> {
        Ok(c.query_row(
            "SELECT id,item,owner,token,ts,expires FROM file_lock WHERE item=?1 AND expires>?2",
            params![item, now_secs()],
            |r| {
                Ok(Lock {
                    id: r.get(0)?,
                    item: r.get(1)?,
                    owner: r.get(2)?,
                    token: r.get(3)?,
                    ts: r.get(4)?,
                    expires: r.get(5)?,
                })
            },
        )
        .optional()?)
    }

    /// Extend a lock you hold by its token.
    pub fn lock_refresh(&self, space: i64, token: &str, ttl_s: i64) -> Result<Option<Lock>> {
        let ttl = ttl_s.clamp(LOCK_MIN_TTL, LOCK_MAX_TTL);
        let c = self.writer()?;
        Self::purge_locks(&c)?;
        let now = now_secs();
        let n = c.execute(
            "UPDATE file_lock SET expires=?3, ts=?4 WHERE token=?1 AND space=?2",
            params![token, space, now + ttl, now],
        )?;
        if n == 0 {
            return Ok(None);
        }
        Ok(c.query_row(
            "SELECT id,item,owner,token,ts,expires FROM file_lock WHERE token=?1",
            [token],
            |r| {
                Ok(Lock {
                    id: r.get(0)?,
                    item: r.get(1)?,
                    owner: r.get(2)?,
                    token: r.get(3)?,
                    ts: r.get(4)?,
                    expires: r.get(5)?,
                })
            },
        )
        .optional()?)
    }

    /// Release by token (the holder), or by item for an owner of the space (`force`). Returns whether one was removed.
    pub fn lock_release(&self, space: i64, token: Option<&str>, item: Option<i64>) -> Result<bool> {
        let c = self.writer()?;
        let n = match (token, item) {
            (Some(t), _) => c.execute(
                "DELETE FROM file_lock WHERE token=?1 AND space=?2",
                params![t, space],
            )?,
            (None, Some(i)) => c.execute(
                "DELETE FROM file_lock WHERE item=?1 AND space=?2",
                params![i, space],
            )?,
            _ => 0,
        };
        Ok(n > 0)
    }

    /// Live locks of a space (all of them, or one item's).
    pub fn locks(&self, space: i64, item: Option<i64>) -> Result<Vec<Lock>> {
        {
            let c = self.writer()?;
            Self::purge_locks(&c)?;
        }
        self.read(|c| {
            let mut st = c.prepare_cached(
                "SELECT id,item,owner,token,ts,expires FROM file_lock WHERE space=?1 AND (?2 IS NULL OR item=?2) AND expires>?3 ORDER BY id",
            )?;
            let v = st
                .query_map(params![space, item, now_secs()], |r| {
                    Ok(Lock {
                        id: r.get(0)?,
                        item: r.get(1)?,
                        owner: r.get(2)?,
                        token: r.get(3)?,
                        ts: r.get(4)?,
                        expires: r.get(5)?,
                    })
                })?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            Ok(v)
        })
    }

    /// The live lock on an item, if any (for `locked_by` on a response).
    pub fn lock_on(&self, item: i64) -> Result<Option<Lock>> {
        self.read(|c| Self::lock_of(c, item))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::model::Actor;
    use crate::store::StoreConfig;
    use crate::testutil::tmpdir;

    fn mk() -> (Store, crate::model::SpaceInfo) {
        let d = tmpdir("members");
        let s = Store::open(vec![("main".into(), d)], StoreConfig::default()).unwrap();
        let sp = s
            .add_space("personal-alice", "personal", "alice", "main", None)
            .unwrap();
        (s, sp)
    }

    #[test]
    fn a_grant_is_live_the_moment_it_is_written_and_gone_the_moment_it_is_removed() {
        let (s, sp) = mk();
        let bob = vec!["bob".to_owned()];
        assert_eq!(s.member_role(sp.id, &bob).unwrap(), None);
        s.set_member(sp.id, "alice", "bob", Role::Read, "alice")
            .unwrap();
        assert_eq!(s.member_role(sp.id, &bob).unwrap(), Some(Role::Read));
        s.set_member(sp.id, "alice", "bob", Role::Write, "alice")
            .unwrap();
        assert_eq!(s.member_role(sp.id, &bob).unwrap(), Some(Role::Write));
        assert_eq!(s.members(sp.id).unwrap().len(), 1);
        assert!(s.remove_member(sp.id, "bob").unwrap());
        assert_eq!(s.member_role(sp.id, &bob).unwrap(), None);
        assert!(!s.remove_member(sp.id, "bob").unwrap());
    }

    #[test]
    fn nonsense_members_are_refused() {
        let (s, sp) = mk();
        for m in [
            "",
            "all",
            "Bob",
            "a b",
            "alice",
            &"x".repeat(200),
            "bob/../x",
        ] {
            assert!(
                s.set_member(sp.id, "alice", m, Role::Read, "alice")
                    .is_err(),
                "{m:?}"
            );
        }
        let _ = Actor::new("t");
    }

    #[test]
    fn a_lock_is_held_by_one_person_expires_and_refreshes() {
        let (s, sp) = mk();
        let a = match s.lock_take(sp.id, 7, "alice", 3600).unwrap() {
            LockOutcome::Taken(l) => l,
            LockOutcome::Held(_) => panic!("free item"),
        };
        match s.lock_take(sp.id, 7, "bob", 3600).unwrap() {
            LockOutcome::Held(l) => assert_eq!(l.owner, "alice"),
            LockOutcome::Taken(_) => panic!("two holders"),
        }
        // the holder asking again refreshes (same token)
        match s.lock_take(sp.id, 7, "alice", 7200).unwrap() {
            LockOutcome::Taken(l) => {
                assert_eq!(l.token, a.token);
                assert!(l.expires >= a.expires);
            }
            LockOutcome::Held(_) => panic!(),
        }
        assert_eq!(s.locks(sp.id, Some(7)).unwrap().len(), 1);
        // expiry: force it into the past
        s.writer()
            .unwrap()
            .execute("UPDATE file_lock SET expires=1", [])
            .unwrap();
        assert!(s.lock_on(7).unwrap().is_none());
        assert!(s.locks(sp.id, None).unwrap().is_empty());
        match s.lock_take(sp.id, 7, "bob", 60).unwrap() {
            LockOutcome::Taken(l) => assert_eq!(l.owner, "bob"),
            LockOutcome::Held(_) => panic!("an expired lock still held the item"),
        }
        let l = s.locks(sp.id, None).unwrap().remove(0);
        assert!(s.lock_refresh(sp.id, &l.token, 600).unwrap().is_some());
        assert!(s.lock_refresh(sp.id, "lk_nope", 600).unwrap().is_none());
        assert!(s.lock_release(sp.id, Some(&l.token), None).unwrap());
        assert!(s.lock_on(7).unwrap().is_none());
        // the ttl is clamped
        match s.lock_take(sp.id, 8, "bob", 1).unwrap() {
            LockOutcome::Taken(l) => assert!(l.expires - l.ts >= LOCK_MIN_TTL),
            LockOutcome::Held(_) => panic!(),
        }
    }
}

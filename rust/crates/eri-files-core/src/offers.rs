// SPDX-License-Identifier: MPL-2.0
//! Offers of a space or a folder to a person (`share_invite`, schema v9). An offer is NOT a grant: it gives no access, no access
//! query reads it, and the person's answer is what writes the ordinary `space_member` / `folder_member` row. Revoking an offer
//! therefore never has to unpick access, and a pending offer can never leak anything.

use crate::members::Role;
use crate::model::{Error, Result};
use crate::store::Store;
use crate::time::now_secs;
use rusqlite::params;

/// An offer left unanswered this long is as good as withdrawn.
pub const OFFER_TTL_SECS: i64 = 30 * 24 * 3600;

#[derive(Clone, Debug)]
pub struct Offer {
    pub id: i64,
    pub space: i64,
    /// The folder offered (its public id); `None`: the whole space.
    pub item_uid: Option<[u8; 16]>,
    pub member: String,
    pub role: Role,
    pub invited_by: String,
    /// `owner`: made as (a co-owner of) the space; `folder`: made as an admin of the folder, re-checked at accept time.
    pub basis: String,
    pub created: i64,
    pub expires: i64,
    /// `pending`, `accepted`, `declined`, `revoked`.
    pub status: String,
    pub answered: Option<i64>,
}

impl Offer {
    /// What the person sees: an offer past its time is "expired" whatever the row says.
    pub fn state(&self, now: i64) -> &str {
        if self.status == "pending" && self.expires <= now {
            "expired"
        } else {
            &self.status
        }
    }
}

fn to_role(role: &str, admin: i64) -> Option<Role> {
    if admin == 1 {
        Some(Role::Admin)
    } else {
        Role::parse(role)
    }
}

impl Store {
    /// Offer `role` on a space (`item_uid` None) or a folder to `member`. `Ok(None)`: an offer for the same thing to the same person is
    /// already waiting. The caller has checked who may offer what; the folder must be a live folder of the space.
    pub fn offer_share(
        &self,
        space: i64,
        item_uid: Option<&[u8; 16]>,
        member: &str,
        role: Role,
        invited_by: &str,
        basis: &str,
    ) -> Result<Option<i64>> {
        if (item_uid.is_none() && role == Role::Admin) || member.is_empty() {
            return Err(Error::InvalidName);
        }
        let c = self.writer()?;
        let now = now_secs();
        if let Some(u) = item_uid {
            let ok: i64 = c.query_row(
                "SELECT count(*) FROM item WHERE uid=?1 AND space=?2 AND deleted=0 AND is_dir=1 AND parent<>0",
                params![u.as_slice(), space],
                |r| r.get(0),
            )?;
            if ok == 0 {
                return Err(Error::NotFound);
            }
        }
        // a stale pending row (past its time) must not block a fresh offer
        c.execute(
            "UPDATE share_invite SET status='revoked', answered=?1 WHERE status='pending' AND expires<=?1",
            [now],
        )?;
        let (stored, admin) = match role {
            Role::Admin => ("write", 1),
            other => (other.as_str(), 0),
        };
        let r = c.execute(
            "INSERT INTO share_invite(space,item_uid,member,role,admin,invited_by,basis,created,expires) VALUES(?1,?2,?3,?4,?5,?6,?9,?7,?8)",
            params![
                space,
                item_uid.map(|u| u.to_vec()),
                member,
                stored,
                admin,
                invited_by,
                now,
                now + OFFER_TTL_SECS,
                basis
            ],
        );
        match r {
            Ok(_) => Ok(Some(c.last_insert_rowid())),
            Err(rusqlite::Error::SqliteFailure(e, _))
                if e.code == rusqlite::ErrorCode::ConstraintViolation =>
            {
                Ok(None)
            }
            Err(e) => Err(e.into()),
        }
    }

    /// Every offer, newest first, at most 500 (the list is for one household). Callers filter by person.
    pub fn offers(&self) -> Result<Vec<Offer>> {
        self.read(|c| {
            let mut st = c.prepare(
                "SELECT id,space,item_uid,member,role,admin,invited_by,created,expires,status,answered,basis FROM share_invite ORDER BY id DESC LIMIT 500",
            )?;
            let v = st
                .query_map([], |r| {
                    let uid: Option<Vec<u8>> = r.get(2)?;
                    let role: String = r.get(4)?;
                    let admin: i64 = r.get(5)?;
                    Ok((
                        Offer {
                            id: r.get(0)?,
                            space: r.get(1)?,
                            item_uid: uid.and_then(|u| <[u8; 16]>::try_from(u.as_slice()).ok()),
                            member: r.get(3)?,
                            role: Role::Read,
                            invited_by: r.get(6)?,
                            created: r.get(7)?,
                            expires: r.get(8)?,
                            status: r.get(9)?,
                            answered: r.get(10)?,
                            basis: r.get(11)?,
                        },
                        to_role(&role, admin),
                    ))
                })?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            Ok(v.into_iter()
                .filter_map(|(mut o, role)| {
                    o.role = role?;
                    Some(o)
                })
                .collect())
        })
    }

    pub fn offer(&self, id: i64) -> Result<Option<Offer>> {
        Ok(self.offers()?.into_iter().find(|o| o.id == id))
    }

    /// Withdraw an offer nobody has answered. An accepted one is a grant now: remove that with the member routes.
    pub fn withdraw_offer(&self, id: i64) -> Result<bool> {
        let c = self.writer()?;
        Ok(c.execute(
            "UPDATE share_invite SET status='revoked', answered=?2 WHERE id=?1 AND status='pending'",
            params![id, now_secs()],
        )? > 0)
    }

    /// Does the person who made a `folder` offer still hold the right it was made with: admin of that folder (or a parent), and, for
    /// more than read, write there themselves?
    fn inviter_still_may(&self, o: &Offer) -> Result<bool> {
        let Some(u) = o.item_uid else {
            return Ok(false);
        };
        let who = [o.invited_by.clone()];
        let Some(m) = self.get_uid(&u)? else {
            return Ok(false);
        };
        if m.space != o.space {
            return Ok(false);
        }
        let grants = self.grants_for(o.space, &who, &who)?;
        if !self.can_manage_folder(false, &grants, m.id)? {
            return Ok(false);
        }
        if o.role == Role::Read {
            return Ok(true);
        }
        let base = self.member_access(o.space, &who, &who)?;
        Ok(self.rights(base, &grants, m.id)?.1)
    }

    pub fn decline_offer(&self, id: i64, member: &str) -> Result<bool> {
        let c = self.writer()?;
        let now = now_secs();
        Ok(c.execute(
            "UPDATE share_invite SET status='declined', answered=?3 WHERE id=?1 AND member=?2 AND status='pending' AND expires>?3",
            params![id, member, now],
        )? > 0)
    }

    /// The person says yes: the offer is claimed by ONE update (two taps cannot both win), then the ordinary grant is written. If the
    /// space or the folder is gone by now the offer is closed as revoked and the answer is `NotFound`. `Ok(None)`: not an open offer
    /// of this person.
    pub fn accept_offer(&self, id: i64, member: &str) -> Result<Option<Offer>> {
        self.accept_offer_with(id, member, &|_, _| true)
    }

    /// `accept_offer`, with the check of the `owner` basis supplied by the caller (the store does not know who may manage a shared
    /// scope today: the server does). `owner_still_may(offer, space)`: is the inviter still someone who manages that space? When not, the
    /// offer is closed as revoked, like a `folder` offer whose admin grant is gone.
    pub fn accept_offer_with(
        &self,
        id: i64,
        member: &str,
        owner_still_may: &dyn Fn(&Offer, &crate::SpaceInfo) -> bool,
    ) -> Result<Option<Offer>> {
        let now = now_secs();
        {
            let c = self.writer()?;
            let n = c.execute(
                "UPDATE share_invite SET status='accepted', answered=?3 WHERE id=?1 AND member=?2 AND status='pending' AND expires>?3",
                params![id, member, now],
            )?;
            if n != 1 {
                return Ok(None);
            }
        }
        let Some(o) = self.offer(id)? else {
            return Ok(None);
        };
        // an offer made as the admin of a folder is only as good as that admin grant: gone or lowered since, it is closed, not honoured
        if o.basis == "folder" && !self.inviter_still_may(&o)? {
            self.writer()?
                .execute("UPDATE share_invite SET status='revoked' WHERE id=?1", [id])?;
            return Ok(None);
        }
        if o.basis == "owner" {
            let still = self
                .space_by_id(o.space)
                .is_some_and(|sp| owner_still_may(&o, &sp));
            if !still {
                self.writer()?
                    .execute("UPDATE share_invite SET status='revoked' WHERE id=?1", [id])?;
                return Ok(None);
            }
        }
        let applied = match (self.space_by_id(o.space), o.item_uid) {
            (Some(sp), None) => self.set_member(sp.id, &sp.scope, &o.member, o.role, &o.invited_by),
            (Some(sp), Some(u)) => {
                self.set_folder_member(sp.id, &sp.scope, &u, &o.member, o.role, &o.invited_by)
            }
            (None, _) => Err(Error::NotFound),
        };
        if let Err(e) = applied {
            self.writer()?
                .execute("UPDATE share_invite SET status='revoked' WHERE id=?1", [id])?;
            return Err(e);
        }
        Ok(Some(o))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::StoreConfig;

    fn store() -> (Store, std::path::PathBuf) {
        let dir = std::env::temp_dir().join(format!(
            "erif-offers-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(dir.join("vol")).unwrap();
        let s = Store::open(
            vec![("main".into(), dir.join("vol"))],
            StoreConfig::default(),
        )
        .unwrap();
        (s, dir)
    }

    #[test]
    fn an_offer_gives_nothing_until_it_is_accepted_once() {
        let (s, dir) = store();
        let sp = s
            .add_space("personal-alice", "personal", "alice", "main", None)
            .unwrap();
        let id = s
            .offer_share(sp.id, None, "bob", Role::Write, "alice", "owner")
            .unwrap()
            .unwrap();
        // the same offer again: refused, not duplicated
        assert!(
            s.offer_share(sp.id, None, "bob", Role::Read, "alice", "owner")
                .unwrap()
                .is_none()
        );
        // no access yet: the grant table is untouched
        assert!(s.members(sp.id).unwrap().is_empty());
        // somebody else cannot answer for bob
        assert!(s.accept_offer(id, "carol").unwrap().is_none());
        assert!(!s.decline_offer(id, "carol").unwrap());
        assert!(s.accept_offer(id, "bob").unwrap().is_some());
        assert_eq!(s.members(sp.id).unwrap()[0].member, "bob");
        // answered: a second tap and a late withdrawal do nothing
        assert!(s.accept_offer(id, "bob").unwrap().is_none());
        assert!(!s.withdraw_offer(id).unwrap());
        // a declined offer can be offered again
        let id2 = s
            .offer_share(sp.id, None, "carol", Role::Read, "alice", "owner")
            .unwrap()
            .unwrap();
        assert!(s.decline_offer(id2, "carol").unwrap());
        assert!(
            s.members(sp.id)
                .unwrap()
                .iter()
                .all(|m| m.member != "carol")
        );
        assert!(
            s.offer_share(sp.id, None, "carol", Role::Read, "alice", "owner")
                .unwrap()
                .is_some()
        );
        // the owner role of a whole space does not exist
        assert!(
            s.offer_share(sp.id, None, "dave", Role::Admin, "alice", "owner")
                .is_err()
        );
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn a_withdrawn_or_expired_offer_cannot_be_accepted() {
        let (s, dir) = store();
        let sp = s
            .add_space("personal-alice", "personal", "alice", "main", None)
            .unwrap();
        let id = s
            .offer_share(sp.id, None, "bob", Role::Read, "alice", "owner")
            .unwrap()
            .unwrap();
        assert!(s.withdraw_offer(id).unwrap());
        assert!(s.accept_offer(id, "bob").unwrap().is_none());
        let id = s
            .offer_share(sp.id, None, "bob", Role::Read, "alice", "owner")
            .unwrap()
            .unwrap();
        s.writer()
            .unwrap()
            .execute("UPDATE share_invite SET expires=1 WHERE id=?1", [id])
            .unwrap();
        assert!(s.accept_offer(id, "bob").unwrap().is_none());
        assert!(s.members(sp.id).unwrap().is_empty());
        assert_eq!(s.offer(id).unwrap().unwrap().state(now_secs()), "expired");
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn an_offer_made_as_a_folder_admin_dies_with_that_admin_grant() {
        let (s, dir) = store();
        s.set_folder_sharing(true);
        let sp = s
            .add_space("personal-alice", "personal", "alice", "main", None)
            .unwrap();
        let f = s
            .commit_mkdir(&sp, &["Top".to_owned()], &crate::Actor::new("t"))
            .unwrap()
            .uid;
        s.set_folder_member(sp.id, "alice", &f, "bob", Role::Admin, "alice")
            .unwrap();
        // bob, an admin of the folder, offers it to carol
        let id = s
            .offer_share(sp.id, Some(&f), "carol", Role::Write, "bob", "folder")
            .unwrap()
            .unwrap();
        // alice takes bob's admin away before carol answers
        s.set_folder_member(sp.id, "alice", &f, "bob", Role::Write, "alice")
            .unwrap();
        assert!(
            s.accept_offer(id, "carol").unwrap().is_none(),
            "bob is no longer an admin"
        );
        assert!(
            s.folder_members_on(sp.id, &f)
                .unwrap()
                .iter()
                .all(|m| m.member != "carol")
        );
        assert_eq!(s.offer(id).unwrap().unwrap().status, "revoked");
        // still an admin: it goes through; but write is bounded by the inviter's own write
        s.set_folder_member(sp.id, "alice", &f, "bob", Role::Admin, "alice")
            .unwrap();
        let id2 = s
            .offer_share(sp.id, Some(&f), "carol", Role::Read, "bob", "folder")
            .unwrap()
            .unwrap();
        assert!(s.accept_offer(id2, "carol").unwrap().is_some());
        // an offer made by the owner is not tied to any folder grant
        let id3 = s
            .offer_share(sp.id, Some(&f), "dave", Role::Write, "alice", "owner")
            .unwrap()
            .unwrap();
        s.remove_folder_member(sp.id, &f, "bob").unwrap();
        assert!(s.accept_offer(id3, "dave").unwrap().is_some());
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn an_owner_offer_is_checked_again_when_it_is_accepted() {
        let (s, dir) = store();
        let sp = s
            .add_space("family-space", "family", "family", "main", None)
            .unwrap();
        // made by a co-owner of a shared space who has lost that standing by the time the offer is answered
        let id = s
            .offer_share(sp.id, None, "bob", Role::Write, "carol", "owner")
            .unwrap()
            .unwrap();
        assert!(
            s.accept_offer_with(id, "bob", &|o, _| o.invited_by != "carol")
                .unwrap()
                .is_none()
        );
        assert_eq!(s.offer(id).unwrap().unwrap().status, "revoked");
        assert!(
            s.member_access(sp.id, &["bob".into()], &["bob".into()])
                .unwrap()
                == (false, false)
        );
        // still entitled: honoured
        let id2 = s
            .offer_share(sp.id, None, "bob", Role::Write, "alice", "owner")
            .unwrap()
            .unwrap();
        assert!(
            s.accept_offer_with(id2, "bob", &|o, sp| o.invited_by == "alice"
                && sp.scope == "family")
                .unwrap()
                .is_some()
        );
        let _ = std::fs::remove_dir_all(dir);
    }
}

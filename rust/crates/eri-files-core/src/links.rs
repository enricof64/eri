// SPDX-License-Identifier: MPL-2.0
//! The Projects space (SPEC 1012): which folder is a project's, links from a project folder to folders that live elsewhere, and a
//! person's favourites.
//!
//! * A link is a ROW, never a tree entry: it is not in `tree`, `changes`, WebDAV, sync, search, versions or trash. It names its
//!   target by `(space, item uid)`, so a rename or a move of the target keeps it.
//! * A link grants NOTHING. This module has no notion of "who may see": it stores and validates structure. The caller (the server)
//!   resolves each link per request with the caller's own rights on the target.
//! * Links live only in folders of a space whose `kind` is `projects`.

use crate::folder::chain_in;
use crate::model::{Actor, Error, Meta, Result, SpaceInfo, valid_name};
use crate::store::Store;
use crate::time::now_secs;
use rusqlite::{OptionalExtension, params};

pub const KIND: &str = "projects";
pub const MAX_LINKS: usize = 50;
pub const MAX_FAVOURITES: usize = 200;

/// Why a link or a favourite was refused. Each is a 4xx with a stable `code` in the API.
#[derive(Debug)]
pub enum LinkError {
    /// The container or the target is not there (or is not a live item of its space).
    NotFound,
    /// The container is not a folder of a `projects` space, or the target is not a folder.
    NotFolder,
    /// The target is the container or one of its ancestors: following it would loop.
    WouldLoop,
    /// The target is already inside the container.
    AlreadyInside,
    Exists,
    TooMany,
    BadLabel,
    Store(Error),
}

impl From<Error> for LinkError {
    fn from(e: Error) -> Self {
        LinkError::Store(e)
    }
}
impl From<rusqlite::Error> for LinkError {
    fn from(e: rusqlite::Error) -> Self {
        LinkError::Store(Error::Db(e))
    }
}

impl LinkError {
    pub fn code(&self) -> &'static str {
        match self {
            LinkError::NotFound => "not_found",
            LinkError::NotFolder => "not_a_folder",
            LinkError::WouldLoop => "would_loop",
            LinkError::AlreadyInside => "already_inside",
            LinkError::Exists => "exists",
            LinkError::TooMany => "too_many_links",
            LinkError::BadLabel => "bad_label",
            LinkError::Store(_) => "internal",
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Link {
    pub id: i64,
    pub space: i64,
    pub folder_uid: [u8; 16],
    pub target_space: i64,
    pub target_uid: [u8; 16],
    pub label: String,
    pub created_by: String,
    pub ts: i64,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Favourite {
    pub id: i64,
    pub owner: String,
    pub target_space: i64,
    pub target_uid: [u8; 16],
    pub label: String,
    pub ts: i64,
}

fn arr16(v: &[u8]) -> [u8; 16] {
    let mut u = [0_u8; 16];
    if v.len() == 16 {
        u.copy_from_slice(v);
    }
    u
}

/// Invisible formatting characters that let text read as something else on screen: bidirectional controls and isolates, zero-width
/// and joiner characters, the word joiner and invisible operators, the byte-order mark, the Arabic letter mark, the interlinear
/// annotation marks and the tag characters.
pub fn is_format_char(c: char) -> bool {
    matches!(c,
        '\u{00AD}' | '\u{061C}' | '\u{180E}' | '\u{200B}'..='\u{200F}' | '\u{202A}'..='\u{202E}'
        | '\u{2060}'..='\u{206F}' | '\u{FEFF}' | '\u{FFF9}'..='\u{FFFB}' | '\u{E0000}'..='\u{E007F}')
}

/// 1 to 80 characters, no control and no invisible formatting characters, trimmed.
pub fn clean_label(raw: &str) -> Option<String> {
    let t = raw.trim();
    let n = t.chars().count();
    if n == 0 || n > 80 || t.chars().any(|c| c.is_control() || is_format_char(c)) {
        return None;
    }
    Some(t.to_owned())
}

/// A folder name made from a project name: no slash, no control characters, at most 100 characters, never empty or `.`/`..`.
pub fn folder_name(project_name: &str) -> String {
    let s: String = project_name
        .chars()
        .map(|c| {
            if c == '/' || c == '\\' || c.is_control() || is_format_char(c) {
                ' '
            } else {
                c
            }
        })
        .collect();
    let s = s.split_whitespace().collect::<Vec<_>>().join(" ");
    let s: String = s.chars().take(100).collect();
    let s = s.trim().trim_matches('.').trim().to_owned();
    if s.is_empty() || !valid_name(&s) {
        "Project".to_owned()
    } else {
        s
    }
}

/// The name of a person's Projects space: `projects-<scope>` with every character outside `a-z0-9-_` turned into `-`.
pub fn space_name_for(scope: &str) -> Option<String> {
    let t: String = scope
        .to_ascii_lowercase()
        .chars()
        .map(|c| {
            if c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-' || c == '_' {
                c
            } else {
                '-'
            }
        })
        .collect();
    let t = t.trim_matches('-');
    if t.is_empty() {
        return None;
    }
    let n = format!("projects-{t}");
    (n.len() <= 64).then_some(n)
}

fn live_item(c: &rusqlite::Connection, uid: &[u8; 16]) -> Result<Option<(i64, i64, bool, i64)>> {
    Ok(c.query_row(
        "SELECT id, space, is_dir, parent FROM item WHERE uid=?1 AND deleted=0",
        [uid.as_slice()],
        |r| Ok((r.get(0)?, r.get(1)?, r.get::<_, i64>(2)? != 0, r.get(3)?)),
    )
    .optional()?)
}

impl Store {
    // ---- the project folder -----------------------------------------------------------------------

    /// The folder bound to a project, when it is still a live folder.
    pub fn project_folder(&self, project_id: &str) -> Result<Option<Meta>> {
        let uid: Option<Vec<u8>> = self.read(|c| {
            Ok(c.query_row(
                "SELECT item_uid FROM project_folder WHERE project_id=?1",
                [project_id],
                |r| r.get(0),
            )
            .optional()?)
        })?;
        match uid {
            Some(u) => Ok(self.get_uid(&arr16(&u))?.filter(|m| m.is_dir)),
            None => Ok(None),
        }
    }

    /// Idempotent: the folder of `project_id` in `space` (a `projects` space), created on first call, bound by the project id. A name
    /// that is taken gets ` (2)`, ` (3)`... A bound folder that was deleted is created again. `(folder, created)`.
    pub fn ensure_project_folder(
        &self,
        space: &SpaceInfo,
        project_id: &str,
        name: &str,
        actor: &Actor,
    ) -> Result<(Meta, bool)> {
        let ok_id = !project_id.is_empty()
            && project_id.len() <= 64
            && project_id
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-' | b'.'));
        if space.kind != KIND || !ok_id {
            return Err(Error::InvalidName);
        }
        if let Some(m) = self
            .project_folder(project_id)?
            .filter(|m| m.space == space.id)
        {
            return Ok((m, false));
        }
        let base = folder_name(name);
        let mut last = Error::NameExists;
        for n in 1..=50 {
            let nm = if n == 1 {
                base.clone()
            } else {
                format!("{base} ({n})")
            };
            match self.commit_mkdir(space, std::slice::from_ref(&nm), actor) {
                Ok(m) => {
                    let c = self.writer()?;
                    c.execute(
                        "INSERT INTO project_folder(project_id,space,item_uid,created) VALUES(?1,?2,?3,?4)
                         ON CONFLICT(project_id) DO UPDATE SET space=excluded.space, item_uid=excluded.item_uid",
                        params![project_id, space.id, m.uid.as_slice(), now_secs()],
                    )?;
                    return Ok((m, true));
                }
                Err(Error::NameExists) => {
                    last = Error::NameExists;
                    // a folder of that name that no project is bound to is adopted ONLY when this same actor created it (an earlier
                    // run that died between the folder and its binding). A folder made by a person, or by anything else, is
                    // left alone and the project gets a name with a suffix.
                    if let Some(m) = self
                        .lookup(space.id, std::slice::from_ref(&nm))?
                        .filter(|m| m.is_dir)
                        .filter(|m| self.created_by_actor(m.id, &actor.0).unwrap_or(false))
                    {
                        let c = self.writer()?;
                        let bound: i64 = c.query_row(
                            "SELECT count(*) FROM project_folder WHERE item_uid=?1 AND project_id<>?2",
                            params![m.uid.as_slice(), project_id],
                            |r| r.get(0),
                        )?;
                        if bound == 0 {
                            c.execute(
                                "INSERT INTO project_folder(project_id,space,item_uid,created) VALUES(?1,?2,?3,?4)
                                 ON CONFLICT(project_id) DO UPDATE SET space=excluded.space, item_uid=excluded.item_uid",
                                params![project_id, space.id, m.uid.as_slice(), now_secs()],
                            )?;
                            return Ok((m, false));
                        }
                    }
                }
                Err(e) => return Err(e),
            }
        }
        Err(last)
    }

    /// Whether the journal's `create` entry of this item names `actor`.
    fn created_by_actor(&self, item: i64, actor: &str) -> Result<bool> {
        self.read(|c| {
            let n: i64 = c.query_row(
                "SELECT count(*) FROM journal WHERE item=?1 AND op='create' AND actor=?2",
                params![item, actor],
                |r| r.get(0),
            )?;
            Ok(n > 0)
        })
    }

    // ---- links ------------------------------------------------------------------------------------

    /// Add a link from the folder `folder_uid` (in `space`) to the folder `target_uid` (in `target_space`). Structure only: whether the
    /// CALLER may read the target and write the folder is the server's question, asked before this.
    #[allow(clippy::too_many_arguments)]
    pub fn add_link(
        &self,
        space: i64,
        folder_uid: &[u8; 16],
        target_space: i64,
        target_uid: &[u8; 16],
        label: &str,
        by: &str,
    ) -> std::result::Result<Link, LinkError> {
        let label = clean_label(label).ok_or(LinkError::BadLabel)?;
        if self.space_by_id(space).is_none_or(|s| s.kind != KIND) {
            return Err(LinkError::NotFolder);
        }
        let c = self.writer()?;
        let (fid, fspace, fdir, _) = live_item(&c, folder_uid)?.ok_or(LinkError::NotFound)?;
        let (tid, tspace, tdir, _) = live_item(&c, target_uid)?.ok_or(LinkError::NotFound)?;
        if fspace != space || tspace != target_space {
            return Err(LinkError::NotFound);
        }
        if !fdir || !tdir {
            return Err(LinkError::NotFolder);
        }
        if fid == tid {
            return Err(LinkError::WouldLoop);
        }
        // the target is an ancestor of the container: following the link would lead back into the container
        if chain_in(&c, fid)?.contains(&tid) {
            return Err(LinkError::WouldLoop);
        }
        // the target is already under the container: the link would add nothing
        if chain_in(&c, tid)?.contains(&fid) {
            return Err(LinkError::AlreadyInside);
        }
        let n: i64 = c.query_row(
            "SELECT count(*) FROM folder_link WHERE space=?1 AND folder_uid=?2",
            params![space, folder_uid.as_slice()],
            |r| r.get(0),
        )?;
        if usize::try_from(n).unwrap_or(usize::MAX) >= MAX_LINKS {
            return Err(LinkError::TooMany);
        }
        let ts = now_secs();
        let ins = c.execute(
            "INSERT OR IGNORE INTO folder_link(space,folder_uid,target_space,target_uid,label,created_by,ts) VALUES(?1,?2,?3,?4,?5,?6,?7)",
            params![space, folder_uid.as_slice(), target_space, target_uid.as_slice(), label, by, ts],
        )?;
        if ins == 0 {
            return Err(LinkError::Exists);
        }
        Ok(Link {
            id: c.last_insert_rowid(),
            space,
            folder_uid: *folder_uid,
            target_space,
            target_uid: *target_uid,
            label,
            created_by: by.to_owned(),
            ts,
        })
    }

    pub fn links(&self, space: i64, folder_uid: &[u8; 16]) -> Result<Vec<Link>> {
        self.read(|c| {
            let mut st = c.prepare_cached(
                "SELECT id,space,folder_uid,target_space,target_uid,label,created_by,ts FROM folder_link WHERE space=?1 AND folder_uid=?2 ORDER BY ts, id",
            )?;
            let v = st
                .query_map(params![space, folder_uid.as_slice()], |r| {
                    Ok(Link {
                        id: r.get(0)?,
                        space: r.get(1)?,
                        folder_uid: arr16(&r.get::<_, Vec<u8>>(2)?),
                        target_space: r.get(3)?,
                        target_uid: arr16(&r.get::<_, Vec<u8>>(4)?),
                        label: r.get(5)?,
                        created_by: r.get(6)?,
                        ts: r.get(7)?,
                    })
                })?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            Ok(v)
        })
    }

    pub fn remove_link(&self, space: i64, folder_uid: &[u8; 16], id: i64) -> Result<bool> {
        let c = self.writer()?;
        Ok(c.execute(
            "DELETE FROM folder_link WHERE id=?1 AND space=?2 AND folder_uid=?3",
            params![id, space, folder_uid.as_slice()],
        )? > 0)
    }

    /// How many links point at this folder (for the move preview).
    pub fn links_to(&self, target_space: i64, target_uid: &[u8; 16]) -> Result<usize> {
        self.read(|c| {
            let n: i64 = c.query_row(
                "SELECT count(*) FROM folder_link WHERE target_space=?1 AND target_uid=?2",
                params![target_space, target_uid.as_slice()],
                |r| r.get(0),
            )?;
            Ok(usize::try_from(n).unwrap_or(0))
        })
    }

    // ---- favourites -------------------------------------------------------------------------------

    pub fn add_favourite(
        &self,
        owner: &str,
        target_space: i64,
        target_uid: &[u8; 16],
        label: &str,
    ) -> std::result::Result<Favourite, LinkError> {
        let label = clean_label(label).ok_or(LinkError::BadLabel)?;
        let c = self.writer()?;
        let (_, tspace, tdir, _) = live_item(&c, target_uid)?.ok_or(LinkError::NotFound)?;
        if tspace != target_space {
            return Err(LinkError::NotFound);
        }
        if !tdir {
            return Err(LinkError::NotFolder);
        }
        let n: i64 = c.query_row(
            "SELECT count(*) FROM favourite WHERE owner=?1",
            [owner],
            |r| r.get(0),
        )?;
        if usize::try_from(n).unwrap_or(usize::MAX) >= MAX_FAVOURITES {
            return Err(LinkError::TooMany);
        }
        let ts = now_secs();
        let ins = c.execute(
            "INSERT OR IGNORE INTO favourite(owner,target_space,target_uid,label,ts) VALUES(?1,?2,?3,?4,?5)",
            params![owner, target_space, target_uid.as_slice(), label, ts],
        )?;
        if ins == 0 {
            return Err(LinkError::Exists);
        }
        Ok(Favourite {
            id: c.last_insert_rowid(),
            owner: owner.to_owned(),
            target_space,
            target_uid: *target_uid,
            label,
            ts,
        })
    }

    pub fn favourites(&self, owner: &str) -> Result<Vec<Favourite>> {
        self.read(|c| {
            let mut st = c.prepare_cached(
                "SELECT id,owner,target_space,target_uid,label,ts FROM favourite WHERE owner=?1 ORDER BY ts, id",
            )?;
            let v = st
                .query_map([owner], |r| {
                    Ok(Favourite {
                        id: r.get(0)?,
                        owner: r.get(1)?,
                        target_space: r.get(2)?,
                        target_uid: arr16(&r.get::<_, Vec<u8>>(3)?),
                        label: r.get(4)?,
                        ts: r.get(5)?,
                    })
                })?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            Ok(v)
        })
    }

    pub fn remove_favourite(&self, owner: &str, id: i64) -> Result<bool> {
        let c = self.writer()?;
        Ok(c.execute(
            "DELETE FROM favourite WHERE id=?1 AND owner=?2",
            params![id, owner],
        )? > 0)
    }

    /// Counts of what a folder holds, for the move preview: `(files, folders, bytes)`, capped so a huge tree cannot stall the answer.
    pub fn subtree_counts(&self, folder: i64, cap: usize) -> Result<(usize, usize, u64, bool)> {
        let (mut files, mut dirs, mut bytes) = (0_usize, 0_usize, 0_u64);
        let mut todo = vec![folder];
        let mut seen = 0_usize;
        while let Some(d) = todo.pop() {
            for m in self.children(d)? {
                seen += 1;
                if seen > cap {
                    return Ok((files, dirs, bytes, true));
                }
                if m.is_dir {
                    dirs += 1;
                    todo.push(m.id);
                } else {
                    files += 1;
                    bytes += m.size;
                }
            }
        }
        Ok((files, dirs, bytes, false))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::store::StoreConfig;
    use crate::testutil::tmpdir;

    fn store() -> (Store, std::path::PathBuf) {
        let d = tmpdir("links");
        (
            Store::open(vec![("main".into(), d.clone())], StoreConfig::default()).unwrap(),
            d,
        )
    }

    fn mk(st: &Store, sp: &SpaceInfo, rel: &[&str]) -> Meta {
        let r: Vec<String> = rel.iter().map(|s| (*s).to_owned()).collect();
        st.commit_mkdir(sp, &r, &Actor::new("t")).unwrap()
    }

    #[test]
    fn names() {
        assert_eq!(folder_name("Acme / Q3 \u{7}plan"), "Acme Q3 plan");
        assert_eq!(folder_name(".."), "Project");
        assert_eq!(folder_name(""), "Project");
        assert_eq!(space_name_for("Nova+x").as_deref(), Some("projects-nova-x"));
        assert!(space_name_for("++").is_none());
        // a work space's authorisation scope is a valid owner of a Projects space
        assert_eq!(
            space_name_for("w-nova1").as_deref(),
            Some("projects-w-nova1")
        );
        assert!(clean_label("  ").is_none());
        // bidirectional and other invisible formatting characters are refused, in labels and in folder names
        for bad in [
            "a\u{202E}b",
            "a\u{2066}b",
            "a\u{200B}b",
            "a\u{FEFF}b",
            "a\u{061C}b",
            "a\u{0007}b",
        ] {
            assert!(clean_label(bad).is_none(), "{bad:?}");
        }
        assert_eq!(
            clean_label(" Nova \u{00E9}t\u{00E9} ").as_deref(),
            Some("Nova \u{00E9}t\u{00E9}")
        );
        assert_eq!(folder_name("Nova\u{202E}plan"), "Nova plan");
        assert!(clean_label(&"x".repeat(81)).is_none());
    }

    #[test]
    fn project_folder_is_idempotent_and_survives_a_rename_of_the_name() {
        let (st, _d) = store();
        let sp = st
            .add_space("projects-nova", KIND, "nova", "main", None)
            .unwrap();
        let (a, created) = st
            .ensure_project_folder(&sp, "pr_1", "Acme launch", &Actor::new("t"))
            .unwrap();
        assert!(created);
        let (b, again) = st
            .ensure_project_folder(&sp, "pr_1", "Acme launch renamed", &Actor::new("t"))
            .unwrap();
        assert!(!again);
        assert_eq!(a.uid, b.uid);
        // the same name for another project gets a suffix
        let (c, _) = st
            .ensure_project_folder(&sp, "pr_2", "Acme launch", &Actor::new("t"))
            .unwrap();
        assert_eq!(c.name, "Acme launch (2)");
        // a folder a person made by hand is NOT adopted: the project gets a suffixed name of its own
        let hand = st
            .commit_mkdir(&sp, &["Hand made".to_owned()], &Actor::new("nova"))
            .unwrap();
        let (d, created) = st
            .ensure_project_folder(&sp, "pr_4", "Hand made", &Actor::new("t"))
            .unwrap();
        assert!(created && d.uid != hand.uid && d.name == "Hand made (2)");
        // a folder this same actor created earlier and never bound (the run died in between) is adopted, once
        let orphan = mk(&st, &sp, &["Orphan"]);
        let (e, created) = st
            .ensure_project_folder(&sp, "pr_5", "Orphan", &Actor::new("t"))
            .unwrap();
        assert!(!created && e.uid == orphan.uid);
        let (f, _) = st
            .ensure_project_folder(&sp, "pr_6", "Orphan", &Actor::new("t"))
            .unwrap();
        assert_eq!(f.name, "Orphan (2)");
        // not a projects space
        let other = st
            .add_space("personal-nova", "personal", "nova", "main", None)
            .unwrap();
        assert!(
            st.ensure_project_folder(&other, "pr_3", "x", &Actor::new("t"))
                .is_err()
        );
    }

    #[test]
    fn link_rules() {
        let (st, _d) = store();
        let ps = st
            .add_space("projects-nova", KIND, "nova", "main", None)
            .unwrap();
        let pe = st
            .add_space("personal-nova", "personal", "nova", "main", None)
            .unwrap();
        let (proj, _) = st
            .ensure_project_folder(&ps, "pr_1", "Acme", &Actor::new("t"))
            .unwrap();
        let tax = mk(&st, &pe, &["Taxes"]);
        let y25 = mk(&st, &pe, &["Taxes", "2025"]);
        let inner = mk(&st, &ps, &["Acme", "inner"]);
        // ok, and a rename of the target keeps the link (uid based)
        let l = st
            .add_link(ps.id, &proj.uid, pe.id, &tax.uid, "Taxes", "nova")
            .unwrap();
        assert_eq!(st.links(ps.id, &proj.uid).unwrap(), vec![l.clone()]);
        assert!(matches!(
            st.add_link(ps.id, &proj.uid, pe.id, &tax.uid, "Again", "nova"),
            Err(LinkError::Exists)
        ));
        // self, descendant of the container, bad label, not a projects space container
        assert!(matches!(
            st.add_link(ps.id, &proj.uid, ps.id, &proj.uid, "x", "n"),
            Err(LinkError::WouldLoop)
        ));
        assert!(matches!(
            st.add_link(ps.id, &proj.uid, ps.id, &inner.uid, "x", "n"),
            Err(LinkError::AlreadyInside)
        ));
        assert!(matches!(
            st.add_link(ps.id, &proj.uid, pe.id, &y25.uid, " ", "n"),
            Err(LinkError::BadLabel)
        ));
        assert!(matches!(
            st.add_link(pe.id, &tax.uid, pe.id, &y25.uid, "x", "n"),
            Err(LinkError::NotFolder)
        ));
        // an ancestor of the container: link FROM a folder inside Acme TO Acme
        assert!(matches!(
            st.add_link(ps.id, &inner.uid, ps.id, &proj.uid, "up", "n"),
            Err(LinkError::WouldLoop)
        ));
        // a file is no target
        assert!(matches!(
            st.add_link(ps.id, &proj.uid, pe.id, &[7; 16], "x", "n"),
            Err(LinkError::NotFound)
        ));
        assert_eq!(st.links_to(pe.id, &tax.uid).unwrap(), 1);
        assert!(st.remove_link(ps.id, &proj.uid, l.id).unwrap());
        assert!(!st.remove_link(ps.id, &proj.uid, l.id).unwrap());
    }

    #[test]
    fn link_cap_and_favourites_are_per_owner() {
        let (st, _d) = store();
        let ps = st
            .add_space("projects-nova", KIND, "nova", "main", None)
            .unwrap();
        let pe = st
            .add_space("personal-nova", "personal", "nova", "main", None)
            .unwrap();
        let (proj, _) = st
            .ensure_project_folder(&ps, "pr_1", "Acme", &Actor::new("t"))
            .unwrap();
        for i in 0..MAX_LINKS {
            let f = mk(&st, &pe, &[&format!("d{i}")]);
            st.add_link(ps.id, &proj.uid, pe.id, &f.uid, "d", "n")
                .unwrap();
        }
        let extra = mk(&st, &pe, &["extra"]);
        assert!(matches!(
            st.add_link(ps.id, &proj.uid, pe.id, &extra.uid, "d", "n"),
            Err(LinkError::TooMany)
        ));
        let f1 = st
            .add_favourite("nova", pe.id, &extra.uid, "Extra")
            .unwrap();
        assert!(matches!(
            st.add_favourite("nova", pe.id, &extra.uid, "Extra"),
            Err(LinkError::Exists)
        ));
        assert!(st.favourites("luna").unwrap().is_empty());
        assert!(!st.remove_favourite("luna", f1.id).unwrap());
        assert_eq!(st.favourites("nova").unwrap().len(), 1);
        assert!(st.remove_favourite("nova", f1.id).unwrap());
    }
}

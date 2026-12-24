// SPDX-License-Identifier: MPL-2.0
//! What a principal may do in a space once folder grants exist (docs/dev/eri-files-folder-sharing.md).
//!
//! `Principal::access` stays about the SPACE: a person with nothing but folder grants has no access to the space, so every route that
//! was not converted to a `Scope` keeps answering 404 to them (WebDAV, documents, deadlines, scan, reconcile, anomalies: the default
//! is deny). A converted route asks for a `Scope` and then checks the item (or the container of a write) against the grants.
//!
//! * A person with the whole space (`plain`) goes through here at no cost and no change of behaviour.
//! * A person with the space as a reader and a `write` grant on a folder writes there; elsewhere in the space it is a 403, as before.
//! * A "folder-only" person (no access to the space itself) addresses everything by the granted folder: item ids, and paths that are
//!   RELATIVE to a granted folder, named by `root=<uid>`. Nothing about the outside of the subtree is ever answered with anything but
//!   404 `not_found`, the same as for an item that does not exist.

use crate::App;
use crate::api::{ApiErr, err, from_core, item_json, uid_of, uuid_str};
use crate::auth::Principal;
use axum::http::StatusCode;
use eri_files_core::folder::Grant;
use eri_files_core::{Error, Meta, SpaceInfo, Store};
use serde_json::{Value, json};

#[derive(Clone)]
pub struct Scope {
    pub sp: SpaceInfo,
    /// What the space itself gives the principal: `(read, write)`.
    pub base: (bool, bool),
    pub manage: bool,
    pub grants: Vec<Grant>,
    /// The topmost granted folders.
    pub roots: Vec<Grant>,
}

fn not_found(what: &str) -> ApiErr {
    err(StatusCode::NOT_FOUND, "not_found", what)
}

/// The scope of a principal in a space: 404 when it has neither the space nor a folder in it.
pub fn scope_for(app: &App, pr: &Principal, name: &str) -> Result<Scope, ApiErr> {
    let sp = app
        .store
        .space(name)
        .ok_or_else(|| not_found("no such space"))?;
    let acc = pr.access(&app.store, &sp);
    let (grants, roots) = if acc.read && acc.write {
        (Vec::new(), Vec::new())
    } else {
        let g = app
            .store
            .grants_for(sp.id, &pr.readable, &pr.writable)
            .unwrap_or_default();
        let r = app.store.top_roots(&g).unwrap_or_default();
        (g, r)
    };
    if !acc.read && grants.is_empty() {
        return Err(not_found("no such space"));
    }
    Ok(Scope {
        sp,
        base: (acc.read, acc.write),
        manage: acc.manage,
        grants,
        roots,
    })
}

/// A root-level `.eri-*` name is ERI's own control file (the filing policy, SPEC §999.2): only whoever MANAGES the space may create,
/// replace, move or delete it, through any door (content PUT, ops, uploads, WebDAV). Reading it is open to every reader.
pub fn reserved_blocked(manage: bool, rel: &[String]) -> bool {
    !manage && rel.len() == 1 && eri_files_core::pipeline::is_reserved(&rel[0])
}

impl Scope {
    /// Refuses (403) a write to a reserved root-level name unless the principal manages the space.
    pub fn reserved_ok(&self, rel: &[String]) -> Result<(), ApiErr> {
        if reserved_blocked(self.manage, rel) {
            return Err(err(
                StatusCode::FORBIDDEN,
                "forbidden",
                "only the owner of the space changes its .eri- control files",
            ));
        }
        Ok(())
    }

    /// Nothing to check: the principal has the whole space.
    pub fn plain(&self) -> bool {
        self.base == (true, true)
    }

    /// Only folders: no access to the space itself.
    pub fn folder_only(&self) -> bool {
        !self.base.0
    }

    /// Before any write: a READER of the space who can write nowhere in it (no `write` grant) is refused at once, as before. A
    /// folder-only person is judged item by item instead (404 for what is not theirs comes first, then 403 for what is read-only).
    pub fn write_gate(&self) -> Result<(), ApiErr> {
        if self.folder_only() || self.base.1 || self.grants.iter().any(|g| g.write) {
            Ok(())
        } else {
            Err(err(
                StatusCode::FORBIDDEN,
                "forbidden",
                "read-only access to this space",
            ))
        }
    }

    pub fn root_ids(&self) -> Vec<i64> {
        self.roots.iter().map(|g| g.item).collect()
    }

    /// A stamp of the grants: sealed into every cursor, so a change of grants makes an old cursor useless.
    pub fn stamp(&self) -> u64 {
        eri_files_core::scoped::grants_stamp(&self.grants)
    }

    pub fn rights(&self, store: &Store, item: i64) -> Result<(bool, bool), ApiErr> {
        store
            .rights(self.base, &self.grants, item)
            .map_err(|e| from_core(e, store))
    }

    /// The item must be visible (404 otherwise) and, for a write, writable (403: it is visible, so its existence is no secret).
    pub fn item_ok(&self, store: &Store, m: &Meta, write: bool) -> Result<(), ApiErr> {
        if self.plain() {
            return Ok(());
        }
        let (r, w) = self.rights(store, m.id)?;
        if !r {
            return Err(not_found("no such item"));
        }
        if write && !w {
            return Err(err(
                StatusCode::FORBIDDEN,
                "forbidden",
                "read-only access to this folder",
            ));
        }
        Ok(())
    }

    /// A write into `container` (the folder an item is created in, or that an item is removed from).
    pub fn container_ok(&self, store: &Store, container: &Meta) -> Result<(), ApiErr> {
        self.item_ok(store, container, true)
    }

    /// The same, for a path of the space that may not exist yet: the nearest existing item on it is the container.
    pub fn path_ok(&self, store: &Store, abs: &[String], write: bool) -> Result<(), ApiErr> {
        if self.plain() {
            return Ok(());
        }
        // a name the tree can never hold (`..`, empty, with a slash) does not name anything: it is not a way out of the folder
        if !abs.iter().all(|c| eri_files_core::model::valid_name(c)) {
            return Err(not_found("no such item"));
        }
        let m = store
            .deepest_existing(self.sp.id, abs)
            .map_err(|e| from_core(e, store))?;
        // an existing target is judged by its own place, a missing one by where it would land
        self.item_ok(store, &m, write)
    }

    /// An existing entry the person wants to remove or move: it must be visible (404), and the folder it is in must be writable (403).
    /// Taking a granted folder itself out of its parent is therefore never possible for a member: the parent is outside.
    pub fn entry_ok(&self, store: &Store, abs: &[String]) -> Result<(), ApiErr> {
        if self.plain() {
            return Ok(());
        }
        let m = store
            .lookup(self.sp.id, abs)
            .map_err(|e| from_core(e, store))?
            .ok_or_else(|| not_found("no such item"))?;
        let (r, _) = self.rights(store, m.id)?;
        if !r {
            return Err(not_found("no such item"));
        }
        let (_, w) = self.rights(store, m.parent)?;
        if !w {
            return Err(err(
                StatusCode::FORBIDDEN,
                "forbidden",
                "read-only access to this folder",
            ));
        }
        Ok(())
    }

    /// A trash entry the person wants back: it must have been inside, and its former place must be writable now.
    pub fn restore_ok(&self, store: &Store, trash_id: i64) -> Result<(), ApiErr> {
        if self.plain() {
            return Ok(());
        }
        let (item, orig) = store
            .trash_orig(self.sp.id, trash_id)
            .map_err(|e| from_core(e, store))?
            .ok_or_else(|| not_found("no such entry"))?;
        let (r, _) = self.rights(store, item)?;
        if !r {
            return Err(not_found("no such entry"));
        }
        let rel: Vec<String> = orig.split('/').map(str::to_owned).collect();
        self.path_ok(store, &rel, true)
    }

    /// A trash entry the person wants to delete for good: it must have been inside what they see (404), and they must be able to
    /// write at its former place (403).
    pub fn purge_ok(&self, store: &Store, trash_id: i64) -> Result<(), ApiErr> {
        if self.plain() {
            return Ok(());
        }
        let item = store
            .trash_item(self.sp.id, trash_id)
            .map_err(|e| from_core(e, store))?
            .ok_or_else(|| not_found("no such entry"))?;
        let (r, w) = self.rights(store, item)?;
        if !r {
            return Err(not_found("no such entry"));
        }
        if !w {
            return Err(err(
                StatusCode::FORBIDDEN,
                "forbidden",
                "read-only access to this folder",
            ));
        }
        Ok(())
    }

    /// A request path of a folder-only person (relative to the granted folder named by `root`) as a space path. A person with the
    /// space gets the path unchanged.
    pub fn abs(
        &self,
        store: &Store,
        root: Option<&str>,
        rel: Vec<String>,
    ) -> Result<Vec<String>, ApiErr> {
        if !self.folder_only() {
            return Ok(rel);
        }
        if !rel.iter().all(|c| eri_files_core::model::valid_name(c)) {
            return Err(not_found("no such item"));
        }
        let uid = root
            .and_then(uid_of)
            .ok_or_else(|| not_found("no such folder"))?;
        let g = self
            .grants
            .iter()
            .find(|g| g.uid == uid)
            .ok_or_else(|| not_found("no such folder"))?;
        let mut p = store.path_of(g.item).map_err(|e| from_core(e, store))?;
        p.extend(rel);
        Ok(p)
    }

    /// An item as the principal may see it: nothing of the outside survives in it.
    pub fn out(&self, store: &Store, m: &Meta) -> Value {
        let mut v = item_json(store, m, None);
        self.clean(store, m, &mut v);
        v
    }

    /// Remove from an item's JSON what points outside the subtree: the parent of a granted folder, and the folder revisions (they
    /// are journal sequence numbers of the whole space).
    pub fn clean(&self, store: &Store, m: &Meta, v: &mut Value) {
        if !self.folder_only() {
            return;
        }
        let ids = self.root_ids();
        let inside_parent =
            !ids.contains(&m.id) && store.is_inside(m.parent, &ids).unwrap_or(false);
        if !inside_parent {
            v["parent"] = Value::Null;
        }
        if m.is_dir {
            let view = store.dir_rev_view(&m.uid, m.dir_rev);
            v["dir_rev"] = json!(view);
            v["etag"] = json!(format!("d{view}"));
        }
        if let Ok(Some((root, _))) = store.rel_to_root(m.id, &self.roots) {
            v["root"] = json!(uuid_str(&root));
        }
    }

    /// The path to show: below the granted folder for a folder-only person, in the space otherwise. `root` is the granted folder.
    pub fn path_of(&self, store: &Store, m: &Meta) -> (String, Option<String>) {
        if self.folder_only() {
            match store.rel_to_root(m.id, &self.roots) {
                Ok(Some((root, rel))) => (rel.join("/"), Some(uuid_str(&root))),
                _ => (String::new(), None),
            }
        } else {
            (store.path_of(m.id).unwrap_or_default().join("/"), None)
        }
    }

    /// A core error as the principal may see it: nothing in it names a place outside the subtree.
    pub fn err(&self, e: Error, store: &Store) -> ApiErr {
        let ae = from_core(e, store);
        self.scrub(ae, store)
    }

    pub fn scrub(&self, ae: ApiErr, store: &Store) -> ApiErr {
        if !self.folder_only() {
            return ae;
        }
        let ApiErr(status, code, msg, cur) = ae;
        // the numbers of a full space are the whole space's: used bytes, the quota, what was asked for
        if code == "quota" {
            return ApiErr(status, code, msg, None);
        }
        if code == "external_change" {
            return ApiErr(
                status,
                code,
                "a file was changed outside ERI Files; nothing was written".to_owned(),
                None,
            );
        }
        let cur = cur.map(|mut c| {
            if let Some(m) = c["id"]
                .as_str()
                .and_then(uid_of)
                .and_then(|u| store.get_uid(&u).ok().flatten())
            {
                // an item outside the subtree is not described to the principal at all
                if store.is_inside(m.id, &self.root_ids()).unwrap_or(false) {
                    self.clean(store, &m, &mut c);
                } else {
                    return Value::Null;
                }
            }
            c
        });
        ApiErr(status, code, msg, cur.filter(|c| !c.is_null()))
    }
}

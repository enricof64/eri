// SPDX-License-Identifier: MPL-2.0
//! A transport that syncs ONE FOLDER of a space: the folder is the root of the session.
//!
//! The engine thinks in paths relative to the root it is told (`Head::root`). Over a space the server wants paths from the
//! space's own root, so every path of a mutation gets the folder's path (`prefix`) in front of it. Everything else (listing,
//! the journal, `stat`, content) is by item id and passes through: the engine decides, from the ancestry of each item the
//! journal names, whether it is inside the folder, left it (moved out, still alive) or was deleted.

use crate::names::join;
use crate::transport::{Changes, Head, OpAnswer, Page, PutBase, TResult, Transport};
use crate::types::{Hash, RItem, Rid};
use std::io::{Read, Write};

pub struct Rooted<T: Transport> {
    pub inner: T,
    /// The folder, by id.
    pub root: Rid,
    /// The folder's path in the space (`Da sistemare/Downloads`), without a leading or trailing `/`.
    pub prefix: String,
}

impl<T: Transport> Rooted<T> {
    pub fn new(inner: T, root: Rid, prefix: &str) -> Rooted<T> {
        Rooted {
            inner,
            root,
            prefix: prefix.trim_matches('/').to_owned(),
        }
    }

    fn at(&self, path: &str) -> String {
        join(&self.prefix, path.trim_matches('/'))
    }
}

impl<T: Transport> Transport for Rooted<T> {
    fn op_lookup(&mut self, op: &str, sent_epoch: i64, sent_ts: Option<i64>) -> TResult<OpAnswer> {
        self.inner.op_lookup(op, sent_epoch, sent_ts)
    }
    fn deleted_evidence(&mut self, hashes: &[Hash]) -> TResult<std::collections::BTreeSet<Hash>> {
        self.inner.deleted_evidence(hashes)
    }
    fn head(&mut self) -> TResult<Head> {
        let h = self.inner.head()?;
        Ok(Head {
            root: self.root.clone(),
            ..h
        })
    }
    fn list(&mut self, parent: &Rid, after: Option<&str>) -> TResult<Page> {
        self.inner.list(parent, after)
    }
    fn changes(&mut self, epoch: i64, cursor: i64) -> TResult<Changes> {
        self.inner.changes(epoch, cursor)
    }
    fn stat(&mut self, id: &Rid) -> TResult<Option<RItem>> {
        self.inner.stat(id)
    }
    fn mkdir(&mut self, op: &str, path: &str) -> TResult<RItem> {
        let p = self.at(path);
        self.inner.mkdir(op, &p)
    }
    fn mv(
        &mut self,
        op: &str,
        from: &str,
        to: &str,
        base_place_rev: Option<i64>,
    ) -> TResult<RItem> {
        let (a, b) = (self.at(from), self.at(to));
        self.inner.mv(op, &a, &b, base_place_rev)
    }
    fn delete(
        &mut self,
        op: &str,
        path: &str,
        base_content_rev: Option<i64>,
        base_dir_rev: Option<i64>,
    ) -> TResult<RItem> {
        let p = self.at(path);
        self.inner.delete(op, &p, base_content_rev, base_dir_rev)
    }
    fn put(
        &mut self,
        op: &str,
        path: &str,
        base: &PutBase,
        hash: &Hash,
        size: u64,
        body: &mut dyn Read,
    ) -> TResult<RItem> {
        let p = self.at(path);
        self.inner.put(op, &p, base, hash, size, body)
    }
    fn get(&mut self, id: &Rid, out: &mut dyn Write) -> TResult<()> {
        self.inner.get(id, out)
    }
}

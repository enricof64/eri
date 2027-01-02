// SPDX-License-Identifier: MPL-2.0
//! The WebDAV bridge, on the vendored `dav-server` (3 patches, `third-party/dav-server/PATCHES.md`).
//!
//! It never writes by itself: every PUT, MKCOL, MOVE, COPY and DELETE becomes a `Store::commit_*`
//! call, the same path the native API and the scanner use. A PUT streams into `.eri/tmp` and commits
//! at `flush` (one call per request); a client that drops mid-body never reaches the flush.
//!
//! Two roots share this file system:
//! * `/dav/<space>/...`: the native root, neutral names;
//! * `/remote.php/dav/files/<alias>/...`: the Nextcloud-compatible root the existing ingest walks.
//!   Same hrefs byte for byte (patch 1), `<collection/>` self-closed (patch 3), a mount table for the
//!   shares that live at the recipient's path.

use crate::auth::Principal;
use bytes::Bytes;
use dav_server::davpath::DavPath;
use dav_server::fs::{
    DavDirEntry, DavFile, DavMetaData, DavProp, FsError, FsFuture, FsResult, FsStream,
    GuardedFileSystem, OpenOptions, ReadDirMeta,
};
use eri_files_core::compat::{Compat, Resolved};
use eri_files_core::{Actor, Base, Error, Meta, Put, SpaceInfo, Store};
use futures_util::{FutureExt, stream};
use std::io::{Read, Seek, SeekFrom, Write};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tokio::task::block_in_place as blk;

const NS_NC: &str = "http://nextcloud.org/ns";

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Root {
    Native,
    Compat,
}

/// Per-request context: who, which root, the conditional headers, the real status of a failed commit.
#[derive(Clone)]
pub struct Ctx {
    pub principal: Arc<Principal>,
    pub root: Root,
    pub if_match: Option<String>,
    pub if_none_match_star: bool,
    pub last_err: Arc<Mutex<Option<u16>>>,
}

#[derive(Clone)]
pub struct Bridge {
    pub store: Arc<Store>,
    pub compat: Arc<Compat>,
    pub max_upload: u64,
}

#[derive(Debug, Clone)]
struct M {
    len: u64,
    mtime_ns: i64,
    dir: bool,
    etag: Option<String>,
}

impl M {
    fn of(m: &Meta) -> M {
        M {
            len: m.size,
            mtime_ns: m.mtime_ns,
            dir: m.is_dir,
            etag: Some(m.etag()),
        }
    }
    fn virtual_dir() -> M {
        M {
            len: 0,
            mtime_ns: 0,
            dir: true,
            etag: Some("d0".into()),
        }
    }
}

impl DavMetaData for M {
    fn len(&self) -> u64 {
        self.len
    }
    fn modified(&self) -> FsResult<SystemTime> {
        Ok(UNIX_EPOCH + Duration::from_nanos(u64::try_from(self.mtime_ns.max(0)).unwrap_or(0)))
    }
    fn is_dir(&self) -> bool {
        self.dir
    }
    fn is_symlink(&self) -> bool {
        false
    }
    fn etag(&self) -> Option<String> {
        self.etag.clone()
    }
}

struct Ent(String, M);
impl DavDirEntry for Ent {
    fn name(&self) -> Vec<u8> {
        self.0.as_bytes().to_vec()
    }
    fn metadata(&self) -> FsFuture<'_, Box<dyn DavMetaData>> {
        let m = self.1.clone();
        async move { Ok(Box::new(m) as Box<dyn DavMetaData>) }.boxed()
    }
}

#[derive(Debug)]
struct ReadFile(std::fs::File, M);
impl DavFile for ReadFile {
    fn metadata(&mut self) -> FsFuture<'_, Box<dyn DavMetaData>> {
        let m = self.1.clone();
        async move { Ok(Box::new(m) as Box<dyn DavMetaData>) }.boxed()
    }
    fn write_buf(&mut self, _: Box<dyn bytes::Buf + Send>) -> FsFuture<'_, ()> {
        async { Err(FsError::Forbidden) }.boxed()
    }
    fn write_bytes(&mut self, _: Bytes) -> FsFuture<'_, ()> {
        async { Err(FsError::Forbidden) }.boxed()
    }
    fn read_bytes(&mut self, count: usize) -> FsFuture<'_, Bytes> {
        let mut buf = vec![0_u8; count];
        let r = blk(|| self.0.read(&mut buf)).map(|n| {
            buf.truncate(n);
            Bytes::from(buf)
        });
        async move { r.map_err(|_| FsError::GeneralFailure) }.boxed()
    }
    fn seek(&mut self, pos: SeekFrom) -> FsFuture<'_, u64> {
        let r = self.0.seek(pos).map_err(|_| FsError::GeneralFailure);
        async move { r }.boxed()
    }
    fn flush(&mut self) -> FsFuture<'_, ()> {
        async { Ok(()) }.boxed()
    }
}

/// Write side: bytes go to `.eri/tmp`, the commit happens at flush (once per PUT).
struct StagingFile {
    store: Arc<Store>,
    space: SpaceInfo,
    rel: Vec<String>,
    staged: PathBuf,
    file: Option<std::fs::File>,
    expected: Option<u64>,
    base: Base,
    committed: Option<M>,
    err: Arc<Mutex<Option<u16>>>,
    written: u64,
    max: u64,
    /// What quota and free space still allow (less what open resumable uploads promised): a body of unknown length stops here.
    headroom: u64,
}

impl std::fmt::Debug for StagingFile {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("StagingFile")
    }
}

impl Drop for StagingFile {
    fn drop(&mut self) {
        if self.committed.is_none() {
            let _ = std::fs::remove_file(&self.staged); // an aborted upload commits nothing
        }
    }
}

impl DavFile for StagingFile {
    fn metadata(&mut self) -> FsFuture<'_, Box<dyn DavMetaData>> {
        let m = self.committed.clone().unwrap_or(M {
            len: self.written,
            mtime_ns: 0,
            dir: false,
            etag: None,
        });
        async move { Ok(Box::new(m) as Box<dyn DavMetaData>) }.boxed()
    }
    fn write_buf(&mut self, mut buf: Box<dyn bytes::Buf + Send>) -> FsFuture<'_, ()> {
        let mut r: FsResult<()> = Ok(());
        while buf.has_remaining() {
            let c = buf.chunk();
            let n = c.len();
            if let Err(e) = self.put(c) {
                r = Err(e);
                break;
            }
            buf.advance(n);
        }
        async move { r }.boxed()
    }
    fn write_bytes(&mut self, b: Bytes) -> FsFuture<'_, ()> {
        let r = self.put(&b);
        async move { r }.boxed()
    }
    fn read_bytes(&mut self, _: usize) -> FsFuture<'_, Bytes> {
        async { Err(FsError::NotImplemented) }.boxed()
    }
    fn seek(&mut self, _: SeekFrom) -> FsFuture<'_, u64> {
        async { Err(FsError::NotImplemented) }.boxed()
    }
    fn flush(&mut self) -> FsFuture<'_, ()> {
        let r = self.commit();
        async move { r }.boxed()
    }
}

impl StagingFile {
    fn put(&mut self, data: &[u8]) -> FsResult<()> {
        self.written += data.len() as u64;
        if self.written > self.max {
            return Err(FsError::TooLarge);
        }
        if self.written > self.headroom {
            return Err(FsError::InsufficientStorage);
        }
        let f = self.file.as_mut().ok_or(FsError::GeneralFailure)?;
        blk(|| f.write_all(data)).map_err(|e| ioe(&e))
    }

    fn commit(&mut self) -> FsResult<()> {
        if self.committed.is_some() {
            return Ok(());
        }
        let f = self.file.take().ok_or(FsError::GeneralFailure)?;
        blk(|| f.sync_all()).map_err(|e| ioe(&e))?;
        drop(f);
        let actor = Actor::new("webdav");
        let mut o = Put::new(&self.base, &actor);
        o.expected_size = self.expected;
        match blk(|| {
            self.store
                .commit_put(&self.space, &self.rel, &self.staged, &o)
        }) {
            Ok(m) => {
                self.committed = Some(M::of(&m));
                Ok(())
            }
            Err(e) => Err(map_err(&e, &self.err)),
        }
    }
}

fn ioe(e: &std::io::Error) -> FsError {
    match e.kind() {
        std::io::ErrorKind::NotFound => FsError::NotFound,
        std::io::ErrorKind::AlreadyExists => FsError::Exists,
        std::io::ErrorKind::PermissionDenied => FsError::Forbidden,
        _ if e.raw_os_error() == Some(28) => FsError::InsufficientStorage,
        _ => FsError::GeneralFailure,
    }
}

/// dav-server's `FsError` has no 409/412: the real status goes in a per-request slot and the
/// service restores it on the way out.
fn map_err(e: &Error, slot: &Arc<Mutex<Option<u16>>>) -> FsError {
    let (code, fe) = match e {
        Error::NotFound => (404, FsError::NotFound),
        Error::ParentMissing => (409, FsError::NotFound),
        Error::NameExists => (409, FsError::Exists),
        Error::Stale(_) => (412, FsError::Exists),
        Error::Cycle => (409, FsError::Forbidden),
        Error::ItemMismatch(_) => (409, FsError::Exists),
        Error::ExternalChange(_) | Error::OpIdReused | Error::ChangedSince { .. } => {
            (409, FsError::Exists)
        }
        Error::DirRevRequired => (428, FsError::GeneralFailure),
        Error::SizeMismatch { .. } | Error::HashMismatch | Error::InvalidName => {
            (400, FsError::GeneralFailure)
        }
        Error::Quota { .. } | Error::NoSpace => (507, FsError::InsufficientStorage),
        Error::Resync | Error::BadVolume(_) | Error::Other(_) => (500, FsError::GeneralFailure),
        Error::Io(_) | Error::Db(_) => {
            eri_obs::tracing::error!(kind = "commit", "commit failed");
            (500, FsError::GeneralFailure)
        }
    };
    if let Ok(mut s) = slot.lock() {
        *s = Some(code);
    }
    fe
}

/// What a DAV path points at.
enum Res {
    /// The root collection: names of the spaces/aliases the caller may see.
    Root(Vec<String>),
    Target {
        space: SpaceInfo,
        rel: Vec<String>,
        alias: Option<String>,
    },
}

fn comps(p: &DavPath) -> FsResult<Vec<String>> {
    let s = std::str::from_utf8(p.as_bytes()).map_err(|_| FsError::NotFound)?;
    Ok(s.split('/')
        .filter(|c| !c.is_empty())
        .map(str::to_owned)
        .collect())
}

impl Bridge {
    fn resolve(&self, ctx: &Ctx, p: &DavPath, write: bool) -> FsResult<Res> {
        let c = comps(p)?;
        let pr = &ctx.principal;
        match ctx.root {
            Root::Native => {
                let Some((name, rel)) = c.split_first() else {
                    let names = self
                        .store
                        .spaces()
                        .into_iter()
                        .filter(|s| pr.access(&self.store, s).read)
                        .map(|s| s.name)
                        .collect();
                    return Ok(Res::Root(names));
                };
                let space = self.store.space(name).ok_or(FsError::NotFound)?;
                if !pr.access(&self.store, &space).read {
                    return Err(FsError::NotFound);
                }
                let acc = pr.access(&self.store, &space);
                if write && !acc.write {
                    return Err(FsError::Forbidden);
                }
                if write && crate::scope::reserved_blocked(acc.manage, rel) {
                    return Err(FsError::Forbidden);
                }
                Ok(Res::Target {
                    space,
                    rel: rel.to_vec(),
                    alias: None,
                })
            }
            Root::Compat => match self.compat.resolve(&c).ok_or(FsError::NotFound)? {
                Resolved::Root => {
                    let mut names: Vec<String> = self
                        .compat
                        .aliases
                        .iter()
                        .filter(|(_, sp)| {
                            self.store
                                .space(sp)
                                .is_some_and(|s| pr.access(&self.store, &s).read)
                        })
                        .map(|(a, _)| a.clone())
                        .collect();
                    names.sort();
                    Ok(Res::Root(names))
                }
                Resolved::Space {
                    space,
                    rel,
                    auth_space,
                    readonly,
                } => {
                    let auth = self.store.space(&auth_space).ok_or(FsError::NotFound)?;
                    let acc = pr.access(&self.store, &auth);
                    if !acc.read {
                        return Err(FsError::Forbidden);
                    }
                    if write && (readonly || !acc.write) {
                        return Err(FsError::Forbidden);
                    }
                    if write && crate::scope::reserved_blocked(acc.manage, &rel) {
                        return Err(FsError::Forbidden);
                    }
                    let sp = self.store.space(&space).ok_or(FsError::NotFound)?;
                    Ok(Res::Target {
                        space: sp,
                        rel,
                        alias: c.first().cloned(),
                    })
                }
            },
        }
    }

    fn target(&self, ctx: &Ctx, p: &DavPath, write: bool) -> FsResult<(SpaceInfo, Vec<String>)> {
        match self.resolve(ctx, p, write)? {
            Res::Root(_) => Err(if write {
                FsError::Forbidden
            } else {
                FsError::NotFound
            }),
            Res::Target { space, rel, .. } => Ok((space, rel)),
        }
    }

    fn meta(&self, ctx: &Ctx, p: &DavPath) -> FsResult<M> {
        match self.resolve(ctx, p, false)? {
            Res::Root(_) => Ok(M::virtual_dir()),
            Res::Target { space, rel, alias } => {
                let m = blk(|| self.store.lookup(space.id, &rel))
                    .map_err(|_| FsError::GeneralFailure)?;
                match m {
                    Some(m) => Ok(M::of(&m)),
                    // a folder that exists only because a mount sits below it
                    None if ctx.root == Root::Compat
                        && alias
                            .as_deref()
                            .is_some_and(|a| self.compat.is_virtual_dir(a, &rel)) =>
                    {
                        Ok(M::virtual_dir())
                    }
                    None => Err(FsError::NotFound),
                }
            }
        }
    }

    fn base(ctx: &Ctx) -> Base {
        match (&ctx.if_match, ctx.if_none_match_star) {
            (Some(e), _) => Base::IfMatch(e.clone()),
            (None, true) => Base::IfNoneMatch,
            _ => Base::Any,
        }
    }
}

impl GuardedFileSystem<Ctx> for Bridge {
    fn open<'a>(
        &'a self,
        path: &'a DavPath,
        oo: OpenOptions,
        ctx: &'a Ctx,
    ) -> FsFuture<'a, Box<dyn DavFile>> {
        async move {
            if !oo.write {
                let (space, rel) = self.target(ctx, path, false)?;
                let m = blk(|| self.store.lookup(space.id, &rel))
                    .map_err(|_| FsError::GeneralFailure)?
                    .ok_or(FsError::NotFound)?;
                if m.is_dir {
                    return Err(FsError::Forbidden);
                }
                let p = self.store.phys(&space, &rel).ok_or(FsError::NotFound)?;
                let f = blk(|| eri_files_core::fsops::open_under(&space.root, &p))
                    .map_err(|e| ioe(&e))?;
                return Ok(Box::new(ReadFile(f, M::of(&m))) as Box<dyn DavFile>);
            }
            let (space, rel) = self.target(ctx, path, true)?;
            // `LOCK` on an unmapped URL creates an empty file: write + create, no truncate. Only for a
            // name that does not exist (and committed as "create only"); a partial PUT is not in F1.
            let creates_empty = oo.create && !oo.truncate && !oo.append;
            if oo.append || (!oo.truncate && !creates_empty) {
                return Err(FsError::NotImplemented);
            }
            if creates_empty
                && blk(|| self.store.lookup(space.id, &rel))
                    .map_err(|_| FsError::GeneralFailure)?
                    .is_some()
            {
                return Err(FsError::NotImplemented);
            }
            let headroom = {
                let (ps, pv) = crate::uploads::pending(&self.store, &space, None);
                blk(|| {
                    let replacing = self
                        .store
                        .lookup(space.id, &rel)?
                        .filter(|m| !m.is_dir)
                        .map_or(0, |m| m.size);
                    self.store.upload_headroom(&space, replacing, ps, pv)
                })
                .map_err(|e| map_err(&e, &ctx.last_err))?
            };
            let staged = self.store.stage_path(&space);
            let file = blk(|| {
                std::fs::OpenOptions::new()
                    .write(true)
                    .create_new(true)
                    .open(&staged)
            })
            .map_err(|e| ioe(&e))?;
            let base = if oo.create_new {
                Base::IfNoneMatch
            } else {
                Self::base(ctx)
            };
            Ok(Box::new(StagingFile {
                store: self.store.clone(),
                space,
                rel,
                staged,
                file: Some(file),
                expected: oo.size,
                base,
                committed: None,
                err: ctx.last_err.clone(),
                written: 0,
                max: self.max_upload,
                headroom,
            }) as Box<dyn DavFile>)
        }
        .boxed()
    }

    fn read_dir<'a>(
        &'a self,
        path: &'a DavPath,
        _m: ReadDirMeta,
        ctx: &'a Ctx,
    ) -> FsFuture<'a, FsStream<Box<dyn DavDirEntry>>> {
        async move {
            let mut v: Vec<FsResult<Box<dyn DavDirEntry>>> = Vec::new();
            match self.resolve(ctx, path, false)? {
                Res::Root(names) => {
                    for n in names {
                        v.push(Ok(
                            Box::new(Ent(n, M::virtual_dir())) as Box<dyn DavDirEntry>
                        ));
                    }
                }
                Res::Target { space, rel, alias } => {
                    let found = blk(|| self.store.lookup(space.id, &rel))
                        .map_err(|_| FsError::GeneralFailure)?;
                    let virt = ctx.root == Root::Compat
                        && alias
                            .as_deref()
                            .is_some_and(|a| self.compat.is_virtual_dir(a, &rel));
                    let kids = match &found {
                        Some(m) if m.is_dir => blk(|| self.store.children(m.id))
                            .map_err(|_| FsError::GeneralFailure)?,
                        Some(_) => return Err(FsError::Forbidden),
                        None if virt => Vec::new(),
                        None => return Err(FsError::NotFound),
                    };
                    let mut shown: Vec<String> = Vec::new();
                    if ctx.root == Root::Compat
                        && let Some(alias) = &alias
                    {
                        // shares living at the recipient's path, and the virtual folders above them
                        for (name, leaf) in self.compat.mount_entries(alias, &rel) {
                            match leaf {
                                Some(mt) => {
                                    let sid = self.store.space(&mt.space).map_or(0, |s| s.id);
                                    if let Ok(Some(tm)) = blk(|| self.store.lookup(sid, &mt.to)) {
                                        v.push(Ok(Box::new(Ent(name.clone(), M::of(&tm)))));
                                        shown.push(name);
                                    }
                                }
                                None => {
                                    // only when no real folder of that name exists (a real one is listed below)
                                    if !kids.iter().any(|k| k.name == name) {
                                        v.push(Ok(Box::new(Ent(name.clone(), M::virtual_dir()))));
                                        shown.push(name);
                                    }
                                }
                            }
                        }
                    }
                    for k in kids {
                        if shown.contains(&k.name) {
                            continue; // a mount hides a real folder of the same name
                        }
                        v.push(Ok(
                            Box::new(Ent(k.name.clone(), M::of(&k))) as Box<dyn DavDirEntry>
                        ));
                    }
                }
            }
            Ok(Box::pin(stream::iter(v)) as FsStream<Box<dyn DavDirEntry>>)
        }
        .boxed()
    }

    fn metadata<'a>(
        &'a self,
        path: &'a DavPath,
        ctx: &'a Ctx,
    ) -> FsFuture<'a, Box<dyn DavMetaData>> {
        async move { Ok(Box::new(self.meta(ctx, path)?) as Box<dyn DavMetaData>) }.boxed()
    }

    fn symlink_metadata<'a>(
        &'a self,
        path: &'a DavPath,
        ctx: &'a Ctx,
    ) -> FsFuture<'a, Box<dyn DavMetaData>> {
        self.metadata(path, ctx)
    }

    fn create_dir<'a>(&'a self, path: &'a DavPath, ctx: &'a Ctx) -> FsFuture<'a, ()> {
        async move {
            let (space, rel) = self.target(ctx, path, true)?;
            match blk(|| self.store.commit_mkdir(&space, &rel, &Actor::new("webdav"))) {
                Ok(_) => Ok(()),
                Err(Error::NameExists) => Err(FsError::Exists), // RFC 4918: 405
                Err(e) => Err(map_err(&e, &ctx.last_err)),
            }
        }
        .boxed()
    }

    fn remove_file<'a>(&'a self, path: &'a DavPath, ctx: &'a Ctx) -> FsFuture<'a, ()> {
        async move {
            let (space, rel) = self.target(ctx, path, true)?;
            blk(|| {
                self.store
                    .commit_delete(&space, &rel, &Self::base(ctx), &Actor::new("webdav"))
            })
            .map(|_| ())
            .map_err(|e| map_err(&e, &ctx.last_err))
        }
        .boxed()
    }

    fn remove_dir<'a>(&'a self, path: &'a DavPath, ctx: &'a Ctx) -> FsFuture<'a, ()> {
        self.remove_file(path, ctx)
    }

    fn remove_tree<'a>(&'a self, path: &'a DavPath, ctx: &'a Ctx) -> FsFuture<'a, ()> {
        self.remove_file(path, ctx)
    }

    fn rename<'a>(&'a self, from: &'a DavPath, to: &'a DavPath, ctx: &'a Ctx) -> FsFuture<'a, ()> {
        self.mv(from, to, ctx, false)
    }

    fn rename_replace<'a>(
        &'a self,
        from: &'a DavPath,
        to: &'a DavPath,
        ctx: &'a Ctx,
    ) -> FsFuture<'a, ()> {
        self.mv(from, to, ctx, true)
    }

    fn copy<'a>(&'a self, from: &'a DavPath, to: &'a DavPath, ctx: &'a Ctx) -> FsFuture<'a, ()> {
        async move {
            let (sf, rf) = self.target(ctx, from, false)?;
            let (st, rt) = self.target(ctx, to, true)?;
            if sf.id != st.id {
                return Err(FsError::IsRemote);
            }
            blk(|| self.store.commit_copy(&st, &rf, &rt, &Actor::new("webdav")))
                .map(|_| ())
                .map_err(|e| map_err(&e, &ctx.last_err))
        }
        .boxed()
    }

    /// `quota-used-bytes` / `quota-available-bytes` of a collection: the space it lives in (live files only; versions are
    /// counted apart), against the space quota when one is set. A space with no quota reports the used bytes and no
    /// available figure, so a client does not read "unlimited" as a number.
    fn get_quota_at<'a>(
        &'a self,
        path: &'a DavPath,
        ctx: &'a Ctx,
    ) -> FsFuture<'a, (u64, Option<u64>)> {
        async move {
            match self.resolve(ctx, path, false)? {
                Res::Root(_) => Err(FsError::NotImplemented),
                Res::Target { space, .. } => {
                    let used =
                        blk(|| self.store.usage(space.id)).map_err(|_| FsError::GeneralFailure)?;
                    Ok((used, space.quota_bytes))
                }
            }
        }
        .boxed()
    }

    fn have_props<'a>(
        &'a self,
        _path: &'a DavPath,
        _ctx: &'a Ctx,
    ) -> std::pin::Pin<Box<dyn std::future::Future<Output = bool> + Send + 'a>> {
        async { true }.boxed()
    }

    fn get_props<'a>(
        &'a self,
        path: &'a DavPath,
        do_content: bool,
        ctx: &'a Ctx,
    ) -> FsFuture<'a, Vec<DavProp>> {
        async move {
            let Some(m) = self.item_of(ctx, path, false)? else {
                return Ok(vec![]);
            };
            let rows = blk(|| self.store.dead_props(m.id)).map_err(|_| FsError::GeneralFailure)?;
            Ok(rows
                .into_iter()
                .map(|(ns, name, xml)| DavProp {
                    name,
                    prefix: None,
                    namespace: Some(ns),
                    xml: do_content.then(|| xml.into_bytes()),
                })
                .collect())
        }
        .boxed()
    }

    fn get_prop<'a>(
        &'a self,
        path: &'a DavPath,
        prop: DavProp,
        ctx: &'a Ctx,
    ) -> FsFuture<'a, Vec<u8>> {
        async move {
            let Some(m) = self.item_of(ctx, path, false)? else { return Err(FsError::NotFound) };
            let ns = prop.namespace.clone().unwrap_or_default();
            if ctx.root == Root::Compat && ns == NS_NC && prop.name == "system-tags" {
                // the `nobrain` policy, shown the way Nextcloud shows a system tag, for the existing ingest
                let hidden = blk(|| self.store.is_nobrain(&m)).map_err(|_| FsError::GeneralFailure)?;
                return if hidden {
                    Ok(format!("<nc:system-tags xmlns:nc=\"{NS_NC}\"><nc:system-tag>nobrain</nc:system-tag></nc:system-tags>").into_bytes())
                } else {
                    Err(FsError::NotFound)
                };
            }
            let rows = blk(|| self.store.dead_props(m.id)).map_err(|_| FsError::GeneralFailure)?;
            rows.into_iter()
                .find(|(n, p, _)| *n == ns && *p == prop.name)
                .map(|(_, _, x)| x.into_bytes())
                .ok_or(FsError::NotFound)
        }
        .boxed()
    }

    fn patch_props<'a>(
        &'a self,
        path: &'a DavPath,
        patch: Vec<(bool, DavProp)>,
        ctx: &'a Ctx,
    ) -> FsFuture<'a, Vec<(axum::http::StatusCode, DavProp)>> {
        async move {
            let Some(m) = self.item_of(ctx, path, true)? else {
                return Err(FsError::NotFound);
            };
            let mut out = Vec::new();
            for (set, p) in patch {
                let ns = p.namespace.clone().unwrap_or_default();
                let xml = if set {
                    Some(String::from_utf8_lossy(p.xml.as_deref().unwrap_or(b"")).into_owned())
                } else {
                    None
                };
                let status =
                    match blk(|| self.store.set_dead_prop(m.id, &ns, &p.name, xml.as_deref())) {
                        Ok(()) => axum::http::StatusCode::OK,
                        Err(_) => axum::http::StatusCode::INSUFFICIENT_STORAGE,
                    };
                out.push((
                    status,
                    DavProp {
                        name: p.name,
                        prefix: p.prefix,
                        namespace: p.namespace,
                        xml: None,
                    },
                ));
            }
            Ok(out)
        }
        .boxed()
    }
}

impl Bridge {
    fn item_of(&self, ctx: &Ctx, p: &DavPath, write: bool) -> FsResult<Option<Meta>> {
        match self.resolve(ctx, p, write)? {
            Res::Root(_) => Ok(None),
            Res::Target { space, rel, .. } => {
                blk(|| self.store.lookup(space.id, &rel)).map_err(|_| FsError::GeneralFailure)
            }
        }
    }

    fn mv<'a>(
        &'a self,
        from: &'a DavPath,
        to: &'a DavPath,
        ctx: &'a Ctx,
        replace: bool,
    ) -> FsFuture<'a, ()> {
        async move {
            let (sf, rf) = self.target(ctx, from, true)?;
            let (st, rt) = self.target(ctx, to, true)?;
            if sf.id != st.id {
                return Err(FsError::IsRemote); // a move never crosses spaces (a copy + delete is the client's call)
            }
            blk(|| {
                self.store
                    .commit_move(&st, &rf, &rt, replace, &Base::Any, &Actor::new("webdav"))
            })
            .map(|_| ())
            .map_err(|e| map_err(&e, &ctx.last_err))
        }
        .boxed()
    }
}

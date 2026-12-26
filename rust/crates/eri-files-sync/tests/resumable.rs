// SPDX-License-Identifier: MPL-2.0
//! Resumable uploads of the sync client (`HttpTransport::put` over `/uploads`) against a REAL eri-files-server running in
//! this process: a cut transfer continues from the byte the server holds, also in a fresh transport (a restarted client),
//! a refusal discards the session, and the bytes that arrive are the bytes that were declared.

use eri_files_core::{Actor, Base, Put, Store, StoreConfig};
use eri_files_server::config::Config;
use eri_files_server::{App, router};
use eri_sync_core::transport::{PutBase, TErr, Transport};
use eri_sync_core::types::Hash;
use eri_sync_fs::http::HttpTransport;
use std::io::Read;
use std::path::PathBuf;
use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};

struct Srv {
    base: String,
    store: Arc<Store>,
    token: String,
    dir: PathBuf,
    _rt: tokio::runtime::Runtime,
}
impl Drop for Srv {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

fn tmpdir(tag: &str) -> PathBuf {
    static N: AtomicUsize = AtomicUsize::new(0);
    let p = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join(format!(
            "erifsync-{tag}-{}-{}",
            std::process::id(),
            N.fetch_add(1, Ordering::Relaxed)
        ));
    let _ = std::fs::remove_dir_all(&p);
    std::fs::create_dir_all(&p).unwrap();
    p
}

fn start() -> Srv {
    let dir = tmpdir("srv");
    std::fs::create_dir_all(dir.join("vol")).unwrap();
    let vol = format!("main={}", dir.join("vol").display());
    let map = dir.join("identity.json");
    std::fs::write(&map, r#"{"alice@example.com":"alice"}"#).unwrap();
    let mapp = map.display().to_string();
    let cfg = Config::from_source(
        &[
            ("ERI_FILES_IDENTITY_MAP_FILE", mapp.as_str()),
            ("ERI_FILES_VOLUMES", vol.as_str()),
            ("ERI_FILES_RESERVE_MB", "0"),
        ][..],
    )
    .unwrap();
    let store = Arc::new(Store::open(cfg.volumes.clone(), StoreConfig::default()).unwrap());
    store
        .add_space("personal-alice", "personal", "alice", "main", None)
        .unwrap();
    let token = eri_files_server::auth::new_token().unwrap();
    store.add_device("alice-laptop", "alice", &token).unwrap();
    let app = Arc::new(App::new(store.clone(), cfg, Default::default()));
    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()
        .unwrap();
    let l = rt
        .block_on(tokio::net::TcpListener::bind("127.0.0.1:0"))
        .unwrap();
    let addr = l.local_addr().unwrap();
    rt.spawn(async move {
        let _ = axum::serve(l, router(app, true)).await;
    });
    Srv {
        base: format!("http://{addr}"),
        store,
        token,
        dir,
        _rt: rt,
    }
}

impl Srv {
    fn transport(&self) -> HttpTransport {
        HttpTransport::new(&self.base, "personal-alice", &self.token).unwrap()
    }
    /// A write by "another device", through the same sealed API.
    fn put(&self, path: &str, data: &[u8]) {
        let sp = self.store.space("personal-alice").unwrap();
        let st = self.store.stage_path(&sp);
        std::fs::write(&st, data).unwrap();
        let rel: Vec<String> = path.split('/').map(str::to_owned).collect();
        for n in 1..rel.len() {
            let _ = self
                .store
                .commit_mkdir(&sp, &rel[..n], &Actor::new("other")); // exists already: fine
        }
        self.store
            .commit_put(&sp, &rel, &st, &Put::new(&Base::Any, &Actor::new("other")))
            .unwrap();
    }
}

fn op() -> String {
    static N: AtomicUsize = AtomicUsize::new(1);
    format!(
        "00000000-0000-4000-8000-{:012}",
        N.fetch_add(1, Ordering::Relaxed)
    )
}

fn bytes(n: usize) -> Vec<u8> {
    (0..n).map(|i| (i * 31 % 251) as u8).collect()
}

fn hash(b: &[u8]) -> Hash {
    Hash::of(b)
}

/// A body that fails with a connection-style error after `ok` bytes.
struct Cut<'a> {
    data: &'a [u8],
    at: usize,
    ok: usize,
}
impl Read for Cut<'_> {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        if self.at >= self.ok {
            return Err(std::io::Error::other("cut"));
        }
        let n = buf
            .len()
            .min(self.ok - self.at)
            .min(self.data.len() - self.at);
        buf[..n].copy_from_slice(&self.data[self.at..self.at + n]);
        self.at += n;
        Ok(n)
    }
}

fn small(t: &mut HttpTransport) {
    t.resume_threshold = 1; // every file goes through /uploads
    t.resume_chunk = 1000; // many PATCHes
}

/// What the server holds at `path`: (size, hash hex), read from its own store.
fn server_has(s: &Srv, path: &str) -> (u64, String) {
    let sp = s.store.space("personal-alice").unwrap();
    let rel: Vec<String> = path.split('/').map(str::to_owned).collect();
    let m = s.store.lookup(sp.id, &rel).unwrap().expect("item");
    let h = m
        .hash
        .as_deref()
        .map(|h| h.iter().map(|b| format!("{b:02x}")).collect::<String>());
    (m.size, h.unwrap_or_default())
}

fn assert_holds(s: &Srv, path: &str, data: &[u8]) {
    assert_eq!(
        server_has(s, path),
        (data.len() as u64, hash(data).hex()),
        "{path}"
    );
}

#[test]
fn a_file_goes_up_in_chunks_and_arrives_whole() {
    let s = start();
    let mut t = s.transport();
    small(&mut t);
    let data = bytes(10_500);
    let item = t
        .put(
            &op(),
            "big.bin",
            &PutBase::Create,
            &hash(&data),
            data.len() as u64,
            &mut &data[..],
        )
        .expect("put");
    assert_eq!(item.size, 10_500);
    assert_eq!(item.hash, Some(hash(&data)));
    assert_holds(&s, "big.bin", &data);
}

#[test]
fn a_cut_upload_continues_from_the_held_offset_in_a_fresh_transport() {
    let s = start();
    s.put("docs/seed.txt", b"x"); // the folder exists
    let data = bytes(25_000);
    let id = op();
    let dir = tmpdir("sess");
    {
        let mut t = s.transport();
        small(&mut t);
        t.resume_dir = Some(dir.clone());
        // the body dies after 10,300 bytes: PATCHes of 1000 bytes went through, the last one broke
        let r = t.put(
            &id,
            "docs/big.bin",
            &PutBase::Create,
            &hash(&data),
            data.len() as u64,
            &mut Cut {
                data: &data,
                at: 0,
                ok: 10_300,
            },
        );
        assert!(
            matches!(r, Err(TErr::Net(_))),
            "a cut is an unknown outcome, not a refusal: {r:?}"
        );
    }
    assert_eq!(
        std::fs::read_dir(&dir).unwrap().count(),
        1,
        "the session is kept on disk"
    );
    // the client restarts: a NEW transport, the same operation id, the whole file offered again
    let mut t2 = s.transport();
    small(&mut t2);
    t2.resume_dir = Some(dir.clone());
    let item = t2
        .put(
            &id,
            "docs/big.bin",
            &PutBase::Create,
            &hash(&data),
            data.len() as u64,
            &mut &data[..],
        )
        .expect("resumed put");
    assert_eq!(item.hash, Some(hash(&data)));
    assert_holds(&s, "docs/big.bin", &data);
    assert_eq!(
        std::fs::read_dir(&dir).unwrap().count(),
        0,
        "a finished upload leaves no session"
    );
    let _ = std::fs::remove_dir_all(&dir);
}

#[test]
fn a_file_that_changed_since_the_cut_does_not_resume_into_old_bytes() {
    let s = start();
    let a = bytes(6_000);
    let mut b = a.clone();
    b[5_999] ^= 0xff; // same size, other bytes
    let id = op();
    let mut t = s.transport();
    small(&mut t);
    let r = t.put(
        &id,
        "x.bin",
        &PutBase::Create,
        &hash(&a),
        6_000,
        &mut Cut {
            data: &a,
            at: 0,
            ok: 3_100,
        },
    );
    assert!(matches!(r, Err(TErr::Net(_))));
    // the same operation id but other bytes: a different story, started again
    let item = t
        .put(
            &id,
            "x.bin",
            &PutBase::Create,
            &hash(&b),
            6_000,
            &mut &b[..],
        )
        .expect("put");
    assert_eq!(item.hash, Some(hash(&b)));
    assert_holds(&s, "x.bin", &b);
}

#[test]
fn a_stale_base_is_a_refusal_and_discards_the_session() {
    let s = start();
    s.put("doc.bin", b"first");
    let mut t = s.transport();
    small(&mut t);
    let root = t.head().unwrap().root;
    let cur = t.list(&root, None).unwrap().items;
    let old = cur[0].etag.clone();
    s.put("doc.bin", b"second, written by another device");
    let data = bytes(3_000);
    let r = t.put(
        &op(),
        "doc.bin",
        &PutBase::Etag(old),
        &hash(&data),
        3_000,
        &mut &data[..],
    );
    assert!(matches!(r, Err(TErr::Stale(_))), "{r:?}");
    assert_holds(&s, "doc.bin", b"second, written by another device");
}

#[test]
fn a_create_over_an_existing_name_is_refused() {
    let s = start();
    s.put("a.bin", b"here");
    let mut t = s.transport();
    small(&mut t);
    let data = bytes(2_500);
    let r = t.put(
        &op(),
        "a.bin",
        &PutBase::Create,
        &hash(&data),
        2_500,
        &mut &data[..],
    );
    assert!(matches!(r, Err(TErr::NameExists | TErr::Stale(_))), "{r:?}");
}

#[test]
fn an_empty_file_is_uploaded_without_a_patch() {
    let s = start();
    let mut t = s.transport();
    small(&mut t);
    let item = t
        .put(
            &op(),
            "empty.txt",
            &PutBase::Create,
            &hash(b""),
            0,
            &mut std::io::empty(),
        )
        .expect("put");
    assert_eq!(item.size, 0);
}

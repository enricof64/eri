// SPDX-License-Identifier: MPL-2.0
//! The provider-side core against a REAL eri-files-server running in this process (real store, real HTTP
//! on a loopback port, invented data): full listing, the journal, anchors, one-way pull and its refusals
//! to touch what it did not write.

use eri_files_core::{Actor, Base, Put, Store, StoreConfig};
use eri_files_server::config::Config;
use eri_files_server::{App, router};
use eri_files_sync::index::{ChangeKind, Index};
use eri_files_sync::mirror::refresh;
use eri_files_sync::pull::{Opts, STATE_DIR, pull};
use eri_sync_core::transport::{PutBase, Transport};
use eri_sync_core::types::Hash;
use eri_sync_fs::http::HttpTransport;
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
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

fn tree(dir: &Path) -> BTreeMap<String, Vec<u8>> {
    fn walk(d: &Path, base: &str, out: &mut BTreeMap<String, Vec<u8>>) {
        for e in std::fs::read_dir(d).unwrap().flatten() {
            let n = e.file_name().to_string_lossy().into_owned();
            if n == STATE_DIR {
                continue;
            }
            let rel = if base.is_empty() {
                n
            } else {
                format!("{base}/{n}")
            };
            if e.path().is_dir() {
                walk(&e.path(), &rel, out);
            } else {
                out.insert(rel, std::fs::read(e.path()).unwrap());
            }
        }
    }
    let mut m = BTreeMap::new();
    walk(dir, "", &mut m);
    m
}

fn op() -> String {
    static N: AtomicUsize = AtomicUsize::new(1);
    format!(
        "00000000-0000-4000-8000-{:012}",
        N.fetch_add(1, Ordering::Relaxed)
    )
}

fn opts() -> Opts {
    Opts {
        case_insensitive: true,
        confirm_mass_delete: false,
    }
}

fn want(pairs: &[(&str, &str)]) -> BTreeMap<String, Vec<u8>> {
    pairs
        .iter()
        .map(|(k, v)| (k.to_string(), v.as_bytes().to_vec()))
        .collect()
}

fn open_ix(dir: &Path) -> Index {
    Index::open(&dir.join(STATE_DIR).join("index.sqlite")).unwrap()
}

#[test]
fn full_listing_then_journal_then_pull() {
    let s = start();
    s.put("a.txt", b"alpha");
    s.put("docs/b.txt", b"bravo");
    s.put("docs/deep/c.txt", b"charlie");
    let out = tmpdir("out");
    let ix = open_ix(&out);
    let mut t = s.transport();

    let r = refresh(&ix, &mut t).unwrap();
    assert!(r.full);
    assert_eq!(ix.count(), 5, "three files and two folders");
    let rep = pull(&ix, &mut t, &out, &opts()).unwrap();
    assert_eq!((rep.fetched, rep.blocked.len()), (3, 0), "{rep:?}");
    assert_eq!(
        tree(&out),
        want(&[
            ("a.txt", "alpha"),
            ("docs/b.txt", "bravo"),
            ("docs/deep/c.txt", "charlie")
        ])
    );

    // a second pull is a no-op: nothing fetched, nothing changed in the log
    let a0 = ix.anchor();
    let r = refresh(&ix, &mut t).unwrap();
    assert!(!r.full && r.upserts == 0 && r.removed == 0, "{r:?}");
    let rep = pull(&ix, &mut t, &out, &opts()).unwrap();
    assert_eq!((rep.fetched, rep.unchanged), (0, 3));
    assert_eq!(ix.anchor(), a0);

    // another device: edit, add, move, delete (through the sealed ops API)
    let mut other = s.transport();
    let cur = other
        .stat(
            &ix.children(&ix.root().unwrap())
                .iter()
                .find(|i| i.name == "a.txt")
                .unwrap()
                .id,
        )
        .unwrap()
        .unwrap();
    other
        .put(
            &op(),
            "a.txt",
            &PutBase::Etag(cur.etag.clone()),
            &Hash::of(b"alpha2"),
            6,
            &mut &b"alpha2"[..],
        )
        .unwrap();
    s.put("new.txt", b"november");
    other.mkdir(&op(), "moved").unwrap();
    other.mv(&op(), "docs/b.txt", "moved/b2.txt", None).unwrap();
    other.delete(&op(), "docs/deep/c.txt", None, None).unwrap();

    let a1 = ix.anchor();
    let r = refresh(&ix, &mut t).unwrap();
    assert!(!r.full, "the journal, not a listing: {r:?}");
    let (ch, head) = ix.changes_since(a1).unwrap();
    assert!(
        ch.iter().any(|(_, k)| *k == ChangeKind::Delete),
        "the delete is in the feed"
    );
    assert!(head > a1);
    let rep = pull(&ix, &mut t, &out, &opts()).unwrap();
    assert_eq!(rep.blocked.len(), 0, "{rep:?}");
    assert_eq!(rep.moved, 1);
    assert_eq!(rep.removed, 1);
    assert_eq!(
        tree(&out),
        want(&[
            ("a.txt", "alpha2"),
            ("moved/b2.txt", "bravo"),
            ("new.txt", "november")
        ])
    );
}

#[test]
fn anchors_expire_and_resync_recovers() {
    let s = start();
    s.put("x.txt", b"x1");
    let out = tmpdir("out");
    let ix = open_ix(&out);
    let mut t = s.transport();
    refresh(&ix, &mut t).unwrap();
    let a = ix.anchor();
    assert!(
        ix.changes_since(a).unwrap().0.is_empty(),
        "nothing since now"
    );
    assert!(
        ix.changes_since(a + 5).is_none(),
        "an anchor from the future is unknown"
    );
    s.put("y.txt", b"y1");
    refresh(&ix, &mut t).unwrap();
    ix.compact(a + 1).unwrap();
    assert!(
        ix.changes_since(a).is_none(),
        "below the floor: expired, the system must re-enumerate"
    );

    // a lost position (new epoch, 410) is a full listing that drops what the server no longer has
    ix.set_meta("epoch", "999").unwrap();
    s.transport().delete(&op(), "x.txt", None, None).unwrap();
    let r = refresh(&ix, &mut t).unwrap();
    assert!(r.full && r.removed == 1, "{r:?}");
    assert_eq!(ix.count(), 1);
}

#[test]
fn pull_never_touches_what_it_did_not_write() {
    let s = start();
    s.put("keep.txt", b"server");
    s.put("edited.txt", b"v1");
    s.put("gone.txt", b"bye");
    let out = tmpdir("out");
    std::fs::write(out.join("keep.txt"), b"mine, not the server's").unwrap(); // untracked, different
    let ix = open_ix(&out);
    let mut t = s.transport();
    refresh(&ix, &mut t).unwrap();
    let rep = pull(&ix, &mut t, &out, &opts()).unwrap();
    assert_eq!(rep.fetched, 2);
    assert_eq!(
        rep.blocked,
        vec![("keep.txt".to_string(), "exists_untracked".to_string())]
    );
    assert_eq!(
        std::fs::read(out.join("keep.txt")).unwrap(),
        b"mine, not the server's"
    );

    // the person edits a mirrored file; the server edits it too, and deletes another one the person also edited
    std::fs::write(out.join("edited.txt"), b"local edit").unwrap();
    std::fs::write(out.join("gone.txt"), b"local edit of gone").unwrap();
    s.put("edited.txt", b"v2");
    s.transport().delete(&op(), "gone.txt", None, None).unwrap();
    refresh(&ix, &mut t).unwrap();
    let rep = pull(&ix, &mut t, &out, &opts()).unwrap();
    let why: BTreeMap<_, _> = rep.blocked.iter().cloned().collect();
    assert_eq!(
        why.get("edited.txt").map(String::as_str),
        Some("locally_modified")
    );
    assert_eq!(
        why.get("gone.txt").map(String::as_str),
        Some("kept_modified")
    );
    assert_eq!(
        std::fs::read(out.join("edited.txt")).unwrap(),
        b"local edit"
    );
    assert_eq!(
        std::fs::read(out.join("gone.txt")).unwrap(),
        b"local edit of gone"
    );
    assert!(
        !std::fs::read_dir(&out)
            .unwrap()
            .flatten()
            .any(|e| e.file_name().to_string_lossy().ends_with(".eri-part"))
    );
}

#[test]
fn the_command_line_pulls_with_the_token_from_the_environment() {
    let s = start();
    s.put("hello.txt", b"hi");
    let out = tmpdir("out");
    let o = std::process::Command::new(env!("CARGO_BIN_EXE_eri-files-sync"))
        .args([
            "pull",
            "--server",
            &s.base,
            "--space",
            "personal-alice",
            "--token-env",
            "ERI_TEST_TOKEN",
            "--dir",
        ])
        .arg(&out)
        .env("ERI_TEST_TOKEN", &s.token)
        .output()
        .unwrap();
    assert!(o.status.success(), "{}", String::from_utf8_lossy(&o.stderr));
    assert_eq!(tree(&out), want(&[("hello.txt", "hi")]));
    let o = std::process::Command::new(env!("CARGO_BIN_EXE_eri-files-sync"))
        .args([
            "pull",
            "--server",
            &s.base,
            "--space",
            "personal-alice",
            "--token-env",
            "ERI_TEST_TOKEN",
            "--dir",
        ])
        .arg(&out)
        .output()
        .unwrap();
    assert!(
        !o.status.success(),
        "a missing token variable is an error, never a prompt or a default"
    );
}

#[test]
fn an_empty_listing_never_wipes_a_small_mirror() {
    let s = start();
    s.put("a.txt", b"alpha");
    s.put("b.txt", b"beta");
    let out = tmpdir("out");
    let ix = open_ix(&out);
    let mut t = s.transport();
    refresh(&ix, &mut t).unwrap();
    assert_eq!(pull(&ix, &mut t, &out, &opts()).unwrap().fetched, 2);

    // the server now lists nothing (an outage, a wrong scope): two files are far below the old 50-file guard
    t.delete(&op(), "a.txt", None, None).unwrap();
    t.delete(&op(), "b.txt", None, None).unwrap();
    refresh(&ix, &mut t).unwrap();
    let rep = pull(&ix, &mut t, &out, &opts()).unwrap();
    assert!(rep.guard.is_some(), "an empty list waits for a person");
    assert_eq!(rep.removed, 0);
    assert_eq!(std::fs::read(out.join("a.txt")).unwrap(), b"alpha");
    assert_eq!(std::fs::read(out.join("b.txt")).unwrap(), b"beta");

    // a person who confirms gets the removal
    let mut o = opts();
    o.confirm_mass_delete = true;
    let rep = pull(&ix, &mut t, &out, &o).unwrap();
    assert_eq!(rep.removed, 2);
    assert!(!out.join("a.txt").exists());
}

#[test]
fn two_fetches_to_one_target_do_not_share_a_part_file() {
    use eri_files_sync::fetch::{fetch_to, part_path};
    let s = start();
    let data = vec![7u8; 300_000];
    s.put("big.bin", &data);
    let out = tmpdir("out");
    let ix = open_ix(&out);
    let mut t = s.transport();
    refresh(&ix, &mut t).unwrap();
    let it = ix
        .children(&ix.root().unwrap())
        .into_iter()
        .find(|i| i.name == "big.bin")
        .unwrap();
    let dest = out.join("big.bin");
    assert_ne!(
        part_path(&dest),
        part_path(&dest),
        "each call names its own part file"
    );
    assert!(part_path(&dest).to_string_lossy().ends_with(".eri-part"));
    let h: Vec<_> = (0..4)
        .map(|_| {
            let (mut tr, it, dest) = (s.transport(), it.clone(), dest.clone());
            std::thread::spawn(move || fetch_to(&mut tr, &it, &dest))
        })
        .collect();
    for j in h {
        j.join()
            .unwrap()
            .expect("every fetch verifies its own bytes");
    }
    assert_eq!(std::fs::read(&dest).unwrap(), data);
    assert!(
        !std::fs::read_dir(&out)
            .unwrap()
            .flatten()
            .any(|e| e.file_name().to_string_lossy().ends_with(".eri-part"))
    );
}

// SPDX-License-Identifier: MPL-2.0
//! The real `eri-sync` binary against the REAL `eri-files` server binary, on real directories:
//! convergence of two folders, conflicts, and the chaos the plan asks for (kill -9 of the server and of
//! the client in the middle of a sync, a connection cut mid-transfer, a vanished folder, a lost client
//! database, a mass delete, a full disk).
//!
//! The server binary is found next to the test binary (`target/<profile>/eri-files`) or in
//! `ERI_FILES_BIN`. Build it first: `cargo build -p eri-files-server` (`cargo test --workspace` does).
//! A missing binary FAILS the tests; it never skips them.

use std::collections::BTreeMap;
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::time::{Duration, Instant};

const SYNC: &str = env!("CARGO_BIN_EXE_eri-sync");

fn server_bin() -> PathBuf {
    if let Some(p) = std::env::var_os("ERI_FILES_BIN") {
        return PathBuf::from(p);
    }
    let mut p = std::env::current_exe().expect("exe");
    while p.pop() {
        let c = p.join("eri-files");
        if c.is_file() {
            return c;
        }
        if p.file_name().is_some_and(|n| n == "target") || p.parent().is_none() {
            break;
        }
    }
    panic!(
        "the eri-files server binary was not found next to the tests: run `cargo build -p eri-files-server` (or set ERI_FILES_BIN)"
    );
}

fn tmp(tag: &str) -> PathBuf {
    static N: AtomicUsize = AtomicUsize::new(0);
    let base = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir);
    let p = base.join(format!(
        "erisync-cli-{tag}-{}-{}",
        std::process::id(),
        N.fetch_add(1, Ordering::Relaxed)
    ));
    let _ = std::fs::remove_dir_all(&p); // a run that was killed leaves its directory behind, and pids repeat
    std::fs::create_dir_all(&p).expect("tmp");
    p
}

fn free_port() -> u16 {
    TcpListener::bind("127.0.0.1:0")
        .expect("port")
        .local_addr()
        .expect("addr")
        .port()
}

struct Server {
    vol: PathBuf,
    port: u16,
    child: Option<Child>,
    token: String,
}

impl Server {
    fn start() -> Server {
        let vol = tmp("vol");
        let port = free_port();
        let adm = |args: &[&str]| -> String {
            let o = Command::new(server_bin())
                .args(args)
                .env("ERI_FILES_VOLUMES", format!("main={}", vol.display()))
                .env("ERI_FILES_SCAN_INTERVAL", "0")
                .output()
                .expect("run admin");
            assert!(
                o.status.success(),
                "{args:?}: {}",
                String::from_utf8_lossy(&o.stderr)
            );
            String::from_utf8_lossy(&o.stdout).trim().to_owned()
        };
        adm(&["space-add", "--name", "docs", "--scope", "alice"]);
        let token = adm(&["device-add", "--name", "test", "--scope", "alice"]);
        let mut s = Server {
            vol,
            port,
            child: None,
            token,
        };
        s.up();
        s
    }

    fn up(&mut self) {
        let c = Command::new(server_bin())
            .arg("serve")
            .env("ERI_FILES_VOLUMES", format!("main={}", self.vol.display()))
            .env("ERI_FILES_LISTEN", format!("127.0.0.1:{}", self.port))
            .env("ERI_FILES_SCAN_INTERVAL", "0")
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .expect("spawn server");
        self.child = Some(c);
        let t = Instant::now();
        while TcpStream::connect(("127.0.0.1", self.port)).is_err() {
            assert!(
                t.elapsed() < Duration::from_secs(20),
                "the server did not come up"
            );
            std::thread::sleep(Duration::from_millis(50));
        }
    }

    fn kill9(&mut self) {
        if let Some(mut c) = self.child.take() {
            let _ = c.kill();
            let _ = c.wait();
        }
    }

    fn url(&self) -> String {
        format!("http://127.0.0.1:{}", self.port)
    }

    /// What the server holds: path -> (is_dir, bytes hash), read from its tree on disk.
    fn tree(&self) -> BTreeMap<String, Option<Vec<u8>>> {
        walk(&self.vol.join("spaces").join("docs"))
    }
}

impl Drop for Server {
    fn drop(&mut self) {
        self.kill9();
        let _ = std::fs::remove_dir_all(&self.vol);
    }
}

fn walk(root: &Path) -> BTreeMap<String, Option<Vec<u8>>> {
    let mut out = BTreeMap::new();
    let mut stack = vec![PathBuf::new()];
    while let Some(rel) = stack.pop() {
        let Ok(rd) = std::fs::read_dir(root.join(&rel)) else {
            continue;
        };
        for e in rd.flatten() {
            let name = e.file_name().to_string_lossy().into_owned();
            if name == ".eri-sync" || name == ".eri-root" || name.ends_with(".eri-part") {
                continue;
            }
            let r = rel.join(&name);
            let key = r.to_string_lossy().into_owned();
            if e.path().is_dir() {
                out.insert(key, None);
                stack.push(r);
            } else {
                out.insert(key, Some(std::fs::read(e.path()).unwrap_or_default()));
            }
        }
    }
    out
}

struct Folder {
    dir: PathBuf,
}

impl Folder {
    fn new(s: &Server, adopt: bool) -> Folder {
        let dir = tmp("folder");
        let tokf = tmp("token").join("t");
        std::fs::write(&tokf, &s.token).unwrap();
        let mut args = vec![
            "init".to_owned(),
            "--dir".into(),
            dir.display().to_string(),
            "--url".into(),
            s.url(),
            "--space".into(),
            "docs".into(),
            "--token-file".into(),
            tokf.display().to_string(),
            "--device".into(),
            "dev".into(),
        ];
        if adopt {
            args.push("--adopt".into());
        }
        let o = Command::new(SYNC).args(&args).output().unwrap();
        assert!(o.status.success(), "{}", String::from_utf8_lossy(&o.stderr));
        Folder { dir }
    }

    fn write(&self, p: &str, d: &str) {
        let f = self.dir.join(p);
        std::fs::create_dir_all(f.parent().unwrap()).unwrap();
        std::fs::write(f, d).unwrap();
        // older than the "still being written" window, so the next scan reads it
        let old = std::time::SystemTime::now() - Duration::from_secs(60);
        let _ = File_set_mtime(&self.dir.join(p), old);
    }

    fn once(&self, extra: &[&str]) -> (i32, String) {
        let o = Command::new(SYNC)
            .args(["once", "--dir", &self.dir.display().to_string()])
            .args(extra)
            .output()
            .unwrap();
        (
            o.status.code().unwrap_or(-1),
            format!(
                "{}{}",
                String::from_utf8_lossy(&o.stdout),
                String::from_utf8_lossy(&o.stderr)
            ),
        )
    }

    fn until_synced(&self) {
        for i in 0..30 {
            let (c, out) = self.once(&[]);
            if std::env::var("ERI_SYNC_TEST_TRACE").is_ok() {
                eprintln!("once -> {c}: {}", out.trim());
            }
            if c == 0 {
                return;
            }
            assert!(i < 29, "never converged: code {c}: {out}");
            std::thread::sleep(Duration::from_millis(100));
        }
    }

    fn tree(&self) -> BTreeMap<String, Option<Vec<u8>>> {
        walk(&self.dir)
    }
}

impl Drop for Folder {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

#[allow(non_snake_case)]
fn File_set_mtime(p: &Path, t: std::time::SystemTime) -> std::io::Result<()> {
    std::fs::File::options()
        .write(true)
        .open(p)?
        .set_modified(t)
}

#[test]
fn two_folders_converge_and_keep_both_edits() {
    let s = Server::start();
    let a = Folder::new(&s, true);
    for i in 0..30 {
        a.write(
            &format!("docs/y{}/f{i}.txt", i % 4),
            &format!("content {i}"),
        );
    }
    a.write("top.txt", "top");
    a.until_synced();
    assert_eq!(s.tree(), a.tree(), "the server holds what A had");
    let b = Folder::new(&s, false);
    b.until_synced();
    assert_eq!(a.tree(), b.tree(), "B received everything");
    // an edit and a rename, on different sides: no conflict
    a.write("top.txt", "top edited");
    std::fs::rename(b.dir.join("docs/y1"), b.dir.join("docs/renamed")).unwrap();
    a.until_synced();
    b.until_synced();
    a.until_synced();
    assert_eq!(a.tree(), b.tree());
    assert_eq!(s.tree(), a.tree());
    assert!(
        a.tree().keys().all(|k| !k.contains("conflict")),
        "an edit and a rename are not a conflict: {:?}",
        a.tree().keys().collect::<Vec<_>>()
    );
    assert_eq!(a.tree().get("top.txt"), Some(&Some(b"top edited".to_vec())));
    assert!(a.tree().contains_key("docs/renamed/f1.txt"));
    // the same file edited in both: one wins the name, the other is a conflict COPY, no byte is lost
    a.write("top.txt", "from A");
    b.write("top.txt", "from B");
    a.until_synced();
    b.until_synced();
    a.until_synced();
    let t = a.tree();
    let all: Vec<&Vec<u8>> = t.values().flatten().collect();
    assert!(
        all.contains(&&b"from A".to_vec()) && all.contains(&&b"from B".to_vec()),
        "both edits survive: {:?}",
        t.keys().collect::<Vec<_>>()
    );
    assert_eq!(t.keys().filter(|k| k.contains("conflict")).count(), 1);
    assert_eq!(a.tree(), b.tree());
}

#[test]
fn a_missing_sentinel_does_nothing_and_deletes_nothing() {
    let s = Server::start();
    let a = Folder::new(&s, true);
    a.write("keep.txt", "k");
    a.until_synced();
    std::fs::remove_file(a.dir.join(".eri-root")).unwrap();
    std::fs::remove_file(a.dir.join("keep.txt")).unwrap(); // an unmounted volume looks like an emptied folder
    let (code, _) = a.once(&[]);
    assert_eq!(code, 3);
    assert!(
        s.tree().contains_key("keep.txt"),
        "the server kept the file"
    );
}

#[test]
fn a_mass_delete_stops_and_asks() {
    let s = Server::start();
    let a = Folder::new(&s, true);
    for i in 0..80 {
        a.write(&format!("many/f{i}.txt"), &format!("x{i}"));
    }
    a.until_synced();
    std::fs::remove_dir_all(a.dir.join("many")).unwrap();
    let (code, out) = a.once(&[]);
    assert_eq!(code, 5, "{out}");
    assert_eq!(
        s.tree().keys().filter(|k| k.starts_with("many/")).count(),
        80,
        "nothing was deleted on the server"
    );
    let d = mass_digest(&a);
    let (code, out) = a.once(&[&format!("--confirm-mass-delete={d}")]);
    assert_eq!(code, 0, "{out}");
    assert!(
        !s.tree().keys().any(|k| k.starts_with("many/f")),
        "after confirmation the files went (to the server's trash)"
    );
}

/// The digest of the set held now, as the shell reads it from `status.json`.
fn mass_digest(f: &Folder) -> String {
    let st = status_json(f);
    assert_eq!(st["state"], "needs_confirmation", "{st}");
    assert_eq!(st["reason"], "mass_delete_held", "{st}");
    st["mass_delete"]["digest"]
        .as_str()
        .expect("a digest")
        .to_owned()
}

fn files_at_top(t: &BTreeMap<String, Option<Vec<u8>>>) -> usize {
    t.iter()
        .filter(|(k, v)| v.is_some() && !k.contains('/'))
        .count()
}

/// A folder of `n` synced files `f00000.txt`...
fn synced_folder(s: &Server, n: usize) -> Folder {
    let a = Folder::new(s, true);
    for i in 0..n {
        a.write(&format!("f{i:05}.txt"), &format!("file {i}"));
    }
    a.until_synced();
    assert_eq!(files_at_top(&s.tree()), n);
    a
}

fn delete_files(f: &Folder, from: usize, to: usize) {
    for i in from..to {
        std::fs::remove_file(f.dir.join(format!("f{i:05}.txt"))).unwrap();
    }
}

#[test]
fn the_guard_holds_a_tenth_of_nothing_but_more_than_ten_and_a_fifth_or_more_than_two_hundred() {
    // (files, deleted in one go, held?). `ERI_SYNC_TEST_BIG=1` adds 10,000 files with 2,000 deleted (slow).
    let mut cases = vec![
        (10, 10, false),
        (40, 40, true),
        (40, 20, true),
        (300, 300, true),
        (300, 20, false),
        (1200, 230, true),
    ];
    if std::env::var_os("ERI_SYNC_TEST_BIG").is_some() {
        cases.push((10_000, 2_000, true));
    }
    for (n, dels, held) in cases {
        let s = Server::start();
        let a = synced_folder(&s, n);
        delete_files(&a, 0, dels);
        let (code, out) = a.once(&[]);
        let left = files_at_top(&s.tree());
        if held {
            assert_eq!(code, 5, "{n}/{dels}: {out}");
            assert_eq!(left, n, "{n}/{dels}: the server keeps everything");
            let st = status_json(&a);
            let m = &st["mass_delete"];
            assert_eq!(m["count"], dels, "{st}");
            assert_eq!(m["on_server"], dels);
            assert_eq!(m["here"], 0);
            assert_eq!(m["known"], n);
            assert_eq!(m["percent"], dels * 100 / n);
            assert_eq!(m["paths"].as_array().unwrap().len(), dels.min(50));
            assert_eq!(m["more"], dels - dels.min(50));
            assert_eq!(m["digest"].as_str().unwrap().len(), 16);
        } else {
            assert_eq!(code, 0, "{n}/{dels}: {out}");
            assert_eq!(left, n - dels);
            assert!(status_json(&a).get("mass_delete").is_none());
        }
    }
}

#[test]
fn a_set_another_device_deleted_on_the_server_is_held_here_and_restore_sends_it_back() {
    let s = Server::start();
    let a = synced_folder(&s, 40);
    let b = Folder::new(&s, false);
    b.until_synced();
    let before = a.tree();
    // B deletes half and confirms its own set: the server follows
    delete_files(&b, 0, 20);
    assert_eq!(b.once(&[]).0, 5);
    let d = mass_digest(&b);
    assert_eq!(b.once(&[&format!("--confirm-mass-delete={d}")]).0, 0);
    assert_eq!(files_at_top(&s.tree()), 20);
    // A sees 20 deletions coming from the server: held, nothing goes to its trash
    assert_eq!(a.once(&[]).0, 5);
    let st = status_json(&a);
    assert_eq!(st["mass_delete"]["here"], 20, "{st}");
    assert_eq!(st["mass_delete"]["on_server"], 0);
    assert_eq!(a.tree(), before);
    // restore on A: the files go back to the server, A is untouched, and B gets them again
    let d = mass_digest(&a);
    let (code, out) = a.once(&[&format!("--restore-mass-delete={d}")]);
    assert_eq!(code, 0, "{out}");
    assert_eq!(a.tree(), before);
    assert_eq!(files_at_top(&s.tree()), 40);
    let st = status_json(&a);
    assert!(st["quarantined"].as_array().unwrap().is_empty(), "{st}");
    b.until_synced();
    assert_eq!(files_at_top(&b.tree()), 40);
}

#[test]
fn only_the_digest_of_the_set_held_confirms_or_restores_it() {
    let s = Server::start();
    let a = synced_folder(&s, 40);
    let before = a.tree();
    delete_files(&a, 0, 20);
    let (code, _) = a.once(&[]);
    assert_eq!(code, 5);
    let d1 = mass_digest(&a);
    // a yes without the set's digest is refused outright
    let (code, out) = a.once(&["--confirm-mass-delete"]);
    assert_eq!(code, 1, "{out}");
    assert!(out.contains("needs the digest"), "{out}");
    // a digest of another set answers nothing
    let (code, out) = a.once(&["--confirm-mass-delete=0123456789abcdef"]);
    assert_eq!(code, 8, "{out}");
    assert_eq!(status_json(&a)["mass_delete_answer"]["result"], "stale");
    assert_eq!(files_at_top(&s.tree()), 40);
    // the set grows while the person looks: the digest they saw no longer applies
    delete_files(&a, 20, 21);
    let (code, out) = a.once(&["--confirm-mass-delete", &d1]);
    assert_eq!(code, 8, "{out}");
    assert_eq!(files_at_top(&s.tree()), 40, "nothing of the grown set went");
    let d2 = mass_digest(&a);
    assert_ne!(d1, d2);
    assert_eq!(status_json(&a)["mass_delete"]["count"], 21);
    // restore: the files come back from the server, with their bytes
    let (code, out) = a.once(&[&format!("--restore-mass-delete={d2}")]);
    assert_eq!(code, 0, "{out}");
    assert_eq!(a.tree(), before);
    let st = status_json(&a);
    assert_eq!(st["state"], "idle", "{st}");
    assert_eq!(st["mass_delete_answer"]["result"], "applied");
    assert_eq!(st["mass_delete_answer"]["action"], "restore");
    assert!(st.get("mass_delete").is_none() && st.get("reason").is_none());
    // and a yes for the set held applies exactly it
    delete_files(&a, 0, 30);
    assert_eq!(a.once(&[]).0, 5);
    let d3 = mass_digest(&a);
    let (code, out) = a.once(&[&format!("--confirm-mass-delete={d3}")]);
    assert_eq!(code, 0, "{out}");
    assert_eq!(files_at_top(&s.tree()), 10);
    // an answer is for `once`; a watch would carry it into every later pass
    let o = Command::new(SYNC)
        .args([
            "watch",
            "--dir",
            &a.dir.display().to_string(),
            "--confirm-mass-delete",
            &d3,
        ])
        .output()
        .unwrap();
    assert_eq!(o.status.code(), Some(1));
}

#[test]
fn a_lost_client_database_never_resurrects_a_deleted_file() {
    let s = Server::start();
    let a = Folder::new(&s, true);
    a.write("gone.txt", "was synced");
    a.write("stays.txt", "stays");
    a.until_synced();
    let b = Folder::new(&s, false);
    b.until_synced();
    std::fs::remove_file(b.dir.join("gone.txt")).unwrap();
    b.until_synced();
    assert!(!s.tree().contains_key("gone.txt"));
    // A loses its database (reinstall): it still holds gone.txt, unchanged
    std::fs::remove_dir_all(a.dir.join(".eri-sync/state.sqlite-wal")).ok();
    for f in ["state.sqlite", "state.sqlite-wal", "state.sqlite-shm"] {
        let _ = std::fs::remove_file(a.dir.join(".eri-sync").join(f));
    }
    a.until_synced();
    assert!(
        !s.tree().contains_key("gone.txt"),
        "the server must not get the deleted file back"
    );
    assert!(
        a.dir.join("gone.txt").exists(),
        "and the local file is not deleted either (it is quarantined)"
    );
    let (_, status) = Command::new(SYNC)
        .args(["status", "--dir", &a.dir.display().to_string()])
        .output()
        .map(|o| (o.status, String::from_utf8_lossy(&o.stdout).into_owned()))
        .unwrap();
    assert!(status.contains("quarantined gone.txt"), "{status}");
    // a person releases it: the shell no longer counts it as waiting
    let (ok, out) = release(&a, "gone.txt");
    assert!(ok, "{out}");
    let (_, out) = a.once(&[]);
    assert!(out.contains("quarantined=0"), "{out}");
    let q = status_json(&a)["quarantined"]
        .as_array()
        .cloned()
        .unwrap_or_default();
    assert!(q.is_empty(), "{q:?}");
}

#[test]
fn kill_9_of_the_server_and_of_the_client_in_the_middle_of_a_sync() {
    let mut s = Server::start();
    let a = Folder::new(&s, true);
    for i in 0..400 {
        a.write(
            &format!("d{}/file{i}.bin", i % 9),
            &format!("{i}-{}", "x".repeat(2000)),
        );
    }
    // 1. the client is killed while it uploads, three times
    for delay in [150, 300, 500] {
        let mut c = Command::new(SYNC)
            .args(["once", "--dir", &a.dir.display().to_string()])
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .unwrap();
        std::thread::sleep(Duration::from_millis(delay));
        let _ = c.kill();
        let _ = c.wait();
    }
    // 2. the server is killed while it is being filled, then comes back on the same volume
    let mut c = Command::new(SYNC)
        .args(["once", "--dir", &a.dir.display().to_string()])
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .unwrap();
    std::thread::sleep(Duration::from_millis(300));
    s.kill9();
    let _ = c.wait();
    s.up();
    a.until_synced();
    assert_eq!(
        s.tree(),
        a.tree(),
        "after the kills the server holds exactly the folder: no partial file, none lost"
    );
    let b = Folder::new(&s, false);
    b.until_synced();
    assert_eq!(b.tree(), a.tree());
}

/// A relay that cuts every connection after `limit` bytes of the answer (and once per `every`).
fn flaky_proxy(target: u16, limit: usize, stop: Arc<AtomicBool>) -> u16 {
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = l.local_addr().unwrap().port();
    l.set_nonblocking(true).unwrap();
    std::thread::spawn(move || {
        let n = AtomicUsize::new(0);
        while !stop.load(Ordering::Relaxed) {
            let Ok((mut c, _)) = l.accept() else {
                std::thread::sleep(Duration::from_millis(5));
                continue;
            };
            let cut = (n
                .fetch_add(1, Ordering::Relaxed)
                .wrapping_mul(2_654_435_761)
                >> 7)
                .is_multiple_of(3);
            let Ok(mut up) = TcpStream::connect(("127.0.0.1", target)) else {
                continue;
            };
            let (mut c2, mut up2) = (c.try_clone().unwrap(), up.try_clone().unwrap());
            std::thread::spawn(move || {
                let _ = std::io::copy(&mut c2, &mut up2);
            });
            std::thread::spawn(move || {
                let mut buf = [0u8; 4096];
                let mut sent = 0usize;
                while let Ok(k) = up.read(&mut buf) {
                    if k == 0 {
                        break;
                    }
                    let take = if cut {
                        k.min(limit.saturating_sub(sent))
                    } else {
                        k
                    };
                    if c.write_all(&buf[..take]).is_err() || (cut && sent + take >= limit) {
                        let _ = c.shutdown(std::net::Shutdown::Both);
                        break;
                    }
                    sent += take;
                }
                // the server is done (or the cut happened): the client must see the end of the stream
                let _ = c.shutdown(std::net::Shutdown::Both);
            });
        }
    });
    port
}

#[test]
fn a_connection_cut_in_the_middle_of_transfers_loses_nothing() {
    let s = Server::start();
    let a = Folder::new(&s, true);
    for i in 0..40 {
        a.write(&format!("c/f{i}.txt"), &format!("{i}-{}", "y".repeat(5000)));
    }
    a.until_synced();
    let stop = Arc::new(AtomicBool::new(false));
    let p = flaky_proxy(s.port, 600, stop.clone());
    let b = Folder::new(&s, false);
    // point B at the flaky relay
    let cfg = b.dir.join(".eri-sync/config.json");
    let t = std::fs::read_to_string(&cfg)
        .unwrap()
        .replace(&s.url(), &format!("http://127.0.0.1:{p}"));
    std::fs::write(&cfg, t).unwrap();
    b.until_synced();
    stop.store(true, Ordering::Relaxed);
    assert_eq!(
        a.tree(),
        b.tree(),
        "every file arrived whole although a third of the connections were cut"
    );
}

#[test]
fn a_space_that_is_not_visible_ends_the_sync_and_deletes_nothing() {
    let s = Server::start();
    let a = Folder::new(&s, true);
    a.write("keep.txt", "k");
    a.until_synced();
    // the device loses the space (a revoked share looks like a space that does not exist for it)
    let cfg = a.dir.join(".eri-sync/config.json");
    let t = std::fs::read_to_string(&cfg)
        .unwrap()
        .replace("\"space\": \"docs\"", "\"space\": \"gone\"");
    std::fs::write(&cfg, t).unwrap();
    std::fs::remove_file(a.dir.join("keep.txt")).unwrap();
    let (code, out) = a.once(&[]);
    assert_eq!(code, 4, "{out}");
    assert!(
        s.tree().contains_key("keep.txt"),
        "nothing was deleted on the server"
    );
}

fn status_json(f: &Folder) -> serde_json::Value {
    let o = Command::new(SYNC)
        .args(["status", "--json", "--dir", &f.dir.display().to_string()])
        .output()
        .unwrap();
    assert!(o.status.success(), "{}", String::from_utf8_lossy(&o.stderr));
    serde_json::from_slice(&o.stdout).expect("status json")
}

#[test]
fn the_status_file_tells_the_shell_what_is_going_on_and_offline_work_is_kept() {
    let mut s = Server::start();
    let f = Folder::new(&s, true);
    assert_eq!(status_json(&f)["state"], "never");
    f.write("notes/a.txt", "alpha");
    f.until_synced();
    let st = status_json(&f);
    assert_eq!(st["state"], "idle");
    assert_eq!(st["version"], 1);
    assert!(st["last_in_step"].as_i64().unwrap_or(0) > 0);
    assert_eq!(st["pending_ops"], 0);

    // the server goes away; a file is saved meanwhile: the pass says "offline", nothing is lost or dropped
    s.kill9();
    f.write("notes/b.txt", "bravo (written offline)");
    let (code, _) = f.once(&[]);
    assert_eq!(code, 2);
    let st = status_json(&f);
    assert_eq!(st["state"], "offline");
    assert!(
        st["last_in_step"].as_i64().unwrap_or(0) > 0,
        "the last good time survives an offline pass"
    );
    assert!(f.dir.join("notes/b.txt").exists());

    // it comes back (same address): the same work finishes and both sides agree
    s.up();
    f.until_synced();
    assert_eq!(status_json(&f)["state"], "idle");
    assert_eq!(
        s.tree().get("notes/b.txt"),
        Some(&Some(b"bravo (written offline)".to_vec()))
    );
}

#[test]
fn a_big_file_is_sent_in_pieces_by_the_command_and_arrives_whole() {
    let s = Server::start();
    let f = Folder::new(&s, true);
    // more than the resumable threshold (8 MiB), so the real command goes through /uploads
    let big: Vec<u8> = (0..9_000_000u32).map(|i| (i % 253) as u8).collect();
    let p = f.dir.join("big/data.bin");
    std::fs::create_dir_all(p.parent().unwrap()).unwrap();
    std::fs::write(&p, &big).unwrap();
    let _ = File_set_mtime(&p, std::time::SystemTime::now() - Duration::from_secs(60));
    f.until_synced();
    assert_eq!(s.tree().get("big/data.bin"), Some(&Some(big)));
    let left = std::fs::read_dir(f.dir.join(".eri-sync").join("uploads"))
        .map(|d| d.count())
        .unwrap_or(0);
    assert_eq!(left, 0, "no upload session is left behind");
}

/// `watch` with the system's file events: an edit reaches the server long before the (deliberately huge) interval.
#[cfg(target_os = "macos")]
#[test]
fn watch_wakes_on_a_file_event_long_before_the_interval() {
    let s = Server::start();
    let f = Folder::new(&s, true);
    f.until_synced();
    let mut child = Command::new(SYNC)
        .args([
            "watch",
            "--interval",
            "600",
            "--dir",
            &f.dir.display().to_string(),
        ])
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .unwrap();
    std::thread::sleep(Duration::from_secs(4)); // the first pass, then it sleeps for 10 minutes unless woken
    f.write("woken/x.txt", "an event, not a timer");
    let t = Instant::now();
    let mut ok = false;
    while t.elapsed() < Duration::from_secs(40) {
        if s.tree().get("woken/x.txt") == Some(&Some(b"an event, not a timer".to_vec())) {
            ok = true;
            break;
        }
        std::thread::sleep(Duration::from_millis(250));
    }
    let _ = child.kill();
    let _ = child.wait();
    assert!(
        ok,
        "the edit never reached the server: FSEvents did not wake the loop"
    );
}

#[test]
fn two_passes_on_one_folder_never_run_together() {
    let s = Server::start();
    let f = Folder::new(&s, true);
    f.write("a.txt", "alpha");
    f.until_synced();
    // somebody (another eri-sync, the app) is in the middle of a pass: the lock is theirs
    let held = eri_sync_fs::app::pass_lock(&f.dir.join(".eri-sync")).expect("first lock");
    let (code, out) = f.once(&[]);
    assert_eq!(code, 1, "{out}");
    assert!(out.contains("already working"), "{out}");
    // `release` waits for its turn as well
    let o = Command::new(SYNC)
        .args(["release", "--dir", &f.dir.display().to_string(), "a.txt"])
        .output()
        .unwrap();
    assert!(!o.status.success());
    drop(held); // the lock is the file's: freeing it (or a killed owner) lets the next pass in
    let (code, out) = f.once(&[]);
    assert_eq!(code, 0, "{out}");
}

#[test]
fn partial_downloads_and_system_files_stay_home_and_the_finished_file_goes_up() {
    let s = Server::start();
    let f = Folder::new(&s, true);
    f.write("movie.mkv.crdownload", "half a movie");
    f.write(".DS_Store", "finder");
    f.write("~$budget.xlsx", "lock");
    f.write("report.pdf", "the report");
    f.until_synced();
    let t = s.tree();
    assert_eq!(t.get("report.pdf"), Some(&Some(b"the report".to_vec())));
    for hidden in ["movie.mkv.crdownload", ".DS_Store", "~$budget.xlsx"] {
        assert!(!t.contains_key(hidden), "{hidden} must not be uploaded");
    }
    assert_eq!(
        status_json(&f)["quarantined"].as_array().map(Vec::len),
        Some(0)
    );
    // the download finishes: the browser renames it to its final name, and from then on it is an ordinary new file
    std::fs::rename(f.dir.join("movie.mkv.crdownload"), f.dir.join("movie.mkv")).unwrap();
    f.until_synced();
    assert_eq!(
        s.tree().get("movie.mkv"),
        Some(&Some(b"half a movie".to_vec()))
    );
    // a second device gets the real files and none of the ignored ones
    let g = Folder::new(&s, false);
    g.until_synced();
    assert!(!g.tree().contains_key("movie.mkv.crdownload") && g.tree().contains_key("report.pdf"));
}

#[test]
fn a_file_still_being_written_waits_and_goes_up_once_it_has_been_quiet() {
    let s = Server::start();
    let f = Folder::new(&s, true);
    std::fs::write(f.dir.join("big.iso"), "still arriving").unwrap(); // mtime: now
    let (code, _) = f.once(&[]);
    assert_eq!(code, 2, "not in step yet: the file is still warm");
    assert!(!s.tree().contains_key("big.iso"));
    let _ = File_set_mtime(
        &f.dir.join("big.iso"),
        std::time::SystemTime::now() - Duration::from_secs(120),
    );
    f.until_synced();
    assert_eq!(
        s.tree().get("big.iso"),
        Some(&Some(b"still arriving".to_vec()))
    );
}

#[test]
fn state_outside_the_folder_leaves_nothing_of_ours_in_it_and_a_recreated_folder_waits_for_rebind() {
    let s = Server::start();
    let dir = tmp("ext-folder");
    let state = tmp("ext-state");
    let tokf = tmp("ext-token").join("t");
    std::fs::write(&tokf, &s.token).unwrap();
    let sync = |args: &[&str]| {
        let o = Command::new(SYNC)
            .args(args)
            .args(["--dir", &dir.display().to_string()])
            .args(["--state-dir", &state.display().to_string()])
            .output()
            .unwrap();
        (
            o.status.code().unwrap_or(-1),
            format!(
                "{}{}",
                String::from_utf8_lossy(&o.stdout),
                String::from_utf8_lossy(&o.stderr)
            ),
        )
    };
    let (c, out) = sync(&[
        "init",
        "--url",
        &s.url(),
        "--space",
        "docs",
        "--token-file",
        &tokf.display().to_string(),
        "--device",
        "phone",
        "--adopt",
    ]);
    assert_eq!(c, 0, "{out}");
    std::fs::write(dir.join("a.txt"), "alpha").unwrap();
    let _ = File_set_mtime(
        &dir.join("a.txt"),
        std::time::SystemTime::now() - Duration::from_secs(60),
    );
    let mut synced = false;
    for _ in 0..30 {
        if sync(&["once"]).0 == 0 {
            synced = true;
            break;
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    assert!(synced);
    assert_eq!(s.tree().get("a.txt"), Some(&Some(b"alpha".to_vec())));
    // nothing of ours among the user's files
    let names: Vec<String> = std::fs::read_dir(&dir)
        .unwrap()
        .flatten()
        .map(|e| e.file_name().to_string_lossy().into_owned())
        .collect();
    assert_eq!(
        names,
        ["a.txt"],
        "no sentinel, no state folder in the synced folder"
    );
    assert!(state.join("state.sqlite").exists() && state.join("status.json").exists());
    let (c, out) = sync(&["status", "--json"]);
    assert_eq!(c, 0);
    assert!(out.contains("\"idle\""), "{out}");
    // the folder is deleted and made again (another inode): the sync does nothing until a person says it is the folder
    // (the old one is kept aside until the new one exists, so the system cannot hand the new folder the old one's inode)
    let aside = dir.with_extension("aside");
    std::fs::rename(&dir, &aside).unwrap();
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::remove_dir_all(&aside).unwrap();
    // (restored from a backup: the same file is there again)
    std::fs::write(dir.join("a.txt"), "alpha").unwrap();
    let _ = File_set_mtime(
        &dir.join("a.txt"),
        std::time::SystemTime::now() - Duration::from_secs(60),
    );
    let (c, out) = sync(&["once"]);
    assert_eq!(c, 3, "root_missing: {out}");
    assert!(
        s.tree().contains_key("a.txt"),
        "nothing was deleted on the server"
    );
    let (c, out) = sync(&["rebind"]);
    assert_eq!(c, 0, "{out}");
    let mut synced = false;
    for _ in 0..30 {
        if sync(&["once"]).0 == 0 {
            synced = true;
            break;
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    assert!(synced);
    // rebound, it is the folder again, and the file is still in step on both sides
    assert_eq!(std::fs::read(dir.join("a.txt")).unwrap(), b"alpha");
    assert_eq!(s.tree().get("a.txt"), Some(&Some(b"alpha".to_vec())));
    let _ = std::fs::remove_dir_all(&dir);
    let _ = std::fs::remove_dir_all(&state);
}

#[test]
fn a_token_from_the_keychain_is_used_and_never_written_back_into_the_file() {
    use std::os::unix::fs::PermissionsExt;
    let s = Server::start();
    let work = tmp("kc");
    // a stand-in for /usr/bin/security that knows the one account
    let sec = work.join("security");
    std::fs::write(
        &sec,
        format!(
            "#!/bin/sh\nwhile [ $# -gt 0 ]; do [ \"$1\" = -a ] && a=\"$2\"; shift; done\n[ \"$a\" = sync-1 ] && echo '{}' && exit 0\nexit 44\n",
            s.token
        ),
    )
    .unwrap();
    std::fs::set_permissions(&sec, std::fs::Permissions::from_mode(0o755)).unwrap();
    let dir = work.join("folder");
    let o = Command::new(SYNC)
        .args(["init", "--dir"])
        .arg(&dir)
        .args([
            "--url",
            &s.url(),
            "--space",
            "docs",
            "--device",
            "dev",
            "--adopt",
        ])
        .args(["--token-keychain-account", "sync-1"])
        .env("ERI_SYNC_SECURITY_BIN", &sec)
        .output()
        .unwrap();
    assert!(o.status.success(), "{}", String::from_utf8_lossy(&o.stderr));
    let f = Folder { dir: dir.clone() };
    f.write("a.txt", "from the keychain");
    for i in 0..30 {
        let o = Command::new(SYNC)
            .args(["once", "--dir"])
            .arg(&dir)
            .env("ERI_SYNC_SECURITY_BIN", &sec)
            .output()
            .unwrap();
        if o.status.code() == Some(0) {
            break;
        }
        assert!(
            i < 29,
            "never converged: {}",
            String::from_utf8_lossy(&o.stderr)
        );
        std::thread::sleep(Duration::from_millis(100));
    }
    assert_eq!(
        s.tree(),
        f.tree(),
        "the server accepted the token the Keychain gave"
    );
    // the first sync cleared `first_sync` by saving the configuration again: the token must not have come back into it
    let cfg = std::fs::read_to_string(dir.join(".eri-sync/config.json")).unwrap();
    assert!(!cfg.contains(&s.token), "{cfg}");
    assert!(cfg.contains("\"first_sync\": false"), "{cfg}");
    assert!(cfg.contains("sync-1"), "{cfg}");
    let _ = std::fs::remove_dir_all(&work);
}

#[test]
fn one_folder_of_a_space_syncs_alone_and_a_file_moved_out_of_it_is_not_a_deletion() {
    let s = Server::start();
    let a = Folder::new(&s, true); // the whole space
    a.write("Downloads/x.txt", "x");
    a.write("Downloads/sub/z.txt", "z");
    a.write("Other/y.txt", "y");
    a.until_synced();
    // a device that syncs only Downloads
    let dir = tmp("one-folder");
    let tokf = tmp("one-folder-token").join("t");
    std::fs::write(&tokf, &s.token).unwrap();
    let o = Command::new(SYNC)
        .args([
            "init",
            "--dir",
            &dir.display().to_string(),
            "--url",
            &s.url(),
            "--space",
            "docs",
        ])
        .args([
            "--token-file",
            &tokf.display().to_string(),
            "--device",
            "phone",
            "--folder",
            "/Downloads/",
        ])
        .output()
        .unwrap();
    assert!(o.status.success(), "{}", String::from_utf8_lossy(&o.stderr));
    let b = Folder { dir };
    b.until_synced();
    let keys: Vec<String> = b.tree().keys().cloned().collect();
    assert_eq!(
        keys,
        ["sub", "sub/z.txt", "x.txt"],
        "only the folder came down"
    );
    // what it writes lands in the folder, not at the root of the space
    b.write("new.txt", "fresh");
    b.until_synced();
    assert_eq!(
        s.tree().get("Downloads/new.txt"),
        Some(&Some(b"fresh".to_vec()))
    );
    assert!(!s.tree().contains_key("new.txt"));
    // somebody files x.txt away (moved out of Downloads, alive in Other): it leaves this device, the server keeps it
    std::fs::rename(a.dir.join("Downloads/x.txt"), a.dir.join("Other/x.txt")).unwrap();
    a.until_synced();
    b.until_synced();
    assert!(!b.dir.join("x.txt").exists(), "it left the folder");
    assert_eq!(
        s.tree().get("Other/x.txt"),
        Some(&Some(b"x".to_vec())),
        "and it is alive elsewhere"
    );
    assert!(b.dir.join("sub/z.txt").exists() && b.dir.join("new.txt").exists());
    // a change elsewhere in the space is none of this device's business
    a.write("Other/more.txt", "more");
    a.until_synced();
    b.until_synced();
    assert!(!b.dir.join("more.txt").exists());
    // a folder that does not exist is refused at setup
    let o = Command::new(SYNC)
        .args([
            "init",
            "--dir",
            &tmp("nofolder").display().to_string(),
            "--url",
            &s.url(),
            "--space",
            "docs",
        ])
        .args([
            "--token-file",
            &tokf.display().to_string(),
            "--folder",
            "Nope",
        ])
        .output()
        .unwrap();
    assert!(!o.status.success());
}

#[test]
fn a_mirror_sends_and_never_receives() {
    let s = Server::start();
    let a = Folder::new(&s, true);
    a.write("from-server.txt", "theirs");
    a.until_synced();
    let dir = tmp("mirror");
    let tokf = tmp("mirror-token").join("t");
    std::fs::write(&tokf, &s.token).unwrap();
    let init = |extra: &[&str]| {
        Command::new(SYNC)
            .args([
                "init",
                "--dir",
                &dir.display().to_string(),
                "--url",
                &s.url(),
                "--space",
                "docs",
            ])
            .args([
                "--token-file",
                &tokf.display().to_string(),
                "--device",
                "desktop",
                "--adopt",
            ])
            .args(extra)
            .output()
            .unwrap()
    };
    assert!(
        !init(&["--direction", "sideways"]).status.success(),
        "an unknown word is refused"
    );
    assert!(init(&["--direction", "upload-only"]).status.success());
    let m = Folder { dir };
    m.write("Desktop-note.txt", "mine");
    m.until_synced();
    assert_eq!(
        s.tree().get("Desktop-note.txt"),
        Some(&Some(b"mine".to_vec()))
    );
    assert!(!m.dir.join("from-server.txt").exists(), "nothing came back");
    assert_eq!(status_json(&m)["direction"], "upload-only");
}

/// The shared Downloads of two devices against the real server: each device sends into ITS OWN subfolder of `Da sistemare/Downloads`,
/// partial files stay home, identical bytes under two names stay two files, nothing of the other device comes in, and a file deleted
/// on a device stays on the server (the preset of the Mac app and of the Android app, `upload-keep`). Invented names only.
#[test]
fn two_devices_send_downloads_into_their_own_subfolders_and_a_deletion_stays_on_the_server() {
    let s = Server::start();
    let viewer = Folder::new(&s, true); // sees the whole space, like the Files web page
    std::fs::create_dir_all(viewer.dir.join("Da sistemare/Downloads/Mac")).unwrap();
    std::fs::create_dir_all(viewer.dir.join("Da sistemare/Downloads/Android")).unwrap();
    viewer.write("Da sistemare/Downloads/Mac/.keep", "");
    viewer.write("Da sistemare/Downloads/Android/.keep", "");
    viewer.until_synced();
    let tokf = tmp("dl-token").join("t");
    std::fs::write(&tokf, &s.token).unwrap();
    let device = |name: &str, label: &str| -> Folder {
        let dir = tmp(name);
        let o = Command::new(SYNC)
            .args([
                "init",
                "--dir",
                &dir.display().to_string(),
                "--url",
                &s.url(),
                "--space",
                "docs",
            ])
            .args([
                "--token-file",
                &tokf.display().to_string(),
                "--device",
                name,
            ])
            .args([
                "--folder",
                &format!("Da sistemare/Downloads/{label}"),
                "--direction",
                "upload-keep",
                "--adopt",
            ])
            .output()
            .unwrap();
        assert!(o.status.success(), "{}", String::from_utf8_lossy(&o.stderr));
        Folder { dir }
    };
    let mac = device("kitchen-mac", "Mac");
    let phone = device("hall-phone", "Android");
    mac.write("invoice.pdf", "invoice bytes");
    mac.write("invoice (1).pdf", "invoice bytes");
    mac.write("movie.mkv.crdownload", "half a movie");
    mac.write(".DS_Store", "finder litter");
    phone.write("ticket.pdf", "ticket bytes");
    mac.until_synced();
    phone.until_synced();
    let t = s.tree();
    assert_eq!(
        t.get("Da sistemare/Downloads/Mac/invoice.pdf"),
        Some(&Some(b"invoice bytes".to_vec()))
    );
    assert_eq!(
        t.get("Da sistemare/Downloads/Mac/invoice (1).pdf"),
        Some(&Some(b"invoice bytes".to_vec())),
        "same bytes, two names: two files"
    );
    assert_eq!(
        t.get("Da sistemare/Downloads/Android/ticket.pdf"),
        Some(&Some(b"ticket bytes".to_vec()))
    );
    assert!(
        !t.keys()
            .any(|k| k.ends_with(".crdownload") || k.ends_with(".DS_Store")),
        "partial and system files stay home"
    );
    // nothing of the other device comes in: each keeps only its own files
    assert!(!phone.dir.join("invoice.pdf").exists() && !mac.dir.join("ticket.pdf").exists());
    // the person's other view (the web page, another client) sees both devices as sections
    viewer.until_synced();
    assert!(
        viewer
            .dir
            .join("Da sistemare/Downloads/Mac/invoice.pdf")
            .exists()
            && viewer
                .dir
                .join("Da sistemare/Downloads/Android/ticket.pdf")
                .exists()
    );
    // a file deleted on the Mac stays on the server, also after more passes
    std::fs::remove_file(mac.dir.join("invoice.pdf")).unwrap();
    mac.until_synced();
    mac.until_synced();
    assert_eq!(
        s.tree().get("Da sistemare/Downloads/Mac/invoice.pdf"),
        Some(&Some(b"invoice bytes".to_vec())),
        "the server keeps the download"
    );
    assert!(
        !mac.dir.join("invoice.pdf").exists(),
        "and it is not brought back to the Mac"
    );
    assert_eq!(status_json(&mac)["direction"], "upload-keep");
}

/// Downloads on the Mac (`upload-keep`): everything new goes up, a file deleted here stays on the server, nothing comes back.
#[test]
fn an_upload_keep_folder_sends_and_a_local_deletion_never_reaches_the_server() {
    let s = Server::start();
    let a = Folder::new(&s, true);
    a.write("from-server.txt", "theirs");
    a.until_synced();
    let dir = tmp("keep");
    let tokf = tmp("keep-token").join("t");
    std::fs::write(&tokf, &s.token).unwrap();
    let init = Command::new(SYNC)
        .args([
            "init",
            "--dir",
            &dir.display().to_string(),
            "--url",
            &s.url(),
            "--space",
            "docs",
        ])
        .args([
            "--token-file",
            &tokf.display().to_string(),
            "--device",
            "downloads",
            "--adopt",
        ])
        .args(["--direction", "upload-keep"])
        .output()
        .unwrap();
    assert!(init.status.success());
    let m = Folder { dir };
    m.write("report.txt", "v1");
    m.until_synced();
    assert_eq!(
        s.tree().get("report.txt"),
        Some(&Some(b"v1".to_vec())),
        "new files go up"
    );
    assert!(!m.dir.join("from-server.txt").exists(), "nothing came back");
    // an edit goes up
    m.write("report.txt", "v2 longer");
    m.until_synced();
    assert_eq!(
        s.tree().get("report.txt"),
        Some(&Some(b"v2 longer".to_vec()))
    );
    // a deletion here does not reach the server
    std::fs::remove_file(m.dir.join("report.txt")).unwrap();
    m.until_synced();
    assert_eq!(
        s.tree().get("report.txt"),
        Some(&Some(b"v2 longer".to_vec())),
        "the server keeps what was deleted here"
    );
    assert!(
        !m.dir.join("report.txt").exists(),
        "and it does not come back"
    );
    // the same name written again is an edit of the kept item
    m.write("report.txt", "v3 again");
    m.until_synced();
    assert_eq!(
        s.tree().get("report.txt"),
        Some(&Some(b"v3 again".to_vec()))
    );
    assert_eq!(status_json(&m)["direction"], "upload-keep");
}

/// The Mac shell asks the engine what it can do before it gives it a Desktop or Downloads folder; an engine that does not answer is given nothing.
#[test]
fn capabilities_answers_one_json_object_the_shell_reads() {
    let out = Command::new(SYNC).arg("capabilities").output().unwrap();
    assert!(out.status.success());
    let text = String::from_utf8(out.stdout).unwrap();
    for k in [
        "folder_root",
        "state_dir",
        "ignore_rules",
        "direction",
        "upload_keep",
    ] {
        assert!(text.contains(&format!("\"{k}\":true")), "{k} in {text}");
    }
    // and the new direction word is accepted at setup, a wrong one is not
    let d = tmp("caps");
    let bad = Command::new(SYNC)
        .args(["init", "--dir"])
        .arg(&d)
        .args([
            "--url",
            "http://127.0.0.1:1",
            "--space",
            "s",
            "--token-file",
            "/nonexistent",
            "--direction",
            "sideways",
        ])
        .output()
        .unwrap();
    assert!(!bad.status.success());
}

/// Gives the permissions back whatever happens, so the test folders can be removed.
struct Restore(Vec<PathBuf>);

impl Drop for Restore {
    fn drop(&mut self) {
        use std::os::unix::fs::PermissionsExt;
        for p in &self.0 {
            let _ = std::fs::set_permissions(p, std::fs::Permissions::from_mode(0o755));
        }
    }
}

fn chmod(p: &Path, mode: u32) {
    use std::os::unix::fs::PermissionsExt;
    std::fs::set_permissions(p, std::fs::Permissions::from_mode(mode)).unwrap();
}

/// Running as root ignores file modes: such a test can only say so.
fn mode_is_enforced(p: &Path) -> bool {
    let denied = std::fs::read_dir(p).is_err() && std::fs::File::open(p).is_err();
    if !denied {
        eprintln!("skipped: file modes are not enforced here (running as root)");
    }
    denied
}

fn blocked_of(f: &Folder) -> Vec<(String, String)> {
    status_json(f)["blocked"]
        .as_array()
        .cloned()
        .unwrap_or_default()
        .iter()
        .map(|b| {
            (
                b["path"].as_str().unwrap_or_default().to_owned(),
                b["why"].as_str().unwrap_or_default().to_owned(),
            )
        })
        .collect()
}

#[test]
fn a_synced_folder_replaced_by_a_symlink_is_not_deleted_on_the_server() {
    let s = Server::start();
    let a = Folder::new(&s, true);
    for i in 0..5 {
        a.write(&format!("Projects/f{i}.txt"), &format!("project {i}"));
    }
    a.until_synced();
    // the folder goes to another disk and a link is left in its place
    let elsewhere = tmp("elsewhere");
    std::fs::rename(a.dir.join("Projects"), elsewhere.join("Projects")).unwrap();
    std::os::unix::fs::symlink(elsewhere.join("Projects"), a.dir.join("Projects")).unwrap();
    let (code, out) = a.once(&[]);
    assert_eq!(code, 0, "a link is reported, not waited for: {out}");
    assert_eq!(
        s.tree()
            .keys()
            .filter(|k| k.starts_with("Projects/"))
            .count(),
        5,
        "the server keeps the folder: {out}"
    );
    assert!(
        out.contains("blocked Projects: unreadable: symlink"),
        "{out}"
    );
    assert_eq!(status_json(&a)["state"], "idle");
    // a synced file replaced by a link: the server keeps it too
    a.write("single.txt", "single");
    a.until_synced();
    std::fs::rename(a.dir.join("single.txt"), elsewhere.join("single.txt")).unwrap();
    std::os::unix::fs::symlink(elsewhere.join("single.txt"), a.dir.join("single.txt")).unwrap();
    let (code, out) = a.once(&[]);
    assert_eq!(code, 0, "{out}");
    assert_eq!(
        s.tree().get("single.txt"),
        Some(&Some(b"single".to_vec())),
        "{out}"
    );
    assert_eq!(
        s.tree()
            .keys()
            .filter(|k| k.starts_with("Projects/"))
            .count(),
        5
    );
    let _ = std::fs::remove_dir_all(&elsewhere);
}

fn release(f: &Folder, path: &str) -> (bool, String) {
    let o = Command::new(SYNC)
        .args(["release", "--dir", &f.dir.display().to_string(), path])
        .output()
        .unwrap();
    (
        o.status.success(),
        format!(
            "{}{}",
            String::from_utf8_lossy(&o.stdout),
            String::from_utf8_lossy(&o.stderr)
        ),
    )
}

fn release_mount(f: &Folder, path: &str, confirm: bool) -> (i32, String) {
    let mut c = Command::new(SYNC);
    c.args(["release-mount", "--dir", &f.dir.display().to_string(), path]);
    if confirm {
        c.arg("--confirm-delete");
    }
    let o = c.output().unwrap();
    (
        o.status.code().unwrap_or(-1),
        format!(
            "{}{}",
            String::from_utf8_lossy(&o.stdout),
            String::from_utf8_lossy(&o.stderr)
        ),
    )
}

fn disk_folder(s: &Server) -> Folder {
    let a = Folder::new(s, true);
    for i in 0..5 {
        a.write(&format!("Disk/f{i}.txt"), &format!("on the disk {i}"));
    }
    a.write("home.txt", "home");
    a.until_synced();
    a
}

/// The disk goes away. Its files are moved out of the folder, not deleted: an unmounted volume's files keep their inodes
/// (deleting them here would let the file system hand the same inode to the next file written, and a file id that is
/// reused ties that new file to an old item: not what this test is about).
fn unmount(a: &Folder) -> PathBuf {
    let away = tmp("unmounted");
    for i in 0..5 {
        std::fs::rename(
            a.dir.join(format!("Disk/f{i}.txt")),
            away.join(format!("f{i}.txt")),
        )
        .unwrap();
    }
    away
}

fn disk_on_server(s: &Server) -> usize {
    s.tree().keys().filter(|k| k.starts_with("Disk/")).count()
}

#[test]
fn a_volume_mounted_inside_the_folder_that_goes_away_is_not_a_deletion() {
    // a real mount needs privileges a test does not have: the scan's memory of the mount point stands in for the mount
    // (`.eri-sync/mounts.json` is what the scan writes when it meets a folder on another volume)
    let s = Server::start();
    let a = disk_folder(&s);
    let all = s.tree();
    std::fs::write(
        a.dir.join(".eri-sync/mounts.json"),
        r#"{"v":2,"mounts":{"Disk":4242}}"#,
    )
    .unwrap();
    // the volume goes: an empty folder stays where it was mounted
    let _away = unmount(&a);
    let (code, out) = a.once(&[]);
    assert_eq!(code, 0, "{out}");
    assert_eq!(s.tree(), all, "nothing left the server: {out}");
    assert!(out.contains("blocked Disk: unreadable: mount"), "{out}");
    // something writes into the placeholder (the Finder's .DS_Store, a note): it is still not the volume's content
    a.write("Disk/.DS_Store", "finder");
    a.write("Disk/notes.txt", "written in the placeholder");
    let (code, out) = a.once(&[]);
    assert_eq!(code, 0, "{out}");
    assert_eq!(disk_on_server(&s), 5, "nothing left the server: {out}");
    // and when even the folder goes
    std::fs::remove_dir_all(a.dir.join("Disk")).unwrap();
    let (_, out) = a.once(&[]);
    assert_eq!(disk_on_server(&s), 5, "nothing left the server: {out}");
    // `release` is for quarantined files: it does not touch a mount point
    let (ok, _) = release(&a, "Disk");
    assert!(!ok);
    // release-mount without the confirmation only says what would happen
    let (code, out) = release_mount(&a, "Disk", false);
    assert_eq!(code, 2, "{out}");
    assert!(
        out.contains("5 file(s)") && out.contains("DELETED") && out.contains("Nothing changed"),
        "{out}"
    );
    let (_, out2) = a.once(&[]);
    assert_eq!(disk_on_server(&s), 5, "{out2}");
    // a person decides: the folder is an ordinary one again, and its absence is now a deletion
    let (code, out) = release_mount(&a, "Disk", true);
    assert_eq!(code, 0, "{out}");
    assert!(out.contains("released Disk"), "{out}");
    let (code, out) = a.once(&[]);
    assert_eq!(code, 0, "{out}");
    assert_eq!(
        disk_on_server(&s),
        0,
        "released: the deletion goes through: {out}"
    );
}

#[test]
fn a_folder_found_emptied_by_the_first_scan_after_an_older_client_waits_for_a_person() {
    let s = Server::start();
    let a = disk_folder(&s);
    let all = s.tree();
    // the state an older client left (no memory of mount points), and the disk it synced is not mounted now
    std::fs::remove_file(a.dir.join(".eri-sync/mounts.json")).unwrap();
    let _away = unmount(&a);
    let (code, out) = a.once(&[]);
    assert_eq!(code, 2, "not in step while it waits for a person: {out}");
    assert_eq!(s.tree(), all, "nothing left the server: {out}");
    assert!(
        out.contains("blocked Disk: unreadable: suspect_empty"),
        "{out}"
    );
    // the next passes remember it, also when something is written into the folder
    a.write("Disk/.DS_Store", "finder");
    let (code, out) = a.once(&[]);
    assert_eq!(code, 2, "{out}");
    assert_eq!(s.tree().len(), all.len(), "{out}");
    // a folder emptied by the person under the new client is an ordinary deletion
    a.write("Other/o.txt", "other");
    for _ in 0..5 {
        let _ = a.once(&[]);
        if s.tree().contains_key("Other/o.txt") {
            break;
        }
    }
    assert!(s.tree().contains_key("Other/o.txt"));
    std::fs::remove_file(a.dir.join("Other/o.txt")).unwrap();
    let (_, out) = a.once(&[]);
    assert!(!s.tree().contains_key("Other/o.txt"), "{out}");
    assert_eq!(disk_on_server(&s), 5, "{out}");
    // the person releases the folder: its files are gone, and that is a deletion now
    let (code, out) = release_mount(&a, "Disk", true);
    assert_eq!(code, 0, "{out}");
    let mut log = String::new();
    for _ in 0..10 {
        let o = Command::new(SYNC)
            .args(["once", "--dir", &a.dir.display().to_string()])
            .env("ERI_SYNC_DEBUG", "1")
            .output()
            .unwrap();
        log.push_str(&String::from_utf8_lossy(&o.stdout));
        log.push_str(&String::from_utf8_lossy(&o.stderr));
        if o.status.code() == Some(0) {
            break;
        }
    }
    assert!(
        !s.tree().keys().any(|k| k.starts_with("Disk/f")),
        "server {:?}; folder {:?}; status {}; log:\n{log}",
        s.tree().keys().collect::<Vec<_>>(),
        a.tree().keys().collect::<Vec<_>>(),
        status_json(&a)
    );
}

#[test]
fn a_folder_found_emptied_after_an_older_client_is_released_when_its_files_are_back() {
    let s = Server::start();
    let a = disk_folder(&s);
    let all = s.tree();
    std::fs::remove_file(a.dir.join(".eri-sync/mounts.json")).unwrap();
    let kept = tmp("kept");
    for i in 0..5 {
        std::fs::rename(
            a.dir.join(format!("Disk/f{i}.txt")),
            kept.join(format!("f{i}.txt")),
        )
        .unwrap();
    }
    let (code, out) = a.once(&[]);
    assert_eq!(code, 2, "{out}");
    // the disk is mounted again (here: the files are put back)
    for i in 0..5 {
        std::fs::rename(
            kept.join(format!("f{i}.txt")),
            a.dir.join(format!("Disk/f{i}.txt")),
        )
        .unwrap();
    }
    a.until_synced();
    assert_eq!(s.tree(), all);
    assert!(blocked_of(&a).is_empty(), "{:?}", blocked_of(&a));
    let _ = std::fs::remove_dir_all(&kept);
}

#[test]
fn a_symlink_where_the_server_has_a_folder_gets_nothing_written_through_it() {
    let s = Server::start();
    let a = Folder::new(&s, true);
    a.write("Shared/from-a.txt", "from a");
    a.until_synced();
    // on a second device the same name is a link to a folder outside the synced one
    let b = Folder::new(&s, false);
    let outside = tmp("outside");
    std::fs::write(outside.join("private.txt"), "not synced").unwrap();
    std::os::unix::fs::symlink(&outside, b.dir.join("Shared")).unwrap();
    let (code, out) = b.once(&[]);
    assert_eq!(code, 0, "{out}");
    let mut there: Vec<String> = std::fs::read_dir(&outside)
        .unwrap()
        .flatten()
        .map(|e| e.file_name().to_string_lossy().into_owned())
        .collect();
    there.sort();
    assert_eq!(
        there,
        vec!["private.txt".to_owned()],
        "nothing landed outside: {out}"
    );
    assert_eq!(
        s.tree().get("Shared/from-a.txt"),
        Some(&Some(b"from a".to_vec()))
    );
    assert!(
        !s.tree().contains_key("Shared/private.txt"),
        "nothing outside goes up"
    );
    assert!(
        std::fs::symlink_metadata(b.dir.join("Shared"))
            .unwrap()
            .file_type()
            .is_symlink()
    );
    let _ = std::fs::remove_dir_all(&outside);
}

#[test]
fn a_folder_or_a_file_that_cannot_be_read_waits_and_comes_back_by_itself() {
    let s = Server::start();
    let a = Folder::new(&s, true);
    for i in 0..4 {
        a.write(&format!("Reports/r{i}.txt"), &format!("report {i}"));
    }
    a.write("plan.txt", "the plan");
    a.until_synced();
    let all = s.tree();
    let _r = Restore(vec![a.dir.join("Reports"), a.dir.join("plan.txt")]);
    chmod(&a.dir.join("Reports"), 0o000);
    if !mode_is_enforced(&a.dir.join("Reports")) {
        return;
    }
    // a new process: nothing read before counts, the file itself must be opened
    chmod(&a.dir.join("plan.txt"), 0o000);
    let (code, out) = a.once(&[]);
    assert_eq!(code, 2, "not in step while something cannot be read: {out}");
    assert_eq!(s.tree(), all, "nothing left the server: {out}");
    let st = status_json(&a);
    assert_eq!(st["state"], "waiting", "{st}");
    let blocked = blocked_of(&a);
    assert!(
        blocked.contains(&("Reports".into(), "unreadable: permission".into()))
            && blocked.contains(&("plan.txt".into(), "unreadable: permission".into())),
        "{blocked:?}"
    );
    // readable again: in step, nothing held back, nothing to release
    drop(_r);
    a.until_synced();
    assert_eq!(s.tree(), all);
    let st = status_json(&a);
    assert_eq!(st["state"], "idle", "{st}");
    assert_eq!(st["quarantined"].as_array().map_or(0, Vec::len), 0, "{st}");
    assert!(blocked_of(&a).is_empty());
}

fn watch_cmd(f: &Folder) -> Command {
    let mut c = Command::new(SYNC);
    c.args([
        "watch",
        "--interval",
        "600",
        "--no-events",
        "--dir",
        &f.dir.display().to_string(),
    ])
    .stdin(Stdio::null())
    .stdout(Stdio::null());
    c
}

/// Waits (at most `secs`) for the child to end; None = it is still running.
fn exit_within(c: &mut Child, secs: u64) -> Option<i32> {
    let t = Instant::now();
    while t.elapsed() < Duration::from_secs(secs) {
        if let Ok(Some(st)) = c.try_wait() {
            return Some(st.code().unwrap_or(-1));
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    None
}

#[test]
fn a_second_watch_on_one_folder_is_refused_and_a_killed_one_frees_the_place() {
    let s = Server::start();
    let f = Folder::new(&s, true);
    f.until_synced();
    let mut first = watch_cmd(&f).stderr(Stdio::null()).spawn().unwrap();
    std::thread::sleep(Duration::from_secs(2));
    assert!(
        first.try_wait().unwrap().is_none(),
        "the first watch must run"
    );
    // the second one says so and stops at once, with the code of its own
    let o = watch_cmd(&f).stderr(Stdio::piped()).output().unwrap();
    assert_eq!(
        o.status.code(),
        Some(6),
        "{}",
        String::from_utf8_lossy(&o.stderr)
    );
    assert!(
        String::from_utf8_lossy(&o.stderr).contains("already running"),
        "{}",
        String::from_utf8_lossy(&o.stderr)
    );
    assert!(
        first.try_wait().unwrap().is_none(),
        "the refusal must not touch the first watch"
    );
    // `once` is not a watch: it still runs next to it
    assert_eq!(f.once(&[]).0, 0);
    // kill -9 of the owner: no PID file to judge, the place is free at once
    first.kill().unwrap();
    let _ = first.wait();
    let mut third = watch_cmd(&f).stderr(Stdio::null()).spawn().unwrap();
    assert_eq!(
        exit_within(&mut third, 3),
        None,
        "the new watch must keep running"
    );
    let _ = third.kill();
    let _ = third.wait();
}

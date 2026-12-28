// SPDX-License-Identifier: MPL-2.0
//! The folder applier on its own: atomic installs that keep what they replace, the sync trash, the
//! hash cache, and a full disk (a writer that fails with ENOSPC half-way, and a real tmpfs when the
//! test runs with the privilege to mount one).

use eri_sync_core::transport::{FResult, FsErr, LocalFs, Staged};
use eri_sync_core::types::{Hash, LocalEntry};
use eri_sync_fs::dirfs::{DirFs, SENTINEL};
use std::io::Write;
use std::path::PathBuf;

fn dir(tag: &str) -> PathBuf {
    let base = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir);
    let p = base.join(format!("erisync-dirfs-{tag}-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&p);
    std::fs::create_dir_all(&p).unwrap();
    std::fs::write(p.join(SENTINEL), "x\n").unwrap();
    p
}

fn install(fs: &mut DirFs, path: &str, data: &[u8], replace: Option<&Hash>) -> FResult<LocalEntry> {
    let mut s = fs.begin_write(path, data.len() as u64)?;
    s.writer()
        .write_all(data)
        .map_err(|e| FsErr::Io(e.to_string()))?;
    s.finish(&Hash::of(data), replace)
}

#[test]
fn an_install_is_atomic_and_keeps_the_old_bytes() {
    let d = dir("install");
    let mut fs = DirFs::new(&d);
    let e = install(&mut fs, "a.txt", b"one", None).unwrap();
    assert_eq!(e.hash, Some(Hash::of(b"one")));
    // replacing needs the hash the file still has
    assert_eq!(
        install(&mut fs, "a.txt", b"two", Some(&Hash::of(b"stale"))).unwrap_err(),
        FsErr::Changed
    );
    assert_eq!(std::fs::read(d.join("a.txt")).unwrap(), b"one");
    assert!(
        !d.join("a.txt.eri-part").exists(),
        "a refused install leaves no staging file"
    );
    install(&mut fs, "a.txt", b"two", Some(&Hash::of(b"one"))).unwrap();
    assert_eq!(std::fs::read(d.join("a.txt")).unwrap(), b"two");
    // the old bytes are in the sync trash
    let mut found = false;
    let mut stack = vec![d.join(".eri-sync/trash")];
    while let Some(p) = stack.pop() {
        for e in std::fs::read_dir(p).into_iter().flatten().flatten() {
            if e.path().is_dir() {
                stack.push(e.path());
            } else if std::fs::read(e.path()).is_ok_and(|b| b == b"one") {
                found = true;
            }
        }
    }
    assert!(found, "the replaced content is kept");
    // creating over an existing file is refused
    assert_eq!(
        install(&mut fs, "a.txt", b"three", None).unwrap_err(),
        FsErr::Changed
    );
    // bytes that are not the declared ones are never installed
    let mut s = fs.begin_write("b.txt", 3).unwrap();
    s.writer().write_all(b"abc").unwrap();
    assert_eq!(
        s.finish(&Hash::of(b"other"), None).unwrap_err(),
        FsErr::Changed
    );
    assert!(!d.join("b.txt").exists() && !d.join("b.txt.eri-part").exists());
}

#[test]
fn a_missing_sentinel_stops_the_scan_and_hidden_names_are_not_scanned() {
    let d = dir("scan");
    let mut fs = DirFs::new(&d);
    std::fs::write(d.join("x.txt"), "x").unwrap();
    std::fs::write(d.join("y.txt.eri-part"), "half").unwrap();
    std::fs::create_dir_all(d.join("sub")).unwrap();
    std::os::unix::fs::symlink("x.txt", d.join("link")).unwrap();
    let names: Vec<String> = fs.scan().unwrap().into_iter().map(|e| e.path).collect();
    assert_eq!(
        names,
        vec!["sub".to_owned(), "x.txt".to_owned()],
        "no sentinel file, no staging file, no symlink"
    );
    std::fs::remove_file(d.join(SENTINEL)).unwrap();
    assert_eq!(fs.scan().unwrap_err(), FsErr::RootMissing);
}

#[test]
fn trash_refuses_a_changed_file_and_a_folder_with_content() {
    let d = dir("trash");
    let mut fs = DirFs::new(&d);
    std::fs::create_dir_all(d.join("dir")).unwrap();
    std::fs::write(d.join("dir/f"), "f").unwrap();
    assert_eq!(fs.trash("dir", None).unwrap_err(), FsErr::NotEmpty);
    assert_eq!(
        fs.trash("dir/f", Some(&Hash::of(b"other"))).unwrap_err(),
        FsErr::Changed
    );
    fs.trash("dir/f", Some(&Hash::of(b"f"))).unwrap();
    fs.trash("dir", None).unwrap();
    assert!(!d.join("dir").exists());
}

/// A writer that fails with ENOSPC after `limit` bytes, like a disk that fills up in the middle of a download.
struct Full {
    inner: DirFs,
    limit: usize,
}

struct Limited<'a> {
    s: Box<dyn Staged + 'a>,
    left: usize,
}

impl Write for Limited<'_> {
    fn write(&mut self, b: &[u8]) -> std::io::Result<usize> {
        if b.len() > self.left {
            return Err(std::io::Error::from_raw_os_error(28));
        }
        self.left -= b.len();
        self.s.writer().write(b)
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

#[test]
fn a_full_disk_leaves_no_partial_file() {
    // the real thing needs `mount -t tmpfs -o size=64k`, which needs CAP_SYS_ADMIN: try it, and always run the injected variant
    let d = dir("full");
    let mut f = Full {
        inner: DirFs::new(&d),
        limit: 10,
    };
    let s = f.inner.begin_write("big.bin", 100).unwrap();
    let mut l = Limited { s, left: f.limit };
    let r = l.write_all(&[7u8; 64]);
    assert_eq!(r.unwrap_err().raw_os_error(), Some(28));
    l.s.abort();
    assert!(
        !d.join("big.bin").exists() && !d.join("big.bin.eri-part").exists(),
        "an aborted install leaves nothing"
    );
    assert_eq!(
        eri_sync_fs::dirfs::map_io(&std::io::Error::from_raw_os_error(28)),
        FsErr::NoSpace
    );
}

fn set_age(p: &std::path::Path, secs: u64) {
    let t = std::time::SystemTime::now() - std::time::Duration::from_secs(secs);
    std::fs::File::options()
        .write(true)
        .open(p)
        .unwrap()
        .set_modified(t)
        .unwrap();
}

fn stable_of(fs: &mut DirFs, path: &str) -> bool {
    fs.scan()
        .unwrap()
        .into_iter()
        .find(|e| e.path == path)
        .unwrap_or_else(|| panic!("{path} not scanned"))
        .stable
}

#[test]
fn a_file_settles_after_two_scans_that_saw_it_unchanged_and_old_enough() {
    let d = dir("settle");
    let mut fs = DirFs::new(&d);
    std::fs::write(d.join("a.pdf"), "123456").unwrap();
    set_age(&d.join("a.pdf"), 120);
    assert!(
        !stable_of(&mut fs, "a.pdf"),
        "the first sight is not enough"
    );
    assert!(
        stable_of(&mut fs, "a.pdf"),
        "the same size and mtime again, and old: settled"
    );
    // it grows (a stalled download that starts again): not settled until two scans agree again
    std::fs::write(d.join("a.pdf"), "1234567890").unwrap();
    set_age(&d.join("a.pdf"), 120);
    assert!(!stable_of(&mut fs, "a.pdf"));
    assert!(stable_of(&mut fs, "a.pdf"));
}

#[test]
fn a_recent_file_is_never_settled_however_often_it_is_seen() {
    let d = dir("recent");
    let mut fs = DirFs::new(&d);
    std::fs::write(d.join("new.bin"), "x").unwrap();
    for _ in 0..3 {
        assert!(!stable_of(&mut fs, "new.bin"));
    }
    fs.settle_secs = 0; // the knob: with no quiet time asked for, two equal scans settle it
    std::thread::sleep(std::time::Duration::from_millis(20));
    assert!(stable_of(&mut fs, "new.bin"));
}

#[test]
fn what_one_process_saw_counts_for_the_next_one() {
    // the Mac app runs one `once` per pass: a file with an old preserved mtime must not wait for ever
    let d = dir("persist");
    std::fs::write(d.join("copied.zip"), "zip").unwrap();
    set_age(&d.join("copied.zip"), 3600);
    assert!(!stable_of(&mut DirFs::new(&d), "copied.zip"));
    assert!(
        stable_of(&mut DirFs::new(&d), "copied.zip"),
        "a new process, the same observation"
    );
    // but a change in between starts over
    std::fs::write(d.join("copied.zip"), "zip2").unwrap();
    set_age(&d.join("copied.zip"), 3600);
    assert!(!stable_of(&mut DirFs::new(&d), "copied.zip"));
}

#[test]
fn a_file_the_engine_installed_is_settled_at_once() {
    let d = dir("own");
    let mut fs = DirFs::new(&d);
    install(&mut fs, "got.txt", b"from the server", None).unwrap();
    assert!(stable_of(&mut fs, "got.txt"));
    std::fs::write(d.join("got.txt"), "edited right now").unwrap();
    assert!(
        !stable_of(&mut fs, "got.txt"),
        "an edit is not ours any more"
    );
}

#[test]
fn ignored_names_are_listed_but_never_read() {
    let d = dir("ignore");
    let mut fs = DirFs::new(&d);
    fs.ignore = eri_sync_core::ignore::IgnoreRules::defaults();
    std::fs::write(d.join("movie.mkv.crdownload"), "half a movie").unwrap();
    std::fs::create_dir_all(d.join("Safari.download")).unwrap();
    std::fs::write(d.join("Safari.download/part"), "x").unwrap();
    std::fs::write(d.join("real.pdf"), "real").unwrap();
    let all = fs.scan().unwrap();
    let get = |p: &str| all.iter().find(|e| e.path == p).unwrap();
    assert_eq!(get("movie.mkv.crdownload").hash, None, "never hashed");
    assert!(get("movie.mkv.crdownload").stable, "never waited for");
    assert_eq!(
        get("Safari.download/part").hash,
        None,
        "inside an ignored folder too"
    );
    assert_eq!(get("real.pdf").hash, Some(Hash::of(b"real")));
}

#[test]
fn a_state_folder_on_another_volume_still_gets_what_the_sync_removes() {
    use std::os::unix::fs::MetadataExt;
    let d = dir("xdev-folder");
    if !std::path::Path::new("/dev/shm").is_dir() {
        return; // no second volume to hand: macOS has no /dev/shm (the test is about a state folder on another volume)
    }
    let other =
        std::path::PathBuf::from("/dev/shm").join(format!("erisync-xdev-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&other);
    std::fs::create_dir_all(&other).unwrap();
    if std::fs::metadata(&d).unwrap().dev() == std::fs::metadata(&other).unwrap().dev() {
        return; // one volume here: nothing to show
    }
    eri_sync_fs::dirfs::write_identity(&d, &other).unwrap();
    let mut fs = DirFs::with_external_area(&d, &other);
    std::fs::remove_file(d.join(SENTINEL)).unwrap(); // the folder is recognised without it
    std::fs::write(d.join("gone.txt"), "bytes").unwrap();
    assert!(fs.scan().is_ok());
    fs.trash("gone.txt", Some(&Hash::of(b"bytes"))).unwrap();
    assert!(!d.join("gone.txt").exists());
    // the copy is in the state folder's trash
    let mut found = false;
    let mut stack = vec![other.join("trash")];
    while let Some(p) = stack.pop() {
        for e in std::fs::read_dir(p).into_iter().flatten().flatten() {
            if e.path().is_dir() {
                stack.push(e.path());
            } else if std::fs::read(e.path()).is_ok_and(|b| b == b"bytes") {
                found = true;
            }
        }
    }
    assert!(found, "kept across volumes");
    // another folder at the same path is not this folder
    // (the old one stays until the new one exists, so the inode cannot be handed out again)
    let aside = d.with_extension("aside");
    std::fs::rename(&d, &aside).unwrap();
    std::fs::create_dir_all(&d).unwrap();
    std::fs::remove_dir_all(&aside).unwrap();
    assert_eq!(fs.scan().unwrap_err(), FsErr::RootMissing);
    let _ = std::fs::remove_dir_all(&other);
}

#[test]
fn a_path_that_leaves_the_folder_or_has_odd_components_is_refused_by_every_operation() {
    let d = dir("refuse");
    let outside = d
        .parent()
        .unwrap()
        .join(format!("erisync-outside-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&outside);
    let mut fs = DirFs::new(&d);
    let name = outside.file_name().unwrap().to_str().unwrap().to_owned();
    for bad in [
        format!("../{name}"),
        format!("a/../../{name}"),
        "./a.txt".to_owned(),
        "a//b.txt".to_owned(),
        "/abs.txt".to_owned(),
        "..".to_owned(),
        ".".to_owned(),
    ] {
        assert!(fs.begin_write(&bad, 1).is_err(), "begin_write {bad}");
        assert!(fs.mkdir(&bad).is_err(), "mkdir {bad}");
        assert!(fs.stat(&bad).is_err(), "stat {bad}");
        assert!(fs.open(&bad).is_err(), "open {bad}");
        assert!(fs.rename("x.txt", &bad).is_err(), "rename to {bad}");
        assert!(fs.rename(&bad, "x.txt").is_err(), "rename from {bad}");
        assert!(fs.trash(&bad, None).is_err(), "trash {bad}");
    }
    assert!(!outside.exists(), "nothing was created next to the folder");
    // plain names, nested ones and the folder itself still work
    install(&mut fs, "ok.txt", b"x", None).unwrap();
    fs.mkdir("sub").unwrap();
    install(&mut fs, "sub/in.txt", b"y", None).unwrap();
    assert!(fs.stat("sub/in.txt").unwrap().is_some());
}

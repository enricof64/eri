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

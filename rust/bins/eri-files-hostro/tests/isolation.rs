// SPDX-License-Identifier: MPL-2.0
//! The isolation boundary of the host-ro helper (spec 992.5) against what an attacker (or an accident) puts in
//! a share: symlinks, `..`, other filesystems, device nodes, FIFOs, huge directories, magic links, and a directory
//! swapped for a symlink between two calls. These are the tests that prove `fsx` is the only door.

use eri_files_hostro::fsx::{self, FsErr, Kind, RootFd, WalkEnd, WalkOpts};
use rustix::fs::{CWD, FileType, Mode, mknodat};
use std::os::unix::fs::symlink;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::time::{Duration, Instant};

fn tmp(tag: &str) -> PathBuf {
    static N: AtomicU64 = AtomicU64::new(0);
    let d = std::env::temp_dir().join(format!(
        "hostro-iso-{tag}-{}-{}",
        std::process::id(),
        N.fetch_add(1, Ordering::Relaxed)
    ));
    std::fs::create_dir_all(&d).unwrap();
    d
}

fn root_of(p: &Path) -> RootFd {
    let r = RootFd::open(p).unwrap();
    r.probe_openat2().unwrap();
    r
}

fn keep_all(_: &str) -> bool {
    true
}

#[test]
fn a_symlink_never_leads_out_not_as_a_file_not_as_a_directory_not_in_the_middle() {
    let base = tmp("symlink");
    let (share, outside) = (base.join("share"), base.join("outside"));
    std::fs::create_dir_all(share.join("d")).unwrap();
    std::fs::create_dir_all(&outside).unwrap();
    std::fs::write(outside.join("secret"), b"OUTSIDE").unwrap();
    std::fs::write(share.join("d/ok"), b"inside").unwrap();
    symlink(&outside, share.join("d/to-dir")).unwrap();
    symlink(outside.join("secret"), share.join("d/to-file")).unwrap();
    symlink("/etc/passwd", share.join("d/to-etc")).unwrap();
    symlink("../..", share.join("d/up")).unwrap();
    let r = root_of(&share);
    // listed as symlinks, never resolved
    let page = fsx::list_dir(&r, &["d"], None, 100, 1000, &keep_all).unwrap();
    let kinds: Vec<(String, Kind)> = page
        .entries
        .iter()
        .map(|e| (e.name.clone(), e.meta.as_ref().unwrap().kind))
        .collect();
    assert!(kinds.contains(&("to-dir".into(), Kind::Symlink)));
    assert!(kinds.contains(&("ok".into(), Kind::File)));
    // opened as a directory, as a file, or through
    assert_eq!(
        fsx::open_dir(&r, &["d", "to-dir"]).unwrap_err(),
        FsErr::Symlink
    );
    assert_eq!(
        fsx::open_file(&r, &["d", "to-file"]).unwrap_err(),
        FsErr::Symlink
    );
    assert_eq!(
        fsx::open_file(&r, &["d", "to-etc"]).unwrap_err(),
        FsErr::Symlink
    );
    assert_eq!(
        fsx::open_file(&r, &["d", "to-dir", "secret"]).unwrap_err(),
        FsErr::Symlink
    );
    assert_eq!(fsx::open_dir(&r, &["d", "up"]).unwrap_err(), FsErr::Symlink);
    // a stat reports the link itself
    assert_eq!(
        fsx::stat_path(&r, &["d", "to-file"]).unwrap().kind,
        Kind::Symlink
    );
    // and the honest file still reads
    assert!(fsx::open_file(&r, &["d", "ok"]).is_ok());
}

#[test]
fn dotdot_absolute_and_nul_paths_never_reach_a_syscall() {
    for bad in [
        "..",
        "a/../b",
        "a/..",
        "./a",
        "a/./b",
        "a\0b",
        &"x/".repeat(70),
        &"y".repeat(300),
    ] {
        assert_eq!(fsx::parse_rel(bad).unwrap_err(), FsErr::BadPath, "{bad:?}");
    }
    assert!(fsx::parse_rel(&"z".repeat(5000)).is_err());
    // a leading slash is relative to the ROOT, not to the host: /etc is root/etc
    let base = tmp("abs");
    let r = root_of(&base);
    let comps = fsx::parse_rel("/etc/passwd").unwrap();
    assert_eq!(comps, vec!["etc", "passwd"]);
    assert_eq!(fsx::open_file(&r, &comps).unwrap_err(), FsErr::NotFound);
}

#[test]
fn the_kernel_itself_refuses_dotdot_that_climbs_out() {
    // Evidence that does not depend on our parser: RESOLVE_BENEATH makes the kernel refuse a path that leaves the root.
    let base = tmp("kernel-dotdot");
    std::fs::create_dir_all(base.join("share/a")).unwrap();
    let r = root_of(&base.join("share"));
    let e = rustix::fs::openat2(
        &r.fd,
        "a/../../",
        rustix::fs::OFlags::RDONLY | rustix::fs::OFlags::DIRECTORY,
        Mode::empty(),
        fsx::resolve_flags(),
    )
    .unwrap_err();
    assert_eq!(e, rustix::io::Errno::XDEV);
    let e = rustix::fs::openat2(
        &r.fd,
        "/etc",
        rustix::fs::OFlags::RDONLY,
        Mode::empty(),
        fsx::resolve_flags(),
    )
    .unwrap_err();
    assert_eq!(e, rustix::io::Errno::XDEV);
}

#[test]
fn another_filesystem_is_a_mount_that_is_neither_entered_nor_sized() {
    // /dev holds mounts of other filesystems (shm, pts) on every Linux container and host
    let r = root_of(Path::new("/dev"));
    let mounts: Vec<&str> = ["shm", "pts", "mqueue"]
        .into_iter()
        .filter(|n| fsx::stat_path(&r, &[n]).is_ok_and(|m| m.kind == Kind::Mount))
        .collect();
    if mounts.is_empty() {
        eprintln!("no nested mount under /dev here: skipped");
        return;
    }
    for m in &mounts {
        assert_eq!(fsx::open_dir(&r, &[m]).unwrap_err(), FsErr::Mount, "{m}");
        assert_eq!(fsx::open_dir(&r, &[m, "x"]).unwrap_err(), FsErr::Mount);
        assert_eq!(fsx::open_file(&r, &[m, "x"]).unwrap_err(), FsErr::Mount);
    }
    // the walk counts the mounts and does not go in: bounded by /dev's own entries, never by what lies below them
    let cancel = AtomicBool::new(false);
    let skip = |_: &[&str]| false;
    let o = WalkOpts {
        max_entries: 1_000_000,
        deadline: Instant::now() + Duration::from_secs(30),
        cancel: &cancel,
        skip_dir: &skip,
    };
    let (t, end) = fsx::walk_size(&r, &[], &o).unwrap();
    assert_eq!(end, WalkEnd::Complete);
    assert!(t.mounts >= u64::try_from(mounts.len()).unwrap(), "{t:?}");
}

#[test]
fn magic_links_of_proc_are_refused() {
    // /proc/self/root and /proc/self/cwd are the classic way out of a "beneath" check
    let r = root_of(Path::new("/proc"));
    for p in [["self", "root"], ["self", "cwd"]] {
        let e = fsx::open_dir(&r, &p).unwrap_err();
        assert!(
            matches!(e, FsErr::Symlink | FsErr::Mount | FsErr::NotFound),
            "{p:?} {e:?}"
        );
    }
    let e = fsx::open_file(&r, &["self", "exe"]).unwrap_err();
    assert!(
        matches!(
            e,
            FsErr::Symlink | FsErr::Mount | FsErr::NotFound | FsErr::Denied
        ),
        "{e:?}"
    );
    assert!(fsx::open_dir(&r, &["self", "root", "etc"]).is_err());
}

#[test]
fn a_device_node_is_listed_by_type_and_never_opened() {
    let r = root_of(Path::new("/dev"));
    let m = fsx::stat_path(&r, &["null"]).unwrap();
    assert_eq!(m.kind, Kind::CharDevice);
    assert_eq!(
        fsx::open_file(&r, &["null"]).unwrap_err(),
        FsErr::NotRegular
    );
    assert_eq!(
        fsx::open_file(&r, &["zero"]).unwrap_err(),
        FsErr::NotRegular
    );
    // /dev/stdin is a symlink to /proc/self/fd/0: refused as a link
    assert!(fsx::open_file(&r, &["stdin"]).is_err());
    let page = fsx::list_dir(&r, &[], None, 10_000, 100_000, &keep_all).unwrap();
    assert!(
        page.entries.iter().any(
            |e| e.name == "null" && e.meta.as_ref().is_some_and(|m| m.kind == Kind::CharDevice)
        )
    );
}

#[test]
fn a_fifo_and_a_socket_do_not_block_and_are_not_regular() {
    let base = tmp("fifo");
    mknodat(
        CWD,
        base.join("pipe"),
        FileType::Fifo,
        Mode::from_raw_mode(0o644),
        0,
    )
    .unwrap();
    let sock = std::os::unix::net::UnixListener::bind(base.join("sock")).unwrap();
    let r = root_of(&base);
    // the open of a FIFO for reading would block forever without O_NONBLOCK: run it with a deadline
    let (tx, rx) = std::sync::mpsc::channel();
    let r2 = r.try_clone().unwrap();
    std::thread::spawn(move || {
        tx.send(fsx::open_file(&r2, &["pipe"]).map(|_| ())).ok();
    });
    let res = rx
        .recv_timeout(Duration::from_secs(5))
        .expect("open_file on a FIFO hung");
    assert_eq!(res.unwrap_err(), FsErr::NotRegular);
    assert_eq!(fsx::stat_path(&r, &["pipe"]).unwrap().kind, Kind::Fifo);
    assert_eq!(fsx::stat_path(&r, &["sock"]).unwrap().kind, Kind::Socket);
    assert!(fsx::open_file(&r, &["sock"]).is_err());
    drop(sock);
}

#[test]
fn a_huge_directory_is_paged_by_cursor_and_capped() {
    let base = tmp("huge");
    for i in 0..20_000_u32 {
        std::fs::write(base.join(format!("f{i:05}")), b"").unwrap();
    }
    let r = root_of(&base);
    let (mut after, mut seen, mut pages) = (None::<String>, Vec::new(), 0);
    loop {
        let p = fsx::list_dir(&r, &[], after.as_deref(), 1000, 200_000, &keep_all).unwrap();
        assert!(p.entries.len() <= 1000);
        seen.extend(p.entries.iter().map(|e| e.name.clone()));
        pages += 1;
        match p.next {
            Some(n) => after = Some(n),
            None => break,
        }
    }
    assert_eq!(pages, 20);
    assert_eq!(seen.len(), 20_000);
    let mut sorted = seen.clone();
    sorted.sort();
    sorted.dedup();
    assert_eq!(sorted, seen, "ordered and without duplicates");
    // the scan cap: a directory larger than the cap is flagged, never read to the end
    let p = fsx::list_dir(&r, &[], None, 10, 5_000, &keep_all).unwrap();
    assert!(p.scan_truncated);
    assert!(p.total_seen <= 5_001);
    // entries are stat-ed only for the page: a limit of 1 returns one entry
    assert_eq!(
        fsx::list_dir(&r, &[], None, 1, 200_000, &keep_all)
            .unwrap()
            .entries
            .len(),
        1
    );
}

#[test]
fn a_directory_the_helper_may_not_read_is_denied_not_widened() {
    // as root the kernel allows everything: the subprocess test (api.rs) runs the helper as an unprivileged user.
    let uid = std::fs::read_to_string("/proc/self/status")
        .unwrap()
        .lines()
        .find_map(|l| l.strip_prefix("Uid:").map(str::to_owned))
        .unwrap();
    if uid.split_whitespace().next() == Some("0") {
        eprintln!("running as root: the unprivileged variant lives in tests/api.rs");
        return;
    }
    use std::os::unix::fs::PermissionsExt;
    let base = tmp("eacces");
    std::fs::create_dir_all(base.join("locked")).unwrap();
    std::fs::set_permissions(base.join("locked"), std::fs::Permissions::from_mode(0o000)).unwrap();
    let r = root_of(&base);
    assert_eq!(fsx::open_dir(&r, &["locked"]).unwrap_err(), FsErr::Denied);
    std::fs::set_permissions(base.join("locked"), std::fs::Permissions::from_mode(0o755)).unwrap();
}

#[test]
fn a_directory_swapped_for_a_symlink_after_a_listing_is_not_followed() {
    let base = tmp("toctou");
    let (share, outside) = (base.join("share"), base.join("outside"));
    std::fs::create_dir_all(share.join("d")).unwrap();
    std::fs::create_dir_all(&outside).unwrap();
    std::fs::write(share.join("d/f"), b"INSIDE").unwrap();
    std::fs::write(outside.join("f"), b"OUTSIDE").unwrap();
    let r = root_of(&share);
    // 1. the listing works, the policy (here: the caller's own check) says the path is fine
    assert_eq!(
        fsx::list_dir(&r, &["d"], None, 10, 100, &keep_all)
            .unwrap()
            .entries
            .len(),
        1
    );
    // 2. the attacker swaps the directory for a symlink to a place outside
    std::fs::rename(share.join("d"), share.join("d.real")).unwrap();
    symlink(&outside, share.join("d")).unwrap();
    // 3. the next call, with the SAME textual path, must not follow it
    assert_eq!(fsx::open_file(&r, &["d", "f"]).unwrap_err(), FsErr::Symlink);
    assert_eq!(
        fsx::list_dir(&r, &["d"], None, 10, 100, &keep_all).unwrap_err(),
        FsErr::Symlink
    );
    assert_eq!(fsx::stat_path(&r, &["d", "f"]).unwrap_err(), FsErr::Symlink);
}

#[test]
fn a_race_between_a_directory_and_a_symlink_never_reads_outside() {
    let base = tmp("race");
    let (share, outside) = (base.join("share"), base.join("outside"));
    std::fs::create_dir_all(share.join("real")).unwrap();
    std::fs::create_dir_all(&outside).unwrap();
    std::fs::write(share.join("real/f"), b"INSIDE").unwrap();
    std::fs::write(outside.join("f"), b"OUTSIDE").unwrap();
    let r = root_of(&share);
    let stop = Arc::new(AtomicBool::new(false));
    let (s2, share2, outside2) = (stop.clone(), share.clone(), outside.clone());
    let swapper = std::thread::spawn(move || {
        while !s2.load(Ordering::Relaxed) {
            let _ = std::fs::remove_file(share2.join("d"));
            let _ = std::fs::remove_dir_all(share2.join("d"));
            let _ = symlink(&outside2, share2.join("d"));
            let _ = std::fs::remove_file(share2.join("d"));
            let _ = std::fs::create_dir(share2.join("d"));
            let _ = std::fs::write(share2.join("d/f"), b"INSIDE");
        }
    });
    let t0 = Instant::now();
    let (mut ok, mut refused) = (0, 0);
    while t0.elapsed() < Duration::from_secs(2) {
        match fsx::open_file(&r, &["d", "f"]) {
            Ok(mut f) => {
                use std::io::Read;
                let mut s = String::new();
                f.read_to_string(&mut s).unwrap();
                // the writer creates the file empty, then fills it: both are INSIDE; OUTSIDE would be an escape
                assert!(
                    s.is_empty() || s == "INSIDE",
                    "read {s:?} from outside the share"
                );
                ok += 1;
            }
            Err(_) => refused += 1,
        }
    }
    stop.store(true, Ordering::Relaxed);
    swapper.join().unwrap();
    eprintln!("race: {ok} reads inside, {refused} refused");
    assert!(ok + refused > 100);
}

#[test]
fn names_that_are_not_utf8_cannot_be_addressed() {
    use std::os::unix::ffi::OsStrExt;
    let base = tmp("utf8");
    std::fs::write(base.join(std::ffi::OsStr::from_bytes(b"bad\xff")), b"x").unwrap();
    std::fs::write(base.join("good"), b"x").unwrap();
    let r = root_of(&base);
    let p = fsx::list_dir(&r, &[], None, 10, 100, &keep_all).unwrap();
    assert!(p.entries.iter().any(|e| e.unaddressable));
    assert!(
        p.entries
            .iter()
            .any(|e| e.name == "good" && !e.unaddressable)
    );
    // a cursor never points at an unaddressable name
    let p = fsx::list_dir(&r, &[], None, 1, 100, &keep_all).unwrap();
    if let Some(n) = p.next {
        assert!(!n.contains('\u{fffd}'));
    }
}

#[test]
fn the_size_walk_skips_denied_dirs_stops_at_caps_and_cancels() {
    let base = tmp("walk");
    for d in ["a", "a/b", "secret", "secret/deep"] {
        std::fs::create_dir_all(base.join(d)).unwrap();
    }
    std::fs::write(base.join("a/f1"), vec![0_u8; 1000]).unwrap();
    std::fs::write(base.join("a/b/f2"), vec![0_u8; 500]).unwrap();
    std::fs::write(base.join("secret/deep/s"), vec![0_u8; 99_999]).unwrap();
    symlink(base.join("secret"), base.join("a/link")).unwrap();
    let r = root_of(&base);
    let cancel = AtomicBool::new(false);
    fn skip(c: &[&str]) -> bool {
        c.first() == Some(&"secret")
    }
    fn opts(max: u64, cancel: &AtomicBool) -> WalkOpts<'_> {
        WalkOpts {
            max_entries: max,
            deadline: Instant::now() + Duration::from_secs(30),
            cancel,
            skip_dir: &skip,
        }
    }
    let (t, end) = fsx::walk_size(&r, &[], &opts(1_000_000, &cancel)).unwrap();
    assert_eq!(end, WalkEnd::Complete);
    assert_eq!((t.files, t.bytes, t.skipped), (2, 1500, 1), "{t:?}");
    // capped
    let (t, end) = fsx::walk_size(&r, &[], &opts(2, &cancel)).unwrap();
    assert_eq!(end, WalkEnd::Partial);
    assert!(t.entries <= 3);
    // cancelled (checked every 256 entries: use a directory big enough)
    let big = tmp("walk-big");
    for i in 0..1000 {
        std::fs::write(big.join(format!("f{i}")), b"").unwrap();
    }
    let rb = root_of(&big);
    let stopped = AtomicBool::new(true);
    let none = |_: &[&str]| false;
    let o = WalkOpts {
        max_entries: u64::MAX,
        deadline: Instant::now() + Duration::from_secs(30),
        cancel: &stopped,
        skip_dir: &none,
    };
    let (t, end) = fsx::walk_size(&rb, &[], &o).unwrap();
    assert_eq!(end, WalkEnd::Cancelled);
    assert!(t.entries < 1000);
    // the walk of a file is an error, not a size
    assert!(fsx::walk_size(&r, &["a", "f1"], &opts(10, &cancel)).is_err());
}

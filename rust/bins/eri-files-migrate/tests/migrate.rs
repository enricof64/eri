// SPDX-License-Identifier: MPL-2.0
//! The migration against a fake WebDAV server (an invented tree with the awkward cases) and the real ERI Files server, both in this
//! process. The names of the invented tree all carry `ZQX`, so a test can look for a leaked name in everything the tool prints.

mod common;

use common::Srv;
use common::fakedav::FakeDav;
use eri_files_migrate::dest::Dest;
use eri_files_migrate::http::{Auth, Client};
use eri_files_migrate::mapping::Mapping;
use eri_files_migrate::run::{Options, Report, run, verify};
use eri_files_migrate::source::Source;
use eri_files_migrate::state::State;
use sha2::{Digest, Sha256};
use std::path::{Path, PathBuf};

const BASE: &str = "/remote/files/owner";
const PASSWORD: &str = "pw-ZQX-hunter2";
const MTIME: i64 = 1_600_000_000;

fn bytes(n: usize, seed: u8) -> Vec<u8> {
    (0..n)
        .map(|i| {
            (i as u8)
                .wrapping_mul(31)
                .wrapping_add(seed)
                .wrapping_add((i >> 8) as u8)
        })
        .collect()
}

fn tree(d: &FakeDav) {
    d.file(
        "/Documents/Taxes/2020/ZQX-return.pdf",
        b"return pdf",
        MTIME + 1,
    );
    d.dir("/Documents/Taxes/2020/ZQX-empty");
    d.file("/Documents/ZQX-Report.PDF", b"upper", MTIME + 2);
    d.file("/Documents/ZQX-report.pdf", b"lower", MTIME + 3);
    d.file("/Documents/ZQX-cafe\u{301}.txt", b"nfd", MTIME + 4);
    d.file("/Documents/ZQX-caf\u{e9}.txt", b"nfc", MTIME + 5);
    d.file("/Documents/ZQX-what?:x.txt", b"reserved", MTIME + 6);
    d.file(
        &format!("/Documents/ZQX-{}.txt", "L".repeat(300)),
        b"long",
        MTIME + 7,
    );
    d.file("/Documents/.DS_Store", b"junk", MTIME + 8);
    d.link("/Documents/ZQX-link");
    d.file("/Documents/ZQX-big.bin", &bytes(9 << 20, 7), MTIME + 9);
    d.file("/Documents/ZQX-empty-file.txt", b"", MTIME + 10);
    d.file("/Photos/2021/ZQX-img1.jpg", &bytes(3000, 1), MTIME + 11);
    d.file(
        "/Photos/2021/ZQX-\u{65e5}\u{672c}.jpg",
        &bytes(100, 2),
        MTIME + 12,
    );
    d.file("/Scratch/ZQX-tmp.txt", b"not mapped", MTIME + 13);
    d.file("/ZQX-rootfile.txt", b"not mapped either", MTIME + 14);
}

fn mapping() -> Mapping {
    Mapping::parse(
        br#"{"version":1,"rules":[
        {"from":"Documents","space":"family","to":"Docs"},
        {"from":"Photos","space":"personal-owner","to":""}],
        "exclude":[".DS_Store","*.tmp"]}"#,
    )
    .unwrap()
}

struct Env {
    dav: FakeDav,
    srv: Srv,
    work: PathBuf,
    map: Mapping,
}

impl Env {
    fn new() -> Env {
        let dav = FakeDav::start(BASE);
        dav.inner.lock().unwrap().auth = Some(match Auth::basic("owner", PASSWORD) {
            Auth::Header(h) => h,
            Auth::None => unreachable!(),
        });
        tree(&dav);
        let srv = Srv::start(&["family", "personal-owner"]);
        let work = srv.dir.join("work");
        std::fs::create_dir_all(&work).unwrap();
        Env {
            dav,
            srv,
            work,
            map: mapping(),
        }
    }

    fn source(&self) -> Source {
        Source::new(Client::new(&self.dav.url(), Auth::basic("owner", PASSWORD), &[]).unwrap())
    }

    fn dest(&self) -> Dest {
        Dest::new(Client::new(&self.srv.url, Auth::bearer(&self.srv.token), &[]).unwrap())
    }

    fn opts(&self, apply: bool) -> Options {
        Options {
            apply,
            spool: self.work.join("spool"),
            ..Options::default()
        }
    }

    fn state(&self, write: bool) -> State {
        State::open(&self.work.join("state.jsonl"), write).unwrap()
    }

    fn go(&self, apply: bool) -> Report {
        let mut st = self.state(apply);
        let mut rep = Report::new(None).unwrap();
        let d = self.dest();
        run(
            &self.source(),
            Some(&d),
            &self.map,
            &mut st,
            &self.opts(apply),
            &mut rep,
        )
        .unwrap();
        rep
    }
}

fn rendered(rep: &Report) -> String {
    let mut v = Vec::new();
    rep.print(&mut v);
    String::from_utf8(v).unwrap()
}

fn walk(dir: &Path, rel: &str, out: &mut Vec<(String, Option<Vec<u8>>)>) {
    for e in std::fs::read_dir(dir).unwrap().flatten() {
        let name = e.file_name().to_string_lossy().into_owned();
        if name == ".eri" {
            continue;
        }
        let r = if rel.is_empty() {
            name
        } else {
            format!("{rel}/{name}")
        };
        if e.path().is_dir() {
            out.push((r.clone(), None));
            walk(&e.path(), &r, out);
        } else {
            out.push((r, Some(std::fs::read(e.path()).unwrap())));
        }
    }
}

fn listing(dir: &Path) -> Vec<(String, Option<Vec<u8>>)> {
    let mut v = Vec::new();
    walk(dir, "", &mut v);
    v.sort();
    v
}

#[test]
fn a_dry_run_reads_names_only_and_writes_nothing() {
    let e = Env::new();
    let rep = e.go(false);
    let out = rendered(&rep);
    // 9 files under Documents (the junk file and the link are not among them) and 2 photos
    assert_eq!(rep.get("files_total"), 11, "{out}");
    assert_eq!(rep.get("skipped_excluded"), 1);
    assert_eq!(rep.get("skipped_symlink_or_special"), 1);
    assert_eq!(
        rep.get("skipped_unmapped"),
        2,
        "the Scratch folder and the root file"
    );
    assert_eq!(
        rep.get("renamed_collision"),
        2,
        "case pair and NFD/NFC pair"
    );
    assert_eq!(rep.get("long_names"), 1);
    assert_eq!(rep.get("empty_dirs"), 1);
    assert_eq!(rep.get("files_to_copy"), 11);
    assert_eq!(rep.get("copied"), 0);
    assert!(!out.contains("ZQX") && !out.contains(PASSWORD) && !out.contains("127.0.0.1"));
    // not one byte of a file was asked for, nothing was written to the destination, no state file exists
    assert!(e.dav.methods().iter().all(|m| m == "PROPFIND"));
    assert!(listing(&e.srv.space_dir("family")).is_empty());
    assert!(!e.work.join("state.jsonl").exists());
}

#[test]
fn the_copy_lands_with_the_right_names_bytes_and_times() {
    let e = Env::new();
    let rep = e.go(true);
    let out = rendered(&rep);
    assert_eq!(rep.problems(), 0, "{out}");
    assert_eq!(rep.get("copied"), 11, "{out}");
    assert_eq!(rep.get("mtime_not_kept"), 0);
    let fam = listing(&e.srv.space_dir("family"));
    let names: Vec<&str> = fam.iter().map(|(n, _)| n.as_str()).collect();
    let long = format!("Docs/ZQX-{}.txt", "L".repeat(300));
    assert!(names.contains(&"Docs/Taxes/2020/ZQX-return.pdf"));
    assert!(
        names.contains(&"Docs/Taxes/2020/ZQX-empty"),
        "an empty folder is made"
    );
    assert!(names.contains(&"Docs/ZQX-Report.PDF") && names.contains(&"Docs/ZQX-report (2).pdf"));
    assert!(
        names.contains(&"Docs/ZQX-caf\u{e9}.txt") && names.contains(&"Docs/ZQX-caf\u{e9} (2).txt")
    );
    assert!(
        names.contains(&"Docs/ZQX-what__x.txt"),
        "reserved characters become _"
    );
    assert!(
        !names.contains(&long.as_str()),
        "a name over 255 bytes is shortened"
    );
    assert!(names.iter().any(|n| n.starts_with("Docs/ZQX-LLL")
        && n.contains('~')
        && n.ends_with(".txt")
        && n.len() - 5 <= 255));
    assert!(names.contains(&"Docs/ZQX-empty-file.txt"));
    assert!(
        !names
            .iter()
            .any(|n| n.contains("DS_Store") || n.contains("link") || n.contains("Scratch"))
    );
    let big = fam.iter().find(|(n, _)| n == "Docs/ZQX-big.bin").unwrap();
    assert_eq!(
        big.1.as_deref(),
        Some(&bytes(9 << 20, 7)[..]),
        "nine MiB over several PATCHes"
    );
    let ph = listing(&e.srv.space_dir("personal-owner"));
    assert!(
        ph.iter()
            .any(|(n, d)| n == "2021/ZQX-img1.jpg" && d.as_deref() == Some(&bytes(3000, 1)[..]))
    );
    assert!(ph.iter().any(|(n, _)| n == "2021/ZQX-\u{65e5}\u{672c}.jpg"));
    // the modification time is the source's
    let m = std::fs::metadata(
        e.srv
            .space_dir("family")
            .join("Docs/Taxes/2020/ZQX-return.pdf"),
    )
    .unwrap();
    let secs = m
        .modified()
        .unwrap()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_secs();
    assert_eq!(secs as i64, MTIME + 1);
    // the source only ever saw reads
    assert!(
        e.dav
            .methods()
            .iter()
            .all(|m| ["PROPFIND", "GET", "HEAD"].contains(&m.as_str()))
    );
    // and the state holds the sha256 of what was copied
    let st = e.state(false);
    let r = st.recs.get("Documents/Taxes/2020/ZQX-return.pdf").unwrap();
    assert_eq!(r.st, "done");
    let want: String = Sha256::digest(b"return pdf")
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect();
    assert_eq!(r.sha256, want);
    assert!(!out.contains("ZQX") && !out.contains(&e.srv.token) && !out.contains(PASSWORD));
}

#[test]
fn a_second_run_copies_nothing_and_a_lost_state_is_harmless() {
    let e = Env::new();
    e.go(true);
    let gets = e.dav.inner.lock().unwrap().gets;
    let rep = e.go(true);
    assert_eq!(rep.get("copied"), 0);
    assert_eq!(rep.get("already_done"), 11);
    assert_eq!(
        e.dav.inner.lock().unwrap().gets,
        gets,
        "no byte of the source is read again"
    );
    // the state is lost: the destination says "already there" for the same bytes, and nothing is duplicated
    std::fs::remove_file(e.work.join("state.jsonl")).unwrap();
    let before = listing(&e.srv.space_dir("family"));
    let rep = e.go(true);
    assert_eq!(rep.get("copied"), 0, "{}", rendered(&rep));
    assert_eq!(rep.get("already_there"), 11);
    assert_eq!(rep.problems(), 0);
    assert_eq!(listing(&e.srv.space_dir("family")), before);
}

#[test]
fn a_cut_download_continues_with_a_range_request() {
    let e = Env::new();
    e.dav
        .inner
        .lock()
        .unwrap()
        .cut_once
        .push("/Documents/ZQX-big.bin".into());
    let rep = e.go(true);
    assert_eq!(rep.problems(), 0, "{}", rendered(&rep));
    let g = e.dav.inner.lock().unwrap();
    assert_eq!(g.ranges.len(), 1, "one resumed GET");
    assert!(g.ranges[0].starts_with("bytes=") && g.ranges[0] != "bytes=0-");
    drop(g);
    let fam = listing(&e.srv.space_dir("family"));
    let big = fam.iter().find(|(n, _)| n == "Docs/ZQX-big.bin").unwrap();
    assert_eq!(big.1.as_deref(), Some(&bytes(9 << 20, 7)[..]));
}

#[test]
fn a_file_that_changes_during_the_copy_is_reported_and_taken_next_time() {
    let e = Env::new();
    e.dav.inner.lock().unwrap().mutate_after_get.insert(
        "/Photos/2021/ZQX-img1.jpg".into(),
        b"edited meanwhile".to_vec(),
    );
    let rep = e.go(true);
    assert_eq!(rep.get("changed_during_copy"), 1, "{}", rendered(&rep));
    assert_eq!(rep.get("copied"), 10);
    assert!(rep.problems() > 0, "it is a non-zero exit");
    assert!(
        !listing(&e.srv.space_dir("personal-owner"))
            .iter()
            .any(|(n, _)| n.ends_with("img1.jpg"))
    );
    let rep = e.go(true);
    assert_eq!(rep.get("copied"), 1);
    assert_eq!(rep.problems(), 0);
    let ph = listing(&e.srv.space_dir("personal-owner"));
    assert!(ph.iter().any(|(n, d)| n.ends_with("img1.jpg") && d.as_deref() == Some(&b"edited meanwhile"[..])));
}

#[test]
fn a_source_file_that_changed_after_its_copy_is_left_alone_unless_asked() {
    let e = Env::new();
    e.go(true);
    e.dav
        .file("/Photos/2021/ZQX-img1.jpg", b"second version", MTIME + 500);
    let rep = e.go(true);
    assert_eq!(rep.get("changed_since_copy"), 1);
    assert_eq!(rep.get("copied"), 0, "never overwritten by default");
    let mut st = e.state(true);
    let mut rep = Report::new(None).unwrap();
    let o = Options {
        update: true,
        ..e.opts(true)
    };
    let d = e.dest();
    run(&e.source(), Some(&d), &e.map, &mut st, &o, &mut rep).unwrap();
    assert_eq!(rep.get("copied"), 1, "{}", rendered(&rep));
    assert_eq!(rep.problems(), 0);
    let ph = listing(&e.srv.space_dir("personal-owner"));
    assert!(
        ph.iter()
            .any(|(n, d)| n.ends_with("img1.jpg") && d.as_deref() == Some(&b"second version"[..]))
    );
}

#[test]
fn a_name_already_taken_with_other_bytes_is_a_conflict_and_never_overwritten() {
    let e = Env::new();
    // someone put a file with the same name in the destination before the migration
    let d = e.dest();
    d.mkdir("family", "Docs", &uuid::Uuid::now_v7().to_string())
        .unwrap();
    let id = d
        .open(&eri_files_migrate::dest::OpenReq {
            space: "family",
            path: "Docs/ZQX-empty-file.txt",
            size: 3,
            blake3: &blake3::hash(b"abc").to_hex(),
            mtime_ns: None,
            op: &uuid::Uuid::now_v7().to_string(),
            base_content_rev: None,
        })
        .unwrap();
    d.send_body(
        "family",
        &id,
        &{
            let p = e.work.join("pre");
            std::fs::write(&p, b"abc").unwrap();
            p
        },
        3,
        0,
        0,
    )
    .unwrap();
    let c = d.commit("family", &id).unwrap();
    assert!(
        matches!(c, eri_files_migrate::dest::Commit::Done(_)),
        "{c:?}"
    );
    let rep = e.go(true);
    assert_eq!(rep.get("problem_dest_differs"), 1, "{}", rendered(&rep));
    let fam = listing(&e.srv.space_dir("family"));
    let f = fam
        .iter()
        .find(|(n, _)| n == "Docs/ZQX-empty-file.txt")
        .unwrap();
    assert_eq!(f.1.as_deref(), Some(&b"abc"[..]));
}

#[test]
fn verify_reads_back_and_catches_a_damaged_copy() {
    let e = Env::new();
    e.go(true);
    let st = e.state(false);
    let mut rep = Report::new(None).unwrap();
    let o = Options {
        full: true,
        ..e.opts(false)
    };
    verify(&e.source(), &e.dest(), &e.map, &st, &o, &mut rep);
    assert_eq!(rep.get("check_ok"), 11, "{}", rendered(&rep));
    assert_eq!(rep.get("remaining_files"), 0);
    assert_eq!(rep.problems(), 0);
    // the copy is damaged on the destination's disk
    let p = e.srv.space_dir("personal-owner").join("2021/ZQX-img1.jpg");
    let mut b = std::fs::read(&p).unwrap();
    b[10] ^= 0xff;
    std::fs::write(&p, b).unwrap();
    let mut rep = Report::new(None).unwrap();
    verify(&e.source(), &e.dest(), &e.map, &st, &o, &mut rep);
    assert!(rep.problems() >= 1, "{}", rendered(&rep));
    assert!(!rendered(&rep).contains("ZQX"));
}

#[test]
fn a_wrong_password_prints_a_code_and_nothing_else() {
    let e = Env::new();
    let bad = Source::new(Client::new(&e.dav.url(), Auth::basic("owner", "wrong"), &[]).unwrap());
    let mut st = e.state(false);
    let mut rep = Report::new(None).unwrap();
    let d = e.dest();
    run(&bad, Some(&d), &e.map, &mut st, &e.opts(false), &mut rep).unwrap();
    let out = rendered(&rep);
    assert!(
        rep.get("incomplete_listing") > 0 && rep.problems() > 0,
        "{out}"
    );
    assert!(out.contains("list_propfind_401") && !out.contains("wrong") && !out.contains(PASSWORD));
}

#[test]
fn the_command_line_dry_run_and_copy_print_counts_only() {
    let e = Env::new();
    let exe = env!("CARGO_BIN_EXE_eri-files-migrate");
    let mp = e.work.join("map.json");
    std::fs::write(
        &mp,
        r#"{"version":1,"rules":[{"from":"Documents","space":"family","to":"Docs"},{"from":"Photos","space":"personal-owner","to":""}],"exclude":[".DS_Store"]}"#,
    )
    .unwrap();
    let pw = e.work.join("pw");
    let tk = e.work.join("tk");
    std::fs::write(&pw, format!("{PASSWORD}\n")).unwrap();
    std::fs::write(&tk, &e.srv.token).unwrap();
    let go = |extra: &[&str]| {
        let o = std::process::Command::new(exe)
            .args([
                "run",
                "--mapping",
                mp.to_str().unwrap(),
                "--state",
                e.work.join("cli-state").to_str().unwrap(),
            ])
            .args(["--spool", e.work.join("cli-spool").to_str().unwrap()])
            .args(extra)
            .env("ERI_MIGRATE_SOURCE_URL", e.dav.url())
            .env("ERI_MIGRATE_SOURCE_USER", "owner")
            .env("ERI_MIGRATE_SOURCE_PASSWORD_FILE", &pw)
            .env("ERI_MIGRATE_DEST_URL", &e.srv.url)
            .env("ERI_MIGRATE_DEST_TOKEN_FILE", &tk)
            .output()
            .unwrap();
        let text = format!(
            "{}{}",
            String::from_utf8_lossy(&o.stdout),
            String::from_utf8_lossy(&o.stderr)
        );
        for leak in [
            "ZQX",
            PASSWORD,
            e.srv.token.as_str(),
            "127.0.0.1",
            "remote/files",
        ] {
            assert!(!text.contains(leak), "leaked {leak:?}: {text}");
        }
        (o.status.code(), text)
    };
    let (code, text) = go(&[]);
    assert_eq!(code, Some(0), "{text}");
    assert!(
        text.contains("mode=dry-run") && text.contains("files_to_copy=11"),
        "{text}"
    );
    assert!(listing(&e.srv.space_dir("family")).is_empty());
    let (code, text) = go(&["--apply", "--max-files", "3"]);
    assert_eq!(code, Some(0), "{text}");
    assert!(
        text.contains("mode=apply") && text.contains("copied=3"),
        "{text}"
    );
    let (code, text) = go(&[
        "--apply",
        "--rate-mbit",
        "800",
        "--quiet-hours",
        "03:00-03:01",
    ]);
    assert!(code == Some(0) || code == Some(2), "{text}");
    let (_, text) = go(&["--bogus"]);
    assert!(text.contains("error=unknown_option"));
}

#[test]
fn a_destination_space_that_does_not_exist_stops_before_any_copy() {
    let e = Env::new();
    let m = Mapping::parse(
        br#"{"version":1,"rules":[{"from":"Documents","space":"nowhere","to":""}]}"#,
    )
    .unwrap();
    let mut st = e.state(true);
    let mut rep = Report::new(None).unwrap();
    let d = e.dest();
    let r = run(&e.source(), Some(&d), &m, &mut st, &e.opts(true), &mut rep);
    assert_eq!(r.unwrap_err(), "dest_space_missing_or_read_only");
    assert_eq!(rep.get("copied"), 0);
}

#[test]
fn the_rate_limit_slows_a_reader_down() {
    let t = std::time::Instant::now();
    let mut r = eri_files_migrate::pace::Paced::new(&[0u8; 60_000][..], 100_000);
    std::io::copy(&mut r, &mut std::io::sink()).unwrap();
    assert!(t.elapsed() >= std::time::Duration::from_millis(500));
}

#[test]
fn a_file_over_the_upload_limit_is_reported_once_and_not_fetched_again() {
    let dav = FakeDav::start(BASE);
    dav.inner.lock().unwrap().auth = Some(match Auth::basic("owner", PASSWORD) {
        Auth::Header(h) => h,
        Auth::None => unreachable!(),
    });
    dav.file("/Documents/ZQX-small.txt", b"small", MTIME);
    dav.file("/Documents/ZQX-huge.bin", &bytes(2 << 20, 3), MTIME + 1);
    let srv = Srv::start_with(&["family"], &[("ERI_FILES_MAX_UPLOAD_MB", "1")]);
    let work = srv.dir.join("work");
    std::fs::create_dir_all(&work).unwrap();
    let map = Mapping::parse(
        br#"{"version":1,"rules":[{"from":"Documents","space":"family","to":"Docs"}]}"#,
    )
    .unwrap();
    let src = Source::new(Client::new(&dav.url(), Auth::basic("owner", PASSWORD), &[]).unwrap());
    let dest = Dest::new(Client::new(&srv.url, Auth::bearer(&srv.token), &[]).unwrap());
    let opts = Options {
        apply: true,
        spool: work.join("spool"),
        retries: 3,
        ..Options::default()
    };
    let mut st = State::open(&work.join("state.jsonl"), true).unwrap();
    let mut rep = Report::new(None).unwrap();
    run(&src, Some(&dest), &map, &mut st, &opts, &mut rep).unwrap();
    let out = rendered(&rep);
    assert_eq!(rep.get("copied"), 1, "{out}");
    assert_eq!(
        rep.get("problem_dest_upload_open_413_too_large"),
        1,
        "{out}"
    );
    // one GET for the small file and ONE for the huge one: a retry would have downloaded it again
    assert_eq!(dav.inner.lock().unwrap().gets, 2, "{out}");
    // and nothing is left waiting in the spool
    let left = std::fs::read_dir(work.join("spool")).map_or(0, Iterator::count);
    assert_eq!(left, 0, "spool not empty");
    let fam = listing(&srv.space_dir("family"));
    assert!(fam.iter().any(|(n, _)| n == "Docs/ZQX-small.txt"));
    assert!(!fam.iter().any(|(n, _)| n.contains("huge")));
}

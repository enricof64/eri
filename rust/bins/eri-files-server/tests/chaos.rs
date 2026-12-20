// SPDX-License-Identifier: MPL-2.0
//! Chaos test: `kill -9` of the real server binary while 1,000 uploads are in flight, three times.
//!
//! After every restart the client keeps going (an upload that did not get an answer is simply sent
//! again; an identical PUT is a no-op). At the end:
//! * every file in the tree has exactly the bytes its name says (no half-written file, no mix);
//! * the index agrees with the tree after the server's own recovery and a scan (nothing lost, nothing
//!   invented, no `pending` row left, no staging leftovers);
//! * all 1,000 files exist.

use eri_files_core::httpc;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

const BIN: &str = env!("CARGO_BIN_EXE_eri-files");
const FILES: usize = 1000;

fn tmp() -> PathBuf {
    let base = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir);
    let p = base.join(format!("erif-chaos-{}", std::process::id()));
    std::fs::create_dir_all(&p).unwrap();
    p
}

fn cmd(vol: &Path, args: &[&str]) -> String {
    let o = Command::new(BIN)
        .args(args)
        .env("ERI_FILES_VOLUMES", format!("main={}", vol.display()))
        .env("ERI_FILES_SCAN_INTERVAL", "0")
        .output()
        .unwrap();
    assert!(
        o.status.success(),
        "{args:?}: {}",
        String::from_utf8_lossy(&o.stderr)
    );
    String::from_utf8_lossy(&o.stdout).trim().to_owned()
}

fn free_port() -> u16 {
    std::net::TcpListener::bind("127.0.0.1:0")
        .unwrap()
        .local_addr()
        .unwrap()
        .port()
}

// the caller waits for the child (it is killed and waited in the test body)
#[allow(clippy::zombie_processes)]
fn serve(vol: &Path, port: u16) -> Child {
    let c = Command::new(BIN)
        .arg("serve")
        .env("ERI_FILES_VOLUMES", format!("main={}", vol.display()))
        .env("ERI_FILES_LISTEN", format!("127.0.0.1:{port}"))
        .env("ERI_FILES_SCAN_INTERVAL", "0")
        .env("ERI_FILES_RESERVE_MB", "0")
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .unwrap();
    let t = Instant::now();
    while t.elapsed() < Duration::from_secs(20) {
        if httpc::request(
            "GET",
            &format!("http://127.0.0.1:{port}/health"),
            &[],
            b"",
            Duration::from_secs(1),
            100,
        )
        .is_ok_and(|r| r.status == 200)
        {
            return c;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    panic!("server did not start");
}

/// The bytes a file must have, derived from its number: a verifiable, non-trivial pattern.
fn content(i: usize) -> Vec<u8> {
    let len = 1024 + (i * 7919) % 200_000;
    let mut h = blake3::Hasher::new();
    h.update(&i.to_le_bytes());
    let mut out = vec![0_u8; len];
    h.finalize_xof().fill(&mut out);
    out
}

fn name(i: usize) -> String {
    format!("Batch {}/file-{i:04}.bin", i % 20)
}

#[test]
fn kill_nine_during_a_thousand_uploads_loses_and_corrupts_nothing() {
    let base = tmp();
    let vol = base.join("vol");
    std::fs::create_dir_all(&vol).unwrap();
    cmd(
        &vol,
        &["space-add", "--name", "personal-alice", "--scope", "alice"],
    );
    let token = cmd(&vol, &["device-add", "--name", "chaos", "--scope", "alice"]);
    let port = free_port();
    let server = Arc::new(Mutex::new(serve(&vol, port)));
    let next = Arc::new(AtomicUsize::new(0));
    let done = Arc::new(AtomicUsize::new(0));
    let auth = format!("Bearer {token}");

    let mut workers = Vec::new();
    for _ in 0..8 {
        let (next, done, auth) = (next.clone(), done.clone(), auth.clone());
        workers.push(std::thread::spawn(move || {
            loop {
                let i = next.fetch_add(1, Ordering::SeqCst);
                if i >= FILES {
                    return;
                }
                let body = content(i);
                let url = format!(
                    "http://127.0.0.1:{port}/v1/files/personal-alice/content?path={}",
                    eri_files_core::nchref::encode_path(name(i).as_bytes())
                );
                let t = Instant::now();
                loop {
                    // the parent folder may not exist yet: create it (idempotent), then upload
                    let _ = httpc::request(
                        "POST",
                        &format!("http://127.0.0.1:{port}/v1/files/personal-alice/ops"),
                        &[
                            ("Authorization", &auth),
                            ("Content-Type", "application/json"),
                        ],
                        format!(
                            "{{\"ops\":[{{\"op\":\"mkdir\",\"path\":\"Batch {}\"}}]}}",
                            i % 20
                        )
                        .as_bytes(),
                        Duration::from_secs(10),
                        1 << 20,
                    );
                    match httpc::request(
                        "PUT",
                        &url,
                        &[("Authorization", &auth)],
                        &body,
                        Duration::from_secs(20),
                        1 << 20,
                    ) {
                        Ok(r) if r.status == 200 => break,
                        _ => {
                            assert!(
                                t.elapsed() < Duration::from_secs(120),
                                "upload {i} never succeeded"
                            );
                            std::thread::sleep(Duration::from_millis(100));
                        }
                    }
                }
                done.fetch_add(1, Ordering::SeqCst);
            }
        }));
    }
    // three kill -9, each when another quarter of the uploads is done, and a restart right after
    let mut kills = 0;
    for target in [FILES / 4, FILES / 2, 3 * FILES / 4] {
        let t = Instant::now();
        while done.load(Ordering::SeqCst) < target && t.elapsed() < Duration::from_secs(120) {
            std::thread::sleep(Duration::from_millis(5));
        }
        let mut s = server.lock().unwrap();
        s.kill().unwrap(); // SIGKILL
        let _ = s.wait();
        kills += 1;
        std::thread::sleep(Duration::from_millis(200));
        *s = serve(&vol, port);
    }
    for w in workers {
        w.join().unwrap();
    }
    let mut s = server.lock().unwrap();
    s.kill().unwrap();
    let _ = s.wait();
    assert_eq!(kills, 3);

    // 1) the tree: every file has exactly its bytes, and all of them are there
    let root = vol.join("spaces/personal-alice");
    for i in 0..FILES {
        let p = root.join(name(i));
        let got = std::fs::read(&p).unwrap_or_else(|_| panic!("file {i} missing"));
        assert!(got == content(i), "file {i} has the wrong bytes");
    }
    // 2) the server's own recovery on start-up, then the index agrees with the tree
    let out = cmd(&vol, &["scan", "--space", "personal-alice"]);
    assert!(out.contains("deleted=0"), "{out}");
    let v = cmd(&vol, &["verify", "--space", "personal-alice"]);
    assert!(
        v.contains(&format!("checked={FILES} ok={FILES} changed=0 missing=0")),
        "{v}"
    );
    let leftovers = std::fs::read_dir(vol.join(".eri/tmp"))
        .unwrap()
        .flatten()
        .filter(|e| e.file_name().to_string_lossy().starts_with("up-"))
        .count();
    assert_eq!(leftovers, 0, "staging leftovers after recovery");
    std::fs::remove_dir_all(&base).ok();
}

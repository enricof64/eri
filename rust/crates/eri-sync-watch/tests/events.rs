// SPDX-License-Identifier: MPL-2.0
//! The wake-up against the real file-event service (macOS), and the answer elsewhere.

use eri_sync_watch::{available, watch};
use std::sync::mpsc::channel;
use std::time::Duration;

fn tmp(tag: &str) -> std::path::PathBuf {
    let p = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join(format!("eri-sync-watch-{tag}-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&p);
    std::fs::create_dir_all(&p).unwrap();
    p
}

#[test]
fn a_change_wakes_the_receiver_and_the_engines_own_area_does_not() {
    let d = tmp("ev");
    let (tx, rx) = channel();
    let w = watch(&d, ".eri-sync", tx);
    if !available() {
        assert!(w.is_err(), "no event service: the caller must poll");
        let _ = std::fs::remove_dir_all(&d);
        return;
    }
    let _w = w.expect("FSEvents stream");
    std::fs::create_dir_all(d.join(".eri-sync")).unwrap();
    std::thread::sleep(Duration::from_millis(1500)); // the creation of the area itself may report: drain it
    while rx.try_recv().is_ok() {}
    std::fs::write(d.join(".eri-sync").join("state.sqlite"), b"x").unwrap();
    assert!(
        rx.recv_timeout(Duration::from_millis(2500)).is_err(),
        "a write inside .eri-sync must not wake the engine (it would never sleep)"
    );
    std::fs::write(d.join("a.txt"), b"hello").unwrap();
    rx.recv_timeout(Duration::from_secs(10))
        .expect("an edit in the folder wakes the receiver");
    let _ = std::fs::remove_dir_all(&d);
}

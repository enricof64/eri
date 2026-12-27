// SPDX-License-Identifier: MPL-2.0
//! Cut-over carry: the Rust writer shares the mailbox directory with the Python store and must leave the files it does not own
//! (`att.db` attachment text, `filing.db` sealed filing proposals) byte-for-byte alone, and `filing.json` in the person's directory.
mod common;
use common::{env, master, tmp};
use eri_mail_core::writer::Writer;

#[test]
fn att_db_and_the_filing_state_survive_writes_and_a_reopen() {
    let root = tmp();
    let w = Writer::create(
        &root,
        &master(),
        "erin",
        "box",
        &["owner@example.test".to_string()],
    )
    .unwrap();
    let person_dir = w.dir.parent().unwrap().to_path_buf();
    let files = [
        (
            w.dir.join("att.db"),
            b"invented attachment text index".to_vec(),
        ),
        (
            w.dir.join("filing.db"),
            b"invented sealed proposals".to_vec(),
        ),
        (person_dir.join("filing.json"), b"{\"hints\":{}}".to_vec()),
    ];
    for (p, b) in &files {
        std::fs::write(p, b).unwrap();
    }
    for i in 0..5 {
        w.upsert(&env(&format!("i:{i}"), i).0, None).unwrap();
    }
    w.set_state("att_on", "1").unwrap();
    drop(w);
    // a second writer on the same directory (the next start) does not touch them either
    let w = Writer::create(
        &root,
        &master(),
        "erin",
        "box",
        &["owner@example.test".to_string()],
    )
    .unwrap();
    w.upsert(&env("i:9", 9).0, None).unwrap();
    for (p, b) in &files {
        assert_eq!(
            &std::fs::read(p).unwrap(),
            b,
            "{} must stay as it was",
            p.file_name().unwrap().to_string_lossy()
        );
    }
}

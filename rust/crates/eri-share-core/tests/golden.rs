// SPDX-License-Identifier: MPL-2.0
//! The manifest contract, held to `shared/share-golden/`: the same files are read by the producer's tests and by the gateway's, so the
//! two sides cannot drift apart.

use eri_share_core::manifest::Manifest;

fn dir() -> std::path::PathBuf {
    std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../shared/share-golden")
}

#[test]
fn the_valid_manifest_reads_and_writes_back_identically() {
    let raw = std::fs::read(dir().join("manifest-v1.json")).unwrap();
    let m = Manifest::parse(&raw).expect("the golden manifest is valid");
    assert_eq!(m.entries.len(), 2);
    assert!(m.entries[1].inline && !m.entries[0].inline);
    let again = Manifest::parse(&m.to_json().unwrap()).unwrap();
    assert_eq!(again, m);
}

#[test]
fn every_invalid_manifest_is_refused() {
    let text = std::fs::read_to_string(dir().join("manifest-invalid.jsonl")).unwrap();
    let mut n = 0;
    for line in text.lines() {
        let v: serde_json::Value = serde_json::from_str(line).unwrap();
        let why = v["why"].as_str().unwrap();
        assert!(
            Manifest::parse(v["manifest"].to_string().as_bytes()).is_err(),
            "must be refused: {why}"
        );
        n += 1;
    }
    assert!(n >= 20, "the table is not being shortened: {n}");
}
